"""What the model sees of a long chat."""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.chat.models import ChatTurn
from app.resources.engine import memory
from app.resources.engine.memory import first_full_turn, shorten, split_turns, visible
from app.utils.db.postgres import get_engine
from tests.helpers import provider_error
from tests.test_chat import RANK, SEARCH, add_guide, ask, chat, client, model, say  # noqa: F401

CALL = {"name": "rank_ads", "args": {}, "id": "1"}


def turn(number: int, size: int = 10) -> list:
    return [
        HumanMessage(f"question {number}"),
        AIMessage("", tool_calls=[CALL]),
        ToolMessage("x" * size, tool_call_id="1"),
        AIMessage(
            [
                {"type": "thinking", "thinking": "Hm"},
                {"type": "text", "text": f"answer {number}", "extras": {"signature": "long"}},
            ]
        ),
    ]


def history(*sizes: int) -> list:
    messages = [m for number, size in enumerate(sizes, start=1) for m in turn(number, size)]
    return [*messages, HumanMessage("now")]


def texts(messages) -> list[str]:
    return [message.text for message in messages]


def test_a_short_chat_is_sent_as_it_is():
    messages = history(10, 10, 10)
    assert visible(messages, None, 0) == messages


def test_the_models_thoughts_count():
    messages = history(10, 10, 10)
    messages[3].content[1]["extras"]["signature"] = "x" * 40_000
    assert first_full_turn(split_turns(messages)) == 1
    assert visible(messages, None, 0)[1].content == "answer 1"


def test_older_turns_lose_their_tool_results():
    messages = history(20_000, 20_000, 20_000)
    assert first_full_turn(split_turns(messages)) == 2
    seen = visible(messages, None, 0)
    assert texts(seen[:4]) == ["question 1", "answer 1", "question 2", "answer 2"]
    assert seen[4:] == messages[8:]


def test_the_turn_before_is_always_whole():
    messages = history(10, 200_000)
    assert texts(visible(messages, None, 0))[2:] == texts(messages)[4:]


def test_the_summary_replaces_the_turns_in_it():
    messages = history(20_000, 20_000, 20_000, 20_000)
    seen = visible(messages, "They like tea.", 2)
    assert texts(seen[:3]) == ["<summary>\nThey like tea.\n</summary>", "question 3", "answer 3"]
    assert isinstance(seen[0], HumanMessage)
    assert seen[3:] == messages[12:]


def test_a_turn_without_an_answer():
    assert texts(shorten(turn(1)[:3])) == ["question 1", "(This question was not answered.)"]


async def test_a_long_chat_is_summarized_and_nothing_is_lost(client, chat, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(memory, "FULL_TOKENS", 0)
    monkeypatch.setattr(memory, "SHORT_TOKENS", 5)
    await add_guide(chat)
    model.replies = [say("", RANK, SEARCH), say("First answer [S1].")]
    await ask(client, chat, "First question")
    model.replies = [say("Second answer.")]
    await ask(client, chat, "Second question")

    # The first turn is old now: one more model call, for the summary.
    model.replies = [say("They asked about hooks."), say("", {**RANK, "id": "r2"}), say("Done.")]
    done = (await ask(client, chat, "Third question"))[-1][1]
    assert done["answer"].strip() == "Done."  # the summary is not a part of the answer
    prompt = model.seen[-3][0].text
    assert "First question" in prompt
    assert "Second question" not in prompt
    assert (done["input_tokens"], done["output_tokens"]) == (30, 6)  # it counts in the cost

    seen = [m for m in model.seen[-1] if not isinstance(m, SystemMessage)]
    assert texts(seen)[0].strip() == "<summary>\nThey asked about hooks. \n</summary>".replace(
        " \n", "\n"
    )
    assert "First question" not in " ".join(texts(seen))
    assert "Second answer." in " ".join(texts(seen))

    # Sources and ranked ads of the summarized turn still work.
    model.replies = [
        say("They asked again."),
        say("", {"name": "get_ads", "args": {}, "id": "g"}),
        say("From the first turn [S1: hooks in sentence case]."),
    ]
    done = (await ask(client, chat, "Fourth question"))[-1][1]
    assert "Summary of what came before: They asked about hooks." in model.seen[-3][0].text
    assert done["citations"][0]["quotes"] == ["hooks in sentence case"]
    assert len(done["timeline"][0]["data"]["ads"]) == 5
    async with AsyncSession(get_engine()) as session:
        assert len(list(await session.scalars(select(ChatTurn.id)))) == 4


async def test_a_failed_summary_does_not_stop_the_answer(client, chat, model, monkeypatch):  # noqa: F811
    monkeypatch.setattr(memory, "FULL_TOKENS", 0)
    monkeypatch.setattr(memory, "SHORT_TOKENS", 5)
    for number in (1, 2):
        model.replies = [say(f"Answer {number}.")]
        await ask(client, chat, f"Question {number}")
    model.replies = [provider_error(503), say("Answer 3.")]
    events = await ask(client, chat, "Question 3")
    assert events[-1][0] == "done"
    assert "Question 1" in " ".join(texts(model.seen[-1]))  # shortened instead
