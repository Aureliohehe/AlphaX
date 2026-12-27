"""Shared window and evidence-purpose rules for the final holdout."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3

FINAL_HOLDOUT = "final_holdout"


class SealedHoldoutError(ValueError):
    """A research path would consume a reserved final-holdout window."""


SCHEMA = """
    CREATE TABLE IF NOT EXISTS final_holdouts(
        id TEXT PRIMARY KEY,
        market TEXT NOT NULL,
        universe TEXT NOT NULL,
        panel_sha256 TEXT NOT NULL,
        calendar_sha256 TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        source_session_id TEXT NOT NULL REFERENCES sessions(id),
        seen_through TEXT NOT NULL,
        sealed_at TEXT NOT NULL,
        run_id TEXT,
        frozen_run_sha256 TEXT,
        CHECK((run_id IS NULL) = (frozen_run_sha256 IS NULL))
    )
"""


def assert_development_window(db, start, end, *, market="", universe="", panel_sha256=""):
    row = db.execute(
        """SELECT id FROM final_holdouts WHERE window_start <= ? AND window_end >= ?
           AND ((market=? AND universe=?) OR panel_sha256=?) LIMIT 1""",
        (end, start, market, universe, panel_sha256),
    ).fetchone()
    if row is not None:
        raise SealedHoldoutError("Research window overlaps a sealed final holdout")


def check_shared_window(start, end, **scope):
    """A centrally configured store also protects CLI jobs and secondary stores."""
    root = os.environ.get("ALPHAX_RESEARCH_STORE")
    if not root:
        return
    db_path = Path(root).resolve() / "sessions.sqlite3"
    if not db_path.is_file():
        raise ValueError("ALPHAX_RESEARCH_STORE must point to an initialized research store")
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        assert_development_window(db, start, end, **scope)


def require_authoritative_store(store: Path):
    configured = os.environ.get("ALPHAX_RESEARCH_STORE")
    if configured and store.resolve() != Path(configured).resolve():
        raise ValueError("Preregistration requires the store configured in ALPHAX_RESEARCH_STORE")


def assert_development_evidence(payload, path: Path | None = None):
    if isinstance(payload, dict) and payload.get("evidence_purpose") == FINAL_HOLDOUT:
        raise ValueError("Final holdout results cannot enter research feedback")
    if path is None:
        return
    for directory in path.resolve().parents:
        policy = directory / "evidence_policy.json"
        if policy.is_file():
            assert_development_evidence(json.loads(policy.read_text(encoding="utf-8")))


def check_scope_window(db, scope):
    windows = scope.get("windows", {})
    if "train" not in windows or "as_of" not in scope:
        return
    panel = scope.get("inputs", {}).get("panel", {})
    identity = {"market": scope.get("market", ""), "universe": scope.get("universe", ""),
                "panel_sha256": panel.get("sha256", "")}
    start, end = windows["train"][0], scope["as_of"]
    assert_development_window(db, start, end, **identity)
    check_shared_window(start, end, **identity)
