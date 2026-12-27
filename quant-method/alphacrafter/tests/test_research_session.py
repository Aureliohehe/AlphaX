"""Exercise durable research conversations and matched-sample diagnostics."""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from alphax.checkpoint import RunLockBusy
from alphax.factor_dsl import canonical_expression
from alphax.holdout_firewall import assert_development_evidence
from alphax.miner_memory import MinerMemory
from alphax.research_agent import Message, ModelReply, ToolCall
from alphax.research_context import SUMMARY_PROMPT
from alphax.research_knowledge import _replication
from alphax.research_session import ResearchSessions
from research_pair import evaluate_pair, prepare_scope
from research_protocol import ResearchProtocol, verify_candidate_import
from holdout_runner import seal_holdout


HERE = Path(__file__).resolve().parents[1]


def low_vol(window):
    return {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": window}}


PAIR = {"control": low_vol(2), "variant": low_vol(5)}


class ProcessStopped(BaseException):
    pass


def calling(*calls):
    return ModelReply(Message("assistant", "", tuple(
        ToolCall(str(index), name, json.dumps(arguments)) for index, (name, arguments) in enumerate(calls)
    )), "tool_calls")


def scripted(*replies):
    sequence = iter(replies)

    def model(messages, _tools, _control):
        reply = next(sequence)
        yield reply(messages) if callable(reply) else reply

    return model


def answer(text):
    return ModelReply(Message("assistant", text), "stop")


def with_summary(reply, summary=None):
    def respond(messages, tools, control):
        if messages[0].content == SUMMARY_PROMPT:
            if isinstance(summary, Exception):
                raise summary
            yield answer(json.dumps(summary if summary is not None else {
                "objective": "Study low volatility", "constraints": "Training-only evidence",
                "decisions": "Keep the control", "open_questions": "Check alternative windows",
            }))
        else:
            yield from reply(messages, tools, control)
    return respond


class ResearchSessionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.dates = pd.bdate_range("2022-01-03", periods=30)
        rng = np.random.default_rng(98)
        rows = []
        for i, day in enumerate(self.dates):
            for asset in range(5):
                row = {"date": day, "ticker": f"{asset:03d}", "return_5d": rng.normal(0, (asset + 1) / 100)}
                if asset == 0 and i == 8:
                    row["return_5d"] = np.nan
                for horizon, name in ((1, "target_open_close"), (5, "target_open_close_5d")):
                    row[f"label_end_{horizon}d"] = self.dates[i + horizon] if i + horizon < len(self.dates) else pd.NaT
                    row[name] = asset * .001 + rng.normal(0, .002) if i + horizon < len(self.dates) else np.nan
                rows.append(row)
        self.panel = pd.DataFrame(rows)
        self.panel.to_csv(self.root / "panel.csv", index=False)
        pd.DataFrame({"date": self.dates}).to_csv(self.root / "calendar.csv", index=False)
        self.config = {
            "market": "us", "universe": "synthetic", "panel": "panel.csv", "calendar": "calendar.csv",
            "as_of": self.day(24), "train_start": self.day(0), "train_end": self.day(18),
        }
        self.store = self.root / "store"
        self.sessions = ResearchSessions(self.store)
        self.scope = prepare_scope(self.config, self.root)
        self.session_id = self.sessions.create(self.scope, {"name": "test-model", "base_url": ""})

    def day(self, index):
        return self.dates[index].date().isoformat()

    def plan_payload(self, pair=PAIR, **overrides):
        return {
            "hypothesis": "Lower-volatility smoothing lowers turnover.",
            "market": self.config["market"],
            "universe": self.config["universe"],
            "as_of": self.config["as_of"],
            "train_start": self.config["train_start"],
            "train_end": self.config["train_end"],
            "prediction_horizons": ["1d", "5d"],
            "metrics": ["rank_ic", "rank_icir", "coverage", "turnover"],
            "primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "delta"},
            "control": pair["control"],
            "variant": pair["variant"],
            "falsification_criteria": "5d delta rank IC <= 0.",
            "notes": "Training-only diagnostic.",
        } | overrides

    def approve_plan(self, pair=PAIR, *, session_id=None, **overrides):
        session_id = session_id or self.session_id
        created = self.sessions.create_research_plan(
            session_id, self.plan_payload(pair, **overrides),
        )
        return self.sessions.approve_plan(created["id"], created["active_revision"])

    @staticmethod
    def planned_arguments(experiment, pair=PAIR):
        return {
            "experiment": {
                "id": experiment["id"],
                "revision": experiment["active_revision"],
            },
            "control": pair["control"],
            "variant": pair["variant"],
        }

    def call_tool(self, request, name, arguments, *, session_id=None, prompt="Use tool"):
        session_id = session_id or self.session_id
        captured = {}

        def after(messages):
            captured["payload"] = json.loads(messages[-1].content)
            result = captured["payload"].get("result")
            value = result.get("evaluation_id") if isinstance(result, dict) else None
            return answer(str(value or "done"))

        run = self.sessions.send(
            session_id, request, prompt,
            model=scripted(calling((name, arguments)), after),
        )
        self.assertEqual(run["status"], "completed", run)
        captured["turn"] = run
        return captured

    def submit_planned(self, experiment, pair=PAIR, request="planned"):
        captured = self.call_tool(
            request, "submit_planned_pair_evaluation",
            self.planned_arguments(experiment, pair), prompt="Compare factors",
        )
        self.assertTrue(captured["payload"]["ok"], captured["payload"])
        return captured["payload"]["result"]["evaluation_id"]

    def queue(self, request="first", pair=PAIR):
        experiment = self.approve_plan(pair)
        return self.submit_planned(experiment, pair, request)

    def assert_evaluation_failed(self, evaluation_id, message):
        summary = self.sessions.get_evaluation(self.session_id, evaluation_id)
        self.assertEqual(summary["status"], "failed", summary)
        self.assertIsNone(summary["result"])
        self.assertRegex(summary["reason"], message)
        artifact = (
            self.store / "sessions" / self.session_id / "evaluations"
            / evaluation_id / "result.json"
        )
        self.assertFalse(artifact.exists())

    def test_same_pair_is_reused_and_common_rows_are_independent_of_window_missingness(self):
        identifier = self.queue()
        with_shorthand = PAIR | {"variant": {"op": "negate", "input": PAIR["variant"]["input"], "note": "discard"}}
        self.assertEqual(self.queue("same-pair", with_shorthand), identifier)
        result = self.sessions.evaluate(self.session_id, identifier, evaluate_pair)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(json.loads(Path(result["artifact"]).read_text()), result["result"])
        self.assertEqual(len(self.sessions.show(self.session_id)["evaluations"]), 1)

        diagnostics = result["result"]["horizons"]
        for horizon in (1, 5):
            report = diagnostics[f"{horizon}d"]
            last_signal = 18 - horizon
            self.assertEqual(report["sample"], {
                "eligible_rows": (last_signal + 1) * 5,
                "matched_rows": (last_signal - 3) * 5 - 5,
                "paired_rows": (last_signal - 3) * 5 - 5,
                "paired_sessions": last_signal - 3,
                "last_label_end": self.day(18),
            })
            self.assertGreater(report["native_coverage"]["control"], report["native_coverage"]["variant"])
            difference = report["variant"]["rank_ic"] - report["control"]["rank_ic"]
            self.assertAlmostEqual(report["variant_minus_control"]["rank_ic"], difference)

        def reuse_error(*_):
            self.fail("Published evaluation was recomputed")

        self.assertEqual(self.sessions.evaluate(self.session_id, identifier, reuse_error), result)

    def test_target_values_beyond_the_training_cutoff_cannot_change_results(self):
        source = self.panel.copy()
        for horizon, name in ((1, "target_open_close"), (5, "target_open_close_5d")):
            source.loc[source[f"label_end_{horizon}d"] > self.dates[18], name] = 100_000
        source.to_csv(self.root / "mutated.csv", index=False)
        modified = prepare_scope(self.config | {"panel": "mutated.csv"}, self.root)
        self.assertEqual(evaluate_pair(self.scope, PAIR)["horizons"], evaluate_pair(modified, PAIR)["horizons"])

    def test_reports_absent_common_sample_and_rejects_input_drift(self):
        identifier = self.queue(pair=PAIR | {"variant": low_vol(250)})
        report = self.sessions.evaluate(self.session_id, identifier, evaluate_pair)["result"]["horizons"]["5d"]
        self.assertEqual(report["sample"]["paired_rows"], 0)
        self.assertIsNotNone(report["reason"])
        self.assertTrue(all(value is None for value in report["variant_minus_control"].values()))

        fresh = self.queue("fresh")
        with (self.root / "panel.csv").open("a") as file:
            file.write("\n")
        with self.assertRaisesRegex(ValueError, "Pinned panel fingerprint changed"):
            self.sessions.evaluate(self.session_id, fresh, evaluate_pair)
        self.assertEqual(self.sessions.get_evaluation(self.session_id, fresh)["status"], "failed")

    def test_memory_filters_availability_training_window_kind_and_fields(self):
        path = self.root / "memory.sqlite3"
        db = MinerMemory(path)
        metadata = self.scope | {
            "as_of": self.day(21),
            "windows": {"train": [self.day(0), self.day(20)], "validation": [self.day(1), self.day(2)]},
        }
        template = {
            "ast": PAIR["control"], "control_id": None, "details": {}, "candidate_id": "test",
            "horizon": 1, "kind": "train", "evaluation_end": self.day(12),
            "evidence": {"direction": 1, "failure_reasons": [], "metrics": {"mean_daily_rank_ic": .12, "rank_icir": .3}},
        }
        with patch("alphax.miner_memory.utc_now", return_value=self.day(23) + "T12:00:00+00:00"):
            db.record(metadata, "fixture", [
                template | {"hypothesis": "visible"},
                template | {"hypothesis": "later evaluation", "evaluation_end": self.day(19)},
                template | {"hypothesis": "validation", "kind": "validation", "evaluation_end": self.day(2)},
                template | {"hypothesis": "unavailable feature", "ast": {"op": "feature", "feature": "future_field"}},
            ])
        with patch("alphax.miner_memory.utc_now", return_value=self.day(24) + "T12:00:00+00:00"):
            db.record(metadata, "fixture", [template | {"hypothesis": "unavailable when sampled"}])
        session_id = self.sessions.create(
            prepare_scope(self.config | {"memory_db": path.name}, self.root),
            {"name": "offline", "base_url": ""},
        )
        self.approve_plan(session_id=session_id)

        def inspect(messages):
            evidence, invalid = (json.loads(message.content) for message in messages[-2:])
            self.assertEqual([item["hypothesis"] for item in evidence["result"]["evidence"]], ["visible"])
            self.assertEqual(invalid["error"]["code"], "invalid_arguments")
            return answer("Evidence checked")

        run = self.sessions.send(session_id, "evidence", "Find evidence", model=scripted(calling(
            ("recall_evidence", {}),
            ("submit_pair_evaluation", PAIR | {"variant": {"op": "feature", "feature": "target_open_close"}}),
        ), inspect))
        self.assertEqual(run["answer"], "Evidence checked")
        self.assertEqual(self.sessions.show(session_id)["evaluations"], [])

    def test_live_run_rejects_other_requests_and_same_id_returns_existing_run(self):
        entered, release = Event(), Event()

        def paused(_messages, _tools, _control):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Fixture timed out")
            yield answer("Completed once")

        with ThreadPoolExecutor(max_workers=1) as workers:
            run = workers.submit(self.sessions.send, self.session_id, "id", "Same message", model=paused)
            try:
                self.assertTrue(entered.wait(5))
                second = ResearchSessions(self.store)
                self.assertEqual(second.send(self.session_id, "id", "Same message")["status"], "running")
                with self.assertRaisesRegex(ValueError, "different user input"):
                    second.send(self.session_id, "id", "Different")
                with self.assertRaises(RunLockBusy):
                    second.send(self.session_id, "new", "Different")
            finally:
                release.set()
            self.assertEqual(run.result()["answer"], "Completed once")
        self.assertEqual(second.send(self.session_id, "id", "Same message")["answer"], "Completed once")

    def test_restart_marks_interrupted_and_projects_only_complete_turns(self):
        self.sessions.send(self.session_id, "complete", "Keep me", model=scripted(answer("Complete answer")))

        def stop(_messages):
            raise ProcessStopped

        with self.assertRaises(ProcessStopped):
            self.sessions.send(self.session_id, "broken", "Partial question", model=scripted(
                calling(("list_features", {})), stop,
            ))
        second = ResearchSessions(self.store)
        broken = second.show(self.session_id)["turns"][1]
        self.assertEqual(broken["status"], "interrupted")
        self.assertIn("tool_finished", [event["kind"] for event in broken["events"]])

        def inspect(messages):
            self.assertEqual([msg.content for msg in messages[1:]], ["Keep me", "Complete answer", "Follow up"])
            return answer("Restored")

        result = second.send(self.session_id, "resume", "Follow up", model=scripted(inspect))
        self.assertEqual(result["answer"], "Restored")

    def test_history_keeps_at_most_eight_turns_within_byte_budget(self):
        for index in range(10):
            self.sessions.send(self.session_id, str(index), f"turn-{index}", model=with_summary(scripted(answer("ok"))))

        def inspect(messages):
            self.assertIn("Compacted conversation history", messages[1].content)
            self.assertEqual([message.content for message in messages[2:-1:2]], [f"turn-{i}" for i in range(2, 10)])
            return answer("界" * 6000)

        self.sessions.send(self.session_id, "large", "小" * 6000, model=with_summary(scripted(inspect)))

        def after_large(messages):
            self.assertEqual([message.role for message in messages], ["system", "user", "user"])
            self.assertNotIn("小" * 6000, messages[1].content)
            return answer("ok")

        self.sessions.send(self.session_id, "after-large", "Follow up", model=with_summary(scripted(after_large)))

    def test_compaction_keeps_original_goal_references_and_degrades_on_bad_summary(self):
        evaluation_id = self.queue()
        for index in range(1, 9):
            self.sessions.send(self.session_id, str(index), f"Plan {index}", model=scripted(answer("Recorded")))
        original = self.sessions.show(self.session_id)["turns"][0]

        def check_summary(messages):
            data = json.loads(messages[1].content.split(": ", 1)[1])
            self.assertEqual(data["anchors"][0], {"turn_id": original["id"], "user": "Compare factors"})
            self.assertIn({"kind": "evaluation", "id": evaluation_id}, data["references"])
            return answer("Continued")

        self.sessions.send(self.session_id, "bad-summary", "Continue", model=with_summary(
            scripted(check_summary), summary={"objective": "Invalid shape"},
        ))
        saved = self.sessions.show(self.session_id)
        self.assertEqual(saved["compaction"]["context"]["mode"], "local")
        self.assertEqual(saved["turns"][0], original)
        self.sessions.send(self.session_id, "timeout-summary", "Continue again", model=with_summary(
            scripted(check_summary), summary=TimeoutError("summary timeout"),
        ))
        self.assertEqual(self.sessions.show(self.session_id)["compaction"]["covered_turns"], 2)

    def test_branches_keep_ancestors_and_isolate_context_and_summary_after_restart(self):
        for index in range(10):
            self.sessions.send(self.session_id, f"main-{index}", f"main prompt {index}",
                               model=with_summary(scripted(answer(f"main reply {index}"))))
        main = self.sessions.show(self.session_id)
        root_turn = main["turns"][0]["id"]
        a = self.sessions.fork(self.session_id, "main", root_turn, "窗口 A")["id"]
        b = self.sessions.fork(self.session_id, "main", root_turn, "窗口 B")["id"]
        later = self.sessions.fork(self.session_id, "main", main["turns"][-1]["id"])["id"]
        self.assertIsNone(self.sessions.show(self.session_id, a)["compaction"])
        self.assertEqual(self.sessions.show(self.session_id, later)["compaction"], main["compaction"])
        self.sessions.send(self.session_id, "request-a", "Change window to 20", branch_id=a, model=scripted(answer("A")))
        self.sessions.send(self.session_id, "request-b", "Change window to 40", branch_id=b, model=scripted(answer("B")))
        restarted = ResearchSessions(self.store)
        history_a = restarted.show(self.session_id, a)["turns"]
        history_b = restarted.show(self.session_id, b)["turns"]
        self.assertEqual(history_a[0], history_b[0])
        self.assertEqual([x["answer"] for x in history_a], ["main reply 0", "A"])
        self.assertEqual([x["answer"] for x in history_b], ["main reply 0", "B"])
        self.assertEqual(history_a[-1]["parent_turn_id"], root_turn)
        with self.assertRaisesRegex(ValueError, "completed turn on the source branch"):
            restarted.fork(self.session_id, b, history_a[-1]["id"])
        with self.assertRaisesRegex(ValueError, "different user input or branch"):
            restarted.send(self.session_id, "request-a", "Change window to 20", branch_id=b)

        def inspect(messages):
            self.assertEqual([message.content for message in messages[1:]],
                             ["main prompt 0", "main reply 0", "Change window to 40", "B", "Continue"])
            return answer("B continued")

        restarted.send(self.session_id, "b-continue", "Continue", branch_id=b, model=scripted(inspect))
        self.assertEqual(restarted.show(self.session_id, a)["turns"], history_a)
        command = [sys.executable, str(HERE / "run_research_session.py"), "--store", str(self.store)]
        output = subprocess.check_output([*command, "show", self.session_id, "--branch", b], text=True, timeout=15)
        self.assertEqual(json.loads(output)["turns"][-1]["answer"], "B continued")

    def test_migrates_legacy_turns_without_changing_messages_or_evaluations(self):
        evaluation_id = self.queue()
        self.sessions.send(self.session_id, "second", "Old follow-up", model=scripted(answer("Old answer")))
        before = self.sessions.show(self.session_id)
        db = sqlite3.connect(self.store / "sessions.sqlite3")
        try:
            db.executescript("DROP TABLE context_checkpoints; DROP TABLE turn_lineage; "
                             "DROP TABLE branches; PRAGMA user_version=0;")
        finally:
            db.close()
        migrated = ResearchSessions(self.store)
        after = migrated.show(self.session_id)
        self.assertEqual(after["turns"], before["turns"])
        self.assertEqual(after["evaluations"][0]["evaluation_id"], evaluation_id)
        self.assertEqual(migrated.branches(self.session_id)[0]["head_turn_id"], before["turns"][1]["id"])

    def test_agent_can_propose_plan_after_six_research_tool_calls(self):
        validators = tuple(("validate_expression", {"expression": expression}) for expression in PAIR.values())

        def repair_plan(messages):
            error = json.loads(messages[-1].content)["error"]
            self.assertIn("primary_metric", error["message"])
            return calling(("propose_research_plan", {"plan": self.plan_payload()}))

        def finish(messages):
            plan = json.loads(messages[-1].content)["result"]
            self.assertEqual(plan["plan_status"], "awaiting_confirmation")
            return answer(f"请确认研究计划 {plan['experiment_id']}。")

        turn = self.sessions.send(
            self.session_id, "research-budget", "请提出研究计划",
            model=scripted(
                calling(("list_features", {}), ("recall_evidence", {})),
                calling(*validators),
                calling(*validators),
                calling(("propose_research_plan", {"plan": self.plan_payload(primary_metric="rank_ic")})),
                repair_plan,
                finish,
            ),
        )
        self.assertEqual(turn["status"], "completed", turn["reason"])
        self.assertIn("请确认研究计划", turn["answer"])
        terminal = self.sessions.turn_events(self.session_id, "research-budget")[-1]
        self.assertEqual((terminal["data"]["model_calls"], terminal["data"]["tool_calls"]), (6, 8))

    def validation_trial(self, *, improving=True):
        # The outcome is deterministic. The validation labels favor the negative
        # feature ordering, and the experiment's source cutoff precedes that window.
        panel = self.panel.assign(
            target_open_close=-self.panel["return_5d"], target_5d=self.panel["target_open_close_5d"],
            return_1d=-self.panel["return_5d"],
        )
        first_validation_day = panel["date"].eq(self.dates[8])
        panel.loc[first_validation_day, "target_open_close"] *= -1
        panel.loc[panel["label_end_1d"].isna(), "target_open_close"] = np.nan
        panel.to_csv(self.root / "validation-panel.csv", index=False)
        scope = prepare_scope(self.config | {
            "panel": "validation-panel.csv", "as_of": self.day(7), "train_end": self.day(7),
        }, self.root)
        session_id = self.sessions.create(scope, {"name": "test-model", "base_url": ""})
        control = {"op": "feature", "feature": "return_5d"}
        variant = {"op": "negate", "input": control}
        if not improving:
            control, variant = variant, control
        proposal = self.plan_payload(
            as_of=self.day(7), train_end=self.day(7), control=control, variant=variant,
        )
        turn = self.sessions.send(session_id, "propose-validation", "Propose a factor",
                                  model=scripted(calling(("propose_research_plan", {"plan": proposal})),
                                                 answer("Please review the plan.")))
        summary, = self.sessions.list_experiments(session_id=session_id)
        plan = self.sessions.get_experiment(summary["id"])
        self.assertEqual(plan["source_turn_id"], turn["id"])
        config = {
            "validation_start": self.day(8), "validation_end": self.day(18), "seen_through": self.day(7),
            "horizon": "1d", "min_delta_rank_ic": 0.2, "min_coverage": 0.8, "min_paired_sessions": 8,
        }
        return plan, config

    def test_independent_validation_can_promote_and_enter_batch_pipeline(self):
        plan, config = self.validation_trial()
        protocol = ResearchProtocol(self.sessions)
        with self.assertRaisesRegex(ValueError, "approved"):
            protocol.freeze(plan["id"], 1, config)
        self.sessions.approve_plan(plan["id"], 1)
        with self.assertRaisesRegex(ValueError, "start after"):
            protocol.freeze(plan["id"], 1, config | {"seen_through": self.day(9)})
        frozen = protocol.freeze(plan["id"], 1, config)
        validation_id = frozen["id"]
        self.assertEqual(protocol.freeze(plan["id"], 1, config), frozen)
        with self.assertRaisesRegex(ValueError, "already frozen"):
            protocol.freeze(plan["id"], 1, config | {"min_coverage": 0.7})
        with self.assertRaisesRegex(ValueError, "passing independent"):
            protocol.promote(validation_id)
        validated = protocol.validate(validation_id)
        self.assertEqual(validated["status"], "passed", validated)
        self.assertEqual(validated["report"]["metrics"]["sample"]["last_label_end"], self.day(18))
        self.assertEqual(validated["report"]["metrics"]["sample"]["paired_sessions"], 10)
        self.assertLess(validated["report"]["statistical_validation"]["adjusted_p_value"], 0.05)
        self.assertEqual(protocol.validate(validation_id), validated)
        promoted = protocol.promote(validation_id)
        self.assertEqual(protocol.promote(validation_id), promoted)
        self.assertEqual(promoted["status"], "promoted")
        detail = self.sessions.get_experiment(plan["id"])
        self.assertEqual(detail["candidate_validations"][0]["id"], validation_id)

        candidate_path = self.root / "promoted.json"
        candidate_bundle = protocol.candidate_bundle(validation_id)
        candidate_path.write_text(json.dumps(candidate_bundle), encoding="utf-8")
        pipeline = [
            sys.executable, str(HERE / "run_pipeline.py"), "--input", str(self.root / "validation-panel.csv"),
            "--calendar", str(self.root / "calendar.csv"), "--candidate-file", str(candidate_path),
            "--output-dir", str(self.root / "pipeline"), "--train-start", self.day(0),
            "--selection-start", self.day(19), "--selection-end", self.day(24),
            "--holdout-start", self.day(25), "--holdout-end", self.day(28),
            "--min-train-sessions", "6", "--admission-sessions", "6", "--dry-run",
        ]
        store_options = ["--research-store", str(self.store)]
        missing_store = subprocess.run([*pipeline, "--initial-as-of", self.day(18)], capture_output=True, text=True)
        self.assertIn("original --research-store", missing_store.stderr)
        early = subprocess.run([*pipeline, *store_options, "--initial-as-of", self.day(17)],
                               capture_output=True, text=True)
        self.assertIn("cutoff precedes", early.stderr)
        linked = subprocess.run([*pipeline, *store_options, "--initial-as-of", self.day(18)],
                                capture_output=True, text=True)
        self.assertEqual(linked.returncode, 0, linked.stderr)
        self.assertEqual(json.loads(linked.stdout)["research_promotion"]["validation_id"], validation_id)
        seal = seal_holdout(
            self.sessions, plan["source_session_id"], self.root / "validation-panel.csv",
            self.day(25), self.day(28), self.day(24),
        )
        overlapping_scope = self.scope | {"as_of": self.day(28)}
        with self.assertRaisesRegex(ValueError, "sealed final holdout"):
            self.sessions.create(overlapping_scope, {"name": "test-model", "base_url": ""})
        with patch.dict(os.environ, {"ALPHAX_RESEARCH_STORE": str(self.store)}):
            other = ResearchSessions(self.root / "other-store")
            with self.assertRaisesRegex(ValueError, "sealed final holdout"):
                other.create(overlapping_scope, {"name": "test-model", "base_url": ""})
        blocked = subprocess.run([*pipeline, *store_options, "--initial-as-of", self.day(18)],
                                 capture_output=True, text=True)
        self.assertIn("sealed final holdout", blocked.stderr)
        evaluation = [*pipeline[:-1], *store_options, "--initial-as-of", self.day(18),
                      "--final-holdout-id", seal["id"]]
        completed = subprocess.run(evaluation, capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertNotIn('"holdout"', completed.stdout)
        with self.assertRaisesRegex(ValueError, "cannot enter research feedback"):
            assert_development_evidence({}, self.root / "pipeline" / "trader" / "holdout_returns.csv")
        duplicated = subprocess.run([*evaluation, "--output-dir", str(self.root / "second-evaluation")],
                                    capture_output=True, text=True)
        self.assertIn("already consumed", duplicated.stderr)
        run_manifest = json.loads((self.root / "pipeline" / "manifest.json").read_text())
        self.assertEqual(run_manifest["research_promotion"], candidate_bundle["research_promotion"])

        candidate_bundle["candidates"][0]["expression"] = PAIR["control"]
        with self.assertRaisesRegex(ValueError, "differs from the recorded promotion"):
            verify_candidate_import(candidate_bundle, self.store, self.day(18))
        report = self.store / "candidate-validations" / validation_id / "report.json"
        report.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "fingerprint changed"):
            protocol.candidate_bundle(validation_id)

    def test_rejected_validation_is_retained_and_cannot_promote_or_reuse_window(self):
        plan, config = self.validation_trial(improving=False)
        protocol = ResearchProtocol(self.sessions)
        self.sessions.approve_plan(plan["id"], 1)
        frozen = protocol.freeze(plan["id"], 1, config)
        result = protocol.validate(frozen["id"])
        self.assertEqual(result["status"], "rejected")
        with self.assertRaisesRegex(ValueError, "passing independent"):
            protocol.promote(frozen["id"])
        with self.assertRaisesRegex(ValueError, "recorded promotion"):
            protocol.candidate_bundle(frozen["id"])
        revised = self.sessions.edit_plan(plan["id"], 1, {"hypothesis": "A revised explanation"})
        revision = revised["active_revision"]
        self.sessions.approve_plan(plan["id"], revision)
        with self.assertRaisesRegex(ValueError, "overlaps a reserved window"):
            protocol.freeze(plan["id"], revision, config)

    def test_confirmation_family_counts_a_loser_and_requires_its_evidence(self):
        winner, config = self.validation_trial()
        loser, _ = self.validation_trial(improving=False)
        for plan in (winner, loser):
            self.sessions.approve_plan(plan["id"], 1)
        protocol = ResearchProtocol(self.sessions)
        family = protocol.freeze_family(
            [{"experiment_id": plan["id"], "revision": 1} for plan in (winner, loser)], config,
            development_attempts=[{"id": "earlier-development-loss", "outcome": "rejected"}],
        )
        ids = {entry["protocol"]["experiment_id"]: entry["id"] for entry in family["validations"]}
        accepted = protocol.validate(ids[winner["id"]])
        rejected = protocol.show(ids[loser["id"]])
        self.assertEqual((accepted["status"], rejected["status"]), ("passed", "rejected"))
        inference = accepted["report"]["statistical_validation"]
        self.assertEqual(inference["family_size"], 2)
        self.assertAlmostEqual(inference["adjusted_p_value"], inference["p_value"] * 2)
        self.assertEqual(inference["development_attempt_count"], 1)
        self.assertEqual(protocol.show_family(family["id"])["family"]["development_attempts"][0]["outcome"], "rejected")
        (self.store / "candidate-validations" / rejected["id"] / "report.json").unlink()
        with self.assertRaisesRegex(ValueError, "report is missing"):
            protocol.promote(accepted["id"])

    def test_cross_session_knowledge_requires_visible_evidence_and_human_grouping(self):
        historical = "2022-01-20T10:00:00+00:00"
        published = "2022-02-01T10:00:00+00:00"
        with patch("alphax.research_session.utc_now", return_value=historical), \
                patch("research_protocol.utc_now", return_value=published):
            winner, config = self.validation_trial()
            loser, _ = self.validation_trial(improving=False)
            plans = [{"experiment_id": plan["id"], "revision": 1} for plan in (winner, loser)]
            for plan in (winner, loser):
                self.sessions.approve_plan(plan["id"], 1)
            protocol = ResearchProtocol(self.sessions)
            family = protocol.freeze_family(
                plans, config, development_attempts=[{"id": "dev-1", "outcome": "interrupted"}],
            )
            protocol.validate(family["validations"][0]["id"])

        earlier_scope = self.scope | {"as_of": self.day(19), "windows": {"train": [self.day(0), self.day(19)]}}
        earlier = self.sessions.create(earlier_scope, {"name": "fixture", "base_url": ""})
        query = {"experiment": plans[0]}
        before, = self.sessions.lookup_research_knowledge(earlier, query)["hypotheses"]
        self.assertEqual(before["evidence"], [])

        reader = self.sessions.create(self.scope, {"name": "fixture", "base_url": ""})
        relationship = {"source": plans[0], "target": plans[1], "kind": "same_hypothesis"}
        with patch("alphax.research_knowledge.utc_now", return_value=published):
            link = self.sessions.propose_knowledge_link(reader, relationship)
            pending, = self.sessions.lookup_research_knowledge(reader, query)["hypotheses"]
            self.assertEqual(len(pending["revisions"]), 1)
            self.sessions.review_knowledge_link(link["id"], "approve")
            self.assertEqual(self.sessions.propose_knowledge_link(reader, relationship)["id"], link["id"])

        def answer_from_memory(messages):
            payload = json.loads(messages[-1].content)
            self.assertTrue(payload["ok"], payload)
            learning, = payload["result"]["hypotheses"]
            self.assertEqual(len(learning["revisions"]), 2)
            self.assertEqual(learning["evidence_counts"]["supports"], 1)
            self.assertEqual(learning["evidence_counts"]["below_threshold"], 1)
            self.assertEqual(learning["replication"], [])
            self.assertEqual(learning["budget"]["family_development_attempts_declared"], 1)
            supporting, = [entry for entry in learning["evidence"] if entry["relation"] == "supports"]
            return answer("One supporting window: " + supporting["validation_id"])

        turn = self.sessions.send(
            reader, "knowledge-recall", "Has this hypothesis been tested?",
            model=scripted(calling(("lookup_research_knowledge", {"query": query})), answer_from_memory),
        )
        self.assertIn("One supporting window", turn["answer"])
        hidden_scope = self.scope | {"universe": "another universe"}
        hidden = self.sessions.create(hidden_scope, {"name": "fixture", "base_url": ""})
        self.assertEqual(self.sessions.lookup_research_knowledge(hidden, query)["hypotheses"], [])
        (self.store / "candidate-validations" / "evidence_policy.json").write_text(
            '{"evidence_purpose":"final_holdout"}', encoding="utf-8",
        )
        filtered, = self.sessions.lookup_research_knowledge(reader, query)["hypotheses"]
        self.assertEqual(filtered["evidence"], [])

    def test_knowledge_counts_failed_retry_and_reads_verified_training_artifact(self):
        def fail(_scope, _pair):
            raise RuntimeError("fixture diagnostic failed")

        stamp = "2022-01-20T10:00:00+00:00"
        with patch("alphax.research_session.utc_now", return_value=stamp), \
                patch("alphax.research_knowledge.utc_now", return_value=stamp):
            plan = self.approve_plan()
            evaluation_id = self.submit_planned(plan)
            with self.assertRaises(RuntimeError):
                self.sessions.evaluate(self.session_id, evaluation_id, fail)
            self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        query = {"experiment": {"experiment_id": plan["id"], "revision": 1}}
        knowledge, = self.sessions.lookup_research_knowledge(self.session_id, query)["hypotheses"]
        self.assertEqual(knowledge["budget"]["diagnostic_runs_started"], 2)
        self.assertEqual(knowledge["budget"]["known_failed_or_interrupted_runs"], 1)
        diagnostic, = knowledge["training_diagnostics"]
        self.assertEqual((diagnostic["relation"], diagnostic["evaluation_id"]), ("exploratory", evaluation_id))
        artifact = self.store / "sessions" / self.session_id / "evaluations" / evaluation_id / "result.json"
        artifact.write_text("{}", encoding="utf-8")
        knowledge, = self.sessions.lookup_research_knowledge(self.session_id, query)["hypotheses"]
        self.assertEqual(knowledge["training_diagnostics"], [])

    def test_replication_requires_separate_nonoverlapping_supporting_windows(self):
        comparison = {
            "relation": "supports", "change": {"control": "x", "variant": "y"},
            "conditions": {"market": "us"}, "horizon": "1d", "minimum_effect": 0.01,
        }
        first = comparison | {"validation_id": "v1", "family_id": "f1", "window": [self.day(1), self.day(5)]}
        same_window = first | {"validation_id": "v2"}
        overlapping = first | {"validation_id": "v3", "family_id": "f2", "window": [self.day(3), self.day(8)]}
        independent = first | {"validation_id": "v4", "family_id": "f3", "window": [self.day(10), self.day(15)]}
        self.assertEqual(_replication([first, same_window, overlapping]), [])
        replication, = _replication([first, same_window, overlapping, independent])
        self.assertEqual(replication["evidence_ids"], ["v1", "v4"])

    def test_agent_propose_plan_and_submit_planned_pair_evaluation_tools(self):
        proposed = self.call_tool(
            "plan-request", "propose_research_plan", {"plan": self.plan_payload()},
            prompt="Propose a research plan",
        )
        payload = proposed["payload"]
        self.assertTrue(payload["ok"], payload)
        summary = payload["result"]
        self.assertEqual(summary["status"], "awaiting_confirmation")
        self.assertEqual(summary["revision"], 1)
        self.assertRegex(summary["plan_fingerprint"], r"^[0-9a-f]{64}$")
        experiment_id = summary["experiment_id"]
        detail = self.sessions.get_experiment(experiment_id)
        self.assertEqual(detail["plan_status"], "awaiting_confirmation")
        self.assertEqual(detail["source_turn_id"], proposed["turn"]["id"])

        planned = {
            "experiment": {"id": experiment_id, "revision": 1},
            "control": PAIR["control"], "variant": PAIR["variant"],
        }
        unapproved = self.call_tool(
            "submit-unapproved", "submit_planned_pair_evaluation", planned,
        )["payload"]
        self.assertFalse(unapproved["ok"])
        self.assertEqual(unapproved["error"]["code"], "invalid_arguments")
        self.assertIn("approved", unapproved["error"]["message"].lower())
        self.assertEqual(self.sessions.show(self.session_id)["evaluations"], [])

        self.sessions.approve_plan(experiment_id, 1)
        wrong_revision = self.call_tool(
            "submit-wrong-revision", "submit_planned_pair_evaluation",
            planned | {"experiment": {"id": experiment_id, "revision": 2}},
        )["payload"]
        self.assertFalse(wrong_revision["ok"])
        self.assertIn("active revision", wrong_revision["error"]["message"])
        self.assertEqual(self.sessions.show(self.session_id)["evaluations"], [])

        wrong_pair = self.call_tool(
            "submit-wrong-pair", "submit_planned_pair_evaluation",
            planned | {"variant": low_vol(9)},
        )["payload"]
        self.assertFalse(wrong_pair["ok"])
        self.assertIn("pair", wrong_pair["error"]["message"].lower())
        self.assertEqual(self.sessions.show(self.session_id)["evaluations"], [])

        with self.sessions._db() as db:
            original_scope = db.execute(
                "SELECT scope FROM sessions WHERE id=?", (self.session_id,),
            ).fetchone()["scope"]
            changed = json.loads(original_scope)
            changed["features"] = [*changed["features"], "extra_feature"]
            db.execute(
                "UPDATE sessions SET scope=? WHERE id=?",
                (json.dumps(changed), self.session_id),
            )
        try:
            drift = self.call_tool(
                "submit-wrong-scope", "submit_planned_pair_evaluation", planned,
            )["payload"]
        finally:
            with self.sessions._db() as db:
                db.execute(
                    "UPDATE sessions SET scope=? WHERE id=?",
                    (original_scope, self.session_id),
                )
        self.assertFalse(drift["ok"])
        self.assertIn("scope", drift["error"]["message"].lower())
        self.assertEqual(self.sessions.show(self.session_id)["evaluations"], [])

        submitted = self.call_tool(
            "submit-approved", "submit_planned_pair_evaluation", planned,
            prompt="Compare factors",
        )["payload"]
        self.assertTrue(submitted["ok"], submitted)
        result = submitted["result"]
        self.assertEqual(result["experiment_id"], experiment_id)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["status"], "queued")
        evaluation_id = result["evaluation_id"]
        evidence = self.sessions.experiment_evidence_for_evaluation(
            self.session_id, evaluation_id,
        )
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["experiment_id"], experiment_id)
        self.assertEqual(evidence[0]["plan_revision"], 1)
        updated = self.sessions.get_experiment(experiment_id)
        self.assertEqual(updated["evidence"][0]["evaluation_id"], evaluation_id)
        self.assertEqual(updated["run_status"], "queued")

        second = self.call_tool(
            "plan-request-2", "propose_research_plan",
            {"plan": self.plan_payload(
                PAIR | {"variant": low_vol(9)}, hypothesis="Second research plan.",
            )},
        )["payload"]
        self.assertTrue(second["ok"], second)
        self.assertNotEqual(second["result"]["experiment_id"], experiment_id)
        self.assertEqual(second["result"]["status"], "awaiting_confirmation")

    def test_submit_pair_evaluation_requires_unique_approved_experiment(self):
        missing = self.call_tool(
            "auto-none", "submit_pair_evaluation", PAIR,
        )["payload"]
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error"]["code"], "invalid_arguments")
        self.assertIn("approved", missing["error"]["message"].lower())
        self.assertIn("propose_research_plan", missing["error"]["message"])
        self.assertEqual(self.sessions.show(self.session_id)["evaluations"], [])

        first = self.approve_plan(PAIR)
        bound = self.call_tool(
            "auto-one", "submit_pair_evaluation", PAIR,
        )["payload"]
        self.assertTrue(bound["ok"], bound)
        evaluation_id = bound["result"]["evaluation_id"]
        self.assertEqual(bound["result"]["experiment_id"], first["id"])
        self.assertEqual(bound["result"]["revision"], 1)
        evidence = self.sessions.experiment_evidence_for_evaluation(
            self.session_id, evaluation_id,
        )
        self.assertEqual([item["experiment_id"] for item in evidence], [first["id"]])

        second = self.approve_plan(
            PAIR | {"variant": low_vol(9)}, hypothesis="Second approved plan.",
        )
        ambiguous = self.call_tool(
            "auto-two", "submit_pair_evaluation", PAIR,
        )["payload"]
        self.assertFalse(ambiguous["ok"])
        self.assertIn(first["id"], ambiguous["error"]["message"])
        self.assertIn(second["id"], ambiguous["error"]["message"])
        self.assertIn("submit_planned_pair_evaluation", ambiguous["error"]["message"])
        self.assertEqual(len(self.sessions.show(self.session_id)["evaluations"]), 1)

    def test_evaluation_gate_enforces_current_approved_plan_and_snapshot(self):
        matched = self.approve_plan(PAIR | {"variant": low_vol(17)})
        matched_pair = PAIR | {"variant": low_vol(17)}
        matched_id = self.submit_planned(matched, matched_pair, "gate-match")
        evaluated = self.sessions.evaluate(self.session_id, matched_id, evaluate_pair)
        self.assertEqual(evaluated["status"], "completed")
        self.assertTrue(Path(evaluated["artifact"]).is_file())
        matched_detail = self.sessions.get_experiment(matched["id"])
        self.assertIsNotNone(matched_detail["primary_metric"])
        self.assertEqual(matched_detail["evidence"][0]["status"], "completed")
        self.assertEqual(matched_detail["run_status"], "completed")
        self.assertEqual(matched_detail["stage"], "Training diagnostic")
        self.assertEqual(
            [item["run_status"] for item in
             self.sessions.list_experiments(session_id=self.session_id)
             if item["id"] == matched["id"]],
            ["completed"],
        )
        self.assertEqual(
            {check["name"]: check for check in matched_detail["checks"]}
            ["evaluation_evidence"]["state"],
            "checked",
        )

        edited = self.approve_plan(PAIR)
        edited_id = self.submit_planned(edited, PAIR, "gate-edit")
        self.sessions.edit_plan(edited["id"], 1, {"variant": low_vol(7)})
        with self.assertRaisesRegex(ValueError, "active revision"):
            self.sessions.evaluate(self.session_id, edited_id, evaluate_pair)
        self.assert_evaluation_failed(edited_id, "active revision")

        rejected_pair = PAIR | {"variant": low_vol(9)}
        rejected = self.approve_plan(rejected_pair, hypothesis="Rejected plan.")
        rejected_id = self.submit_planned(rejected, rejected_pair, "gate-reject")
        self.sessions.reject_plan(rejected["id"], 1)
        with self.assertRaisesRegex(ValueError, "rejected"):
            self.sessions.evaluate(self.session_id, rejected_id, evaluate_pair)
        self.assert_evaluation_failed(rejected_id, "rejected")

        code_pair = PAIR | {"variant": low_vol(13)}
        code_plan = self.approve_plan(code_pair, hypothesis="Code drift plan.")
        code_id = self.submit_planned(code_plan, code_pair, "gate-code")
        with patch("alphax.research_session.code_version_snapshot", return_value="f" * 40):
            with self.assertRaisesRegex(ValueError, "Code version changed"):
                self.sessions.evaluate(self.session_id, code_id, evaluate_pair)
        self.assert_evaluation_failed(code_id, "Code version changed")
        code_detail = self.sessions.get_experiment(code_plan["id"])
        self.assertEqual(code_detail["run_status"], "failed")
        self.assertEqual(code_detail["stage"], "Failed")

        drift_pair = PAIR | {"variant": low_vol(15)}
        drift_plan = self.approve_plan(drift_pair, hypothesis="Data drift plan.")
        drift_id = self.submit_planned(drift_plan, drift_pair, "gate-drift")
        with (self.root / "panel.csv").open("a") as panel_file:
            panel_file.write("\n")
        with self.assertRaisesRegex(ValueError, "Pinned panel fingerprint changed"):
            self.sessions.evaluate(self.session_id, drift_id, evaluate_pair)
        self.assert_evaluation_failed(drift_id, "Pinned panel fingerprint changed")

    def test_edit_plan_and_resubmit_same_pair_evaluates_with_current_revision_evidence(self):
        experiment = self.approve_plan(PAIR)
        evaluation_id = self.submit_planned(experiment, PAIR, "rev-one")
        edited = self.sessions.edit_plan(
            experiment["id"], 1, {"hypothesis": "Revised hypothesis for the same pair."},
        )
        self.assertEqual(edited["active_revision"], 2)
        approved = self.sessions.approve_plan(experiment["id"], 2)
        self.assertEqual(approved["active_revision"], 2)
        resubmitted = self.submit_planned(approved, PAIR, "rev-two")
        self.assertEqual(resubmitted, evaluation_id)
        evidence = self.sessions.experiment_evidence_for_evaluation(
            self.session_id, evaluation_id,
        )
        self.assertEqual(
            {item["plan_revision"] for item in evidence}, {1, 2},
        )
        result = self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        self.assertEqual(result["status"], "completed")
        detail = self.sessions.get_experiment(experiment["id"])
        self.assertEqual(detail["active_revision"], 2)
        self.assertEqual(
            {item["plan_revision"] for item in detail["evidence"]}, {1, 2},
        )
        self.assertIsNotNone(detail["primary_metric"])
        checks = {check["name"]: check for check in detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "checked")
        self.assertEqual(checks["revision_consistency"]["state"], "warning")
        self.assertTrue(
            checks["revision_consistency"]["evidence"]["revision_history_has_evidence"],
        )
        self.assertIn(
            evaluation_id,
            checks["evaluation_evidence"]["evidence"]["evaluation_ids"],
        )

    def test_evaluate_registers_evaluation_result_artifact_for_linked_experiments(self):
        first = self.approve_plan(PAIR, hypothesis="Primary artifact plan.")
        second = self.approve_plan(PAIR, hypothesis="Duplicate config artifact plan.")
        evaluation_id = self.submit_planned(first, PAIR, "artifact-a")
        self.assertEqual(self.submit_planned(second, PAIR, "artifact-b"), evaluation_id)

        queued = self.sessions.get_experiment(first["id"])
        self.assertEqual(queued["evidence"][0]["status"], "queued")
        self.assertEqual(queued["artifacts"], [])

        completed = self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        result_path = Path(completed["artifact"])
        self.assertTrue(result_path.is_file())
        expected_sha256 = hashlib.sha256(result_path.read_bytes()).hexdigest()
        for experiment in (first, second):
            detail = self.sessions.get_experiment(experiment["id"])
            self.assertEqual(detail["run_status"], "completed")
            self.assertEqual(len(detail["artifacts"]), 1)
            artifact = detail["artifacts"][0]
            self.assertEqual(artifact["artifact_id"], f"{evaluation_id}-result")
            self.assertEqual(artifact["kind"], "evaluation_result")
            self.assertEqual(artifact["path"], str(result_path))
            self.assertEqual(artifact["sha256"], expected_sha256)

        def must_not_run(_scope, _pair):
            raise AssertionError("evaluator must not run for a completed evaluation")

        # Re-running a completed evaluation stays idempotent and does not duplicate artifacts.
        again = self.sessions.evaluate(self.session_id, evaluation_id, must_not_run)
        self.assertEqual(again["status"], "completed")
        for experiment in (first, second):
            self.assertEqual(
                len(self.sessions.get_experiment(experiment["id"])["artifacts"]), 1,
            )

        # The completed idempotent path repairs a missing artifact row for linked evidence.
        with self.sessions._db() as db:
            db.execute(
                "DELETE FROM experiment_artifacts WHERE experiment_id=?",
                (first["id"],),
            )
        self.assertEqual(self.sessions.get_experiment(first["id"])["artifacts"], [])
        recovered = self.sessions.evaluate(self.session_id, evaluation_id, must_not_run)
        self.assertEqual(recovered["status"], "completed")
        restored = self.sessions.get_experiment(first["id"])["artifacts"]
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]["path"], str(result_path))
        self.assertEqual(restored[0]["sha256"], expected_sha256)

        # Invalid published payloads must not be registered as artifacts.
        with self.sessions._db() as db:
            db.execute(
                "DELETE FROM experiment_artifacts WHERE experiment_id=?",
                (first["id"],),
            )
        invalid_payload = json.loads(result_path.read_text(encoding="utf-8"))
        invalid_payload["schema_version"] = 999
        result_path.write_text(json.dumps(invalid_payload), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not match its registered pair"):
            self.sessions.evaluate(self.session_id, evaluation_id, must_not_run)
        self.assertEqual(self.sessions.get_experiment(first["id"])["artifacts"], [])

    def test_completed_evaluation_is_idempotent_after_plan_edit(self):
        experiment = self.approve_plan(PAIR)
        evaluation_id = self.submit_planned(experiment, PAIR, "complete-rev1")
        first = self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        self.assertEqual(first["status"], "completed")
        self.assertTrue(Path(first["artifact"]).is_file())
        detail = self.sessions.get_experiment(experiment["id"])
        self.assertEqual(detail["run_status"], "completed")

        # Editing the plan must not retroactively fail the already-completed evaluation.
        self.sessions.edit_plan(experiment["id"], 1, {"variant": low_vol(7)})

        def must_not_run(_scope, _pair):
            raise AssertionError("evaluator must not run for a completed evaluation")

        again = self.sessions.evaluate(self.session_id, evaluation_id, must_not_run)
        self.assertEqual(again["status"], "completed")
        self.assertEqual(again["result"], first["result"])
        self.assertEqual(again["attempts"], first["attempts"])
        summary = self.sessions.get_evaluation(self.session_id, evaluation_id)
        self.assertEqual(summary["status"], "completed")
        self.assertIsNotNone(summary["result"])
        with self.sessions._db() as db:
            row = db.execute(
                "SELECT status FROM evaluations WHERE session_id=? AND id=?",
                (self.session_id, evaluation_id),
            ).fetchone()
        self.assertEqual(row["status"], "completed")

        # Retrying the unchanged completed evaluation is still a no-op.
        retry = self.sessions.evaluate(self.session_id, evaluation_id, must_not_run)
        self.assertEqual(retry["status"], "completed")
        self.assertEqual(retry["attempts"], first["attempts"])
        self.assertEqual(retry["result"], first["result"])

    def test_rejected_duplicate_sibling_does_not_block_shared_evaluation(self):
        a = self.approve_plan(PAIR, hypothesis="Primary plan.")
        b = self.approve_plan(PAIR, hypothesis="Duplicate plan.")
        self.assertEqual(a["config_fingerprint"], b["config_fingerprint"])
        evaluation_id = self.submit_planned(a, PAIR, "dup-a")
        self.assertEqual(self.submit_planned(b, PAIR, "dup-b"), evaluation_id)
        self.sessions.reject_plan(b["id"], 1)
        # A is fully current/approved, so the shared evaluation must still run.
        result = self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        self.assertEqual(result["status"], "completed")
        a_detail = self.sessions.get_experiment(a["id"])
        self.assertEqual(a_detail["run_status"], "completed")
        self.assertIsNotNone(a_detail["primary_metric"])
        b_detail = self.sessions.get_experiment(b["id"])
        self.assertEqual(b_detail["plan_status"], "rejected")

    def test_rejected_sibling_does_not_block_resubmitted_current_revision(self):
        a = self.approve_plan(PAIR, hypothesis="Primary plan.")
        b = self.approve_plan(PAIR, hypothesis="Duplicate plan.")
        evaluation_id = self.submit_planned(a, PAIR, "dup-a")
        self.assertEqual(self.submit_planned(b, PAIR, "dup-b"), evaluation_id)
        self.sessions.reject_plan(b["id"], 1)
        # Edit A to revision 2 (hypothesis only, same pair/config), approve and resubmit
        # before evaluating so the gate runs against a fresh, unpublished evaluation.
        self.sessions.edit_plan(a["id"], 1, {"hypothesis": "Revised primary hypothesis."})
        approved = self.sessions.approve_plan(a["id"], 2)
        self.assertEqual(self.submit_planned(approved, PAIR, "dup-a-rev2"), evaluation_id)
        result = self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        self.assertEqual(result["status"], "completed")
        detail = self.sessions.get_experiment(a["id"])
        self.assertEqual(detail["active_revision"], 2)
        self.assertEqual(detail["run_status"], "completed")
        self.assertIsNotNone(detail["primary_metric"])

    def test_gate_fails_when_no_linked_experiment_is_current_and_approved(self):
        a = self.approve_plan(PAIR, hypothesis="Primary plan.")
        b = self.approve_plan(PAIR, hypothesis="Duplicate plan.")
        evaluation_id = self.submit_planned(a, PAIR, "stale-a")
        self.assertEqual(self.submit_planned(b, PAIR, "stale-b"), evaluation_id)
        self.sessions.reject_plan(a["id"], 1)
        self.sessions.reject_plan(b["id"], 1)
        with self.assertRaisesRegex(ValueError, "rejected"):
            self.sessions.evaluate(self.session_id, evaluation_id, evaluate_pair)
        self.assert_evaluation_failed(evaluation_id, "rejected")

    def test_legacy_evaluation_without_evidence_remains_readable_and_evaluable(self):
        pair = {role: canonical_expression(PAIR[role]) for role in ("control", "variant")}
        with self.sessions._db() as db:
            db.execute(
                "INSERT INTO evaluations(session_id,id,pair,status) VALUES(?,?,?,?)",
                (self.session_id, "legacy-eval", json.dumps(pair), "queued"),
            )
        shown = self.sessions.show(self.session_id)
        self.assertEqual(
            [item["evaluation_id"] for item in shown["evaluations"]], ["legacy-eval"],
        )
        self.assertEqual(shown["experiments"], [])
        self.assertEqual(
            self.sessions.get_evaluation(self.session_id, "legacy-eval")["status"],
            "queued",
        )
        self.assertEqual(
            self.sessions.experiment_evidence_for_evaluation(
                self.session_id, "legacy-eval",
            ),
            [],
        )
        result = self.sessions.evaluate(self.session_id, "legacy-eval", evaluate_pair)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(Path(result["artifact"]).is_file())
        readback = self.sessions.get_evaluation(self.session_id, "legacy-eval")
        self.assertEqual(readback["result"], result["result"])
        self.assertEqual(
            self.sessions.list_experiments(session_id=self.session_id), [],
        )

    def test_create_never_accepts_credentials_as_store_configuration(self):
        base = {"name": "test-model", "base_url": ""}
        for config in (base | {"api_key": "secret"}, base | {"base_url": "https://secret@example.test"}):
            with self.subTest(config=config), self.assertRaises(ValueError):
                self.sessions.create(self.scope, config)

    def test_cli_list_reads_existing_sessions_without_model_credentials(self):
        env = {name: value for name, value in os.environ.items()
               if name not in ("DEEPSEEK_API_KEY", "ALPHAX_LLM_API_KEY")}
        script = str(HERE / "run_research_session.py")

        def cli(store, *arguments):
            completed = subprocess.run(
                [sys.executable, script, "--store", str(store), *arguments],
                capture_output=True, text=True, timeout=15, env=env,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return json.loads(completed.stdout)

        empty = self.root / "empty-store"
        self.assertEqual(cli(empty, "list"), [])
        with patch("alphax.research_session.utc_now", return_value="2099-01-01T00:00:01+00:00"):
            second_scope = prepare_scope(self.config | {"universe": "synthetic-two"}, self.root)
            second_id = self.sessions.create(second_scope, {"name": "other-model", "base_url": ""})
        first = self.sessions.session(self.session_id)
        second = self.sessions.session(second_id)
        listed = cli(self.store, "list")
        self.assertEqual(listed, [
            {"session_id": second_id, "universe": "synthetic-two",
             "as_of": second["scope"]["as_of"], "created_at": second["created_at"]},
            {"session_id": self.session_id, "universe": "synthetic",
             "as_of": first["scope"]["as_of"], "created_at": first["created_at"]},
        ])
        shown = cli(self.store, "show", listed[0]["session_id"])
        self.assertEqual(shown["id"], second_id)

    def test_evaluation_excludes_concurrent_writers_and_recovers_after_interruption(self):
        entered, release = Event(), Event()
        identifier = self.queue()

        def dies(_scope, _pair):
            entered.set()
            if not release.wait(10):
                raise RuntimeError("Fixture timed out")
            raise ProcessStopped

        with ThreadPoolExecutor(max_workers=1) as workers:
            run = workers.submit(self.sessions.evaluate, self.session_id, identifier, dies)
            try:
                self.assertTrue(entered.wait(5))
                second = ResearchSessions(self.store)
                self.assertEqual(second.get_evaluation(self.session_id, identifier)["status"], "running")
                with self.assertRaises(RunLockBusy):
                    second.evaluate(self.session_id, identifier, evaluate_pair)
            finally:
                release.set()
            with self.assertRaises(ProcessStopped):
                run.result()
        abandoned = second.get_evaluation(self.session_id, identifier)
        self.assertEqual((abandoned["status"], abandoned["result"]), ("interrupted", None))
        finished = second.evaluate(self.session_id, identifier, evaluate_pair)
        self.assertEqual((finished["status"], finished["attempts"]), ("completed", 2))
        self.assertEqual(list(Path(finished["artifact"]).parent.glob("*.json")), [Path(finished["artifact"])])

    def test_published_result_recovers_if_process_stops_before_sqlite_completion(self):
        identifier = self.queue()
        update = self.sessions._evaluation_state

        def stop_on_commit(session_id, evaluation_id, status, reason=None):
            if status == "completed":
                raise ProcessStopped
            update(session_id, evaluation_id, status, reason)

        with patch.object(self.sessions, "_evaluation_state", side_effect=stop_on_commit):
            with self.assertRaises(ProcessStopped):
                self.sessions.evaluate(self.session_id, identifier, evaluate_pair)
        second = ResearchSessions(self.store)
        self.assertEqual(second.get_evaluation(self.session_id, identifier)["status"], "completed")
        with patch("research_pair.evaluate_pair", side_effect=AssertionError) as invalid:
            result = second.evaluate(self.session_id, identifier, invalid)
        self.assertEqual(result["attempts"], 1)
        invalid.assert_not_called()

    def test_missing_artifact_marks_only_that_evaluation_unavailable(self):
        first = self.queue("first")
        second = self.queue("second", pair=PAIR | {"variant": low_vol(9)})
        first_result = self.sessions.evaluate(self.session_id, first, evaluate_pair)
        completed = self.sessions.evaluate(self.session_id, second, evaluate_pair)
        Path(first_result["artifact"]).unlink()

        snapshot = self.sessions.show(self.session_id)
        evaluations = {item["evaluation_id"]: item for item in snapshot["evaluations"]}
        self.assertEqual(evaluations[first], {
            "evaluation_id": first, "status": "unavailable", "attempts": 1,
            "reason": "Published evaluation artifact is missing", "pair": PAIR, "result": None,
        })
        self.assertEqual(evaluations[second]["status"], "completed")
        self.assertEqual(evaluations[second]["result"], completed["result"])
        self.assertEqual(self.sessions.get_evaluation(self.session_id, second)["result"], completed["result"])
        with self.assertRaisesRegex(ValueError, "Published evaluation artifact is missing"):
            self.sessions.get_evaluation(self.session_id, first)

        command = [sys.executable, str(HERE / "run_research_session.py"), "--store", str(self.store)]
        shown = json.loads(subprocess.check_output([*command, "show", self.session_id], text=True, timeout=15))
        cli_evaluations = {item["evaluation_id"]: item for item in shown["evaluations"]}
        self.assertEqual(cli_evaluations[first]["status"], "unavailable")
        self.assertEqual(cli_evaluations[second]["result"], completed["result"])
        failed = subprocess.run([*command, "evaluate", self.session_id, first],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("Published evaluation artifact is missing", failed.stderr)

        details = [
            self.sessions.get_experiment(item["id"])
            for item in self.sessions.list_experiments(session_id=self.session_id)
        ]
        first_detail = next(
            detail for detail in details
            if any(evidence["evaluation_id"] == first for evidence in detail["evidence"])
        )
        self.assertEqual(first_detail["run_status"], "completed")
        self.assertEqual(first_detail["stage"], "Training diagnostic")
        first_evidence = next(
            evidence for evidence in first_detail["evidence"]
            if evidence["evaluation_id"] == first
        )
        self.assertEqual(first_evidence["status"], "unavailable")
        checks = {check["name"]: check for check in first_detail["checks"]}
        self.assertEqual(checks["evaluation_evidence"]["state"], "pending")

    def test_cli_round_trip_uses_published_metrics_after_process_restart(self):
        observed = []
        replies = []

        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                observed.append(payload)
                turn = replies.pop(0)(payload["messages"])
                encoded = json.dumps({"choices": [turn]}, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"data: " + encoded + b"\n\ndata: [DONE]\n\n")

            def log_message(self, *_args):
                pass

        def call(name, args):
            return {"finish_reason": "tool_calls", "delta": {"tool_calls": [{
                "index": 0, "type": "function", "id": name, "function": {"name": name, "arguments": json.dumps(args)},
            }]}}

        def stop(text):
            return {"finish_reason": "stop", "delta": {"content": text}}

        def cli(*args):
            process = subprocess.run(
                [sys.executable, str(HERE / "run_research_session.py"), "--store", str(self.store), *args],
                capture_output=True, text=True, check=True, timeout=20,
                env=os.environ | {"ALPHAX_LLM_API_KEY": "offline-key"},
            )
            return json.loads(process.stdout)

        with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                scope = self.root / "scope.json"
                scope.write_text(json.dumps(self.config), encoding="utf-8")
                session_id = cli("create", "--scope", str(scope), "--base-url",
                                 f"http://127.0.0.1:{server.server_port}")["session_id"]
                self.approve_plan(session_id=session_id)
                replies.extend((
                    lambda _: call("validate_expression", {"expression": PAIR["variant"]}),
                    lambda _: call("submit_pair_evaluation", PAIR),
                    lambda messages: stop(json.loads(messages[-1]["content"])["result"]["evaluation_id"]),
                ))
                initial = cli("send", session_id, "--request-id", "first", "--message", "Compare volatility windows")
                evaluation_id = initial["answer"]
                evaluation = cli("evaluate", session_id, evaluation_id)["result"]
                replies.extend((
                    lambda _: call("get_pair_evaluation", {"evaluation": {"id": evaluation_id}}),
                    lambda messages: stop(messages[-1]["content"]),
                ))
                followup = cli("send", session_id, "--request-id", "followup", "--message", "Show the original result")
                readback = json.loads(followup["answer"])["result"]["result"]
                self.assertEqual(readback, evaluation)
                sessions = cli("show", session_id)
                self.assertEqual([turn["status"] for turn in sessions["turns"]], ["completed", "completed"])
                self.assertIn(evaluation_id, observed[3]["messages"][-2]["content"])
                self.assertNotIn("offline-key", json.dumps(sessions))
            finally:
                server.shutdown()
                thread.join()
