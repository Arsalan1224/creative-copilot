"""What the AI calls cost, in US dollars on the paid plan. The free tier charges nothing.

Langfuse prices chat calls itself. This is for our own screen, which must also work without
Langfuse, and for embeddings, which Langfuse has no price for.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

# Gemini's embedding API does not report tokens. Google's rule of thumb:
# https://ai.google.dev/gemini-api/docs/tokens
CHARS_PER_TOKEN = 4
_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens. Output includes thinking."""

    input: Decimal
    cached: Decimal = Decimal(0)
    output: Decimal = Decimal(0)


# https://ai.google.dev/gemini-api/docs/pricing, checked on 2026-12-01
_PRICES = {
    "gemini-3.5-flash-lite": Price(Decimal("0.30"), Decimal("0.03"), Decimal("2.50")),
    "gemini-embedding-001": Price(Decimal("0.15")),
}


def chat_cost(
    model: str | None, *, input_tokens: int, cached_tokens: int, output_tokens: int
) -> Decimal | None:
    """None if the model's price is unknown. `input_tokens` includes the cached ones."""
    price = _PRICES.get(model or "")
    if price is None:
        return None
    return (
        (input_tokens - cached_tokens) * price.input
        + cached_tokens * price.cached
        + output_tokens * price.output
    ) / _MILLION


def embedding_cost(model: str, tokens: int) -> Decimal | None:
    price = _PRICES.get(model)
    return tokens * price.input / _MILLION if price else None


def estimate_tokens(texts: Iterable[str]) -> int:
    return sum(-(-len(text) // CHARS_PER_TOKEN) for text in texts)
