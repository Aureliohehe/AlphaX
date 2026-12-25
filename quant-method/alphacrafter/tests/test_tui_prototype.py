"""Keyboard and layout checks for the simulated execution log."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alphax.tui import textual_available

if not textual_available():
    raise unittest.SkipTest("Textual optional dependency is not installed")

from alphax.tui.prototype import ApprovalDialog, DetailDialog, ExecutionLogPrototype, WorkspaceRail


class ExecutionLogPrototypeTests(unittest.IsolatedAsyncioTestCase):
    async def test_exit_button_can_be_clicked_from_narrow_workspace(self):
        with TemporaryDirectory() as workspace:
            app = ExecutionLogPrototype(Path(workspace))
            async with app.run_test(size=(34, 20)) as pilot:
                await pilot.press("ctrl+b")
                button = app.query_one("#exit-button")
                self.assertLessEqual(button.region.right, app.size.width)
                self.assertEqual(button.region.height, 1)
                await pilot.click("#exit-button")
                self.assertFalse(app.is_running)

    async def test_permission_details_deny_and_narrow_rail_preserve_draft(self):
        with TemporaryDirectory() as workspace:
            app = ExecutionLogPrototype(Path(workspace))
            async with app.run_test(size=(112, 30)) as pilot:
                self.assertTrue(app.query_one(WorkspaceRail).display)
                self.assertIs(app.focused, app.draft)
                app.draft.load_text("/permission")
                await pilot.press("enter")
                self.assertIsInstance(app.screen, ApprovalDialog)
                await pilot.press("enter")
                self.assertIsInstance(app.screen, DetailDialog)
                await pilot.press("escape", "escape")
                self.assertEqual(app.state, "approval")
                await pilot.resize_terminal(34, 20)
                await pilot.press("f8")
                decisions = app.screen.query_one("#decisions")
                self.assertLessEqual(decisions.query_one("#deny").region.right, decisions.content_region.right)
                await pilot.press("tab", "tab", "enter")
                self.assertEqual(app.state, "cancelled")
                self.assertFalse((Path(workspace) / "config").exists())

                app.draft.load_text("保留草稿")
                await pilot.resize_terminal(60, 22)
                await pilot.press("ctrl+b")
                self.assertTrue(app.query_one(WorkspaceRail).display)
                self.assertFalse(app.query_one("#conversation").display)
                await pilot.press("ctrl+b")
                self.assertEqual(app.draft.text, "保留草稿")
                self.assertIs(app.focused, app.draft)

    async def test_completion_cancel_and_full_tool_output(self):
        with TemporaryDirectory() as workspace:
            app = ExecutionLogPrototype(Path(workspace), ansi=True)
            app.files = ("研究/示例.py",)
            async with app.run_test(size=(112, 30)) as pilot:
                await pilot.press("f6", "up", "enter")
                self.assertIsInstance(app.screen, DetailDialog)
                self.assertIn("case_01", str(app.screen.query_one("#detail-body").children[0].content))
                await pilot.press("escape", "shift+f6")

                app.draft.load_text("@")
                app.draft.move_cursor((0, 1))
                await pilot.press("enter")
                self.assertEqual(app.draft.text, "@研究/示例.py ")
                app.draft.load_text("/run")
                await pilot.press("enter")
                self.assertEqual(app.state, "planning")
                await pilot.pause(0.65)
                self.assertEqual(app.state, "running")
                await pilot.press("ctrl+c")
                self.assertEqual(app.state, "cancelling")
                await pilot.pause(0.35)
                self.assertEqual(app.state, "cancelled")
