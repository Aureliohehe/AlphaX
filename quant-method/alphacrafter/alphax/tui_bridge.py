"""JSON Lines stdio bridge between the TypeScript TUI and research sessions."""

from __future__ import annotations

import argparse
from pathlib import Path
import json
import sqlite3
import sys
import threading
from time import monotonic
from uuid import uuid4

from .checkpoint import RunLockBusy, lock_run
from .research_agent import AgentEvent
from .research_branches import MAIN_BRANCH
from .research_session import ResearchSessions


class BridgeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _default_evaluator(scope, pair):
    from research_pair import evaluate_pair

    return evaluate_pair(scope, pair)


class TuiBridge:
    _EXTERNAL_PREFIX = "会话被其他进程占用，无法恢复或写入："

    def __init__(
        self,
        store: Path,
        *,
        sessions: ResearchSessions | None = None,
        model=None,
        evaluator=None,
        request_id_factory=None,
        emit=None,
    ):
        self.store = Path(store)
        self.sessions = sessions if sessions is not None else ResearchSessions(self.store)
        self.model = model
        self.evaluator = evaluator if evaluator is not None else _default_evaluator
        self._request_id_factory = request_id_factory or (lambda: uuid4().hex)
        self._emit = emit or (lambda _event: None)
        self.current_session_id: str | None = None
        self.current_branch_id: str | None = None
        self.show: dict | None = None
        self.last_error: str | None = None
        self.external_busy = False
        self._closed = False
        self._lock = threading.Lock()
        self._running = False
        self._cancelling = False
        self._evaluation_running = False
        self._cancel_event: threading.Event | None = None
        self._worker: threading.Thread | None = None
        self._evaluation_worker: threading.Thread | None = None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def cancelling(self) -> bool:
        with self._lock:
            return self._cancelling

    @property
    def evaluation_running(self) -> bool:
        with self._lock:
            return self._evaluation_running

    def emit_event(self, event: dict) -> None:
        self._emit(event)

    def _nav_result(self, show: dict | None = None) -> dict:
        return {
            "show": show,
            "externalBusy": self.external_busy,
            "lastError": self.last_error,
        }

    def _inspect_show(self, show: dict) -> dict:
        self.external_busy = False
        if self.running:
            return show
        if not any(turn.get("status") == "running" for turn in show.get("turns", [])):
            if self.last_error and self.last_error.startswith(self._EXTERNAL_PREFIX):
                self.last_error = None
            return show
        directory = Path(self.sessions.root) / "sessions" / show["id"]
        try:
            with lock_run(directory):
                pass
        except RunLockBusy as error:
            self.external_busy = True
            self.last_error = self._EXTERNAL_PREFIX + str(error)
            return show
        try:
            refreshed = self.sessions.show(show["id"], branch_id=show["branch"]["id"])
        except Exception:  # noqa: BLE001 - keep the last readable snapshot
            return show
        if self.last_error and self.last_error.startswith(self._EXTERNAL_PREFIX):
            self.last_error = None
        return refreshed

    # --- navigation/session methods -------------------------------------------------

    def list_sessions(self, params: dict) -> list[dict]:
        query = params.get("query", "")
        if not isinstance(query, str):
            raise BridgeError("invalid_argument", "query must be a string")
        sessions = self.sessions.list_sessions()
        if not query.strip():
            return sessions
        needle = query.strip().lower()
        result = []
        for session in sessions:
            scope = session.get("scope") or {}
            model = session.get("model") or {}
            haystack = " ".join(str(value) for value in (
                session.get("id", ""), scope.get("universe", ""), scope.get("as_of", ""),
                session.get("created_at", ""), model.get("name", ""),
            )).lower()
            if needle in haystack:
                result.append(session)
        return result

    def create_session(self, params: dict) -> dict:
        config = params.get("config")
        base_dir = params.get("baseDir")
        model = params.get("model")
        if not isinstance(config, dict) or not isinstance(base_dir, str) or not isinstance(model, dict):
            raise BridgeError("invalid_argument", "create_session needs config, baseDir and model")
        name = model.get("name")
        base_url = model.get("baseUrl", "")
        if not isinstance(name, str) or not isinstance(base_url, str):
            raise BridgeError("invalid_argument", "model needs name and baseUrl strings")
        from research_pair import prepare_scope

        scope = prepare_scope(config, Path(base_dir))
        session_id = self.sessions.create(scope, {"name": name, "base_url": base_url})
        show = self.open_session({"sessionId": session_id})
        return {"sessionId": session_id, **show}

    def open_session(self, params: dict) -> dict:
        session_id = params.get("sessionId")
        branch_id = params.get("branchId") or MAIN_BRANCH
        if not isinstance(session_id, str) or not isinstance(branch_id, str):
            raise BridgeError("invalid_argument", "open_session needs sessionId and optional branchId")
        if self.running and (
            session_id != self.current_session_id
            or branch_id != (self.current_branch_id or MAIN_BRANCH)
        ):
            raise BridgeError(
                "busy",
                "A research turn is still running; cancel or wait before switching sessions or branches",
            )
        show = self.sessions.show(session_id, branch_id=branch_id)
        self.current_session_id = session_id
        self.current_branch_id = show["branch"]["id"]
        self.last_error = None
        show = self._inspect_show(show)
        self.show = show
        return self._nav_result(show)

    def refresh(self, params: dict) -> dict:
        if self.current_session_id is None:
            return self._nav_result(None)
        show = self.sessions.show(
            self.current_session_id,
            branch_id=self.current_branch_id or MAIN_BRANCH,
        )
        show = self._inspect_show(show)
        self.show = show
        self.current_branch_id = show["branch"]["id"]
        return self._nav_result(show)

    def switch_branch(self, params: dict) -> dict:
        branch_id = params.get("branchId")
        if not isinstance(branch_id, str):
            raise BridgeError("invalid_argument", "switch_branch needs branchId")
        if self.running:
            raise BridgeError("busy", "A research turn is still running; cancel or wait before switching branches")
        if self.current_session_id is None:
            raise BridgeError("invalid_state", "Open a research session first")
        return self.open_session({"sessionId": self.current_session_id, "branchId": branch_id})

    def fork_branch(self, params: dict) -> dict:
        from_turn_id = params.get("fromTurnId")
        name = params.get("name")
        if type(from_turn_id) is not int:
            raise BridgeError("invalid_argument", "fork_branch needs an integer fromTurnId")
        if name is not None and not isinstance(name, str):
            raise BridgeError("invalid_argument", "branch name must be a string")
        if self.running:
            raise BridgeError("busy", "A research turn is still running; cancel or wait before creating a branch")
        if self.current_session_id is None:
            raise BridgeError("invalid_state", "Open a research session first")
        created = self.sessions.fork(
            self.current_session_id,
            self.current_branch_id or MAIN_BRANCH,
            from_turn_id,
            name,
        )
        show = self.open_session({"sessionId": self.current_session_id, "branchId": created["id"]})
        return {"branch": created, **show}

    # --- streaming turns ------------------------------------------------------------

    def send(self, params: dict) -> dict:
        if self._closed:
            raise BridgeError("invalid_state", "The TUI bridge is closed")
        prompt = params.get("prompt")
        request_id = params.get("requestId")
        if self.current_session_id is None:
            raise BridgeError("invalid_state", "Open or create a research session first")
        if self.running:
            raise BridgeError("busy", "A research turn is still running; cancel or wait before sending another message")
        if not isinstance(prompt, str) or not prompt.strip():
            raise BridgeError("invalid_argument", "Provide a non-empty research message")
        if request_id is not None and (not isinstance(request_id, str) or not request_id.strip()):
            raise BridgeError("invalid_argument", "requestId must be a non-empty string")
        identifier = request_id or self._request_id_factory()
        session_id = self.current_session_id
        branch_id = self.current_branch_id or MAIN_BRANCH
        cancel_event = threading.Event()
        with self._lock:
            self._cancel_event = cancel_event
            self._running = True
            self._cancelling = False
            self.last_error = None
        worker = threading.Thread(
            target=self._run_turn,
            args=(session_id, branch_id, identifier, prompt, cancel_event),
            name=f"alphax-tui-bridge-turn-{identifier[:8]}",
            daemon=True,
        )
        self._worker = worker
        worker.start()
        return {"requestId": identifier}

    def _run_turn(self, session_id, branch_id, request_id, prompt, cancel_event):
        def observe(event: AgentEvent):
            self.emit_event({
                "event": "agent_event",
                "requestId": request_id,
                "kind": event.kind,
                "data": event.data,
            })

        result = None
        error = None
        try:
            result = self.sessions.send(
                session_id,
                request_id,
                prompt,
                branch_id=branch_id,
                model=self.model,
                on_event=observe,
                is_cancelled=cancel_event.is_set,
            )
        except Exception as exc:  # noqa: BLE001 - report to the TUI instead of killing the worker
            error = str(exc) or exc.__class__.__name__
            with self._lock:
                self.last_error = error
        finally:
            with self._lock:
                self._running = False
                self._cancelling = False
                self._cancel_event = None
        if error is not None:
            self.emit_event({"event": "turn_failed", "requestId": request_id, "error": error})
        else:
            self.emit_event({"event": "turn_finished", "requestId": request_id, "result": result})

    def cancel(self, params: dict) -> dict:
        with self._lock:
            if not self._running or self._cancel_event is None:
                return {"cancelled": False}
            self._cancelling = True
            self._cancel_event.set()
            return {"cancelled": True}

    # --- evaluations ----------------------------------------------------------------

    def start_evaluation(self, params: dict) -> dict:
        if self._closed:
            raise BridgeError("invalid_state", "The TUI bridge is closed")
        evaluation_id = params.get("evaluationId")
        if not isinstance(evaluation_id, str) or not evaluation_id:
            raise BridgeError("invalid_argument", "start_evaluation needs evaluationId")
        if self.current_session_id is None:
            raise BridgeError("invalid_state", "Open a research session first")
        if self.evaluation_running:
            raise BridgeError("busy", "An evaluation is already running; wait for it to finish")
        session_id = self.current_session_id
        with self._lock:
            self._evaluation_running = True
            self.last_error = None
        worker = threading.Thread(
            target=self._run_evaluation,
            args=(session_id, evaluation_id),
            name=f"alphax-tui-bridge-evaluation-{evaluation_id[:8]}",
            daemon=True,
        )
        self._evaluation_worker = worker
        worker.start()
        return {"evaluationId": evaluation_id}

    def retry_evaluation(self, params: dict) -> dict:
        return self.start_evaluation(params)

    def _run_evaluation(self, session_id, evaluation_id):
        result = None
        error = None
        try:
            result = self.sessions.evaluate(session_id, evaluation_id, self.evaluator)
        except Exception as exc:  # noqa: BLE001 - reported through protocol event
            error = str(exc) or exc.__class__.__name__
            with self._lock:
                self.last_error = error
        finally:
            with self._lock:
                self._evaluation_running = False
        if error is not None:
            self.emit_event({"event": "evaluation_failed", "evaluationId": evaluation_id, "error": error})
        else:
            self.emit_event({"event": "evaluation_finished", "evaluationId": evaluation_id, "result": result})

    # --- experiment registry ----------------------------------------------------------

    def _require_open(self) -> None:
        if self._closed:
            raise BridgeError("invalid_state", "The TUI bridge is closed")

    def _require_idle(self, action: str) -> None:
        if self.running:
            raise BridgeError(
                "busy",
                f"A research turn is still running; cancel or wait before {action}",
            )

    @staticmethod
    def _required_text(params: dict, key: str) -> str:
        value = params.get(key)
        if not isinstance(value, str) or not value.strip():
            raise BridgeError("invalid_argument", f"{key} must be a non-empty string")
        return value

    @staticmethod
    def _required_revision(params: dict, key: str) -> int:
        value = params.get(key)
        if type(value) is not int or value <= 0:
            raise BridgeError("invalid_argument", f"{key} must be a positive integer")
        return value

    def list_experiments(self, params: dict) -> list[dict]:
        self._require_open()
        session_id = params.get("sessionId")
        if session_id is not None and (
                not isinstance(session_id, str) or not session_id.strip()):
            raise BridgeError("invalid_argument", "sessionId must be a non-empty string")
        query = params.get("query", "")
        if not isinstance(query, str):
            raise BridgeError("invalid_argument", "query must be a string")
        plan_status = params.get("planStatus")
        if plan_status is not None and (
                not isinstance(plan_status, str) or not plan_status.strip()):
            raise BridgeError("invalid_argument", "planStatus must be a non-empty string")
        return self.sessions.list_experiments(
            session_id=session_id, query=query, plan_status=plan_status,
        )

    def get_experiment(self, params: dict) -> dict:
        self._require_open()
        experiment_id = self._required_text(params, "experimentId")
        return self.sessions.get_experiment(experiment_id)

    def approve_plan(self, params: dict) -> dict:
        self._require_open()
        experiment_id = self._required_text(params, "experimentId")
        revision = self._required_revision(params, "revision")
        self._require_idle("approving a research plan")
        return self.sessions.approve_plan(experiment_id, revision)

    def edit_plan(self, params: dict) -> dict:
        self._require_open()
        experiment_id = self._required_text(params, "experimentId")
        base_revision = self._required_revision(params, "baseRevision")
        patch = params.get("patch")
        if not isinstance(patch, dict):
            raise BridgeError("invalid_argument", "patch must be a JSON object")
        self._require_idle("editing a research plan")
        return self.sessions.edit_plan(experiment_id, base_revision, patch)

    def reject_plan(self, params: dict) -> dict:
        self._require_open()
        experiment_id = self._required_text(params, "experimentId")
        revision = self._required_revision(params, "revision")
        self._require_idle("rejecting a research plan")
        return self.sessions.reject_plan(experiment_id, revision)

    def reproduce_experiment(self, params: dict) -> dict:
        self._require_open()
        experiment_id = self._required_text(params, "experimentId")
        target_session_id = params.get("targetSessionId")
        if target_session_id is not None and (
                not isinstance(target_session_id, str) or not target_session_id.strip()):
            raise BridgeError("invalid_argument", "targetSessionId must be a non-empty string")
        self._require_idle("reproducing an experiment")
        return self.sessions.reproduce_experiment(
            experiment_id, target_session_id=target_session_id,
        )

    def compare_experiments(self, params: dict) -> dict:
        self._require_open()
        experiment_ids = params.get("experimentIds")
        if not isinstance(experiment_ids, list) or len(experiment_ids) != 2:
            raise BridgeError(
                "invalid_argument",
                "experimentIds must contain exactly two experiment IDs",
            )
        if any(not isinstance(item, str) or not item.strip() for item in experiment_ids):
            raise BridgeError(
                "invalid_argument", "experimentIds must contain non-empty strings",
            )
        return self.sessions.compare_experiments(experiment_ids)

    # --- lifecycle/protocol ---------------------------------------------------------

    def close(self, params: dict | None = None) -> dict:
        self.cancel({})
        deadline = monotonic() + 2.0
        for worker in (self._worker, self._evaluation_worker):
            if worker is None or not worker.is_alive():
                continue
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            worker.join(remaining)
        self._closed = True
        return {}

    _METHODS = {
        "list_sessions": "list_sessions",
        "create_session": "create_session",
        "open_session": "open_session",
        "refresh": "refresh",
        "switch_branch": "switch_branch",
        "fork_branch": "fork_branch",
        "send": "send",
        "cancel": "cancel",
        "start_evaluation": "start_evaluation",
        "retry_evaluation": "retry_evaluation",
        "list_experiments": "list_experiments",
        "get_experiment": "get_experiment",
        "approve_plan": "approve_plan",
        "edit_plan": "edit_plan",
        "reject_plan": "reject_plan",
        "reproduce_experiment": "reproduce_experiment",
        "compare_experiments": "compare_experiments",
        "close": "close",
    }

    def handle(self, request: dict) -> dict:
        identifier = request.get("id") if isinstance(request, dict) else None
        if not isinstance(request, dict) or not isinstance(identifier, str):
            return {"id": identifier, "ok": False, "error": {"code": "invalid_request",
                                                              "message": "Request needs string id"}}
        method = request.get("method")
        if not isinstance(method, str):
            return {"id": identifier, "ok": False, "error": {"code": "invalid_request",
                                                              "message": "Request needs string method"}}
        params = request.get("params", {})
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return {"id": identifier, "ok": False, "error": {"code": "invalid_argument",
                                                              "message": "params must be an object"}}
        if method not in self._METHODS:
            return {"id": identifier, "ok": False, "error": {"code": "unknown_method",
                                                              "message": f"Unknown bridge method: {method}"}}
        try:
            result = getattr(self, self._METHODS[method])(params)
            return {"id": identifier, "ok": True, "result": result}
        except BridgeError as error:
            return {"id": identifier, "ok": False, "error": {"code": error.code, "message": error.message}}
        except RunLockBusy as error:
            return {"id": identifier, "ok": False, "error": {"code": "lock_busy", "message": str(error)}}
        except (ValueError, KeyError, TypeError) as error:
            return {"id": identifier, "ok": False, "error": {"code": "invalid_argument", "message": str(error)}}
        except (OSError, sqlite3.Error) as error:
            return {"id": identifier, "ok": False, "error": {"code": "store_error", "message": str(error)}}
        except Exception as error:  # noqa: BLE001 - keep protocol alive with actionable message
            return {"id": identifier, "ok": False, "error": {"code": "internal_error", "message": str(error)}}

    def serve(self, stdin, stdout) -> int:
        write_lock = threading.Lock()

        def write_payload(payload: dict):
            line = json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n"
            with write_lock:
                stdout.write(line)
                stdout.flush()

        previous_emit = self._emit
        self._emit = write_payload
        try:
            for raw_line in stdin:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    request = json.loads(line)
                except ValueError as error:
                    write_payload({"id": None, "ok": False, "error": {
                        "code": "invalid_json", "message": str(error)}})
                    continue
                response = self.handle(request)
                write_payload(response)
                if isinstance(request, dict) and request.get("method") == "close":
                    break
            return 0
        finally:
            try:
                self.close()
            finally:
                self._emit = previous_emit


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args(argv)
    for stream in (sys.stdin, sys.stdout):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8")
            except (OSError, ValueError):
                pass
    try:
        bridge = TuiBridge(args.store)
    except Exception as error:  # noqa: BLE001 - stderr diagnostic, protocol stdout untouched
        print(str(error), file=sys.stderr)
        return 2
    return bridge.serve(sys.stdin, sys.stdout)


if __name__ == "__main__":
    raise SystemExit(main())
