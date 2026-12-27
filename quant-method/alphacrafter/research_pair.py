"""Training-only matched-sample factor evaluation for a pinned research session."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from alphax.factor_dsl import evaluate_expression, expression_features
from alphax.miner_candidates import BASELINE_FEATURES
from alphax.miner_metrics import EVALUATION_HORIZONS, evaluate_score
from temporal import (
    LABEL_END_COLUMNS, TEMPORAL_POLICY_VERSION, calendar_audit, is_feature_column, label_end_dates,
    purged_mask, read_calendar, session_date, visible_panel,
)
from trader_lite import file_fingerprint


_TARGETS = {1: "target_open_close", 5: "target_open_close_5d"}
_PAIR_METRICS = {"rank_ic": "mean_daily_rank_ic", "rank_icir": "rank_icir", "turnover": "turnover"}
_REQUIRED = {"date", "ticker", *_TARGETS.values(), *LABEL_END_COLUMNS.values()}


def _verify_inputs(inputs):
    for name, snapshot in inputs.items():
        if file_fingerprint(Path(snapshot["path"])) != snapshot:
            raise ValueError(f"Pinned {name} fingerprint changed since session creation")


def prepare_scope(config: dict, directory: Path) -> dict:
    required = {"market", "universe", "panel", "calendar", "as_of", "train_start", "train_end"}
    if (not isinstance(config, dict) or not required <= config.keys()
            or config.keys() - required - {"memory_db"}
            or any(not isinstance(config[key], str) or not config[key].strip() for key in required)):
        raise ValueError("Scope needs market, universe, panel, calendar, as_of, train_start and train_end")
    market, universe = config["market"], config["universe"].strip()
    if market not in ("us", "cn"):
        raise ValueError("Market must be us or cn")
    start, end, as_of = (session_date(config[key]) for key in ("train_start", "train_end", "as_of"))
    if not start <= end <= as_of:
        raise ValueError("Require train_start <= train_end <= as_of")
    inputs = {name: file_fingerprint(directory / config[name]) for name in ("panel", "calendar")}
    columns = set(pd.read_csv(inputs["panel"]["path"], nrows=0).columns)
    if not _REQUIRED <= columns:
        raise ValueError(f"Panel is missing explicit date or execution label fields: {sorted(_REQUIRED - columns)}")
    calendar = read_calendar(Path(inputs["calendar"]["path"]))
    if any(day not in calendar for day in (start, end, as_of)):
        raise ValueError("Training endpoints and as_of must be reference trading sessions")
    features = sorted(column for column in columns if is_feature_column(column) and column not in BASELINE_FEATURES)
    if not features:
        raise ValueError("Panel has no eligible factor fields")
    memory = config.get("memory_db")
    if memory is not None:
        if not isinstance(memory, str) or not memory.strip():
            raise ValueError("memory_db must name a SQLite evidence file")
        memory = (directory / memory).resolve(strict=True)
        if not memory.is_file():
            raise ValueError("memory_db must name a SQLite evidence file")
    _verify_inputs(inputs)
    return {
        "market": market, "universe": universe, "as_of": as_of.date().isoformat(),
        "windows": {"train": [start.date().isoformat(), end.date().isoformat()]},
        "inputs": inputs, "features": features, "data_version": inputs["panel"]["sha256"],
        "memory_db": str(memory) if memory is not None else None,
        "label_mode": "execution", "evaluation_policy_version": TEMPORAL_POLICY_VERSION,
        "target_sources": {f"{h}d": name for h, name in _TARGETS.items()},
        "label_end_source": {str(h): "explicit_raw_label_dates" for h in EVALUATION_HORIZONS},
    }


def _finite(value):
    return float(value) if np.isfinite(value) else None


def _compare(dates, tickers, scores, target, eligible, ends):
    native_coverage = {
        role: _finite(score.loc[eligible].notna().groupby(dates.loc[eligible]).mean().mean())
        for role, score in scores.items()
    }
    matched = eligible & target.notna() & scores["control"].notna() & scores["variant"].notna()
    values = pd.DataFrame({"date": dates, "target": target, **scores}).loc[matched]
    by_date = values.groupby("date", sort=False)
    comparable = (by_date.size() >= 3) & by_date[["target", "control", "variant"]].nunique().ge(2).all(axis=1)
    paired = matched & dates.isin(comparable.index[comparable])
    last_end = ends.loc[paired].max()
    sample = {
        "eligible_rows": int(eligible.sum()), "matched_rows": int(matched.sum()),
        "paired_rows": int(paired.sum()), "paired_sessions": int(comparable.sum()),
        "last_label_end": last_end.date().isoformat() if pd.notna(last_end) else None,
    }
    result = {"sample": sample, "native_coverage": native_coverage, "reason": None}
    if not paired.any():
        result["reason"] = "No common session has three valid stocks and nonconstant scores and labels"
    metrics = {}
    for role, score in scores.items():
        metric = evaluate_score(dates, score, target, paired, tickers) if paired.any() else None
        metrics[role] = {name: _finite(getattr(metric, attr)) if metric is not None else None
                         for name, attr in _PAIR_METRICS.items()}
    delta = {}
    for name in _PAIR_METRICS:
        control, variant = metrics["control"][name], metrics["variant"][name]
        delta[name] = _finite(variant - control) if control is not None and variant is not None else None
    return result | metrics | {"variant_minus_control": delta}


def _evaluate_window(scope, pair, start, end, cutoff, prediction_horizons, *, require_complete_calendar=False):
    inputs = scope["inputs"]
    _verify_inputs(inputs)
    leaves = {name for expression in pair.values() for name in expression_features(expression)}
    columns = _REQUIRED | leaves
    panel = pd.read_csv(inputs["panel"]["path"], usecols=lambda name: name in columns,
                        dtype={"ticker": str})
    panel["date"] = pd.to_datetime(panel["date"], errors="raise")
    if not pd.api.types.is_datetime64_dtype(panel["date"]):
        raise ValueError("Panel requires timezone-naive signal dates")
    frame = visible_panel(panel, cutoff)
    for column in sorted(leaves | set(_TARGETS.values())):
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    dates = frame["date"]
    calendar = read_calendar(Path(inputs["calendar"]["path"]))
    if require_complete_calendar:
        if session_date(start) not in calendar or session_date(end) not in calendar:
            raise ValueError("Validation endpoints must be reference trading sessions")
        if not calendar_audit(dates, calendar, start, end)["matches_reference"]:
            raise ValueError("Validation panel dates do not match the reference calendar")
    scores = {role: evaluate_expression(expression, frame, dates).replace([np.inf, -np.inf], np.nan)
              for role, expression in pair.items()}
    horizons = {}
    for horizon in prediction_horizons:
        ends = label_end_dates(frame, horizon, require_explicit=True, calendar=calendar)
        eligible = purged_mask(dates, ends, start, end, cutoff)
        target_name = _TARGETS[horizon]
        target = frame[target_name].replace([np.inf, -np.inf], np.nan)
        horizons[f"{horizon}d"] = {"target": target_name} | _compare(
            dates, frame["ticker"], scores, target, eligible, ends,
        )
    _verify_inputs(inputs)
    return horizons


def evaluate_validation_pair(scope: dict, pair: dict, start: str, end: str, horizon: str) -> dict:
    return _evaluate_window(
        scope, pair, start, end, end, (int(horizon[:-1]),), require_complete_calendar=True,
    )[horizon]


def evaluate_pair(scope: dict, pair: dict) -> dict:
    start, end = scope["windows"]["train"]
    cutoff = min(session_date(end), session_date(scope["as_of"]))
    horizons = _evaluate_window(scope, pair, start, end, cutoff, EVALUATION_HORIZONS)
    return {
        "scope": "training_only_diagnostic", "policy_version": scope["evaluation_policy_version"],
        "market": scope["market"], "universe": scope["universe"], "as_of": scope["as_of"],
        "train_window": [start, end],
        "input_sha256": {name: snapshot["sha256"] for name, snapshot in scope["inputs"].items()},
        "horizons": horizons,
    }
