"""Headless controller tests for the research session TUI."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import time
from threading import Event, Thread
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from alphax.checkpoint import lock_run
from alphax.research_agent import Message, ModelReply, TextDelta, ToolCall
from alphax.tui import view
from alphax.tui.controller import ControllerEvent, TuiBusyError, TuiController
from research_pair import prepare_scope


def low_vol(window):
    return {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": window}}


PAIR = {"control": low_vol(2), "variant": low_vol(5)}


def answer(text):
    return ModelReply(Message("assistant", text), "stop")


class FakeModel:
    def __init__(self):
        self.started = Event()
        self.prompts = []

    def __call__(self, messages, tools, control):
        last = messages[-1]
        if last.role == "user":
            prompt = last.content
            self.prompts.append(prompt)
            if prompt == "slow":
                yield TextDelta("partial")
                self.started.set()
                deadline = time.monotonic() + 5
                while not control.cancelled():
                    if time.monotonic() > deadline:
                        raise RuntimeError("Fake model was not cancelled")
                    time.sleep(0.01)
                return
            if prompt == "timeout":
                yield TextDelta("partial")
                object.__setattr__(control, "deadline", 0.0)
                control.checkpoint()
                return
            if prompt == "eval":
                yield TextDelta("queued ")
                yield ModelReply(
                    Message("assistant", "", (ToolCall(
                        "call-1", "submit_pair_evaluation", json.dumps(PAIR),
                    ),)),
                    "tool_calls",
                )
                return
            yield TextDelta("reply ")
            yield answer(f"reply: {prompt}")
        elif last.role == "tool":
            payload = json.loads(last.content)
            yield answer(payload["result"]["evaluation_id"])


class TuiControllerTests(unittest.TestCase):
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
                if asset == 0 and index == 8:
                    row["return_5d"] = np.nan
                for horizon, name in ((1, "target_open_close"), (5, "target_open_close_5d")):
                    row[f"label_end_{horizon}d"] = dates[index + horizon] if index + horizon < len(dates) else pd.NaT
                    row[name] = asset * .001 + float(rng.normal(0, .002)) if index + horizon < len(dates) else np.nan
                rows.append(row)
        pd.DataFrame(rows).to_csv(self.root / "panel.csv", index=False)
        pd.DataFrame({"date": dates}).to_csv(self.root / "calendar.csv", index=False)
        self.config = {
            "market": "us", "universe": "synthetic", "panel": "panel.csv", "calendar": "calendar.csv",
            "as_of": dates[24].date().isoformat(), "train_start": dates[0].date().isoformat(),
            "train_end": dates[18].date().isoformat(),
        }
        self.store = self.root / "store"
        self.model = FakeModel()
        self.controller = TuiController(self.store, model=self.model)
        self.session_id = self.controller.create_session(
            self.config, self.root, {"name": "fake-model", "base_url": ""},
        )

    def drain_after_idle(self):
        self.assertTrue(self.controller.wait_for_idle(5), "turn did not finish")
        return self.controller.poll_events()

    def test_full_loop_create_stream_cancel_continue_branch_and_evaluate(self):
        listed = self.controller.list_sessions()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], self.session_id)
        self.assertEqual(self.controller.list_sessions("synthetic")[0]["id"], self.session_id)
        self.assertEqual(self.controller.list_sessions("no-such-universe"), [])
        self.assertEqual(self.controller.current_session_id, self.session_id)
        self.assertEqual(self.controller.current_branch_id, "main")

        request_id = self.controller.send("eval")
        self.assertEqual(self.controller.active_request_id, request_id)
        events = self.drain_after_idle()
        kinds = [item.event.kind for item in events if item.kind == "agent_event"]
        self.assertIn("text_delta", kinds)
        self.assertIn("tool_started", kinds)
        self.assertIn("tool_finished", kinds)
        self.assertTrue(any(item.kind == "turn_finished" for item in events))
        self.assertFalse(self.controller.running)
        self.assertIsNone(self.controller.last_error)
        show = self.controller.show
        self.assertEqual(show["turns"][-1]["status"], "completed")
        evaluation_id = show["turns"][-1]["answer"]
        self.assertEqual(show["evaluations"][0]["evaluation_id"], evaluation_id)

        self.controller.send("slow")
        self.assertTrue(self.model.started.wait(5))
        self.assertTrue(self.controller.running)
        with self.assertRaisesRegex(TuiBusyError, "still running"):
            self.controller.switch_branch("main")
        self.assertTrue(self.controller.cancel())
        self.assertTrue(self.controller.cancelling)
        self.drain_after_idle()
        show = self.controller.show
        self.assertEqual(show["turns"][-1]["status"], "cancelled")
        self.assertEqual(show["turns"][-1]["reason"], "Run cancelled")
        self.assertFalse(self.controller.running)
        self.assertFalse(self.controller.cancelling)

        self.controller.send("next")
        self.drain_after_idle()
        show = self.controller.show
        self.assertEqual([turn["status"] for turn in show["turns"]],
                         ["completed", "cancelled", "completed"])
        self.assertEqual(show["turns"][-1]["answer"], "reply: next")
        completed_turn = show["turns"][0]["id"]

        branch = self.controller.fork_branch(completed_turn, "窗口 A")
        self.assertNotEqual(branch["id"], "main")
        self.assertEqual(self.controller.current_branch_id, branch["id"])
        branch_show = self.controller.show
        self.assertEqual(len(branch_show["turns"]), 1)
        self.assertEqual(branch_show["turns"][0]["id"], completed_turn)
        self.assertIn(branch["id"], {item["id"] for item in branch_show["branches"]})
        self.controller.switch_branch("main")
        self.assertEqual(len(self.controller.show["turns"]), 3)

        self.controller.start_evaluation(evaluation_id)
        self.assertTrue(self.controller.wait_for_evaluation(20), "evaluation did not finish")
        events = self.controller.poll_events()
        self.assertTrue(any(item.kind == "evaluation_finished" for item in events))
        show = self.controller.show
        evaluation = show["evaluations"][0]
        self.assertEqual(evaluation["status"], "completed")
        self.assertIsNotNone(evaluation["result"])
        card = view.evaluation_cards(show)[0]
        self.assertIn("1d", card.horizons)
        self.assertIn("5d", card.horizons)
        self.assertFalse(card.unavailable)
        self.assertTrue(self.controller.close(2))

    def test_timeout_status_releases_turn_and_preserves_history(self):
        self.controller.send("eval")
        self.drain_after_idle()
        self.controller.send("timeout")
        events = self.drain_after_idle()
        self.assertTrue(any(item.kind == "turn_finished" and item.result["status"] == "timed_out"
                            for item in events))
        show = self.controller.show
        self.assertEqual(show["turns"][-1]["status"], "timed_out")
        self.assertFalse(self.controller.running)
        self.controller.send("after-timeout")
        self.drain_after_idle()
        self.assertEqual(self.controller.show["turns"][-1]["answer"], "reply: after-timeout")
        self.assertGreaterEqual(len(self.controller.show["turns"]), 3)

    def test_busy_session_switch_is_rejected_and_external_lock_is_reported(self):
        self.controller.send("slow")
        self.assertTrue(self.model.started.wait(5))
        other = self.controller.sessions.create(
            prepare_scope(self.config | {"universe": "other"}, self.root),
            {"name": "fake-model", "base_url": ""},
        )
        with self.assertRaisesRegex(TuiBusyError, "still running"):
            self.controller.open_session(other)
        self.controller.cancel()
        self.drain_after_idle()

        directory = self.store / "sessions" / self.session_id
        with lock_run(directory):
            self.controller.send("blocked-by-lock")
            events = self.drain_after_idle()
        self.assertTrue(any(item.kind == "turn_failed" and "Another process" in item.error
                            for item in events))
        self.assertIn("Another process", self.controller.last_error)
        self.assertFalse(self.controller.running)
        self.controller.send("after-lock")
        self.drain_after_idle()
        self.assertEqual(self.controller.show["turns"][-1]["answer"], "reply: after-lock")

    def test_create_session_rejects_invalid_scope_without_creating_session(self):
        before = len(self.controller.list_sessions())
        bad = self.config | {"train_start": self.config["as_of"], "train_end": self.config["train_start"]}
        with self.assertRaisesRegex(ValueError, "train_start <= train_end <= as_of"):
            self.controller.create_session(bad, self.root, {"name": "fake", "base_url": ""})
        self.assertEqual(len(self.controller.list_sessions()), before)

    def test_missing_artifact_is_unavailable_and_other_history_stays_readable(self):
        self.controller.send("eval")
        self.drain_after_idle()
        show = self.controller.show
        evaluation_id = show["evaluations"][0]["evaluation_id"]
        self.controller.start_evaluation(evaluation_id)
        self.assertTrue(self.controller.wait_for_evaluation(20))
        self.controller.poll_events()
        artifact = self.store / "sessions" / self.session_id / "evaluations" / evaluation_id / "result.json"
        self.assertTrue(artifact.exists())
        artifact.unlink()
        show = self.controller.refresh()
        card = view.evaluation_cards(show)[0]
        self.assertTrue(card.unavailable)
        self.assertEqual(card.status, "unavailable")
        self.assertIn("artifact is missing", card.reason)
        self.assertEqual(len(show["turns"]), 1)
        self.controller.send("still-works")
        self.drain_after_idle()
        self.assertEqual(self.controller.show["turns"][-1]["answer"], "reply: still-works")

    def test_unknown_session_and_empty_prompt_are_actionable_errors(self):
        with self.assertRaisesRegex(ValueError, "Unknown research session"):
            self.controller.open_session("missing")
        with self.assertRaisesRegex(ValueError, "message"):
            self.controller.send("   ")

    def test_close_cancels_active_turn_and_releases_worker(self):
        self.controller.send("slow")
        self.assertTrue(self.model.started.wait(5))
        self.assertTrue(self.controller.close(timeout=2))
        self.assertFalse(self.controller.running)
        self.assertFalse(any(thread.name.startswith("alphax-tui") and thread.is_alive()
                             for thread in __import__("threading").enumerate()))
        self.assertTrue(self.controller.closed)


if __name__ == "__main__":
    unittest.main()
