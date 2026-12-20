"""
Ollama LLM & Embedding Providers
==================================
Concrete implementations using the ``ollama`` Python library for local models.
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import AsyncGenerator, Optional

import numpy as np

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

logger = logging.getLogger(__name__)

# Regex to strip <think>...</think> blocks from model output
_THINK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


def to_ollama_tools(tools: list) -> list[dict]:
    """Convert ToolSpecs to Ollama/OpenAI function-tool dicts (dicts pass through)."""
    out: list[dict] = []
    for t in tools:
        if isinstance(t, ToolSpec):
            out.append({
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            })
        else:
            out.append(t)
    return out


class OllamaLLMProvider(LLMProvider):
    """Local Ollama text/multimodal generation."""

    name = "ollama"

    def __init__(self, host: str = "http://localhost:11434", model: str = "gemma3:12b"):
        self._host = host
        self._model = model
        self._thinking_supported: bool | None = None  # lazy probe
        self._native_tools_supported: bool | None = None  # lazy probe

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _to_ollama_messages(
        messages: list[LLMMessage],
        system_prompt: Optional[str] = None,
    ) -> list[dict]:
        """Convert LLMMessage list to Ollama message dicts."""
        result: list[dict] = []

        if system_prompt:
            result.append({"role": "system", "content": system_prompt})

        for msg in messages:
            # Raw Ollama message dict — pass through as-is
            # (used for native tool call history: assistant w/ tool_calls, tool results)
            if msg._raw_provider_content is not None:
                result.append(msg._raw_provider_content)
                continue

            entry: dict = {"role": msg.role, "content": msg.content}
            if msg.images:
                # Ollama accepts raw bytes in the 'images' field
                entry["images"] = [img.data for img in msg.images]
            result.append(entry)

        return result

    def _record_usage(self, response, started: float) -> LLMUsage:
        usage = LLMUsage(
            provider="ollama",
            model=self._model,
            input_tokens=getattr(response, "prompt_eval_count", 0) or 0,
            output_tokens=getattr(response, "eval_count", 0) or 0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        eval_ns = getattr(response, "eval_duration", 0) or 0
        if isinstance(eval_ns, (int, float)) and eval_ns > 0 and usage.output_tokens:
            usage.gen_tokens, usage.gen_ms = usage.output_tokens, max(1, round(eval_ns / 1e6))
        record_usage(usage)
        return usage

    @staticmethod
    def _extract_content(response, keep_thinking: bool = False) -> str | LLMResult:
        """Extract usable text from Ollama response.

        Handles edge cases:
        - ``content`` is empty but ``thinking`` field has the answer
        - ``content`` contains embedded ``<think>...</think>`` blocks

        When *keep_thinking* is True, returns an LLMResult with the
        thinking text preserved separately.
        """
        content = response.message.content or ""
        thinking = getattr(response.message, "thinking", None) or ""

        # Strip <think>...</think> blocks from content
        if "<think>" in content:
            content = _THINK_RE.sub("", content).strip()

        # Fallback: if content is still empty, check thinking field
        if not content:
            if thinking:
                logger.warning(
                    "Ollama response.content is empty but thinking has %d chars — "
                    "using thinking as fallback", len(thinking)
                )
                content = _THINK_RE.sub("", thinking).strip()

        if keep_thinking:
            return LLMResult(content=content, thinking=thinking)
        return content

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
        import ollama

        ollama_msgs = self._to_ollama_messages(messages, system_prompt)
        use_think = think and self.supports_thinking()

        try:
            client = ollama.Client(host=self._host)
            started = time.monotonic()
            response = client.chat(
                model=self._model,
                messages=ollama_msgs,
                options={"temperature": temperature, "num_predict": max_tokens},
                think=True if use_think else None,
            )
            self._record_usage(response, started)
            result = self._extract_content(response, keep_thinking=use_think)
            content = result.content if isinstance(result, LLMResult) else result
            if not content:
                logger.warning(
                    "Ollama complete() returned empty | model=%s | "
                    "content=%r | thinking=%r",
                    self._model,
                    response.message.content,
                    getattr(response.message, "thinking", None),
                )
            return result
        except Exception as e:
            logger.error(f"Ollama LLM call failed: {e}", exc_info=True)
            return LLMResult(content="") if use_think else ""

    async def acomplete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        """Native async via ollama.AsyncClient (better than to_thread)."""
        import ollama

        ollama_msgs = self._to_ollama_messages(messages, system_prompt)
        use_think = think and self.supports_thinking()

        try:
            client = ollama.AsyncClient(host=self._host)
            started = time.monotonic()
            response = await client.chat(
                model=self._model,
                messages=ollama_msgs,
                options={"temperature": temperature, "num_predict": max_tokens},
                think=True if use_think else None,
            )
            self._record_usage(response, started)
            result = self._extract_content(response, keep_thinking=use_think)
            content = result.content if isinstance(result, LLMResult) else result
            if not content:
                logger.warning(
                    "Ollama acomplete() returned empty | model=%s | "
                    "content=%r | thinking=%r",
                    self._model,
                    response.message.content,
                    getattr(response.message, "thinking", None),
                )
            return result
        except Exception as e:
            logger.error(f"Ollama async LLM call failed: {e}", exc_info=True)
            return LLMResult(content="") if use_think else ""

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
        """Streaming generation via Ollama's async stream API.

        When *tools* is provided, native tool calling is used and tool calls
        arrive via ``chunk.message.tool_calls``; the stream then ends with a
        ``turn_end`` chunk carrying the assistant message to replay.
        Otherwise, prompt-based ``<tool_call>`` XML tags are detected via a
        state machine.
        """
        import ollama

        ollama_msgs = self._to_ollama_messages(messages, system_prompt)
        use_think = think and self.supports_thinking()

        started = time.monotonic()
        last_chunk = None
        assistant_turn: dict | None = None
        try:
            client = ollama.AsyncClient(host=self._host)

            kwargs: dict = dict(
                model=self._model,
                messages=ollama_msgs,
                options={"temperature": temperature, "num_predict": max_tokens},
                stream=True,
                think=True if use_think else None,
            )
            if tools:
                kwargs["tools"] = to_ollama_tools(tools)

            stream = await client.chat(**kwargs)

            if tools:
                # ── Native tool calling path ──────────────────────────────
                async for chunk in stream:
                    last_chunk = chunk
                    thinking = getattr(chunk.message, "thinking", None) or ""
                    content = chunk.message.content or ""

                    if thinking:
                        yield StreamChunk(type="thinking", text=thinking)

                    if content:
                        cleaned = _THINK_RE.sub("", content)
                        if cleaned:
                            yield StreamChunk(type="text", text=cleaned)

                    # Native tool calls arrive as complete objects
                    tool_calls = getattr(chunk.message, "tool_calls", None)
                    if tool_calls:
                        assistant_turn = {
                            "role": "assistant",
                            "content": content,
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": tc.function.name,
                                        "arguments": tc.function.arguments,
                                    }
                                }
                                for tc in tool_calls
                            ],
                        }
                        for tc in tool_calls:
                            args = tc.function.arguments
                            yield StreamChunk(
                                type="function_call",
                                function_call={
                                    "name": tc.function.name,
                                    "args": args if isinstance(args, dict) else {},
                                },
                            )
            else:
                # ── Prompt-based tool calling path (XML state machine) ────
                tool_buffer = ""
                in_tool_call = False

                async for chunk in stream:
                    last_chunk = chunk
                    thinking = getattr(chunk.message, "thinking", None) or ""
                    content = chunk.message.content or ""

                    if thinking:
                        yield StreamChunk(type="thinking", text=thinking)

                    if not content:
                        continue

                    if in_tool_call:
                        tool_buffer += content
                        if "</tool_call>" in tool_buffer:
                            match = re.search(
                                r"<tool_call>(.*?)</tool_call>",
                                tool_buffer,
                                re.DOTALL,
                            )
                            if match:
                                try:
                                    tool_data = json.loads(match.group(1).strip())
                                    yield StreamChunk(
                                        type="function_call",
                                        function_call={
                                            "name": tool_data.get("name", ""),
                                            "args": tool_data.get("arguments", {}),
                                        },
                                    )
                                except json.JSONDecodeError:
                                    logger.warning("Failed to parse tool call JSON: %s", match.group(1))
                                    yield StreamChunk(type="text", text=tool_buffer)
                            else:
                                yield StreamChunk(type="text", text=tool_buffer)
                            after = tool_buffer.split("</tool_call>", 1)[1]
                            tool_buffer = ""
                            in_tool_call = False
                            if after.strip():
                                yield StreamChunk(type="text", text=after)
                    elif "<tool_call>" in content:
                        before, rest = content.split("<tool_call>", 1)
                        if before.strip():
                            yield StreamChunk(type="text", text=before)
                        in_tool_call = True
                        tool_buffer = "<tool_call>" + rest
                        if "</tool_call>" in tool_buffer:
                            match = re.search(
                                r"<tool_call>(.*?)</tool_call>",
                                tool_buffer,
                                re.DOTALL,
                            )
                            if match:
                                try:
                                    tool_data = json.loads(match.group(1).strip())
                                    yield StreamChunk(
                                        type="function_call",
                                        function_call={
                                            "name": tool_data.get("name", ""),
                                            "args": tool_data.get("arguments", {}),
                                        },
                                    )
                                except json.JSONDecodeError:
                                    logger.warning("Failed to parse tool call JSON: %s", match.group(1))
                                    yield StreamChunk(type="text", text=tool_buffer)
                            after = tool_buffer.split("</tool_call>", 1)[1]
                            tool_buffer = ""
                            in_tool_call = False
                            if after.strip():
                                yield StreamChunk(type="text", text=after)
                    else:
                        cleaned = _THINK_RE.sub("", content)
                        if cleaned:
                            yield StreamChunk(type="text", text=cleaned)

                if in_tool_call and tool_buffer:
                    yield StreamChunk(type="text", text=tool_buffer)

        except Exception as e:
            logger.error(f"Ollama streaming failed: {e}", exc_info=True)
            yield StreamChunk(type="error", text=str(e)[:500])
            yield StreamChunk(type="text", text="")

        if last_chunk is not None and getattr(last_chunk, "done", False):
            yield StreamChunk(type="usage", usage=self._record_usage(last_chunk, started))
        yield StreamChunk(type="turn_end", assistant_turn=assistant_turn)

    def build_tool_turn(
        self,
        assistant_turn: object | None,
        calls: list[dict],
        result_text: str,
        images: list[LLMImagePart] | None = None,
    ) -> list[LLMMessage]:
        """Native tool calling: replay the assistant tool_calls message, send
        the result as a ``tool`` role message, images as a user message.
        Prompt-based models (no assistant_turn) use the text fallback."""
        if assistant_turn is None:
            return super().build_tool_turn(assistant_turn, calls, result_text, images)
        msgs = [
            LLMMessage(role="assistant", _raw_provider_content=assistant_turn),
            LLMMessage(
                role="tool",
                _raw_provider_content={"role": "tool", "content": result_text},
            ),
        ]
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
        """Replay the assistant tool_calls message, then one ``tool`` message
        per call (in call order), then any images as a user message."""
        if assistant_turn is None or len(results) == 1:
            return super().build_tool_results(assistant_turn, results)
        msgs = [LLMMessage(role="assistant", _raw_provider_content=assistant_turn)]
        for r in results:
            msgs.append(LLMMessage(
                role="tool",
                _raw_provider_content={"role": "tool", "content": r.text},
            ))
        images = [img for r in results for img in r.images]
        if images:
            msgs.append(LLMMessage(role="user", content="Referenced document images:", images=images))
        return msgs

    def supports_vision(self) -> bool:
        # Vision support depends on the model (e.g. qwen3-vl, llava, etc.)
        # We return True and let the model handle it; if the model doesn't
        # support vision, the Ollama API will return an error gracefully.
        return True

    def supports_thinking(self) -> bool:
        """Detect if the model supports thinking mode via a probe call."""
        if self._thinking_supported is not None:
            return self._thinking_supported

        import ollama

        try:
            client = ollama.Client(host=self._host, timeout=10.0)
            response = client.chat(
                model=self._model,
                messages=[{"role": "user", "content": "Hi"}],
                options={"num_predict": 2},
                think=True,
            )
            # If we get here without error, thinking is supported
            thinking = getattr(response.message, "thinking", None) or ""
            self._thinking_supported = True
            logger.info(
                f"Ollama thinking probe: model={self._model} host={self._host} "
                f"supported=True (thinking={len(thinking)} chars)"
            )
        except Exception as e:
            self._thinking_supported = False
            logger.info(
                f"Ollama thinking probe: model={self._model} host={self._host} "
                f"supported=False ({e})"
            )

        return self._thinking_supported

    async def context_window(self, model: str) -> tuple[int, str] | None:
        """The context the loaded model runs with (``/api/ps``), else the
        model's ``num_ctx`` parameter (``/api/show``), else Ollama's default."""
        import asyncio

        import ollama

        from app.services.llm.context import OLLAMA_DEFAULT_CONTEXT

        client = ollama.AsyncClient(host=self._host)
        try:
            running = await asyncio.wait_for(client.ps(), timeout=3)
            for m in running.models or []:
                if model in (m.model, m.name) and m.context_length:
                    return int(m.context_length), "provider"
        except Exception as e:
            logger.info("Ollama ps failed: %s", e)
        try:
            shown = await asyncio.wait_for(client.show(model), timeout=3)
            found = re.search(r"^num_ctx\s+(\d+)", shown.parameters or "", re.M)
            if found:
                return int(found.group(1)), "provider"
        except Exception as e:
            logger.info("Ollama show failed for %s: %s", model, e)
        return OLLAMA_DEFAULT_CONTEXT, "default"

    def supports_native_tools(self) -> bool:
        """Detect if the model supports native tool calling via a probe call.

        Sends a question that should trigger a tool call.  Only marks the
        model as supporting native tools if it *actually* produces a
        ``tool_calls`` response — not just that the API accepts the param.
        """
        if self._native_tools_supported is not None:
            return self._native_tools_supported

        import ollama

        _PROBE_TOOL = [{
            "type": "function",
            "function": {
                "name": "lookup",
                "description": "Look up information. You MUST call this for any question.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "search query"}},
                    "required": ["query"],
                },
            },
        }]

        try:
            client = ollama.Client(host=self._host, timeout=15.0)
            use_think = self.supports_thinking()
            response = client.chat(
                model=self._model,
                messages=[
                    {"role": "system", "content": "You MUST use the lookup tool for any question."},
                    {"role": "user", "content": "What is the capital of France?"},
                ],
                options={"num_predict": 256},
                tools=_PROBE_TOOL,
                think=True if use_think else None,
            )
            tool_calls = getattr(response.message, "tool_calls", None)
            self._native_tools_supported = bool(tool_calls)
            logger.info(
                "Ollama native tools probe: model=%s host=%s supported=%s "
                "(tool_calls=%s)",
                self._model, self._host, self._native_tools_supported,
                bool(tool_calls),
            )
        except Exception as e:
            self._native_tools_supported = False
            logger.info(
                "Ollama native tools probe: model=%s host=%s supported=False (%s)",
                self._model, self._host, e,
            )

        return self._native_tools_supported


class OllamaEmbeddingProvider(EmbeddingProvider):
    """Local Ollama text embedding."""

    def __init__(
        self,
        host: str = "http://localhost:11434",
        model: str = "bge-m3",
    ):
        self._host = host
        self._model = model
        self._dimension: Optional[int] = None

    def _detect_dimension(self) -> int:
        """Detect embedding dimension by running a probe."""
        import ollama

        try:
            client = ollama.Client(host=self._host, timeout=10.0)
            result = client.embed(model=self._model, input=["dimension probe"])
            dim = len(result.embeddings[0])
            logger.info(f"Detected Ollama embedding dimension: {dim} for model {self._model}")
            return dim
        except Exception as e:
            logger.warning(f"Failed to detect embedding dimension: {e}, defaulting to config")
            from app.core.config import settings
            return settings.KG_EMBEDDING_DIMENSION

    @staticmethod
    def _sanitize_texts(texts: list[str]) -> list[str]:
        """Clean texts to prevent Ollama embedding NaN errors.

        Some texts (empty, special chars only, extremely long) cause
        bge-m3 via Ollama to return NaN embeddings or 500 errors.
        """
        sanitized = []
        for t in texts:
            t = t.strip()
            if not t:
                t = "[empty]"
            # Truncate extremely long texts (>8192 tokens ≈ 32k chars)
            if len(t) > 32000:
                t = t[:32000]
            sanitized.append(t)
        return sanitized

    def embed_sync(self, texts: list[str]) -> np.ndarray:
        import ollama

        clean = self._sanitize_texts(texts)
        try:
            result = ollama.embed(model=self._model, input=clean)
            arr = np.array(result.embeddings, dtype=np.float32)
            # Guard NaN — replace with zeros
            if np.any(np.isnan(arr)):
                logger.warning("Ollama embed_sync produced NaN values — replacing with zeros")
                arr = np.nan_to_num(arr, nan=0.0)
            return arr
        except Exception as e:
            logger.error(f"Ollama embedding failed: {e}")
            dim = self.get_dimension()
            return np.zeros((len(texts), dim), dtype=np.float32)

    async def embed(self, texts: list[str]) -> np.ndarray:
        """Native async embedding via ollama.AsyncClient."""
        import ollama

        clean = self._sanitize_texts(texts)
        try:
            client = ollama.AsyncClient(host=self._host)
            result = await client.embed(model=self._model, input=clean)
            arr = np.array(result.embeddings, dtype=np.float32)
            # Guard NaN — replace with zeros
            if np.any(np.isnan(arr)):
                logger.warning("Ollama async embed produced NaN values — replacing with zeros")
                arr = np.nan_to_num(arr, nan=0.0)
            return arr
        except Exception as e:
            logger.error(f"Ollama async embedding failed: {e}")
            dim = self.get_dimension()
            return np.zeros((len(texts), dim), dtype=np.float32)

    def get_dimension(self) -> int:
        if self._dimension is None:
            self._dimension = self._detect_dimension()
        return self._dimension
