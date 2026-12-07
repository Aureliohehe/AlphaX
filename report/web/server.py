"""Local AlphaX dashboard and launcher for repository validation tasks."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import research
import backtest_lab
import workflow


WEB = Path(__file__).resolve().parent
ROOT = WEB.parents[1]
AC = Path("quant-method/alphacrafter")
ML = Path("quant-method/machine-learn")
RUNS = ROOT / ML / "data/qlib"
STATIC = WEB / "static"
OUTPUTS = WEB / ".runs"
SOFTWARE = sys.executable

SOURCES = {
    "holdout": "alphacrafter_positive_holdout_20261117",
    "paired": "llm_paired_feedback_mSKURa",
    "followup": "llm_frozen_2026_0UhKTx",
    "search": "alphacrafter_feedback_search_v1",
    "mechanism": "llm_three_round_mechanisms_DcgAyJ",
}


def read_json(key, name):
    try:
        return json.loads((RUNS / SOURCES[key] / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_returns(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def read_series():
    try:
        directory = RUNS / SOURCES["holdout"]
        files = [read_returns(directory / f"cost{cost}_returns.csv") for cost in (1, 2)]
        if [row["date"] for row in files[0]] != [row["date"] for row in files[1]]:
            return None
        matched = stress_matched = 1.0
        points = []
        for standard, stress in zip(*files):
            matched *= 1 + float(standard["matched_index_net_return"])
            stress_matched *= 1 + float(stress["matched_index_net_return"])
            points.append({
                "date": standard["date"], "standard": float(standard["nav"]),
                "stress": float(stress["nav"]), "benchmark": matched, "stressBenchmark": stress_matched,
            })
        return points
    except (OSError, ValueError, KeyError):
        return None


def metric_delta(before, after):
    if all(isinstance(value, (int, float)) and math.isfinite(value) for value in (before, after)):
        return after - before
    return None


def comparison_metrics(variant):
    core = variant["results"]["core"]["costs"]
    augmented = variant["results"]["augmented"]["costs"]
    years = sorted({year for costs in (core, augmented) for trial in costs.values()
                    for year in trial.get("calendar_year_returns", {})})
    fields = [("cumulative_return", "累计净收益"), ("max_drawdown", "最大回撤")]
    fields.extend((year, f"{year} 年净收益") for year in years)
    rows = []
    for key, label in fields:
        costs = {}
        for cost in ("1", "2"):
            values = [trial.get(key) if key in trial else trial.get("calendar_year_returns", {}).get(key)
                      for trial in (core.get(cost, {}), augmented.get(cost, {}))]
            costs[cost] = {"baseline": values[0], "experiment": values[1], "delta": metric_delta(*values)}
        rows.append({"key": key, "label": label, "costs": costs})
    return rows


def holdout_cost_impact(trials):
    by_cost = {trial.get("cost_multiplier"): trial for trial in trials}
    standard, stress = by_cost.get(1, {}), by_cost.get(2, {})
    before, after = (trial.get("cumulative_return") for trial in (standard, stress))
    loss = metric_delta(after, before)
    # The formal screening rule requires maximum drawdown > -0.08.
    limit = 0.08
    drawdown = {}
    for cost, trial in ((1, standard), (2, stress)):
        value = metric_delta(trial.get("max_drawdown"), 0)
        drawdown[cost] = {"magnitude": value, "excess": max(0, value - limit) if value is not None else None}
    return {"return_loss": loss, "retention": after / before if loss is not None and before > 0 else None,
            "drawdown_worsening": metric_delta(stress.get("max_drawdown"), standard.get("max_drawdown")),
            "drawdown_limit": limit, "drawdown": drawdown}


def dashboard():
    summary = read_json("holdout", "summary.json")
    status = read_json("holdout", "status.json")
    holds = None
    if summary and status and status.get("status") == "completed_research_holdout":
        trials = summary.get("trials", [])
        holds = {"trials": trials, "series": read_series(), "cost_impact": holdout_cost_impact(trials),
                 "completed_at": status.get("completed_at"), "strategy": summary.get("selected_variant"),
                 "admitted": summary.get("formal_strategy_admitted"), "source": SOURCES["holdout"]}
    paired = read_json("paired", "replay_summary.json")
    paired_result = None
    if paired:
        rows = paired.get("rounds", {}).get("feedback", {}).get("variants", [])
        best = next((row for row in rows if row.get("id") == "low_vol60_tsmean_120"), None)
        if best:
            followup = read_json("followup", "decision.json")
            if followup and followup.get("candidate") == best["id"]:
                frozen = (read_json("followup", "summary.json") or {}).get("results", {})
                followup = {**followup, "source": SOURCES["followup"],
                            "training": {name: frozen.get(name, {}).get("training") for name in ("core", "augmented")}}
            else:
                followup = None
            paired_result = {"window": paired["window"], "training": paired["training_window"],
                             "variant": best, "followup": followup, "comparison": comparison_metrics(best),
                             "configurations": paired.get("configurations"), "inputs": paired.get("inputs", []),
                             "source": SOURCES["paired"]}
    search = read_json("search", "analysis.json")
    mechanism = read_json("mechanism", "frequency_counts.json")
    if mechanism:
        mechanism = mechanism["all"]["eligible_counts"]
    return {"holdout": holds, "paired": paired_result, "search": search, "mechanism": mechanism}


def commands(output):
    return {
        "demo": [SOFTWARE, str(AC / "run_offline_example.py"), "--output-dir", str(output)],
        "smoke": ["make", "test-smoke", f"PYTHON={SOFTWARE}"],
    }


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}
        self.processes = {}

    def list(self):
        with self.lock:
            entries = [{**entry, "lines": list(entry["lines"])}
                       for entry in reversed(self.entries.values())]
        for entry in entries:
            if entry["kind"] == "backtest":
                entry["backtest_progress"] = backtest_lab.progress(OUTPUTS / entry["id"] / "backtest")
                entry["progress"] = entry["backtest_progress"]["lines"]
            if entry["kind"] == "miner" and entry["status"] == "passed":
                entry["library"] = research.library_id(OUTPUTS / entry["id"] / "miner")
        return entries

    def cancel_miner(self, uid):
        with self.lock:
            entry = self.entries.get(uid)
            if not entry or entry["kind"] != "miner" or entry["status"] != "running":
                raise RuntimeError("这项挖掘任务已经结束或不属于当前服务。")
            process = self.processes.get(uid)
            if process is not None and process.poll() is not None:
                raise RuntimeError("这项挖掘任务已经结束。")
            entry["cancel_requested"] = True
            if process is not None:
                process.terminate()

    def start(self, kind, payload=None, settings=None):
        with self.lock:
            if any(entry["status"] == "running" for entry in self.entries.values()):
                raise RuntimeError("已有任务在运行，请等待完成。")
            uid = secrets.token_hex(6)
            output = OUTPUTS / uid
            if kind in ("miner", "backtest"):
                values, api_key = settings.snapshot()
                command, env, redactions = research.prepare_job(kind, payload, output, values, api_key)
            elif kind == "preflight":
                values = settings.public()["values"]
                command = [SOFTWARE, str(AC / "run_pipeline.py"),
                           "--input", str(research.local_path(values["panel"])),
                           "--calendar", str(research.local_path(values["calendar"])),
                           "--require-explicit-label-dates", "--allow-feature-warmup-sessions", str(values["warmup_sessions"]),
                           "--output-dir", str(output), "--dry-run",
                           *research.option_args(values, (*research.DATE_KEYS, "admission_sessions", "min_train_sessions",
                                                          "maintenance_days", "cost_rate", "configs"))]
                env, redactions = {}, []
            else:
                command, env, redactions = commands(output)[kind], {}, []
            if len(self.entries) == 20:
                del self.entries[next(iter(self.entries))]
            entry = {
                "id": uid, "kind": kind, "status": "running", "started": time.time(),
                "finished": None, "exit_code": None, "lines": deque(maxlen=300),
                "command": shlex.join(command),
                "output": str(output.relative_to(ROOT)) if kind in ("demo", "miner", "backtest") else None,
            }
            if kind == "miner":
                entry["miner_progress"] = {"phase": "prepare"}
                entry["cancel_requested"] = False
            if kind == "backtest":
                entry["name"] = payload.get("name", "策略回测").strip()
            self.entries[uid] = entry
        threading.Thread(target=self.run, args=(entry, command, env, redactions), daemon=True).start()
        return uid

    def run(self, entry, command, env, redactions):
        def redact(line):
            for secret in redactions:
                line = line.replace(secret, "[已隐藏]")
            return line

        code = 1
        uid = entry["id"]
        mining = entry["kind"] == "miner"
        try:
            with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  env={**os.environ, **env, "PYTHONUNBUFFERED": "1",
                                       "PYTHONDONTWRITEBYTECODE": "1"},
                                  encoding="utf-8", errors="replace") as process:
                if mining:
                    with self.lock:
                        self.processes[uid] = process
                        if entry["cancel_requested"]:
                            process.terminate()
                for line in process.stdout:
                    with self.lock:
                        if mining and line.startswith("ALPHAX_MINER_PROGRESS "):
                            try:
                                progress = json.loads(line.removeprefix("ALPHAX_MINER_PROGRESS "))
                            except ValueError:
                                progress = None
                            if isinstance(progress, dict) and progress.get("phase") in ("prepare", "generate", "evaluate", "publish"):
                                entry["miner_progress"] = progress
                                continue
                        entry["lines"].append(redact(line).rstrip()[:2000])
                code = process.wait()
        except OSError as error:
            with self.lock:
                entry["lines"].append(redact(str(error)))
        finally:
            with self.lock:
                state = "passed" if code == 0 else "cancelled" if entry.get("cancel_requested") else "failed"
                entry.update(status=state, exit_code=code, finished=time.time())
                self.processes.pop(uid, None)
                if mining or entry["kind"] == "backtest":
                    try:
                        status_path = OUTPUTS / uid / (entry["kind"] + "-status.json")
                        payload = {key: value for key, value in entry.items() if key not in ("id", "kind", "lines")}
                        payload["lines"] = list(entry["lines"])
                        status_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                    except OSError as error:
                        entry.update(status="failed", exit_code=1)
                        entry["lines"].append(redact(str(error)))


class RequestHandler(BaseHTTPRequestHandler):
    jobs = Jobs()
    settings = None
    assets = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
        "/style.css": ("style.css", "text/css; charset=utf-8"),
    }

    def send_bytes(self, payload, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, payload, status=200):
        self.send_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8", status)

    def local_request(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        return self.headers.get("Host") in hosts

    def do_GET(self):
        if not self.local_request():
            return self.send_json({"error": "请通过本机地址访问。"}, 403)
        if self.path in self.assets:
            name, content_type = self.assets[self.path]
            try:
                payload = (STATIC / name).read_bytes()
            except FileNotFoundError:
                return self.send_json({"error": "请先在 report/web 运行 npm ci 和 npm run build。"}, 503)
            return self.send_bytes(payload, content_type)
        if self.path == "/favicon.ico":
            return self.send_bytes(b"", "image/x-icon", 204)
        if self.path == "/api/dashboard":
            return self.send_json(dashboard())
        if self.path == "/api/jobs":
            return self.send_json(self.jobs.list())
        if self.path == "/api/settings":
            return self.send_json(self.settings.public())
        if self.path == "/api/data-status":
            return self.send_json(research.data_status(self.settings.public()["values"]))
        if self.path == "/api/factors":
            return self.send_json(research.catalog(self.settings.public()["values"]))
        if self.path == "/api/backtests":
            return self.send_json(research.completed_backtests())
        if self.path == "/api/backtest-history":
            return self.send_json(backtest_lab.history())
        if self.path == "/api/miner-history":
            return self.send_json(research.completed_miner_jobs())
        if self.path == "/api/workflow":
            return self.send_json(workflow.index(RUNS, SOURCES))
        path = urlsplit(self.path)
        if path.path == "/api/workflow-study":
            uid = parse_qs(path.query).get("id", [""])[0]
            try:
                result = workflow.detail(uid, RUNS, SOURCES)
            except (OSError, ValueError, KeyError, TypeError):
                return self.send_json({"error": "研究产物缺失或格式无效。"}, 422)
            return self.send_json(result) if result is not None else self.send_json({"error": "找不到这项研究。"}, 404)
        if path.path in ("/api/miner-study", "/api/miner-result", "/api/miner-daily", "/api/miner-correlation"):
            params = parse_qs(path.query)
            uid = params.get("id", [""])[0]
            if re.fullmatch(r"[0-9a-f]{12}", uid):
                root = OUTPUTS / uid
                status = research.miner_job_archive(root)
                if path.path == "/api/miner-study":
                    study = research.miner_study(root)
                    if study is not None or status is not None:
                        return self.send_json({**(study or {}), "job": status})
                elif status and status["status"] == "passed":
                    try:
                        if path.path == "/api/miner-result":
                            return self.send_json(research.miner_result(root))
                        candidate = params.get("candidate", [""])[0]
                        peer = params.get("peer", [""])[0]
                        if path.path == "/api/miner-daily" and candidate:
                            return self.send_json(research.miner_daily(root, candidate))
                        if path.path == "/api/miner-correlation" and candidate and peer and candidate != peer:
                            return self.send_json(research.miner_correlation(root, candidate, peer))
                    except (OSError, ValueError, KeyError, TypeError):
                        return self.send_json({"error": "挖掘产物缺失或格式无效。"}, 422)
            return self.send_json({"error": "找不到对应的挖掘记录或结果。"}, 404)
        if path.path in ("/api/backtest", "/api/backtest-study", "/api/backtest-positions"):
            params = parse_qs(path.query)
            uid = params.get("id", [""])[0]
            if re.fullmatch(r"[0-9a-f]{12}", uid):
                root = OUTPUTS / uid
                try:
                    if path.path == "/api/backtest-study":
                        result = backtest_lab.study(root)
                        if result is not None:
                            result["progress"] = backtest_lab.progress(root / "backtest")
                    elif path.path == "/api/backtest-positions":
                        if research.read_json(root / "backtest/status.json", {}).get("status") != "completed":
                            return self.send_json({"error": "回测尚未完成。"}, 404)
                        result = backtest_lab.positions(root / "backtest", params.get("signal", [""])[0])
                    else:
                        result = research.backtest_result(root / "backtest")
                except (OSError, ValueError, KeyError, TypeError):
                    return self.send_json({"error": "回测产物缺失或格式无效。"}, 422)
                if result is not None:
                    return self.send_json(result)
        self.send_json({"error": "页面或接口不存在。"}, 404)

    def do_POST(self):
        if not self.local_request() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self.send_json({"error": "仅允许本地页面发起任务。"}, 403)
        if self.path not in ("/api/jobs", "/api/settings", "/api/miner-plan", "/api/miner-cancel"):
            return self.send_json({"error": "接口不存在。"}, 404)
        if self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "请使用 JSON 请求。"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= (262144 if self.path == "/api/jobs" else 32768):
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, TypeError):
            return self.send_json({"error": "JSON 请求无效。"}, 400)
        if self.path == "/api/settings":
            try:
                return self.send_json(self.settings.save(payload))
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
            except OSError:
                return self.send_json({"error": "无法保存本地设置。"}, 500)
        if self.path == "/api/miner-plan":
            try:
                return self.send_json(research.miner_plan(self.settings.public()["values"], payload.get("controls", {})))
            except (ValueError, OSError) as error:
                return self.send_json({"error": str(error)}, 400)
        if self.path == "/api/miner-cancel":
            uid = payload.get("id")
            if not isinstance(uid, str) or not re.fullmatch(r"[0-9a-f]{12}", uid):
                return self.send_json({"error": "任务编号无效。"}, 400)
            try:
                self.jobs.cancel_miner(uid)
                return self.send_json({"cancel_requested": True})
            except (RuntimeError, OSError) as error:
                return self.send_json({"error": str(error)}, 409)
        kind = payload.get("kind")
        if not isinstance(kind, str) or kind not in (*commands(OUTPUTS), "preflight", "miner", "backtest"):
            return self.send_json({"error": "任务类型无效。"}, 400)
        try:
            uid = self.jobs.start(kind, payload, self.settings)
        except RuntimeError as error:
            return self.send_json({"error": str(error)}, 409)
        except ValueError as error:
            return self.send_json({"error": str(error)}, 400)
        except OSError:
            return self.send_json({"error": "无法准备任务目录。"}, 500)
        self.send_json({"id": uid}, 201)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not (STATIC / "workbench.js").is_file():
        parser.error("Build the React app first: cd report/web && npm ci && npm run build")
    RequestHandler.settings = research.Settings(OUTPUTS / "settings.json")
    with ThreadingHTTPServer(("127.0.0.1", args.port), RequestHandler) as server:
        print(f"AlphaX http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
