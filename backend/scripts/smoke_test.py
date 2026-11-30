"""Checks that the keys and models in .env work.

Run: docker compose run --rm api python -m scripts.smoke_test
Add check names to run only those and save quota: ... smoke_test chat embedding
"""

import sys
from collections.abc import Callable

from langchain_core.tools import tool

from app.config import get_settings
from app.utils.langfuse_client import get_langfuse
from app.utils.llm import get_chat_model, get_embeddings


@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


def chat() -> str:
    return _expect_42(get_settings().chat_model)


def judge() -> str:
    return _expect_42(get_settings().judge_model)


def _expect_42(model: str) -> str:
    text = get_chat_model(model=model).invoke("What is 19 + 23? Reply with the number only.").text
    assert "42" in text, f"unexpected reply: {text!r}"
    return f"{model}: {text.strip()}"


def tool_call() -> str:
    model = get_chat_model().bind_tools([add])
    calls = model.invoke("Use the add tool to add 19 and 23.").tool_calls
    assert calls, "the model did not call the tool"
    assert add.invoke(calls[0]["args"]) == 42, f"wrong arguments: {calls[0]['args']}"
    return f"{calls[0]['name']}({calls[0]['args']})"


def thinking() -> str:
    if get_settings().llm_provider != "gemini":
        return "skipped (Gemini only)"
    message = get_chat_model(thinking=True).invoke(
        "Ad A: spend 100, revenue 310. Ad B: spend 85, revenue 290. Ad C: spend 73, revenue 249. "
        "If spend rises 12% and revenue stays flat, which ads keep a ROAS above 3? Answer briefly."
    )
    thoughts = [b["reasoning"] for b in message.content_blocks if b.get("reasoning")]
    assert thoughts, "no thoughts returned"
    return f"{len(thoughts)} thought block(s): {thoughts[0][:60]!r}"


def embedding() -> str:
    vectors = get_embeddings().embed_documents(["brand guide", "discount rules"])
    expected = get_settings().embedding_dim
    assert len(vectors) == 2, f"expected 2 vectors, got {len(vectors)}"
    assert all(len(v) == expected for v in vectors), f"wrong size: {len(vectors[0])}"
    return f"2 vectors x {expected}"


def langfuse_trace() -> str:
    client = get_langfuse()
    if client is None:
        return "skipped (no keys)"
    assert client.auth_check(), "Langfuse rejected the keys, or the region is wrong"
    with client.start_as_current_observation(name="hello_world", input="ping") as span:
        span.update(output="pong")
        url = client.get_trace_url()
    client.flush()
    return f"sent: {url}"


CHECKS: list[Callable[[], str]] = [chat, judge, tool_call, thinking, embedding, langfuse_trace]


def main() -> int:
    wanted = set(sys.argv[1:])
    unknown = wanted - {check.__name__ for check in CHECKS}
    if unknown:
        print(f"Unknown checks: {', '.join(sorted(unknown))}")
        return 2

    failed = False
    for check in CHECKS:
        if wanted and check.__name__ not in wanted:
            continue
        try:
            detail = check()
            status = "skip" if detail.startswith("skipped") else "ok"
        except Exception as exc:  # run every check instead of stopping at the first failure
            status, detail, failed = "FAIL", f"{type(exc).__name__}: {str(exc)[:300]}", True
        print(f"[{status:4}] {check.__name__:15} {detail}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
