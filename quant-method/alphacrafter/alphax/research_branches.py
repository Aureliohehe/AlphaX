"""SQLite lineage for append-only, branch-local research turns."""

import json
import re


MAIN_BRANCH = "main"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS branches(
    session_id TEXT NOT NULL REFERENCES sessions(id), id TEXT NOT NULL, name TEXT NOT NULL,
    fork_turn_id INTEGER REFERENCES turns(id), source_branch_id TEXT, created_at TEXT NOT NULL,
    PRIMARY KEY(session_id, id), FOREIGN KEY(session_id, source_branch_id) REFERENCES branches(session_id, id)
);
CREATE TABLE IF NOT EXISTS turn_lineage(
    turn_id INTEGER PRIMARY KEY REFERENCES turns(id), session_id TEXT NOT NULL, branch_id TEXT NOT NULL,
    parent_turn_id INTEGER REFERENCES turns(id),
    FOREIGN KEY(session_id, branch_id) REFERENCES branches(session_id, id)
);
CREATE INDEX IF NOT EXISTS lineage_branch ON turn_lineage(session_id, branch_id, turn_id);
CREATE TABLE IF NOT EXISTS context_checkpoints(
    session_id TEXT NOT NULL REFERENCES sessions(id), through_turn_id INTEGER NOT NULL REFERENCES turns(id),
    covered_turns INTEGER NOT NULL, context TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY(session_id, through_turn_id)
);
"""

_BRANCH_SUMMARY = """
SELECT b.*, COALESCE((
    SELECT MAX(t.id) FROM turns t JOIN turn_lineage l ON l.turn_id=t.id
    WHERE l.session_id=b.session_id AND l.branch_id=b.id AND t.status='completed'
), b.fork_turn_id) AS head_turn_id
FROM branches b WHERE b.session_id=?
"""


class UnknownBranch(ValueError):
    pass


def migrate(db):
    db.executescript(_SCHEMA)
    db.execute("BEGIN IMMEDIATE")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > 2:
        raise ValueError("Research session database was created by a newer version")
    if version == 0:
        db.execute("INSERT INTO branches SELECT id,'main','main',NULL,NULL,created_at FROM sessions")
        db.execute("""
            INSERT INTO turn_lineage
            SELECT id,session_id,'main', MAX(CASE WHEN status='completed' THEN id END)
            OVER (PARTITION BY session_id ORDER BY id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)
            FROM turns
        """)
        db.execute("PRAGMA user_version = 1")


def branches(db, session_id):
    return [dict(row) for row in db.execute(_BRANCH_SUMMARY + " ORDER BY b.created_at,b.id", (session_id,))]


def branch(db, session_id, branch_id):
    if not isinstance(branch_id, str) or (branch_id != MAIN_BRANCH and not re.fullmatch(r"[0-9a-f]{32}", branch_id)):
        raise UnknownBranch("Unknown branch in this research session")
    row = db.execute(_BRANCH_SUMMARY + " AND b.id=?", (session_id, branch_id)).fetchone()
    if row is None:
        raise UnknownBranch("Unknown branch in this research session")
    return dict(row)


def lineage(db, session_id, head_turn_id):
    return db.execute("""
        WITH RECURSIVE path(turn_id, parent_turn_id) AS (
            SELECT turn_id,parent_turn_id FROM turn_lineage WHERE session_id=? AND turn_id=?
            UNION ALL
            SELECT l.turn_id,l.parent_turn_id FROM path p JOIN turn_lineage l ON l.turn_id=p.parent_turn_id
            WHERE l.session_id=?
        )
        SELECT t.*, l.branch_id, l.parent_turn_id FROM path p JOIN turns t ON t.id=p.turn_id
        JOIN turn_lineage l ON l.turn_id=t.id ORDER BY t.id
    """, (session_id, head_turn_id, session_id)).fetchall()


def checkpoint(db, session_id, ancestors):
    if not ancestors:
        return None
    for row in db.execute(
        """SELECT * FROM context_checkpoints WHERE session_id=? AND through_turn_id<=?
           ORDER BY through_turn_id DESC""", (session_id, max(ancestors)),
    ):
        if row["through_turn_id"] in ancestors:
            return dict(row) | {"context": json.loads(row["context"])}
    return None
