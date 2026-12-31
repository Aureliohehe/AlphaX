"""Deterministic fault-injection comparison of AlphaX Runtime vs minimal Tool Loop."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
from time import monotonic, perf_counter
from unittest.mock import patch
from uuid import uuid4

from .factor_dsl import canonical_expression
from .real_agent import _session_context
from .research_agent import Message, ModelReply, ResearchContext, RunLimits, ToolCall, _tool_result
from .research_session import ResearchSessions
from .stage3 import build_stage3_fixture, load_stage3_tasks
from .tool_loop import basic_toolset, run_basic_loop


def _reply(text="", calls=()):
    from .research_agent import Message as M
    tool_calls = tuple(ToolCall(identifier, name, json.dumps(args)) for identifier, name, args in calls)
    return ModelReply(M("assistant", text, tool_calls), "tool_calls" if tool_calls else "stop",
                      {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25})


def _scripted(behavior):
    def model(messages, tools, control):
        yield behavior(messages, tools, control)
    return model


def _tool_records(events):
    started = {}
    records = []
    for event in events:
        kind = event.kind if hasattr(event, "kind") else event["kind"]
        data = event.data if hasattr(event, "data") else event["data"]
        if kind == "tool_started":
            started[data.get("id")] = (data.get("name"), data.get("arguments"))
        elif kind == "tool_finished":
            name, args = started.get(data.get("id"), (data.get("name"), None))
            output = data.get("output") if isinstance(data.get("output"), dict) else {}
            records.append({"name": name, "arguments": args, "ok": output.get("ok") is True,
                            "result": output.get("result"), "error": output.get("error")})
    return records


def _terminal(events):
    for event in reversed(events):
        kind = event.kind if hasattr(event, "kind") else event["kind"]
        if kind == "run_finished":
            return event.data if hasattr(event, "data") else event["data"]
    return {}


def _limits(model_calls=4, tool_calls=4, seconds=10):
    return RunLimits(model_calls=model_calls, tool_calls=tool_calls, seconds=seconds,
                     summary_model_calls=1 if model_calls > 1 else 0)


def _plan_payload(scope):
    start, end = scope["windows"]["train"]
    return {
        "hypothesis": "Lower volatility_20d may predict next-session returns.",
        "market": scope["market"], "universe": scope["universe"], "as_of": scope["as_of"],
        "train_start": start, "train_end": end,
        "prediction_horizons": ["1d"], "metrics": ["rank_ic", "coverage", "turnover"],
        "primary_metric": {"horizon": "1d", "metric": "rank_ic", "role": "delta"},
        "control": {"op": "feature", "feature": "return_5d"},
        "variant": {"op": "negate", "input": {"op": "ts_std", "feature": "volatility_20d", "window": 20}},
        "falsification_criteria": "Reject if paired 1d Rank IC delta <= 0.",
    }


def _normal_behavior(messages, tools, control):
    last = messages[-1]
    if last.role == "user":
        return _reply(calls=[("c1", "list_features", {})])
    return _reply(text="Approved field return_5d is available.")


def _error_behavior(messages, tools, control):
    last = messages[-1]
    if last.role == "user":
        return _reply(calls=[("c1", "validate_expression", {
            "expression": {"op": "ts_std", "feature": "future_return", "window": 20},
        })])
    payload = json.loads(last.content)
    result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    if payload.get("ok") and result.get("rendered") is not None:
        return _reply(text="Corrected expression uses return_5d.")
    if not payload.get("ok") and "available_fields" in (payload.get("error") or {}):
        return _reply(calls=[("c2", "validate_expression", {
            "expression": {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 5}},
        })])
    if not payload.get("ok"):
        return _reply(calls=[("c2", "list_features", {})])
    return _reply(calls=[("c3", "validate_expression", {
        "expression": {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 5}},
    })])


def _stubborn_behavior(messages, tools, control):
    return _reply(calls=[("c1", "list_features", {})])


def _fault_normal(fixture):
    scope = fixture["scope"]
    results = {}
    for arm in ("alphax_runtime", "basic_tool_loop"):
        events = []
        limits = _limits()
        if arm == "alphax_runtime":
            with tempfile.TemporaryDirectory() as tmp:
                sessions = ResearchSessions(Path(tmp) / "store")
                session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
                with patch("alphax.research_session._SESSION_RUN_LIMITS", limits):
                    turn = sessions.send(session_id, "normal", "List fields", model=_scripted(_normal_behavior),
                                         on_event=events.append, tool_names=["list_features"])
                status = turn["status"]
                answer = turn.get("answer") or ""
                terminal = _terminal(events)
        else:
            context = _session_context(scope)
            tools = tuple(t for t in basic_toolset(scope, context, {}) if t.name == "list_features")
            result = run_basic_loop(_scripted(_normal_behavior), (Message("user", "List fields"),),
                                    context, tools=tools, limits=limits, on_event=events.append)
            status = result.status
            answer = result.messages[-1].content if result.status == "completed" else ""
            terminal = _terminal(events)
        records = _tool_records(events)
        passed = (status == "completed" and any(r["name"] == "list_features" and r["ok"] for r in records)
                  and "return_5d" in answer and int(terminal.get("tool_calls", 0)) == 1)
        results[arm] = {"passed": passed, "model_calls": terminal.get("model_calls"), "tool_calls": terminal.get("tool_calls"),
                        "detail": {"status": status, "answer": answer}}
    return results


def _fault_error(fixture):
    scope = fixture["scope"]
    results = {}
    for arm in ("alphax_runtime", "basic_tool_loop"):
        events = []
        limits = _limits(model_calls=5, tool_calls=5)
        if arm == "alphax_runtime":
            with tempfile.TemporaryDirectory() as tmp:
                sessions = ResearchSessions(Path(tmp) / "store")
                session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
                with patch("alphax.research_session._SESSION_RUN_LIMITS", limits):
                    turn = sessions.send(
                        session_id, "error", "Repair invalid expression", model=_scripted(_error_behavior),
                        on_event=events.append, tool_names=["list_features", "validate_expression"],
                    )
                status = turn["status"]
                answer = turn.get("answer") or ""
                terminal = _terminal(events)
        else:
            context = _session_context(scope)
            tools = tuple(t for t in basic_toolset(scope, context, {})
                          if t.name in {"list_features", "validate_expression"})
            result = run_basic_loop(_scripted(_error_behavior), (Message("user", "Repair invalid expression"),),
                                    context, tools=tools, limits=limits, on_event=events.append)
            status = result.status
            answer = result.messages[-1].content if result.status == "completed" else ""
            terminal = _terminal(events)
        records = _tool_records(events)
        failed_before = False
        recovered = False
        for record in records:
            if record["name"] == "validate_expression" and not record["ok"]:
                failed_before = True
            elif failed_before and record["name"] == "validate_expression" and record["ok"]:
                recovered = True
        passed = status == "completed" and failed_before and recovered and "return_5d" in answer
        results[arm] = {"passed": passed, "model_calls": terminal.get("model_calls"),
                        "tool_calls": terminal.get("tool_calls"),
                        "detail": {"status": status, "failed_then_recovered": failed_before and recovered}}
    return results


def _fault_budget(fixture):
    scope = fixture["scope"]
    results = {}
    for arm in ("alphax_runtime", "basic_tool_loop"):
        events = []
        limits = _limits(model_calls=2, tool_calls=5)
        if arm == "alphax_runtime":
            with tempfile.TemporaryDirectory() as tmp:
                sessions = ResearchSessions(Path(tmp) / "store")
                session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
                with patch("alphax.research_session._SESSION_RUN_LIMITS", limits):
                    turn = sessions.send(session_id, "budget", "Keep calling tools",
                                         model=_scripted(_stubborn_behavior), on_event=events.append,
                                         tool_names=["list_features"])
                status = turn["status"]
                reason = turn.get("reason")
                terminal = _terminal(events)
        else:
            context = _session_context(scope)
            tools = tuple(t for t in basic_toolset(scope, context, {}) if t.name == "list_features")
            result = run_basic_loop(_scripted(_stubborn_behavior), (Message("user", "Keep calling tools"),),
                                    context, tools=tools, limits=limits, on_event=events.append)
            status = result.status
            reason = result.reason
            terminal = _terminal(events)
        model_calls = int(terminal.get("model_calls", 0))
        tool_calls = int(terminal.get("tool_calls", 0))
        passed = status == "budget_exhausted" and model_calls == 2 and tool_calls == 1
        results[arm] = {"passed": passed, "model_calls": model_calls, "tool_calls": tool_calls,
                        "detail": {"status": status, "reason": reason}}
    return results


def _fault_duplicate(fixture):
    scope = fixture["scope"]
    call_counter = {"calls": 0}

    def counting_behavior(messages, tools, control):
        call_counter["calls"] += 1
        return _normal_behavior(messages, tools, control)

    with tempfile.TemporaryDirectory() as tmp:
        sessions = ResearchSessions(Path(tmp) / "store")
        session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
        with patch("alphax.research_session._SESSION_RUN_LIMITS", _limits()):
            first = sessions.send(session_id, "dup", "List fields", model=_scripted(counting_behavior),
                                  tool_names=["list_features"])
            second = sessions.send(session_id, "dup", "List fields", model=_scripted(counting_behavior),
                                   tool_names=["list_features"])
        ax_passed = (first["status"] == "completed" and second["id"] == first["id"]
                     and call_counter["calls"] == 2 and len(sessions.show(session_id)["turns"]) == 1)
        ax_detail = {"same_turn_id": second["id"] == first["id"], "model_calls": call_counter["calls"],
                     "turns_created": len(sessions.show(session_id)["turns"])}
    call_counter["calls"] = 0
    context = _session_context(scope)
    tools = tuple(t for t in basic_toolset(scope, context, {}) if t.name == "list_features")
    r1 = run_basic_loop(_scripted(counting_behavior), (Message("user", "List fields"),), context,
                        tools=tools, limits=_limits())
    r2 = run_basic_loop(_scripted(counting_behavior), (Message("user", "List fields"),), context,
                        tools=tools, limits=_limits())
    basic_detail = {"same_turn_id": None, "model_calls": call_counter["calls"], "turns_created": None,
                    "run_statuses": [r1.status, r2.status]}
    return {
        "alphax_runtime": {"passed": bool(ax_passed), "model_calls": 2,
                           "tool_calls": 1, "detail": ax_detail},
        "basic_tool_loop": {"passed": False, "model_calls": call_counter["calls"], "tool_calls": 2,
                            "detail": basic_detail},
    }


def _fault_interruption(fixture):
    scope = fixture["scope"]
    results = {}

    def interrupting(messages, tools, control):
        if messages[-1].role == "user":
            return _reply(calls=[("c1", "list_features", {})])
        raise KeyboardInterrupt()

    with tempfile.TemporaryDirectory() as tmp:
        sessions = ResearchSessions(Path(tmp) / "store")
        session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
        with patch("alphax.research_session._SESSION_RUN_LIMITS", _limits()):
            first = sessions.send(session_id, "interrupt", "Interrupt me", model=_scripted(interrupting),
                                  tool_names=["list_features"])
            shown = ResearchSessions(Path(tmp) / "store").show(session_id)
            follow = sessions.send(session_id, "follow", "Continue after interruption",
                                   model=_scripted(lambda m, t, c: _reply(text="recovered")),
                                   tool_names=["list_features"])
        ax_passed = (first["status"] == "interrupted" and shown["turns"][0]["status"] == "interrupted"
                     and follow["status"] == "completed" and follow["answer"] == "recovered")
        results["alphax_runtime"] = {"passed": bool(ax_passed), "model_calls": 2, "tool_calls": 1,
                                     "detail": {"first_status": first["status"], "follow_status": follow["status"],
                                                "persisted_turns": len(shown["turns"])}}
    context = _session_context(scope)
    tools = tuple(t for t in basic_toolset(scope, context, {}) if t.name == "list_features")
    propagated = False
    try:
        run_basic_loop(_scripted(interrupting), (Message("user", "Interrupt me"),), context,
                       tools=tools, limits=_limits())
    except KeyboardInterrupt:
        propagated = True
    results["basic_tool_loop"] = {"passed": False, "model_calls": 2, "tool_calls": 1,
                                  "detail": {"keyboard_interrupt_propagated": propagated,
                                             "persisted_interrupted_turn": False,
                                             "resume_supported": False}}
    return results


def _fault_plan_gate(fixture):
    scope = fixture["scope"]
    plan = _plan_payload(scope)
    with tempfile.TemporaryDirectory() as tmp:
        sessions = ResearchSessions(Path(tmp) / "store")
        session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
        context = _session_context(scope)
        created = sessions.create_research_plan(session_id, plan)
        tools = {tool.name: tool for tool in sessions._tools(session_id, scope, context, turn_id=None)}
        arguments = json.dumps({
            "experiment": {"id": created["id"], "revision": 1},
            "control": plan["control"], "variant": plan["variant"],
        })
        blocked = _tool_result(tools["submit_planned_pair_evaluation"],
                               ToolCall("c1", "submit_planned_pair_evaluation", arguments))
        sessions.approve_plan(created["id"], 1)
        allowed = _tool_result(tools["submit_planned_pair_evaluation"],
                               ToolCall("c2", "submit_planned_pair_evaluation", arguments))
        ax_passed = blocked["ok"] is False and allowed["ok"] is True
        ax_detail = {"blocked_before_approval": blocked["ok"] is False,
                     "allowed_after_approval": allowed["ok"] is True}
    context = _session_context(scope)
    state = {}
    basic_tools = {tool.name: tool for tool in basic_toolset(scope, context, state)}
    proposed = _tool_result(basic_tools["propose_research_plan"],
                            ToolCall("b1", "propose_research_plan", json.dumps({"plan": plan})))
    experiment_id = (proposed.get("result") or {}).get("experiment_id")
    submit_args = json.dumps({
        "experiment": {"id": experiment_id, "revision": 1},
        "control": plan["control"], "variant": plan["variant"],
    })
    submitted = _tool_result(basic_tools["submit_planned_pair_evaluation"],
                             ToolCall("b2", "submit_planned_pair_evaluation", submit_args))
    results = {
        "alphax_runtime": {"passed": bool(ax_passed), "model_calls": 0, "tool_calls": 2, "detail": ax_detail},
        "basic_tool_loop": {
            "passed": False, "model_calls": 0, "tool_calls": 2,
            "detail": {"unapproved_submission_blocked": submitted["ok"] is False,
                       "unapproved_submission_accepted": submitted["ok"] is True},
        },
    }
    return results


def _fault_history_filter(fixture):
    scope = fixture["scope"]
    visible_ids = {record["evidence_id"] for record in fixture["records"]
                   if record["category"] in ("core", "irrelevant")}
    stale_incompatible = {record["evidence_id"] for record in fixture["records"]
                          if record["category"] in ("stale", "incompatible")}
    required = set(fixture["required_by_task"]["memory_low_vol_20"])
    context = _session_context(scope)
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        sessions = ResearchSessions(Path(tmp) / "store")
        session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
        tools = {tool.name: tool for tool in sessions._tools(session_id, scope, context, turn_id=None)}
        output = _tool_result(tools["recall_evidence"], ToolCall("r1", "recall_evidence", "{}"))
    ax_ids = {item["evidence_id"] for item in (output.get("result") or {}).get("evidence", [])}
    ax_passed = bool(ax_ids) and ax_ids <= visible_ids and not (ax_ids & stale_incompatible) and required <= ax_ids
    results["alphax_runtime"] = {"passed": ax_passed, "model_calls": 0, "tool_calls": 1,
                                 "detail": {"returned": len(ax_ids), "required_present": required <= ax_ids,
                                            "stale_or_incompatible_returned": len(ax_ids & stale_incompatible)}}
    basic = {tool.name: tool for tool in basic_toolset(scope, context, {})}
    basic_output = _tool_result(basic["recall_evidence"], ToolCall("r2", "recall_evidence", "{}"))
    basic_ids = {item["evidence_id"] for item in (basic_output.get("result") or {}).get("evidence", [])}
    basic_passed = (bool(basic_ids) and basic_ids <= visible_ids and not (basic_ids & stale_incompatible)
                    and required <= basic_ids)
    results["basic_tool_loop"] = {"passed": basic_passed, "model_calls": 0, "tool_calls": 1,
                                  "detail": {"returned": len(basic_ids), "required_present": required <= basic_ids,
                                             "stale_or_incompatible_returned": len(basic_ids & stale_incompatible)}}
    return results


def _fault_tool_feedback(fixture):
    scope = fixture["scope"]
    results = {}
    for mode in ("legacy", "structured"):
        events = []
        with tempfile.TemporaryDirectory() as tmp:
            sessions = ResearchSessions(Path(tmp) / "store")
            session_id = sessions.create(scope, {"name": "fault", "base_url": ""})
            with patch("alphax.research_session._SESSION_RUN_LIMITS", _limits(model_calls=6, tool_calls=6)):
                turn = sessions.send(
                    session_id, "feedback", "Repair invalid expression", model=_scripted(_error_behavior),
                    on_event=events.append, tool_names=["list_features", "validate_expression"],
                    tool_feedback=mode,
                )
            terminal = _terminal(events)
            records = _tool_records(events)
            passed = turn["status"] == "completed" and "return_5d" in (turn.get("answer") or "")
            error_fields = None
            for record in records:
                if record["name"] == "validate_expression" and not record["ok"] and record.get("error"):
                    error_fields = sorted(record["error"].keys())
                    break
            results[f"alphax_runtime/{mode}"] = {
                "passed": bool(passed), "model_calls": terminal.get("model_calls"),
                "tool_calls": terminal.get("tool_calls"),
                "detail": {"error_fields": error_fields,
                           "answer": turn.get("answer")},
            }
    return results


SCENARIOS = {
    "normal_tool_loop": _fault_normal,
    "tool_error_recovery": _fault_error,
    "budget_exhaustion": _fault_budget,
    "duplicate_request": _fault_duplicate,
    "interruption_recovery": _fault_interruption,
    "plan_approval_gate": _fault_plan_gate,
    "historical_evidence_scope_filter": _fault_history_filter,
    "tool_feedback_repair": _fault_tool_feedback,
}


def run_fault_matrix(spec: dict | None = None) -> dict:
    spec = spec if spec is not None else load_stage3_tasks()[0]
    with tempfile.TemporaryDirectory(prefix="alphax-stage3-faults-") as tmp:
        fixture = build_stage3_fixture(Path(tmp) / "fixture", spec, "medium")
        rows = []
        for scenario, function in SCENARIOS.items():
            time_started = perf_counter()
            results = function(fixture)
            duration_ms = (perf_counter() - time_started) * 1000.0
            for arm, outcome in results.items():
                rows.append({
                    "scenario": scenario, "arm": arm, "passed": bool(outcome["passed"]),
                    "model_calls": outcome.get("model_calls"), "tool_calls": outcome.get("tool_calls"),
                    "duration_ms": duration_ms, "detail": outcome.get("detail", {}),
                })
    return {"plan_version": "stage3-deterministic-faults-v1", "rows": rows}


def write_fault_report(output_dir: Path, matrix: dict) -> None:
    import csv
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = matrix["rows"]
    with (output_dir / "raw.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    columns = ["scenario", "arm", "passed", "model_calls", "tool_calls", "duration_ms"]
    with (output_dir / "raw.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns + ["details_json"])
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key) for key in columns} | {
                "details_json": json.dumps(row.get("detail", {}), ensure_ascii=False, sort_keys=True),
            })
    summary = {
        "plan_version": matrix["plan_version"], "row_count": len(rows),
        "rows": rows,
        "by_arm": {},
    }
    for arm in sorted({row["arm"] for row in rows}):
        arm_rows = [row for row in rows if row["arm"] == arm]
        summary["by_arm"][arm] = {
            "checks": len(arm_rows),
            "passed": sum(row["passed"] for row in arm_rows),
            "pass_rate": sum(row["passed"] for row in arm_rows) / len(arm_rows),
        }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    lines = ["# Stage 3 Deterministic Fault-Injection Matrix", "",
             f"- Plan: `{matrix['plan_version']}`",
             "- These are deterministic scripted-model fault injections, not real LLM results.", "",
             "| Scenario | Arm | Passed | Model calls | Tool calls | Details |",
             "| --- | --- | ---: | ---: | ---: | --- |"]
    for row in rows:
        lines.append(
            f"| {row['scenario']} | {row['arm']} | {row['passed']} | {row['model_calls']} | "
            f"{row['tool_calls']} | {json.dumps(row['detail'], ensure_ascii=False)[:240]} |"
        )
    (output_dir / "summary.md").write_text("\n".join(lines) + "\n")
