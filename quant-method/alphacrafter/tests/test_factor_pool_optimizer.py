"""Exercise the managed pool gate with duplicate, complementary and noise factors."""

from importlib.util import find_spec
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

    def test_model_registry_walk_forward_and_feedback(self):
        models = [{"id": "recent", "family": "ridge", "features": ["core"], "target": "raw",
                   "lookback": 25, "preprocess_sessions": 15, "refit_every": 10, "sample_weight": "equal_session"}]
        if find_spec("xgboost"):
            models.append({"id": "trees", "family": "xgboost", "params": {"loss": "pseudo_huber"}})
        config = self.config | {"models": models, "candidates": [self.factor("complement")], "portfolio_top_k": 5}
        frozen = self.optimizer.freeze(self.session, config)
        report = self.optimizer.run(frozen["id"])["report"]
        self.assertEqual(len(report["tests"]), len(models))
        for test in report["tests"]:
            fits = test["training"]["fits"]
            self.assertEqual(len(fits), 5 if test["model_id"] == "recent" else 1)
            if test["model_id"] == "recent":
                self.assertEqual(fits[0]["preprocessor"]["start"], self.day(65))
                self.assertEqual(fits[0]["preprocessor"]["end"], self.day(79))
                self.assertTrue(all(fit["preprocessor"]["end"] < fit["first_signal"] for fit in fits))
                self.assertEqual(fits[0]["first_training_signal"], self.day(55))
                self.assertEqual(fits[-1]["first_training_signal"], self.day(105))
            self.assertTrue(all(fit["last_label_end"] < fit["first_signal"] for fit in fits))
            self.assertGreater(test["portfolio"]["paired_sessions"], 30)
            self.assertGreater(test["portfolio"]["mean_gross_target_delta"], 0)
            signals = pd.read_csv(test["predictions"]["path"], parse_dates=["datetime"])
            self.assertEqual(set(signals.columns), {"datetime", "instrument", "prediction", "control_prediction"})
            self.assertEqual(signals.datetime.min(), self.dates[90])
            self.assertEqual(signals.datetime.max(), self.dates[139])
            feedback = self.optimizer.miner_feedback(frozen["id"], test["model_id"], "complement")
            self.assertEqual(feedback["available_after"], self.day(139))
            self.assertEqual(feedback["verdict"], test["verdict"])
            self.assertEqual(feedback["candidate"], "complement")
        self.assertEqual(self.optimizer.run(frozen["id"])["report"], report)

    def test_direct_model_comparison_freezes_features_and_pairs_scores(self):
        models = [{"id": "control", "family": "ridge"},
                  {"id": "challenger", "family": "ridge", "params": {"penalty": 1.0}}]
        config = self.config | {"models": models, "reference_model": "control",
                                "candidates": [self.factor("complement")], "cost_rate": .0001}
        with self.assertRaisesRegex(ValueError, "identical baseline features"):
            self.optimizer.freeze(self.session, config | {"models": [models[0], models[1] | {"features": ["core"]}]})
        report = self.optimizer.run(self.optimizer.freeze(self.session, config)["id"])["report"]
        brief = self.optimizer.miner_feedback(report["factor_pool_run_id"], "challenger", "complement")
        self.assertEqual(brief["model_comparison"]["reference_model"], "control")
        comparison, = report["model_comparisons"]
        self.assertEqual((comparison["reference_model"], comparison["model_id"]), ("control", "challenger"))
        self.assertGreater(comparison["confirmation"]["sample"]["paired_sessions"], 30)
        self.assertIn("adjusted_p_value", comparison["statistics"])
        self.assertGreater(comparison["portfolio"]["paired_sessions"], 30)
        joint, = report["joint_attribution"]
        contrasts = joint["contrasts"]
        left = contrasts["factor_reference"]["daily_rank_ic_delta"]
        right = contrasts["factor_challenger"]["daily_rank_ic_delta"]
        for day, delta in contrasts["interaction"]["daily_rank_ic_delta"].items():
            if delta is not None:
                self.assertAlmostEqual(delta, right[day] - left[day])
        execution = joint["execution"]
        self.assertTrue(all(row["signal_date"] < row["execution_date"] for row in execution["trades"]))
        for arm in ("A", "B", "C", "D"):
            results = execution["arms"][arm]
            self.assertLess(results["double"]["cumulative_return"], results["standard"]["cumulative_return"])


    def test_registry_rejects_unregistered_models_and_features(self):
        for spec in ({"family": "custom"}, {"family": "ridge", "params": {"script": "test"}},
                     {"family": "ridge", "features": ["complement"]},
                     {"family": "ridge", "refit_every": 0}):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                self.optimizer.freeze(self.session, self.config | {"models": [dict(id="one", **spec)]})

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
