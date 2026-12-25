"""Pure layout geometry for the AlphaX research TUI.

Geometry constants and the split/zoom model are adapted from dsh-TUI
(https://github.com/ccch1mneyyy/dsh-TUI, MIT License,
Copyright (c) 2026 chimney (ccch1mneyyy)). See docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import unicodedata


# Mirrors dsh-TUI sidePanel/dimensions.ts anchors.
CHAT_MIN_COLUMNS = 64
PANEL_MIN_COLUMNS = 28
DIVIDER_COLUMNS = 1
DEFAULT_RATIO = 0.68
ZOOM_TARGET_RATIO = 0.20
RESIZE_STEP_COLUMNS = 4
TOO_SMALL_COLUMNS = 32


@dataclass(frozen=True)
class Split:
    chat: int
    panel: int


@dataclass(frozen=True)
class LayoutInfo:
    columns: int
    mode: str
    compact: bool
    show_secondary: bool
    can_split: bool
    too_small: bool
    split: Split | None


def can_split(columns: int) -> bool:
    return columns >= CHAT_MIN_COLUMNS + PANEL_MIN_COLUMNS + DIVIDER_COLUMNS


def ratio_range(columns: int) -> tuple[float, float]:
    if columns <= 0:
        return 0.0, 1.0
    return (
        min(1.0, CHAT_MIN_COLUMNS / columns),
        max(0.0, (columns - PANEL_MIN_COLUMNS - DIVIDER_COLUMNS) / columns),
    )


def clamp_ratio(columns: int, ratio: float) -> float:
    low, high = ratio_range(columns)
    return min(max(ratio, min(low, high)), high)


def resolve_split(columns: int, ratio: float) -> Split:
    if not can_split(columns):
        raise ValueError("Terminal is too narrow to split")
    chat = min(
        max(math.floor(columns * ratio), CHAT_MIN_COLUMNS),
        columns - PANEL_MIN_COLUMNS - DIVIDER_COLUMNS,
    )
    return Split(chat=chat, panel=columns - chat - DIVIDER_COLUMNS)


def resolve_zoom(columns: int) -> Split:
    return resolve_split(columns, ZOOM_TARGET_RATIO)


def resolve_geometry(columns: int, *, panel_open: bool, zoom: bool, ratio: float) -> Split | None:
    if not panel_open or not can_split(columns):
        return None
    return resolve_zoom(columns) if zoom else resolve_split(columns, ratio)


def nudge_ratio(columns: int, ratio: float, delta_columns: int) -> float:
    if columns <= 0:
        return ratio
    return clamp_ratio(columns, ratio + delta_columns / columns)


def mode_for(columns: int) -> str:
    if columns < TOO_SMALL_COLUMNS:
        return "too_small"
    if can_split(columns):
        return "wide"
    return "narrow"


def layout_info(
    columns: int,
    *,
    panel_open: bool = False,
    zoom: bool = False,
    ratio: float = DEFAULT_RATIO,
) -> LayoutInfo:
    mode = mode_for(columns)
    return LayoutInfo(
        columns=columns,
        mode=mode,
        compact=columns < 80,
        show_secondary=columns >= 56,
        can_split=can_split(columns),
        too_small=mode == "too_small",
        split=resolve_geometry(columns, panel_open=panel_open, zoom=zoom, ratio=ratio),
    )


def display_width(text: str) -> int:
    width = 0
    for char in text:
        if ord(char) < 32 or ord(char) == 127:
            continue
        category = unicodedata.category(char)
        if category in ("Mn", "Me", "Cf"):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def truncate_display(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if display_width(text) <= width:
        return text
    budget = max(0, width - 1)
    result = []
    used = 0
    for char in text:
        char_width = display_width(char)
        if used + char_width > budget:
            break
        result.append(char)
        used += char_width
    return "".join(result) + "…"
