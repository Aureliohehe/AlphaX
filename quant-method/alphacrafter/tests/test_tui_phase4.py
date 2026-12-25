"""Phase 4 tests: long sessions, batching, resize, terminal adaptation and recovery."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from threading import Event, Thread

from alphax.tui import textual_available

if not textual_available():
    raise unittest.SkipTest("Textual optional dependency is not installed; run make test-tui")

import numpy as np
import pandas as pd
from textual.widgets import Input, Static, TextArea

from alphax.research_agent import AgentEvent, Message, ModelReply, TextDelta, ToolCall
from alphax.research_session import ResearchSessions
from alphax.tui import theme
from alphax.tui.view import LiveTurn
from alphax.tui.app import (
    AlphaXTuiApp,
    HelpScreen,
    SessionScreen,
)
from alphax.tui.controller import ControllerEvent, TuiController
from research_pair import prepare_scope


HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "run_research_session.py"


class ProcessStopped(BaseException):
    pass


def answer(text):
    return ModelReply(Message("assistant", text), "stop")


class Phase4Model:
    def __init__(self):
        self.prompts: list[str] = []

    def __call__(self, messages, tools, control):
        last = messages[-1]
        if last.role == "user":
            prompt = last.content
            self.prompts.append(prompt)
            if prompt == "tool details":
                yield ModelReply(
                    Message("assistant", "", (ToolCall("call-1", "list_features", "{}"),)),
                    "tool_calls",
                )
                return
            if prompt == "long":
                yield TextDelta("stream ")
                yield answer("中文长回复内容" * 80)
                return
            yield TextDelta("stream ")
            yield answer(f"reply: {prompt}")
        elif last.role == "tool":
            yield answer("tool done")


def static_text(widget: Static) -> str:
    return str(widget.content)


class TuiPhase4Tests(unittest.IsolatedAsyncioTestCase):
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
        self.model = Phase4Model()
        self.controller = TuiController(self.store, model=self.model)
        self.prefs_path = self.root / "prefs.json"
        self.env = {"TERM": "xterm-256color", "XDG_CONFIG_HOME": str(self.root)}
        self.session_id = self.controller.create_session(
            self.config, self.root, {"name": "phase4-model", "base_url": ""},
        )

    def make_app(self, *, tail_turns=20, env=None):
        return AlphaXTuiApp(
            self.controller,
            store=self.store,
            ui_theme=theme.get_theme("alpha-night"),
            theme_choice="alpha-night",
            prefs_path=self.prefs_path,
            env=env or self.env,
            tail_turns=tail_turns,
        )

    def run_turn(self, prompt: str):
        self.controller.send(prompt)
        self.assertTrue(self.controller.wait_for_idle(5))
        self.controller.poll_events()

    async def wait_until(self, pilot, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await pilot.pause(0.02)
            if predicate():
                return True
        return False

    async def test_long_session_tail_window_and_load_earlier_turns(self):
        for index in range(12):
            self.run_turn(f"turn-{index}")
        app = self.make_app(tail_turns=5)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("已折叠 7 个更早轮次", transcript)
            self.assertIn("reply: turn-11", transcript)
            self.assertIn("reply: turn-7", transcript)
            self.assertNotIn("reply: turn-6", transcript)
            self.assertNotIn("reply: turn-0", transcript)
            await pilot.press("ctrl+e")
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("已折叠 2 个更早轮次", transcript)
            self.assertIn("用户：turn-2\n", transcript)
            self.assertNotIn("用户：turn-1\n", transcript)
            await pilot.press("ctrl+e")
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertNotIn("已折叠", transcript)
            self.assertIn("用户：turn-0\n", transcript)
            await pilot.press("ctrl+e")
            await pilot.pause()
            self.assertIn("已显示全部轮次", static_text(app.screen.query_one("#message-line", Static)))

    async def test_tool_cards_collapse_and_expand_with_ctrl_o(self):
        self.run_turn("tool details")
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("[工具] list_features · completed", transcript)
            self.assertNotIn('"ok": true', transcript)
            self.assertNotIn("参数：", transcript)
            await pilot.press("ctrl+o")
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("参数：{}", transcript)
            self.assertIn("输出：", transcript)
            self.assertIn('"ok": true', transcript)
            await pilot.press("ctrl+o")
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertNotIn('"ok": true', transcript)

    async def test_rapid_stream_batch_is_coalesced_and_display_is_bounded(self):
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            screen = app.screen
            events = [
                ControllerEvent("agent_event", event=AgentEvent("text_delta", {"text": "中文x" * 10}))
                for _ in range(1000)
            ]
            screen.live = LiveTurn(prompt="batch")
            calls = {"render_live": 0, "update_status": 0}
            original_live = screen._render_live
            original_status = screen._update_status

            def counting_live():
                calls["render_live"] += 1
                original_live()

            def counting_status():
                calls["update_status"] += 1
                original_status()

            screen._render_live = counting_live
            screen._update_status = counting_status
            started = time.monotonic()
            screen.handle_controller_events(events)
            elapsed = time.monotonic() - started
            screen._render_live = original_live
            screen._update_status = original_status
            self.assertEqual(calls["render_live"], 1)
            self.assertEqual(calls["update_status"], 1)
            self.assertLess(elapsed, 2.0)
            live_text = static_text(screen.query_one("#live-turn", Static))
            self.assertIn("较早流式文本已折叠", live_text)
            self.assertIn("中文x", live_text)

    async def test_resize_preserves_scroll_focus_overlays_chinese_and_too_small(self):
        for index in range(5):
            self.run_turn("long")
        app = self.make_app(tail_turns=10)
        async with app.run_test(size=(80, 20)) as pilot:
            await pilot.pause()
            screen = app.screen
            prompt = screen.query_one("#prompt-input", TextArea)
            prompt.load_text("保留草稿")
            prompt.focus()
            await pilot.pause()
            scroll = screen.query_one("#transcript-scroll")
            scroll.scroll_to(y=10, animate=False)
            await pilot.pause()
            self.assertGreater(scroll.max_scroll_y, 0)
            anchored = scroll.scroll_y
            for width, height in ((120, 24), (40, 18), (80, 20)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                self.assertIsInstance(app.screen, SessionScreen)
                self.assertEqual(prompt.text, "保留草稿")
                self.assertEqual(app.focused, prompt)
                header = screen.query_one("#session-header", Static)
                self.assertTrue(header.display)
                self.assertLessEqual(header.region.width, width)
                transcript = screen.query_one("#transcript", Static)
                self.assertTrue(transcript.visible)
                self.assertLessEqual(transcript.region.width, width)
                if width == 120:
                    self.assertLessEqual(scroll.scroll_y, scroll.max_scroll_y)
                if anchored > 0:
                    self.assertGreater(scroll.scroll_y, 0)

            await pilot.resize_terminal(24, 10)
            await pilot.pause()
            too_small = screen.query_one("#too-small", Static)
            self.assertTrue(too_small.display)
            self.assertIn("终端窗口过小", static_text(too_small))
            self.assertFalse(screen.query_one("#session-header", Static).display)
            self.assertFalse(screen.query_one("#session-body").display)
            await pilot.resize_terminal(80, 20)
            await pilot.pause()
            self.assertFalse(too_small.display)
            self.assertTrue(screen.query_one("#session-header", Static).display)
            self.assertTrue(screen.query_one("#session-body").display)
            self.assertEqual(prompt.text, "保留草稿")
            self.assertEqual(app.focused, prompt)

            await pilot.press("?")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.resize_terminal(40, 16)
            await pilot.pause()
            await pilot.resize_terminal(120, 24)
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            await pilot.press("x")
            await pilot.pause()
            self.assertIsInstance(app.screen, HelpScreen)
            self.assertEqual(prompt.text, "保留草稿")
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            self.assertEqual(prompt.text, "保留草稿")

    async def test_external_lock_is_reported_then_recovered_on_reload(self):
        entered, release = Event(), Event()

        def paused(_messages, _tools, _control):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Fixture timed out")
            yield answer("external done")

        external = ResearchSessions(self.store)
        worker = Thread(target=external.send, args=(self.session_id, "external", "external prompt"),
                        kwargs={"model": paused}, daemon=True)
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.controller.open_session(self.session_id)
            self.assertTrue(self.controller.external_busy)
            self.assertIn("会话被其他进程占用", self.controller.last_error)
            self.assertIn("Another process", self.controller.last_error)
            app = self.make_app()
            async with app.run_test(size=(80, 24)) as pilot:
                await pilot.pause()
                self.assertIn("会话被其他进程占用", static_text(
                    app.screen.query_one("#message-line", Static)))
                release.set()
                worker.join(5)
                self.assertFalse(worker.is_alive())
                await pilot.press("ctrl+r")
                await pilot.pause()
                self.assertFalse(self.controller.external_busy)
                self.assertIsNone(self.controller.last_error)
                transcript = static_text(app.screen.query_one("#transcript", Static))
                self.assertIn("external done", transcript)
                self.assertIn("completed", transcript)
        finally:
            release.set()
            worker.join(5)

    async def test_stale_interrupted_turn_is_recovered_and_history_remains_readable(self):
        def broken(_messages, _tools, _control):
            yield ModelReply(
                Message("assistant", "", (ToolCall("call-1", "list_features", "{}"),)),
                "tool_calls",
            )
            raise ProcessStopped

        sessions = self.controller.sessions
        with self.assertRaises(ProcessStopped):
            sessions.send(self.session_id, "broken", "broken prompt", model=broken)
        self.controller.open_session(self.session_id)
        self.assertFalse(self.controller.external_busy)
        turn = self.controller.show["turns"][-1]
        self.assertEqual(turn["status"], "interrupted")
        self.assertIn("Previous process ended", turn["reason"])
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("interrupted", transcript)
            self.assertIn("Previous process ended", transcript)
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("after crash")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "reply: after crash" in static_text(app.screen.query_one("#transcript", Static)),
            ))
            self.assertEqual(self.controller.show["turns"][-1]["status"], "completed")

    async def test_tmux_ssh_narrow_environment_renders_session(self):
        self.run_turn("saved")
        env = self.env | {
            "TERM": "screen-256color",
            "TMUX": "/tmp/tmux-1000/default,123,0",
            "SSH_CONNECTION": "192.0.2.1 50000 192.0.2.2 22",
        }
        self.assertTrue(theme.interactive_supported(env))
        app = self.make_app(env=env)
        async with app.run_test(size=(40, 14)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("reply: saved", transcript)
            self.assertLessEqual(app.screen.query_one("#transcript", Static).region.width, 40)

    def test_cli_refuses_dumb_and_no_color_before_opening_store(self):
        base_env = {name: value for name, value in os.environ.items()
                    if name not in ("NO_COLOR", "TERM", "DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY")}
        cases = (
            (base_env | {"TERM": "dumb"}, "TERM=dumb"),
            (base_env | {"TERM": "xterm-256color", "NO_COLOR": "1"}, "NO_COLOR"),
        )
        for env, expected in cases:
            store = self.root / f"store-{expected.replace('=', '-')}"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--store", str(store), "tui"],
                capture_output=True, text=True, timeout=20, env=env,
            )
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn(expected, completed.stderr)
            self.assertFalse(store.exists())


if __name__ == "__main__":
    unittest.main()
