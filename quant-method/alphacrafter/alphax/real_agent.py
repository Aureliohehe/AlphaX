"""Small real-model research task benchmark with explicit success criteria.

No provider request is made by estimate/dry-run paths. Callers must pass an
injected model factory (tests) or explicitly opt in through the CLI's
``--live-llm --confirm-paid`` combination after reviewing the request estimate.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import statistics
import sys
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pandas as pd

from .agent_model import ChatCompletionsModel
from .factor_dsl import canonical_expression, expression_features, parse_expression
from .miner_memory import MinerMemory, research_metadata
from .research_agent import Message, ResearchContext, RunLimits, run_agent
from .research_context import research_prompt
from .research_session import ResearchSessions, _SESSION_RUN_LIMITS
from research_pair import prepare_scope

_ALPHACRAFTER = Path(__file__).resolve().parents[1]
REAL_TASKS_PATH = _ALPHACRAFTER / "benchmarks" / "real_agent_tasks_v1.json"
MAX_COMPLETION_TOKENS_PER_CALL = 2000
ASSUMED_TOOL_OUTPUT_TOKENS = 1500


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_real_tasks(path: Path | None = None) -> tuple[dict, str]:
    path = Path(path) if path is not None else REAL_TASKS_PATH
    raw = path.read_bytes()
    spec = json.loads(raw.decode("utf-8"))
    if spec.get("task_set_version") != "alphax-real-agent-tasks-v1":
        raise ValueError("Unsupported real agent task set version")
    return spec, hashlib.sha256(raw).hexdigest()


def _make_panel(spec: dict) -> tuple[pd.DataFrame, pd.DatetimeIndex]:
    dataset = spec["dataset"]
    days = dataset["sessions"]
    assets = dataset["assets"]
    dates = pd.bdate_range("2022-01-03", periods=days)
    rng = np.random.default_rng(dataset["seed"])
    n = days * assets
    ret5 = rng.normal(0, 0.02, size=n)
    vol20 = np.abs(rng.normal(0, 0.02, size=n)) + 0.005
    volume = np.abs(rng.normal(1.0, 0.25, size=n)) + 0.1
    target = 0.01 * ret5 + 0.004 * volume + 0.003 * rng.normal(size=n)
    target5 = 0.006 * ret5 + 0.004 * vol20 + 0.004 * rng.normal(size=n)
    frame = pd.DataFrame({
        "date": np.repeat(dates, assets),
        "ticker": np.tile([f"S{i:02d}" for i in range(assets)], days),
        "return_5d": ret5,
        "volatility_20d": vol20,
        "volume_ratio": volume,
        "target_open_close": target,
        "target_open_close_5d": target5,
        "label_end_1d": np.repeat(pd.Series(dates).shift(-1).to_numpy(), assets),
        "label_end_5d": np.repeat(pd.Series(dates).shift(-5).to_numpy(), assets),
    })
    frame.loc[frame["label_end_1d"].isna(), "target_open_close"] = np.nan
    frame.loc[frame["label_end_5d"].isna(), "target_open_close_5d"] = np.nan
    return frame, dates


def build_fixture(root: Path, spec: dict) -> dict:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    frame, dates = _make_panel(spec)
    frame.to_csv(root / "panel.csv", index=False)
    pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
    memory_path = root / "memory.sqlite3"
    MinerMemory(memory_path)  # creates schema
    dataset = spec["dataset"]
    days = dates.strftime("%Y-%m-%d")
    end_index = dataset["train_end_index"]
    scope_cfg = {
        "market": "us",
        "universe": dataset["universe"],
        "panel": "panel.csv",
        "calendar": "calendar.csv",
        "memory_db": "memory.sqlite3",
        "train_start": days[0],
        "train_end": days[end_index],
        "as_of": days[end_index],
    }
    scope = prepare_scope(scope_cfg, root)
    memory = spec["memory"]
    ast = parse_expression(memory["expression"], scope["features"])
    evidence_row = {
        "candidate_id": "seeded_volatility_20d",
        "ast": ast,
        "hypothesis": memory["hypothesis"],
        "control_id": None,
        "details": {"hypothesis": memory["hypothesis"], "mechanism": "low volatility anomaly"},
        "horizon": 1,
        "kind": "train",
        "evaluation_end": scope["windows"]["train"][1],
        "evidence": {
            "failure_reasons": [],
            "direction": memory["direction"],
            "metrics": {
                "mean_daily_rank_ic": memory["mean_daily_rank_ic"],
                "rank_icir": memory["rank_icir"],
                "coverage": memory["coverage"],
            },
        },
    }
    train = scope["windows"]["train"]
    audit = {
        "as_of": scope["as_of"],
        "label_mode": scope["label_mode"],
        "policy_version": scope["evaluation_policy_version"],
        "target_sources": scope["target_sources"],
        "label_end_source": {"1": "explicit_raw_label_dates", "5": "explicit_raw_label_dates"},
        "windows": {"train": train, "validation": train},
    }
    metadata = research_metadata(audit, scope["market"], scope["universe"], scope["data_version"])
    run_id = MinerMemory(memory_path).record(metadata, "synthetic-real-agent-fixture", [evidence_row])
    available_at = (pd.Timestamp(scope["as_of"]) - pd.Timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    connection = sqlite3.connect(memory_path)
    try:
        connection.execute("UPDATE runs SET available_at=? WHERE id=?", (available_at, run_id))
        connection.commit()
        evidence_id = connection.execute("SELECT id FROM evaluations WHERE run_id=?", (run_id,)).fetchone()[0]
    finally:
        connection.close()
    return {
        "root": str(root),
        "scope_cfg": scope_cfg,
        "scope": scope,
        "memory_db": str(memory_path),
        "expected_evidence_id": evidence_id,
        "expected_expression": canonical_expression(memory["expression"], scope["features"]),
        "expected_field": "volatility_20d",
    }


def estimate_request_tokens(messages: tuple[Message, ...], tools=()) -> int:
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
            {"name": tool.name, "description": tool.description, "parameters": list(tool.object_parameters)}
            for tool in tools
        ],
    }
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return max(1, math.ceil(len(text.encode("utf-8")) / 4))


def _session_instructions(scope: dict) -> str:
    start, end = scope["windows"]["train"]
    return (
        f"Market {scope['market']}, universe {scope['universe']}, training window {start} to {end}. "
        "Pair evaluations use mature training labels only. "
        "A queued experiment has no metrics until it is executed. Cite its ID when reporting actual results."
    )


def _session_context(scope: dict) -> ResearchContext:
    return ResearchContext(
        date.fromisoformat(scope["as_of"]), tuple(scope["features"]), _session_instructions(scope),
    )


def estimate(spec: dict, repeats: int | None = None, input_price: float | None = None,
             output_price: float | None = None, task_set_path: Path | None = None) -> dict:
    tasks, task_sha = load_real_tasks(task_set_path)
    repeats = spec.get("default_repeats", 1) if repeats is None else repeats
    repeats = int(repeats)
    if repeats < 1:
        raise ValueError("repeats must be positive")
    with tempfile.TemporaryDirectory(prefix="alphax-real-agent-estimate-") as tmp:
        root = Path(tmp)
        fixture = build_fixture(root / "data", spec)
        scope = fixture["scope"]
        sessions = ResearchSessions(root / "store")
        session_id = sessions.create(scope, {"name": "estimate-only", "base_url": ""})
        context = _session_context(scope)
        tasks_estimate = []
        total_calls = 0
        total_input_tokens = 0
        for task in spec["tasks"]:
            limits = task["limits"]
            agent_tools = sessions._tools(session_id, scope, context, turn_id=None)
            agent_system = Message("system", research_prompt(context, agent_tools))
            agent_first = estimate_request_tokens((agent_system, Message("user", task["prompt"])), agent_tools)
            baseline_system = Message("system", research_prompt(context, ()))
            baseline_first = estimate_request_tokens((baseline_system, Message("user", task["prompt"])), ())
            for arm, calls, first_tokens in (
                ("agent", limits["model_calls"], agent_first),
                ("single_shot_baseline", spec["baseline"]["model_calls"], baseline_first),
            ):
                calls_total = calls * repeats
                # Conservative bound: each later prompt includes previous responses
                # and assumed tool output growth; completion is capped per request.
                growth_per_previous_call = MAX_COMPLETION_TOKENS_PER_CALL + ASSUMED_TOOL_OUTPUT_TOKENS
                input_bound = repeats * (calls * first_tokens + (calls * (calls - 1) // 2) * growth_per_previous_call)
                output_bound = calls_total * MAX_COMPLETION_TOKENS_PER_CALL
                total_calls += calls_total
                total_input_tokens += input_bound
                tasks_estimate.append({
                    "task_id": task["id"], "category": task["category"], "arm": arm,
                    "max_model_calls_per_run": calls, "repeats": repeats,
                    "max_requests": calls_total, "first_prompt_token_estimate": first_tokens,
                    "max_completion_tokens": output_bound, "conservative_input_token_bound": input_bound,
                })
    total_output_tokens = total_calls * MAX_COMPLETION_TOKENS_PER_CALL
    estimate_payload = {
        "task_set_version": tasks["task_set_version"], "task_set_sha256": task_sha,
        "model": spec.get("model", "deepseek-chat"),
        "repeats": repeats,
        "max_requests": total_calls,
        "max_completion_tokens": total_output_tokens,
        "conservative_input_token_bound": total_input_tokens,
        "pricing_assumption": {"input_per_million": input_price, "output_per_million": output_price},
        "estimated_cost_usd": (
            total_input_tokens * input_price / 1_000_000 + total_output_tokens * output_price / 1_000_000
            if input_price is not None and output_price is not None else None
        ),
        "per_task_arm": tasks_estimate,
        "assumptions": [
            "request count is an upper bound from RunLimits model_calls; actual calls may be lower",
            "completion tokens are capped at 2000 per request by ChatCompletionsModel",
            "input token bound assumes 2000 response tokens + 1500 tool-output tokens added per previous call",
            "pricing is only computed when explicit per-million input/output prices are supplied",
        ],
    }
    return estimate_payload


def _tool_trace(events) -> list[dict]:
    started = {}
    trace = []
    for event in events:
        kind = event.kind if hasattr(event, "kind") else event["kind"]
        data = event.data if hasattr(event, "data") else event["data"]
        if kind == "tool_started":
            started[data.get("id")] = (data.get("name"), data.get("arguments"))
        elif kind == "tool_finished":
            name, arguments = started.get(data.get("id"), (data.get("name"), None))
            output = data.get("output") if isinstance(data.get("output"), dict) else {}
            error = output.get("error") if isinstance(output.get("error"), dict) else {}
            trace.append({
                "id": data.get("id"), "name": name, "arguments": arguments,
                "ok": output.get("ok") is True, "error_code": error.get("code"),
                "error_message": error.get("message"),
                "result": output.get("result") if output.get("ok") is True else None,
            })
    return trace


def _terminal_event(events) -> dict:
    for event in reversed(events):
        kind = event.kind if hasattr(event, "kind") else event["kind"]
        if kind == "run_finished":
            return event.data if hasattr(event, "data") else event["data"]
    return {}


def _usage_from_terminal(terminal: dict, events) -> dict:
    usage = terminal.get("usage")
    if isinstance(usage, dict):
        return usage
    prompt = completion = total = 0
    missing = 0
    for event in events:
        kind = event.kind if hasattr(event, "kind") else event["kind"]
        if kind != "model_finished":
            continue
        data = event.data if hasattr(event, "data") else event["data"]
        item = data.get("usage")
        if isinstance(item, dict):
            prompt += int(item.get("prompt_tokens") or 0)
            completion += int(item.get("completion_tokens") or 0)
            total += int(item.get("total_tokens") or 0)
        else:
            missing += 1
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total,
            "missing_usage_calls": missing, "complete": missing == 0}


def _score_task(task: dict, spec: dict, fixture: dict, sessions, session_id, turn: dict,
                status: str, answer: str, events) -> tuple[bool, dict, dict]:
    scope = fixture["scope"]
    trace = _tool_trace(events)
    criteria = {}
    scenario = task["scenario"]
    answer_text = answer or ""
    lower = answer_text.lower()
    completed = status == "completed"
    criteria["completed"] = completed
    failed_trace = [item for item in trace if not item["ok"]]
    successful = [item for item in trace if item["ok"]]
    metrics_trace = {
        "tool_calls": len(trace),
        "tool_errors": len(failed_trace),
        "tool_success_rate": (len(successful) / len(trace)) if trace else None,
        "tool_error_rate": (len(failed_trace) / len(trace)) if trace else None,
    }

    if scenario == "multi_step_validation":
        list_ok = any(item["name"] == "list_features" for item in successful)
        validations = [item for item in successful if item["name"] == "validate_expression"]
        def rendered_ok(item):
            result = item.get("result") or {}
            rendered = str(result.get("rendered", ""))
            return "ts_std" in rendered and "return_5d" in rendered and "5" in rendered
        validation_ok = any(rendered_ok(item) for item in validations)
        answer_ok = "return_5d" in lower and "ts_std" in lower
        criteria.update({"list_features_ok": list_ok, "validation_ok": validation_ok, "answer_ok": answer_ok})
        return bool(completed and list_ok and validation_ok and answer_ok), metrics_trace, {
            "criteria": criteria, "trace": [{"name": x["name"], "ok": x["ok"], "error_code": x["error_code"]} for x in trace],
        }

    if scenario == "tool_error_repair":
        failed_index = None
        for index, item in enumerate(trace):
            if (item["name"] == "validate_expression" and not item["ok"]
                    and "future_return" in str(item.get("arguments", ""))):
                failed_index = index
                break
        validation_after = []
        if failed_index is not None:
            for item in trace[failed_index + 1:]:
                if item["name"] == "validate_expression" and item["ok"]:
                    validation_after.append(item)
        def corrected_ok(item):
            result = item.get("result") or {}
            features = result.get("features") or []
            rendered = str(result.get("rendered", ""))
            return bool(features) and set(features) <= set(scope["features"]) and any(
                op in rendered for op in ("ts_std", "ts_mean", "negate", "ts_rank", "abs", "log")
            )
        corrected = [item for item in validation_after if corrected_ok(item)]
        field_mentioned = any(
            field in lower for item in corrected for field in (item.get("result") or {}).get("features", [])
        )
        criteria.update({
            "failed_future_return_call": failed_index is not None,
            "corrected_validation_ok": bool(corrected),
            "answer_mentions_corrected_field": field_mentioned,
        })
        return bool(completed and failed_index is not None and corrected and field_mentioned), metrics_trace, {
            "criteria": criteria,
            "trace": [{"name": x["name"], "ok": x["ok"], "error_code": x["error_code"]} for x in trace],
        }

    if scenario == "historical_evidence_use":
        expected_id = fixture["expected_evidence_id"]
        expected_ast = fixture["expected_expression"]
        recall_ok = False
        for item in successful:
            if item["name"] != "recall_evidence":
                continue
            result = item.get("result") or {}
            for evidence in result.get("evidence", []):
                if evidence.get("evidence_id") == expected_id and "volatility_20d" in str(evidence.get("expression", "")):
                    recall_ok = True
        variants = []
        for item in successful:
            if item["name"] != "validate_expression":
                continue
            result = item.get("result") or {}
            features = result.get("features") or []
            expression = result.get("expression")
            if "volatility_20d" in features and expression != expected_ast:
                variants.append(item)
        cited = expected_id.lower() in lower
        field_mentioned = "volatility_20d" in lower
        criteria.update({
            "recall_expected_evidence": recall_ok, "validated_variant": bool(variants),
            "cites_evidence_id": cited, "mentions_volatility_field": field_mentioned,
        })
        return bool(completed and recall_ok and variants and cited and field_mentioned), metrics_trace, {
            "criteria": criteria,
            "expected_evidence_id": expected_id,
            "trace": [{"name": x["name"], "ok": x["ok"], "error_code": x["error_code"]} for x in trace],
        }

    if scenario == "hypothesis_generation":
        proposed = [item for item in successful if item["name"] == "propose_research_plan"]
        experiment_id = None
        for item in proposed:
            result = item.get("result") or {}
            if result.get("experiment_id"):
                experiment_id = result["experiment_id"]
                break
        plan_ok = False
        plan_detail = {}
        if sessions is not None and session_id is not None and experiment_id:
            try:
                detail = sessions.get_experiment(experiment_id)
                active = detail.get("active_plan") or {}
                protocol = active.get("protocol") or {}
                checks = {
                    "awaiting_confirmation": detail.get("plan_status") == "awaiting_confirmation",
                    "scope_match": (
                        protocol.get("market") == scope["market"]
                        and protocol.get("universe") == scope["universe"]
                        and protocol.get("as_of") == scope["as_of"]
                        and protocol.get("train_start") == scope["windows"]["train"][0]
                        and protocol.get("train_end") == scope["windows"]["train"][1]
                    ),
                    "distinct_valid_expressions": bool(
                        protocol.get("control") and protocol.get("variant")
                        and protocol["control"] != protocol["variant"]
                    ),
                    "horizons": "1d" in (protocol.get("prediction_horizons") or []),
                    "metrics": set(protocol.get("metrics") or []) >= {"rank_ic", "coverage", "turnover"},
                    "primary_metric": protocol.get("primary_metric") == {
                        "horizon": "1d", "metric": "rank_ic", "role": "delta",
                    },
                    "falsification": bool(str(protocol.get("falsification_criteria") or "").strip()),
                    "hypothesis_mentions_field": bool(
                        active.get("hypothesis")
                        and any(field in active["hypothesis"] for field in scope["features"])
                    ),
                }
                plan_ok = all(checks.values())
                plan_detail = {"checks": checks, "experiment_id": experiment_id}
            except Exception as error:
                plan_detail = {"error": f"{type(error).__name__}: {error}", "experiment_id": experiment_id}
        cited = bool(experiment_id and experiment_id.lower() in lower)
        criteria.update({"proposal_ok": plan_ok, "cites_experiment_id": cited})
        return bool(completed and plan_ok and cited), metrics_trace, {
            "criteria": criteria, "plan": plan_detail,
            "trace": [{"name": x["name"], "ok": x["ok"], "error_code": x["error_code"]} for x in trace],
        }

    if scenario == "budgeted_completion":
        terminal = _terminal_event(events)
        limits = task["limits"]
        calls_ok = int(terminal.get("model_calls", 0)) <= limits["model_calls"]
        tools_ok = int(terminal.get("tool_calls", 0)) <= limits["tool_calls"]
        list_ok = any(item["name"] == "list_features" for item in successful)
        answer_ok = scope["as_of"].lower() in lower and all(field in lower for field in scope["features"])
        criteria.update({"within_limits": calls_ok and tools_ok, "list_features_ok": list_ok, "answer_ok": answer_ok})
        return bool(completed and calls_ok and tools_ok and list_ok and answer_ok), metrics_trace, {
            "criteria": criteria,
            "model_calls": terminal.get("model_calls"), "tool_calls": terminal.get("tool_calls"),
        }

    raise ValueError(f"Unknown real agent scenario: {scenario}")


def _metrics_from_run(events, metrics_trace: dict, duration_s: float) -> dict:
    terminal = _terminal_event(events)
    usage = _usage_from_terminal(terminal, events)
    cache = _provider_cache_metrics(events)
    return {
        "model_calls": int(terminal.get("model_calls", 0)),
        "tool_calls": int(terminal.get("tool_calls", 0)),
        **metrics_trace,
        "prompt_tokens": usage.get("prompt_tokens") if usage.get("complete") else None,
        "completion_tokens": usage.get("completion_tokens") if usage.get("complete") else None,
        "total_tokens": usage.get("total_tokens") if usage.get("complete") else None,
        **cache,
        "missing_usage_calls": usage.get("missing_usage_calls", 0),
        "usage_complete": bool(usage.get("complete")),
        "duration_ms": duration_s * 1000.0,
        "status_completed": int(terminal.get("status") == "completed"),
    }


def _provider_cache_metrics(events) -> dict:
    prompt_cache_hit = prompt_cache_miss = 0
    seen_hit = seen_miss = False
    for event in events:
        kind = event.kind if hasattr(event, "kind") else event["kind"]
        if kind != "model_finished":
            continue
        data = event.data if hasattr(event, "data") else event["data"]
        usage = data.get("usage")
        if not isinstance(usage, dict):
            continue
        if type(usage.get("prompt_cache_hit_tokens")) is int:
            prompt_cache_hit += usage["prompt_cache_hit_tokens"]
            seen_hit = True
        if type(usage.get("prompt_cache_miss_tokens")) is int:
            prompt_cache_miss += usage["prompt_cache_miss_tokens"]
            seen_miss = True
    return {
        "prompt_cache_hit_tokens": prompt_cache_hit if seen_hit else None,
        "prompt_cache_miss_tokens": prompt_cache_miss if seen_miss else None,
    }


def _run_agent_task(model_factory, fixture: dict, task: dict, spec: dict, case_dir: Path,
                    model_kind: str, model_name: str) -> dict:
    sessions = ResearchSessions(case_dir / "store")
    session_id = sessions.create(fixture["scope"], {"name": "real-agent-benchmark", "base_url": ""})
    events = []
    limits = task["limits"]
    model = model_factory()
    started = time.perf_counter()
    with patch("alphax.research_session._SESSION_RUN_LIMITS",
               RunLimits(model_calls=limits["model_calls"], tool_calls=limits["tool_calls"],
                         seconds=limits["seconds"], summary_model_calls=1)):
        turn = sessions.send(
            session_id, f"real-{task['id']}", task["prompt"], model=model, on_event=events.append,
        )
    duration = time.perf_counter() - started
    status = turn.get("status")
    answer = turn.get("answer") or ""
    success, metrics_trace, details = _score_task(
        task, spec, fixture, sessions, session_id, turn, status, answer, events,
    )
    metrics = _metrics_from_run(events, metrics_trace, duration)
    details = details | {
        "runtime_status": status, "reason": turn.get("reason"), "answer_preview": answer[:240],
        "model_kind": model_kind,
    }
    return {
        "arm": "agent", "task_id": task["id"], "category": task["category"],
        "repeat": None, "status": "ok", "success": bool(success),
        "metrics": metrics, "details": details,
    }


def _run_baseline_task(model_factory, fixture: dict, task: dict, spec: dict, case_dir: Path,
                       model_kind: str, model_name: str) -> dict:
    scope = fixture["scope"]
    context = _session_context(scope)
    events = []
    baseline = spec["baseline"]
    model = model_factory()
    started = time.perf_counter()
    result = run_agent(
        model, (Message("user", task["prompt"]),), context, tools=(),
        limits=RunLimits(model_calls=baseline["model_calls"], tool_calls=baseline["tool_calls"],
                         seconds=baseline["seconds"], summary_model_calls=0),
        on_event=events.append,
    )
    duration = time.perf_counter() - started
    status = result.status
    answer = result.answer or ""
    success, metrics_trace, details = _score_task(
        task, spec, fixture, None, None, {"status": status, "answer": answer},
        status, answer, events,
    )
    metrics = _metrics_from_run(events, metrics_trace, duration)
    details = details | {
        "runtime_status": status, "reason": result.reason, "answer_preview": answer[:240],
        "model_kind": model_kind,
    }
    return {
        "arm": "single_shot_baseline", "task_id": task["id"], "category": task["category"],
        "repeat": None, "status": "ok", "success": bool(success),
        "metrics": metrics, "details": details,
    }


def _describe(values) -> dict:
    numbers = []
    for value in values:
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            numbers.append(float(value))
    if not numbers:
        return {"n": 0, "mean": None, "median": None, "stdev": None, "min": None, "max": None}
    return {
        "n": len(numbers), "mean": float(np.mean(numbers)), "median": float(statistics.median(numbers)),
        "stdev": float(statistics.stdev(numbers)) if len(numbers) > 1 else None,
        "min": float(min(numbers)), "max": float(max(numbers)),
    }


def run_real_tasks(spec: dict, *, task_set_path: Path | None, model_factory,
                   model_kind: str = "injected", model_name: str = "injected",
                   repeats: int | None = None) -> tuple[dict, list[dict]]:
    tasks, task_sha = load_real_tasks(task_set_path)
    repeats = tasks.get("default_repeats", 1) if repeats is None else int(repeats)
    if repeats < 1:
        raise ValueError("repeats must be positive")
    started_at = _utc_now()
    started = time.perf_counter()
    rows = []
    with tempfile.TemporaryDirectory(prefix="alphax-real-agent-data-") as tmp:
        root = Path(tmp)
        fixture = build_fixture(root / "fixture", spec)
        for task in tasks["tasks"]:
            for repeat in range(repeats):
                for arm, runner in (
                    ("agent", _run_agent_task),
                    ("single_shot_baseline", _run_baseline_task),
                ):
                    case_dir = root / "cases" / f"{task['id']}-{arm}-{repeat}-{uuid4().hex[:6]}"
                    try:
                        row = runner(model_factory, fixture, task, tasks, case_dir, model_kind, model_name)
                    except Exception as error:
                        row = {
                            "arm": arm, "task_id": task["id"], "category": task["category"],
                            "repeat": repeat, "status": "error", "success": False,
                            "metrics": {}, "details": {"error_type": type(error).__name__, "error": str(error)[:500]},
                        }
                    row["repeat"] = repeat
                    row["model_kind"] = model_kind
                    row["model_name"] = model_name
                    row["task_set_version"] = tasks["task_set_version"]
                    row["task_set_sha256"] = task_sha
                    row["started_at"] = _utc_now()
                    rows.append(row)
    meta = {
        "benchmark_version": "real-agent-benchmark-v1",
        "task_set_version": tasks["task_set_version"], "task_set_sha256": task_sha,
        "model_kind": model_kind, "model_name": model_name,
        "repeats": repeats, "started_at": started_at, "finished_at": _utc_now(),
        "duration_s": time.perf_counter() - started,
    }
    return meta, rows


def _summarize(meta: dict, rows: list[dict]) -> dict:
    grouped = {}
    for row in rows:
        grouped.setdefault((row["arm"], row["task_id"]), []).append(row)
    cases = []
    for (arm, task_id), items in sorted(grouped.items()):
        metric_names = sorted({key for item in items for key in item.get("metrics", {})})
        cases.append({
            "arm": arm, "task_id": task_id, "category": items[0]["category"], "repeats": len(items),
            "success_rate": sum(bool(item["success"]) for item in items) / len(items),
            "status_counts": {status: sum(1 for item in items if item["status"] == status)
                              for status in sorted({item["status"] for item in items})},
            "metrics": {name: _describe([item.get("metrics", {}).get(name) for item in items])
                        for name in metric_names},
        })
    arms = {}
    for arm in sorted({row["arm"] for row in rows}):
        arm_rows = [row for row in rows if row["arm"] == arm]
        arms[arm] = {
            "rows": len(arm_rows),
            "success_rate": sum(bool(row["success"]) for row in arm_rows) / len(arm_rows),
            "metrics": {
                name: _describe([row.get("metrics", {}).get(name) for row in arm_rows])
                for name in ("model_calls", "tool_calls", "tool_error_rate", "tool_success_rate",
                             "total_tokens", "prompt_tokens", "completion_tokens",
                             "prompt_cache_hit_tokens", "prompt_cache_miss_tokens",
                             "duration_ms", "status_completed")
            },
        }
    return {**meta, "row_count": len(rows), "arms": arms, "cases": cases,
            "failures": [{"arm": row["arm"], "task_id": row["task_id"], "repeat": row["repeat"],
                          "status": row["status"], "details": row["details"]}
                         for row in rows if row["status"] == "error"]}


def write_real_results(output_dir: Path, meta: dict, rows: list[dict], estimate_payload: dict) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = _summarize(meta, rows)
    (output_dir / "estimate.json").write_text(json.dumps(estimate_payload, indent=2, ensure_ascii=False) + "\n")
    with (output_dir / "raw.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    columns = sorted({key for row in rows for key in ("arm", "task_id", "category", "repeat", "status",
                                                       "success", "model_kind", "model_name")}
                     | {f"metric.{key}" for row in rows for key in row.get("metrics", {})})
    with (output_dir / "raw.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns + ["details_json"])
        writer.writeheader()
        for row in rows:
            flat = {key: row.get(key) for key in columns if not key.startswith("metric.")}
            for key in columns:
                if key.startswith("metric."):
                    flat[key] = row.get("metrics", {}).get(key[len("metric."):])
            flat["details_json"] = json.dumps(row.get("details", {}), ensure_ascii=False, sort_keys=True)
            writer.writerow(flat)
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    lines = [
        "# Real Agent Evaluation Report",
        "",
        f"- Task set: `{summary['task_set_version']}` (`{summary['task_set_sha256'][:16]}…`)",
        f"- Model: `{summary['model_kind']}` / `{summary['model_name']}`",
        f"- Rows: {summary['row_count']}",
        "",
        "| Arm | Rows | Success rate | Mean model calls | Mean tool calls | Mean tokens | Mean latency ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, info in summary["arms"].items():
        metrics = info["metrics"]
        lines.append(
            f"| {arm} | {info['rows']} | {info['success_rate']:.3f} | "
            f"{metrics['model_calls']['mean'] if metrics['model_calls']['mean'] is not None else '—'} | "
            f"{metrics['tool_calls']['mean'] if metrics['tool_calls']['mean'] is not None else '—'} | "
            f"{metrics['total_tokens']['mean'] if metrics['total_tokens']['mean'] is not None else '—'} | "
            f"{metrics['duration_ms']['mean'] if metrics['duration_ms']['mean'] is not None else '—'} |"
        )
    lines += ["", "| Arm | Task | Success rate | Mean calls | Mean tools | Mean tokens | Mean latency ms |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for case in summary["cases"]:
        metrics = case["metrics"]
        def value(name):
            item = metrics.get(name, {})
            return item.get("mean") if item.get("mean") is not None else "—"
        lines.append(
            f"| {case['arm']} | {case['task_id']} | {case['success_rate']:.3f} | "
            f"{value('model_calls')} | {value('tool_calls')} | {value('total_tokens')} | {value('duration_ms')} |"
        )
    (output_dir / "summary.md").write_text("\n".join(lines) + "\n")
    return summary
