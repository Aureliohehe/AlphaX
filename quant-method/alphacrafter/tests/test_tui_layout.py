"""Pure layout geometry for the research session TUI."""

from __future__ import annotations

import unittest

from alphax.tui import layout


class LayoutGeometryTests(unittest.TestCase):
    def test_split_boundary_uses_minimum_chat_and_panel_columns(self):
        self.assertEqual(layout.CHAT_MIN_COLUMNS, 64)
        self.assertEqual(layout.PANEL_MIN_COLUMNS, 28)
        self.assertEqual(layout.DIVIDER_COLUMNS, 1)
        self.assertFalse(layout.can_split(92))
        self.assertTrue(layout.can_split(93))
        self.assertFalse(layout.can_split(0))

    def test_resolve_split_preserves_total_columns_and_minimums(self):
        split = layout.resolve_split(120, layout.DEFAULT_RATIO)
        self.assertEqual(split.chat, 81)
        self.assertEqual(split.panel, 38)
        self.assertEqual(split.chat + split.panel + layout.DIVIDER_COLUMNS, 120)
        for columns in (93, 100, 120, 200):
            split = layout.resolve_split(columns, 0.68)
            self.assertGreaterEqual(split.chat, layout.CHAT_MIN_COLUMNS)
            self.assertGreaterEqual(split.panel, layout.PANEL_MIN_COLUMNS)
            self.assertEqual(split.chat + split.panel + layout.DIVIDER_COLUMNS, columns)

    def test_ratio_range_clamps_and_nudges_within_feasible_bounds(self):
        low, high = layout.ratio_range(120)
        self.assertAlmostEqual(low, 64 / 120)
        self.assertAlmostEqual(high, (120 - 29) / 120)
        self.assertEqual(layout.clamp_ratio(120, 0.1), low)
        self.assertEqual(layout.clamp_ratio(120, 0.95), high)
        self.assertAlmostEqual(layout.clamp_ratio(120, 0.68), 0.68)
        nudged = layout.nudge_ratio(120, 0.68, layout.RESIZE_STEP_COLUMNS)
        self.assertGreater(nudged, 0.68)
        self.assertLessEqual(nudged, high)

    def test_geometry_requires_open_panel_and_wide_terminal(self):
        self.assertIsNone(layout.resolve_geometry(120, panel_open=False, zoom=False, ratio=0.68))
        self.assertIsNone(layout.resolve_geometry(92, panel_open=True, zoom=False, ratio=0.68))
        normal = layout.resolve_geometry(120, panel_open=True, zoom=False, ratio=0.68)
        self.assertEqual((normal.chat, normal.panel), (81, 38))
        zoomed = layout.resolve_geometry(120, panel_open=True, zoom=True, ratio=0.68)
        self.assertEqual(zoomed.chat, layout.CHAT_MIN_COLUMNS)
        self.assertEqual(zoomed.panel, 120 - layout.CHAT_MIN_COLUMNS - layout.DIVIDER_COLUMNS)

    def test_terminal_modes_cover_narrow_wide_and_too_small(self):
        self.assertEqual(layout.mode_for(20), "too_small")
        self.assertEqual(layout.mode_for(40), "narrow")
        self.assertEqual(layout.mode_for(80), "narrow")
        self.assertEqual(layout.mode_for(92), "narrow")
        self.assertEqual(layout.mode_for(93), "wide")
        info = layout.layout_info(40)
        self.assertEqual(info.mode, "narrow")
        self.assertTrue(info.compact)
        self.assertFalse(info.show_secondary)
        self.assertFalse(info.can_split)
        self.assertFalse(info.too_small)
        tiny = layout.layout_info(20)
        self.assertTrue(tiny.too_small)
        wide = layout.layout_info(120, panel_open=True)
        self.assertEqual(wide.mode, "wide")
        self.assertTrue(wide.can_split)
        self.assertIsNotNone(wide.split)
        self.assertEqual(wide.split.chat, 81)

    def test_display_width_handles_cjk_and_combining_characters(self):
        self.assertEqual(layout.display_width("alpha"), 5)
        self.assertEqual(layout.display_width("中文"), 4)
        self.assertEqual(layout.display_width("a中b"), 4)
        self.assertEqual(layout.display_width("e\u0301"), 1)
        self.assertEqual(layout.truncate_display("中文字符", 20), "中文字符")
        self.assertEqual(layout.truncate_display("中文字符", 5), "中文…")
        self.assertEqual(layout.truncate_display("ab", 1), "…")
        self.assertEqual(layout.truncate_display("中文", 0), "")


if __name__ == "__main__":
    unittest.main()
