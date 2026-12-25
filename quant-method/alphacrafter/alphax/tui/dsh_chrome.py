"""Textual ports of dsh-TUI's terminal chrome.

Adapted from dsh-TUI at 24de0b5b (MIT, Copyright (c) 2026 chimney
(ccch1mneyyy)). See docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from dataclasses import dataclass
import re

from rich.cells import cell_len
from rich.text import Text


def allocate_bar_columns(values: tuple[int, ...], width: int) -> list[int]:
    """Port of StatusMetrics.allocateBarColumns and allocateProportionally."""
    total = sum(values)
    result = [0] * len(values)
    if width <= 0 or total <= 0:
        return result
    visible = sum(value > 0 for value in values)
    if visible < width:
        result = [int(value > 0) for value in values]
        width -= visible
    shares = [divmod(value * width, total) for value in values]
    remaining = width - sum(columns for columns, _ in shares)
    for index, (columns, _) in enumerate(shares):
        result[index] += columns
    for index in sorted(range(len(values)), key=lambda index: shares[index][1], reverse=True)[:remaining]:
        result[index] += 1
    return result


def context_bar_columns(values: tuple[int, ...], used: int, capacity: int, width: int) -> tuple[list[int], int, int]:
    """Port of StatusMetrics.contextBarColumns."""
    width = max(0, width)
    ratio = min(1.0, max(0.0, used / capacity)) if capacity > 0 else 0
    occupied = int(width * ratio + 0.5)
    segments = allocate_bar_columns(values, occupied)
    return segments, occupied - sum(segments), width - occupied


def prompt_edge(width: int, *, upper: bool, label: Text | None = None) -> Text:
    """Port of EffortInputBorder's static border row and right chip geometry."""
    left, right = ("╭", "╮") if upper else ("╰", "╯")
    if width < 2:
        return Text("─" * max(0, width))
    text = Text(left, no_wrap=True, overflow="crop")
    if label is not None and label.cell_len + 6 <= width:
        text.append("─" * (width - label.cell_len - 6) + " ")
        text.append_text(label)
        text.append(" ──")
    else:
        text.append("─" * (width - 2))
    text.append(right)
    return text


@dataclass(frozen=True)
class TabSlot:
    index: int
    left: int
    width: int


def panel_slots(titles: tuple[str, ...], active: int, width: int) -> list[TabSlot]:
    """Port of PanelBar's centered title with alternating icon slots."""
    middle_width = max(0, width - 2)
    icons = len(titles) - 1
    title_width = max(6, min(cell_len(titles[active]), max(6, middle_width - 2 * icons)))
    title_left = 1 + (middle_width - title_width) // 2
    pitch = max(2, (middle_width - title_width) // icons) if icons else 0
    slots = [TabSlot(active, title_left, title_width)]
    for offset in range(icons):
        distance = offset // 2 + 1
        if offset % 2:
            slots.append(TabSlot((active - distance) % len(titles), title_left - distance * pitch, pitch))
        else:
            left = title_left + title_width + (distance - 1) * pitch
            slots.append(TabSlot((active + distance) % len(titles), left, pitch))
    return sorted((slot for slot in slots if 0 < slot.left < width - 1), key=lambda slot: slot.left)


@dataclass(frozen=True)
class PatchLine:
    marker: str
    text: str
    old_number: int | None
    new_number: int | None


_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def patch_hunks(lines: list[str]) -> list[tuple[str, list[PatchLine]]]:
    """Port of diffPatch.lenientHunks and numberHunk for unified patches."""
    hunks: list[tuple[str, list[PatchLine]]] = []
    old_number = new_number = 0
    for line in lines:
        match = _HUNK.match(line)
        if match:
            old_number, new_number = map(int, match.groups())
            hunks.append((line, []))
        elif hunks and line[:1] in (" ", "-", "+"):
            marker = line[0]
            old = old_number if marker != "+" else None
            new = new_number if marker != "-" else None
            hunks[-1][1].append(PatchLine(marker, line[1:].expandtabs(3), old, new))
            old_number += old is not None
            new_number += new is not None
    return hunks


def _lcs_pairs(old: list[PatchLine], new: list[PatchLine]) -> list[tuple[int, int]]:
    """Port of SplitDiffView.lcsPairs, with case-insensitive anchors."""
    old_text = [line.text.lower() for line in old]
    new_text = [line.text.lower() for line in new]
    m, n = len(old), len(new)
    table = [[0] * (n + 1) for _ in range(m + 1)]
    for i in reversed(range(m)):
        for j in reversed(range(n)):
            table[i][j] = (table[i + 1][j + 1] + 1 if old_text[i] == new_text[j]
                           else max(table[i + 1][j], table[i][j + 1]))
    pairs = []
    i = j = 0
    while i < m and j < n:
        if old_text[i] == new_text[j]:
            pairs.append((i, j))
            i += 1
            j += 1
        elif table[i + 1][j] >= table[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def align_patch(lines: list[PatchLine]) -> list[tuple[PatchLine | None, PatchLine | None]]:
    """Port of SplitDiffView.alignPatchFile's hunk row pairing."""
    rows: list[tuple[PatchLine | None, PatchLine | None]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.marker == " ":
            rows.append((line, line))
            index += 1
            continue
        removed, added = [], []
        while index < len(lines) and lines[index].marker == "-":
            removed.append(lines[index])
            index += 1
        while index < len(lines) and lines[index].marker == "+":
            added.append(lines[index])
            index += 1
        pairs = ([(i, i) for i in range(len(removed))] if len(removed) == len(added)
                 else _lcs_pairs(removed, added))
        old_at = new_at = 0
        for old, new in pairs:
            rows.extend((entry, None) for entry in removed[old_at:old])
            rows.extend((None, entry) for entry in added[new_at:new])
            rows.append((removed[old], added[new]))
            old_at, new_at = old + 1, new + 1
        rows.extend((entry, None) for entry in removed[old_at:])
        rows.extend((None, entry) for entry in added[new_at:])
    return rows
