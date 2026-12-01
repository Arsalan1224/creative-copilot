"""The agent's tools. Each returns text for the model, plus an artifact for our own code.

Artifacts are saved with the messages, so sources and the last ranked list survive a restart.
"""

import html
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.ads import services as ads
from app.resources.ads.schemas import AggregateQuery, RankQuery
from app.resources.engine.citations import Source, Sources
from app.resources.ingestion.mp4 import is_video
from app.resources.retrieval import services as retrieval
from app.resources.retrieval.schemas import Passage
from app.resources.uploads import services as uploads
from app.resources.uploads.schemas import DocumentOut
from app.utils.db.postgres import get_engine

Output = tuple[str, dict[str, Any]]
# A longer document is searched instead: it would crowd out everything else. The limit is on
# the text and not on the number of passages, because a video has many short ones.
MAX_READ_CHARS = 40_000
# The number in "guide (2).pdf"
_NUMBER = re.compile(r" \(\d+\)(?=\.[^.]+$)")


@dataclass
class ToolContext:
    """What the tools know about the conversation they work for."""

    conversation_id: UUID
    sources: Sources = field(default_factory=Sources)
    last_ad_ids: list[str] = field(default_factory=list)
    document_ids: set[str] = field(default_factory=set)
    attached: set[str] = field(default_factory=set)  # names of the files sent with the question
    embedding_tokens: int = 0
    # Model replies that are not part of the conversation, such as a summary. Their cost counts.
    extra_replies: list[AIMessage] = field(default_factory=list)

    async def load(self, messages: Iterable[AnyMessage]) -> None:
        messages = list(messages)
        async with _session() as session:
            documents = await uploads.list_documents(session, self.conversation_id)
        self.document_ids = {str(document.id) for document in documents}
        self.sources.load(messages, self.document_ids)
        for message in messages:
            if isinstance(message, ToolMessage) and message.artifact:
                self.last_ad_ids = message.artifact.get("ranked_ids") or self.last_ad_ids

    def without_removed_files(self, message: AnyMessage) -> AnyMessage:
        """A tool result, as the model may see it now."""
        artifact = getattr(message, "artifact", None) or {}
        sources = artifact.get("sources", [])
        kept = [s for s in sources if s["document_id"] in self.document_ids]
        if len(kept) == len(sources):
            return message
        text = "\n".join(map(_source_block, kept)) or "This file was removed from the chat."
        return message.model_copy(update={"content": text})


class GetAdsInput(BaseModel):
    ad_ids: list[str] = Field(
        default=[], max_length=20, description="Leave empty for the last ranked list."
    )


class SearchInput(BaseModel):
    query: str = Field(min_length=1, description="What to look for, in a few words.")
    file: str | None = Field(
        default=None, description="Search only this file. Leave empty for all files."
    )


class ReadInput(BaseModel):
    file: str = Field(description="The file name, as list_documents gives it.")


class NoInput(BaseModel):
    pass


def build_tools(context: ToolContext) -> list[BaseTool]:
    async def rank_ads(**args: Any) -> Output:
        """The best or worst ads by one metric, with hooks and all metrics."""
        async with _session() as session:
            result = await ads.rank_ads(session, RankQuery(**args))
            if not result.ads:
                return await _no_ads(session)
        context.last_ad_ids = [ad.ad_id for ad in result.ads]
        all_dates = result.launched_from is None and result.launched_to is None
        note = "\nThis covers ads of all launch dates. Say so in the answer." if all_dates else ""
        return result.model_dump_json() + note, {
            "summary": _count(len(result.ads), "ad"),
            "ranked_ids": context.last_ad_ids,
            "data": result.model_dump(mode="json"),
        }

    async def get_ads(ad_ids: list[str]) -> Output:
        """Full details and metrics of some ads, by id or of the last ranked list."""
        ids = ad_ids or context.last_ad_ids
        if not ids:
            return "No ads were listed yet. Ask the user which ads they mean.", {
                "summary": "No ads listed yet"
            }
        async with _session() as session:
            result = await ads.get_ads(session, ids)
        artifact: dict[str, Any] = {"summary": _count(len(result.ads), "ad")}
        if result.ads:
            artifact["data"] = result.model_dump(mode="json")
        return result.model_dump_json(), artifact

    async def aggregate_metrics(**args: Any) -> Output:
        """Totals and overall metrics of all matching ads, or per group."""
        async with _session() as session:
            result = await ads.aggregate_metrics(session, AggregateQuery(**args))
            if not result.groups:
                return await _no_ads(session)
        return result.model_dump_json(), {
            "summary": _count(len(result.groups), "group"),
            "data": result.model_dump(mode="json"),
        }

    async def list_documents() -> Output:
        """The files uploaded in this chat, with their status and section names."""
        async with _session() as session:
            documents = await uploads.list_documents(session, context.conversation_id)
            sections = await retrieval.list_sections(session, context.conversation_id)
        if not documents:
            return _NO_FILES
        rows = [
            {
                "file": document.filename,
                "kind": "video" if is_video(document.media_type) else "document",
                "status": document.status,
                "problem": document.error or document.warning,
                "pages": document.page_count,
                "sections": sections.get(document.id, []),
            }
            for document in documents
        ]
        text = json.dumps(rows, ensure_ascii=False) + _versions(documents, context.attached)
        return text, {"summary": _count(len(rows), "file")}

    async def read_document(file: str) -> Output:
        """The whole text of one short file, or the timeline of a video. For summaries, key
        moments, and checks against its rules."""
        async with _session() as session:
            documents = await uploads.list_documents(session, context.conversation_id)
            document = next((d for d in documents if d.filename == file), None)
            if document is None:
                return _no_such_file(documents)
            if document.status != "ready":
                return f"The file is {document.status}. {document.error or ''}", {
                    "summary": f"The file is {document.status}"
                }
            passages = await retrieval.read_document(session, context.conversation_id, document.id)
        if sum(len(passage.text) for passage in passages) > MAX_READ_CHARS:
            return "This file is too long to read at once. Search it, section by section.", {
                "summary": "Too long, searching instead"
            }
        return _found(passages, _versions(documents, context.attached, {file}))

    async def search_documents(query: str, file: str | None = None) -> Output:
        """Passages from this chat's files that are about the query."""
        async with _session() as session:
            documents = await uploads.list_documents(session, context.conversation_id)
            unready = [d for d in documents if d.status != "ready"]
            if not documents:
                return _NO_FILES
            only = next((d for d in documents if d.filename == file), None)
            if file and only is None:
                return _no_such_file(documents)
            notes = "".join(
                f"\nNot searched: {_safe(d.filename)} is {d.status}. {d.error or ''}"
                for d in unready
            )
            if len(unready) == len(documents):
                return f"No file can be searched yet.{notes}", {"summary": "No file is ready"}
            result = await retrieval.search_documents(
                session, context.conversation_id, query, document_id=only.id if only else None
            )
        context.embedding_tokens += result.embedding_tokens
        if not result.passages:
            return f"Nothing relevant was found.{notes}", {
                "summary": "Nothing relevant",
                "files": [d.filename for d in documents if d.status == "ready"],
            }
        found_in = {passage.filename for passage in result.passages}
        return _found(result.passages, notes + _versions(documents, context.attached, found_in))

    def _found(passages: list[Passage], notes: str = "") -> Output:
        sources = [context.sources.add(passage) for passage in passages]
        files = list(dict.fromkeys(source["filename"] for source in sources))
        return "\n".join(map(_source_block, sources)) + notes, {
            "summary": f"{_count(len(sources), 'passage')} from {', '.join(files)}",
            "sources": sources,
            "files": files,
        }

    return [
        _tool(rank_ads, RankQuery),
        _tool(get_ads, GetAdsInput),
        _tool(aggregate_metrics, AggregateQuery),
        _tool(list_documents, NoInput),
        _tool(read_document, ReadInput),
        _tool(search_documents, SearchInput),
    ]


def label(name: str, args: dict[str, Any]) -> str:
    """What a tool call does, in words for the user."""
    details = [
        str(args[key]).replace("_", " ")
        for key in ("period", "date_from", "date_to", "campaign", "format")
        if args.get(key)
    ]
    match name:
        case "rank_ads":
            title = f"Ranking ads by {_metric(args.get('metric'))}"
        case "aggregate_metrics":
            title = "Adding up ad results"
            if args.get("group_by"):
                title += f" by {_metric(args['group_by'])}"
        case "get_ads":
            title = "Looking up ads"
            details = args.get("ad_ids") or ["last list"]
        case "list_documents":
            title = "Checking the uploaded files"
        case "read_document":
            title = f"Reading {args.get('file', '')}"
        case "search_documents":
            title = f"Searching {args.get('file') or 'documents'}"
            details = [f"“{args.get('query', '')}”"]
        case _:
            title = name
    return ", ".join([title, *map(str, details)])


_NO_FILES: Output = ("No files were uploaded in this chat.", {"summary": "No files"})


def _tool(function: Any, schema: type[BaseModel]) -> BaseTool:
    return StructuredTool.from_function(
        coroutine=function,
        name=function.__name__,
        description=function.__doc__,
        args_schema=schema,
        response_format="content_and_artifact",
    )


def _session() -> AsyncSession:
    return AsyncSession(get_engine())


async def _no_ads(session: AsyncSession) -> Output:
    names = ", ".join(await ads.list_campaigns(session))
    return f"No ads match. Campaigns that exist: {names}.", {"summary": "No ads match"}


def _no_such_file(documents: list[DocumentOut]) -> Output:
    names = ", ".join(_safe(d.filename) for d in documents) or "none"
    return f"There is no such file. Files in this chat: {names}.", {"summary": "No such file"}


def _versions(
    documents: list[DocumentOut], attached: set[str], used: set[str] | None = None
) -> str:
    """A note if files differ only in a number, such as guide.pdf and guide (2).pdf."""
    groups: dict[str, list[DocumentOut]] = {}
    for document in documents:  # newest first
        groups.setdefault(_NUMBER.sub("", document.filename).lower(), []).append(document)
    zone = ZoneInfo(get_settings().app_timezone)
    note = ""
    for group in groups.values():
        if len(group) < 2 or (used is not None and not used & {d.filename for d in group}):
            continue
        if sent := [_safe(d.filename) for d in group if d.filename in attached]:
            note += (
                f"\nThere are other versions, but the user sent {', '.join(sent)} with this "
                "question: use that, unless the question is about another one."
            )
            continue
        names = ", ".join(
            f"{_safe(d.filename)} (uploaded {d.created_at.astimezone(zone):%d %B, %H:%M})"
            for d in group
        )
        note += (
            f"\nThese files may be versions of one document, newest first: {names}. If the user "
            "has not said which one to use, don't answer from them: ask which one, and name each "
            "file with its upload time."
        )
    return note


def _source_block(source: Source) -> str:
    """The text can't close its own block, so it can't pose as anything but a source."""
    text = re.sub(r"<(?=/?\s*source)", "‹", source["text"], flags=re.IGNORECASE)
    return (
        f'<source id="{source["id"]}" file="{_safe(source["filename"])}" '
        f'location="{source["location"]}" section="{_safe(source["section"] or "")}">\n'
        f"{text}\n</source>"
    )


def _safe(text: str) -> str:
    return html.escape(text)


def _metric(name: str | None) -> str:
    name = name or ""
    return name.upper() if name in ("roas", "ctr", "cpc", "cta") else name.replace("_", " ")


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" + ("" if number == 1 else "s")
