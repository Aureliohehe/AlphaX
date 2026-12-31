import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from alphax.ledger import (ExperimentSpec, attempt, audit, database, file_hash, history,
                           record_promotion, show)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        env = patch.dict(os.environ, ALPHAX_LEDGER=str(self.root / "ledger.sqlite3"))
        env.start()
        self.addCleanup(env.stop)
        self.parts = dict(dataset_snapshot={"input": "v1"}, evaluation_protocol={"kind": "confirmation"},
                          universe="us", factor_expression={"a": 1, "b": 2}, model_config={"model": "ridge"},
                          execution_config={"rate": .01}, code_version="code", random_seed=42)
        self.spec = ExperimentSpec(**self.parts)

    def test_all_dimensions_and_immutable_canonical_json(self):
        self.assertEqual(self.spec.fingerprint, ExperimentSpec(**(self.parts | {
            "factor_expression": {"b": 2, "a": 1}})).fingerprint)
        for field, value in self.parts.items():
            changed = value | {"changed": True} if isinstance(value, dict) else 99
            self.assertNotEqual(self.spec.fingerprint, ExperimentSpec(**(self.parts | {field: changed})).fingerprint)
        self.parts["factor_expression"]["b"] = 999
        with attempt(self.spec, {}) as run:
            self.assertEqual(history()[0]["status"], "running")
        self.assertEqual(show(run.id)["definition"]["factor_expression"]["b"], 2)
        with self.assertRaises(sqlite3.IntegrityError), database() as db:
            db.execute("DELETE FROM specs")
        with self.assertRaises(ValueError):
            ExperimentSpec(**(self.parts | {"random_seed": float("nan")}))

    def test_failed_interrupted_and_successful_retries_share_spec(self):
        for exc in (ValueError, KeyboardInterrupt):
            with self.assertRaises(exc), attempt(self.spec, {"session": 1}) as run:
                run.evidence("test", {"n": 1}, "control", {"ic": 0})
                raise exc("not stored")
        with attempt(self.spec, {"session": 2}):
            pass
        rows = history(self.spec.fingerprint)
        self.assertEqual([r["status"] for r in rows], ["failed", "interrupted", "completed"])
        self.assertEqual(len({r["run_id"] for r in rows}), 3)
        self.assertNotIn("not stored", json.dumps(rows))
        self.assertEqual(sum(r["evidence_count"] for r in rows), 0)
        self.assertEqual(audit()[0]["without_evidence"], 1)

    def test_decision_requires_baseline_and_local_evidence(self):
        with attempt(self.spec, {}) as run:
            missing = run.evidence("1d", {"n": 3}, None, {"ic": float("nan")})
            with self.assertRaises(ValueError):
                run.decide(missing, "promoted", "no baseline")
        self.assertIsNone(show(run.id)["evidence"][0]["metrics"]["ic"])
        self.assertEqual(audit()[0]["evidence_without_baseline"], 1)
        with attempt(self.spec, {}) as other:
            with self.assertRaises(ValueError):
                other.decide(missing, "rejected", "foreign run")

    def test_verified_promotion_artifact_integrity_and_input_matches(self):
        path = self.root / "report.json"
        path.write_text("{}")
        sha = file_hash(path)
        with attempt(self.spec, {}) as run:
            run.artifacts([path])
            evidence = run.evidence("member", {"paired": 30}, "control", {"p": .001})
            run.decide(evidence, "passed", "Holm")
        self.assertFalse(record_promotion("member", "wrong"))
        self.assertTrue(record_promotion("member", sha))
        self.assertTrue(record_promotion("member", sha))
        result = show(run.id, verify=True)
        self.assertEqual(result["artifacts"][0]["integrity"], "ok")
        self.assertEqual([d["action"] for d in result["evidence"][0]["decisions"]], ["passed", "promoted"])
        with attempt(ExperimentSpec(**(self.parts | {"dataset_snapshot": {"input": sha}})), {}) as child:
            pass
        self.assertEqual(show(child.id)["input_matches"]["input"], [run.id])
        path.write_text("edited")
        self.assertEqual(show(run.id, True)["artifacts"][0]["integrity"], "changed")
        path.unlink()
        self.assertEqual(show(run.id, True)["artifacts"][0]["integrity"], "missing")

    def test_failed_publication_rolls_back_evidence_and_records_failure(self):
        with self.assertRaises(sqlite3.IntegrityError), attempt(self.spec, {}) as run:
            for _ in range(2):
                run.evidence("duplicate", {"n": 10}, "base", {"ic": 0})
        self.assertEqual(show(run.id)["status"], "failed")
        self.assertEqual(show(run.id)["evidence"], [])

    def test_hard_exit_is_recoverable_but_active_run_is_untouched(self):
        from alphax.ledger import recover
        import subprocess
        import sys
        script = ("from alphax.ledger import ExperimentSpec, attempt\nimport os\n"
                  f"with attempt(ExperimentSpec(**{self.parts!r}), {{}}): os._exit(9)")
        with attempt(self.spec, {}):
            self.assertEqual(subprocess.run([sys.executable, "-c", script]).returncode, 9)
            self.assertEqual(len(recover()), 1)
            self.assertEqual(recover(), [])
            self.assertEqual([row["status"] for row in history()], ["running", "interrupted"])

    def test_sealed_completion_is_not_counted_as_missing_evidence(self):
        with attempt(self.spec, {"sealed": True}):
            pass
        self.assertEqual(audit()[0]["sealed"], 1)
        self.assertEqual(audit()[0]["without_evidence"], 0)

    def test_partial_model_roster_cannot_publish_success(self):
        from alphax.ledger_adapters import pool_results
        with self.assertRaisesRegex(ValueError, "roster"), attempt(self.spec, {}) as run:
            pool_results(run, {"tests": [{"id": "winner"}]}, {"candidates": ["winner", "loser"]})
        self.assertEqual(show(run.id)["status"], "failed")
