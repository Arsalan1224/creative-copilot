"""Turns the agent's raw stream into the events the screen shows."""

import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, AnyMessage, ToolMessage

from app.resources.engine.citations import CitationFilter, Sources
from app.resources.engine.tools import label

# Text before a tool call is not the answer, but that is known only when the call arrives.
# Holding back a little text catches the usual "Let me look that up".
HOLD_CHARS = 120


@dataclass(frozen=True)
class Event:
    type: str
    data: dict[str, Any]


class EmptyReplyError(Exception):
    def __init__(self, blocked: bool) -> None:
        super().__init__("blocked" if blocked else "empty")
        self.blocked = blocked


class TurnStream:
    """Events of one turn. Also collects what is saved with it."""

    def __init__(self, sources: Sources) -> None:
        self._sources = sources
        self._began = time.monotonic()
        self._started: dict[str, float] = {}
        self.timeline: list[dict[str, Any]] = []
        self.answer = ""
        self.input_tokens = 0
        self.output_tokens = 0
        self.cached_tokens = 0
        self._last: AIMessage | None = None
        self._start_reply()

    @property
    def citations(self) -> list[dict[str, Any]]:
        return self._filter.citations

    @property
    def rejected_citations(self) -> list[str]:
        return self._filter.rejected

    def elapsed_ms(self) -> int:
        return round((time.monotonic() - self._began) * 1000)

    def on_message(self, message: AnyMessage) -> Iterator[Event]:
        """A piece of the model's reply."""
        if not isinstance(message, AIMessage | AIMessageChunk):
            return
        for block in message.content_blocks:
            if block["type"] == "reasoning" and block.get("reasoning"):
                yield self._think(block["reasoning"])
        self._held += message.text
        if self._streaming or len(self._held) > HOLD_CHARS:
            self._streaming = True
            yield from self._release()

    def on_update(self, update: dict[str, Any]) -> Iterator[Event]:
        """A finished step: a whole reply of the model, or a tool result."""
        for output in update.values():
            for message in (output or {}).get("messages", []):
                if isinstance(message, AIMessage):
                    yield from self._reply(message)
                elif isinstance(message, ToolMessage):
                    yield self._tool_end(message)

    def count(self, message: AIMessage) -> None:
        usage = message.usage_metadata or {}
        self.input_tokens += usage.get("input_tokens", 0)
        self.output_tokens += usage.get("output_tokens", 0)
        self.cached_tokens += usage.get("input_token_details", {}).get("cache_read", 0)

    def finish(self) -> Iterator[Event]:
        if self._last is None or self._last.tool_calls or not self._last.text.strip():
            reason = str((self._last and self._last.response_metadata.get("finish_reason")) or "")
            raise EmptyReplyError(blocked=reason.upper() not in ("", "STOP"))
        yield from self._release()
        yield from self._token(self._filter.flush())

    def _reply(self, message: AIMessage) -> Iterator[Event]:
        self._last = message
        self.count(message)
        if not message.tool_calls:
            return
        if self._streaming:
            yield Event("reset", {})  # what was shown was not the answer
        if message.text.strip():
            yield self._think(message.text)
        self._start_reply()
        for call in message.tool_calls:
            step = {
                "type": "tool",
                "id": call["id"],
                "name": call["name"],
                "args": call["args"],
                "label": label(call["name"], call["args"]),
                "status": "running",
                "summary": None,
            }
            self.timeline.append(step)
            self._started[call["id"]] = time.monotonic()
            yield Event("tool_start", {k: step[k] for k in ("id", "name", "args", "label")})

    def _tool_end(self, message: ToolMessage) -> Event:
        failed = message.status == "error"
        artifact = message.artifact or {}
        summary = artifact.get("summary") or ("Failed" if failed else "Done")
        started = self._started.get(message.tool_call_id, time.monotonic())
        result = {
            "status": "failed" if failed else "done",
            "summary": summary,
            "files": artifact.get("files", []),
            "duration_ms": round((time.monotonic() - started) * 1000),
        }
        for step in self.timeline:
            if step.get("id") == message.tool_call_id:
                # The ads behind the answer are saved with it, so the reader can check the numbers.
                step.update(result, data=artifact.get("data"))
        return Event("tool_end", {"id": message.tool_call_id, "name": message.name, **result})

    def _think(self, text: str) -> Event:
        if self.timeline and self.timeline[-1]["type"] == "thinking":
            self.timeline[-1]["text"] += text
        else:
            self.timeline.append({"type": "thinking", "text": text})
        return Event("thinking", {"text": text})

    def _start_reply(self) -> None:
        self._held, self._streaming, self.answer = "", False, ""
        self.thinking_ms: int | None = None
        self._filter = CitationFilter(self._sources)

    def _release(self) -> Iterator[Event]:
        held, self._held = self._held, ""
        yield from self._token(self._filter.feed(held))

    def _token(self, text: str) -> Iterator[Event]:
        if text:
            if not self.answer:
                self.thinking_ms = self.elapsed_ms()
            self.answer += text
            yield Event("token", {"text": text})
