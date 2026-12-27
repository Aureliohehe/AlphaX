"""Freeze, execute and publish independent factor validations from the research CLI."""

from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
import math
from pathlib import Path

from alphax.checkpoint import lock_run, publish_json
from alphax.holdout_firewall import assert_development_window, check_shared_window, require_authoritative_store
from alphax.statistical_validation import holm, paired_hac
from alphax.miner_memory import digest, encode, utc_now
from alphax.research_experiments import verify_scope_snapshot
from alphax.research_session import ResearchSessions, code_version_snapshot
from research_pair import evaluate_validation_pairs
from temporal import read_calendar, session_date
from trader_lite import file_fingerprint


CANDIDATE_PREFIX = "promoted-"
_VERSION = 2


def _validation_policy(config, plan):
    fields = {
        "validation_start", "validation_end", "seen_through", "horizon",
        "min_delta_rank_ic", "min_paired_sessions", "min_coverage",
    }
    if not isinstance(config, dict) or not fields <= set(config) or set(config) - fields - {"hac_lags"}:
        raise ValueError(f"Validation config needs these fields: {', '.join(sorted(fields))}. hac_lags is optional")
    start, end, seen = (date.fromisoformat(config[key]).isoformat() if isinstance(config[key], str) else ""
                        for key in ("validation_start", "validation_end", "seen_through"))
    scope = plan["scope_snapshot"]
    if not seen or not end or not max(seen, scope["as_of"]) < start <= end:
        raise ValueError("Validation must start after both the source as_of and seen_through")
    if config["horizon"] not in plan["protocol"]["prediction_horizons"]:
        raise ValueError("Validation horizon must be registered in the approved research plan")
    minimum_lags = max(1, int(config["horizon"][:-1]) - 1)
    lags = config.get("hac_lags", minimum_lags)
    if type(lags) is not int or not minimum_lags <= lags <= 60:
        raise ValueError(f"hac_lags must be an integer from {minimum_lags} to 60 for this label horizon")
    if type(config["min_paired_sessions"]) is not int or config["min_paired_sessions"] < 2:
        raise ValueError("min_paired_sessions must be an integer of at least 2")
    for key, high in (("min_delta_rank_ic", 2), ("min_coverage", 1)):
        value = config[key]
        if type(value) not in (int, float) or not 0 < value <= high or not math.isfinite(value):
            raise ValueError(f"{key} must be finite and in (0, {high}]")
    calendar = read_calendar(Path(scope["inputs"]["calendar"]["path"]))
    if session_date(start) not in calendar or session_date(end) not in calendar:
        raise ValueError("Validation endpoints must be reference trading sessions")
    return config | {"validation_start": start, "validation_end": end, "seen_through": seen, "hac_lags": lags}


def _attempt_ledger(attempts):
    outcomes = {"advanced", "rejected", "duplicate", "failed", "interrupted", "unfilled"}
    if not isinstance(attempts, list) or any(
        not isinstance(item, dict) or set(item) != {"id", "outcome"}
        or not isinstance(item["id"], str) or not item["id"].strip()
        or not isinstance(item["outcome"], str) or item["outcome"] not in outcomes for item in attempts
    ):
        raise ValueError(f"Development attempts require id and outcome from {', '.join(sorted(outcomes))}")
    if len({item["id"] for item in attempts}) != len(attempts):
        raise ValueError("Development attempt IDs must be unique")
    return attempts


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
        if row["report_sha256"] is None:
            raise ValueError("Validation family is missing a completed member report")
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

    def _prepare_member(self, experiment_id, revision, config):
        detail = self.sessions.get_experiment(experiment_id)
        plan = detail["active_plan"]
        if type(revision) is not int or plan is None or plan["revision"] != revision:
            raise ValueError("Freeze requires the active plan revision")
        policy = _validation_policy(config, plan)
        if not plan["code_version"]:
            raise ValueError("Freeze requires a pinned repository code version")
        pair = {role: plan["protocol"][role] for role in ("control", "variant")}
        manifest = {
            "schema_version": _VERSION,
            "experiment_id": experiment_id, "revision": revision,
            "hypothesis": plan["hypothesis"], "pair": pair,
            "scope": plan["scope_snapshot"], "policy": policy,
            **{field: plan[field] for field in (
                "plan_fingerprint", "config_fingerprint", "dataset_fingerprint", "code_version",
            )},
        }
        return manifest, detail["source_session_id"]

    def freeze(self, experiment_id, revision, config):
        family = self.freeze_family([{"experiment_id": experiment_id, "revision": revision}], config)
        return family["validations"][0]

    def freeze_family(self, members, config, *, development_attempts=None):
        require_authoritative_store(self.sessions.root)
        if not isinstance(members, list) or not members or any(
            not isinstance(member, dict) or set(member) != {"experiment_id", "revision"} for member in members
        ):
            raise ValueError("Provide all confirmation tests as experiment_id and revision pairs")
        prepared = [self._prepare_member(member["experiment_id"], member["revision"], config) for member in members]
        prepared.sort(key=lambda member: (member[0]["experiment_id"], member[0]["revision"]))
        first = prepared[0][0]
        scope, policy = first["scope"], first["policy"]
        start, end = policy["validation_start"], policy["validation_end"]
        scope_key = (scope["market"], scope["universe"], first["dataset_fingerprint"])
        if any((manifest["scope"]["market"], manifest["scope"]["universe"], manifest["dataset_fingerprint"]) != scope_key
               or manifest["scope"]["inputs"] != scope["inputs"]
               for manifest, _ in prepared):
            raise ValueError("A validation family must share the market, universe and pinned dataset")
        member_ids = [digest(manifest) for manifest, _ in prepared]
        if len(set(member_ids)) != len(member_ids):
            raise ValueError("A test can appear only once in a validation family")
        family = {"schema_version": _VERSION, "members": member_ids, "alpha": 0.05,
                  "hac_lags": policy["hac_lags"], "correction": "holm",
                  "development_attempts": _attempt_ledger([] if development_attempts is None else development_attempts)}
        family_id = digest(family)
        window_scope = {"market": scope["market"], "universe": scope["universe"],
                        "panel_sha256": scope["inputs"]["panel"]["sha256"]}
        check_shared_window(start, end, **window_scope)
        with self.sessions._db() as db:
            db.execute("BEGIN IMMEDIATE")
            assert_development_window(db, start, end, **window_scope)
            for manifest, _ in prepared:
                self._assert_current(db, manifest)
            existing = db.execute("SELECT id FROM validation_families WHERE id=?", (family_id,)).fetchone()
            if existing is None:
                self._register_family(db, family_id, family, prepared, start, end, window_scope)
        return self.show_family(family_id)

    def _register_family(self, db, family_id, family, prepared, start, end, scope):
        verify_scope_snapshot(prepared[0][0]["scope"])
        for manifest, session_id in prepared:
            if db.execute(
                "SELECT 1 FROM candidate_validations WHERE experiment_id=? AND revision=?",
                (manifest["experiment_id"], manifest["revision"]),
            ).fetchone():
                raise ValueError("Validation is already frozen for this revision")
            session = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if session is None:
                raise ValueError("Originating research session is missing")
            self.sessions._validated_plan_submission(db, session, manifest["experiment_id"],
                                                     manifest["revision"], manifest["pair"], verify_inputs=False)
        overlap = db.execute(
            """SELECT id FROM candidate_validations
               WHERE ((market=? AND universe=?)
                  OR json_extract(protocol_json, '$.scope.inputs.panel.sha256')=?)
                  AND window_start <= ? AND window_end >= ? LIMIT 1""",
            (scope["market"], scope["universe"], scope["panel_sha256"], end, start),
        ).fetchone()
        if overlap is not None:
            raise ValueError(f"Validation window overlaps a reserved window. Freeze all tests together: {overlap['id']}")
        for manifest, _ in prepared:
            self._assert_unexposed(db, manifest)
        now = utc_now()
        db.execute("INSERT INTO validation_families VALUES(?,?)", (family_id, encode(family)))
        for validation_id, (manifest, _) in zip(family["members"], prepared):
            experiment_id = manifest["experiment_id"]
            # Existing stores keep the lineage column for historical validations.
            db.execute(
                """INSERT INTO candidate_validations(
                       id,experiment_id,revision,lineage_id,candidate_hash,market,universe,
                       window_start,window_end,protocol_json,frozen_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (validation_id, experiment_id, manifest["revision"], experiment_id,
                 digest(manifest["pair"]["variant"]), scope["market"], scope["universe"],
                 start, end, encode(manifest), now),
            )
            db.execute("INSERT INTO validation_family_members VALUES(?,?)", (validation_id, family_id))

    @staticmethod
    def _family(db, validation_id):
        row = db.execute(
            """SELECT f.* FROM validation_families f JOIN validation_family_members m ON m.family_id=f.id
               WHERE m.validation_id=?""", (validation_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Promotion and execution require a preregistered validation family")
        family = json.loads(row["protocol_json"])
        members = {item["validation_id"] for item in db.execute(
            "SELECT validation_id FROM validation_family_members WHERE family_id=?", (row["id"],),
        )}
        if digest(family) != row["id"] or members != set(family["members"]):
            raise ValueError("Preregistered validation family is incomplete or has changed")
        return row["id"], family

    @staticmethod
    def _assert_development(db, manifest):
        policy, scope = manifest["policy"], manifest["scope"]
        window = (policy["validation_start"], policy["validation_end"])
        identity = {"market": scope["market"], "universe": scope["universe"],
                    "panel_sha256": scope["inputs"]["panel"]["sha256"]}
        assert_development_window(db, *window, **identity)
        check_shared_window(*window, **identity)

    @staticmethod
    def _assert_unexposed(db, manifest):
        policy, scope = manifest["policy"], manifest["scope"]
        exposure = db.execute(
            """SELECT e.id FROM evaluations e JOIN sessions s ON s.id=e.session_id
               WHERE e.attempts > 0 AND json_extract(s.scope,'$.windows.train[1]') >= ?
                 AND json_extract(s.scope,'$.windows.train[0]') <= ?
                 AND ((json_extract(s.scope,'$.market')=? AND json_extract(s.scope,'$.universe')=?)
                      OR json_extract(s.scope,'$.inputs.panel.sha256')=?) LIMIT 1""",
            (policy["validation_start"], policy["validation_end"], scope["market"], scope["universe"],
             scope["inputs"]["panel"]["sha256"]),
        ).fetchone()
        if exposure is not None:
            raise ValueError("Confirmation window overlaps an executed development diagnostic")

    def show(self, validation_id):
        with self.sessions._db() as db:
            row = self._row(db, validation_id)
            family = db.execute("SELECT family_id FROM validation_family_members WHERE validation_id=?",
                                (validation_id,)).fetchone()
            return {
                "id": row["id"], "family_id": family["family_id"] if family is not None else None,
                "protocol": self._manifest(row), "frozen_at": row["frozen_at"],
                "status": "promoted" if row["promoted_at"] else row["verdict"] or "frozen",
                "promoted_at": row["promoted_at"], "report_sha256": row["report_sha256"],
                "report": self._read_report(row) if row["report_sha256"] else None,
            }

    def show_family(self, family_id):
        with self.sessions._db() as db:
            member = db.execute("SELECT validation_id FROM validation_family_members WHERE family_id=? LIMIT 1",
                                (family_id,)).fetchone()
            if member is None:
                raise ValueError("Unknown or incomplete validation family")
            _, family = self._family(db, member["validation_id"])
        return {"id": family_id, "family": family,
                "validations": [self.show(validation_id) for validation_id in family["members"]]}

    def validate(self, validation_id):
        require_authoritative_store(self.sessions.root)
        with self.sessions._db() as db:
            row = self._row(db, validation_id)
            if row["report_sha256"]:
                return self.show(validation_id)
            family_id, family = self._family(db, validation_id)
        directory = self.sessions.root / "validation-families" / family_id
        directory.mkdir(parents=True, exist_ok=True)
        with lock_run(directory):
            with self.sessions._db() as db:
                if self._row(db, validation_id)["report_sha256"]:
                    return self.show(validation_id)
                manifests = [self._manifest(self._row(db, member)) for member in family["members"]]
                for manifest in manifests:
                    self._assert_current(db, manifest)
                    self._assert_development(db, manifest)
                    self._assert_unexposed(db, manifest)
            self._assert_code(manifests[0])
            reports = self._evaluate_family(family_id, family, manifests)
            self._assert_code(manifests[0])
            with self.sessions._db() as db:
                db.execute("BEGIN IMMEDIATE")
                for manifest in manifests:
                    self._assert_current(db, manifest)
                    self._assert_development(db, manifest)
                    self._assert_unexposed(db, manifest)
                for report in reports:
                    member = report["validation_id"]
                    path = self._report_path(member)
                    if path.exists():
                        if json.loads(path.read_bytes()) != report:
                            raise ValueError("Existing uncommitted report differs from re-executed family")
                    else:
                        publish_json(path, report)
                    db.execute(
                        "UPDATE candidate_validations SET verdict=?, report_sha256=? WHERE id=?",
                        (report["verdict"], file_fingerprint(path)["sha256"], member),
                    )
        return self.show(validation_id)

    @staticmethod
    def _evaluate_family(family_id, family, manifests):
        reports = []
        policy = manifests[0]["policy"]
        pairs = [manifest["pair"] for manifest in manifests]
        results = evaluate_validation_pairs(
            manifests[0]["scope"], pairs, policy["validation_start"], policy["validation_end"], policy["horizon"],
        )
        for member, metrics in zip(family["members"], results, strict=True):
            verdict, reasons = _decision(policy, metrics)
            inference = paired_hac(metrics.pop("daily_rank_ic_delta"), family["hac_lags"], policy["min_delta_rank_ic"])
            reports.append({"validation_id": member, "verdict": verdict, "reasons": reasons, "metrics": metrics,
                            "statistical_validation": inference})
        adjusted = holm([report["statistical_validation"]["p_value"] for report in reports])
        for report, p_value in zip(reports, adjusted):
            inference = report["statistical_validation"]
            inference.update({"family_id": family_id, "family_size": len(reports), "alpha": family["alpha"],
                              "development_attempt_count": len(family["development_attempts"]),
                              "correction": family["correction"], "adjusted_p_value": p_value})
            if report["verdict"] == "passed":
                if inference["p_value"] is None:
                    report["verdict"] = "insufficient_evidence"
                    report["reasons"].append("Paired HAC uncertainty could not be estimated")
                elif p_value > family["alpha"]:
                    report["verdict"] = "rejected"
                    report["reasons"].append("Paired Rank IC improvement did not pass the family correction")
        return reports

    def promote(self, validation_id):
        require_authoritative_store(self.sessions.root)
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
            self._assert_development(db, manifest)
            self._assert_family_evidence(db, validation_id)
            row = self._row(db, validation_id)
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

    def _assert_family_evidence(self, db, validation_id):
        family_id, family = self._family(db, validation_id)
        for member in family["members"]:
            evidence = self._read_report(self._row(db, member))
            statistics = evidence.get("statistical_validation", {})
            if (statistics.get("family_id") != family_id
                    or statistics.get("family_size") != len(family["members"])):
                raise ValueError("Incomplete statistical evidence for the registered validation family")

    def candidate_bundle(self, validation_id):
        validation = self.show(validation_id)
        if validation["status"] != "promoted":
            raise ValueError("Candidate export requires a recorded promotion")
        manifest = validation["protocol"]
        variant = manifest["pair"]["variant"]
        family_metadata = {}
        if manifest["schema_version"] >= 2:
            with self.sessions._db() as db:
                self._assert_family_evidence(db, validation_id)
            family_metadata["validation_family_id"] = validation["family_id"]
        return {
            "research_promotion": {
                "validation_id": validation_id, "evidence_sha256": validation["report_sha256"],
                "available_as_of": manifest["policy"]["validation_end"],
                "experiment_id": manifest["experiment_id"], "revision": manifest["revision"],
                "dataset_fingerprint": manifest["dataset_fingerprint"],
                **family_metadata,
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
