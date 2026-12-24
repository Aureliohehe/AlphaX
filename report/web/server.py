"""Local AlphaX dashboard and launcher for repository validation tasks."""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import secrets
import signal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import research
import backtest_lab
import execution
import workflow
from agent_sessions import AgentSessions, PREFIX as AGENT_PREFIX, RequestError


WEB = Path(__file__).resolve().parent
ROOT = WEB.parents[1]
AC = Path("quant-method/alphacrafter")
ML = Path("quant-method/machine-learn")
RUNS = ROOT / ML / "data/qlib"
STATIC = WEB / "static"
OUTPUTS = WEB / ".runs"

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


class RequestHandler(BaseHTTPRequestHandler):
    jobs = execution.Jobs()
    resources = execution.Resources()
    settings = None
    agent_sessions = None
    assets = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/workbench.js": ("workbench.js", "text/javascript; charset=utf-8"),
        "/style.css": ("style.css", "text/css; charset=utf-8"),
    }

    def send_bytes(self, payload, content_type, status=200, *, filename=None, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename is not None:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        try:
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass  # A browser navigation can close the response before it is rendered.

    def send_json(self, payload, status=200, *, headers=None):
        self.send_bytes(json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8", status, headers=headers)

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
        if self.path == "/api/jobs/history":
            return self.send_json(self.jobs.history())
        if self.path == "/api/execution/system":
            return self.send_json(self.resources.sample())
        if self.path == "/api/execution/launchers":
            return self.send_json(execution.launcher_info(self.settings.public()["values"]))
        if self.path == "/api/settings":
            return self.send_json(self.settings.public())
        if self.path == "/api/data-status":
            return self.send_json(research.data_status(self.settings.public()["values"], include_metadata=True))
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
        if path.path == "/api/auth":
            user = self.agent_sessions.principal(self)
            if user is None:
                return self.send_json({"authenticated": False}, 401)
            return self.send_json({"authenticated": True, "user": user})
        if path.path == AGENT_PREFIX or path.path.startswith(AGENT_PREFIX + "/"):
            return self.agent_sessions.handle(self, path)
        if path.path in ("/api/jobs/detail", "/api/jobs/log", "/api/jobs/log-query"):
            parameters = parse_qs(path.query)
            uid = parameters.get("id", [""])[0]
            job = self.jobs.detail(uid) if re.fullmatch(r"[0-9a-f]{12}", uid) else None
            if job is None:
                return self.send_json({"error": "找不到这项任务的运行记录。"}, 404)
            if path.path == "/api/jobs/detail":
                return self.send_json(job)
            if path.path == "/api/jobs/log-query":
                return self.send_json(execution.search_logs(uid, job, parameters.get("q", [""])[0][:500],
                                                            parameters.get("level", [""])[0]))
            return self.download_log(uid, job)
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

    def download_log(self, uid, job):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Disposition", f'attachment; filename="alphax-{uid}.log"')
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(f'$ {job.get("command", "")}\n'.encode("utf-8"))
            for row in execution.job_records(uid, job):
                self.wfile.write(execution.plain_log(row).encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        if not self.local_request() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self.send_json({"error": "仅允许本地页面发起任务。"}, 403)
        path = urlsplit(self.path)
        agent = path.path == AGENT_PREFIX or path.path.startswith(AGENT_PREFIX + "/")
        auth_endpoint = path.path in ("/api/auth", "/api/auth/logout")
        if agent and self.agent_sessions.principal(self) is None:
            return self.agent_sessions.unauthorized(self)
        if not agent and not auth_endpoint and self.path not in (
            "/api/jobs", "/api/settings", "/api/miner-plan", "/api/miner-cancel", "/api/jobs/cancel",
        ):
            return self.send_json({"error": "接口不存在。"}, 404)
        if self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "请使用 JSON 请求。"}, 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= (262144 if self.path == "/api/jobs" or agent else 32768):
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, TypeError):
            return self.send_json({"error": "JSON 请求无效。"}, 400)
        if path.path == "/api/auth":
            try:
                result, cookie = self.agent_sessions.login(payload)
            except RequestError as error:
                return self.send_json({"error": str(error)}, error.status)
            return self.send_json(result, headers={"Set-Cookie": cookie})
        if path.path == "/api/auth/logout":
            return self.send_json({"authenticated": False}, headers={
                "Set-Cookie": self.agent_sessions.logout(self),
            })
        if agent:
            return self.agent_sessions.handle(self, path, payload)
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
        if self.path in ("/api/miner-cancel", "/api/jobs/cancel"):
            uid = payload.get("id")
            if not isinstance(uid, str) or not re.fullmatch(r"[0-9a-f]{12}", uid):
                return self.send_json({"error": "任务编号无效。"}, 400)
            try:
                self.jobs.cancel(uid, "miner" if self.path == "/api/miner-cancel" else None)
                return self.send_json({"cancel_requested": True})
            except (RuntimeError, OSError) as error:
                return self.send_json({"error": str(error)}, 409)
        kind = payload.get("kind")
        if not isinstance(kind, str) or kind not in (*execution.LAUNCHERS, "miner", "backtest"):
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
    parser.add_argument("--research-store", type=Path, default=OUTPUTS / ".research")
    parser.add_argument("--access-token", help="Workbench access token; defaults to ALPHAX_WORKBENCH_TOKEN")
    args = parser.parse_args()
    if not (STATIC / "workbench.js").is_file():
        parser.error("Build the React app first: cd report/web && npm ci && npm run build")
    token = args.access_token or os.getenv("ALPHAX_WORKBENCH_TOKEN")
    if not token:
        token = secrets.token_urlsafe(24)
        print(f"AlphaX 工作台访问令牌: {token}", flush=True)
    RequestHandler.settings = research.Settings(OUTPUTS / "settings.json")
    try:
        RequestHandler.agent_sessions = AgentSessions(
            args.research_store, RequestHandler.settings, RequestHandler.jobs,
            token=token, user=os.getenv("ALPHAX_WORKBENCH_USER") or "local",
        )
    except (ValueError, OSError) as error:
        parser.exit(2, f"{error}\n")
    def interrupt(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    with ThreadingHTTPServer(("127.0.0.1", args.port), RequestHandler) as server:
        print(f"AlphaX http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            RequestHandler.agent_sessions.shutdown()
            RequestHandler.jobs.shutdown()


if __name__ == "__main__":
    main()
