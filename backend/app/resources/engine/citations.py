"""Sources the agent may cite, and the checks on what it cites.

The model writes [S4: words it used]. The user sees [S1], [S2], … in reading order: one number
for each quote, so every claim leads to its own words. Ids the model made up are dropped, and
a quote is kept only if it really appears in the passage.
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
        self._count = 0  # a removed source's number is not used again

    def load(self, messages: Iterable[AnyMessage], document_ids: set[str]) -> None:
        """Earlier turns' sources stay citable, unless their file was removed."""
        for message in messages:
            if isinstance(message, ToolMessage) and message.artifact:
                for source in message.artifact.get("sources", []):
                    self._count = max(self._count, int(source["id"][1:]))
                    if source["document_id"] in document_ids:
                        self._sources[source["id"]] = source

    def add(self, passage: Passage) -> Source:
        data = passage.model_dump(mode="json")
        for source in self._sources.values():
            if source["chunk_id"] == data["chunk_id"]:
                return source
        self._count += 1
        source = {"id": f"S{self._count}", **data}
        self._sources[source["id"]] = source
        return source

    def get(self, source_id: str) -> Source | None:
        return self._sources.get(source_id)


class CitationFilter:
    """Cleans citations in streamed text. Text is held back only inside an open bracket."""

    def __init__(self, sources: Sources) -> None:
        self._sources = sources
        self._pending = ""
        self._cited: dict[tuple[str, str | None], dict[str, Any]] = {}
        self.rejected: list[str] = []  # for the trace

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
                self.rejected.append(f"S{number}: there is no such source")
                continue
            exact = find_quote(quote, source["text"])
            if quote and not exact:
                self.rejected.append(f"S{number}: not in the passage: {quote}")
            number_in_answer = f"S{len(self._cited) + 1}"
            citation = self._cited.setdefault(
                (source["id"], exact), _citation(number_in_answer, source, exact)
            )
            kept.append(f"[{citation['id']}]")
        return "".join(dict.fromkeys(kept))


def find_quote(quote: str, text: str) -> str | None:
    """The quote as it stands in the text, ignoring spaces, quote style and how it ends."""
    letters = re.sub(r"\s+", "", quote.translate(_QUOTE_MARKS)).lstrip("\"'")
    core = letters.rstrip("\"'.")
    if not core:
        return None
    pattern = r"\s*".join(re.escape(letter) for letter in core)
    if core != letters:
        pattern += r"[\"'.]*"
    match = re.search(pattern, text.translate(_QUOTE_MARKS), re.IGNORECASE)
    return text[match.start() : match.end()] if match else None


def _citation(number: str, source: Source, quote: str | None) -> dict[str, Any]:
    keys = ("chunk_id", "document_id", "filename", "location", "section")
    return {key: source[key] for key in keys} | {
        "id": number,
        "snippet": source["text"][:SNIPPET_CHARS],
        "quotes": [quote] if quote else [],
    }
