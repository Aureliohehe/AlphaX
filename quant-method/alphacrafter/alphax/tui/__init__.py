"""Optional terminal interface for AlphaX research sessions.

The package itself has no dependency on Textual so the core environment can
import and test the CLI entry point without the ``tui`` extra installed.
"""

from __future__ import annotations

TUI_INSTALL_COMMAND = "python -m pip install -e '.[tui]'"


def textual_available() -> bool:
    """Return whether the optional Textual dependency can be imported."""
    try:
        import textual  # noqa: F401
    except ImportError:
        return False
    return True
