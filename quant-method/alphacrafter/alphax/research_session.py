"""Local persistent research sessions and queued pair evaluations."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from datetime import date
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from . import research_experiments, research_knowledge
from .agent_model import ChatCompletionsModel
from .checkpoint import RunLockBusy, lock_run, publish_json
from .factor_dsl import canonical_expression
from .factor_search import register_search, show_search
from .holdout_firewall import assert_development_window, check_scope_window
from .miner_memory import MinerMemory, digest, encode, utc_now
from .research_agent import (
    AgentEvent, Message, ResearchContext, RunLimits, Tool, ToolCall, TurnResources,
    research_tools, run_agent,
)
from .research_branches import MAIN_BRANCH, branch, branches, checkpoint, lineage, migrate
from .research_context import HISTORY_BYTES, compact_history, research_prompt, split_history, summary_message
from .research_experiments import (
    PLAN_STATUSES,
    PRIMARY_METRIC_ROLES,
    SUPPORTED_HORIZONS,
    SUPPORTED_METRICS,
    build_experiment_checks,
    build_scope_snapshot,
    dataset_fingerprint,
    migrate_experiments,
    primary_metric_projection,
    research_config_fingerprint,
    research_plan_fingerprint,
    validate_research_plan,
)


_SESSION_RUN_LIMITS = RunLimits(model_calls=8, tool_calls=12)


def code_version_snapshot(repo_root=None, *, exclude_paths=()):
    return research_experiments.code_version_snapshot(
        repo_root, exclude_paths=exclude_paths,
    )


def verify_scope_snapshot(snapshot):
    return research_experiments.verify_scope_snapshot(snapshot)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns(
    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
    request_id TEXT NOT NULL, prompt TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
    messages TEXT, started_at TEXT NOT NULL, finished_at TEXT, UNIQUE(session_id, request_id)
);
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY, turn_id INTEGER NOT NULL REFERENCES turns(id),
    kind TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_turn ON events(turn_id, id);
CREATE TABLE IF NOT EXISTS evaluations(
    session_id TEXT NOT NULL REFERENCES sessions(id), id TEXT NOT NULL, pair TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, reason TEXT, PRIMARY KEY(session_id, id)
);
"""

_PAIR_VERSION = 1
_TITLE_LIMIT = 80


class _MissingArtifact(ValueError):
    pass


def _truncate_title(text: str, limit: int = _TITLE_LIMIT) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 3].rstrip() + "..."


def _explicit_title(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Research plan title must be non-empty text")
    return " ".join(value.split())


def _plan_title(plan: dict, hypothesis: str) -> str:
    if "title" in plan:
        return _explicit_title(plan["title"])
    return _truncate_title(hypothesis)


def _merge_plan_patch(protocol: dict, hypothesis: str, patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise ValueError("Research plan patch must be a JSON object")
    merged = deepcopy(protocol)
    merged["hypothesis"] = hypothesis
    nested = patch.get("protocol")
    for key, value in patch.items():
        if key in ("protocol", "title"):
            continue
        merged[key] = deepcopy(value)
    if "protocol" in patch:
        if not isinstance(nested, dict):
            raise ValueError("Research plan patch protocol must be a JSON object")
        for key, value in nested.items():
            merged[key] = deepcopy(value)
    return merged


def _experiment_stage(plan_status: str, run_status: str) -> str:
    if plan_status == "awaiting_confirmation":
        return "Awaiting confirmation"
    if plan_status == "rejected":
        return "Rejected"
    if plan_status == "stale":
        return "Plan stale"
    if run_status == "running":
        return "Running"
    if run_status == "queued":
        return "Queued"
    if run_status == "failed":
        return "Failed"
    if run_status == "cancelled":
        return "Cancelled"
    if run_status == "completed":
        return "Training diagnostic"
    return "Approved"


def _message(data):
    return Message(data["role"], data["content"], tuple(ToolCall(**call) for call in data["tool_calls"]),
                   data["tool_call_id"])


def _configured_model(config):
    if config["base_url"]:
        return ChatCompletionsModel(config["name"], config["base_url"], os.getenv("ALPHAX_LLM_API_KEY", ""))
    return ChatCompletionsModel.deepseek(config["name"], os.getenv("DEEPSEEK_API_KEY", ""))


class ResearchSessions:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] > research_experiments.EXPERIMENT_SCHEMA_VERSION:
                raise ValueError("Research session database was created by a newer version")
            db.executescript(_SCHEMA)
            migrate(db)
            migrate_experiments(db)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.root / "sessions.sqlite3", timeout=15)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _experiment_row(db, experiment_id):
        if not isinstance(experiment_id, str) or not experiment_id.strip():
            raise ValueError("Experiment ID must be non-empty text")
        row = db.execute("SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown experiment: {experiment_id}")
        return row

    @staticmethod
    def _revision_record(row):
        return {
            "experiment_id": row["experiment_id"],
            "revision": row["revision"],
            "plan_id": row["plan_id"],
            "created_at": row["created_at"],
            "state": row["state"],
            "plan_fingerprint": row["plan_fingerprint"],
            "hypothesis": row["hypothesis"],
            "protocol": json.loads(row["protocol_json"]),
            "scope_snapshot": json.loads(row["scope_snapshot_json"]),
            "dataset_fingerprint": row["dataset_fingerprint"],
            "code_version": row["code_version"],
            "config_fingerprint": row["config_fingerprint"],
            "created_from": row["created_from"],
            "approved_at": row["approved_at"],
            "notes": row["notes"],
        }

    @staticmethod
    def _revision_summary(record):
        return {
            key: record[key]
            for key in (
                "revision", "plan_id", "state", "plan_fingerprint", "config_fingerprint",
                "dataset_fingerprint", "code_version", "hypothesis", "created_from",
                "created_at", "approved_at", "notes",
            )
        }

    def _evidence_status_and_result(self, row):
        evaluation_id = row["evaluation_id"]
        evaluation_status = row["evaluation_status"]
        if evaluation_status is None:
            return "unavailable", None, "Registered evaluation is missing"
        path = self._evaluation_directory(row["session_id"], evaluation_id) / "result.json"
        if not path.exists():
            if evaluation_status == "completed":
                return "unavailable", None, "Published evaluation artifact is missing"
            return evaluation_status, None, row["evaluation_reason"]
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "unavailable", None, "Published evaluation artifact could not be read"
        try:
            expected_pair = json.loads(row["evaluation_pair"])
        except (TypeError, ValueError):
            return "unavailable", None, "Registered evaluation pair is invalid"
        if (not isinstance(payload, dict)
                or payload.get("evaluation_id") != evaluation_id
                or payload.get("schema_version") != _PAIR_VERSION
                or payload.get("pair") != expected_pair):
            return "unavailable", None, "Published evaluation does not match its registered pair"
        return "completed", payload, None

    def _experiment_evidence(self, db, experiment_id):
        rows = db.execute(
            """SELECT e.*,v.status AS evaluation_status,v.reason AS evaluation_reason,
                      v.attempts AS evaluation_attempts,v.pair AS evaluation_pair
               FROM experiment_evidence e
               LEFT JOIN evaluations v ON v.session_id=e.session_id AND v.id=e.evaluation_id
               WHERE e.experiment_id=?
               ORDER BY e.created_at DESC, e.rowid DESC""",
            (experiment_id,),
        ).fetchall()
        evidence = []
        for row in rows:
            status, result, reason = self._evidence_status_and_result(row)
            evidence.append({
                "experiment_id": row["experiment_id"],
                "plan_revision": row["plan_revision"],
                "plan_fingerprint": row["plan_fingerprint"],
                "config_fingerprint": row["config_fingerprint"],
                "session_id": row["session_id"],
                "evaluation_id": row["evaluation_id"],
                "evidence_kind": row["evidence_kind"],
                "created_at": row["created_at"],
                "status": status,
                "reason": reason,
                "attempts": row["evaluation_attempts"],
                "result": result,
            })
        return evidence

    @staticmethod
    def _experiment_artifacts(db, experiment_id):
        rows = db.execute(
            """SELECT * FROM experiment_artifacts WHERE experiment_id=?
               ORDER BY created_at ASC, artifact_id ASC""",
            (experiment_id,),
        ).fetchall()
        return [
            {
                "artifact_id": row["artifact_id"],
                "kind": row["kind"],
                "path": row["path"],
                "sha256": row["sha256"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    @staticmethod
    def _duplicate_of(db, experiment_id, config_fingerprint):
        if not isinstance(config_fingerprint, str) or not config_fingerprint:
            return None
        canonical = db.execute(
            """SELECT id FROM experiments WHERE config_fingerprint=?
               ORDER BY created_at ASC, rowid ASC LIMIT 1""",
            (config_fingerprint,),
        ).fetchone()
        if canonical is None or canonical["id"] == experiment_id:
            return None
        return canonical["id"]

    def _active_revision(self, db, experiment_row):
        row = db.execute(
            "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
            (experiment_row["id"], experiment_row["active_revision"]),
        ).fetchone()
        return self._revision_record(row) if row is not None else None

    @staticmethod
    def _current_evidence(active_revision, evidence):
        if active_revision is None:
            return []
        return [
            item for item in evidence
            if item.get("plan_revision") == active_revision["revision"]
            and item.get("plan_fingerprint") == active_revision["plan_fingerprint"]
            and item.get("config_fingerprint") == active_revision["config_fingerprint"]
        ]

    def _plan_revision_issues(self, session_row, experiment_row, revision_row, pair=None, *, verify_inputs=True):
        issues = []
        experiment_id = experiment_row["id"]
        revision = revision_row["revision"]
        try:
            raw_scope = session_row["scope"]
            scope = raw_scope if isinstance(raw_scope, dict) else json.loads(raw_scope)
        except (TypeError, ValueError):
            scope = None
            issues.append("Session scope is unreadable")
        snapshot = None
        try:
            snapshot = json.loads(revision_row["scope_snapshot_json"])
            if not isinstance(snapshot, dict):
                raise ValueError("not an object")
        except (TypeError, ValueError):
            snapshot = None
            issues.append(f"Plan revision {revision} scope snapshot is unreadable")
        protocol = None
        try:
            protocol = json.loads(revision_row["protocol_json"])
            if not isinstance(protocol, dict):
                raise ValueError("not an object")
        except (TypeError, ValueError):
            protocol = None
            issues.append(f"Plan revision {revision} protocol is unreadable")
        if isinstance(scope, dict):
            try:
                current_snapshot = build_scope_snapshot(scope)
            except ValueError as error:
                issues.append(f"Session scope is invalid: {error}")
            else:
                if snapshot is not None and current_snapshot != snapshot:
                    issues.append(
                        f"Session scope snapshot changed since plan revision {revision} was created"
                    )
        if snapshot is not None and verify_inputs:
            try:
                verify_scope_snapshot(snapshot)
            except ValueError as error:
                issues.append(str(error))
        if isinstance(scope, dict):
            try:
                current_dataset = dataset_fingerprint(scope)
            except ValueError as error:
                issues.append(f"Dataset fingerprint is invalid: {error}")
            else:
                if current_dataset != revision_row["dataset_fingerprint"]:
                    issues.append("Dataset fingerprint changed since the plan revision was created")
        if experiment_row["dataset_fingerprint"] != revision_row["dataset_fingerprint"]:
            issues.append("Experiment dataset fingerprint does not match the plan revision")
        code_version = code_version_snapshot(exclude_paths=(self.root,))
        if code_version != revision_row["code_version"]:
            issues.append(
                "Code version changed since the plan revision was created "
                f"({revision_row['code_version']!r} -> {code_version!r})"
            )
        if experiment_row["code_version"] != revision_row["code_version"]:
            issues.append("Experiment code version does not match the plan revision")
        if isinstance(protocol, dict):
            hypothesis = revision_row["hypothesis"]
            try:
                expected_plan = research_plan_fingerprint(hypothesis, protocol)
            except ValueError as error:
                issues.append(f"Plan fingerprint cannot be verified: {error}")
            else:
                if expected_plan != revision_row["plan_fingerprint"]:
                    issues.append("Plan fingerprint does not match the stored hypothesis and protocol")
            try:
                expected_config = research_config_fingerprint(
                    protocol, snapshot if isinstance(snapshot, dict) else {},
                    revision_row["dataset_fingerprint"], revision_row["code_version"],
                )
            except ValueError as error:
                issues.append(f"Config fingerprint cannot be verified: {error}")
            else:
                if expected_config != revision_row["config_fingerprint"]:
                    issues.append("Config fingerprint does not match the stored plan conditions")
            if experiment_row["config_fingerprint"] != revision_row["config_fingerprint"]:
                issues.append("Experiment config fingerprint does not match the plan revision")
            if pair is not None:
                expected_pair = {
                    "control": protocol.get("control"),
                    "variant": protocol.get("variant"),
                }
                if pair != expected_pair:
                    issues.append(
                        "Submitted pair does not match the approved research plan "
                        "control/variant expressions"
                    )
        elif pair is not None:
            issues.append("Approved research plan protocol is missing")
        return issues

    def _validated_plan_submission(self, db, session_row, experiment_id, revision, pair, *, verify_inputs=True):
        experiment = self._experiment_row(db, experiment_id)
        if type(revision) is not int or revision <= 0:
            raise ValueError("Revision must be a positive integer")
        if experiment["source_session_id"] != session_row["id"]:
            raise ValueError(f"Experiment {experiment_id} does not belong to this research session")
        if revision != experiment["active_revision"]:
            raise ValueError(
                f"Revision {revision} is not the active revision "
                f"{experiment['active_revision']} for {experiment_id}"
            )
        if experiment["plan_status"] != "approved":
            raise ValueError(
                f"Research plan for {experiment_id} is not approved "
                f"(status: {experiment['plan_status']})"
            )
        revision_row = db.execute(
            "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
            (experiment_id, revision),
        ).fetchone()
        if revision_row is None:
            raise ValueError(f"Unknown plan revision {revision} for {experiment_id}")
        if revision_row["state"] != "approved" or not revision_row["approved_at"]:
            raise ValueError(
                f"Research plan revision {revision} for {experiment_id} is not approved "
                f"(state: {revision_row['state']})"
            )
        issues = self._plan_revision_issues(session_row, experiment, revision_row, pair, verify_inputs=verify_inputs)
        if issues:
            raise ValueError(
                f"Research plan revision {revision} for {experiment_id} cannot queue an "
                f"evaluation: {'; '.join(dict.fromkeys(issues))}. "
                "Edit the plan and approve the new revision."
            )
        return experiment, revision_row

    def _submit_pair_for_experiment(self, session_id, experiment_id, revision, control, variant):
        with self._db() as db:
            session_row = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            if session_row is None:
                raise ValueError("Unknown research session")
            try:
                scope = json.loads(session_row["scope"])
            except (TypeError, ValueError) as error:
                raise ValueError("Session scope is unreadable") from error
            features = scope.get("features") if isinstance(scope, dict) else None
            if features is not None and not isinstance(features, list):
                features = None
            pair = {}
            for role, value in (("control", control), ("variant", variant)):
                try:
                    pair[role] = canonical_expression(value, features)
                except (TypeError, ValueError) as error:
                    raise ValueError(f"Invalid {role} expression: {error}") from error
            if pair["control"] == pair["variant"]:
                raise ValueError("Control and variant must be different expressions")
            self._validated_plan_submission(db, session_row, experiment_id, revision, pair)
            evaluation_id = digest([_PAIR_VERSION, session_id, pair])
            db.execute(
                """INSERT INTO evaluations(session_id,id,pair,status) VALUES(?,?,?,'queued')
                   ON CONFLICT(session_id,id) DO NOTHING""",
                (session_id, evaluation_id, encode(pair)),
            )
        self.record_experiment_evidence(experiment_id, revision, session_id, evaluation_id)
        return self.get_evaluation(session_id, evaluation_id) | {
            "experiment_id": experiment_id,
            "revision": revision,
        }

    def _evaluation_gate_issues(self, db, session, evaluation_row):
        rows = db.execute(
            """SELECT * FROM experiment_evidence
               WHERE session_id=? AND evaluation_id=?
               ORDER BY created_at ASC, rowid ASC""",
            (evaluation_row["session_id"], evaluation_row["id"]),
        ).fetchall()
        if not rows:
            return []
        try:
            pair = json.loads(evaluation_row["pair"])
        except (TypeError, ValueError):
            pair = None
        pair_invalid = not isinstance(pair, dict) or set(pair) != {"control", "variant"}
        if pair_invalid:
            pair = None
        evidence_by_experiment = {}
        for evidence in rows:
            evidence_by_experiment.setdefault(evidence["experiment_id"], []).append(evidence)
        # Any-valid semantics: the gate passes when at least one linked experiment is
        # fully current/approved/pair-matching. Old, superseded or rejected sibling
        # evidence must not poison a shared evaluation that a valid experiment backs.
        issues = []
        if pair_invalid:
            issues.append("Registered evaluation pair is invalid")
        any_valid = False
        for experiment_id, experiment_evidence in evidence_by_experiment.items():
            prefix = f"Experiment {experiment_id}"
            experiment_issues = []
            experiment = db.execute(
                "SELECT * FROM experiments WHERE id=?", (experiment_id,),
            ).fetchone()
            if experiment is None:
                issues.append(f"{prefix} is missing")
                continue
            if (experiment["source_session_id"] is not None
                    and experiment["source_session_id"] != session["id"]):
                experiment_issues.append(f"{prefix} does not belong to this research session")
            if experiment["plan_status"] != "approved":
                experiment_issues.append(
                    f"{prefix} plan status is {experiment['plan_status']}, not approved"
                )
            active = experiment["active_revision"]
            current_rows = [
                item for item in experiment_evidence
                if item["plan_revision"] == active
            ]
            if not current_rows:
                revisions = ", ".join(
                    str(item["plan_revision"]) for item in experiment_evidence
                )
                label = "revision" if len(experiment_evidence) == 1 else "revisions"
                experiment_issues.append(
                    f"{prefix} evidence {label} {revisions} is not the active revision {active}"
                )
                issues.extend(experiment_issues)
                continue
            revision_row = db.execute(
                "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
                (experiment_id, active),
            ).fetchone()
            if revision_row is None:
                experiment_issues.append(f"{prefix} active revision {active} is missing")
                issues.extend(experiment_issues)
                continue
            if revision_row["state"] != "approved" or not revision_row["approved_at"]:
                experiment_issues.append(
                    f"{prefix} plan revision {revision_row['revision']} state is "
                    f"{revision_row['state']}, not approved"
                )
            for evidence in current_rows:
                if (evidence["plan_fingerprint"] != revision_row["plan_fingerprint"]
                        or evidence["config_fingerprint"] != revision_row["config_fingerprint"]):
                    experiment_issues.append(
                        f"{prefix} evidence fingerprints do not match plan revision "
                        f"{revision_row['revision']}"
                    )
            experiment_issues.extend(
                f"{prefix}: {issue}"
                for issue in self._plan_revision_issues(
                    session, experiment, revision_row, pair,
                )
            )
            if not experiment_issues and not pair_invalid:
                any_valid = True
            issues.extend(experiment_issues)
        if any_valid:
            return []
        return issues

    @staticmethod
    def _primary_metric(protocol, active_revision, evidence):
        if not isinstance(protocol, dict) or active_revision is None:
            return None
        completed = [
            item for item in ResearchSessions._current_evidence(active_revision, evidence)
            if item.get("status") == "completed"
            and isinstance(item.get("result"), dict)
        ]
        completed.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return primary_metric_projection(protocol, completed)

    @classmethod
    def _derive_run_status(cls, active_revision, evidence):
        current = cls._current_evidence(active_revision, evidence)
        statuses = [item.get("status") for item in current]
        if "running" in statuses:
            return "running"
        if "queued" in statuses:
            return "queued"
        if not current:
            return "idle"
        latest = current[0].get("status")
        return {
            "completed": "completed",
            "failed": "failed",
            "cancelled": "cancelled",
            "interrupted": "cancelled",
            "unavailable": "completed",
        }.get(latest, "idle")

    @staticmethod
    def _file_sha256(path):
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _experiment_summary(self, db, row):
        active = self._active_revision(db, row)
        evidence = self._experiment_evidence(db, row["id"])
        duplicate_of = self._duplicate_of(db, row["id"], row["config_fingerprint"])
        primary_metric = (
            self._primary_metric(active["protocol"], active, evidence)
            if active is not None else None
        )
        run_status = self._derive_run_status(active, evidence)
        return {
            "id": row["id"],
            "title": row["title"],
            "parent_experiment_id": row["parent_experiment_id"],
            "plan_status": row["plan_status"],
            "run_status": run_status,
            "stage": _experiment_stage(row["plan_status"], run_status),
            "primary_metric": primary_metric,
            "active_revision": row["active_revision"],
            "config_fingerprint": row["config_fingerprint"],
            "dataset_fingerprint": row["dataset_fingerprint"],
            "code_version": row["code_version"],
            "source_session_id": row["source_session_id"],
            "source_branch_id": row["source_branch_id"],
            "source_turn_id": row["source_turn_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "duplicate_of": duplicate_of,
        }

    def _experiment_detail(self, db, row):
        active = self._active_revision(db, row)
        evidence = self._experiment_evidence(db, row["id"])
        artifacts = self._experiment_artifacts(db, row["id"])
        duplicate_of = self._duplicate_of(db, row["id"], row["config_fingerprint"])
        primary_metric = (
            self._primary_metric(active["protocol"], active, evidence)
            if active is not None else None
        )
        run_status = self._derive_run_status(active, evidence)
        checks = build_experiment_checks(
            dict(row), active, evidence, duplicate_of=duplicate_of,
        )
        revision_rows = db.execute(
            """SELECT * FROM experiment_plan_revisions WHERE experiment_id=?
               ORDER BY revision ASC""",
            (row["id"],),
        ).fetchall()
        revisions = [
            self._revision_summary(self._revision_record(revision_row))
            for revision_row in revision_rows
        ]
        active_plan = None
        if active is not None:
            active_plan = {
                "revision": active["revision"],
                "plan_id": active["plan_id"],
                "hypothesis": active["hypothesis"],
                "protocol": active["protocol"],
                "scope_snapshot": active["scope_snapshot"],
                "plan_fingerprint": active["plan_fingerprint"],
                "config_fingerprint": active["config_fingerprint"],
                "dataset_fingerprint": active["dataset_fingerprint"],
                "code_version": active["code_version"],
                "state": active["state"],
                "created_at": active["created_at"],
                "approved_at": active["approved_at"],
                "created_from": active["created_from"],
                "notes": active["notes"],
            }
        try:
            evaluation_config = json.loads(row["evaluation_config_json"])
        except (TypeError, ValueError):
            evaluation_config = None
        validations = db.execute(
            """SELECT id,revision,window_start,window_end,frozen_at,report_sha256,verdict,promoted_at
               FROM candidate_validations WHERE experiment_id=? ORDER BY revision""",
            (row["id"],),
        )
        return {
            "id": row["id"],
            "title": row["title"],
            "parent_experiment_id": row["parent_experiment_id"],
            "source_session_id": row["source_session_id"],
            "source_branch_id": row["source_branch_id"],
            "source_turn_id": row["source_turn_id"],
            "plan_status": row["plan_status"],
            "run_status": run_status,
            "stage": _experiment_stage(row["plan_status"], run_status),
            "active_revision": row["active_revision"],
            "active_plan_id": row["active_plan_id"],
            "config_fingerprint": row["config_fingerprint"],
            "dataset_fingerprint": row["dataset_fingerprint"],
            "code_version": row["code_version"],
            "evaluation_config": evaluation_config,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "created_by": row["created_by"],
            "active_plan": active_plan,
            "revisions": revisions,
            "evidence": evidence,
            "candidate_validations": [dict(validation) for validation in validations],
            "artifacts": artifacts,
            "checks": checks,
            "primary_metric": primary_metric,
            "duplicate_of": duplicate_of,
        }

    def create_research_plan(
        self, session_id: str, plan: dict, *, branch_id: str = MAIN_BRANCH,
        source_turn_id: int | None = None, created_from: str = "agent",
    ) -> dict:
        if not isinstance(created_from, str) or not created_from.strip():
            raise ValueError("created_from must be non-empty text")
        now = utc_now()
        with self._db() as db:
            session_row = db.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,),
            ).fetchone()
            if session_row is None:
                raise ValueError("Unknown research session")
            branch(db, session_id, branch_id)
            if source_turn_id is not None:
                if type(source_turn_id) is not int or source_turn_id <= 0:
                    raise ValueError("source_turn_id must be a positive integer")
                turn_row = db.execute(
                    "SELECT 1 FROM turns WHERE id=? AND session_id=?",
                    (source_turn_id, session_id),
                ).fetchone()
                if turn_row is None:
                    raise ValueError("Unknown source turn in this research session")
            scope = json.loads(session_row["scope"])
            validated = validate_research_plan(plan, scope)
            nested = plan.get("protocol") if isinstance(plan, dict) else None
            if isinstance(nested, dict) and "hypothesis" in nested:
                hypothesis = nested["hypothesis"]
            else:
                hypothesis = plan.get("hypothesis") if isinstance(plan, dict) else None
            hypothesis = hypothesis.strip()
            title = _plan_title(plan, hypothesis)
            protocol = validated["protocol"]
            snapshot = build_scope_snapshot(scope)
            dataset_fp = dataset_fingerprint(scope)
            code_version = code_version_snapshot(exclude_paths=(self.root,))
            plan_fp = research_plan_fingerprint(hypothesis, protocol)
            config_fp = research_config_fingerprint(
                protocol, snapshot, dataset_fp, code_version,
            )
            plan_id = uuid4().hex
            experiment_id = None
            for _ in range(100):
                candidate = f"exp-{uuid4().hex[:8]}"
                exists = db.execute(
                    "SELECT 1 FROM experiments WHERE id=?", (candidate,),
                ).fetchone()
                if exists is None:
                    experiment_id = candidate
                    break
            if experiment_id is None:
                raise ValueError("Could not allocate a unique experiment ID")
            evaluation_config = {
                "protocol": protocol,
                "dataset_fingerprint": dataset_fp,
                "code_version": code_version,
                "config_fingerprint": config_fp,
            }
            db.execute(
                """INSERT INTO experiments(
                       id,created_at,updated_at,parent_experiment_id,source_session_id,source_branch_id,
                       source_turn_id,title,plan_status,run_status,active_revision,active_plan_id,
                       config_fingerprint,dataset_fingerprint,code_version,evaluation_config_json,created_by
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    experiment_id, now, now, None, session_id, branch_id, source_turn_id,
                    title, "awaiting_confirmation", "idle", 1, plan_id, config_fp,
                    dataset_fp, code_version, encode(evaluation_config), "local_user",
                ),
            )
            db.execute(
                """INSERT INTO experiment_plan_revisions(
                       experiment_id,revision,plan_id,created_at,state,plan_fingerprint,
                       hypothesis,protocol_json,scope_snapshot_json,dataset_fingerprint,
                       code_version,config_fingerprint,created_from,approved_at,notes
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    experiment_id, 1, plan_id, now, "awaiting_confirmation", plan_fp,
                    hypothesis, encode(protocol), encode(snapshot), dataset_fp,
                    code_version, config_fp, created_from.strip(), None, protocol.get("notes"),
                ),
            )
        return self.get_experiment(experiment_id)

    def approve_plan(self, experiment_id: str, revision: int) -> dict:
        if type(revision) is not int or revision <= 0:
            raise ValueError("Revision must be a positive integer")
        now = utc_now()
        with self._db() as db:
            experiment = self._experiment_row(db, experiment_id)
            if revision != experiment["active_revision"]:
                raise ValueError(
                    f"Revision {revision} is not the active revision "
                    f"{experiment['active_revision']} for {experiment_id}"
                )
            revision_row = db.execute(
                "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
                (experiment_id, revision),
            ).fetchone()
            if revision_row is None:
                raise ValueError(f"Unknown plan revision {revision} for {experiment_id}")
            if (revision_row["state"] != "awaiting_confirmation"
                    or experiment["plan_status"] != "awaiting_confirmation"):
                raise ValueError(
                    f"Research plan revision {revision} is not awaiting confirmation "
                    f"(current state: {revision_row['state']}) and cannot be approved"
                )

            reasons = []
            stored_snapshot = None
            try:
                stored_snapshot = json.loads(revision_row["scope_snapshot_json"])
            except (TypeError, ValueError):
                reasons.append("Stored scope snapshot is unreadable")
            if stored_snapshot is not None:
                try:
                    verify_scope_snapshot(stored_snapshot)
                except ValueError as error:
                    reasons.append(str(error))

            scope = None
            session_row = None
            if experiment["source_session_id"] is not None:
                session_row = db.execute(
                    "SELECT * FROM sessions WHERE id=?",
                    (experiment["source_session_id"],),
                ).fetchone()
            if session_row is None:
                reasons.append("Source session is missing")
            else:
                try:
                    scope = json.loads(session_row["scope"])
                except (TypeError, ValueError):
                    reasons.append("Session scope is unreadable")
                if scope is not None:
                    try:
                        current_snapshot = build_scope_snapshot(scope)
                    except ValueError as error:
                        reasons.append(f"Session scope is invalid: {error}")
                    else:
                        if stored_snapshot is not None and current_snapshot != stored_snapshot:
                            reasons.append(
                                "Session scope snapshot changed since the plan revision was created"
                            )
                    try:
                        current_dataset = dataset_fingerprint(scope)
                    except ValueError as error:
                        reasons.append(f"Dataset fingerprint is invalid: {error}")
                    else:
                        if current_dataset != revision_row["dataset_fingerprint"]:
                            reasons.append(
                                "Dataset fingerprint changed since the plan revision was created"
                            )
            current_code = code_version_snapshot(exclude_paths=(self.root,))
            if current_code != revision_row["code_version"]:
                reasons.append(
                    "Code version changed since the plan revision was created "
                    f"({revision_row['code_version']!r} -> {current_code!r})"
                )
            if reasons:
                db.execute(
                    """UPDATE experiment_plan_revisions SET state='stale'
                       WHERE experiment_id=? AND revision=?""",
                    (experiment_id, revision),
                )
                db.execute(
                    "UPDATE experiments SET plan_status='stale', updated_at=? WHERE id=?",
                    (now, experiment_id),
                )
                db.commit()
                raise ValueError(
                    f"Research plan revision {revision} is stale and cannot be approved: "
                    f"{'; '.join(reasons)}. Edit the plan to create a new revision and try again."
                )
            db.execute(
                """UPDATE experiment_plan_revisions SET state='approved', approved_at=?
                   WHERE experiment_id=? AND revision=?""",
                (now, experiment_id, revision),
            )
            db.execute(
                "UPDATE experiments SET plan_status='approved', updated_at=? WHERE id=?",
                (now, experiment_id),
            )
        return self.get_experiment(experiment_id)

    def edit_plan(self, experiment_id: str, base_revision: int, patch: dict) -> dict:
        if type(base_revision) is not int or base_revision <= 0:
            raise ValueError("Base revision must be a positive integer")
        if not isinstance(patch, dict):
            raise ValueError("Research plan patch must be a JSON object")
        now = utc_now()
        with self._db() as db:
            experiment = self._experiment_row(db, experiment_id)
            if base_revision != experiment["active_revision"]:
                raise ValueError(
                    f"Base revision {base_revision} is not the active revision "
                    f"{experiment['active_revision']} for {experiment_id}"
                )
            base_row = db.execute(
                "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
                (experiment_id, base_revision),
            ).fetchone()
            if base_row is None:
                raise ValueError(f"Unknown plan revision {base_revision} for {experiment_id}")
            if (base_row["state"] not in ("awaiting_confirmation", "approved", "stale")
                    or experiment["plan_status"] not in ("awaiting_confirmation", "approved", "stale")):
                raise ValueError(
                    f"Research plan revision {base_revision} cannot be edited "
                    f"(current state: {base_row['state']})"
                )
            session_row = db.execute(
                "SELECT * FROM sessions WHERE id=?", (experiment["source_session_id"],),
            ).fetchone()
            if session_row is None:
                raise ValueError("Source session is missing for this experiment")
            scope = json.loads(session_row["scope"])
            base_record = self._revision_record(base_row)
            merged = _merge_plan_patch(
                base_record["protocol"], base_record["hypothesis"], patch,
            )
            validated = validate_research_plan(merged, scope)
            protocol = validated["protocol"]
            hypothesis = merged["hypothesis"].strip()
            title = experiment["title"]
            if "title" in patch:
                title = _explicit_title(patch["title"])
            snapshot = build_scope_snapshot(scope)
            dataset_fp = dataset_fingerprint(scope)
            code_version = code_version_snapshot(exclude_paths=(self.root,))
            plan_fp = research_plan_fingerprint(hypothesis, protocol)
            config_fp = research_config_fingerprint(
                protocol, snapshot, dataset_fp, code_version,
            )
            new_revision = base_revision + 1
            plan_id = uuid4().hex
            evaluation_config = {
                "protocol": protocol,
                "dataset_fingerprint": dataset_fp,
                "code_version": code_version,
                "config_fingerprint": config_fp,
            }
            db.execute(
                """UPDATE experiment_plan_revisions SET state='superseded'
                   WHERE experiment_id=? AND revision=?""",
                (experiment_id, base_revision),
            )
            db.execute(
                """INSERT INTO experiment_plan_revisions(
                       experiment_id,revision,plan_id,created_at,state,plan_fingerprint,
                       hypothesis,protocol_json,scope_snapshot_json,dataset_fingerprint,
                       code_version,config_fingerprint,created_from,approved_at,notes
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    experiment_id, new_revision, plan_id, now, "awaiting_confirmation",
                    plan_fp, hypothesis, encode(protocol), encode(snapshot), dataset_fp,
                    code_version, config_fp, "user_edit", None, protocol.get("notes"),
                ),
            )
            db.execute(
                """UPDATE experiments SET
                       title=?,plan_status='awaiting_confirmation',run_status='idle',
                       active_revision=?,active_plan_id=?,config_fingerprint=?,
                       dataset_fingerprint=?,code_version=?,evaluation_config_json=?,
                       updated_at=?
                   WHERE id=?""",
                (
                    title, new_revision, plan_id, config_fp, dataset_fp, code_version,
                    encode(evaluation_config), now, experiment_id,
                ),
            )
        return self.get_experiment(experiment_id)

    def reject_plan(self, experiment_id: str, revision: int) -> dict:
        if type(revision) is not int or revision <= 0:
            raise ValueError("Revision must be a positive integer")
        now = utc_now()
        with self._db() as db:
            experiment = self._experiment_row(db, experiment_id)
            if revision != experiment["active_revision"]:
                raise ValueError(
                    f"Revision {revision} is not the active revision "
                    f"{experiment['active_revision']} for {experiment_id}"
                )
            revision_row = db.execute(
                "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
                (experiment_id, revision),
            ).fetchone()
            if revision_row is None:
                raise ValueError(f"Unknown plan revision {revision} for {experiment_id}")
            if revision_row["state"] not in ("awaiting_confirmation", "approved"):
                raise ValueError(
                    f"Research plan revision {revision} is not awaiting confirmation or approved "
                    f"(current state: {revision_row['state']}) and cannot be rejected"
                )
            if experiment["plan_status"] not in ("awaiting_confirmation", "approved"):
                raise ValueError(
                    f"Research plan revision {revision} cannot be rejected because experiment "
                    f"{experiment_id} plan status is {experiment['plan_status']}, not awaiting "
                    "confirmation or approved"
                )
            db.execute(
                """UPDATE experiment_plan_revisions SET state='rejected'
                   WHERE experiment_id=? AND revision=?""",
                (experiment_id, revision),
            )
            db.execute(
                "UPDATE experiments SET plan_status='rejected', updated_at=? WHERE id=?",
                (now, experiment_id),
            )
        return self.get_experiment(experiment_id)

    def list_experiments(
        self, *, session_id: str | None = None, query: str = "",
        plan_status: str | None = None,
    ) -> list[dict]:
        if plan_status is not None and plan_status not in PLAN_STATUSES:
            raise ValueError(f"Unsupported plan status: {plan_status}")
        if not isinstance(query, str):
            raise ValueError("Search query must be text")
        conditions = []
        parameters = []
        if session_id is not None:
            if not isinstance(session_id, str) or not session_id:
                raise ValueError("Session ID must be non-empty text")
            conditions.append("e.source_session_id = ?")
            parameters.append(session_id)
        if plan_status is not None:
            conditions.append("e.plan_status = ?")
            parameters.append(plan_status)
        needle = query.strip().lower()
        if needle:
            conditions.append(
                "(instr(lower(e.id), ?) > 0 OR instr(lower(e.title), ?) > 0 OR EXISTS ("
                "SELECT 1 FROM experiment_plan_revisions r WHERE r.experiment_id=e.id "
                "AND instr(lower(r.hypothesis), ?) > 0))"
            )
            parameters.extend([needle, needle, needle])
        statement = "SELECT e.* FROM experiments e"
        if conditions:
            statement += " WHERE " + " AND ".join(conditions)
        statement += " ORDER BY e.updated_at DESC, e.created_at DESC, e.rowid DESC"
        with self._db() as db:
            rows = db.execute(statement, parameters).fetchall()
            summaries = [self._experiment_summary(db, row) for row in rows]
        return summaries

    def get_experiment(self, experiment_id: str) -> dict:
        with self._db() as db:
            row = self._experiment_row(db, experiment_id)
            detail = self._experiment_detail(db, row)
        return detail

    def experiment_evidence_for_evaluation(self, session_id: str, evaluation_id: str) -> list[dict]:
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("Session ID must be non-empty text")
        if not isinstance(evaluation_id, str) or not evaluation_id:
            raise ValueError("Evaluation ID must be non-empty text")
        with self._db() as db:
            rows = db.execute(
                """SELECT * FROM experiment_evidence
                   WHERE session_id=? AND evaluation_id=?
                   ORDER BY created_at ASC, rowid ASC""",
                (session_id, evaluation_id),
            ).fetchall()
        return [
            {
                "experiment_id": row["experiment_id"],
                "plan_revision": row["plan_revision"],
                "plan_fingerprint": row["plan_fingerprint"],
                "config_fingerprint": row["config_fingerprint"],
                "session_id": row["session_id"],
                "evaluation_id": row["evaluation_id"],
                "evidence_kind": row["evidence_kind"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def _register_evaluation_artifact(
        self, db, experiment_id, session_id, evaluation_id, now,
    ):
        row = db.execute(
            """SELECT id AS evaluation_id, session_id, status AS evaluation_status,
                      reason AS evaluation_reason, pair AS evaluation_pair
               FROM evaluations WHERE session_id=? AND id=?""",
            (session_id, evaluation_id),
        ).fetchone()
        if row is None or row["evaluation_status"] != "completed":
            return False
        status, payload, _ = self._evidence_status_and_result(row)
        if status != "completed" or not isinstance(payload, dict):
            return False
        result_path = self._evaluation_directory(session_id, evaluation_id) / "result.json"
        db.execute(
            """INSERT OR IGNORE INTO experiment_artifacts(
                   experiment_id,artifact_id,kind,path,sha256,created_at
               ) VALUES(?,?,?,?,?,?)""",
            (
                experiment_id, f"{evaluation_id}-result", "evaluation_result",
                str(result_path), self._file_sha256(result_path), now,
            ),
        )
        return True

    def _register_linked_evaluation_artifacts(self, session_id, evaluation_id):
        now = utc_now()
        with self._db() as db:
            rows = db.execute(
                """SELECT DISTINCT experiment_id FROM experiment_evidence
                   WHERE session_id=? AND evaluation_id=?
                   ORDER BY experiment_id ASC""",
                (session_id, evaluation_id),
            ).fetchall()
            for row in rows:
                self._register_evaluation_artifact(
                    db, row["experiment_id"], session_id, evaluation_id, now,
                )

    def record_experiment_evidence(
        self, experiment_id: str, revision: int, session_id: str, evaluation_id: str,
        *, kind: str = "paired_training_diagnostic",
    ) -> dict:
        if type(revision) is not int or revision <= 0:
            raise ValueError("Revision must be a positive integer")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError("Evidence kind must be non-empty text")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("Session ID must be non-empty text")
        if not isinstance(evaluation_id, str) or not evaluation_id:
            raise ValueError("Evaluation ID must be non-empty text")
        now = utc_now()
        with self._db() as db:
            experiment = self._experiment_row(db, experiment_id)
            revision_row = db.execute(
                "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
                (experiment_id, revision),
            ).fetchone()
            if revision_row is None:
                raise ValueError(f"Unknown plan revision {revision} for {experiment_id}")
            session_row = db.execute(
                "SELECT 1 FROM sessions WHERE id=?", (session_id,),
            ).fetchone()
            if session_row is None:
                raise ValueError("Unknown research session")
            evaluation_row = db.execute(
                "SELECT * FROM evaluations WHERE session_id=? AND id=?",
                (session_id, evaluation_id),
            ).fetchone()
            if evaluation_row is None:
                raise ValueError("Unknown evaluation in this session")
            if (revision_row["state"] not in ("approved", "superseded")
                    or not revision_row["approved_at"]):
                raise ValueError(
                    f"Research plan revision {revision} is not approved for {experiment_id}"
                )
            shared = db.execute(
                """SELECT config_fingerprint FROM experiment_evidence
                   WHERE session_id=? AND evaluation_id=?""",
                (session_id, evaluation_id),
            ).fetchall()
            for existing in shared:
                if existing["config_fingerprint"] != revision_row["config_fingerprint"]:
                    raise ValueError(
                        "Evaluation is already linked to an experiment with a different "
                        "config fingerprint"
                    )
            db.execute(
                """INSERT OR IGNORE INTO experiment_evidence(
                       experiment_id,plan_revision,plan_fingerprint,config_fingerprint,
                       session_id,evaluation_id,evidence_kind,created_at
                   ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    experiment["id"], revision, revision_row["plan_fingerprint"],
                    revision_row["config_fingerprint"], session_id, evaluation_id,
                    kind.strip(), now,
                ),
            )
            self._register_evaluation_artifact(
                db, experiment["id"], session_id, evaluation_id, now,
            )
            evidence = self._experiment_evidence(db, experiment["id"])
            active = self._active_revision(db, experiment)
            status = self._derive_run_status(active, evidence)
            db.execute(
                "UPDATE experiments SET run_status=?, updated_at=? WHERE id=?",
                (status, now, experiment["id"]),
            )
        return self.get_experiment(experiment_id)

    def reproduce_experiment(
        self, experiment_id: str, *, target_session_id: str | None = None,
    ) -> dict:
        now = utc_now()
        with self._db() as db:
            source = self._experiment_row(db, experiment_id)
            if source["plan_status"] != "approved":
                raise ValueError(
                    f"Only approved experiments can be reproduced "
                    f"(current plan status: {source['plan_status']})"
                )
            source_revision = db.execute(
                "SELECT * FROM experiment_plan_revisions WHERE experiment_id=? AND revision=?",
                (source["id"], source["active_revision"]),
            ).fetchone()
            if source_revision is None:
                raise ValueError("Source experiment has no active plan revision")
            if (source_revision["state"] != "approved"
                    or not source_revision["approved_at"]):
                raise ValueError("Source plan revision is not approved")
            source_session_id = source["source_session_id"]
            if not isinstance(source_session_id, str) or not source_session_id:
                raise ValueError("Source experiment has no source session")
            source_session = db.execute(
                "SELECT * FROM sessions WHERE id=?", (source_session_id,),
            ).fetchone()
            if source_session is None:
                raise ValueError("Source experiment has no source session")
            target_id = source_session_id if target_session_id is None else target_session_id
            if not isinstance(target_id, str) or not target_id:
                raise ValueError("Target session ID must be non-empty text")
            target_session = db.execute(
                "SELECT * FROM sessions WHERE id=?", (target_id,),
            ).fetchone()
            if target_session is None:
                raise ValueError("Unknown target research session")
            branch(db, target_id, MAIN_BRANCH)
            try:
                source_snapshot = json.loads(source_revision["scope_snapshot_json"])
                source_protocol = json.loads(source_revision["protocol_json"])
                target_scope = json.loads(target_session["scope"])
            except (TypeError, ValueError) as error:
                raise ValueError("Stored scope snapshot or protocol is unreadable") from error
            if not isinstance(source_snapshot, dict) or not isinstance(source_protocol, dict):
                raise ValueError("Stored scope snapshot or protocol is unreadable")
            try:
                target_snapshot = build_scope_snapshot(target_scope)
            except ValueError as error:
                raise ValueError(f"Target session scope is invalid: {error}") from error
            if target_snapshot != source_snapshot:
                raise ValueError(
                    "Target session scope snapshot does not match the source plan snapshot"
                )
            verify_scope_snapshot(target_snapshot)
            target_dataset = dataset_fingerprint(target_scope)
            if target_dataset != source_revision["dataset_fingerprint"]:
                raise ValueError(
                    "Target session dataset fingerprint does not match the source plan snapshot"
                )
            hypothesis = source_revision["hypothesis"]
            protocol = source_protocol
            plan_fingerprint = research_plan_fingerprint(hypothesis, protocol)
            code_version = code_version_snapshot(exclude_paths=(self.root,))
            config_fingerprint = research_config_fingerprint(
                protocol, target_snapshot, target_dataset, code_version,
            )
            plan_id = uuid4().hex
            child_id = None
            for _ in range(100):
                candidate = f"exp-{uuid4().hex[:8]}"
                exists = db.execute(
                    "SELECT 1 FROM experiments WHERE id=?", (candidate,),
                ).fetchone()
                if exists is None:
                    child_id = candidate
                    break
            if child_id is None:
                raise ValueError("Could not allocate a unique experiment ID")
            evaluation_config = {
                "protocol": protocol,
                "dataset_fingerprint": target_dataset,
                "code_version": code_version,
                "config_fingerprint": config_fingerprint,
            }
            db.execute(
                """INSERT INTO experiments(
                       id,created_at,updated_at,parent_experiment_id,source_session_id,source_branch_id,
                       source_turn_id,title,plan_status,run_status,active_revision,active_plan_id,
                       config_fingerprint,dataset_fingerprint,code_version,evaluation_config_json,created_by
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    child_id, now, now, source["id"], target_id, MAIN_BRANCH, None,
                    source["title"], "awaiting_confirmation", "idle", 1, plan_id,
                    config_fingerprint, target_dataset, code_version,
                    encode(evaluation_config), "local_user",
                ),
            )
            db.execute(
                """INSERT INTO experiment_plan_revisions(
                       experiment_id,revision,plan_id,created_at,state,plan_fingerprint,
                       hypothesis,protocol_json,scope_snapshot_json,dataset_fingerprint,
                       code_version,config_fingerprint,created_from,approved_at,notes
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    child_id, 1, plan_id, now, "awaiting_confirmation", plan_fingerprint,
                    hypothesis, encode(protocol), encode(target_snapshot), target_dataset,
                    code_version, config_fingerprint, "reproduce", None, protocol.get("notes"),
                ),
            )
        return self.get_experiment(child_id)

    def _compare_projection(self, db, row):
        active = self._active_revision(db, row)
        evidence = self._experiment_evidence(db, row["id"])
        summary = self._experiment_summary(db, row)
        checks = build_experiment_checks(
            dict(row), active, evidence, duplicate_of=summary["duplicate_of"],
        )
        current_evidence = self._current_evidence(active, evidence)
        protocol = active["protocol"] if active is not None else None
        sanitized_protocol = deepcopy(protocol) if isinstance(protocol, dict) else None
        if sanitized_protocol is not None:
            sanitized_protocol.pop("control", None)
            sanitized_protocol.pop("variant", None)
        windows = None
        primary_metric_spec = None
        if isinstance(protocol, dict):
            windows = {
                "train": [protocol.get("train_start"), protocol.get("train_end")],
                "validation": protocol.get("validation"),
            }
            primary_metric_spec = protocol.get("primary_metric")
        return summary | {
            "hypothesis": active["hypothesis"] if active is not None else None,
            "protocol": sanitized_protocol,
            "windows": windows,
            "primary_metric_spec": primary_metric_spec,
            "plan_fingerprint": active["plan_fingerprint"] if active is not None else None,
            "evidence_count": len(current_evidence),
            "checks": checks,
        }

    @staticmethod
    def _diff_row(field, label, base_value, current_value):
        return {
            "field": field,
            "label": label,
            "base": base_value,
            "current": current_value,
            "changed": base_value != current_value,
        }

    def compare_experiments(self, experiment_ids: list[str]) -> dict:
        if (not isinstance(experiment_ids, (list, tuple))
                or isinstance(experiment_ids, (str, bytes))
                or len(experiment_ids) != 2):
            raise ValueError("compare_experiments requires exactly two experiment IDs")
        with self._db() as db:
            base_row = self._experiment_row(db, experiment_ids[0])
            current_row = self._experiment_row(db, experiment_ids[1])
            base = self._compare_projection(db, base_row)
            current = self._compare_projection(db, current_row)
        rows = [
            self._diff_row("hypothesis", "Hypothesis", base["hypothesis"], current["hypothesis"]),
            self._diff_row("protocol", "Protocol", base["protocol"], current["protocol"]),
            self._diff_row("windows", "Windows", base["windows"], current["windows"]),
            self._diff_row(
                "primary_metric", "Primary metric",
                base["primary_metric_spec"], current["primary_metric_spec"],
            ),
            self._diff_row(
                "plan_fingerprint", "Plan fingerprint",
                base["plan_fingerprint"], current["plan_fingerprint"],
            ),
            self._diff_row(
                "config_fingerprint", "Config fingerprint",
                base["config_fingerprint"], current["config_fingerprint"],
            ),
            self._diff_row(
                "dataset_fingerprint", "Dataset fingerprint",
                base["dataset_fingerprint"], current["dataset_fingerprint"],
            ),
            self._diff_row(
                "code_version", "Code version", base["code_version"], current["code_version"],
            ),
            self._diff_row("duplicate_of", "Duplicate of", base["duplicate_of"], current["duplicate_of"]),
            self._diff_row("evidence_count", "Evidence count", base["evidence_count"], current["evidence_count"]),
            self._diff_row(
                "primary_metric_value", "Primary metric value",
                base["primary_metric"], current["primary_metric"],
            ),
        ]
        return {"base": base, "current": current, "diff": rows}

    def create(self, scope: dict, model: dict) -> str:
        if (set(model) != {"name", "base_url"} or not isinstance(model["name"], str)
                or not model["name"].strip() or not isinstance(model["base_url"], str)):
            raise ValueError("Model configuration requires only name and base_url")
        base_url = model["base_url"].rstrip("/")
        if base_url:
            url = urlsplit(base_url)
            if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                    or url.password is not None or url.query or url.fragment or any(c.isspace() for c in base_url)):
                raise ValueError("Base URL must be HTTP(S) without credentials, query or fragment")
            _ = url.port
        model = {"name": model["name"].strip(), "base_url": base_url}
        session_id = uuid4().hex
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            check_scope_window(db, scope)
            created_at = utc_now()
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (session_id, encode(scope), encode(model), created_at))
            db.execute("INSERT INTO branches VALUES (?, ?, ?, NULL, NULL, ?)",
                       (session_id, MAIN_BRANCH, MAIN_BRANCH, created_at))
        return session_id

    def list_sessions(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM sessions ORDER BY created_at DESC, id DESC").fetchall()
        return [self._session_record(row) for row in rows]

    @staticmethod
    def _session_record(row):
        return dict(row) | {"scope": json.loads(row["scope"]), "model": json.loads(row["model"])}

    def session(self, session_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown research session")
        return self._session_record(row)

    def _directory(self, session_id):
        directory = self.root / "sessions" / session_id
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _interrupt_turns(self, session_id):
        reason = "Previous process ended before committing a reply"
        with self._db() as db:
            turns = db.execute("SELECT id FROM turns WHERE session_id=? AND status='running'",
                               (session_id,)).fetchall()
            db.execute(
                """UPDATE turns SET status = 'interrupted', reason = ?, finished_at = ?
                   WHERE session_id = ? AND status = 'running'""",
                (reason, utc_now(), session_id),
            )
            db.executemany("INSERT INTO events(turn_id,kind,data) VALUES(?,'run_finished',?)", (
                (turn["id"], encode({"status": "interrupted", "reason": reason})) for turn in turns
            ))

    def branches(self, session_id):
        self.session(session_id)
        with self._db() as db:
            return branches(db, session_id)

    def branch(self, session_id, branch_id):
        with self._db() as db:
            return branch(db, session_id, branch_id)

    def fork(self, session_id, source_branch_id, from_turn_id, name=None):
        self.session(session_id)
        if (type(from_turn_id) is not int or from_turn_id <= 0
                or (name is not None and (not isinstance(name, str) or not name.strip() or len(name.strip()) > 80))):
            raise ValueError("Provide a completed turn ID and an optional branch name of up to 80 characters")
        with lock_run(self._directory(session_id)), self._db() as db:
            source = branch(db, session_id, source_branch_id)
            visible = lineage(db, session_id, source["head_turn_id"])
            if from_turn_id not in {row["id"] for row in visible}:
                raise ValueError("Fork point must be a completed turn on the source branch")
            identifier = uuid4().hex
            label = name.strip() if name else f"分支 {identifier[:6]}"
            db.execute("INSERT INTO branches VALUES (?, ?, ?, ?, ?, ?)",
                       (session_id, identifier, label, from_turn_id, source_branch_id, utc_now()))
            return branch(db, session_id, identifier)

    def _context_history(self, session_id, rows, model, cancelled, observe, resources):
        omitted, recent = split_history(rows)
        history = tuple(_message(message) for row in recent for message in json.loads(row["messages"]))
        if not omitted or cancelled():
            return history
        covered = omitted[-1]["id"]
        with self._db() as db:
            saved = checkpoint(db, session_id, {row["id"] for row in omitted})
        if saved is None or saved["through_turn_id"] != covered:
            previous = saved["context"] if saved else None
            first = saved["covered_turns"] if saved else 0
            context = compact_history(
                omitted[first:], previous, model, cancelled, resources=resources, emit=observe,
            )
            if cancelled():
                return history
            with self._db() as db:
                db.execute("INSERT INTO context_checkpoints VALUES (?, ?, ?, ?, ?)",
                           (session_id, covered, len(omitted), encode(context), utc_now()))
            observe(AgentEvent("context_compacted", {"through_turn_id": covered,
                                                     "covered_turns": len(omitted), "mode": context["mode"],
                                                     "usage": context["usage"],
                                                     "reason": context.get("reason")}))
        else:
            context = saved["context"]
        return (summary_message(context), *history)

    def _existing_turn(self, session_id, request_id, prompt, branch_id):
        with self._db() as db:
            row = db.execute("""SELECT t.*,l.branch_id,l.parent_turn_id FROM turns t JOIN turn_lineage l ON l.turn_id=t.id
                                WHERE t.session_id=? AND t.request_id=?""",
                             (session_id, request_id)).fetchone()
        if row is not None and (row["prompt"] != prompt or row["branch_id"] != branch_id):
            raise ValueError("Request ID already belongs to different user input or branch")
        return row

    @staticmethod
    def _turn(row):
        data = dict(row)
        data["messages"] = json.loads(row["messages"]) if row["messages"] else []
        data["answer"] = data["messages"][-1]["content"] if row["status"] == "completed" else None
        return data

    def turn(self, session_id, request_id):
        with self._db() as db:
            row = db.execute("""SELECT t.*,l.branch_id,l.parent_turn_id FROM turns t JOIN turn_lineage l ON l.turn_id=t.id
                                WHERE t.session_id=? AND t.request_id=?""",
                             (session_id, request_id)).fetchone()
        return self._turn(row) if row is not None else None

    def has_running_turn(self, session_id):
        with self._db() as db:
            return db.execute("SELECT 1 FROM turns WHERE session_id=? AND status='running' LIMIT 1",
                              (session_id,)).fetchone() is not None

    def turn_events(self, session_id, request_id, after=0):
        with self._db() as db:
            rows = db.execute(
                """SELECT e.id,e.kind,e.data FROM events e JOIN turns t ON t.id=e.turn_id
                   WHERE t.session_id=? AND t.request_id=? AND e.id>? ORDER BY e.id""",
                (session_id, request_id, after),
            ).fetchall()
        return [{"id": row["id"], "kind": row["kind"], "data": json.loads(row["data"])} for row in rows]

    def recover_turns(self, session_id):
        try:
            with lock_run(self._directory(session_id)):
                self._interrupt_turns(session_id)
        except RunLockBusy:
            pass

    def send(self, session_id: str, request_id: str, prompt: str, *, branch_id=MAIN_BRANCH, model=None, on_event=None,
             is_cancelled=lambda: False, tool_names=None, tool_feedback="structured") -> dict:
        if not request_id.strip() or len(request_id) > 128 or not prompt.strip() or len(prompt.encode()) > HISTORY_BYTES:
            raise ValueError("Provide a request ID of at most 128 characters and a message of at most 32 KiB")
        session = self.session(session_id)
        with self._db() as db:
            check_scope_window(db, session["scope"])
        try:
            with lock_run(self._directory(session_id)):
                self._interrupt_turns(session_id)
                existing = self._existing_turn(session_id, request_id, prompt, branch_id)
                if existing is not None:
                    return self._turn(existing)
                return self._send_new(
                    session, request_id, prompt, branch_id, model, on_event, is_cancelled,
                    tool_names=tool_names, tool_feedback=tool_feedback,
                )
        except RunLockBusy:
            existing = self._existing_turn(session_id, request_id, prompt, branch_id)
            if existing is None:
                raise
            return self._turn(existing)

    def _send_new(self, session, request_id, prompt, branch_id, model, on_event, is_cancelled,
                  *, tool_names=None, tool_feedback="structured"):
        session_id = session["id"]
        with self._db() as db:
            head = branch(db, session_id, branch_id)["head_turn_id"]
            rows = lineage(db, session_id, head)
            cursor = db.execute(
                """INSERT INTO turns(session_id,request_id,prompt,status,started_at)
                   VALUES(?,?,?,'running',?)""", (session_id, request_id, prompt, utc_now()),
            )
            turn_id = cursor.lastrowid
            db.execute("INSERT INTO turn_lineage VALUES (?,?,?,?)", (turn_id, session_id, branch_id, head))

        def observe(event):
            if event.kind not in ("text_delta", "run_finished"):
                with self._db() as db:
                    db.execute("INSERT INTO events(turn_id,kind,data) VALUES(?,?,?)",
                               (turn_id, event.kind, encode(event.data)))
            if on_event is not None and event.kind != "run_finished":
                on_event(event)

        resources = TurnResources(_SESSION_RUN_LIMITS, is_cancelled)
        try:
            if model is None:
                model = _configured_model(session["model"])
            history = self._context_history(session_id, rows, model, is_cancelled, observe, resources)
            scope = session["scope"]
            start, end = scope["windows"]["train"]
            context = ResearchContext(
                date.fromisoformat(scope["as_of"]), tuple(scope["features"]),
                f"Market {scope['market']}, universe {scope['universe']}, training window {start} to {end}. "
                "Pair evaluations use mature training labels only. "
                "A queued experiment has no metrics until it is executed. Cite its ID when reporting actual results.",
                tool_feedback=tool_feedback,
            )
            tools = self._tools(session_id, scope, context, turn_id=turn_id, tool_names=tool_names)
            result = run_agent(model, (*history, Message("user", prompt)), context, tools=tools,
                               resources=resources,
                               system_prompt=research_prompt(context, tools),
                               on_event=observe, is_cancelled=is_cancelled)
            messages = [asdict(message) for message in result.messages[len(history):]]
            terminal = self._finish_turn(turn_id, result.status, result.reason, messages,
                                         model_calls=result.model_calls, tool_calls=result.tool_calls,
                                         usage=result.usage,
                                         model_calls_by_purpose=result.model_calls_by_purpose)
        except KeyboardInterrupt:
            terminal = self._finish_turn(
                turn_id, "interrupted", "User interrupted the run", [],
                model_calls=resources.used_model_calls, tool_calls=resources.tool_calls,
                usage=resources.usage_summary(), model_calls_by_purpose=resources.calls_by_purpose(),
            )
        except Exception:
            self._finish_turn(
                turn_id, "failed", "Run stopped before committing a reply", [],
                model_calls=resources.used_model_calls, tool_calls=resources.tool_calls,
                usage=resources.usage_summary(), model_calls_by_purpose=resources.calls_by_purpose(),
            )
            raise
        if on_event is not None:
            on_event(terminal)
        return self._turn(self._existing_turn(session_id, request_id, prompt, branch_id))

    def _finish_turn(self, turn_id, status, reason, messages, **counts):
        payload = {"status": status, "reason": reason, **counts}
        with self._db() as db:
            db.execute("UPDATE turns SET status=?,reason=?,messages=?,finished_at=? WHERE id=?",
                       (status, reason, encode(messages), utc_now(), turn_id))
            db.execute("INSERT INTO events(turn_id,kind,data) VALUES(?,'run_finished',?)",
                       (turn_id, encode(payload)))
        return AgentEvent("run_finished", payload)

    def lookup_research_knowledge(self, session_id, query):
        scope = self.session(session_id)["scope"]
        with self._db() as db:
            check_scope_window(db, scope)
            return research_knowledge.lookup(db, self.root, scope, query)

    def propose_knowledge_link(self, session_id, relationship):
        scope = self.session(session_id)["scope"]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            check_scope_window(db, scope)
            return research_knowledge.propose_link(db, scope, relationship, session_id)

    def review_knowledge_link(self, link_id, decision):
        with self._db() as db:
            return research_knowledge.review_link(db, link_id, decision)

    def _tools(self, session_id, scope, context, turn_id=None, tool_names=None):
        def execute_search(arguments):
            from local_factor_search import run_search

            identifier = arguments["search"]["id"]
            show_search(self, identifier, session_id=session_id)
            run_search(self, identifier)
            return show_search(self, identifier, session_id=session_id)

        def recall(_arguments):
            path = scope["memory_db"]
            evidence = []
            if path:
                with self._db() as db:
                    evidence = MinerMemory(Path(path), read_only=True).recall(
                        scope, context.features, {}, 6, training_only=True,
                        window_guard=partial(assert_development_window, db),
                    )
            return {"evidence": evidence, "memory_configured": bool(path)}

        def propose(arguments):
            if turn_id is None:
                raise ValueError("propose_research_plan requires an active research turn")
            with self._db() as db:
                turn = db.execute(
                    """SELECT l.branch_id FROM turns t
                       JOIN turn_lineage l ON l.turn_id=t.id
                       WHERE t.id=? AND t.session_id=?""",
                    (turn_id, session_id),
                ).fetchone()
            if turn is None:
                raise ValueError("Current research turn is unavailable")
            detail = self.create_research_plan(
                session_id, arguments["plan"], branch_id=turn["branch_id"],
                source_turn_id=turn_id, created_from="agent",
            )
            active = detail["active_plan"] or {}
            return {
                "experiment_id": detail["id"],
                "revision": detail["active_revision"],
                "plan_fingerprint": active.get("plan_fingerprint"),
                "status": detail["plan_status"],
                "plan_status": detail["plan_status"],
                "run_status": detail["run_status"],
                "stage": detail["stage"],
                "title": detail["title"],
                "hypothesis": active.get("hypothesis"),
                "config_fingerprint": detail["config_fingerprint"],
                "dataset_fingerprint": detail["dataset_fingerprint"],
                "code_version": detail["code_version"],
                "checks": detail["checks"],
            }

        def submit_planned(arguments):
            experiment = arguments["experiment"]
            if not isinstance(experiment, dict) or set(experiment) != {"id", "revision"}:
                raise ValueError("experiment must be an object with exactly id and revision")
            experiment_id = experiment["id"]
            revision = experiment["revision"]
            if not isinstance(experiment_id, str) or not experiment_id.strip():
                raise ValueError("experiment.id must be non-empty text")
            if type(revision) is not int or revision <= 0:
                raise ValueError("experiment.revision must be a positive integer")
            return self._submit_pair_for_experiment(
                session_id, experiment_id, revision,
                arguments["control"], arguments["variant"],
            )

        def submit(arguments):
            with self._db() as db:
                approved = db.execute(
                    """SELECT id,active_revision FROM experiments
                       WHERE source_session_id=? AND plan_status='approved'
                       ORDER BY created_at ASC, rowid ASC""",
                    (session_id,),
                ).fetchall()
            if not approved:
                raise ValueError(
                    "No approved research experiment exists in this session. Create a plan "
                    "with propose_research_plan and approve it before submitting pair "
                    "evaluations, or use submit_planned_pair_evaluation with an experiment."
                )
            if len(approved) > 1:
                identifiers = ", ".join(
                    f"{row['id']}@{row['active_revision']}" for row in approved
                )
                raise ValueError(
                    "Multiple approved research experiments exist in this session: "
                    f"{identifiers}. Use submit_planned_pair_evaluation with the "
                    "experiment id and revision."
                )
            row = approved[0]
            return self._submit_pair_for_experiment(
                session_id, row["id"], row["active_revision"],
                arguments["control"], arguments["variant"],
            )

        def get(arguments):
            evaluation_id = arguments["evaluation"].get("id")
            if not isinstance(evaluation_id, str):
                raise ValueError("Provide evaluation.id")
            return self.get_evaluation(session_id, evaluation_id)

        tools = (
            *research_tools(context),
            Tool("recall_evidence", "Read up to six compatible training evidence records.", (), recall),
            Tool(
                "lookup_research_knowledge",
                'Look up compatible past hypotheses, evidence, and attempts before proposing changes. '
                'Pass query with keywords such as ["volatility", "industry"], or experiment with '
                'experiment_id and revision. Cite the evidence IDs and distinguish support from inconclusive results.',
                ("query",), lambda args: self.lookup_research_knowledge(session_id, args["query"]),
            ),
            Tool(
                "propose_knowledge_link",
                'Suggest a relationship for human review. Pass relationship with source and target '
                'objects containing experiment_id and revision, and kind equal to same_hypothesis or related_hypothesis.',
                ("relationship",), lambda args: self.propose_knowledge_link(session_id, args["relationship"]),
            ),
            Tool(
                "register_factor_search",
                "Register a training-only local factor search. "
                "Pass config.directions, a list of objects containing id, hypothesis, safe seed ASTs in seeds, "
                "approved fields, permitted operators and allowed windows. Directions can specify required_fields and "
                "expected_sign (1 or -1 for raw 1-day Rank IC). Optional config keys are scheduler (feedback, "
                "round_robin or ucb), cost_rate, budget, folds, "
                "shortlist_size and reference_factors (id and expression objects).",
                ("config",), lambda args: register_search(self, session_id, args["config"]),
            ),
            Tool(
                "run_factor_search",
                "Run or resume a registered training-only search in this session. Pass search.id.",
                ("search",), execute_search,
            ),
            Tool(
                "show_factor_search",
                "Read a local factor search from this session. Pass search.id. Results are exploratory candidates.",
                ("search",), lambda args: show_search(self, args["search"].get("id"), session_id=session_id),
            ),
            Tool(
                "propose_research_plan",
                "Propose a research plan for confirmation. Pass plan as a JSON object with "
                "hypothesis, market, universe, as_of, train_start, train_end, prediction_horizons, "
                "metrics, primary_metric, control, variant, and falsification_criteria. "
                "Use the pinned session scope and pass expression AST objects under control and variant. "
                f"Choose prediction_horizons and metrics as arrays from {', '.join(SUPPORTED_HORIZONS)} "
                f"and {', '.join(SUPPORTED_METRICS)}, respectively. "
                "primary_metric is an object with horizon and metric from those arrays, and role "
                f"chosen from {', '.join(PRIMARY_METRIC_ROLES)}.",
                ("plan",), propose,
            ),
            Tool(
                "submit_planned_pair_evaluation",
                "Queue a training diagnostic for an approved experiment revision. Pass "
                "experiment with id and revision fields, the original AST in control and "
                "the alternative AST in variant; both must match the approved plan.",
                ("experiment", "control", "variant"), submit_planned,
            ),
            Tool("submit_pair_evaluation", "Queue a training diagnostic for two factor ASTs. "
                 "Pass the original AST in control and the alternative AST in variant. "
                 "Requires exactly one approved experiment in this session; otherwise use "
                 "submit_planned_pair_evaluation.", ("control", "variant"), submit),
            Tool("get_pair_evaluation", "Read queued status or published metrics. Pass evaluation with its id field.",
                 ("evaluation",), get),
        )
        if tool_names is not None:
            if (isinstance(tool_names, (str, bytes)) or not isinstance(tool_names, (list, tuple))
                    or any(not isinstance(name, str) or not name for name in tool_names)
                    or len(set(tool_names)) != len(tool_names)):
                raise ValueError("tool_names must be a list of distinct non-empty tool names")
            selected = tuple(tool for tool in tools if tool.name in set(tool_names))
            missing = sorted(set(tool_names) - {tool.name for tool in selected})
            if missing:
                raise ValueError(f"Unknown tool names: {missing}")
            tools = selected
        return tools

    def _evaluation(self, session_id, evaluation_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM evaluations WHERE session_id=? AND id=?",
                             (session_id, evaluation_id)).fetchone()
        if row is None:
            raise ValueError("Unknown evaluation in this session")
        return row

    def _evaluation_directory(self, session_id, evaluation_id):
        return self.root / "sessions" / session_id / "evaluations" / evaluation_id

    def _evaluation_state(self, session_id, evaluation_id, status, reason=None):
        with self._db() as db:
            db.execute("""UPDATE evaluations SET status=?,reason=?,attempts=attempts+?
                          WHERE session_id=? AND id=?""",
                       (status, reason, int(status == "running"), session_id, evaluation_id))
            research_knowledge.record_attempt(db, session_id, evaluation_id, status)

    def _published(self, directory, row):
        path = directory / "result.json"
        if not path.exists():
            if row["status"] == "completed":
                raise _MissingArtifact("Published evaluation artifact is missing")
            return None
        result = json.loads(path.read_text(encoding="utf-8"))
        if (result.get("evaluation_id") != row["id"] or result.get("schema_version") != _PAIR_VERSION
                or result.get("pair") != json.loads(row["pair"])):
            raise ValueError("Published evaluation does not match its registered pair")
        return result

    @staticmethod
    def _evaluation_summary(row, result, unavailable=None):
        if unavailable is not None:
            return {"evaluation_id": row["id"], "status": "unavailable", "attempts": row["attempts"],
                    "reason": unavailable, "pair": json.loads(row["pair"]), "result": None}
        return {"evaluation_id": row["id"], "status": "completed" if result is not None else row["status"],
                "attempts": row["attempts"], "reason": None if result is not None else row["reason"],
                "pair": json.loads(row["pair"]), "result": result}

    def get_evaluation(self, session_id, evaluation_id):
        row = self._evaluation(session_id, evaluation_id)
        directory = self._evaluation_directory(session_id, evaluation_id)
        result = self._published(directory, row)
        if result is None and row["status"] == "running":
            try:
                with lock_run(directory):
                    row = self._evaluation(session_id, evaluation_id)
                    result = self._published(directory, row)
                    if result is None and row["status"] == "running":
                        self._evaluation_state(session_id, evaluation_id, "interrupted", "Previous execution stopped")
                        row = self._evaluation(session_id, evaluation_id)
            except RunLockBusy:
                pass
        return self._evaluation_summary(row, result)

    def _show_evaluation(self, session_id, evaluation_id):
        try:
            return self.get_evaluation(session_id, evaluation_id)
        except _MissingArtifact as error:
            return self._evaluation_summary(self._evaluation(session_id, evaluation_id), None, str(error))

    def evaluate(self, session_id, evaluation_id, evaluator):
        session = self.session(session_id)
        with self._db() as db:
            check_scope_window(db, session["scope"])
        directory = self._evaluation_directory(session_id, evaluation_id)
        directory.mkdir(parents=True, exist_ok=True)
        with lock_run(directory):
            row = self._evaluation(session_id, evaluation_id)
            result = self._published(directory, row)
            if result is not None:
                # A valid published result is terminal: return it idempotently without
                # re-applying the plan gate, so later plan edits never retroactively
                # fail an already-completed evaluation.
                self._evaluation_state(session_id, evaluation_id, "completed")
                row = self._evaluation(session_id, evaluation_id)
                self._register_linked_evaluation_artifacts(session_id, evaluation_id)
                return self._evaluation_summary(row, result) | {"artifact": str(directory / "result.json")}
            from .ledger_adapters import attempt, scoped_spec

            pair = json.loads(row["pair"])
            spec = scoped_spec("paired_evaluation", session["scope"], pair)
            origin = {"session_id": session_id, "evaluation_id": evaluation_id,
                      "experiments": self.experiment_evidence_for_evaluation(session_id, evaluation_id)}
            with attempt(spec, origin) as run:
                with self._db() as db:
                    gate_issues = self._evaluation_gate_issues(db, session, row)
                if gate_issues:
                    reason = (
                        "Evaluation blocked by the research plan gate: "
                        + "; ".join(dict.fromkeys(gate_issues))
                        + ". Ensure the experiment plan revision is approved and current."
                    )
                    self._evaluation_state(session_id, evaluation_id, "failed", reason)
                    raise ValueError(reason)
                self._evaluation_state(session_id, evaluation_id, "running")
                try:
                    metrics = evaluator(session["scope"], pair)
                    result = metrics | {"schema_version": _PAIR_VERSION, "evaluation_id": evaluation_id, "pair": pair}
                    publish_json(directory / "result.json", result)
                except KeyboardInterrupt:
                    self._evaluation_state(session_id, evaluation_id, "interrupted", "Evaluation interrupted")
                    raise
                except Exception as error:
                    self._evaluation_state(session_id, evaluation_id, "failed", str(error))
                    raise
                self._evaluation_state(session_id, evaluation_id, "completed")
                row = self._evaluation(session_id, evaluation_id)
                self._register_linked_evaluation_artifacts(session_id, evaluation_id)
                run.artifacts([directory / "result.json"])
                for horizon, block in metrics.get("horizons", {}).items():
                    if isinstance(block, dict) and block.get("sample"):
                        run.evidence(horizon, {k: block[k] for k in ("population", "sample", "native_coverage") if k in block},
                                     pair.get("control") if block.get("control") else None, block)
        return self._evaluation_summary(row, result) | {"artifact": str(directory / "result.json")}

    def show(self, session_id, branch_id=MAIN_BRANCH):
        session = self.session(session_id)
        self.recover_turns(session_id)
        with self._db() as db:
            selected = branch(db, session_id, branch_id)
            paths = branches(db, session_id)
            completed = lineage(db, session_id, selected["head_turn_id"])
            omitted, _ = split_history(completed)
            saved = checkpoint(db, session_id, {row["id"] for row in omitted})
            attempts = db.execute(
                """SELECT t.*,l.branch_id,l.parent_turn_id FROM turns t JOIN turn_lineage l ON l.turn_id=t.id
                   WHERE t.session_id=? AND l.branch_id=? AND t.status!='completed'""", (session_id, branch_id),
            ).fetchall()
            turns = []
            for row in sorted([*completed, *attempts], key=lambda item: item["id"]):
                turn = self._turn(row)
                turn["events"] = [
                    {"id": event["id"], "kind": event["kind"], "data": json.loads(event["data"])}
                    for event in db.execute("SELECT * FROM events WHERE turn_id=? ORDER BY id", (row["id"],))
                ]
                turns.append(turn)
            evaluation_ids = [row["id"] for row in db.execute(
                "SELECT id FROM evaluations WHERE session_id=? ORDER BY rowid", (session_id,),
            )]
        shown = session | {
            "branch": selected, "branches": paths, "compaction": saved, "turns": turns,
            "evaluations": [
                self._show_evaluation(session_id, evaluation_id) for evaluation_id in evaluation_ids
            ],
        }
        shown["experiments"] = self.list_experiments(session_id=session_id)
        return shown
