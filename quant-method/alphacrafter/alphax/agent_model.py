"""Translate a Chat Completions event stream to research Agent messages."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .endpoint import validate_model_base_url
from .research_agent import Message, ModelError, ModelReply, RunControl, TextDelta, Tool, ToolCall


_RESPONSE_LIMIT = 2_000_000


def _wire_message(message: Message) -> dict:
    data = {"role": message.role, "content": message.content}
    if message.tool_calls:
        data["content"] = message.content or None
        data["tool_calls"] = [
            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        data["tool_call_id"] = message.tool_call_id
    return data


def _wire_tool(tool: Tool) -> dict:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": {
                "type": "object",
                "properties": {name: {"type": "object"} for name in tool.object_parameters},
                "required": list(tool.object_parameters),
                "additionalProperties": False,
            },
        },
    }


def _sse_frames(response, control: RunControl) -> Iterable[bytes]:
    pending = b""
    data_lines = []
    size = 0
    while True:
        control.checkpoint()
        block = response.read1(8192)
        control.checkpoint()
        if not block:
            break
        size += len(block)
        if size > _RESPONSE_LIMIT:
            raise ModelError("Model stream exceeded the response size limit")
        lines = (pending + block).split(b"\n")
        pending = lines.pop()
        for raw_line in lines:
            line = raw_line.removesuffix(b"\r")
            if line.startswith(b"data:"):
                data_lines.append(line[5:].removeprefix(b" "))
            elif not line and data_lines:
                yield b"\n".join(data_lines)
                data_lines.clear()


@dataclass
class _ToolDelta:
    id: str = ""
    names: list[str] = field(default_factory=list)
    arguments: list[str] = field(default_factory=list)

    def append(self, fragment: dict):
        if fragment.get("id") is not None:
            identifier = fragment["id"]
            if not isinstance(identifier, str) or (self.id and self.id != identifier):
                raise ValueError("Conflicting tool call identifier")
            self.id = identifier
        if fragment.get("type", "function") != "function":
            raise ValueError("Unsupported tool call type")
        function = fragment.get("function", {})
        for key, parts in (("name", self.names), ("arguments", self.arguments)):
            if function.get(key) is not None:
                part = function[key]
                if not isinstance(part, str):
                    raise ValueError("Invalid tool call fragment")
                parts.append(part)

    def complete(self):
        return ToolCall(self.id, "".join(self.names), "".join(self.arguments))


def _read_reply(response, control: RunControl) -> Iterable[TextDelta | ModelReply]:
    text = []
    calls: dict[int, _ToolDelta] = defaultdict(_ToolDelta)
    reason = None
    usage = None
    for frame in _sse_frames(response, control):
        control.checkpoint()
        if frame == b"[DONE]":
            if reason is None:
                raise ModelError("Model stream ended without a finish reason")
            message = Message("assistant", "".join(text), tuple(calls[i].complete() for i in sorted(calls)))
            yield ModelReply(message, reason, usage)
            return
        try:
            chunk = json.loads(frame)
            if "error" in chunk:
                raise ModelError("Provider reported an error during streaming")
            if chunk.get("usage") is not None:
                usage = {key: value for key, value in chunk["usage"].items()
                         if key in ("prompt_tokens", "completion_tokens", "total_tokens")
                         and type(value) is int and value >= 0}
            choices = chunk["choices"]
            if not choices:
                continue
            if len(choices) != 1 or choices[0].get("index", 0) != 0 or reason is not None:
                raise ValueError("Unexpected completion choice")
            choice = choices[0]
            delta = choice.get("delta") or {}
            content = delta.get("content")
            if content is not None and not isinstance(content, str):
                raise ValueError("Invalid text delta")
            for fragment in delta.get("tool_calls") or ():
                index = fragment["index"]
                if type(index) is not int or index < 0:
                    raise ValueError("Invalid tool call index")
                calls[index].append(fragment)
            if choice.get("finish_reason") is not None:
                reason = choice["finish_reason"]
                if not isinstance(reason, str):
                    raise ValueError("Invalid finish reason")
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
            raise ModelError("Provider returned an invalid stream event") from None
        if content:
            text.append(content)
            yield TextDelta(content)
    raise ModelError("Model stream closed before its final event")


@dataclass(frozen=True)
class ChatCompletionsModel:
    model: str
    base_url: str
    api_key: str = field(repr=False)
    disable_thinking: bool = False

    def __post_init__(self):
        object.__setattr__(self, "base_url", validate_model_base_url(self.base_url, allow_empty=False))

    @classmethod
    def deepseek(cls, model: str, api_key: str, base_url: str = "https://api.deepseek.com"):
        """Use DeepSeek's Chat Completions endpoint in non-thinking mode."""
        return cls(model, base_url, api_key, disable_thinking=True)

    def __call__(self, messages: tuple[Message, ...], tools: tuple[Tool, ...], control: RunControl):
        if not self.api_key:
            raise ModelError("A model API key is required")
        payload = {"model": self.model, "messages": [_wire_message(message) for message in messages],
                   "max_tokens": 2000, "stream": True}
        if self.disable_thinking:
            payload["thinking"] = {"type": "disabled"}
        if tools:
            payload.update(tools=[_wire_tool(tool) for tool in tools], tool_choice="auto")
        try:
            request = Request(
                f"{self.base_url.rstrip('/')}/chat/completions",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
                method="POST",
            )
            request.add_unredirected_header("Authorization", f"Bearer {self.api_key}")
            with urlopen(request, timeout=min(15, control.checkpoint())) as response:
                yield from _read_reply(response, control)
        except HTTPError as error:
            error.close()
            control.checkpoint()
            raise ModelError(f"Model endpoint returned HTTP {error.code}") from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                control.idle_timeout()
            control.checkpoint()
            raise ModelError("Could not reach the model endpoint") from None
        except TimeoutError:
            control.idle_timeout()
        except (HTTPException, OSError, ValueError):
            control.checkpoint()
            raise ModelError("Model endpoint connection failed") from None
