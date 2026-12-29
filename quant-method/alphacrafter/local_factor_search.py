"""Execute registered local factor searches with deterministic checkpoints."""

from collections import Counter
from functools import lru_cache
from itertools import combinations, islice
import json
from math import ceil, log, sqrt
from pathlib import Path

import numpy as np
import pandas as pd

from alphax.checkpoint import lock_run
from alphax.factor_dsl import Candidate, evaluate_candidate_score, expression_features
from alphax.factor_search import (
    attempts, complexity, expression_identity, read_search, search_expression, search_window, show_search,
)
from alphax.holdout_firewall import assert_development_evidence, require_authoritative_store
from alphax.miner_candidates import expression_novelty_report
from alphax.miner_memory import digest, encode, utc_now
from alphax.research_experiments import code_version_snapshot, verify_scope_snapshot
from miner_search import rolling_feedback
from research_pair import _TARGETS, _read_panel
from temporal import label_end_dates, read_calendar


_UNARY = {"rank", "negate", "abs", "log"}
_BINARY = {"sum", "difference", "product", "divide"}
_SPECIAL_ROLLING = {"ts_corr", "ts_quantile"}


def _candidate(expression, hypothesis):
    identifier = digest(expression_identity(expression))
    return Candidate(identifier, "expression", expression_features(expression), hypothesis, expression_spec=expression)


def _mutations(node, operators, windows, category):
    op = node["op"]
    if category == "window" and "window" in node:
        for window in windows:
            if window != node["window"]:
                yield f"window:{node['window']}->{window}", node | {"window": window}
    if category == "replace":
        rolling = {item for item in operators if item.startswith("ts_")} - _SPECIAL_ROLLING
        for alternatives in (_UNARY, _BINARY, rolling):
            if op in alternatives:
                for replacement in sorted((alternatives & operators) - {op}):
                    yield f"operator:{op}->{replacement}", node | {"op": replacement}
    if category == "rolling" and op == "feature":
        for rolling in sorted(item for item in operators if item.startswith("ts_") and item not in _SPECIAL_ROLLING):
            for window in windows:
                yield f"introduce:{rolling}", {"op": rolling, "feature": node["feature"], "window": window}
    if "input" in node:
        for action, child in _mutations(node["input"], operators, windows, category):
            yield f"input/{action}", node | {"input": child}
    for index, child in enumerate(node.get("inputs", [])):
        for action, replacement in _mutations(child, operators, windows, category):
            inputs = node["inputs"].copy()
            inputs[index] = replacement
            yield f"inputs[{index}]/{action}", node | {"inputs": inputs}


def _proposals(direction, round_number, parents):
    def proposal(expression, action, source=()):
        return {"direction_id": direction["id"], "round": round_number,
                "expression": expression, "action": action,
                "parent_ids": [item.candidate_id for item in source]}

    seeds = [_candidate(item, direction["hypothesis"]) for item in direction["seeds"]]
    if round_number == 0:
        for seed in seeds:
            yield proposal(seed.expression_spec, "seed")
        return
    # Keep the first two registered seeds usable as controls even when they
    # were duplicates of a supplied reference rather than evaluated parents.
    if round_number == 1 and not parents and "expected_sign" not in direction:
        parents = seeds[:2]
    operators = set(direction["operators"])

    def local_edits(category):
        for parent in parents:
            for action, expression in _mutations(parent.expression_spec, operators, direction["windows"], category):
                yield proposal(expression, action, (parent,))

    def wrappers():
        for parent in parents:
            for operator in sorted(_UNARY & operators):
                yield proposal({"op": operator, "input": parent.expression_spec},
                               f"introduce:{operator}", (parent,))

    def combined():
        if round_number != 1:
            return
        controls = parents if "expected_sign" in direction else seeds
        for left, right in combinations(controls, 2):
            for operator in sorted(_BINARY & operators):
                orders = [(left, right)] if operator in {"sum", "product"} else [(left, right), (right, left)]
                for pair in orders:
                    yield proposal({"op": operator, "inputs": [item.expression_spec for item in pair]},
                                   f"combine:{operator}", pair)

    yield from _round_robin([local_edits("window"), local_edits("replace"), local_edits("rolling"),
                             combined(), wrappers()])


def _round_robin(generators):
    while generators:
        remaining = []
        for generator in generators:
            proposal = next(generator, None)
            if proposal is not None:
                remaining.append(generator)
                yield proposal
        generators = remaining


def _stability(feedback):
    valid = []
    for fold in feedback["folds"]:
        metric = fold["metrics"]
        if (fold["horizon"] == 1 and fold["direction"] in (-1, 1)
                and np.isfinite(metric["coverage"]) and metric["coverage"] >= 0.9
                and np.isfinite(metric["mean_daily_rank_ic"])):
            valid.append((fold["direction"], fold["direction"] * metric["mean_daily_rank_ic"]))
    scores = [score for _, score in valid]
    return {"valid_folds": len(scores), "positive_folds": int(sum(score > 0 for score in scores)),
            "median_rank_ic": float(np.median(scores)) if scores else None,
            "consistent_direction": len({direction for direction, _ in valid}) == 1}


def _quality(entry):
    stability = entry["stability"]
    median = stability["median_rank_ic"]
    return (-stability["positive_folds"], -median if median is not None else float("inf"),
            entry["complexity"]["nodes"], entry["candidate_id"])


def _correlation(left, right, dates):
    common = left.notna() & right.notna()
    coverage = float(common.mean())
    values = pd.DataFrame({"left": left[common], "right": right[common], "date": dates[common]})
    correlations = []
    for _, group in values.groupby("date", sort=False):
        if len(group) >= 3 and group["left"].nunique() >= 2 and group["right"].nunique() >= 2:
            ranks = group[["left", "right"]].rank()
            correlations.append(abs(float(ranks["left"].corr(ranks["right"]))))
    return {"coverage": coverage, "sessions": len(correlations),
            "mean_absolute_rank_correlation": float(np.mean(correlations)) if correlations else None}


class _Scorer:
    def __init__(self, manifest):
        self.config = manifest["config"]
        scope = manifest["scope"]
        directions = self.config["directions"]
        fields = {field for direction in directions for field in direction["fields"]}
        expressions = [{"op": "feature", "feature": field} for field in sorted(fields)]
        expressions.extend(self.config["reference_factors"].values())
        start, end = scope["windows"]["train"]
        panel = _read_panel(scope["inputs"], expressions, end)
        self.frame = panel.loc[panel["date"].between(start, end)].copy()
        self.dates = self.frame["date"]
        if self.dates.nunique() < (self.config["folds"] + 1) * 5:
            raise ValueError("Local search needs at least five training sessions per fold and prefix block")
        calendar = read_calendar(Path(scope["inputs"]["calendar"]["path"]))
        self.targets = {horizon: self.frame[key].replace([np.inf, -np.inf], np.nan)
                        for horizon, key in _TARGETS.items()}
        self.label_ends = {horizon: label_end_dates(self.frame, horizon, require_explicit=True, calendar=calendar)
                           for horizon in _TARGETS}
        self.score = lru_cache(maxsize=8)(self._score)
        self.seeds = {direction["id"]: [_candidate(seed, direction["hypothesis"]) for seed in direction["seeds"]]
                      for direction in directions}
        self.references = [(name, expression_identity(expression)) for name, expression
                           in self.config["reference_factors"].items()]

    def _score(self, key):
        candidate = _candidate(json.loads(key), "")
        return evaluate_candidate_score(candidate, self.frame, self.dates).replace([np.inf, -np.inf], np.nan)

    def _net_reward(self, score, folds, direction):
        seed = self.seeds[direction["id"]][0]
        baseline = self.score(encode(expression_identity(seed.expression_spec)))
        data = self.frame[["date", "ticker"]].assign(baseline=baseline, candidate=score,
                                                     target=self.targets[1], ends=self.label_ends[1])
        deltas = []
        for fold in folds:
            if fold["horizon"] != 1:
                continue
            block = data.loc[data.date.between(fold["start"], fold["end"])].dropna(subset=["baseline", "candidate"])
            for _, day in block.groupby("date"):
                if len(day) < 10:
                    continue
                picks = [day.sort_values([role, "ticker"], ascending=[False, True]).head(10)
                         for role in ("baseline", "candidate")]
                if any(not sample.ends.le(pd.Timestamp(fold["end"])).all()
                       or not sample.target.ge(-1).all() for sample in picks):
                    continue
                base, variant = (sample.target.mean() for sample in picks)
                deltas.append((variant - base) * (1 - self.config["cost_rate"]))
        return {"paired_sessions": len(deltas), "net_delta": float(np.mean(deltas)) if deltas else None}

    def evaluate(self, entry, direction):
        expression = entry["expression"]
        candidate = _candidate(expression, direction["hypothesis"])
        score = self.score(encode(expression_identity(expression)))
        report = rolling_feedback(self.frame, candidate, direction["fields"], self.targets, self.label_ends,
                                  self.config["folds"], score=score)
        stability = _stability(report)
        for fold in report["folds"]:
            fold["metrics"] = {key: value if np.isfinite(value) else None for key, value in fold["metrics"].items()}
        baseline = [seed for seed in self.seeds[direction["id"]] if seed.candidate_id != candidate.candidate_id]
        baseline.extend(_candidate(expr, "") for _, expr in self.references)
        structure = expression_novelty_report([candidate], baseline)["external_structural_novelty"]
        verdict = {"outcome": "evaluated"}
        if "expected_sign" in direction:
            signed = [direction["expected_sign"] * fold["metrics"]["mean_daily_rank_ic"]
                      for fold in report["folds"] if fold["horizon"] == 1
                      and (fold["metrics"]["coverage"] or 0) >= .9
                      and fold["metrics"]["mean_daily_rank_ic"] is not None]
            if len(signed) < 2:
                verdict = {"outcome": "rejected", "reason": "insufficient_hypothesis_evidence"}
            elif min(signed) <= 0:
                verdict = {"outcome": "rejected", "reason": "hypothesis_sign_mismatch"}
        reward = {}
        if "cost_rate" in self.config:
            reward["development_reward"] = self._net_reward(score, report["folds"], direction)
        return entry | verdict | reward | {"folds": report["folds"], "stability": stability,
                        "structural_distance": float(structure) if np.isfinite(structure) else None}

    def shortlist(self, ledger, *, enforce_capacity=True):
        selected = []
        references = self.references.copy()
        decisions = {}
        rows = sorted((entry for entry in ledger if entry["outcome"] == "evaluated"), key=_quality)
        for entry in rows:
            support = entry["stability"]
            if (support["valid_folds"] < 2 or not support["consistent_direction"]
                    or support["median_rank_ic"] <= 0):
                decisions[entry["slot"]] = {"reason": "weak_or_unstable_training"}
                continue
            if enforce_capacity and len(selected) >= self.config["shortlist_size"]:
                decisions[entry["slot"]] = {"reason": "shortlist_capacity"}
                continue
            identity = expression_identity(entry["expression"])
            score = self.score(encode(identity))
            for ref_id, reference in references:
                stats = _correlation(score, self.score(encode(reference)), self.dates)
                if (stats["sessions"] >= 20 and stats["coverage"] >= 0.90
                        and stats["mean_absolute_rank_correlation"] >= 0.95):
                    decisions[entry["slot"]] = {"reason": "similar_training_output", "reference_id": ref_id, **stats}
                    break
            else:
                selected.append(entry)
                references.append((entry["candidate_id"], identity))
        return selected, decisions


def _checkpoint(db, identifier, entry):
    db.execute("""
        INSERT INTO factor_search_attempts(run_id,slot,payload_json) VALUES(?,?,?)
        ON CONFLICT(run_id,slot) DO UPDATE SET payload_json=excluded.payload_json
    """, (identifier, entry["slot"], encode(entry)))


def _evaluate_attempt(sessions, identifier, entry, direction, seen, scorer):
    try:
        expression = search_expression(entry["expression"], direction)
    except (ValueError, RecursionError) as error:
        return entry | {"outcome": "rejected", "reason": str(error)}
    identity = digest(expression_identity(expression))
    entry = entry | {"expression": expression, "candidate_id": identity, "complexity": complexity(expression)}
    evaluation_key = (identity, direction.get("expected_sign"))
    if identity in seen or evaluation_key in seen:
        return entry | {"outcome": "duplicate", "reason": "canonical_expression_already_seen"}
    seen.add(evaluation_key)
    with sessions._db() as db:
        _checkpoint(db, identifier, entry | {"outcome": "running"})
    try:
        return scorer.evaluate(entry, direction)
    except (ValueError, ArithmeticError) as error:
        return entry | {"outcome": "failed", "reason": str(error)}


def _feedback_schedule(generators, weights):
    # Each active direction gets an exploration slot before bonuses are spent.
    active = dict(generators)
    while active:
        for pass_number in range(max(weights.values())):
            for key in list(active):
                if pass_number >= weights[key]:
                    continue
                proposal = next(active[key], None)
                if proposal is None:
                    del active[key]
                else:
                    yield proposal


def _ucb_schedule(generators, entries):
    active = dict(generators)
    while active:
        counts = Counter(item["direction_id"] for item in entries)
        rewards = Counter()
        for item in entries:
            delta = item.get("development_reward", {}).get("net_delta")
            if delta is not None and item["outcome"] == "evaluated":
                rewards[item["direction_id"]] += min(1., max(-1., delta / .01))

        def priority(key):
            count = counts[key]
            if count < 2:
                return float("inf")
            return rewards[key] / count + sqrt(2 * log(max(2, len(entries))) / count)

        key = max(active, key=priority)
        proposal = next(active[key], None)
        if proposal is None:
            del active[key]
        else:
            yield proposal


def _search(sessions, identifier, manifest, ledger, scorer):
    config = manifest["config"]
    directions = {direction["id"]: direction for direction in config["directions"]}
    known = {digest(reference) for _, reference in scorer.references}
    entries = []
    previous = {key: [] for key in directions}
    for round_number in range(config["expansion_rounds"] + 1):
        remaining = config["budget"] - len(entries)
        if not remaining:
            break
        limit = min(remaining, max(len(directions), ceil(remaining / (config["expansion_rounds"] + 1 - round_number))))
        generators = {}
        for key, direction in directions.items():
            parents = [_candidate(item["expression"], direction["hypothesis"])
                       for item in sorted(previous[key], key=_quality)[:2]]
            generators[key] = _proposals(direction, round_number, parents)
        weights = dict.fromkeys(directions, 1)
        if config.get("scheduler") == "feedback" and entries:
            prior = [entry for entry in entries if entry["round"] == round_number - 1]
            selected, _ = scorer.shortlist(prior, enforce_capacity=False)
            supported = Counter(item["direction_id"] for item in selected)
            attempted = Counter(item["direction_id"] for item in prior)
            for key, count in supported.items():
                weights[key] += ceil(2 * count / attempted[key])
        previous = {key: [] for key in directions}
        schedule = (_ucb_schedule(generators, entries) if config.get("scheduler") == "ucb"
                    else _feedback_schedule(generators, weights))
        for proposed in islice(schedule, limit):
            slot = len(entries) + 1
            attempt = proposed | {"slot": slot}
            if config.get("scheduler") == "feedback":
                attempt["direction_weight"] = weights[proposed["direction_id"]]
            if slot <= len(ledger):
                attempt = ledger[slot - 1]
                # Persisted outcomes can contain canonical expressions, but their
                # scheduling identity and parent chain must remain reproducible.
                if (attempt["slot"] != slot
                        or any(attempt[key] != proposed[key] for key in ("direction_id", "round", "action", "parent_ids"))
                        or expression_identity(attempt["expression"]) != expression_identity(proposed["expression"])):
                    raise ValueError("Search checkpoint does not match the frozen schedule")
                if "candidate_id" in attempt:
                    known.add((attempt["candidate_id"], directions[attempt["direction_id"]].get("expected_sign")))
            else:
                with sessions._db() as db:
                    _checkpoint(db, identifier, attempt | {"outcome": "running"})
                attempt = _evaluate_attempt(sessions, identifier, attempt, directions[attempt["direction_id"]], known, scorer)
                with sessions._db() as db:
                    _checkpoint(db, identifier, attempt)
            entries.append(attempt)
            if attempt["outcome"] == "evaluated":
                previous[attempt["direction_id"]].append(attempt)
    if len(entries) < len(ledger):
        raise ValueError("Search checkpoint extends beyond the frozen schedule")
    return entries


def _report(identifier, manifest, ledger, scorer):
    selected, decisions = scorer.shortlist(ledger)
    shortlist = [{"id": entry["candidate_id"], "expression": entry["expression"],
                  "direction_id": entry["direction_id"], "stability": entry["stability"]}
                 for entry in selected]
    selected_slots = {entry["slot"] for entry in selected}
    development_attempts = []
    direction_summary = {item["id"]: Counter() for item in manifest["config"]["directions"]}
    for entry in ledger:
        slot = entry["slot"]
        outcome = entry["outcome"]
        if outcome == "evaluated":
            outcome = "advanced" if slot in selected_slots else "rejected"
        development_attempts.append({"id": f"{identifier}:{slot}", "outcome": outcome})
        summary = direction_summary[entry["direction_id"]]
        summary["attempts"] += 1
        summary[outcome] += 1
        reason = entry.get("reason") or decisions.get(slot, {}).get("reason")
        if reason:
            summary[reason] += 1
        if outcome == "rejected" and "folds" in entry:
            summary.update({f"fold_{reason}" for fold in entry["folds"] for reason in fold["failure_reasons"]})
    return {"search_id": identifier, "evidence_purpose": "training_only_research_not_admission",
            "attempts_sha256": digest(ledger), "attempted": len(ledger), "shortlist": shortlist,
            "directions": dict(direction_summary), "shortlist_decisions": {str(key): item for key, item in decisions.items()},
            "pool_candidates": [{"id": item["id"], "expression": item["expression"]} for item in shortlist],
            "development_attempts": development_attempts}


def _mark_interrupted(db, identifier):
    for entry in attempts(db, identifier):
        if entry["outcome"] == "running":
            _checkpoint(db, identifier, entry | {"outcome": "interrupted", "reason": "execution_interrupted"})
    db.execute("UPDATE factor_search_runs SET status='interrupted' WHERE id=? AND status='running'", (identifier,))


def run_search(sessions, identifier):
    require_authoritative_store(sessions.root)
    with sessions._db() as db:
        row, manifest = read_search(db, identifier)
    if row["status"] == "completed":
        return show_search(sessions, identifier, full=True)
    directory = sessions.root / "factor-search" / identifier
    directory.mkdir(parents=True, exist_ok=True)
    scope = manifest["scope"]
    with lock_run(directory):
        with sessions._db() as db:
            row, _ = read_search(db, identifier)
        if row["status"] == "completed":
            return show_search(sessions, identifier, full=True)
        if code_version_snapshot(exclude_paths=(sessions.root,)) != manifest["code_version"]:
            raise ValueError("Factor search code changed since registration")
        with sessions._db() as db:
            db.execute("BEGIN IMMEDIATE")
            search_window(db, scope)
            _mark_interrupted(db, identifier)
            ledger = attempts(db, identifier)
            db.execute("UPDATE factor_search_runs SET status='running',started_at=COALESCE(started_at,?) WHERE id=?",
                       (utc_now(), identifier))
        try:
            for item in scope["inputs"].values():
                assert_development_evidence(None, Path(item["path"]))
            verify_scope_snapshot(scope)
            scorer = _Scorer(manifest)
            ledger = _search(sessions, identifier, manifest, ledger, scorer)
            report = _report(identifier, manifest, ledger, scorer)
            verify_scope_snapshot(scope)
            if code_version_snapshot(exclude_paths=(sessions.root,)) != manifest["code_version"]:
                raise ValueError("Factor search code changed during execution")
            with sessions._db() as db:
                db.execute("BEGIN IMMEDIATE")
                search_window(db, scope)
                db.execute("UPDATE factor_search_runs SET status='completed',report_json=?,report_sha256=? WHERE id=?",
                           (encode(report), digest(report), identifier))
        except (Exception, KeyboardInterrupt):
            with sessions._db() as db:
                _mark_interrupted(db, identifier)
            raise
    return show_search(sessions, identifier, full=True)
