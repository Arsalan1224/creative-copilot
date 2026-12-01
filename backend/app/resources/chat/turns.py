"""Runs one turn: question in, events out.

The work is a task of its own, so that a time limit, a closed browser or a lost database all
end in the same place: the turn is saved, the chat is unlocked, and a last event is sent.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from langchain_core.messages import HumanMessage
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from langgraph.graph.state import CompiledStateGraph
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import get_settings
from app.resources.chat import services
from app.resources.chat.access import pseudonym
from app.resources.chat.models import ChatTurn
from app.resources.chat.schemas import TurnOut
from app.resources.engine.agent import build_agent
from app.resources.engine.prompt import PROMPT_VERSION, with_files
from app.resources.engine.stream import EmptyReplyError, Event, TurnStream
from app.resources.engine.tools import ToolContext
from app.utils.db.postgres import get_engine
from app.utils.errors import DATABASE_DOWN, AppError, is_database_error
from app.utils.langfuse_client import current_trace_id, flush, get_langfuse, observe
from app.utils.llm import MissingSettingError
from app.utils.llm_errors import MESSAGES, classify, is_provider_error
from app.utils.llm_pricing import chat_cost, embedding_cost

logger = logging.getLogger(__name__)
TURN_LIMIT_S = 120
SAVE_LIMIT_S = 15
FLUSH_LIMIT_S = 5
# One step to prepare, and two for every round of thinking and tools.
STEP_LIMIT = 25
PING_S = 15
_tasks: set[asyncio.Task] = set()  # asyncio itself keeps only weak references


class _TraceHandler(CallbackHandler):
    # In our own task and not in a thread, so that steps opened inside a tool become its children.
    run_inline = True


class Turn:
    def __init__(
        self,
        conversation_id: UUID,
        question: str,
        agent: CompiledStateGraph,
        context: ToolContext,
        lock: AsyncConnection,
    ) -> None:
        self.id = uuid4()
        # A turn id has the form of a trace id, so they are the same, except in an evaluation.
        self.trace_id = (current_trace_id() or self.id.hex) if get_langfuse() else None
        self.result: TurnOut | None = None
        self._conversation_id = conversation_id
        self._question = question
        self._agent = agent
        self._context = context
        self._lock = lock
        self._stream = TurnStream(context.sources)
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue()

    async def start(self, session: AsyncSession) -> None:
        record = ChatTurn(id=self.id, question=self._question, trace_id=self.trace_id)
        record.conversation_id = self._conversation_id
        self._visitor_id = await services.start_turn(session, self._conversation_id, record)
        self._emit(Event("start", {"id": str(self.id)}))
        self._task = asyncio.create_task(self._run())
        _tasks.add(self._task)
        self._task.add_done_callback(_tasks.discard)

    async def events(self) -> AsyncIterator[Event | None]:
        """None means that nothing happened for a while."""
        while True:
            try:
                event = await asyncio.wait_for(self._queue.get(), PING_S)
            except TimeoutError:
                yield None
                continue
            if event is None:
                return
            yield event

    def stop(self) -> None:
        self._task.cancel()

    async def wait(self) -> TurnOut:
        await asyncio.wait({self._task})
        if self.result is None:
            raise AppError(503, "database_unavailable", DATABASE_DOWN)
        return self.result

    async def _run(self) -> None:
        status, code, message = "done", None, None
        try:
            with self._trace() as trace:
                try:
                    async with asyncio.timeout(TURN_LIMIT_S) as limit:
                        await self._answer()
                finally:
                    trace.update(
                        output=self._stream.answer,
                        metadata={"rejected_citations": self._stream.rejected_citations},
                    )
        except asyncio.CancelledError:
            status = "interrupted"
        except Exception as error:
            logger.warning("Turn %s failed", self.id, exc_info=error)
            status, (code, message) = "error", _describe(error, timed_out=limit.expired())
        latency_ms = self._stream.elapsed_ms()
        try:
            async with asyncio.timeout(SAVE_LIMIT_S):
                await self._save(status, message, latency_ms)
        except Exception:
            logger.exception("Turn %s could not be saved", self.id)
            if status == "done":
                code, message = "database_unavailable", DATABASE_DOWN
        finally:
            await services.unlock(self._lock, self._conversation_id)
            if code:
                self._emit(
                    Event("error", {"code": code, "message": message, "trace_id": self.trace_id})
                )
            elif self.result:
                self._emit(Event("done", self.result.model_dump(mode="json")))
            # Vercel may stop the process as soon as the response ends.
            if get_settings().vercel:
                with suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.to_thread(flush), FLUSH_LIMIT_S)
            self._queue.put_nowait(None)

    async def _answer(self) -> None:
        config = self._config()
        state = await self._agent.aget_state(config)
        await self._context.load(state.values.get("messages", []))
        async with AsyncSession(get_engine()) as session:
            files = await services.files_sent_with(session, self._conversation_id, self.id)
        self._context.attached = set(files)
        async for mode, data in self._agent.astream(
            {"messages": [HumanMessage(with_files(self._question, files))]},
            config,
            stream_mode=["messages", "updates"],
        ):
            if mode == "updates":
                events = self._stream.on_update(data)
            elif data[1].get("langgraph_node") == "model":
                events = self._stream.on_message(data[0])
            else:
                continue
            for event in events:
                self._emit(event)
        for event in self._stream.finish():
            self._emit(event)

    def _config(self) -> dict[str, Any]:
        config: dict[str, Any] = {
            "configurable": {"thread_id": str(self._conversation_id)},
            "recursion_limit": STEP_LIMIT,
            "run_name": "run_agent",
        }
        if self.trace_id:
            config["callbacks"] = [_TraceHandler()]
        return config

    def _trace(self):
        settings = get_settings()
        return observe(
            "chat_turn",
            as_type="agent",
            trace_id=self.trace_id,
            session_id=str(self._conversation_id),
            user_id=pseudonym(self._visitor_id),
            tags=[settings.app_env, settings.chat_model or "no model"],
            input=self._question,
            metadata={"turn_id": str(self.id), "prompt_version": PROMPT_VERSION},
        )

    def _cost(self) -> Decimal | None:
        """What the turn would cost on the paid plan, or None if a price is unknown."""
        settings, stream = get_settings(), self._stream
        chat = chat_cost(
            settings.chat_model,
            input_tokens=stream.input_tokens,
            cached_tokens=stream.cached_tokens,
            output_tokens=stream.output_tokens,
        )
        search = embedding_cost(settings.embedding_model, self._context.embedding_tokens)
        return None if chat is None or search is None else chat + search

    async def _save(self, status: str, error: str | None, latency_ms: int) -> None:
        stream = self._stream
        for reply in self._context.extra_replies:
            stream.count(reply)
        for step in stream.timeline:
            if step.get("status") == "running":
                step["status"] = "stopped"
        async with AsyncSession(get_engine()) as session:
            self.result = await services.finish_turn(
                session,
                self.id,
                status=status,
                error=error,
                answer=stream.answer,
                timeline=stream.timeline,
                citations=stream.citations,
                input_tokens=stream.input_tokens,
                output_tokens=stream.output_tokens,
                cost=self._cost(),
                thinking_ms=stream.thinking_ms,
                latency_ms=latency_ms,
            )

    def _emit(self, event: Event) -> None:
        self._queue.put_nowait(event)


async def start(
    session: AsyncSession, pool: AsyncConnectionPool, conversation_id: UUID, text: str
) -> Turn:
    """Everything that can be refused is refused here, before the answer starts."""
    question = services.clean_message(text)
    context = ToolContext(conversation_id)
    try:
        agent = build_agent(context, AsyncPostgresSaver(pool))
    except MissingSettingError as error:
        raise AppError(503, "not_configured", f"Chat is off. {error}.") from error
    lock = await services.lock(conversation_id)
    try:
        turn = Turn(conversation_id, question, agent, context, lock)
        await turn.start(session)
    except BaseException:
        await services.unlock(lock, conversation_id)
        raise
    return turn


def _describe(error: Exception, *, timed_out: bool) -> tuple[str, str]:
    """What the user is told."""
    if timed_out:
        return "time_limit", "This took too long. Please try again, or ask something smaller."
    if isinstance(error, GraphRecursionError):
        return "step_limit", "This question needed too many steps. Please ask something smaller."
    if isinstance(error, EmptyReplyError):
        if error.blocked:
            return "blocked", "The AI service blocked this answer. Please rephrase the question."
        return "empty_reply", "The AI service sent an empty answer. Please try again."
    if is_database_error(error):
        return "database_unavailable", DATABASE_DOWN
    if is_provider_error(error):
        problem = classify(error)
        return f"llm_{problem.value}", MESSAGES[problem]
    return "internal_error", "Something went wrong on our side. Please try again."
