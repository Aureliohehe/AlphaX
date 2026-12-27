#!/usr/bin/env python3
"""Seed a synthetic research session through the real AlphaX backend.

Used only by terminal-interaction tests and design screenshots. It exercises
ResearchSessions (SQLite turns/events/evaluations + result.json artifact) with
a deterministic fake model and the real evaluate_pair implementation.

With ``--phase1`` it also seeds one approved duplicate experiment and a second
session whose latest experiment is awaiting plan confirmation, covering the
Phase 1 registry states (completed evidence, duplicate, awaiting plan) for
screenshots and acceptance verification. Default output/semantics are unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[4]
AC = ROOT / "quant-method" / "alphacrafter"
sys.path.insert(0, str(AC))

import numpy as np
import pandas as pd

from alphax.research_agent import Message, ModelReply, TextDelta, ToolCall
from alphax.research_session import ResearchSessions
from research_pair import evaluate_pair, prepare_scope


def low_vol(window: int) -> dict:
    return {"op": "negate", "input": {"op": "ts_std", "feature": "return_5d", "window": window}}


class SeedModel:
    def __init__(self):
        self.experiments = {}

    def __call__(self, messages, tools, control):
        last = messages[-1]
        if last.role == "user":
            if "比较" in last.content or "配对" in last.content:
                window = 9 if "window 9" in last.content else 5
                yield ModelReply(
                    Message(
                        "assistant",
                        "",
                        (ToolCall("call-pair", "submit_planned_pair_evaluation", json.dumps({
                            "experiment": self.experiments[window],
                            "control": low_vol(2), "variant": low_vol(window),
                        })),),
                    ),
                    "tool_calls",
                    {"prompt_tokens": 420, "completion_tokens": 38, "total_tokens": 458},
                )
            else:
                yield TextDelta("先检查可用字段，再验证低波动表达式。")
                yield ModelReply(
                    Message(
                        "assistant",
                        "",
                        (ToolCall("call-validate", "validate_expression", json.dumps({
                            "expression": low_vol(2),
                        })),),
                    ),
                    "tool_calls",
                    {"prompt_tokens": 310, "completion_tokens": 44, "total_tokens": 354},
                )
            return
        payload = json.loads(last.content)
        if payload.get("ok") and "evaluation_id" in (payload.get("result") or {}):
            yield ModelReply(
                Message("assistant", "已提交训练期配对诊断，等待执行评估。"),
                "stop",
                {"prompt_tokens": 200, "completion_tokens": 24, "total_tokens": 224},
            )
        else:
            yield ModelReply(
                Message("assistant", "表达式验证通过。训练期配对诊断已提交，样本外回测需另行运行。"),
                "stop",
                {"prompt_tokens": 250, "completion_tokens": 32, "total_tokens": 282},
            )


def main() -> int:
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--phase1"):
        print("usage: seed_session.py <root> [--phase1]", file=sys.stderr)
        return 2
    phase1 = len(sys.argv) == 3
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    dates = pd.bdate_range("2022-01-03", periods=48)
    rng = np.random.default_rng(98)
    rows = []
    for index, day in enumerate(dates):
        for asset in range(6):
            row = {
                "date": day,
                "ticker": f"{asset:03d}",
                "return_5d": float(rng.normal(0, (asset + 1) / 100)),
            }
            for horizon, name in ((1, "target_open_close"), (5, "target_open_close_5d")):
                row[f"label_end_{horizon}d"] = dates[index + horizon] if index + horizon < len(dates) else pd.NaT
                row[name] = asset * 0.001 + float(rng.normal(0, 0.002)) if index + horizon < len(dates) else np.nan
            rows.append(row)
    pd.DataFrame(rows).to_csv(root / "panel.csv", index=False)
    pd.DataFrame({"date": dates}).to_csv(root / "calendar.csv", index=False)
    config = {
        "market": "us",
        "universe": "synthetic-real",
        "panel": "panel.csv",
        "calendar": "calendar.csv",
        "as_of": dates[42].date().isoformat(),
        "train_start": dates[0].date().isoformat(),
        "train_end": dates[34].date().isoformat(),
    }
    store = root / "store"
    sessions = ResearchSessions(store)
    scope = prepare_scope(config, root)
    session_id = sessions.create(scope, {"name": "fake-model", "base_url": ""})
    model = SeedModel()
    plans = {}
    for window in (5, 9):
        plan = {
            "title": f"低波动窗口 {window} 诊断",
            "hypothesis": f"低波动窗口 {window} 相对窗口 2 改善训练期配对诊断。",
            "market": scope["market"],
            "universe": scope["universe"],
            "as_of": scope["as_of"],
            "train_start": scope["windows"]["train"][0],
            "train_end": scope["windows"]["train"][1],
            "prediction_horizons": ["1d", "5d"],
            "metrics": ["rank_ic", "rank_icir", "coverage", "turnover"],
            "primary_metric": {"horizon": "5d", "metric": "rank_ic", "role": "delta"},
            "control": low_vol(2),
            "variant": low_vol(window),
            "falsification_criteria": "5d delta rank IC <= 0.",
            "notes": "Training-only diagnostic.",
        }
        plans[window] = plan
        created = sessions.create_research_plan(session_id, plan)
        approved = sessions.approve_plan(created["id"], created["active_revision"])
        model.experiments[window] = {
            "id": approved["id"],
            "revision": approved["active_revision"],
        }
    sessions.send(session_id, "seed-turn-validate", "检查可用字段并验证低波动表达式", model=model)
    sessions.send(session_id, "seed-turn-pair", "比较 window 2 和 window 5 的配对", model=model)
    sessions.send(session_id, "seed-turn-pair-9", "比较 window 2 和 window 9 的配对", model=model)
    show = sessions.show(session_id)
    for evaluation in show["evaluations"]:
        if evaluation["status"] == "queued":
            sessions.evaluate(session_id, evaluation["evaluation_id"], evaluate_pair)
    result = {"session_id": session_id, "store": str(store)}
    if phase1:
        duplicate_plan = {
            **plans[5],
            "hypothesis": plans[5]["hypothesis"],
        }
        duplicate = sessions.create_research_plan(session_id, duplicate_plan)
        duplicate = sessions.approve_plan(duplicate["id"], duplicate["active_revision"])
        awaiting_session_id = sessions.create(scope, {"name": "fake-model", "base_url": ""})
        awaiting_plan = {
            **plans[5],
            "title": "低波动窗口 13 诊断",
            "hypothesis": "低波动窗口 13 相对窗口 2 改善训练期配对诊断。",
            "variant": low_vol(13),
        }
        awaiting = sessions.create_research_plan(awaiting_session_id, awaiting_plan)
        result.update({
            "awaiting_session_id": awaiting_session_id,
            "awaiting_experiment_id": awaiting["id"],
            "duplicate_experiment_id": duplicate["id"],
            "duplicate_of": duplicate["duplicate_of"],
        })
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
