"""Run one research turn with bounded model calls and factor DSL tools."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import date
from time import monotonic
from typing import Callable, Iterable, Literal, Protocol

from .factor_dsl import EXPRESSION_OPS, expression_features, parse_expression, render_expression
from .research_context import research_prompt


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ModelReply:
    message: Message
    finish_reason: str
    usage: dict[str, int] | None = None


class ModelError(RuntimeError):
    """A model failure with a message safe to publish as a run event."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    object_parameters: tuple[str, ...]
    execute: Callable[[dict], dict]


@dataclass(frozen=True)
class ResearchContext:
    as_of: date
    features: tuple[str, ...]
    instructions: str = ""


@dataclass(frozen=True)
class RunLimits:
    model_calls: int = 4
    tool_calls: int = 6
    seconds: float = 60

    def __post_init__(self):
        if (type(self.model_calls) is not int or self.model_calls < 1
                or type(self.tool_calls) is not int or self.tool_calls < 0
                or not 0 < self.seconds < float("inf")):
            raise ValueError("Expected positive model and time limits and a nonnegative tool limit")


Status = Literal["completed", "cancelled", "timed_out", "budget_exhausted", "failed"]


class _RunStopped(Exception):
    def __init__(self, status: Status, reason: str):
        super().__init__(reason)
        self.status = status


@dataclass(frozen=True)
class RunControl:
    deadline: float
    cancelled: Callable[[], bool]

    def checkpoint(self) -> float:
        """Raise if this turn must stop and otherwise return seconds left."""
        if self.cancelled():
            raise _RunStopped("cancelled", "Run cancelled")
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise _RunStopped("timed_out", "Run deadline exceeded")
        return remaining

    def idle_timeout(self):
        self.checkpoint()
        raise _RunStopped("timed_out", "Model connection or read timed out")


class Model(Protocol):
    def __call__(
        self, messages: tuple[Message, ...], tools: tuple[Tool, ...], control: RunControl,
    ) -> Iterable[TextDelta | ModelReply]: ...


@dataclass(frozen=True)
class AgentEvent:
    kind: Literal["run_started", "model_started", "text_delta", "model_finished",
                  "tool_started", "tool_finished", "run_finished", "context_compacted"]
    data: dict


@dataclass(frozen=True)
class RunResult:
    status: Status
    messages: tuple[Message, ...]
    model_calls: int
    tool_calls: int
    reason: str | None = None

    @property
    def answer(self) -> str | None:
        return self.messages[-1].content if self.status == "completed" else None


def research_tools(context: ResearchContext) -> tuple[Tool, ...]:
    """Bind read-only tools to data selected by the caller for this turn."""
    features = frozenset(context.features)

    def list_features(_arguments):
        return {"as_of": context.as_of.isoformat(), "features": sorted(features)}

    def validate_expression(arguments):
        tree = parse_expression(arguments["expression"], features)
        return {"expression": tree, "rendered": render_expression(tree),
                "features": list(expression_features(tree))}

    return (
        Tool("list_features", "List the approved factor fields and information cutoff.", (), list_features),
        Tool(
            "validate_expression",
            "Validate a JSON factor AST against the approved fields. Each node has an op. "
            "Unary operators take one child AST under input. Binary operators take an inputs array "
            "of two child ASTs. A leaf looks like "
            '{"op":"feature","feature":"return_5d"}. For example: '
            '{"op":"negate","input":{"op":"ts_std","feature":"return_5d","window":20}}. '
            "Single-feature rolling operators take a feature name and an integer window. "
            "ts_corr takes two feature names in a features array and an integer window. "
            "Supported operators: " + ", ".join(sorted(EXPRESSION_OPS)) + ".",
            ("expression",), validate_expression,
        ),
    )


def _reject_constant(value):
    raise ValueError(f"Invalid JSON constant: {value}")


def _tool_result(tool: Tool | None, call: ToolCall) -> dict:
    if tool is None:
        return {"ok": False, "error": {"code": "unknown_tool", "message": "Tool is not registered"}}
    try:
        arguments = json.loads(call.arguments, parse_constant=_reject_constant)
        if (not isinstance(arguments, dict) or set(arguments) != set(tool.object_parameters)
                or any(not isinstance(value, dict) for value in arguments.values())):
            raise ValueError(f"Expected object parameters: {', '.join(tool.object_parameters) or 'none'}")
        result = tool.execute(arguments)
    except (ValueError, RecursionError) as error:
        return {"ok": False, "error": {"code": "invalid_arguments", "message": str(error)}}
    except Exception:
        return {"ok": False, "error": {"code": "tool_failed", "message": "Tool execution failed"}}
    return {"ok": True, "result": result}


def read_model_reply(model, messages, tools, control, emit) -> ModelReply:
    stream = iter(model(messages, tools, control))
    try:
        reply = None
        for event in stream:
            control.checkpoint()
            if reply is not None:
                raise ModelError("Model sent events after its final reply")
            if isinstance(event, TextDelta):
                emit("text_delta", text=event.text)
            elif isinstance(event, ModelReply):
                reply = event
            else:
                raise ModelError("Model returned an unknown event")
    finally:
        close = getattr(stream, "close", None)
        if close is not None:
            close()
    control.checkpoint()
    if reply is None or reply.message.role != "assistant":
        raise ModelError("Model stream ended without an assistant reply")
    return reply


def run_agent(
    model: Model,
    messages: Iterable[Message],
    context: ResearchContext,
    *,
    tools: Iterable[Tool] | None = None,
    limits: RunLimits = RunLimits(),
    is_cancelled: Callable[[], bool] = lambda: False,
    on_event: Callable[[AgentEvent], None] | None = None,
    system_prompt: str | None = None,
) -> RunResult:
    """Run a user turn. Return complete message groups for use in a later turn."""
    history = list(messages)
    if not history or history[-1].role != "user" or any(message.role == "system" for message in history):
        raise ValueError("Provide conversation history ending in a user message")
    tool_set = research_tools(context) if tools is None else tuple(tools)
    by_name = {tool.name: tool for tool in tool_set}
    if len(by_name) != len(tool_set):
        raise ValueError("Tool names must be unique")
    system = Message("system", system_prompt if system_prompt is not None else research_prompt(context, tool_set))
    control = RunControl(monotonic() + limits.seconds, is_cancelled)
    model_count = tool_count = 0
    status: Status = "completed"
    reason = None

    def emit(kind, **data):
        if on_event is not None:
            on_event(AgentEvent(kind, data))

    emit("run_started", as_of=context.as_of.isoformat())
    try:
        while True:
            control.checkpoint()
            request_system = system
            request_tools = tool_set
            if tool_set and (model_count + 1 == limits.model_calls or tool_count == limits.tool_calls):
                request_system = Message(
                    "system",
                    system.content + "\nNo further tool calls are available in this turn. "
                    "Answer without calling tools, using the results already available. "
                    "State which requested steps are still pending.",
                )
                request_tools = ()
            emit("model_started", number=model_count + 1)
            control.checkpoint()
            model_count += 1
            reply = read_model_reply(model, (request_system, *history), request_tools, control, emit)
            emit("model_finished", finish_reason=reply.finish_reason, usage=reply.usage, message=asdict(reply.message))
            control.checkpoint()
            message = reply.message
            calls = message.tool_calls
            if reply.finish_reason == "stop" and not calls and message.content.strip():
                history.append(message)
                break
            if (reply.finish_reason != "tool_calls" or not calls
                    or any(not call.id or not call.name for call in calls)
                    or len({call.id for call in calls}) != len(calls)):
                raise ModelError("Model did not complete a usable reply")
            if model_count >= limits.model_calls:
                raise _RunStopped("budget_exhausted", "Model call budget exhausted")
            if tool_count + len(calls) > limits.tool_calls:
                raise _RunStopped("budget_exhausted", "Tool call budget exhausted")
            batch = [message]
            for call in calls:
                control.checkpoint()
                emit("tool_started", id=call.id, name=call.name, arguments=call.arguments)
                control.checkpoint()
                tool_count += 1
                output = _tool_result(by_name.get(call.name), call)
                try:
                    encoded = json.dumps(output, ensure_ascii=False, allow_nan=False)
                except (ValueError, TypeError, RecursionError):
                    output = {"ok": False, "error": {"code": "tool_failed", "message": "Invalid tool output"}}
                    encoded = json.dumps(output)
                batch.append(Message("tool", encoded, tool_call_id=call.id))
                emit("tool_finished", id=call.id, name=call.name, output=output)
                control.checkpoint()
            history.extend(batch)
    except _RunStopped as error:
        status, reason = error.status, str(error)
    except ModelError as error:
        status, reason = "failed", str(error)

    emit("run_finished", status=status, reason=reason, model_calls=model_count, tool_calls=tool_count)
    return RunResult(status, tuple(history), model_count, tool_count, reason)
