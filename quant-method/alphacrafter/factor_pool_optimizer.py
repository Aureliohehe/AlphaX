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
from alphax.miner_memory import digest, encode, utc_now
from alphax.miner_metrics import evaluate_score
from alphax.research_experiments import SUPPORTED_HORIZONS, build_scope_snapshot, verify_scope_snapshot
from alphax.research_session import code_version_snapshot
from alphax.statistical_validation import holm, paired_hac
from research_pair import _TARGETS, _compare, _read_panel
from research_protocol import validation_policy
from temporal import calendar_audit, label_end_dates, purged_mask, read_calendar, session_date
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


def _evaluate_candidate(frame, scores, ends, target, windows, base_names, candidate, manifest):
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
        for role, inputs in (("control", base_names), ("variant", columns)):
            fit = _ridge_predict(training[inputs], labels, confirmation[inputs], manifest["model"]["penalty"])
            predictions[role].loc[fit.index] = fit
    comparison = _compare(dates, frame["ticker"], predictions, target, confirm_mask & target_present, ends,
                          session_index=confirm_sessions)
    daily_delta = comparison.pop("daily_rank_ic_delta")
    valid_sessions = [day for day, delta in zip(confirm_sessions, daily_delta) if delta is not None]
    comparable = dates.dt.strftime("%Y-%m-%d").isin(valid_sessions) & predictions["variant"].notna()
    individual = evaluate_score(dates, scores[candidate], target, comparable & target_present, frame["ticker"])
    rank_ic = individual.mean_daily_rank_ic
    sample = comparison["sample"]
    coverage = sample["paired_rows"] / sample["eligible_rows"] if sample["eligible_rows"] else 0.
    stats = paired_hac(daily_delta, manifest["policy"]["hac_lags"], manifest["policy"]["min_delta_rank_ic"])
    return {
        "id": candidate, "training": train_summary, "development": development,
        "confirmation": {"sample": sample, "common_coverage": coverage,
                         "candidate_rank_ic": float(rank_ic) if np.isfinite(rank_ic) else None,
                         "baseline": comparison["control"], "augmented": comparison["variant"],
                         "delta": comparison["variant_minus_control"],
                         "daily_rank_ic_delta": dict(zip(confirm_sessions, daily_delta))},
        "statistics": stats,
    }


def _compare_pool(manifest):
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
    tests = [_evaluate_candidate(frame, scores, ends, target, windows, baseline, candidate, manifest)
             for candidate in manifest["candidates"]]
    for test, adjusted in zip(tests, holm([test["statistics"]["p_value"] for test in tests])):
        test["statistics"]["adjusted_p_value"] = adjusted
        reasons = []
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
    return {"evidence_purpose": "development_confirmation", "baseline_pool_id": manifest["baseline_pool_id"],
            "model": manifest["model"], "target": _TARGETS[horizon],
            "development_correlations": correlations, "tests": tests}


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
        if not isinstance(config, dict) or not fields <= config.keys() or config.keys() - fields - {"search_id"}:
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
            report = _compare_pool(manifest) | {"factor_pool_run_id": identifier}
            verify_scope_snapshot(scope)
            if code_version_snapshot(exclude_paths=(self.sessions.root,)) != manifest["code_version"]:
                raise ValueError("Factor pool code changed during confirmation")
            with self.sessions._db() as db:
                db.execute("BEGIN IMMEDIATE")
                self._guard(db, manifest)
                db.execute("UPDATE factor_pool_runs SET report_json=?,report_sha256=? WHERE id=?",
                           (encode(report), digest(report), identifier))
        return self.show(identifier)
