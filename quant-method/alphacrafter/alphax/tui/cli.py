"""Command-line dispatch for the optional research session TUI."""

from __future__ import annotations

import sys
from pathlib import Path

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
    if args.prototype:
        from .prototype import run_prototype

        if args.session or args.branch or args.theme not in (None, "auto", "ansi", "alpha-night"):
            print("The prototype runs a simulated session. Use --theme auto, ansi or alpha-night.", file=sys.stderr)
            return 2
        ansi = None if args.theme in (None, "auto") else args.theme == "ansi"
        return run_prototype(Path.cwd(), ansi=ansi)
    from .app import run_tui

    return run_tui(
        store=args.store,
        session_id=args.session,
        branch_id=args.branch,
        theme_name=args.theme,
    )
