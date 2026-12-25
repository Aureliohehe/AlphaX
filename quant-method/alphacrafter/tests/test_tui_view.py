"""Pure projection and terminal text sanitizing for the TUI."""

from __future__ import annotations

import unittest

from alphax.research_agent import AgentEvent
from alphax.tui import view


SAMPLE_SHOW = {
    "id": "s1",
    "branch": {"id": "main", "name": "main"},
    "branches": [{"id": "main", "name": "main", "head_turn_id": 2}],
    "scope": {"universe": "csi300", "as_of": "2023-01-10"},
    "model": {"name": "test-model", "base_url": ""},
    "turns": [
        {
            "id": 1,
            "prompt": "Compare \x1b[31mvolatility\x1b[0m",
            "answer": "Use \x1b]0;bad\x07window 20\n第二行",
            "status": "completed",
            "reason": None,
            "events": [
                {"id": 1, "kind": "tool_started",
                 "data": {"id": "c1", "name": "validate_expression", "arguments": '{"expression": {"op": "feature"}}'}},
                {"id": 2, "kind": "tool_finished",
                 "data": {"id": "c1", "name": "validate_expression", "output": {"ok": True, "result": {"ok": 1}}}},
                {"id": 3, "kind": "context_compacted",
                 "data": {"through_turn_id": 1, "covered_turns": 2, "mode": "model"}},
            ],
        },
        {
            "id": 2,
            "prompt": "Second",
            "answer": None,
            "status": "failed",
            "reason": "Model stream failed",
            "events": [],
        },
    ],
    "evaluations": [
        {
            "evaluation_id": "e1",
            "status": "completed",
            "attempts": 1,
            "reason": None,
            "pair": {
                "control": {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 2}},
                "variant": {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 5}},
            },
            "result": {
                "horizons": {
                    "1d": {
                        "sample": {"paired_rows": 12, "paired_sessions": 4},
                        "control": {"rank_ic": 0.01, "rank_icir": 0.2},
                        "variant": {"rank_ic": 0.03, "rank_icir": 0.4},
                        "variant_minus_control": {"rank_ic": 0.02},
                        "reason": None,
                    },
                    "5d": {
                        "sample": {"paired_rows": 8, "paired_sessions": 2},
                        "control": {"rank_ic": 0.0, "rank_icir": 0.1},
                        "variant": {"rank_ic": 0.01, "rank_icir": 0.2},
                        "variant_minus_control": {"rank_ic": 0.01},
                        "reason": "No common session",
                    },
                }
            },
        },
        {
            "evaluation_id": "e2",
            "status": "unavailable",
            "attempts": 1,
            "reason": "Published evaluation artifact is missing",
            "pair": {"control": {"op": "feature", "feature": "return_5d"},
                     "variant": {"op": "negate", "input": {"op": "feature", "feature": "return_5d"}}},
            "result": None,
        },
        {
            "evaluation_id": "e3",
            "status": "failed",
            "attempts": 1,
            "reason": "Pinned panel fingerprint changed",
            "pair": {"control": {"op": "feature", "feature": "return_5d"},
                     "variant": {"op": "negate", "input": {"op": "feature", "feature": "return_5d"}}},
            "result": None,
        },
    ],
}


class TerminalSanitizerTests(unittest.TestCase):
    def test_strips_ansi_osc_c1_and_control_characters_preserving_layout(self):
        raw = ("a\x1b[31mred\x1b[0m\tb\n"
               "x\x1b]0;window title\x07y\x1b]52;c;c2VjcmV0\x1b\\z"
               "\x00\x07\x08\x1b[?25l\u009b2Jq")
        self.assertEqual(view.sanitize_terminal_text(raw),
                         "ared\tb\nxyzq")
        self.assertEqual(view.sanitize_terminal_text("truncated\x1b]0;title"), "truncated")
        self.assertEqual(view.sanitize_terminal_text("carriage\rreturn"), "carriagereturn")

    def test_tool_outputs_and_arguments_are_sanitized(self):
        card = view.project_turns(SAMPLE_SHOW)[0].tools[0]
        self.assertEqual(card.name, "validate_expression")
        self.assertNotIn("\x1b", card.arguments)
        self.assertNotIn("\x1b", card.output)
        self.assertEqual(card.status, "completed")


class ViewProjectionTests(unittest.TestCase):
    def test_sessions_rows_expose_universe_as_of_and_created_time(self):
        rows = view.session_rows([
            {"id": "b", "scope": {"universe": "us"}, "created_at": "2026-01-02T00:00:00Z",
             "model": {"name": "m", "base_url": "https://secret.example/v1"}},
            {"id": "a", "scope": {"universe": "csi300"}, "created_at": "2026-01-01T00:00:00Z",
             "model": {"name": "m2", "base_url": ""}},
        ])
        self.assertEqual([row["session_id"] for row in rows], ["b", "a"])
        self.assertEqual(rows[0]["universe"], "us")
        self.assertEqual(rows[0]["as_of"], "")
        self.assertNotIn("secret.example", rows[0]["detail"])
        self.assertIn("csi300", rows[1]["label"])

    def test_turns_project_tool_cards_compaction_and_terminal_status(self):
        turns = view.project_turns(SAMPLE_SHOW)
        self.assertEqual(len(turns), 2)
        first, second = turns
        self.assertEqual(first.turn_id, 1)
        self.assertEqual(first.prompt, "Compare volatility")
        self.assertEqual(first.answer, "Use window 20\n第二行")
        self.assertEqual(first.status, "completed")
        self.assertEqual(len(first.tools), 1)
        self.assertEqual(first.tools[0].id, "c1")
        self.assertTrue(first.tools[0].output and '"ok": true' in first.tools[0].output)
        self.assertEqual(len(first.compactions), 1)
        self.assertEqual(second.status, "failed")
        self.assertEqual(second.reason, "Model stream failed")
        self.assertIsNone(second.answer)

    def test_live_event_projection_accumulates_text_tools_and_terminal_state(self):
        live = view.LiveTurn(prompt="Q")
        events = [
            AgentEvent("run_started", {"as_of": "2023-01-10"}),
            AgentEvent("model_started", {"number": 1}),
            AgentEvent("text_delta", {"text": "Hello \x1b[31mred"}),
            AgentEvent("text_delta", {"text": " 世界"}),
            AgentEvent("tool_started", {"id": "t1", "name": "list_features", "arguments": "{}"}),
            AgentEvent("tool_finished", {"id": "t1", "name": "list_features", "output": {"ok": True, "result": {"x": 1}}}),
            AgentEvent("context_compacted", {"covered_turns": 3, "mode": "model"}),
            AgentEvent("run_finished", {"status": "cancelled", "reason": "Run cancelled",
                                        "model_calls": 1, "tool_calls": 1}),
        ]
        for event in events:
            live = view.apply_live_event(live, event)
        self.assertEqual(live.text, "Hello red 世界")
        self.assertEqual(live.status, "cancelled")
        self.assertEqual(live.reason, "Run cancelled")
        self.assertEqual(live.model_calls, 1)
        self.assertEqual(live.tool_calls, 1)
        self.assertEqual(len(live.tools), 1)
        self.assertEqual(live.tools[0].status, "completed")
        self.assertIn('"x": 1', live.tools[0].output)
        self.assertEqual(len(live.compactions), 1)

    def test_evaluation_cards_include_metrics_unavailable_and_retry_states(self):
        cards = {card.evaluation_id: card for card in view.evaluation_cards(SAMPLE_SHOW)}
        completed = cards["e1"]
        self.assertEqual(completed.status, "completed")
        self.assertFalse(completed.unavailable)
        self.assertFalse(completed.can_start)
        self.assertIn("ts_std", completed.control)
        self.assertEqual(completed.horizons["1d"]["paired_rows"], 12)
        self.assertAlmostEqual(completed.horizons["1d"]["control"]["rank_ic"], 0.01)
        self.assertAlmostEqual(completed.horizons["1d"]["variant"]["rank_ic"], 0.03)
        self.assertAlmostEqual(completed.horizons["1d"]["delta"]["rank_ic"], 0.02)
        self.assertEqual(completed.horizons["5d"]["reason"], "No common session")
        unavailable = cards["e2"]
        self.assertTrue(unavailable.unavailable)
        self.assertEqual(unavailable.status, "unavailable")
        self.assertIn("artifact is missing", unavailable.reason)
        self.assertFalse(unavailable.can_start)
        failed = cards["e3"]
        self.assertTrue(failed.can_start)
        self.assertTrue(failed.can_retry)
        self.assertEqual(failed.reason, "Pinned panel fingerprint changed")

    def test_queued_evaluation_can_start_and_running_cannot(self):
        cards = view.evaluation_cards({
            "evaluations": [
                {"evaluation_id": "q", "status": "queued", "attempts": 0, "reason": None,
                 "pair": SAMPLE_SHOW["evaluations"][0]["pair"], "result": None},
                {"evaluation_id": "r", "status": "running", "attempts": 1, "reason": None,
                 "pair": SAMPLE_SHOW["evaluations"][0]["pair"], "result": None},
            ]
        })
        self.assertTrue(cards[0].can_start)
        self.assertFalse(cards[1].can_start)
        self.assertFalse(cards[1].can_retry)

    def test_status_line_reports_branch_progress_and_hints(self):
        line = view.status_line(
            SAMPLE_SHOW, running=True, cancelling=True,
            live=view.LiveTurn(prompt="Q", status="running", model_calls=2, tool_calls=3),
        )
        self.assertIn("main", line)
        self.assertIn("正在取消", line)
        self.assertIn("2", line)
        self.assertIn("3", line)
        idle = view.status_line(SAMPLE_SHOW, running=False, cancelling=False, live=None, message="Ready")
        self.assertIn("空闲", idle)
        self.assertIn("Ready", idle)


if __name__ == "__main__":
    unittest.main()
