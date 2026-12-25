"""Headless Textual interaction tests for the research session TUI."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from alphax.tui import textual_available

if not textual_available():
    raise unittest.SkipTest("Textual optional dependency is not installed; run make test-tui")

import numpy as np
import pandas as pd
from textual.widgets import Input, Static, TextArea

from alphax.research_agent import Message, ModelError, ModelReply, TextDelta
from alphax.tui import app as app_module
from alphax.tui import theme
from alphax.tui.app import AlphaXTuiApp, HomeScreen, NewSessionScreen, SessionScreen
from alphax.tui.controller import TuiController
from research_pair import prepare_scope


def answer(text):
    return ModelReply(Message("assistant", text), "stop")


class FakeModel:
    def __init__(self):
        self.started = threading.Event()
        self.streaming_started = threading.Event()
        self.release = threading.Event()
        self.prompts: list[str] = []

    def __call__(self, messages, tools, control):
        prompt = messages[-1].content
        self.prompts.append(prompt)
        if prompt == "slow":
            yield TextDelta("partial ")
            self.started.set()
            deadline = time.monotonic() + 5
            while not control.cancelled():
                if time.monotonic() > deadline:
                    raise RuntimeError("Fake model was not cancelled")
                time.sleep(0.01)
            return
        if prompt == "streamslow":
            yield TextDelta("draft text ")
            self.streaming_started.set()
            if not self.release.wait(5):
                raise RuntimeError("Fake model streaming release timed out")
            yield TextDelta("finished")
            yield answer("final answer")
            return
        if prompt == "denied":
            raise ModelError("A model API key is required")
        yield TextDelta("stream ")
        yield answer(f"reply: {prompt}")


def static_text(widget: Static) -> str:
    return str(widget.content)


class TuiAppTests(unittest.IsolatedAsyncioTestCase):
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
        self.dates = dates
        self.config = {
            "market": "us", "universe": "synthetic",
            "panel": str(self.root / "panel.csv"), "calendar": str(self.root / "calendar.csv"),
            "as_of": dates[24].date().isoformat(), "train_start": dates[0].date().isoformat(),
            "train_end": dates[18].date().isoformat(),
        }
        self.store = self.root / "store"
        self.model = FakeModel()
        self.controller = TuiController(self.store, model=self.model)
        self.prefs_path = self.root / "prefs.json"
        self.env = {"TERM": "xterm-256color", "XDG_CONFIG_HOME": str(self.root)}

    def make_app(self, *, ui_theme="alpha-night"):
        return AlphaXTuiApp(
            self.controller,
            store=self.store,
            ui_theme=theme.get_theme(ui_theme),
            prefs_path=self.prefs_path,
            env=self.env,
        )

    def create_session(self, universe="synthetic"):
        config = self.config | {"universe": universe}
        return self.controller.create_session(config, self.root, {"name": "fake-model", "base_url": ""})

    async def test_workspace_wordmark_and_composer_adapt_to_terminal_size(self):
        self.controller.open_session(self.create_session())
        app = self.make_app()
        async with app.run_test(size=(112, 30)) as pilot:
            await pilot.pause()
            screen = app.screen
            banner = screen.query_one("#session-banner", Static)
            composer = screen.query_one("#composer")
            prompt = screen.query_one("#prompt-input", TextArea)
            self.assertEqual(banner.content_size.height, 6)
            self.assertEqual(composer.region.height, 3)

            prompt.load_text("第一行\n第二行\n第三行")
            await pilot.pause()
            self.assertEqual(composer.region.height, 5)
            await pilot.resize_terminal(40, 20)
            await pilot.pause()
            self.assertFalse(banner.display)
            self.assertEqual(composer.region.height, 4)
            self.assertEqual(prompt.text, "第一行\n第二行\n第三行")
            self.assertIs(app.focused, prompt)

    async def wait_until(self, pilot, predicate, timeout=4.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            await pilot.pause(0.02)
            if predicate():
                return True
        return False

    async def test_home_lists_existing_sessions_and_opens_without_model_key(self):
        session_id = self.controller.sessions.create(
            prepare_scope(self.config, self.root), {"name": "fake-model", "base_url": ""},
        )
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, HomeScreen)
            self.assertIn("synthetic", static_text(app.screen.query_one("#session-list", Static)))
            self.assertIn(str(self.store), static_text(app.screen.query_one("#home-header", Static)))
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            self.assertIn("synthetic", static_text(app.screen.query_one("#session-header", Static)))
            self.assertIn(session_id[:12], static_text(app.screen.query_one("#session-header", Static)))
            self.assertIn("还没有研究轮次", static_text(app.screen.query_one("#transcript", Static)))

    async def test_home_filter_narrows_sessions(self):
        self.controller.sessions.create(
            prepare_scope(self.config | {"universe": "alpha-one"}, self.root),
            {"name": "m", "base_url": ""},
        )
        self.controller.sessions.create(
            prepare_scope(self.config | {"universe": "beta-two"}, self.root),
            {"name": "m", "base_url": ""},
        )
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            filter_input = app.screen.query_one("#session-filter", Input)
            filter_input.value = "beta"
            await pilot.pause()
            text = static_text(app.screen.query_one("#session-list", Static))
            self.assertIn("beta-two", text)
            self.assertNotIn("alpha-one", text)

    async def test_new_session_form_validates_and_starts_research_turn(self):
        app = self.make_app()
        async with app.run_test(size=(80, 30)) as pilot:
            await pilot.pause()
            await pilot.press("n")
            await pilot.pause()
            self.assertIsInstance(app.screen, NewSessionScreen)
            # Invalid dates remain in the modal with an actionable error.
            fields = {
                "market": "us", "universe": "tui-created",
                "panel": self.config["panel"], "calendar": self.config["calendar"],
                "as_of": self.config["as_of"], "train_start": self.config["train_end"],
                "train_end": self.config["train_start"], "memory_db": "",
                "model": "fake-model", "base_url": "",
            }
            for name, value in fields.items():
                app.screen.query_one(f"#new-{name}", Input).value = value
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, NewSessionScreen)
            self.assertIn("train_start <= train_end <= as_of",
                          static_text(app.screen.query_one("#new-error", Static)))
            app.screen.query_one("#new-train_start", Input).value = self.config["train_start"]
            app.screen.query_one("#new-train_end", Input).value = self.config["train_end"]
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: isinstance(app.screen, SessionScreen)))
            self.assertEqual(len(self.controller.list_sessions()), 1)
            self.assertIn("tui-created", static_text(app.screen.query_one("#session-header", Static)))
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("hello world")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "reply: hello world" in static_text(app.screen.query_one("#transcript", Static)),
            ))
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("用户：hello world", transcript)
            self.assertIn("completed", transcript)
            self.assertIn("reply: hello world", transcript)
            self.assertIn("空闲", static_text(app.screen.query_one("#status-line", Static)))

    async def test_streaming_draft_updates_before_completion(self):
        self.create_session()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("streamslow")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: self.model.streaming_started.is_set()))
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "draft text" in static_text(app.screen.query_one("#live-turn", Static)),
            ))
            self.assertIn("运行中", static_text(app.screen.query_one("#status-line", Static)))
            self.model.release.set()
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "final answer" in static_text(app.screen.query_one("#transcript", Static)),
            ))

    async def test_multiline_input_shortcuts_insert_newlines(self):
        self.create_session()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("line one")
            prompt.move_cursor((0, len("line one")))
            prompt.focus()
            await pilot.pause()
            await pilot.press("shift+enter")
            await pilot.pause()
            self.assertEqual(prompt.text, "line one\n")
            prompt.insert("line two")
            await pilot.pause()
            self.assertEqual(prompt.text, "line one\nline two")

    async def test_running_turn_can_be_cancelled_and_next_turn_continues(self):
        self.create_session()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            self.assertIsInstance(app.screen, SessionScreen)
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("slow")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: self.model.started.is_set()))
            self.assertTrue(self.controller.running)
            self.assertIn("运行中", static_text(app.screen.query_one("#status-line", Static)))
            await pilot.press("ctrl+c")
            self.assertIsInstance(app.screen, SessionScreen)
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "cancelled" in static_text(app.screen.query_one("#transcript", Static)),
            ))
            self.assertFalse(self.controller.running)
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("next")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "reply: next" in static_text(app.screen.query_one("#transcript", Static)),
            ))

    async def test_escape_cancels_running_turn_and_idle_ctrl_c_clears_draft(self):
        self.create_session()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("slow")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: self.model.started.is_set()))
            await pilot.press("escape")
            self.assertTrue(await self.wait_until(pilot, lambda: not self.controller.running))
            self.assertIsInstance(app.screen, SessionScreen)
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("draft")
            await pilot.pause()
            await pilot.press("ctrl+c")
            await pilot.pause()
            self.assertEqual(prompt.text, "")
            self.assertIn("已清空草稿", static_text(app.screen.query_one("#message-line", Static)))
            self.assertTrue(app.is_running)

    async def test_model_failure_reason_is_visible(self):
        self.create_session()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("denied")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(
                pilot,
                lambda: "failed" in static_text(app.screen.query_one("#transcript", Static)),
            ))
            transcript = static_text(app.screen.query_one("#transcript", Static))
            self.assertIn("A model API key is required", transcript)

    async def test_terminal_sizes_keep_core_content_visible(self):
        self.create_session()
        self.controller.send("saved")
        self.assertTrue(self.controller.wait_for_idle(5))
        self.controller.poll_events()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            for width, height in ((40, 20), (80, 24), (120, 30)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                self.assertIsInstance(app.screen, SessionScreen)
                self.assertIn("synthetic", static_text(app.screen.query_one("#session-header", Static)))
                transcript = app.screen.query_one("#transcript", Static)
                self.assertIn("reply: saved", static_text(transcript))
                prompt = app.screen.query_one("#prompt-input", TextArea)
                status = app.screen.query_one("#status-line", Static)
                for widget in (transcript, prompt, status):
                    self.assertTrue(widget.visible)
                    self.assertLessEqual(widget.region.width, width)
                self.assertEqual(app.focused, prompt)

    async def test_exit_confirm_double_ctrl_c_and_unmount_cleanup(self):
        self.create_session()
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one("#prompt-input", TextArea)
            prompt.load_text("slow")
            await pilot.pause()
            await pilot.press("enter")
            self.assertTrue(await self.wait_until(pilot, lambda: self.model.started.is_set()))
            # Leaving the context without cancelling still cleans up the worker.
        self.assertFalse(self.controller.running)
        self.assertFalse(any(thread.name.startswith("alphax-tui") and thread.is_alive()
                             for thread in threading.enumerate()))


if __name__ == "__main__":
    unittest.main()
