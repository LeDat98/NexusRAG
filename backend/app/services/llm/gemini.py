"""
Gemini LLM & Embedding Providers
=================================
Concrete implementations using Google's ``google-genai`` SDK.

Supports both Gemini 2.5 (thinking_budget_tokens) and Gemini 3.x+
(thinking_level: minimal | low | medium | high).
"""
from __future__ import annotations

import logging
import re
import time
from typing import AsyncGenerator, Optional

import numpy as np
from google import genai
from google.genai import types

from app.services.llm.base import EmbeddingProvider, LLMProvider
from app.services.llm.types import (
    LLMImagePart,
    LLMMessage,
    LLMResult,
    LLMUsage,
    StreamChunk,
    ToolCallResult,
    ToolSpec,
)
from app.services.llm.usage import record_usage

# model -> input_token_limit from models.get
_WINDOWS: dict[str, int | None] = {}

logger = logging.getLogger(__name__)

# Regex to extract major version from model name: gemini-2.5-flash → 2, gemini-3.1-flash-lite → 3
_GEMINI_VERSION_RE = re.compile(r"gemini-(\d+)")


def _to_gemini_schema(schema: dict) -> dict:
    """JSON Schema → Gemini ``parameters`` dict (upper-case types, no
    ``additionalProperties``), recursively."""
    out: dict = {}
    for key, value in schema.items():
        if key == "additionalProperties":
            continue
        if key == "type" and isinstance(value, str):
            out[key] = value.upper()
        elif key == "properties" and isinstance(value, dict):
            out[key] = {k: _to_gemini_schema(v) for k, v in value.items()}
        elif key == "items" and isinstance(value, dict):
            out[key] = _to_gemini_schema(value)
        else:
            out[key] = value
    return out


def to_gemini_tools(tools: list) -> list:
    """Convert ToolSpecs to a Gemini ``types.Tool`` list (native objects pass through)."""
    specs = [t for t in tools if isinstance(t, ToolSpec)]
    native = [t for t in tools if not isinstance(t, ToolSpec)]
    if specs:
        native.append(types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters=_to_gemini_schema(t.parameters),
            )
            for t in specs
        ]))
    return native


class GeminiLLMProvider(LLMProvider):
    """Google Gemini text/multimodal generation."""

    name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-2.5-flash",
        thinking_level: str = "medium",
    ):
        self._client = genai.Client(api_key=api_key)
        self._model = model
        self._thinking_level = thinking_level
        self._major_version = self._parse_major_version(model)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_major_version(model: str) -> int:
        """Extract major version number from model name (e.g. 'gemini-3.1-flash' → 3)."""
        match = _GEMINI_VERSION_RE.search(model)
        return int(match.group(1)) if match else 0

    @staticmethod
    def _build_parts(msg: LLMMessage) -> list[types.Part]:
        """Convert an LLMMessage into a list of Gemini Part objects."""
        parts: list[types.Part] = []
        if msg.content:
            parts.append(types.Part.from_text(text=msg.content))
        for img in msg.images:
            parts.append(types.Part.from_bytes(data=img.data, mime_type=img.mime_type))
        return parts

    def _to_contents(self, messages: list[LLMMessage]) -> list[types.Content]:
        """Map a list of LLMMessage into Gemini Content objects.

        System messages are injected as a fake user→model exchange
        (Gemini does not support a native system role in ``contents``).

        If a message carries ``_raw_provider_content`` (a native Gemini
        ``types.Content``), it is used directly — this preserves opaque
        fields like ``thought_signature`` that cannot be reconstructed
        from plain text.
        """
        contents: list[types.Content] = []
        for msg in messages:
            # Raw Gemini Content — use as-is (preserves thought_signature)
            if msg._raw_provider_content is not None:
                contents.append(msg._raw_provider_content)
                continue

            if msg.role == "system":
                # Gemini: system role not allowed in contents → inject as
                # user instruction + model acknowledgement pair.
                contents.append(types.Content(
                    role="user",
                    parts=[types.Part.from_text(
                        text=f"[System Instructions]: {msg.content}",
                    )],
                ))
                contents.append(types.Content(
                    role="model",
                    parts=[types.Part.from_text(
                        text="Understood. I will follow these instructions.",
                    )],
                ))
            else:
                role = "model" if msg.role == "assistant" else "user"
                contents.append(types.Content(
                    role=role,
                    parts=self._build_parts(msg),
                ))
        return contents

    def _build_thinking_config(self) -> types.ThinkingConfig:
        """Build ThinkingConfig based on model version.

        Gemini 2.5: uses ``thinking_budget_tokens`` (does NOT support thinking_level).
        Gemini 3.x+: uses ``thinking_level`` + ``include_thoughts=True``.
        """
        if self._major_version >= 3:
            return types.ThinkingConfig(
                thinking_level=self._thinking_level,
                include_thoughts=True,
            )
        # Gemini 2.5 — use budget-based thinking
        _BUDGET_MAP = {"minimal": 1024, "low": 2048, "medium": 4096, "high": 8192}
        budget = _BUDGET_MAP.get(self._thinking_level, 4096)
        return types.ThinkingConfig(thinking_budget=budget)

    # ------------------------------------------------------------------
    # LLMProvider interface
    # ------------------------------------------------------------------

    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        contents = self._to_contents(messages)

        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_tokens,
        )
        if system_prompt:
            config.system_instruction = system_prompt

        use_think = think and self.supports_thinking()
        if use_think:
            config.thinking_config = self._build_thinking_config()

        try:
            started = time.monotonic()
            response = self._client.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            )
            self._record_usage(response, started)
            if use_think:
                return self._extract_with_thinking(response)
            return response.text or ""
        except Exception as e:
            logger.error(f"Gemini LLM call failed: {e}")
            return LLMResult(content="") if use_think else ""

    def _record_usage(self, response, started: float) -> LLMUsage:
        meta = getattr(response, "usage_metadata", None)
        # prompt_token_count includes the cached tokens: keep them apart so
        # they are neither charged twice nor counted twice in the context
        cached = getattr(meta, "cached_content_token_count", 0) or 0
        usage = LLMUsage(
            provider="gemini",
            model=self._model,
            input_tokens=max(0, (getattr(meta, "prompt_token_count", 0) or 0) - cached),
            output_tokens=(getattr(meta, "candidates_token_count", 0) or 0)
            + (getattr(meta, "thoughts_token_count", 0) or 0),
            cache_read_tokens=cached,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        record_usage(usage)
        return usage

    @staticmethod
    def _extract_with_thinking(response) -> LLMResult:
        """Extract content and thinking from a Gemini response."""
        content = ""
        thinking = ""
        if response.candidates:
            for part in response.candidates[0].content.parts:
                if hasattr(part, "thought") and part.thought:
                    thinking += (part.text or "")
                else:
                    content += (part.text or "")
        return LLMResult(content=content, thinking=thinking)

    async def astream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
        tools: list | None = None,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Streaming generation via Gemini's async stream API.

        The stream ends with a ``turn_end`` chunk whose ``assistant_turn`` is
        the accumulated ``types.Content`` with all parts (including opaque
        ``thought_signature`` fields). :meth:`build_tool_turn` replays it so
        Gemini 3 function calling keeps its reasoning across the tool call.
        """
        contents = self._to_contents(messages)

        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_tokens,
        )
        if system_prompt:
            config.system_instruction = system_prompt
        if tools:
            try:
                config.tools = to_gemini_tools(tools)
            except Exception as e:  # e.g. an outside tool schema Gemini cannot express
                logger.error("Gemini refused the tool definitions: %s", e)
                yield StreamChunk(type="error", text=f"tools: {e}"[:500])
                yield StreamChunk(type="text", text="")
                return

        use_think = think and self.supports_thinking()
        if use_think:
            config.thinking_config = self._build_thinking_config()

        # Accumulate raw parts so callers can access the full response
        # including thought_signature for proper multi-turn circulation.
        accumulated_parts: list[types.Part] = []
        last_chunk = None
        started = time.monotonic()

        try:
            stream = await self._client.aio.models.generate_content_stream(
                model=self._model,
                contents=contents,
                config=config,
            )
            async for chunk in stream:
                last_chunk = chunk
                if not chunk.candidates:
                    continue
                for part in chunk.candidates[0].content.parts:
                    accumulated_parts.append(part)

                    if getattr(part, "thought", False):
                        if part.text:
                            yield StreamChunk(type="thinking", text=part.text)
                    elif hasattr(part, "function_call") and part.function_call:
                        fc = part.function_call
                        yield StreamChunk(
                            type="function_call",
                            function_call={
                                "name": fc.name,
                                "args": dict(fc.args) if fc.args else {},
                            },
                        )
                    elif hasattr(part, "text") and part.text:
                        yield StreamChunk(type="text", text=part.text)
        except Exception as e:
            logger.error(f"Gemini streaming failed: {e}")
            yield StreamChunk(type="error", text=str(e)[:500])
            yield StreamChunk(type="text", text="")

        if last_chunk is not None:
            yield StreamChunk(type="usage", usage=self._record_usage(last_chunk, started))
        # Per-request assistant turn (keeps thought_signature) — carried on
        # the chunk rather than the shared provider instance.
        yield StreamChunk(
            type="turn_end",
            assistant_turn=types.Content(role="model", parts=accumulated_parts)
            if accumulated_parts else None,
        )

    def build_tool_turn(
        self,
        assistant_turn: object | None,
        calls: list[dict],
        result_text: str,
        images: list[LLMImagePart] | None = None,
    ) -> list[LLMMessage]:
        """Replay the raw model Content, answer with a native
        FunctionResponse, then send images as a separate user message."""
        call = calls[0] if calls else {"name": "tool", "args": {}}
        msgs: list[LLMMessage] = []
        if assistant_turn is not None:
            msgs.append(LLMMessage(role="assistant", _raw_provider_content=assistant_turn))
        else:
            args = ", ".join(f'{k}="{v}"' for k, v in (call.get("args") or {}).items())
            msgs.append(LLMMessage(role="assistant", content=f"[Called {call.get('name')}({args})]"))
        msgs.append(LLMMessage(
            role="user",
            _raw_provider_content=types.Content(
                role="user",
                parts=[types.Part.from_function_response(
                    name=call.get("name", "tool"),
                    response={"result": result_text},
                )],
            ),
        ))
        if images:
            msgs.append(LLMMessage(
                role="user",
                content="Referenced document images:",
                images=list(images),
            ))
        return msgs

    def build_tool_results(
        self,
        assistant_turn: object | None,
        results: list[ToolCallResult],
    ) -> list[LLMMessage]:
        """Replay the model Content, answer every call with its own
        FunctionResponse part, then send all images in one user message."""
        if assistant_turn is None or len(results) == 1:
            return super().build_tool_results(assistant_turn, results)
        parts = [
            types.Part.from_function_response(
                name=r.call.get("name", "tool"),
                response={"error": r.text} if r.is_error else {"result": r.text},
            )
            for r in results
        ]
        msgs = [
            LLMMessage(role="assistant", _raw_provider_content=assistant_turn),
            LLMMessage(role="user", _raw_provider_content=types.Content(role="user", parts=parts)),
        ]
        images = [img for r in results for img in r.images]
        if images:
            msgs.append(LLMMessage(role="user", content="Referenced document images:", images=images))
        return msgs

    def supports_vision(self) -> bool:
        return True

    def supports_thinking(self) -> bool:
        """Gemini 2.5+ and 3.x+ models support thinking."""
        return self._major_version >= 2

    def supports_native_tools(self) -> bool:
        return True

    async def context_window(self, model: str) -> tuple[int, str] | None:
        """``input_token_limit`` from models.get, asked once per model."""
        import asyncio

        if model not in _WINDOWS:
            try:
                info = await asyncio.wait_for(self._client.aio.models.get(model=model), timeout=5)
                _WINDOWS[model] = getattr(info, "input_token_limit", None) or None
            except Exception as e:
                logger.info("Gemini models.get failed for %s: %s", model, e)
                return None
        size = _WINDOWS[model]
        return (size, "provider") if size else None


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Google Gemini text embedding (``gemini-embedding-001``, 3072-dim)."""

    _BATCH_SIZE = 100  # Gemini API limit

    def __init__(self, api_key: str, model: str = "gemini-embedding-001"):
        self._client = genai.Client(api_key=api_key)
        self._model = model
        # gemini-embedding-001 → 3072, text-embedding-004 → 768
        self._dimension = 3072 if "embedding-001" in model else 768

    def embed_sync(self, texts: list[str]) -> np.ndarray:
        all_embeddings: list[list[float]] = []

        for i in range(0, len(texts), self._BATCH_SIZE):
            batch = texts[i : i + self._BATCH_SIZE]
            try:
                result = self._client.models.embed_content(
                    model=self._model,
                    contents=batch,
                )
                for emb in result.embeddings:
                    all_embeddings.append(emb.values)
            except Exception as e:
                logger.error(f"Gemini embedding failed for batch {i}: {e}")
                for _ in batch:
                    all_embeddings.append([0.0] * self._dimension)

        return np.array(all_embeddings, dtype=np.float32)

    def get_dimension(self) -> int:
        return self._dimension
