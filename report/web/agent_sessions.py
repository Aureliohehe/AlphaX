"""Serve local research sessions and reconnectable turn events."""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from threading import Event, Lock, Thread
from time import monotonic, sleep
from urllib.parse import parse_qs

import research
from workbench_auth import WorkbenchAuth

# The evaluation service also supports the repository's standalone CLI.
sys.path.insert(0, str(research.AC))
from alphax.agent_model import ChatCompletionsModel
from alphax.checkpoint import RunLockBusy
from alphax.research_branches import MAIN_BRANCH, UnknownBranch
from alphax.research_session import ResearchSessions
from research_pair import prepare_scope


PREFIX = "/api/research/sessions"
_ROUTE = re.compile(
    rf"{PREFIX}(?:/([0-9a-f]{{32}})(?:/(turns|events|cancel|branches|evaluations/([0-9a-f]{{64}})(/result)?))?)?"
)


class RequestError(ValueError):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


@dataclass
class ActiveTurn:
    request_id: str
    prompt: str
    branch_id: str
    cancel: Event = field(default_factory=Event)
    draft: str = ""
    model_call: int = 0
    running: bool = True
    error: str | None = None

    def snapshot(self):
        return {"request_id": self.request_id, "prompt": self.prompt, "draft": self.draft, "branch_id": self.branch_id,
                "model_call": self.model_call, "cancel_requested": self.cancel.is_set(),
                "status": "running" if self.running else "failed", "reason": self.error}


class AgentSessions:
    def __init__(self, root, settings, jobs, *, token=None, user=None):
        token = token or os.getenv("ALPHAX_WORKBENCH_TOKEN") or secrets.token_urlsafe(24)
        user = user or os.getenv("ALPHAX_WORKBENCH_USER") or "local"
        self.auth = WorkbenchAuth(token, user)
        self.sessions = ResearchSessions(root)
        self.settings, self.jobs = settings, jobs
        self.lock = Lock()
        self.active = {}
        self.closing = False

    def principal(self, handler):
        return self.auth.principal(handler.headers)

    def unauthorized(self, handler):
        return handler.send_json(
            {"error": "需要工作台授权。请登录研究 Agent 或提供 Authorization: Bearer 令牌。"},
            401, headers={"WWW-Authenticate": 'Bearer realm="AlphaX Workbench"'},
        )

    def login(self, payload):
        token = payload.get("token") if isinstance(payload, dict) else None
        if not self.auth.check_token(token):
            raise RequestError("访问令牌无效。", 401)
        return {"authenticated": True, "user": self.auth.user}, self.auth.issue_session_cookie()

    def logout(self, handler):
        return self.auth.revoke_session(handler.headers)

    @staticmethod
    def summary(session):
        scope = session["scope"]
        return {"id": session["id"], "model": session["model"]["name"], "created_at": session["created_at"],
                "scope": {key: scope[key] for key in ("market", "universe", "as_of", "windows")} |
                {"panel": scope["inputs"]["panel"]["path"], "calendar": scope["inputs"]["calendar"]["path"]}}

    def session(self, session_id):
        try:
            return self.sessions.session(session_id)
        except ValueError as error:
            raise RequestError("找不到这个研究会话。", 404) from error

    def activity(self, session_id, request_id=None):
        with self.lock:
            active = self.active.get(session_id)
            if active is not None and (request_id is None or active.request_id == request_id):
                return active.snapshot()
        return None

    def credentials(self, session):
        values, key = self.settings.snapshot()
        base = session["model"]["base_url"]
        if values["api_base"].rstrip("/") != base:
            return None, "模型端点已变更。请在系统设置恢复此会话的端点。"
        if not key:
            return None, "请在系统设置填写当前模型的 API 密钥。"
        return key, None

    def create(self, payload):
        keys = {"market", "universe", "train_start", "train_end", "as_of"}
        if payload.keys() != keys:
            raise ValueError("请填写市场、股票池、训练窗口及信息截止日。")
        values, _ = self.settings.snapshot()
        scope = prepare_scope(payload | {name: str(research.local_path(values[name])) for name in ("panel", "calendar")},
                              Path.cwd())
        return {"session_id": self.sessions.create(scope, {"name": values["model"], "base_url": values["api_base"]})}

    def detail(self, session_id, branch_id=MAIN_BRANCH):
        session = self.session(session_id)
        snapshot = self.sessions.show(session_id, branch_id)
        evaluations = snapshot["evaluations"]
        if evaluations:
            jobs = {}
            for job in self.jobs.history():
                pair = job.get("pair", {})
                if pair.get("session_id") == session_id:
                    jobs.setdefault(pair["evaluation_id"], {
                        key: job.get(key) for key in ("id", "status", "cancel_requested")
                    })
            evaluations = [evaluation | {"job": jobs.get(evaluation["evaluation_id"])} for evaluation in evaluations]
        _, issue = self.credentials(session)
        activity = self.activity(session_id)
        compaction = snapshot["compaction"]
        return self.summary(session) | {"turns": snapshot["turns"], "evaluations": evaluations,
                                        "branch": snapshot["branch"], "branches": snapshot["branches"],
                                        "compaction": compaction, "credential_issue": issue,
                                        "busy": bool(activity and activity["status"] == "running")
                                        or self.sessions.has_running_turn(session_id),
                                        "activity": activity if activity and activity["branch_id"] == branch_id else None}

    def fork(self, session_id, payload):
        self.session(session_id)
        with self.lock:
            active = self.active.get(session_id)
            if active is not None and active.running:
                raise RequestError("请等这一轮研究结束后再创建分支。", 409)
            try:
                return self.sessions.fork(session_id, payload.get("branch_id", MAIN_BRANCH),
                                          payload.get("from_turn_id"), payload.get("name"))
            except RunLockBusy as error:
                raise RequestError("请等这一轮研究结束后再创建分支。", 409) from error

    @staticmethod
    def request_id(payload):
        value = payload.get("request_id")
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise ValueError("请求编号无效。")
        return value

    def start(self, session_id, payload):
        request_id = self.request_id(payload)
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 32 * 1024:
            raise ValueError("请输入 32 KiB 以内的研究问题。")
        session = self.session(session_id)
        branch_id = payload.get("branch_id", MAIN_BRANCH)
        self.sessions.branch(session_id, branch_id)
        with self.lock:
            if self.closing:
                raise RequestError("研究服务正在关闭。", 409)
            self.sessions.recover_turns(session_id)
            previous = self.sessions.turn(session_id, request_id)
            if previous is not None:
                if previous["prompt"] != prompt or previous["branch_id"] != branch_id:
                    raise RequestError("该请求编号已用于另一条消息或分支。", 409)
                return previous
            active = self.active.get(session_id)
            if active is not None and active.request_id == request_id:
                if active.prompt != prompt or active.branch_id != branch_id:
                    raise RequestError("该请求编号已用于另一条消息或分支。", 409)
                return active.snapshot()
            if (active is not None and active.running) or self.sessions.has_running_turn(session_id):
                raise RequestError("此会话已有一轮在运行。", 409)
            key, issue = self.credentials(session)
            if issue:
                raise RequestError(issue, 409)
            config = session["model"]
            model = ChatCompletionsModel(config["name"], config["base_url"], key) if config["base_url"] else (
                ChatCompletionsModel.deepseek(config["name"], key)
            )
            active = ActiveTurn(request_id, prompt, branch_id)
            self.active[session_id] = active
            Thread(target=self.run_turn, args=(session_id, active, model), daemon=True).start()
            return active.snapshot()

    def run_turn(self, session_id, active, model):
        def observe(event):
            with self.lock:
                if event.kind == "model_started":
                    active.model_call = event.data["number"]
                    active.draft = ""
                elif event.kind == "text_delta":
                    active.draft += event.data["text"]
                elif event.kind in ("model_finished", "run_finished"):
                    active.draft = ""

        issue = "研究请求未能启动。请重新发送。"
        try:
            result = self.sessions.send(session_id, active.request_id, active.prompt, model=model,
                                        branch_id=active.branch_id, on_event=observe, is_cancelled=active.cancel.is_set)
            if result["status"] != "running":
                issue = None
        except RunLockBusy:
            issue = "此会话已被另一个进程占用。"
        except Exception:
            pass  # The session service records failures after a turn has started.
        finally:
            with self.lock:
                if issue is None:
                    self.active.pop(session_id, None)
                else:
                    active.running, active.draft, active.error = False, "", issue

    def cancel(self, session_id, request_id):
        self.session(session_id)
        with self.lock:
            active = self.active.get(session_id)
            if active is None or not active.running or active.request_id != request_id:
                raise RequestError("这轮对话已经结束或由另一个进程运行。", 409)
            active.cancel.set()
        return {"cancel_requested": True}

    def evaluation(self, session_id, evaluation_id):
        try:
            return self.sessions.get_evaluation(session_id, evaluation_id)
        except ValueError as error:
            if str(error) == "Unknown evaluation in this session":
                raise RequestError("此会话没有该实验。", 404) from error
            raise

    def start_evaluation(self, session_id, evaluation_id):
        evaluation = self.evaluation(session_id, evaluation_id)
        if evaluation["status"] == "completed":
            return evaluation
        if evaluation["status"] == "running":
            jobs = self.jobs.history()
            for job in jobs:
                if job.get("pair") == {"session_id": session_id, "evaluation_id": evaluation_id} and job["status"] == "running":
                    return {"id": job["id"], "status": "running"}
            return evaluation  # A separate CLI process owns the lock.
        uid = self.jobs.start("pair-evaluation", {"session_id": session_id, "evaluation_id": evaluation_id},
                              self.settings, pair_store=self.sessions.root)
        return {"id": uid, "status": "running"}

    def shutdown(self):
        with self.lock:
            self.closing = True
            for active in self.active.values():
                active.cancel.set()

    def handle(self, handler, path, payload=None):
        if self.principal(handler) is None:
            return self.unauthorized(handler)
        matched = _ROUTE.fullmatch(path.path)
        if not matched:
            return handler.send_json({"error": "接口不存在。"}, 404)
        session_id, action, evaluation_id, download = matched.groups()
        try:
            if payload is None:
                if session_id is None:
                    return handler.send_json([self.summary(session) for session in self.sessions.list_sessions()])
                if action is None:
                    return handler.send_json(self.detail(session_id, parse_qs(path.query).get("branch", [MAIN_BRANCH])[0]))
                if action == "events":
                    return self.stream(handler, session_id, parse_qs(path.query))
                if download:
                    result = self.evaluation(session_id, evaluation_id)["result"]
                    if result is None:
                        raise RequestError("实验结果尚未发布。", 404)
                    return handler.send_bytes(json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"),
                                              "application/json; charset=utf-8",
                                              filename=f"alphax-{evaluation_id}.json")
            else:
                if session_id is None:
                    return handler.send_json(self.create(payload), 201)
                if action == "turns":
                    turn = self.start(session_id, payload)
                    return handler.send_json(turn, 202 if turn["status"] == "running" else 200)
                if action == "branches":
                    return handler.send_json(self.fork(session_id, payload), 201)
                if action == "cancel":
                    return handler.send_json(self.cancel(session_id, self.request_id(payload)))
                if evaluation_id and not download:
                    evaluation = self.start_evaluation(session_id, evaluation_id)
                    return handler.send_json(evaluation, 202 if evaluation["status"] == "running" else 200)
        except RequestError as error:
            return handler.send_json({"error": str(error)}, error.status)
        except UnknownBranch:
            return handler.send_json({"error": "找不到这个会话分支。"}, 404)
        except RuntimeError as error:
            return handler.send_json({"error": str(error)}, 409)
        except ValueError as error:
            return handler.send_json({"error": str(error)}, 400)
        except (OSError, sqlite3.Error):
            return handler.send_json({"error": "暂时无法访问研究会话或数据文件。"}, 503)
        return handler.send_json({"error": "接口不存在。"}, 404)

    def stream(self, handler, session_id, query):
        self.session(session_id)
        request_id = self.request_id({"request_id": query.get("request_id", [""])[0]})
        cursor = max(int(handler.headers.get("Last-Event-ID") or 0), int(query.get("after", ["0"])[0]))
        if not 0 <= cursor < 2**63:
            raise ValueError("事件序号无效。")
        turn = self.sessions.turn(session_id, request_id) or self.activity(session_id, request_id)
        if turn is None or turn["branch_id"] != query.get("branch", [MAIN_BRANCH])[0]:
            raise RequestError("找不到这轮对话。", 404)
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.close_connection = True
        handler.connection.settimeout(10)

        def emit(event, data, identifier=None):
            prefix = f"id: {identifier}\n" if identifier is not None else ""
            handler.wfile.write(f"{prefix}event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
            handler.wfile.flush()

        last_activity = None
        heartbeat = monotonic()
        try:
            while not self.closing:
                activity = self.activity(session_id, request_id)
                if activity is None:
                    self.sessions.recover_turns(session_id)
                turn = self.sessions.turn(session_id, request_id)
                for event in self.sessions.turn_events(session_id, request_id, cursor):
                    emit("record", event, event["id"])
                    cursor = event["id"]
                if turn is not None and turn["status"] != "running":
                    emit("end", {"status": turn["status"]})
                    return
                if activity is not None and activity != last_activity:
                    emit("activity", activity)
                    last_activity = activity
                if activity is not None and activity["status"] == "failed":
                    emit("end", {"status": "failed"})
                    return
                if monotonic() - heartbeat >= 5:
                    handler.wfile.write(b": heartbeat\n\n")
                    heartbeat = monotonic()
                sleep(.2)
        except (OSError, sqlite3.Error):
            pass  # The browser can reconnect using the last durable event ID.
