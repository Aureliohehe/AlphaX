"""Local persistent research sessions and queued pair evaluations."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from uuid import uuid4

from .agent_model import ChatCompletionsModel
from .checkpoint import RunLockBusy, lock_run, publish_json
from .factor_dsl import canonical_expression
from .miner_memory import MinerMemory, digest, encode, utc_now
from .research_agent import AgentEvent, Message, ResearchContext, Tool, ToolCall, research_tools, run_agent


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, model TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS turns(
    id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
    request_id TEXT NOT NULL, prompt TEXT NOT NULL, status TEXT NOT NULL, reason TEXT,
    messages TEXT, started_at TEXT NOT NULL, finished_at TEXT, UNIQUE(session_id, request_id)
);
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY, turn_id INTEGER NOT NULL REFERENCES turns(id),
    kind TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_turn ON events(turn_id, id);
CREATE TABLE IF NOT EXISTS evaluations(
    session_id TEXT NOT NULL REFERENCES sessions(id), id TEXT NOT NULL, pair TEXT NOT NULL,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, reason TEXT, PRIMARY KEY(session_id, id)
);
"""

_HISTORY_TURNS = 8
_HISTORY_BYTES = 32 * 1024
_PAIR_VERSION = 1


def _message(data):
    return Message(data["role"], data["content"], tuple(ToolCall(**call) for call in data["tool_calls"]),
                   data["tool_call_id"])


def _configured_model(config):
    if config["base_url"]:
        return ChatCompletionsModel(config["name"], config["base_url"], os.getenv("ALPHAX_LLM_API_KEY", ""))
    return ChatCompletionsModel.deepseek(config["name"], os.getenv("DEEPSEEK_API_KEY", ""))


class ResearchSessions:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.root / "sessions.sqlite3", timeout=15)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def create(self, scope: dict, model: dict) -> str:
        if (set(model) != {"name", "base_url"} or not isinstance(model["name"], str)
                or not model["name"].strip() or not isinstance(model["base_url"], str)):
            raise ValueError("Model configuration requires only name and base_url")
        base_url = model["base_url"].rstrip("/")
        if base_url:
            url = urlsplit(base_url)
            if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                    or url.password is not None or url.query or url.fragment or any(c.isspace() for c in base_url)):
                raise ValueError("Base URL must be HTTP(S) without credentials, query or fragment")
            _ = url.port
        model = {"name": model["name"].strip(), "base_url": base_url}
        session_id = uuid4().hex
        with self._db() as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (session_id, encode(scope), encode(model), utc_now()))
        return session_id

    def list_sessions(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM sessions ORDER BY created_at DESC, id DESC").fetchall()
        return [self._session_record(row) for row in rows]

    @staticmethod
    def _session_record(row):
        return dict(row) | {"scope": json.loads(row["scope"]), "model": json.loads(row["model"])}

    def session(self, session_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown research session")
        return self._session_record(row)

    def _directory(self, session_id):
        directory = self.root / "sessions" / session_id
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def _interrupt_turns(self, session_id):
        reason = "Previous process ended before committing a reply"
        with self._db() as db:
            turns = db.execute("SELECT id FROM turns WHERE session_id=? AND status='running'",
                               (session_id,)).fetchall()
            db.execute(
                """UPDATE turns SET status = 'interrupted', reason = ?, finished_at = ?
                   WHERE session_id = ? AND status = 'running'""",
                (reason, utc_now(), session_id),
            )
            db.executemany("INSERT INTO events(turn_id,kind,data) VALUES(?,'run_finished',?)", (
                (turn["id"], encode({"status": "interrupted", "reason": reason})) for turn in turns
            ))

    def _history(self, session_id):
        with self._db() as db:
            rows = db.execute(
                """SELECT messages FROM turns WHERE session_id = ? AND status = 'completed'
                   ORDER BY id DESC LIMIT ?""", (session_id, _HISTORY_TURNS),
            ).fetchall()
        budget = _HISTORY_BYTES
        turns = []
        for row in rows:
            budget -= len(row["messages"].encode("utf-8"))
            if budget < 0:
                break
            turns.append(json.loads(row["messages"]))
        return tuple(_message(message) for turn in reversed(turns) for message in turn)

    def _existing_turn(self, session_id, request_id, prompt):
        with self._db() as db:
            row = db.execute("SELECT * FROM turns WHERE session_id = ? AND request_id = ?",
                             (session_id, request_id)).fetchone()
        if row is not None and row["prompt"] != prompt:
            raise ValueError("Request ID already belongs to different user input")
        return row

    @staticmethod
    def _turn(row):
        data = dict(row)
        data["messages"] = json.loads(row["messages"]) if row["messages"] else []
        data["answer"] = data["messages"][-1]["content"] if row["status"] == "completed" else None
        return data

    def turn(self, session_id, request_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM turns WHERE session_id=? AND request_id=?",
                             (session_id, request_id)).fetchone()
        return self._turn(row) if row is not None else None

    def has_running_turn(self, session_id):
        with self._db() as db:
            return db.execute("SELECT 1 FROM turns WHERE session_id=? AND status='running' LIMIT 1",
                              (session_id,)).fetchone() is not None

    def turn_events(self, session_id, request_id, after=0):
        with self._db() as db:
            rows = db.execute(
                """SELECT e.id,e.kind,e.data FROM events e JOIN turns t ON t.id=e.turn_id
                   WHERE t.session_id=? AND t.request_id=? AND e.id>? ORDER BY e.id""",
                (session_id, request_id, after),
            ).fetchall()
        return [{"id": row["id"], "kind": row["kind"], "data": json.loads(row["data"])} for row in rows]

    def recover_turns(self, session_id):
        try:
            with lock_run(self._directory(session_id)):
                self._interrupt_turns(session_id)
        except RunLockBusy:
            pass

    def send(self, session_id: str, request_id: str, prompt: str, *, model=None, on_event=None,
             is_cancelled=lambda: False) -> dict:
        if not request_id.strip() or len(request_id) > 128 or not prompt.strip() or len(prompt.encode()) > _HISTORY_BYTES:
            raise ValueError("Provide a request ID of at most 128 characters and a message of at most 32 KiB")
        session = self.session(session_id)
        try:
            with lock_run(self._directory(session_id)):
                self._interrupt_turns(session_id)
                existing = self._existing_turn(session_id, request_id, prompt)
                if existing is not None:
                    return self._turn(existing)
                return self._send_new(session, request_id, prompt, model, on_event, is_cancelled)
        except RunLockBusy:
            existing = self._existing_turn(session_id, request_id, prompt)
            if existing is None:
                raise
            return self._turn(existing)

    def _send_new(self, session, request_id, prompt, model, on_event, is_cancelled):
        session_id = session["id"]
        history = self._history(session_id)
        with self._db() as db:
            cursor = db.execute(
                """INSERT INTO turns(session_id,request_id,prompt,status,started_at)
                   VALUES(?,?,?,'running',?)""", (session_id, request_id, prompt, utc_now()),
            )
            turn_id = cursor.lastrowid

        def observe(event):
            if event.kind not in ("text_delta", "run_finished"):
                with self._db() as db:
                    db.execute("INSERT INTO events(turn_id,kind,data) VALUES(?,?,?)",
                               (turn_id, event.kind, encode(event.data)))
            if on_event is not None and event.kind != "run_finished":
                on_event(event)

        try:
            scope = session["scope"]
            start, end = scope["windows"]["train"]
            context = ResearchContext(
                date.fromisoformat(scope["as_of"]), tuple(scope["features"]),
                f"Market {scope['market']}, universe {scope['universe']}, training window {start} to {end}. "
                "Pair evaluations use mature training labels only. "
                "A queued experiment has no metrics until it is executed. Cite its ID when reporting actual results.",
            )
            result = run_agent(
                _configured_model(session["model"]) if model is None else model,
                (*history, Message("user", prompt)), context,
                tools=self._tools(session_id, scope, context), on_event=observe, is_cancelled=is_cancelled,
            )
            messages = [asdict(message) for message in result.messages[len(history):]]
            terminal = self._finish_turn(turn_id, result.status, result.reason, messages,
                                         model_calls=result.model_calls, tool_calls=result.tool_calls)
        except KeyboardInterrupt:
            terminal = self._finish_turn(turn_id, "interrupted", "User interrupted the run", [])
        except Exception:
            self._finish_turn(turn_id, "failed", "Run stopped before committing a reply", [])
            raise
        if on_event is not None:
            on_event(terminal)
        return self._turn(self._existing_turn(session_id, request_id, prompt))

    def _finish_turn(self, turn_id, status, reason, messages, **counts):
        payload = {"status": status, "reason": reason, **counts}
        with self._db() as db:
            db.execute("UPDATE turns SET status=?,reason=?,messages=?,finished_at=? WHERE id=?",
                       (status, reason, encode(messages), utc_now(), turn_id))
            db.execute("INSERT INTO events(turn_id,kind,data) VALUES(?,'run_finished',?)",
                       (turn_id, encode(payload)))
        return AgentEvent("run_finished", payload)

    def _tools(self, session_id, scope, context):
        def recall(_arguments):
            path = scope["memory_db"]
            evidence = MinerMemory(Path(path), read_only=True).recall(
                scope, context.features, {}, 6, training_only=True,
            ) if path else []
            return {"evidence": evidence, "memory_configured": bool(path)}

        def submit(arguments):
            pair = {role: canonical_expression(arguments[role], context.features) for role in ("control", "variant")}
            if pair["control"] == pair["variant"]:
                raise ValueError("Control and variant must be different expressions")
            evaluation_id = digest([_PAIR_VERSION, session_id, pair])
            with self._db() as db:
                db.execute("""INSERT INTO evaluations(session_id,id,pair,status) VALUES(?,?,?,'queued')
                              ON CONFLICT(session_id,id) DO NOTHING""", (session_id, evaluation_id, encode(pair)))
            return self.get_evaluation(session_id, evaluation_id)

        def get(arguments):
            evaluation_id = arguments["evaluation"].get("id")
            if not isinstance(evaluation_id, str):
                raise ValueError("Provide evaluation.id")
            return self.get_evaluation(session_id, evaluation_id)

        return (
            *research_tools(context),
            Tool("recall_evidence", "Read up to six compatible training evidence records.", (), recall),
            Tool("submit_pair_evaluation", "Queue a training diagnostic for two factor ASTs. "
                 "Pass the original AST in control and the alternative AST in variant.",
                 ("control", "variant"), submit),
            Tool("get_pair_evaluation", "Read queued status or published metrics. Pass evaluation with its id field.",
                 ("evaluation",), get),
        )

    def _evaluation(self, session_id, evaluation_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM evaluations WHERE session_id=? AND id=?",
                             (session_id, evaluation_id)).fetchone()
        if row is None:
            raise ValueError("Unknown evaluation in this session")
        return row

    def _evaluation_directory(self, session_id, evaluation_id):
        return self.root / "sessions" / session_id / "evaluations" / evaluation_id

    def _evaluation_state(self, session_id, evaluation_id, status, reason=None):
        with self._db() as db:
            db.execute("""UPDATE evaluations SET status=?,reason=?,attempts=attempts+?
                          WHERE session_id=? AND id=?""",
                       (status, reason, int(status == "running"), session_id, evaluation_id))

    def _published(self, directory, row):
        path = directory / "result.json"
        if not path.exists():
            if row["status"] == "completed":
                raise ValueError("Published evaluation artifact is missing")
            return None
        result = json.loads(path.read_text(encoding="utf-8"))
        if (result.get("evaluation_id") != row["id"] or result.get("schema_version") != _PAIR_VERSION
                or result.get("pair") != json.loads(row["pair"])):
            raise ValueError("Published evaluation does not match its registered pair")
        return result

    @staticmethod
    def _evaluation_summary(row, result):
        return {"evaluation_id": row["id"], "status": "completed" if result is not None else row["status"],
                "attempts": row["attempts"], "reason": None if result is not None else row["reason"],
                "pair": json.loads(row["pair"]), "result": result}

    def get_evaluation(self, session_id, evaluation_id):
        row = self._evaluation(session_id, evaluation_id)
        directory = self._evaluation_directory(session_id, evaluation_id)
        result = self._published(directory, row)
        if result is None and row["status"] == "running":
            try:
                with lock_run(directory):
                    row = self._evaluation(session_id, evaluation_id)
                    result = self._published(directory, row)
                    if result is None and row["status"] == "running":
                        self._evaluation_state(session_id, evaluation_id, "interrupted", "Previous execution stopped")
                        row = self._evaluation(session_id, evaluation_id)
            except RunLockBusy:
                pass
        return self._evaluation_summary(row, result)

    def evaluate(self, session_id, evaluation_id, evaluator):
        session = self.session(session_id)
        self._evaluation(session_id, evaluation_id)
        directory = self._evaluation_directory(session_id, evaluation_id)
        directory.mkdir(parents=True, exist_ok=True)
        with lock_run(directory):
            row = self._evaluation(session_id, evaluation_id)
            result = self._published(directory, row)
            if result is None:
                self._evaluation_state(session_id, evaluation_id, "running")
                try:
                    pair = json.loads(row["pair"])
                    metrics = evaluator(session["scope"], pair)
                    result = metrics | {"schema_version": _PAIR_VERSION, "evaluation_id": evaluation_id, "pair": pair}
                    publish_json(directory / "result.json", result)
                except KeyboardInterrupt:
                    self._evaluation_state(session_id, evaluation_id, "interrupted", "Evaluation interrupted")
                    raise
                except Exception as error:
                    self._evaluation_state(session_id, evaluation_id, "failed", str(error))
                    raise
            self._evaluation_state(session_id, evaluation_id, "completed")
            row = self._evaluation(session_id, evaluation_id)
        return self._evaluation_summary(row, result) | {"artifact": str(directory / "result.json")}

    def show(self, session_id):
        session = self.session(session_id)
        self.recover_turns(session_id)
        with self._db() as db:
            turns = []
            for row in db.execute("SELECT * FROM turns WHERE session_id=? ORDER BY id", (session_id,)):
                turn = self._turn(row)
                turn["events"] = [
                    {"id": event["id"], "kind": event["kind"], "data": json.loads(event["data"])}
                    for event in db.execute("SELECT * FROM events WHERE turn_id=? ORDER BY id", (row["id"],))
                ]
                turns.append(turn)
            evaluation_ids = [row["id"] for row in db.execute(
                "SELECT id FROM evaluations WHERE session_id=? ORDER BY rowid", (session_id,),
            )]
        return session | {"turns": turns, "evaluations": [
            self.get_evaluation(session_id, evaluation_id) for evaluation_id in evaluation_ids
        ]}
