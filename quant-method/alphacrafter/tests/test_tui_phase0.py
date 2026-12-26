"""Command skeleton and optional dependency behavior for the TUI entry point."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parents[1]
SCRIPT = HERE / "run_research_session.py"


class TuiSkeletonTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {name: value for name, value in os.environ.items()
                    if name not in ("DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY")}

    def run_cli(self, *arguments, env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *arguments],
            capture_output=True,
            text=True,
            timeout=20,
            env=env or self.env,
        )

    def test_help_lists_tui_and_its_options_without_touching_store(self):
        store = self.root / "store"
        top = self.run_cli("--store", str(store), "--help")
        self.assertEqual(top.returncode, 0, top.stderr)
        self.assertIn("tui", top.stdout)
        help_output = self.run_cli("--store", str(store), "tui", "--help")
        self.assertEqual(help_output.returncode, 0, help_output.stderr)
        for option in ("--session", "--branch", "--theme"):
            self.assertIn(option, help_output.stdout)
        self.assertFalse(store.exists())

    def test_missing_optional_dependency_exits_safely_with_install_hint(self):
        fake = self.root / "fake-deps"
        package = fake / "textual"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text('raise ImportError("hidden for test")\n', encoding="utf-8")
        env = self.env | {"PYTHONPATH": str(fake) + os.pathsep + self.env.get("PYTHONPATH", "")}
        store = self.root / "untouched-store"
        completed = self.run_cli("--store", str(store), "tui", env=env)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("python -m pip install -e '.[tui]'", completed.stderr)
        self.assertFalse(store.exists(), "dependency check must run before opening the session store")

    def test_core_package_import_does_not_require_textual(self):
        script = (
            "import sys; import alphax.tui, alphax.tui.cli; "
            "assert 'textual' not in sys.modules; print('ok')"
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=20,
            env=self.env,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()
