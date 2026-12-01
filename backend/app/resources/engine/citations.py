"""Sources the agent may cite, and the checks on what it cites.

The model writes [S1: words it used]. The user sees [S1]. Ids the model made up are dropped,
and a quote is kept only if it really appears in the passage.
"""

import re
from collections.abc import Iterable
from typing import Any

from langchain_core.messages import AnyMessage, ToolMessage

from app.resources.retrieval.schemas import Passage

Source = dict[str, Any]
SNIPPET_CHARS = 200
# A longer bracket is not a citation.
MAX_BRACKET_CHARS = 600

_START = re.compile(r"\[(?=S\d|S?$)")
_CLOSED = re.compile(r"\[S\d[^\]]*\]")
# One source, or several in one bracket: [S1: words] or [S1, S2]
_ITEM = re.compile(r"\bS(\d+)(?:\s*:\s*(.*?))?(?=\s*[,;]\s*S\d|\])", re.S)
_QUOTE_MARKS = str.maketrans("‘’“”", "''\"\"")


class Sources:
    """All passages shown to the model in this conversation, numbered S1, S2, …"""

    def __init__(self) -> None:
        self._sources: dict[str, Source] = {}

    def load(self, messages: Iterable[AnyMessage]) -> None:
        """Earlier turns' sources stay citable: they are kept with the tool results."""
        for message in messages:
            if isinstance(message, ToolMessage) and message.artifact:
                for source in message.artifact.get("sources", []):
                    self._sources[source["id"]] = source

    def add(self, passage: Passage) -> Source:
        data = passage.model_dump(mode="json")
        for source in self._sources.values():
            if source["chunk_id"] == data["chunk_id"]:
                return source
        source = {"id": f"S{len(self._sources) + 1}", **data}
        self._sources[source["id"]] = source
        return source

    def get(self, source_id: str) -> Source | None:
        return self._sources.get(source_id)


class CitationFilter:
    """Cleans citations in streamed text. Text is held back only inside an open bracket."""

    def __init__(self, sources: Sources) -> None:
        self._sources = sources
        self._pending = ""
        self._cited: dict[str, dict[str, Any]] = {}

    @property
    def citations(self) -> list[dict[str, Any]]:
        return list(self._cited.values())

    def feed(self, text: str) -> str:
        self._pending += text
        output = ""
        while start := _START.search(self._pending):
            closed = _CLOSED.match(self._pending, start.start())
            if closed:
                output += self._pending[: start.start()] + self._clean(closed.group())
                self._pending = self._pending[closed.end() :]
            elif len(self._pending) - start.start() > MAX_BRACKET_CHARS:
                output += self._pending[: start.end()]
                self._pending = self._pending[start.end() :]
            else:
                output += self._pending[: start.start()]
                self._pending = self._pending[start.start() :]
                return output
        output += self._pending
        self._pending = ""
        return output

    def flush(self) -> str:
        """The rest. A citation cut off at the end still counts."""
        rest, self._pending = self._pending, ""
        return self._clean(rest + "]") if re.match(r"\[S\d", rest) else rest

    def _clean(self, bracket: str) -> str:
        kept = []
        for number, quote in _ITEM.findall(bracket):
            source = self._sources.get(f"S{number}")
            if source is None:
                continue
            citation = self._cited.setdefault(source["id"], _citation(source))
            exact = find_quote(quote, source["text"])
            if exact and exact not in citation["quotes"]:
                citation["quotes"].append(exact)
            kept.append(f"[{source['id']}]")
        return "".join(dict.fromkeys(kept))


def find_quote(quote: str, text: str) -> str | None:
    """The quote as it stands in the text, ignoring spaces, line breaks and quote style."""
    letters = re.sub(r"\s+", "", quote.translate(_QUOTE_MARKS).strip(" \"'"))
    if not letters:
        return None
    pattern = r"\s*".join(re.escape(letter) for letter in letters)
    match = re.search(pattern, text.translate(_QUOTE_MARKS), re.IGNORECASE)
    return text[match.start() : match.end()] if match else None


def _citation(source: Source) -> dict[str, Any]:
    keys = ("id", "chunk_id", "document_id", "filename", "location", "section")
    snippet = source["text"][:SNIPPET_CHARS]
    return {key: source[key] for key in keys} | {"snippet": snippet, "quotes": []}
