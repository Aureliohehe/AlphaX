"""Read research workflow evidence from the workbench and curated local archives."""

import re

import backtest_lab
import research


ARCHIVES = {
    "paired": ("低波动平滑因子研究", "沪深 300 · 周频配对研究", "replay_summary.json"),
    "search": ("美股因子反馈搜索", "美股 · 多轮训练诊断", "analysis.json"),
    "mechanism": ("沪深 300 机制优先搜索", "沪深 300 · 经济机制与多周期诊断", "frequency_counts.json"),
    "holdout": ("四因子组合独立检验", "沪深 300 · 冻结组合与成本压力测试", "summary.json"),
}


def archived_task(key, directory, sources):
    title, category, filename = ARCHIVES[key]
    evidence = research.read_json(directory / filename, None)
    if not evidence:
        return None
    decision = None
    if key == "paired":
        decision = research.read_json(directory.parent / sources["followup"] / "decision.json", None)
        if decision and decision.get("candidate") != "low_vol60_tsmean_120":
            decision = None
    status = research.read_json(directory / "status.json", {})
    if key == "holdout" and status.get("status") != "completed_research_holdout":
        return None
    outcome = {"paired": "冻结复核未归档", "search": "训练与准入诊断已归档",
               "mechanism": "历史研究池已归档", "holdout": "独立验证已归档"}[key]
    if decision:
        outcome = ("样本外验证未通过" if decision.get("status") == "rejected_on_frozen_evaluation"
                   else "样本外决定已归档")
    return ({"id": key, "title": title, "category": category, "kind": key, "status": "archived",
             "outcome": outcome, "source": directory.name, "date": status.get("completed_at")},
            evidence, decision)


def local_miner(root):
    saved = research.miner_study(root)
    job = research.miner_job_archive(root)
    if saved is None and job is None:
        return None
    saved, job = saved or {}, job or {}
    brief = saved.get("brief") or ""
    title = " ".join(brief.split())
    return ({"id": root.name, "title": title[:85] + ("…" if len(title) > 85 else "") or f"因子研究 {root.name}",
             "category": "因子研究", "kind": "miner", "status": job.get("status", "interrupted"),
             "started": job.get("started"), "finished": job.get("finished"),
             "progress": job.get("miner_progress"), "hypothesis": brief}, saved)


def local_backtest(root, row):
    saved = backtest_lab.study(root) or {}
    return ({"id": root.name, "title": row["name"], "category": "固定候选策略回测",
             "kind": "backtest", "status": row["status"], "started": row["started"], "finished": row["finished"],
             "library": (saved.get("source") or {}).get("id")}, saved)


def index(runs, sources):
    entries = []
    roots = {path.parent for filename in ("miner-study.json", "miner-status.json") for path in research.OUTPUTS.glob(f"*/{filename}")}
    for root in roots:
        if re.fullmatch("[0-9a-f]{12}", root.name) and (record := local_miner(root)):
            public, _ = record
            entries.append(public)
    for row in backtest_lab.history():
        if re.fullmatch("[0-9a-f]{12}", row["id"]):
            public, _ = local_backtest(research.OUTPUTS / row["id"], row)
            entries.append(public)
    entries.sort(key=lambda entry: (entry["started"] or entry["finished"] or 0, entry["id"]), reverse=True)
    for key in ARCHIVES:
        record = archived_task(key, runs / sources[key], sources)
        if record:
            entries.append(record[0])
    return entries


def miner_evidence(directory, analysis=None):
    report = research.read_json(directory / "search_feedback.json", {})
    search = {row["candidate_id"]: row for row in report.get("candidates", []) if isinstance(row.get("candidate_id"), str)}
    measures = {row["candidate_id"]: row for row in research.rows(directory / "candidate_metrics.json")
                if isinstance(row.get("candidate_id"), str)}
    analysis = analysis or {}
    round_evidence = {row["round"]: row for row in analysis.get("rounds", [])}
    rounds = [{**row, **round_evidence.get(row["round"], {})}
              for row in report.get("rounds", analysis.get("rounds", []))]
    candidates = []
    for definition, display in research.factor_rows(directory):
        uid = display["id"]
        evaluated = measures.get(uid, {})
        trace = search.get(uid, {})
        candidates.append({**display,
                           "parent": trace.get("control_id") or definition.get("control_id"),
                           "round": trace.get("round"), "iteration_note": definition.get("iteration_note"),
                           "failures": evaluated.get("gate_failures", {}), "gates": evaluated.get("gate_results", {}),
                           "evaluated": uid in measures or display["grade"] != "unknown"})
    return {"candidates": candidates, "rounds": rounds, "library": research.library_id(directory) if candidates else None,
            "windows": research.read_json(directory / "temporal_audit.json", {}).get("windows", {})}


def paired_evidence(directory, replay, decision):
    feedback = research.read_json(directory / "miner/weekly_llm_feedback.json", {})
    proposals = {row["candidate_id"]: row for rows in feedback.get("by_control", {}).values() for row in rows}
    proposals.update({row["candidate_id"]: row for row in research.rows(directory / "miner/candidates.json")})
    candidates, rounds = {}, []
    for key, label in (("prior", "初始候选回放"), ("feedback", "反馈后候选回放")):
        archived = replay.get("rounds", {}).get(key)
        if not archived:
            continue
        variants = archived.get("variants", [])
        for variant in variants:
            uid = variant["id"]
            definition = proposals.get(uid, {})
            tested = bool(decision and uid == decision["candidate"])
            candidates[uid] = {
                "id": uid, "expression": variant.get("expression"), "hypothesis": definition.get("hypothesis"),
                "parent": variant.get("control"), "round": label, "evaluated": True,
                "grade": "replay_pass" if variant.get("qualifies_in_replay") else "unadmitted",
                "gates": {f"cost_{cost}_{check}": value for cost, checks in
                          variant.get("robustness", {}).get("checks", {}).items() for check, value in checks.items()},
                "iteration_note": definition.get("iteration_note"),
                "independent": decision.get("status") if tested else None,
            }
        rounds.append({"round": label, "evaluated": len(variants), "generator": archived.get("generator"),
                       "as_of": archived.get("miner_as_of"),
                       "historical_pass": sum(bool(row.get("qualifies_in_replay")) for row in variants)})
    return {"candidates": list(candidates.values()), "rounds": rounds,
            "windows": {"train": replay.get("training_window"), "historical": replay.get("window"),
                        "feedback": feedback.get("validation_window"),
                        "independent": (decision or {}).get("evaluation_window_consumed")},
            "decision": decision, "experiment": "increment", "funnel_kind": "replay",
            "artifacts": ["replay_summary.json", "miner/weekly_llm_feedback.json"]}


def detail(uid, runs, sources):
    if uid in ARCHIVES:
        directory = runs / sources[uid]
        record = archived_task(uid, directory, sources)
        if not record:
            return None
        task, evidence, decision = record
        if uid == "paired":
            return {"task": task, **paired_evidence(directory, evidence, decision)}
        if uid == "holdout":
            standard = next((trial for trial in evidence.get("trials", []) if trial.get("cost_multiplier") == 1), {})
            return {"task": task, "experiment": "holdout", "independent_sessions": standard.get("trading_days"),
                    "windows": {"independent": [standard.get(key) for key in ("start", "end")]},
                    "formally_admitted": evidence.get("formal_strategy_admitted")}
        result = {"task": task, **miner_evidence(directory / "miner", evidence if uid == "search" else None),
                  "artifacts": [ARCHIVES[uid][2], "miner/search_feedback.json", "miner/candidate_metrics.json"]}
        if uid == "mechanism":
            pool = evidence.get("all", {}).get("candidates_by_horizon", {})
            result["research_pool"] = {horizon: [item["candidate_id"] for item in items]
                                       for horizon, items in pool.items()}
        return result
    if not re.fullmatch("[0-9a-f]{12}", uid):
        return None
    root = research.OUTPUTS / uid
    backtests = backtest_lab.history()
    if record := local_miner(root):
        task, saved = record
        plan = saved.get("plan", {})
        result = {"task": task, "plan": plan, "windows": {key: plan.get(key) for key in ("train", "validation")}}
        if task["status"] == "passed":
            evidence = miner_evidence(root / "miner")
            source = evidence["library"]
            result.update(evidence)
            result["related"] = []
            if source:
                for row in backtests:
                    study = backtest_lab.study(research.OUTPUTS / row["id"]) or {}
                    if (study.get("source") or {}).get("id") == source:
                        result["related"].append(row)
        return result
    row = next((row for row in backtests if row["id"] == uid), None)
    if row:
        task, saved = local_backtest(root, row)
        controls = saved.get("controls", {})
        window = [controls.get(key) for key in ("holdout_start", "holdout_end")]
        return {"task": task, "provenance": saved.get("provenance"), "library": task["library"],
                "windows": {"backtest": window}, "factor_source": saved.get("source")}
    return None
