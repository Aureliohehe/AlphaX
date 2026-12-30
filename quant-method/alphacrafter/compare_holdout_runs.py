#!/usr/bin/env python3
"""Compare two completed formal AlphaX runs under a preregistered protocol."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from alphax.experiment import RECORD_TYPE, SCHEMA_VERSION
from comparison_protocol import ARMS, read_json_file, validate_generation, validate_protocol, validate_window
from run_pipeline import CHECKPOINT_VERSION, HOLDOUT_EVALUATION, TRADER_HOLDOUT
from trader_lite import TraderConfig, file_fingerprint, intraday_policy, summarize
from execution_models import compare_execution


def read_object(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return payload


def checked_file(path: Path, expected: dict) -> Path:
    actual = file_fingerprint(path)
    if any(actual[key] != expected[key] for key in ("bytes", "sha256")):
        raise ValueError(f"File has changed since checkpoint: {path}")
    return path


def load_run(root: Path) -> tuple[dict, dict, pd.DataFrame, dict]:
    if read_object(root / "status.json").get("status") != "completed":
        raise ValueError(f"Run must be completed: {root}")
    initial = read_object(root / "checkpoints/run.json")
    if initial["version"] != CHECKPOINT_VERSION:
        raise ValueError(f"Unsupported run checkpoint at {root}")
    manifest, plan = (read_object(checked_file(root / name, initial["files"][name]))
                      for name in ("manifest.json", "plan.json"))
    if (manifest["record_type"] != RECORD_TYPE or manifest["schema_version"] != SCHEMA_VERSION
            or manifest["run_id"] != initial["run_id"]):
        raise ValueError(f"Unsupported pipeline run at {root}")
    audit = plan["research_data_audit"]
    if (manifest["config"].get("formal_research") is not True
            or (audit["mode"], audit["status"]) != ("formal_research", "passed")):
        raise ValueError(f"Run must pass the formal data gate: {root}")
    evaluation = read_object(root / HOLDOUT_EVALUATION / "checkpoint.json")
    if (evaluation["version"], evaluation["stage"]) != (CHECKPOINT_VERSION, TRADER_HOLDOUT):
        raise ValueError(f"Unsupported holdout checkpoint at {root}")
    frozen = root / "trader/selection.json"
    ledger = checked_file(root / "trader/holdout_returns.csv", evaluation["files"]["holdout_returns.csv"])
    if file_fingerprint(frozen)["sha256"] != evaluation["inputs"]["selection_sha256"]:
        raise ValueError(f"Frozen decision has changed since holdout: {root}")
    returns = pd.read_csv(ledger, parse_dates=["date", "execution_date"], index_col="date")
    days = returns["execution_date"]
    if (returns.empty or not pd.api.types.is_datetime64_dtype(days) or days.isna().any()
            or not days.is_monotonic_increasing or days.duplicated().any()
            or not days.between(plan["holdout"]["start"], plan["holdout"]["end"]).all()):
        raise ValueError(f"Invalid execution sessions in {ledger}")
    for column in ("net_return", "gross_return", "benchmark_return", "turnover", "selected_assets"):
        if not np.isfinite(returns[column].to_numpy(dtype=float)).all():
            raise ValueError(f"Non-finite {column} in {ledger}")
    selection = read_object(frozen)
    if "execution_policy.json" in evaluation["files"]:
        for name in ("execution_daily.csv", "execution_orders.csv", "execution_policy.json"):
            checked_file(root / HOLDOUT_EVALUATION / name, evaluation["files"][name])
        selected = selection["selected_config"]
        expected = intraday_policy(TraderConfig(**selected) if selected else None, selection["cost_rate"])
        if read_object(root / HOLDOUT_EVALUATION / "execution_policy.json") != expected:
            raise ValueError("Execution policy disagrees with frozen selection")
    return manifest, plan, returns, selection


def paired_interval(control: np.ndarray, agent: np.ndarray, block: int) -> list[float]:
    """Circular block bootstrap of the difference in compounded net returns."""
    n = len(control)
    if type(block) is not int or not 1 <= block <= n // 2:
        raise ValueError("block_sessions must be positive with at least two blocks in the holdout")
    rng = np.random.default_rng(0)
    differences = np.empty(2000)
    for i in range(len(differences)):
        starts = rng.integers(n, size=(n + block - 1) // block)
        indices = ((starts[:, None] + np.arange(block)) % n).ravel()[:n]
        differences[i] = np.prod(1 + agent[indices]) - np.prod(1 + control[indices])
    return np.quantile(differences, [0.025, 0.975]).tolist()


def compare(control: Path, agent: Path, protocol: dict, protocol_path: Path | None = None) -> dict:
    version = validate_protocol(protocol)
    candidate_hashes = protocol["candidate_sha256"]
    budget = protocol["candidate_budget_per_arm"]
    generation = None
    digest = None
    if version == 2:
        if protocol_path is None:
            raise ValueError("Protocol schema_version 2 requires an archived protocol file")
        saved, digest = read_json_file(protocol_path)
        if saved != protocol:
            raise ValueError("Comparison protocol changed before validation")
        generation = validate_generation(protocol_path, protocol)
    else:
        records = protocol.get("generation_records")
        if not isinstance(records, dict) or any(
                not isinstance(records.get(arm), str) or not records[arm].strip() for arm in ARMS):
            raise ValueError("Protocol must reference each arm's generation record")

    runs = {arm: load_run(root) for arm, root in (("control", control), ("agent", agent))}
    shared = {}
    rows = {}
    computed = {}
    policies = {}
    for arm, (manifest, plan, returns, frozen) in runs.items():
        inputs = {name: record["sha256"] for name, record in manifest["inputs"].items()}
        if inputs.pop("candidate_file", None) != candidate_hashes[arm]:
            raise ValueError(f"{arm} candidate hash does not match the protocol")
        validate_window(protocol, plan)
        if inputs.get("comparison_protocol") != digest:
            raise ValueError(f"{arm} run must pin this comparison protocol before execution")
        if generation is not None and plan.get("comparison_protocol") != {"sha256": digest, "generation": generation}:
            raise ValueError(f"{arm} run plan does not match the validated generation records")
        shared[arm] = {
            "inputs": inputs, "config": manifest["config"], "plan": plan,
            "runtime": manifest["runtime"],
            "code": {name: record["sha256"] for name, record in manifest["code"]["files"].items()},
        }
        selected = frozen["selected_config"]
        policies[arm] = intraday_policy(TraderConfig(**selected) if selected else None, frozen["cost_rate"])
        rows[arm] = returns
        computed[arm] = {
            **summarize(returns.set_index("execution_date"), frozen["initial_cash"], frozen["annual_risk_free_rate"]),
            "run_id": manifest["run_id"], "strategy_status": frozen["status"],
            "candidate_sha256": candidate_hashes[arm],
            "selected_config": frozen["selected_config"], "cash_days": int(returns["selected_assets"].eq(0).sum()),
        }
    for key, value in shared["control"].items():
        if value != shared["agent"][key]:
            raise ValueError(f"Runs use different {key}")
    for column in ("execution_date", "benchmark_return"):
        if not rows["control"][column].equals(rows["agent"][column]):
            raise ValueError(f"Runs do not share the same {column} rows")

    control_net, agent_net = (rows[arm]["net_return"].to_numpy() for arm in ("control", "agent"))
    delta = {metric: computed["agent"][metric] - computed["control"][metric]
             for metric in ("cumulative_return", "max_drawdown", "mean_daily_turnover", "cash_days")}
    delta["mean_daily_net_return"] = float((agent_net - control_net).mean())
    gross_delta = rows["agent"].gross_return - rows["control"].gross_return
    cost_delta = rows["agent"].transaction_cost - rows["control"].transaction_cost
    delta.update(mean_daily_gross_return=float(gross_delta.mean()), mean_daily_cost=float(cost_delta.mean()))
    result = {"execution_comparison": compare_execution(policies["control"], policies["agent"]),
              "holdout": protocol["holdout"], "paired_sessions": len(control_net), "candidate_budget_per_arm": budget,
              "arms": computed, "agent_minus_control": delta,
              "generation_audit": {"status": "verified_against_archive", "arms": generation}
              if generation is not None else {"status": "legacy_unverified"}}
    if "block_sessions" in protocol:
        result["cumulative_return_difference_95pct_block_interval"] = paired_interval(
            control_net, agent_net, protocol["block_sessions"])
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--agent", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    args = parser.parse_args()
    try:
        fingerprint = file_fingerprint(args.protocol)
        report = compare(args.control, args.agent, read_object(args.protocol), args.protocol.resolve())
        checked_file(args.protocol, fingerprint)
        report["protocol_sha256"] = fingerprint["sha256"]
        print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Cannot compare holdout runs: {exc}\n")


if __name__ == "__main__":
    main()
