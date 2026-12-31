import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from alphax.bench_agents import MODEL_ARMS, proposal
from alphax.ledger import attempt, history, show
from alphax.ledger_adapters import scoped_spec
from alphax.research_session import ResearchSessions
from research_pair import evaluate_pair, prepare_scope
from run_research_bench import run


def field(name):
    return {"op": "feature", "feature": name}


class ResearchBenchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / "store"
        env = patch.dict(os.environ, ALPHAX_LEDGER=str(self.root / "ledger.sqlite3"),
                         ALPHAX_RESEARCH_STORE=str(self.store))
        env.start()
        self.addCleanup(env.stop)
        dates = pd.bdate_range("2023-01-02", periods=60)
        rng = np.random.default_rng(21)
        signal, noise, base = rng.normal(size=(3, len(dates)*12))
        self.panel = pd.DataFrame({
            "date": dates.repeat(12), "ticker": [f"S{i}" for i in range(12)] * len(dates),
            "signal_x": signal, "noise_x": noise, "base_x": base,
            "target_open_close": (signal + noise * .3) * .01, "target_open_close_5d": signal * .01,
            "label_end_1d": pd.Series(dates).shift(-1).repeat(12).to_numpy(),
            "label_end_5d": pd.Series(dates).shift(-5).repeat(12).to_numpy()})
        self.panel.loc[self.panel.label_end_1d.isna(), "target_open_close"] = np.nan
        self.panel.loc[self.panel.label_end_5d.isna(), "target_open_close_5d"] = np.nan
        self.panel.to_csv(self.root / "features.csv", index=False)
        pd.DataFrame({"date": dates}).to_csv(self.root / "dates.csv", index=False)
        days = dates.strftime("%Y-%m-%d")
        self.config = {
            "scope": {"market": "us", "universe": "fixture", "panel": "features.csv",
                      "calendar": "dates.csv", "train_start": days[0], "train_end": days[29], "as_of": days[29]},
            "fields": ["signal_x", "noise_x"], "baseline": field("base_x"), "budget": 3,
            "freeze_k": 1, "oos": [days[30], days[-1]],
        }

    def execute(self, name="out", request=None, **overrides):
        return run(self.config | overrides, self.root, self.store, self.root / name, request=request)

    def records(self, name="out"):
        rows = [json.loads(line) for line in (self.root / name / "attempts.jsonl").read_text().splitlines()]
        return [row for row in rows if row["status"] != "started"]

    def test_budget_ledger_and_window_reuse(self):
        result = self.execute()
        self.assertEqual(result["arms"]["template"]["survived"], 1)
        self.assertEqual(result["arms"]["template"]["first_survivor_slot"], 1)
        self.assertGreater(result["arms"]["template"]["net_increment"]["standard"]["mean_daily_delta"], 0)
        self.assertEqual(len(self.records()), 6)
        for arm in result["arms"].values():
            self.assertEqual(sum(arm["status_counts"].values()), 3)
            self.assertIsNone(arm["evidence_utilization"])
        details = show(result["run_id"], verify=True)
        self.assertTrue(all(a["integrity"] == "ok" for a in details["artifacts"]))
        self.assertEqual(len(details["evidence"]), 8 + result["family_size"])
        with self.assertRaisesRegex(ValueError, "reservation"):
            self.execute("retry")
        self.assertEqual(history()[-1]["status"], "failed")

    def test_future_labels_change_survival_but_not_frozen_candidates(self):
        one = self.execute()
        self.panel.loc[self.panel.date >= self.config["oos"][0], "target_open_close"] *= -1
        self.panel.to_csv(self.root / "features.csv", index=False)
        self.config["scope"]["universe"] = "counterfactual"
        two = self.execute("next")
        self.assertEqual(self.records(), self.records("next"))
        self.assertEqual([r["id"] for r in one["oos"]], [r["id"] for r in two["oos"]])
        self.assertEqual(two["arms"]["template"]["survived"], 0)
        self.assertLess(two["arms"]["template"]["incremental_value"], 0)

    def test_six_arms_isolate_prompts_and_exercise_genetic_search(self):
        prompts = []
        def request(_model, messages):
            data = json.loads(messages[-1]["content"])
            prompts.append(data)
            if not data["development_evidence"]:
                return json.dumps(proposal(field("noise_x"), 1, []))
            source = data["development_evidence"][0]
            return json.dumps(proposal({"op": "sum", "inputs": [field("noise_x"), field("signal_x")]},
                                       1, [source["id"]]))
        result = self.execute(request=request, model="fixture",
                              arms=["random", "template", *MODEL_ARMS], budget=2)
        self.assertEqual(len(prompts), 7)
        self.assertFalse(prompts[1]["development_evidence"])
        self.assertTrue(prompts[5]["outcomes_by_field"])
        self.assertEqual(result["arms"]["memory"]["evidence_utilization"], 1)
        self.assertEqual(result["arms"]["memory"]["improved_refinements"], 1)
        self.assertEqual(result["arms"]["llm"]["duplicate_rate"], .5)
        hybrid = self.records()[-1]
        self.assertEqual(hybrid["generator"], "genetic")
        self.assertTrue(hybrid["valid"])
        self.assertEqual(result["arms"]["hybrid"]["model_calls"], 1)

    def test_bad_proposals_missing_baseline_and_provider_errors(self):
        responses = iter(["not json", '{"expression":{}}', json.dumps(proposal(field("base_x"), 1, []))])
        def request(*_):
            value = next(responses, None)
            if value is None:
                raise RuntimeError("provider credential must never appear")
            return value
        result = self.execute(request=request, model="fixture", arms=["template", "llm"], budget=4)
        arm = result["arms"]["llm"]
        self.assertEqual(arm["status_counts"], {"failed": 4})
        self.assertIsNone(arm["oos_survival_rate"])
        self.assertIsNone(arm["incremental_value"])
        self.assertEqual(arm["discovery_efficiency"], 0)
        self.assertNotIn("credential", str(self.records()))

    def test_output_duplicate_and_insufficient_samples(self):
        items = [field("signal_x"), {"op": "rank", "input": field("signal_x")},
                 {"op": "difference", "inputs": [field("noise_x")]*2}]
        result = self.execute(request=lambda *_: json.dumps(proposal(items.pop(0), 1, [])),
                              model="fixture", arms=["llm", "template"])
        self.assertEqual(self.records()[1]["match"], "output")
        self.assertEqual(result["arms"]["llm"]["status_counts"], {"duplicate": 1, "evaluated": 1, "insufficient": 1})

    def test_historical_evidence_and_mismatch(self):
        scope = prepare_scope(self.config["scope"], self.root)
        pair = {"control": field("base_x"), "variant": field("noise_x")}
        with attempt(scoped_spec("paired_evaluation", scope, pair), {}) as prior:
            prior.artifacts([self.root / "features.csv"])
            metrics = evaluate_pair(scope, pair)["horizons"]["1d"]
            prior.evidence("1d", metrics["sample"], pair["control"], metrics)
        prompts = []
        def request(_model, messages):
            prompts.append(json.loads(messages[-1]["content"]))
            return json.dumps(proposal(field("noise_x"), 1, []))
        self.execute(request=request, arms=["memory", "llm"], model="fixture", evidence_runs=[prior.id])
        self.assertEqual(prompts[0]["development_evidence"][0]["id"], prior.id)
        self.assertEqual(prompts[-1]["development_evidence"], [])
        self.assertEqual(self.records()[0]["status"], "duplicate")
        with self.assertRaisesRegex(ValueError, "historical evidence"):
            self.execute("wrong", baseline=field("signal_x"), evidence_runs=[prior.id])

    def test_sealed_window_and_model_opt_in(self):
        with self.assertRaisesRegex(ValueError, "live-llm"):
            self.execute(arms=["template", "memory"], model="fixture")
        from holdout_runner import seal_holdout
        sessions = ResearchSessions(self.store)
        scope = prepare_scope(self.config["scope"], self.root)
        session = sessions.create(scope, {"name": "fixture", "base_url": ""})
        seal_holdout(sessions, session, self.root / "features.csv", *self.config["oos"], scope["as_of"])
        with self.assertRaisesRegex(ValueError, "sealed"):
            self.execute()

    def test_missing_selected_return_is_not_silently_dropped(self):
        first = self.panel[self.panel.date == self.config["oos"][0]]
        self.panel.loc[first.signal_x.idxmax(), "target_open_close"] = np.nan
        self.panel.to_csv(self.root / "features.csv", index=False)
        trial = self.execute()["arms"]["template"]
        self.assertEqual(trial["net_increment"]["double"]["missing"], 1)
        self.assertIsNone(trial["net_increment"]["standard"]["mean_daily_delta"])

    def test_tampering_and_interrupt_preserve_partial_attempts(self):
        def stop(*_):
            raise KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.execute(request=stop, model="fixture", arms=["memory", "llm"])
        self.assertEqual(history()[-1]["status"], "interrupted")
        self.assertEqual(self.records()[0]["status"], "interrupted")
        def tamper(*_):
            (self.root / "dates.csv").write_text("changed")
            return json.dumps(proposal(field("signal_x"), 1, []))
        with self.assertRaisesRegex(ValueError, "fingerprint changed"):
            self.execute("tamper", request=tamper, model="fixture", arms=["memory", "llm"])
        self.assertEqual(history()[-1]["status"], "failed")
        self.assertFalse((self.root / "tamper/report.json").exists())
