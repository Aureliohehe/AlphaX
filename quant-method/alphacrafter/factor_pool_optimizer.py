"""Evaluate additions to a frozen baseline pool on matched chronological samples."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

from alphax.checkpoint import lock_run
from alphax.confirmation_windows import assert_unexposed, reserved_confirmation
from alphax.factor_dsl import canonical_expression, evaluate_expression
from alphax.factor_search import show_search
from alphax.holdout_firewall import (
    assert_development_evidence, assert_development_window, check_scope_window, check_shared_window,
    require_authoritative_store,
)
from alphax.model_registry import ModelRegistry, walk_forward
from alphax.miner_memory import digest, encode, utc_now
from alphax.miner_metrics import evaluate_score
from alphax.research_experiments import SUPPORTED_HORIZONS, build_scope_snapshot, verify_scope_snapshot
from alphax.research_session import code_version_snapshot
from alphax.statistical_validation import holm, paired_hac
from research_pair import _TARGETS, _compare, _read_panel
from research_protocol import validation_policy
from sample_coverage import population, coverage_failure
from temporal import calendar_audit, label_end_dates, purged_mask, read_calendar, session_date
from trader_lite import file_fingerprint, summarize
from weekly_xgboost import residual_factor_rank


_MODEL = {
    "algorithm": "ridge_on_cross_sectional_ranks",
    "penalty": 0.001,
    "intercept": "unpenalized",
    "version": 1,
}
_ALPHA = 0.05
_CLUSTER_THRESHOLD = 0.80


def _factors(items, available):
    if not isinstance(items, list) or not items:
        raise ValueError("Baseline and candidates each need a non-empty list of factor definitions")
    factors = {}
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"id", "expression"}
                or not isinstance(item["id"], str) or not item["id"].strip() or len(item["id"]) > 128):
            raise ValueError("Every factor needs a short non-empty id and expression AST")
        name = item["id"].strip()
        if name in factors:
            raise ValueError(f"Duplicate factor id: {name}")
        factors[name] = canonical_expression(item["expression"], available)
    return dict(sorted(factors.items()))


def _ridge_predict(train, target, score, penalty):
    x = train.to_numpy()
    y = target.to_numpy()
    average = x.mean(axis=0)
    response = y.mean()
    centered = x - average
    gram = centered.T @ centered / len(x) + penalty * np.eye(x.shape[1])
    coefficients = np.linalg.solve(gram, centered.T @ (y - response) / len(x))
    return pd.Series(response + (score.to_numpy() - average) @ coefficients, index=score.index)


def _development_correlations(scores, dates):
    names = list(scores.columns)
    shape = (len(names), len(names))
    signed = np.zeros(shape)
    absolute = np.zeros(shape)
    counts = np.zeros(shape, dtype=int)
    for _, sample in scores.groupby(dates, sort=False):
        matrix = sample.rank().corr(min_periods=3).to_numpy()
        valid = np.isfinite(matrix)
        signed += np.where(valid, matrix, 0.)
        absolute += np.where(valid, np.abs(matrix), 0.)
        counts += valid
    mean_abs = np.divide(absolute, counts, out=np.zeros(shape), where=counts > 0)
    distance = np.clip(1 - mean_abs, 0., 1.)
    np.fill_diagonal(distance, 0.)
    memberships = fcluster(linkage(squareform(distance), method="complete"),
                           1 - _CLUSTER_THRESHOLD, criterion="distance")
    clusters = {}
    for name, membership in zip(names, memberships):
        clusters.setdefault(int(membership), []).append(name)
    return {
        "factor_order": names,
        "mean_daily_rank_correlation": [
            [float(signed[i, j] / counts[i, j]) if counts[i, j] else None for j in range(len(names))]
            for i in range(len(names))
        ],
        "mean_absolute_daily_rank_correlation": [
            [float(mean_abs[i, j]) if counts[i, j] else None for j in range(len(names))]
            for i in range(len(names))
        ],
        "paired_sessions": counts.tolist(),
        "cluster_min_similarity": _CLUSTER_THRESHOLD,
        "clusters": list(clusters.values()),
    }


def _residual_ic(sample, dates, target):
    # Use numeric labels to avoid collisions with user-supplied factor IDs.
    block = sample.copy()
    block.columns = range(len(block.columns))
    baseline = list(block.columns[:-1])
    candidate_column, target_column = len(baseline), len(baseline) + 1
    block[target_column] = target
    block["date"] = dates
    candidate_residual = residual_factor_rank(block, baseline, candidate_column)
    target_residual = residual_factor_rank(block, baseline, target_column)
    daily = []
    for _, indices in dates.groupby(dates, sort=False).groups.items():
        left, right = candidate_residual.loc[indices], target_residual.loc[indices]
        if len(left) > len(baseline) + 2 and left.std() > 1e-10 and right.std() > 1e-10:
            daily.append(float(left.corr(right)))
    return {"partial_rank_ic": float(np.mean(daily)) if daily else None, "sessions": len(daily)}


def _portfolio_diagnostic(frame, predictions, target, eligible, sessions, top_k):
    # Select on scores before inspecting label availability; ties resolve by ticker.
    rows = frame[["date", "ticker"]].assign(**predictions, realized=target.where(eligible))
    rows = rows.dropna(subset=["control", "variant"])
    daily = []
    for day, sample in rows.groupby("date", sort=True):
        if len(sample) < top_k:
            continue
        selected = {role: sample.sort_values([role, "ticker"], ascending=[False, True]).head(top_k)
                    for role in predictions}
        if any(group["realized"].isna().any() for group in selected.values()):
            continue
        returns = {role: float(group["realized"].mean()) for role, group in selected.items()}
        overlap = len(set(selected["control"].ticker) & set(selected["variant"].ticker))
        daily.append({"date": day.date().isoformat(), **returns,
                      "delta": returns["variant"] - returns["control"], "common_holdings": overlap})
    return {"top_k": top_k, "eligible_signal_sessions": len(sessions), "paired_sessions": len(daily),
            "mean_gross_target_delta": float(np.mean([row["delta"] for row in daily])) if daily else None,
            "daily": daily}


def _joint_attribution(frame, forecasts, reference, challenger, target, ends, windows, manifest):
    dates = frame["date"]
    _, eligible, sessions = windows
    a, c = (forecasts[reference][key] for key in ("control", "variant"))
    b, d = (forecasts[challenger][key] for key in ("control", "variant"))
    arms = {"A": a, "B": b, "C": c, "D": d}
    rows = frame[["date", "ticker"]].assign(**arms).dropna(subset=list(arms))
    common = eligible & target.notna() & dates.index.isin(rows.index)
    sample = rows.loc[common.loc[rows.index]].assign(target=target)
    groups = sample.groupby("date")
    valid = groups.size().ge(3) & groups[[*arms, "target"]].nunique().ge(2).all(axis=1)
    paired = common & dates.isin(valid.index[valid])
    pairs = {"factor_reference": (a, c), "factor_challenger": (b, d),
             "model_baseline": (a, b), "model_augmented": (c, d)}
    deltas = {}
    for name, (control, variant) in pairs.items():
        metrics = _compare(dates, frame["ticker"], {"control": control, "variant": variant},
                           target, paired, ends, session_index=sessions)
        deltas[name] = metrics["daily_rank_ic_delta"]
    deltas["interaction"] = [right - left if left is not None and right is not None else None
                             for left, right in zip(deltas["factor_reference"], deltas["factor_challenger"])]
    policy = manifest["policy"]
    calendar = read_calendar(Path(manifest["scope"]["inputs"]["calendar"]["path"]))
    _, expected = population(frame, calendar, sessions[0], sessions[-1], int(policy["horizon"][:-1]))
    count = int(expected.sum())
    arm_coverage = {key: float((expected & score.notna()).sum() / max(1, count)) for key, score in arms.items()}
    result = {"expected_rows": count, "arm_coverage": arm_coverage,
              "arms": {"A": reference, "B": challenger, "C": reference, "D": challenger},
              "paired_rows": int(paired.sum()), "paired_sessions": int(valid.sum()),
              "common_coverage": float(paired.sum() / max(1, count)),
              "contrasts": {name: {"daily_rank_ic_delta": dict(zip(sessions, values)),
                                   "statistics": paired_hac(values, policy["hac_lags"], policy["min_delta_rank_ic"])}
                            for name, values in deltas.items()}}
    if "cost_rate" in manifest:
        result["execution"] = _intraday_execution(rows, target, ends, eligible, manifest)
    return result


def _native_execution(frame, scores, target, expected, manifest):
    """Select independently before looking at realized returns. A missing fill stays unresolved."""
    top_k = manifest["portfolio_top_k"]
    rows = frame.loc[expected, ["date", "ticker"]].assign(score=scores)
    selected = rows.dropna().sort_values(["date", "score", "ticker"], ascending=[True, False, True])
    selected = selected.groupby("date").head(top_k).copy()
    selected["realized"] = target.loc[selected.index]
    groups = selected.groupby("date")
    daily = pd.DataFrame(index=pd.DatetimeIndex(rows.date.unique()))
    daily["orders"] = groups.size().reindex(daily.index, fill_value=0)
    daily["unresolved"] = daily.orders - groups.realized.count().reindex(daily.index, fill_value=0)
    daily["cash_weight"] = 1 - daily.orders / top_k
    gross = groups.realized.sum().reindex(daily.index, fill_value=0) / top_k
    for scenario, rate in (("standard", manifest["cost_rate"]), ("double", 2 * manifest["cost_rate"])):
        daily[scenario] = (gross - rate * (2 * daily.orders / top_k + gross)).where(daily.unresolved.eq(0))
    daily.index = daily.index.strftime("%Y-%m-%d")
    return {"unresolved": int(daily.unresolved.sum()), "daily": json.loads(daily.to_json(orient="index"))}


def _intraday_execution(rows, target, ends, eligible, manifest):
    top_k, cost_rate = manifest["portfolio_top_k"], manifest["cost_rate"]
    ledger = []
    unavailable = []
    for day, sample in rows.groupby("date", sort=True):
        if not eligible.loc[sample.index].any():
            continue
        orders = {arm: sample.sort_values([arm, "ticker"], ascending=[False, True]).head(top_k)
                  for arm in ("A", "B", "C", "D")}
        if len(sample) < top_k or any(
            not eligible.loc[group.index].all() or not target.loc[group.index].ge(-1).all()
            for group in orders.values()
        ):
            unavailable.append(day.date().isoformat())
            continue
        for arm, group in orders.items():
            for index, ticker in group["ticker"].items():
                ledger.append({"signal_date": day.date().isoformat(), "execution_date": ends.loc[index].date().isoformat(),
                               "arm": arm, "ticker": ticker, "weight": 1 / top_k,
                               "open_close_return": float(target.loc[index])})
    results = {}
    if ledger:
        trades = pd.DataFrame(ledger)
        for arm, sample in trades.groupby("arm"):
            gross = (sample.weight * sample.open_close_return).groupby(pd.to_datetime(sample.execution_date)).sum()
            turnover = 2 + gross
            results[arm] = {}
            for scenario, rate in (("standard", cost_rate), ("double", 2 * cost_rate)):
                net = gross - turnover * rate
                daily = pd.DataFrame({"gross_return": gross, "net_return": net, "turnover": turnover / 2,
                                      "benchmark_return": 0., "gross_exposure": 1.})
                summary = summarize(daily, 1.)
                summary["annual_net_return"] = {str(year): float((1 + block).prod() - 1)
                                                for year, block in net.groupby(net.index.year)}
                results[arm][scenario] = summary
    deltas = {}
    for scenario in ("standard", "double"):
        if results:
            a, b, c, d = (results[arm][scenario]["cumulative_return"] for arm in ("A", "B", "C", "D"))
            deltas[scenario] = {"factor_reference": c - a, "factor_challenger": d - b,
                                "model_baseline": b - a, "model_augmented": d - c,
                                "interaction": (d - b) - (c - a)}
    return {"policy": "next_open_to_close_equal_weight", "cumulative_net_return_delta": deltas, "cost_rate": cost_rate, "missing_signal_dates": unavailable,
            "trades": ledger, "arms": results}


def _evaluate_candidate(frame, scores, ends, target, windows, base_names, candidate, manifest, spec=None, prediction_path=None, model_scores=None, model_id=None):
    dates = frame["date"]
    train_mask, confirm_mask, confirm_sessions = windows
    target_present = target.notna()
    columns = [*base_names, candidate]
    raw = scores[columns].dropna()
    # Pair membership and feature ranks depend only on signal-day factor availability.
    ranks = raw.groupby(dates.loc[raw.index], sort=False).rank(pct=True) - .5
    training = ranks.loc[train_mask & target_present]
    confirmation = ranks.loc[confirm_mask]
    labels = target.loc[training.index].groupby(dates.loc[training.index], sort=False).rank(pct=True) - .5
    train_summary = {"rows": len(training), "sessions": int(dates.loc[training.index].nunique()),
                     "last_label_end": None}
    fit_ready = len(training) > len(columns) and train_summary["sessions"] >= 2
    development = {"partial_rank_ic": None, "sessions": 0}
    predictions = {role: pd.Series(np.nan, index=frame.index) for role in ("control", "variant")}
    if fit_ready:
        train_summary["last_label_end"] = ends.loc[training.index].max().date().isoformat()
        development = _residual_ic(training, dates.loc[training.index], labels)
    if spec is not None:
        start, end = manifest["scope"]["windows"]["train"]
        development_days = pd.DatetimeIndex(dates[dates.between(start, end)].unique()).sort_values()
        predictions, train_summary["fits"] = walk_forward(
            spec, ranks, target, dates, ends, train_mask, development_days, confirm_sessions, base_names, candidate)
    elif fit_ready:
        confirmation = ranks.loc[dates.isin(pd.to_datetime(confirm_sessions))]
        for role, inputs in (("control", base_names), ("variant", columns)):
            fit = _ridge_predict(training[inputs], labels, confirmation[inputs], manifest["model"]["penalty"])
            predictions[role].loc[fit.index] = fit
    native = scores[base_names].dropna()
    native = native.groupby(dates.loc[native.index], sort=False).rank(pct=True) - .5
    independent = pd.Series(np.nan, index=dates.index)
    if spec is not None:
        separate, train_summary["independent_fits"] = walk_forward(
            spec, native, target, dates, ends, train_mask, development_days, confirm_sessions, base_names, None)
        independent = separate["control"]
    else:
        train = native.loc[train_mask & target_present]
        if len(train) > len(base_names) and dates.loc[train.index].nunique() >= 2:
            response = target.loc[train.index].groupby(dates.loc[train.index]).rank(pct=True) - .5
            scored = native.loc[dates.isin(pd.to_datetime(confirm_sessions))]
            independent.loc[scored.index] = _ridge_predict(train, response, scored, manifest["model"]["penalty"])
    calendar = read_calendar(Path(manifest["scope"]["inputs"]["calendar"]["path"]))
    masks = population(frame, calendar, confirm_sessions[0], confirm_sessions[-1], int(manifest["policy"]["horizon"][:-1]))
    independent_metrics = _compare(dates, frame["ticker"], predictions | {"control": independent}, target,
                                   confirm_mask, ends, frame=frame, masks=masks)
    comparison = _compare(dates, frame["ticker"], predictions, target, confirm_mask & target_present, ends,
                          session_index=confirm_sessions)
    daily_delta = comparison.pop("daily_rank_ic_delta")
    valid_sessions = [day for day, delta in zip(confirm_sessions, daily_delta) if delta is not None]
    comparable = dates.dt.strftime("%Y-%m-%d").isin(valid_sessions) & predictions["variant"].notna()
    individual = evaluate_score(dates, scores[candidate], target, comparable & target_present, frame["ticker"])
    rank_ic = individual.mean_daily_rank_ic
    sample = comparison["sample"]
    coverage = sample["paired_rows"] / max(1, int(masks[1].sum()))
    stats = paired_hac(daily_delta, manifest["policy"]["hac_lags"], manifest["policy"]["min_delta_rank_ic"])
    portfolio = {}
    if "cost_rate" in manifest:
        portfolio["native_execution"] = {
            role: _native_execution(frame, score, target, masks[1], manifest)
            for role, score in (("control", independent), ("variant", predictions["variant"]))
        }
    if spec is not None:
        if model_scores is not None:
            model_scores[model_id] = predictions
        signals = frame[["date", "ticker"]].assign(prediction=predictions["variant"],
                                                  control_prediction=predictions["control"]).dropna()
        signals = signals.rename(columns={"date": "datetime", "ticker": "instrument"})
        temporary = prediction_path.with_suffix(".tmp")
        try:
            signals.to_csv(temporary, index=False)
            temporary.replace(prediction_path)
        finally:
            temporary.unlink(missing_ok=True)
        portfolio["predictions"] = file_fingerprint(prediction_path)
        portfolio["portfolio"] = _portfolio_diagnostic(frame, predictions, target, confirm_mask, confirm_sessions,
                                                        manifest["portfolio_top_k"])
    return {
        **portfolio, "independent": independent_metrics, "id": candidate, "training": train_summary, "development": development,
        "confirmation": {"sample": sample, "common_coverage": coverage,
                         "candidate_rank_ic": float(rank_ic) if np.isfinite(rank_ic) else None,
                         "baseline": comparison["control"], "augmented": comparison["variant"],
                         "delta": comparison["variant_minus_control"],
                         "daily_rank_ic_delta": dict(zip(confirm_sessions, daily_delta))},
        "statistics": stats,
    }


def _compare_pool(manifest, directory):
    scope, policy = manifest["scope"], manifest["policy"]
    factors = manifest["baseline"] | manifest["candidates"]
    train_start, train_end = scope["windows"]["train"]
    start, end = policy["validation_start"], policy["validation_end"]
    frame = _read_panel(scope["inputs"], factors.values(), end)
    dates = frame["date"]
    calendar = read_calendar(Path(scope["inputs"]["calendar"]["path"]))
    for lower, upper in ((train_start, train_end), (start, end)):
        if not calendar_audit(dates, calendar, lower, upper)["matches_reference"]:
            raise ValueError("Factor panel does not cover the frozen research calendar")
    horizon = int(policy["horizon"][:-1])
    ends = label_end_dates(frame, horizon, require_explicit=True, calendar=calendar)
    train_mask = purged_mask(dates, ends, train_start, train_end, train_end)
    confirm_mask = purged_mask(dates, ends, start, end, end)
    confirm_dates = calendar[(calendar >= session_date(start)) & (calendar <= session_date(end))]
    windows = (train_mask, confirm_mask, list(confirm_dates.strftime("%Y-%m-%d")))
    scores = pd.DataFrame({name: evaluate_expression(expression, frame, dates)
                           for name, expression in factors.items()}).replace([np.inf, -np.inf], np.nan)
    target = frame[_TARGETS[horizon]].replace([np.inf, -np.inf], np.nan)
    development = dates.between(train_start, train_end)
    correlations = _development_correlations(scores.loc[development], dates.loc[development])
    baseline = list(manifest["baseline"])
    comparisons = []
    attributions = []
    reference = manifest.get("reference_model")
    if "models" in manifest:
        tests = []
        for candidate in manifest["candidates"]:
            forecasts = {}
            for name, spec in manifest["models"].items():
                prediction_path = directory / (digest([name, candidate]) + ".csv")
                test = _evaluate_candidate(frame, scores, ends, target, windows, spec["features"], candidate,
                                           manifest, spec, prediction_path, forecasts if reference else None, name)
                tests.append(test | {"model_id": name})
            if reference:
                eligible = confirm_mask & target.notna()
                for name in sorted(forecasts.keys() - {reference}):
                    paired = {"control": forecasts[reference]["variant"], "variant": forecasts[name]["variant"]}
                    attribution = _joint_attribution(frame, forecasts, reference, name, target, ends, windows, manifest)
                    attributions.append({"id": candidate, **attribution})
                    metrics = _compare(dates, frame["ticker"], paired, target, eligible, ends,
                                       session_index=windows[2], frame=frame,
                                       masks=population(frame, calendar, start, end, horizon))
                    deltas = metrics.pop("daily_rank_ic_delta")
                    sample = metrics["sample"]
                    metrics["common_coverage"] = metrics["population"]["coverage"]["paired"]["rows"] or 0.
                    comparisons.append({"id": candidate, "reference_model": reference, "model_id": name,
                                        "confirmation": metrics,
                                        "statistics": paired_hac(deltas, policy["hac_lags"], policy["min_delta_rank_ic"]),
                                        "portfolio": _portfolio_diagnostic(frame, paired, target, confirm_mask,
                                                                           windows[2], manifest["portfolio_top_k"])})
    else:
        tests = [_evaluate_candidate(frame, scores, ends, target, windows, baseline, candidate, manifest)
                 for candidate in manifest["candidates"]]
    for attribution in attributions:
        for contrast in attribution["contrasts"].values():
            contrast["confirmation"] = {"common_coverage": attribution["common_coverage"]}
    family = tests + comparisons + [contrast for item in attributions for contrast in item["contrasts"].values()]
    for test, adjusted in zip(family, holm([test["statistics"]["p_value"] for test in family])):
        test["statistics"]["adjusted_p_value"] = adjusted
        reasons = []
        if any(arm["unresolved"] for arm in test.get("native_execution", {}).values()):
            reasons.append("Unresolved execution in independent portfolio")
        report = test.get("independent", test["confirmation"])
        if "population" in report:
            failure = coverage_failure(policy, report["population"])
            if failure:
                reasons.append(failure)
        if test["statistics"]["observations"] < policy["min_paired_sessions"]:
            reasons.append("Too few paired confirmation sessions")
        if test["confirmation"]["common_coverage"] < policy["min_coverage"]:
            reasons.append("Common confirmation coverage is below the frozen minimum")
        if test["statistics"]["p_value"] is None:
            reasons.append("Paired HAC uncertainty is unavailable")
        if reasons:
            test["verdict"] = "insufficient_evidence"
        elif adjusted <= manifest["alpha"]:
            test["verdict"] = "incremental_support"
        else:
            test["verdict"] = "not_supported"
            reasons.append("Improvement did not pass the frozen effect threshold after Holm correction")
        test["reasons"] = reasons
    return {"data_version": scope["data_version"], "evidence_purpose": "development_confirmation", "baseline_pool_id": manifest["baseline_pool_id"],
            **{k: manifest[k] for k in ("model", "models") if k in manifest}, "target": _TARGETS[horizon],
            "development_correlations": correlations, "tests": tests,
            **({"model_comparisons": comparisons, "joint_attribution": attributions} if reference else {})}


class FactorPoolOptimizer:
    def __init__(self, sessions):
        self.sessions = sessions

    @staticmethod
    def _window(manifest):
        return (manifest["policy"]["validation_start"], manifest["policy"]["validation_end"])

    @staticmethod
    def _identity(scope):
        return {"market": scope["market"], "universe": scope["universe"],
                "panel_sha256": scope["inputs"]["panel"]["sha256"]}

    def _guard(self, db, manifest):
        scope = manifest["scope"]
        start, end = self._window(manifest)
        identity = self._identity(scope)
        check_scope_window(db, scope)
        assert_development_window(db, start, end, **identity)
        check_shared_window(start, end, **identity)
        assert_unexposed(db, identity, start, end)

    def freeze(self, session_id, config):
        require_authoritative_store(self.sessions.root)
        fields = {"baseline", "candidates", "policy"}
        if not isinstance(config, dict) or not fields <= config.keys() or config.keys() - fields - {"search_id", "models", "portfolio_top_k", "reference_model", "cost_rate", "parent_run"}:
            raise ValueError("Factor pool config needs baseline, candidates and policy")
        scope = build_scope_snapshot(self.sessions.session(session_id)["scope"])
        verify_scope_snapshot(scope)
        for item in scope["inputs"].values():
            assert_development_evidence(None, Path(item["path"]))
        baseline = _factors(config["baseline"], scope["features"])
        candidates = _factors(config["candidates"], scope["features"])
        if baseline.keys() & candidates.keys():
            raise ValueError("Baseline and candidate IDs must be distinct")
        code = code_version_snapshot(exclude_paths=(self.sessions.root,))
        if code is None:
            raise ValueError("A pinned code version is required")
        manifest = {
            "schema_version": 1, "session_id": session_id, "scope": scope, "code_version": code,
            "baseline": baseline, "baseline_pool_id": digest(baseline), "candidates": candidates,
            "policy": validation_policy(config["policy"], scope, SUPPORTED_HORIZONS),
            "model": _MODEL, "alpha": _ALPHA, "correction": "holm",
        }
        if "models" in config:
            manifest.pop("model")
            manifest["schema_version"] = 2
            manifest["models"] = ModelRegistry.register(config["models"], baseline)
            top_k = config.get("portfolio_top_k", 10)
            if type(top_k) is not int or not 1 <= top_k <= 500:
                raise ValueError("portfolio_top_k must be between 1 and 500")
            manifest["portfolio_top_k"] = top_k
        elif "portfolio_top_k" in config:
            raise ValueError("portfolio_top_k requires registered models")
        if "reference_model" in config:
            models = manifest.get("models", {})
            reference = config["reference_model"]
            if not isinstance(reference, str) or reference not in models or len(models) < 2:
                raise ValueError("reference_model requires at least two models and a registered model ID")
            if any(spec["features"] != models[reference]["features"] for spec in models.values()):
                raise ValueError("Direct model comparisons require identical baseline features")
            manifest["reference_model"] = reference
        if "cost_rate" in config:
            rate = config["cost_rate"]
            if ("reference_model" not in manifest or manifest["policy"]["horizon"] != "1d"
                    or type(rate) not in (int, float) or not 0 <= rate <= .05):
                raise ValueError("cost_rate requires a reference model, a 1d horizon and a rate in [0, .05]")
            manifest["cost_rate"] = rate
        if "parent_run" in config:
            parent_id = config["parent_run"]
            if not isinstance(parent_id, str):
                raise ValueError("parent_run must be a pool experiment ID")
            parent = self.show(parent_id)
            source = parent["protocol"]
            if (parent["status"] != "completed" or self._identity(source["scope"]) != self._identity(scope)
                    or source["scope"]["inputs"]["calendar"]["sha256"] != scope["inputs"]["calendar"]["sha256"]
                    or source["policy"]["horizon"] != manifest["policy"]["horizon"]
                    or source["policy"]["validation_end"] > scope["windows"]["train"][1]):
                raise ValueError("Parent feedback must match the data and horizon and be available by training cutoff")
            if manifest["policy"]["seen_through"] < source["policy"]["validation_end"]:
                raise ValueError("seen_through must include the parent experiment")
            previous = source["baseline"]
            additions = {name: expr for name, expr in baseline.items() if previous.get(name) != expr}
            if any(source["candidates"].get(name) != expr for name, expr in additions.items()):
                raise ValueError("New baseline factors must come from the parent experiment")
            supported = {
                test["id"] for test in parent["report"]["tests"] if test["verdict"] == "incremental_support"
            }
            if additions.keys() - supported:
                raise ValueError("New baseline factors require independent parent support")
            manifest["parent_pool"] = {"run_id": parent_id, "report_sha256": parent["report_sha256"],
                                       "pool_id": source["baseline_pool_id"], "added": sorted(additions),
                                       "removed": sorted(previous.keys() - baseline.keys())}
        if "search_id" in config:
            source = show_search(self.sessions, config["search_id"], full=True)
            report, original = source["report"], source["protocol"]["scope"]
            if report is None or self._identity(scope) != self._identity(original):
                raise ValueError("Source factor search must be completed and use the same market, universe and panel")
            options = {item["id"]: item["expression"] for item in report["pool_candidates"]}
            if any(options.get(name) != expression for name, expression in candidates.items()):
                raise ValueError("Pool candidate definitions must match the registered search shortlist")
            manifest["source_search"] = {
                "id": source["search_id"], "report_sha256": source["report_sha256"],
                "development_attempts": report["development_attempts"],
            }
        identifier = digest(manifest)
        start, end = self._window(manifest)
        identity = self._identity(scope)
        with self.sessions._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM factor_pool_runs WHERE id=?", (identifier,)).fetchone() is None:
                self._guard(db, manifest)
                if reserved_confirmation(db, identity, start, end) is not None:
                    raise ValueError("Confirmation window overlaps a reserved window")
                db.execute("""
                    INSERT INTO factor_pool_runs(id,session_id,market,universe,panel_sha256,window_start,window_end,
                                                 manifest_json,registered_at)
                    VALUES(?,?,?,?,?,?,?,?,?)
                """, (identifier, session_id, scope["market"], scope["universe"], identity["panel_sha256"],
                      start, end, encode(manifest), utc_now()))
        return self.show(identifier)

    def show(self, identifier):
        with self.sessions._db() as db:
            row = db.execute("SELECT * FROM factor_pool_runs WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise ValueError("Unknown factor pool experiment")
            manifest = json.loads(row["manifest_json"])
            if digest(manifest) != identifier:
                raise ValueError("Frozen factor pool protocol fingerprint changed")
            start, end = self._window(manifest)
            identity = self._identity(manifest["scope"])
            assert_development_window(db, start, end, **identity)
            check_shared_window(start, end, **identity)
            report = json.loads(row["report_json"]) if row["report_json"] is not None else None
            if report is not None and digest(report) != row["report_sha256"]:
                raise ValueError("Factor pool report fingerprint changed")
            return {"id": identifier, "registered_at": row["registered_at"], "started_at": row["started_at"],
                    "protocol": manifest,
                    "status": "completed" if report is not None else "frozen",
                    "report_sha256": row["report_sha256"], "report": report}

    def miner_feedback(self, identifier, model_id, candidate):
        study = self.show(identifier)
        if study["status"] != "completed" or model_id not in study["protocol"].get("models", {}):
            raise ValueError("Miner feedback requires a completed registered model experiment")
        test = next((row for row in study["report"]["tests"]
                     if row["id"] == candidate and row["model_id"] == model_id), None)
        if test is None:
            raise ValueError("Unknown model/candidate comparison")
        manifest = study["protocol"]
        brief = {"kind": "factor_pool_model_feedback", "run_id": identifier, "report_sha256": study["report_sha256"],
                "available_after": manifest["policy"]["validation_end"], "market": manifest["scope"]["market"],
                "model_id": model_id, "model_spec": manifest["models"][model_id],
                "candidate": candidate, "expression": manifest["candidates"][candidate],
                "horizon": manifest["policy"]["horizon"], "verdict": test["verdict"], "reasons": test["reasons"],
                "delta_rank_ic": test["confirmation"]["delta"]["rank_ic"],
                "adjusted_p_value": test["statistics"]["adjusted_p_value"],
                "gross_top_k_delta": test["portfolio"]["mean_gross_target_delta"],
                "next_question": ("Test a distinct complementary exposure on a fresh window"
                                  if test["verdict"] == "incremental_support" else
                                  "Investigate redundancy and coverage before proposing a replacement")}

        for comparison in study["report"].get("model_comparisons", []):
            if comparison["id"] == candidate and comparison["model_id"] == model_id:
                brief["model_comparison"] = {
                    "reference_model": comparison["reference_model"], "verdict": comparison["verdict"],
                    "delta_rank_ic": comparison["confirmation"]["variant_minus_control"]["rank_ic"],
                    "adjusted_p_value": comparison["statistics"]["adjusted_p_value"],
                    "gross_top_k_delta": comparison["portfolio"]["mean_gross_target_delta"],
                }
                break

        for attribution in study["report"].get("joint_attribution", []):
            if attribution["id"] == candidate and attribution["arms"]["B"] == model_id:
                execution = attribution.get("execution", {})
                brief["joint_execution"] = execution.get("cumulative_net_return_delta", {})
                break

        # The CLI pretty-prints JSON and Miner accepts a 4,000-character research brief.
        if len(json.dumps(brief, ensure_ascii=False, indent=2)) > 4000:
            features = brief["model_spec"]["features"]
            brief["model_spec"] = brief["model_spec"] | {"features": {"count": len(features), "sha256": digest(features)}}
            brief["expression"] = {"sha256": digest(brief["expression"])}
        return brief

    def run(self, identifier):
        require_authoritative_store(self.sessions.root)
        study = self.show(identifier)
        if study["report"] is not None:
            return study
        directory = self.sessions.root / "factor-pool-runs" / identifier
        directory.mkdir(parents=True, exist_ok=True)
        with lock_run(directory):
            study = self.show(identifier)
            if study["report"] is not None:
                return study
            manifest = study["protocol"]
            from alphax.ledger_adapters import pool_attempt, pool_results
            with pool_attempt(manifest, identifier) as run:
                scope = manifest["scope"]
                if code_version_snapshot(exclude_paths=(self.sessions.root,)) != manifest["code_version"]:
                    raise ValueError("Factor pool code changed since preregistration")
                for item in scope["inputs"].values():
                    assert_development_evidence(None, Path(item["path"]))
                verify_scope_snapshot(scope)
                with self.sessions._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    self._guard(db, manifest)
                    db.execute("UPDATE factor_pool_runs SET started_at=COALESCE(started_at,?) WHERE id=?",
                               (utc_now(), identifier))
                report = _compare_pool(manifest, directory) | {"factor_pool_run_id": identifier}
                pool_results(run, report, manifest)
                verify_scope_snapshot(scope)
                if code_version_snapshot(exclude_paths=(self.sessions.root,)) != manifest["code_version"]:
                    raise ValueError("Factor pool code changed during confirmation")
                with self.sessions._db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    self._guard(db, manifest)
                    db.execute("UPDATE factor_pool_runs SET report_json=?,report_sha256=? WHERE id=?",
                               (encode(report), digest(report), identifier))
        return self.show(identifier)
