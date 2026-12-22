"""Model prices and billing kinds.

Every LLM request is one of three kinds:

- ``paid``: the model has a price (built in below, or declared in
  ``NEXUSRAG_MODEL_PRICES``); its cost is computed from its tokens.
- ``local``: it runs on the operator's own hardware (Ollama, or a model
  declared ``"local"``); it costs nothing.
- ``unpriced``: a paid provider with no known price. Its cost is unknown and
  is reported as ``None``, never as 0.

``NEXUSRAG_MODEL_PRICES`` is a JSON object keyed by model name. A value is
either ``"local"`` or USD per million tokens::

    {"gemini-3.8-flash": {"input": 0.75, "output": 3.75, "cache_read": 0.075},
     "my-gpu-box-llama": "local"}

``cache_write`` defaults to 1.25x input (Anthropic's 5-minute writes) and
``cache_read`` to 0.1x input. ``above`` with ``input``/``output``/``cache_read``
prices a request whose prompt is longer than ``above`` tokens.

Sources (checked 2026-12-12; Opus 5.6 and Sonnet 5.6 on 2026-12-22): Claude
prices from Anthropic's pricing page;
Gemini 2.5 prices from LiteLLM's model_prices_and_context_window.json (Google's
page was not reachable from the build machine). Gemini 3.x models carry dated
introductory prices that change on 2027-01-01 and are not built in.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache

logger = logging.getLogger(__name__)

PAID, LOCAL, UNPRICED, MIXED = "paid", "local", "unpriced", "mixed"
LOCAL_PROVIDERS = frozenset({"ollama"})


@dataclass(frozen=True)
class Tier:
    above: int          # prompt tokens (input + cache read + cache write)
    input: float
    output: float
    cache_read: float | None = None


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""
    input: float
    output: float
    cache_read: float | None = None   # None = 0.1x input
    cache_write: float | None = None  # None = 1.25x input
    tier: Tier | None = None

    def rates(self, prompt_tokens: int) -> tuple[float, float, float, float]:
        """(input, output, cache read, cache write) for a prompt of this length."""
        if self.tier and prompt_tokens > self.tier.above:
            t = self.tier
            return t.input, t.output, t.cache_read if t.cache_read is not None else t.input * 0.1, t.input * 1.25
        read = self.cache_read if self.cache_read is not None else self.input * 0.1
        write = self.cache_write if self.cache_write is not None else self.input * 1.25
        return self.input, self.output, read, write

    def public(self) -> dict:
        out = {"input": self.input, "output": self.output,
               "cache_read": self.cache_read if self.cache_read is not None else round(self.input * 0.1, 6)}
        if self.tier:
            out["above"] = {"tokens": self.tier.above, "input": self.tier.input, "output": self.tier.output}
        return out


BUILTIN: dict[str, Price] = {
    # Anthropic
    "claude-fable-5-2": Price(8.00, 40.00, 0.20),
    "claude-mythos-5-2": Price(8.00, 40.00, 0.20),
    # 5.1: cache hits at $0.25, not the usual 0.1x (checked against the
    # pricing page, 2026-12-12)
    "claude-fable-5-1": Price(10.00, 50.00, 0.25),
    "claude-mythos-5-1": Price(10.00, 50.00, 0.25),
    "claude-fable-5": Price(10.00, 50.00),
    "claude-mythos-5": Price(10.00, 50.00),
    "claude-opus-5-6": Price(4.00, 20.00, 0.20),
    "claude-opus-5-5": Price(4.00, 20.00, 0.20),
    "claude-opus-5": Price(5.00, 25.00),
    "claude-opus-4-8": Price(5.00, 25.00),
    "claude-opus-4-7": Price(5.00, 25.00),
    "claude-opus-4-6": Price(5.00, 25.00),
    "claude-opus-4-5": Price(5.00, 25.00),  # deprecated, retires 2027-01-22
    "claude-sonnet-5-6": Price(2.00, 10.00, 0.10),
    "claude-sonnet-5-5": Price(2.00, 10.00, 0.10),
    "claude-sonnet-5": Price(2.00, 10.00),
    "claude-sonnet-4-6": Price(3.00, 15.00),
    # Haiku 5.5: higher card above 100K prompt tokens
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01, tier=Tier(100_000, 0.50, 2.50, 0.05)),
    "claude-haiku-4-5": Price(1.00, 5.00),
    # Google (paid tier, standard)
    "gemini-2.5-pro": Price(1.25, 10.00, 0.125, tier=Tier(200_000, 2.50, 15.00, 0.25)),
    "gemini-2.5-flash": Price(0.30, 2.50, 0.03),
    "gemini-2.5-flash-lite": Price(0.10, 0.40, 0.01),
}

_DATE_SUFFIX = re.compile(r"-\d{8}$")


def _parse_price(name: str, raw) -> Price | str | None:
    if raw == LOCAL:
        return LOCAL
    if not isinstance(raw, dict):
        return None
    try:
        tier = None
        if raw.get("above") is not None:
            tier = Tier(int(raw["above"]["tokens"]), float(raw["above"]["input"]), float(raw["above"]["output"]),
                        None if raw["above"].get("cache_read") is None else float(raw["above"]["cache_read"]))
        price = Price(float(raw["input"]), float(raw["output"]),
                      None if raw.get("cache_read") is None else float(raw["cache_read"]),
                      None if raw.get("cache_write") is None else float(raw["cache_write"]), tier)
    except (KeyError, TypeError, ValueError):
        return None
    if min(price.input, price.output) < 0:
        return None
    return price


@lru_cache(maxsize=8)
def _overrides(raw: str) -> dict[str, Price | str]:
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("NEXUSRAG_MODEL_PRICES is not valid JSON; ignored")
        return {}
    if not isinstance(data, dict):
        logger.warning("NEXUSRAG_MODEL_PRICES must be a JSON object; ignored")
        return {}
    out: dict[str, Price | str] = {}
    for name, value in data.items():
        parsed = _parse_price(str(name), value)
        if parsed is None:
            logger.warning("NEXUSRAG_MODEL_PRICES: entry %r ignored (needs input and output prices, or \"local\")",
                           name)
            continue
        out[str(name)] = parsed
    return out


def overrides() -> dict[str, Price | str]:
    from app.core.config import settings

    return _overrides(settings.NEXUSRAG_MODEL_PRICES or "")


def classify(provider: str | None, model: str | None) -> tuple[str, Price | None]:
    """(kind, price) of a model; the declared prices win over the built-in ones."""
    model = (model or "").strip()
    ov = overrides()
    for name in (model, _DATE_SUFFIX.sub("", model)):
        if name in ov:
            return (LOCAL, None) if ov[name] == LOCAL else (PAID, ov[name])  # type: ignore[return-value]
    if (provider or "").lower() in LOCAL_PROVIDERS:
        return LOCAL, None
    for name in (model, _DATE_SUFFIX.sub("", model)):
        if name in BUILTIN:
            return PAID, BUILTIN[name]
    return UNPRICED, None


def request_cost(price: Price, *, input_tokens: int, output_tokens: int, cache_read_tokens: int = 0,
                 cache_write_tokens: int = 0) -> float:
    """USD of one request (the prompt-length tier is chosen per request)."""
    prompt = input_tokens + cache_read_tokens + cache_write_tokens
    inp, out, read, write = price.rates(prompt)
    return (input_tokens * inp + output_tokens * out + cache_read_tokens * read
            + cache_write_tokens * write) / 1_000_000


def combine(kinds: dict[str, int]) -> str | None:
    """Billing kind of a total from its request counts per kind."""
    paid, local, unpriced = kinds.get(PAID, 0), kinds.get(LOCAL, 0), kinds.get(UNPRICED, 0)
    if unpriced and paid:
        return MIXED
    if unpriced:
        return UNPRICED
    if paid:
        return PAID
    if local:
        return LOCAL
    return None


def server_model(provider: str) -> str:
    """The server's default model of ``provider``."""
    from app.core.config import settings

    return {"ollama": settings.OLLAMA_MODEL, "anthropic": settings.ANTHROPIC_MODEL}.get(
        provider, settings.LLM_MODEL_FAST)


def workspace_model(kb, model: str | None = None) -> tuple[str, str]:
    """(provider, model) a workspace chats with, without building a client.
    ``model``: the one picked for a chat, if any."""
    from app.core.config import settings

    provider = ((getattr(kb, "chat_provider", None) if kb is not None else None) or settings.LLM_PROVIDER).lower()
    custom = getattr(kb, "chat_model", None) if kb is not None and getattr(kb, "chat_provider", None) else None
    return provider, model or custom or server_model(provider)


def describe(provider: str, model: str) -> dict:
    kind, price = classify(provider, model)
    return {"provider": provider, "model": model, "billing": kind, "price": price.public() if price else None}
