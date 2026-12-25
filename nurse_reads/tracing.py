"""Sentry setup: what is sent, and what each call cost."""

import os

import sentry_sdk
from sentry_sdk.integrations.httpx2 import Httpx2Integration
from sentry_sdk.integrations.stdlib import StdlibIntegration

# USD per million tokens (input, output), list prices on 2026-12-25.
PRICES = {
    "google/gemma-4-31b-it": (0.069, 0.115),
    "deepseek/deepseek-v4.1-flash": (0.106, 0.513),
}


def call_cost(model: str | None, tokens_in: int | None, tokens_out: int | None) -> float | None:
    if model not in PRICES or tokens_in is None or tokens_out is None:
        return None
    price_in, price_out = PRICES[model]
    return (tokens_in * price_in + tokens_out * price_out) / 1_000_000


def add_cost(span, _hint):
    """Sentry keeps a cost we send, so the dashboard shows this endpoint's price and not another one's."""
    attributes = span.get("attributes") or {}

    def value(key):
        item = attributes.get(key)
        return item.get("value") if isinstance(item, dict) else item

    if value("sentry.op") == "gen_ai.chat":
        cost = call_cost(
            value("gen_ai.request.model"),
            value("gen_ai.usage.input_tokens"),
            value("gen_ai.usage.output_tokens"),
        )
        if cost is not None:
            sample = attributes.get("gen_ai.usage.input_tokens")
            attributes["gen_ai.cost.total_tokens"] = (
                {"value": cost, "type": "double"} if isinstance(sample, dict) else cost
            )
    return span


def start(release: str, **options) -> None:
    sentry_sdk.init(
        dsn=os.environ.get("SENTRY_DSN") or None,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "replay"),
        release=release,
        traces_sample_rate=1.0,
        # The sentences are public test data, so prompts and notes are recorded in full.
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
        # Without this, every trace carries subprocess and HTTP spans, and trace headers go to the model host.
        disabled_integrations=[StdlibIntegration, Httpx2Integration],
        before_send_span=add_cost,
        **options,
    )
