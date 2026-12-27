"""Reserve a final holdout and bind its use to one frozen batch run."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from alphax.holdout_firewall import assert_development_window, check_shared_window, require_authoritative_store
from alphax.miner_memory import digest, utc_now
from alphax.research_session import ResearchSessions
from temporal import read_calendar, session_date
from trader_lite import file_fingerprint


def seal_holdout(sessions, session_id, panel: Path, start: str, end: str, seen_through: str):
    require_authoritative_store(sessions.root)
    start, end, seen_through = (date.fromisoformat(value).isoformat() for value in (start, end, seen_through))
    scope = sessions.session(session_id)["scope"]
    if not max(scope["as_of"], seen_through) < start <= end:
        raise ValueError("Final holdout must follow the source cutoff and declared seen_through")
    calendar_file = scope["inputs"]["calendar"]
    if file_fingerprint(Path(calendar_file["path"])) != calendar_file:
        raise ValueError("Source session calendar fingerprint changed")
    calendar = read_calendar(Path(calendar_file["path"]))
    if session_date(start) not in calendar or session_date(end) not in calendar:
        raise ValueError("Final holdout endpoints must be reference trading sessions")
    panel_hash = file_fingerprint(panel)["sha256"]
    proposal = {"market": scope["market"], "universe": scope["universe"], "panel_sha256": panel_hash,
                "calendar_sha256": calendar_file["sha256"], "window_start": start, "window_end": end,
                "source_session_id": session_id, "seen_through": seen_through}
    identifier = digest(proposal)
    with sessions._db() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT * FROM final_holdouts WHERE id=?", (identifier,)).fetchone()
        if existing is not None:
            return dict(existing)
        assert_development_window(db, start, end, market=scope["market"], universe=scope["universe"],
                                  panel_sha256=panel_hash)
        exposure = db.execute(
            """SELECT id FROM sessions WHERE json_extract(scope,'$.as_of') >= ?
               AND json_extract(scope,'$.windows.train[0]') <= ?
               AND ((json_extract(scope,'$.market')=? AND json_extract(scope,'$.universe')=?)
                    OR json_extract(scope,'$.inputs.panel.sha256')=?) LIMIT 1""",
            (start, end, scope["market"], scope["universe"], panel_hash),
        ).fetchone()
        prior_validation = db.execute(
            """SELECT id FROM candidate_validations WHERE window_end >= ? AND window_start <= ?
               AND ((market=? AND universe=?) OR json_extract(protocol_json,'$.scope.inputs.panel.sha256')=?)
               LIMIT 1""",
            (start, end, scope["market"], scope["universe"], panel_hash),
        ).fetchone()
        if exposure is not None or prior_validation is not None:
            raise ValueError("Final holdout overlaps an existing research scope or validation")
        now = utc_now()
        db.execute(
            """INSERT INTO final_holdouts(id,market,universe,panel_sha256,calendar_sha256,
                                          window_start,window_end,source_session_id,seen_through,sealed_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (identifier, *proposal.values(), now),
        )
    return {"id": identifier, **proposal, "sealed_at": now, "run_id": None, "frozen_run_sha256": None}


def check_pipeline_window(store, seal_id, plan, panel_hash, calendar_hash, *, resume=False):
    start, end = plan["rounds"][0]["train_start"], plan["holdout"]["end"]
    if store is None:
        if seal_id:
            raise ValueError("A final holdout run requires --research-store")
        check_shared_window(start, end, panel_sha256=panel_hash)
        return
    if not (store / "sessions.sqlite3").is_file():
        raise ValueError("Research store is missing sessions.sqlite3")
    with ResearchSessions(store)._db() as db:
        if seal_id is None:
            assert_development_window(db, start, end, panel_sha256=panel_hash)
            check_shared_window(start, end, panel_sha256=panel_hash)
            return
        require_authoritative_store(store)
        row = db.execute("SELECT * FROM final_holdouts WHERE id=?", (seal_id,)).fetchone()
        if (row is None or row["panel_sha256"] != panel_hash or row["calendar_sha256"] != calendar_hash
                or (row["window_start"], row["window_end"]) != (plan["holdout"]["start"], end)):
            raise ValueError("Final holdout requires its sealed panel, calendar and exact dates")
        if row["run_id"] is not None and not resume:
            raise ValueError("Final holdout was already consumed by a frozen run")
        assert_development_window(db, start, plan["selection"]["end"], market=row["market"],
                                  universe=row["universe"], panel_sha256=panel_hash)
        check_shared_window(start, plan["selection"]["end"], market=row["market"],
                            universe=row["universe"], panel_sha256=panel_hash)


def claim_holdout(store, seal_id, run_id, frozen_run):
    with ResearchSessions(store)._db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT run_id,frozen_run_sha256 FROM final_holdouts WHERE id=?", (seal_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown final holdout seal")
        if row["run_id"] is None:
            db.execute("UPDATE final_holdouts SET run_id=?,frozen_run_sha256=? WHERE id=?",
                       (run_id, frozen_run, seal_id))
        elif (row["run_id"], row["frozen_run_sha256"]) != (run_id, frozen_run):
            raise ValueError("Final holdout was already consumed by another frozen run")
