"""Pure view projections for the research session TUI."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

from alphax.factor_dsl import render_expression
from alphax.research_agent import AgentEvent


_OSC = re.compile(r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)?")
_STRING = re.compile(r"(?:\x1b[P^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c)?")
_CSI = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?")
_ESC = re.compile(r"\x1b[@-Z\\-_]?")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0d\x0e-\x1f\x7f-\x9f]")


def sanitize_terminal_text(value: Any) -> str:
    """Remove terminal control sequences while keeping newlines and tabs."""
    if value is None:
        return ""
    text = str(value)
    text = _OSC.sub("", text)
    text = _STRING.sub("", text)
    text = _CSI.sub("", text)
    text = _ESC.sub("", text)
    return _CONTROL.sub("", text)


@dataclass(frozen=True)
class ToolCard:
    id: str
    name: str
    arguments: str
    output: str | None
    status: str


@dataclass(frozen=True)
class TurnView:
    turn_id: int | None
    prompt: str
    answer: str | None
    status: str
    reason: str | None
    tools: tuple[ToolCard, ...]
    compactions: tuple[dict, ...]


@dataclass(frozen=True)
class LiveTurn:
    prompt: str
    source_text: str = ""
    status: str = "running"
    reason: str | None = None
    tools: tuple[ToolCard, ...] = ()
    compactions: tuple[dict, ...] = ()
    model_calls: int = 0
    tool_calls: int = 0

    @property
    def text(self) -> str:
        return sanitize_terminal_text(self.source_text)


@dataclass(frozen=True)
class EvaluationCard:
    evaluation_id: str
    status: str
    attempts: int
    reason: str | None
    control: str
    variant: str
    horizons: dict
    unavailable: bool
    can_start: bool
    can_retry: bool


def _encode_output(output: Any) -> str | None:
    if output is None:
        return None
    if isinstance(output, str):
        return sanitize_terminal_text(output)
    try:
        return sanitize_terminal_text(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    except (TypeError, ValueError):
        return sanitize_terminal_text(str(output))


def _tool_cards(events: list[dict], terminal_status: str | None = None) -> tuple[ToolCard, ...]:
    ordered: list[ToolCard] = []

    def update(card: ToolCard) -> None:
        for index, current in enumerate(ordered):
            if current.id == card.id:
                ordered[index] = card
                return
        ordered.append(card)

    for event in events:
        kind = event.get("kind")
        data = event.get("data") or {}
        if kind == "tool_started":
            update(ToolCard(
                id=sanitize_terminal_text(data.get("id", "")),
                name=sanitize_terminal_text(data.get("name", "")),
                arguments=sanitize_terminal_text(data.get("arguments", "")),
                output=None,
                status="running",
            ))
        elif kind == "tool_finished":
            output = data.get("output")
            failed = isinstance(output, dict) and output.get("ok") is False
            update(ToolCard(
                id=sanitize_terminal_text(data.get("id", "")),
                name=sanitize_terminal_text(data.get("name", "")),
                arguments=next((card.arguments for card in ordered
                                if card.id == sanitize_terminal_text(data.get("id", ""))), ""),
                output=_encode_output(output),
                status="failed" if failed else "completed",
            ))
    if terminal_status and terminal_status != "running":
        ordered = [card if card.status != "running" else ToolCard(
            card.id, card.name, card.arguments, card.output, "incomplete",
        ) for card in ordered]
    return tuple(ordered)


def _compaction_events(events: list[dict]) -> tuple[dict, ...]:
    result = []
    for event in events:
        if event.get("kind") != "context_compacted":
            continue
        data = event.get("data") or {}
        result.append({
            "through_turn_id": data.get("through_turn_id"),
            "covered_turns": data.get("covered_turns"),
            "mode": sanitize_terminal_text(data.get("mode", "")),
            "usage": data.get("usage"),
        })
    return tuple(result)


def project_turns(show_data: dict) -> tuple[TurnView, ...]:
    turns = []
    for turn in show_data.get("turns", []):
        events = turn.get("events") or []
        answer = turn.get("answer")
        turns.append(TurnView(
            turn_id=turn.get("id"),
            prompt=sanitize_terminal_text(turn.get("prompt", "")),
            answer=sanitize_terminal_text(answer) if answer is not None else None,
            status=str(turn.get("status", "")),
            reason=sanitize_terminal_text(turn.get("reason")) if turn.get("reason") else None,
            tools=_tool_cards(events, turn.get("status")),
            compactions=_compaction_events(events),
        ))
    return tuple(turns)


def apply_live_event(live: LiveTurn, event: AgentEvent) -> LiveTurn:
    kind = event.kind
    data = event.data if isinstance(event.data, dict) else {}
    if kind == "run_started":
        return LiveTurn(prompt=live.prompt, source_text=live.source_text, status="running",
                        tools=live.tools, compactions=live.compactions,
                        model_calls=live.model_calls, tool_calls=live.tool_calls)
    if kind == "model_started":
        number = data.get("number")
        model_calls = max(live.model_calls, number) if isinstance(number, int) else live.model_calls
        return LiveTurn(prompt=live.prompt, source_text=live.source_text, status=live.status,
                        reason=live.reason, tools=live.tools, compactions=live.compactions,
                        model_calls=model_calls, tool_calls=live.tool_calls)
    if kind == "text_delta":
        return LiveTurn(prompt=live.prompt,
                        source_text=live.source_text + str(data.get("text", "")),
                        status=live.status, reason=live.reason, tools=live.tools,
                        compactions=live.compactions, model_calls=live.model_calls,
                        tool_calls=live.tool_calls)
    if kind in ("tool_started", "tool_finished"):
        # Existing cards keep their output; apply the new tool event to the matching card.
        tools = list(live.tools)
        data = dict(data)
        if kind == "tool_started":
            card = ToolCard(
                id=sanitize_terminal_text(data.get("id", "")),
                name=sanitize_terminal_text(data.get("name", "")),
                arguments=sanitize_terminal_text(data.get("arguments", "")),
                output=None,
                status="running",
            )
            tools = [item for item in tools if item.id != card.id] + [card]
        else:
            identifier = sanitize_terminal_text(data.get("id", ""))
            existing = next((item for item in tools if item.id == identifier), None)
            output = data.get("output")
            card = ToolCard(
                id=identifier,
                name=sanitize_terminal_text(data.get("name") or (existing.name if existing else "")),
                arguments=existing.arguments if existing else sanitize_terminal_text(data.get("arguments", "")),
                output=_encode_output(output),
                status="failed" if isinstance(output, dict) and output.get("ok") is False else "completed",
            )
            replaced = False
            updated = []
            for item in tools:
                if item.id == identifier:
                    updated.append(card)
                    replaced = True
                else:
                    updated.append(item)
            tools = updated if replaced else updated + [card]
        return LiveTurn(prompt=live.prompt, source_text=live.source_text, status=live.status,
                        reason=live.reason, tools=tuple(tools), compactions=live.compactions,
                        model_calls=live.model_calls, tool_calls=live.tool_calls)
    if kind == "context_compacted":
        return LiveTurn(prompt=live.prompt, source_text=live.source_text, status=live.status,
                        reason=live.reason, tools=live.tools,
                        compactions=live.compactions + ({
                            "through_turn_id": data.get("through_turn_id"),
                            "covered_turns": data.get("covered_turns"),
                            "mode": sanitize_terminal_text(data.get("mode", "")),
                            "usage": data.get("usage"),
                        },),
                        model_calls=live.model_calls, tool_calls=live.tool_calls)
    if kind == "run_finished":
        status = str(data.get("status") or live.status)
        reason = sanitize_terminal_text(data.get("reason")) if data.get("reason") else None
        model_calls = data.get("model_calls")
        tool_calls = data.get("tool_calls")
        return LiveTurn(prompt=live.prompt, source_text=live.source_text, status=status,
                        reason=reason, tools=live.tools, compactions=live.compactions,
                        model_calls=model_calls if isinstance(model_calls, int) else live.model_calls,
                        tool_calls=tool_calls if isinstance(tool_calls, int) else live.tool_calls)
    return live


def _render_pair(node: Any) -> str:
    if not isinstance(node, dict):
        return sanitize_terminal_text(node)
    try:
        return sanitize_terminal_text(render_expression(node))
    except (KeyError, TypeError, ValueError, RecursionError):
        return sanitize_terminal_text(json.dumps(node, ensure_ascii=False, sort_keys=True))


def _horizon(result: dict | None, name: str) -> dict:
    horizons = result.get("horizons") if isinstance(result, dict) else None
    raw = horizons.get(name) if isinstance(horizons, dict) else None
    if not isinstance(raw, dict):
        return {"paired_rows": None, "paired_sessions": None,
                "control": None, "variant": None, "delta": None, "reason": None}
    sample = raw.get("sample") if isinstance(raw.get("sample"), dict) else {}
    roles = {}
    for role in ("control", "variant"):
        metrics = raw.get(role) if isinstance(raw.get(role), dict) else {}
        roles[role] = {key: metrics.get(key) for key in ("rank_ic", "rank_icir", "turnover")}
    delta_raw = raw.get("variant_minus_control") if isinstance(raw.get("variant_minus_control"), dict) else {}
    delta = {key: delta_raw.get(key) for key in ("rank_ic", "rank_icir", "turnover")}
    reason = raw.get("reason")
    return {
        "paired_rows": sample.get("paired_rows"),
        "paired_sessions": sample.get("paired_sessions"),
        "control": roles["control"],
        "variant": roles["variant"],
        "delta": delta,
        "reason": sanitize_terminal_text(reason) if reason else None,
    }


def evaluation_cards(show_data: dict) -> tuple[EvaluationCard, ...]:
    cards = []
    for item in show_data.get("evaluations", []):
        status = str(item.get("status", ""))
        result = item.get("result") if isinstance(item.get("result"), dict) else None
        unavailable = status == "unavailable" or (status == "completed" and result is None)
        pair = item.get("pair") if isinstance(item.get("pair"), dict) else {}
        reason = item.get("reason")
        cards.append(EvaluationCard(
            evaluation_id=str(item.get("evaluation_id", "")),
            status=status,
            attempts=int(item.get("attempts") or 0),
            reason=sanitize_terminal_text(reason) if reason else None,
            control=_render_pair(pair.get("control")),
            variant=_render_pair(pair.get("variant")),
            horizons={"1d": _horizon(result, "1d"), "5d": _horizon(result, "5d")},
            unavailable=unavailable,
            can_start=status in {"queued", "failed", "interrupted"} and not unavailable,
            can_retry=status in {"failed", "interrupted"} and not unavailable,
        ))
    return tuple(cards)


def session_rows(sessions: list[dict]) -> list[dict]:
    rows = []
    for session in sessions:
        scope = session.get("scope") if isinstance(session.get("scope"), dict) else {}
        model = session.get("model") if isinstance(session.get("model"), dict) else {}
        universe = sanitize_terminal_text(scope.get("universe", ""))
        as_of = sanitize_terminal_text(scope.get("as_of", ""))
        created_at = sanitize_terminal_text(session.get("created_at", ""))
        session_id = sanitize_terminal_text(session.get("id", ""))
        model_name = sanitize_terminal_text(model.get("name", ""))
        rows.append({
            "session_id": session_id,
            "universe": universe,
            "as_of": as_of,
            "created_at": created_at,
            "model": model_name,
            "label": f"{universe} · {as_of} · {created_at}",
            "detail": f"{session_id[:8]} · {model_name}",
        })
    return rows


def branch_label(branch: dict) -> str:
    name = sanitize_terminal_text(branch.get("name") or branch.get("id") or "main")
    identifier = sanitize_terminal_text(branch.get("id") or "")
    return name if identifier in ("", "main") or name == identifier else f"{name}"


SLASH_COMMANDS = ("/sessions", "/new", "/branch", "/evals", "/theme", "/help", "/quit")


def parse_slash_command(text: str) -> str | None:
    stripped = text.strip()
    return stripped if stripped in SLASH_COMMANDS else None


def status_line(
    show_data: dict | None,
    *,
    running: bool,
    cancelling: bool,
    live: LiveTurn | None = None,
    message: str | None = None,
    sidebar_open: bool = False,
    columns: int | None = None,
) -> str:
    branch = "main"
    if isinstance(show_data, dict):
        branch = branch_label(show_data.get("branch") or {})
    if running:
        state = "正在取消" if cancelling else "运行中"
    else:
        state = "空闲"
    model_calls = live.model_calls if live is not None else 0
    tool_calls = live.tool_calls if live is not None else 0
    parts = [state, f"分支 {branch}", f"模型调用 {model_calls} · 工具调用 {tool_calls}"]
    if sidebar_open:
        parts.append("评估侧栏开")
    if message:
        parts.append(sanitize_terminal_text(message))
    if columns is not None and columns >= 56:
        parts.append("? 帮助")
    return " · ".join(part for part in parts if part)
