"""Semantic themes and terminal capability rules for the TUI."""

from __future__ import annotations

import unittest

from alphax.tui import theme


REQUIRED_ROLES = {
    "paper", "surface", "line", "ink", "muted", "subtle", "accent", "on_accent",
    "success", "warning", "error", "info", "tool", "selected", "prompt", "user",
}


class ThemeTests(unittest.TestCase):
    def test_builtin_themes_define_all_semantic_roles(self):
        for name in ("alpha-night", "alpha-day", "ansi"):
            with self.subTest(name=name):
                selected = theme.get_theme(name)
                self.assertTrue(REQUIRED_ROLES <= selected.colors.keys())
                self.assertEqual(selected.name, name)
        night = theme.get_theme("alpha-night")
        day = theme.get_theme("alpha-day")
        self.assertNotEqual(night.colors["paper"], day.colors["paper"])
        self.assertEqual(night.colors["paper"], "#151a23")
        self.assertTrue(theme.get_theme("ansi").ansi)

    def test_resolve_theme_precedence_and_auto_background(self):
        self.assertEqual(theme.resolve_theme("alpha-day").name, "alpha-day")
        env = {"ALPHAX_TUI_THEME": "ansi"}
        self.assertEqual(theme.resolve_theme(None, env=env, persisted="alpha-day").name, "ansi")
        self.assertEqual(theme.resolve_theme("alpha-night", env=env, persisted="alpha-day").name, "alpha-night")
        self.assertEqual(theme.resolve_theme(None, persisted="alpha-day").name, "alpha-day")
        self.assertEqual(theme.resolve_theme(None).name, "alpha-night")
        self.assertEqual(theme.resolve_theme("auto", background="light").name, "alpha-day")
        self.assertEqual(theme.resolve_theme("auto", background="dark").name, "alpha-night")
        self.assertEqual(theme.resolve_theme("auto", background=None).name, "alpha-night")
        with self.assertRaisesRegex(ValueError, "Unknown TUI theme"):
            theme.resolve_theme("missing-theme")

    def test_no_color_returns_plain_theme_without_palette(self):
        plain = theme.resolve_theme("alpha-night", env={"NO_COLOR": "1"})
        self.assertTrue(plain.no_color)
        self.assertEqual(plain.colors, {})
        interactive = theme.resolve_theme("alpha-night", env={"NO_COLOR": "1"})
        self.assertFalse(theme.interactive_supported({"NO_COLOR": "1"}))
        self.assertFalse(theme.interactive_supported({"TERM": "dumb"}))
        self.assertTrue(theme.interactive_supported({"TERM": "xterm-256color"}))

    def test_osc11_background_response_parsing(self):
        self.assertEqual(theme.parse_background_response("\x1b]11;rgb:ffff/ffff/ffff\x1b\\"), "light")
        self.assertEqual(theme.parse_background_response("\x1b]11;rgb:0000/0000/0000\x07"), "dark")
        self.assertEqual(theme.parse_background_response("\x1b]11;rgb:8080/8080/8080\x1b\\"), "dark")
        self.assertIsNone(theme.parse_background_response("not a terminal response"))
        self.assertEqual(theme.background_for_palette(255, 255, 255), "light")
        self.assertEqual(theme.background_for_palette(0, 0, 0), "dark")


if __name__ == "__main__":
    unittest.main()
