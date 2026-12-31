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
from unittest.mock import patch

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
from alphax.research_branches import MAIN_BRANCH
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

    def test_schema_migration_creates_tables_and_user_version_eight(self):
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
                "candidate_validations", "validation_families", "validation_family_members", "final_holdouts",
                "research_knowledge_links", "research_knowledge_publications", "research_knowledge_attempts",
                "factor_pool_runs", "factor_search_runs", "factor_search_attempts", "bench_windows",
            } <= tables)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 8)
        finally:
            db.close()
        # Opening again is idempotent.
        again = ResearchSessions(store)
        db = sqlite3.connect(store / "sessions.sqlite3")
        try:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 8)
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
            db.execute("PRAGMA user_version = 9")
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
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 8)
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

    def test_code_version_snapshot_excludes_untracked_store_paths(self):
        repo = self.root / "exclude-repo"
        repo.mkdir()

        def git(*arguments):
            return subprocess.run(
                ["git", "-C", str(repo), *arguments],
                check=True, capture_output=True, text=True, timeout=10,
            ).stdout.strip()

        git("init")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.com")
        git("config", "commit.gpgsign", "false")
        (repo / "tracked.py").write_text("VALUE = 1\n", encoding="utf-8")
        git("add", "tracked.py")
        git("commit", "-m", "initial")
        commit = git("rev-parse", "HEAD")

        store = repo / "research-local"
        nested = store / "sessions"
        nested.mkdir(parents=True)
        database = store / "sessions.sqlite3"
        database.write_bytes(b"first")
        artifact = nested / "result.json"
        artifact.write_text("{}\n", encoding="utf-8")

        self.assertEqual(
            code_version_snapshot(repo, exclude_paths=(store,)), commit,
        )
        database.write_bytes(b"second")
        artifact.write_text('{"metric": 1}\n', encoding="utf-8")
        self.assertEqual(
            code_version_snapshot(repo, exclude_paths=(store,)), commit,
        )

        single = repo / "scratch.tmp"
        single.write_text("temporary\n", encoding="utf-8")
        self.assertEqual(
            code_version_snapshot(repo, exclude_paths=(store, single)), commit,
        )

        untracked = repo / "untracked.py"
        untracked.write_text("EXTRA = 1\n", encoding="utf-8")
        dirty = code_version_snapshot(repo, exclude_paths=(store,))
        self.assertRegex(dirty, rf"^{re.escape(commit)}\+dirty:[0-9a-f]{{64}}$")
        untracked.write_text("EXTRA = 2\n", encoding="utf-8")
        self.assertNotEqual(code_version_snapshot(repo, exclude_paths=(store,)), dirty)

        untracked.unlink()
        single.unlink()
        before = code_version_snapshot(repo)
        self.assertRegex(before, rf"^{re.escape(commit)}\+dirty:[0-9a-f]{{64}}$")
        database.write_bytes(b"third")
        self.assertNotEqual(code_version_snapshot(repo), before)

    def test_store_inside_git_repo_does_not_stale_plan_approval(self):
        repo = self.root / "plan-repo"
        repo.mkdir()

        def git(*arguments):
            return subprocess.run(
                ["git", "-C", str(repo), *arguments],
                check=True, capture_output=True, text=True, timeout=10,
            ).stdout.strip()

        git("init")
        git("config", "user.name", "Test")
        git("config", "user.email", "test@example.com")
        git("config", "commit.gpgsign", "false")
        (repo / "code.py").write_text("VALUE = 1\n", encoding="utf-8")
        git("add", "code.py")
        git("commit", "-m", "initial")

        with patch("alphax.research_experiments._default_repo_root", return_value=repo):
            sessions = ResearchSessions(repo / "research-local")
            session_id = sessions.create(
                self.scope, {"name": "test-model", "base_url": ""},
            )
            created = sessions.create_research_plan(
                session_id, deepcopy(self.plan),
            )
            with sessions._db() as db:
                db.execute(
                    "UPDATE sessions SET model=? WHERE id=?",
                    ("test-model-updated", session_id),
                )
            approved = sessions.approve_plan(
                created["id"], created["active_revision"],
            )
        self.assertEqual(approved["plan_status"], "approved")
        self.assertEqual(approved["code_version"], created["code_version"])
        self.assertRegex(approved["code_version"], r"^[0-9a-f]{40}")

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

    def _sessions(self, name, scope=None):
        sessions = ResearchSessions(self.root / name)
        session_id = sessions.create(scope or self.scope, {"name": "test-model", "base_url": ""})
        return sessions, session_id

    def _add_turn(self, sessions, session_id, branch_id=MAIN_BRANCH):
        with sessions._db() as db:
            cursor = db.execute(
                """INSERT INTO turns(session_id,request_id,prompt,status,messages,started_at,finished_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (
                    session_id, "request-1", "Compare factors", "completed",
                    json.dumps([{"role": "assistant", "content": "done"}]),
                    "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:01+00:00",
                ),
            )
            turn_id = cursor.lastrowid
            db.execute(
                "INSERT INTO turn_lineage VALUES(?,?,?,?)", (turn_id, session_id, branch_id, None),
            )
        return turn_id

    def test_create_research_plan_persists_contract_and_rejects_invalid_input(self):
        sessions, session_id = self._sessions("create-store")
        turn_id = self._add_turn(sessions, session_id)
        forked = sessions.fork(session_id, MAIN_BRANCH, turn_id, name="Plan branch")
        with patch("alphax.research_session.code_version_snapshot", return_value="c" * 40):
            detail = sessions.create_research_plan(
                session_id, deepcopy(self.plan), branch_id=forked["id"],
                source_turn_id=turn_id, created_from="agent",
            )

        self.assertRegex(detail["id"], r"^exp-[0-9a-f]{8}$")
        self.assertEqual(detail["title"], self.plan["hypothesis"])
        self.assertEqual(detail["active_revision"], 1)
        self.assertEqual(detail["plan_status"], "awaiting_confirmation")
        self.assertEqual(detail["run_status"], "idle")
        self.assertEqual(detail["stage"], "Awaiting confirmation")
        self.assertEqual(detail["source_session_id"], session_id)
        self.assertEqual(detail["source_branch_id"], forked["id"])
        self.assertEqual(detail["source_turn_id"], turn_id)
        self.assertIsNone(detail["parent_experiment_id"])
        self.assertIsNone(detail["primary_metric"])
        self.assertIsNone(detail["duplicate_of"])
        self.assertEqual(detail["evidence"], [])
        self.assertEqual(detail["artifacts"], [])

        active = detail["active_plan"]
        self.assertEqual(active["revision"], 1)
        self.assertEqual(active["state"], "awaiting_confirmation")
        self.assertIsNone(active["approved_at"])
        self.assertEqual(active["hypothesis"], self.plan["hypothesis"])
        expected_protocol = validate_research_plan(self.plan, self.scope)["protocol"]
        self.assertEqual(active["protocol"], expected_protocol)
        expected_snapshot = build_scope_snapshot(self.scope)
        self.assertEqual(active["scope_snapshot"], expected_snapshot)
        expected_dataset = dataset_fingerprint(self.scope)
        self.assertEqual(detail["dataset_fingerprint"], expected_dataset)
        self.assertEqual(active["dataset_fingerprint"], expected_dataset)
        self.assertEqual(detail["code_version"], "c" * 40)
        self.assertEqual(active["code_version"], "c" * 40)
        expected_plan_fp = research_plan_fingerprint(self.plan["hypothesis"], expected_protocol)
        expected_config_fp = research_config_fingerprint(
            expected_protocol, expected_snapshot, expected_dataset, "c" * 40,
        )
        self.assertEqual(detail["active_plan_id"], active["plan_id"])
        self.assertEqual(active["plan_fingerprint"], expected_plan_fp)
        self.assertEqual(active["config_fingerprint"], expected_config_fp)
        self.assertEqual(detail["config_fingerprint"], expected_config_fp)
        self.assertEqual(detail["revisions"], [{
            key: active[key]
            for key in (
                "revision", "plan_id", "state", "plan_fingerprint", "config_fingerprint",
                "dataset_fingerprint", "code_version", "hypothesis", "created_from",
                "created_at", "approved_at", "notes",
            )
        }])
        self.assertNotIn("protocol_json", detail["revisions"][0])
        self.assertNotIn("scope_snapshot_json", detail["revisions"][0])
        self.assertEqual([check["name"] for check in detail["checks"]], list(CHECKS))
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["protocol_complete"]["state"], "checked")
        self.assertEqual(checks["data_fingerprint"]["state"], "checked")
        self.assertEqual(checks["code_version"]["state"], "checked")
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")

        with self.assertRaisesRegex(ValueError, "Unknown research session"):
            sessions.create_research_plan("missing-session", deepcopy(self.plan))
        with self.assertRaisesRegex(ValueError, "Unsupported research plan field"):
            sessions.create_research_plan(
                session_id, deepcopy(self.plan) | {"unsupported_field": True},
            )
        with self.assertRaisesRegex(ValueError, "does not match pinned session scope"):
            sessions.create_research_plan(
                session_id, deepcopy(self.plan) | {"universe": "NASDAQ 100"},
            )
        with self.assertRaisesRegex(ValueError, "Unknown branch"):
            sessions.create_research_plan(session_id, deepcopy(self.plan), branch_id="missing-branch")
        with self.assertRaisesRegex(ValueError, "source turn"):
            sessions.create_research_plan(session_id, deepcopy(self.plan), source_turn_id=9999)
        self.assertEqual([item["id"] for item in sessions.list_experiments()], [detail["id"]])

    def test_create_research_plan_title_override_and_truncation(self):
        sessions, session_id = self._sessions("title-store")
        explicit = deepcopy(self.plan) | {"title": "Explicit title"}
        created = sessions.create_research_plan(session_id, explicit)
        self.assertEqual(created["title"], "Explicit title")

        long_hypothesis = "A" * 120
        long_plan = deepcopy(self.plan) | {"hypothesis": long_hypothesis, "variant": deepcopy(
            {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 7}}
        )}
        long_detail = sessions.create_research_plan(session_id, long_plan)
        self.assertLessEqual(len(long_detail["title"]), 80)
        self.assertLess(len(long_detail["title"]), len(long_hypothesis))
        self.assertTrue(long_detail["title"].endswith("..."))

    def test_approve_plan_marks_approved_and_enforces_state_machine(self):
        sessions, session_id = self._sessions("approve-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            approved = sessions.approve_plan(created["id"], 1)

        self.assertEqual(approved["plan_status"], "approved")
        self.assertEqual(approved["run_status"], "idle")
        self.assertEqual(approved["stage"], "Approved")
        self.assertEqual(approved["active_plan"]["state"], "approved")
        self.assertIsNotNone(approved["active_plan"]["approved_at"])
        self.assertEqual(approved["revisions"][0]["state"], "approved")
        self.assertEqual(
            approved["revisions"][0]["approved_at"], approved["active_plan"]["approved_at"],
        )
        with self.assertRaisesRegex(ValueError, "not the active revision"):
            sessions.approve_plan(created["id"], 2)
        with self.assertRaisesRegex(ValueError, "not awaiting confirmation"):
            sessions.approve_plan(created["id"], 1)
        with self.assertRaisesRegex(ValueError, "Unknown experiment"):
            sessions.approve_plan("exp-missing", 1)

    def test_approve_plan_marks_stale_on_code_version_drift(self):
        sessions, session_id = self._sessions("stale-code-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
        with patch("alphax.research_session.code_version_snapshot", return_value="b" * 40):
            with self.assertRaisesRegex(ValueError, "stale") as caught:
                sessions.approve_plan(created["id"], 1)
            self.assertIn("code version", str(caught.exception).lower())

        detail = sessions.get_experiment(created["id"])
        self.assertEqual(detail["plan_status"], "stale")
        self.assertEqual(detail["stage"], "Plan stale")
        self.assertEqual(detail["active_plan"]["state"], "stale")
        self.assertEqual(detail["revisions"][0]["state"], "stale")
        with self.assertRaisesRegex(ValueError, "stale"):
            sessions.approve_plan(created["id"], 1)

        with patch("alphax.research_session.code_version_snapshot", return_value="b" * 40):
            edited = sessions.edit_plan(created["id"], 1, {})
            self.assertEqual(edited["active_revision"], 2)
            self.assertEqual(edited["plan_status"], "awaiting_confirmation")
            self.assertEqual(edited["code_version"], "b" * 40)
            self.assertEqual(edited["revisions"][0]["state"], "superseded")
            approved = sessions.approve_plan(created["id"], 2)
        self.assertEqual(approved["plan_status"], "approved")
        self.assertEqual(approved["active_revision"], 2)

    def test_approve_plan_marks_stale_on_scope_or_pinned_file_drift(self):
        with self.subTest("session scope snapshot changed"):
            sessions, session_id = self._sessions("stale-scope-store")
            with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
                created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            changed_scope = deepcopy(self.scope) | {
                "features": [*self.scope["features"], "return_20d_extra"],
            }
            with sessions._db() as db:
                db.execute(
                    "UPDATE sessions SET scope=? WHERE id=?",
                    (json.dumps(changed_scope), session_id),
                )
            with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
                with self.assertRaisesRegex(ValueError, "stale") as caught:
                    sessions.approve_plan(created["id"], 1)
            self.assertIn("scope", str(caught.exception).lower())
            detail = sessions.get_experiment(created["id"])
            self.assertEqual(detail["plan_status"], "stale")
            self.assertEqual(detail["active_plan"]["state"], "stale")

        with self.subTest("pinned panel file changed"):
            sessions, session_id = self._sessions("stale-panel-store")
            with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
                created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            self.panel.write_text("date,ticker,return_5d\n2022-01-03,001,0.2\n", encoding="utf-8")
            with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
                with self.assertRaisesRegex(ValueError, "Pinned panel fingerprint changed"):
                    sessions.approve_plan(created["id"], 1)
            detail = sessions.get_experiment(created["id"])
            self.assertEqual(detail["plan_status"], "stale")
            self.assertEqual(detail["revisions"][0]["state"], "stale")

    def test_edit_plan_creates_superseding_revision_and_rejects_stale_base(self):
        sessions, session_id = self._sessions("edit-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            approved = sessions.approve_plan(created["id"], 1)
        changed_variant = {
            "op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 7},
        }
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            edited = sessions.edit_plan(created["id"], 1, {
                "variant": deepcopy(changed_variant),
                "hypothesis": "A new hypothesis.",
            })

        self.assertEqual(edited["active_revision"], 2)
        self.assertEqual(edited["plan_status"], "awaiting_confirmation")
        self.assertEqual(edited["stage"], "Awaiting confirmation")
        self.assertEqual(edited["run_status"], "idle")
        self.assertEqual(len(edited["revisions"]), 2)
        old_revision, new_revision = edited["revisions"]
        self.assertEqual(old_revision["revision"], 1)
        self.assertEqual(old_revision["state"], "superseded")
        self.assertEqual(old_revision["plan_fingerprint"], approved["active_plan"]["plan_fingerprint"])
        self.assertNotIn("protocol_json", old_revision)
        self.assertNotIn("scope_snapshot_json", old_revision)
        self.assertEqual(new_revision["revision"], 2)
        self.assertEqual(new_revision["state"], "awaiting_confirmation")
        self.assertEqual(new_revision["created_from"], "user_edit")
        self.assertIsNone(new_revision["approved_at"])
        self.assertEqual(edited["active_plan"]["revision"], 2)
        self.assertEqual(edited["active_plan"]["hypothesis"], "A new hypothesis.")
        self.assertEqual(edited["active_plan"]["protocol"]["variant"]["input"]["window"], 7)
        self.assertNotEqual(edited["config_fingerprint"], approved["config_fingerprint"])
        self.assertNotEqual(
            edited["active_plan"]["plan_fingerprint"], approved["active_plan"]["plan_fingerprint"],
        )

        with self.assertRaisesRegex(ValueError, "active revision"):
            sessions.edit_plan(created["id"], 1, {"metrics": ["rank_ic"]})
        self.assertEqual(len(sessions.get_experiment(created["id"])["revisions"]), 2)

    def test_edit_plan_from_awaiting_confirmation_and_title_patch(self):
        sessions, session_id = self._sessions("edit-awaiting-store")
        created = sessions.create_research_plan(session_id, deepcopy(self.plan))
        edited = sessions.edit_plan(created["id"], 1, {
            "title": "Edited title",
            "protocol": {"notes": "Updated note."},
        })
        self.assertEqual(edited["title"], "Edited title")
        self.assertEqual(edited["active_revision"], 2)
        self.assertEqual(edited["active_plan"]["revision"], 2)
        self.assertEqual(edited["active_plan"]["protocol"]["notes"], "Updated note.")
        self.assertEqual(edited["revisions"][0]["state"], "superseded")
        self.assertEqual(edited["revisions"][1]["state"], "awaiting_confirmation")

    def test_reject_plan_marks_rejected_and_blocks_approval(self):
        sessions, session_id = self._sessions("reject-store")
        created = sessions.create_research_plan(session_id, deepcopy(self.plan))
        rejected = sessions.reject_plan(created["id"], 1)
        self.assertEqual(rejected["plan_status"], "rejected")
        self.assertEqual(rejected["run_status"], "idle")
        self.assertEqual(rejected["stage"], "Rejected")
        self.assertEqual(rejected["active_plan"]["state"], "rejected")
        self.assertEqual(rejected["revisions"][0]["state"], "rejected")
        with self.assertRaisesRegex(ValueError, "not awaiting confirmation"):
            sessions.approve_plan(created["id"], 1)
        self.assertEqual(sessions.list_experiments(plan_status="awaiting_confirmation"), [])
        self.assertEqual(
            [item["id"] for item in sessions.list_experiments(plan_status="rejected")],
            [created["id"]],
        )
        with self.assertRaisesRegex(ValueError, "cannot be edited"):
            sessions.edit_plan(created["id"], 1, {"metrics": ["rank_ic"]})

    def test_reject_plan_allows_approved_revision_and_reports_precise_state_errors(self):
        sessions, session_id = self._sessions("reject-approved-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(created["id"], 1)
            rejected = sessions.reject_plan(created["id"], 1)
        self.assertEqual(rejected["plan_status"], "rejected")
        self.assertEqual(rejected["stage"], "Rejected")
        self.assertEqual(rejected["active_plan"]["state"], "rejected")
        self.assertEqual(rejected["revisions"][0]["state"], "rejected")
        with self.assertRaisesRegex(ValueError, "not awaiting confirmation"):
            sessions.approve_plan(created["id"], 1)
        with self.assertRaisesRegex(
            ValueError, "not awaiting confirmation or approved.*cannot be rejected",
        ):
            sessions.reject_plan(created["id"], 1)

        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            second = sessions.create_research_plan(session_id, deepcopy(self.plan) | {
                "hypothesis": "Second plan for status mismatch.",
            })
            sessions.approve_plan(second["id"], 1)
        with sessions._db() as db:
            db.execute(
                "UPDATE experiments SET plan_status='stale' WHERE id=?", (second["id"],),
            )
        with self.assertRaisesRegex(
            ValueError, "plan status is stale, not awaiting confirmation or approved",
        ):
            sessions.reject_plan(second["id"], 1)

    def test_get_and_list_experiments_filter_and_exclude_legacy_evaluations(self):
        sessions = ResearchSessions(self.root / "registry-store")
        session_one = sessions.create(self.scope, {"name": "test-model", "base_url": ""})
        session_two = sessions.create(self.scope, {"name": "test-model", "base_url": ""})
        plan_one = deepcopy(self.plan) | {"title": "Alpha smoothing"}
        plan_two = deepcopy(self.plan) | {
            "title": "Beta momentum",
            "hypothesis": "Momentum variant check.",
            "variant": {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 7}},
        }
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            exp_one = sessions.create_research_plan(session_one, plan_one)
            exp_two = sessions.create_research_plan(session_two, plan_two)
            sessions.approve_plan(exp_one["id"], 1)
        with sessions._db() as db:
            db.execute(
                "INSERT INTO evaluations(session_id,id,pair,status,attempts,reason) VALUES(?,?,?,?,?,?)",
                (session_one, "legacy-eval", json.dumps({"control": CONTROL, "variant": VARIANT}),
                 "queued", 0, None),
            )

        everything = sessions.list_experiments()
        self.assertEqual({item["id"] for item in everything}, {exp_one["id"], exp_two["id"]})
        self.assertNotIn("legacy-eval", {item["id"] for item in everything})
        for summary in everything:
            for key in (
                "id", "title", "plan_status", "run_status", "stage", "primary_metric",
                "active_revision", "config_fingerprint", "dataset_fingerprint", "code_version",
                "source_session_id", "source_branch_id", "source_turn_id", "updated_at",
                "duplicate_of",
            ):
                self.assertIn(key, summary)
        self.assertEqual(
            [item["id"] for item in sessions.list_experiments(session_id=session_two)],
            [exp_two["id"]],
        )
        self.assertEqual(
            [item["id"] for item in sessions.list_experiments(plan_status="approved")],
            [exp_one["id"]],
        )
        self.assertEqual(
            [item["id"] for item in sessions.list_experiments(plan_status="awaiting_confirmation")],
            [exp_two["id"]],
        )
        self.assertEqual(
            [item["id"] for item in sessions.list_experiments(query="momentum")],
            [exp_two["id"]],
        )
        self.assertEqual(
            [item["id"] for item in sessions.list_experiments(
                session_id=session_one, query="smoothing",
            )],
            [exp_one["id"]],
        )
        with self.assertRaisesRegex(ValueError, "plan status"):
            sessions.list_experiments(plan_status="bogus")

        fetched = sessions.get_experiment(exp_two["id"])
        self.assertEqual(fetched["title"], "Beta momentum")
        self.assertEqual(fetched["source_session_id"], session_two)
        self.assertEqual(fetched["plan_status"], "awaiting_confirmation")
        self.assertEqual(fetched["evidence"], [])
        self.assertEqual(fetched["active_plan"]["protocol"]["variant"]["input"]["window"], 7)
        self.assertEqual([check["name"] for check in fetched["checks"]], list(CHECKS))

    def test_duplicate_config_fingerprint_is_marked_in_summaries_and_detail(self):
        sessions, session_id = self._sessions("duplicate-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            first = sessions.create_research_plan(session_id, deepcopy(self.plan))
            second = sessions.create_research_plan(
                session_id,
                deepcopy(self.plan) | {
                    "title": "Second plan",
                    "hypothesis": "A different hypothesis with identical run configuration.",
                },
            )
        self.assertIsNone(first["duplicate_of"])
        self.assertEqual(second["duplicate_of"], first["id"])
        summaries = {item["id"]: item for item in sessions.list_experiments()}
        self.assertIsNone(summaries[first["id"]]["duplicate_of"])
        self.assertEqual(summaries[second["id"]]["duplicate_of"], first["id"])
        self.assertEqual(sessions.get_experiment(second["id"])["duplicate_of"], first["id"])
        self.assertEqual(sessions.get_experiment(first["id"])["duplicate_of"], None)

    def test_get_experiment_joins_evidence_artifacts_and_latest_primary_metric(self):
        sessions, session_id = self._sessions("evidence-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            approved = sessions.approve_plan(created["id"], 1)

        pair = {"control": CONTROL, "variant": VARIANT}

        def result_for(evaluation_id, delta):
            return {
                "schema_version": 1,
                "evaluation_id": evaluation_id,
                "pair": pair,
                "horizons": {"5d": {"variant_minus_control": {"rank_ic": delta}}},
            }

        evaluations = (
            ("eval-old", "completed", 0.01, "2026-01-01T00:00:00+00:00", True),
            ("eval-new", "completed", 0.02, "2026-01-02T00:00:00+00:00", True),
            ("eval-failed", "failed", None, "2026-01-03T00:00:00+00:00", False),
        )
        with sessions._db() as db:
            for evaluation_id, status, delta, created_at, has_result in evaluations:
                db.execute(
                    "INSERT INTO evaluations(session_id,id,pair,status,attempts,reason) VALUES(?,?,?,?,?,?)",
                    (
                        session_id, evaluation_id, json.dumps(pair),
                        status, 1, "failed reason" if status == "failed" else None,
                    ),
                )
                db.execute(
                    """INSERT INTO experiment_evidence(
                           experiment_id,plan_revision,plan_fingerprint,config_fingerprint,
                           session_id,evaluation_id,evidence_kind,created_at
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        created["id"], 1, approved["active_plan"]["plan_fingerprint"],
                        approved["config_fingerprint"], session_id, evaluation_id,
                        "paired_training_diagnostic", created_at,
                    ),
                )
                if has_result:
                    directory = sessions.root / "sessions" / session_id / "evaluations" / evaluation_id
                    directory.mkdir(parents=True, exist_ok=True)
                    path = directory / "result.json"
                    result = result_for(evaluation_id, delta)
                    path.write_text(json.dumps(result), encoding="utf-8")
                    db.execute(
                        """INSERT INTO experiment_artifacts(
                               experiment_id,artifact_id,kind,path,sha256,created_at
                           ) VALUES(?,?,?,?,?,?)""",
                        (
                            created["id"], f"{evaluation_id}-result", "evaluation_result",
                            str(path), _sha256(path), created_at,
                        ),
                    )

        detail = sessions.get_experiment(created["id"])
        self.assertEqual(len(detail["evidence"]), 3)
        self.assertEqual(detail["evidence"][0]["evaluation_id"], "eval-failed")
        self.assertEqual(detail["evidence"][0]["status"], "failed")
        self.assertIsNone(detail["evidence"][0]["result"])
        self.assertEqual(detail["evidence"][1]["evaluation_id"], "eval-new")
        self.assertEqual(detail["evidence"][1]["status"], "completed")
        self.assertAlmostEqual(detail["evidence"][1]["result"]["horizons"]["5d"][
            "variant_minus_control"
        ]["rank_ic"], 0.02)
        self.assertEqual(len(detail["artifacts"]), 2)
        self.assertEqual(
            {artifact["artifact_id"] for artifact in detail["artifacts"]},
            {"eval-old-result", "eval-new-result"},
        )
        self.assertEqual(detail["artifacts"][0]["kind"], "evaluation_result")
        self.assertEqual(
            detail["primary_metric"],
            {"label": "5d Δ Rank IC", "value": 0.02, "text": "+0.0200"},
        )
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "checked")
        self.assertEqual(checks["evaluation_evidence"]["evidence"]["evaluation_ids"], ["eval-new", "eval-old"])
        self.assertEqual(checks["revision_consistency"]["state"], "checked")

    def test_get_experiment_marks_missing_or_mismatched_artifacts_unavailable(self):
        sessions, session_id = self._sessions("invalid-evidence-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            approved = sessions.approve_plan(created["id"], 1)
        pair = {"control": CONTROL, "variant": VARIANT}
        horizons = {"5d": {"variant_minus_control": {"rank_ic": 0.02}}}
        artifacts = (
            ("eval-missing", None),
            ("eval-no-id", {"schema_version": 1, "pair": pair, "horizons": horizons}),
            ("eval-wrong-pair", {
                "schema_version": 1, "evaluation_id": "eval-wrong-pair",
                "pair": {"control": VARIANT, "variant": CONTROL}, "horizons": horizons,
            }),
            ("eval-wrong-schema", {
                "schema_version": 2, "evaluation_id": "eval-wrong-schema",
                "pair": pair, "horizons": horizons,
            }),
        )
        with sessions._db() as db:
            for index, (evaluation_id, payload) in enumerate(artifacts):
                created_at = f"2026-01-0{index + 1}T00:00:00+00:00"
                db.execute(
                    "INSERT INTO evaluations(session_id,id,pair,status,attempts,reason) VALUES(?,?,?,?,?,?)",
                    (session_id, evaluation_id, json.dumps(pair), "completed", 1, None),
                )
                db.execute(
                    """INSERT INTO experiment_evidence(
                           experiment_id,plan_revision,plan_fingerprint,config_fingerprint,
                           session_id,evaluation_id,evidence_kind,created_at
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        created["id"], 1, approved["active_plan"]["plan_fingerprint"],
                        approved["config_fingerprint"], session_id, evaluation_id,
                        "paired_training_diagnostic", created_at,
                    ),
                )
                if payload is not None:
                    directory = sessions.root / "sessions" / session_id / "evaluations" / evaluation_id
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / "result.json").write_text(json.dumps(payload), encoding="utf-8")

        detail = sessions.get_experiment(created["id"])
        self.assertEqual(len(detail["evidence"]), 4)
        by_id = {item["evaluation_id"]: item for item in detail["evidence"]}
        for item in detail["evidence"]:
            self.assertEqual(item["status"], "unavailable")
            self.assertIsNone(item["result"])
            self.assertTrue(item["reason"])
        self.assertIn("artifact is missing", by_id["eval-missing"]["reason"].lower())
        for evaluation_id in ("eval-no-id", "eval-wrong-pair", "eval-wrong-schema"):
            self.assertIn(
                "does not match its registered pair", by_id[evaluation_id]["reason"],
            )
        self.assertIsNone(detail["primary_metric"])
        self.assertEqual(detail["run_status"], "completed")
        self.assertEqual(detail["stage"], "Training diagnostic")
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")
        self.assertEqual(checks["revision_consistency"]["state"], "checked")

    def _insert_evaluation(self, sessions, session_id, evaluation_id, *, status="queued", delta=None):
        pair = {"control": CONTROL, "variant": VARIANT}
        with sessions._db() as db:
            db.execute(
                "INSERT INTO evaluations(session_id,id,pair,status,attempts,reason) VALUES(?,?,?,?,?,?)",
                (session_id, evaluation_id, json.dumps(pair), status, 0, None),
            )
        if delta is None:
            return None
        directory = sessions.root / "sessions" / session_id / "evaluations" / evaluation_id
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "result.json"
        result = {
            "schema_version": 1,
            "evaluation_id": evaluation_id,
            "pair": pair,
            "horizons": {"5d": {"variant_minus_control": {"rank_ic": delta}}},
        }
        path.write_text(json.dumps(result), encoding="utf-8")
        return path

    def _record_with_time(self, sessions, timestamp, experiment_id, revision, session_id, evaluation_id):
        with patch("alphax.research_session.utc_now", return_value=timestamp):
            return sessions.record_experiment_evidence(
                experiment_id, revision, session_id, evaluation_id,
            )

    def test_record_experiment_evidence_binds_artifacts_and_derives_active_projections(self):
        sessions, session_id = self._sessions("record-evidence-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(created["id"], 1)

        self._insert_evaluation(sessions, session_id, "eval-queued")
        detail = self._record_with_time(
            sessions, "2026-01-02T00:00:00+00:00", created["id"], 1, session_id, "eval-queued",
        )
        self.assertEqual(detail["run_status"], "queued")
        self.assertIsNone(detail["primary_metric"])
        self.assertEqual(len(detail["evidence"]), 1)
        self.assertEqual(detail["evidence"][0]["evaluation_id"], "eval-queued")
        self.assertEqual(detail["evidence"][0]["status"], "queued")
        self.assertEqual(detail["artifacts"], [])
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")
        self.assertEqual(checks["revision_consistency"]["state"], "checked")

        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='running' WHERE session_id=? AND id=?",
                (session_id, "eval-queued"),
            )
        running = self._record_with_time(
            sessions, "2026-01-02T00:01:00+00:00", created["id"], 1, session_id, "eval-queued",
        )
        self.assertEqual(len(running["evidence"]), 1)
        self.assertEqual(running["run_status"], "running")
        self.assertEqual(running["evidence"][0]["status"], "running")

        path = sessions.root / "sessions" / session_id / "evaluations" / "eval-queued" / "result.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        pair = {"control": CONTROL, "variant": VARIANT}
        path.write_text(json.dumps({
            "schema_version": 1,
            "evaluation_id": "eval-queued",
            "pair": pair,
            "horizons": {"5d": {"variant_minus_control": {"rank_ic": 0.02}}},
        }), encoding="utf-8")
        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='completed' WHERE session_id=? AND id=?",
                (session_id, "eval-queued"),
            )
        completed = self._record_with_time(
            sessions, "2026-01-02T00:02:00+00:00", created["id"], 1, session_id, "eval-queued",
        )
        self.assertEqual(completed["run_status"], "completed")
        self.assertEqual(completed["primary_metric"], {
            "label": "5d Δ Rank IC", "value": 0.02, "text": "+0.0200",
        })
        self.assertEqual(len(completed["evidence"]), 1)
        self.assertEqual(completed["evidence"][0]["status"], "completed")
        self.assertEqual(len(completed["artifacts"]), 1)
        artifact = completed["artifacts"][0]
        self.assertEqual(artifact["artifact_id"], "eval-queued-result")
        self.assertEqual(artifact["kind"], "evaluation_result")
        self.assertEqual(artifact["path"], str(path))
        self.assertEqual(artifact["sha256"], _sha256(path))
        checks = {check["name"]: check for check in completed["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "checked")
        self.assertEqual(
            checks["evaluation_evidence"]["evidence"]["evaluation_ids"], ["eval-queued"],
        )

        self._insert_evaluation(sessions, session_id, "eval-newer", status="completed", delta=0.01)
        latest = self._record_with_time(
            sessions, "2026-01-03T00:00:00+00:00", created["id"], 1, session_id, "eval-newer",
        )
        self.assertEqual([item["evaluation_id"] for item in latest["evidence"]], [
            "eval-newer", "eval-queued",
        ])
        self.assertEqual(latest["primary_metric"], {
            "label": "5d Δ Rank IC", "value": 0.01, "text": "+0.0100",
        })
        self.assertEqual({item["artifact_id"] for item in latest["artifacts"]}, {
            "eval-queued-result", "eval-newer-result",
        })

    def test_record_experiment_evidence_registers_only_valid_published_artifacts(self):
        sessions, session_id = self._sessions("record-artifact-validation-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(created["id"], 1)
        pair = {"control": CONTROL, "variant": VARIANT}
        invalid_payloads = {
            "eval-bad-schema": {
                "schema_version": 2, "evaluation_id": "eval-bad-schema",
                "pair": pair, "horizons": {},
            },
            "eval-bad-id": {
                "schema_version": 1, "evaluation_id": "some-other-evaluation",
                "pair": pair, "horizons": {},
            },
            "eval-bad-pair": {
                "schema_version": 1, "evaluation_id": "eval-bad-pair",
                "pair": {"control": VARIANT, "variant": CONTROL}, "horizons": {},
            },
        }
        with sessions._db() as db:
            for evaluation_id, payload in invalid_payloads.items():
                db.execute(
                    "INSERT INTO evaluations(session_id,id,pair,status,attempts,reason) VALUES(?,?,?,?,?,?)",
                    (session_id, evaluation_id, json.dumps(pair), "completed", 1, None),
                )
                directory = sessions.root / "sessions" / session_id / "evaluations" / evaluation_id
                directory.mkdir(parents=True, exist_ok=True)
                (directory / "result.json").write_text(json.dumps(payload), encoding="utf-8")
        for evaluation_id in invalid_payloads:
            detail = self._record_with_time(
                sessions, "2026-01-02T00:00:00+00:00",
                created["id"], 1, session_id, evaluation_id,
            )
            self.assertEqual(detail["artifacts"], [])
            evidence = next(
                item for item in detail["evidence"] if item["evaluation_id"] == evaluation_id
            )
            self.assertEqual(evidence["status"], "unavailable")
        self.assertIsNone(detail["primary_metric"])

        self._insert_evaluation(
            sessions, session_id, "eval-not-completed-valid", status="failed",
        )
        directory = sessions.root / "sessions" / session_id / "evaluations" / "eval-not-completed-valid"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "result.json").write_text(json.dumps({
            "schema_version": 1, "evaluation_id": "eval-not-completed-valid",
            "pair": pair, "horizons": {"5d": {"variant_minus_control": {"rank_ic": 0.5}}},
        }), encoding="utf-8")
        detail = self._record_with_time(
            sessions, "2026-01-02T00:01:00+00:00",
            created["id"], 1, session_id, "eval-not-completed-valid",
        )
        self.assertEqual(detail["artifacts"], [])

        valid_path = self._insert_evaluation(
            sessions, session_id, "eval-valid-result", status="completed", delta=0.02,
        )
        detail = self._record_with_time(
            sessions, "2026-01-02T00:02:00+00:00",
            created["id"], 1, session_id, "eval-valid-result",
        )
        self.assertEqual(len(detail["artifacts"]), 1)
        self.assertEqual(detail["artifacts"][0]["artifact_id"], "eval-valid-result-result")
        self.assertEqual(detail["artifacts"][0]["kind"], "evaluation_result")
        self.assertEqual(detail["artifacts"][0]["path"], str(valid_path))
        self.assertEqual(detail["artifacts"][0]["sha256"], _sha256(valid_path))
        self.assertEqual(detail["primary_metric"]["value"], 0.02)

    def test_record_experiment_evidence_run_status_priority_and_latest_terminal(self):
        sessions, session_id = self._sessions("record-status-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(created["id"], 1)

        self._insert_evaluation(sessions, session_id, "eval-completed", status="completed", delta=0.01)
        detail = self._record_with_time(
            sessions, "2026-01-02T00:00:00+00:00",
            created["id"], 1, session_id, "eval-completed",
        )
        self.assertEqual(detail["run_status"], "completed")

        self._insert_evaluation(sessions, session_id, "eval-failed", status="failed")
        detail = self._record_with_time(
            sessions, "2026-01-02T00:01:00+00:00",
            created["id"], 1, session_id, "eval-failed",
        )
        self.assertEqual(detail["run_status"], "failed")

        self._insert_evaluation(sessions, session_id, "eval-queued")
        detail = self._record_with_time(
            sessions, "2026-01-02T00:02:00+00:00",
            created["id"], 1, session_id, "eval-queued",
        )
        self.assertEqual(detail["run_status"], "queued")

        self._insert_evaluation(sessions, session_id, "eval-running", status="running")
        detail = self._record_with_time(
            sessions, "2026-01-02T00:03:00+00:00",
            created["id"], 1, session_id, "eval-running",
        )
        self.assertEqual(detail["run_status"], "running")

        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='failed' WHERE session_id=? AND id=?",
                (session_id, "eval-running"),
            )
        detail = self._record_with_time(
            sessions, "2026-01-02T00:04:00+00:00",
            created["id"], 1, session_id, "eval-running",
        )
        self.assertEqual(detail["run_status"], "queued")

        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='cancelled' WHERE session_id=? AND id=?",
                (session_id, "eval-queued"),
            )
        detail = self._record_with_time(
            sessions, "2026-01-02T00:05:00+00:00",
            created["id"], 1, session_id, "eval-queued",
        )
        self.assertEqual(detail["run_status"], "failed")

    def test_run_status_refreshes_live_after_evaluation_transitions(self):
        sessions, session_id = self._sessions("live-status-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(created["id"], 1)
        self._insert_evaluation(sessions, session_id, "eval-live")
        detail = self._record_with_time(
            sessions, "2026-01-02T00:00:00+00:00", created["id"], 1, session_id, "eval-live",
        )
        self.assertEqual(detail["run_status"], "queued")
        self.assertEqual(detail["stage"], "Queued")

        # Transition the evaluation without re-recording evidence, exactly as evaluate() does.
        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='running' WHERE session_id=? AND id=?",
                (session_id, "eval-live"),
            )
        running = sessions.get_experiment(created["id"])
        self.assertEqual(running["run_status"], "running")
        self.assertEqual(running["stage"], "Running")
        self.assertEqual(
            [item["run_status"] for item in sessions.list_experiments(session_id=session_id)],
            ["running"],
        )

        directory = sessions.root / "sessions" / session_id / "evaluations" / "eval-live"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "result.json"
        pair = {"control": CONTROL, "variant": VARIANT}
        path.write_text(json.dumps({
            "schema_version": 1, "evaluation_id": "eval-live", "pair": pair,
            "horizons": {"5d": {"variant_minus_control": {"rank_ic": 0.02}}},
        }), encoding="utf-8")
        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='completed' WHERE session_id=? AND id=?",
                (session_id, "eval-live"),
            )
        completed = sessions.get_experiment(created["id"])
        self.assertEqual(completed["run_status"], "completed")
        self.assertEqual(completed["stage"], "Training diagnostic")
        self.assertIsNotNone(completed["primary_metric"])
        self.assertEqual(
            [item["stage"] for item in sessions.list_experiments(session_id=session_id)],
            ["Training diagnostic"],
        )

        # A gate failure on the current revision (no published artifact) yields failed/Failed.
        path.unlink()
        with sessions._db() as db:
            db.execute(
                "UPDATE evaluations SET status='failed', reason='gate' WHERE session_id=? AND id=?",
                (session_id, "eval-live"),
            )
        failed = sessions.get_experiment(created["id"])
        self.assertEqual(failed["run_status"], "failed")
        self.assertEqual(failed["stage"], "Failed")
        self.assertEqual(
            [item["run_status"] for item in sessions.list_experiments(session_id=session_id)],
            ["failed"],
        )

    def test_revision_two_excludes_revision_one_evidence_from_active_projections(self):
        sessions, session_id = self._sessions("revision-filter-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(created["id"], 1)
        self._insert_evaluation(sessions, session_id, "eval-v1", status="completed", delta=0.02)
        first = self._record_with_time(
            sessions, "2026-01-02T00:00:00+00:00", created["id"], 1, session_id, "eval-v1",
        )
        self.assertEqual(first["run_status"], "completed")
        self.assertEqual(first["primary_metric"]["value"], 0.02)

        changed_variant = {
            "op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 7},
        }
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            edited = sessions.edit_plan(created["id"], 1, {"variant": changed_variant})
            approved_two = sessions.approve_plan(edited["id"], 2)
        self.assertEqual(approved_two["active_revision"], 2)

        self._insert_evaluation(sessions, session_id, "eval-v1-late", status="completed", delta=0.03)
        late = self._record_with_time(
            sessions, "2026-01-03T00:00:00+00:00", created["id"], 1, session_id, "eval-v1-late",
        )
        self.assertEqual({item["evaluation_id"] for item in late["evidence"]}, {"eval-v1", "eval-v1-late"})
        self.assertIsNone(late["primary_metric"])
        self.assertEqual(late["run_status"], "idle")
        checks = {check["name"]: check for check in late["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")
        self.assertEqual(checks["evaluation_evidence"]["evidence"]["evaluation_ids"], [])
        self.assertEqual(checks["revision_consistency"]["state"], "warning")
        self.assertTrue(
            checks["revision_consistency"]["evidence"]["revision_history_has_evidence"],
        )

        self._insert_evaluation(sessions, session_id, "eval-v2", status="completed", delta=0.04)
        active = self._record_with_time(
            sessions, "2026-01-04T00:00:00+00:00", created["id"], 2, session_id, "eval-v2",
        )
        self.assertEqual(active["primary_metric"]["value"], 0.04)
        self.assertEqual(active["run_status"], "completed")
        checks = {check["name"]: check for check in active["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "checked")
        self.assertEqual(
            checks["evaluation_evidence"]["evidence"]["evaluation_ids"], ["eval-v2"],
        )
        self.assertEqual(checks["revision_consistency"]["state"], "warning")
        self.assertIn("older plan revisions", checks["revision_consistency"]["detail"])
        self.assertEqual({item["evaluation_id"] for item in active["evidence"]}, {
            "eval-v1", "eval-v1-late", "eval-v2",
        })

    def test_mismatched_fingerprint_evidence_is_audited_but_not_projected(self):
        sessions, session_id = self._sessions("fingerprint-filter-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            approved = sessions.approve_plan(created["id"], 1)
        self._insert_evaluation(sessions, session_id, "eval-mismatch", status="completed", delta=0.02)
        with sessions._db() as db:
            db.execute(
                """INSERT INTO experiment_evidence(
                       experiment_id,plan_revision,plan_fingerprint,config_fingerprint,
                       session_id,evaluation_id,evidence_kind,created_at
                   ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    created["id"], 1, approved["active_plan"]["plan_fingerprint"],
                    "f" * 64, session_id, "eval-mismatch",
                    "paired_training_diagnostic", "2026-01-02T00:00:00+00:00",
                ),
            )
        detail = sessions.get_experiment(created["id"])
        self.assertEqual(len(detail["evidence"]), 1)
        self.assertEqual(detail["evidence"][0]["status"], "completed")
        self.assertIsNone(detail["primary_metric"])
        self.assertEqual(detail["run_status"], "idle")
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")
        self.assertEqual(checks["evaluation_evidence"]["evidence"]["evaluation_ids"], [])
        self.assertEqual(checks["revision_consistency"]["state"], "warning")
        self.assertEqual(
            checks["revision_consistency"]["evidence"]["mismatched_evaluation_ids"],
            ["eval-mismatch"],
        )

    def test_record_experiment_evidence_validates_refs_and_shared_evaluation_config(self):
        sessions, session_id = self._sessions("record-validation-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            base = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.approve_plan(base["id"], 1)
            same_config = sessions.create_research_plan(
                session_id,
                deepcopy(self.plan) | {
                    "title": "Same config",
                    "hypothesis": "Another hypothesis with an identical configuration.",
                },
            )
            sessions.approve_plan(same_config["id"], 1)
            different = sessions.create_research_plan(
                session_id,
                deepcopy(self.plan) | {
                    "variant": {
                        "op": "negate",
                        "input": {"op": "ts_std", "feature": "return_5d", "window": 7},
                    },
                },
            )
            sessions.approve_plan(different["id"], 1)
            unapproved = sessions.create_research_plan(session_id, deepcopy(self.plan) | {
                "variant": {
                    "op": "negate",
                    "input": {"op": "ts_std", "feature": "return_5d", "window": 9},
                },
            })
        self._insert_evaluation(sessions, session_id, "eval-shared", status="completed", delta=0.02)

        with self.assertRaisesRegex(ValueError, "Unknown experiment"):
            sessions.record_experiment_evidence(
                "exp-missing", 1, session_id, "eval-shared",
            )
        with self.assertRaisesRegex(ValueError, "Unknown plan revision"):
            sessions.record_experiment_evidence(
                base["id"], 9, session_id, "eval-shared",
            )
        with self.assertRaisesRegex(ValueError, "Unknown research session"):
            sessions.record_experiment_evidence(
                base["id"], 1, "missing-session", "eval-shared",
            )
        with self.assertRaisesRegex(ValueError, "Unknown evaluation"):
            sessions.record_experiment_evidence(
                base["id"], 1, session_id, "eval-missing",
            )
        with self.assertRaisesRegex(ValueError, "approved"):
            sessions.record_experiment_evidence(
                unapproved["id"], 1, session_id, "eval-shared",
            )

        sessions.record_experiment_evidence(base["id"], 1, session_id, "eval-shared")
        sessions.record_experiment_evidence(same_config["id"], 1, session_id, "eval-shared")
        sessions.record_experiment_evidence(base["id"], 1, session_id, "eval-shared")
        rows = sessions.experiment_evidence_for_evaluation(session_id, "eval-shared")
        self.assertEqual({row["experiment_id"] for row in rows}, {base["id"], same_config["id"]})
        self.assertEqual(len(rows), 2)
        with self.assertRaisesRegex(ValueError, "config fingerprint"):
            sessions.record_experiment_evidence(
                different["id"], 1, session_id, "eval-shared",
            )
        self.assertEqual(
            {row["experiment_id"] for row in
             sessions.experiment_evidence_for_evaluation(session_id, "eval-shared")},
            {base["id"], same_config["id"]},
        )

    def test_reproduce_experiment_creates_awaiting_child_without_copying_evidence(self):
        sessions, session_id = self._sessions("reproduce-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
            approved = sessions.approve_plan(created["id"], 1)
        self._insert_evaluation(sessions, session_id, "eval-source", status="completed", delta=0.02)
        source_detail = self._record_with_time(
            sessions, "2026-01-02T00:00:00+00:00",
            created["id"], 1, session_id, "eval-source",
        )
        self.assertEqual(source_detail["run_status"], "completed")
        self.assertEqual(len(source_detail["evidence"]), 1)

        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            child = sessions.reproduce_experiment(created["id"])
        self.assertNotEqual(child["id"], created["id"])
        self.assertRegex(child["id"], r"^exp-[0-9a-f]{8}$")
        self.assertEqual(child["parent_experiment_id"], created["id"])
        self.assertEqual(child["source_session_id"], session_id)
        self.assertEqual(child["plan_status"], "awaiting_confirmation")
        self.assertEqual(child["run_status"], "idle")
        self.assertEqual(child["stage"], "Awaiting confirmation")
        self.assertEqual(child["active_revision"], 1)
        self.assertEqual(child["title"], created["title"])
        self.assertEqual(child["active_plan"]["hypothesis"], approved["active_plan"]["hypothesis"])
        self.assertEqual(child["active_plan"]["protocol"], approved["active_plan"]["protocol"])
        self.assertEqual(child["active_plan"]["scope_snapshot"], approved["active_plan"]["scope_snapshot"])
        self.assertEqual(child["active_plan"]["state"], "awaiting_confirmation")
        self.assertIsNone(child["active_plan"]["approved_at"])
        self.assertEqual(child["revisions"][0]["created_from"], "reproduce")
        self.assertEqual(child["revisions"][0]["state"], "awaiting_confirmation")
        self.assertIsNone(child["revisions"][0]["approved_at"])
        self.assertNotEqual(child["active_plan_id"], created["active_plan_id"])
        self.assertEqual(child["evidence"], [])
        self.assertEqual(child["artifacts"], [])
        self.assertIsNone(child["primary_metric"])
        self.assertEqual(child["duplicate_of"], created["id"])
        source_after = sessions.get_experiment(created["id"])
        self.assertEqual(len(source_after["evidence"]), 1)
        self.assertEqual(source_after["run_status"], "completed")

        matching_session = sessions.create(
            deepcopy(self.scope), {"name": "test-model", "base_url": ""},
        )
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            other_child = sessions.reproduce_experiment(
                created["id"], target_session_id=matching_session,
            )
        self.assertEqual(other_child["parent_experiment_id"], created["id"])
        self.assertEqual(other_child["source_session_id"], matching_session)
        self.assertEqual(other_child["plan_status"], "awaiting_confirmation")
        self.assertEqual(other_child["evidence"], [])
        self.assertEqual(other_child["artifacts"], [])

    def test_reproduce_experiment_rejects_missing_or_mismatched_targets_without_children(self):
        sessions, session_id = self._sessions("reproduce-reject-store")
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            created = sessions.create_research_plan(session_id, deepcopy(self.plan))
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            with self.assertRaisesRegex(ValueError, "approved"):
                sessions.reproduce_experiment(created["id"])
            sessions.approve_plan(created["id"], 1)

        before = len(sessions.list_experiments())
        with self.assertRaisesRegex(ValueError, "Unknown experiment"):
            sessions.reproduce_experiment("exp-missing")
        with self.assertRaisesRegex(ValueError, "Unknown target research session"):
            sessions.reproduce_experiment(created["id"], target_session_id="missing-session")

        mismatch_session = sessions.create(
            deepcopy(self.scope) | {"universe": "NASDAQ 100"},
            {"name": "test-model", "base_url": ""},
        )
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            with self.assertRaisesRegex(ValueError, "scope snapshot"):
                sessions.reproduce_experiment(
                    created["id"], target_session_id=mismatch_session,
                )
        self.assertEqual(len(sessions.list_experiments()), before)

        with sessions._db() as db:
            db.execute(
                "UPDATE experiments SET source_session_id=NULL WHERE id=?",
                (created["id"],),
            )
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            with self.assertRaisesRegex(ValueError, "source session"):
                sessions.reproduce_experiment(created["id"])
        self.assertEqual(len(sessions.list_experiments()), before)

    def test_compare_experiments_projects_summaries_and_ordered_diff(self):
        sessions, session_id = self._sessions("compare-store")
        base_plan = deepcopy(self.plan)
        current_plan = deepcopy(self.plan) | {
            "hypothesis": "A different smoothing hypothesis.",
            "validation": {"start": "2020-01-01", "end": "2021-06-30"},
            "variant": {
                "op": "negate",
                "input": {"op": "ts_std", "feature": "return_5d", "window": 7},
            },
        }
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            base = sessions.create_research_plan(session_id, base_plan)
            sessions.approve_plan(base["id"], 1)
            current = sessions.create_research_plan(session_id, current_plan)
            sessions.approve_plan(current["id"], 1)
        self._insert_evaluation(sessions, session_id, "eval-base", status="completed", delta=0.02)
        self._insert_evaluation(sessions, session_id, "eval-current", status="completed", delta=0.01)
        self._record_with_time(
            sessions, "2026-01-02T00:00:00+00:00", base["id"], 1, session_id, "eval-base",
        )
        self._record_with_time(
            sessions, "2026-01-02T00:01:00+00:00", current["id"], 1, session_id, "eval-current",
        )

        compared = sessions.compare_experiments([base["id"], current["id"]])
        self.assertEqual(set(compared), {"base", "current", "diff"})
        for key, created in (("base", base), ("current", current)):
            projection = compared[key]
            self.assertEqual(projection["id"], created["id"])
            self.assertIsNone(projection["duplicate_of"])
            self.assertEqual(projection["evidence_count"], 1)
            self.assertEqual([check["name"] for check in projection["checks"]], list(CHECKS))
            self.assertIsNotNone(projection["primary_metric"])
            self.assertIn("text", projection["primary_metric"])
            self.assertIn("value", projection["primary_metric"])
            self.assertNotIn("control", projection["protocol"])
            self.assertNotIn("variant", projection["protocol"])
        self.assertEqual(compared["base"]["primary_metric"]["value"], 0.02)
        self.assertEqual(compared["current"]["primary_metric"]["value"], 0.01)

        diff = compared["diff"]
        self.assertEqual([row["field"] for row in diff], [
            "hypothesis", "protocol", "windows", "primary_metric",
            "plan_fingerprint", "config_fingerprint", "dataset_fingerprint",
            "code_version", "duplicate_of", "evidence_count", "primary_metric_value",
        ])
        rows = {row["field"]: row for row in diff}
        self.assertTrue(rows["hypothesis"]["changed"])
        self.assertEqual(rows["hypothesis"]["base"], base_plan["hypothesis"])
        self.assertEqual(rows["hypothesis"]["current"], current_plan["hypothesis"])
        self.assertTrue(rows["protocol"]["changed"])
        self.assertTrue(rows["windows"]["changed"])
        self.assertFalse(rows["primary_metric"]["changed"])
        self.assertTrue(rows["plan_fingerprint"]["changed"])
        self.assertTrue(rows["config_fingerprint"]["changed"])
        self.assertFalse(rows["dataset_fingerprint"]["changed"])
        self.assertFalse(rows["code_version"]["changed"])
        self.assertFalse(rows["duplicate_of"]["changed"])
        self.assertFalse(rows["evidence_count"]["changed"])
        self.assertTrue(rows["primary_metric_value"]["changed"])
        self.assertAlmostEqual(rows["primary_metric_value"]["base"]["value"], 0.02)
        self.assertEqual(rows["primary_metric_value"]["base"]["text"], "+0.0200")
        self.assertAlmostEqual(rows["primary_metric_value"]["current"]["value"], 0.01)
        self.assertEqual(rows["primary_metric_value"]["current"]["text"], "+0.0100")
        serialized = json.dumps(compared)
        self.assertNotIn('"op"', serialized)
        self.assertNotIn("protocol_json", serialized)
        self.assertNotIn("scope_snapshot_json", serialized)

        for invalid in ([], [base["id"]], [base["id"], current["id"], base["id"]], "ab"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "two"):
                sessions.compare_experiments(invalid)
        with self.assertRaisesRegex(ValueError, "Unknown experiment"):
            sessions.compare_experiments([base["id"], "exp-missing"])

    def test_show_includes_session_experiment_summaries_and_keeps_existing_fields(self):
        sessions, session_id = self._sessions("show-experiments-store")
        other_session = sessions.create(
            deepcopy(self.scope), {"name": "test-model", "base_url": ""},
        )
        with patch("alphax.research_session.code_version_snapshot", return_value="a" * 40):
            mine = sessions.create_research_plan(session_id, deepcopy(self.plan))
            sessions.create_research_plan(other_session, deepcopy(self.plan) | {
                "variant": {
                    "op": "negate",
                    "input": {"op": "ts_std", "feature": "return_5d", "window": 7},
                },
            })
        shown = sessions.show(session_id)
        for key in ("turns", "evaluations", "experiments", "branch", "branches", "compaction"):
            self.assertIn(key, shown)
        self.assertEqual([item["id"] for item in shown["experiments"]], [mine["id"]])
        summary = shown["experiments"][0]
        self.assertEqual(summary["source_session_id"], session_id)
        self.assertEqual(summary["plan_status"], "awaiting_confirmation")
        self.assertIn("duplicate_of", summary)


if __name__ == "__main__":
    unittest.main()
