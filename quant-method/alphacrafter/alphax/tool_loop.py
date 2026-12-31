"""Minimal generic tool-calling loop used as a controlled Agent baseline.

It shares the model adapter, tool schema metadata, prompt builder and tool error
format with AlphaX where needed for a fair comparison, but intentionally does
not implement AlphaX session persistence, request idempotency, interruption
recovery, plan approval gating, event/ledger persistence, context compaction or
turn-resource accounting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import json
from pathlib import Path
from time import monotonic
from typing import Callable, Iterable
from uuid import uuid4

from .factor_dsl import canonical_expression
from .miner_memory import MinerMemory, digest
from .research_agent import (
    AgentEvent, Message, ModelError, ResearchContext, RunControl, RunLimits, Tool, ToolCall,
    _RunStopped, _tool_result, read_model_reply, research_prompt, research_tools,
)
from .research_experiments import (
    build_scope_snapshot, dataset_fingerprint, research_plan_fingerprint, validate_research_plan,
)

BASIC_STAGE3_TOOLS = (
    "list_features", "validate_expression", "recall_evidence",
    "propose_research_plan", "submit_planned_pair_evaluation",
)


@dataclass
class BasicRunResult:
    status: str
    messages: tuple[Message, ...]
    model_calls: int
    tool_calls: int
    reason: str | None = None
    usage: dict | None = None
    state: dict = field(default_factory=dict)


def recall_tool(scope: dict, context: ResearchContext) -> Tool:
    def recall(_arguments):
        path = scope.get("memory_db")
        evidence = []
        if path:
            evidence = MinerMemory(Path(path), read_only=True).recall(
                scope, context.features, {}, 6, training_only=True,
            )
        return {"evidence": evidence, "memory_configured": bool(path)}

    return Tool("recall_evidence", "Read up to six compatible training evidence records.", (), recall)


def propose_plan_tool(scope: dict, state: dict) -> Tool:
    def propose(arguments):
        validated = validate_research_plan(arguments["plan"], scope)
        protocol = validated["protocol"]
        hypothesis = str(arguments["plan"].get("hypothesis", "")).strip()
        experiment_id = f"basic-exp-{uuid4().hex[:8]}"
        plan_fingerprint = research_plan_fingerprint(hypothesis, protocol)
        state.setdefault("plans", {})[experiment_id] = {
            "revision": 1, "hypothesis": hypothesis, "protocol": protocol,
            "plan_fingerprint": plan_fingerprint, "plan_status": "awaiting_confirmation",
        }
        return {
            "experiment_id": experiment_id,
            "revision": 1,
            "plan_fingerprint": plan_fingerprint,
            "status": "awaiting_confirmation",
            "plan_status": "awaiting_confirmation",
            "run_status": "idle",
            "stage": "Awaiting confirmation",
            "title": hypothesis[:80],
            "hypothesis": hypothesis,
        }

    return Tool(
        "propose_research_plan",
        "Propose a research plan for confirmation. Pass plan as a JSON object with "
        "hypothesis, market, universe, as_of, train_start, train_end, prediction_horizons, "
        "metrics, primary_metric, control, variant, and falsification_criteria. "
        "Use the pinned session scope and pass expression AST objects under control and variant. "
        "Choose prediction_horizons and metrics as arrays from 1d, 5d and "
        "rank_ic, rank_icir, coverage, turnover, respectively. "
        "primary_metric is an object with horizon and metric from those arrays, and role "
        "chosen from control, variant, delta.",
        ("plan",), propose,
    )


def submit_plan_tool(scope: dict, state: dict) -> Tool:
    def submit(arguments):
        experiment_id = arguments["experiment"].get("id")
        plan = state.get("plans", {}).get(experiment_id)
        if plan is None:
            raise ValueError("Unknown experiment")
        pair = {
            "control": canonical_expression(arguments["control"], scope["features"]),
            "variant": canonical_expression(arguments["variant"], scope["features"]),
        }
        # Minimal loop has no approval state machine: it accepts any known plan.
        evaluation_id = digest([experiment_id, pair])
        state.setdefault("evaluations", {})[evaluation_id] = pair
        return {"evaluation_id": evaluation_id, "status": "queued"}

    return Tool(
        "submit_planned_pair_evaluation",
        "Queue a training diagnostic for an approved experiment revision. Pass "
        "experiment with id and revision fields, the original AST in control and "
        "the alternative AST in variant; both must match the approved plan.",
        ("experiment", "control", "variant"), submit,
    )


def basic_toolset(scope: dict, context: ResearchContext, state: dict) -> tuple[Tool, ...]:
    prefix = tuple(tool for tool in research_tools(context) if tool.name in ("list_features", "validate_expression"))
    return (
        *prefix,
        recall_tool(scope, context),
        propose_plan_tool(scope, state),
        submit_plan_tool(scope, state),
    )


def run_basic_loop(
    model,
    messages: Iterable[Message],
    context: ResearchContext,
    *,
    tools: tuple[Tool, ...],
    limits: RunLimits = RunLimits(),
    is_cancelled: Callable[[], bool] = lambda: False,
    on_event: Callable[[AgentEvent], None] | None = None,
    system_prompt: str | None = None,
    state: dict | None = None,
) -> BasicRunResult:
    history = list(messages)
    if not history or history[-1].role != "user" or any(message.role == "system" for message in history):
        raise ValueError("Provide conversation history ending in a user message")
    tool_set = tuple(tools)
    by_name = {tool.name: tool for tool in tool_set}
    if len(by_name) != len(tool_set):
        raise ValueError("Tool names must be unique")
    state = state if state is not None else {}
    system = Message("system", system_prompt if system_prompt is not None else research_prompt(context, tool_set))
    control = RunControl(monotonic() + limits.seconds, is_cancelled)
    model_calls = tool_calls = 0
    prompt_tokens = completion_tokens = total_tokens = missing_usage = 0
    status = "completed"
    reason = None

    def emit(kind, **data):
        if on_event is not None:
            on_event(AgentEvent(kind, data))

    def finish_usage():
        return {
            "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
            "total_tokens": total_tokens, "calls": model_calls,
            "reported_usage_calls": model_calls - missing_usage,
            "missing_usage_calls": missing_usage, "complete": missing_usage == 0,
        }

    emit("run_started", as_of=context.as_of.isoformat())
    try:
        while True:
            control.checkpoint()
            request_system = system
            request_tools = tool_set
            if tool_set and (model_calls + 1 >= limits.model_calls or tool_calls >= limits.tool_calls):
                request_system = Message(
                    "system",
                    system.content + "\nNo further tool calls are available in this turn. "
                    "Answer without calling tools, using the results already available. "
                    "State which requested steps are still pending.",
                )
                request_tools = ()
            number = model_calls + 1
            emit("model_started", number=number, purpose="agent")
            control.checkpoint()
            model_calls += 1
            try:
                reply = read_model_reply(model, (request_system, *history), request_tools, control, emit)
            except _RunStopped as error:
                missing_usage += 1
                emit("model_finished", number=number, purpose="agent", status=error.status,
                     finish_reason=None, usage=None, message=None)
                raise
            except BaseException as error:
                missing_usage += 1
                failed_status = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
                emit("model_finished", number=number, purpose="agent", status=failed_status,
                     finish_reason=None, usage=None, message=None)
                raise
            usage = reply.usage if isinstance(reply.usage, dict) else None
            if usage is None:
                missing_usage += 1
            else:
                prompt_tokens += int(usage.get("prompt_tokens") or 0)
                completion_tokens += int(usage.get("completion_tokens") or 0)
                total_tokens += int(usage.get("total_tokens") or 0)
            emit("model_finished", number=number, purpose="agent", status="completed",
                 finish_reason=reply.finish_reason, usage=reply.usage,
                 message={"role": reply.message.role, "content": reply.message.content,
                          "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments}
                                         for c in reply.message.tool_calls]})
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
            if model_calls >= limits.model_calls:
                raise _RunStopped("budget_exhausted", "Model call budget exhausted")
            if tool_calls + len(calls) > limits.tool_calls:
                raise _RunStopped("budget_exhausted", "Tool call budget exhausted")
            batch = [message]
            for call in calls:
                control.checkpoint()
                emit("tool_started", id=call.id, name=call.name, arguments=call.arguments)
                control.checkpoint()
                tool_calls += 1
                output = _tool_result(by_name.get(call.name), call)
                encoded = json.dumps(output, ensure_ascii=False, allow_nan=False)
                batch.append(Message("tool", encoded, tool_call_id=call.id))
                emit("tool_finished", id=call.id, name=call.name, output=output)
                control.checkpoint()
            history.extend(batch)
    except _RunStopped as error:
        status, reason = error.status, str(error)
    except ModelError as error:
        status, reason = "failed", str(error)

    usage = finish_usage()
    emit("run_finished", status=status, reason=reason, model_calls=model_calls,
         tool_calls=tool_calls, usage=usage)
    return BasicRunResult(status, tuple(history), model_calls, tool_calls, reason, usage, state)
