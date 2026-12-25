"""Phase 3 tests: branches, evaluations, overlays, slash commands and layout."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest

from alphax.tui import textual_available

if not textual_available():
    raise unittest.SkipTest("Textual optional dependency is not installed; run make test-tui")

import numpy as np
import pandas as pd
from textual.widgets import Input, Static, TextArea

from alphax.research_agent import Message, ModelReply, TextDelta, ToolCall
from alphax.tui import theme, view
from alphax.tui.app import (
    AlphaXTuiApp,
    BranchScreen,
    EvaluationDetailScreen,
    EvaluationScreen,
    HelpScreen,
    HomeScreen,
    NewSessionScreen,
    SessionScreen,
    ThemeScreen,
)
from alphax.tui.controller import TuiController
from research_pair import evaluate_pair, prepare_scope


def low_vol(window):
    return {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": window}}


def answer(text):
    return ModelReply(Message("assistant", text), "stop")


class Phase3Model:
    def __init__(self):
        self.prompts: list[str] = []

    def __call__(self, messages, tools, control):
        last = messages[-1]
        if last.role == "user":
            prompt = last.content
            self.prompts.append(prompt)
            if prompt.startswith("eval"):
                window = 4 + int(prompt[-1])
                pair = {"control": low_vol(2), "variant": low_vol(window)}
                yield TextDelta("queued ")
                yield ModelReply(
                    Message("assistant", "", (ToolCall(
                        "call-1", "submit_pair_evaluation", json.dumps(pair),
                    ),)),
                    "tool_calls",
                )
                return
            yield TextDelta("stream ")
            yield answer(f"reply: {prompt}")
        elif last.role == "tool":
            payload = json.loads(last.content)
            yield answer(payload["result"]["evaluation_id"])


def static_text(widget: Static) -> str:
    return str(widget.content)


class TuiPhase3Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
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
            "panel": str(self.root / "panel.csv"), "calendar": str(self.root / "calendar.csv"),
            "as_of": dates[24].date().isoformat(), "train_start": dates[0].date().isoformat(),
            "train_end": dates[18].date().isoformat(),
        }
        self.store = self.root / "store"
        self.model = Phase3Model()
        self.controller = TuiController(self.store, model=self.model)
        self.prefs_path = self.root / "prefs.json"
        self.env = {"TERM": "xterm-256color", "XDG_CONFIG_HOME": str(self.root)}
        self.session_id = self.controller.create_session(
            self.config, self.root, {"name": "phase3-model", "base_url": ""},
        )

    def make_app(self, *, size_theme="alpha-night"):
        return AlphaXTuiApp(
            self.controller,
            store=self.store,
            ui_theme=theme.get_theme(size_theme),
            theme_choice=size_theme,
            prefs_path=self.prefs_path,
            env=self.env,
        )

    def run_turn(self, prompt: str):
        self.controller.send(prompt)
        self.assertTrue(self.controller.wait_for_idle(5))
        self.controller.poll_events()

    def evaluate(self, evaluation_id: str, *, expect_success=True):
        self.controller.start_evaluation(evaluation_id)
        self.assertTrue(self.controller.wait_for_evaluation(20))
        self.controller.poll_events()
        status = next(item["status"] for item in self.controller.show["evaluations"]
                      if item["evaluation_id"] == evaluation_id)
        if expect_success:
            self.assertEqual(status, "completed", self.controller.last_error)
        else:
            self.assertEqual(status, "failed", self.controller.last_error)

    async def wait_until(self, pilot, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await pilot.pause(0.02)
            if predicate():
                return True
        return False

    async def test_branch_selector_switches_and_creates_isolated_branch(self):
        self.run_turn("turn one")
        self.run_turn("turn two")
        first_turn = self.controller.show["turns"][0]["id"]
        app = self.make_app()
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            await pilot.press("tab")
            await pilot.pause()
            self.assertIsInstance(app.screen, BranchScreen)
            self.assertIn("main", static_text(app.screen.query_one("#branch-list", Static)))
            self.assertIn("当前", static_text(app.screen.query_one("#branch-list", Static)))

            app.screen.query_one("#branch-turn", Input).value = str(first_turn)
            name_input = app.screen.query_one("#branch-name", Input)
            name_input.value = "窗口 A"
            name_input.focus()
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: isinstance(app.screen, SessionScreen)))
            branch_id = self.controller.current_branch_id
            self.assertNotEqual(branch_id, "main")
            self.assertIn("窗口 A", static_text(app.screen.query_one("#session-header", Static)))
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("reply: turn one", transcript)
            self.assertNotIn("reply: turn two", transcript)
            self.assertEqual(len(self.controller.show["turns"]), 1)

            await pilot.press("tab")
            await pilot.pause()
            self.assertIsInstance(app.screen, BranchScreen)
            await pilot.press("up")
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: isinstance(app.screen, SessionScreen)))
            self.assertEqual(self.controller.current_branch_id, "main")
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("reply: turn one", transcript)
            self.assertIn("reply: turn two", transcript)

            await pilot.press("tab")
            await pilot.pause()
            app.screen.query_one("#branch-turn", Input).value = "9999"
            app.screen.query_one("#branch-name", Input).value = "bad"
            app.screen.query_one("#branch-name", Input).focus()
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, BranchScreen)
            self.assertIn("completed turn", static_text(app.screen.query_one("#branch-error", Static)))
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)

    async def test_evaluation_sidebar_starts_retries_unavailable_and_detail(self):
        state = {"fail": True}

        def flaky(scope, pair):
            if state["fail"]:
                state["fail"] = False
                raise ValueError("Simulated evaluation failure")
            return evaluate_pair(scope, pair)

        self.controller.evaluator = flaky
        for prompt in ("eval1", "eval2", "eval3"):
            self.run_turn(prompt)
        evaluations = {item["evaluation_id"]: item for item in self.controller.show["evaluations"]}
        self.assertEqual([item["status"] for item in evaluations.values()], ["queued", "queued", "queued"])
        first, second, third = list(evaluations)
        self.evaluate(first, expect_success=False)
        self.evaluate(first, expect_success=True)
        artifact = self.store / "sessions" / self.session_id / "evaluations" / first / "result.json"
        artifact.unlink()
        self.controller.refresh()
        state["fail"] = True
        self.evaluate(third, expect_success=False)

        app = self.make_app()
        async with app.run_test(size=(120, 34)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            panel = app.screen.query_one("#eval-sidebar", Static)
            self.assertTrue(panel.display)
            text = static_text(panel)
            self.assertIn("配对评估 (3)", text)
            self.assertIn("结果不可用", text)
            self.assertIn("artifact is missing", text)
            self.assertIn("failed", text)
            self.assertIn("ts_std", text)
            self.assertIn("对照", text)
            self.assertIn("变体", text)

            panel.focus()
            await pilot.pause()
            # Move from card 1 (unavailable) to card 3 (failed) and retry it.
            await pilot.press("down")
            await pilot.press("down")
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: next(item for item in self.controller.show["evaluations"]
                             if item["evaluation_id"] == third)["status"] == "completed",
            ))
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "completed" in static_text(app.screen.query_one("#eval-sidebar", Static)),
            ))
            text = static_text(app.screen.query_one("#eval-sidebar", Static))
            self.assertIn("结果不可用", text)
            self.assertIn("completed", text)
            self.assertIn("对照 IC", text)
            self.assertIn("配对", text)

            # Retry card 2 (queued) from the same sidebar.
            await pilot.press("up")
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: next(item for item in self.controller.show["evaluations"]
                             if item["evaluation_id"] == second)["status"] == "completed",
            ))
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "completed" in static_text(app.screen.query_one("#eval-sidebar", Static)),
            ))
            # Select a completed card and open the evaluation detail overlay.
            panel.focus()
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationDetailScreen)
            detail = static_text(app.screen.query_one("#eval-detail-text", Static))
            self.assertIn("对照表达式", detail)
            self.assertIn("RankIC", detail)
            self.assertIn("配对样本", detail)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)

    async def test_responsive_sidebar_overlay_and_resize_preserves_focus(self):
        app = self.make_app()
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            panel = app.screen.query_one("#eval-sidebar", Static)
            chat = app.screen.query_one("#chat-column")
            self.assertTrue(panel.display)
            self.assertGreaterEqual(panel.region.width, 28)
            self.assertGreaterEqual(chat.region.width, 64)
            self.assertLessEqual(chat.region.width + panel.region.width + 1, 120)

            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("draft kept")
            prompt.focus()
            await pilot.pause()
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            self.assertFalse(panel.display)
            self.assertEqual(prompt.text, "draft kept")
            self.assertEqual(app.focused, prompt)

            await pilot.press("ctrl+b")
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationScreen)
            overlay_panel = app.screen.query_one("#eval-overlay-panel", Static)
            self.assertTrue(overlay_panel.visible)
            self.assertIn("配对评估", static_text(overlay_panel))
            await pilot.press("ctrl+b")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)

            await pilot.press("ctrl+b")
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationScreen)
            await pilot.resize_terminal(40, 20)
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationScreen)
            overlay_panel = app.screen.query_one("#eval-overlay-panel", Static)
            self.assertTrue(overlay_panel.visible)
            self.assertLessEqual(overlay_panel.region.width, 40)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            self.assertEqual(app.screen.query_one("#prompt-input", TextArea).text, "draft kept")

            await pilot.resize_terminal(120, 30)
            await pilot.pause()
            panel = app.screen.query_one("#eval-sidebar", Static)
            self.assertTrue(panel.display)
            self.assertGreaterEqual(app.screen.query_one("#chat-column").region.width, 64)

    async def test_slash_commands_help_theme_and_overlay_key_exclusion(self):
        app = self.make_app()
        async with app.run_test(size=(80, 26)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("/help")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            help_text = static_text(app.screen.query_one("#help-text", Static))
            for needle in ("/sessions", "/theme", "Tab", "Ctrl+B", "Shift+Enter", "Esc"):
                self.assertIn(needle, help_text)
            await pilot.press("x")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            self.assertEqual(self.model.prompts, [])
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)

            await pilot.press("?")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.press("escape")
            await pilot.pause()

            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("/theme")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, ThemeScreen)
            await pilot.press("down")
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            self.assertEqual(app.ui_theme.name, "alpha-day")
            self.assertEqual(app.screen.styles.background.hex.lower(), theme.get_theme("alpha-day").colors["paper"])
            self.assertIn('"theme": "alpha-day"', self.prefs_path.read_text(encoding="utf-8"))

            prompt = app.screen.query_one("#prompt-input", TextArea)
            for command, screen_type in (
                ("/branch", BranchScreen),
                ("/evals", EvaluationScreen),
                ("/new", NewSessionScreen),
            ):
                prompt.load_text(command)
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()
                self.assertIsInstance(app.screen, screen_type)
                await pilot.press("escape")
                await pilot.pause()
                self.assertIsInstance(app.screen, SessionScreen)
                prompt = app.screen.query_one("#prompt-input", TextArea)
                self.assertEqual(prompt.text, "")

            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("/not-a-command")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "reply: /not-a-command" in static_text(app.screen.query_one("#transcript", Static)),
            ))
            self.assertIn("/not-a-command", self.model.prompts)

            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("/sessions")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, HomeScreen)
            self.assertIn("synthetic", static_text(app.screen.query_one("#session-list", Static)))
            await pilot.press("?")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, HomeScreen)

    async def test_overlay_priority_does_not_leak_keys_and_layered_escape(self):
        # Create a completed evaluation for the detail overlay path.
        self.run_turn("eval1")
        evaluation_id = self.controller.show["evaluations"][0]["evaluation_id"]
        self.evaluate(evaluation_id)
        prompts_before = len(self.model.prompts)
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("draft")
            await pilot.pause()
            await pilot.press("ctrl+b")
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationScreen)
            panel = app.screen.query_one("#eval-overlay-panel", Static)
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationDetailScreen)
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, EvaluationScreen)
            self.assertIn("completed", static_text(panel))
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            self.assertEqual(prompt.text, "draft")

            await pilot.press("tab")
            await pilot.pause()
            self.assertIsInstance(app.screen, BranchScreen)
            await pilot.press("x")
            await pilot.pause()
            self.assertEqual(prompt.text, "draft")
            self.assertEqual(self.model.prompts[prompts_before:], [])
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)


if __name__ == "__main__":
    unittest.main()
