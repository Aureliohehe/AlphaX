"""Exercise the Agent, CLI and evidence gates for training-only local search."""

import csv
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from alphax.factor_search import expression_identity, register_search, show_search
from alphax.research_agent import Message, ModelReply, ToolCall
from alphax.research_session import ResearchSessions
from factor_pool_optimizer import FactorPoolOptimizer
from holdout_runner import seal_holdout
from local_factor_search import _mutations, run_search
from research_pair import prepare_scope


HERE = Path(__file__).resolve().parents[1]


def feature(name):
    return {"op": "feature", "feature": name}


def binary(op, left, right):
    return {"op": op, "inputs": [feature(left), feature(right)]}


class LocalFactorSearchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dates = pd.bdate_range("2023-01-02", periods=100)
        n = len(self.dates) * 24
        generator = np.random.default_rng(17)
        signal, complement, noise = generator.normal(size=(3, n))
        panel = pd.DataFrame({
            "date": self.dates.repeat(24), "ticker": [f"S{asset:02d}" for asset in range(24)] * len(self.dates),
            "core": signal, "copy": signal, "complement": complement, "noise": noise,
        })
        outcome = signal + 0.8 * complement
        for horizon, target in ((1, "target_open_close"), (5, "target_open_close_5d")):
            maturity = pd.Series(self.dates).shift(-horizon).repeat(24).to_numpy()
            panel[f"label_end_{horizon}d"] = maturity
            panel[target] = np.where(pd.isna(maturity), np.nan, outcome)
        panel.to_csv(self.root / "panel.csv", index=False)
        pd.DataFrame({"date": self.dates}).to_csv(self.root / "calendar.csv", index=False)
        self.sessions = ResearchSessions(self.root / "store")
        self.session = self.create_session(self.sessions, 39)
        self.config = {
            "directions": [
                {"id": "core", "hypothesis": "Persistent signal with redundant controls",
                 "seeds": [feature("copy"), binary("sum", "core", "complement"),
                           binary("sum", "complement", "core")],
                 "fields": ["core", "copy", "complement"],
                 "operators": ["sum", "rank", "negate", "ts_mean", "ts_std"], "windows": [2, 5]},
                {"id": "extension", "hypothesis": "Complementary information",
                 "seeds": [feature("complement"), feature("noise")],
                 "fields": ["complement", "noise"], "operators": ["negate", "rank", "sum"], "windows": []},
            ],
            "reference_factors": [{"id": "existing", "expression": feature("core")}],
            "budget": 24, "folds": 3, "shortlist_size": 4,
        }

    def day(self, index):
        return self.dates[index].date().isoformat()

    def create_session(self, sessions, end, start=0, *, panel="panel.csv"):
        scope = prepare_scope({
            "market": "us", "universe": "search fixture", "panel": panel, "calendar": "calendar.csv",
            "as_of": self.day(end), "train_start": self.day(start), "train_end": self.day(end),
        }, self.root)
        return sessions.create(scope, {"name": "fixture", "base_url": ""})

    def pool_config(self, start, end):
        return {"baseline": [{"id": "core", "expression": feature("core")}],
                "candidates": [{"id": "comp", "expression": feature("complement")}],
                "policy": {"validation_start": self.day(start), "validation_end": self.day(end),
                           "seen_through": self.day(start - 1), "horizon": "1d",
                           "min_delta_rank_ic": .01, "min_coverage": .8, "min_paired_sessions": 10}}

    def call(self, name, arguments, request, expected):
        calls = iter([ModelReply(Message("assistant", "", (
            ToolCall("tool-1", name, json.dumps(arguments)),
        )), "tool_calls"), ModelReply(Message("assistant", "Done"), "stop")])

        def model(messages, _tools, _control):
            if messages[-1].role == "tool":
                payload = json.loads(messages[-1].content)
                self.assertTrue(payload["ok"], payload)
                expected.append(payload["result"])
            yield next(calls)

        turn = self.sessions.send(self.session, request, request, model=model)
        self.assertEqual(turn["status"], "completed")

    def test_agent_cli_and_pool_share_shortlist_and_audit(self):
        registered = []
        self.call("register_factor_search", {"config": self.config}, "submit", registered)
        identifier = registered[0]["search_id"]
        self.assertEqual(registered[0]["status"], "registered")
        cli = [sys.executable, str(HERE / "run_research_session.py"), "--store", str(self.sessions.root)]
        finished = subprocess.run([*cli, "run-factor-search", identifier], capture_output=True, text=True)
        self.assertEqual(finished.returncode, 0, finished.stderr)
        result = json.loads(finished.stdout)
        self.assertEqual(result["status"], "completed")
        self.assertLessEqual(result["attempted"], self.config["budget"])
        self.assertEqual({entry["direction_id"] for entry in result["attempts"]}, {"core", "extension"})
        self.assertTrue(any(row["outcome"] == "duplicate" for row in result["attempts"]))
        self.assertTrue(any("introduce:ts_" in row["action"] for row in result["attempts"]))
        self.assertTrue(any(row["action"].startswith("combine:") for row in result["attempts"]))
        summary = result["report"]
        self.assertTrue(any(entry["reason"] == "similar_training_output"
                            for entry in summary["shortlist_decisions"].values()))
        self.assertTrue(all(item["expression"] != feature("noise") for item in summary["shortlist"]))
        self.assertEqual(len(summary["development_attempts"]), result["attempted"])
        self.assertEqual(run_search(self.sessions, identifier), result)
        other = self.create_session(self.sessions, 39)
        with self.assertRaisesRegex(ValueError, "Unknown factor search"):
            show_search(self.sessions, identifier, session_id=other)
        retrieved = []
        self.call("show_factor_search", {"search": {"id": identifier}}, "read", retrieved)
        self.assertEqual(retrieved[0]["shortlist"], summary["shortlist"])
        pool_config = self.pool_config(45, 79) | {
            "candidates": summary["pool_candidates"], "search_id": identifier,
        }
        pool = FactorPoolOptimizer(self.sessions)
        frozen = pool.freeze(self.session, pool_config)
        self.assertEqual(frozen["protocol"]["source_search"]["development_attempts"], summary["development_attempts"])
        self.assertEqual(pool.run(frozen["id"])["status"], "completed")

    def test_interrupted_slot_is_charged_and_resume_does_not_recompute_it(self):
        identifier = register_search(self.sessions, self.session, self.config)["search_id"]
        with patch("local_factor_search._Scorer.evaluate", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                run_search(self.sessions, identifier)
        partial = show_search(self.sessions, identifier, full=True)
        self.assertEqual(partial["status"], "interrupted")
        self.assertEqual(partial["attempts"][0]["outcome"], "interrupted")
        final = run_search(self.sessions, identifier)
        self.assertEqual(final["attempts"][0], partial["attempts"][0])
        self.assertEqual(final["report"]["development_attempts"][0]["outcome"], "interrupted")
        self.assertLessEqual(final["attempted"], self.config["budget"])
        self.assertEqual(len({row["slot"] for row in final["attempts"]}), final["attempted"])

    def test_search_respects_pending_confirmation_and_holdout_and_records_exposure(self):
        study = FactorPoolOptimizer(self.sessions).freeze(self.session, self.pool_config(45, 64))
        overlap = self.create_session(self.sessions, 54, start=20)
        with self.assertRaisesRegex(ValueError, "pending confirmation"):
            register_search(self.sessions, overlap, self.config)
        FactorPoolOptimizer(self.sessions).run(study["id"])
        identifier = register_search(self.sessions, overlap, self.config)["search_id"]
        run_search(self.sessions, identifier)
        earlier = self.create_session(self.sessions, 14)
        with self.assertRaisesRegex(ValueError, "executed development diagnostic"):
            FactorPoolOptimizer(self.sessions).freeze(earlier, self.pool_config(40, 44))

        seal_holdout(self.sessions, self.session, self.root / "panel.csv", self.day(75), self.day(90), self.day(74))
        other = ResearchSessions(self.root / "other")
        outside = self.create_session(other, 82)
        with patch.dict("os.environ", {"ALPHAX_RESEARCH_STORE": str(self.sessions.root)}):
            with self.assertRaisesRegex(ValueError, "authoritative|configured"):
                register_search(other, outside, self.config)
        with self.assertRaisesRegex(ValueError, "sealed final holdout"):
            self.create_session(self.sessions, 82)

    def test_agent_runs_feedback_search_with_opposite_hypotheses(self):
        base = dict(self.config["directions"][0], seeds=[feature("core")], required_fields=["core"])
        config = dict(self.config, reference_factors=[], directions=[
            dict(base, id="negative", expected_sign=-1),
            dict(base, id="positive", expected_sign=1),
        ])
        identifier = register_search(self.sessions, self.session, config)["search_id"]
        replies = []
        self.call("run_factor_search", {"search": {"id": identifier}}, "run", replies)
        self.assertEqual(replies[0]["status"], "completed")
        result = show_search(self.sessions, identifier, full=True)
        first, second = result["attempts"][:2]
        self.assertEqual(first["reason"], "hypothesis_sign_mismatch")
        self.assertEqual(second["outcome"], "evaluated")
        self.assertEqual(first["candidate_id"], second["candidate_id"])
        self.assertTrue(any(row["direction_weight"] == 3 for row in result["attempts"]))
        self.assertTrue(all(row["direction_id"] == "positive" for row in result["attempts"][2:]))
        self.assertTrue(all(row["direction_id"] == "positive" for row in result["shortlist"]))
        with self.assertRaisesRegex(ValueError, "Missing hypothesis fields"):
            register_search(self.sessions, self.session, dict(config, directions=[
                dict(base, required_fields=["complement"])]))
        with self.assertRaisesRegex(ValueError, "expected_sign"):
            register_search(self.sessions, self.session, dict(config, directions=[
                dict(base, expected_sign=True)]))

    def test_search_identity_only_reorders_commutative_operands(self):
        for operator in ("sum", "product"):
            self.assertEqual(expression_identity(binary(operator, "core", "copy")),
                             expression_identity(binary(operator, "copy", "core")))
        for operator in ("difference", "divide"):
            self.assertNotEqual(expression_identity(binary(operator, "core", "copy")),
                                expression_identity(binary(operator, "copy", "core")))

    def test_local_edits_change_window_or_compatible_operator(self):
        base = {"op": "ts_mean", "feature": "core", "window": 2}
        self.assertEqual(list(_mutations(base, {"ts_mean", "ts_std"}, [2, 5], "window")),
                         [("window:2->5", base | {"window": 5})])
        self.assertEqual(list(_mutations(base, {"ts_mean", "ts_std", "ts_corr"}, [2, 5], "replace")),
                         [("operator:ts_mean->ts_std", base | {"op": "ts_std"})])

    def test_future_and_unmatured_labels_cannot_change_attempts(self):
        regular = register_search(self.sessions, self.session, self.config)["search_id"]
        before = run_search(self.sessions, regular)
        with (self.root / "panel.csv").open(newline="") as source, \
                (self.root / "altered.csv").open("w", newline="") as output:
            rows = csv.DictReader(source)
            writer = csv.DictWriter(output, fieldnames=rows.fieldnames)
            writer.writeheader()
            for row in rows:
                for horizon, target in ((1, "target_open_close"), (5, "target_open_close_5d")):
                    if row[f"label_end_{horizon}d"] > self.day(39):
                        row[target] = str(-1000 * float(row[target]))
                writer.writerow(row)
        other = ResearchSessions(self.root / "replay")
        replay_session = self.create_session(other, 39, panel="altered.csv")
        replay = register_search(other, replay_session, self.config)["search_id"]
        after = run_search(other, replay)
        self.assertEqual(before["attempts"], after["attempts"])
        self.assertEqual(before["shortlist"], after["shortlist"])
