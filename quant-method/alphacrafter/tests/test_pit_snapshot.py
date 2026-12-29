import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from alphax.model_registry import ModelRegistry, walk_forward
from alphax.research_experiments import build_scope_snapshot, verify_scope_snapshot
from pit_snapshot import build_snapshot, snapshot_inputs
from research_pair import evaluate_pair, prepare_scope
from research_protocol import _decision


class TestVersions(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.days = pd.bdate_range("2024-04-24", periods=12).strftime("%Y-%m-%d").tolist()
        self.schedule = self.root / "schedule.csv"
        pd.DataFrame({"date": self.days, "open_time": [day + "T13:30Z" for day in self.days],
                      "decision_time": [day + "T20:00Z" for day in self.days]}).to_csv(self.schedule, index=False)
        self.records = []

    def add(self, sid, field, day, value, **changes):
        when = self.days[day] + "T20:00Z"
        self.records.append(dict(source="fixture", security_id=sid, field=field, event_id=str(day),
                                 revision=1, available_time=when, effective_time=when, event_time=when,
                                 value=value) | changes)

    def build(self, name):
        source = self.root / "events"
        source.write_text("\n".join(map(json.dumps, self.records)))
        out = self.root / name
        build_snapshot(source, self.schedule, out)
        return pd.read_csv(out / "panel.csv")

    def test_replay_revisions_membership_execution_and_tampering(self):
        self.add("a", "member", 0, True)
        self.add("b", "member", 0, True, effective_time=self.days[2] + "T13:30Z")
        self.add("b", "member", 0, True, revision=2, available_time=self.days[1] + "T19:00Z",
                 effective_time=self.days[4] + "T13:30Z")
        for index in range(12):
            self.add("a", "bar", index, {"status": "traded", "open": 10, "close": 10})
        self.add("a", "profit", 0, 10, available_time=self.days[1] + "T20:01Z")
        self.add("a", "action", 3, {"split": 2, "cash": 1})
        old = self.build("old")
        self.add("a", "profit", 0, 8, revision=2, available_time=self.days[5] + "T20:01Z")
        self.add("a", "bar", 7, {"status": "suspended"}, revision=2)
        self.add("a", "bar", 10, {"status": "delisted", "settlement": 4}, revision=2)
        panel = self.build("new")
        self.records.reverse()
        self.build("shuffled")
        self.assertEqual((self.root / "new/snapshot.json").read_bytes(),
                         (self.root / "shuffled/snapshot.json").read_bytes())
        trace = json.loads((self.root / "new/lineage.jsonl").read_text().splitlines()[0])
        self.assertEqual(trace["target_open_open_5d"]["label_end_time"][:10], self.days[6])
        self.assertEqual(panel.loc[panel.ticker == "sid:b", "date"].min(), self.days[4])
        a = panel[panel.ticker == "sid:a"].reset_index(drop=True)
        pd.testing.assert_series_equal(old.fact_profit.iloc[:6], panel.fact_profit.iloc[:6])
        self.assertTrue(np.isnan(a.fact_profit[1]))
        self.assertEqual(a.fact_profit[2], 10)
        self.assertEqual(a.fact_profit[6], 8)
        self.assertAlmostEqual(a.target_open_close_5d[0], 1.1)
        self.assertTrue(np.isnan(a.target_open_close[6]))
        self.assertAlmostEqual(a.target_open_close_5d[5], -.6)
        scope = prepare_scope(dict(market="us", universe="test", panel="panel.csv", calendar="calendar.csv",
                                   train_start=self.days[0], train_end=self.days[10], as_of=self.days[10]),
                              self.root / "new")
        snapshot = build_scope_snapshot(scope)
        self.assertIn("lineage", snapshot["inputs"])
        verify_scope_snapshot(snapshot)
        (self.root / "new/revisions.jsonl").write_text("")
        with self.assertRaisesRegex(ValueError, "Pinned revisions"):
            verify_scope_snapshot(snapshot)
        with self.assertRaisesRegex(ValueError, "Snapshot mismatch"):
            snapshot_inputs(self.root / "new/panel.csv")

    def test_future_changes_cannot_move_preprocessing_or_earlier_predictions(self):
        dates = pd.Series(pd.bdate_range("2023-01-02", periods=18).repeat(5))
        ranks = pd.DataFrame({"a": np.arange(len(dates)) % 5, "b": np.arange(len(dates)) % 3})
        target = ranks.a + ranks.b
        calendar = pd.DatetimeIndex(dates.unique())
        ends = dates.shift(-5)
        spec = ModelRegistry.register([{"id": "r", "family": "ridge", "preprocess_sessions": 4,
                                        "refit_every": 3}], {"a": {}})["r"]

        def predict():
            return walk_forward(spec, ranks, target, dates, ends, ends.le(calendar[8]), calendar[:9],
                                calendar[10:], ["a"], "b")

        first, before = predict()
        ranks.loc[dates.ge(calendar[13]), "a"] = 1e6
        target.loc[dates.ge(calendar[13])] = -1000
        second, after = predict()
        self.assertEqual(before[0], after[0])
        self.assertNotEqual(before[-1]["preprocessor"]["sha256"], after[-1]["preprocessor"]["sha256"])
        early = dates.between(calendar[10], calendar[12])
        self.assertTrue(first["variant"][early].notna().all())
        pd.testing.assert_series_equal(first["variant"][early], second["variant"][early])

    def test_selective_missingness_and_missing_member(self):
        rows = []
        for i in range(11):
            for j in range(10):
                rows.append(dict(date=self.days[i], ticker=str(j), x=j % 7, y=j if j < 6 else None,
                                 label_end_1d=self.days[i+1], target_open_close=j, target_open_close_5d=None,
                                 label_end_5d=self.days[i+5] if i+5 < len(self.days) else None))
        frame = pd.DataFrame(rows)
        frame[["date","ticker"]].to_csv(self.root / "members.csv", index=False)
        for drop in ([], [9]):
            frame.drop(drop).to_csv(self.root / "panel.csv", index=False)
            scope = prepare_scope(dict(market="us", universe="test", panel="panel.csv", calendar="schedule.csv",
                                       membership="members.csv", train_start=self.days[0], train_end=self.days[10],
                                       as_of=self.days[10]), self.root)
            report = evaluate_pair(scope, {"control": {"op": "feature", "feature": "x"},
                                           "variant": {"op": "feature", "feature": "y"}})["horizons"]["1d"]
            audit = report["population"]
            self.assertEqual(audit["counts"]["expected"], 100)
            self.assertEqual(audit["counts"]["missing_panel"], len(drop))
            self.assertEqual(audit["coverage"]["paired"]["rows"], .6)
            self.assertEqual(audit["coverage"]["control_labeled"]["rows"], (100-len(drop))/100)
            self.assertEqual(_decision(dict(min_coverage=.9, min_paired_sessions=5, min_delta_rank_ic=.01),
                                       report)[0], "insufficient_evidence")
