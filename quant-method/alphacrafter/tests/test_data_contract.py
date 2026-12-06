"""Explicit raw-label dates, reference calendars and metadata leakage tests."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd

# temporal installs the sibling standalone-script directory on sys.path.
from temporal import TEMPORAL_POLICY_VERSION, META_COLUMNS, label_end_dates, purged_mask, visible_panel
from data_contract import (
    calendar_audit, forward_labels, is_feature_column, read_calendar,
    resolve_label_ends,
)
from build_features import add_features
from train_xgboost_qlib import load_frame
from run_alpha158_model_diagnostic import candidate_features, fold_masks, daily_metrics
from audit_sp500_universe import audit as audit_sp500_universe, snapshot_entries
from compare_alpha158_qlib import compare as compare_qlib_fields
from trader_lite import TraderConfig, load_inputs, simulate
from .test_temporal import fixture_panel, run_cli


HERE = Path(__file__).resolve().parents[1]
RESEARCH_BUILDER = HERE.parent / "machine-learn" / "build_research_bundle.py"


def raw_panel(periods=180):
    rng = np.random.default_rng(8)
    dates = pd.bdate_range("2020-01-01", periods=periods)
    close = 100 * np.exp(np.cumsum(rng.normal(0, .01, len(dates))))
    return pd.DataFrame({
        "date": dates, "ticker": "A", "open": close * .999,
        "high": close * 1.01, "low": close * .99, "close": close,
        "adj_close": close, "volume": rng.integers(1000, 10000, len(dates)),
    })


def explicit_panel(periods=100):
    panel = fixture_panel(periods)
    for horizon, targets in ((1, ("target_1d", "target_open_close")), (5, ("target_5d", "target_open_close_5d"))):
        ends = label_end_dates(panel, horizon)
        panel[f"label_end_{horizon}d"] = ends
        panel.loc[ends.isna(), list(targets)] = np.nan
    return panel


class ResearchBundleTests(unittest.TestCase):
    def test_bundle_preserves_membership_and_passes_formal_preflight_after_review(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dates = pd.bdate_range("2027-01-04", periods=100)
            quotes = pd.concat([raw_panel(100).assign(date=dates, security_id=sid, quote_status="traded")
                                for sid in ("001", "002")], ignore_index=True)
            paused = quotes["security_id"].eq("001") & quotes["date"].eq(dates[35])
            quotes.loc[paused, "quote_status"] = "no_trade"
            quotes.loc[paused, ["open", "high", "low", "close", "adj_close", "volume"]] = np.nan
            quotes = quotes.loc[~(quotes["security_id"].eq("002") & quotes["date"].eq(dates[94]))]
            quotes.to_csv(root / "quotes.csv", index=False)
            members = pd.DataFrame({"date": dates[10:90], "security_id": ["001"] * 47 + ["002"] * 33})
            members.to_csv(root / "members.csv", index=False)
            pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
            day = lambda index: str(dates[index].date())
            args = ["--quotes", root / "quotes.csv", "--membership", root / "members.csv",
                    "--calendar", root / "calendar.csv", "--start", day(10), "--end", day(89)]
            target = root / "bundle"
            run_cli(RESEARCH_BUILDER, *args, "--output-dir", target)
            manifest = json.loads((target / "intake_manifest.json").read_text())
            self.assertEqual(manifest["status"], "built_pending_independent_review")
            self.assertEqual(manifest["no_trade_member_rows"], 1)
            self.assertEqual(manifest["label_padding_through"], day(94))
            panel = pd.read_csv(target / "features.csv.gz").set_index("date")
            self.assertEqual(len(panel), len(members))
            self.assertEqual(panel.loc[day(56), "ticker"], "sid:001")
            self.assertEqual(panel.loc[day(57), "ticker"], "sid:002")
            self.assertTrue(pd.isna(panel.loc[day(35), "return_1d"]))
            self.assertTrue(pd.isna(panel.loc[day(36), "return_1d"]))
            self.assertTrue(pd.isna(panel.loc[day(34), "target_open_close"]))
            self.assertTrue(pd.isna(panel.loc[day(35), "target_open_close"]))
            self.assertEqual(panel.loc[day(56), "label_end_5d"], day(61))
            self.assertTrue(pd.notna(panel.loc[day(56), "target_open_close_5d"]))
            self.assertTrue(pd.notna(panel.loc[day(57), "return_20d"]))
            self.assertEqual(panel.loc[day(89), "label_end_5d"], day(94))
            self.assertTrue(pd.isna(panel.loc[day(89), "target_open_close_5d"]))

            review_path = target / "review.template.json"
            pipeline_args = [
                "--formal-research", "--input", target / "features.csv.gz",
                "--calendar", target / "calendar.csv", "--historical-membership", target / "membership.csv",
                "--train-start", day(10), "--initial-as-of", day(49),
                "--selection-start", day(50), "--selection-end", day(64),
                "--holdout-start", day(65), "--holdout-end", day(89),
                "--min-train-sessions", "20", "--admission-sessions", "20",
                "--output-dir", root / "run", "--dry-run",
            ]
            blocked = run_cli("run_pipeline.py", *pipeline_args, "--data-review", review_path, check=False)
            self.assertIn("requires an evidence reference", blocked.stderr)
            review = json.loads(review_path.read_text())
            review["evidence"] = dict.fromkeys(review["evidence"], "Synthetic fixture evidence")
            approved = root / "review.json"
            approved.write_text(json.dumps(review))
            result = json.loads(run_cli("run_pipeline.py", *pipeline_args, "--data-review", approved).stdout)
            self.assertEqual(result["research_data_audit"]["member_rows_compared"], len(members))

            other = root / "second_bundle"
            run_cli(RESEARCH_BUILDER, *args, "--output-dir", other)
            self.assertEqual((other / "features.csv.gz").read_bytes(), (target / "features.csv.gz").read_bytes())
            blocked = run_cli(RESEARCH_BUILDER, *args, "--output-dir", target, check=False)
            self.assertIn("Output directory already exists", blocked.stderr)
            quotes.loc[~paused].to_csv(root / "quotes.csv", index=False)
            blocked = run_cli(RESEARCH_BUILDER, *args, "--output-dir", root / "incomplete", check=False)
            self.assertIn("Missing quote status for 1 member sessions", blocked.stderr)
            self.assertFalse((root / "incomplete").exists())


class FormalResearchTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.panel = explicit_panel(70)
        dates = self.panel["date"].drop_duplicates().reset_index(drop=True)
        self.paths = {name: root / f"{name}.csv"
                      for name in ("panel", "calendar", "historical_membership")}
        self.panel.to_csv(self.paths["panel"], index=False)
        self.panel[["date", "ticker"]].to_csv(self.paths["historical_membership"], index=False)
        dates.to_csv(self.paths["calendar"], index=False)
        self.review = root / "review.json"
        self.output = root / "run"
        self.args = [
            "--input", self.paths["panel"], "--calendar", self.paths["calendar"],
            "--output-dir", self.output, "--formal-research",
            "--train-start", dates.iloc[2].date(), "--initial-as-of", dates.iloc[44].date(),
            "--selection-start", dates.iloc[45].date(), "--selection-end", dates.iloc[54].date(),
            "--holdout-start", dates.iloc[55].date(), "--holdout-end", dates.iloc[64].date(),
            "--admission-sessions", "20", "--min-train-sessions", "20",
            "--maintenance-days", "90", "--max-pairs", "0", "--max-temporal", "0",
        ]
        self.bundle = ["--historical-membership", self.paths["historical_membership"],
                       "--data-review", self.review]
        self.write_review()

    def write_review(self):
        self.review.write_text(json.dumps({
            "schema_version": 1,
            "sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in self.paths.items()},
            "evidence": dict.fromkeys(
                ("historical_membership", "quotes_and_delistings", "corporate_actions", "calendar", "review"),
                "Synthetic fixture only",
            ),
        }))

    def test_formal_run_publishes_evidence_and_dry_run_leaves_no_outputs(self):
        result = run_cli("run_pipeline.py", *self.args, *self.bundle, "--dry-run")
        plan = json.loads(result.stdout)
        audit = plan["research_data_audit"]
        self.assertEqual(audit["member_rows_compared"], 65 * 16)
        self.assertTrue(plan["require_explicit_label_dates"])
        self.assertFalse(self.output.exists())
        run_cli("run_pipeline.py", *self.args, *self.bundle)
        summary = json.loads((self.output / "summary.json").read_text())
        self.assertEqual(summary["research_data_audit"], audit)
        manifest = json.loads((self.output / "manifest.json").read_text())
        self.assertEqual(manifest["inputs"]["historical_membership"]["sha256"], audit["sha256"]["historical_membership"])
        self.assertIn("data_review", manifest["inputs"])
        catalog, = json.loads(run_cli("list_experiments.py", self.output).stdout)
        self.assertEqual(catalog["research_data_mode"], "formal_research")

    def test_formal_run_rejects_missing_changed_or_inconsistent_inputs(self):
        result = run_cli("run_pipeline.py", *self.args, "--dry-run", check=False)
        self.assertIn("Formal research requires", result.stderr)
        members = self.panel[["date", "ticker"]].copy()
        # A different member before train-start can still affect rolling features.
        members.loc[0, "ticker"] = "EXITED"
        members.to_csv(self.paths["historical_membership"], index=False)
        result = run_cli("run_pipeline.py", *self.args, *self.bundle, "--dry-run", check=False)
        self.assertIn("Data review hashes must match", result.stderr)
        self.write_review()
        result = run_cli("run_pipeline.py", *self.args, *self.bundle, check=False)
        self.assertIn("1 missing member rows and 1 non-member rows", result.stderr)
        self.panel[["date", "ticker"]].to_csv(self.paths["historical_membership"], index=False)
        self.panel.loc[0, "label_end_1d"] = self.panel.loc[0, "label_end_5d"]
        self.panel.to_csv(self.paths["panel"], index=False)
        self.write_review()
        result = run_cli("run_pipeline.py", *self.args, *self.bundle, "--dry-run", check=False)
        self.assertIn("label_end_1d does not match", result.stderr)
        self.assertFalse(self.output.exists())

    def test_compare_completed_formal_runs_and_reject_mismatches(self):
        root = self.output.parent
        self.panel["constant"] = 1.
        self.panel.to_csv(self.paths["panel"], index=False)
        self.write_review()
        hashes = {}
        for arm, feature in (("control", "constant"), ("agent", "feature_x")):
            candidates = root / f"{arm}.json"
            candidates.write_text(json.dumps([{
                "candidate_id": arm, "op": "feature", "features": [feature],
                "hypothesis": "Synthetic comparison fixture",
            }]))
            hashes[arm] = hashlib.sha256(candidates.read_bytes()).hexdigest()
            run_cli("run_pipeline.py", *self.args, *self.bundle, "--output-dir", root / arm,
                    "--candidate-file", candidates, "--configs", ".8,0,2,2")
        plan = json.loads((root / "control/plan.json").read_text())
        protocol = root / "protocol.json"
        record = {
            "schema_version": 1, "candidate_sha256": hashes, "candidate_budget_per_arm": 1,
            "frozen_on": plan["initial_as_of_effective"], "holdout": plan["holdout"],
            "generation_records": {"control": "synthetic control", "agent": "synthetic agent"},
            "block_sessions": 2,
        }
        protocol.write_text(json.dumps(record))
        args = ["--control", root / "control", "--agent", root / "agent", "--protocol", protocol]
        result = json.loads(run_cli("compare_holdout_runs.py", *args).stdout)
        self.assertGreater(result["agent_minus_control"]["cumulative_return"], 0)
        self.assertEqual(result["generation_audit"], {"status": "legacy_unverified"})
        self.assertEqual(result["arms"]["control"]["cash_days"], result["paired_sessions"])
        self.assertEqual(len(result["cumulative_return_difference_95pct_block_interval"]), 2)
        self.assertEqual(result["protocol_sha256"], hashlib.sha256(protocol.read_bytes()).hexdigest())

        record["frozen_on"] = plan["holdout"]["start"]
        protocol.write_text(json.dumps(record))
        result = run_cli("compare_holdout_runs.py", *args, check=False)
        self.assertIn("frozen by the initial cutoff", result.stderr)
        record["frozen_on"] = plan["initial_as_of_effective"]
        protocol.write_text(json.dumps(record))
        run_cli("run_pipeline.py", *self.args, *self.bundle, "--output-dir", root / "different_cost",
                "--candidate-file", root / "agent.json", "--configs", ".8,0,2,2", "--cost-rate", ".001")
        result = run_cli("compare_holdout_runs.py", *args, "--agent", root / "different_cost", check=False)
        self.assertIn("Runs use different config", result.stderr)
        with (root / "agent/trader/holdout_returns.csv").open("a") as stream:
            stream.write("\n")
        result = run_cli("compare_holdout_runs.py", *args, check=False)
        self.assertIn("File has changed since checkpoint", result.stderr)

    def test_preregistered_comparison_checks_attempts_and_pins_protocol(self):
        root = self.output.parent
        paths = {arm: root / f"{arm}-generation.json" for arm in ("control", "agent")}
        plan = json.loads(run_cli("run_pipeline.py", *self.args, *self.bundle, "--dry-run").stdout)
        cutoff = plan["initial_as_of_effective"]
        protocol = root / "protocol.json"
        record = {"schema_version": 2, "candidate_sha256": {}, "candidate_budget_per_arm": 2,
                  "frozen_on": cutoff, "holdout": plan["holdout"], "generation_records": {}}
        archives = {}
        for arm in paths:
            candidates = root / f"{arm}.json"
            candidates.write_text(json.dumps({"candidates": [{
                "candidate_id": arm, "op": "feature", "features": ["feature_x"], "hypothesis": "Synthetic comparison",
            }]}))
            record["candidate_sha256"][arm] = hashlib.sha256(candidates.read_bytes()).hexdigest()
            archives[arm] = {"schema_version": 1, "arm": arm, "frozen_on": cutoff,
                             "candidate_file": candidates.name,
                             "attempts": [{"slot": 1, "outcome": "selected", "candidate_id": arm},
                                          {"slot": 2, "outcome": "unfilled"}]}

        def archive_protocol():
            for arm, path in paths.items():
                path.write_text(json.dumps(archives[arm]))
                record["generation_records"][arm] = {"path": path.name,
                                                     "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            protocol.write_text(json.dumps(record))

        def run_args(arm):
            return [*self.args, *self.bundle, "--output-dir", root / arm, "--candidate-file", root / f"{arm}.json",
                    "--comparison-protocol", protocol, "--configs", ".8,0,2,2"]

        unfilled = archives["agent"]["attempts"].pop()
        archive_protocol()
        result = run_cli("run_pipeline.py", *run_args("agent"), "--dry-run", check=False)
        self.assertIn("same number of recorded candidate attempts", result.stderr)
        archives["agent"]["attempts"].append(unfilled)
        archives["agent"]["attempts"][0]["candidate_id"] = "different"
        archive_protocol()
        result = run_cli("run_pipeline.py", *run_args("agent"), "--dry-run", check=False)
        self.assertIn("selected attempts do not match", result.stderr)
        self.assertFalse((root / "agent").exists())
        archives["agent"]["attempts"][0]["candidate_id"] = "agent"
        archive_protocol()
        for arm in paths:
            run_cli("run_pipeline.py", *run_args(arm))
        args = ["--control", root / "control", "--agent", root / "agent", "--protocol", protocol]
        report = json.loads(run_cli("compare_holdout_runs.py", *args).stdout)
        self.assertEqual(report["generation_audit"]["status"], "verified_against_archive")
        self.assertEqual(report["generation_audit"]["arms"]["agent"]["attempted_slots"], 2)
        self.assertEqual(report["generation_audit"]["arms"]["agent"]["selected_candidates"], 1)

        protocol.write_text(json.dumps(record, indent=2))
        result = run_cli("compare_holdout_runs.py", *args, check=False)
        self.assertIn("must pin this comparison protocol", result.stderr)
        archive_protocol()
        paths["agent"].write_text("{}")
        result = run_cli("compare_holdout_runs.py", *args, check=False)
        self.assertIn("generation record SHA-256 mismatch", result.stderr)


class LabelDateTests(unittest.TestCase):
    def test_builder_dates_and_prices_align_before_feature_filtering(self):
        raw = raw_panel()
        result = add_features(raw)
        self.assertEqual(result["label_end_1d"].iloc[0], raw["date"].iloc[1])
        self.assertEqual(result["label_end_5d"].iloc[0], raw["date"].iloc[5])
        self.assertAlmostEqual(result["target_open_close_5d"].iloc[0], raw["close"].iloc[5] / raw["open"].iloc[1] - 1)
        self.assertTrue(result["label_end_5d"].tail(5).isna().all())
        # Delete an intermediate feature row; the raw target date must not move.
        filtered = result.drop(index=[1])
        ends = resolve_label_ends(filtered, 1, require_explicit=True)
        self.assertEqual(ends.iloc[0], raw["date"].iloc[1])
        legacy = resolve_label_ends(filtered.drop(columns=["label_end_1d"]), 1)
        self.assertEqual(legacy.iloc[0], raw["date"].iloc[2])

    def test_reference_calendar_does_not_shift_to_next_available_stock_quote(self):
        calendar = pd.bdate_range("2024-01-01", periods=8)
        dates = pd.Series(calendar.delete(1))
        close = pd.Series(np.arange(len(dates), dtype=float) + 100)
        labels = forward_labels(dates, close, close, calendar)
        self.assertEqual(labels["label_end_1d"].iloc[0], calendar[1])
        self.assertTrue(pd.isna(labels["target_1d"].iloc[0]))
        self.assertTrue(pd.isna(labels["target_open_close_5d"].iloc[0]))
        self.assertEqual(labels["label_end_5d"].iloc[0], calendar[5])
        self.assertAlmostEqual(labels["target_5d"].iloc[0], 104 / 100 - 1)
        # The no-calendar path preserves the original next-observation horizon.
        legacy = forward_labels(dates, close, close)
        self.assertEqual(legacy["label_end_1d"].iloc[0], calendar[2])
        self.assertAlmostEqual(legacy["target_1d"].iloc[0], .01)

    def test_explicit_maturity_survives_asof_truncation_and_purge(self):
        panel = explicit_panel(20)
        cutoff = sorted(panel["date"].unique())[9]
        visible = visible_panel(panel, cutoff)
        ends = resolve_label_ends(visible, 5, True)
        self.assertTrue((ends[visible["date"] == cutoff] > cutoff).all())
        mask = purged_mask(visible["date"], ends, visible["date"].min(), cutoff, cutoff)
        self.assertEqual(int(mask.sum()), 5 * 16)

    def test_bad_metadata_fails_closed_and_never_falls_back_per_row(self):
        panel = explicit_panel(10).iloc[:16].copy()
        for bad in (None, "not a date", "2021-11-01", "2021-11-02T01:00:00", "2021-11-02T00:00:00Z"):
            changed = panel.copy()
            changed["label_end_1d"] = bad
            with self.subTest(value=bad), self.assertRaises(ValueError):
                resolve_label_ends(changed, 1)
        changed = panel.copy()
        changed["label_end_5d"] = changed["label_end_1d"]
        with self.assertRaisesRegex(ValueError, "Five-session"):
            resolve_label_ends(changed, 5)
        with self.assertRaisesRegex(ValueError, "strict label-date"):
            resolve_label_ends(panel.drop(columns=["label_end_1d"]), 1, True)

    def test_reference_rejects_observation_horizons_that_skip_market_sessions(self):
        dates = pd.to_datetime(["2024-01-02", "2024-01-04"])
        frame = pd.DataFrame({"date": dates, "ticker": "A", "label_end_1d": [dates[1], pd.NaT]})
        with self.assertRaisesRegex(ValueError, "reference market sessions"):
            resolve_label_ends(frame, 1, True, pd.bdate_range("2024-01-01", periods=6))

    def test_label_metadata_is_excluded_from_all_model_features(self):
        self.assertIn("label_end_1d", META_COLUMNS)
        self.assertIn("label_end_5d", META_COLUMNS)
        for name in ("label_end_1d", "label_end_5d", "label_end_extra", "target_extra"):
            self.assertFalse(is_feature_column(name))
        with tempfile.TemporaryDirectory() as tmp:
            panel = explicit_panel(10)
            panel["open_close_return"] = .01
            panel["split"] = "train"
            panel["label_end_extra"] = "2099-01-01"
            path = Path(tmp) / "features.csv"
            panel.to_csv(path, index=False)
            _, columns = load_frame(path)
            self.assertFalse(any(name.startswith(("label_end_", "target_")) for name in columns))
            self.assertIn("feature_x", columns)

    def test_raw_duplicates_are_rejected_not_silently_deduplicated(self):
        raw = raw_panel(10)
        with self.assertRaisesRegex(ValueError, "unique"):
            add_features(pd.concat([raw, raw.iloc[:1]]))


class CalendarTests(unittest.TestCase):
    def test_audit_detects_missing_entire_sessions_and_non_sessions(self):
        reference = pd.bdate_range("2024-01-01", periods=10)
        observed = pd.Series(reference.delete(3).tolist() + [pd.Timestamp("2024-01-06")])
        audit = calendar_audit(observed, reference, reference[0], reference[-1])
        self.assertEqual(audit["missing_sessions"], ["2024-01-04"])
        self.assertEqual(audit["unexpected_sessions"], ["2024-01-06"])
        self.assertFalse(audit["matches_reference"])

    def test_snapshot_membership_audit_detects_pre_entry_and_never_certifies_pit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dates = pd.bdate_range("2022-12-26", periods=4)
            pd.DataFrame({"Symbol": ["A", "B"], "Date added": [dates[2], dates[0]]}).to_csv(root / "members.csv", index=False)
            pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
            frame = pd.DataFrame({"date": list(dates) * 2, "ticker": ["A"] * 4 + ["B"] * 4})
            frame.to_csv(root / "features.csv", index=False)
            result = audit_sp500_universe(root / "features.csv", root / "members.csv", root / "calendar.csv")
            self.assertEqual(result["feature_rows_before_current_snapshot_date_added"], 2)
            self.assertFalse(result["historical_membership_complete"])
            self.assertEqual(result["status"], "not_point_in_time_certified")
            self.assertTrue(result["calendar_audit_after_feature_warmup"]["matches_reference"])
            pd.DataFrame({"Symbol": ["A", "A"], "Date added": [dates[0], dates[1]]}).to_csv(root / "members.csv", index=False)
            with self.assertRaisesRegex(ValueError, "unique"):
                snapshot_entries(root / "members.csv")

    def test_reference_requires_unique_sorted_dates_and_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "calendar.csv"
            for dates in (["2024-01-02", "2024-01-02"], ["2024-01-03", "2024-01-02"], ["2024-01-02T12:00:00"]):
                pd.DataFrame({"date": dates}).to_csv(path, index=False)
                with self.assertRaises(ValueError):
                    read_calendar(path)
        with self.assertRaisesRegex(ValueError, "cover"):
            calendar_audit(pd.Series(pd.bdate_range("2024-01-01", periods=10)), pd.bdate_range("2024-01-01", periods=5), "2024-01-01", "2024-01-20")

    def test_pipeline_warmup_allowance_only_exempts_contiguous_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = explicit_panel(70)
            dates = sorted(panel["date"].unique())
            pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
            date = lambda index: str(pd.Timestamp(dates[index]).date())
            args = [
                "--input", root / "features.csv", "--calendar", root / "calendar.csv",
                "--require-explicit-label-dates", "--train-start", date(0),
                "--initial-as-of", date(44), "--admission-sessions", "20",
                "--min-train-sessions", "20", "--selection-start", date(45),
                "--selection-end", date(54), "--holdout-start", date(55),
                "--holdout-end", date(64), "--output-dir", root / "dry", "--dry-run",
            ]
            panel.loc[panel["date"] >= dates[2]].to_csv(root / "features.csv", index=False)
            failed = run_cli("run_pipeline.py", *args, check=False)
            self.assertIn("Feature calendar mismatch", failed.stderr)
            failed = run_cli("run_pipeline.py", *args, "--allow-feature-warmup-sessions", "1", check=False)
            self.assertIn("Feature calendar mismatch", failed.stderr)
            success = run_cli("run_pipeline.py", *args, "--allow-feature-warmup-sessions", "2")
            audit = json.loads(success.stdout)["calendar_audit"]
            self.assertEqual(audit["feature_warmup_sessions"], 2)
            self.assertEqual(audit["first_feature_session"], date(2))
            self.assertFalse(audit["matches_reference"])
            self.assertTrue(audit["matches_reference_after_warmup"])
            panel.loc[(panel["date"] >= dates[2]) & (panel["date"] != dates[50])].to_csv(root / "features.csv", index=False)
            failed = run_cli("run_pipeline.py", *args, "--allow-feature-warmup-sessions", "2", check=False)
            self.assertIn("Feature calendar mismatch", failed.stderr)
            self.assertFalse((root / "dry").exists())

    def test_exact_end_and_calendar_allow_return_despite_filtered_execution_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dates = pd.bdate_range("2024-01-01", periods=4)
            pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
            # Features for execution day Jan 2 were filtered out, but its price
            # and the matching raw label were recorded when building the panel.
            frame = pd.DataFrame({
                "date": [dates[0], dates[2]], "ticker": ["A", "A"],
                "label_end_1d": [dates[1], dates[3]], "target_open_close": [.02, .01],
            })
            frame.to_csv(root / "features.csv", index=False)
            pd.DataFrame({"datetime": [dates[0]], "instrument": ["A"], "prediction": [1.]}).to_csv(root / "predictions.csv", index=False)
            loaded = load_inputs(root / "predictions.csv", root / "features.csv", as_of="2024-01-02", calendar_path=root / "calendar.csv", require_explicit_label_dates=True)
            self.assertEqual(loaded["execution_date"].iloc[0], dates[1])
            report, _ = simulate(loaded, TraderConfig(.8, 1., 1, 0), "2024-01-01", "2024-01-02", 0.)
            self.assertAlmostEqual(report["net_return"].iloc[0], .016)
            # The pipeline will still reject the missing full feature session:
            # a valid stored P&L is not evidence of complete signal coverage.
            audit = calendar_audit(frame["date"], pd.DatetimeIndex(dates), dates[0], dates[-1])
            self.assertFalse(audit["matches_reference"])


class ModelDiagnosticTests(unittest.TestCase):
    def test_curated_features_are_frozen_and_raw(self):
        source = HERE / "candidates_alpha158_curated_v1.json"
        features = candidate_features(source)
        self.assertEqual(len(features), 18)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            candidates = json.loads(source.read_text())
            candidates[0]["expression"] = {"op": "rank", "input": {"op": "feature", "feature": features[0]}}
            path.write_text(json.dumps(candidates))
            with self.assertRaisesRegex(ValueError, "raw, single-column"):
                candidate_features(path)

    def test_model_fold_purges_unsettled_labels_and_does_not_fit_validation(self):
        frame = explicit_panel(45).copy()
        dates = sorted(frame["date"].unique())
        # Fit must not use the last training signal whose next-day target
        # settles after training ends; validation's final signal also cannot
        # enter reported IC, though it is still predicted.
        iso = lambda i: str(pd.Timestamp(dates[i]).date())
        train, valid, scored = fold_masks(frame, iso(19), iso(20), iso(29))
        self.assertFalse(train[frame["date"] == dates[19]].any())
        self.assertTrue(valid[frame["date"] == dates[29]].all())
        self.assertFalse(scored[frame["date"] == dates[29]].any())
        changed = frame.copy()
        changed.loc[valid, "target_open_close"] = -999.
        again, _, _ = fold_masks(changed, iso(19), iso(20), iso(29))
        pd.testing.assert_series_equal(train, again)
        # No returned IC may consume unlabelled/unsettled rows.
        summary, daily = daily_metrics(frame, frame["feature_x"], scored)
        self.assertEqual(summary["rows"], int(scored.sum()))
        self.assertEqual(daily["date"].max(), iso(28))


class DataContractIntegrationTests(unittest.TestCase):
    def test_builder_exports_dates_calendar_manifest_and_protects_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw").mkdir()
            raw = raw_panel()
            raw.to_csv(root / "raw/A.csv", index=False)
            output = root / "features.csv.gz"
            command = [sys.executable, str(HERE.parent / "machine-learn/build_features.py"), "--input", str(root / "raw"), "--output", str(output)]
            subprocess.run(command, capture_output=True, text=True, check=True)
            panel = pd.read_csv(output, parse_dates=["date", "label_end_1d", "label_end_5d"])
            self.assertEqual(panel["date"].iloc[-1], raw["date"].iloc[-1])
            first_raw_position = raw.index[raw["date"] == panel["date"].iloc[0]][0]
            self.assertEqual(panel["label_end_5d"].iloc[0], raw["date"].iloc[first_raw_position + 5])
            manifest = json.loads((root / "features.csv.gz.manifest.json").read_text())
            self.assertEqual(manifest["schema_version"], "features-with-label-dates-v1")
            self.assertEqual(manifest["calendar_kind"], "observed_raw_union_not_exchange_verified")
            self.assertEqual(len(read_calendar(root / "features.csv.gz.calendar.csv")), len(raw))
            self.assertNotIn("label_end_1d", manifest["feature_columns"])
            prior = output.read_bytes()
            failed = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(prior, output.read_bytes())

    def test_qlib_comparator_flags_value_and_missingness_mismatch(self):
        index = pd.MultiIndex.from_tuples([("A", pd.Timestamp("2022-01-03")), ("A", pd.Timestamp("2022-01-04"))], names=["ticker", "date"])
        local = pd.DataFrame({"alpha158_kmid2": [1.0, np.nan]}, index=index)
        official = pd.DataFrame({"alpha158_kmid2": [1.1, 2.]}, index=index)
        metric = compare_qlib_fields(local, official, ["alpha158_kmid2"], atol=1e-4)["alpha158_kmid2"]
        self.assertEqual(metric["samples"], 1)
        self.assertEqual(metric["missing_mismatch"], 1)
        self.assertEqual(metric["rows_exceeding_tolerance"], 1)

    def test_miner_paper_label_mode_is_explicit_and_cannot_inherit_execution_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = explicit_panel(70)
            dates = sorted(panel["date"].unique())
            panel.to_csv(root / "features.csv", index=False)
            (root / "candidates.json").write_text(json.dumps([{
                "candidate_id": "x", "op": "feature", "features": ["feature_x"], "hypothesis": "fixture",
            }]))
            date = lambda index: str(pd.Timestamp(dates[index]).date())
            args = ["--input", root / "features.csv", "--candidate-file", root / "candidates.json",
                    "--require-explicit-label-dates", "--as-of", date(59),
                    "--train-start", date(0), "--train-end", date(29),
                    "--validation-start", date(30), "--validation-end", date(59),
                    "--backtest-start", date(60), "--backtest-end", date(60)]
            run_cli("miner_lite.py", *args, "--output-dir", root / "execution")
            self.assertEqual(json.loads((root / "execution/registry.json").read_text())["selection"]["target_sources"]["1d"], "target_open_close")
            run_cli("miner_lite.py", *args, "--label-mode", "paper_close", "--output-dir", root / "paper")
            sources = json.loads((root / "paper/registry.json").read_text())["selection"]["target_sources"]
            self.assertEqual(sources, {"1d": "target_1d", "5d": "target_5d"})
            snapshot = json.loads((root / "paper/snapshots" / (date(59) + ".json")).read_text())
            self.assertEqual(snapshot["temporal_audit"]["label_mode"], "paper_close")
            failed_screen = run_cli("screener_lite.py", "--input", root / "features.csv",
                                    "--library-history", root / "paper/snapshots", "--as-of", date(59),
                                    "--output-dir", root / "screen", check=False)
            self.assertIn("diagnostic only", failed_screen.stderr)
            failed = run_cli("miner_lite.py", *args, "--label-mode", "paper_close",
                             "--registry", root / "execution/registry.json", "--output-dir", root / "mismatch", check=False)
            self.assertIn("different label targets", failed.stderr)

    def test_execution_demo_harness_creates_real_positions_on_synthetic_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = explicit_panel(50)
            dates = sorted(panel["date"].unique())
            date = lambda i: str(pd.Timestamp(dates[i]).date())
            panel.to_csv(root / "features.csv", index=False)
            pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
            miner = root / "miner"
            miner.mkdir()
            (miner / "registry.json").write_text(json.dumps({"as_of": date(20), "generator": "llm_cluster:fixture:1", "accepted_count": 0}))
            (miner / "candidates.json").write_text(json.dumps([{
                "candidate_id": "fixture_factor", "features": ["feature_x"],
                "expression": {"op": "feature", "feature": "feature_x"}, "hypothesis": "synthetic only",
            }]))
            metric = {"mean_daily_ic": .01, "mean_daily_rank_ic": .02, "icir": .1, "rank_icir": .1,
                      "rank_ic_hit_ratio": .55, "coverage": 1., "turnover": .2}
            (miner / "candidate_metrics.json").write_text(json.dumps([{
                "candidate_id": "fixture_factor", "direction_from_train": 1,
                "gate_results": {"train_1d": False, "validation_1d": False, "train_5d": False, "validation_5d": False},
                "horizons": {"1": {"train": metric, "validation": metric}},
            }]))
            (miner / "llm_candidate_audit.json").write_text("[]")
            (miner / "temporal_audit.json").write_text(json.dumps({"label_mode": "execution"}))
            run_cli("run_agent_execution_demo.py", "--miner-dir", miner,
                    "--input", root / "features.csv", "--calendar", root / "calendar.csv",
                    "--admission-as-of", date(20), "--selection-start", date(21), "--selection-end", date(35),
                    "--output-dir", root / "demo")
            summary = json.loads((root / "demo/summary.json").read_text())
            self.assertEqual(summary["status"], "completed_exploratory_demo")
            self.assertEqual(summary["library_scope"], "retrospective_diagnostic")
            library = json.loads((root / "demo/factor_library_demo.json").read_text())
            self.assertEqual(library["library_scope"], "retrospective_diagnostic")
            self.assertNotEqual(library["factors"][0]["created_at_utc"][:10], date(20))
            self.assertFalse((root / "demo/snapshots").exists())
            self.assertGreater(summary["invested_days"], 0)
            self.assertGreater(summary["position_rows"], 0)
            self.assertTrue((pd.read_csv(root / "demo/trades_daily.csv")["transaction_cost"] > 0).any())

    def test_strict_miner_refuses_legacy_registry_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            explicit_panel().to_csv(root / "features.csv", index=False)
            (root / "registry.json").write_text(json.dumps({
                "temporal_policy_version": TEMPORAL_POLICY_VERSION, "as_of": "2021-11-01", "accepted_factors": [],
            }))
            result = run_cli("miner_lite.py", "--input", root / "features.csv", "--registry", root / "registry.json",
                             "--output-dir", root / "out", "--as-of", "2022-01-14", "--require-explicit-label-dates", check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("legacy/unknown label-date provenance", result.stderr)
            self.assertFalse((root / "out").exists())

    def test_strict_pipeline_and_calendar_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel = explicit_panel(70)
            dates = sorted(panel["date"].unique())
            panel.to_csv(root / "features.csv", index=False)
            pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
            (root / "candidates.json").write_text(json.dumps([{
                "candidate_id": "x", "op": "feature", "features": ["feature_x"], "hypothesis": "fixed fixture",
            }]))
            date = lambda index: str(pd.Timestamp(dates[index]).date())
            args = [
                "--input", root / "features.csv", "--candidate-file", root / "candidates.json",
                "--calendar", root / "calendar.csv", "--require-explicit-label-dates",
                "--train-start", date(0), "--initial-as-of", date(39),
                "--admission-sessions", "20", "--min-train-sessions", "20",
                "--selection-start", date(40), "--selection-end", date(49),
                "--holdout-start", date(50), "--holdout-end", date(59), "--configs", ".8,0,2,2",
            ]
            run_cli("run_pipeline.py", *args, "--output-dir", root / "ok")
            summary = json.loads((root / "ok/summary.json").read_text())
            self.assertTrue(summary["calendar_audit"]["matches_reference"])
            self.assertEqual(summary["label_end_source"], "explicit_raw_label_dates")
            self.assertGreater(summary["holdout_invested_days"], 0)
            audit = json.loads((root / "ok/miner" / date(39) / "temporal_audit.json").read_text())
            self.assertEqual(audit["label_end_source"]["5"], "explicit_raw_label_dates")
            frozen = (root / "ok/trader/selection.json").read_text()
            changed = panel.copy()
            for horizon, targets in ((1, ("target_1d", "target_open_close")), (5, ("target_5d", "target_open_close_5d"))):
                changed.loc[changed[f"label_end_{horizon}d"] > dates[49], list(targets)] *= -10
            changed.loc[changed["date"] > dates[49], "feature_x"] *= -3
            changed.to_csv(root / "features.csv", index=False)
            run_cli("run_pipeline.py", *args, "--output-dir", root / "changed")
            self.assertEqual((root / "changed/trader/selection.json").read_text(), frozen)
            # Complete-market date missingness must fail even on dry run.
            panel.loc[panel["date"] != dates[45]].to_csv(root / "features.csv", index=False)
            failed = run_cli("run_pipeline.py", *args, "--output-dir", root / "bad", "--dry-run", check=False)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("calendar mismatch", failed.stderr)
            self.assertFalse((root / "bad").exists())
            panel.drop(columns=["label_end_1d", "label_end_5d"]).to_csv(root / "features.csv", index=False)
            failed = run_cli("run_pipeline.py", *args, "--output-dir", root / "legacy", "--dry-run", check=False)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("Strict label-date", failed.stderr)
            self.assertFalse((root / "legacy").exists())


if __name__ == "__main__":
    unittest.main()
