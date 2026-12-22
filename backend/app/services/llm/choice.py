"""Which model and effort answer a chat turn.

The owner of a workspace sets the provider, a default model and effort, and
may limit the models people can pick. A person picks a model and an effort
for a chat; the chat remembers them. Only models of the workspace's own
provider are offered: where the documents are sent is the owner's decision.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from app.services.llm import pricing

logger = logging.getLogger(__name__)

EFFORTS = ("low", "medium", "high", "xhigh", "max")
DEFAULT = "default"  # in a request: go back to the workspace's setting

# Offered without configuration, strongest first (NEXUSRAG_CHAT_MODELS
# replaces the list of the server's own provider). Ollama lists what is
# installed.
BUILTIN: dict[str, tuple[str, ...]] = {
    "anthropic": ("claude-fable-5-2", "claude-opus-5-6", "claude-opus-5-5", "claude-sonnet-5-6",
                  "claude-sonnet-5-5", "claude-haiku-5-5"),
    "gemini": ("gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"),
    "ollama": (),
}

OLLAMA_LIST_TTL_S = 60
OLLAMA_LIST_TIMEOUT_S = 2.0
_ollama_cache: tuple[float, tuple[str, ...]] | None = None


class ChoiceError(ValueError):
    """The request asks for a model this chat cannot use."""


@dataclass(frozen=True)
class Choice:
    """What a turn runs on. ``model`` / ``effort`` are None for the
    workspace's own setting (what the chat stores)."""
    model: str | None = None
    effort: str | None = None


def efforts_of(provider: str, model: str) -> tuple[str, ...]:
    """The effort levels ``model`` takes; empty when it takes none."""
    if provider != "anthropic":
        return ()
    from app.services.llm.anthropic import supported_efforts
    return supported_efforts(model)


def default_effort(kb) -> str:
    from app.core.config import settings

    value = (getattr(kb, "chat_effort", None) or settings.ANTHROPIC_EFFORT or "high").lower()
    return value if value in EFFORTS else "high"


async def _ollama_models() -> tuple[str, ...]:
    """Chat models installed in Ollama (empty when it does not answer)."""
    global _ollama_cache
    now = time.monotonic()
    if _ollama_cache and now - _ollama_cache[0] < OLLAMA_LIST_TTL_S:
        return _ollama_cache[1]
    import httpx

    from app.core.config import settings
    names: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=OLLAMA_LIST_TIMEOUT_S) as client:
            r = await client.get(f"{settings.OLLAMA_HOST.rstrip('/')}/api/tags")
            r.raise_for_status()
            for m in r.json().get("models") or []:
                name = m.get("name") or ""
                family = ((m.get("details") or {}).get("family") or "").lower()
                if name and "bert" not in family and "embed" not in name.lower():
                    names.append(name)
    except Exception as e:
        logger.info("Ollama model list unavailable: %s", e)
    _ollama_cache = (now, tuple(sorted(names)))
    return _ollama_cache[1]


async def listed_models(kb) -> list[str]:
    """Every model of the workspace's provider this server offers, the
    default included."""
    from app.core.config import settings

    provider, default = pricing.workspace_model(kb)
    own = [m.strip() for m in settings.NEXUSRAG_CHAT_MODELS.split(",") if m.strip()]
    if own and provider == settings.LLM_PROVIDER.lower():
        models = own
    elif provider == "ollama":
        models = list(await _ollama_models())
    else:
        models = list(BUILTIN.get(provider, ()))
    models = list(dict.fromkeys(models))
    return models if default in models else [default, *models]


async def allowed_models(kb) -> list[str]:
    """The listed models people may pick here. The default always is."""
    _, default = pricing.workspace_model(kb)
    limit = getattr(kb, "allowed_models", None)
    models = await listed_models(kb)
    return models if not limit else [m for m in models if m == default or m in limit]


async def resolve(kb, model: str | None, effort: str | None, stored: Choice = Choice()) -> Choice:
    """The choice for a turn. ``model`` / ``effort``: from the request; None
    keeps what the chat remembers, "default" goes back to the workspace's.
    A remembered model that is no longer allowed gives way to the default; one
    asked for now raises :class:`ChoiceError`."""
    provider, default = pricing.workspace_model(kb)
    asked = model.strip() if model else None
    picked = stored.model if asked is None else (None if asked == DEFAULT else asked)
    if picked and picked != default and picked not in await allowed_models(kb):
        if asked:
            raise ChoiceError(f"The model {picked!r} is not available in this workspace")
        picked = None
    level = stored.effort if effort is None else (None if effort == DEFAULT else effort)
    if level and level not in efforts_of(provider, picked or default):
        level = None  # e.g. "max" kept from another model
    return Choice(picked, level)


async def describe_options(kb) -> dict:
    """What the model picker and the workspace settings show."""
    from app.core.config import settings
    from app.services.research import orchestrator_model_for

    provider, default = pricing.workspace_model(kb)
    allowed = set(await allowed_models(kb))
    return {
        "provider": provider,
        "default_model": default,
        "server_model": pricing.server_model(provider),
        "default_effort": default_effort(kb),
        "server_effort": default_effort(None),
        # effort of a Research run when none is chosen
        "research_effort": getattr(kb, "chat_effort", None) or settings.NEXUSRAG_RESEARCH_EFFORT,
        "models": [
            {**pricing.describe(provider, m), "allowed": m in allowed, "efforts": list(efforts_of(provider, m)),
             "research_model": orchestrator_model_for(kb, None if m == default else m)}
            for m in await listed_models(kb)
        ],
    }
