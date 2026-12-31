"""The standalone example leaves inspectable artifacts and refuses overwrite."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from .test_temporal import run_cli


class OfflineExampleTests(unittest.TestCase):
    def test_data_only_has_no_pipeline_results(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "input"
            run_cli("run_offline_example.py", "--output-dir", output, "--data-only")
            self.assertTrue((output / "features.csv").exists())
            self.assertTrue((output / "calendar.csv").exists())
            self.assertFalse((output / "pipeline").exists())

    def test_persistent_example_and_existing_output_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "example"
            run_cli("run_offline_example.py", "--output-dir", output)
            self.assertEqual(json.loads((output / "pipeline/status.json").read_text())["status"], "completed")
            summary = json.loads((output / "pipeline/summary.json").read_text())
            self.assertGreater(summary["holdout_invested_days"], 0)
            self.assertIn("SYNTHETIC DATA", (output / "README.txt").read_text())
            before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in output.rglob("*") if p.is_file()}
            result = run_cli("run_offline_example.py", "--output-dir", output, check=False)
            self.assertNotEqual(result.returncode, 0)
            after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in output.rglob("*") if p.is_file()}
            self.assertEqual(before, after)

            replay = Path(directory) / "replay"
            run_cli("run_offline_example.py", "--output-dir", replay)
            for relative in ("features.csv", "calendar.csv", "candidates.json",
                             "pipeline/screener_holdout/predictions.csv",
                             "pipeline/trader/holdout_returns.csv", "pipeline/trader/holdout_positions.csv"):
                with self.subTest(artifact=relative):
                    self.assertEqual((output / relative).read_bytes(), (replay / relative).read_bytes())
            repeated_summary = json.loads((replay / "pipeline/summary.json").read_text())
            # Snapshot and frozen-decision hashes cover run-specific provenance.
            for report in (summary, repeated_summary):
                report.pop("selection_sha256")
                for round_record in report["rounds"]:
                    round_record.pop("snapshot_sha256")
            self.assertEqual(summary, repeated_summary)
            first, second = (json.loads((root / "pipeline/manifest.json").read_text())
                             for root in (output, replay))
            self.assertEqual(first["experiment_fingerprint"], second["experiment_fingerprint"])
            self.assertNotEqual(first["run_id"], second["run_id"])
