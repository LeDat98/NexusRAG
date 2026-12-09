"""
Anthropic (Claude) LLM Provider
================================
Concrete implementation using the official ``anthropic`` Python SDK.

Targets the current Claude models (``claude-haiku-5-5``, ``claude-sonnet-5-5``,
``claude-opus-5-5`` ...). Notes on the request shape these models accept:

- Sampling parameters (``temperature`` …) are not sent: current models reject
  non-default values and the SDK no longer exposes them. The ``temperature``
  argument of the :class:`LLMProvider` interface is accepted and ignored.
- Thinking is always adaptive. Depth is controlled with ``output_config.effort``
  (``think=False`` → ``low`` effort; ``think=True`` → ``ANTHROPIC_EFFORT`` and a
  summarized thinking display so the UI can stream the reasoning).
  ``{"type": "disabled"}`` is avoided because Sonnet 5.5 / Opus 5.5 reject it.
- Native tool calling: ``astream`` yields a ``function_call`` chunk per
  ``tool_use`` block. The chunk carries the tool-use ``id`` and the full
  assistant content so callers can append it unchanged (thinking blocks must be
  passed back as-is) followed by a ``tool_result`` user turn.
- Refusals (``stop_reason == "refusal"``) are handled explicitly. For models
  that support it, the server-side refusal fallback is enabled
  (``fallbacks="default"``).
"""
from __future__ import annotations

import base64
import logging
from typing import Any, AsyncGenerator, Optional

import anthropic

from app.services.llm.base import LLMProvider
from app.services.llm.types import LLMMessage, LLMResult, StreamChunk

logger = logging.getLogger(__name__)

# Beta flag for the server-side refusal fallback.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Model families for which the server-side ``fallbacks`` parameter is offered.
# (Claude Haiku 5.5 has no server-side fallback.)
_FALLBACK_MODEL_PREFIXES = (
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-fable-",
    "claude-mythos-",
)

_VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max"}

REFUSAL_MESSAGE = (
    "The model declined to answer this request. Please rephrase your question."
)

# Block types that must not be echoed when they appear *before* the last
# ``fallback`` block of a response (they belong to the model that declined).
_PRE_FALLBACK_DROP = {"thinking", "redacted_thinking", "tool_use"}


class AnthropicLLMProvider(LLMProvider):
    """Anthropic Claude text/multimodal generation with native tool calling."""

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
        # Last assistant content (for parity with the other providers; the
        # chat agent reads it from the function_call chunk instead).
        self.last_response_content: list | None = None

    # ------------------------------------------------------------------
    # Request building
    # ------------------------------------------------------------------

    @staticmethod
    def _build_content(msg: LLMMessage) -> str | list[dict]:
        """Convert an LLMMessage into Anthropic content (images before text)."""
        if not msg.images:
            return msg.content or ""
        blocks: list[dict] = []
        for img in msg.images:
            blocks.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img.mime_type or "image/png",
                    "data": base64.standard_b64encode(img.data).decode("ascii"),
                },
            })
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

    def _thinking_params(self, think: bool) -> dict:
        if think:
            return {
                "thinking": {"type": "adaptive", "display": "summarized"},
                "output_config": {"effort": self._effort},
            }
        return {
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": "low"},
        }

    def _request_params(
        self,
        messages: list[LLMMessage],
        *,
        max_tokens: int,
        system_prompt: Optional[str],
        think: bool,
        tools: list | None = None,
    ) -> dict:
        system, api_messages = self._to_messages(messages, system_prompt)
        params: dict[str, Any] = {
            "model": self._model,
            "max_tokens": max_tokens,
            "messages": api_messages,
            # Auto-cache the stable prefix (tools + system + earlier turns).
            "cache_control": {"type": "ephemeral"},
            **self._thinking_params(think),
        }
        if system:
            params["system"] = system
        if tools:
            params["tools"] = tools
            # One search per step keeps the agent loop simple.
            params["tool_choice"] = {"type": "auto", "disable_parallel_tool_use": True}
        if self._use_fallback:
            params["betas"] = [_FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def _stream_ctx(self, client, params: dict):
        """Open a streaming context on the beta endpoint when fallbacks are on."""
        if "betas" in params:
            return client.beta.messages.stream(**params)
        return client.messages.stream(**params)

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
        try:
            with self._stream_ctx(self._client, params) as stream:
                message = stream.get_final_message()
        except anthropic.APIError as e:
            logger.error("Anthropic LLM call failed: %s", e)
            return LLMResult(content="") if think else ""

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
        try:
            async with self._stream_ctx(self._aclient, params) as stream:
                message = await stream.get_final_message()
        except anthropic.APIError as e:
            logger.error("Anthropic async LLM call failed: %s", e)
            return LLMResult(content="") if think else ""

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
        tools: list | None = None,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Streaming generation with native tool calling.

        Yields ``thinking`` / ``text`` chunks as they arrive. When the turn
        ends with tool calls, yields one ``function_call`` chunk per
        ``tool_use`` block, with ``function_call`` =
        ``{"name", "args", "id", "assistant_content"}`` where
        ``assistant_content`` is the assistant turn to append to history.
        """
        params = self._request_params(
            messages,
            max_tokens=max_tokens,
            system_prompt=system_prompt,
            think=think,
            tools=tools,
        )
        self.last_response_content = None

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
                            yield StreamChunk(type="text", text=delta.text)
                        elif delta.type == "thinking_delta" and delta.thinking:
                            yield StreamChunk(type="thinking", text=delta.thinking)
                message = await stream.get_final_message()
        except anthropic.APIError as e:
            logger.error("Anthropic streaming failed: %s", e)
            yield StreamChunk(type="text", text="")
            return

        self._log_stop(message)

        if message.stop_reason == "refusal":
            yield StreamChunk(type="text", text=REFUSAL_MESSAGE)
            return

        assistant_content = self._echoable_content(message.content)
        self.last_response_content = assistant_content

        boundary = self._post_fallback_index(message.content)
        tool_uses = [
            b for i, b in enumerate(message.content)
            if i >= boundary and getattr(b, "type", None) == "tool_use"
        ]
        if not tool_uses:
            return
        if message.stop_reason == "max_tokens":
            # A truncated tool input parses as a partial object — don't run it.
            logger.warning("Tool call truncated by max_tokens — ignoring it")
            return

        for block in tool_uses:
            args = block.input if isinstance(block.input, dict) else {}
            yield StreamChunk(
                type="function_call",
                function_call={
                    "name": block.name,
                    "args": args,
                    "id": block.id,
                    "assistant_content": assistant_content,
                },
            )

    def supports_vision(self) -> bool:
        return True

    def supports_thinking(self) -> bool:
        return True

    def supports_native_tools(self) -> bool:
        return True


def build_tool_result_message(
    tool_use_ids: list[str],
    result_text: str,
    images: list | None = None,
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
            for img in images or []:
                content.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": img.mime_type or "image/png",
                        "data": base64.standard_b64encode(img.data).decode("ascii"),
                    },
                })
            blocks.append({"type": "tool_result", "tool_use_id": tool_use_id, "content": content})
        else:
            blocks.append({
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": "Only one search is run per step; see the first result.",
            })
    return {"role": "user", "content": blocks}
