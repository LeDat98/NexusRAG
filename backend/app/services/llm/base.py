"""
LLM Provider Base Classes
=========================
Abstract interfaces for LLM text/vision generation and embedding.
"""
from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import AsyncGenerator, Optional

import numpy as np

from app.services.llm.types import (
    LLMImagePart,
    LLMMessage,
    LLMResult,
    StreamChunk,
    ToolCallResult,
    ToolSpec,
)


class LLMProvider(ABC):
    """Abstract interface for LLM text/multimodal generation."""

    #: Short provider id ("gemini", "ollama", "anthropic", ...).
    name: str = "base"

    #: When True, the agent keeps the same system prompt for every request of
    #: a tool loop. Providers that replay thinking blocks (Claude) need this:
    #: editing the system prompt mid-loop invalidates those blocks and the
    #: prompt cache.
    keep_system_prompt_in_tool_loop: bool = False

    @abstractmethod
    def complete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        """
        Synchronous text generation.

        Args:
            messages: Conversation history (may include images).
            temperature: Sampling temperature.
            max_tokens: Maximum output tokens.
            system_prompt: System-level instruction (provider handles injection).
            think: If True and supported, return LLMResult with thinking text.

        Returns:
            Generated text string, or LLMResult when think=True.
        """
        ...

    async def acomplete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        """
        Async text generation.
        Default: runs complete() in a thread pool.
        Providers with native async support should override.
        """
        return await asyncio.to_thread(
            self.complete,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            system_prompt=system_prompt,
            think=think,
        )

    async def astream(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
        tools: list[ToolSpec] | None = None,
    ) -> AsyncGenerator[StreamChunk, None]:
        """Async streaming generation. Yields StreamChunk objects.

        ``tools`` are provider-neutral :class:`ToolSpec` objects; providers
        with native tool calling convert them. Providers must finish the
        stream with a ``turn_end`` chunk when they emitted any
        ``function_call`` chunk.

        Default fallback: calls acomplete() and yields a single text chunk.
        Providers with native streaming should override this method.
        """
        result = await self.acomplete(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            system_prompt=system_prompt,
            think=think,
        )
        if isinstance(result, LLMResult):
            if result.thinking:
                yield StreamChunk(type="thinking", text=result.thinking)
            yield StreamChunk(type="text", text=result.content)
        else:
            yield StreamChunk(type="text", text=result)

    def build_tool_turn(
        self,
        assistant_turn: object | None,
        calls: list[dict],
        result_text: str,
        images: list[LLMImagePart] | None = None,
    ) -> list[LLMMessage]:
        """Messages to append after executing a tool call.

        Args:
            assistant_turn: The ``assistant_turn`` from the stream's
                ``turn_end`` chunk (provider-native), or None.
            calls: The ``function_call`` dicts of that turn. Only the first
                one is executed; ``result_text`` is its result.
            result_text: Tool output to show the model.
            images: Images that belong to the tool output.

        Default: plain text exchange (an assistant note naming the call, then
        a user message with the result) — works for any chat model and keeps
        user/assistant alternation. Native-tool providers override this.
        """
        call = calls[0] if calls else {"name": "tool", "args": {}}
        args = call.get("args") or {}
        arg_text = ", ".join(f'{k}="{v}"' for k, v in args.items())
        return [
            LLMMessage(role="assistant", content=f"[Called {call.get('name')}({arg_text})]"),
            LLMMessage(role="user", content=result_text, images=list(images or [])),
        ]

    def build_tool_results(
        self,
        assistant_turn: object | None,
        results: list[ToolCallResult],
    ) -> list[LLMMessage]:
        """Messages to append after executing *every* tool call of a turn.

        Default: one result goes through :meth:`build_tool_turn`; several are
        combined into one plain-text exchange. Native-tool providers override
        this to answer each call natively.
        """
        if len(results) == 1:
            r = results[0]
            return self.build_tool_turn(assistant_turn, [r.call], r.text, r.images)
        calls_text, parts, images = [], [], []
        for r in results:
            args = ", ".join(f'{k}="{v}"' for k, v in (r.call.get("args") or {}).items())
            label = f"{r.call.get('name')}({args})"
            calls_text.append(f"[Called {label}]")
            parts.append(f"Result of {label}{' (error)' if r.is_error else ''}:\n{r.text}")
            images.extend(r.images)
        return [
            LLMMessage(role="assistant", content="\n".join(calls_text)),
            LLMMessage(role="user", content="\n\n".join(parts), images=images),
        ]

    def forget_reasoning(self, messages: list[LLMMessage]) -> list[LLMMessage]:
        """``messages`` without the model's reasoning from earlier turns.

        Call it before asking again with other tools or another system prompt
        in the same turn: a provider can tie reasoning to the exact request
        that produced it and refuse it after such a change.
        """
        return messages

    @abstractmethod
    def supports_vision(self) -> bool:
        """Whether this provider/model supports image inputs."""
        ...

    def supports_thinking(self) -> bool:
        """Whether this provider/model supports thinking mode."""
        return False

    def supports_native_tools(self) -> bool:
        """Whether this provider/model supports native tool calling."""
        return False

    async def context_window(self, model: str) -> tuple[int, str] | None:
        """The model's input context in tokens and where it came from
        ("provider" or "default"); None when the provider cannot tell."""
        return None


class EmbeddingProvider(ABC):
    """Abstract interface for text embedding generation (used by KG)."""

    @abstractmethod
    def embed_sync(self, texts: list[str]) -> np.ndarray:
        """
        Synchronous batch embedding.

        Returns:
            numpy array of shape (len(texts), embedding_dim).
        """
        ...

    async def embed(self, texts: list[str]) -> np.ndarray:
        """
        Async batch embedding.
        Default: runs embed_sync() in a thread pool.
        """
        return await asyncio.to_thread(self.embed_sync, texts)

    @abstractmethod
    def get_dimension(self) -> int:
        """Return the embedding vector dimension for this model."""
        ...
