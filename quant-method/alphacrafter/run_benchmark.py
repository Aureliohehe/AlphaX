#!/usr/bin/env python3
"""Run the versioned AlphaX local system benchmark.

Examples:
  python quant-method/alphacrafter/run_benchmark.py --mode fast --output-dir /tmp/alphax-bench-fast
  python quant-method/alphacrafter/run_benchmark.py --mode full --output-dir /tmp/alphax-bench-full

Mock-model suites run by default. Live-model tasks require an explicit
--live-llm flag and provider credentials; no live request is made otherwise.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from alphax.benchmark import (  # noqa: E402
    ALL_MOCK_SUITES, ALL_SUITES, DEFAULT_MODEL_NAME, load_task_set, run_benchmark,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("fast", "full"), default="fast")
    parser.add_argument("--suite", action="append", choices=ALL_SUITES,
                        help="Run only the selected suite(s); repeatable. Defaults to all mock suites.")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repeats", type=int, default=None,
                        help="Override repeats for agent/session/domain suites (fast=1, full=3).")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--live-llm", action="store_true",
                        help="Opt in to real model calls for agent_live tasks (paid API usage possible).")
    parser.add_argument("--model", default=DEFAULT_MODEL_NAME,
                        help="Configured model name for --live-llm (default: deepseek-chat).")
    parser.add_argument("--base-url", default="",
                        help="Optional OpenAI-compatible base URL for --live-llm; requires ALPHAX_LLM_API_KEY.")
    parser.add_argument("--input-cost-per-million", type=float, default=None,
                        help="Optional live-model input price in USD per million tokens for cost reporting.")
    parser.add_argument("--output-cost-per-million", type=float, default=None,
                        help="Optional live-model output price in USD per million tokens for cost reporting.")
    parser.add_argument("--task-set", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.live_llm:
        tasks_set, _ = load_task_set(args.task_set)
        max_calls = sum(
            task.get("limits", tasks_set["agent"]["default_limits"])["model_calls"]
            for task in tasks_set["agent"].get("live_tasks", [])
        )
        repeats = args.repeats if args.repeats is not None else (1 if args.mode == "fast" else 3)
        print(
            f"WARNING: --live-llm will make real provider requests; upper bound before retries: "
            f"{max_calls * max(1, repeats)} model calls. Pricing/cost is only reported if prices are supplied.",
            file=sys.stderr,
        )
        if args.suite and "agent_live" not in args.suite:
            print("WARNING: --live-llm was set but agent_live is not in --suite; no live suite will run.",
                  file=sys.stderr)

    result = run_benchmark(
        output_dir=args.output_dir,
        mode=args.mode,
        suites=args.suite,
        seed=args.seed,
        live=args.live_llm,
        model_name=args.model,
        base_url=args.base_url,
        input_cost_per_million=args.input_cost_per_million,
        output_cost_per_million=args.output_cost_per_million,
        repeat_override=args.repeats,
        overwrite=args.overwrite,
        task_set_path=args.task_set,
    )
    summary = result["summary"]
    print(json.dumps({
        "output_dir": result["output_dir"],
        "mode": summary["mode"],
        "rows": summary["row_count"],
        "failures": summary["failure_count"],
        "duration_s": summary["duration_s"],
        "highlights": summary["highlights"],
    }, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
