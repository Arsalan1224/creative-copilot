"""The ReAct agent: it thinks, calls tools, reads the results, and repeats until it can answer."""

import logging
from collections.abc import Sequence
from uuid import UUID

from langchain.agents import create_agent
from langchain.agents.middleware import ToolErrorMiddleware, wrap_model_call
from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph.state import CompiledStateGraph
from psycopg_pool import AsyncConnectionPool

from app.resources.engine.prompt import system_prompt
from app.resources.engine.tools import ToolContext, build_tools
from app.utils.clock import today
from app.utils.errors import AppError, is_database_error
from app.utils.llm import get_chat_model

logger = logging.getLogger(__name__)


def build_agent(context: ToolContext, checkpointer: BaseCheckpointSaver) -> CompiledStateGraph:
    return create_agent(
        get_chat_model(thinking=True),
        build_tools(context),
        system_prompt=system_prompt(today()),
        middleware=[_clean_history(context), ToolErrorMiddleware(_tool_failure)],
        checkpointer=checkpointer,
    )


async def forget(pool: AsyncConnectionPool, conversation_id: UUID) -> None:
    """Deletes what the agent remembers of a chat."""
    await AsyncPostgresSaver(pool).adelete_thread(str(conversation_id))


def repair(messages: Sequence[AnyMessage]) -> list[AnyMessage]:
    """Makes the history of a broken-off turn valid again.

    Providers reject a tool call without a result, and an empty reply.
    """
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    repaired: list[AnyMessage] = []
    for message in messages:
        if isinstance(message, AIMessage) and not message.text and not message.tool_calls:
            continue
        repaired.append(message)
        for call in getattr(message, "tool_calls", []):
            if call["id"] not in answered:
                repaired.append(
                    ToolMessage(
                        "Interrupted: there is no result.", tool_call_id=call["id"], status="error"
                    )
                )
    return repaired


def _clean_history(context: ToolContext):
    @wrap_model_call
    async def clean_history(request, handler):
        messages = [context.without_removed_files(m) for m in repair(request.messages)]
        return await handler(request.override(messages=messages))

    return clean_history


def _tool_failure(error: Exception, request) -> str | None:
    """Text for the agent, so it can recover. None ends the turn."""
    if is_database_error(error):
        return None
    if isinstance(error, AppError):
        return error.message
    logger.error("Tool %s failed", request.tool_call["name"], exc_info=error)
    return "This tool failed unexpectedly."
