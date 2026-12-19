"""List prices in US dollars per million tokens, for the cost column of `ai_calls`.

Update this table when prices change. An unknown model logs no cost rather than a wrong one.
"""

from decimal import Decimal

PRICES_PER_MILLION: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
    "claude-opus-5": (Decimal("5"), Decimal("25")),
    "claude-opus-4-8": (Decimal("5"), Decimal("25")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-sonnet-5": (Decimal("2"), Decimal("10")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    # Groq's paid-plan prices. Its free plan charges nothing, so there this is the would-be cost.
    "openai/gpt-oss-120b": (Decimal("0.33"), Decimal("0.71")),
    "openai/gpt-oss-20b": (Decimal("0.17"), Decimal("0.36")),
    "qwen/qwen3.8-27b": (Decimal("0.80"), Decimal("4")),
    "mock-model": (Decimal("0"), Decimal("0")),
}

_MILLION = Decimal(1_000_000)


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    prices = PRICES_PER_MILLION.get(model)
    if prices is None:
        return None
    input_price, output_price = prices
    return (input_price * input_tokens + output_price * output_tokens) / _MILLION
