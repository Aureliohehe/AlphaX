"""Experiment registry schema and pure experiment-domain helpers."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
import hashlib
import json
import math
from numbers import Real
import os
from pathlib import Path
import re
import sqlite3
import subprocess

from .factor_dsl import canonical_expression, render_expression
from .holdout_firewall import SCHEMA as HOLDOUT_SCHEMA
from .research_knowledge import SCHEMA as KNOWLEDGE_SCHEMA, backfill_knowledge


EXPERIMENT_SCHEMA_VERSION = 8

PLAN_STATUSES = ("awaiting_confirmation", "approved", "rejected", "superseded", "stale")
RUN_STATUSES = ("idle", "queued", "running", "completed", "failed", "cancelled")
SUPPORTED_HORIZONS = ("1d", "5d")
SUPPORTED_METRICS = ("rank_ic", "rank_icir", "coverage", "turnover")
PRIMARY_METRIC_ROLES = ("control", "variant", "delta")
CHECK_STATES = ("checked", "warning", "failed", "pending", "unverified")
CHECKS = (
    "protocol_complete",
    "data_fingerprint",
    "date_split",
    "code_version",
    "evaluation_evidence",
    "revision_consistency",
    "lookahead_bias",
    "survivorship_bias",
    "out_of_sample_validation",
    "cost_and_sensitivity",
)

_PROTOCOL_FIELDS = (
    "market",
    "universe",
    "as_of",
    "train_start",
    "train_end",
    "validation",
    "prediction_horizons",
    "metrics",
    "primary_metric",
    "control",
    "variant",
    "falsification_criteria",
    "notes",
)

_EXPERIMENT_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS experiments(
        id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        parent_experiment_id TEXT REFERENCES experiments(id),
        source_session_id TEXT REFERENCES sessions(id),
        source_branch_id TEXT,
        source_turn_id INTEGER,
        title TEXT NOT NULL,
        plan_status TEXT NOT NULL,
        run_status TEXT NOT NULL,
        active_revision INTEGER NOT NULL DEFAULT 1,
        active_plan_id TEXT,
        config_fingerprint TEXT,
        dataset_fingerprint TEXT,
        code_version TEXT,
        evaluation_config_json TEXT NOT NULL,
        created_by TEXT NOT NULL DEFAULT 'local_user'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS experiment_plan_revisions(
        experiment_id TEXT NOT NULL REFERENCES experiments(id),
        revision INTEGER NOT NULL,
        plan_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        state TEXT NOT NULL,
        plan_fingerprint TEXT NOT NULL,
        hypothesis TEXT NOT NULL,
        protocol_json TEXT NOT NULL,
        scope_snapshot_json TEXT NOT NULL,
        dataset_fingerprint TEXT NOT NULL,
        code_version TEXT,
        config_fingerprint TEXT NOT NULL,
        created_from TEXT NOT NULL,
        approved_at TEXT,
        notes TEXT,
        PRIMARY KEY(experiment_id, revision)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS experiment_evidence(
        experiment_id TEXT NOT NULL REFERENCES experiments(id),
        plan_revision INTEGER NOT NULL,
        plan_fingerprint TEXT NOT NULL,
        config_fingerprint TEXT NOT NULL,
        session_id TEXT NOT NULL REFERENCES sessions(id),
        evaluation_id TEXT NOT NULL,
        evidence_kind TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(experiment_id, plan_revision, session_id, evaluation_id),
        FOREIGN KEY(experiment_id, plan_revision)
            REFERENCES experiment_plan_revisions(experiment_id, revision),
        FOREIGN KEY(session_id, evaluation_id) REFERENCES evaluations(session_id, id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS experiment_artifacts(
        experiment_id TEXT NOT NULL REFERENCES experiments(id),
        artifact_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        path TEXT NOT NULL,
        sha256 TEXT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(experiment_id, artifact_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidate_validations(
        id TEXT PRIMARY KEY,
        experiment_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        lineage_id TEXT NOT NULL,
        candidate_hash TEXT NOT NULL,
        market TEXT NOT NULL,
        universe TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        protocol_json TEXT NOT NULL,
        frozen_at TEXT NOT NULL,
        report_sha256 TEXT,
        verdict TEXT CHECK(verdict IN ('passed', 'rejected', 'insufficient_evidence')),
        promoted_at TEXT,
        UNIQUE(experiment_id, revision),
        CHECK((report_sha256 IS NULL) = (verdict IS NULL)),
        CHECK(promoted_at IS NULL OR (verdict IS NOT NULL AND verdict = 'passed')),
        FOREIGN KEY(experiment_id, revision)
            REFERENCES experiment_plan_revisions(experiment_id, revision)
    )
    """,
    """CREATE UNIQUE INDEX IF NOT EXISTS promoted_candidate_identity
       ON candidate_validations(market, universe, candidate_hash) WHERE promoted_at IS NOT NULL""",
    """
    CREATE TABLE IF NOT EXISTS validation_families(
        id TEXT PRIMARY KEY,
        protocol_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS validation_family_members(
        validation_id TEXT PRIMARY KEY REFERENCES candidate_validations(id),
        family_id TEXT NOT NULL REFERENCES validation_families(id)
    )
    """,
    HOLDOUT_SCHEMA,
    """
    CREATE TABLE IF NOT EXISTS bench_windows(
        id TEXT PRIMARY KEY, market TEXT NOT NULL, universe TEXT NOT NULL,
        panel_sha256 TEXT NOT NULL, window_start TEXT NOT NULL, window_end TEXT NOT NULL
    )
    """,
    *KNOWLEDGE_SCHEMA,
    """
    CREATE TABLE IF NOT EXISTS factor_pool_runs(
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(id),
        market TEXT NOT NULL,
        universe TEXT NOT NULL,
        panel_sha256 TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        manifest_json TEXT NOT NULL,
        registered_at TEXT NOT NULL,
        started_at TEXT,
        report_json TEXT,
        report_sha256 TEXT,
        CHECK((report_json IS NULL) = (report_sha256 IS NULL))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS factor_search_runs(
        id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL REFERENCES sessions(id),
        market TEXT NOT NULL,
        universe TEXT NOT NULL,
        panel_sha256 TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        manifest_json TEXT NOT NULL,
        registered_at TEXT NOT NULL,
        started_at TEXT,
        status TEXT NOT NULL DEFAULT 'registered' CHECK(status IN ('registered','running','interrupted','completed')),
        report_json TEXT,
        report_sha256 TEXT,
        CHECK((report_json IS NULL) = (report_sha256 IS NULL))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS factor_search_attempts(
        run_id TEXT NOT NULL REFERENCES factor_search_runs(id),
        slot INTEGER NOT NULL,
        payload_json TEXT NOT NULL,
        PRIMARY KEY(run_id,slot)
    )
    """,
    "CREATE INDEX IF NOT EXISTS experiment_evidence_revision "
    "ON experiment_evidence(experiment_id, plan_revision)",
)

_METRIC_FORMATS = {
    "rank_ic": ("Rank IC", 4, "number"),
    "rank_icir": ("ICIR", 2, "number"),
    "coverage": ("Coverage", 1, "ratio"),
    "turnover": ("Turnover", 1, "ratio"),
}


def migrate_experiments(db: sqlite3.Connection) -> None:
    """Create experiment registry tables and advance the schema version."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > EXPERIMENT_SCHEMA_VERSION:
        raise ValueError("Research session database was created by a newer version")
    for statement in _EXPERIMENT_TABLES:
        db.execute(statement)
    if version < 5:
        backfill_knowledge(db)
    if version < EXPERIMENT_SCHEMA_VERSION:
        db.execute(f"PRAGMA user_version = {EXPERIMENT_SCHEMA_VERSION}")


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def _canonical_sha256(payload: object) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _required_text(mapping: dict, key: str, label: str | None = None) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Scope is missing required field: {label or key}")
    return value.strip()


def _parse_iso_date(value: object, label: str) -> date:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be an ISO date string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO date string") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{label} must be an ISO date string")
    return parsed


def _scope_train_window(scope: dict) -> tuple[str, str]:
    windows = scope.get("windows")
    if isinstance(windows, dict) and isinstance(windows.get("train"), (list, tuple)):
        train = windows["train"]
        if len(train) == 2:
            start = _parse_iso_date(train[0], "scope train_start")
            end = _parse_iso_date(train[1], "scope train_end")
            return start.isoformat(), end.isoformat()
    start = _parse_iso_date(scope.get("train_start"), "scope train_start")
    end = _parse_iso_date(scope.get("train_end"), "scope train_end")
    return start.isoformat(), end.isoformat()


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalized_inputs(scope: dict, *, required: bool = True) -> dict:
    raw = scope.get("inputs")
    if not isinstance(raw, dict):
        if required:
            raise ValueError("Scope is missing pinned inputs")
        return {}
    inputs = {}
    names = sorted(raw)
    if required:
        for required_name in ("panel", "calendar"):
            if required_name not in raw:
                raise ValueError(f"Scope is missing pinned {required_name} input")
    for name in names:
        entry = raw[name]
        if not isinstance(entry, dict):
            raise ValueError(f"Scope input {name} must be an object with path and sha256")
        path = entry.get("path")
        sha256 = entry.get("sha256")
        byte_count = entry.get("bytes")
        if not isinstance(path, str) or not path:
            raise ValueError(f"Scope input {name} is missing a path")
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError(f"Scope input {name} is missing a SHA-256 fingerprint")
        if byte_count is not None and (
            isinstance(byte_count, bool) or not isinstance(byte_count, int) or byte_count < 0
        ):
            raise ValueError(f"Scope input {name} has an invalid byte count")
        inputs[name] = {"path": path, "bytes": byte_count, "sha256": sha256}
    return inputs


def build_scope_snapshot(scope: dict) -> dict:
    """Freeze the pinned scope fields and input file fingerprints for a plan revision."""
    if not isinstance(scope, dict):
        raise ValueError("Scope must be a JSON object")
    market = _required_text(scope, "market")
    universe = _required_text(scope, "universe")
    as_of = _parse_iso_date(scope.get("as_of"), "scope as_of").isoformat()
    train_start, train_end = _scope_train_window(scope)
    inputs = _normalized_inputs(scope)
    features = scope.get("features")
    if features is not None and (
        not isinstance(features, list) or not all(isinstance(item, str) for item in features)
    ):
        raise ValueError("Scope features must be a list of strings")
    snapshot = {
        "market": market,
        "universe": universe,
        "as_of": as_of,
        "train_start": train_start,
        "train_end": train_end,
        "windows": {"train": [train_start, train_end]},
        "inputs": inputs,
        "features": list(features) if features is not None else [],
        "data_version": scope.get("data_version"),
        "evaluation_policy_version": scope.get("evaluation_policy_version"),
        "target_sources": scope.get("target_sources"),
        "label_end_source": scope.get("label_end_source"),
        "label_mode": scope.get("label_mode"),
        "memory_db": scope.get("memory_db"),
    }
    snapshot["scope_sha256"] = _canonical_sha256(snapshot)
    return snapshot


def verify_scope_snapshot(snapshot: dict) -> None:
    """Re-hash all pinned data files and raise an actionable error on drift."""
    if not isinstance(snapshot, dict):
        raise ValueError("Scope snapshot must be a JSON object")
    inputs = snapshot.get("inputs")
    if not isinstance(inputs, dict):
        raise ValueError("Scope snapshot is missing pinned inputs")
    for name in sorted({"panel", "calendar"} | inputs.keys()):
        expected = inputs.get(name)
        if not isinstance(expected, dict):
            raise ValueError(f"Pinned {name} fingerprint missing from scope snapshot")
        path_value = expected.get("path")
        if not isinstance(path_value, str) or not path_value:
            raise ValueError(f"Pinned {name} fingerprint changed: scope snapshot has no path")
        path = Path(path_value)
        try:
            actual_sha256 = _hash_file(path)
            actual_bytes = path.stat().st_size
        except OSError as error:
            raise ValueError(
                f"Pinned {name} fingerprint changed since scope snapshot: cannot read {path_value}"
            ) from error
        if actual_sha256 != expected.get("sha256"):
            raise ValueError(f"Pinned {name} fingerprint changed since scope snapshot: {path_value}")
        expected_bytes = expected.get("bytes")
        if expected_bytes is not None and actual_bytes != expected_bytes:
            raise ValueError(f"Pinned {name} fingerprint changed since scope snapshot: {path_value}")


def dataset_fingerprint(scope: dict) -> str:
    """Return the canonical SHA-256 of data_version plus all pinned input hashes."""
    if not isinstance(scope, dict):
        raise ValueError("Scope must be a JSON object")
    raw_inputs = scope.get("inputs")
    inputs = raw_inputs if isinstance(raw_inputs, dict) else {}
    hashes = {}
    for name in sorted({"panel", "calendar"} | inputs.keys()):
        entry = inputs.get(name)
        sha256 = entry.get("sha256") if isinstance(entry, dict) else None
        hashes[name] = sha256 if isinstance(sha256, str) else None
    return _canonical_sha256({"data_version": scope.get("data_version"), "inputs": hashes})


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _normalize_snapshot_path(value: Path | str) -> Path:
    return Path(os.path.normpath(os.path.abspath(os.fspath(value))))


def code_version_snapshot(
    repo_root: Path | None = None,
    *,
    exclude_paths: Iterable[Path | str] = (),
) -> str | None:
    """Return the git commit, or commit+dirty:<hash> when tracked/untracked changes exist."""
    root = Path(repo_root) if repo_root is not None else _default_repo_root()
    if not (root / ".git").exists():
        return None
    try:
        commit = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            check=True, capture_output=True, text=True, timeout=5,
        ).stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
            return None
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
            check=True, capture_output=True, timeout=5,
        ).stdout
        if not status:
            return commit
        root_abs = _normalize_snapshot_path(root)
        excluded = tuple(
            _normalize_snapshot_path(
                Path(value) if Path(value).is_absolute() else root_abs / value
            )
            for value in exclude_paths
        )

        def is_excluded(path: Path) -> bool:
            for excluded_path in excluded:
                if path == excluded_path or excluded_path in path.parents:
                    return True
                if path in excluded_path.parents and path.is_dir():
                    return True
            return False

        status_entries = [entry for entry in status.split(b"\0") if entry]
        untracked_paths = sorted(
            entry[3:].decode("utf-8", "surrogateescape")
            for entry in status_entries
            if entry.startswith(b"?? ")
        )
        if excluded:
            untracked_paths = [
                relative for relative in untracked_paths
                if not is_excluded(_normalize_snapshot_path(root_abs / relative))
            ]
        if (not untracked_paths
                and not any(not entry.startswith(b"?? ") for entry in status_entries)):
            return commit
        diff = subprocess.run(
            ["git", "-C", str(root), "diff", "--binary", "HEAD"],
            check=True, capture_output=True, timeout=5,
        ).stdout
        digest = hashlib.sha256()
        digest.update(b"diff\0")
        digest.update(diff)
        for relative in untracked_paths:
            digest.update(b"\0untracked\0")
            digest.update(relative.encode("utf-8", "surrogateescape"))
            path = root / relative
            if path.is_symlink():
                digest.update(b"\0symlink\0")
                digest.update(os.readlink(path).encode("utf-8", "surrogateescape"))
            elif path.is_file():
                digest.update(b"\0file\0")
                with path.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
            else:
                digest.update(b"\0other\0")
        return f"{commit}+dirty:{digest.hexdigest()}"
    except (OSError, subprocess.SubprocessError):
        return None


_DERIVED_PLAN_FIELDS = ("control_text", "variant_text")


def _plan_sources(plan: object) -> tuple[str, dict]:
    if not isinstance(plan, dict):
        raise ValueError("Research plan must be a JSON object")
    allowed = {"hypothesis", "title", "protocol", *_PROTOCOL_FIELDS, *_DERIVED_PLAN_FIELDS}
    unknown = sorted(set(plan) - allowed)
    if unknown:
        raise ValueError(f"Unsupported research plan field: {unknown[0]}")
    source = {key: value for key, value in plan.items() if key != "protocol"}
    if "protocol" in plan:
        nested = plan["protocol"]
        if not isinstance(nested, dict):
            raise ValueError("Research plan protocol must be a JSON object")
        nested_unknown = sorted(
            set(nested) - {"hypothesis", *_PROTOCOL_FIELDS, *_DERIVED_PLAN_FIELDS}
        )
        if nested_unknown:
            raise ValueError(f"Unsupported research protocol field: {nested_unknown[0]}")
        source = dict(nested)
        for key in (*_PROTOCOL_FIELDS, "hypothesis"):
            if key not in source and key in plan:
                source[key] = plan[key]
    hypothesis = source.get("hypothesis")
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        raise ValueError("Research plan requires a non-empty hypothesis")
    if any(key not in source for key in (
        "market", "universe", "as_of", "train_start", "train_end",
        "prediction_horizons", "metrics", "primary_metric",
        "control", "variant", "falsification_criteria",
    )):
        missing = next(
            key for key in (
                "market", "universe", "as_of", "train_start", "train_end",
                "prediction_horizons", "metrics", "primary_metric",
                "control", "variant", "falsification_criteria",
            ) if key not in source
        )
        raise ValueError(f"Research plan is missing required field: {missing}")
    return hypothesis.strip(), source


def _canonical_plan_expression(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"Research plan {label} must be an expression object")
    if set(value) == {"expression"}:
        inner = value["expression"]
        if not isinstance(inner, dict):
            raise ValueError(f"Research plan {label} must use the expression AST object format")
        value = inner
    try:
        return canonical_expression(value)
    except ValueError as error:
        raise ValueError(f"Invalid {label} expression: {error}") from error


def _choice_list(value: object, name: str, supported: tuple[str, ...]) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"Research plan {name} must be a non-empty list")
    if any(not isinstance(item, str) for item in value):
        raise ValueError(f"Research plan {name} must contain strings")
    unknown = [item for item in value if item not in supported]
    if unknown:
        raise ValueError(f"Unsupported {name}: {unknown[0]}")
    if len(set(value)) != len(value):
        raise ValueError(f"Research plan {name} contains duplicates")
    return [item for item in supported if item in value]


def validate_research_plan(plan: dict, scope: dict) -> dict:
    """Validate a research plan against the pinned session scope and return canonical form."""
    hypothesis, source = _plan_sources(plan)
    if not isinstance(scope, dict):
        raise ValueError("Scope must be a JSON object")

    scope_market = _required_text(scope, "market")
    scope_universe = _required_text(scope, "universe")
    scope_as_of = _parse_iso_date(scope.get("as_of"), "scope as_of").isoformat()
    scope_train_start, scope_train_end = _scope_train_window(scope)

    market_value = source.get("market")
    if not isinstance(market_value, str) or not market_value.strip():
        raise ValueError("Research plan requires market")
    universe_value = source.get("universe")
    if not isinstance(universe_value, str) or not universe_value.strip():
        raise ValueError("Research plan requires universe")
    as_of_value = source.get("as_of")
    if not isinstance(as_of_value, str) or not as_of_value.strip():
        raise ValueError("Research plan requires as_of")
    train_start_value = source.get("train_start")
    if not isinstance(train_start_value, str) or not train_start_value.strip():
        raise ValueError("Research plan requires train_start")
    train_end_value = source.get("train_end")
    if not isinstance(train_end_value, str) or not train_end_value.strip():
        raise ValueError("Research plan requires train_end")

    market = market_value.strip()
    universe = universe_value.strip()
    as_of = _parse_iso_date(as_of_value.strip(), "as_of").isoformat()
    train_start = _parse_iso_date(train_start_value.strip(), "train_start").isoformat()
    train_end = _parse_iso_date(train_end_value.strip(), "train_end").isoformat()

    if market != scope_market:
        raise ValueError("Research plan market does not match pinned session scope")
    if universe != scope_universe:
        raise ValueError("Research plan universe does not match pinned session scope")
    if as_of != scope_as_of:
        raise ValueError("Research plan as_of does not match pinned session scope")
    if train_start != scope_train_start:
        raise ValueError("Research plan train_start does not match pinned session scope")
    if train_end != scope_train_end:
        raise ValueError("Research plan train_end does not match pinned session scope")

    start_date = _parse_iso_date(train_start, "train_start")
    end_date = _parse_iso_date(train_end, "train_end")
    as_of_date = _parse_iso_date(as_of, "as_of")
    if not start_date <= end_date <= as_of_date:
        raise ValueError("Research plan must satisfy train_start <= train_end <= as_of")

    raw_validation = source.get("validation")
    validation = None
    if raw_validation is not None:
        if not isinstance(raw_validation, dict) or set(raw_validation) != {"start", "end"}:
            raise ValueError("Validation window must contain only start and end")
        validation_start = _parse_iso_date(raw_validation.get("start"), "validation start").isoformat()
        validation_end = _parse_iso_date(raw_validation.get("end"), "validation end").isoformat()
        validation_start_date = _parse_iso_date(validation_start, "validation start")
        validation_end_date = _parse_iso_date(validation_end, "validation end")
        if not end_date < validation_start_date:
            raise ValueError("Validation window must start after train_end")
        if not validation_start_date <= validation_end_date:
            raise ValueError("Validation window start must not be after end")
        if not validation_end_date <= as_of_date:
            raise ValueError("Validation window must end on or before as_of")
        validation = {"start": validation_start, "end": validation_end}

    horizons = _choice_list(source.get("prediction_horizons"), "prediction_horizons", SUPPORTED_HORIZONS)
    metrics = _choice_list(source.get("metrics"), "metrics", SUPPORTED_METRICS)

    raw_primary = source.get("primary_metric")
    if not isinstance(raw_primary, dict) or set(raw_primary) != {"horizon", "metric", "role"}:
        raise ValueError("primary_metric requires horizon, metric and role")
    primary_horizon = raw_primary.get("horizon")
    primary_metric = raw_primary.get("metric")
    primary_role = raw_primary.get("role")
    if not isinstance(primary_horizon, str) or primary_horizon not in SUPPORTED_HORIZONS:
        raise ValueError(f"Unsupported primary_metric horizon: {primary_horizon!r}")
    if primary_horizon not in horizons:
        raise ValueError("primary_metric horizon must be listed in prediction_horizons")
    if not isinstance(primary_metric, str) or primary_metric not in SUPPORTED_METRICS:
        raise ValueError(f"Unsupported primary_metric metric: {primary_metric!r}")
    if primary_metric not in metrics:
        raise ValueError("primary_metric metric must be listed in metrics")
    if not isinstance(primary_role, str) or primary_role not in PRIMARY_METRIC_ROLES:
        raise ValueError("primary_metric role must be control, variant or delta")
    primary_metric_spec = {"horizon": primary_horizon, "metric": primary_metric, "role": primary_role}

    control = _canonical_plan_expression(source.get("control"), "control")
    variant = _canonical_plan_expression(source.get("variant"), "variant")
    if control == variant:
        raise ValueError("Control and variant expressions must be different")
    control_text = render_expression(control)
    variant_text = render_expression(variant)

    falsification = source.get("falsification_criteria")
    if not isinstance(falsification, str) or not falsification.strip():
        raise ValueError("Research plan requires non-empty falsification_criteria")
    falsification = falsification.strip()
    notes_value = source.get("notes")
    if notes_value is not None and not isinstance(notes_value, str):
        raise ValueError("Research plan notes must be text or null")
    notes = notes_value.strip() or None if isinstance(notes_value, str) else None

    protocol = {
        "market": market,
        "universe": universe,
        "as_of": as_of,
        "train_start": train_start,
        "train_end": train_end,
        "validation": validation,
        "prediction_horizons": horizons,
        "metrics": metrics,
        "primary_metric": primary_metric_spec,
        "control": control,
        "control_text": control_text,
        "variant": variant,
        "variant_text": variant_text,
        "falsification_criteria": falsification,
        "notes": notes,
    }
    return {
        "control": control,
        "variant": variant,
        "control_text": control_text,
        "variant_text": variant_text,
        "protocol": protocol,
    }


def research_plan_fingerprint(hypothesis: str, protocol: dict) -> str:
    if not isinstance(hypothesis, str):
        raise ValueError("Hypothesis must be text")
    if not isinstance(protocol, dict):
        raise ValueError("Protocol must be a JSON object")
    return _canonical_sha256({"hypothesis": hypothesis, "protocol": protocol})


def _protocol_or_snapshot_value(protocol: dict, snapshot: dict, key: str):
    value = protocol.get(key)
    if value is not None:
        return value
    value = snapshot.get(key)
    if value is not None:
        return value
    if key in ("train_start", "train_end"):
        train = (snapshot.get("windows") or {}).get("train") if isinstance(snapshot.get("windows"), dict) else None
        if isinstance(train, (list, tuple)) and len(train) == 2:
            return train[0] if key == "train_start" else train[1]
    return None


def _canonical_or_raw_expression(expression: object) -> object:
    if expression is None:
        return None
    try:
        return canonical_expression(expression)
    except (TypeError, ValueError):
        return expression


def research_config_fingerprint(
    protocol: dict,
    scope_snapshot: dict,
    dataset_fp: str,
    code_version: str | None,
) -> str:
    """Return a reproducible SHA-256 over computation-relevant plan conditions."""
    if not isinstance(protocol, dict):
        raise ValueError("Protocol must be a JSON object")
    snapshot = scope_snapshot if isinstance(scope_snapshot, dict) else {}
    payload = {
        "market": _protocol_or_snapshot_value(protocol, snapshot, "market"),
        "universe": _protocol_or_snapshot_value(protocol, snapshot, "universe"),
        "as_of": _protocol_or_snapshot_value(protocol, snapshot, "as_of"),
        "train_start": _protocol_or_snapshot_value(protocol, snapshot, "train_start"),
        "train_end": _protocol_or_snapshot_value(protocol, snapshot, "train_end"),
        "validation": protocol.get("validation"),
        "control": _canonical_or_raw_expression(protocol.get("control")),
        "variant": _canonical_or_raw_expression(protocol.get("variant")),
        "prediction_horizons": protocol.get("prediction_horizons"),
        "metrics": protocol.get("metrics"),
        "primary_metric": protocol.get("primary_metric"),
        "evaluation_policy_version": _protocol_or_snapshot_value(
            protocol, snapshot, "evaluation_policy_version",
        ),
        "dataset_fingerprint": dataset_fp,
        "code_version": code_version,
    }
    return _canonical_sha256(payload)


def _mapping(value: object) -> dict:
    if isinstance(value, dict):
        return value
    if value is None:
        return {}
    try:
        return dict(value)
    except (TypeError, ValueError):
        return {}


def _maybe_json(value: object) -> object:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _protocol_from_revision(revision: dict) -> dict | None:
    protocol = revision.get("protocol")
    if not isinstance(protocol, dict):
        protocol = _maybe_json(revision.get("protocol_json"))
    return protocol if isinstance(protocol, dict) else None


def _snapshot_from_revision(revision: dict) -> dict | None:
    snapshot = revision.get("scope_snapshot")
    if not isinstance(snapshot, dict):
        snapshot = _maybe_json(revision.get("scope_snapshot_json"))
    return snapshot if isinstance(snapshot, dict) else None


def _protocol_shape_errors(protocol: dict | None, hypothesis: object) -> list[str]:
    if not isinstance(protocol, dict):
        return ["Research plan protocol is missing"]
    errors = []
    if not isinstance(hypothesis, str) or not hypothesis.strip():
        errors.append("Hypothesis is missing")
    for field in ("market", "universe", "as_of", "train_start", "train_end", "falsification_criteria"):
        value = protocol.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"Missing or invalid {field}")
    horizons = protocol.get("prediction_horizons")
    if not isinstance(horizons, list) or not horizons or any(
        not isinstance(item, str) or item not in SUPPORTED_HORIZONS for item in horizons
    ):
        errors.append("prediction_horizons must be a non-empty supported subset")
    metrics = protocol.get("metrics")
    if not isinstance(metrics, list) or not metrics or any(
        not isinstance(item, str) or item not in SUPPORTED_METRICS for item in metrics
    ):
        errors.append("metrics must be a non-empty supported subset")
    primary = protocol.get("primary_metric")
    if not isinstance(primary, dict) or set(primary) != {"horizon", "metric", "role"}:
        errors.append("primary_metric requires horizon, metric and role")
    else:
        if primary.get("horizon") not in SUPPORTED_HORIZONS:
            errors.append("primary_metric horizon is unsupported")
        if primary.get("metric") not in SUPPORTED_METRICS:
            errors.append("primary_metric metric is unsupported")
        if primary.get("role") not in PRIMARY_METRIC_ROLES:
            errors.append("primary_metric role is invalid")
    control = protocol.get("control")
    variant = protocol.get("variant")
    try:
        canonical_control = canonical_expression(control)
    except (TypeError, ValueError):
        canonical_control = None
        errors.append("control expression is invalid")
    try:
        canonical_variant = canonical_expression(variant)
    except (TypeError, ValueError):
        canonical_variant = None
        errors.append("variant expression is invalid")
    if canonical_control is not None and canonical_control == canonical_variant:
        errors.append("control and variant expressions must be different")
    return errors


def _date_split_errors(protocol: dict | None) -> list[str]:
    if not isinstance(protocol, dict):
        return ["Research plan protocol is missing"]
    try:
        as_of = _parse_iso_date(protocol.get("as_of"), "as_of")
        train_start = _parse_iso_date(protocol.get("train_start"), "train_start")
        train_end = _parse_iso_date(protocol.get("train_end"), "train_end")
    except ValueError as error:
        return [str(error)]
    if not train_start <= train_end <= as_of:
        return ["Training window must satisfy train_start <= train_end <= as_of"]
    validation = protocol.get("validation")
    if validation is not None:
        if not isinstance(validation, dict) or set(validation) != {"start", "end"}:
            return ["Validation window must contain only start and end"]
        try:
            validation_start = _parse_iso_date(validation.get("start"), "validation start")
            validation_end = _parse_iso_date(validation.get("end"), "validation end")
        except ValueError as error:
            return [str(error)]
        if not train_end < validation_start:
            return ["Validation window must start after train_end"]
        if not validation_start <= validation_end:
            return ["Validation window start must not be after end"]
        if not validation_end <= as_of:
            return ["Validation window must end on or before as_of"]
    return []


def _evidence_revision(item: dict) -> object:
    return item.get("plan_revision", item.get("revision"))


def _evidence_matches_revision(item: dict, active_revision: object) -> bool:
    revision_value = _evidence_revision(item)
    return revision_value is None or revision_value == active_revision


def _evidence_matches_fingerprints(item: dict, revision: dict) -> bool:
    for key in ("plan_fingerprint", "config_fingerprint"):
        expected = revision.get(key)
        if expected is not None and item.get(key) != expected:
            return False
    return True


def _evidence_completed(item: dict) -> bool:
    status = item.get("status", item.get("evaluation_status"))
    if status is not None:
        return status == "completed"
    result = item.get("result")
    return isinstance(result, dict) and bool(result)


def _check(name: str, state: str, detail: str, evidence: object) -> dict:
    return {"name": name, "state": state, "detail": detail, "evidence": evidence}


def build_experiment_checks(
    experiment: dict,
    revision: dict | None,
    evidence: list[dict],
    *,
    revision_history_has_evidence: bool = False,
    duplicate_of: str | None = None,
) -> list[dict]:
    """Compute deterministic Phase 1 mechanical guardrail checks."""
    experiment = _mapping(experiment)
    revision_mapping = _mapping(revision) if revision is not None else None
    evidence_rows = [_mapping(item) for item in (evidence or []) if item is not None]
    protocol = _protocol_from_revision(revision_mapping) if revision_mapping is not None else None
    snapshot = _snapshot_from_revision(revision_mapping) if revision_mapping is not None else None
    active_revision = experiment.get("active_revision")
    if revision_mapping is not None and isinstance(revision_mapping.get("revision"), int):
        active_revision = revision_mapping["revision"]
    checks = []

    shape_errors = _protocol_shape_errors(
        protocol, revision_mapping.get("hypothesis") if revision_mapping is not None else None,
    )
    if shape_errors:
        checks.append(_check(
            "protocol_complete", "failed", "; ".join(shape_errors),
            {
                "plan_revision": active_revision,
                "plan_fingerprint": revision_mapping.get("plan_fingerprint") if revision_mapping else None,
                **({"duplicate_of": duplicate_of} if duplicate_of else {}),
            },
        ))
    else:
        evidence_marker = {
            "plan_revision": active_revision,
            "plan_fingerprint": revision_mapping.get("plan_fingerprint"),
        }
        if duplicate_of:
            evidence_marker["duplicate_of"] = duplicate_of
        checks.append(_check(
            "protocol_complete", "checked",
            "Protocol fields, control/variant and primary metric are valid",
            evidence_marker,
        ))

    dataset_fp = revision_mapping.get("dataset_fingerprint") if revision_mapping else None
    if not isinstance(dataset_fp, str) or not dataset_fp:
        dataset_fp = experiment.get("dataset_fingerprint")
    if not isinstance(dataset_fp, str) or not dataset_fp:
        checks.append(_check(
            "data_fingerprint", "failed", "Dataset fingerprint is missing",
            {"dataset_fingerprint": None},
        ))
    elif isinstance(snapshot, dict):
        inputs = snapshot.get("inputs") if isinstance(snapshot.get("inputs"), dict) else {}
        complete_snapshot = (
            isinstance(snapshot.get("data_version"), str) and bool(snapshot.get("data_version"))
            and all(
                isinstance(inputs.get(name), dict) and inputs[name].get("sha256")
                for name in ("panel", "calendar")
            )
        )
        if not complete_snapshot:
            checks.append(_check(
                "data_fingerprint", "warning",
                "Scope snapshot is missing pinned panel/calendar fingerprints",
                {"dataset_fingerprint": dataset_fp},
            ))
        else:
            computed_dataset_fp = dataset_fingerprint(snapshot)
            if computed_dataset_fp != dataset_fp:
                checks.append(_check(
                    "data_fingerprint", "failed",
                    "Dataset fingerprint does not match the pinned scope snapshot",
                    {"dataset_fingerprint": dataset_fp, "expected": computed_dataset_fp},
                ))
            else:
                experiment_fp = experiment.get("dataset_fingerprint")
                if isinstance(experiment_fp, str) and experiment_fp and experiment_fp != dataset_fp:
                    checks.append(_check(
                        "data_fingerprint", "warning",
                        "Experiment dataset fingerprint differs from the active plan revision",
                        {
                            "dataset_fingerprint": dataset_fp,
                            "experiment_dataset_fingerprint": experiment_fp,
                            "scope_sha256": snapshot.get("scope_sha256"),
                        },
                    ))
                else:
                    checks.append(_check(
                        "data_fingerprint", "checked",
                        "Pinned panel/calendar fingerprints match the dataset fingerprint",
                        {
                            "dataset_fingerprint": dataset_fp,
                            "scope_sha256": snapshot.get("scope_sha256"),
                            "inputs": {name: inputs[name].get("sha256") for name in ("panel", "calendar")},
                        },
                    ))
    else:
        checks.append(_check(
            "data_fingerprint", "warning",
            "Scope snapshot is missing; pinned input files cannot be verified",
            {"dataset_fingerprint": dataset_fp},
        ))

    split_errors = _date_split_errors(protocol)
    if split_errors:
        checks.append(_check(
            "date_split", "failed", "; ".join(split_errors),
            {
                "train_start": protocol.get("train_start") if isinstance(protocol, dict) else None,
                "train_end": protocol.get("train_end") if isinstance(protocol, dict) else None,
                "as_of": protocol.get("as_of") if isinstance(protocol, dict) else None,
                "validation": protocol.get("validation") if isinstance(protocol, dict) else None,
            },
        ))
    else:
        checks.append(_check(
            "date_split", "checked",
            "Training and validation windows are ordered within the pinned as_of date",
            {
                "train_start": protocol["train_start"],
                "train_end": protocol["train_end"],
                "as_of": protocol["as_of"],
                "validation": protocol.get("validation"),
            },
        ))

    code_version = None
    if revision_mapping is not None:
        code_version = revision_mapping.get("code_version")
    else:
        code_version = experiment.get("code_version")
    if isinstance(code_version, str) and code_version.strip():
        checks.append(_check(
            "code_version", "checked", "Git code version is recorded",
            {"code_version": code_version},
        ))
    else:
        checks.append(_check(
            "code_version", "warning",
            "Code version is unavailable; git metadata could not be recorded",
            {"code_version": None},
        ))

    current_evidence = [
        item for item in evidence_rows
        if _evidence_matches_revision(item, active_revision)
    ]
    matching_evidence = (
        [item for item in current_evidence if _evidence_matches_fingerprints(item, revision_mapping)]
        if revision_mapping is not None else current_evidence
    )
    completed_evidence = [item for item in matching_evidence if _evidence_completed(item)]

    def evaluation_ids(rows: list[dict]) -> list[str]:
        return sorted({
            str(item.get("evaluation_id", item.get("id")))
            for item in rows
            if item.get("evaluation_id", item.get("id")) is not None
        })

    if completed_evidence:
        checks.append(_check(
            "evaluation_evidence", "checked",
            f"{len(completed_evidence)} completed evaluation evidence row(s) linked to the active revision",
            {"evaluation_ids": evaluation_ids(completed_evidence)},
        ))
    elif matching_evidence:
        checks.append(_check(
            "evaluation_evidence", "pending",
            "Evaluation evidence exists but none is completed",
            {"evaluation_ids": evaluation_ids(matching_evidence)},
        ))
    else:
        checks.append(_check(
            "evaluation_evidence", "pending",
            "No completed evaluation evidence matches the active plan revision fingerprints",
            {"evaluation_ids": []},
        ))

    history_detected = bool(revision_history_has_evidence) or any(
        item.get("plan_revision", item.get("revision")) is not None
        and item.get("plan_revision", item.get("revision")) != active_revision
        for item in evidence_rows
    )
    if revision_mapping is None:
        checks.append(_check(
            "revision_consistency", "warning",
            "No active plan revision is available to compare evidence fingerprints",
            {"plan_fingerprint": None, "config_fingerprint": None, "mismatched_evaluation_ids": []},
        ))
    else:
        mismatched = []
        expected_plan_fp = revision_mapping.get("plan_fingerprint")
        expected_config_fp = revision_mapping.get("config_fingerprint")
        for item in current_evidence:
            item_mismatch = False
            actual_plan_fp = item.get("plan_fingerprint")
            actual_config_fp = item.get("config_fingerprint")
            if (actual_plan_fp is not None and expected_plan_fp is not None
                    and actual_plan_fp != expected_plan_fp):
                item_mismatch = True
            if (actual_config_fp is not None and expected_config_fp is not None
                    and actual_config_fp != expected_config_fp):
                item_mismatch = True
            if item_mismatch:
                mismatched.extend(evaluation_ids([item]))
        if mismatched or history_detected:
            details = []
            if mismatched:
                details.append("Evidence fingerprints do not match the active plan revision")
            if history_detected:
                details.append("Evidence from older plan revisions exists and is excluded from current results")
            checks.append(_check(
                "revision_consistency", "warning", "; ".join(details),
                {
                    "plan_fingerprint": expected_plan_fp,
                    "config_fingerprint": expected_config_fp,
                    "mismatched_evaluation_ids": sorted(set(mismatched)),
                    "revision_history_has_evidence": history_detected,
                },
            ))
        else:
            checks.append(_check(
                "revision_consistency", "checked",
                "Current evidence fingerprints match the active plan revision",
                {
                    "plan_fingerprint": expected_plan_fp,
                    "config_fingerprint": expected_config_fp,
                    "mismatched_evaluation_ids": [],
                    "revision_history_has_evidence": False,
                },
            ))

    policy_version = snapshot.get("evaluation_policy_version") if isinstance(snapshot, dict) else None
    label_mode = snapshot.get("label_mode") if isinstance(snapshot, dict) else None
    checks.append(_check(
        "lookahead_bias", "unverified",
        "Phase 1 records policy/label metadata but cannot mechanically prove lookahead-bias safety",
        {
            "evaluation_policy_version": policy_version,
            "label_mode": label_mode,
            "document": "Policy/label metadata recorded; no Phase 1 point-in-time proof",
        },
    ))
    checks.append(_check(
        "survivorship_bias", "unverified",
        "No mechanical survivorship metadata is available in Phase 1",
        {"document": "No Phase 1 mechanical survivorship-bias evidence"},
    ))
    checks.append(_check(
        "out_of_sample_validation", "pending",
        "This check requires strategy-level holdout evidence. Candidate validation is recorded separately.",
        {
            "validation": protocol.get("validation") if isinstance(protocol, dict) else None,
            "document": "No strategy holdout evidence linked to this research plan",
        },
    ))
    checks.append(_check(
        "cost_and_sensitivity", "pending",
        "No execution cost or sensitivity evidence is available in Phase 1",
        {"document": "No Phase 1 execution cost/sensitivity evidence"},
    ))
    return checks


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _metric_value(block: dict, metric: str, role: str) -> float | None:
    if metric == "coverage":
        coverage = block.get("native_coverage")
        if isinstance(coverage, dict):
            if role == "delta":
                control = _finite_number(coverage.get("control"))
                variant = _finite_number(coverage.get("variant"))
                if control is not None and variant is not None:
                    return variant - control
            elif role in coverage:
                return _finite_number(coverage.get(role))
    if role == "delta":
        for key in ("variant_minus_control", "delta"):
            section = block.get(key)
            if isinstance(section, dict) and metric in section:
                return _finite_number(section.get(metric))
        return None
    section = block.get(role)
    if isinstance(section, dict):
        return _finite_number(section.get(metric))
    return None


def _format_metric(metric: str, value: float | None, signed: bool) -> str:
    if value is None:
        return "—"
    _name, digits, kind = _METRIC_FORMATS[metric]
    if kind == "ratio":
        scaled = value * 100
        sign = "+" if signed and scaled > 0 else ""
        return f"{sign}{scaled:.{digits}f}%"
    sign = "+" if signed and value > 0 else ""
    return f"{sign}{value:.{digits}f}"


def _metric_label(horizon: str, metric: str, role: str) -> str:
    name = _METRIC_FORMATS[metric][0]
    if role == "delta":
        return f"{horizon} Δ {name}"
    return f"{horizon} {'Control' if role == 'control' else 'Variant'} {name}"


def primary_metric_projection(protocol: dict, evaluation_results: list[dict]) -> dict | None:
    """Extract the declared primary metric from the latest completed evaluation result."""
    if not isinstance(protocol, dict) or not isinstance(evaluation_results, list):
        return None
    primary = protocol.get("primary_metric")
    if not isinstance(primary, dict):
        return None
    horizon = primary.get("horizon")
    metric = primary.get("metric")
    role = primary.get("role")
    if horizon not in SUPPORTED_HORIZONS or metric not in SUPPORTED_METRICS:
        return None
    if role not in PRIMARY_METRIC_ROLES:
        return None
    for item in evaluation_results:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        if status is not None and status != "completed":
            continue
        result = item.get("result") if "result" in item else item
        if not isinstance(result, dict):
            continue
        horizons = result.get("horizons")
        if not isinstance(horizons, dict):
            continue
        block = horizons.get(horizon)
        if not isinstance(block, dict):
            continue
        value = _metric_value(block, metric, role)
        return {
            "label": _metric_label(horizon, metric, role),
            "value": value,
            "text": _format_metric(metric, value, role == "delta"),
        }
    return None
