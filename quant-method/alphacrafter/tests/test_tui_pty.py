"""Real-PTY smoke tests for TUI startup, browsing, exit and terminal restore."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
import pty
import select
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest

from alphax.tui import textual_available

if not textual_available():
    raise unittest.SkipTest("Textual optional dependency is not installed; run make test-tui")

import numpy as np
import pandas as pd

from alphax.research_session import ResearchSessions
from research_pair import prepare_scope


HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "run_research_session.py"
ALT_ENTER = b"\x1b[?1049h"
ALT_LEAVE = b"\x1b[?1049l"
CURSOR_SHOW = b"\x1b[?25h"


class TuiPtyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = self.root / "store"
        self.env = {
            name: value for name, value in os.environ.items()
            if name not in ("DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY", "ALPHAX_TUI_THEME", "NO_COLOR")
        }
        self.env |= {
            "TERM": "xterm-256color",
            "HOME": str(self.root / "home"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
        }

    def spawn(self, *arguments):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--store", str(self.store), *arguments],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=self.root,
            env=self.env,
            close_fds=True,
        )
        os.close(slave)
        self.addCleanup(lambda: os.close(master) if master is not None else None)
        return process, master

    def read_until(self, process, master, needle: bytes, timeout: float = 10.0) -> bytes:
        data = b""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if chunk:
                    data += chunk
                    if needle in data:
                        return data
            elif process.poll() is not None:
                break
        if needle not in data:
            self.fail(f"PTY output never contained {needle!r}; got tail {data[-500:]!r}")
        return data

    def drain(self, process, master, timeout: float = 3.0) -> bytes:
        data = b""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.05)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                data += chunk
        return data

    def create_fixture_session(self):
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
        config = {
            "market": "us", "universe": "synthetic-pty",
            "panel": "panel.csv", "calendar": "calendar.csv",
            "as_of": dates[24].date().isoformat(), "train_start": dates[0].date().isoformat(),
            "train_end": dates[18].date().isoformat(),
        }
        sessions = ResearchSessions(self.store)
        return sessions.create(prepare_scope(config, self.root), {"name": "fake-model", "base_url": ""})

    def test_empty_home_quit_restores_alternate_screen_and_cursor(self):
        process, master = self.spawn("tui")
        try:
            output = self.read_until(process, master, b"AlphaX")
            self.assertIn(ALT_ENTER, output)
            os.write(master, b"q")
            process.wait(timeout=10)
            output += self.drain(process, master)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        self.assertEqual(process.returncode, 0)
        self.assertIn(ALT_LEAVE, output)
        self.assertIn(CURSOR_SHOW, output)

    def test_open_existing_session_without_model_key_and_double_ctrl_c(self):
        session_id = self.create_fixture_session()
        process, master = self.spawn("tui", "--session", session_id)
        try:
            output = self.read_until(process, master, b"synthetic-pty")
            self.assertNotIn(b"DEEPSEEK_API_KEY", output)
            os.write(master, b"\x03")
            time.sleep(0.4)
            output += self.drain(process, master, timeout=0.5)
            os.write(master, b"\x03")
            process.wait(timeout=10)
            output += self.drain(process, master)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        self.assertEqual(process.returncode, 0)
        self.assertIn(ALT_LEAVE, output)
        self.assertIn(CURSOR_SHOW, output)
        self.assertEqual(ResearchSessions(self.store).show(session_id)["id"], session_id)

    def test_sigterm_restores_terminal_state(self):
        process, master = self.spawn("tui")
        try:
            output = self.read_until(process, master, b"AlphaX")
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=10)
            output += self.drain(process, master)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn(ALT_LEAVE, output)
        self.assertIn(CURSOR_SHOW, output)


if __name__ == "__main__":
    unittest.main()
