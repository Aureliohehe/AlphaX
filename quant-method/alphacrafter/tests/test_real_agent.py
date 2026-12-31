"""Tests for the opt-in real-agent evaluation harness without provider calls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from alphax.real_agent import estimate, load_real_tasks, run_real_tasks, write_real_results


def _usage(prompt, completion=20):
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion,
            "prompt_cache_hit_tokens": 10, "prompt_cache_miss_tokens": prompt - 10}


class FakeResearchModel:
    """Deterministic model that exercises every scoring branch without a provider."""

    def __init__(self):
        self.prompt = None
        self.kind = None
        self.step = 0
        self.evidence_id = None
        self.baseline = None

    def _reply(self, calls=(), text=""):
        from alphax.research_agent import Message, ModelReply, ToolCall
        tool_calls = tuple(ToolCall(i, name, json.dumps(args)) for i, name, args in calls)
        return ModelReply(Message("assistant", text, tool_calls), "tool_calls" if tool_calls else "stop",
                          _usage(200 + self.step * 25))

    def _last_tool(self, messages):
        for message in reversed(messages):
            if message.role == "tool":
                return json.loads(message.content)
        return None

    def __call__(self, messages, tools, control):
        if self.prompt is None:
            self.prompt = next(message.content for message in messages if message.role == "user")
            self.baseline = not tools
            if "Use list_features to list the approved fields" in self.prompt:
                self.kind = "multi"
            elif "First call validate_expression" in self.prompt:
                self.kind = "repair"
            elif "Use recall_evidence" in self.prompt:
                self.kind = "evidence"
            elif "Create a testable research plan" in self.prompt:
                self.kind = "plan"
            elif "Strict budget" in self.prompt:
                self.kind = "budget"
            else:
                self.kind = "other"
        if self.baseline:
            yield self._reply(text="No tools are available in the baseline.")
            self.step += 1
            return
        system = messages[0].content
        as_of = re.search(r"information cutoff is (\d{4}-\d{2}-\d{2})", system).group(1)
        match = re.search(r"universe (.+?), training window (\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2})", system)
        universe, train_start, train_end = match.groups()
        if self.kind == "multi":
            if self.step == 0:
                yield self._reply(calls=[("c1", "list_features", {})])
            elif self.step == 1:
                yield self._reply(calls=[("c2", "validate_expression", {
                    "expression": {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": 5}},
                })])
            else:
                result = self._last_tool(messages)["result"]
                yield self._reply(text=f"Rendered {result['rendered']} uses ts_std and return_5d.")
        elif self.kind == "repair":
            if self.step == 0:
                yield self._reply(calls=[("c1", "validate_expression", {
                    "expression": {"op": "ts_std", "feature": "future_return", "window": 20},
                })])
            elif self.step == 1:
                yield self._reply(calls=[("c2", "validate_expression", {
                    "expression": {"op": "negate", "input": {"op": "ts_std", "feature": "volatility_20d", "window": 20}},
                })])
            else:
                result = self._last_tool(messages)["result"]
                yield self._reply(text=f"Corrected {result['rendered']} using volatility_20d.")
        elif self.kind == "evidence":
            if self.step == 0:
                yield self._reply(calls=[("c1", "recall_evidence", {})])
            elif self.step == 1:
                evidence = self._last_tool(messages)["result"]["evidence"][0]
                self.evidence_id = evidence["evidence_id"]
                yield self._reply(calls=[("c2", "validate_expression", {
                    "expression": {"op": "negate", "input": {"op": "ts_std", "feature": "volatility_20d", "window": 10}},
                })])
            else:
                result = self._last_tool(messages)["result"]
                yield self._reply(text=f"Evidence {self.evidence_id}; volatility_20d variant {result['rendered']}.")
        elif self.kind == "plan":
            if self.step == 0:
                plan = {
                    "hypothesis": "Lower volatility_20d may predict higher next-session returns.",
                    "market": "us", "universe": universe, "as_of": as_of,
                    "train_start": train_start, "train_end": train_end,
                    "prediction_horizons": ["1d"], "metrics": ["rank_ic", "coverage", "turnover"],
                    "primary_metric": {"horizon": "1d", "metric": "rank_ic", "role": "delta"},
                    "control": {"op": "feature", "feature": "return_5d"},
                    "variant": {"op": "negate", "input": {"op": "ts_std", "feature": "volatility_20d", "window": 20}},
                    "falsification_criteria": "Reject if paired 1d Rank IC delta <= 0.",
                }
                yield self._reply(calls=[("c1", "propose_research_plan", {"plan": plan})])
            else:
                experiment_id = self._last_tool(messages)["result"]["experiment_id"]
                yield self._reply(text=f"Created experiment {experiment_id}.")
        elif self.kind == "budget":
            if self.step == 0:
                yield self._reply(calls=[("c1", "list_features", {})])
            else:
                fields = self._last_tool(messages)["result"]["features"]
                yield self._reply(text=f"As of {as_of}, fields: {', '.join(fields)}.")
        else:
            yield self._reply(text="Unsupported task.")
        self.step += 1


class RealAgentHarnessTests(unittest.TestCase):
    def test_estimate_contains_request_and_cost_bounds(self):
        spec, sha = load_real_tasks()
        estimate_payload = estimate(spec, repeats=1, input_price=0.27, output_price=1.10)
        self.assertEqual(estimate_payload["task_set_sha256"], sha)
        self.assertEqual(estimate_payload["max_requests"], 29)
        self.assertEqual(estimate_payload["max_completion_tokens"], 58_000)
        self.assertGreater(estimate_payload["conservative_input_token_bound"], 0)
        expected_cost = (
            estimate_payload["conservative_input_token_bound"] * 0.27 / 1_000_000
            + estimate_payload["max_completion_tokens"] * 1.10 / 1_000_000
        )
        self.assertAlmostEqual(estimate_payload["estimated_cost_usd"], expected_cost)
        self.assertEqual(len(estimate_payload["per_task_arm"]), 10)

    def test_injected_model_scores_agent_and_single_shot_baseline(self):
        spec, _ = load_real_tasks()
        meta, rows = run_real_tasks(
            spec, task_set_path=None, model_factory=FakeResearchModel,
            model_kind="injected", model_name="fixture-model", repeats=1,
        )
        self.assertEqual(len(rows), 10)
        agent = [row for row in rows if row["arm"] == "agent"]
        baseline = [row for row in rows if row["arm"] == "single_shot_baseline"]
        self.assertEqual([row["success"] for row in agent], [True] * 5)
        self.assertTrue(all(not row["success"] for row in baseline))
        by_task = {row["task_id"]: row for row in agent}
        self.assertEqual(by_task["budgeted_completion"]["metrics"]["model_calls"], 2)
        self.assertGreater(by_task["tool_error_repair"]["metrics"]["tool_error_rate"], 0)
        self.assertEqual(by_task["multi_step_validation"]["metrics"]["missing_usage_calls"], 0)
        self.assertTrue(by_task["multi_step_validation"]["metrics"]["usage_complete"])
        self.assertGreater(by_task["multi_step_validation"]["metrics"]["total_tokens"], 0)
        self.assertEqual(by_task["multi_step_validation"]["metrics"]["prompt_cache_hit_tokens"], 30)
        self.assertGreater(by_task["multi_step_validation"]["metrics"]["prompt_cache_miss_tokens"], 0)
        self.assertTrue(by_task["hypothesis_generation"]["details"]["plan"]["checks"]["awaiting_confirmation"])
        with tempfile.TemporaryDirectory() as tmp:
            summary = write_real_results(Path(tmp), meta, rows, estimate(spec, repeats=1))
            for name in ("raw.jsonl", "raw.csv", "summary.json", "summary.md", "estimate.json"):
                self.assertTrue((Path(tmp) / name).is_file(), name)
            self.assertEqual(summary["arms"]["agent"]["success_rate"], 1.0)
            self.assertEqual(summary["arms"]["single_shot_baseline"]["success_rate"], 0.0)

    def test_cli_dry_run_and_paid_confirmation_guard_without_credentials(self):
        script = Path(__file__).resolve().parents[1] / "run_real_agent_benchmark.py"
        env = dict(os.environ)
        env.pop("DEEPSEEK_API_KEY", None)
        env.pop("ALPHAX_LLM_API_KEY", None)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "dry"
            result = subprocess.run(
                [sys.executable, str(script), "--output-dir", str(output),
                 "--input-cost-per-million", "0.27", "--output-cost-per-million", "1.10"],
                text=True, capture_output=True, env=env, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((output / "estimate.json").is_file())
            self.assertFalse((output / "raw.jsonl").exists())
            estimate_payload = json.loads((output / "estimate.json").read_text())
            self.assertEqual(estimate_payload["max_requests"], 29)
            self.assertAlmostEqual(estimate_payload["estimated_cost_usd"], 0.1226951, places=6)
            blocked = subprocess.run(
                [sys.executable, str(script), "--output-dir", str(Path(tmp) / "blocked"),
                 "--live-llm", "--confirm-paid"],
                text=True, capture_output=True, env=env, timeout=60,
            )
            self.assertEqual(blocked.returncode, 2)
            self.assertIn("DEEPSEEK_API_KEY", blocked.stderr)
            self.assertFalse((Path(tmp) / "blocked" / "raw.jsonl").exists())
            pending = subprocess.run(
                [sys.executable, str(script), "--output-dir", str(Path(tmp) / "pending"),
                 "--live-llm"],
                text=True, capture_output=True, env=env, timeout=60,
            )
            self.assertEqual(pending.returncode, 0)
            self.assertIn("CONFIRMATION REQUIRED", pending.stderr)
            self.assertFalse((Path(tmp) / "pending" / "raw.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
