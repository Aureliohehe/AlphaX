"""Interoperability between the TUI and the existing CLI session store."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

from alphax.research_agent import Message, ModelReply, TextDelta
from alphax.tui.controller import TuiController
from research_pair import prepare_scope


HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "run_research_session.py"


def stub_model(messages, tools, control):
    prompt = messages[-1].content
    yield TextDelta("stream ")
    yield ModelReply(Message("assistant", f"reply: {prompt}"), "stop")


class TuiCliInteropTests(unittest.TestCase):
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
        self.scope = {
            "market": "us", "universe": "synthetic-interop",
            "panel": "panel.csv", "calendar": "calendar.csv",
            "as_of": dates[24].date().isoformat(), "train_start": dates[0].date().isoformat(),
            "train_end": dates[18].date().isoformat(),
        }
        self.scope_path = self.root / "scope.json"
        self.scope_path.write_text(json.dumps(self.scope), encoding="utf-8")
        self.store = self.root / "store"
        self.env = {name: value for name, value in os.environ.items()
                    if name not in ("DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY")}

    def cli(self, *args):
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "--store", str(self.store), *args],
            capture_output=True, text=True, timeout=20, env=self.env,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def test_cli_created_session_is_continued_in_tui_and_readable_from_cli(self):
        created = self.cli("create", "--scope", str(self.scope_path), "--model", "fake-model")
        session_id = created["session_id"]
        controller = TuiController(self.store, model=stub_model)
        try:
            controller.open_session(session_id)
            controller.send("from tui")
            self.assertTrue(controller.wait_for_idle(5))
            controller.poll_events()
            self.assertEqual(controller.show["turns"][-1]["answer"], "reply: from tui")
        finally:
            controller.close(2.0)
        listed = self.cli("list")
        self.assertIn(session_id, [row["session_id"] for row in listed])
        shown = self.cli("show", session_id)
        self.assertEqual(shown["id"], session_id)
        self.assertEqual(shown["branch"]["id"], "main")
        self.assertEqual(shown["turns"][-1]["status"], "completed")
        self.assertEqual(shown["turns"][-1]["answer"], "reply: from tui")

    def test_tui_created_session_and_branch_are_readable_from_cli(self):
        controller = TuiController(self.store, model=stub_model)
        try:
            session_id = controller.create_session(
                self.scope | {"universe": "tui-created"}, self.root, {"name": "fake-model", "base_url": ""},
            )
            controller.send("created in tui")
            self.assertTrue(controller.wait_for_idle(5))
            controller.poll_events()
            first_turn = controller.show["turns"][0]["id"]
            branch = controller.fork_branch(first_turn, "cli-visible-branch")
            branch_id = branch["id"]
        finally:
            controller.close(2.0)
        listed = self.cli("list")
        row = next(item for item in listed if item["session_id"] == session_id)
        self.assertEqual(row["universe"], "tui-created")
        branches = self.cli("branches", session_id)["branches"]
        self.assertIn(branch_id, [item["id"] for item in branches])
        shown = self.cli("show", session_id, "--branch", branch_id)
        self.assertEqual(shown["branch"]["id"], branch_id)
        self.assertEqual(shown["turns"][-1]["id"], first_turn)


if __name__ == "__main__":
    unittest.main()
