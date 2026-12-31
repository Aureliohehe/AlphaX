#!/usr/bin/env python3
"""Estimate or run the small real-model research task set.

Default invocation is a dry-run that prints/writes the request and token
estimate and makes NO provider calls. Executing live tasks requires both
--live-llm and --confirm-paid after reviewing the estimate.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from alphax.agent_model import ChatCompletionsModel  # noqa: E402
from alphax.real_agent import (  # noqa: E402
    estimate, load_real_tasks, run_real_tasks, write_real_results,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--base-url", default="",
                        help="Optional OpenAI-compatible base URL; requires ALPHAX_LLM_API_KEY.")
    parser.add_argument("--repeats", type=int, default=None)
    parser.add_argument("--input-cost-per-million", type=float, default=None)
    parser.add_argument("--output-cost-per-million", type=float, default=None)
    parser.add_argument("--live-llm", action="store_true",
                        help="Opt in to real provider requests. Without --confirm-paid only prints the estimate.")
    parser.add_argument("--confirm-paid", action="store_true",
                        help="Explicit confirmation to spend provider quota; must accompany --live-llm.")
    parser.add_argument("--task-set", type=Path, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args()

    spec, _ = load_real_tasks(args.task_set)
    estimate_payload = estimate(
        spec, repeats=args.repeats, input_price=args.input_cost_per_million,
        output_price=args.output_cost_per_million, task_set_path=args.task_set,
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
            print("CONFIRMATION REQUIRED: --live-llm alone makes no provider request. "
                  "Review estimate.json, then re-run with --confirm-paid.", file=sys.stderr)
        print(json.dumps({
            "mode": "estimate_only_no_provider_calls",
            "output_dir": str(args.output_dir),
            "estimate": estimate_payload,
        }, indent=2, ensure_ascii=False))
        return 0

    if args.base_url:
        api_key = os.environ.get("ALPHAX_LLM_API_KEY", "")
        if not api_key:
            print("ERROR: --base-url live run requires ALPHAX_LLM_API_KEY.", file=sys.stderr)
            return 2
        model_factory = lambda: ChatCompletionsModel(args.model, args.base_url, api_key)
    else:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not api_key:
            print("ERROR: live run requires DEEPSEEK_API_KEY (or --base-url + ALPHAX_LLM_API_KEY).", file=sys.stderr)
            return 2
        model_factory = lambda: ChatCompletionsModel.deepseek(args.model, api_key)

    print("WARNING: running paid live evaluation; estimate.json records the request/token bound before execution.",
          file=sys.stderr)
    meta, rows = run_real_tasks(
        spec, task_set_path=args.task_set, model_factory=model_factory,
        model_kind="live", model_name=args.model, repeats=args.repeats,
    )
    summary = write_real_results(args.output_dir, meta, rows, estimate_payload)
    print(json.dumps({
        "output_dir": str(args.output_dir), "row_count": summary["row_count"],
        "arms": summary["arms"],
    }, indent=2, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
