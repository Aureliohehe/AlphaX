"""Stress the archived CSI 300 portfolio with a lagged turnover proxy."""
import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path

import numpy as np
import pandas as pd

from alphax.checkpoint import publish_json
from cn_portfolio import CNConfig, simulate_cn
from run_cn_portfolio_research import load_quotes
from run_frozen_positive_holdout import audit_ledger
from run_medium_attribution import trial_metrics
from trader_lite import file_fingerprint


HERE = Path(__file__).resolve().parent
RAW = HERE.parent / "machine-learn/data/raw/qlib_csi300_quantaalpha"


def audit_participation(trades, quotes, config):
    """Rebuild each security's daily cap from the ledger's verified signal date."""
    fills = trades.groupby(["date", "signal_date", "ticker"], as_index=False).notional_nav_units.sum()
    observed = quotes.rename(columns={"date": "signal_date"})
    checked = fills.merge(observed[["signal_date", "ticker", "close", "volume"]],
                          on=["signal_date", "ticker"], how="left", validate="many_to_one")
    cap = (checked["close"].astype(float) * checked["volume"].astype(float)
           * config.max_prior_turnover_fraction / config.initial_capital_cny)
    if ((~np.isfinite(cap)) | (cap <= 0) | (checked.notional_nav_units > cap + 1e-12)).any():
        raise ValueError("Lagged turnover cap violated in trade ledger")
    return len(checked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True, help="Verified frozen four-factor experiment")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--initial-capital-cny", type=float, required=True)
    parser.add_argument("--max-prior-turnover-fraction", type=float, required=True)
    args = parser.parse_args()
    src, out = args.source_dir.resolve(), args.output_dir.resolve()
    if out.exists():
        parser.error("Use a new output directory")

    originals = [src / name for name in ("status.json", "selection_frozen.json", "signals.csv.gz",
                                         "cost1_returns.csv", "cost2_returns.csv")]
    raw = [RAW / "daily_pv.h5", RAW / "qlib_day.txt"]
    code = [HERE / name for name in ("run_cn_liquidity_stress.py", "cn_portfolio.py", "run_cn_portfolio_research.py",
                                    "run_frozen_positive_holdout.py", "run_medium_attribution.py", "trader_lite.py")]
    verification_path = src / "verification.json"
    hashes = {path: file_fingerprint(path) for path in [*originals, *raw, *code, verification_path]}
    verification = json.loads(verification_path.read_text())
    if (verification["status"] != "passed"
            or json.loads(originals[0].read_text())["status"] != "completed_research_holdout"):
        raise ValueError("Require a verified completed research holdout")
    frozen = json.loads(originals[1].read_text())
    frozen_hashes = {Path(name).name: value for name, value in frozen["inputs"].items()}
    for path in [*originals, *raw]:
        expected = (verification["artifacts"] if path in originals else frozen_hashes)[path.name]
        if any(hashes[path][key] != expected[key] for key in ("sha256", "bytes")):
            raise ValueError(f"Archived input changed: {path}")
    start, end = frozen["holdout"]
    configs = {}
    for cost in (1, 2):
        baseline = CNConfig(**frozen["cost_scenarios"][str(cost)])
        configs[cost, "baseline"] = baseline
        configs[cost, "liquidity_stress"] = replace(baseline, initial_capital_cny=args.initial_capital_cny,
                                                     max_prior_turnover_fraction=args.max_prior_turnover_fraction)

    out.mkdir(parents=True)
    publish_json(out / "frozen.json", {
        "scope": "retrospective_liquidity_sensitivity_on_previously_observed_holdout",
        "window": [start, end], "inputs": {str(path): value for path, value in hashes.items()},
        "scenarios": {f"cost{cost}_{mode}": asdict(config) for (cost, mode), config in configs.items()},
        "liquidity_proxy": "prior session adjusted close times reported volume; missing or nonpositive inputs allow no fill",
    })
    try:
        signals = pd.read_csv(originals[2], parse_dates=["date"])
        calendar = pd.DatetimeIndex(pd.to_datetime(raw[1].read_text().splitlines()))
        quotes = load_quotes(raw[0], set(signals.ticker), calendar, start, end, include_volume=True)
        results = []
        artifacts = {}
        for (cost, mode), config in configs.items():
            name = f"cost{cost}_{mode}"
            report, trades, positions, execution = simulate_cn(signals, quotes, calendar, config, start, end)
            ledger = audit_ledger(report, trades, positions, calendar, config, require_liquidation=mode == "baseline")
            if mode == "baseline":
                original = pd.read_csv(originals[2 + cost], parse_dates=["date"]).set_index("date")
                pd.testing.assert_frame_equal(report, original, check_dtype=False, rtol=1e-11, atol=1e-12)
            else:
                ledger["security_days_verified"] = audit_participation(trades, quotes, config)
                execution["liquidity_limited_buys"] = int(report.liquidity_limited_buys.sum())
                execution["liquidity_limited_sells"] = int(report.liquidity_limited_sells.sum())
            results.append({"cost_multiplier": cost, "scenario": mode, "ledger_audit": ledger,
                            **trial_metrics(report, trades, execution)})
            report.to_csv(out / f"{name}_returns.csv")
            trades.to_csv(out / f"{name}_trades.csv", index=False)
            positions.to_csv(out / f"{name}_positions.csv.gz", index=False)
            for suffix in ("returns.csv", "trades.csv", "positions.csv.gz"):
                path = out / f"{name}_{suffix}"
                artifacts[path.name] = file_fingerprint(path)
        for path, expected in hashes.items():
            if file_fingerprint(path) != expected:
                raise ValueError(f"Input changed during replay: {path}")
        publish_json(out / "summary.json", {"strategy_admitted": False, "trials": results, "artifacts": artifacts})
        publish_json(out / "status.json", {"status": "completed_diagnostic"})
        print(json.dumps({"output": str(out), "trials": len(results)}))
    except BaseException as exc:
        publish_json(out / "status.json", {"status": "failed", "error": str(exc)})
        raise


if __name__ == "__main__":
    main()
