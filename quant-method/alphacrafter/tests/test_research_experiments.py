"""Exercise experiment registry schema migration and pure domain helpers."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from alphax.factor_dsl import canonical_expression, render_expression
from alphax.research_experiments import (
    CHECKS,
    PLAN_STATUSES,
    RUN_STATUSES,
    SUPPORTED_HORIZONS,
    SUPPORTED_METRICS,
    build_experiment_checks,
    build_scope_snapshot,
    code_version_snapshot,
    dataset_fingerprint,
    migrate_experiments,
    primary_metric_projection,
    research_config_fingerprint,
    research_plan_fingerprint,
    validate_research_plan,
    verify_scope_snapshot,
)
from alphax.research_session import ResearchSessions


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot(path: Path) -> dict:
    return {"path": str(path.resolve()), "bytes": path.stat().st_size, "sha256": _sha256(path)}


CONTROL = {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 20}}
VARIANT = {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 5}}


class ResearchExperimentsTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.panel = self.root / "panel.csv"
        self.calendar = self.root / "calendar.csv"
        self.panel.write_text("date,ticker,return_5d\n2022-01-03,001,0.1\n", encoding="utf-8")
        self.calendar.write_text("date\n2022-01-03\n", encoding="utf-8")
        panel = _snapshot(self.panel)
        calendar = _snapshot(self.calendar)
        self.scope = {
            "market": "us",
            "universe": "S&P 500",
            "as_of": "2022-12-30",
            "windows": {"train": ["2016-01-04", "2019-12-31"]},
            "inputs": {"panel": panel, "calendar": calendar},
            "features": ["return_5d", "return_20d"],
            "data_version": panel["sha256"],
            "evaluation_policy_version": 1,
            "label_mode": "execution",
        }
        self.plan = {
            "hypothesis": "Smoothing the low volatility factor lowers turnover.",
            "market": "us",
            "universe": "S&P 500",
            "as_of": "2022-12-30",
            "train_start": "2016-01-04",
            "train_end": "2019-12-31",
            "validation": {"start": "2020-01-01", "end": "2021-12-31"},
            "prediction_horizons": ["1d", "5d"],
            "metrics": ["rank_ic", "rank_icir", "coverage", "turnover"],
            "primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "delta"},
            "control": deepcopy(CONTROL),
            "variant": deepcopy(VARIANT),
            "falsification_criteria": "5d delta rank IC <= 0 or coverage below threshold.",
            "notes": "Training-only diagnostic.",
        }

    def valid_revision(self, **overrides):
        validated = validate_research_plan(self.plan, self.scope)
        snapshot = build_scope_snapshot(self.scope)
        dataset_fp = dataset_fingerprint(self.scope)
        code_version = "a" * 40
        protocol = validated["protocol"]
        revision = {
            "experiment_id": "exp-12345678",
            "revision": 1,
            "hypothesis": self.plan["hypothesis"],
            "protocol": protocol,
            "scope_snapshot": snapshot,
            "dataset_fingerprint": dataset_fp,
            "code_version": code_version,
            "plan_fingerprint": research_plan_fingerprint(self.plan["hypothesis"], protocol),
            "config_fingerprint": research_config_fingerprint(
                protocol, snapshot, dataset_fp, code_version,
            ),
            "state": "approved",
        }
        revision.update(overrides)
        return revision

    def test_schema_migration_creates_tables_and_user_version_two(self):
        store = self.root / "store"
        sessions = ResearchSessions(store)
        db = sqlite3.connect(store / "sessions.sqlite3")
        try:
            tables = {
                row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            self.assertTrue({
                "sessions", "turns", "events", "evaluations", "branches",
                "turn_lineage", "context_checkpoints",
                "experiments", "experiment_plan_revisions", "experiment_evidence", "experiment_artifacts",
            } <= tables)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        finally:
            db.close()
        # Opening again is idempotent.
        again = ResearchSessions(store)
        db = sqlite3.connect(store / "sessions.sqlite3")
        try:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        finally:
            db.close()
        self.assertIsInstance(again, ResearchSessions)
        self.assertIsInstance(sessions, ResearchSessions)

    def test_migrate_experiments_rejects_newer_version(self):
        db = sqlite3.connect(":memory:")
        try:
            db.executescript(
                "CREATE TABLE sessions(id TEXT PRIMARY KEY); CREATE TABLE evaluations(session_id TEXT, id TEXT);"
            )
            db.execute("PRAGMA user_version = 3")
            with self.assertRaisesRegex(ValueError, "newer version"):
                migrate_experiments(db)
        finally:
            db.close()

    def test_v1_store_upgrades_without_losing_rows(self):
        store = self.root / "legacy-store"
        store.mkdir()
        db = sqlite3.connect(store / "sessions.sqlite3")
        try:
            db.executescript(
                """
                CREATE TABLE sessions(
                    id TEXT PRIMARY KEY, scope TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE turns(
                    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
                    request_id TEXT NOT NULL, prompt TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
                    messages TEXT, started_at TEXT NOT NULL, finished_at TEXT, UNIQUE(session_id, request_id)
                );
                CREATE TABLE events(
                    id INTEGER PRIMARY KEY, turn_id INTEGER NOT NULL REFERENCES turns(id),
                    kind TEXT NOT NULL, data TEXT NOT NULL
                );
                CREATE TABLE evaluations(
                    session_id TEXT NOT NULL REFERENCES sessions(id), id TEXT NOT NULL, pair TEXT NOT NULL,
                    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, reason TEXT,
                    PRIMARY KEY(session_id, id)
                );
                CREATE TABLE branches(
                    session_id TEXT NOT NULL REFERENCES sessions(id), id TEXT NOT NULL, name TEXT NOT NULL,
                    fork_turn_id INTEGER REFERENCES turns(id), source_branch_id TEXT, created_at TEXT NOT NULL,
                    PRIMARY KEY(session_id, id)
                );
                CREATE TABLE turn_lineage(
                    turn_id INTEGER PRIMARY KEY REFERENCES turns(id), session_id TEXT NOT NULL, branch_id TEXT NOT NULL,
                    parent_turn_id INTEGER REFERENCES turns(id)
                );
                CREATE TABLE context_checkpoints(
                    session_id TEXT NOT NULL REFERENCES sessions(id), through_turn_id INTEGER NOT NULL REFERENCES turns(id),
                    covered_turns INTEGER NOT NULL, context TEXT NOT NULL, created_at TEXT NOT NULL,
                    PRIMARY KEY(session_id, through_turn_id)
                );
                PRAGMA user_version = 1;
                """
            )
            scope = json.dumps({"market": "us", "universe": "legacy"})
            db.execute("INSERT INTO sessions VALUES (?,?,?,?)", ("session-1", scope, "{}", "2025-01-01T00:00:00+00:00"))
            db.execute("INSERT INTO branches VALUES (?,?,?,?,?,?)", ("session-1", "main", "main", None, None, "2025-01-01T00:00:00+00:00"))
            db.execute(
                "INSERT INTO turns VALUES (?,?,?,?,?,?,?,?,?)",
                (1, "session-1", "request-1", "Compare factors", "completed", None,
                 json.dumps([{"role": "assistant", "content": "Legacy answer"}]),
                 "2025-01-01T00:00:00+00:00", "2025-01-01T00:00:01+00:00"),
            )
            db.execute("INSERT INTO turn_lineage VALUES (?,?,?,?)", (1, "session-1", "main", None))
            db.execute("INSERT INTO evaluations VALUES (?,?,?,?,?,?)", (
                "session-1", "eval-1", json.dumps({"control": CONTROL, "variant": VARIANT}), "queued", 0, None,
            ))
            db.commit()
        finally:
            db.close()

        sessions = ResearchSessions(store)
        self.assertEqual(sessions.session("session-1")["scope"]["universe"], "legacy")
        self.assertEqual(sessions.branches("session-1")[0]["head_turn_id"], 1)
        shown = sessions.show("session-1")
        self.assertEqual(shown["turns"][0]["prompt"], "Compare factors")
        self.assertEqual(shown["evaluations"][0]["evaluation_id"], "eval-1")
        db = sqlite3.connect(store / "sessions.sqlite3")
        try:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM experiment_plan_revisions").fetchone()[0], 0,
            )
        finally:
            db.close()

    def test_constants_match_phase_one_contract(self):
        self.assertEqual(SUPPORTED_HORIZONS, ("1d", "5d"))
        self.assertEqual(SUPPORTED_METRICS, ("rank_ic", "rank_icir", "coverage", "turnover"))
        self.assertIn("approved", PLAN_STATUSES)
        self.assertIn("stale", PLAN_STATUSES)
        self.assertIn("idle", RUN_STATUSES)
        self.assertEqual(tuple(CHECKS), (
            "protocol_complete", "data_fingerprint", "date_split", "code_version",
            "evaluation_evidence", "revision_consistency", "lookahead_bias",
            "survivorship_bias", "out_of_sample_validation", "cost_and_sensitivity",
        ))

    def test_validate_research_plan_rejects_invalid_plans(self):
        cases = []
        missing = deepcopy(self.plan)
        missing.pop("hypothesis")
        cases.append(("missing hypothesis", missing))
        empty_hypothesis = deepcopy(self.plan) | {"hypothesis": "  "}
        cases.append(("empty hypothesis", empty_hypothesis))
        cases.append(("unsupported horizon", deepcopy(self.plan) | {"prediction_horizons": ["20d"]}))
        cases.append(("unsupported metric", deepcopy(self.plan) | {"metrics": ["sharpe"]}))
        cases.append(("equal pair", deepcopy(self.plan) | {"variant": deepcopy(self.plan["control"])}))
        cases.append(("scope universe", deepcopy(self.plan) | {"universe": "NASDAQ 100"}))
        cases.append(("scope train_end", deepcopy(self.plan) | {"train_end": "2019-12-30"}))
        cases.append(("scope as_of", deepcopy(self.plan) | {"as_of": "2023-01-03"}))
        cases.append((
            "overlapping validation",
            deepcopy(self.plan) | {"validation": {"start": "2019-12-31", "end": "2021-12-31"}},
        ))
        cases.append((
            "validation after as_of",
            deepcopy(self.plan) | {"validation": {"start": "2020-01-01", "end": "2023-01-03"}},
        ))
        cases.append((
            "validation reversed",
            deepcopy(self.plan) | {"validation": {"start": "2021-12-31", "end": "2020-01-01"}},
        ))
        cases.append((
            "primary metric unsupported",
            deepcopy(self.plan) | {"primary_metric": {"horizon": "5d", "metric": "sharpe", "role": "delta"}},
        ))
        cases.append((
            "primary metric role",
            deepcopy(self.plan) | {"primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "both"}},
        ))
        for label, plan in cases:
            with self.subTest(label=label), self.assertRaises(ValueError):
                validate_research_plan(plan, self.scope)

    def test_validate_research_plan_accepts_and_canonicalizes_valid_plan(self):
        plan = deepcopy(self.plan)
        plan["control"] = {"op": "negate", "input": deepcopy(CONTROL["input"]), "note": "discard me"}
        validated = validate_research_plan(plan, self.scope)
        canonical_control = canonical_expression(plan["control"])
        canonical_variant = canonical_expression(plan["variant"])
        self.assertEqual(validated["control"], canonical_control)
        self.assertEqual(validated["variant"], canonical_variant)
        self.assertEqual(validated["control_text"], render_expression(canonical_control))
        self.assertEqual(validated["variant_text"], render_expression(canonical_variant))
        protocol = validated["protocol"]
        self.assertEqual(protocol["primary_metric"], {"horizon": "5d", "metric": "rank_ic", "role": "delta"})
        self.assertEqual(protocol["validation"], {"start": "2020-01-01", "end": "2021-12-31"})
        self.assertEqual(protocol["prediction_horizons"], ["1d", "5d"])
        self.assertEqual(protocol["metrics"], ["rank_ic", "rank_icir", "coverage", "turnover"])
        self.assertEqual(protocol["control"], canonical_control)
        self.assertEqual(protocol["variant"], canonical_variant)
        self.assertEqual(protocol["control_text"], validated["control_text"])
        self.assertEqual(protocol["variant_text"], validated["variant_text"])
        self.assertEqual(protocol["market"], "us")
        self.assertEqual(protocol["train_start"], "2016-01-04")

        no_validation = deepcopy(self.plan) | {"validation": None}
        self.assertIsNone(validate_research_plan(no_validation, self.scope)["protocol"]["validation"])

        nested = {
            "hypothesis": self.plan["hypothesis"],
            "protocol": {key: value for key, value in self.plan.items()
                         if key not in ("hypothesis", "falsification_criteria")},
            "falsification_criteria": self.plan["falsification_criteria"],
            "notes": self.plan["notes"],
        }
        self.assertEqual(validate_research_plan(nested, self.scope)["protocol"], protocol)
        # Editing a previously validated/stored protocol may round-trip derived text fields.
        round_tripped = protocol | {"hypothesis": self.plan["hypothesis"]}
        self.assertEqual(validate_research_plan(round_tripped, self.scope)["protocol"], protocol)

    def test_plan_and_config_fingerprints_are_sensitive_and_stable(self):
        validated = validate_research_plan(self.plan, self.scope)
        protocol = validated["protocol"]
        snapshot = build_scope_snapshot(self.scope)
        dataset_fp = dataset_fingerprint(self.scope)
        code_version = "b" * 40

        base_plan_fp = research_plan_fingerprint(self.plan["hypothesis"], protocol)
        self.assertEqual(len(base_plan_fp), 64)
        self.assertNotEqual(
            base_plan_fp,
            research_plan_fingerprint("A different hypothesis", protocol),
        )
        falsification_protocol = protocol | {"falsification_criteria": "Different falsification."}
        self.assertNotEqual(
            base_plan_fp,
            research_plan_fingerprint(self.plan["hypothesis"], falsification_protocol),
        )
        reordered_protocol = {key: protocol[key] for key in reversed(list(protocol))}
        self.assertEqual(base_plan_fp, research_plan_fingerprint(self.plan["hypothesis"], reordered_protocol))

        base_config_fp = research_config_fingerprint(protocol, snapshot, dataset_fp, code_version)
        self.assertEqual(len(base_config_fp), 64)
        self.assertEqual(
            base_config_fp,
            research_config_fingerprint(
                {key: reordered_protocol[key] for key in reversed(list(reordered_protocol))},
                {key: snapshot[key] for key in reversed(list(snapshot))},
                dataset_fp,
                code_version,
            ),
        )
        mutations = {
            "expression": protocol | {"variant": canonical_expression(
                {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 7}}
            )},
            "metric": protocol | {"metrics": ["rank_ic", "coverage"]},
            "validation": protocol | {"validation": {"start": "2020-02-01", "end": "2021-12-31"}},
            "primary_metric": protocol | {"primary_metric": {"horizon": "1d", "metric": "rank_ic", "role": "delta"}},
        }
        for label, changed in mutations.items():
            with self.subTest(label=label):
                self.assertNotEqual(
                    base_config_fp,
                    research_config_fingerprint(changed, snapshot, dataset_fp, code_version),
                )
        self.assertNotEqual(
            base_config_fp,
            research_config_fingerprint(protocol, snapshot, dataset_fp, "c" * 40),
        )
        self.assertNotEqual(
            base_config_fp,
            research_config_fingerprint(protocol, snapshot, "different-dataset", code_version),
        )
        self.assertEqual(
            base_config_fp,
            research_config_fingerprint(protocol | {"notes": "changed", "falsification_criteria": "changed"},
                                        snapshot, dataset_fp, code_version),
        )

    def test_scope_snapshot_and_verification_detect_drift(self):
        snapshot = build_scope_snapshot(self.scope)
        self.assertEqual(snapshot["market"], "us")
        self.assertEqual(snapshot["universe"], "S&P 500")
        self.assertEqual(snapshot["as_of"], "2022-12-30")
        self.assertEqual(snapshot["train_start"], "2016-01-04")
        self.assertEqual(snapshot["train_end"], "2019-12-31")
        self.assertEqual(snapshot["data_version"], self.scope["data_version"])
        self.assertEqual(snapshot["inputs"]["panel"]["path"], str(self.panel.resolve()))
        self.assertEqual(snapshot["inputs"]["panel"]["sha256"], _sha256(self.panel))
        self.assertEqual(snapshot["inputs"]["calendar"]["sha256"], _sha256(self.calendar))
        self.assertRegex(snapshot["scope_sha256"], r"^[0-9a-f]{64}$")
        verify_scope_snapshot(snapshot)

        self.panel.write_text("date,ticker,return_5d\n2022-01-03,001,0.2\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Pinned panel fingerprint changed"):
            verify_scope_snapshot(snapshot)

        fresh = build_scope_snapshot(self.scope | {
            "inputs": {"panel": _snapshot(self.panel), "calendar": _snapshot(self.calendar)},
            "data_version": _sha256(self.panel),
        })
        verify_scope_snapshot(fresh)
        self.calendar.write_text("date\n2022-01-04\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Pinned calendar fingerprint changed"):
            verify_scope_snapshot(fresh)

    def test_dataset_fingerprint_uses_data_version_and_input_hashes(self):
        base = dataset_fingerprint(self.scope)
        self.assertEqual(len(base), 64)
        self.assertEqual(base, dataset_fingerprint({key: self.scope[key] for key in reversed(list(self.scope))}))
        changed_panel = deepcopy(self.scope)
        changed_panel["inputs"]["panel"]["sha256"] = "0" * 64
        self.assertNotEqual(base, dataset_fingerprint(changed_panel))
        changed_data_version = deepcopy(self.scope) | {"data_version": "1" * 64}
        self.assertNotEqual(base, dataset_fingerprint(changed_data_version))

    def test_code_version_snapshot_reports_clean_dirty_and_non_git(self):
        not_git = self.root / "plain"
        not_git.mkdir()
        self.assertIsNone(code_version_snapshot(not_git))

        repo = self.root / "repo"
        repo.mkdir()

        def git(*arguments):
            return subprocess.run(
                ["git", "-C", str(repo), *arguments],
                check=True, capture_output=True, text=True, timeout=10,
            ).stdout.strip()

        git("init")
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "config", "commit.gpgsign", "false")
        (repo / "tracked.py").write_text("VALUE = 1\n", encoding="utf-8")
        git("add", "tracked.py")
        git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "initial")
        commit = git("rev-parse", "HEAD")
        self.assertEqual(code_version_snapshot(repo), commit)

        (repo / "tracked.py").write_text("VALUE = 2\n", encoding="utf-8")
        dirty = code_version_snapshot(repo)
        self.assertRegex(dirty, rf"^{re.escape(commit)}\+dirty:[0-9a-f]{{64}}$")
        self.assertEqual(dirty, code_version_snapshot(repo))
        (repo / "untracked.py").write_text("EXTRA = 1\n", encoding="utf-8")
        dirty_with_untracked = code_version_snapshot(repo)
        self.assertRegex(dirty_with_untracked, rf"^{re.escape(commit)}\+dirty:[0-9a-f]{{64}}$")
        self.assertNotEqual(dirty, dirty_with_untracked)
        (repo / "untracked.py").write_text("EXTRA = 2\n", encoding="utf-8")
        self.assertNotEqual(dirty_with_untracked, code_version_snapshot(repo))
        (repo / "untracked.py").unlink()
        git("checkout", "--", "tracked.py")
        self.assertEqual(code_version_snapshot(repo), commit)

    def test_build_experiment_checks_states_and_evidence(self):
        revision = self.valid_revision()
        experiment = {
            "id": "exp-12345678",
            "active_revision": 1,
            "plan_status": "approved",
            "run_status": "idle",
            "code_version": revision["code_version"],
            "dataset_fingerprint": revision["dataset_fingerprint"],
            "config_fingerprint": revision["config_fingerprint"],
        }
        checks = build_experiment_checks(experiment, revision, [])
        self.assertEqual([check["name"] for check in checks], list(CHECKS))
        by_name = {check["name"]: check for check in checks}
        self.assertEqual(by_name["protocol_complete"]["state"], "checked")
        self.assertEqual(by_name["data_fingerprint"]["state"], "checked")
        self.assertEqual(by_name["date_split"]["state"], "checked")
        self.assertEqual(by_name["code_version"]["state"], "checked")
        self.assertEqual(by_name["evaluation_evidence"]["state"], "pending")
        self.assertEqual(by_name["revision_consistency"]["state"], "checked")
        self.assertEqual(by_name["lookahead_bias"]["state"], "unverified")
        self.assertEqual(by_name["survivorship_bias"]["state"], "unverified")
        self.assertEqual(by_name["out_of_sample_validation"]["state"], "pending")
        self.assertEqual(by_name["cost_and_sensitivity"]["state"], "pending")
        for check in checks:
            self.assertIn(check["state"], ("checked", "warning", "failed", "pending", "unverified"))
            self.assertIn("evidence", check)
            self.assertIsNotNone(check["evidence"])

        no_code = build_experiment_checks(
            experiment | {"code_version": None},
            revision | {"code_version": None},
            [],
        )
        self.assertEqual({c["name"]: c for c in no_code}["code_version"]["state"], "warning")

        old_history = build_experiment_checks(experiment, revision, [], revision_history_has_evidence=True)
        self.assertEqual({c["name"]: c for c in old_history}["revision_consistency"]["state"], "warning")

        evidence = [{
            "experiment_id": "exp-12345678",
            "plan_revision": 1,
            "plan_fingerprint": revision["plan_fingerprint"],
            "config_fingerprint": revision["config_fingerprint"],
            "session_id": "session-1",
            "evaluation_id": "eval-1",
            "evidence_kind": "paired_training_diagnostic",
            "status": "completed",
            "result": {"horizons": {}},
        }]
        with_evidence = build_experiment_checks(experiment, revision, evidence)
        by_name = {check["name"]: check for check in with_evidence}
        self.assertEqual(by_name["evaluation_evidence"]["state"], "checked")
        self.assertEqual(by_name["revision_consistency"]["state"], "checked")
        self.assertEqual(by_name["evaluation_evidence"]["evidence"]["evaluation_ids"], ["eval-1"])

        mismatched = build_experiment_checks(
            experiment, revision, [evidence[0] | {"config_fingerprint": "f" * 64}],
        )
        self.assertEqual({c["name"]: c for c in mismatched}["revision_consistency"]["state"], "warning")

        old_revision_row = evidence[0] | {"plan_revision": 0, "evaluation_id": "eval-old"}
        old_detected = build_experiment_checks(experiment, revision, [evidence[0], old_revision_row])
        self.assertEqual({c["name"]: c for c in old_detected}["revision_consistency"]["state"], "warning")
        self.assertEqual({c["name"]: c for c in old_detected}["evaluation_evidence"]["state"], "checked")

        incomplete = build_experiment_checks(
            experiment, revision | {"protocol": revision["protocol"] | {"metrics": []}}, [],
        )
        self.assertEqual({c["name"]: c for c in incomplete}["protocol_complete"]["state"], "failed")

    def test_primary_metric_projection_extracts_role_and_metric(self):
        protocol = {"primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "delta"}}
        result = {
            "horizons": {
                "1d": {
                    "control": {"rank_ic": 0.01},
                    "variant": {"rank_ic": 0.02},
                    "variant_minus_control": {"rank_ic": 0.01},
                },
                "5d": {
                    "control": {"rank_ic": 0.01, "rank_icir": 0.5, "turnover": 0.2},
                    "variant": {"rank_ic": 0.041, "rank_icir": 0.8, "turnover": 0.3},
                    "variant_minus_control": {"rank_ic": 0.031, "rank_icir": 0.3, "turnover": 0.1},
                    "native_coverage": {"control": 0.99, "variant": 0.98},
                },
            },
        }
        projection = primary_metric_projection(protocol, [result])
        self.assertAlmostEqual(projection["value"], 0.031)
        self.assertEqual(projection["text"], "+0.0310")
        self.assertEqual(projection["label"], "5d Δ Rank IC")

        summary = primary_metric_projection(protocol, [{"status": "completed", "result": result}])
        self.assertEqual(summary, projection)

        variant_protocol = {"primary_metric": {"horizon": "5d", "metric": "rank_icir", "role": "variant"}}
        variant_projection = primary_metric_projection(variant_protocol, [result])
        self.assertAlmostEqual(variant_projection["value"], 0.8)
        self.assertEqual(variant_projection["text"], "0.80")

        coverage_protocol = {"primary_metric": {"horizon": "5d", "metric": "coverage", "role": "delta"}}
        coverage_projection = primary_metric_projection(coverage_protocol, [result])
        self.assertAlmostEqual(coverage_projection["value"], -0.01)
        self.assertEqual(coverage_projection["text"], "-1.0%")

        self.assertIsNone(primary_metric_projection(protocol, []))
        self.assertIsNone(primary_metric_projection(protocol, [{"status": "failed", "result": result}]))
        self.assertIsNone(primary_metric_projection(protocol, [{"horizons": {"1d": result["horizons"]["1d"]}}]))
        no_value = {
            "horizons": {"5d": {"control": {}, "variant": {}, "variant_minus_control": {"rank_ic": None}}},
        }
        none_projection = primary_metric_projection(protocol, [no_value])
        self.assertIsNone(none_projection["value"])
        self.assertEqual(none_projection["text"], "—")


if __name__ == "__main__":
    unittest.main()
