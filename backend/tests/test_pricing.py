from decimal import Decimal

import pytest

from app.utils.llm_pricing import chat_cost, embedding_cost, estimate_tokens


# Real calls, with the cost that Langfuse worked out for them. Output includes thinking.
@pytest.mark.parametrize(
    ("input_tokens", "cached_tokens", "output_tokens", "cost"),
    [
        (1888, 0, 10, "0.0005914"),
        (2978, 0, 128, "0.0012134"),
        (5099, 0, 46 + 67, "0.0018122"),
        (3102 + 2117, 2117, 54 + 105, "0.00139161"),
    ],
)
def test_our_cost_is_the_same_as_langfuses(input_tokens, cached_tokens, output_tokens, cost):
    assert chat_cost(
        "gemini-3.5-flash-lite",
        input_tokens=input_tokens,
        cached_tokens=cached_tokens,
        output_tokens=output_tokens,
    ) == Decimal(cost)


@pytest.mark.parametrize("model", ["some-other-model", None])
def test_an_unknown_price_is_none_and_not_zero(model):
    assert chat_cost(model, input_tokens=10, cached_tokens=0, output_tokens=10) is None


def test_embedding_cost():
    assert embedding_cost("gemini-embedding-001", 1_000_000) == Decimal("0.15")
    assert embedding_cost("some-other-model", 10) is None


def test_tokens_are_estimated_from_the_length():
    assert estimate_tokens(["12345678", "123"]) == 2 + 1
