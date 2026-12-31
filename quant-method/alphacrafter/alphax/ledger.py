"""Shared, append-only index of experiment definitions, attempts and evidence."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from importlib.metadata import PackageNotFoundError, version
import sqlite3
from uuid import uuid4


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def source_version():
    root = Path(__file__).resolve().parents[2]
    files = [p for sub in ("alphacrafter", "machine-learn")
             for pattern in ("*.py", "alphax/*.py") for p in (root / sub).glob(pattern)]
    return digest({p.relative_to(root).as_posix(): file_hash(p) for p in files})


def runtime_versions(kind):
    packages = ["numpy", "pandas", "scipy"]
    if kind in ("qlib", "xgboost"):
        packages.append("pyqlib")
    if kind == "xgboost":
        packages.append("xgboost")
    result = {}
    for name in packages:
        try:
            result[name] = version(name)
        except PackageNotFoundError:
            result[name] = None
    return result


def now():
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ExperimentSpec:
    dataset_snapshot: dict
    evaluation_protocol: dict
    universe: object
    factor_expression: object
    model_config: object
    execution_config: object
    code_version: str
    random_seed: int | None

    def __post_init__(self):
        if not self.dataset_snapshot or not self.evaluation_protocol.get("kind") or not self.code_version:
            raise ValueError("Missing experiment snapshot, protocol kind or code version")
        object.__setattr__(self, "definition", encode(asdict(self)))

    @property
    def fingerprint(self):
        return hashlib.sha256(self.definition.encode()).hexdigest()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS specs(
 fingerprint TEXT PRIMARY KEY, definition TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(
 run_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL REFERENCES specs, kind TEXT NOT NULL,
 origin TEXT NOT NULL, started TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS attempts ON runs(fingerprint);
CREATE TABLE IF NOT EXISTS outcomes(
 run_id TEXT PRIMARY KEY REFERENCES runs, ended TEXT NOT NULL, status TEXT NOT NULL, error_type TEXT);
CREATE TABLE IF NOT EXISTS artifacts(
 run_id TEXT NOT NULL REFERENCES runs, path TEXT NOT NULL, sha256 TEXT NOT NULL,
 bytes INTEGER NOT NULL, PRIMARY KEY(run_id,path));
CREATE INDEX IF NOT EXISTS contents ON artifacts(sha256);
CREATE TABLE IF NOT EXISTS evidence(
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs, metric_scope TEXT NOT NULL,
 population TEXT NOT NULL, baseline TEXT, metrics TEXT NOT NULL, UNIQUE(run_id,metric_scope));
CREATE TABLE IF NOT EXISTS decisions(
 id TEXT PRIMARY KEY, evidence_id TEXT NOT NULL REFERENCES evidence, action TEXT NOT NULL,
 reason TEXT NOT NULL, created TEXT NOT NULL);
"""


def ledger_path():
    default = Path.home() / ".local/state/alphax/ledger.sqlite3"
    return Path(os.environ.get("ALPHAX_LEDGER") or default).expanduser().resolve()


@contextmanager
def database():
    path = ledger_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(_SCHEMA)
        for table in ("specs", "runs", "outcomes", "artifacts", "evidence", "decisions"):
            for operation in ("UPDATE", "DELETE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{table}_{operation}
                    BEFORE {operation} ON {table} BEGIN SELECT RAISE(ABORT,'immutable ledger'); END""")
        with db:
            yield db
    finally:
        db.close()


class Run:
    def __init__(self, spec):
        self.fingerprint = spec.fingerprint
        self.id = uuid4().hex
        self.files = {}
        self.records = []
        self.decisions = []

    def artifacts(self, paths):
        for path in paths:
            path = Path(path).resolve()
            self.files[str(path)] = (file_hash(path), path.stat().st_size)

    def evidence(self, scope, population, baseline, metrics):
        if not scope or not population or not metrics:
            raise ValueError("Evidence requires a metric scope, population and metrics")
        # Legacy reports use NaN for undefined IC and infinite ratios. Preserve
        # missingness without permitting non-finite values in experiment specs.
        metrics = json.loads(json.dumps(metrics), parse_constant=lambda _: None)
        identifier = uuid4().hex
        self.records.append((identifier, self.id, scope, encode(population),
                             encode(baseline) if baseline else None, encode(metrics)))
        return identifier

    def decide(self, evidence_id, action, reason):
        if not action or not reason or not any(r[0] == evidence_id and r[4] for r in self.records):
            raise ValueError("Decision requires supporting evidence, baseline and reason")
        self.decisions.append((uuid4().hex, evidence_id, action, reason, now()))

    def finish(self, status, error=None):
        with database() as db:
            db.executemany("INSERT INTO artifacts VALUES (?,?,?,?)",
                           [(self.id, path, *record) for path, record in self.files.items()])
            if status == "completed":
                db.executemany("INSERT INTO evidence VALUES (?,?,?,?,?,?)", self.records)
                db.executemany("INSERT INTO decisions VALUES (?,?,?,?,?)", self.decisions)
            db.execute("INSERT INTO outcomes VALUES (?,?,?,?)", (self.id, now(), status, error))


@contextmanager
def attempt(spec, origin):
    from .checkpoint import lock_run
    run = Run(spec)
    directory = _active_directory(run.id)
    ledger_path().parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory.mkdir(parents=True, mode=0o700)
    try:
        with lock_run(directory):
            spec_kind = json.loads(spec.definition)["evaluation_protocol"]["kind"]
            origin = dict(origin, packages=runtime_versions(spec_kind))
            with database() as db:
                db.execute("INSERT OR IGNORE INTO specs VALUES (?,?)", (spec.fingerprint, spec.definition))
                db.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (
                    run.id, spec.fingerprint, spec_kind, encode(origin), now()))
            try:
                yield run
                run.finish("completed")
            except BaseException as exc:
                run.finish("interrupted" if isinstance(exc, KeyboardInterrupt) else "failed", type(exc).__name__)
                raise
    finally:
        if directory.exists():
            directory.rmdir()


def _active_directory(run_id):
    path = ledger_path()
    return path.with_name(path.name + ".active") / run_id


def recover():
    """Close only attempts whose local process has demonstrably lost its lock."""
    from .checkpoint import lock_run, RunLockBusy
    recovered = []
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        pending = db.execute("SELECT run_id FROM runs EXCEPT SELECT run_id FROM outcomes").fetchall()
        for row in pending:
            identifier = row["run_id"]
            directory = _active_directory(identifier)
            try:
                with lock_run(directory):
                    db.execute("INSERT INTO outcomes VALUES (?,?,?,?)",
                               (identifier, now(), "interrupted", "LostProcess"))
                    recovered.append(identifier)
            except (FileNotFoundError, RunLockBusy):
                continue
    for identifier in recovered:
        _active_directory(identifier).rmdir()
    return recovered


def history(fingerprint=None):
    with database() as db:
        rows = [dict(row) for row in db.execute("""
            SELECT r.*,coalesce(o.status,'running') status,o.ended,o.error_type,
            (SELECT count(*) FROM evidence e WHERE e.run_id=r.run_id) evidence_count,
            (SELECT count(*) FROM evidence e WHERE e.run_id=r.run_id AND baseline IS NULL) missing_baselines
            FROM runs r LEFT JOIN outcomes o USING(run_id)
            WHERE ? IS NULL OR r.fingerprint=? ORDER BY r.rowid""", (fingerprint, fingerprint))]


    return [row | {"origin": json.loads(row["origin"])} for row in rows]


def record_promotion(validation_id, report_hash):
    # The native validation store alone authorizes promotion. Never bind a
    # historical decision to a different report or to a training diagnostic.
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""SELECT e.id FROM evidence e JOIN runs r USING(run_id)
            JOIN artifacts a USING(run_id) JOIN decisions d ON d.evidence_id=e.id
            WHERE r.kind='confirmation' AND e.metric_scope=? AND a.sha256=? AND d.action='passed'
            ORDER BY r.rowid DESC LIMIT 1""", (validation_id, report_hash)).fetchone()
        if row is None:
            return False
        db.execute("""INSERT OR IGNORE INTO decisions VALUES (?,?,?,?,?)""",
                   (digest(["promotion", row["id"]]), row["id"], "promoted",
                    "Authorized in the research registry after independent validation", now()))
        return True


def audit():
    with database() as db:
        return [dict(row) for row in db.execute("""
            SELECT kind, count(*) attempts, sum(o.status IS NULL) running,
            sum(CASE WHEN o.status='failed' THEN 1 ELSE 0 END) failed,
            sum(CASE WHEN o.status='interrupted' THEN 1 ELSE 0 END) interrupted,
            sum(CASE WHEN o.status='completed' THEN 1 ELSE 0 END) completed,
            sum(CASE WHEN o.status='completed' AND json_extract(origin,'$.sealed')=1 THEN 1 ELSE 0 END) sealed,
            sum(CASE WHEN o.status='completed' AND e.run_id IS NULL
                AND coalesce(json_extract(origin,'$.sealed'),0)=0 THEN 1 ELSE 0 END) without_evidence,
            sum(coalesce(e.missing,0)) evidence_without_baseline
            FROM runs LEFT JOIN outcomes o USING(run_id)
            LEFT JOIN (SELECT run_id,sum(baseline IS NULL) missing FROM evidence GROUP BY run_id) e USING(run_id)
            GROUP BY kind ORDER BY kind""")]


def show(run_id, verify=False):
    with database() as db:
        row = db.execute("""SELECT r.*,s.definition,coalesce(o.status,'running') status,o.ended,o.error_type
            FROM runs r JOIN specs s USING(fingerprint) LEFT JOIN outcomes o USING(run_id)
            WHERE run_id=?""", (run_id,)).fetchone()
        if not row:
            raise ValueError("Unknown ledger run")
        result = dict(row)
        for key in ("definition", "origin"):
            result[key] = json.loads(result[key])
        if digest(result["definition"]) != result["fingerprint"]:
            raise ValueError("Experiment fingerprint mismatch")
        result["input_matches"] = {
            key: [r["run_id"] for r in db.execute(
                "SELECT DISTINCT run_id FROM artifacts JOIN runs USING(run_id) WHERE sha256=? AND started<?",
                (value, result["started"]))]
            for key, value in result["definition"]["dataset_snapshot"].items() if isinstance(value, str)}
        for table in ("artifacts", "evidence"):
            result[table] = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE run_id=?", (run_id,))]
        for entry in result["evidence"]:
            for key in ("metrics", "population", "baseline"):
                if entry[key] is not None:
                    entry[key] = json.loads(entry[key])
            entry["decisions"] = [dict(r) for r in db.execute(
                "SELECT * FROM decisions WHERE evidence_id=?", (entry["id"],))]
    if verify:
        for item in result["artifacts"]:
            path = Path(item["path"])
            item["integrity"] = ("missing" if not path.is_file() else
                                 "ok" if file_hash(path) == item["sha256"] else "changed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("audit")
    commands.add_parser("recover")
    commands.add_parser("list").add_argument("--fingerprint")
    detail = commands.add_parser("show")
    detail.add_argument("run_id")
    detail.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.command == "recover":
        data = recover()
    elif args.command == "audit":
        data = audit()
    elif args.command == "list":
        data = history(args.fingerprint)
    else:
        data = show(args.run_id, args.verify)
    print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
