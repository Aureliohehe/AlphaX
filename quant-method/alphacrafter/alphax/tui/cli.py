"""Command-line dispatch for the optional research session TUI."""

from __future__ import annotations

import sys

from . import TUI_INSTALL_COMMAND, textual_available


def run(args) -> int:
    """Validate TUI dependencies without touching the session store."""
    if not textual_available():
        print(
            "AlphaX TUI requires the optional Textual dependency. "
            f"Install it with: {TUI_INSTALL_COMMAND}",
            file=sys.stderr,
        )
        return 2
    from .app import run_tui

    return run_tui(
        store=args.store,
        session_id=args.session,
        branch_id=args.branch,
        theme_name=args.theme,
    )
