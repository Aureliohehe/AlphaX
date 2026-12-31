#!/usr/bin/env python3
"""Stage 3 ablation runner: basic loop, memory modes and tool feedback.

Default invocation is estimate-only and makes no provider calls. Paid execution
requires both --live-llm and --confirm-paid after reviewing estimate.json.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from alphax.agent_model import ChatCompletionsModel  # noqa: E402
from alphax.stage3 import (  # noqa: E402
    BudgetTracker, BudgetedModel, estimate_plan, load_stage3_tasks,
    run_experiment, write_stage3_results,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--experiment", choices=("task1", "task2", "task3", "all"), default="all")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--repeats", type=int, default=None)
    parser.add_argument("--input-cost-per-million", type=float, default=None)
    parser.add_argument("--output-cost-per-million", type=float, default=None)
    parser.add_argument("--live-llm", action="store_true")
    parser.add_argument("--confirm-paid", action="store_true")
    parser.add_argument("--max-budget-usd", type=float, default=None,
                        help="Hard cumulative budget guard (conservative all-cache-miss accounting).")
    parser.add_argument("--budget-state", type=Path, default=None,
                        help="Persistent budget tracker JSON shared across staged invocations.")
    parser.add_argument("--task-set", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    spec, sha = load_stage3_tasks(args.task_set)
    estimate_payload = estimate_plan(
        spec, experiment=args.experiment, repeats=args.repeats,
        input_price=args.input_cost_per_million, output_price=args.output_cost_per_million,
        task_set_path=args.task_set,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "estimate.json").write_text(
        json.dumps(estimate_payload, indent=2, ensure_ascii=False) + "\n"
    )
    if not (args.live_llm and args.confirm_paid):
        if args.confirm_paid and not args.live_llm:
            print("ERROR: --confirm-paid requires --live-llm.", file=sys.stderr)
            return 2
        if args.live_llm and not args.confirm_paid:
            print("CONFIRMATION REQUIRED: --live-llm alone makes no provider call. "
                  "Review estimate.json, then re-run with --confirm-paid.", file=sys.stderr)
        print(json.dumps({
            "mode": "estimate_only_no_provider_calls",
            "output_dir": str(args.output_dir),
            "experiment": args.experiment,
            "max_requests": estimate_payload["max_requests"],
            "conservative_input_token_bound": estimate_payload["conservative_input_token_bound"],
            "max_completion_tokens": estimate_payload["max_completion_tokens"],
            "estimated_cost_usd": estimate_payload["estimated_cost_usd"],
            "per_experiment": estimate_payload["per_experiment"],
        }, indent=2, ensure_ascii=False))
        return 0
    if args.max_budget_usd is not None and (args.input_cost_per_million is None or args.output_cost_per_million is None):
        print("ERROR: --max-budget-usd requires explicit input/output per-million prices.", file=sys.stderr)
        return 2
    budget_state = args.budget_state or (args.output_dir / "budget_state.json")
    tracker = BudgetTracker(args.max_budget_usd, budget_state,
                            args.input_cost_per_million, args.output_cost_per_million)
    if args.base_url:
        key = os.environ.get("ALPHAX_LLM_API_KEY", "")
        if not key:
            print("ERROR: --base-url live run requires ALPHAX_LLM_API_KEY.", file=sys.stderr)
            return 2
        base_factory = lambda: ChatCompletionsModel(args.model, args.base_url, key)
    else:
        key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not key:
            print("ERROR: live run requires DEEPSEEK_API_KEY (or --base-url + ALPHAX_LLM_API_KEY).", file=sys.stderr)
            return 2
        base_factory = lambda: ChatCompletionsModel.deepseek(args.model, key)
    model_factory = lambda: BudgetedModel(base_factory(), tracker)
    experiments = ["task3", "task2", "task1"] if args.experiment == "all" else [args.experiment]
    print(f"WARNING: running paid Stage 3 experiments {experiments}; max_requests={estimate_payload['max_requests']} "
          f"max_budget_usd={args.max_budget_usd}", file=sys.stderr)
    for name in experiments:
        if tracker.exhausted:
            print(f"BUDGET REACHED: skipping {name}; state={budget_state}", file=sys.stderr)
            break
        metadata, rows = run_experiment(
            spec, name, model_factory=model_factory, model_kind="live", model_name=args.model,
            repeats=args.repeats, task_set_path=args.task_set, budget_tracker=tracker,
        )
        metadata = metadata | {"task_set_sha256": sha,
                               "budget_state_after": json.loads(budget_state.read_text())
                               if budget_state.is_file() else None}
        sub_estimate = estimate_plan(
            spec, experiment=name, repeats=args.repeats,
            input_price=args.input_cost_per_million, output_price=args.output_cost_per_million,
            task_set_path=args.task_set,
        )
        summary = write_stage3_results(args.output_dir / name, metadata, rows, sub_estimate)
        print(json.dumps({
            "experiment": name, "rows": len(rows),
            "budget_state": json.loads(budget_state.read_text()) if budget_state.is_file() else None,
        }, ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
