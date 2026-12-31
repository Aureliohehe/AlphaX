"""Regression tests for unified turn-level model resource governance."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from alphax.research_agent import (
    Message, ModelError, ModelReply, ResearchContext, RunLimits, TextDelta, ToolCall, run_agent,
)
from alphax.research_context import SUMMARY_PROMPT
from alphax.research_session import ResearchSessions
from research_pair import prepare_scope


def answer(text, usage=None):
    return ModelReply(Message("assistant", text), "stop", usage)


def tool_call(identifier, name, arguments, usage=None):
    return ModelReply(
        Message("assistant", "", (ToolCall(identifier, name, json.dumps(arguments)),)),
        "tool_calls",
        usage,
    )


def scripted(*replies):
    sequence = iter(replies)

    def model(messages, tools, control):
        reply = next(sequence)
        yield reply
    return model


class ResourceGovernanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        dates = pd.bdate_range("2022-01-03", periods=30)
        rows = []
        rng = np.random.default_rng(11)
        for day in dates:
            for asset in range(3):
                rows.append({
                    "date": day,
                    "ticker": f"S{asset}",
                    "return_5d": rng.normal(),
                    "target_open_close": rng.normal() * 0.01,
                    "target_open_close_5d": rng.normal() * 0.01,
                    "label_end_1d": day + pd.offsets.BDay(1),
                    "label_end_5d": day + pd.offsets.BDay(5),
                })
        frame = pd.DataFrame(rows)
        frame.loc[frame["label_end_1d"] > dates[-1], "target_open_close"] = np.nan
        frame.loc[frame["label_end_5d"] > dates[-1], "target_open_close_5d"] = np.nan
        frame.to_csv(self.root / "panel.csv", index=False)
        pd.DataFrame({"date": dates}).to_csv(self.root / "calendar.csv", index=False)
        self.config = {
            "market": "us", "universe": "synthetic", "panel": "panel.csv", "calendar": "calendar.csv",
            "train_start": dates[0].date().isoformat(), "train_end": dates[20].date().isoformat(),
            "as_of": dates[20].date().isoformat(),
        }
        self.scope = prepare_scope(self.config, self.root)
        self.store = self.root / "store"
        self.sessions = ResearchSessions(self.store)
        self.session_id = self.sessions.create(self.scope, {"name": "test-model", "base_url": ""})

    def compaction_model(self, summary_usage=None, answer_usage=None, summary_failure=False, summary_text=None):
        calls = []

        def model(messages, tools, control):
            calls.append({"summary": bool(messages and messages[0].content == SUMMARY_PROMPT), "tools": tools})
            if messages and messages[0].content == SUMMARY_PROMPT:
                if summary_failure:
                    raise ModelError("summary provider failure")
                payload = summary_text if summary_text is not None else json.dumps({
                    "objective": "Study low volatility",
                    "constraints": "Training-only evidence",
                    "decisions": "Keep the control",
                    "open_questions": "Check alternative windows",
                })
                yield answer(payload, summary_usage)
            else:
                yield answer("ok", answer_usage)
        model.calls = calls
        return model

    def fill_history(self, count=6):
        for index in range(count):
            self.sessions.send(
                self.session_id, f"fill-{index}", f"turn-{index} " + "p" * 6000,
                model=self.compaction_model(answer_usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}),
            )

    def test_compaction_call_is_counted_emitted_and_included_in_turn_usage(self):
        self.fill_history()
        events = []
        model = self.compaction_model(
            summary_usage={"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
            answer_usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
        )
        turn = self.sessions.send(
            self.session_id, "compact", "trigger-" + "q" * 6000, model=model, on_event=events.append,
        )
        self.assertEqual(turn["status"], "completed", turn)
        stored = self.sessions.turn_events(self.session_id, "compact")
        terminal = next(event for event in reversed(stored) if event["kind"] == "run_finished")["data"]
        model_finished = [event["data"] for event in stored if event["kind"] == "model_finished"]
        self.assertEqual(len(model.calls), 2)
        self.assertEqual([data["purpose"] for data in model_finished], ["compaction_summary", "agent"])
        self.assertEqual(terminal["model_calls"], 2)
        self.assertEqual(terminal["usage"]["total_tokens"], 85)
        self.assertEqual(terminal["usage"]["prompt_tokens"], 70)
        self.assertEqual(terminal["usage"]["completion_tokens"], 15)
        self.assertEqual(terminal["usage"]["missing_usage_calls"], 0)
        self.assertTrue(terminal["usage"]["complete"])
        self.assertEqual(terminal["model_calls_by_purpose"], {"compaction_summary": 1, "agent": 1})
        compacted = next(event["data"] for event in stored if event["kind"] == "context_compacted")
        self.assertEqual(compacted["mode"], "model")
        self.assertEqual(compacted["usage"]["total_tokens"], 60)

    def test_summary_sub_budget_and_final_answer_reservation(self):
        self.fill_history()
        with patch("alphax.research_session._SESSION_RUN_LIMITS", RunLimits(model_calls=1, tool_calls=2, summary_model_calls=1)):
            events = []
            model = self.compaction_model(
                summary_usage={"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
                answer_usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            )
            turn = self.sessions.send(
                self.session_id, "compact-reserve", "trigger-" + "r" * 6000, model=model, on_event=events.append,
            )
        self.assertEqual(turn["status"], "completed", turn)
        self.assertEqual(len(model.calls), 1)
        self.assertFalse(model.calls[0]["summary"])
        stored = self.sessions.turn_events(self.session_id, "compact-reserve")
        terminal = next(event for event in reversed(stored) if event["kind"] == "run_finished")["data"]
        compacted = next(event["data"] for event in stored if event["kind"] == "context_compacted")
        self.assertEqual(compacted["mode"], "local")
        self.assertIn("reserved", compacted["reason"])
        self.assertEqual(terminal["model_calls"], 1)
        self.assertEqual(terminal["usage"]["total_tokens"], 25)

        # A zero summary sub-budget disables only the optional summary call.
        for index in range(6):
            self.sessions.send(
                self.session_id, f"fill2-{index}", f"other-{index} " + "s" * 6000,
                model=self.compaction_model(answer_usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}),
            )
        with patch("alphax.research_session._SESSION_RUN_LIMITS", RunLimits(model_calls=2, tool_calls=2, summary_model_calls=0)):
            events = []
            model = self.compaction_model(answer_usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25})
            turn = self.sessions.send(
                self.session_id, "compact-disabled", "trigger-" + "t" * 6000, model=model, on_event=events.append,
            )
        self.assertEqual(turn["status"], "completed")
        self.assertEqual(len(model.calls), 1)
        stored = self.sessions.turn_events(self.session_id, "compact-disabled")
        compacted = next(event["data"] for event in stored if event["kind"] == "context_compacted")
        self.assertEqual(compacted["mode"], "local")
        self.assertIn("disabled", compacted["reason"])

    def test_summary_failure_falls_back_but_remains_traced(self):
        self.fill_history()
        events = []
        model = self.compaction_model(
            answer_usage={"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25},
            summary_failure=True,
        )
        turn = self.sessions.send(
            self.session_id, "compact-fail", "trigger-" + "f" * 6000, model=model, on_event=events.append,
        )
        self.assertEqual(turn["status"], "completed", turn)
        stored = self.sessions.turn_events(self.session_id, "compact-fail")
        compacted = next(event["data"] for event in stored if event["kind"] == "context_compacted")
        terminal = next(event for event in reversed(stored) if event["kind"] == "run_finished")["data"]
        finished = [event["data"] for event in stored if event["kind"] == "model_finished"]
        self.assertEqual(compacted["mode"], "local")
        self.assertIn("summary provider failure", compacted["reason"])
        self.assertEqual([data["purpose"] for data in finished], ["compaction_summary", "agent"])
        self.assertEqual(finished[0]["status"], "failed")
        self.assertEqual(terminal["model_calls"], 2)
        self.assertEqual(terminal["usage"]["total_tokens"], 25)
        self.assertEqual(terminal["usage"]["missing_usage_calls"], 1)
        self.assertFalse(terminal["usage"]["complete"])

    def test_token_limit_is_post_response_cumulative_guard(self):
        usage = {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60}
        first = tool_call("one", "list_features", {}, usage)
        second = answer("done", usage)
        result = run_agent(
            scripted(first, second),
            (Message("user", "use a tool"),),
            ResearchContext(date(2022, 12, 30), ("return_5d",)),
            limits=RunLimits(model_calls=4, tool_calls=4, token_limit=100),
        )
        self.assertEqual(result.status, "budget_exhausted")
        self.assertIn("Token budget exceeded", result.reason)
        self.assertEqual((result.model_calls, result.tool_calls), (2, 1))
        self.assertEqual(result.usage["total_tokens"], 120)
        self.assertEqual(result.usage["token_limit"], 100)
        self.assertTrue(result.usage["token_limit_exceeded"])

    def test_missing_usage_is_recorded_and_token_limit_fails_closed(self):
        context = ResearchContext(date(2022, 12, 30), ("return_5d",))
        completed = run_agent(scripted(answer("done", None)), (Message("user", "hello"),), context)
        self.assertEqual(completed.status, "completed")
        self.assertEqual(completed.usage["missing_usage_calls"], 1)
        self.assertFalse(completed.usage["complete"])
        limited = run_agent(
            scripted(answer("done", None)), (Message("user", "hello"),), context,
            limits=RunLimits(model_calls=2, tool_calls=2, token_limit=100),
        )
        self.assertEqual(limited.status, "budget_exhausted")
        self.assertIn("cannot be verified", limited.reason)
        self.assertEqual(limited.model_calls, 1)
        self.assertEqual(limited.usage["missing_usage_calls"], 1)

    def test_failed_and_cancelled_calls_are_traced_with_usage_status(self):
        context = ResearchContext(date(2022, 12, 30), ("return_5d",))
        events = []

        def failing(messages, tools, control):
            raise ModelError("provider unavailable")
            yield
        result = run_agent(failing, (Message("user", "hello"),), context, on_event=events.append)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.model_calls, 1)
        finished = [event.data for event in events if event.kind == "model_finished"]
        self.assertEqual([(item["purpose"], item["status"]) for item in finished], [("agent", "failed")])
        self.assertEqual(result.usage["missing_usage_calls"], 1)

        events = []
        stopped = {"flag": False}

        def cancelling(messages, tools, control):
            yield TextDelta("partial")
            yield answer("late", {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})

        def on_event(event):
            events.append(event)
            if event.kind == "text_delta":
                stopped["flag"] = True

        result = run_agent(
            cancelling, (Message("user", "hello"),), context,
            is_cancelled=lambda: stopped["flag"], on_event=on_event,
        )
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.model_calls, 1)
        finished = [event.data for event in events if event.kind == "model_finished"]
        self.assertEqual([(item["purpose"], item["status"]) for item in finished], [("agent", "cancelled")])

    def test_limits_validate_summary_and_token_budget_fields(self):
        with self.assertRaises(ValueError):
            RunLimits(summary_model_calls=-1)
        with self.assertRaises(ValueError):
            RunLimits(model_calls=1, summary_model_calls=2)
        with self.assertRaises(ValueError):
            RunLimits(token_limit=0)
        with self.assertRaises(ValueError):
            RunLimits(token_limit=True)


if __name__ == "__main__":
    unittest.main()
