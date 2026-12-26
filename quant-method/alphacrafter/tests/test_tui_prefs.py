"""Preference persistence for the TUI without storing secrets."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from alphax.tui import prefs


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_path_respects_xdg_config_home_and_defaults_to_home(self):
        self.assertEqual(
            prefs.prefs_path({"XDG_CONFIG_HOME": str(self.root)}),
            self.root / "alphax" / "tui.json",
        )
        home = self.root / "home"
        self.assertEqual(prefs.prefs_path({"HOME": str(home)}), home / ".config" / "alphax" / "tui.json")

    def test_missing_or_corrupt_file_falls_back_to_defaults(self):
        path = self.root / "tui.json"
        defaults = prefs.load_prefs(path)
        self.assertEqual(defaults["theme"], "alpha-night")
        self.assertIsNone(defaults["recent_session"])
        self.assertEqual(defaults["keymap"], {})
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(prefs.load_prefs(path), defaults)
        path.write_text(json.dumps({"theme": 42, "recent_session": 7, "keymap": []}), encoding="utf-8")
        self.assertEqual(prefs.load_prefs(path), defaults)

    def test_round_trip_ignores_unknown_and_secret_fields(self):
        path = self.root / "nested" / "tui.json"
        payload = {
            "theme": "alpha-day",
            "recent_session": "abc",
            "recent_branch": "main",
            "sidebar_open": False,
            "keymap": {"help": "f1"},
            "api_key": "should-never-be-written",
            "base_url": "https://secret.example",
        }
        prefs.save_prefs(payload, path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("api_key", raw)
        self.assertNotIn("base_url", raw)
        self.assertEqual(raw["theme"], "alpha-day")
        self.assertEqual(prefs.load_prefs(path)["keymap"], {"help": "f1"})
        prefs.update_pref("theme", "ansi", path)
        self.assertEqual(prefs.load_prefs(path)["theme"], "ansi")
        self.assertEqual(prefs.load_prefs(path)["recent_session"], "abc")

    def test_invalid_theme_and_keymap_values_are_ignored_on_load(self):
        path = self.root / "tui.json"
        path.write_text(json.dumps({"theme": "not-a-theme", "keymap": {"help": 1, "quit": "ctrl+q"}}),
                        encoding="utf-8")
        loaded = prefs.load_prefs(path)
        self.assertEqual(loaded["theme"], "alpha-night")
        self.assertEqual(loaded["keymap"], {"quit": "ctrl+q"})


if __name__ == "__main__":
    unittest.main()
