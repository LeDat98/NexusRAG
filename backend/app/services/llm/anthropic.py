"""
Anthropic (Claude) LLM Provider
================================
Concrete implementation using the official ``anthropic`` Python SDK.

Targets the current Claude models (``claude-haiku-5-5``, ``claude-sonnet-5-6``,
``claude-opus-5-6``, the 5.5 models ...). Notes on the request shape these models accept:

- Sampling parameters (``temperature`` …) are not sent: current models reject
  non-default values and the SDK no longer exposes them. The ``temperature``
  argument of the :class:`LLMProvider` interface is accepted and ignored.
- Thinking is always adaptive. Depth is controlled with ``output_config.effort``
  (``think=False`` → ``low`` effort; ``think=True`` → ``ANTHROPIC_EFFORT`` and a
  summarized thinking display so the UI can stream the reasoning).
  ``{"type": "disabled"}`` is avoided because Sonnet and Opus reject it from
  5.5 on. From 5.6 on a summary arrives in one piece when its block ends, and
  a block may have none.
  Models from before adaptive thinking (Opus 4.5, Haiku 4.5) reject it: they
  get a thinking token budget instead, and effort only where they take it.
- Native tool calling: ``astream`` yields a ``function_call`` chunk per
  ``tool_use`` block and ends with a ``turn_end`` chunk carrying the assistant
  content. :meth:`build_tool_turn` appends that content unchanged (thinking
  blocks must be passed back as-is) and answers every ``tool_use`` id.
- Refusals (``stop_reason == "refusal"``) are handled explicitly. For models
  that support it, the server-side refusal fallback is enabled
  (``fallbacks="default"``).
- From 5.6 on, a schema (structured output or a strict tool) can fail: the
  response ends with ``schema_enforcement_failed``. It is dropped and the
  request is sent once more (``_SCHEMA_ATTEMPTS``).
- From 5.6 on, a thinking block is refused (400) once the system prompt, the
  tools or an earlier message changed. Histories here are append-only within a
  turn; a caller that must change the request calls :meth:`forget_reasoning`.
"""
from __future__ import annotations

import base64
import json
import functools
import re
import inspect
import logging
import time
from typing import Any, AsyncGenerator, Optional

import anthropic

from app.services.llm.base import LLMProvider
from app.services.llm.types import (
    LLMImagePart,
    LLMMessage,
    LLMResult,
    LLMUsage,
    StreamChunk,
    ToolCallResult,
    ToolSpec,
)
from app.services.llm.usage import price_request, record_usage

# model -> max_input_tokens from the Models API (None: the API had no size)
_WINDOWS: dict[str, int | None] = {}

logger = logging.getLogger(__name__)


class ServerToolRun:
    """Result of :meth:`AnthropicLLMProvider.arun_server_tools`."""

    def __init__(self) -> None:
        self.content: list = []
        self.usage = LLMUsage()
        self.stop_reason: Optional[str] = None
        self.container_id: Optional[str] = None
        self.error: Optional[str] = None

    @property
    def model(self) -> str:
        return self.usage.model

# Beta flag for the server-side refusal fallback.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Model families for which the server-side ``fallbacks`` parameter is offered.
# (Claude Haiku 5.5 has no server-side fallback.)
_FALLBACK_MODEL_PREFIXES = (
    "claude-sonnet-5-5",
    "claude-sonnet-5-6",
    "claude-opus-5",  # and 5.5, 5.6
    "claude-fable-",
    "claude-mythos-",
)

# Requests sent when the output does not match the schema: the first one and
# one more (it is billed again, and sending it again often succeeds).
_SCHEMA_FAILED = "schema_enforcement_failed"
_SCHEMA_ATTEMPTS = 2
SCHEMA_FAILED_MESSAGE = "The model's tool call did not match the tool's format. Please try again."

_VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max"}

# Models from before adaptive thinking: thinking takes ``budget_tokens``
# (at least 1024, below ``max_tokens``). Of these only Opus 4.5 takes an
# effort, and only up to ``high``; the others reject the parameter.
_BUDGET_THINKING = re.compile(r"^claude-(opus|sonnet|haiku)-4(-[015])?(-\d{8})?$")
_EFFORT_UP_TO_HIGH = re.compile(r"^claude-opus-4-5(-\d{8})?$")
# ``xhigh`` came after these.
_EFFORT_NO_XHIGH = re.compile(r"^claude-(opus|sonnet)-4-6(-\d{8})?$")
_MIN_THINKING_BUDGET = 1024


def budget_thinking(model: str) -> bool:
    """The model predates adaptive thinking (it takes a token budget)."""
    return bool(_BUDGET_THINKING.match(model or ""))


def effort_for(model: str, effort: str) -> str | None:
    """The effort to send to ``model``, or None when it takes none. A level the
    model lacks becomes the highest one below it."""
    levels = supported_efforts(model)
    if not levels or effort in levels:
        return effort if levels else None
    order = ("low", "medium", "high", "xhigh", "max")
    below = [x for x in levels if effort in order and order.index(x) < order.index(effort)]
    return below[-1] if below else "high"


def supported_efforts(model: str) -> tuple[str, ...]:
    """The effort levels ``model`` accepts, lowest first; empty when none."""
    if _EFFORT_UP_TO_HIGH.match(model or ""):
        return ("low", "medium", "high")
    if budget_thinking(model):
        return ()
    if _EFFORT_NO_XHIGH.match(model or ""):
        return ("low", "medium", "high", "max")
    return ("low", "medium", "high", "xhigh", "max")


def thinking_params(model: str, think: bool, effort: str, max_tokens: int) -> dict:
    """``thinking`` and ``output_config.effort`` for one request to ``model``."""
    if not budget_thinking(model):
        return {"thinking": {"type": "adaptive", "display": "summarized"} if think else {"type": "adaptive"},
                "output_config": {"effort": effort_for(model, effort)}}
    out: dict[str, Any] = {}
    budget = max(_MIN_THINKING_BUDGET, max_tokens // 2)
    if think and budget < max_tokens:
        out["thinking"] = {"type": "enabled", "budget_tokens": budget}
    level = effort_for(model, effort)
    if level:
        out["output_config"] = {"effort": level}
    return out

REFUSAL_MESSAGE = (
    "The model declined to answer this request. Please rephrase your question."
)

# Block types that must not be echoed when they appear *before* the last
# ``fallback`` block of a response (they belong to the model that declined).
_REASONING_BLOCKS = {"thinking", "redacted_thinking"}
_PRE_FALLBACK_DROP = _REASONING_BLOCKS | {"tool_use"}


def _block_type(block) -> str | None:
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


@functools.lru_cache(maxsize=8)
def _sdk_param_names(method) -> frozenset[str] | None:
    try:
        sig = inspect.signature(method)
    except (TypeError, ValueError):
        return None
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return None
    return frozenset(sig.parameters)


def _fit_to_sdk(method, params: dict) -> dict:
    """Send request fields the installed SDK does not know yet via ``extra_body``.

    ``marker-pdf`` pins ``anthropic<1``, so this provider must also work with
    0.x SDKs, whose ``messages.stream`` lacks newer keyword arguments such as
    ``output_config`` or ``cache_control``. The API accepts them either way.
    """
    known = _sdk_param_names(getattr(method, "__func__", method))
    if known is None:
        return params
    fitted = {k: v for k, v in params.items() if k in known}
    extra = {k: v for k, v in params.items() if k not in known}
    if extra:
        fitted["extra_body"] = {**params.get("extra_body", {}), **extra}
    return fitted


def _image_block(img: LLMImagePart) -> dict:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": img.mime_type or "image/png",
            "data": base64.standard_b64encode(img.data).decode("ascii"),
        },
    }


def to_anthropic_tools(tools: list[ToolSpec]) -> list[dict]:
    """Convert provider-neutral ToolSpecs to Messages API tool definitions."""
    result = []
    for t in tools:
        schema = dict(t.parameters)
        if not t.strict:
            # strict mode accepts only part of JSON Schema (no maxItems,
            # minLength, minimum...); an outside schema is sent as written
            result.append({"name": t.name, "description": t.description, "input_schema": schema})
            continue
        schema.setdefault("additionalProperties", False)
        result.append({
            "name": t.name,
            "description": t.description,
            "strict": True,
            "input_schema": schema,
        })
    return result


class AnthropicLLMProvider(LLMProvider):
    """Anthropic Claude text/multimodal generation with native tool calling."""

    name = "anthropic"
    keep_system_prompt_in_tool_loop = True

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-5-5",
        effort: str = "high",
        enable_fallback: bool = True,
        base_url: Optional[str] = None,
        timeout: float = 300.0,
    ):
        client_kwargs: dict[str, Any] = {"api_key": api_key, "timeout": timeout}
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = anthropic.Anthropic(**client_kwargs)
        self._aclient = anthropic.AsyncAnthropic(**client_kwargs)
        self._model = model
        effort = (effort or "high").lower()
        if effort not in _VALID_EFFORTS:
            logger.warning("Invalid ANTHROPIC_EFFORT %r — using 'high'", effort)
            effort = "high"
        self._effort = effort
        self._use_fallback = enable_fallback and model.startswith(_FALLBACK_MODEL_PREFIXES)

    # ------------------------------------------------------------------
    # Request building
    # ------------------------------------------------------------------

    @staticmethod
    def _build_content(msg: LLMMessage) -> str | list[dict]:
        """Convert an LLMMessage into Anthropic content (images before text)."""
        if not msg.images:
            return msg.content or ""
        blocks: list[dict] = [_image_block(img) for img in msg.images]
        if msg.content:
            blocks.append({"type": "text", "text": msg.content})
        return blocks

    @classmethod
    def _to_messages(
        cls,
        messages: list[LLMMessage],
        system_prompt: Optional[str] = None,
    ) -> tuple[str, list[dict]]:
        """Split LLMMessages into (system text, Anthropic ``messages`` list).

        ``system``-role messages are merged into the top-level system prompt.
        Messages carrying ``_raw_provider_content`` (an Anthropic message dict,
        e.g. an assistant turn with tool_use or a user turn with tool_result)
        are passed through unchanged.
        """
        system_parts: list[str] = [system_prompt] if system_prompt else []
        result: list[dict] = []

        for msg in messages:
            if msg._raw_provider_content is not None:
                result.append(msg._raw_provider_content)
                continue
            if msg.role == "system":
                if msg.content:
                    system_parts.append(msg.content)
                continue
            role = "assistant" if msg.role == "assistant" else "user"
            content = cls._build_content(msg)
            if role == "assistant" and not content:
                continue  # the API rejects empty assistant turns
            result.append({"role": role, "content": content})

        # The conversation must start with a user turn.
        while result and result[0]["role"] != "user":
            result.pop(0)
        if not result:
            result.append({"role": "user", "content": "(empty)"})

        return "\n\n".join(p for p in system_parts if p), result

    def _thinking_params(self, think: bool, max_tokens: int) -> dict:
        return thinking_params(self._model, think, self._effort if think else "low", max_tokens)

    def _request_params(
        self,
        messages: list[LLMMessage],
        *,
        max_tokens: int,
        system_prompt: Optional[str],
        think: bool,
        tools: list[ToolSpec] | None = None,
    ) -> dict:
        system, api_messages = self._to_messages(messages, system_prompt)
        params: dict[str, Any] = {
            "model": self._model,
            "max_tokens": max_tokens,
            "messages": api_messages,
            # Auto-cache the stable prefix (tools + system + earlier turns).
            "cache_control": {"type": "ephemeral"},
            **self._thinking_params(think, max_tokens),
        }
        if system:
            # Explicit breakpoint on the system prompt: it is stable across
            # requests (chat instructions, or a whole document for contextual
            # chunking), so later requests reuse it even when the messages
            # after it differ. The top-level automatic breakpoint still caches
            # the growing conversation.
            params["system"] = [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ]
        if tools:
            params["tools"] = to_anthropic_tools(tools)
            # With several tools the agent runs every call of a turn
            # (build_tool_results); with a single tool (the search-only agent)
            # only one call per step is executed, so ask for one.
            params["tool_choice"] = (
                {"type": "auto"} if len(tools) > 1
                else {"type": "auto", "disable_parallel_tool_use": True}
            )
        if self._use_fallback:
            params["betas"] = [_FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def _stream_ctx(self, client, params: dict):
        """Open a streaming context on the beta endpoint when fallbacks are on."""
        method = client.beta.messages.stream if "betas" in params else client.messages.stream
        return method(**_fit_to_sdk(method, params))

    # ------------------------------------------------------------------
    # Response helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _post_fallback_index(content: list) -> int:
        """Index of the first block after the last ``fallback`` block (0 if none)."""
        idx = 0
        for i, block in enumerate(content):
            if getattr(block, "type", None) == "fallback":
                idx = i + 1
        return idx

    @classmethod
    def _echoable_content(cls, content: list) -> list:
        """Assistant content to append to history, per the fallback echo rule."""
        boundary = cls._post_fallback_index(content)
        if boundary == 0:
            return list(content)
        return [
            b for i, b in enumerate(content)
            if i >= boundary - 1 or getattr(b, "type", None) not in _PRE_FALLBACK_DROP
        ]

    @classmethod
    def _extract(cls, message) -> tuple[str, str]:
        """Return (text, thinking) from a final message."""
        boundary = cls._post_fallback_index(message.content)
        text, thinking = "", ""
        for i, block in enumerate(message.content):
            btype = getattr(block, "type", None)
            if btype == "text" and i >= boundary:
                text += block.text
            elif btype == "thinking" and i >= boundary:
                thinking += block.thinking or ""
        return text, thinking

    def _usage(self, message, started: float) -> LLMUsage:
        u = getattr(message, "usage", None)
        usage = LLMUsage(
            provider="anthropic",
            model=getattr(message, "model", None) or self._model,
            input_tokens=getattr(u, "input_tokens", 0) or 0,
            output_tokens=getattr(u, "output_tokens", 0) or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
            latency_ms=int((time.monotonic() - started) * 1000),
            web_search_requests=getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0,
        )
        price_request(usage)
        record_usage(usage)
        return usage

    def _log_stop(self, message) -> None:
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            logger.warning(
                "Claude refused | model=%s | category=%s | explanation=%s",
                self._model,
                getattr(details, "category", None),
                getattr(details, "explanation", None),
            )
        elif message.stop_reason == "max_tokens":
            logger.warning(
                "Claude response truncated at max_tokens | model=%s", self._model,
            )
        elif message.stop_reason == _SCHEMA_FAILED:
            logger.warning("Claude output did not match the schema | model=%s", self._model)

    # ------------------------------------------------------------------
    # LLMProvider interface
    # ------------------------------------------------------------------

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,  # ignored — not supported by current models
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        params = self._request_params(
            messages, max_tokens=max_tokens, system_prompt=system_prompt, think=think,
        )
        started = time.monotonic()
        try:
            with self._stream_ctx(self._client, params) as stream:
                message = stream.get_final_message()
        except anthropic.APIError as e:
            logger.error("Anthropic LLM call failed: %s", e)
            return LLMResult(content="") if think else ""

        self._usage(message, started)
        self._log_stop(message)
        text, thinking = self._extract(message)
        return LLMResult(content=text, thinking=thinking) if think else text

    async def acomplete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,  # ignored
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        params = self._request_params(
            messages, max_tokens=max_tokens, system_prompt=system_prompt, think=think,
        )
        started = time.monotonic()
        try:
            async with self._stream_ctx(self._aclient, params) as stream:
                message = await stream.get_final_message()
        except anthropic.APIError as e:
            logger.error("Anthropic async LLM call failed: %s", e)
            return LLMResult(content="") if think else ""

        self._usage(message, started)
        self._log_stop(message)
        text, thinking = self._extract(message)
        return LLMResult(content=text, thinking=thinking) if think else text

    async def astream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,  # ignored
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
        tools: list[ToolSpec] | None = None,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Streaming generation with native tool calling.

        Yields ``thinking`` / ``text`` chunks as they arrive, then a
        ``function_call`` chunk per ``tool_use`` block, a ``usage`` chunk and
        finally a ``turn_end`` chunk carrying the assistant content. A
        response whose tool call does not match the schema is dropped (a
        ``restart`` chunk when some of its text was already sent) and asked
        for once more.
        """
        params = self._request_params(
            messages,
            max_tokens=max_tokens,
            system_prompt=system_prompt,
            think=think,
            tools=tools,
        )

        for attempt in range(1, _SCHEMA_ATTEMPTS + 1):
            started = time.monotonic()
            text_sent = False
            try:
                async with self._stream_ctx(self._aclient, params) as stream:
                    async for event in stream:
                        if event.type == "content_block_start":
                            if getattr(event.content_block, "type", None) == "fallback":
                                # A fallback model took over mid-response; it
                                # restarts the answer from the beginning.
                                logger.info("Claude fallback engaged | model=%s", self._model)
                        elif event.type == "content_block_delta":
                            delta = event.delta
                            if delta.type == "text_delta" and delta.text:
                                text_sent = True
                                yield StreamChunk(type="text", text=delta.text)
                            elif delta.type == "thinking_delta" and delta.thinking:
                                yield StreamChunk(type="thinking", text=delta.thinking)
                    message = await stream.get_final_message()
            except anthropic.APIError as e:
                logger.error("Anthropic streaming failed: %s", e)
                yield StreamChunk(type="error", text=str(e)[:500])
                yield StreamChunk(type="text", text="")
                return

            yield StreamChunk(type="usage", usage=self._usage(message, started))
            self._log_stop(message)
            if message.stop_reason != _SCHEMA_FAILED:
                break
            if text_sent:
                yield StreamChunk(type="restart")
            if attempt == _SCHEMA_ATTEMPTS:
                yield StreamChunk(type="error", text=SCHEMA_FAILED_MESSAGE)
                yield StreamChunk(type="text", text="")
                return

        if message.stop_reason == "refusal":
            # the category first, so the caller can tell a refusal from an answer
            category = getattr(getattr(message, "stop_details", None), "category", None)
            yield StreamChunk(type="refusal", text=category or "")
            yield StreamChunk(type="text", text=REFUSAL_MESSAGE)
            return

        assistant_content = self._echoable_content(message.content)
        boundary = self._post_fallback_index(message.content)
        tool_uses = [
            b for i, b in enumerate(message.content)
            if i >= boundary and getattr(b, "type", None) == "tool_use"
        ]
        if tool_uses and message.stop_reason == "max_tokens":
            # A truncated tool input parses as a partial object — don't run it.
            logger.warning("Tool call truncated by max_tokens — ignoring it")
            tool_uses = []

        for block in tool_uses:
            args = block.input if isinstance(block.input, dict) else {}
            yield StreamChunk(
                type="function_call",
                function_call={"name": block.name, "args": args, "id": block.id},
            )
        yield StreamChunk(
            type="turn_end",
            assistant_turn={"role": "assistant", "content": assistant_content},
        )

    async def acomplete_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict,
        system_prompt: Optional[str] = None,
        max_tokens: int = 8000,
        effort: Optional[str] = None,
    ) -> tuple[dict | None, LLMUsage | None]:
        """One request constrained to ``schema`` (structured outputs).

        Returns ``(parsed JSON, usage)``; ``(None, usage)`` on refusal,
        truncation, output that does not match the schema twice in a row, or
        an API error (logged). ``usage`` covers every request sent."""
        params = self._request_params(
            messages, max_tokens=max_tokens, system_prompt=system_prompt, think=False,
        )
        level = effort_for(self._model, effort if effort in _VALID_EFFORTS else self._effort)
        params["output_config"] = {
            **({"effort": level} if level else {}),
            "format": {"type": "json_schema", "schema": schema},
        }
        usage: LLMUsage | None = None
        for _ in range(_SCHEMA_ATTEMPTS):
            started = time.monotonic()
            try:
                async with self._stream_ctx(self._aclient, params) as stream:
                    message = await stream.get_final_message()
            except anthropic.APIError as e:
                logger.error("Anthropic structured call failed: %s", e)
                return None, usage
            spent = self._usage(message, started)
            if usage is None:
                usage = spent
            else:
                usage.add(spent)
            self._log_stop(message)
            if message.stop_reason != _SCHEMA_FAILED:
                break
        if message.stop_reason in ("refusal", "max_tokens", _SCHEMA_FAILED):
            return None, usage
        text, _ = self._extract(message)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            logger.warning("Structured output was not valid JSON | model=%s", self._model)
            return None, usage
        return (data if isinstance(data, dict) else None), usage

    async def arun_server_tools(
        self,
        messages: list[dict],
        *,
        tools: list[dict],
        system_prompt: Optional[str] = None,
        max_tokens: int = 16000,
        effort: Optional[str] = None,
        max_continuations: int = 4,
    ) -> "ServerToolRun":
        """Run a request that uses Anthropic-hosted tools only (web search,
        code execution) to the end, resuming ``pause_turn`` responses.

        ``messages`` are Messages API dicts (they may hold ``container_upload``
        blocks). Every response's content is kept, in order, in the result.
        The server-side refusal fallback is not used here: the turn is resumed
        by echoing content, which the fallback echo rule would complicate."""
        history = list(messages)
        run = ServerToolRun()
        container_id: Optional[str] = None
        for _ in range(max_continuations + 1):
            params: dict[str, Any] = {
                "model": self._model,
                "max_tokens": max_tokens,
                "messages": history,
                "tools": tools,
                **thinking_params(self._model, False, effort if effort in _VALID_EFFORTS else self._effort,
                                  max_tokens),
            }
            if system_prompt:
                params["system"] = system_prompt
            if container_id:
                params["container"] = container_id
            started = time.monotonic()
            try:
                async with self._stream_ctx(self._aclient, params) as stream:
                    message = await stream.get_final_message()
            except anthropic.APIError as e:
                logger.error("Anthropic server-tool call failed: %s", e)
                run.error = type(e).__name__
                break
            run.usage.add(self._usage(message, started))
            self._log_stop(message)
            run.content.extend(message.content)
            run.stop_reason = message.stop_reason
            container = getattr(message, "container", None)
            if container is not None and getattr(container, "id", None):
                container_id = container.id
            if message.stop_reason != "pause_turn":
                break
            # Resume: echo the paused turn unchanged, no extra user message.
            history.append({"role": "assistant", "content": message.content})
        run.container_id = container_id
        return run

    def build_tool_turn(
        self,
        assistant_turn: object | None,
        calls: list[dict],
        result_text: str,
        images: list[LLMImagePart] | None = None,
    ) -> list[LLMMessage]:
        """Append the assistant turn unchanged, then a ``tool_result`` for
        every ``tool_use`` id (images go inside the first tool_result)."""
        tool_ids = [c["id"] for c in calls if c.get("id")]
        if assistant_turn is None or not tool_ids:
            return super().build_tool_turn(assistant_turn, calls, result_text, images)
        return [
            LLMMessage(role="assistant", _raw_provider_content=assistant_turn),
            LLMMessage(
                role="user",
                _raw_provider_content=build_tool_result_message(tool_ids, result_text, images),
            ),
        ]

    def build_tool_results(
        self,
        assistant_turn: object | None,
        results: list[ToolCallResult],
    ) -> list[LLMMessage]:
        """Append the assistant turn unchanged, then one ``tool_result`` per
        ``tool_use`` id, in a single user message (images inside the result
        they belong to; failures marked ``is_error``)."""
        if assistant_turn is None or not all(r.call.get("id") for r in results):
            return super().build_tool_results(assistant_turn, results)
        blocks: list[dict] = []
        for r in results:
            content: list[dict] = [{"type": "text", "text": r.text or "(no output)"}]
            content.extend(_image_block(img) for img in r.images)
            block = {"type": "tool_result", "tool_use_id": r.call["id"], "content": content}
            if r.is_error:
                block["is_error"] = True
            blocks.append(block)
        return [
            LLMMessage(role="assistant", _raw_provider_content=assistant_turn),
            LLMMessage(role="user", _raw_provider_content={"role": "user", "content": blocks}),
        ]

    def forget_reasoning(self, messages: list[LLMMessage]) -> list[LLMMessage]:
        """Earlier assistant turns without their thinking blocks (new
        messages; the given ones are left as they are)."""
        out = []
        for m in messages:
            raw = m._raw_provider_content
            if isinstance(raw, dict) and raw.get("role") == "assistant" and isinstance(raw.get("content"), list):
                content = [b for b in raw["content"] if _block_type(b) not in _REASONING_BLOCKS]
                m = LLMMessage(role=m.role, content=m.content, _raw_provider_content={**raw, "content": content})
            out.append(m)
        return out

    def supports_vision(self) -> bool:
        return True

    def supports_thinking(self) -> bool:
        return True

    def supports_native_tools(self) -> bool:
        return True

    async def context_window(self, model: str) -> tuple[int, str] | None:
        """``max_input_tokens`` from the Models API, asked once per model."""
        import asyncio

        if model not in _WINDOWS:
            try:
                info = await asyncio.wait_for(self._aclient.models.retrieve(model), timeout=5)
                _WINDOWS[model] = getattr(info, "max_input_tokens", None) or None
            except Exception as e:
                logger.info("Models API lookup failed for %s: %s", model, e)
                return None  # asked again next time
        size = _WINDOWS[model]
        return (size, "provider") if size else None


def build_tool_result_message(
    tool_use_ids: list[str],
    result_text: str,
    images: list[LLMImagePart] | None = None,
) -> dict:
    """Build the user turn answering every ``tool_use`` id of an assistant turn.

    The first id receives ``result_text`` (plus any images, which Claude reads
    inside the tool result); any further ids get a short notice so that every
    tool_use has a matching tool_result, as the API requires.
    """
    blocks: list[dict] = []
    for i, tool_use_id in enumerate(tool_use_ids):
        if i == 0:
            content: list[dict] = [{"type": "text", "text": result_text}]
            content.extend(_image_block(img) for img in images or [])
            blocks.append({"type": "tool_result", "tool_use_id": tool_use_id, "content": content})
        else:
            blocks.append({
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": "Only one tool call is run per step; see the first result.",
            })
    return {"role": "user", "content": blocks}
