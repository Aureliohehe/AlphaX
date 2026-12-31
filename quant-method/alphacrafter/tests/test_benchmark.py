"""Tests for the versioned system benchmark harness and its invariants."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from alphax.benchmark import (
    BENCHMARK_VERSION, ALL_MOCK_SUITES, load_task_set, run_benchmark, run_suites,
    write_results, _run_case,
)


class BenchmarkTests(unittest.TestCase):
    def test_task_set_is_versioned_and_fixed(self):
        tasks, sha = load_task_set()
        self.assertEqual(tasks["task_set_version"], "alphax-system-benchmark-tasks-v1")
        self.assertEqual(len(sha), 64)
        self.assertGreaterEqual(len(tasks["agent"]["tasks"]), 10)
        self.assertGreaterEqual(len(tasks["domain"]["invalid_expressions"]), 15)
        self.assertEqual(tasks["session"]["pair"]["control"]["op"], "feature")
        self.assertTrue(tasks["agent"]["live_tasks"])

    def test_agent_runtime_mock_controls_and_budget_sweep(self):
        tasks, _ = load_task_set()
        meta, rows = run_suites(mode="fast", suites=["agent_runtime"], repeat_override=1)
        self.assertEqual(meta["model"]["kind"], "mock")
        self.assertEqual(meta["task_set_version"], tasks["task_set_version"])
        self.assertEqual(len(rows), len(tasks["agent"]["tasks"]) + len(tasks["agent"]["budget_sweep"]["model_call_limits"]))
        self.assertTrue(all(row["status"] == "ok" and row["success"] for row in rows))
        by_case = {row["case_id"]: row for row in rows}
        self.assertEqual(by_case["agent/invalid_then_repair"]["metrics"]["model_calls"], 3)
        self.assertGreater(by_case["agent/invalid_then_repair"]["metrics"]["tool_error_rate"], 0)
        self.assertGreater(by_case["agent/duplicate_tool_calls"]["metrics"]["duplicate_tool_call_rate"], 0)
        self.assertEqual(by_case["agent/provider_failure"]["details"]["runtime_status"], "failed")
        self.assertEqual(by_case["agent/deadline_timeout"]["details"]["runtime_status"], "timed_out")
        self.assertEqual(by_case["agent/cancelled_stream"]["details"]["runtime_status"], "cancelled")
        self.assertEqual(by_case["agent/stubborn_budget_stop"]["metrics"]["model_calls"], 3)
        self.assertEqual(by_case["agent/model_budget_exhausted"]["metrics"]["tool_calls"], 0)
        self.assertEqual(by_case["agent/reserve_final_reply"]["metrics"]["model_calls"], 2)
        for limit in (1, 2, 3, 4):
            row = by_case[f"budget_sweep/model_calls={limit}"]
            self.assertEqual(row["metrics"]["observed_model_calls"], limit)
            self.assertEqual(row["metrics"]["tool_calls"], max(0, limit - 1))
        self.assertTrue(all(row["tags"] for row in rows))

    def test_domain_constraints_and_pit_invariants(self):
        meta, rows = run_suites(mode="fast", suites=["domain_constraints"], repeat_override=1)
        self.assertTrue(all(row["status"] == "ok" and row["success"] for row in rows), [
            (row["case_id"], row["details"]) for row in rows if not row["success"]
        ])
        invalid = [row for row in rows if "/dsl_invalid/" in row["case_id"]]
        valid = [row for row in rows if "/dsl_valid/" in row["case_id"]]
        pit = [row for row in rows if "/pit/" in row["case_id"]]
        self.assertTrue(invalid and all(row["metrics"]["intercepted"] == 1 for row in invalid))
        self.assertTrue(valid and all(row["metrics"]["accepted"] == 1 for row in valid))
        self.assertEqual(len(pit), 6)
        tamper = next(row for row in pit if row["case_id"].endswith("target_tamper_invariance"))
        self.assertEqual(tamper["metrics"]["horizons_equal"], 1)
        swap = next(row for row in pit if row["case_id"].endswith("pair_swap_consistency"))
        self.assertEqual(swap["metrics"]["sample_equal"], 1)
        self.assertLess(swap["metrics"]["max_symmetry_error"], 1e-12)

    def test_performance_measures_latency_and_batch_equivalence(self):
        meta, rows = run_suites(mode="fast", suites=["performance"], repeat_override=1)
        self.assertTrue(all(row["status"] == "ok" and row["success"] for row in rows))
        expressions = [row for row in rows if row["case_id"].startswith("performance/expression/")]
        self.assertGreaterEqual(len(expressions), 9)
        for row in expressions:
            self.assertGreater(row["metrics"]["latency_ms"], 0)
            self.assertGreater(row["metrics"]["throughput_rows_per_s"], 0)
        batch = next(row for row in rows if row["case_id"] == "performance/batch_vs_single")
        self.assertGreater(batch["metrics"]["single_total_s"], 0)
        self.assertGreater(batch["metrics"]["batch_total_s"], 0)
        self.assertTrue(batch["details"]["results_equal"])

    def test_session_reliability_and_compaction_accounting_gap(self):
        meta, rows = run_suites(mode="fast", suites=["session_reliability"], repeat_override=1)
        self.assertTrue(all(row["status"] == "ok" and row["success"] for row in rows), [
            (row["case_id"], row["error"], row["details"]) for row in rows if not row["success"] or row["status"] != "ok"
        ])
        compaction = next(row for row in rows if row["case_id"] == "session/compaction_checkpoint_persistence")
        self.assertEqual(compaction["metrics"]["unaccounted_model_calls"], 0)
        self.assertEqual(compaction["metrics"]["unaccounted_tokens"], 0)
        self.assertEqual(
            compaction["metrics"]["adapter_total_tokens"],
            compaction["metrics"]["reported_model_finished_tokens"],
        )
        self.assertGreaterEqual(compaction["metrics"]["context_compacted_usage_tokens"], 0)
        reproduction = next(row for row in rows if row["case_id"] == "session/experiment_reproduction_consistency")
        self.assertEqual(reproduction["metrics"]["duplicate_detected"], 1)
        self.assertEqual(reproduction["metrics"]["reproduction_results_equal"], 1)

    def test_research_bench_offline_arms_have_frozen_oos_fields(self):
        meta, rows = run_suites(mode="fast", suites=["research_bench"], repeat_override=1)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["status"], "ok")
        self.assertTrue(row["success"])
        self.assertEqual(row["metrics"]["template.budget"], 4)
        self.assertEqual(row["metrics"]["random.budget"], 4)
        self.assertIn("template.oos_survival_rate", row["metrics"])
        self.assertIn("random.discovery_efficiency", row["metrics"])
        self.assertIn("frozen_sha256", row["details"])
        self.assertIn("arms", row["details"])

    def test_outputs_preserve_failures_and_aggregate_repeats(self):
        meta, rows = run_suites(mode="fast", suites=["agent_runtime"], repeat_override=1)
        failing = _run_case(
            suite="agent_runtime", case_id="agent/injected_timeout", tags=["agent_runtime", "injected"],
            repeat=0, seed=1, model_kind="mock",
            func=lambda: (_ for _ in ()).throw(TimeoutError("synthetic timeout")),
        )
        rows = [*rows, failing]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "results"
            summary = write_results(output, meta, rows)
            for name in ("raw.jsonl", "raw.csv", "summary.json", "summary.md", "run_meta.json"):
                self.assertTrue((output / name).is_file(), name)
            self.assertEqual(summary["failure_count"], 1)
            self.assertEqual(summary["failures"][0]["error_type"], "TimeoutError")
            raw_rows = [json.loads(line) for line in (output / "raw.jsonl").read_text().splitlines()]
            self.assertEqual(len(raw_rows), len(rows))
            self.assertTrue(any(row["status"] == "error" for row in raw_rows))
            csv_text = (output / "raw.csv").read_text()
            self.assertIn("injected_timeout", csv_text)
            cases = {case["case_id"]: case for case in summary["cases"]}
            direct = cases["agent/direct_answer"]
            self.assertEqual(direct["metrics"]["model_calls"]["n"], 1)
            self.assertIn("median", direct["metrics"]["model_calls"])
            with self.assertRaisesRegex(ValueError, "already contains benchmark results"):
                write_results(output, meta, rows)

    def test_live_is_opt_in_and_fails_before_spend_without_credentials(self):
        with self.assertRaisesRegex(ValueError, "explicit live=True"):
            run_suites(mode="fast", suites=["agent_live"], live=False)
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "", "ALPHAX_LLM_API_KEY": "",
                                       "ALPHAX_BENCH_BASE_URL": ""}, clear=False):
            with self.assertRaisesRegex(ValueError, "DEEPSEEK_API_KEY"):
                run_suites(mode="fast", suites=["agent_live"], live=True)

    def test_benchmark_version_is_recorded(self):
        meta, rows = run_suites(mode="fast", suites=["agent_runtime"], repeat_override=1)
        self.assertEqual(meta["benchmark_version"], BENCHMARK_VERSION)
        self.assertTrue(all(row["benchmark_version"] == BENCHMARK_VERSION for row in rows))


if __name__ == "__main__":
    unittest.main()
