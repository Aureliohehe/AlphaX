#!/usr/bin/env python3
"""Train the technical-feature XGBoost baseline through Qlib.

The input is the panel produced by ``build_features.py``.  Qlib's model and
DatasetH interfaces are used, while the small in-memory handler keeps the
experiment independent of Qlib's binary provider format.  The label defaults
to the next-trading-day adjusted-close return (``target_1d``), and can be set
to ``target_open_close`` for next-open execution.
"""

from __future__ import annotations

import argparse
import sys
import json
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import numpy as np
import pandas as pd

from data_contract import is_feature_column

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "alphacrafter"))


# Qlib's XGBModel expects the second segment to be named ``valid``.
SPLITS = {
    "train": ("2016-01-04", "2022-12-30"),
    "valid": ("2023-01-03", "2023-12-29"),
    "backtest": ("2024-01-02", "2026-02-27"),
}


class FeatureFrameHandler:
    """Minimal Qlib handler for a prepared, leakage-safe feature panel.

    DatasetH only requires a handler exposing ``fetch``.  Keeping the source
    frame in memory is sufficient here and avoids converting the already
    prepared panel into Qlib's binary data format before every experiment.
    """

    def __init__(self, frame: pd.DataFrame):
        self.frame = frame

    def fetch(
        self,
        selector: Any = None,
        level: Optional[int] = None,
        col_set: Any = "all",
        data_key: Any = None,
        **_: Any,
    ) -> pd.DataFrame:
        frame = self.frame
        if isinstance(selector, tuple):
            selector = {"start_time": selector[0], "end_time": selector[1]}
        if isinstance(selector, dict):
            start = selector.get("start_time")
            end = selector.get("end_time")
            dates = frame.index.get_level_values("datetime")
            if start is not None:
                frame = frame[dates >= pd.Timestamp(start)]
                dates = frame.index.get_level_values("datetime")
            if end is not None:
                frame = frame[dates <= pd.Timestamp(end)]

        if col_set != "all":
            wanted = {col_set} if isinstance(col_set, str) else set(col_set)
            columns = frame.columns.get_level_values(0).isin(wanted)
            frame = frame.loc[:, columns]
        return frame.copy()


def load_frame(path: Path, label_column: str = "target_1d") -> tuple[pd.DataFrame, list[str]]:
    frame = pd.read_csv(path, compression="infer", parse_dates=["date"])
    required = {"date", "ticker", label_column, "split"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Missing required columns: {sorted(missing)}")

    # Make simple, information-available reversal signals explicit in the
    # feature pool.  The open-to-close version matches next-open execution.
    frame["one_day_reversal"] = -frame["return_1d"]
    frame["open_to_close_reversal"] = -frame["open_close_return"]
    feature_columns = [
        column
        for column in frame.columns
        if (
            is_feature_column(column)
            and (column != "open_to_close_reversal" or label_column == "target_open_close")
        )
    ]
    counts = frame.groupby("date")[label_column].agg(["size", "count"])
    frame = frame.dropna(subset=feature_columns + [label_column]).copy()
    frame["datetime"] = frame["date"]
    frame["instrument"] = frame["ticker"]
    frame = frame.set_index(["datetime", "instrument"]).sort_index()

    # Qlib DatasetH expects column groups named feature and label.
    grouped = pd.concat(
        [
            frame[feature_columns].rename(columns={c: ("feature", c) for c in feature_columns}),
            frame[[label_column]].rename(columns={label_column: ("label", label_column)}),
        ],
        axis=1,
    )
    grouped.columns = pd.MultiIndex.from_tuples(grouped.columns)
    grouped.attrs["source_counts"] = {
        str(day.date()): (int(row["size"]), int(row["count"])) for day, row in counts.iterrows()}
    return grouped, feature_columns


def as_series(value: Any, name: str) -> pd.Series:
    if isinstance(value, pd.DataFrame):
        value = value.iloc[:, 0]
    if not isinstance(value, pd.Series):
        value = pd.Series(np.asarray(value).reshape(-1))
    result = value.astype(float).rename(name)
    return result


def evaluate(
    label: pd.Series, prediction: pd.Series, include_regression_metrics: bool = False
) -> Dict[str, float]:
    values = pd.concat([label.rename("label"), prediction.rename("prediction")], axis=1).dropna()
    if values.empty:
        raise ValueError("No overlapping labels and predictions to evaluate")

    def correlation(group: pd.DataFrame, method: str) -> float:
        return group["label"].corr(group["prediction"], method=method) if len(group) > 1 else np.nan

    daily_ic = values.groupby(level="datetime", sort=False).apply(
        lambda group: correlation(group, "pearson"), include_groups=False
    ).dropna()
    daily_rank_ic = values.groupby(level="datetime", sort=False).apply(
        lambda group: correlation(group, "spearman"), include_groups=False
    ).dropna()

    def top_bottom_spread(group: pd.DataFrame) -> float:
        count = max(1, len(group) // 10)
        ordered = group.sort_values("prediction")
        return float(ordered["label"].iloc[-count:].mean() - ordered["label"].iloc[:count].mean())

    spreads = values.groupby(level="datetime", sort=False).apply(
        top_bottom_spread, include_groups=False
    )
    result = {
        "rows": int(len(values)),
        "ic_days": int(len(daily_ic)), "rank_ic_days": int(len(daily_rank_ic)),
        "mean_daily_ic": float(daily_ic.mean()),
        "daily_ic_std": float(daily_ic.std()),
        "mean_daily_rank_ic": float(daily_rank_ic.mean()),
        "daily_rank_ic_std": float(daily_rank_ic.std()),
        "rank_icir": float(daily_rank_ic.mean() / daily_rank_ic.std()),
        "rank_ic_hit_ratio": float((daily_rank_ic > 0).mean()),
        "mean_top_bottom_decile_spread": float(spreads.mean()),
    }
    # Raw RMSE/MAE are valid for the raw-return factor baseline, but not for a
    # model whose output is a CSRankNorm score.
    if include_regression_metrics:
        error = values["prediction"] - values["label"]
        result.update(
            {
                "rmse": float(np.sqrt(np.mean(error**2))),
                "mae": float(np.mean(np.abs(error))),
            }
        )
    return result


def apply_feature_transform(frame: pd.DataFrame, transform: str) -> pd.DataFrame:
    """Apply an optional per-date cross-sectional transform to all features."""
    if transform == "none":
        return frame.copy()
    try:
        from qlib.data.dataset.processor import CSRankNorm
    except ImportError as exc:
        raise SystemExit(
            "Qlib is required. Install dependencies with: "
            "python3 -m pip install -r requirements.txt"
        ) from exc
    if transform != "cs_rank":
        raise ValueError(f"Unsupported feature transform: {transform}")
    return CSRankNorm(fields_group="feature")(frame.copy())


def apply_label_transform(frame: pd.DataFrame) -> pd.DataFrame:
    """Apply Qlib's cross-sectional rank normalization to the training label."""
    try:
        from qlib.data.dataset.processor import CSRankNorm
    except ImportError as exc:
        raise SystemExit(
            "Qlib is required. Install dependencies with: "
            "python3 -m pip install -r requirements.txt"
        ) from exc

    # Rank normalization is done within each date and only on the label.  The
    # raw label is retained separately for unbiased return/IC evaluation.
    return CSRankNorm(fields_group="label")(frame.copy())


def select_segment(
    frame: pd.DataFrame, split: str, segments: Dict[str, tuple] = SPLITS
) -> pd.DataFrame:
    start, end = segments[split]
    dates = frame.index.get_level_values("datetime")
    return frame[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]


def feature_importance_table(model: Any, feature_columns: list[str]) -> pd.DataFrame:
    """Return XGBoost split, gain and coverage importance by feature."""
    booster = model.model
    scores = {}
    for importance_type in ("weight", "gain", "cover", "total_gain", "total_cover"):
        scores[importance_type] = booster.get_score(importance_type=importance_type)

    rows = []
    for index, feature in enumerate(feature_columns):
        key = f"f{index}"
        rows.append(
            {
                "feature": feature,
                **{importance_type: float(values.get(key, 0.0)) for importance_type, values in scores.items()},
            }
        )
    return pd.DataFrame(rows).sort_values("gain", ascending=False)


def prepare_dataset(frame: pd.DataFrame, segments: Dict[str, tuple] = SPLITS):
    # Imports are delayed so data preparation can still be inspected without
    # installing Qlib; training gives a clear dependency error instead.
    try:
        from qlib.data.dataset import DatasetH
        from qlib.data.dataset.handler import DataHandler
    except ImportError as exc:
        raise SystemExit(
            "Qlib is required. Install dependencies with: "
            "python3 -m pip install -r requirements.txt"
        ) from exc

    # DatasetH validates that its handler is a Qlib DataHandler.  The actual
    # fetch implementation remains in FeatureFrameHandler; this adapter only
    # supplies Qlib's required marker/base type without invoking DataHandler's
    # normal binary-provider initialization.
    class QlibFeatureFrameHandler(FeatureFrameHandler, DataHandler):
        pass

    handler = QlibFeatureFrameHandler(frame)
    return DatasetH(handler=handler, segments=segments)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input",
        type=Path,
        default=Path(__file__).resolve().parent / "data" / "processed" / "sp500_features.csv.gz",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "data" / "qlib" / "xgboost_baseline",
    )
    parser.add_argument(
        "--label-column",
        choices=["target_1d", "target_5d", "target_open_close", "target_open_close_5d"],
        default="target_1d",
        help="Training target; open-close targets align training with next-open execution",
    )
    parser.add_argument("--train-start", default=SPLITS["train"][0])
    parser.add_argument("--train-end", default=SPLITS["train"][1])
    parser.add_argument("--valid-start", default=SPLITS["valid"][0])
    parser.add_argument("--valid-end", default=SPLITS["valid"][1])
    parser.add_argument("--backtest-start", default=SPLITS["backtest"][0])
    parser.add_argument("--backtest-end", default=SPLITS["backtest"][1])
    parser.add_argument(
        "--objective",
        choices=["reg:squarederror", "reg:pseudohubererror", "reg:absoluteerror"],
        default="reg:pseudohubererror",
    )
    # Frozen from validation Rank IC selection in run_xgb_experiments.py.
    parser.add_argument("--n-estimators", type=int, default=25)
    parser.add_argument("--max-depth", type=int, default=4)
    parser.add_argument("--learning-rate", type=float, default=0.03)
    parser.add_argument("--min-child-weight", type=float, default=20.0)
    parser.add_argument("--subsample", type=float, default=0.70)
    parser.add_argument("--colsample-bytree", type=float, default=0.75)
    parser.add_argument("--gamma", type=float, default=0.10)
    parser.add_argument("--reg-alpha", type=float, default=0.0)
    parser.add_argument("--reg-lambda", type=float, default=10.0)
    parser.add_argument("--early-stopping-rounds", type=int, default=30)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument(
        "--feature-transform", choices=["cs_rank", "none"], default="cs_rank"
    )
    args = parser.parse_args()
    from alphax.ledger_adapters import cli_attempt
    with cli_attempt("xgboost", args) as run:
        metrics, baseline_column = execute(args)
        run.artifacts(args.output_dir / name for name in
                      ("model.ubj", "predictions.csv", "metrics.json", "feature_importance.csv"))
        for split, values in metrics["evaluation"].items():
            baseline_metrics = metrics["baselines"][baseline_column][split]
            payload = {"model": values, "baseline": baseline_metrics}
            # Each series is evaluated on its own available rows. No paired delta.
            counts = {arm: {key: v for key, v in data.items() if key.endswith(("rows", "days"))}
                      for arm, data in payload.items()}
            run.evidence(split, counts, baseline_column, payload)
    print(json.dumps(metrics["evaluation"], indent=2))
    print(f"Predictions and metrics written to {args.output_dir}")


def execute(args):
    segments = {
        "train": (args.train_start, args.train_end),
        "valid": (args.valid_start, args.valid_end),
        "backtest": (args.backtest_start, args.backtest_end),
    }

    raw_frame, feature_columns = load_frame(args.input, args.label_column)
    source_counts = raw_frame.attrs.pop("source_counts")
    transformed_frame = apply_feature_transform(raw_frame, args.feature_transform)
    train_frame = apply_label_transform(transformed_frame)
    dataset = prepare_dataset(train_frame, segments=segments)

    try:
        from qlib.contrib.model.xgboost import XGBModel
    except ImportError as exc:
        raise SystemExit(
            "Qlib is required. Install dependencies with: "
            "python3 -m pip install -r requirements.txt"
        ) from exc

    model = XGBModel(
        max_depth=args.max_depth,
        eta=args.learning_rate,
        min_child_weight=args.min_child_weight,
        subsample=args.subsample,
        colsample_bytree=args.colsample_bytree,
        gamma=args.gamma,
        reg_alpha=args.reg_alpha,
        reg_lambda=args.reg_lambda,
        objective=args.objective,
        eval_metric="rmse",
        nthread=args.workers,
        seed=42,
    )
    model.fit(
        dataset,
        num_boost_round=args.n_estimators,
        early_stopping_rounds=args.early_stopping_rounds,
        verbose_eval=50,
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    metrics: Dict[str, Any] = {
        "input": str(args.input),
        "features": feature_columns,
        "label": args.label_column,
        "feature_transform": args.feature_transform,
        "training_label_transform": "Qlib CSRankNorm (cross-sectional, per date)",
        "evaluation_label": f"raw {args.label_column} return",
        "splits": segments,
        "model": {
            "objective": args.objective,
            "n_estimators": args.n_estimators,
            "round_selection": "validation Rank IC",
            "max_depth": args.max_depth,
            "learning_rate": args.learning_rate,
            "min_child_weight": args.min_child_weight,
            "subsample": args.subsample,
            "colsample_bytree": args.colsample_bytree,
            "gamma": args.gamma,
            "reg_alpha": args.reg_alpha,
            "reg_lambda": args.reg_lambda,
            "early_stopping_rounds": args.early_stopping_rounds,
            "random_state": 42,
        },
        "evaluation": {},
    }
    # Evaluate model scores against the original, unnormalized return. Match
    # the simple baseline to the chosen execution/label convention.
    baseline_column = (
        "one_day_reversal" if args.label_column == "target_1d" else "open_to_close_reversal"
    )
    baseline_scores = raw_frame[("feature", baseline_column)].rename(baseline_column)
    prediction_frames = []
    metrics["baselines"] = {}
    for split in ("train", "valid", "backtest"):
        prediction = as_series(model.predict(dataset, segment=split), "prediction")
        raw_segment = select_segment(raw_frame, split, segments)
        label = as_series(raw_segment[[("label", args.label_column)]], "label")
        baseline = baseline_scores.loc[label.index]
        result_name = "validation" if split == "valid" else split
        joined = pd.concat([label, prediction, baseline], axis=1).dropna()
        metrics["evaluation"][result_name] = evaluate(label, prediction)
        start, end = segments[split]
        counts = [values for day, values in source_counts.items() if start <= day <= end]
        metrics["evaluation"][result_name].update(
            panel_rows=sum(row[0] for row in counts), labeled_rows=sum(row[1] for row in counts),
            complete_feature_rows=len(label), common_rows=len(joined))
        metrics["baselines"].setdefault(baseline_column, {})[result_name] = evaluate(
            label, baseline, include_regression_metrics=True
        )
        output = joined.reset_index()
        output["split"] = result_name
        prediction_frames.append(output)

    model.model.save_model(str(args.output_dir / "model.ubj"))
    importance = feature_importance_table(model, feature_columns)
    importance.to_csv(args.output_dir / "feature_importance.csv", index=False)
    metrics["feature_importance"] = {
        "file": "feature_importance.csv",
        "top_by_gain": importance.head(15).to_dict(orient="records"),
    }

    pd.concat(prediction_frames, ignore_index=True).to_csv(
        args.output_dir / "predictions.csv", index=False
    )
    (args.output_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2, ensure_ascii=False) + "\n"
    )
    return metrics, baseline_column


if __name__ == "__main__":
    main()
