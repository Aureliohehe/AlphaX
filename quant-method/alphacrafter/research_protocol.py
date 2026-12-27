"""Freeze, execute and publish independent factor validations from the research CLI."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import math
from pathlib import Path

from alphax.checkpoint import lock_run, publish_json
from alphax.miner_memory import digest, encode, utc_now
from alphax.research_experiments import verify_scope_snapshot
from alphax.research_session import ResearchSessions, code_version_snapshot
from research_pair import evaluate_validation_pair
from temporal import read_calendar, session_date
from trader_lite import file_fingerprint


CANDIDATE_PREFIX = "promoted-"
_VERSION = 1


def _validation_policy(config, plan):
    fields = {
        "validation_start", "validation_end", "seen_through", "horizon",
        "min_delta_rank_ic", "min_paired_sessions", "min_coverage",
    }
    if not isinstance(config, dict) or set(config) != fields:
        raise ValueError(f"Validation config needs exactly these fields: {', '.join(sorted(fields))}")
    start, end, seen = (date.fromisoformat(config[key]).isoformat() if isinstance(config[key], str) else ""
                        for key in ("validation_start", "validation_end", "seen_through"))
    scope = plan["scope_snapshot"]
    if not seen or not end or not max(seen, scope["as_of"]) < start <= end:
        raise ValueError("Validation must start after both the source as_of and seen_through")
    if config["horizon"] not in plan["protocol"]["prediction_horizons"]:
        raise ValueError("Validation horizon must be registered in the approved research plan")
    if type(config["min_paired_sessions"]) is not int or config["min_paired_sessions"] < 2:
        raise ValueError("min_paired_sessions must be an integer of at least 2")
    for key, high in (("min_delta_rank_ic", 2), ("min_coverage", 1)):
        value = config[key]
        if type(value) not in (int, float) or not 0 < value <= high or not math.isfinite(value):
            raise ValueError(f"{key} must be finite and in (0, {high}]")
    calendar = read_calendar(Path(scope["inputs"]["calendar"]["path"]))
    if session_date(start) not in calendar or session_date(end) not in calendar:
        raise ValueError("Validation endpoints must be reference trading sessions")
    return config | {"validation_start": start, "validation_end": end, "seen_through": seen}


def _decision(policy, metrics):
    delta = metrics["variant_minus_control"]["rank_ic"]
    variant = metrics["variant"]["rank_ic"]
    coverage = metrics["native_coverage"]
    reasons = []
    if metrics["sample"]["paired_sessions"] < policy["min_paired_sessions"]:
        reasons.append("Paired session count is below the frozen minimum")
    if any(value is None or value < policy["min_coverage"] for value in coverage.values()):
        reasons.append("Control or variant coverage is below the frozen minimum")
    if delta is None:
        reasons.append("Paired Rank IC delta is unavailable")
    if reasons:
        return "insufficient_evidence", reasons
    if delta < policy["min_delta_rank_ic"]:
        reasons.append("Paired Rank IC delta is below the frozen threshold")
    if variant <= 0:
        reasons.append("Variant Rank IC is not positive in the frozen direction")
    return ("rejected" if reasons else "passed"), reasons


class ResearchProtocol:
    def __init__(self, sessions: ResearchSessions):
        self.sessions = sessions

    @staticmethod
    def _row(db, validation_id):
        row = db.execute("SELECT * FROM candidate_validations WHERE id=?", (validation_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown candidate validation: {validation_id}")
        return row

    @staticmethod
    def _manifest(row):
        manifest = json.loads(row["protocol_json"])
        if digest(manifest) != row["id"]:
            raise ValueError("Frozen validation protocol fingerprint changed")
        return manifest

    @staticmethod
    def _assert_current(db, manifest):
        row = db.execute(
            """SELECT e.active_revision, e.plan_status, r.state, r.plan_fingerprint,
                      r.config_fingerprint, r.dataset_fingerprint, r.code_version
               FROM experiments e JOIN experiment_plan_revisions r ON r.experiment_id=e.id
               WHERE e.id=? AND r.revision=?""",
            (manifest["experiment_id"], manifest["revision"]),
        ).fetchone()
        if (row is None or row["active_revision"] != manifest["revision"]
                or row["plan_status"] != "approved" or row["state"] != "approved"
                or any(row[field] != manifest[field] for field in (
                    "plan_fingerprint", "config_fingerprint", "dataset_fingerprint", "code_version",
                ))):
            raise ValueError("Validation requires the originating approved plan revision and fingerprints")

    def _assert_code(self, manifest):
        if code_version_snapshot(exclude_paths=(self.sessions.root,)) != manifest["code_version"]:
            raise ValueError("Validation code version changed since preregistration")

    def _report_path(self, validation_id):
        return self.sessions.root / "candidate-validations" / validation_id / "report.json"

    def _read_report(self, row):
        path = self._report_path(row["id"])
        try:
            evidence = path.read_bytes()
        except OSError as error:
            raise ValueError("Independent validation report is missing or unreadable") from error
        if sha256(evidence).hexdigest() != row["report_sha256"]:
            raise ValueError("Independent validation report fingerprint changed")
        report = json.loads(evidence)
        if report["validation_id"] != row["id"] or report["verdict"] != row["verdict"]:
            raise ValueError("Independent validation report disagrees with the registered decision")
        return report

    def freeze(self, experiment_id, revision, config):
        detail = self.sessions.get_experiment(experiment_id)
        plan = detail["active_plan"]
        if type(revision) is not int or plan is None or plan["revision"] != revision:
            raise ValueError("Freeze requires the active plan revision")
        policy = _validation_policy(config, plan)
        if not plan["code_version"]:
            raise ValueError("Freeze requires a pinned repository code version")
        pair = {role: plan["protocol"][role] for role in ("control", "variant")}
        variant_hash = digest(pair["variant"])
        manifest = {
            "schema_version": _VERSION,
            "experiment_id": experiment_id, "revision": revision,
            "hypothesis": plan["hypothesis"], "pair": pair,
            "scope": plan["scope_snapshot"], "policy": policy,
            **{field: plan[field] for field in (
                "plan_fingerprint", "config_fingerprint", "dataset_fingerprint", "code_version",
            )},
        }
        validation_id = digest(manifest)
        with self.sessions._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._assert_current(db, manifest)
            existing = db.execute(
                "SELECT id FROM candidate_validations WHERE experiment_id=? AND revision=?",
                (experiment_id, revision),
            ).fetchone()
            if existing is None:
                session = db.execute("SELECT * FROM sessions WHERE id=?", (detail["source_session_id"],)).fetchone()
                if session is None:
                    raise ValueError("Originating research session is missing")
                self.sessions._validated_plan_submission(db, session, experiment_id, revision, pair)
                lineage_id = db.execute(
                    """WITH RECURSIVE parents(id, parent_id) AS (
                           SELECT id, parent_experiment_id FROM experiments WHERE id=?
                           UNION ALL
                           SELECT e.id, e.parent_experiment_id FROM experiments e
                           JOIN parents p ON p.parent_id=e.id
                       )
                       SELECT id FROM parents WHERE parent_id IS NULL""",
                    (experiment_id,),
                ).fetchone()["id"]
                scope = manifest["scope"]
                start, end = policy["validation_start"], policy["validation_end"]
                overlap = db.execute(
                    """SELECT id FROM candidate_validations WHERE market=? AND universe=?
                       AND (lineage_id=? OR candidate_hash=?)
                       AND window_start <= ? AND window_end >= ? LIMIT 1""",
                    (scope["market"], scope["universe"], lineage_id, variant_hash, end, start),
                ).fetchone()
                if overlap is not None:
                    raise ValueError(f"Validation window overlaps a reserved window for this candidate or lineage: {overlap['id']}")
                db.execute(
                    """INSERT INTO candidate_validations(
                           id,experiment_id,revision,lineage_id,candidate_hash,market,universe,
                           window_start,window_end,protocol_json,frozen_at
                       ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (validation_id, experiment_id, revision, lineage_id, variant_hash,
                     scope["market"], scope["universe"], start, end, encode(manifest), utc_now()),
                )
            elif existing["id"] != validation_id:
                raise ValueError("Validation is already frozen for this revision")
        return self.show(validation_id)

    def show(self, validation_id):
        with self.sessions._db() as db:
            row = self._row(db, validation_id)
            return {
                "id": row["id"], "protocol": self._manifest(row), "frozen_at": row["frozen_at"],
                "status": "promoted" if row["promoted_at"] else row["verdict"] or "frozen",
                "promoted_at": row["promoted_at"], "report_sha256": row["report_sha256"],
                "report": self._read_report(row) if row["report_sha256"] else None,
            }

    def validate(self, validation_id):
        with self.sessions._db() as db:
            row = self._row(db, validation_id)
            if row["report_sha256"]:
                return self.show(validation_id)
            manifest = self._manifest(row)
            self._assert_current(db, manifest)
        self._assert_code(manifest)
        policy = manifest["policy"]
        path = self._report_path(validation_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with lock_run(path.parent):
            with self.sessions._db() as db:
                if self._row(db, validation_id)["report_sha256"]:
                    return self.show(validation_id)
                self._assert_current(db, manifest)
            metrics = evaluate_validation_pair(
                manifest["scope"], manifest["pair"],
                policy["validation_start"], policy["validation_end"], policy["horizon"],
            )
            verdict, reasons = _decision(policy, metrics)
            report = {"validation_id": validation_id, "verdict": verdict, "reasons": reasons, "metrics": metrics}
            self._assert_code(manifest)
            with self.sessions._db() as db:
                db.execute("BEGIN IMMEDIATE")
                self._assert_current(db, manifest)
                # Recover a report atomically published before an interrupted SQLite commit.
                if path.exists():
                    if json.loads(path.read_bytes()) != report:
                        raise ValueError("Existing uncommitted report differs from re-executed validation")
                else:
                    publish_json(path, report)
                db.execute(
                    "UPDATE candidate_validations SET verdict=?, report_sha256=? WHERE id=?",
                    (verdict, file_fingerprint(path)["sha256"], validation_id),
                )
        return self.show(validation_id)

    def promote(self, validation_id):
        validation = self.show(validation_id)
        if validation["promoted_at"]:
            return validation
        if validation["status"] != "passed":
            raise ValueError("Promotion requires a passing independent validation report")
        manifest = validation["protocol"]
        self._assert_code(manifest)
        verify_scope_snapshot(manifest["scope"])
        with self.sessions._db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._assert_current(db, manifest)
            row = self._row(db, validation_id)
            self._read_report(row)
            previous = db.execute(
                """SELECT id FROM candidate_validations WHERE market=? AND universe=? AND candidate_hash=?
                   AND promoted_at IS NOT NULL AND id<>?""",
                (row["market"], row["universe"], row["candidate_hash"], validation_id),
            ).fetchone()
            if previous is not None:
                raise ValueError(f"Candidate already promoted in this universe: {previous['id']}")
            db.execute(
                "UPDATE candidate_validations SET promoted_at=? WHERE id=? AND promoted_at IS NULL AND verdict='passed'",
                (utc_now(), validation_id),
            )
        return self.show(validation_id)

    def candidate_bundle(self, validation_id):
        validation = self.show(validation_id)
        if validation["status"] != "promoted":
            raise ValueError("Candidate export requires a recorded promotion")
        manifest = validation["protocol"]
        variant = manifest["pair"]["variant"]
        return {
            "research_promotion": {
                "validation_id": validation_id, "evidence_sha256": validation["report_sha256"],
                "available_as_of": manifest["policy"]["validation_end"],
                "experiment_id": manifest["experiment_id"], "revision": manifest["revision"],
                "dataset_fingerprint": manifest["dataset_fingerprint"],
            },
            "candidates": [{
                "candidate_id": CANDIDATE_PREFIX + validation_id,
                "expression": variant, "hypothesis": manifest["hypothesis"],
            }],
        }


def verify_candidate_import(payload, store, initial_cutoff):
    metadata = payload.get("research_promotion") if isinstance(payload, dict) else None
    candidates = payload.get("candidates", []) if isinstance(payload, dict) else payload
    has_managed_id = isinstance(candidates, list) and any(
        isinstance(candidate, dict) and str(candidate.get("candidate_id", candidate.get("id", ""))).startswith(CANDIDATE_PREFIX)
        for candidate in candidates
    )
    if not (isinstance(payload, dict) and "research_promotion" in payload) and not has_managed_id:
        return
    validation_id = metadata.get("validation_id") if isinstance(metadata, dict) else None
    if not isinstance(validation_id, str) or not validation_id or store is None or not (store / "sessions.sqlite3").is_file():
        raise ValueError("Promoted candidates require their original --research-store and validation metadata")
    if encode(payload) != encode(ResearchProtocol(ResearchSessions(store)).candidate_bundle(validation_id)):
        raise ValueError("Candidate bundle differs from the recorded promotion")
    if session_date(initial_cutoff) < session_date(metadata["available_as_of"]):
        raise ValueError("Initial factor cutoff precedes the candidate's independent validation")
    return metadata
