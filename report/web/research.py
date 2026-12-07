"""Local settings, factor artifacts, and research command preparation."""

import csv
from datetime import date, timedelta
import gzip
import hashlib
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlsplit


WEB = Path(__file__).resolve().parent
ROOT = WEB.parents[1]
AC = ROOT / "quant-method/alphacrafter"
DATA = ROOT / "quant-method/machine-learn/data"
OUTPUTS = WEB / ".runs"
DEFAULTS = {
    "model": "deepseek-chat",
    "api_base": "",
    "panel": str((DATA / "processed/sp500_features_label_dates.csv.gz").relative_to(ROOT)),
    "calendar": str((DATA / "processed/sp500_xnys_xcal_4_13_3.csv").relative_to(ROOT)),
    "library_root": str((DATA / "qlib").relative_to(ROOT)),
    "train_start": "2016-01-04",
    "initial_as_of": "2022-12-30",
    "selection_start": "2023-01-03",
    "selection_end": "2023-12-29",
    "holdout_start": "2024-01-02",
    "holdout_end": "2026-02-27",
    "admission_sessions": 252,
    "min_train_sessions": 252,
    "maintenance_days": 90,
    "warmup_sessions": 120,
    "cost_rate": 0.0001,
    "configs": "0.8,0.5,50,25;0.8,0.0,50,50;0.8,1.0,50,0",
    "agents": 3,
    "candidates": 12,
    "rounds": 1,
}
DATE_KEYS = ("train_start", "initial_as_of", "selection_start", "selection_end", "holdout_start", "holdout_end")
GRADES = ("strict", "research", "unadmitted", "unknown")
MINER_OPTIONS = ("train_start", "initial_as_of", "admission_sessions", "min_train_sessions", "agents", "candidates", "rounds")
MINER_METRICS = ("mean_daily_ic", "mean_daily_rank_ic", "icir", "rank_icir", "coverage", "turnover",
                 "rank_ic_hit_ratio", "mean_top_bottom_decile_spread", "rows")


def read_json(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def valid_settings(body):
    if not isinstance(body, dict) or set(body) - DEFAULTS.keys():
        raise ValueError("设置字段无效。")
    settings = DEFAULTS | body
    for name in ("panel", "calendar", "library_root", "configs"):
        value = settings[name]
        if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\0" in value:
            raise ValueError(f"请填写有效的 {name}。")
        settings[name] = value.strip()
    model = settings["model"]
    if not isinstance(model, str) or not model.strip() or len(model) > 160 or "\0" in model:
        raise ValueError("请输入有效的模型名称。")
    settings["model"] = model.strip()
    base = settings["api_base"]
    if not isinstance(base, str) or len(base) > 2048:
        raise ValueError("API 地址无效。")
    base = base.strip().rstrip("/")
    if base:
        parts = urlsplit(base)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment
                or any(character.isspace() for character in base)):
            raise ValueError("请输入 HTTP(S) API 基础地址，地址应省略凭据和查询参数。")
        _ = parts.port
    settings["api_base"] = base
    if not base and settings["model"] not in ("deepseek-chat", "deepseek-reasoner"):
        raise ValueError("自定义模型需要配置兼容 Chat Completions 的 API 基础地址。")
    try:
        dates = [date.fromisoformat(settings[name]) for name in DATE_KEYS]
    except (ValueError, TypeError):
        raise ValueError("日期格式应为 YYYY-MM-DD。") from None
    settings.update(zip(DATE_KEYS, map(str, dates)))
    train, cutoff, select_start, select_end, holdout_start, holdout_end = dates
    if not train < cutoff < select_start <= select_end < holdout_start <= holdout_end:
        raise ValueError("日期必须依次覆盖训练、准入截点、策略验证和留出期。")
    bounds = {
        "admission_sessions": (6, 5000), "min_train_sessions": (6, 5000),
        "maintenance_days": (1, 3650), "warmup_sessions": (0, 5000),
        "agents": (1, 12), "candidates": (1, 100), "rounds": (1, 10),
    }
    for name, (low, high) in bounds.items():
        value = settings[name]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} 应为 {low}–{high} 的整数。")
    cost = settings["cost_rate"]
    if type(cost) not in (int, float) or not 0 <= cost <= 1:
        raise ValueError("成本率应位于 0 到 1 之间。")
    return settings


class Settings:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.values = valid_settings(read_json(path, {}))
        self.api_key = None

    def public(self):
        with self.lock:
            return {"values": dict(self.values), "has_key": bool(self.api_key or self.environment_key()),
                    "has_session_key": bool(self.api_key),
                    "has_langgraph": find_spec("langgraph") is not None}

    def environment_key(self):
        return os.getenv("ALPHAX_LLM_API_KEY" if self.values["api_base"] else "DEEPSEEK_API_KEY")

    def save(self, payload):
        if payload == {"api_key": ""}:
            with self.lock:
                self.api_key = None
            return self.public()
        values = valid_settings(payload.get("values"))
        key = payload.get("api_key")
        if key is not None and (not isinstance(key, str) or len(key) > 4096 or any(c.isspace() for c in key)):
            raise ValueError("API 密钥格式无效。")
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = None
            try:
                with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as file:
                    temporary = Path(file.name)
                    json.dump(values, file, ensure_ascii=False, indent=2)
                    file.write("\n")
                temporary.replace(self.path)
            finally:
                if temporary:
                    temporary.unlink(missing_ok=True)
            if key is None and self.values["api_base"] != values["api_base"]:
                self.api_key = None
            self.values = values
            if key is not None:
                self.api_key = key or None
        return self.public()

    def snapshot(self):
        with self.lock:
            return dict(self.values), self.api_key or self.environment_key()


def local_path(value):
    return (ROOT / Path(value).expanduser()).resolve()


def data_status(settings, include_metadata=False):
    status = {}
    for name in ("panel", "calendar", "library_root"):
        value = settings[name]
        try:
            path = local_path(value)
            available = path.is_dir() if name == "library_root" else path.is_file()
        except (OSError, RuntimeError, ValueError):
            available = False
        status[name] = {"path": value, "available": available}
        if not available or not include_metadata:
            continue
        try:
            stat = path.stat()
            status[name]["modified"] = stat.st_mtime
            if name != "library_root":
                status[name]["bytes"] = stat.st_size
            if name == "calendar" and stat.st_size <= 2 * 1024 * 1024:
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    sessions = {date.fromisoformat(row["date"]) for row in csv.DictReader(stream)}
                if sessions:
                    status[name]["coverage"] = {"start": min(sessions).isoformat(), "end": max(sessions).isoformat(),
                                                "sessions": len(sessions)}
        except (OSError, UnicodeError, ValueError, KeyError, TypeError, csv.Error):
            continue
    return status


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def rows(path):
    payload = read_json(path, [])
    if isinstance(payload, dict):
        payload = payload.get("candidates", [])
    return [row for row in payload if isinstance(row, dict)] if isinstance(payload, list) else []


def factor_rows(directory):
    candidates = rows(directory / "candidates.json")
    accepted_rows = rows(directory / "accepted_factors.json")
    library = read_json(directory / "factor_library.json", {})
    library_rows = library.get("factors", []) if isinstance(library, dict) else library
    if isinstance(library_rows, list):
        accepted_rows.extend(row for row in library_rows if isinstance(row, dict))
    exploratory = {row.get("candidate_id") for row in accepted_rows
                   if row.get("strict_paper_accepted") is False}
    accepted = {row.get("candidate_id") for row in accepted_rows} - exploratory
    research = {row.get("candidate_id") for row in rows(directory / "research_assessments.json")
                if row.get("research_eligible") is True} | exploratory
    pool = read_json(directory / "research_pool.json", {})
    by_horizon = pool.get("candidates_by_horizon", {}) if isinstance(pool, dict) else {}
    pool_definitions = []
    metrics = {}
    for horizon, entries in by_horizon.items():
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("definition"), dict):
                continue
            definition = entry["definition"]
            candidate_id = definition.get("candidate_id")
            if not isinstance(candidate_id, str):
                continue
            pool_definitions.append(definition)
            research.add(candidate_id)
            if horizon == "1":
                metrics[candidate_id] = entry.get("metrics", {}).get("validation", {})
    definitions = {row["candidate_id"]: row for row in pool_definitions + accepted_rows + candidates
                   if isinstance(row.get("candidate_id"), str) and row["candidate_id"]}
    evaluated = set()
    directions = {row.get("candidate_id"): row.get("direction") for row in accepted_rows}
    try:
        with (directory / "candidate_metrics.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                candidate_id = row.get("candidate_id")
                evaluated.add(candidate_id)
                if str(row.get("accepted")).lower() == "true" and candidate_id not in exploratory:
                    accepted.add(candidate_id)
                if row.get("split") == "validation" and row.get("horizon", "1") == "1":
                    metrics[candidate_id] = row
                if row.get("split") == "train" and row.get("horizon", "1") == "1" and candidate_id not in directions:
                    rank_ic = number(row.get("mean_daily_rank_ic"))
                    if rank_ic is not None:
                        directions[candidate_id] = 1 if rank_ic >= 0 else -1
    except (OSError, UnicodeError, csv.Error):
        pass
    for candidate_id, definition in definitions.items():
        grade = ("strict" if candidate_id in accepted else "research" if candidate_id in research
                 else "unadmitted" if candidate_id in evaluated else "unknown")
        expression = definition.get("expression_spec") or definition.get("expression")
        features = definition.get("features")
        if not isinstance(features, list) or not all(isinstance(feature, str) for feature in features):
            continue
        candidate = {**definition, "expression": expression}
        display = definition.get("expression_text") or expression
        if not isinstance(display, (str, dict)):
            operation = definition.get("op")
            if not isinstance(operation, str) or not operation:
                continue
            display = f"{operation}({', '.join(features)})"
        yield candidate, {
            "id": candidate_id, "grade": grade,
            "expression": display if isinstance(display, str) else json.dumps(display, ensure_ascii=False),
            "hypothesis": str(definition.get("hypothesis", "")),
            "rank_ic": number(metrics.get(candidate_id, {}).get("mean_daily_rank_ic")),
            "icir": number(metrics.get(candidate_id, {}).get("icir")),
            "direction": directions.get(candidate_id) if directions.get(candidate_id) in (-1, 1) else None,
        }


def library_id(directory):
    return hashlib.sha256(str(directory.resolve()).encode()).hexdigest()[:24]


def libraries(settings):
    visited = set()
    for root in (local_path(settings["library_root"]), OUTPUTS):
        for directory, children, filenames in os.walk(root):
            children[:] = sorted(name for name in children if not name.startswith(".")
                                 and name not in ("snapshots", "logs", "checkpoints"))
            definitions = {"candidates.json", "accepted_factors.json", "factor_library.json", "research_pool.json"}
            if definitions.isdisjoint(filenames):
                continue
            path = Path(directory).resolve()
            if path in visited:
                continue
            visited.add(path)
            if path.is_relative_to(OUTPUTS) and path.name == "miner" and path.parent.parent == OUTPUTS:
                if read_json(path.parent / "miner-status.json", {}).get("status") != "passed":
                    continue
            factors = list(factor_rows(path))
            if not factors:
                continue
            name = str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)
            yield library_id(path), name, factors, path


def catalog(settings):
    from backtest_lab import source_windows

    return [{"id": uid, "name": name, "factors": [display for _, display in factors], "windows": source_windows(path)}
            for uid, name, factors, path in libraries(settings)]


def option_args(values, names):
    return [part for name in names for part in ("--" + name.replace("_", "-"), str(values[name]))]


def miner_plan(settings, overrides):
    if not isinstance(overrides, dict) or set(overrides) - set(MINER_OPTIONS):
        raise ValueError("研究参数无效。")
    values = valid_settings(settings | overrides)
    panel, calendar = local_path(values["panel"]), local_path(values["calendar"])
    if not panel.is_file() or not calendar.is_file():
        raise ValueError("未找到特征面板或交易日历，请检查系统设置。")
    try:
        with calendar.open(encoding="utf-8-sig", newline="") as stream:
            sessions = sorted({date.fromisoformat(row["date"]) for row in csv.DictReader(stream)
                               if values["train_start"] <= row["date"] <= values["initial_as_of"]})
    except (KeyError, ValueError, OSError) as exc:
        raise ValueError("交易日历必须包含 YYYY-MM-DD 格式的 date 列。") from exc
    admission = values["admission_sessions"]
    if len(sessions) < admission + values["min_train_sessions"]:
        raise ValueError("交易日历在截点前的交易日不足以覆盖训练和准入窗口。")
    features = None
    if panel.suffix in (".csv", ".gz"):
        try:
            open_panel = gzip.open if panel.suffix == ".gz" else open
            with open_panel(panel, "rt", encoding="utf-8-sig", newline="") as stream:
                features = next(csv.reader(stream), [])
        except (UnicodeError, OSError, csv.Error) as exc:
            raise ValueError("无法读取特征面板字段。") from exc
    return {"controls": {name: values[name] for name in MINER_OPTIONS}, "model": values["model"],
            "panel": values["panel"], "calendar": values["calendar"], "features": features,
            "train": [str(sessions[0]), str(sessions[-admission-1])],
            "validation": [str(sessions[-admission]), str(sessions[-1])], "horizons": [1, 5],
            "candidate_budget": values["candidates"] * values["rounds"]}


def miner_job_archive(root):
    status = read_json(root / "miner-status.json", {})
    if status.get("status") not in ("passed", "failed", "cancelled"):
        return None
    return {**status, "id": root.name, "kind": "miner"}


def completed_miner_jobs():
    entries = []
    for path in OUTPUTS.glob("*/miner-status.json"):
        entry = miner_job_archive(path.parent)
        if entry is not None:
            entries.append({key: entry.get(key) for key in ("id", "kind", "status", "started", "finished")})
    return sorted(entries, key=lambda row: (row["started"] or row["finished"] or 0, row["id"]), reverse=True)


def miner_study(root):
    return read_json(root / "miner-study.json", None)


def miner_result(root):
    directory = root / "miner"
    measures = {row["candidate_id"]: row for row in rows(directory / "candidate_metrics.json")}
    result = []
    for _, factor in factor_rows(directory):
        measure = measures.get(factor["id"], {})
        factor["direction"] = measure.get("direction_from_train")
        factor["failures"] = measure.get("gate_failures", {})
        factor["metrics"] = {horizon: {key: number(parts.get("validation", {}).get(key)) for key in MINER_METRICS}
                             for horizon, parts in measure.get("horizons", {}).items()}
        result.append(factor)
    return {"library": library_id(directory), "factors": result}


def miner_daily(root, candidate):
    digest = hashlib.sha256(candidate.encode()).hexdigest()
    daily = read_json(root / "miner" / "validation_daily" / f"{digest}.json", {})
    return {key: [{"date": row["date"], **{metric: number(row.get(metric)) for metric in ("ic", "rank_ic", "spread", "top", "bottom")}}
                  for row in values] for key, values in daily.items()}


def miner_correlation(root, left, right):
    import numpy as np
    import pandas as pd

    directory = root / "miner" / "validation_daily"
    sessions = read_json(directory / "comparison_sessions.json", [])
    paths = [directory / (hashlib.sha256(name.encode()).hexdigest() + ".npz") for name in (left, right)]
    if not sessions or not all(path.is_file() for path in paths):
        return None
    size = sum(count for _, count in sessions)
    with np.load(paths[0], allow_pickle=False) as first, np.load(paths[1], allow_pickle=False) as second:
        a, b = first["values"], second["values"]
    if a.shape != (size,) or b.shape != (size,):
        raise ValueError("因子值与相关性窗口的行数不匹配。")
    offset = 0
    correlations = []
    for _, count in sessions:
        end = offset + count
        valid = pd.DataFrame({"left": a[offset:end], "right": b[offset:end]}).replace([np.inf, -np.inf], np.nan).dropna()
        if len(valid) >= 3 and valid.nunique().gt(1).all():
            ranks = valid.rank()
            correlations.append(float(ranks["left"].corr(ranks["right"])))
        offset = end
    return {"start": sessions[0][0], "end": sessions[-1][0], "sessions": len(correlations),
            "correlation": number(np.mean(correlations)) if correlations else None}


def prepare_job(kind, payload, output, settings, api_key):
    if kind == "backtest":
        from backtest_lab import prepare
        return prepare(payload, output, settings)
    panel = local_path(settings["panel"])
    calendar = local_path(settings["calendar"])
    if not panel.is_file() or not calendar.is_file():
        raise ValueError("未找到特征面板或交易日历，请检查系统设置。")
    shared = ["--input", str(panel), "--calendar", str(calendar), "--require-explicit-label-dates"]
    if kind == "miner":
        brief = payload.get("brief")
        if not isinstance(brief, str) or not 1 <= len(brief.strip()) <= 4000:
            raise ValueError("请输入 1–4000 字的研究假设。")
        if not api_key:
            raise ValueError("请先在系统设置中配置 LLM API 密钥。")
        if find_spec("langgraph") is None:
            raise ValueError("当前工作台环境缺少 LangGraph。请使用项目的 LLM 环境启动服务。")
        plan = miner_plan(settings, payload.get("controls", {}))
        controls = plan["controls"]
        output.mkdir(parents=True)
        brief_file = output / "research-brief.txt"
        brief_file.write_text(brief.strip() + "\n", encoding="utf-8")
        cutoff = plan["validation"][1]
        future = date.fromisoformat(cutoff) + timedelta(days=1)
        with (output / "miner-study.json").open("x", encoding="utf-8") as stream:
            json.dump({"plan": {key: value for key, value in plan.items() if key != "features"},
                       "brief": brief.strip()}, stream, ensure_ascii=False)
        command = [sys.executable, str(AC / "miner_lite.py"), *shared,
                   "--output-dir", str(output / "miner"), "--as-of", str(cutoff),
                   "--train-start", controls["train_start"], "--train-end", plan["train"][1],
                   "--validation-start", plan["validation"][0], "--validation-end", cutoff,
                   "--backtest-start", str(future), "--backtest-end", str(future),
                   "--llm-model", settings["model"], "--llm-agents", str(controls["agents"]),
                   "--llm-count", str(controls["candidates"]), "--search-rounds", str(controls["rounds"]),
                   "--search-budget", str(plan["candidate_budget"]),
                   "--search-batch-size", str(controls["candidates"]),
                   "--research-brief-file", str(brief_file)]
        if settings["api_base"]:
            env = {"ALPHAX_LLM_API_BASE": settings["api_base"], "ALPHAX_LLM_API_KEY": api_key}
        else:
            env = {"ALPHAX_LLM_API_BASE": "", "DEEPSEEK_API_KEY": api_key}
        return command, env, [api_key]
    raise ValueError("不支持的研究任务。")


def backtest_result(path):
    from backtest_lab import result
    return result(path)


def completed_backtests():
    paths = [path for path in OUTPUTS.glob("*/backtest")
             if read_json(path / "status.json", {}).get("status") == "completed"]
    return [path.parent.name for path in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)]
