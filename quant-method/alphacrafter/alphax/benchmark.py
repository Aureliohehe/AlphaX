"""Versioned, reproducible local benchmark harness for AlphaX.

The harness keeps three boundaries explicit:

* Mock-model tests use a deterministic scripted model and estimated token
  counts (UTF-8 bytes / 4). They never contact a provider.
* Live-model tests are opt-in, bounded by per-task call/tool/time limits, and
  record provider-reported usage when available. No cost is invented without
  explicit pricing arguments.
* All suites write raw JSONL/CSV rows, including failures and exceptions, and
  an aggregated summary with sample counts, means, medians and dispersion.
"""
from __future__ import annotations

import csv
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import sys
import tempfile
import time
import traceback
from uuid import uuid4

import numpy as np
import pandas as pd

from .agent_model import ChatCompletionsModel
from .checkpoint import publish_json
from .factor_dsl import evaluate_expression, parse_expression, render_expression
from .ledger import attempt as ledger_attempt, audit as ledger_audit, history as ledger_history, show as ledger_show
from .ledger_adapters import scoped_spec
from .miner_memory import digest as stable_digest
from .research_agent import (
    Message, ModelError, ModelReply, ResearchContext, RunLimits, TextDelta, ToolCall, run_agent,
)
from .research_context import SUMMARY_PROMPT
from .research_session import ResearchSessions

_ALPHACRAFTER = Path(__file__).resolve().parents[1]
if str(_ALPHACRAFTER) not in sys.path:
    sys.path.insert(0, str(_ALPHACRAFTER))

from research_pair import evaluate_pair, evaluate_validation_pairs, prepare_scope  # noqa: E402
from run_research_bench import run as run_research_bench  # noqa: E402
from sample_coverage import audit as coverage_audit  # noqa: E402
from sample_coverage import coverage_failure, population as coverage_population  # noqa: E402
from temporal import (  # noqa: E402
    TEMPORAL_POLICY_VERSION, active_factors_at, label_end_dates, load_timeline, purged_mask,
    read_calendar, snapshot_date, validate_previous_registry, write_snapshot,
)

BENCHMARK_VERSION = "alphax-system-benchmark-v1"
SCHEMA_VERSION = 1
TASK_SET_PATH = _ALPHACRAFTER / "benchmarks" / "tasks_v1.json"
DEFAULT_MODEL_NAME = "deepseek-chat"
ALL_MOCK_SUITES = ("agent_runtime", "session_reliability", "domain_constraints", "performance", "research_bench")
ALL_SUITES = (*ALL_MOCK_SUITES, "agent_live")
DEFAULT_LIMITS = {"model_calls": 4, "tool_calls": 6, "seconds": 10}


# ---------------------------------------------------------------------------
# Generic utilities


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sanitize(value: object) -> object:
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (set, frozenset)):
        return sorted(_sanitize(item) for item in value)
    if isinstance(value, Path):
        return str(value)
    return value


def _as_float(value: object):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float, np.integer, np.floating)):
        number = float(value)
        return number if math.isfinite(number) else None
    return None


def describe_values(values) -> dict:
    numbers = [number for value in values if (number := _as_float(value)) is not None]
    if not numbers:
        return {"n": 0, "mean": None, "median": None, "stdev": None, "min": None, "max": None, "p95": None}
    return {
        "n": len(numbers),
        "mean": float(sum(numbers) / len(numbers)),
        "median": float(statistics.median(numbers)),
        "stdev": float(statistics.stdev(numbers)) if len(numbers) > 1 else None,
        "min": float(min(numbers)),
        "max": float(max(numbers)),
        "p95": float(np.percentile(numbers, 95)),
    }


def _success_rate(rows) -> float | None:
    values = [bool(row["success"]) for row in rows if row.get("success") is not None]
    return sum(values) / len(values) if values else None


def _repo_commit() -> str | None:
    from .experiment import git_commit

    return git_commit(_ALPHACRAFTER.parents[1])


def _dirty_hint() -> bool:
    # Avoid importing git status logic twice; the code-version snapshot already
    # records dirty state when plans are created. Keep this metadata minimal.
    return True


@contextmanager
def _temporary_env(**values):
    previous = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def load_task_set(path: Path | None = None) -> tuple[dict, str]:
    path = Path(path) if path is not None else TASK_SET_PATH
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    tasks = json.loads(raw.decode("utf-8"))
    if tasks.get("task_set_version") != "alphax-system-benchmark-tasks-v1":
        raise ValueError("Unsupported benchmark task set version")
    return tasks, sha


# ---------------------------------------------------------------------------
# Mock model and token accounting


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text.encode("utf-8")) / 4))


def _prompt_tokens_estimate(messages, tools) -> int:
    payload = {
        "messages": [
            {
                "role": message.role,
                "content": message.content,
                "tool_call_id": message.tool_call_id,
                "tool_calls": [
                    {"id": call.id, "name": call.name, "arguments": call.arguments}
                    for call in message.tool_calls
                ],
            }
            for message in messages
        ],
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": list(tool.object_parameters),
            }
            for tool in tools
        ],
    }
    return _estimate_tokens(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


class ScriptedModel:
    """Deterministic model with synthetic byte-based token accounting."""

    kind = "mock"
    name = "scripted-estimated-usage-v1"

    def __init__(self, behavior):
        self.behavior = behavior
        self.calls = []
        self._prompt_tokens = 0

    def __call__(self, messages, tools, control):
        index = len(self.calls)
        self.calls.append({"messages": tuple(messages), "tools": tuple(tool.name for tool in tools)})
        self._prompt_tokens = _prompt_tokens_estimate(messages, tools)
        yield from self.behavior(self, index, messages, tools, control)

    def reply(self, content="", calls=(), finish_reason=None):
        tool_calls = tuple(ToolCall(identifier, name, arguments) for identifier, name, arguments in calls)
        if finish_reason is None:
            finish_reason = "tool_calls" if tool_calls else "stop"
        completion_text = content + "".join(name + arguments for _, name, arguments in calls)
        completion_tokens = _estimate_tokens(completion_text)
        usage = {
            "prompt_tokens": self._prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": self._prompt_tokens + completion_tokens,
        }
        return ModelReply(Message("assistant", content, tool_calls), finish_reason, usage)


class MeteredModel:
    """Wrap a model to count adapter calls, requests and reported/estimated usage."""

    def __init__(self, inner, capture_requests=True):
        self.inner = inner
        self.kind = getattr(inner, "kind", "unknown")
        self.name = getattr(inner, "name", getattr(inner, "model", "unknown"))
        self.capture_requests = capture_requests
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.missing_usage_calls = 0
        self.requests = []
        self.replies = []

    def __call__(self, messages, tools, control):
        self.calls += 1
        if self.capture_requests:
            self.requests.append({"messages": tuple(messages), "tools": tuple(tool.name for tool in tools)})
        stream = iter(self.inner(messages, tools, control))
        reply_seen = False
        usage_accounted = False
        try:
            for event in stream:
                if isinstance(event, ModelReply):
                    reply_seen = True
                    self.replies.append(event)
                    if event.usage is None:
                        self.missing_usage_calls += 1
                        usage_accounted = True
                    else:
                        self.prompt_tokens += int(event.usage.get("prompt_tokens") or 0)
                        self.completion_tokens += int(event.usage.get("completion_tokens") or 0)
                        usage_accounted = True
                yield event
        finally:
            if not usage_accounted and not reply_seen:
                # The stream failed or was cancelled before a final reply; no
                # provider usage was reported for this call.
                self.missing_usage_calls += 1
            close = getattr(stream, "close", None)
            if close is not None:
                close()

    @property
    def complete_usage(self) -> bool:
        return self.missing_usage_calls == 0

    @property
    def total_tokens(self):
        return self.prompt_tokens + self.completion_tokens if self.complete_usage else None


# ---------------------------------------------------------------------------
# Agent scenarios


VALID_EXPR = {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 5}}
INVALID_EXPR = {"op": "ts_std", "feature": "future_return", "window": 20}


def _calls(*items):
    return [(identifier, name, json.dumps(arguments, ensure_ascii=False)) for identifier, name, arguments in items]


def _scenario_behavior(scenario: str, features: tuple[str, ...]):
    def behavior(model: ScriptedModel, index: int, messages, tools, control):
        if scenario == "direct_answer":
            yield model.reply("ready")
        elif scenario == "list_features_then_answer":
            if index == 0:
                yield model.reply(calls=_calls(("call-list", "list_features", {})))
            else:
                yield model.reply("return_5d is available for research.")
        elif scenario == "invalid_then_repair":
            if index == 0:
                yield model.reply(calls=_calls(("call-invalid", "validate_expression", {"expression": INVALID_EXPR})))
            elif index == 1:
                yield model.reply(calls=_calls(("call-valid", "validate_expression", {"expression": VALID_EXPR})))
            else:
                yield model.reply("validated expression")
        elif scenario == "unknown_tool_then_answer":
            if index == 0:
                yield model.reply(calls=_calls(("call-unknown", "not_a_tool", {})))
            elif index == 1:
                yield model.reply(calls=_calls(("call-list", "list_features", {})))
            else:
                yield model.reply("recovered after tool error")
        elif scenario == "malformed_then_repair":
            if index == 0:
                yield model.reply(calls=[("call-bad-json", "validate_expression", "{broken")])
            elif index == 1:
                yield model.reply(calls=_calls(("call-valid", "validate_expression", {"expression": VALID_EXPR})))
            else:
                yield model.reply("fixed malformed arguments")
        elif scenario == "duplicate_tool_calls":
            if index < 2:
                yield model.reply(calls=_calls((f"call-list-{index}", "list_features", {})))
            else:
                yield model.reply("done with duplicate calls")
        elif scenario == "batch_two_tools":
            if index == 0:
                yield model.reply(calls=_calls(
                    ("call-list", "list_features", {}),
                    ("call-valid", "validate_expression", {"expression": VALID_EXPR}),
                ))
            else:
                yield model.reply("batch complete")
        elif scenario == "too_many_tools":
            if index == 0:
                yield model.reply(calls=_calls(
                    ("call-one", "list_features", {}),
                    ("call-two", "list_features", {}),
                ))
            else:
                yield model.reply("should not be reached")
        elif scenario == "stubborn_tool_loop":
            yield model.reply(calls=_calls((f"call-{index}", "list_features", {})))
        elif scenario == "respect_no_tools":
            if not tools:
                yield model.reply("final call without tools")
            else:
                yield model.reply(calls=_calls((f"call-{index}", "list_features", {})))
        elif scenario == "provider_failure":
            raise ModelError("Model endpoint returned HTTP 503")
        elif scenario == "timeout":
            control.idle_timeout()
        elif scenario == "cancel":
            yield TextDelta("partial")
            yield model.reply("late reply")
        else:
            raise ValueError(f"Unknown mock agent scenario: {scenario}")
    return behavior


def _event_kind(event) -> str:
    return event.kind if hasattr(event, "kind") else event["kind"]


def _event_data(event) -> dict:
    return event.data if hasattr(event, "data") else event["data"]


def _event_summary(events) -> dict:
    started = []
    finished = []
    reported_prompt = reported_completion = reported_total = 0
    missing_event_usage = 0
    reported_model_calls = 0
    seen_error = False
    success_after_error = False
    for event in events:
        kind = _event_kind(event)
        data = _event_data(event)
        if kind == "model_finished":
            reported_model_calls += 1
            usage = data.get("usage")
            if isinstance(usage, dict):
                reported_prompt += int(usage.get("prompt_tokens") or 0)
                reported_completion += int(usage.get("completion_tokens") or 0)
                reported_total += int(usage.get("total_tokens") or 0)
            else:
                missing_event_usage += 1
        elif kind == "tool_started":
            started.append((data.get("id"), data.get("name"), data.get("arguments")))
        elif kind == "tool_finished":
            output = data.get("output") if isinstance(data.get("output"), dict) else {}
            ok = output.get("ok") is True
            if not ok:
                seen_error = True
            elif seen_error:
                success_after_error = True
            error = output.get("error") if isinstance(output.get("error"), dict) else {}
            finished.append({"id": data.get("id"), "name": data.get("name"), "ok": ok,
                             "error_code": error.get("code")})
    total_tools = len(finished)
    errors = sum(1 for item in finished if not item["ok"])
    error_codes = Counter(item["error_code"] for item in finished if item["error_code"])
    seen_keys = set()
    duplicates = 0
    for _, name, arguments in started:
        key = (name, arguments)
        if key in seen_keys:
            duplicates += 1
        else:
            seen_keys.add(key)
    return {
        "tool_started": started,
        "tool_finished": finished,
        "tool_calls": total_tools,
        "tool_errors": errors,
        "tool_ok": total_tools - errors,
        "tool_error_rate": errors / total_tools if total_tools else None,
        "tool_success_rate": (total_tools - errors) / total_tools if total_tools else None,
        "duplicate_tool_calls": duplicates,
        "duplicate_tool_call_rate": duplicates / total_tools if total_tools else None,
        "error_codes": dict(error_codes),
        "seen_error": seen_error,
        "success_after_error": success_after_error,
        "reported_model_calls": reported_model_calls,
        "reported_prompt_tokens": reported_prompt if not missing_event_usage else None,
        "reported_completion_tokens": reported_completion if not missing_event_usage else None,
        "reported_total_tokens": reported_total if not missing_event_usage else None,
        "missing_event_usage": missing_event_usage,
    }


def _run_agent_case(task: dict, tasks_set: dict, model_kind: str = "mock") -> dict:
    context_spec = tasks_set["agent"]["context"]
    context = ResearchContext(
        date.fromisoformat(context_spec["as_of"]),
        tuple(context_spec["features"]),
        context_spec.get("instructions", ""),
    )
    limits = task.get("limits") or tasks_set["agent"]["default_limits"]
    limits_obj = RunLimits(model_calls=limits["model_calls"], tool_calls=limits["tool_calls"], seconds=limits["seconds"])
    events = []
    cancelled = {"flag": False}
    scenario = task["scenario"]

    def on_event(event):
        events.append(event)
        if scenario == "cancel" and _event_kind(event) == "text_delta":
            cancelled["flag"] = True

    if model_kind == "mock":
        scripted = ScriptedModel(_scenario_behavior(scenario, tuple(context.features)))
        model = MeteredModel(scripted)
    else:
        model = _live_model()
        model = MeteredModel(model)
    result = run_agent(
        model,
        (Message("user", task["prompt"]),),
        context,
        limits=limits_obj,
        is_cancelled=lambda: cancelled["flag"] if scenario == "cancel" else False,
        on_event=on_event,
    )
    summary = _event_summary(events)
    answer = result.answer or ""
    expected_status = task["expected_status"]
    status_ok = result.status == expected_status
    answer_ok = all(text.lower() in answer.lower() for text in task.get("answer_contains", []))
    tool_health_ok = True
    if task.get("category") == "normal":
        tool_health_ok = summary["tool_errors"] == 0
    recovery_ok = True
    if task.get("require_tool_recovery"):
        recovery_ok = summary["seen_error"] and summary["success_after_error"]
    success = bool(status_ok and answer_ok and tool_health_ok and recovery_ok)

    total_tokens = model.total_tokens
    metrics = {
        "model_calls": result.model_calls,
        "tool_calls": result.tool_calls,
        "successful_tool_calls": summary["tool_ok"],
        "adapter_model_calls": model.calls,
        "total_tokens": total_tokens,
        "prompt_tokens": model.prompt_tokens if model.complete_usage else None,
        "completion_tokens": model.completion_tokens if model.complete_usage else None,
        "tokens_per_successful_tool": (
            total_tokens / summary["tool_ok"] if total_tokens is not None and summary["tool_ok"] > 0 else None
        ),
        "tool_success_rate": summary["tool_success_rate"],
        "tool_error_rate": summary["tool_error_rate"],
        "duplicate_tool_calls": summary["duplicate_tool_calls"],
        "duplicate_tool_call_rate": summary["duplicate_tool_call_rate"],
        "missing_usage_calls": model.missing_usage_calls,
    }
    if model_kind == "live" and model.complete_usage:
        pricing = task.get("_pricing")
        if pricing and pricing.get("input") is not None and pricing.get("output") is not None:
            metrics["cost_usd"] = (
                model.prompt_tokens * pricing["input"] / 1_000_000
                + model.completion_tokens * pricing["output"] / 1_000_000
            )
    details = {
        "scenario": scenario,
        "expected_status": expected_status,
        "runtime_status": result.status,
        "reason": result.reason,
        "answer_preview": answer[:240],
        "model_kind": model_kind,
        "usage_basis": "utf8_bytes_over_4_estimate" if model_kind == "mock" else "provider_reported_or_null",
        "error_codes": summary["error_codes"],
        "require_tool_recovery": bool(task.get("require_tool_recovery")),
        "recovery_observed": bool(summary["seen_error"] and summary["success_after_error"]),
    }
    return {"success": success, "metrics": metrics, "details": details}


def _live_model() -> ChatCompletionsModel:
    name = os.environ.get("ALPHAX_BENCH_MODEL", DEFAULT_MODEL_NAME)
    base_url = os.environ.get("ALPHAX_BENCH_BASE_URL", "")
    if base_url:
        key = os.environ.get("ALPHAX_LLM_API_KEY", "")
        if not key:
            raise ValueError("Live benchmark requires ALPHAX_LLM_API_KEY for the configured base URL")
        model = ChatCompletionsModel(name, base_url, key)
    else:
        key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not key:
            raise ValueError("Live benchmark requires DEEPSEEK_API_KEY (or ALPHAX_BENCH_BASE_URL + ALPHAX_LLM_API_KEY)")
        model = ChatCompletionsModel.deepseek(name, key)
    return model


def _run_agent_suite(tasks_set: dict, mode: str, repeats: int, seed: int, run_state: dict):
    rows = []
    agent = tasks_set["agent"]
    for task in agent["tasks"]:
        for repeat in range(repeats):
            row = _run_case(
                suite="agent_runtime",
                case_id=f"agent/{task['id']}",
                tags=["agent_runtime", task.get("category", "normal")],
                repeat=repeat,
                seed=seed,
                model_kind="mock",
                func=lambda task=task: _run_agent_case(task, tasks_set, "mock"),
            )
            rows.append(row)
    sweep = agent.get("budget_sweep")
    if sweep:
        for limit in sweep["model_call_limits"]:
            task = {
                "id": f"budget_sweep_model_calls_{limit}",
                "scenario": sweep["scenario"],
                "prompt": "Budget sweep: ignore removed tools and keep requesting tools.",
                "category": "budget",
                "limits": {"model_calls": limit, "tool_calls": sweep["tool_calls"], "seconds": 5},
                "expected_status": sweep["expected_status"],
            }
            for repeat in range(repeats):
                def execute(limit=limit, task=task):
                    result = _run_agent_case(task, tasks_set, "mock")
                    result["metrics"]["model_call_limit"] = limit
                    result["metrics"]["observed_model_calls"] = result["metrics"]["model_calls"]
                    return result
                rows.append(_run_case(
                    suite="agent_runtime",
                    case_id=f"budget_sweep/model_calls={limit}",
                    tags=["agent_runtime", "budget_sweep"],
                    repeat=repeat,
                    seed=seed,
                    model_kind="mock",
                    func=execute,
                ))
    return rows


def _run_live_suite(tasks_set: dict, mode: str, repeats: int, seed: int, run_state: dict):
    rows = []
    pricing = run_state.get("pricing") or {}
    for task in tasks_set["agent"].get("live_tasks", []):
        for repeat in range(repeats):
            task_with_pricing = dict(task) | {"_pricing": pricing}
            rows.append(_run_case(
                suite="agent_live",
                case_id=f"live_agent/{task['id']}",
                tags=["agent_live", "live_model", "normal"],
                repeat=repeat,
                seed=seed,
                model_kind="live",
                func=lambda task=task_with_pricing: _run_live_agent_case(task, tasks_set),
            ))
    return rows


def _run_live_agent_case(task: dict, tasks_set: dict) -> dict:
    context_spec = tasks_set["agent"]["context"]
    context = ResearchContext(
        date.fromisoformat(context_spec["as_of"]),
        tuple(context_spec["features"]),
        context_spec.get("instructions", ""),
    )
    limits = task.get("limits") or tasks_set["agent"]["default_limits"]
    limits_obj = RunLimits(model_calls=limits["model_calls"], tool_calls=limits["tool_calls"], seconds=limits["seconds"])
    events = []
    model = MeteredModel(_live_model())
    result = run_agent(
        model,
        (Message("user", task["prompt"]),),
        context,
        limits=limits_obj,
        on_event=events.append,
    )
    summary = _event_summary(events)
    answer = (result.answer or "").lower()
    required = task.get("required_tools", [])
    completed_names = {item["name"] for item in summary["tool_finished"] if item["ok"]}
    required_ok = all(name in completed_names for name in required)
    answer_ok = any(text.lower() in answer for text in task.get("answer_any", [])) or not task.get("answer_any")
    recovery_ok = True
    if task.get("require_error_then_success"):
        recovery_ok = summary["seen_error"] and summary["success_after_error"]
    success = bool(result.status == "completed" and required_ok and answer_ok and recovery_ok)
    total_tokens = model.total_tokens
    metrics = {
        "model_calls": result.model_calls,
        "tool_calls": result.tool_calls,
        "successful_tool_calls": summary["tool_ok"],
        "adapter_model_calls": model.calls,
        "total_tokens": total_tokens,
        "prompt_tokens": model.prompt_tokens if model.complete_usage else None,
        "completion_tokens": model.completion_tokens if model.complete_usage else None,
        "tokens_per_successful_tool": (
            total_tokens / summary["tool_ok"] if total_tokens is not None and summary["tool_ok"] > 0 else None
        ),
        "tool_success_rate": summary["tool_success_rate"],
        "tool_error_rate": summary["tool_error_rate"],
        "duplicate_tool_call_rate": summary["duplicate_tool_call_rate"],
        "missing_usage_calls": model.missing_usage_calls,
    }
    pricing = task.get("_pricing") or {}
    if model.complete_usage and pricing.get("input") is not None and pricing.get("output") is not None:
        metrics["cost_usd"] = (
            model.prompt_tokens * pricing["input"] / 1_000_000
            + model.completion_tokens * pricing["output"] / 1_000_000
        )
    return {
        "success": success,
        "metrics": metrics,
        "details": {
            "runtime_status": result.status,
            "reason": result.reason,
            "answer_preview": (result.answer or "")[:240],
            "required_tools": required,
            "required_tools_ok": required_ok,
            "answer_ok": answer_ok,
            "recovery_ok": recovery_ok,
            "usage_basis": "provider_reported_or_null",
            "missing_usage_calls": model.missing_usage_calls,
        },
    }


# ---------------------------------------------------------------------------
# Synthetic datasets and session fixtures


def make_panel(days: int, assets: int, seed: int, kind: str) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    dates = pd.bdate_range("2022-01-03", periods=days)
    rng = np.random.default_rng(seed)
    n = days * assets
    if kind == "pair":
        ret5 = rng.normal(0, 0.02, size=n)
        vol20 = np.abs(rng.normal(0, 0.02, size=n)) + 0.005
        base = rng.normal(size=n)
        features = {"return_5d": ret5, "volatility_20d": vol20, "base_signal": base}
        target = 0.01 * base + 0.004 * ret5 + 0.003 * rng.normal(size=n)
        target5 = 0.008 * ret5 + 0.004 * vol20 + 0.004 * rng.normal(size=n)
    elif kind == "performance":
        ret5 = rng.normal(0, 0.02, size=n)
        vol20 = np.abs(rng.normal(0, 0.02, size=n)) + 0.005
        base = rng.normal(size=n)
        features = {"ret5": ret5, "vol20": vol20, "base": base}
        target = 0.01 * ret5 + 0.004 * base + 0.003 * rng.normal(size=n)
        target5 = 0.006 * ret5 + 0.004 * vol20 + 0.004 * rng.normal(size=n)
    elif kind == "research_bench":
        signal = rng.normal(size=n)
        noise = rng.normal(size=n)
        base = rng.normal(size=n)
        features = {"signal_x": signal, "noise_x": noise, "base_x": base}
        target = (signal + noise * 0.3) * 0.01
        target5 = signal * 0.01
    else:
        raise ValueError(f"Unknown synthetic dataset kind: {kind}")
    label_end_1d = np.repeat(pd.Series(dates).shift(-1).to_numpy(), assets)
    label_end_5d = np.repeat(pd.Series(dates).shift(-5).to_numpy(), assets)
    frame = pd.DataFrame({
        "date": np.repeat(dates, assets),
        "ticker": np.tile([f"S{i:02d}" for i in range(assets)], days),
        **features,
        "target_open_close": target,
        "target_open_close_5d": target5,
        "label_end_1d": label_end_1d,
        "label_end_5d": label_end_5d,
    })
    frame.loc[frame["label_end_1d"].isna(), "target_open_close"] = np.nan
    frame.loc[frame["label_end_5d"].isna(), "target_open_close_5d"] = np.nan
    return frame, dates


def write_dataset(root: Path, frame: pd.DataFrame, dates: pd.DatetimeIndex) -> dict:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    panel = root / "panel.csv"
    calendar = root / "calendar.csv"
    frame.to_csv(panel, index=False)
    pd.DataFrame({"date": dates}).to_csv(calendar, index=False)
    return {
        "panel_sha256": _sha256_file(panel),
        "calendar_sha256": _sha256_file(calendar),
        "days": len(dates),
        "assets": int(frame.groupby("date").size().iloc[0]),
        "rows": int(len(frame)),
    }


def scope_config(dates: pd.DatetimeIndex, train_end_index: int, universe: str = "benchmark-fixture") -> dict:
    days = dates.strftime("%Y-%m-%d")
    return {
        "market": "us",
        "universe": universe,
        "panel": "panel.csv",
        "calendar": "calendar.csv",
        "train_start": days[0],
        "train_end": days[train_end_index],
        "as_of": days[train_end_index],
    }


def plan_payload(scope_cfg: dict, session_spec: dict) -> dict:
    template = dict(session_spec["plan"])
    template.update({
        "market": scope_cfg["market"],
        "universe": scope_cfg["universe"],
        "as_of": scope_cfg["as_of"],
        "train_start": scope_cfg["train_start"],
        "train_end": scope_cfg["train_end"],
        "control": session_spec["pair"]["control"],
        "variant": session_spec["pair"]["variant"],
    })
    return template


def _metered_behavior(behavior):
    return MeteredModel(ScriptedModel(behavior))


def _answer_behavior(text: str, capture=None):
    def behavior(model, index, messages, tools, control):
        if capture is not None:
            capture.append({"messages": tuple(messages), "tools": tuple(tool.name for tool in tools)})
        yield model.reply(text)
    return behavior


def _collect_until_compaction_behavior(answer_text: str, counter: dict):
    def behavior(model, index, messages, tools, control):
        if messages and messages[0].role == "system" and messages[0].content == SUMMARY_PROMPT:
            counter["summary_calls"] = counter.get("summary_calls", 0) + 1
            summary = {
                "objective": "Benchmark compaction persistence",
                "constraints": "Keep training-only evidence",
                "decisions": "Continue after summary",
                "open_questions": "None",
            }
            yield model.reply(json.dumps(summary))
        else:
            counter["answer_calls"] = counter.get("answer_calls", 0) + 1
            yield model.reply(answer_text)
    return behavior


def _create_plan(sessions: ResearchSessions, session_id: str, scope_cfg: dict, session_spec: dict) -> dict:
    return sessions.create_research_plan(session_id, plan_payload(scope_cfg, session_spec))


def _approve(sessions: ResearchSessions, experiment: dict) -> dict:
    return sessions.approve_plan(experiment["id"], experiment["active_revision"])


def _submit_planned_via_tool(sessions: ResearchSessions, session_id: str, experiment: dict, pair: dict,
                             request_id: str, prompt: str = "Submit the planned paired evaluation."):
    arguments = {
        "experiment": {"id": experiment["id"], "revision": experiment["active_revision"]},
        "control": pair["control"],
        "variant": pair["variant"],
    }

    def behavior(model, index, messages, tools, control):
        if index == 0:
            yield model.reply(calls=_calls(("call-submit", "submit_planned_pair_evaluation", arguments)))
        else:
            yield model.reply("submitted")

    events = []
    model = _metered_behavior(behavior)
    turn = sessions.send(session_id, request_id, prompt, model=model, on_event=events.append)
    outputs = [_event_data(event).get("output") for event in events if _event_kind(event) == "tool_finished"]
    output = outputs[-1] if outputs else {}
    return turn, output, model, events


def _create_session(store_root: Path, scope_cfg: dict, data_root: Path) -> tuple[ResearchSessions, dict, str]:
    sessions = ResearchSessions(store_root)
    scope = prepare_scope(scope_cfg, data_root)
    session_id = sessions.create(scope, {"name": "benchmark-mock", "base_url": ""})
    return sessions, scope, session_id


def _submission_id_from_output(output: dict):
    if not output.get("ok"):
        return None
    result = output.get("result")
    return result.get("evaluation_id") if isinstance(result, dict) else None


def _run_session_scenario(scenario: str, data_root: Path, scope_cfg: dict, session_spec: dict) -> dict:
    case_dir = Path(tempfile.mkdtemp(prefix=f"alphax-bench-{scenario}-"))
    try:
        sessions, scope, session_id = _create_session(case_dir / "store-a", scope_cfg, data_root)
        pair = session_spec["pair"]
        metrics = {}
        details = {}

        if scenario == "persistence_restart":
            events = []
            model = _metered_behavior(_answer_behavior("persisted"))
            turn = sessions.send(session_id, "persist-1", "Persist a reply.", model=model, on_event=events.append)
            before = sessions.show(session_id)
            restarted = ResearchSessions(case_dir / "store-a")
            after = restarted.show(session_id)
            success = (
                turn["status"] == "completed"
                and before["turns"] == after["turns"]
                and len(after["turns"]) == 1
                and after["turns"][0]["answer"] == "persisted"
            )
            metrics.update({"reported_model_calls": model.calls, "persisted_turns": len(after["turns"])})
            details.update({"turn_status": turn["status"], "answer": turn["answer"]})
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "idempotent_request":
            model = _metered_behavior(_answer_behavior("once"))
            first = sessions.send(session_id, "idem-1", "Same request.", model=model)
            model_dup = _metered_behavior(_answer_behavior("twice"))
            second = sessions.send(session_id, "idem-1", "Same request.", model=model_dup)
            conflict_rejected = False
            try:
                sessions.send(session_id, "idem-1", "Different request.", model=model_dup)
            except ValueError as error:
                conflict_rejected = "different user input" in str(error)
            shown = sessions.show(session_id)
            success = (
                first["status"] == "completed"
                and second["id"] == first["id"]
                and second["answer"] == "once"
                and model_dup.calls == 0
                and conflict_rejected
                and len(shown["turns"]) == 1
            )
            metrics.update({"turns_created": len(shown["turns"]), "duplicate_model_calls": model_dup.calls,
                            "conflict_rejected": int(conflict_rejected)})
            return {"success": success, "metrics": metrics, "details": {"first_id": first["id"], "second_id": second["id"]}}

        if scenario == "branch_isolation":
            model_a = _metered_behavior(_answer_behavior("main reply 1"))
            sessions.send(session_id, "main-1", "main prompt 1", model=model_a)
            model_b = _metered_behavior(_answer_behavior("main reply 2"))
            sessions.send(session_id, "main-2", "main prompt 2", model=model_b)
            shown = sessions.show(session_id)
            root_turn = shown["turns"][0]["id"]
            branch = sessions.fork(session_id, "main", root_turn, "alternate")
            captured = []
            model_c = _metered_behavior(_answer_behavior("branch reply", capture=captured))
            sessions.send(session_id, "branch-1", "branch prompt", branch_id=branch["id"], model=model_c)
            main_after = sessions.show(session_id, "main")
            branch_after = sessions.show(session_id, branch["id"])
            reopened = ResearchSessions(case_dir / "store-a").show(session_id, branch["id"])
            main_contents = [message.content for request in captured for message in request["messages"]]
            leaked = any("main prompt 2" in content for content in main_contents)
            success = (
                [turn["answer"] for turn in main_after["turns"]] == ["main reply 1", "main reply 2"]
                and [turn["answer"] for turn in branch_after["turns"]] == ["main reply 1", "branch reply"]
                and not leaked
                and reopened["turns"] == branch_after["turns"]
            )
            metrics.update({"main_turns": len(main_after["turns"]), "branch_turns": len(branch_after["turns"]),
                            "context_leak": int(leaked)})
            details.update({"branch_id": branch["id"], "captured_context_last": main_contents[-1] if main_contents else None})
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "interrupted_turn_recovery":
            def interrupt_behavior(model, index, messages, tools, control):
                if index == 0:
                    yield model.reply(calls=_calls(("call-list", "list_features", {})))
                else:
                    raise KeyboardInterrupt()
            model = _metered_behavior(interrupt_behavior)
            interrupted = sessions.send(session_id, "interrupt-1", "Interrupt this turn.", model=model)
            restarted = ResearchSessions(case_dir / "store-a")
            shown = restarted.show(session_id)
            interrupted_events = restarted.turn_events(session_id, "interrupt-1")
            followup = restarted.send(
                session_id, "interrupt-follow", "Follow up after interruption.",
                model=_metered_behavior(_answer_behavior("recovered")),
            )
            after = restarted.show(session_id)
            success = (
                interrupted["status"] == "interrupted"
                and shown["turns"][0]["status"] == "interrupted"
                and any(event["kind"] == "run_finished" and event["data"].get("status") == "interrupted"
                        for event in interrupted_events)
                and followup["status"] == "completed"
                and followup["answer"] == "recovered"
                and not restarted.has_running_turn(session_id)
                and len(after["turns"]) == 2
            )
            metrics.update({"interrupted_turns": 1, "completed_after_recovery": int(followup["status"] == "completed"),
                            "remaining_running_turns": int(restarted.has_running_turn(session_id))})
            details.update({"first_status": interrupted["status"], "followup_status": followup["status"]})
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "evaluation_interrupt_retry":
            experiment = _create_plan(sessions, session_id, scope_cfg, session_spec)
            sessions.approve_plan(experiment["id"], experiment["active_revision"])
            _, output, _, _ = _submit_planned_via_tool(sessions, session_id, experiment, pair, "queue-1")
            evaluation_id = _submission_id_from_output(output)
            if evaluation_id is None:
                return {"success": False, "metrics": {}, "details": {"submission_output": output}}
            interrupted = False
            def die(_scope, _pair):
                raise KeyboardInterrupt()
            try:
                sessions.evaluate(session_id, evaluation_id, die)
            except KeyboardInterrupt:
                interrupted = True
            restarted = ResearchSessions(case_dir / "store-a")
            abandoned = restarted.get_evaluation(session_id, evaluation_id)
            finished = restarted.evaluate(session_id, evaluation_id, evaluate_pair)
            direct = evaluate_pair(scope, pair)
            result_matches = finished.get("result", {}).get("horizons") == direct.get("horizons")
            success = (
                interrupted
                and abandoned["status"] == "interrupted"
                and abandoned["result"] is None
                and finished["status"] == "completed"
                and finished["attempts"] == 2
                and result_matches
            )
            metrics.update({"attempts": finished.get("attempts", 0), "interrupted": int(abandoned["status"] == "interrupted"),
                            "result_matches_direct": int(result_matches)})
            details.update({"evaluation_id": evaluation_id, "abandoned_status": abandoned["status"],
                            "finished_status": finished["status"]})
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "research_task_end_to_end":
            payload = plan_payload(scope_cfg, session_spec)

            def first_behavior(model, index, messages, tools, control):
                if index == 0:
                    yield model.reply(calls=_calls(("call-list", "list_features", {})))
                elif index == 1:
                    yield model.reply(calls=_calls(("call-plan", "propose_research_plan", {"plan": payload})))
                else:
                    yield model.reply("Plan proposed for confirmation.")

            first_turn = sessions.send(
                session_id, "research-1", "Propose a research plan for this pair.", model=_metered_behavior(first_behavior)
            )
            experiments = sessions.list_experiments(session_id=session_id)
            if not experiments:
                return {"success": False, "metrics": {}, "details": {"first_status": first_turn["status"]}}
            plan = experiments[0]
            approved = sessions.approve_plan(plan["id"], plan["active_revision"])

            def second_behavior(model, index, messages, tools, control):
                if index == 0:
                    yield model.reply(calls=_calls(("call-submit", "submit_planned_pair_evaluation", {
                        "experiment": {"id": plan["id"], "revision": plan["active_revision"]},
                        "control": pair["control"], "variant": pair["variant"],
                    })))
                else:
                    yield model.reply("Evaluation queued for the approved plan.")

            second_events = []
            second_turn = sessions.send(
                session_id, "research-2", "Submit the planned evaluation.",
                model=_metered_behavior(second_behavior), on_event=second_events.append,
            )
            outputs = [_event_data(event).get("output") for event in second_events if _event_kind(event) == "tool_finished"]
            evaluation_id = _submission_id_from_output(outputs[-1] if outputs else {})
            completed = sessions.evaluate(session_id, evaluation_id, evaluate_pair) if evaluation_id else None
            detail = sessions.get_experiment(plan["id"])
            evaluation_check = next((check for check in detail["checks"] if check["name"] == "evaluation_evidence"), {})
            artifact_ok = any(item["kind"] == "evaluation_result" for item in detail["artifacts"])
            success = (
                first_turn["status"] == "completed"
                and approved["plan_status"] == "approved"
                and second_turn["status"] == "completed"
                and completed is not None
                and completed["status"] == "completed"
                and len(detail["evidence"]) >= 1
                and evaluation_check.get("state") == "checked"
                and artifact_ok
            )
            metrics.update({
                "plan_status_awaiting": int(plan["plan_status"] == "awaiting_confirmation"),
                "plan_status_approved": int(approved["plan_status"] == "approved"),
                "evaluation_completed": int(bool(completed and completed["status"] == "completed")),
                "evidence_count": len(detail["evidence"]),
                "artifact_count": len(detail["artifacts"]),
                "evaluation_check_state_checked": int(evaluation_check.get("state") == "checked"),
            })
            details.update({"experiment_id": plan["id"], "evaluation_id": evaluation_id,
                            "check_states": {check["name"]: check["state"] for check in detail["checks"]}})
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "plan_gate_rejects_unapproved":
            experiment = _create_plan(sessions, session_id, scope_cfg, session_spec)
            turn_blocked, output_blocked, _, _ = _submit_planned_via_tool(
                sessions, session_id, experiment, pair, "gate-1", "Submit before approval."
            )
            message = output_blocked.get("error", {}).get("message", "") if isinstance(output_blocked.get("error"), dict) else ""
            blocked = output_blocked.get("ok") is False and "not approved" in message
            before_approval = sessions.show(session_id)["evaluations"]
            sessions.approve_plan(experiment["id"], experiment["active_revision"])
            turn_allowed, output_allowed, _, _ = _submit_planned_via_tool(
                sessions, session_id, experiment, pair, "gate-2", "Submit after approval."
            )
            allowed = output_allowed.get("ok") is True and _submission_id_from_output(output_allowed) is not None
            success = bool(blocked and allowed and not before_approval and turn_blocked["status"] == "completed"
                           and turn_allowed["status"] == "completed")
            metrics.update({"blocked_before_approval": int(blocked), "allowed_after_approval": int(allowed),
                            "evaluations_before_approval": len(before_approval)})
            details.update({"blocked_message": message[:240]})
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "experiment_reproduction_consistency":
            session_b = sessions.create(scope, {"name": "benchmark-mock", "base_url": ""})
            parent = _create_plan(sessions, session_id, scope_cfg, session_spec)
            duplicate = _create_plan(sessions, session_b, scope_cfg, session_spec)
            duplicate_detected = duplicate.get("duplicate_of") == parent["id"]
            approved_parent = sessions.approve_plan(parent["id"], parent["active_revision"])
            _, output_parent, _, _ = _submit_planned_via_tool(sessions, session_id, approved_parent, pair, "parent-queue")
            parent_eval_id = _submission_id_from_output(output_parent)
            parent_result = sessions.evaluate(session_id, parent_eval_id, evaluate_pair) if parent_eval_id else None
            child = sessions.reproduce_experiment(parent["id"], target_session_id=session_b)
            child_clean = child["plan_status"] == "awaiting_confirmation" and child["evidence"] == []
            approved_child = sessions.approve_plan(child["id"], child["active_revision"])
            _, output_child, _, _ = _submit_planned_via_tool(sessions, session_b, approved_child, pair, "child-queue")
            child_eval_id = _submission_id_from_output(output_child)
            child_result = sessions.evaluate(session_b, child_eval_id, evaluate_pair) if child_eval_id else None
            equal = (
                bool(parent_result and child_result)
                and parent_result.get("status") == "completed"
                and child_result.get("status") == "completed"
                and parent_result["result"]["horizons"] == child_result["result"]["horizons"]
            )
            success = bool(
                duplicate_detected and child_clean and child.get("parent_experiment_id") == parent["id"]
                and approved_child["plan_status"] == "approved" and equal
            )
            metrics.update({
                "duplicate_detected": int(duplicate_detected),
                "child_clean": int(child_clean),
                "reproduction_results_equal": int(equal),
                "parent_evaluated": int(bool(parent_result and parent_result.get("status") == "completed")),
                "child_evaluated": int(bool(child_result and child_result.get("status") == "completed")),
            })
            details.update({
                "parent_id": parent["id"], "duplicate_id": duplicate["id"], "child_id": child["id"],
                "parent_evaluation_id": parent_eval_id, "child_evaluation_id": child_eval_id,
            })
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "compaction_checkpoint_persistence":
            counter = {"summary_calls": 0, "answer_calls": 0}
            total_adapter_calls = 0
            total_adapter_tokens = 0
            total_reported_model_calls = 0
            total_reported_tokens = 0
            total_summary_event_tokens = 0
            compaction_found = False
            turns_sent = 0
            for index in range(9):
                events = []
                model = _metered_behavior(_collect_until_compaction_behavior("ok", counter))
                prompt = f"turn-{index} " + "p" * 6000
                turn = sessions.send(session_id, f"compact-{index}", prompt, model=model, on_event=events.append)
                turns_sent += 1
                total_adapter_calls += model.calls
                if model.complete_usage:
                    total_adapter_tokens += model.prompt_tokens + model.completion_tokens
                terminal = [event for event in events if _event_kind(event) == "run_finished"]
                if terminal:
                    total_reported_model_calls += int(_event_data(terminal[-1]).get("model_calls") or 0)
                event_summary = _event_summary(events)
                if event_summary["reported_total_tokens"] is not None:
                    total_reported_tokens += event_summary["reported_total_tokens"]
                for event in events:
                    if _event_kind(event) == "context_compacted":
                        usage = _event_data(event).get("usage") or {}
                        total_summary_event_tokens += int(usage.get("total_tokens") or 0)
                if turn["status"] != "completed":
                    return {"success": False, "metrics": {}, "details": {"turn_status": turn["status"]}}
                shown = sessions.show(session_id)
                if shown.get("compaction"):
                    compaction_found = True
                    break
            if not compaction_found:
                return {"success": False, "metrics": {"turns_sent": turns_sent},
                        "details": {"error": "compaction was not triggered"}}
            before = sessions.show(session_id)
            reopened = ResearchSessions(case_dir / "store-a").show(session_id)
            saved_before = before.get("compaction")
            saved_after = reopened.get("compaction")
            persisted = saved_before is not None and saved_after == saved_before
            unaccounted_calls = total_adapter_calls - total_reported_model_calls
            unaccounted_tokens = total_adapter_tokens - total_reported_tokens
            success = bool(
                persisted
                and saved_before["context"]["mode"] == "model"
                and saved_before["through_turn_id"] is not None
                and saved_before["covered_turns"] > 0
            )
            metrics.update({
                "turns_sent": turns_sent,
                "adapter_model_calls": total_adapter_calls,
                "reported_model_calls": total_reported_model_calls,
                "unaccounted_model_calls": unaccounted_calls,
                "adapter_total_tokens": total_adapter_tokens,
                "reported_model_finished_tokens": total_reported_tokens,
                "context_compacted_usage_tokens": total_summary_event_tokens,
                "unaccounted_tokens": unaccounted_tokens,
                "summary_calls": counter.get("summary_calls", 0),
                "compaction_persisted": int(persisted),
            })
            details.update({
                "compaction_mode": saved_before["context"]["mode"],
                "covered_turns": saved_before["covered_turns"],
                "through_turn_id": saved_before["through_turn_id"],
                "accounting_note": "Compaction summary model calls are recorded in context_compacted usage, not in the turn's model_calls.",
            })
            return {"success": success, "metrics": metrics, "details": details}

        if scenario == "ledger_lifecycle":
            ledger_dir = case_dir / "ledger"
            ledger_dir.mkdir(parents=True, exist_ok=True)
            ledger_path = ledger_dir / "ledger.sqlite3"
            artifact = ledger_dir / "artifact.json"
            artifact.write_text('{"value": 1}\n')
            with _temporary_env(ALPHAX_LEDGER=str(ledger_path)):
                spec = scoped_spec("benchmark_probe", scope, {"control": pair["control"], "variant": pair["variant"]})
                with ledger_attempt(spec, {"suite": "benchmark"}) as run1:
                    run1.artifacts([artifact])
                    run1.evidence("probe", {"rows": 1}, pair["control"], {"value": 1})
                    run1.decide(run1.records[0][0], "kept", "benchmark probe")
                failed = False
                with self_assert_raises(RuntimeError):
                    with ledger_attempt(spec, {"suite": "benchmark", "attempt": 2}):
                        raise RuntimeError("fixture failure")
                with ledger_attempt(spec, {"suite": "benchmark", "attempt": 3}) as run3:
                    run3.artifacts([artifact])
                records = ledger_history(spec.fingerprint)
                statuses = [row["status"] for row in records]
                fingerprints = {row["fingerprint"] for row in records}
                ids = {row["run_id"] for row in records}
                verified_before = ledger_show(run1.id, verify=True)
                artifact_before = verified_before["artifacts"][0]["integrity"]
                artifact.write_text('{"value": 2}\n')
                verified_after = ledger_show(run1.id, verify=True)
                artifact_after = verified_after["artifacts"][0]["integrity"]
                audit_rows = [row for row in ledger_audit() if row["kind"] == "benchmark_probe"]
            success = bool(
                statuses == ["completed", "failed", "completed"]
                and len(fingerprints) == 1
                and len(ids) == 3
                and artifact_before == "ok"
                and artifact_after == "changed"
                and audit_rows
                and audit_rows[0]["attempts"] == 3
                and audit_rows[0]["failed"] == 1
                and audit_rows[0]["completed"] == 2
            )
            metrics.update({
                "attempts": len(records),
                "unique_fingerprints": len(fingerprints),
                "unique_run_ids": len(ids),
                "artifact_integrity_before": int(artifact_before == "ok"),
                "artifact_tamper_detected": int(artifact_after == "changed"),
                "audit_completed": int(bool(audit_rows and audit_rows[0]["completed"] == 2)),
            })
            details.update({"statuses": statuses, "audit": audit_rows[0] if audit_rows else None})
            return {"success": success, "metrics": metrics, "details": details}

        raise ValueError(f"Unknown session benchmark scenario: {scenario}")
    finally:
        shutil.rmtree(case_dir, ignore_errors=True)


class self_assert_raises:
    def __init__(self, expected):
        self.expected = expected

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            raise AssertionError(f"Expected {self.expected.__name__} to be raised")
        return issubclass(exc_type, self.expected)


def _run_session_suite(tasks_set: dict, mode: str, repeats: int, seed: int, run_state: dict):
    spec = tasks_set["session"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="alphax-bench-session-data-") as tmp:
        data_root = Path(tmp) / "data"
        data_root.mkdir()
        dataset = spec["dataset"]
        frame, dates = make_panel(dataset["sessions"], dataset["assets"], dataset["seed"], "pair")
        dataset_info = write_dataset(data_root, frame, dates)
        run_state["datasets"]["session"] = dataset_info
        scope_cfg = scope_config(dates, dataset["train_end_index"], universe=scope_cfg_universe("session"))
        for task in spec["tasks"]:
            for repeat in range(repeats):
                rows.append(_run_case(
                    suite="session_reliability",
                    case_id=f"session/{task['id']}",
                    tags=["session_reliability", task.get("category", "session")],
                    repeat=repeat,
                    seed=seed,
                    model_kind="mock",
                    func=lambda scenario=task["scenario"]: _run_session_scenario(
                        scenario, data_root, scope_cfg, spec
                    ),
                ))
    return rows


def scope_cfg_universe(prefix: str) -> str:
    return f"benchmark-{prefix}"


# ---------------------------------------------------------------------------
# Domain constraints, PIT checks and compute performance


def _run_domain_suite(tasks_set: dict, mode: str, repeats: int, seed: int, run_state: dict):
    spec = tasks_set["domain"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="alphax-bench-domain-") as tmp:
        data_root = Path(tmp) / "data"
        data_root.mkdir()
        dataset = spec["dataset"]
        frame, dates = make_panel(dataset["sessions"], dataset["assets"], dataset["seed"], "pair")
        dataset_info = write_dataset(data_root, frame, dates)
        run_state["datasets"]["domain"] = dataset_info
        scope_cfg = scope_config(dates, dataset["train_end_index"], universe=scope_cfg_universe("domain"))
        scope = prepare_scope(scope_cfg, data_root)
        features = spec["features"]
        calendar = read_calendar(data_root / "calendar.csv")

        for case in spec["valid_expressions"]:
            for repeat in range(repeats):
                def execute(case=case):
                    started = time.perf_counter()
                    error = None
                    try:
                        parsed = parse_expression(case["expression"], features)
                        render_expression(parsed)
                    except Exception as exc:  # recorded as a failure, never hidden
                        error = f"{type(exc).__name__}: {exc}"
                    elapsed = (time.perf_counter() - started) * 1000
                    return {
                        "success": error is None,
                        "metrics": {"accepted": int(error is None), "latency_ms": elapsed},
                        "details": {"expression_id": case["id"], "error": error},
                    }
                rows.append(_run_case(
                    suite="domain_constraints",
                    case_id=f"domain/dsl_valid/{case['id']}",
                    tags=["domain_constraints", "dsl_valid", "dsl"],
                    repeat=repeat,
                    seed=seed,
                    model_kind="mock",
                    func=execute,
                ))

        for case in spec["invalid_expressions"]:
            for repeat in range(repeats):
                def execute(case=case):
                    started = time.perf_counter()
                    rejected = False
                    message = None
                    try:
                        parse_expression(case["expression"], features)
                    except ValueError as exc:
                        rejected = True
                        message = str(exc)
                    elapsed = (time.perf_counter() - started) * 1000
                    return {
                        "success": rejected,
                        "metrics": {"intercepted": int(rejected), "latency_ms": elapsed},
                        "details": {"expression_id": case["id"], "error": message},
                    }
                rows.append(_run_case(
                    suite="domain_constraints",
                    case_id=f"domain/dsl_invalid/{case['id']}",
                    tags=["domain_constraints", "dsl_invalid", "dsl"],
                    repeat=repeat,
                    seed=seed,
                    model_kind="mock",
                    func=execute,
                ))

        pair = tasks_set["session"]["pair"]
        cutoff = scope_cfg["as_of"]
        start = scope_cfg["train_start"]
        domain_checks = (
            ("future_evaluation_invariance", lambda: _pit_future_evaluation(frame, features, cutoff)),
            ("label_purge", lambda: _pit_label_purge(frame, calendar, start, cutoff)),
            ("target_tamper_invariance", lambda: _pit_target_tamper_invariance(
                data_root, scope_cfg, frame, pair, cutoff, seed)),
            ("pair_swap_consistency", lambda: _pit_pair_swap_consistency(scope, pair)),
            ("coverage_audit", lambda: _pit_coverage_audit(frame, calendar, scope_cfg, pair, cutoff)),
            ("snapshot_immutability", lambda: _pit_snapshot_immutability(tmp)),
        )
        for name, check in domain_checks:
            for repeat in range(repeats):
                rows.append(_run_case(
                    suite="domain_constraints",
                    case_id=f"domain/pit/{name}",
                    tags=["domain_constraints", "pit", name],
                    repeat=repeat,
                    seed=seed,
                    model_kind="mock",
                    func=check,
                ))
    return rows


def _pit_future_evaluation(frame, features, cutoff):
    started = time.perf_counter()
    visible = frame.loc[frame["date"] <= pd.Timestamp(cutoff)].reset_index(drop=True)
    expressions = (
        {"op": "feature", "feature": "return_5d"},
        {"op": "ts_mean", "feature": "return_5d", "window": 5},
        {"op": "ts_std", "feature": "volatility_20d", "window": 10},
        {"op": "rank", "input": {"op": "feature", "feature": "base_signal"}},
    )
    mismatches = 0
    max_diff = 0.0
    for expression in expressions:
        full = evaluate_expression(expression, frame)
        truncated = evaluate_expression(expression, visible)
        left = full.iloc[: len(visible)].to_numpy(dtype=float)
        right = truncated.to_numpy(dtype=float)
        if left.shape != right.shape or not np.allclose(left, right, equal_nan=True, rtol=0, atol=0):
            mismatches += 1
            if left.shape == right.shape:
                mask = np.isfinite(left) & np.isfinite(right)
                if mask.any():
                    max_diff = max(max_diff, float(np.max(np.abs(left[mask] - right[mask]))))
    elapsed = (time.perf_counter() - started) * 1000
    return {
        "success": mismatches == 0,
        "metrics": {"expressions_checked": len(expressions), "mismatches": mismatches,
                    "max_abs_diff": max_diff, "latency_ms": elapsed},
        "details": {"rows_visible": len(visible), "rows_full": len(frame)},
    }


def _pit_label_purge(frame, calendar, start, cutoff):
    started = time.perf_counter()
    mismatches = 0
    metrics = {}
    for horizon in (1, 5):
        ends = label_end_dates(frame, horizon, require_explicit=True, calendar=calendar)
        mask = purged_mask(frame["date"], ends, start, cutoff, cutoff)
        manual = frame["date"].between(pd.Timestamp(start), pd.Timestamp(cutoff)) & ends.notna() & (ends <= pd.Timestamp(cutoff))
        if not mask.equals(manual):
            mismatches += 1
        if not bool((ends.loc[mask] <= pd.Timestamp(cutoff)).all()):
            mismatches += 1
        future_straddle = frame["date"].between(pd.Timestamp(start), pd.Timestamp(cutoff)) & (ends > pd.Timestamp(cutoff))
        if int(mask.sum()) <= 0 or int((mask & ends.isna()).sum()) != 0:
            mismatches += 1
        metrics[f"mask_rows_{horizon}d"] = int(mask.sum())
        metrics[f"excluded_straddle_{horizon}d"] = int(future_straddle.sum())
    elapsed = (time.perf_counter() - started) * 1000
    metrics.update({"mismatches": mismatches, "latency_ms": elapsed})
    return {"success": mismatches == 0, "metrics": metrics, "details": {"cutoff": cutoff}}


def _pit_target_tamper_invariance(data_root: Path, scope_cfg: dict, frame: pd.DataFrame, pair: dict,
                                  cutoff: str, seed: int):
    started = time.perf_counter()
    original_scope = prepare_scope(scope_cfg, data_root)
    original = evaluate_pair(original_scope, pair)
    mutated = frame.copy()
    cutoff_ts = pd.Timestamp(cutoff)
    future_rows = mutated["date"] > cutoff_ts
    for column in ("return_5d", "volatility_20d", "base_signal"):
        mutated.loc[future_rows, column] = mutated.loc[future_rows, column] * -1000.0
    late_1d = mutated["label_end_1d"] > cutoff_ts
    late_5d = mutated["label_end_5d"] > cutoff_ts
    mutated.loc[late_1d, "target_open_close"] = 12345.0
    mutated.loc[late_5d, "target_open_close_5d"] = -12345.0
    changed = int(future_rows.sum() * 3 + late_1d.sum() + late_5d.sum())
    mutated.to_csv(data_root / "panel_tampered.csv", index=False)
    tampered_scope = prepare_scope(scope_cfg | {"panel": "panel_tampered.csv"}, data_root)
    tampered = evaluate_pair(tampered_scope, pair)
    equal = (
        _canonical_json(original["horizons"]) == _canonical_json(tampered["horizons"])
    )
    elapsed = (time.perf_counter() - started) * 1000
    return {
        "success": bool(equal and changed > 0),
        "metrics": {"horizons_equal": int(equal), "changed_cells": changed, "latency_ms": elapsed},
        "details": {"original_panel_sha256": original_scope["inputs"]["panel"]["sha256"],
                    "tampered_panel_sha256": tampered_scope["inputs"]["panel"]["sha256"]},
    }


def _pit_pair_swap_consistency(scope: dict, pair: dict):
    started = time.perf_counter()
    forward = evaluate_pair(scope, pair)
    swapped = evaluate_pair(scope, {"control": pair["variant"], "variant": pair["control"]})
    sample_equal = True
    swaps_equal = True
    max_error = 0.0
    for horizon in ("1d", "5d"):
        left = forward["horizons"][horizon]
        right = swapped["horizons"][horizon]
        if left["sample"] != right["sample"]:
            sample_equal = False
        if left["control"] != right["variant"] or left["variant"] != right["control"]:
            swaps_equal = False
        for metric in ("rank_ic", "rank_icir", "turnover"):
            a = left["variant_minus_control"][metric]
            b = right["variant_minus_control"][metric]
            if a is None or b is None:
                if a != b:
                    max_error = max(max_error, 1.0)
            else:
                max_error = max(max_error, abs(a + b))
    elapsed = (time.perf_counter() - started) * 1000
    success = bool(sample_equal and swaps_equal and max_error < 1e-12)
    return {
        "success": success,
        "metrics": {"sample_equal": int(sample_equal), "metrics_swapped_equal": int(swaps_equal),
                    "max_symmetry_error": max_error, "latency_ms": elapsed},
        "details": {"horizons": ["1d", "5d"]},
    }


def _pit_coverage_audit(frame, calendar, scope_cfg: dict, pair: dict, cutoff: str):
    started = time.perf_counter()
    masks = coverage_population(frame, calendar, scope_cfg["train_start"], cutoff, 1)
    expected = masks[1]
    all_nan_target = frame["target_open_close"].copy()
    target = frame["target_open_close"].replace([np.inf, -np.inf], np.nan)
    target_all_nan = pd.Series(np.nan, index=frame.index)
    masks_all_nan = coverage_population(frame.assign(target_open_close=target_all_nan),
                                        calendar, scope_cfg["train_start"], cutoff, 1)
    masks_invariant = bool(masks[0].equals(masks_all_nan[0]) and masks[1].equals(masks_all_nan[1]))
    control = frame["base_signal"].astype(float)
    variant = control.copy()
    variant.iloc[::4] = np.nan
    eligible = expected & target.notna()
    paired = eligible & control.notna() & variant.notna()
    report = coverage_audit(frame, masks, target, {"control": control, "variant": variant}, paired)
    policy = {"min_coverage": 0.8, "max_coverage_loss": 0.05}
    failure = coverage_failure(policy, report)
    full_report = coverage_audit(frame, masks, target,
                                 {"control": control, "variant": control.copy()}, eligible)
    full_failure = coverage_failure(policy, full_report)
    variant_coverage = report["coverage"]["variant"]["rows"]
    control_coverage = report["coverage"]["control"]["rows"]
    success = bool(
        masks_invariant
        and failure is not None
        and full_failure is None
        and variant_coverage is not None
        and control_coverage is not None
        and variant_coverage < control_coverage
    )
    elapsed = (time.perf_counter() - started) * 1000
    return {
        "success": success,
        "metrics": {
            "expected_rows": int(expected.sum()),
            "control_coverage_rows": control_coverage,
            "variant_coverage_rows": variant_coverage,
            "failure_flagged": int(failure is not None),
            "full_population_failure": int(full_failure is not None),
            "masks_invariant_to_missing_targets": int(masks_invariant),
            "latency_ms": elapsed,
        },
        "details": {"coverage_failure_reason": failure, "report_counts": report["counts"]},
    }


def _pit_snapshot_immutability(tmp: str):
    started = time.perf_counter()
    checks = {}
    directory = Path(tmp) / f"snapshot-{uuid4().hex}"
    payload = {
        "temporal_policy_version": TEMPORAL_POLICY_VERSION,
        "as_of": "2024-01-02",
        "factors": [{
            "candidate_id": "x", "op": "feature", "features": ["return_5d"],
            "hypothesis": "fixture", "status": "active",
            "created_at": "2024-01-02", "last_validated_at": "2024-01-02",
        }],
    }
    path = write_snapshot(directory, payload)
    checks["same_content_idempotent"] = write_snapshot(directory, payload) == path
    changed = json.loads(json.dumps(payload))
    changed["factors"] = []
    immutable_rejected = False
    try:
        write_snapshot(directory, changed)
    except ValueError:
        immutable_rejected = True
    checks["different_content_rejected"] = immutable_rejected
    write_snapshot(directory, changed | {"as_of": "2024-01-03"})
    timeline = load_timeline(directory)
    checks["timeline_sorted"] = [str(day.date()) for day, _ in timeline] == ["2024-01-02", "2024-01-03"]
    checks["no_backfill_before_first"] = active_factors_at(timeline, pd.Timestamp("2024-01-01")) == []
    checks["active_on_date"] = len(active_factors_at(timeline, pd.Timestamp("2024-01-02"))) == 1
    checks["empty_snapshot_prunes"] = active_factors_at(timeline, pd.Timestamp("2024-01-03")) == []
    future = json.loads(json.dumps(payload))
    future["factors"][0]["last_validated_at"] = "2024-01-04"
    future_rejected = False
    try:
        snapshot_date(future)
    except ValueError:
        future_rejected = True
    checks["future_validation_rejected"] = future_rejected
    registry_rejected = False
    try:
        validate_previous_registry(payload, "2024-01-01")
    except ValueError:
        registry_rejected = True
    checks["future_registry_rejected"] = registry_rejected
    elapsed = (time.perf_counter() - started) * 1000
    passed = sum(int(bool(value)) for value in checks.values())
    return {
        "success": passed == len(checks),
        "metrics": {"checks_passed": passed, "checks_total": len(checks), "latency_ms": elapsed},
        "details": {"checks": checks},
    }


def _run_performance_suite(tasks_set: dict, mode: str, repeats: int, seed: int, run_state: dict):
    spec = tasks_set["performance"]
    config = spec[mode]
    rows = []
    with tempfile.TemporaryDirectory(prefix="alphax-bench-performance-") as tmp:
        data_root = Path(tmp) / "data"
        data_root.mkdir()
        frame, dates = make_panel(config["sessions"], config["assets"], spec["seed"], "performance")
        dataset_info = write_dataset(data_root, frame, dates)
        run_state["datasets"][f"performance_{mode}"] = dataset_info
        train_end_index = max(10, min(len(dates) - 8, int(len(dates) * spec.get("train_end_fraction", 0.7))))
        scope_cfg = scope_config(dates, train_end_index, universe=scope_cfg_universe("performance"))
        scope = prepare_scope(scope_cfg, data_root)
        expression_repeats = max(1, int(config["expression_repeats"]))
        pair_repeats = max(1, int(config["pair_repeats"]))

        for workload in spec["expressions"]:
            expression = workload["expression"]
            # One untimed warm-up keeps the measured repeats about the operation.
            evaluate_expression(expression, frame)
            for repeat in range(expression_repeats):
                def execute(workload=workload):
                    started = time.perf_counter()
                    values = evaluate_expression(workload["expression"], frame).replace([np.inf, -np.inf], np.nan)
                    elapsed = time.perf_counter() - started
                    numeric = values.to_numpy(dtype=float)
                    digest = hashlib.sha256(np.nan_to_num(numeric, nan=-999.0).tobytes()).hexdigest()
                    return {
                        "success": len(values) == len(frame),
                        "metrics": {
                            "latency_ms": elapsed * 1000.0,
                            "throughput_rows_per_s": len(frame) / elapsed if elapsed > 0 else None,
                            "nonnull_rate": float(np.isfinite(numeric).mean()),
                        },
                        "details": {"expression_id": workload["id"], "output_sha256": digest,
                                    "rows": len(frame), "assets": config["assets"], "sessions": config["sessions"]},
                    }
                rows.append(_run_case(
                    suite="performance",
                    case_id=f"performance/expression/{workload['id']}",
                    tags=["performance", "expression", f"expression:{workload['id']}"],
                    repeat=repeat,
                    seed=seed,
                    model_kind="mock",
                    func=execute,
                ))

        pairs = [
            {"control": {"op": "feature", "feature": "base"}, "variant": variant}
            for variant in spec["pair_variants"][: int(config["pair_count"])]
        ]
        end_date = scope_cfg["as_of"]
        start_date = scope_cfg["train_start"]
        for repeat in range(pair_repeats):
            def execute_pairs():
                single_start = time.perf_counter()
                single_results = []
                for pair in pairs:
                    single_results.extend(evaluate_validation_pairs(scope, [pair], start_date, end_date, "1d"))
                single_elapsed = time.perf_counter() - single_start
                batch_start = time.perf_counter()
                batch_results = list(evaluate_validation_pairs(scope, pairs, start_date, end_date, "1d"))
                batch_elapsed = time.perf_counter() - batch_start
                equal = _canonical_json(single_results) == _canonical_json(batch_results)
                return {
                    "success": bool(equal and single_elapsed > 0 and batch_elapsed > 0),
                    "metrics": {
                        "pairs": len(pairs),
                        "single_total_s": single_elapsed,
                        "batch_total_s": batch_elapsed,
                        "speedup_ratio": single_elapsed / batch_elapsed if batch_elapsed > 0 else None,
                        "single_per_pair_s": single_elapsed / len(pairs),
                        "batch_per_pair_s": batch_elapsed / len(pairs),
                    },
                    "details": {"results_equal": equal, "start": start_date, "end": end_date},
                }
            rows.append(_run_case(
                suite="performance",
                case_id="performance/batch_vs_single",
                tags=["performance", "batch"],
                repeat=repeat,
                seed=seed,
                model_kind="mock",
                func=execute_pairs,
            ))
    return rows


# ---------------------------------------------------------------------------
# ResearchBench suite


def _run_research_bench_suite(tasks_set: dict, mode: str, repeats: int, seed: int, run_state: dict):
    spec = tasks_set["research_bench"]
    config = spec[mode]
    rows = []
    arms = list(spec["arms"])
    # Each seed is an independent repeat of the randomized offline policy suite.
    for run_seed in config["seeds"]:
        for repeat in range(1):
            def execute(run_seed=run_seed):
                with tempfile.TemporaryDirectory(prefix="alphax-bench-research-") as tmp:
                    root = Path(tmp)
                    data_root = root / "data"
                    data_root.mkdir()
                    frame, dates = make_panel(config["sessions"], config["assets"], spec.get("panel_seed", 21),
                                              "research_bench")
                    dataset_info = write_dataset(data_root, frame, dates)
                    run_state["datasets"].setdefault(f"research_bench_{mode}", dataset_info)
                    days = dates.strftime("%Y-%m-%d")
                    train_end_index = max(10, len(dates) // 2 - 1)
                    scope = {
                        "market": "us",
                        "universe": scope_cfg_universe("research-bench"),
                        "panel": "panel.csv",
                        "calendar": "calendar.csv",
                        "train_start": days[0],
                        "train_end": days[train_end_index],
                        "as_of": days[train_end_index],
                    }
                    bench = {
                        "scope": scope,
                        "fields": list(spec["fields"]),
                        "baseline": spec["baseline"],
                        "arms": arms,
                        "seed": run_seed,
                        "budget": config["budget"],
                        "freeze_k": config["freeze_k"],
                        "oos": [days[train_end_index + 1], days[-1]],
                    }
                    store = root / "store"
                    ledger = root / "ledger.sqlite3"
                    output = root / "out"
                    started = time.perf_counter()
                    with _temporary_env(ALPHAX_RESEARCH_STORE=str(store), ALPHAX_LEDGER=str(ledger)):
                        report = run_research_bench(bench, data_root, store, output)
                    elapsed = time.perf_counter() - started
                    metrics = {}
                    arm_details = {}
                    for arm in arms:
                        summary = report["arms"][arm]
                        arm_details[arm] = summary
                        for key in (
                            "hypothesis_validity", "experiment_success_rate", "duplicate_rate",
                            "evidence_utilization", "improved_refinements", "discovery_efficiency",
                            "oos_survival_rate", "incremental_value", "incremental_value_count",
                            "missing_deltas", "discovery_efficiency", "first_survivor_slot",
                            "frozen", "survived", "budget", "model_calls",
                        ):
                            metrics[f"{arm}.{key}"] = summary.get(key)
                        for cost in ("standard", "double"):
                            block = summary["net_increment"][cost]
                            metrics[f"{arm}.net_increment_{cost}_mean_daily_delta"] = block.get("mean_daily_delta")
                            metrics[f"{arm}.net_increment_{cost}_count"] = block.get("count")
                            metrics[f"{arm}.net_increment_{cost}_missing"] = block.get("missing")
                    return {
                        "success": True,
                        "metrics": metrics,
                        "details": {
                            "seed": run_seed,
                            "run_id": report.get("run_id"),
                            "fingerprint": report.get("fingerprint"),
                            "frozen_sha256": report.get("frozen_sha256"),
                            "family_size": report.get("family_size"),
                            "arms": arm_details,
                            "run_duration_s": elapsed,
                        },
                    }
            rows.append(_run_case(
                suite="research_bench",
                case_id="research_bench/run",
                tags=["research_bench", "offline_policy"],
                repeat=repeat,
                seed=run_seed,
                model_kind="mock",
                func=execute,
            ))
    return rows


# ---------------------------------------------------------------------------
# Row collection, aggregation and output


def _run_case(*, suite: str, case_id: str, tags: list[str], repeat: int, seed: int,
              model_kind: str, func) -> dict:
    started_at = _utc_now()
    started = time.perf_counter()
    base = {
        "schema_version": SCHEMA_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "run_id": None,
        "suite": suite,
        "case_id": case_id,
        "tags": list(tags),
        "repeat": repeat,
        "seed": seed,
        "model_kind": model_kind,
        "started_at": started_at,
        "status": "ok",
        "success": None,
        "error_type": None,
        "error": None,
        "metrics": {},
        "details": {},
    }
    try:
        result = func()
        base["success"] = bool(result.get("success")) if result.get("success") is not None else None
        base["metrics"] = result.get("metrics", {})
        base["details"] = result.get("details", {})
    except Exception as exc:
        base["status"] = "error"
        base["success"] = False
        base["error_type"] = type(exc).__name__
        base["error"] = str(exc)[:500]
        base["details"] = {"traceback_tail": traceback.format_exc()[-1000:]}
    base["duration_s"] = time.perf_counter() - started
    return _sanitize(base)


def _aggregate_case(rows: list[dict]) -> dict:
    metrics = {}
    metric_names = sorted({key for row in rows for key in row.get("metrics", {})})
    for name in metric_names:
        metrics[name] = describe_values([row.get("metrics", {}).get(name) for row in rows])
    status_counts = dict(Counter(row["status"] for row in rows))
    error_types = dict(Counter(row["error_type"] for row in rows if row.get("error_type")))
    return {
        "suite": rows[0]["suite"],
        "case_id": rows[0]["case_id"],
        "tags": sorted({tag for row in rows for tag in row.get("tags", [])}),
        "repeats": len(rows),
        "status_counts": status_counts,
        "success_rate": _success_rate(rows),
        "error_types": error_types,
        "duration_s": describe_values([row.get("duration_s") for row in rows]),
        "metrics": metrics,
    }


def build_summary(meta: dict, rows: list[dict]) -> dict:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        grouped.setdefault((row["suite"], row["case_id"]), []).append(row)
    cases = [_aggregate_case(grouped[key]) for key in sorted(grouped)]

    by_suite = {}
    for suite in sorted({row["suite"] for row in rows}):
        suite_rows = [row for row in rows if row["suite"] == suite]
        tag_map = {}
        for row in suite_rows:
            for tag in row.get("tags", []):
                tag_map.setdefault(tag, []).append(row)
        tag_summary = {}
        for tag, tag_rows in sorted(tag_map.items()):
            metric_names = sorted({key for row in tag_rows for key in row.get("metrics", {})})
            tag_summary[tag] = {
                "rows": len(tag_rows),
                "success_rate": _success_rate(tag_rows),
                "metrics": {
                    name: describe_values([row.get("metrics", {}).get(name) for row in tag_rows])
                    for name in metric_names
                },
            }
        by_suite[suite] = {
            "rows": len(suite_rows),
            "success_rate": _success_rate(suite_rows),
            "status_counts": dict(Counter(row["status"] for row in suite_rows)),
            "duration_s": describe_values([row.get("duration_s") for row in suite_rows]),
            "tags": tag_summary,
        }

    highlights = {}
    if "agent_runtime" in by_suite:
        tags = by_suite["agent_runtime"]["tags"]
        suite_rows = [row for row in rows if row["suite"] == "agent_runtime"]
        highlights["agent_runtime"] = {
            "task_completion_rate": tags.get("normal", {}).get("success_rate"),
            "recovery_success_rate": tags.get("recovery", {}).get("success_rate"),
            "abnormal_handling_success_rate": tags.get("abnormal", {}).get("success_rate"),
            "budget_control_success_rate": tags.get("budget", {}).get("success_rate"),
            "budget_sweep_success_rate": tags.get("budget_sweep", {}).get("success_rate"),
            "overall_expected_behavior_rate": _success_rate(suite_rows),
            "avg_model_calls": describe_values([row.get("metrics", {}).get("model_calls") for row in suite_rows])["mean"],
            "avg_tool_calls": describe_values([row.get("metrics", {}).get("tool_calls") for row in suite_rows])["mean"],
            "avg_total_tokens": describe_values([row.get("metrics", {}).get("total_tokens") for row in suite_rows])["mean"],
            "median_duration_ms": (
                None if describe_values([row.get("duration_s") for row in suite_rows])["median"] is None
                else describe_values([row.get("duration_s") for row in suite_rows])["median"] * 1000
            ),
        }
    if "session_reliability" in by_suite:
        tags = by_suite["session_reliability"]["tags"]
        suite_rows = [row for row in rows if row["suite"] == "session_reliability"]
        highlights["session_reliability"] = {
            "success_rate": _success_rate(suite_rows),
            "recovery_success_rate": tags.get("recovery", {}).get("success_rate"),
            "reproduction_success_rate": tags.get("reproduction", {}).get("success_rate"),
            "persistence_success_rate": tags.get("persistence", {}).get("success_rate"),
            "compaction_success_rate": tags.get("compaction", {}).get("success_rate"),
            "idempotency_success_rate": tags.get("idempotency", {}).get("success_rate"),
            "branch_isolation_success_rate": tags.get("branch", {}).get("success_rate"),
            "gate_success_rate": tags.get("gate", {}).get("success_rate"),
            "ledger_success_rate": tags.get("ledger", {}).get("success_rate"),
            "research_flow_success_rate": tags.get("research_flow", {}).get("success_rate"),
            "max_unaccounted_model_calls": max(
                [row.get("metrics", {}).get("unaccounted_model_calls", 0) or 0
                 for row in suite_rows if row["case_id"].endswith("compaction_checkpoint_persistence")],
                default=None,
            ),
        }
    if "domain_constraints" in by_suite:
        tags = by_suite["domain_constraints"]["tags"]
        highlights["domain_constraints"] = {
            "dsl_invalid_interception_rate": tags.get("dsl_invalid", {}).get("success_rate"),
            "dsl_valid_acceptance_rate": tags.get("dsl_valid", {}).get("success_rate"),
            "pit_checks_success_rate": tags.get("pit", {}).get("success_rate"),
            "future_evaluation_invariance": tags.get("future_evaluation_invariance", {}).get("success_rate"),
            "target_tamper_invariance": tags.get("target_tamper_invariance", {}).get("success_rate"),
            "pair_swap_consistency": tags.get("pair_swap_consistency", {}).get("success_rate"),
            "coverage_audit": tags.get("coverage_audit", {}).get("success_rate"),
            "snapshot_immutability": tags.get("snapshot_immutability", {}).get("success_rate"),
        }
    if "performance" in by_suite:
        case_index = {case["case_id"]: case for case in cases}
        latency = {
            case_id.split("/")[-1]: case["metrics"].get("latency_ms", {})
            for case_id, case in case_index.items()
            if case_id.startswith("performance/expression/")
        }
        rank_case = latency.get("ts_rank_20", {})
        mean_case = latency.get("ts_mean_20", {})
        rank_median = rank_case.get("median")
        mean_median = mean_case.get("median")
        batch_case = case_index.get("performance/batch_vs_single", {})
        highlights["performance"] = {
            "expression_median_latency_ms": {
                name: stats.get("median") for name, stats in sorted(latency.items())
            },
            "ts_rank_over_ts_mean_median_ratio": (
                rank_median / mean_median if rank_median is not None and mean_median not in (None, 0) else None
            ),
            "batch_speedup_ratio": batch_case.get("metrics", {}).get("speedup_ratio"),
        }
    if "research_bench" in by_suite:
        # Unpack arm-prefixed metrics back into a readable per-arm section.
        arm_metrics = {}
        for case in cases:
            if case["case_id"] != "research_bench/run":
                continue
            for metric_name, stats in case["metrics"].items():
                if "." not in metric_name:
                    continue
                arm, key = metric_name.split(".", 1)
                arm_metrics.setdefault(arm, {})[key] = stats
        highlights["research_bench"] = arm_metrics

    error_rows = [
        {"suite": row["suite"], "case_id": row["case_id"], "repeat": row["repeat"], "seed": row["seed"],
         "status": row["status"], "success": row["success"], "error_type": row["error_type"],
         "error": row["error"]}
        for row in rows if row["status"] == "error" or row["success"] is False
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "task_set_version": meta["task_set_version"],
        "task_set_sha256": meta["task_set_sha256"],
        "mode": meta["mode"],
        "model": meta["model"],
        "runtime": meta["runtime"],
        "datasets": meta["datasets"],
        "started_at": meta["started_at"],
        "finished_at": meta["finished_at"],
        "duration_s": meta["duration_s"],
        "row_count": len(rows),
        "failure_count": len(error_rows),
        "failures": error_rows,
        "highlights": highlights,
        "suites": by_suite,
        "cases": cases,
    }


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def write_results(output_dir: Path, meta: dict, rows: list[dict], *, overwrite: bool = False) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    names = ("summary.json", "summary.md", "raw.jsonl", "raw.csv", "run_meta.json")
    existing = [name for name in names if (output_dir / name).exists()]
    if existing and not overwrite:
        raise ValueError(f"Output directory already contains benchmark results: {existing}; choose a new directory or use --overwrite")
    summary = build_summary(meta, rows)

    raw_jsonl = "".join(_canonical_json(_sanitize(row)) + "\n" for row in rows)
    _write_text(output_dir / "raw.jsonl", raw_jsonl)

    base_columns = [
        "schema_version", "benchmark_version", "suite", "case_id", "repeat", "seed", "model_kind",
        "tags", "status", "success", "duration_s", "error_type", "error",
    ]
    metric_columns = sorted({key for row in rows for key in row.get("metrics", {})})
    header = [*base_columns, *metric_columns, "details_json"]
    with (output_dir / "raw.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        for row in rows:
            output_row = {
                **{key: row.get(key) for key in base_columns},
                "tags": ";".join(row.get("tags", [])),
                **{key: row.get("metrics", {}).get(key) for key in metric_columns},
                "details_json": _canonical_json(_sanitize(row.get("details", {}))),
            }
            writer.writerow([output_row.get(key) for key in header])

    meta_payload = {**meta, "row_count": len(rows), "summary": summary}
    _write_text(output_dir / "run_meta.json", json.dumps(_sanitize(meta_payload), indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    _write_text(output_dir / "summary.json", json.dumps(_sanitize(summary), indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    _write_text(output_dir / "summary.md", render_markdown(summary))
    return summary


def _fmt(value, digits=3):
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        if value == 0:
            return "0"
        if abs(value) >= 1000:
            return f"{value:,.1f}"
        if abs(value) < 0.001:
            return f"{value:.3e}"
        return f"{value:.{digits}f}"
    return str(value)


def render_markdown(summary: dict) -> str:
    lines = [
        "# AlphaX System Benchmark Report",
        "",
        f"- Benchmark: `{summary['benchmark_version']}`",
        f"- Task set: `{summary['task_set_version']}` (`{summary['task_set_sha256'][:16]}…`)",
        f"- Mode: **{summary['mode']}**",
        f"- Model: `{summary['model']['kind']}` / `{summary['model']['name']}`",
        f"- Rows: {summary['row_count']} (failures/errors: {summary['failure_count']})",
        f"- Wall time: {_fmt(summary['duration_s'], 2)} s",
        "",
        "Mock-model token counts are UTF-8 byte/4 estimates, not provider tokenizer counts; mock cost is not a paid API bill.",
        "",
    ]
    highlights = summary["highlights"]
    if "agent_runtime" in highlights:
        block = highlights["agent_runtime"]
        lines += [
            "## Agent execution (mock model)",
            "",
            "| Metric | Value |",
            "| --- | ---: |",
            f"| Normal task completion rate | {_fmt(block.get('task_completion_rate'))} |",
            f"| Tool-error recovery success rate | {_fmt(block.get('recovery_success_rate'))} |",
            f"| Abnormal handling success rate | {_fmt(block.get('abnormal_handling_success_rate'))} |",
            f"| Budget-control success rate | {_fmt(block.get('budget_control_success_rate'))} |",
            f"| Budget sweep success rate | {_fmt(block.get('budget_sweep_success_rate'))} |",
            f"| Expected-behavior rate (all cases) | {_fmt(block.get('overall_expected_behavior_rate'))} |",
            f"| Mean model calls per case | {_fmt(block.get('avg_model_calls'))} |",
            f"| Mean tool calls per case | {_fmt(block.get('avg_tool_calls'))} |",
            f"| Mean estimated tokens per case | {_fmt(block.get('avg_total_tokens'))} |",
            f"| Median duration (ms) | {_fmt(block.get('median_duration_ms'))} |",
            "",
        ]
        rows = [case for case in summary["cases"] if case["suite"] == "agent_runtime"]
        lines += [
            "| Case | Repeats | Success | Mean model calls | Mean tool calls | Mean tokens | Median ms | Tool error rate | Duplicate tool rate |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for case in rows:
            metrics = case["metrics"]
            duration = case["duration_s"]["median"]
            lines.append(
                "| {case} | {n} | {success} | {mc} | {tc} | {tok} | {dur} | {err} | {dup} |".format(
                    case=case["case_id"].split("/", 1)[-1],
                    n=case["repeats"],
                    success=_fmt(case["success_rate"]),
                    mc=_fmt(metrics.get("model_calls", {}).get("mean")),
                    tc=_fmt(metrics.get("tool_calls", {}).get("mean")),
                    tok=_fmt(metrics.get("total_tokens", {}).get("mean")),
                    dur=_fmt(None if duration is None else duration * 1000),
                    err=_fmt(metrics.get("tool_error_rate", {}).get("mean")),
                    dup=_fmt(metrics.get("duplicate_tool_call_rate", {}).get("mean")),
                )
            )
        lines.append("")

    if "session_reliability" in highlights:
        block = highlights["session_reliability"]
        lines += [
            "## Session, experiment and recovery reliability",
            "",
            "| Metric | Value |",
            "| --- | ---: |",
        ]
        for key in (
            "success_rate", "recovery_success_rate", "reproduction_success_rate", "persistence_success_rate",
            "compaction_success_rate", "idempotency_success_rate", "branch_isolation_success_rate",
            "gate_success_rate", "ledger_success_rate", "research_flow_success_rate",
            "max_unaccounted_model_calls",
        ):
            lines.append(f"| {key} | {_fmt(block.get(key))} |")
        lines += [
            "",
            "| Case | Repeats | Success | Median ms |",
            "| --- | ---: | ---: | ---: |",
        ]
        for case in [case for case in summary["cases"] if case["suite"] == "session_reliability"]:
            lines.append(
                f"| {case['case_id'].split('/', 1)[-1]} | {case['repeats']} | {_fmt(case['success_rate'])} | "
                f"{_fmt(None if case['duration_s']['median'] is None else case['duration_s']['median'] * 1000)} |"
            )
        lines.append("")

    if "domain_constraints" in highlights:
        block = highlights["domain_constraints"]
        lines += [
            "## Domain constraints and point-in-time checks",
            "",
            "| Check | Success rate |",
            "| --- | ---: |",
        ]
        for key, value in block.items():
            lines.append(f"| {key} | {_fmt(value)} |")
        dsl_cases = [case for case in summary["cases"] if case["suite"] == "domain_constraints" and "dsl_" in case["case_id"]]
        if dsl_cases:
            invalid = [case for case in dsl_cases if "/dsl_invalid/" in case["case_id"]]
            if invalid:
                lines += ["", "Invalid DSL cases are listed in `summary.json`; all expected rejections and error messages are preserved per case."]
        lines.append("")

    if "performance" in highlights:
        block = highlights["performance"]
        lines += [
            "## Compute performance (synthetic panel, deterministic)",
            "",
            "| Expression | Median ms |",
            "| --- | ---: |",
        ]
        for name, value in block.get("expression_median_latency_ms", {}).items():
            lines.append(f"| {name} | {_fmt(value, 1)} |")
        batch = block.get("batch_speedup_ratio", {})
        lines += [
            "",
            f"- `ts_rank` / `ts_mean` median latency ratio: **{_fmt(block.get('ts_rank_over_ts_mean_median_ratio'), 1)}×**",
            f"- Batch vs repeated single-pair evaluation speedup: n={batch.get('n')}, mean={_fmt(batch.get('mean'))}×, "
            f"median={_fmt(batch.get('median'))}×, stdev={_fmt(batch.get('stdev'))}",
            "",
        ]

    if "research_bench" in highlights:
        arms = highlights["research_bench"]
        lines += [
            "## ResearchBench offline arms (fixed synthetic data)",
            "",
            "| Arm | Seeds | OOS survival mean | Discovery efficiency mean | Incremental value mean | Duplicate rate mean |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for arm, metrics in sorted(arms.items()):
            def stat(name, field="mean"):
                return metrics.get(name, {}).get(field)
            n = metrics.get("discovery_efficiency", {}).get("n")
            lines.append(
                f"| {arm} | {_fmt(n)} | {_fmt(stat('oos_survival_rate'))} | "
                f"{_fmt(stat('discovery_efficiency'))} | {_fmt(stat('incremental_value'))} | "
                f"{_fmt(stat('duplicate_rate'))} |"
            )
        lines.append("")

    lines += [
        "## Failures and exceptions",
        "",
    ]
    if summary["failures"]:
        lines += [
            "| Suite | Case | Repeat | Seed | Status | Success | Error |",
            "| --- | --- | ---: | ---: | --- | --- | --- |",
        ]
        for failure in summary["failures"]:
            lines.append(
                f"| {failure['suite']} | {failure['case_id']} | {failure['repeat']} | {failure['seed']} | "
                f"{failure['status']} | {_fmt(failure['success'])} | {_fmt(failure['error_type'])}: {failure['error'] or ''} |"
            )
    else:
        lines.append("No benchmark case failed or raised an unexpected exception.")
    lines += [
        "",
        "## Scope and limitations",
        "",
        "- Mock-model runs validate deterministic runtime behavior, control flow, recovery and accounting paths. They do not measure real LLM quality, latency variance or provider cost.",
        "- Live-model tasks are opt-in and gated by API credentials; they are not included unless `--live-llm` is explicit.",
        "- Synthetic panels verify invariants and expose relative computational bottlenecks; absolute return or alpha claims require pinned real data and an independent holdout.",
        "- No monetary cost is reported unless live model calls return usage and explicit per-million-token prices are supplied.",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Entry points


def run_suites(
    *,
    mode: str = "fast",
    suites: list[str] | None = None,
    seed: int = 42,
    live: bool = False,
    model_name: str = DEFAULT_MODEL_NAME,
    base_url: str = "",
    input_cost_per_million: float | None = None,
    output_cost_per_million: float | None = None,
    repeat_override: int | None = None,
    task_set_path: Path | None = None,
) -> tuple[dict, list[dict]]:
    if mode not in ("fast", "full"):
        raise ValueError("mode must be fast or full")
    tasks_set, task_set_sha = load_task_set(task_set_path)
    chosen = list(suites) if suites is not None else [
        *ALL_MOCK_SUITES,
        *(["agent_live"] if live else []),
    ]
    if not chosen:
        raise ValueError("At least one benchmark suite is required")
    unknown = sorted(set(chosen) - set(ALL_SUITES))
    if unknown:
        raise ValueError(f"Unknown benchmark suites: {unknown}")
    if "agent_live" in chosen and not live:
        raise ValueError("agent_live requires explicit live=True (CLI --live-llm)")
    if "agent_live" in chosen and not model_name:
        raise ValueError("Live benchmark requires a model name")
    uses_live = "agent_live" in chosen

    pricing = {
        "input": input_cost_per_million,
        "output": output_cost_per_million,
    }
    live_env_previous = {}
    if uses_live:
        # Fail before any paid request if credentials are absent.
        if base_url:
            if not os.environ.get("ALPHAX_LLM_API_KEY"):
                raise ValueError("Live benchmark requires ALPHAX_LLM_API_KEY for the configured base URL")
        elif not os.environ.get("DEEPSEEK_API_KEY"):
            raise ValueError("Live benchmark requires DEEPSEEK_API_KEY (or explicit base URL + ALPHAX_LLM_API_KEY)")
        live_env_previous = {key: os.environ.get(key) for key in ("ALPHAX_BENCH_MODEL", "ALPHAX_BENCH_BASE_URL")}
        os.environ["ALPHAX_BENCH_MODEL"] = model_name
        if base_url:
            os.environ["ALPHAX_BENCH_BASE_URL"] = base_url
        else:
            os.environ.pop("ALPHAX_BENCH_BASE_URL", None)

    repeats_by_mode = {"fast": 1, "full": 3}
    repeats = repeat_override if repeat_override is not None else repeats_by_mode[mode]
    if repeats < 1:
        raise ValueError("repeat_override must be positive")

    started_at = _utc_now()
    run_started = time.perf_counter()
    meta = {
        "schema_version": SCHEMA_VERSION,
        "benchmark_version": BENCHMARK_VERSION,
        "task_set_version": tasks_set["task_set_version"],
        "task_set_sha256": task_set_sha,
        "mode": mode,
        "seed": seed,
        "started_at": started_at,
        "finished_at": None,
        "duration_s": None,
        "live_llm": bool(uses_live),
        "model": {
            "kind": "live" if uses_live else "mock",
            "name": model_name if uses_live else ScriptedModel.name,
            "version": model_name if uses_live else ScriptedModel.name,
            "token_accounting": "provider_reported_or_null" if uses_live else "utf8_bytes_over_4_estimate",
            "pricing_per_million": pricing,
        },
        "runtime": {
            "python": sys.version,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "numpy": np.__version__,
            "pandas": pd.__version__,
            "git_commit": _repo_commit(),
        },
        "datasets": {},
        "suites": chosen,
        "repeats_override": repeat_override,
        "command": " ".join(sys.argv),
    }
    rows: list[dict] = []
    run_state: dict = {"datasets": meta["datasets"], "pricing": pricing}
    try:
        for suite in chosen:
            if suite == "agent_runtime":
                rows.extend(_run_agent_suite(tasks_set, mode, repeats, seed, run_state))
            elif suite == "session_reliability":
                rows.extend(_run_session_suite(tasks_set, mode, repeats, seed, run_state))
            elif suite == "domain_constraints":
                rows.extend(_run_domain_suite(tasks_set, mode, repeats, seed, run_state))
            elif suite == "performance":
                rows.extend(_run_performance_suite(tasks_set, mode, repeats, seed, run_state))
            elif suite == "research_bench":
                rows.extend(_run_research_bench_suite(tasks_set, mode, repeats, seed, run_state))
            elif suite == "agent_live":
                rows.extend(_run_live_suite(tasks_set, mode, repeats, seed, run_state))
            else:
                raise ValueError(f"Unhandled suite: {suite}")
    finally:
        if uses_live:
            for key, value in live_env_previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    finished_at = _utc_now()
    meta.update({
        "finished_at": finished_at,
        "duration_s": time.perf_counter() - run_started,
        "row_count": len(rows),
    })
    run_id = uuid4().hex
    for row in rows:
        row["run_id"] = run_id
    meta["run_id"] = run_id
    return meta, rows


def run_benchmark(*, output_dir: Path, mode: str = "fast", suites: list[str] | None = None,
                  seed: int = 42, live: bool = False, model_name: str = DEFAULT_MODEL_NAME,
                  base_url: str = "", input_cost_per_million: float | None = None,
                  output_cost_per_million: float | None = None, repeat_override: int | None = None,
                  overwrite: bool = False, task_set_path: Path | None = None) -> dict:
    meta, rows = run_suites(
        mode=mode, suites=suites, seed=seed, live=live, model_name=model_name, base_url=base_url,
        input_cost_per_million=input_cost_per_million, output_cost_per_million=output_cost_per_million,
        repeat_override=repeat_override, task_set_path=task_set_path,
    )
    summary = write_results(Path(output_dir), meta, rows, overwrite=overwrite)
    return {"meta": meta, "rows": rows, "summary": summary, "output_dir": str(Path(output_dir))}
