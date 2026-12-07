"""Prepare named fixed-candidate runs and read their local research artifacts."""
from dataclasses import asdict
from datetime import date
import csv
import hashlib
import json
import math
import sys
from collections import deque

import research

# The Trader CLI and its shared data contract live in separate script directories.
sys.path.append(str(research.AC))

RUN_OPTIONS = (*research.DATE_KEYS, "admission_sessions", "min_train_sessions",
               "maintenance_days", "warmup_sessions", "cost_rate", "configs")
CAPITAL = {"initial_cash": 1_000_000.0, "annual_risk_free_rate": .0381}


def source_windows(directory):
    registry = research.read_json(directory / "registry.json", {})
    if not isinstance(registry, dict):
        return []
    audit = registry.get("temporal_audit", {})
    windows = registry.get("selection", {}).get("windows", {}) or audit.get("windows", {})
    result = []
    for key in ("train", "validation", "backtest"):
        span = windows.get(key)
        if not isinstance(span, (tuple, list)) or len(span) != 2:
            continue
        if key == "backtest" and audit.get("segments") and not any(
            items.get(key, {}).get("eligible_rows") for items in audit["segments"].values()
        ):
            continue
        try:
            start, end = (date.fromisoformat(value).isoformat() for value in span)
        except (TypeError, ValueError):
            continue
        if start <= end:
            result.append({"kind": key, "start": start, "end": end})
    return result


def independence(values, windows):
    overlaps = [span for span in windows if span["start"] <= values["holdout_end"] and span["end"] >= values["holdout_start"]]
    later = [span for span in windows if span["start"] > values["holdout_end"]]
    return {"status": "overlap" if overlaps or later else "unverified", "windows": windows,
            "overlaps": overlaps, "later": later}


def prepare(payload, output, settings):
    controls = payload.get("controls", {})
    if not isinstance(controls, dict) or set(controls) - set(RUN_OPTIONS) - CAPITAL.keys():
        raise ValueError("回测参数无效。")
    values = research.valid_settings(settings | {key: value for key, value in controls.items() if key in RUN_OPTIONS})
    capital = CAPITAL | {key: controls[key] for key in CAPITAL if key in controls}
    for key, value in capital.items():
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("资金和无风险利率必须是有限数字。")
    if capital["initial_cash"] <= 0 or capital["annual_risk_free_rate"] <= -1:
        raise ValueError("初始资金须为正数，年化无风险利率须大于 −100%。")

    # Use the same strategy validator as the pipeline.
    from trader_lite import parse_configs

    configs = [asdict(config) for config in parse_configs(values["configs"])]
    library, grade, ids = (payload.get("library"), payload.get("grade", ""), payload.get("factor_ids"))
    if not isinstance(library, str) or not isinstance(grade, str) or grade not in ("", *research.GRADES):
        raise ValueError("请选择有效的因子库和筛选方式。")
    requested = None
    if ids is not None:
        if not isinstance(ids, list) or not ids or any(not isinstance(item, str) or not item for item in ids):
            raise ValueError("请选择至少一个有效候选因子。")
        requested = set(ids)
        if len(requested) != len(ids):
            raise ValueError("因子选择包含重复项。")
    match = next(((name, factors, path) for uid, name, factors, path in research.libraries(settings) if uid == library), None)
    if match is None:
        raise ValueError("所选因子库已经不可用。")
    path_name, factors, directory = match
    chosen = [(candidate, display) for candidate, display in factors if
              (not grade or display["grade"] == grade) and (requested is None or display["id"] in requested)]
    if not chosen or (requested is not None and requested != {display["id"] for _, display in chosen}):
        raise ValueError("所选因子已变化，请重新读取因子库。")
    name = payload.get("name", "策略回测")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
        raise ValueError("策略名称应为 1–80 个可显示字符。")
    panel, calendar = research.local_path(values["panel"]), research.local_path(values["calendar"])
    if not panel.is_file() or not calendar.is_file():
        raise ValueError("未找到特征面板或交易日历，请检查数据设置。")
    output.mkdir(parents=True, exist_ok=False)
    candidate_file = output / "fixed-candidates.json"
    candidate_file.write_text(json.dumps([candidate for candidate, _ in chosen], ensure_ascii=False, allow_nan=True), encoding="utf-8")
    source = {"name": path_name, "grade": grade, "count": len(chosen), "id": library, "factor_ids": [display["id"] for _, display in chosen]}
    (output / "factor-source.json").write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    settings_used = {key: values[key] for key in RUN_OPTIONS} | capital
    study = {"name": name.strip(), "controls": settings_used, "source": source, "configs": configs,
             "data": {"panel": values["panel"], "calendar": values["calendar"]},
             "provenance": independence(values, source_windows(directory)),
             "candidate_version": hashlib.sha256(candidate_file.read_bytes()).hexdigest()}
    (output / "backtest-study.json").write_text(json.dumps(study, ensure_ascii=False), encoding="utf-8")
    command = [sys.executable, str(research.AC / "run_pipeline.py"), "--input", str(panel), "--calendar", str(calendar),
               "--require-explicit-label-dates", "--candidate-file", str(candidate_file),
               "--output-dir", str(output / "backtest"), "--allow-feature-warmup-sessions", str(values["warmup_sessions"]),
               *research.option_args(values, tuple(key for key in RUN_OPTIONS if key != "warmup_sessions")),
               *research.option_args(capital, tuple(CAPITAL))]
    return command, {}, []


def study(root):
    output = research.read_json(root / "backtest-study.json", None)
    archived = research.read_json(root / "backtest-status.json", None)
    core = research.read_json(root / "backtest/status.json", {})
    if output is None and not core:
        return None
    if archived is None and core:
        archived = core | {"status": "passed" if core["status"] == "completed" else "failed"}
    return {**(output or {}), "job": None if archived is None else {**archived, "id": root.name, "kind": "backtest"}}


def history():
    paths = {path.parent for path in research.OUTPUTS.glob("*/backtest-study.json")}
    paths.update(path.parent.parent for path in research.OUTPUTS.glob("*/backtest/status.json"))
    result = []
    for root in paths:
        saved = study(root)
        summary = research.read_json(root / "backtest/summary.json", {})
        job = saved.get("job") or {}
        result.append({"id": root.name, "name": saved.get("name", f"历史回测 {root.name}"),
                       "started": job.get("started"), "finished": job.get("finished"),
                       "status": job.get("status", "interrupted"),
                       "return": research.number(summary.get("holdout", {}).get("cumulative_return"))})
    return sorted(result, key=lambda row: (row["started"] or row["finished"] or 0, row["id"]), reverse=True)


def progress(path):
    phase, events, active_log = "prepare", [], None
    plan = research.read_json(path / "plan.json", {})
    planned = len(plan.get("rounds", []))
    done = 0
    try:
        with (path / "events.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if not line.endswith("\n"):
                    break
                item = json.loads(line)
                event, name = item.get("event"), item.get("name", "")
                if event in ("step_started", "step_finished"):
                    if event == "step_started":
                        phase = "holdout" if (path / "checkpoints/holdout_started.json").is_file() and name != "screener_selection" else (
                            "admission" if name.startswith("miner_") else "selection")
                        active_log = name
                    events.append(("开始 " if event == "step_started" else "完成 " if item.get("returncode") == 0 else "失败 ") + name)
                elif event == "snapshot_completed":
                    done += 1
                elif event == "trader_frozen":
                    events.append("Trader 参数已冻结")
                    phase = "holdout"
                elif event == "completed":
                    phase = "report"
    except (OSError, ValueError):
        pass
    state = research.read_json(path / "status.json", {})
    if active_log and active_log == active_log.replace("/", "").replace("\\", ""):
        try:
            with (path / "logs" / f"{active_log}.log").open(encoding="utf-8", errors="replace") as file:
                events.extend(line.rstrip()[:2000] for line in deque(file, maxlen=80))
        except OSError:
            pass
    return {"phase": phase, "rounds": done, "planned": planned, "stage": state.get("stage"),
            "error": state.get("error"), "lines": events[-110:]}


def result(path):
    summary = research.read_json(path / "summary.json", {})
    if research.read_json(path / "status.json", {}).get("status") != "completed" or not isinstance(summary.get("holdout"), dict):
        return None
    manifest = research.read_json(path / "manifest.json", {})
    selection = research.read_json(path / "trader/selection.json", {})
    series = []
    nav = benchmark = peak = stress = 1.0
    with (path / "trader/holdout_returns.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            net, baseline = float(row["net_return"]), float(row["benchmark_return"])
            cost = research.number(row.get("transaction_cost"))
            date_key = row.get("execution_date") or row["date"]
            nav *= 1 + net
            peak = max(peak, nav)
            benchmark *= 1 + baseline
            if stress is not None:
                stress = stress * (1 + net - cost) if cost is not None and 1 + net - cost > 0 else None
            series.append({"date": date_key, "signal": row["date"], "nav": nav, "benchmark": benchmark,
                           "drawdown": nav / peak - 1, "stress": stress, "net": net,
                           **{key: research.number(row.get(key)) for key in
                              ("gross_return", "transaction_cost", "turnover", "traded_notional", "gross_exposure", "selected_assets")}})
    active = [point for point in series if (point["selected_assets"] or 0) > 0]
    saved = study(path.parent) or {}
    return {"metrics": summary["holdout"], "selected_config": summary.get("selected_config"), "status": summary.get("status"),
            "invested_days": summary.get("holdout_invested_days"), "series": series,
            "profitable_invested_days": sum(point["net"] > 0 for point in active) / len(active) if active else None,
            "stress_return": stress - 1 if series and stress is not None else None,
            "study": saved, "source": research.read_json(path.parent / "factor-source.json", {}),
            "snapshot": {key: manifest.get(key) for key in
                         ("run_id", "experiment_fingerprint", "selection", "holdout", "config", "inputs", "code", "runtime")},
            "frozen": selection, "data_audit": summary.get("research_data_audit")}


def positions(path, signal):
    day = date.fromisoformat(signal).isoformat()
    with (path / "trader/holdout_positions.csv").open(encoding="utf-8", newline="") as stream:
        return [{"ticker": row["ticker"], "weight": float(row["weight"])}
                for row in csv.DictReader(stream) if row["date"] == day]
