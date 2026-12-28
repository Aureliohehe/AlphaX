"""Exercise the managed pool gate with duplicate, complementary and noise factors."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from alphax.research_session import ResearchSessions
from factor_pool_optimizer import FactorPoolOptimizer
from holdout_runner import seal_holdout
from research_pair import prepare_scope
from research_protocol import ResearchProtocol


HERE = Path(__file__).resolve().parents[1]


class FactorPoolOptimizerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dates = pd.bdate_range("2023-01-02", periods=150)
        rng = np.random.default_rng(45)
        count = len(self.dates) * 36
        core, style, trend, extension, duplicate_noise, random, shock = rng.normal(size=(7, count))
        outcome = 1.0 * core + 0.45 * extension + 0.30 * shock
        panel = pd.DataFrame({
            "date": self.dates.repeat(36), "ticker": [f"S{stock:02d}" for stock in range(36)] * len(self.dates),
            "core": core, "style": style, "trend": trend, "near_copy": core + 0.02 * duplicate_noise,
            "complement": extension, "noise": random,
        })
        for horizon, label in ((1, "target_open_close"), (5, "target_open_close_5d")):
            ends = pd.Series(self.dates).shift(-horizon).repeat(36).to_numpy()
            panel[f"label_end_{horizon}d"] = ends
            panel[label] = np.where(pd.isna(ends), np.nan, outcome)
        # Missing candidate rows must remove exactly the same observations from both arms.
        panel.loc[panel.index % 79 == 0, "noise"] = np.nan
        self.panel = self.root / "panel.csv"
        panel.to_csv(self.panel, index=False)
        pd.DataFrame({"date": self.dates}).to_csv(self.root / "calendar.csv", index=False)
        self.sessions = ResearchSessions(self.root / "store")
        settings = {
            "market": "us", "universe": "pool fixture", "panel": self.panel.name, "calendar": "calendar.csv",
            "as_of": self.day(79), "train_start": self.day(0), "train_end": self.day(79),
        }
        scope = prepare_scope(settings, self.root)
        self.session = self.sessions.create(scope, {"name": "fixture", "base_url": ""})
        self.optimizer = FactorPoolOptimizer(self.sessions)
        self.config = {
            "baseline": [self.factor(name) for name in ("core", "style", "trend")],
            "candidates": [self.factor(name) for name in ("near_copy", "complement", "noise")],
            "policy": {"validation_start": self.day(90), "validation_end": self.day(139),
                       "seen_through": self.day(89), "horizon": "1d",
                       "min_delta_rank_ic": 0.02, "min_paired_sessions": 30, "min_coverage": 0.9},
        }

    def day(self, index):
        return self.dates[index].date().isoformat()

    @staticmethod
    def factor(name):
        return {"id": name, "expression": {"op": "feature", "feature": name}}

    def test_cli_confirms_increment_only_for_complementary_signal(self):
        config_path = self.root / "pool.json"
        config_path.write_text(json.dumps(self.config))
        cli = [sys.executable, str(HERE / "run_research_session.py"), "--store", str(self.sessions.root)]

        def command(*args):
            result = subprocess.run([*cli, *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        frozen = command("freeze-factor-pool", self.session, "--config", str(config_path))
        self.assertEqual(frozen["status"], "frozen")
        self.assertIsNone(frozen["report"])
        result = command("confirm-factor-pool", frozen["id"])
        self.assertEqual(command("show-factor-pool", frozen["id"]), result)
        report = result["report"]
        self.assertEqual(report["baseline_pool_id"], frozen["protocol"]["baseline_pool_id"])
        tests = {item["id"]: item for item in report["tests"]}
        self.assertGreater(tests["near_copy"]["confirmation"]["candidate_rank_ic"],
                           tests["complement"]["confirmation"]["candidate_rank_ic"])
        self.assertEqual(tests["near_copy"]["verdict"], "not_supported")
        self.assertEqual(tests["noise"]["verdict"], "insufficient_evidence")
        self.assertEqual(tests["noise"]["statistics"]["mean"], 0.0)
        self.assertEqual(tests["complement"]["verdict"], "incremental_support")
        self.assertLessEqual(tests["complement"]["statistics"]["adjusted_p_value"], 0.05)
        self.assertLess(tests["noise"]["confirmation"]["common_coverage"], 1.0)
        self.assertLessEqual(tests["complement"]["training"]["last_label_end"], self.day(79))
        self.assertLessEqual(tests["complement"]["confirmation"]["sample"]["last_label_end"], self.day(139))
        self.assertTrue(any({"core", "near_copy"} <= set(cluster)
                            for cluster in report["development_correlations"]["clusters"]))
        self.assertGreater(tests["complement"]["development"]["partial_rank_ic"], 0.4)
        self.assertEqual(self.optimizer.run(frozen["id"]), result)

    def test_registry_blocks_retesting_and_final_holdout_use(self):
        frozen = self.optimizer.freeze(self.session, self.config)
        changed = self.config | {"candidates": list(reversed(self.config["candidates"]))}
        self.assertEqual(self.optimizer.freeze(self.session, changed)["id"], frozen["id"])
        changed = self.config | {"candidates": self.config["candidates"][:-1]}
        with self.assertRaisesRegex(ValueError, "overlaps a reserved window"):
            self.optimizer.freeze(self.session, changed)

        session_scope = self.sessions.session(self.session)["scope"]
        plan = self.sessions.create_research_plan(self.session, {
            "hypothesis": "A competing single-factor test", "market": session_scope["market"],
            "universe": session_scope["universe"], "as_of": self.day(79),
            "train_start": self.day(0), "train_end": self.day(79),
            "prediction_horizons": ["1d"], "metrics": ["rank_ic"],
            "primary_metric": {"horizon": "1d", "role": "delta", "metric": "rank_ic"},
            "control": self.factor("core")["expression"], "variant": self.factor("complement")["expression"],
            "falsification_criteria": "No positive increment",
        })
        self.sessions.approve_plan(plan["id"], 1)
        with self.assertRaisesRegex(ValueError, "overlaps a reserved window"):
            ResearchProtocol(self.sessions).freeze(plan["id"], 1, self.config["policy"])
        with self.assertRaisesRegex(ValueError, "existing research scope or validation"):
            seal_holdout(self.sessions, self.session, self.panel, self.day(90), self.day(139), self.day(89))

        seal_holdout(self.sessions, self.session, self.panel, self.day(140), self.day(149), self.day(139))
        sealed = self.config | {"policy": self.config["policy"] | {
            "validation_start": self.day(140), "validation_end": self.day(149),
        }}
        with self.assertRaisesRegex(ValueError, "sealed final holdout"):
            self.optimizer.freeze(self.session, sealed)
