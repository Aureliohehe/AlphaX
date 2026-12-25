"""Small persistent UI preferences for the TUI; never stores secrets."""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import uuid4

from .theme import THEMES


DEFAULTS = {
    "theme": "alpha-night",
    "recent_session": None,
    "recent_branch": None,
    "sidebar_open": True,
    "keymap": {},
}
_VALID_THEMES = set(THEMES) | {"auto"}
_ALLOWED = set(DEFAULTS)


def prefs_path(env: dict[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    config_home = env.get("XDG_CONFIG_HOME")
    if config_home:
        return Path(config_home) / "alphax" / "tui.json"
    home = env.get("HOME")
    base = Path(home) if home else Path.home()
    return base / ".config" / "alphax" / "tui.json"


def _clean(value) -> dict:
    cleaned = dict(DEFAULTS)
    cleaned["keymap"] = {}
    if not isinstance(value, dict):
        return cleaned
    theme = value.get("theme")
    if isinstance(theme, str) and theme in _VALID_THEMES:
        cleaned["theme"] = theme
    for key in ("recent_session", "recent_branch"):
        if value.get(key) is None or isinstance(value.get(key), str):
            cleaned[key] = value.get(key)
    sidebar = value.get("sidebar_open")
    if isinstance(sidebar, bool):
        cleaned["sidebar_open"] = sidebar
    keymap = value.get("keymap")
    if isinstance(keymap, dict):
        cleaned["keymap"] = {
            str(action): binding for action, binding in keymap.items()
            if isinstance(action, str) and isinstance(binding, str) and action and binding
        }
    return cleaned


def load_prefs(path: Path | None = None, env: dict[str, str] | None = None) -> dict:
    target = prefs_path(env) if path is None else Path(path)
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return _clean({})
    return _clean(payload)


def save_prefs(preferences: dict, path: Path | None = None, env: dict[str, str] | None = None) -> dict:
    target = prefs_path(env) if path is None else Path(path)
    cleaned = _clean(preferences)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    temporary.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return cleaned


def update_pref(key: str, value, path: Path | None = None, env: dict[str, str] | None = None) -> dict:
    if key not in _ALLOWED:
        raise KeyError(f"Unknown TUI preference: {key}")
    current = load_prefs(path, env)
    current[key] = value
    cleaned = _clean(current)
    return save_prefs(cleaned, path, env)
