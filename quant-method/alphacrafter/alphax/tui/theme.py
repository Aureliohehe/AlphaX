"""Semantic themes and terminal background detection for the TUI.

Role names and the ``auto`` background rule are adapted from dsh-TUI
(https://github.com/ccch1mneyyy/dsh-TUI, MIT License,
Copyright (c) 2026 chimney (ccch1mneyyy)). The day and night palettes
are inspired by its Mist Blue family. See docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import select
import sys
from time import monotonic


@dataclass(frozen=True)
class Theme:
    name: str
    colors: dict[str, str]
    ansi: bool = False
    no_color: bool = False


_NIGHT = {
    "paper": "#151a23",
    "surface": "#1b2230",
    "line": "#516078",
    "ink": "#e8e6e0",
    "muted": "#aab5c9",
    "subtle": "#8d9ab0",
    "accent": "#9bbbf2",
    "on_accent": "#162133",
    "success": "#92c6aa",
    "warning": "#e0ba7d",
    "error": "#ec9da8",
    "info": "#96cbd9",
    "tool": "#242e40",
    "selected": "#304260",
    "prompt": "#171e29",
    "user": "#e9a58e",
    "console": "#111310",
    "console_muted": "#b9c2b5",
    "console_line": "#343a32",
}

_DAY = {
    "paper": "#f5f7fb",
    "surface": "#ffffff",
    "line": "#a0b0ca",
    "ink": "#2f3849",
    "muted": "#495871",
    "subtle": "#596882",
    "accent": "#2e56a1",
    "on_accent": "#ffffff",
    "success": "#28614b",
    "warning": "#78531a",
    "error": "#a23e52",
    "info": "#216278",
    "tool": "#e9eff9",
    "selected": "#dce7fa",
    "prompt": "#f6f3ed",
    "user": "#a14930",
    "console": "#111310",
    "console_muted": "#b9c2b5",
    "console_line": "#343a32",
}

# Fixed 16-colour ANSI palette fallback for terminals without truecolor.
_ANSI = {
    "paper": "#000000",
    "surface": "#1c1c1c",
    "line": "#666666",
    "ink": "#e5e5e5",
    "muted": "#b2b2b2",
    "subtle": "#808080",
    "accent": "#29b8db",
    "on_accent": "#000000",
    "success": "#23d18b",
    "warning": "#f5f543",
    "error": "#f14c4c",
    "info": "#3b8eea",
    "tool": "#1c1c1c",
    "selected": "#3b3b3b",
    "prompt": "#000000",
    "user": "#e7a16b",
    "console": "#000000",
    "console_muted": "#b2b2b2",
    "console_line": "#666666",
}

THEMES = {
    "alpha-night": Theme("alpha-night", _NIGHT),
    "alpha-day": Theme("alpha-day", _DAY),
    "ansi": Theme("ansi", _ANSI, ansi=True),
}

_BACKGROUND_PATTERN = re.compile(
    r"\x1b\]11;rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})(?:\x07|\x1b\\)"
)


def get_theme(name: str) -> Theme:
    try:
        return THEMES[name]
    except KeyError:
        raise ValueError(f"Unknown TUI theme: {name}") from None


def no_color_active(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("NO_COLOR"))


def interactive_supported(env: dict[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return not no_color_active(env) and env.get("TERM", "").lower() != "dumb"


def resolve_theme(
    preference: str | None = None,
    *,
    env: dict[str, str] | None = None,
    background: str | None = None,
    persisted: str | None = None,
) -> Theme:
    env = os.environ if env is None else env
    chosen = preference or env.get("ALPHAX_TUI_THEME") or persisted or "alpha-night"
    if chosen == "auto":
        chosen = "alpha-day" if background == "light" else "alpha-night"
    selected = get_theme(chosen)
    if no_color_active(env):
        return Theme(selected.name, {}, ansi=selected.ansi, no_color=True)
    return selected


def background_for_palette(red: int, green: int, blue: int) -> str:
    luminance = (0.299 * red + 0.587 * green + 0.114 * blue) / 255
    return "light" if luminance >= 0.6 else "dark"


def parse_background_response(text: str) -> str | None:
    match = _BACKGROUND_PATTERN.search(text)
    if match is None:
        return None
    channels = [int(part, 16) * 255 // (16 ** len(part) - 1) for part in match.groups()]
    return background_for_palette(*channels)


def detect_background(timeout: float = 0.15) -> str | None:
    """Probe the terminal background with OSC 11 without blocking long."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        import termios
        import tty
    except ImportError:
        return None
    try:
        source = sys.stdin.fileno()
        output = sys.stdout.fileno()
        previous = termios.tcgetattr(source)
    except (OSError, ValueError, termios.error):
        return None
    try:
        tty.setcbreak(source)
        os.write(output, b"\x1b]11;?\x1b\\")
        deadline = monotonic() + timeout
        data = b""
        while len(data) < 256:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            ready, _, _ = select.select([source], [], [], remaining)
            if not ready:
                break
            data += os.read(source, 64)
            background = parse_background_response(data.decode("ascii", "ignore"))
            if background is not None:
                return background
            if b"\x07" in data or b"\x1b\\" in data:
                break
        return None
    except (OSError, ValueError, termios.error):
        return None
    finally:
        try:
            termios.tcsetattr(source, termios.TCSADRAIN, previous)
        except (OSError, ValueError, termios.error):
            pass
