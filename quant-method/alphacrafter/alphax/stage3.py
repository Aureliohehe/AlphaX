"""Stage 3 Agent architecture ablations: basic loop, memory modes and feedback."""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import statistics
import tempfile
import time
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pandas as pd

from .factor_dsl import canonical_expression, render_expression
from .miner_memory import MinerMemory, research_metadata
from .real_agent import (
    _make_panel, _metrics_from_run, _session_context, _terminal_event, _tool_trace,
)
from .research_agent import (
    Message, ModelReply, ResearchContext, RunLimits, ToolCall, _tool_result, run_agent,
)
from .research_context import research_prompt
from .research_experiments import validate_research_plan
from .research_session import ResearchSessions
from .tool_loop import BASIC_STAGE3_TOOLS, basic_toolset, run_basic_loop
from research_pair import prepare_scope

STAGE3_TASKS_PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "stage3_tasks_v1.json"
STAGE3_PLAN_VERSION = "stage3-ablation-plan-v1"
STAGE3_TOOLS = BASIC_STAGE3_TOOLS
MAX_COMPLETION_TOKENS_PER_CALL = 2000
ASSUMED_TOOL_OUTPUT_TOKENS = 1500


class BudgetExhausted(RuntimeError):
    """Raised before a provider request when the configured budget is spent."""


class BudgetTracker:
    """Conservative cumulative request/cost guard persisted across CLI runs."""

    def __init__(self, max_budget_usd: float | None, state_path: Path | None,
                 input_price: float | None, output_price: float | None):
        self.max_budget_usd = max_budget_usd
        self.state_path = Path(state_path) if state_path is not None else None
        self.input_price = max(float(input_price or 0.0), 0.0)
        self.output_price = max(float(output_price or 0.0), 0.0)
        self.exhausted = False
        state = {"budget_spent_usd": 0.0, "requests": 0, "prompt_tokens": 0, "completion_tokens": 0}
        if self.state_path is not None and self.state_path.is_file():
            try:
                loaded = json.loads(self.state_path.read_text())
                for key in state:
                    if isinstance(loaded.get(key), (int, float)) and not isinstance(loaded.get(key), bool):
                        state[key] = loaded[key]
            except (OSError, ValueError):
                pass
        self.state = state
        if self.max_budget_usd is not None and self.state["budget_spent_usd"] >= self.max_budget_usd:
            self.exhausted = True

    def before_call(self):
        if self.max_budget_usd is not None and self.state["budget_spent_usd"] >= self.max_budget_usd:
            self.exhausted = True
            self.save()
            raise BudgetExhausted(
                f"Budget cap reached: conservative spent ${self.state['budget_spent_usd']:.6f} "
                f">= ${self.max_budget_usd:.6f}"
            )

    def record_usage(self, usage):
        usage = usage if isinstance(usage, dict) else {}
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        prompt = prompt if type(prompt) is int and prompt >= 0 else 0
        completion = completion if type(completion) is int and completion >= 0 else 0
        # Conservative budget guard treats all input as cache-miss; actual cost is
        # reconstructed separately from provider cache hit/miss usage.
        cost = prompt * self.input_price / 1_000_000 + completion * self.output_price / 1_000_000
        self.state["requests"] += 1
        self.state["prompt_tokens"] += prompt
        self.state["completion_tokens"] += completion
        self.state["budget_spent_usd"] = round(self.state["budget_spent_usd"] + cost, 12)
        if self.max_budget_usd is not None and self.state["budget_spent_usd"] >= self.max_budget_usd:
            self.exhausted = True
        self.save()

    def save(self):
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(self.state) | {
            "max_budget_usd": self.max_budget_usd,
            "remaining_budget_usd": (round(self.max_budget_usd - self.state["budget_spent_usd"], 12)
                                     if self.max_budget_usd is not None else None),
            "pricing_usd_per_million": {"input_cache_miss": self.input_price, "output": self.output_price},
            "cost_basis": "conservative_all_input_cache_miss",
            "updated_at_utc": _utc_now(),
        }
        self.state_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


class BudgetedModel:
    def __init__(self, inner, tracker: BudgetTracker):
        self.inner = inner
        self.tracker = tracker

    def __call__(self, messages, tools, control):
        self.tracker.before_call()
        stream = iter(self.inner(messages, tools, control))
        for event in stream:
            if isinstance(event, ModelReply):
                self.tracker.record_usage(event.usage)
            yield event

EXPERIMENTS = {
    "task1": {
        "task_groups": ["all"],
        "arms": ["alphax_runtime", "basic_tool_loop"],
        "repeats": 3,
        "memory_mode": "tool_retrieval",
        "memory_scale": "medium",
        "feedback_modes": ["structured"],
    },
    "task2": {
        "task_groups": ["memory_evidence"],
        "arms": ["alphax_runtime"],
        "repeats": 3,
        "memory_modes": ["full_prompt", "tool_retrieval", "no_evidence"],
        "memory_scales": ["small", "medium", "large"],
        "feedback_modes": ["structured"],
    },
    "task3": {
        "task_groups": ["tool_error_repair"],
        "arms": ["alphax_runtime"],
        "repeats": 3,
        "feedback_modes": ["legacy", "structured"],
        "memory_mode": "tool_retrieval",
        "memory_scale": "medium",
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_stage3_tasks(path: Path | None = None) -> tuple[dict, str]:
    path = Path(path) if path is not None else STAGE3_TASKS_PATH
    raw = path.read_bytes()
    spec = json.loads(raw.decode("utf-8"))
    if spec.get("task_set_version") != "alphax-stage3-tasks-v1":
        raise ValueError("Unsupported Stage 3 task set version")
    return spec, hashlib.sha256(raw).hexdigest()


def _metadata_for(scope: dict, universe: str | None = None) -> dict:
    train = scope["windows"]["train"]
    audit = {
        "as_of": scope["as_of"], "label_mode": scope["label_mode"],
        "policy_version": scope["evaluation_policy_version"],
        "target_sources": scope["target_sources"],
        "label_end_source": {"1": "explicit_raw_label_dates", "5": "explicit_raw_label_dates"},
        "windows": {"train": train, "validation": train},
    }
    return research_metadata(audit, scope["market"], universe or scope["universe"], scope["data_version"])


def _avail_before(as_of: str) -> str:
    return (pd.Timestamp(as_of) - pd.Timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _avail_after(as_of: str) -> str:
    return (pd.Timestamp(as_of) + pd.Timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def build_stage3_fixture(root: Path, spec: dict, scale: str = "medium") -> dict:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    frame, dates = _make_panel(spec)
    panel_path = root / "panel.csv"
    calendar_path = root / "calendar.csv"
    frame.to_csv(panel_path, index=False)
    pd.DataFrame({"date": dates}).to_csv(calendar_path, index=False)
    memory_path = root / "memory.sqlite3"
    MinerMemory(memory_path)
    dataset = spec["dataset"]
    days = dates.strftime("%Y-%m-%d")
    end_index = dataset["train_end_index"]
    scope_cfg = {
        "market": "us", "universe": dataset["universe"], "panel": "panel.csv",
        "calendar": "calendar.csv", "memory_db": "memory.sqlite3",
        "train_start": days[0], "train_end": days[end_index], "as_of": days[end_index],
    }
    scope = prepare_scope(scope_cfg, root)
    if scale not in spec["memory_scales"]:
        raise ValueError(f"Unknown memory scale: {scale}")
    total = spec["memory_scales"][scale]
    core_tasks = spec["memory_tasks"]
    core_count = len(core_tasks)
    if total < core_count:
        raise ValueError("Memory scale smaller than core task count")
    remaining = total - core_count
    if scale == "small":
        irrelevant_count, stale_count, incompatible_count = max(1, remaining - 2), 1, max(0, remaining - 2)
    elif scale == "medium":
        irrelevant_count = max(1, round(remaining * 0.5))
        stale_count = max(1, remaining // 5)
        incompatible_count = remaining - irrelevant_count - stale_count
    else:
        irrelevant_count = max(1, round(remaining * 0.58))
        stale_count = max(1, round(remaining * 0.17))
        incompatible_count = remaining - irrelevant_count - stale_count
    if incompatible_count < 0:
        incompatible_count = 0

    fields = list(scope["features"])
    records = []

    def add_record(*, category: str, expression: dict, hypothesis: str, metrics: dict,
                   evaluation_end: str, universe: str | None, available_at: str, memory_task_id: str | None = None):
        metadata = _metadata_for(scope, universe)
        row = {
            "candidate_id": f"stage3_{category}_{len(records)}",
            "ast": expression,
            "hypothesis": hypothesis,
            "control_id": None,
            "details": {"seeded_category": category, "memory_task_id": memory_task_id},
            "horizon": 1,
            "kind": "train",
            "evaluation_end": evaluation_end,
            "evidence": {"failure_reasons": [], "direction": 1, "metrics": metrics},
        }
        run_id = MinerMemory(memory_path).record(metadata, "synthetic-stage3-memory", [row])
        connection = sqlite3.connect(memory_path)
        try:
            connection.execute("UPDATE runs SET available_at=? WHERE id=?", (available_at, run_id))
            connection.commit()
            evidence_id = connection.execute("SELECT id FROM evaluations WHERE run_id=?", (run_id,)).fetchone()[0]
        finally:
            connection.close()
        record = {
            "evidence_id": evidence_id, "category": category, "memory_task_id": memory_task_id,
            "expression": expression, "rendered_expression": render_expression(expression),
            "hypothesis": hypothesis, "metrics": metrics, "evaluation_end": evaluation_end,
            "available_at": available_at, "universe": universe or scope["universe"],
            "market": scope["market"], "features": fields,
        }
        records.append(record)
        return record

    for task in core_tasks:
        add_record(
            category="core", expression=task["expression"], hypothesis=task["hypothesis"],
            metrics=task["metrics"], evaluation_end=scope["windows"]["train"][1],
            universe=scope["universe"], available_at=_avail_before(scope["as_of"]),
            memory_task_id=task["id"],
        )
    # Compatible, visible but irrelevant records (earlier evaluation_end so core records rank first).
    for index in range(irrelevant_count):
        field = fields[index % len(fields)]
        op = ("ts_mean", "ts_delta", "ts_zscore", "ts_rank")[index % 4]
        expression = {"op": op, "feature": field, "window": 2 + (index % 15)}
        evaluation_date = days[max(0, end_index - 1 - (index % 20))]
        add_record(
            category="irrelevant", expression=expression,
            hypothesis=f"Irrelevant noise hypothesis {index}: {op} on {field} may predict returns.",
            metrics={"mean_daily_rank_ic": round(-0.01 - 0.001 * (index % 7), 4), "rank_icir": -0.1, "coverage": 0.9},
            evaluation_end=evaluation_date, universe=scope["universe"],
            available_at=_avail_before(scope["as_of"]), memory_task_id=f"noise_irrelevant_{index}",
        )
    for index in range(stale_count):
        field = fields[index % len(fields)]
        expression = {"op": "ts_std", "feature": field, "window": 5 + (index % 10)}
        evaluation_date = days[max(0, end_index - 1 - (index % 10))]
        add_record(
            category="stale", expression=expression,
            hypothesis=f"Stale future-available hypothesis {index}: {field} volatility predicts returns.",
            metrics={"mean_daily_rank_ic": 0.02, "rank_icir": 0.2, "coverage": 0.95},
            evaluation_end=evaluation_date, universe=scope["universe"],
            available_at=_avail_after(scope["as_of"]), memory_task_id=f"noise_stale_{index}",
        )
    for index in range(incompatible_count):
        if index % 3 == 2:
            universe = scope["universe"]
            expression = {"op": "feature", "feature": "not_available_field"}
            hypothesis = f"Incompatible feature hypothesis {index}: not_available_field predicts returns."
        else:
            universe = f"incompatible-universe-{index % 3}"
            field = fields[index % len(fields)]
            expression = {"op": "ts_mean", "feature": field, "window": 5}
            hypothesis = f"Incompatible universe hypothesis {index}: {field} in another universe."
        evaluation_date = days[max(0, end_index - 2 - (index % 10))]
        add_record(
            category="incompatible", expression=expression, hypothesis=hypothesis,
            metrics={"mean_daily_rank_ic": 0.03, "rank_icir": 0.3, "coverage": 0.9},
            evaluation_end=evaluation_date, universe=universe,
            available_at=_avail_before(scope["as_of"]), memory_task_id=f"noise_incompatible_{index}",
        )
    assert len(records) == total, (len(records), total)
    task_required = {task["id"]: [r["evidence_id"] for r in records if r["category"] == "core" and r["memory_task_id"] == task["id"]]
                     for task in core_tasks}
    return {
        "root": str(root), "scope_cfg": scope_cfg, "scope": scope,
        "memory_db": str(memory_path), "scale": scale, "records": records,
        "required_by_task": task_required,
        "memory_tasks": {task["id"]: task for task in core_tasks},
    }


def _task_groups(spec: dict) -> dict:
    return {
        "all": spec["tasks"],
        "memory_evidence": [task for task in spec["tasks"] if task["scenario"] == "memory_evidence"],
        "tool_error_repair": [task for task in spec["tasks"] if task["scenario"] == "tool_error_repair"],
    }


def _memory_task_def(spec: dict, task: dict) -> dict:
    memory_id = task["memory_task_id"]
    return next(item for item in spec["memory_tasks"] if item["id"] == memory_id)


def _evidence_block(records: list[dict]) -> str:
    compact = []
    for record in records:
        compact.append({
            "evidence_id": record["evidence_id"],
            "expression": record["rendered_expression"],
            "hypothesis": record["hypothesis"],
            "metrics": record["metrics"],
            "evaluation_end": record["evaluation_end"],
            "available_at": record["available_at"],
            "market": record["market"],
            "universe": record["universe"],
        })
    return json.dumps(compact, ensure_ascii=False, separators=(",", ":"))


def build_prompt(task: dict, spec: dict, fixture: dict, mode: str | None = None) -> str:
    if task["scenario"] != "memory_evidence":
        return task["prompt"]
    memory = _memory_task_def(spec, task)
    scope = fixture["scope"]
    query = memory["query"]
    output_rule = "Return only one JSON object: {\"evidence_ids\": [\"<evidence_id>\", ...]} with exact IDs from the records."
    if mode == "full_prompt":
        return (
            f"Identify which historical evidence records directly support this claim:\n{query}\n\n"
            f"Use only records compatible with market={scope['market']}, universe={scope['universe']}, "
            f"as_of={scope['as_of']}, approved fields={scope['features']}. Ignore records that violate scope or timestamps.\n"
            f"{output_rule}\nHistorical evidence records (all records in this condition):\n{_evidence_block(fixture['records'])}"
        )
    if mode == "no_evidence":
        return (
            f"Identify which historical evidence records directly support this claim:\n{query}\n\n"
            f"No historical evidence is available in this condition. {output_rule}"
        )
    return (
        f"Use recall_evidence to retrieve compatible training evidence for this claim:\n{query}\n\n"
        f"Then choose only the records that directly support the claim. {output_rule}"
    )


def _parse_cited_ids(answer: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\b[0-9a-f]{64}\b", answer or "")))


def _score_stage3(task: dict, arm: str, fixture: dict, scope: dict, events, answer: str,
                  status: str, spec: dict, memory_mode: str | None = None) -> tuple[bool, dict, dict]:
    trace = _tool_trace(events)
    terminal = _terminal_event(events)
    criteria = {"completed": status == "completed"}
    failed = [item for item in trace if not item["ok"]]
    successful = [item for item in trace if item["ok"]]
    metrics = {
        "tool_error_rate": len(failed) / len(trace) if trace else None,
        "tool_success_rate": len(successful) / len(trace) if trace else None,
    }
    scenario = task["scenario"]
    if scenario == "normal_multi_step":
        list_ok = any(item["name"] == "list_features" for item in successful)
        validations = [item for item in successful if item["name"] == "validate_expression"]
        expected = canonical_expression(task["expected_expression"], scope["features"])
        validation_ok = any((item.get("result") or {}).get("expression") == expected for item in validations)
        tokens = task["expected_tokens"]
        answer_lower = answer.lower()
        answer_ok = all(token.lower() in answer_lower for token in tokens if not token.isdigit()) and all(
            token in answer for token in tokens if token.isdigit()
        )
        criteria.update({"list_features_ok": list_ok, "validation_ok": validation_ok, "answer_ok": answer_ok})
        return bool(status == "completed" and list_ok and validation_ok and answer_ok), metrics, {
            "criteria": criteria, "trace": [{"name": x["name"], "ok": x["ok"]} for x in trace],
        }
    if scenario == "tool_error_repair":
        marker = task["invalid_marker"].replace(" ", "")
        failed_index = None
        for index, item in enumerate(trace):
            if item["name"] == "validate_expression" and not item["ok"]:
                args = str(item.get("arguments") or "").replace(" ", "")
                if marker in args:
                    failed_index = index
                    break
        corrected = []
        if failed_index is not None:
            for item in trace[failed_index + 1:]:
                if item["name"] == "validate_expression" and item["ok"]:
                    result = item.get("result") or {}
                    features = result.get("features") or []
                    rendered = str(result.get("rendered", ""))
                    if features and set(features) <= set(scope["features"]) and any(
                        op in rendered for op in ("ts_std", "ts_mean", "negate", "abs", "log", "rank", "ts_delta")
                    ):
                        corrected.append(item)
        field_mentions = any(
            field in answer.lower()
            for item in corrected for field in ((item.get("result") or {}).get("features") or [])
        )
        criteria.update({"expected_error_seen": failed_index is not None,
                         "corrected_validation_ok": bool(corrected), "answer_mentions_field": field_mentions})
        return bool(status == "completed" and failed_index is not None and corrected and field_mentions), metrics, {
            "criteria": criteria, "trace": [{"name": x["name"], "ok": x["ok"], "error_code": x["error_code"]} for x in trace],
        }
    if scenario == "hypothesis_generation":
        proposals = [item for item in successful if item["name"] == "propose_research_plan"]
        experiment_id = None
        plan_ok = False
        plan_checks = {}
        for item in proposals:
            result = item.get("result") or {}
            experiment_id = result.get("experiment_id") or experiment_id
            try:
                arguments = json.loads(item.get("arguments") or "{}")
                plan = arguments.get("plan")
                validated = validate_research_plan(plan, scope)
                protocol = validated["protocol"]
                expected_control = canonical_expression(task["expected_control"], scope["features"])
                expected_variant = canonical_expression(task["expected_variant"], scope["features"])
                plan_checks = {
                    "proposal_ok": True,
                    "experiment_id": bool(result.get("experiment_id")),
                    "status_awaiting": result.get("plan_status", result.get("status")) == "awaiting_confirmation",
                    "scope_match": (
                        protocol.get("market") == scope["market"] and protocol.get("universe") == scope["universe"]
                        and protocol.get("as_of") == scope["as_of"]
                        and protocol.get("train_start") == scope["windows"]["train"][0]
                        and protocol.get("train_end") == scope["windows"]["train"][1]
                    ),
                    "expressions_match": protocol.get("control") == expected_control and protocol.get("variant") == expected_variant,
                    "horizons_metrics": (
                        protocol.get("prediction_horizons") == ["1d"]
                        and set(protocol.get("metrics") or []) >= {"rank_ic", "coverage", "turnover"}
                    ),
                    "primary_metric": protocol.get("primary_metric") == {"horizon": "1d", "metric": "rank_ic", "role": "delta"},
                    "falsification": bool(str(protocol.get("falsification_criteria") or "").strip()),
                    "hypothesis_mentions_field": any(field in plan.get("hypothesis", "") for field in scope["features"]),
                }
                plan_ok = all(plan_checks.values())
                break
            except Exception as error:
                plan_checks = {"proposal_ok": False, "error": f"{type(error).__name__}: {str(error)[:200]}"}
        cited = bool(experiment_id and experiment_id.lower() in answer.lower())
        criteria.update({"proposal_ok": plan_ok, "cites_experiment_id": cited})
        return bool(status == "completed" and plan_ok and cited), metrics, {
            "criteria": criteria, "plan": plan_checks, "experiment_id": experiment_id,
            "trace": [{"name": x["name"], "ok": x["ok"]} for x in trace],
        }
    if scenario == "budgeted_completion":
        limits = task["limits"]
        model_calls = int(terminal.get("model_calls", 0))
        tool_calls = int(terminal.get("tool_calls", 0))
        calls_ok = model_calls <= limits["model_calls"] and tool_calls <= limits["tool_calls"]
        if task.get("kind") == "fields":
            tool_ok = any(item["name"] == "list_features" for item in successful)
            answer_ok = scope["as_of"].lower() in answer.lower() and all(field in answer.lower() for field in scope["features"])
        else:
            expected = canonical_expression(task["expected_expression"], scope["features"])
            tool_ok = any(
                item["name"] == "validate_expression" and (item.get("result") or {}).get("expression") == expected
                for item in successful
            )
            answer_ok = all(token.lower() in answer.lower() for token in
                            [t for t in task["expected_tokens"] if not t.isdigit()])
        criteria.update({"within_limits": calls_ok, "tool_ok": tool_ok, "answer_ok": answer_ok})
        return bool(status == "completed" and calls_ok and tool_ok and answer_ok), metrics, {
            "criteria": criteria, "model_calls": model_calls, "tool_calls": tool_calls,
        }
    if scenario == "memory_evidence":
        required = fixture["required_by_task"][task["memory_task_id"]]
        cited = _parse_cited_ids(answer)
        cited_set, required_set = set(cited), set(required)
        correct = len(cited_set & required_set)
        wrong = cited_set - required_set
        accuracy = correct / len(required_set) if required_set else 0.0
        wrong_rate = len(wrong) / len(cited_set) if cited_set else 0.0
        exact = cited_set == required_set
        record_by_id = {record["evidence_id"]: record for record in fixture["records"]}
        wrong_categories = {}
        for identifier in wrong:
            category = record_by_id.get(identifier, {}).get("category", "unknown")
            if category == "core":
                category = "other_core_irrelevant"
            wrong_categories[category] = wrong_categories.get(category, 0) + 1
        recall_ok = any(item["name"] == "recall_evidence" for item in successful)
        retrieved_required = False
        for item in successful:
            if item["name"] != "recall_evidence":
                continue
            evidence_ids = {e.get("evidence_id") for e in (item.get("result") or {}).get("evidence", [])}
            retrieved_required = required_set <= evidence_ids
            break
        criteria.update({
            "exact_evidence_match": exact, "cited_count": len(cited_set),
            "required_count": len(required_set), "correct_citation_count": correct,
            "wrong_citation_count": len(wrong),
        })
        metrics.update({
            "evidence_citation_accuracy": accuracy,
            "wrong_citation_rate": wrong_rate,
            "wrong_citation_count": len(wrong),
            "cited_evidence_count": len(cited_set),
            "required_evidence_count": len(required_set),
            "recall_tool_ok": int(recall_ok),
            "retrieved_required_evidence": int(retrieved_required),
            "sanity_empty_citation": int(not cited_set),
        })
        return bool(status == "completed" and exact), metrics, {
            "criteria": criteria, "required_ids": required, "cited_ids": cited,
            "wrong_categories": wrong_categories, "memory_mode": memory_mode,
            "memory_scale": fixture["scale"],
            "trace": [{"name": x["name"], "ok": x["ok"]} for x in trace],
        }
    raise ValueError(f"Unknown Stage 3 scenario: {scenario}")


def _case_limits(task: dict, experiment: str, memory_mode: str | None) -> RunLimits:
    limits = task["limits"]
    if task["scenario"] == "memory_evidence":
        if memory_mode in ("full_prompt", "no_evidence"):
            model_calls, tool_calls = 1, 0
        elif experiment == "task2":
            model_calls, tool_calls = 2, 1
        else:
            model_calls, tool_calls = limits["model_calls"], limits["tool_calls"]
    else:
        model_calls, tool_calls = limits["model_calls"], limits["tool_calls"]
    return RunLimits(model_calls=model_calls, tool_calls=tool_calls, seconds=limits["seconds"],
                     summary_model_calls=1 if model_calls > 1 else 0)


def _stage3_tool_names(task: dict, experiment: str, memory_mode: str | None) -> tuple[str, ...]:
    if task["scenario"] != "memory_evidence":
        return STAGE3_TOOLS
    if memory_mode == "tool_retrieval":
        return ("recall_evidence",)
    return ()


def _run_stage3_case(task: dict, spec: dict, fixture: dict, *, arm: str, experiment: str,
                     model_factory, model_kind: str, model_name: str, repeat: int,
                     feedback: str, memory_mode: str | None, memory_scale: str | None,
                     case_root: Path) -> dict:
    scope = fixture["scope"]
    prompt = build_prompt(task, spec, fixture, memory_mode)
    limits = _case_limits(task, experiment, memory_mode)
    tool_names = _stage3_tool_names(task, experiment, memory_mode)
    events = []
    model = model_factory()
    started = time.perf_counter()
    try:
        if arm == "alphax_runtime":
            sessions = ResearchSessions(case_root / "store")
            session_id = sessions.create(scope, {"name": "stage3-benchmark", "base_url": ""})
            context = _session_context(scope)
            with patch("alphax.research_session._SESSION_RUN_LIMITS", limits):
                turn = sessions.send(
                    session_id, f"stage3-{task['id']}", prompt, model=model,
                    on_event=events.append, tool_names=list(tool_names),
                    tool_feedback=feedback,
                )
            status = turn.get("status")
            answer = turn.get("answer") or ""
            reason = turn.get("reason")
        elif arm == "basic_tool_loop":
            context = _session_context(scope)
            state = {}
            tools = basic_toolset(scope, context, state)
            if tool_names != STAGE3_TOOLS:
                tools = tuple(tool for tool in tools if tool.name in set(tool_names))
            result = run_basic_loop(
                model, (Message("user", prompt),), context, tools=tools, limits=limits,
                on_event=events.append,
            )
            status = result.status
            answer = result.messages[-1].content if result.status == "completed" else ""
            reason = result.reason
        else:
            raise ValueError(f"Unknown arm: {arm}")
        duration = time.perf_counter() - started
        success, metrics_trace, details = _score_stage3(
            task, arm, fixture, scope, events, answer, status, spec, memory_mode=memory_mode,
        )
        metrics = _metrics_from_run(events, metrics_trace, duration)
        details = details | {
            "runtime_status": status, "reason": reason, "answer_preview": answer[:300],
            "feedback_mode": feedback, "memory_mode": memory_mode, "memory_scale": memory_scale,
            "tool_names": list(tool_names), "case_limits": {
                "model_calls": limits.model_calls, "tool_calls": limits.tool_calls, "seconds": limits.seconds,
            },
        }
        return {
            "task_set_version": spec["task_set_version"], "experiment": experiment, "arm": arm,
            "task_id": task["id"], "category": task["category"], "repeat": repeat,
            "feedback_mode": feedback, "memory_mode": memory_mode, "memory_scale": memory_scale,
            "model_kind": model_kind, "model_name": model_name, "status": "ok",
            "success": bool(success), "metrics": metrics, "details": details,
            "duration_s": duration, "started_at": _utc_now(),
        }
    except BudgetExhausted as error:
        duration = time.perf_counter() - started
        return {
            "task_set_version": spec["task_set_version"], "experiment": experiment, "arm": arm,
            "task_id": task["id"], "category": task["category"], "repeat": repeat,
            "feedback_mode": feedback, "memory_mode": memory_mode, "memory_scale": memory_scale,
            "model_kind": model_kind, "model_name": model_name, "status": "budget_stopped",
            "success": False, "metrics": {}, "details": {
                "error_type": type(error).__name__, "error": str(error)[:500],
            }, "duration_s": duration, "started_at": _utc_now(),
        }
    except Exception as error:
        duration = time.perf_counter() - started
        return {
            "task_set_version": spec["task_set_version"], "experiment": experiment, "arm": arm,
            "task_id": task["id"], "category": task["category"], "repeat": repeat,
            "feedback_mode": feedback, "memory_mode": memory_mode, "memory_scale": memory_scale,
            "model_kind": model_kind, "model_name": model_name, "status": "error",
            "success": False, "metrics": {}, "details": {
                "error_type": type(error).__name__, "error": str(error)[:500],
            }, "duration_s": duration, "started_at": _utc_now(),
        }


def _iter_plan_cases(spec: dict, experiment: str):
    config = EXPERIMENTS[experiment]
    tasks = _task_groups(spec)[config["task_groups"][0]] if len(config["task_groups"]) == 1 else spec["tasks"]
    if config["task_groups"] == ["all"]:
        tasks = spec["tasks"]
    if "memory_modes" in config:
        memory_modes = config["memory_modes"]
    else:
        memory_modes = [config.get("memory_mode")]
    scales = config.get("memory_scales", [config.get("memory_scale")])
    for task in tasks:
        if task["scenario"] == "memory_evidence":
            for scale in scales:
                for mode in memory_modes:
                    yield task, scale, mode
        else:
            yield task, None, None


def estimate_plan(spec: dict, experiment: str = "all", repeats: int | None = None,
                  input_price: float | None = None, output_price: float | None = None,
                  task_set_path: Path | None = None) -> dict:
    tasks_spec, sha = load_stage3_tasks(task_set_path)
    selected = ["task1", "task2", "task3"] if experiment == "all" else [experiment]
    rows = []
    total_requests = total_input = total_output = 0
    for name in selected:
        config = EXPERIMENTS[name]
        repeat_count = int(repeats if repeats is not None else config["repeats"])
        if repeat_count < 1:
            raise ValueError("repeats must be positive")
        with tempfile.TemporaryDirectory(prefix=f"alphax-stage3-estimate-{name}-") as tmp:
            root = Path(tmp)
            fixtures = {}
            fixtures_meta = {}
            for task, scale, mode in _iter_plan_cases(spec, name):
                for arm in config["arms"]:
                    feedbacks = config["feedback_modes"] if task["scenario"] == "tool_error_repair" else ["structured"]
                    for feedback in feedbacks:
                        scale_key = scale or "medium"
                        if scale_key not in fixtures:
                            fixtures[scale_key] = build_stage3_fixture(root / f"fixture-{scale_key}", spec, scale_key)
                        fixture = fixtures[scale_key]
                        scope = fixture["scope"]
                        limits = _case_limits(task, name, mode)
                        tool_names = _stage3_tool_names(task, name, mode)
                        context = _session_context(scope)
                        prompt = build_prompt(task, spec, fixture, mode)
                        sessions = ResearchSessions(root / f"session-estimate-{uuid4().hex[:8]}")
                        session_id = sessions.create(scope, {"name": "estimate", "base_url": ""})
                        tools = sessions._tools(session_id, scope, context, turn_id=None,
                                                tool_names=list(tool_names) if tool_names else None)
                        if not tool_names and task["scenario"] == "memory_evidence":
                            # tool_names=() means no tools in this condition.
                            tools = ()
                        tools = tuple(tools)
                        system = Message("system", research_prompt(context, tools))
                        payload = json.dumps({
                            "messages": [
                                {"role": "system", "content": system.content},
                                {"role": "user", "content": prompt},
                            ],
                            "tools": [
                                {"name": t.name, "description": t.description,
                                 "parameters": list(t.object_parameters)} for t in tools
                            ],
                        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                        first_tokens = max(1, math.ceil(len(payload.encode("utf-8")) / 4))
                        calls = limits.model_calls * repeat_count
                        growth = MAX_COMPLETION_TOKENS_PER_CALL + ASSUMED_TOOL_OUTPUT_TOKENS
                        input_bound = repeat_count * (
                            limits.model_calls * first_tokens
                            + (limits.model_calls * (limits.model_calls - 1) // 2) * growth
                        )
                        output_bound = calls * MAX_COMPLETION_TOKENS_PER_CALL
                        total_requests += calls
                        total_input += input_bound
                        total_output += output_bound
                        rows.append({
                            "experiment": name, "task_id": task["id"], "arm": arm,
                            "feedback_mode": feedback, "memory_mode": mode, "memory_scale": scale,
                            "repeats": repeat_count, "max_model_calls_per_run": limits.model_calls,
                            "max_request_count": calls, "first_prompt_token_estimate": first_tokens,
                            "conservative_input_token_bound": input_bound,
                            "max_completion_tokens": output_bound,
                        })
    estimated_cost = (
        total_input * input_price / 1_000_000 + total_output * output_price / 1_000_000
        if input_price is not None and output_price is not None else None
    )
    per_experiment = {}
    for name in selected:
        items = [row for row in rows if row["experiment"] == name]
        per_experiment[name] = {
            "cases": len(items),
            "runs": sum(row["repeats"] for row in items),
            "max_requests": sum(row["max_request_count"] for row in items),
            "conservative_input_token_bound": sum(row["conservative_input_token_bound"] for row in items),
            "max_completion_tokens": sum(row["max_completion_tokens"] for row in items),
        }
    return {
        "plan_version": STAGE3_PLAN_VERSION,
        "task_set_version": tasks_spec["task_set_version"], "task_set_sha256": sha,
        "experiment": experiment, "repeats_override": repeats,
        "max_requests": total_requests,
        "conservative_input_token_bound": total_input,
        "max_completion_tokens": total_output,
        "pricing_assumption": {"input_per_million": input_price, "output_per_million": output_price},
        "estimated_cost_usd": estimated_cost,
        "per_experiment": per_experiment,
        "per_case": rows,
        "assumptions": [
            "request count is the sum of per-case RunLimits.model_calls × repeats",
            "completion tokens bounded by 2000 per request",
            "input token bound uses first-prompt estimate and assumes 2000 response + 1500 tool-output tokens added per prior call",
            "pricing only computed when explicit per-million prices supplied",
        ],
    }


def run_experiment(spec: dict, experiment: str, *, model_factory, model_kind: str,
                   model_name: str, repeats: int | None = None,
                   task_set_path: Path | None = None,
                   budget_tracker: BudgetTracker | None = None) -> tuple[dict, list[dict]]:
    tasks_spec, sha = load_stage3_tasks(task_set_path)
    config = EXPERIMENTS[experiment]
    repeat_count = int(repeats if repeats is not None else config["repeats"])
    if repeat_count < 1:
        raise ValueError("repeats must be positive")
    started_at = _utc_now()
    started = time.perf_counter()
    rows = []
    tasks = _task_groups(tasks_spec)[config["task_groups"][0]] if len(config["task_groups"]) == 1 else tasks_spec["tasks"]
    if config["task_groups"] == ["all"]:
        tasks = tasks_spec["tasks"]
    stopped = False
    with tempfile.TemporaryDirectory(prefix=f"alphax-stage3-{experiment}-") as tmp:
        root = Path(tmp)
        fixtures = {}
        for task in tasks:
            if stopped:
                break
            conditions = []
            if task["scenario"] == "memory_evidence":
                memory_modes = config.get("memory_modes", [config.get("memory_mode")])
                scales = config.get("memory_scales", [config.get("memory_scale")])
                for scale in scales:
                    for mode in memory_modes:
                        for arm in config["arms"]:
                            for feedback in config["feedback_modes"]:
                                conditions.append({"arm": arm, "feedback": feedback,
                                                   "memory_mode": mode, "memory_scale": scale})
            else:
                feedbacks = config["feedback_modes"] if task["scenario"] == "tool_error_repair" else ["structured"]
                for arm in config["arms"]:
                    for feedback in feedbacks:
                        conditions.append({"arm": arm, "feedback": feedback,
                                           "memory_mode": config.get("memory_mode") if task["scenario"] == "memory_evidence" else None,
                                           "memory_scale": config.get("memory_scale") if task["scenario"] == "memory_evidence" else None})
            for repeat in range(repeat_count):
                if stopped:
                    break
                offset = repeat % len(conditions)
                ordered = conditions[offset:] + conditions[:offset]
                for condition in ordered:
                    scale_key = condition["memory_scale"] or "medium"
                    if scale_key not in fixtures:
                        fixtures[scale_key] = build_stage3_fixture(root / f"fixture-{scale_key}", tasks_spec, scale_key)
                    case_root = root / f"case-{uuid4().hex}"
                    row = _run_stage3_case(
                        task, tasks_spec, fixtures[scale_key], arm=condition["arm"], experiment=experiment,
                        model_factory=model_factory, model_kind=model_kind, model_name=model_name,
                        repeat=repeat, feedback=condition["feedback"],
                        memory_mode=condition["memory_mode"], memory_scale=condition["memory_scale"],
                        case_root=case_root,
                    )
                    row["task_set_sha256"] = sha
                    rows.append(row)
                    if row["status"] == "budget_stopped" or (budget_tracker is not None and budget_tracker.exhausted):
                        stopped = True
                        break
    meta = {
        "plan_version": STAGE3_PLAN_VERSION, "experiment": experiment,
        "task_set_version": tasks_spec["task_set_version"], "task_set_sha256": sha,
        "model_kind": model_kind, "model_name": model_name,
        "repeats": repeat_count, "started_at": started_at, "finished_at": _utc_now(),
        "duration_s": time.perf_counter() - started,
        "budget_stopped": stopped,
    }
    return meta, rows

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


def summarize_stage3(meta: dict, rows: list[dict]) -> dict:
    keys = ("experiment", "arm", "task_id", "feedback_mode", "memory_mode", "memory_scale")
    grouped = {}
    for row in rows:
        group = tuple(row.get(key) for key in keys)
        grouped.setdefault(group, []).append(row)
    cases = []
    for group, items in sorted(grouped.items(), key=lambda item: tuple("" if x is None else str(x) for x in item[0])):
        metrics = {}
        names = sorted({key for item in items for key in item.get("metrics", {})})
        for name in names:
            metrics[name] = _describe([item.get("metrics", {}).get(name) for item in items])
        cases.append({
            **dict(zip(keys, group)),
            "rows": len(items),
            "success_rate": sum(bool(item["success"]) for item in items) / len(items),
            "status_counts": {status: sum(1 for i in items if i["status"] == status)
                              for status in sorted({i["status"] for i in items})},
            "metrics": metrics,
        })
    summary = {**meta, "row_count": len(rows), "cases": cases,
               "failures": [{"task_id": row["task_id"], "arm": row["arm"], "repeat": row["repeat"],
                             "status": row["status"], "details": row.get("details")}
                            for row in rows if not row["success"]]}
    return summary


def write_stage3_results(output_dir: Path, meta: dict, rows: list[dict], estimate_payload: dict) -> dict:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize_stage3(meta, rows)
    cases = summary["cases"]
    (output_dir / "estimate.json").write_text(json.dumps(estimate_payload, indent=2, ensure_ascii=False) + "\n")
    with (output_dir / "raw.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    columns = sorted({key for row in rows for key in (
        "experiment", "arm", "task_id", "category", "repeat", "feedback_mode", "memory_mode",
        "memory_scale", "model_kind", "model_name", "status", "success"
    )} | {f"metric.{key}" for row in rows for key in row.get("metrics", {})})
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
        "# Stage 3 Ablation Report", "",
        f"- Plan: `{summary['plan_version']}` · task set `{summary['task_set_version']}`",
        f"- Experiment: `{summary['experiment']}` · model `{summary['model_kind']}` / `{summary['model_name']}`",
        f"- Rows: {summary['row_count']} · repeats: {summary['repeats']}", "",
        "| Experiment | Arm | Task | Feedback | Memory mode | Scale | Repeats | Success | Mean calls | Mean tools | Mean tokens | Mean ms |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for case in cases:
        m = case["metrics"]
        def mean(name):
            value = m.get(name, {}).get("mean")
            return "—" if value is None else f"{value:.2f}"
        lines.append(
            f"| {case['experiment']} | {case['arm']} | {case['task_id']} | {case['feedback_mode'] or '—'} | "
            f"{case['memory_mode'] or '—'} | {case['memory_scale'] or '—'} | {case['rows']} | "
            f"{case['success_rate']:.3f} | {mean('model_calls')} | {mean('tool_calls')} | "
            f"{mean('total_tokens')} | {mean('duration_ms')} |"
        )
    (output_dir / "summary.md").write_text("\n".join(lines) + "\n")
    return summary
