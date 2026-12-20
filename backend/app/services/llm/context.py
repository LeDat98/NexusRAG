"""Context window meter (08 §10.7): how full the model's context was.

Providers report the exact size of each request (Claude: input plus cache
tokens; Gemini: prompt tokens; Ollama: prompt_eval_count). None of them
reports what the request was made of, so the split by part (system prompt,
tools, messages, documents...) is estimated from the text we sent and
scaled so the parts add up to the exact total. The UI says "estimated".

Ollama reuses its cache of the previous prompt and then reports only the
tokens it evaluated again, so a report far below the estimate is not used:
the meter shows the estimate instead and says so.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache

logger = logging.getLogger(__name__)

# Parts in display order. "free" and "reserved" are added by the snapshot.
PARTS = ("messages", "results", "tools", "mcp", "skills", "system")
LABELS = {
    "messages": "Messages",
    "results": "Documents & tool results",
    "tools": "Built-in tools",
    "mcp": "Connected tools",
    "skills": "Skills",
    "system": "System prompt",
    "reserved": "Reserved for the answer",
    "free": "Free space",
}

# A rough tokens-per-image figure (Claude: about width*height/750, capped near
# 1,600 for a 1.15 MP image); only used to weigh images against text.
IMAGE_TOKENS = 1_500
# Below this share of the estimate, an Ollama prompt count is a cache hit.
_CACHED_PROMPT_RATIO = 0.6
# Ollama's default context when nothing else is known (Ollama FAQ).
OLLAMA_DEFAULT_CONTEXT = 4_096
TOP_TOOLS = 40

# Input context of models whose provider cannot be asked (or did not answer).
# Claude: Models API max_input_tokens; Gemini: models.get input_token_limit.
_WINDOWS: dict[str, int] = {
    "claude-haiku-4-5": 200_000,
    "gemini-2.5-pro": 1_048_576,
    "gemini-2.5-flash": 1_048_576,
    "gemini-2.5-flash-lite": 1_048_576,
}
_CLAUDE_DEFAULT = 1_000_000  # every current Claude model but Haiku 4.5


def estimate_tokens(text: str | None) -> int:
    """About 4 bytes of UTF-8 per token: close for English, and it gives
    Vietnamese (2-3 bytes per accented letter) its larger share."""
    if not text:
        return 0
    return max(1, round(len(text.encode("utf-8")) / 4))


def tool_tokens(tool) -> int:
    schema = {"name": getattr(tool, "name", ""), "description": getattr(tool, "description", ""),
              "input_schema": getattr(tool, "parameters", {})}
    return estimate_tokens(json.dumps(schema, ensure_ascii=False, separators=(",", ":")))


@lru_cache(maxsize=8)
def _declared(raw: str) -> dict[str, int]:
    """NEXUSRAG_MODEL_CONTEXT: {"model": tokens}. Bad entries are skipped."""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("NEXUSRAG_MODEL_CONTEXT is not JSON; ignored")
        return {}
    out = {}
    for model, value in (data.items() if isinstance(data, dict) else []):
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            out[str(model)] = value
        else:
            logger.warning("NEXUSRAG_MODEL_CONTEXT[%r] must be a positive integer; ignored", model)
    return out


def declared_window(model: str | None) -> int | None:
    from app.core.config import settings

    if not model:
        return None
    table = _declared(settings.NEXUSRAG_MODEL_CONTEXT)
    if model in table:
        return table[model]
    import re
    base = re.sub(r"-\d{8}$", "", model)
    return table.get(base)


def table_window(provider: str | None, model: str | None) -> int | None:
    import re

    if not model:
        return None
    base = re.sub(r"-\d{8}$", "", model)
    if base in _WINDOWS:
        return _WINDOWS[base]
    if provider == "anthropic" and base.startswith("claude-"):
        return _CLAUDE_DEFAULT
    return None


@dataclass
class _Request:
    parts: dict[str, int]
    tools: list[dict]
    images: int
    estimate: int


@dataclass
class ContextTracker:
    """Follows the model requests of one chat turn and keeps the largest."""
    history_total: int = 0
    history_sent: int = 0
    _pending: _Request | None = None
    _peak: tuple[_Request, int, bool, object] | None = None
    requests: int = 0
    _tool_cache: dict[str, int] = field(default_factory=dict)

    def begin(self, *, system: str, tools: list | None, messages: list[str], results: list[str],
              images: int = 0, skill_texts: list[str] = (), mcp_texts: list[str] = (),
              is_mcp=lambda name: False, is_skill=lambda name: False) -> None:
        """Before a request: estimate what it is made of."""
        system = system or ""
        skills = sum(estimate_tokens(t) for t in skill_texts if t and t in system)
        mcp = sum(estimate_tokens(t) for t in mcp_texts if t and t in system)
        parts = {
            "messages": sum(estimate_tokens(m) for m in messages),
            "results": sum(estimate_tokens(r) for r in results) + images * IMAGE_TOKENS,
            "tools": 0, "mcp": mcp, "skills": skills,
            "system": max(0, estimate_tokens(system) - skills - mcp),
        }
        listed = []
        for t in tools or []:
            name = getattr(t, "name", "")
            n = self._tool_cache.get(name)
            if n is None:
                n = self._tool_cache[name] = tool_tokens(t)
            kind = "mcp" if is_mcp(name) else "skills" if is_skill(name) else "tools"
            parts[kind] += n
            listed.append({"name": name, "tokens": n, "kind": kind})
        self._pending = _Request(parts, listed, images, sum(parts.values()))

    def end(self, usage) -> None:
        """After a request: pair the estimate with the reported size."""
        req, self._pending = self._pending, None
        if req is None or usage is None:
            return
        self.requests += 1
        reported = (usage.input_tokens or 0) + (usage.cache_read_tokens or 0) + (usage.cache_write_tokens or 0)
        exact = reported > 0
        if getattr(usage, "provider", None) == "ollama" and reported < _CACHED_PROMPT_RATIO * req.estimate:
            exact = False  # a prompt-cache hit: Ollama counted only the new part
        size = reported if exact else req.estimate
        if self._peak is None or size >= self._peak[1]:
            self._peak = (req, size, exact, usage)

    @property
    def used(self) -> int | None:
        return self._peak[1] if self._peak else None

    @property
    def model(self) -> tuple[str | None, str | None]:
        if not self._peak:
            return None, None
        u = self._peak[3]
        return getattr(u, "provider", None), getattr(u, "model", None)

    def snapshot(self, window: int | None, source: str | None, *, reserved_output: int | None = None) -> dict | None:
        """The meter for the largest request of the turn; None without one."""
        if not self._peak:
            return None
        req, size, exact, usage = self._peak
        scaled = _scale(req.parts, size)
        parts = [{"key": k, "label": LABELS[k], "tokens": scaled[k]} for k in PARTS if scaled[k] > 0]
        out = {
            "provider": getattr(usage, "provider", None) or None,
            "model": getattr(usage, "model", None) or None,
            "window": window,
            "window_source": source if window else None,
            "used": size,
            "exact": exact,
            "parts": parts,
            "tools": sorted(req.tools, key=lambda t: -t["tokens"])[:TOP_TOOLS],
            "tool_count": len(req.tools),
            "history_sent": self.history_sent,
            "history_dropped": max(0, self.history_total - self.history_sent),
            "requests": self.requests,
        }
        if window:
            reserved = min(reserved_output or 0, max(0, window - size))
            if reserved:
                parts.append({"key": "reserved", "label": LABELS["reserved"], "tokens": reserved})
            free = max(0, window - size - reserved)
            parts.append({"key": "free", "label": LABELS["free"], "tokens": free})
            out["percent"] = round(100 * size / window, 1)
            # the estimate is above the window: the local model cut the prompt
            out["truncated"] = req.estimate > window and (usage.provider == "ollama")
        return out


def _scale(parts: dict[str, int], total: int) -> dict[str, int]:
    """Scale the estimated parts to the exact total; whole tokens that add up."""
    est = sum(parts.values())
    if est <= 0:
        return {**{k: 0 for k in parts}, "messages": total}
    exact = {k: v * total / est for k, v in parts.items()}
    out = {k: int(v) for k, v in exact.items()}
    rest = total - sum(out.values())
    for k in sorted(exact, key=lambda k: exact[k] - out[k], reverse=True)[:rest]:
        out[k] += 1
    return out


async def window_for(provider, model: str | None, provider_name: str | None = None) -> tuple[int | None, str | None]:
    """The model's input context: a declared size first, then the provider
    (Models API, models.get, Ollama), then the built-in table."""
    declared = declared_window(model)
    if declared:
        return declared, "setting"
    asker = getattr(provider, "context_window", None)
    if asker is not None and model:
        try:
            found = await asker(model)
        except Exception as e:  # a lookup must never cost the answer
            logger.info("Context window lookup failed for %s: %s", model, e)
            found = None
        if found and found[0]:
            return found
    size = table_window(provider_name or getattr(provider, "name", None), model)
    return (size, "table") if size else (None, None)
