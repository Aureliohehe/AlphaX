"""Headless action/state controller for the research session TUI."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import queue
import threading
from uuid import uuid4

from alphax.checkpoint import RunLockBusy, lock_run
from alphax.research_agent import AgentEvent
from alphax.research_branches import MAIN_BRANCH
from alphax.research_session import ResearchSessions


class TuiError(RuntimeError):
    """Actionable controller error shown to the researcher."""


class TuiBusyError(TuiError):
    """Raised when an action conflicts with a running turn or evaluation."""


@dataclass(frozen=True)
class ControllerEvent:
    kind: str
    event: AgentEvent | None = None
    result: dict | None = None
    error: str | None = None


def _default_evaluator(scope, pair):
    from research_pair import evaluate_pair

    return evaluate_pair(scope, pair)


class TuiController:
    def __init__(
        self,
        store: Path,
        *,
        sessions: ResearchSessions | None = None,
        model=None,
        evaluator=None,
        request_id_factory=None,
    ):
        self.store = Path(store)
        self.sessions = sessions if sessions is not None else ResearchSessions(self.store)
        self.model = model
        self.evaluator = evaluator if evaluator is not None else _default_evaluator
        self._request_id_factory = request_id_factory or (lambda: uuid4().hex)
        self.current_session_id: str | None = None
        self.current_branch_id: str | None = None
        self.show: dict | None = None
        self.active_request_id: str | None = None
        self.active_prompt: str | None = None
        self.active_evaluation_id: str | None = None
        self.last_error: str | None = None
        self.external_busy = False
        self._closed = False
        self._queue: queue.Queue[ControllerEvent] = queue.Queue()
        self._lock = threading.Lock()
        self._cancel_event: threading.Event | None = None
        self._running = False
        self._cancelling = False
        self._evaluation_running = False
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

    @property
    def closed(self) -> bool:
        return self._closed

    def list_sessions(self, query: str = "") -> list[dict]:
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

    def create_session(self, config: dict, base_dir: Path, model_config: dict) -> str:
        from research_pair import prepare_scope

        scope = prepare_scope(config, Path(base_dir))
        session_id = self.sessions.create(scope, model_config)
        self.open_session(session_id)
        return session_id

    def open_session(self, session_id: str, branch_id: str | None = None) -> dict:
        selected_branch = branch_id or MAIN_BRANCH
        if self.running and (
            session_id != self.current_session_id
            or selected_branch != (self.current_branch_id or MAIN_BRANCH)
        ):
            raise TuiBusyError(
                "A research turn is still running; cancel or wait before switching sessions or branches"
            )
        show = self.sessions.show(session_id, branch_id=selected_branch)
        self.current_session_id = session_id
        self.current_branch_id = show["branch"]["id"]
        self.last_error = None
        show = self._inspect_show(show)
        self.show = show
        return show

    _EXTERNAL_PREFIX = "会话被其他进程占用，无法恢复或写入："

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
        except Exception:  # noqa: BLE001 - keep the last good snapshot readable
            return show
        if self.last_error and self.last_error.startswith(self._EXTERNAL_PREFIX):
            self.last_error = None
        return refreshed

    def refresh(self) -> dict | None:
        if self.current_session_id is None:
            return None
        show = self.sessions.show(
            self.current_session_id,
            branch_id=self.current_branch_id or MAIN_BRANCH,
        )
        show = self._inspect_show(show)
        self.show = show
        self.current_branch_id = show["branch"]["id"]
        return show

    def switch_branch(self, branch_id: str) -> dict:
        if self.running:
            raise TuiBusyError("A research turn is still running; cancel or wait before switching branches")
        if self.current_session_id is None:
            raise TuiError("Open a research session first")
        return self.open_session(self.current_session_id, branch_id=branch_id)

    def fork_branch(self, from_turn_id: int, name: str | None = None) -> dict:
        if self.running:
            raise TuiBusyError("A research turn is still running; cancel or wait before creating a branch")
        if self.current_session_id is None:
            raise TuiError("Open a research session first")
        created = self.sessions.fork(
            self.current_session_id,
            self.current_branch_id or MAIN_BRANCH,
            from_turn_id,
            name,
        )
        self.open_session(self.current_session_id, branch_id=created["id"])
        return created

    def send(self, prompt: str, *, request_id: str | None = None) -> str:
        if self._closed:
            raise TuiError("The TUI controller is closed")
        if self.current_session_id is None:
            raise TuiError("Open or create a research session first")
        if self.running:
            raise TuiBusyError("A research turn is still running; cancel or wait before sending another message")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Provide a non-empty research message")
        identifier = request_id or self._request_id_factory()
        session_id = self.current_session_id
        branch_id = self.current_branch_id or MAIN_BRANCH
        cancel_event = threading.Event()
        with self._lock:
            self._cancel_event = cancel_event
            self._running = True
            self._cancelling = False
            self.active_request_id = identifier
            self.active_prompt = prompt
            self.last_error = None
        worker = threading.Thread(
            target=self._run_turn,
            args=(session_id, branch_id, identifier, prompt, cancel_event),
            name=f"alphax-tui-turn-{identifier[:8]}",
            daemon=True,
        )
        self._worker = worker
        worker.start()
        return identifier

    def _run_turn(self, session_id, branch_id, identifier, prompt, cancel_event):
        def observe(event: AgentEvent):
            self._queue.put(ControllerEvent("agent_event", event=event))

        try:
            result = self.sessions.send(
                session_id,
                identifier,
                prompt,
                branch_id=branch_id,
                model=self.model,
                on_event=observe,
                is_cancelled=cancel_event.is_set,
            )
            self._queue.put(ControllerEvent("turn_finished", result=result))
        except Exception as error:  # noqa: BLE001 - surfaced to the TUI instead of crashing its worker
            message = str(error) or error.__class__.__name__
            with self._lock:
                self.last_error = message
            self._queue.put(ControllerEvent("turn_failed", error=message))
        finally:
            with self._lock:
                self._running = False
                self._cancelling = False
                self._cancel_event = None

    def cancel(self) -> bool:
        with self._lock:
            if not self._running or self._cancel_event is None:
                return False
            self._cancelling = True
            self._cancel_event.set()
            return True

    def start_evaluation(self, evaluation_id: str) -> str:
        if self._closed:
            raise TuiError("The TUI controller is closed")
        if self.current_session_id is None:
            raise TuiError("Open a research session first")
        if self.evaluation_running:
            raise TuiBusyError("An evaluation is already running; wait for it to finish")
        identifier = str(evaluation_id)
        session_id = self.current_session_id
        with self._lock:
            self._evaluation_running = True
            self.active_evaluation_id = identifier
            self.last_error = None
        worker = threading.Thread(
            target=self._run_evaluation,
            args=(session_id, identifier),
            name=f"alphax-tui-evaluation-{identifier[:8]}",
            daemon=True,
        )
        self._evaluation_worker = worker
        worker.start()
        return identifier

    def retry_evaluation(self, evaluation_id: str) -> str:
        return self.start_evaluation(evaluation_id)

    def _run_evaluation(self, session_id, evaluation_id):
        try:
            result = self.sessions.evaluate(session_id, evaluation_id, self.evaluator)
            self._queue.put(ControllerEvent("evaluation_finished", result=result))
        except Exception as error:  # noqa: BLE001 - surfaced to the TUI instead of killing its worker
            message = str(error) or error.__class__.__name__
            with self._lock:
                self.last_error = message
            self._queue.put(ControllerEvent("evaluation_failed", error=message))
        finally:
            with self._lock:
                self._evaluation_running = False

    def poll_events(self) -> list[ControllerEvent]:
        events = []
        refresh_needed = False
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            events.append(item)
            if item.kind in ("turn_finished", "turn_failed", "evaluation_finished", "evaluation_failed"):
                refresh_needed = True
            if item.error is not None and item.kind in ("turn_failed", "evaluation_failed"):
                self.last_error = item.error
        if refresh_needed and self.current_session_id is not None:
            try:
                self.refresh()
            except Exception as error:  # noqa: BLE001 - keep the last good snapshot visible
                self.last_error = str(error) or error.__class__.__name__
        return events

    def wait_for_idle(self, timeout: float = 10.0) -> bool:
        worker = self._worker
        if worker is None:
            return not self.running
        worker.join(timeout)
        return not worker.is_alive()

    def wait_for_evaluation(self, timeout: float = 30.0) -> bool:
        worker = self._evaluation_worker
        if worker is None:
            return not self.evaluation_running
        worker.join(timeout)
        return not worker.is_alive()

    def close(self, timeout: float = 2.0) -> bool:
        self.cancel()
        from time import monotonic

        deadline = monotonic() + max(0.0, timeout)
        for worker in (self._worker, self._evaluation_worker):
            if worker is None or not worker.is_alive():
                continue
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            worker.join(remaining)
        self._closed = True
        alive = [worker for worker in (self._worker, self._evaluation_worker)
                 if worker is not None and worker.is_alive()]
        return not alive
