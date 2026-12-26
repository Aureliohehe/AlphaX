"""Tests for the JSON Lines bridge used by the TypeScript TUI."""

from __future__ import annotations

from io import StringIO
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from alphax.research_agent import Message, ModelReply, TextDelta, ToolCall
from alphax.research_session import ResearchSessions
from alphax.tui_bridge import BridgeError, TuiBridge


HERE = Path(__file__).resolve().parents[1]


def low_vol(window):
    return {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": window}}


PAIR = {"control": low_vol(2), "variant": low_vol(5)}


def answer(text):
    return ModelReply(Message("assistant", text), "stop")


class FakeModel:
    def __init__(self):
        self.started = False
        self.prompts = []
        self.experiment = None
        self.plan = None

    def __call__(self, messages, tools, control):
        last = messages[-1]
        if last.role == "user":
            prompt = last.content
            self.prompts.append(prompt)
            if prompt == "slow":
                yield TextDelta("partial ")
                self.started = True
                deadline = time.monotonic() + 5
                while not control.cancelled():
                    if time.monotonic() > deadline:
                        raise RuntimeError("Fake model was not cancelled")
                    time.sleep(0.01)
                return
            if prompt == "plan":
                args = {"plan": self.plan}
                yield ModelReply(
                    Message("assistant", "", (ToolCall(
                        "call-plan", "propose_research_plan", json.dumps(args),
                    ),)),
                    "tool_calls",
                )
                return
            if prompt == "eval":
                args = {
                    "experiment": self.experiment,
                    "control": PAIR["control"],
                    "variant": PAIR["variant"],
                }
                yield ModelReply(
                    Message("assistant", "", (ToolCall(
                        "call-1", "submit_planned_pair_evaluation", json.dumps(args),
                    ),)),
                    "tool_calls",
                )
                return
            yield TextDelta("stream ")
            yield answer(f"reply: {prompt}")
        elif last.role == "tool":
            payload = json.loads(last.content)
            result = payload.get("result")
            if isinstance(result, dict) and "evaluation_id" in result:
                yield answer(result["evaluation_id"])
            elif isinstance(result, dict) and "experiment_id" in result:
                yield answer(result["experiment_id"])
            else:
                yield answer("ok")


class BridgeTestBase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        dates = pd.bdate_range("2022-01-03", periods=30)
        rng = np.random.default_rng(98)
        rows = []
        for index, day in enumerate(dates):
            for asset in range(5):
                row = {"date": day, "ticker": f"{asset:03d}",
                       "return_5d": float(rng.normal(0, (asset + 1) / 100))}
                for horizon, name in ((1, "target_open_close"), (5, "target_open_close_5d")):
                    row[f"label_end_{horizon}d"] = dates[index + horizon] if index + horizon < len(dates) else pd.NaT
                    row[name] = asset * .001 + float(rng.normal(0, .002)) if index + horizon < len(dates) else np.nan
                rows.append(row)
        pd.DataFrame(rows).to_csv(self.root / "panel.csv", index=False)
        pd.DataFrame({"date": dates}).to_csv(self.root / "calendar.csv", index=False)
        self.config = {
            "market": "us", "universe": "synthetic",
            "panel": "panel.csv", "calendar": "calendar.csv",
            "as_of": dates[24].date().isoformat(), "train_start": dates[0].date().isoformat(),
            "train_end": dates[18].date().isoformat(),
        }
        self.store = self.root / "store"
        self.events = queue.Queue()
        self.model = FakeModel()
        self.bridge = TuiBridge(self.store, model=self.model, emit=self.events.put)
        self.model.plan = self.plan_payload()
        self.request_counter = 0

    def call(self, method, params=None):
        self.request_counter += 1
        response = self.bridge.handle({"id": f"r{self.request_counter}", "method": method, "params": params or {}})
        if response is None:
            raise AssertionError("bridge returned no response")
        return response

    def create(self, **overrides):
        response = self.call("create_session", {
            "config": self.config | overrides,
            "baseDir": str(self.root),
            "model": {"name": "fake-model", "baseUrl": ""},
        })
        self.assertTrue(response["ok"], response)
        return response["result"]["sessionId"]

    def plan_payload(self, pair=PAIR, hypothesis="Bridge diagnostic plan.", **overrides):
        return {
            "hypothesis": hypothesis,
            "market": self.config["market"],
            "universe": self.config["universe"],
            "as_of": self.config["as_of"],
            "train_start": self.config["train_start"],
            "train_end": self.config["train_end"],
            "prediction_horizons": ["1d", "5d"],
            "metrics": ["rank_ic", "rank_icir", "coverage", "turnover"],
            "primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "delta"},
            "control": pair["control"],
            "variant": pair["variant"],
            "falsification_criteria": "5d delta rank IC <= 0.",
        } | overrides

    def approve_plan(self, session_id, pair=PAIR, hypothesis="Bridge diagnostic plan."):
        created = self.bridge.sessions.create_research_plan(
            session_id, self.plan_payload(pair, hypothesis),
        )
        return self.bridge.sessions.approve_plan(
            created["id"], created["active_revision"],
        )

    def propose_plan(self, request_id="req-plan", pair=PAIR, **overrides):
        self.model.plan = self.plan_payload(pair, **overrides)
        sent = self.call("send", {"prompt": "plan", "requestId": request_id})
        self.assertTrue(sent["ok"], sent)
        events = self.wait_turn(request_id)
        terminal = events[-1]
        self.assertEqual(terminal["event"], "turn_finished", terminal)
        self.assertEqual(terminal["result"]["status"], "completed", terminal)
        return terminal["result"]["answer"]

    def wait_event(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=0.05)
            except queue.Empty:
                continue
            if predicate(event):
                return event
        self.fail("Expected bridge event did not arrive")

    def drain_until(self, predicate, timeout=5.0):
        collected = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            event = self.wait_event(lambda _: True, timeout=0.1) if not collected else None
            if event is not None:
                collected.append(event)
                if predicate(event):
                    return collected
            if time.monotonic() >= deadline:
                break
        self.fail("Expected bridge event sequence did not arrive")

    def wait_turn(self, request_id, timeout=5.0):
        events = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=0.05)
            except queue.Empty:
                continue
            events.append(event)
            if event.get("requestId") == request_id and event.get("event") in ("turn_finished", "turn_failed"):
                return events
        self.fail(f"Turn {request_id} did not finish")

    def wait_evaluation(self, evaluation_id, timeout=10.0):
        events = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                event = self.events.get(timeout=0.05)
            except queue.Empty:
                continue
            events.append(event)
            if event.get("evaluationId") == evaluation_id and event.get("event") in (
                "evaluation_finished", "evaluation_failed",
            ):
                return events
        self.fail(f"Evaluation {evaluation_id} did not finish")

    def tearDown(self):
        try:
            self.bridge.close()
        except Exception:
            pass


class TuiBridgeNavigationTests(BridgeTestBase):
    def test_list_empty_store_returns_empty_list(self):
        response = self.call("list_sessions")
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["result"], [])

    def test_create_opens_and_lists_session_in_newest_first_order(self):
        first = self.create(universe="first")
        with patch("alphax.research_session.utc_now", return_value="2099-01-01T00:00:01+00:00"):
            second = self.create(universe="second")
        self.assertNotEqual(first, second)
        current = self.call("refresh")
        self.assertEqual(current["result"]["show"]["id"], second)
        listed = self.call("list_sessions")
        self.assertTrue(listed["ok"], listed)
        self.assertEqual([row["id"] for row in listed["result"]], [second, first])
        filtered = self.call("list_sessions", {"query": "first"})
        self.assertEqual([row["id"] for row in filtered["result"]], [first])
        opened = self.call("open_session", {"sessionId": first})
        self.assertTrue(opened["ok"], opened)
        self.assertEqual(opened["result"]["show"]["id"], first)
        self.assertEqual(opened["result"]["show"]["branch"]["id"], "main")

    def test_invalid_scope_returns_structured_error_without_creating_session(self):
        response = self.call("create_session", {
            "config": self.config | {"train_start": self.config["as_of"], "train_end": self.config["train_start"]},
            "baseDir": str(self.root),
            "model": {"name": "fake", "baseUrl": ""},
        })
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "invalid_argument")
        self.assertIn("train_start <= train_end <= as_of", response["error"]["message"])
        self.assertEqual(self.call("list_sessions")["result"], [])

    def test_open_unknown_session_and_branch_return_actionable_errors(self):
        missing = self.call("open_session", {"sessionId": "missing"})
        self.assertFalse(missing["ok"])
        self.assertIn("Unknown research session", missing["error"]["message"])
        session_id = self.create()
        missing_branch = self.call("open_session", {"sessionId": session_id, "branchId": "no-such-branch"})
        self.assertFalse(missing_branch["ok"])
        self.assertIn("Unknown branch", missing_branch["error"]["message"])

    def test_fork_and_switch_branch_isolate_history(self):
        session_id = self.create()
        for prompt in ("one", "two"):
            sent = self.call("send", {"prompt": prompt, "requestId": f"req-{prompt}"})
            self.assertTrue(sent["ok"], sent)
            self.wait_turn(f"req-{prompt}")
        show = self.call("refresh")["result"]["show"]
        first_turn = show["turns"][0]["id"]
        forked = self.call("fork_branch", {"fromTurnId": first_turn, "name": "窗口 A"})
        self.assertTrue(forked["ok"], forked)
        branch_id = forked["result"]["branch"]["id"]
        self.assertNotEqual(branch_id, "main")
        self.assertEqual(forked["result"]["show"]["branch"]["id"], branch_id)
        self.assertEqual(len(forked["result"]["show"]["turns"]), 1)
        self.assertEqual(forked["result"]["show"]["turns"][0]["id"], first_turn)
        switched = self.call("switch_branch", {"branchId": "main"})
        self.assertTrue(switched["ok"], switched)
        self.assertEqual(switched["result"]["show"]["branch"]["id"], "main")
        self.assertEqual(len(switched["result"]["show"]["turns"]), 2)

    def test_unicode_prompt_and_structured_diagnostics_keep_stdout_jsonl(self):
        env = {name: value for name, value in os.environ.items()
               if name not in ("DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY")}
        env["ALPHAX_LLM_API_KEY"] = "super-secret-xyz"
        lines = [
            {"id": "1", "method": "list_sessions", "params": {}},
            {"id": "2", "method": "create_session", "params": {
                "config": self.config | {"universe": "合成池"},
                "baseDir": str(self.root),
                "model": {"name": "fake", "baseUrl": ""},
            }},
            {"id": "3", "method": "not_a_method", "params": {}},
        ]
        completed = subprocess.run(
            [sys.executable, "-m", "alphax.tui_bridge", "--store", str(self.store)],
            input="\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n",
            capture_output=True, text=True, encoding="utf-8", timeout=20,
            cwd=HERE, env=env,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        raw_lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(raw_lines), 3, completed.stdout)
        payloads = [json.loads(line) for line in raw_lines]
        self.assertTrue(all(payload["ok"] is False for payload in payloads) is False)
        self.assertTrue(payloads[0]["ok"])
        self.assertTrue(payloads[1]["ok"])
        self.assertFalse(payloads[2]["ok"])
        self.assertEqual(payloads[2]["error"]["code"], "unknown_method")
        self.assertIn("合成池", completed.stdout)
        self.assertNotIn("super-secret-xyz", completed.stdout + completed.stderr)


class TuiBridgeStreamingTests(BridgeTestBase):
    def test_send_streams_text_deltas_and_terminal_result(self):
        session_id = self.create()
        sent = self.call("send", {"prompt": "hello", "requestId": "req-hello"})
        self.assertTrue(sent["ok"], sent)
        self.assertEqual(sent["result"]["requestId"], "req-hello")
        events = self.wait_turn("req-hello")
        kinds = [event.get("kind") for event in events if event.get("event") == "agent_event"]
        self.assertIn("text_delta", kinds)
        terminal = events[-1]
        self.assertEqual(terminal["event"], "turn_finished")
        self.assertEqual(terminal["result"]["status"], "completed")
        self.assertEqual(terminal["result"]["answer"], "reply: hello")
        show = self.call("refresh")["result"]["show"]
        self.assertEqual(show["turns"][-1]["status"], "completed")

    def test_cancel_sets_cancelled_status_and_releases_lock(self):
        session_id = self.create()
        sent = self.call("send", {"prompt": "slow", "requestId": "req-slow"})
        self.assertTrue(sent["ok"], sent)
        deadline = time.monotonic() + 5
        while not self.model.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.model.started)
        cancelled = self.call("cancel")
        self.assertTrue(cancelled["result"]["cancelled"])
        events = self.wait_turn("req-slow")
        self.assertEqual(events[-1]["event"], "turn_finished")
        self.assertEqual(events[-1]["result"]["status"], "cancelled")
        show = self.call("refresh")["result"]["show"]
        self.assertEqual(show["turns"][-1]["status"], "cancelled")
        self.call("send", {"prompt": "next", "requestId": "req-next"})
        events = self.wait_turn("req-next")
        self.assertEqual(events[-1]["result"]["answer"], "reply: next")

    def test_send_while_running_is_rejected_until_finished(self):
        self.create()
        self.call("send", {"prompt": "slow", "requestId": "req-one"})
        deadline = time.monotonic() + 5
        while not self.model.started and time.monotonic() < deadline:
            time.sleep(0.01)
        busy = self.call("send", {"prompt": "second", "requestId": "req-two"})
        self.assertFalse(busy["ok"])
        self.assertEqual(busy["error"]["code"], "busy")
        self.call("cancel")
        self.wait_turn("req-one")

    def test_start_and_retry_evaluation_emit_terminal_events(self):
        session_id = self.create()
        first = self.approve_plan(session_id)
        self.model.experiment = {"id": first["id"], "revision": first["active_revision"]}
        sent = self.call("send", {"prompt": "eval", "requestId": "req-eval"})
        self.assertTrue(sent["ok"], sent)
        events = self.wait_turn("req-eval")
        self.assertEqual(events[-1]["result"]["status"], "completed")
        show = self.call("refresh")["result"]["show"]
        evaluation_id = show["evaluations"][0]["evaluation_id"]
        started = self.call("start_evaluation", {"evaluationId": evaluation_id})
        self.assertTrue(started["ok"], started)
        evaluation_events = self.wait_evaluation(evaluation_id)
        self.assertEqual(evaluation_events[-1]["event"], "evaluation_finished")
        self.assertEqual(evaluation_events[-1]["result"]["status"], "completed")
        show = self.call("refresh")["result"]["show"]
        self.assertEqual(show["evaluations"][0]["status"], "completed")
        self.assertGreater(show["evaluations"][0]["attempts"], 0)

        # Make a second evaluation that fails once, then retries successfully.
        second_pair = {"control": low_vol(2), "variant": low_vol(9)}
        second_plan = self.approve_plan(
            session_id, second_pair, hypothesis="Bridge second diagnostic plan.",
        )
        second_experiment = {
            "id": second_plan["id"], "revision": second_plan["active_revision"],
        }
        self.bridge.evaluator = lambda scope, pair: (_ for _ in ()).throw(ValueError("simulated failure"))
        self.model.prompts.clear()
        original_model = self.bridge.model

        def failing_then_ok_model(messages, tools, control):
            last = messages[-1]
            if last.role == "user":
                yield TextDelta("queued ")
                yield ModelReply(
                    Message("assistant", "", (ToolCall(
                        "call-2", "submit_planned_pair_evaluation",
                        json.dumps({
                            "experiment": second_experiment,
                            "control": low_vol(2), "variant": low_vol(9),
                        }),
                    ),)),
                    "tool_calls",
                )
            else:
                yield answer(json.loads(last.content)["result"]["evaluation_id"])

        self.bridge.model = failing_then_ok_model
        self.call("send", {"prompt": "second eval", "requestId": "req-eval2"})
        self.wait_turn("req-eval2")
        show = self.call("refresh")["result"]["show"]
        second_id = next(item["evaluation_id"] for item in show["evaluations"]
                         if item["evaluation_id"] != evaluation_id)
        self.call("start_evaluation", {"evaluationId": second_id})
        failed = self.wait_evaluation(second_id)
        self.assertEqual(failed[-1]["event"], "evaluation_failed")
        self.assertIn("simulated failure", failed[-1]["error"])
        show = self.call("refresh")["result"]["show"]
        failed_item = next(item for item in show["evaluations"] if item["evaluation_id"] == second_id)
        self.assertEqual(failed_item["status"], "failed")
        from research_pair import evaluate_pair
        self.bridge.evaluator = evaluate_pair
        self.call("retry_evaluation", {"evaluationId": second_id})
        retried = self.wait_evaluation(second_id)
        self.assertEqual(retried[-1]["event"], "evaluation_finished")
        self.assertEqual(retried[-1]["result"]["status"], "completed")
        self.bridge.model = original_model

    def test_stdin_eof_cancels_worker_and_exits_zero(self):
        self.create()
        line = json.dumps({"id": "1", "method": "send", "params": {"prompt": "slow", "requestId": "req-eof"}})
        output = StringIO()
        code = self.bridge.serve(StringIO(line + "\n"), output)
        self.assertEqual(code, 0)
        self.assertFalse(self.bridge.running)
        self.assertFalse(any(thread.name.startswith("alphax-tui-bridge") and thread.is_alive()
                             for thread in __import__("threading").enumerate()))
        payloads = [json.loads(item) for item in output.getvalue().splitlines() if item.strip()]
        self.assertTrue(any(item.get("id") == "1" and item.get("ok") for item in payloads))
        self.assertFalse(any(thread.is_alive() for thread in __import__("threading").enumerate()
                             if thread.name.startswith("alphax-tui")))


class TuiBridgeExperimentTests(BridgeTestBase):
    def test_agent_proposed_plan_lifecycle_queries_and_mutations_through_bridge(self):
        session_id = self.create()
        experiment_id = self.propose_plan(request_id="req-plan")
        self.assertRegex(experiment_id, r"^exp-[0-9a-f]{8}$")

        listed = self.call("list_experiments", {"sessionId": session_id})
        self.assertTrue(listed["ok"], listed)
        summary, = listed["result"]
        self.assertEqual(summary["id"], experiment_id)
        self.assertEqual(summary["plan_status"], "awaiting_confirmation")
        self.assertEqual(summary["stage"], "Awaiting confirmation")
        self.assertEqual(summary["source_session_id"], session_id)
        self.assertEqual(summary["active_revision"], 1)
        self.assertEqual(summary["title"], "Bridge diagnostic plan.")
        for field in (
            "run_status", "primary_metric", "config_fingerprint",
            "dataset_fingerprint", "code_version", "duplicate_of",
        ):
            self.assertIn(field, summary)
        self.assertNotIn("active_plan", summary)
        self.assertNotIn("checks", summary)

        listed_all = self.call("list_experiments")
        self.assertTrue(listed_all["ok"], listed_all)
        self.assertEqual([item["id"] for item in listed_all["result"]], [experiment_id])
        filtered = self.call("list_experiments", {
            "sessionId": session_id,
            "query": "diagnostic",
            "planStatus": "awaiting_confirmation",
        })
        self.assertTrue(filtered["ok"], filtered)
        self.assertEqual([item["id"] for item in filtered["result"]], [experiment_id])
        no_match = self.call("list_experiments", {"planStatus": "approved"})
        self.assertTrue(no_match["ok"], no_match)
        self.assertEqual(no_match["result"], [])

        fetched = self.call("get_experiment", {"experimentId": experiment_id})
        self.assertTrue(fetched["ok"], fetched)
        detail = fetched["result"]
        self.assertEqual(detail["id"], experiment_id)
        self.assertEqual(detail["plan_status"], "awaiting_confirmation")
        self.assertEqual(detail["active_plan"]["hypothesis"], "Bridge diagnostic plan.")
        self.assertEqual(detail["active_plan"]["revision"], 1)
        self.assertEqual(detail["active_plan"]["protocol"]["primary_metric"], {
            "horizon": "5d", "metric": "rank_ic", "role": "delta",
        })
        self.assertEqual(detail["active_plan"]["protocol"]["control"]["input"]["window"], 2)
        self.assertEqual(detail["active_plan"]["protocol"]["variant"]["input"]["window"], 5)
        self.assertEqual([rev["revision"] for rev in detail["revisions"]], [1])
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["protocol_complete"]["state"], "checked")
        self.assertEqual(checks["data_fingerprint"]["state"], "checked")
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")
        self.assertEqual(checks["lookahead_bias"]["state"], "unverified")

        approved = self.call("approve_plan", {"experimentId": experiment_id, "revision": 1})
        self.assertTrue(approved["ok"], approved)
        approved_detail = approved["result"]
        self.assertEqual(approved_detail["plan_status"], "approved")
        self.assertEqual(approved_detail["stage"], "Approved")
        self.assertEqual(approved_detail["active_plan"]["state"], "approved")
        self.assertIsNotNone(approved_detail["active_plan"]["approved_at"])

        edited = self.call("edit_plan", {
            "experimentId": experiment_id,
            "baseRevision": 1,
            "patch": {
                "variant": low_vol(7),
                "hypothesis": "Edited bridge plan.",
            },
        })
        self.assertTrue(edited["ok"], edited)
        edited_detail = edited["result"]
        self.assertEqual(edited_detail["active_revision"], 2)
        self.assertEqual(edited_detail["plan_status"], "awaiting_confirmation")
        self.assertEqual(edited_detail["stage"], "Awaiting confirmation")
        self.assertEqual(edited_detail["active_plan"]["hypothesis"], "Edited bridge plan.")
        self.assertEqual(edited_detail["active_plan"]["protocol"]["variant"]["input"]["window"], 7)
        self.assertEqual(
            [item["state"] for item in edited_detail["revisions"]],
            ["superseded", "awaiting_confirmation"],
        )

        rejected = self.call("reject_plan", {"experimentId": experiment_id, "revision": 2})
        self.assertTrue(rejected["ok"], rejected)
        rejected_detail = rejected["result"]
        self.assertEqual(rejected_detail["plan_status"], "rejected")
        self.assertEqual(rejected_detail["stage"], "Rejected")
        self.assertEqual(rejected_detail["active_plan"]["state"], "rejected")
        self.assertEqual(
            [item["state"] for item in rejected_detail["revisions"]],
            ["superseded", "rejected"],
        )

    def test_reproduce_and_compare_experiments_through_bridge(self):
        session_id = self.create()
        first = self.propose_plan(request_id="req-plan-one")
        approved_one = self.call("approve_plan", {"experimentId": first, "revision": 1})
        self.assertTrue(approved_one["ok"], approved_one)
        second_pair = {"control": PAIR["control"], "variant": low_vol(9)}
        second = self.propose_plan(
            request_id="req-plan-two",
            pair=second_pair,
            hypothesis="Second bridge diagnostic plan.",
        )
        self.assertNotEqual(first, second)
        approved_two = self.call("approve_plan", {"experimentId": second, "revision": 1})
        self.assertTrue(approved_two["ok"], approved_two)

        reproduced = self.call("reproduce_experiment", {"experimentId": second})
        self.assertTrue(reproduced["ok"], reproduced)
        child = reproduced["result"]
        self.assertNotEqual(child["id"], second)
        self.assertEqual(child["parent_experiment_id"], second)
        self.assertEqual(child["plan_status"], "awaiting_confirmation")
        self.assertEqual(child["run_status"], "idle")
        self.assertEqual(child["source_session_id"], session_id)
        self.assertEqual(child["active_plan"]["hypothesis"], "Second bridge diagnostic plan.")
        self.assertEqual(child["active_plan"]["protocol"]["variant"]["input"]["window"], 9)
        self.assertEqual(child["evidence"], [])
        self.assertEqual(child["artifacts"], [])

        target_session = self.create()
        targeted = self.call("reproduce_experiment", {
            "experimentId": second,
            "targetSessionId": target_session,
        })
        self.assertTrue(targeted["ok"], targeted)
        target_child = targeted["result"]
        self.assertEqual(target_child["parent_experiment_id"], second)
        self.assertEqual(target_child["source_session_id"], target_session)
        self.assertEqual(target_child["plan_status"], "awaiting_confirmation")

        compared = self.call("compare_experiments", {"experimentIds": [first, second]})
        self.assertTrue(compared["ok"], compared)
        result = compared["result"]
        self.assertEqual(result["base"]["id"], first)
        self.assertEqual(result["current"]["id"], second)
        diff = {row["field"]: row for row in result["diff"]}
        for field in (
            "hypothesis", "protocol", "windows", "primary_metric",
            "plan_fingerprint", "config_fingerprint", "dataset_fingerprint",
            "code_version", "duplicate_of", "evidence_count", "primary_metric_value",
        ):
            self.assertIn(field, diff)
        self.assertTrue(diff["hypothesis"]["changed"])
        self.assertEqual(diff["hypothesis"]["base"], "Bridge diagnostic plan.")
        self.assertEqual(diff["hypothesis"]["current"], "Second bridge diagnostic plan.")
        self.assertTrue(diff["protocol"]["changed"])
        self.assertTrue(diff["config_fingerprint"]["changed"])
        self.assertFalse(diff["dataset_fingerprint"]["changed"])
        self.assertFalse(diff["primary_metric"]["changed"])
        self.assertNotIn("active_plan", result["base"])
        self.assertNotIn("control", result["base"]["protocol"] or {})
        self.assertNotIn("variant", result["base"]["protocol"] or {})

    def test_bridge_experiment_methods_validate_parameters_and_unknown_ids(self):
        session_id = self.create()
        malformed = [
            ("list_experiments", {"sessionId": 5}),
            ("list_experiments", {"sessionId": ""}),
            ("list_experiments", {"query": 5}),
            ("list_experiments", {"planStatus": 5}),
            ("list_experiments", {"planStatus": "unknown"}),
            ("get_experiment", {}),
            ("get_experiment", {"experimentId": ""}),
            ("get_experiment", {"experimentId": 5}),
            ("approve_plan", {"experimentId": "exp-missing"}),
            ("approve_plan", {"experimentId": "exp-missing", "revision": 0}),
            ("approve_plan", {"experimentId": "exp-missing", "revision": "1"}),
            ("approve_plan", {"experimentId": "exp-missing", "revision": True}),
            ("edit_plan", {"experimentId": "exp-missing", "baseRevision": 1}),
            ("edit_plan", {"experimentId": "exp-missing", "baseRevision": 1, "patch": []}),
            ("edit_plan", {"experimentId": "exp-missing", "baseRevision": 0, "patch": {}}),
            ("reject_plan", {"experimentId": "exp-missing"}),
            ("reject_plan", {"experimentId": "exp-missing", "revision": -1}),
            ("reproduce_experiment", {}),
            ("reproduce_experiment", {"experimentId": "exp-missing", "targetSessionId": 8}),
            ("reproduce_experiment", {"experimentId": "exp-missing", "targetSessionId": ""}),
            ("compare_experiments", {}),
            ("compare_experiments", {"experimentIds": []}),
            ("compare_experiments", {"experimentIds": ["exp-one"]}),
            ("compare_experiments", {"experimentIds": ["exp-one", "exp-two", "exp-three"]}),
            ("compare_experiments", {"experimentIds": "exp-one"}),
            ("compare_experiments", {"experimentIds": ["exp-one", 5]}),
        ]
        for method, params in malformed:
            with self.subTest(method=method, params=params):
                response = self.call(method, params)
                self.assertFalse(response["ok"], response)
                self.assertEqual(response["error"]["code"], "invalid_argument", response)
                self.assertTrue(response["error"]["message"])

        unknown = [
            ("get_experiment", {"experimentId": "exp-missing"}),
            ("approve_plan", {"experimentId": "exp-missing", "revision": 1}),
            ("edit_plan", {"experimentId": "exp-missing", "baseRevision": 1, "patch": {}}),
            ("reject_plan", {"experimentId": "exp-missing", "revision": 1}),
            ("reproduce_experiment", {"experimentId": "exp-missing"}),
            ("compare_experiments", {"experimentIds": ["exp-missing", "exp-other"]}),
        ]
        for method, params in unknown:
            with self.subTest(method=method, params=params):
                response = self.call(method, params)
                self.assertFalse(response["ok"], response)
                self.assertEqual(response["error"]["code"], "invalid_argument", response)
                self.assertIn("Unknown experiment", response["error"]["message"])
                self.assertIn("exp-missing", response["error"]["message"])

        experiment_id = self.propose_plan(request_id="req-plan")
        self.assertTrue(self.call("approve_plan", {
            "experimentId": experiment_id, "revision": 1,
        })["ok"])
        missing_target = self.call("reproduce_experiment", {
            "experimentId": experiment_id, "targetSessionId": "missing-session",
        })
        self.assertFalse(missing_target["ok"], missing_target)
        self.assertEqual(missing_target["error"]["code"], "invalid_argument")
        self.assertIn("Unknown target research session", missing_target["error"]["message"])
        self.assertEqual(
            len(self.call("list_experiments", {"sessionId": session_id})["result"]), 1,
        )

    def test_mutations_are_busy_while_turn_running_but_reads_work(self):
        session_id = self.create()
        experiment_id = self.propose_plan(request_id="req-plan")
        approved = self.call("approve_plan", {"experimentId": experiment_id, "revision": 1})
        self.assertTrue(approved["ok"], approved)
        sent = self.call("send", {"prompt": "slow", "requestId": "req-slow"})
        self.assertTrue(sent["ok"], sent)
        deadline = time.monotonic() + 5
        while not self.model.started and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.model.started)
        try:
            for method, params in (
                ("approve_plan", {"experimentId": experiment_id, "revision": 1}),
                ("edit_plan", {
                    "experimentId": experiment_id, "baseRevision": 1, "patch": {},
                }),
                ("reject_plan", {"experimentId": experiment_id, "revision": 1}),
                ("reproduce_experiment", {"experimentId": experiment_id}),
            ):
                with self.subTest(method=method):
                    busy = self.call(method, params)
                    self.assertFalse(busy["ok"], busy)
                    self.assertEqual(busy["error"]["code"], "busy", busy)
                    self.assertIn("running", busy["error"]["message"].lower())

            listed = self.call("list_experiments", {"sessionId": session_id})
            self.assertTrue(listed["ok"], listed)
            self.assertEqual([item["id"] for item in listed["result"]], [experiment_id])
            fetched = self.call("get_experiment", {"experimentId": experiment_id})
            self.assertTrue(fetched["ok"], fetched)
            self.assertEqual(fetched["result"]["plan_status"], "approved")
            compared = self.call("compare_experiments", {
                "experimentIds": [experiment_id, experiment_id],
            })
            self.assertTrue(compared["ok"], compared)
        finally:
            self.call("cancel")
            self.wait_turn("req-slow")
        unchanged = self.call("get_experiment", {"experimentId": experiment_id})["result"]
        self.assertEqual(unchanged["plan_status"], "approved")
        self.assertEqual(unchanged["active_revision"], 1)

    def test_planned_evaluation_end_to_end_exposes_evidence_and_primary_metric(self):
        session_id = self.create()
        experiment_id = self.propose_plan(request_id="req-plan")
        approved = self.call("approve_plan", {"experimentId": experiment_id, "revision": 1})
        self.assertTrue(approved["ok"], approved)
        self.model.experiment = {"id": experiment_id, "revision": 1}
        sent = self.call("send", {"prompt": "eval", "requestId": "req-eval"})
        self.assertTrue(sent["ok"], sent)
        events = self.wait_turn("req-eval")
        self.assertEqual(events[-1]["event"], "turn_finished", events)
        self.assertEqual(events[-1]["result"]["status"], "completed", events[-1])
        show = self.call("refresh")["result"]["show"]
        evaluation_id = show["evaluations"][0]["evaluation_id"]

        queued = self.call("get_experiment", {"experimentId": experiment_id})["result"]
        self.assertEqual(queued["run_status"], "queued")
        self.assertEqual(queued["stage"], "Queued")
        self.assertEqual(queued["evidence"][0]["evaluation_id"], evaluation_id)
        self.assertEqual(queued["evidence"][0]["status"], "queued")
        self.assertEqual(queued["artifacts"], [])
        self.assertIsNone(queued["primary_metric"])
        queued_checks = {check["name"]: check for check in queued["checks"]}
        self.assertEqual(queued_checks["evaluation_evidence"]["state"], "pending")

        started = self.call("start_evaluation", {"evaluationId": evaluation_id})
        self.assertTrue(started["ok"], started)
        evaluation_events = self.wait_evaluation(evaluation_id)
        self.assertEqual(evaluation_events[-1]["event"], "evaluation_finished", evaluation_events)
        self.assertEqual(evaluation_events[-1]["result"]["status"], "completed")
        completed = self.call("get_experiment", {"experimentId": experiment_id})["result"]
        evidence = completed["evidence"][0]
        self.assertEqual(evidence["evaluation_id"], evaluation_id)
        self.assertEqual(evidence["status"], "completed")
        self.assertEqual(completed["run_status"], "completed")
        self.assertEqual(completed["stage"], "Training diagnostic")
        self.assertIsInstance(evidence["result"], dict)
        self.assertEqual(len(completed["artifacts"]), 1)
        artifact = completed["artifacts"][0]
        self.assertEqual(artifact["artifact_id"], f"{evaluation_id}-result")
        self.assertEqual(artifact["kind"], "evaluation_result")
        self.assertTrue(Path(artifact["path"]).is_file())
        self.assertEqual(Path(artifact["path"]).name, "result.json")
        self.assertRegex(artifact["sha256"], r"^[0-9a-f]{64}$")
        self.assertIsNotNone(completed["primary_metric"])
        self.assertEqual(completed["primary_metric"]["label"], "5d Δ Rank IC")
        self.assertNotEqual(completed["primary_metric"]["text"], "—")
        checks = {check["name"]: check for check in completed["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "checked")
        self.assertEqual(checks["revision_consistency"]["state"], "checked")
        self.assertEqual(evidence["plan_revision"], completed["active_revision"])

        retried = self.call("retry_evaluation", {"evaluationId": evaluation_id})
        self.assertTrue(retried["ok"], retried)
        retry_events = self.wait_evaluation(evaluation_id)
        self.assertEqual(retry_events[-1]["event"], "evaluation_finished", retry_events)
        self.assertEqual(retry_events[-1]["result"]["status"], "completed")
        after_retry = self.call("get_experiment", {"experimentId": experiment_id})["result"]
        self.assertEqual(after_retry["primary_metric"], completed["primary_metric"])

    def test_completed_evaluation_retry_after_plan_edit_stays_finished(self):
        session_id = self.create()
        experiment_id = self.propose_plan(request_id="req-plan")
        approved = self.call("approve_plan", {"experimentId": experiment_id, "revision": 1})
        self.assertTrue(approved["ok"], approved)
        self.model.experiment = {"id": experiment_id, "revision": 1}
        self.call("send", {"prompt": "eval", "requestId": "req-eval"})
        self.wait_turn("req-eval")
        evaluation_id = self.call("refresh")["result"]["show"]["evaluations"][0]["evaluation_id"]
        started = self.call("start_evaluation", {"evaluationId": evaluation_id})
        self.assertTrue(started["ok"], started)
        events = self.wait_evaluation(evaluation_id)
        self.assertEqual(events[-1]["event"], "evaluation_finished", events)
        self.assertEqual(events[-1]["result"]["status"], "completed")

        edited = self.call("edit_plan", {
            "experimentId": experiment_id, "baseRevision": 1,
            "patch": {"variant": low_vol(7)},
        })
        self.assertTrue(edited["ok"], edited)
        self.assertEqual(edited["result"]["active_revision"], 2)

        # Retrying the completed evaluation after the edit must not emit a spurious failure.
        retried = self.call("retry_evaluation", {"evaluationId": evaluation_id})
        self.assertTrue(retried["ok"], retried)
        retry_events = self.wait_evaluation(evaluation_id)
        self.assertEqual(retry_events[-1]["event"], "evaluation_finished", retry_events)
        self.assertEqual(retry_events[-1]["result"]["status"], "completed")
        show = self.call("refresh")["result"]["show"]
        evaluation = next(
            item for item in show["evaluations"] if item["evaluation_id"] == evaluation_id
        )
        self.assertEqual(evaluation["status"], "completed")
        self.assertIsNotNone(evaluation["result"])

    def test_edit_before_evaluation_run_fails_without_metrics(self):
        session_id = self.create()
        experiment_id = self.propose_plan(request_id="req-plan")
        approved = self.call("approve_plan", {"experimentId": experiment_id, "revision": 1})
        self.assertTrue(approved["ok"], approved)
        self.model.experiment = {"id": experiment_id, "revision": 1}
        self.call("send", {"prompt": "eval", "requestId": "req-eval"})
        events = self.wait_turn("req-eval")
        self.assertEqual(events[-1]["result"]["status"], "completed", events[-1])
        evaluation_id = self.call("refresh")["result"]["show"]["evaluations"][0]["evaluation_id"]

        edited = self.call("edit_plan", {
            "experimentId": experiment_id,
            "baseRevision": 1,
            "patch": {"variant": low_vol(7)},
        })
        self.assertTrue(edited["ok"], edited)
        self.assertEqual(edited["result"]["plan_status"], "awaiting_confirmation")
        started = self.call("start_evaluation", {"evaluationId": evaluation_id})
        self.assertTrue(started["ok"], started)
        evaluation_events = self.wait_evaluation(evaluation_id)
        self.assertEqual(evaluation_events[-1]["event"], "evaluation_failed", evaluation_events)
        self.assertIn("active revision", evaluation_events[-1]["error"])
        detail = self.call("get_experiment", {"experimentId": experiment_id})["result"]
        self.assertEqual(detail["active_revision"], 2)
        self.assertIsNone(detail["primary_metric"])
        self.assertEqual(detail["evidence"][0]["evaluation_id"], evaluation_id)
        self.assertEqual(detail["evidence"][0]["status"], "failed")
        self.assertIsNone(detail["evidence"][0]["result"])
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")
        self.assertEqual(checks["revision_consistency"]["state"], "warning")
        result_path = (
            self.store / "sessions" / session_id / "evaluations"
            / evaluation_id / "result.json"
        )
        self.assertFalse(result_path.exists())

    def test_approve_plan_stale_returns_structured_error_and_marks_stale(self):
        self.create()
        experiment_id = self.propose_plan(request_id="req-plan")
        with (self.root / "panel.csv").open("a", encoding="utf-8") as panel:
            panel.write("\n")
        response = self.call("approve_plan", {"experimentId": experiment_id, "revision": 1})
        self.assertFalse(response["ok"], response)
        self.assertEqual(response["error"]["code"], "invalid_argument")
        self.assertIn("stale", response["error"]["message"].lower())
        self.assertIn("panel", response["error"]["message"].lower())
        detail = self.call("get_experiment", {"experimentId": experiment_id})["result"]
        self.assertEqual(detail["plan_status"], "stale")
        self.assertEqual(detail["active_plan"]["state"], "stale")

    def test_serve_keeps_experiment_protocol_stdout_as_pure_json_lines(self):
        session_id = self.create()
        lines = [
            {"id": "1", "method": "list_experiments", "params": {"sessionId": session_id}},
            {"id": "2", "method": "get_experiment", "params": {"experimentId": "exp-missing"}},
            {"id": "3", "method": "approve_plan", "params": {
                "experimentId": "exp-missing", "revision": 1,
            }},
        ]
        output = StringIO()
        code = self.bridge.serve(
            StringIO("\n".join(json.dumps(line) for line in lines) + "\n"), output,
        )
        self.assertEqual(code, 0)
        raw_lines = [line for line in output.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(raw_lines), 3, output.getvalue())
        payloads = [json.loads(line) for line in raw_lines]
        self.assertTrue(payloads[0]["ok"], payloads[0])
        self.assertEqual(payloads[0]["result"], [])
        self.assertFalse(payloads[1]["ok"])
        self.assertEqual(payloads[1]["error"]["code"], "invalid_argument")
        self.assertIn("Unknown experiment", payloads[1]["error"]["message"])
        self.assertFalse(payloads[2]["ok"])
        self.assertEqual(payloads[2]["error"]["code"], "invalid_argument")


    def test_phase1_seed_fixture_covers_registry_states_through_bridge(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        seed = HERE.parents[1] / "report" / "tui" / "test" / "fixtures" / "seed_session.py"
        completed = subprocess.run(
            [sys.executable, str(seed), str(root), "--phase1"],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["store"], str(root / "store"))

        bridge = TuiBridge(root / "store")
        self.addCleanup(bridge.close)
        counter = 0

        def call(method, params=None):
            nonlocal counter
            counter += 1
            response = bridge.handle({
                "id": f"fixture-{counter}", "method": method, "params": params or {},
            })
            self.assertTrue(response["ok"], response)
            return response["result"]

        experiments = call("list_experiments")
        self.assertEqual(len(experiments), 4)
        details = {
            item["id"]: call("get_experiment", {"experimentId": item["id"]})
            for item in experiments
        }
        awaiting = [
            detail for detail in details.values()
            if detail["plan_status"] == "awaiting_confirmation"
        ]
        self.assertEqual(len(awaiting), 1)
        self.assertEqual(awaiting[0]["id"], payload["awaiting_experiment_id"])
        self.assertEqual(awaiting[0]["source_session_id"], payload["awaiting_session_id"])
        self.assertEqual(awaiting[0]["run_status"], "idle")
        self.assertEqual(awaiting[0]["evidence"], [])
        awaiting_checks = {check["name"]: check["state"] for check in awaiting[0]["checks"]}
        self.assertEqual(awaiting_checks["evaluation_evidence"], "pending")
        self.assertEqual(awaiting_checks["lookahead_bias"], "unverified")

        completed = [
            detail for detail in details.values()
            if detail["plan_status"] == "approved" and detail["run_status"] == "completed"
        ]
        self.assertEqual(len(completed), 2)
        for detail in completed:
            self.assertEqual(len(detail["evidence"]), 1)
            self.assertEqual(detail["evidence"][0]["status"], "completed")
            self.assertEqual(len(detail["artifacts"]), 1)
            artifact = detail["artifacts"][0]
            self.assertEqual(artifact["artifact_id"], f"{detail['evidence'][0]['evaluation_id']}-result")
            self.assertEqual(artifact["kind"], "evaluation_result")
            self.assertTrue(Path(artifact["path"]).is_file())
            self.assertEqual(Path(artifact["path"]).name, "result.json")
            self.assertRegex(artifact["sha256"], r"^[0-9a-f]{64}$")
            self.assertIsNotNone(detail["primary_metric"])
            checks = {check["name"]: check["state"] for check in detail["checks"]}
            self.assertEqual(checks["evaluation_evidence"], "checked")

        duplicates = [
            detail for detail in details.values() if detail["duplicate_of"] is not None
        ]
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(duplicates[0]["id"], payload["duplicate_experiment_id"])
        self.assertEqual(duplicates[0]["plan_status"], "approved")
        self.assertEqual(duplicates[0]["duplicate_of"], payload["duplicate_of"])
        self.assertEqual(
            details[payload["duplicate_of"]]["plan_status"], "approved",
        )

        awaiting_only = call("list_experiments", {
            "sessionId": payload["awaiting_session_id"],
        })
        self.assertEqual([item["id"] for item in awaiting_only], [
            payload["awaiting_experiment_id"],
        ])
        first, second = completed[0]["id"], completed[1]["id"]
        comparison = call("compare_experiments", {"experimentIds": [first, second]})
        self.assertEqual(comparison["base"]["id"], first)
        self.assertEqual(comparison["current"]["id"], second)
        self.assertTrue(any(row["changed"] for row in comparison["diff"]))


class TuiLauncherShimTests(unittest.TestCase):
    def test_python_tui_shim_reports_missing_node_without_touching_store(self):
        script = HERE / "run_research_session.py"
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        empty_bin = root / "bin"
        empty_bin.mkdir()
        store = root / "store"
        env = {name: value for name, value in os.environ.items()
               if name not in ("ALPHAX_NODE", "DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY")}
        env["PATH"] = str(empty_bin)
        completed = subprocess.run(
            [sys.executable, str(script), "--store", str(store), "tui"],
            capture_output=True, text=True, timeout=20, env=env,
        )
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("Node.js", completed.stderr)
        self.assertFalse(store.exists())


if __name__ == "__main__":
    unittest.main()
