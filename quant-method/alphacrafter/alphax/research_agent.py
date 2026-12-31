"""Run one research turn with bounded model calls and factor DSL tools."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from time import monotonic
from typing import Callable, Iterable, Literal, Protocol

from .factor_dsl import EXPRESSION_OPS, expression_features, normalize_expression, parse_expression, render_expression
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
    tool_feedback: str = "structured"

    def __post_init__(self):
        if self.tool_feedback not in ("legacy", "structured"):
            raise ValueError("tool_feedback must be legacy or structured")


@dataclass(frozen=True)
class RunLimits:
    """Pre-call limits plus an optional post-response token guard.

    ``model_calls`` is the shared turn-level budget across agent inference and
    optional context compaction summaries. ``summary_model_calls`` is an
    explicit sub-budget carved out of that shared count. ``token_limit`` is a
    *post-response* cumulative guard on provider-reported usage: one response
    can overshoot the limit because usage is only known after the call returns;
    once exceeded or unverifiable, no further model call is started. Missing
    provider usage is never treated as zero tokens when a token limit is set.
    """

    model_calls: int = 4
    tool_calls: int = 6
    seconds: float = 60
    summary_model_calls: int = 1
    token_limit: int | None = None

    def __post_init__(self):
        if (type(self.model_calls) is not int or self.model_calls < 1
                or type(self.tool_calls) is not int or self.tool_calls < 0
                or type(self.summary_model_calls) is not int or self.summary_model_calls < 0
                or not 0 < self.seconds < float("inf")):
            raise ValueError("Expected positive model and time limits and nonnegative tool/summary limits")
        if self.summary_model_calls > self.model_calls:
            raise ValueError("summary_model_calls cannot exceed model_calls")
        if self.token_limit is not None and (type(self.token_limit) is not int or self.token_limit <= 0):
            raise ValueError("token_limit must be a positive integer or None")


@dataclass
class ModelCall:
    """One attempted provider request, recorded from start to terminal status."""

    number: int
    purpose: str
    status: str = "started"
    finish_reason: str | None = None
    usage: dict | None = None
    error: str | None = None
    total_tokens: int | None = None

    def as_dict(self) -> dict:
        return {
            "number": self.number,
            "purpose": self.purpose,
            "status": self.status,
            "finish_reason": self.finish_reason,
            "usage": self.usage,
            "error": self.error,
            "total_tokens": self.total_tokens,
        }


def _usage_tokens(usage: object) -> tuple[int, int, int] | None:
    if not isinstance(usage, dict):
        return None

    def integer(name: str):
        value = usage.get(name)
        return value if type(value) is int and value >= 0 else None

    prompt, completion, total = integer("prompt_tokens"), integer("completion_tokens"), integer("total_tokens")
    if prompt is None and completion is None and total is None:
        return None
    prompt = prompt or 0
    completion = completion or 0
    return prompt, completion, total if total is not None else prompt + completion


class TurnResources:
    """Single accounting/budget authority for every model request in a turn."""

    def __init__(self, limits: RunLimits, is_cancelled: Callable[[], bool] = lambda: False,
                 *, deadline: float | None = None):
        self.limits = limits
        self.is_cancelled = is_cancelled
        self.deadline = monotonic() + limits.seconds if deadline is None else deadline
        self.control = RunControl(self.deadline, is_cancelled)
        self.calls: list[ModelCall] = []
        self.tool_calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.usage_unavailable_calls = 0
        self.token_limit_exceeded = False
        self.token_budget_unverifiable = False

    @property
    def used_model_calls(self) -> int:
        return len(self.calls)

    def calls_for(self, purpose: str) -> int:
        return sum(call.purpose == purpose for call in self.calls)

    def calls_by_purpose(self) -> dict[str, int]:
        return dict(Counter(call.purpose for call in self.calls))

    def summary_block_reason(self) -> str | None:
        if self.limits.summary_model_calls <= 0:
            return "summary_model_budget_disabled"
        if self.calls_for("compaction_summary") >= self.limits.summary_model_calls:
            return "summary_model_call_budget_exhausted"
        if len(self.calls) >= self.limits.model_calls:
            return "model_call_budget_exhausted"
        if len(self.calls) + 1 >= self.limits.model_calls:
            return "final_answer_model_budget_reserved"
        if self.token_limit_exceeded:
            return "token_budget_exceeded"
        if self.limits.token_limit is not None and self.token_budget_unverifiable:
            return "token_budget_unverifiable"
        return None

    def begin_call(self, purpose: str) -> ModelCall:
        if purpose not in ("agent", "compaction_summary"):
            raise ValueError(f"Unknown model call purpose: {purpose}")
        self.control.checkpoint()
        if self.token_limit_exceeded:
            raise _RunStopped("budget_exhausted", "Token budget exceeded")
        if self.limits.token_limit is not None and self.token_budget_unverifiable:
            raise _RunStopped("budget_exhausted", "Token budget cannot be verified because model usage is unavailable")
        if len(self.calls) >= self.limits.model_calls:
            raise _RunStopped("budget_exhausted", "Model call budget exhausted")
        if purpose == "compaction_summary":
            if self.calls_for(purpose) >= self.limits.summary_model_calls:
                raise _RunStopped("budget_exhausted", "Summary model call budget exhausted")
            if len(self.calls) + 1 >= self.limits.model_calls:
                raise _RunStopped("budget_exhausted", "Final answer model call budget reserved")
        record = ModelCall(number=len(self.calls) + 1, purpose=purpose)
        self.calls.append(record)
        return record

    def finish_call(self, record: ModelCall, status: str, *, usage: dict | None = None,
                    finish_reason: str | None = None, error: str | None = None) -> None:
        record.status = status
        record.finish_reason = finish_reason
        record.usage = usage
        record.error = error
        if status != "completed":
            self.usage_unavailable_calls += 1
            return
        tokens = _usage_tokens(usage)
        if tokens is None:
            self.usage_unavailable_calls += 1
            if self.limits.token_limit is not None:
                self.token_budget_unverifiable = True
            return
        prompt, completion, total = tokens
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += total
        record.total_tokens = total
        if self.limits.token_limit is not None and self.total_tokens > self.limits.token_limit:
            self.token_limit_exceeded = True

    def post_call_stop(self) -> str | None:
        if self.limits.token_limit is None:
            return None
        if self.token_limit_exceeded:
            return "Token budget exceeded after model call"
        if self.token_budget_unverifiable:
            return "Token budget cannot be verified because model usage is unavailable"
        return None

    def usage_summary(self) -> dict:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "calls": len(self.calls),
            "reported_usage_calls": len(self.calls) - self.usage_unavailable_calls,
            "missing_usage_calls": self.usage_unavailable_calls,
            "complete": self.usage_unavailable_calls == 0,
            "token_limit": self.limits.token_limit,
            "token_limit_mode": "post_response_reported_usage",
            "token_limit_exceeded": self.token_limit_exceeded,
            "token_budget_unverifiable": self.token_budget_unverifiable,
        }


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
    usage: dict | None = None
    model_calls_by_purpose: dict | None = None

    @property
    def answer(self) -> str | None:
        return self.messages[-1].content if self.status == "completed" else None


class ToolExecutionError(ValueError):
    """A structured, bounded tool error that is safe to return to the model."""

    def __init__(self, message: str, *, code: str = "invalid_arguments", details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


FIELD_HINT_BYTES = 400


def validation_error_details(expression: object, available: Iterable[str], message: str) -> dict:
    """Return actionable but length-bounded feedback for invalid factor ASTs."""
    available = sorted(set(available))
    normalized = None
    if isinstance(expression, dict):
        try:
            normalized = normalize_expression(expression)
        except (ValueError, RecursionError):
            normalized = None
    used = expression_features(normalized) if isinstance(normalized, dict) else ()
    missing = sorted(set(used).difference(available))
    if not missing:
        return {"retryable": True, "hint": "Correct the expression AST and retry with validate_expression."}
    shown = []
    used_bytes = 0
    truncated = False
    for name in available:
        size = len(json.dumps(name, ensure_ascii=False).encode("utf-8")) + 2
        if used_bytes + size > FIELD_HINT_BYTES:
            truncated = True
            break
        shown.append(name)
        used_bytes += size
    hint = "Replace unavailable_features with names from available_fields."
    if truncated:
        hint += " Call list_features for the complete approved field list."
    return {
        "retryable": True,
        "unavailable_features": missing,
        "available_fields": shown,
        "available_fields_truncated": truncated,
        "hint": hint,
    }


def research_tools(context: ResearchContext) -> tuple[Tool, ...]:
    """Bind read-only tools to data selected by the caller for this turn."""
    features = frozenset(context.features)

    def list_features(_arguments):
        return {"as_of": context.as_of.isoformat(), "features": sorted(features)}

    def validate_expression(arguments):
        try:
            tree = parse_expression(arguments["expression"], features)
        except ValueError as error:
            if context.tool_feedback == "structured":
                raise ToolExecutionError(
                    str(error), code="invalid_arguments",
                    details=validation_error_details(arguments["expression"], features, str(error)),
                ) from None
            raise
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
    except ToolExecutionError as error:
        payload = {"code": error.code, "message": str(error)}
        payload.update(error.details)
        return {"ok": False, "error": payload}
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


def _emit_event(on_event: Callable[[AgentEvent], None] | None, kind: str, **data):
    if on_event is not None:
        on_event(AgentEvent(kind, data))


def invoke_model(
    resources: TurnResources,
    model: Model,
    messages: tuple[Message, ...],
    tools: tuple[Tool, ...],
    purpose: str,
    *,
    on_event: Callable[[AgentEvent], None] | None = None,
) -> ModelReply:
    """The single governed entry point for every provider request in a turn."""
    record = resources.begin_call(purpose)
    _emit_event(on_event, "model_started", number=record.number, purpose=purpose)

    def emit(kind, **data):
        _emit_event(on_event, kind, **data)

    try:
        reply = read_model_reply(model, messages, tools, resources.control, emit)
    except _RunStopped as error:
        resources.finish_call(record, error.status, error=str(error))
        _emit_event(on_event, "model_finished", number=record.number, purpose=purpose,
                    status=error.status, finish_reason=None, usage=None, message=None)
        raise
    except ModelError as error:
        resources.finish_call(record, "failed", error=str(error))
        _emit_event(on_event, "model_finished", number=record.number, purpose=purpose,
                    status="failed", finish_reason=None, usage=None, message=None)
        raise
    except BaseException as error:
        status = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
        resources.finish_call(record, status, error=type(error).__name__)
        _emit_event(on_event, "model_finished", number=record.number, purpose=purpose,
                    status=status, finish_reason=None, usage=None, message=None)
        raise
    resources.finish_call(record, "completed", usage=reply.usage, finish_reason=reply.finish_reason)
    _emit_event(on_event, "model_finished", number=record.number, purpose=purpose, status="completed",
                finish_reason=reply.finish_reason, usage=reply.usage, message=asdict(reply.message),
                usage_available=reply.usage is not None)
    stop_reason = resources.post_call_stop()
    if stop_reason is not None:
        raise _RunStopped("budget_exhausted", stop_reason)
    return reply


def run_agent(
    model: Model,
    messages: Iterable[Message],
    context: ResearchContext,
    *,
    tools: Iterable[Tool] | None = None,
    limits: RunLimits = RunLimits(),
    resources: TurnResources | None = None,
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
    if resources is not None and limits != RunLimits():
        raise ValueError("Provide either limits or resources, not both")
    if resources is None:
        resources = TurnResources(limits, is_cancelled)
    control = resources.control
    system = Message("system", system_prompt if system_prompt is not None else research_prompt(context, tool_set))
    status: Status = "completed"
    reason = None

    def emit(kind, **data):
        _emit_event(on_event, kind, **data)

    emit("run_started", as_of=context.as_of.isoformat())
    try:
        while True:
            control.checkpoint()
            request_system = system
            request_tools = tool_set
            if tool_set and (resources.used_model_calls + 1 >= resources.limits.model_calls
                             or resources.tool_calls >= resources.limits.tool_calls):
                request_system = Message(
                    "system",
                    system.content + "\nNo further tool calls are available in this turn. "
                    "Answer without calling tools, using the results already available. "
                    "State which requested steps are still pending.",
                )
                request_tools = ()
            reply = invoke_model(
                resources, model, (request_system, *history), request_tools, "agent", on_event=on_event,
            )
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
            if resources.used_model_calls >= resources.limits.model_calls:
                raise _RunStopped("budget_exhausted", "Model call budget exhausted")
            if resources.tool_calls + len(calls) > resources.limits.tool_calls:
                raise _RunStopped("budget_exhausted", "Tool call budget exhausted")
            batch = [message]
            for call in calls:
                control.checkpoint()
                emit("tool_started", id=call.id, name=call.name, arguments=call.arguments)
                control.checkpoint()
                resources.tool_calls += 1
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

    usage = resources.usage_summary()
    purposes = resources.calls_by_purpose()
    emit("run_finished", status=status, reason=reason, model_calls=resources.used_model_calls,
         tool_calls=resources.tool_calls, usage=usage, model_calls_by_purpose=purposes)
    return RunResult(status, tuple(history), resources.used_model_calls, resources.tool_calls, reason,
                     usage=usage, model_calls_by_purpose=purposes)
