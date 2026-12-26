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
            yield answer(payload["result"]["evaluation_id"])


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

    def approve_plan(self, session_id, pair=PAIR, hypothesis="Bridge diagnostic plan."):
        plan = {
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
        }
        created = self.bridge.sessions.create_research_plan(session_id, plan)
        return self.bridge.sessions.approve_plan(
            created["id"], created["active_revision"],
        )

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
