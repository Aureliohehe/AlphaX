"""Tests for Stage 3 basic loop, memory ablation and tool feedback."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from alphax.real_agent import _session_context
from alphax.research_agent import Message, ResearchContext, RunLimits, ToolCall, _tool_result
from alphax.research_session import ResearchSessions
from alphax.stage3 import (
    STAGE3_TOOLS, BudgetExhausted, BudgetTracker, BudgetedModel, _parse_cited_ids,
    _run_stage3_case, _score_stage3, build_prompt, build_stage3_fixture, load_stage3_tasks,
)
from alphax.stage3_faults import run_fault_matrix
from alphax.tool_loop import basic_toolset


class Stage3FakeModel:
    def __init__(self, required_id=None, mode="tools"):
        self.required_id = required_id
        self.mode = mode
        self.step = 0

    def __call__(self, messages, tools, control):
        from alphax.research_agent import ModelReply, ToolCall
        if self.mode == "memory_full":
            reply = ModelReply(Message("assistant", json.dumps({"evidence_ids": [self.required_id]})),
                               "stop", {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40})
            yield reply
            return
        task = None
        if self.step == 0:
            task = {
                "op": "negate",
                "input": {"op": "ts_std", "feature": "return_5d", "window": 5},
            }
            yield ModelReply(Message("assistant", "", (ToolCall("c1", "validate_expression", json.dumps({"expression": task})),)),
                             "tool_calls", {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40})
        else:
            yield ModelReply(Message("assistant", "Rendered expression uses ts_std, return_5d, 5."),
                             "stop", {"prompt_tokens": 40, "completion_tokens": 10, "total_tokens": 50})
        self.step += 1


class Stage3Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec, cls.sha = load_stage3_tasks()
        cls.temp = tempfile.TemporaryDirectory()
        cls.fixture = build_stage3_fixture(Path(cls.temp.name) / "fixture", cls.spec, "medium")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_structured_error_feedback_is_actionable_and_bounded(self):
        features = ("return_5d", "volatility_20d")
        legacy = ResearchContext(__import__("datetime").date(2022, 3, 7), features, tool_feedback="legacy")
        structured = ResearchContext(__import__("datetime").date(2022, 3, 7), features, tool_feedback="structured")
        call = ToolCall("c1", "validate_expression", json.dumps({
            "expression": {"op": "ts_std", "feature": "future_return", "window": 20},
        }))
        legacy_tools = {t.name: t for t in __import__("alphax.research_agent", fromlist=["research_tools"]).research_tools(legacy)}
        structured_tools = {t.name: t for t in __import__("alphax.research_agent", fromlist=["research_tools"]).research_tools(structured)}
        old = _tool_result(legacy_tools["validate_expression"], call)
        new = _tool_result(structured_tools["validate_expression"], call)
        self.assertEqual(old["error"]["code"], "invalid_arguments")
        self.assertNotIn("available_fields", old["error"])
        self.assertTrue(new["error"]["retryable"])
        self.assertEqual(new["error"]["unavailable_features"], ["future_return"])
        self.assertEqual(new["error"]["available_fields"], ["return_5d", "volatility_20d"])
        self.assertFalse(new["error"]["available_fields_truncated"])
        self.assertIn("hint", new["error"])
        self.assertEqual(new["error"]["message"], old["error"]["message"])

        many = tuple(f"feature_{index:03d}" for index in range(500))
        context = ResearchContext(__import__("datetime").date(2022, 3, 7), many, tool_feedback="structured")
        tools = {t.name: t for t in __import__("alphax.research_agent", fromlist=["research_tools"]).research_tools(context)}
        large = _tool_result(tools["validate_expression"], call)
        self.assertTrue(large["error"]["available_fields_truncated"])
        self.assertLess(len(json.dumps(large, ensure_ascii=False).encode("utf-8")), 1200)
        self.assertIn("list_features", large["error"]["hint"])

    def test_basic_tool_schema_matches_alphax_filtered_tools(self):
        scope = self.fixture["scope"]
        context = _session_context(scope)
        sessions = ResearchSessions(Path(self.temp.name) / "schema-store")
        session_id = sessions.create(scope, {"name": "schema", "base_url": ""})
        ax_tools = sessions._tools(session_id, scope, context, turn_id=None, tool_names=list(STAGE3_TOOLS))
        basic_tools = basic_toolset(scope, context, {})
        self.assertEqual(
            [(t.name, t.description, t.object_parameters) for t in ax_tools],
            [(t.name, t.description, t.object_parameters) for t in basic_tools],
        )

    def test_memory_fixture_labels_scales_and_modes(self):
        self.assertEqual(len(self.fixture["records"]), 20)
        categories = {record["category"] for record in self.fixture["records"]}
        self.assertEqual(categories, {"core", "irrelevant", "stale", "incompatible"})
        for memory_task in self.spec["memory_tasks"]:
            required = self.fixture["required_by_task"][memory_task["id"]]
            self.assertEqual(len(required), 1)
        with tempfile.TemporaryDirectory() as tmp:
            small = build_stage3_fixture(Path(tmp) / "small", self.spec, "small")
            large = build_stage3_fixture(Path(tmp) / "large", self.spec, "large")
        self.assertEqual(len(small["records"]), 6)
        self.assertEqual(len(large["records"]), 60)
        for fixture in (small, self.fixture, large):
            scope = fixture["scope"]
            self.assertTrue(all(key in scope["memory_db"] for key in ["memory"]))
            visible_ids = {r["evidence_id"] for r in fixture["records"] if r["category"] in ("core", "irrelevant")}
            stale = {r["evidence_id"] for r in fixture["records"] if r["category"] == "stale"}
            incompatible = {r["evidence_id"] for r in fixture["records"] if r["category"] == "incompatible"}
            self.assertFalse(visible_ids & stale)
            self.assertFalse(visible_ids & incompatible)
        task = next(t for t in self.spec["tasks"] if t["scenario"] == "memory_evidence")
        full = build_prompt(task, self.spec, self.fixture, "full_prompt")
        self.assertIn(self.fixture["required_by_task"][task["memory_task_id"]][0], full)
        tool_prompt = build_prompt(task, self.spec, self.fixture, "tool_retrieval")
        self.assertIn("recall_evidence", tool_prompt)
        no_evidence = build_prompt(task, self.spec, self.fixture, "no_evidence")
        self.assertIn("No historical evidence is available", no_evidence)

    def test_memory_scoring_tracks_accuracy_wrong_citations_and_sanity(self):
        task = next(t for t in self.spec["tasks"] if t["scenario"] == "memory_evidence")
        required = self.fixture["required_by_task"][task["memory_task_id"]][0]
        stale = next(r["evidence_id"] for r in self.fixture["records"] if r["category"] == "stale")
        status_ok, metrics, details = _score_stage3(
            task, "alphax_runtime", self.fixture, self.fixture["scope"], [],
            json.dumps({"evidence_ids": [required]}), "completed", self.spec, "tool_retrieval",
        )
        self.assertTrue(status_ok)
        self.assertEqual(metrics["evidence_citation_accuracy"], 1.0)
        self.assertEqual(metrics["wrong_citation_rate"], 0.0)
        _, mixed, mixed_details = _score_stage3(
            task, "alphax_runtime", self.fixture, self.fixture["scope"], [],
            f"IDs: {required}, {stale}", "completed", self.spec, "full_prompt",
        )
        self.assertAlmostEqual(mixed["evidence_citation_accuracy"], 1.0)
        self.assertAlmostEqual(mixed["wrong_citation_rate"], 0.5)
        self.assertEqual(mixed_details["wrong_categories"], {"stale": 1})
        _, empty, empty_details = _score_stage3(
            task, "alphax_runtime", self.fixture, self.fixture["scope"], [],
            "{\"evidence_ids\": []}", "completed", self.spec, "no_evidence",
        )
        self.assertEqual(empty["evidence_citation_accuracy"], 0.0)
        self.assertEqual(empty["sanity_empty_citation"], 1)
        self.assertEqual(_parse_cited_ids(f"x {required} {required}"), [required])

    def test_fault_injection_matrix_separates_loop_capability_and_runtime_constraints(self):
        matrix = run_fault_matrix(self.spec)
        rows = {(row["scenario"], row["arm"]): row for row in matrix["rows"]}
        for scenario in ("normal_tool_loop", "tool_error_recovery", "budget_exhaustion",
                         "historical_evidence_scope_filter"):
            self.assertTrue(rows[(scenario, "alphax_runtime")]["passed"], scenario)
            self.assertTrue(rows[(scenario, "basic_tool_loop")]["passed"], scenario)
        for scenario in ("duplicate_request", "interruption_recovery", "plan_approval_gate"):
            self.assertTrue(rows[(scenario, "alphax_runtime")]["passed"], scenario)
        for scenario in ("duplicate_request", "interruption_recovery", "plan_approval_gate"):
            self.assertFalse(rows[(scenario, "basic_tool_loop")]["passed"], scenario)
        legacy = rows[("tool_feedback_repair", "alphax_runtime/legacy")]
        structured = rows[("tool_feedback_repair", "alphax_runtime/structured")]
        self.assertTrue(legacy["passed"])
        self.assertTrue(structured["passed"])
        self.assertEqual((legacy["model_calls"], legacy["tool_calls"]), (4, 3))
        self.assertEqual((structured["model_calls"], structured["tool_calls"]), (3, 2))

    def test_stage3_case_execution_with_injected_model_alpha_and_basic(self):
        task = next(t for t in self.spec["tasks"] if t["id"] == "normal_ts_std_return5d")
        with tempfile.TemporaryDirectory() as tmp:
            for arm in ("alphax_runtime", "basic_tool_loop"):
                row = _run_stage3_case(
                    task, self.spec, self.fixture, arm=arm, experiment="task1",
                    model_factory=Stage3FakeModel, model_kind="injected", model_name="fake",
                    repeat=0, feedback="structured", memory_mode=None, memory_scale=None,
                    case_root=Path(tmp) / arm,
                )
                self.assertEqual(row["status"], "ok", row)
                # The injected model skips list_features but validates the exact expression;
                # task success requires the list_features step, so this checks scoring/plumbing.
                self.assertFalse(row["success"])
                self.assertTrue(row["details"]["criteria"]["validation_ok"])
        memory_task = next(t for t in self.spec["tasks"] if t["scenario"] == "memory_evidence")
        required = self.fixture["required_by_task"][memory_task["memory_task_id"]][0]
        with tempfile.TemporaryDirectory() as tmp:
            row = _run_stage3_case(
                memory_task, self.spec, self.fixture, arm="alphax_runtime", experiment="task2",
                model_factory=lambda: Stage3FakeModel(required, "memory_full"),
                model_kind="injected", model_name="fake", repeat=0, feedback="structured",
                memory_mode="full_prompt", memory_scale="medium", case_root=Path(tmp) / "full",
            )
            self.assertTrue(row["success"], row)
            self.assertAlmostEqual(row["metrics"]["evidence_citation_accuracy"], 1.0)
            row_empty = _run_stage3_case(
                memory_task, self.spec, self.fixture, arm="alphax_runtime", experiment="task2",
                model_factory=lambda: Stage3FakeModel("", "memory_full"),
                model_kind="injected", model_name="fake", repeat=0, feedback="structured",
                memory_mode="no_evidence", memory_scale="medium", case_root=Path(tmp) / "none",
            )
            self.assertFalse(row_empty["success"])
            self.assertEqual(row_empty["metrics"]["sanity_empty_citation"], 1)

    def test_write_stage3_results_creates_raw_and_summary(self):
        from alphax.stage3 import write_stage3_results
        row = {
            "experiment": "task3", "arm": "alphax_runtime", "task_id": "repair_future_return",
            "category": "tool_error_repair", "repeat": 0, "feedback_mode": "structured",
            "memory_mode": None, "memory_scale": None, "model_kind": "injected",
            "model_name": "fake", "status": "ok", "success": True, "metrics": {"model_calls": 3},
            "details": {"criteria": {"completed": True}},
        }
        meta = {
            "plan_version": "stage3-ablation-plan-v1", "experiment": "task3",
            "task_set_version": self.spec["task_set_version"], "task_set_sha256": self.sha,
            "model_kind": "injected", "model_name": "fake", "repeats": 1,
            "started_at": "2026-01-01T00:00:00+00:00", "finished_at": "2026-01-01T00:00:00+00:00",
            "duration_s": 0.1,
        }
        with tempfile.TemporaryDirectory() as tmp:
            summary = write_stage3_results(Path(tmp), meta, [row], {"max_requests": 0})
            self.assertEqual(summary["row_count"], 1)
            for name in ("raw.jsonl", "raw.csv", "summary.json", "summary.md", "estimate.json"):
                self.assertTrue((Path(tmp) / name).is_file(), name)

    def test_budget_guard_persists_and_stops_before_next_request(self):
        from alphax.research_agent import ModelReply
        class OneShot:
            def __call__(self, messages, tools, control):
                yield ModelReply(Message("assistant", "ok"), "stop",
                                 {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110})
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "budget.json"
            tracker = BudgetTracker(0.00001, state_file, 0.15, 0.60)
            model = BudgetedModel(OneShot(), tracker)
            first = list(model((Message("user", "hi"),), (), None))
            self.assertEqual(len(first), 1)
            self.assertTrue(tracker.exhausted)
            self.assertEqual(json.loads(state_file.read_text())["requests"], 1)
            with self.assertRaises(BudgetExhausted):
                list(model((Message("user", "again"),), (), None))
            reloaded = BudgetTracker(0.00001, state_file, 0.15, 0.60)
            self.assertTrue(reloaded.exhausted)
            with self.assertRaises(BudgetExhausted):
                reloaded.before_call()


if __name__ == "__main__":
    unittest.main()
