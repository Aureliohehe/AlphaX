"""Compare proposal policies on identical training budgets and a frozen OOS window."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd

from alphax.bench_agents import MODEL_ARMS, OFFLINE, Proposer, identity, validate
from alphax.checkpoint import publish_json
from alphax.confirmation_windows import assert_unexposed, pending_confirmation, reserved_confirmation
from alphax.factor_dsl import canonical_expression, evaluate_expression, expression_features
from alphax.holdout_firewall import assert_development_evidence, assert_development_window, require_authoritative_store
from alphax.ledger import ExperimentSpec, attempt, encode, file_hash, show, source_version
from alphax.research_session import ResearchSessions
from alphax.statistical_validation import holm, paired_hac
from factor_pool_optimizer import _native_execution
from local_factor_search import _correlation
from research_pair import _compare, _read_panel, _verify_inputs, prepare_scope
from sample_coverage import coverage_failure, population
from temporal import calendar_audit, label_end_dates, purged_mask, read_calendar, session_date


DEFAULTS = {"arms": list(OFFLINE), "budget": 8, "freeze_k": 2, "seed": 42,
            "min_coverage": .8, "max_coverage_loss": .05, "min_sessions": 10,
            "min_delta": .01, "duplicate_threshold": .98, "alpha": .05, "hac_lags": 2, "evidence_runs": [],
            "portfolio_top_k": 5, "cost_rate": .0001}


def protocol(config, scope, calendar):
    required = {"scope", "fields", "baseline", "oos"}
    if not required <= config.keys() or config.keys() - required - DEFAULTS.keys() - {"model"}:
        raise ValueError("Invalid ResearchBench configuration keys")
    settings = DEFAULTS | {k: v for k, v in config.items() if k != "scope"}
    arms, fields = settings["arms"], settings["fields"]
    for items, choices in ((arms, OFFLINE + MODEL_ARMS), (fields, scope["features"])):
        if (not isinstance(items, list) or not items or any(x not in choices for x in items)
                or len(items) != len(set(items))):
            raise ValueError("Arms and fields must be distinct and approved")
    if len(arms) < 2:
        raise ValueError("At least two arms are required")
    if set(arms) & set(MODEL_ARMS):
        if not isinstance(settings.get("model"), str) or not settings["model"].strip():
            raise ValueError("Model arms require an explicit model")
    for key, low, high in (("budget", 1, 256), ("freeze_k", 1, settings["budget"]), ("seed", 0, 2**32-1),
                           ("hac_lags", 0, 60), ("min_sessions", 8, 100000), ("portfolio_top_k", 1, 500)):
        if type(settings[key]) is not int or not low <= settings[key] <= high:
            raise ValueError(f"Invalid {key}")
    for key in ("min_coverage", "max_coverage_loss", "min_delta", "duplicate_threshold", "alpha"):
        x = settings[key]
        if type(x) not in (int, float) or not 0 <= x <= 1 or (not x and key not in ("min_delta", "max_coverage_loss")):
            raise ValueError(f"Invalid {key}")
    if type(settings["cost_rate"]) not in (float, int) or not 0 <= settings["cost_rate"] <= .05:
        raise ValueError("Invalid per-leg cost rate")
    if settings["alpha"] >= 1 or settings["min_sessions"] < 2 * (settings["hac_lags"] + 1):
        raise ValueError("Invalid significance level or too few sessions for HAC")
    ids = settings["evidence_runs"]
    if not isinstance(ids, list) or len(ids) > 32 or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("Supply at most 32 unique evidence run IDs")
    settings["train"] = scope["windows"]["train"]
    if not isinstance(settings["oos"], list) or len(settings["oos"]) != 2:
        raise ValueError("Expected an OOS date range")
    settings["oos"] = [session_date(day).date().isoformat() for day in settings["oos"]]
    if scope["as_of"] != settings["train"][1] or settings["oos"][0] <= scope["as_of"]:
        raise ValueError("Require train_end = as_of < OOS start")
    for start, end in (settings["train"], settings["oos"]):
        if (pd.Timestamp(start) not in calendar or pd.Timestamp(end) not in calendar
                or sum((calendar >= start) & (calendar <= end)) <= settings["min_sessions"]):
            raise ValueError("Window must include enough calendar sessions for matured labels")
    settings["baseline"] = canonical_expression(settings["baseline"], scope["features"] + ["return_1d"])
    return settings


def reserve(sessions, scope, settings, run_id, phase):
    start, end = settings[phase]
    key = {"market": scope["market"], "universe": scope["universe"],
           "panel_sha256": scope["inputs"]["panel"]["sha256"]}
    with sessions._db() as db:
        db.execute("BEGIN IMMEDIATE")
        assert_development_window(db, start, end, **key)
        if pending_confirmation(db, key, start, end):
            raise ValueError("Benchmark overlaps a pending confirmation")
        lo, hi = settings["oos"]
        assert_development_window(db, lo, hi, **key)
        if reserved_confirmation(db, key, lo, hi):
            raise ValueError("Benchmark OOS overlaps an existing reservation")
        assert_unexposed(db, key, lo, hi)
        db.execute("""INSERT INTO bench_windows(id,market,universe,panel_sha256,window_start,window_end)
                      VALUES(?,?,?,?,?,?)""", (run_id + "/" + phase, key["market"], key["universe"],
                                                key["panel_sha256"], start, end))


class Window:
    def __init__(self, scope, settings, calendar, phase):
        start, end = settings[phase]
        leaves = [{"op": "feature", "feature": name} for name in settings["fields"]]
        frame = _read_panel(scope["inputs"], leaves + [settings["baseline"]], end)
        self.frame, self.settings = frame, settings
        if not calendar_audit(frame.date, calendar, start, end)["matches_reference"]:
            raise ValueError("Incomplete benchmark calendar")
        self.days = calendar[(calendar >= start) & (calendar <= end)].strftime("%Y-%m-%d")
        self.ends = label_end_dates(frame, 1, require_explicit=True, calendar=calendar)
        self.eligible = purged_mask(frame.date, self.ends, start, end, end)
        self.masks = population(frame, calendar, start, end, 1)
        self.control = self.score(settings["baseline"])
        scheduled = frame.date.map(pd.Series(calendar, index=calendar).shift(-1))
        self.eligible &= self.ends.eq(scheduled)
        self.target = frame.target_open_close.replace([np.inf, -np.inf], np.nan).where(
            self.eligible & frame.target_open_close.ge(-1))

    def score(self, expr):
        return evaluate_expression(expr, self.frame, self.frame.date).replace([np.inf, -np.inf], np.nan)

    def net_returns(self, scores):
        # Choose each portfolio on its own observable scores before reading labels.
        legs = {name: _native_execution(self.frame, score, self.target, self.masks[1], self.settings)
                for name, score in (("baseline", self.control), ("candidate", scores))}
        unresolved = any(item["unresolved"] for item in legs.values())
        deltas = {}
        for scenario in ("standard", "double"):
            deltas[scenario] = None
            if not unresolved:
                deltas[scenario] = float(np.mean([
                    row[scenario] - legs["baseline"]["daily"][date][scenario]
                    for date, row in legs["candidate"]["daily"].items()]))
        return {"portfolios": legs, "mean_daily_net_delta": deltas}

    def measure(self, scores):
        metrics = _compare(self.frame.date, self.frame.ticker, {"control": self.control, "variant": scores},
                           self.target, self.eligible, self.ends, session_index=self.days,
                           frame=self.frame, masks=self.masks)
        policy = self.settings
        stats = paired_hac(metrics.pop("daily_rank_ic_delta"), policy["hac_lags"], policy["min_delta"])
        reason = coverage_failure(policy, metrics["population"])
        if stats["observations"] < policy["min_sessions"]:
            reason = "insufficient_paired_sessions"
        return metrics | {"statistics": stats, "gate_failure": reason}


def prior_evidence(scope, settings):
    """Only import pinned 1d training comparisons, never arbitrary narrative or OOS metrics."""
    history = []
    for identifier in settings["evidence_runs"]:
        run = show(identifier, verify=True)
        spec = run["definition"]
        policy = spec["evaluation_protocol"]
        pair = spec["factor_expression"]
        if (run["kind"] != "paired_evaluation" or run["status"] != "completed"
                or not run["artifacts"] or any(a["integrity"] != "ok" for a in run["artifacts"])
                or spec["dataset_snapshot"] != {k: v["sha256"] for k, v in scope["inputs"].items()}
                or spec["universe"] != [scope["market"], scope["universe"]]
                or any(policy[k] != scope[k] for k in ("as_of", "windows", "evaluation_policy_version", "label_mode"))
                or pair["control"] != settings["baseline"]):
            raise ValueError("Incompatible historical evidence")
        block = next((e["metrics"] for e in run["evidence"] if e["metric_scope"] == "1d"), None)
        if (not block or block["target"] != "target_open_close" or coverage_failure(settings, block["population"])
                or block["sample"]["paired_sessions"] < settings["min_sessions"]
                or block["variant_minus_control"]["rank_ic"] is None):
            raise ValueError("Insufficient historical evidence")
        history.append({"id": identifier, "expression": canonical_expression(pair["variant"], settings["fields"]),
                        "expected_sign": 1, "delta": block["variant_minus_control"]["rank_ic"]})
    return history


def evidence_use(proposal, history, expr, arm):
    if arm not in ("memory", "knowledge", "hybrid", "genetic") or not history:
        return None
    citations = proposal.get("evidence_ids")
    visible = history if arm == "knowledge" or arm == "genetic" else history[-8:]
    known = {p["id"]: p for p in visible}
    if (not isinstance(citations, list) or not citations
            or not all(isinstance(i, str) and i in known for i in citations)):
        return False
    return all(bool(set(expression_features(expr)) & set(expression_features(known[i]["expression"])))
               for i in citations)


def develop(arm, settings, window, stream, request, prior):
    agent = Proposer(arm, settings) if request is None else Proposer(arm, settings, request)
    history = list(prior) if arm in ("knowledge", "memory", "hybrid") else []
    records, outputs = [], {}
    seen = {identity(settings["baseline"]): "baseline"}
    mask = window.masks[0]
    dates = window.frame.date[mask]
    outputs["baseline"] = window.control[mask]
    for source in prior:
        seen[identity(source["expression"])] = source["id"]
        outputs[source["id"]] = window.score(source["expression"])[mask]
    for i in range(settings["budget"]):
        row = {"arm": arm, "id": f"{arm}-{i+1}", "generator": arm, "model_calls": 0,
               "valid": False, "status": "started", "evidence_available": bool(history) and arm in ("memory", "knowledge", "hybrid")}
        stream.write(encode(row) + "\n")
        stream.flush()
        try:
            item = agent.propose(i, history, row)
            row["proposal"] = item
            expr = validate(item, settings["fields"])
            row.update(valid=True, expression=expr, expected_sign=item["expected_sign"])
            key = identity(expr)
            if key in seen:
                row.update(status="duplicate", duplicate_of=seen[key], match="ast")
                continue
            seen[key] = row["id"]
            scores = window.score(expr) * row["expected_sign"]
            for previous, other in outputs.items():
                corr = _correlation(scores[mask], other, dates)
                if (corr["sessions"] >= settings["min_sessions"] and corr["coverage"] >= settings["min_coverage"]
                        and corr["mean_absolute_rank_correlation"] >= settings["duplicate_threshold"]):
                    row.update(status="duplicate", duplicate_of=previous, match="output", similarity=corr)
                    break
            if row["status"] == "duplicate":
                continue
            outputs[row["id"]] = scores[mask]
            metrics = window.measure(scores)
            status = "insufficient" if metrics["gate_failure"] else "evaluated"
            row.update(development=metrics, status=status, delta=metrics["statistics"]["mean"])
            row["evidence_used"] = evidence_use(item, history, expr, "genetic" if row["generator"] == "genetic" else arm)
            if metrics["gate_failure"] is None:
                if row["evidence_used"]:
                    parent = max(p["delta"] for p in history if p["id"] in item["evidence_ids"])
                    row["refinement_delta"] = row["delta"] - parent
                history.append({k: row[k] for k in ("id", "expression", "expected_sign", "delta")})
        except (Exception, SystemExit) as exc:
            row.update(status="failed", error_type=type(exc).__name__)
            if isinstance(exc, ValueError) and "proposal" in row:
                row["reason"] = str(exc)[:240]
        finally:
            if row["status"] == "started":
                row["status"] = "interrupted"
            records.append(row)
            stream.write(encode(row) + "\n")
            stream.flush()
    eligible = [r for r in records if r["status"] == "evaluated" and not r["development"]["gate_failure"]
                and r["delta"] > settings["min_delta"] and r["development"]["variant"]["rank_ic"] > 0]
    winners = sorted(eligible, key=lambda r: -r["delta"])[:settings["freeze_k"]]
    return records, [{k: r[k] for k in ("arm", "id", "expression", "expected_sign")} for r in winners]


def confirm(frozen, window, settings):
    results = []
    for candidate in frozen:
        try:
            scores = window.score(candidate["expression"]) * candidate["expected_sign"]
            metrics = window.measure(scores)
            results.append(candidate | {"status": "evaluated", "metrics": metrics,
                                        "execution": window.net_returns(scores)})
        except Exception as exc:
            results.append(candidate | {"status": "failed", "error_type": type(exc).__name__})
    adjusted = holm([r.get("metrics", {}).get("statistics", {}).get("p_value") for r in results])
    for result, p in zip(results, adjusted):
        metrics = result.get("metrics", {})
        result.update(adjusted_p=p, survived=bool(
            metrics and not metrics["gate_failure"] and metrics["variant"]["rank_ic"] > 0
            and metrics["statistics"]["mean"] > settings["min_delta"] and p <= settings["alpha"]))
    return results


def summarize(records, confirmations):
    count = len(records)
    statuses = Counter(r["status"] for r in records)
    survived = sum(r["survived"] for r in confirmations)
    opportunities = sum(r["evidence_available"] for r in records)
    used = sum(r.get("evidence_used") is True for r in records)
    deltas = [r["metrics"]["statistics"]["mean"] for r in confirmations
              if "metrics" in r and not r["metrics"]["gate_failure"]]
    net = {}
    for cost in ("standard", "double"):
        values = [r["execution"]["mean_daily_net_delta"][cost] for r in confirmations
                  if "metrics" in r and not r["metrics"]["gate_failure"]]
        available = [v for v in values if v is not None]
        net[cost] = {"mean_daily_delta": float(np.mean(available)) if available else None,
                     "count": len(available), "missing": len(confirmations) - len(available)}
    successful_ids = {r["id"] for r in confirmations if r["survived"]}
    first = next((i for i, item in enumerate(records, 1) if item["id"] in successful_ids), None)
    return {"budget": count, "net_increment": net, "first_survivor_slot": first, "model_calls": sum(r["model_calls"] for r in records),
            "status_counts": dict(statuses), "frozen": len(confirmations), "survived": survived,
            "valid_hypotheses": sum(r["valid"] for r in records),
            "hypothesis_validity": sum(r["valid"] for r in records) / count,
            "experiment_success_rate": statuses["evaluated"] / count,
            "duplicate_rate": statuses["duplicate"] / count,
            "evidence_opportunities": opportunities, "linked_refinements": used,
            "evidence_utilization": used / opportunities if opportunities else None,
            "improved_refinements": sum(r.get("refinement_delta", 0) > 0 for r in records),
            "discovery_efficiency": survived / count,
            "oos_survival_rate": survived / len(confirmations) if confirmations else None,
            "incremental_value": float(np.mean(deltas)) if deltas else None,
            "incremental_value_count": len(deltas), "missing_deltas": len(confirmations) - len(deltas)}


def run(config, directory, store, output, *, live=False, request=None):
    require_authoritative_store(store)
    sessions = ResearchSessions(store)
    scope = prepare_scope(config["scope"], directory)
    for item in scope["inputs"].values():
        assert_development_evidence(None, Path(item["path"]))
    calendar = read_calendar(Path(scope["inputs"]["calendar"]["path"]))
    policy = protocol(config, scope, calendar)
    if set(policy["arms"]) & set(MODEL_ARMS) and not live and request is None:
        raise ValueError("Model arms require --live-llm")
    spec = ExperimentSpec({k: v["sha256"] for k, v in scope["inputs"].items()},
                          {"kind": "research_bench", "version": 1, **policy},
                          [scope["market"], scope["universe"]], policy["baseline"],
                          {"model": policy.get("model"), "injected": request is not None},
                          {"target": "target_open_close", "horizon": "1d", "portfolio_top_k": policy["portfolio_top_k"],
                           "cost_rate": policy["cost_rate"]}, source_version(), policy["seed"])
    output.mkdir(parents=True, exist_ok=False)
    with attempt(spec, {"output": str(output.resolve())}) as run_record:
        manifest = {"fingerprint": spec.fingerprint, "run_id": run_record.id, "spec": json.loads(spec.definition)}
        publish_json(output / "protocol.json", manifest)
        run_record.artifacts([output / "protocol.json"])
        prior = prior_evidence(scope, policy)
        reserve(sessions, scope, policy, run_record.id, "train")
        development = Window(scope, policy, calendar, "train")
        roster, records = [], {}
        publish_json(output / "prior.json", prior)
        run_record.artifacts([output / "prior.json"])
        path = output / "attempts.jsonl"
        try:
            with path.open("x", encoding="utf-8") as stream:
                for arm in policy["arms"]:
                    records[arm], chosen = develop(arm, policy, development, stream, request, prior)
                    roster.extend(chosen)
        finally:
            if path.exists():
                run_record.artifacts([path])
        frozen = output / "frozen.json"
        publish_json(frozen, {"fingerprint": spec.fingerprint, "attempts_sha256": file_hash(path), "candidates": roster})
        frozen_hash = file_hash(frozen)
        del development
        run_record.artifacts([frozen])
        _verify_inputs(scope["inputs"])
        results = []
        if json.loads((output / "protocol.json").read_text()) != manifest:
            raise ValueError("Frozen protocol changed before OOS")
        if roster:
            reserve(sessions, scope, policy, run_record.id, "oos")
            results = confirm(roster, Window(scope, policy, calendar, "oos"), policy)
        _verify_inputs(scope["inputs"])
        if (file_hash(frozen) != frozen_hash or file_hash(path) != json.loads(frozen.read_text())["attempts_sha256"]
                or json.loads((output / "protocol.json").read_text()) != manifest or source_version() != spec.code_version):
            raise ValueError("ResearchBench inputs or frozen protocol changed during evaluation")
        summary = {}
        for arm in policy["arms"]:
            confirmed = [r for r in results if r["arm"] == arm]
            metrics = summarize(records[arm], confirmed)
            summary[arm] = metrics
            for row in records[arm]:
                sample = row.get("development", {}).get("sample", {"slot": row["id"]})
                evidence = run_record.evidence("train/" + row["id"], sample, policy["baseline"],
                                              {k: v for k, v in row.items() if k not in ("development", "proposal")})
                selected = any(candidate["id"] == row["id"] for candidate in confirmed)
                run_record.decide(evidence, "frozen" if selected else "not_frozen",
                                  row["status"] if row["status"] != "evaluated" else "Development gate and top K")
            run_record.evidence(arm, {"attempts": policy["budget"], "frozen": len(confirmed),
                                      "oos": policy["oos"]}, policy["baseline"], metrics)
        for result in results:
            metrics = result.get("metrics")
            population_info = metrics["population"] if metrics else {"oos": policy["oos"], "status": "failed"}
            evidence = run_record.evidence("oos/" + result["id"], population_info, policy["baseline"], result)
            run_record.decide(evidence, "survived" if result["survived"] else "not_survived",
                              "ResearchBench OOS coverage, direction and Holm-adjusted HAC test")
        report = {"run_id": run_record.id, "fingerprint": spec.fingerprint, "frozen_sha256": frozen_hash,
                  "family_size": len(results), "arms": summary, "oos": results}
        publish_json(output / "report.json", report)
        run_record.artifacts([output / "report.json"])
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--live-llm", action="store_true", help="Allow requests to the configured model provider")
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    report = run(config, args.config.parent, args.store, args.output_dir, live=args.live_llm)
    print(json.dumps(report["arms"], indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
