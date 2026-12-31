#!/usr/bin/env python3
"""Compare old and optimized Factor DSL rolling operators across shapes.

This is a dedicated Task 2 benchmark. It keeps the pre-optimization per-window
pandas reference implementation in this file so before/after numbers can be
measured on the same machine, panel, seed and Python process. It does not
modify production semantics.
"""
from __future__ import annotations

import argparse
import csv
import gc
import json
from pathlib import Path
import statistics
import sys
import time
import tracemalloc

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from alphax.factor_dsl import evaluate_expression  # noqa: E402

BENCHMARK_VERSION = "dsl-rolling-benchmark-v1"
SHAPES = [
    {"id": "small_60x10_w5", "days": 60, "assets": 10, "window": 5},
    {"id": "base_200x30_w20", "days": 200, "assets": 30, "window": 20},
    {"id": "wide_120x100_w20", "days": 120, "assets": 100, "window": 20},
    {"id": "long_1000x10_w20", "days": 1000, "assets": 10, "window": 20},
    {"id": "window_300x20_w120", "days": 300, "assets": 20, "window": 120},
    {"id": "window_400x10_w252", "days": 400, "assets": 10, "window": 252},
]
OPS = ("ts_rank", "ts_slope", "ts_resi", "ts_rsquare")


def _make_panel(days: int, assets: int, seed: int = 31) -> pd.DataFrame:
    dates = pd.bdate_range("2022-01-03", periods=days)
    rng = np.random.default_rng(seed)
    n = days * assets
    # Alternate panel row order (date-major) like real research panels.
    return pd.DataFrame({
        "date": np.repeat(dates, assets),
        "ticker": np.tile([f"S{i:03d}" for i in range(assets)], days),
        "value": rng.normal(size=n),
    })


def _rolling_slope(values: np.ndarray) -> float:
    x = np.arange(len(values), dtype=float)
    centered = x - x.mean()
    denominator = np.dot(centered, centered)
    return float(np.dot(centered, values - values.mean()) / denominator) if denominator else np.nan


def _rolling_rsquare(values: np.ndarray) -> float:
    slope = _rolling_slope(values)
    x = np.arange(len(values), dtype=float)
    intercept = values.mean() - slope * x.mean()
    total = np.sum((values - values.mean()) ** 2)
    return float(1.0 - np.sum((values - (intercept + slope * x)) ** 2) / total) if total else 0.0


def _rolling_residual(values: np.ndarray) -> float:
    slope = _rolling_slope(values)
    x = np.arange(len(values), dtype=float)
    intercept = values.mean() - slope * x.mean()
    return float(values[-1] - (intercept + slope * x[-1]))


def reference_rolling(frame: pd.DataFrame, op: str, window: int) -> pd.Series:
    """Pre-optimization implementation kept as the paired baseline."""
    ordered = pd.DataFrame(
        {"ticker": frame["ticker"], "date": frame["date"], "value": frame["value"]},
        index=frame.index,
    ).sort_values(["ticker", "date"])
    grouped = ordered.groupby("ticker", sort=False)["value"]
    if op == "ts_rank":
        transformed = grouped.transform(
            lambda series: series.rolling(window, min_periods=window).apply(
                lambda values: pd.Series(values).rank(pct=True).iloc[-1], raw=True
            )
        )
    elif op == "ts_slope":
        transformed = grouped.transform(
            lambda series: series.rolling(window, min_periods=window).apply(_rolling_slope, raw=True)
        )
    elif op == "ts_rsquare":
        transformed = grouped.transform(
            lambda series: series.rolling(window, min_periods=window).apply(_rolling_rsquare, raw=True)
        )
    elif op == "ts_resi":
        transformed = grouped.transform(
            lambda series: series.rolling(window, min_periods=window).apply(_rolling_residual, raw=True)
        )
    else:
        raise ValueError(op)
    return pd.Series(transformed.to_numpy(), index=ordered.index).reindex(frame.index)


def optimized_rolling(frame: pd.DataFrame, op: str, window: int) -> pd.Series:
    return evaluate_expression({"op": op, "feature": "value", "window": window}, frame)


def linear_rolling_candidate(frame: pd.DataFrame, op: str, window: int) -> pd.Series:
    """O(n) rolling-sum candidate for slope/resi/rsquare (not production)."""
    ordered = pd.DataFrame(
        {"ticker": frame["ticker"], "date": frame["date"], "value": frame["value"]},
        index=frame.index,
    ).sort_values(["ticker", "date"])
    values = ordered["value"].to_numpy(dtype=float)
    output = np.full(len(values), np.nan, dtype=float)
    tickers = ordered["ticker"].to_numpy()
    changes = np.flatnonzero(tickers[1:] != tickers[:-1]) + 1
    bounds = np.concatenate(([0], changes, [len(tickers)]))
    xbar = (window - 1) / 2.0
    sxx = window * (window * window - 1) / 12.0
    for start, end in zip(bounds[:-1].tolist(), bounds[1:].tolist()):
        group = values[start:end]
        n = len(group)
        if n < window:
            continue
        if np.isinf(group).any():
            raise ValueError("linear candidate does not handle infinities")
        y = np.where(np.isnan(group), 0.0, group)
        positions = np.arange(n, dtype=float)
        nan_prefix = np.concatenate(([0], np.cumsum(np.isnan(group))))
        sum_prefix = np.concatenate(([0.0], np.cumsum(y)))
        weighted_prefix = np.concatenate(([0.0], np.cumsum(positions * y)))
        square_prefix = np.concatenate(([0.0], np.cumsum(y * y)))
        sum_y = sum_prefix[window:] - sum_prefix[:-window]
        sum_iy = weighted_prefix[window:] - weighted_prefix[:-window]
        sum_y2 = square_prefix[window:] - square_prefix[:-window]
        nan_count = nan_prefix[window:] - nan_prefix[:-window]
        starts = np.arange(n - window + 1, dtype=float)
        sum_xy = sum_iy - starts * sum_y
        slope = (sum_xy - xbar * sum_y) / sxx
        if op == "ts_slope":
            result = slope
        elif op == "ts_resi":
            mean = sum_y / window
            result = group[window - 1:] - (mean + slope * xbar)
        elif op == "ts_rsquare":
            mean = sum_y / window
            total = sum_y2 - window * mean * mean
            with np.errstate(invalid="ignore", divide="ignore"):
                result = np.where(total != 0, 1.0 - (total - slope * slope * sxx) / total, 0.0)
        else:
            raise ValueError(op)
        result = np.where(nan_count > 0, np.nan, result)
        output[start + window - 1:end] = result
    return pd.Series(output, index=ordered.index).reindex(frame.index)


def _stats(values):
    numbers = [float(value) for value in values if value is not None and np.isfinite(value)]
    if not numbers:
        return {"n": 0, "mean": None, "median": None, "stdev": None, "min": None, "max": None, "p95": None}
    return {
        "n": len(numbers), "mean": float(np.mean(numbers)), "median": float(np.median(numbers)),
        "stdev": float(statistics.stdev(numbers)) if len(numbers) > 1 else None,
        "min": float(min(numbers)), "max": float(max(numbers)), "p95": float(np.percentile(numbers, 95)),
    }


def _measure(func, frame, op, window, repeats):
    latencies = []
    last = None
    for _ in range(repeats):
        gc.collect()
        started = time.perf_counter()
        last = func(frame, op, window)
        latencies.append((time.perf_counter() - started) * 1000.0)
    gc.collect()
    tracemalloc.start()
    func(frame, op, window)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return latencies, peak / (1024 * 1024), last


def _consistency(actual: pd.Series, expected: pd.Series) -> dict:
    actual_values = actual.to_numpy(dtype=float)
    expected_values = expected.to_numpy(dtype=float)
    nan_equal = bool((np.isnan(actual_values) == np.isnan(expected_values)).all())
    both = ~np.isnan(actual_values) & ~np.isnan(expected_values)
    if both.any():
        difference = np.abs(actual_values[both] - expected_values[both])
        max_abs = float(difference.max())
        denominator = np.maximum(np.abs(expected_values[both]), 1e-300)
        max_rel = float((difference / denominator).max())
    else:
        max_abs = max_rel = 0.0
    equal = bool(np.allclose(actual_values, expected_values, rtol=1e-10, atol=1e-12, equal_nan=True))
    return {"nan_mask_equal": nan_equal, "max_abs_diff": max_abs, "max_rel_diff": max_rel,
            "allclose_1e-10_1e-12": equal}


def run(output_dir: Path, repeats: int = 3, seed: int = 31):
    rows = []
    summary_rows = []
    candidate_rows = []
    for shape in SHAPES:
        frame = _make_panel(shape["days"], shape["assets"], seed)
        rows_n = len(frame)
        for op in OPS:
            reference = reference_rolling(frame, op, shape["window"])
            optimized = optimized_rolling(frame, op, shape["window"])
            consistency = _consistency(optimized, reference)
            ref_lat, ref_peak, _ = _measure(reference_rolling, frame, op, shape["window"], repeats)
            opt_lat, opt_peak, _ = _measure(optimized_rolling, frame, op, shape["window"], repeats)
            for repeat, latency in enumerate(ref_lat):
                rows.append({
                    "benchmark_version": BENCHMARK_VERSION, "shape": shape["id"], "rows": rows_n,
                    "days": shape["days"], "assets": shape["assets"], "window": shape["window"],
                    "op": op, "implementation": "python_window_reference", "repeat": repeat,
                    "latency_ms": latency, "throughput_rows_s": rows_n / (latency / 1000.0),
                    "peak_traced_mb": ref_peak if repeat == 0 else None,
                    "nan_mask_equal": True, "max_abs_diff": 0.0, "allclose": True,
                })
            for repeat, latency in enumerate(opt_lat):
                rows.append({
                    "benchmark_version": BENCHMARK_VERSION, "shape": shape["id"], "rows": rows_n,
                    "days": shape["days"], "assets": shape["assets"], "window": shape["window"],
                    "op": op, "implementation": "optimized_window_vector", "repeat": repeat,
                    "latency_ms": latency, "throughput_rows_s": rows_n / (latency / 1000.0),
                    "peak_traced_mb": opt_peak if repeat == 0 else None,
                    "nan_mask_equal": consistency["nan_mask_equal"],
                    "max_abs_diff": consistency["max_abs_diff"],
                    "max_rel_diff": consistency["max_rel_diff"],
                    "allclose": consistency["allclose_1e-10_1e-12"],
                })
            summary_rows.append({
                "shape": shape["id"], "op": op, "rows": rows_n, "window": shape["window"],
                "reference_ms": _stats(ref_lat), "optimized_ms": _stats(opt_lat),
                "reference_peak_mb": ref_peak, "optimized_peak_mb": opt_peak,
                "speedup_mean": float(np.mean(ref_lat) / np.mean(opt_lat)) if np.mean(opt_lat) else None,
                **consistency,
            })

        # Candidate comparison for regression operators on the base shape.
        if shape["id"] == "base_200x30_w20":
            for op in ("ts_slope", "ts_resi", "ts_rsquare"):
                reference = reference_rolling(frame, op, shape["window"])
                linear = linear_rolling_candidate(frame, op, shape["window"])
                consistency = _consistency(linear, reference)
                linear_lat, linear_peak, _ = _measure(linear_rolling_candidate, frame, op, shape["window"], repeats)
                offset_frame = frame.assign(value=1e12 + frame["value"] * 1e-3)
                offset_reference = reference_rolling(offset_frame, op, shape["window"])
                offset_linear = linear_rolling_candidate(offset_frame, op, shape["window"])
                offset_consistency = _consistency(offset_linear, offset_reference)
                candidate_rows.append({
                    "shape": shape["id"], "op": op, "window": shape["window"],
                    "linear_ms": _stats(linear_lat), "linear_peak_mb": linear_peak,
                    "normal_consistency": consistency, "offset_1e12_consistency": offset_consistency,
                    "offset_max_abs_diff": offset_consistency["max_abs_diff"],
                })
                for repeat, latency in enumerate(linear_lat):
                    rows.append({
                        "benchmark_version": BENCHMARK_VERSION, "shape": shape["id"], "rows": rows_n,
                        "days": shape["days"], "assets": shape["assets"], "window": shape["window"],
                        "op": op, "implementation": "rolling_stats_linear_candidate", "repeat": repeat,
                        "latency_ms": latency, "throughput_rows_s": rows_n / (latency / 1000.0),
                        "peak_traced_mb": linear_peak if repeat == 0 else None,
                        "nan_mask_equal": consistency["nan_mask_equal"],
                        "max_abs_diff": consistency["max_abs_diff"],
                        "max_rel_diff": consistency["max_rel_diff"],
                        "allclose": consistency["allclose_1e-10_1e-12"],
                    })

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / "raw.jsonl").open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    columns = sorted({key for row in rows for key in row})
    with (output_dir / "raw.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    summary = {
        "benchmark_version": BENCHMARK_VERSION,
        "seed": seed, "repeats": repeats,
        "shapes": SHAPES, "ops": list(OPS),
        "semantics": {
            "all_shapes_allclose": all(item["allclose_1e-10_1e-12"] for item in summary_rows),
            "all_nan_masks_equal": all(item["nan_mask_equal"] for item in summary_rows),
            "max_abs_diff": max(item["max_abs_diff"] for item in summary_rows),
        },
        "results": summary_rows,
        "candidates": candidate_rows,
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    lines = [
        "# DSL Rolling Operator Benchmark",
        "",
        f"- Version: `{BENCHMARK_VERSION}`, seed={seed}, repeats={repeats}",
        f"- Semantic parity (rtol=1e-10, atol=1e-12): **{summary['semantics']['all_shapes_allclose']}**; "
        f"all NaN masks equal: **{summary['semantics']['all_nan_masks_equal']}**; max abs diff: {summary['semantics']['max_abs_diff']:.3e}",
        "",
        "| Shape | Op | Rows | Window | Old median ms | New median ms | Speedup | Old peak MB | New peak MB | max abs diff |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in summary_rows:
        old_median = item["reference_ms"]["median"]
        new_median = item["optimized_ms"]["median"]
        speedup = old_median / new_median if old_median and new_median else None
        lines.append(
            f"| {item['shape']} | {item['op']} | {item['rows']} | {item['window']} | "
            f"{old_median:.2f} | {new_median:.2f} | {speedup:.1f}× | "
            f"{item['reference_peak_mb']:.3f} | {item['optimized_peak_mb']:.3f} | {item['max_abs_diff']:.3e} |"
        )
    lines += ["", "## Rolling-statistics linear candidate (O(n) cumulative sums)", "",
              "| Shape | Op | Linear median ms | Linear peak MB | Normal allclose | Offset 1e12 max abs diff |",
              "| --- | --- | ---: | ---: | ---: | ---: |"]
    for item in summary["candidates"]:
        lines.append(
            f"| {item['shape']} | {item['op']} | {item['linear_ms']['median']:.2f} | "
            f"{item['linear_peak_mb']:.3f} | {item['normal_consistency']['allclose_1e-10_1e-12']} | "
            f"{item['offset_max_abs_diff']:.3e} |"
        )
    lines += ["", "Peak memory is `tracemalloc` peak traced allocation for one call after warm-up; "
              "timing excludes GC and memory tracing and reports repeated samples in `summary.json`."]
    (output_dir / "summary.md").write_text("\n".join(lines) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--seed", type=int, default=31)
    args = parser.parse_args()
    summary = run(args.output_dir, repeats=args.repeats, seed=args.seed)
    print(json.dumps({"output_dir": str(args.output_dir), "semantics": summary["semantics"]}, indent=2))


if __name__ == "__main__":
    main()
