"""
LiteLLM LLM & Embedding Providers
=================================
One provider for any model LiteLLM can reach: OpenAI, Azure OpenAI, Bedrock,
Vertex AI, Mistral, Groq, a LiteLLM proxy, ... The model string picks the
upstream (``openai/gpt-4.1-mini``, ``bedrock/...``, ``litellm_proxy/<alias>``).

Without ``api_base`` LiteLLM calls the provider directly with its usual env
vars (``OPENAI_API_KEY``, ``AWS_*``, ...). With ``api_base`` set to a LiteLLM
proxy, capabilities (vision, tool calling, reasoning) are read from the
proxy's ``/model/info`` for the alias, since LiteLLM's own model map does not
know proxy aliases.
"""
from __future__ import annotations

import base64
import json
import logging
import time
from typing import AsyncGenerator, Optional

import httpx
import numpy as np

from app.services.llm.base import EmbeddingProvider, LLMProvider
from app.services.llm.ollama import to_ollama_tools
from app.services.llm.types import (
    LLMImagePart,
    LLMMessage,
    LLMResult,
    LLMUsage,
    StreamChunk,
    ToolCallResult,
)
from app.services.llm.usage import record_usage

logger = logging.getLogger(__name__)

_PROXY_PREFIX = "litellm_proxy/"
_REASONING_EFFORTS = {"minimal", "low", "medium", "high"}


def _image_part(img: LLMImagePart) -> dict:
    data = base64.b64encode(img.data).decode()
    return {"type": "image_url", "image_url": {"url": f"data:{img.mime_type};base64,{data}"}}


class LiteLLMProvider(LLMProvider):
    """Text/multimodal generation through ``litellm.completion``."""

    name = "litellm"

    def __init__(
        self,
        model: str,
        api_key: str = "",
        api_base: str = "",
        thinking_level: str = "medium",
    ):
        self._model = model
        self._api_key = api_key
        self._api_base = api_base.rstrip("/")
        self._thinking_level = thinking_level if thinking_level in _REASONING_EFFORTS else "medium"
        self._info: dict | None = None  # lazy capability lookup

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _to_messages(messages: list[LLMMessage], system_prompt: Optional[str] = None) -> list[dict]:
        """Convert LLMMessage list to OpenAI-format message dicts."""
        result: list[dict] = []
        if system_prompt:
            result.append({"role": "system", "content": system_prompt})
        for msg in messages:
            # Native tool history (assistant with tool_calls, tool results): as-is
            if msg._raw_provider_content is not None:
                result.append(msg._raw_provider_content)
                continue
            if msg.images:
                content: list[dict] = [{"type": "text", "text": msg.content}] if msg.content else []
                content.extend(_image_part(img) for img in msg.images)
                result.append({"role": msg.role, "content": content})
            else:
                result.append({"role": msg.role, "content": msg.content})
        return result

    def _request(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float,
        max_tokens: int,
        system_prompt: Optional[str],
        think: bool,
    ) -> dict:
        params: dict = {
            "model": self._model,
            "messages": self._to_messages(messages, system_prompt),
            "temperature": temperature,
            "max_tokens": max_tokens,
            # Upstreams reject OpenAI params they don't support (e.g. temperature
            # on reasoning models); drop them instead of failing the request.
            "drop_params": True,
        }
        # Blank key/base: LiteLLM falls back to the provider's own env vars.
        if self._api_key:
            params["api_key"] = self._api_key
        if self._api_base:
            params["api_base"] = self._api_base
        if think and self.supports_thinking():
            params["reasoning_effort"] = self._thinking_level
        return params

    def _record_usage(self, usage, started: float) -> LLMUsage:
        details = getattr(usage, "prompt_tokens_details", None)
        result = LLMUsage(
            model=self._model,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=getattr(usage, "completion_tokens", 0) or 0,
            cache_read_tokens=getattr(details, "cached_tokens", 0) or 0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        record_usage(result)
        return result

    @staticmethod
    def _extract(response, keep_thinking: bool) -> str | LLMResult:
        message = response.choices[0].message if response.choices else None
        content = (getattr(message, "content", None) or "") if message else ""
        if keep_thinking:
            thinking = (getattr(message, "reasoning_content", None) or "") if message else ""
            return LLMResult(content=content, thinking=thinking)
        return content

    def _model_info(self) -> dict:
        """Capabilities of the configured model, looked up once.

        Behind a proxy the alias is resolved via ``GET {api_base}/model/info``;
        otherwise from LiteLLM's model map. Unknown models get an empty dict.
        """
        if self._info is not None:
            return self._info
        info: dict = {}
        if self._api_base:
            alias = self._model.removeprefix(_PROXY_PREFIX)
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            try:
                resp = httpx.get(f"{self._api_base}/model/info", headers=headers, timeout=10.0)
                resp.raise_for_status()
                for entry in resp.json().get("data", []):
                    if entry.get("model_name") == alias:
                        info = entry.get("model_info") or {}
                        break
            except (httpx.HTTPError, ValueError) as e:
                logger.warning("LiteLLM proxy /model/info lookup failed for %s: %s", alias, e)
        else:
            import litellm

            try:
                info = dict(litellm.get_model_info(self._model))
            except Exception as e:  # litellm raises a bare Exception for unmapped models
                logger.info("LiteLLM has no model info for %s: %s", self._model, e)
        self._info = info
        return info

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
        import litellm

        params = self._request(
            messages, temperature=temperature, max_tokens=max_tokens,
            system_prompt=system_prompt, think=think,
        )
        started = time.monotonic()
        try:
            response = litellm.completion(**params)
        except Exception as e:
            logger.error("LiteLLM call failed | model=%s | %s", self._model, e)
            return LLMResult(content="") if think else ""
        self._record_usage(getattr(response, "usage", None), started)
        return self._extract(response, keep_thinking=think)

    async def acomplete(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        system_prompt: Optional[str] = None,
        think: bool = False,
    ) -> str | LLMResult:
        import litellm

        params = self._request(
            messages, temperature=temperature, max_tokens=max_tokens,
            system_prompt=system_prompt, think=think,
        )
        started = time.monotonic()
        try:
            response = await litellm.acompletion(**params)
        except Exception as e:
            logger.error("LiteLLM async call failed | model=%s | %s", self._model, e)
            return LLMResult(content="") if think else ""
        self._record_usage(getattr(response, "usage", None), started)
        return self._extract(response, keep_thinking=think)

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
        """Stream text/thinking; tool calls are assembled from their deltas and
        emitted (with ids) once the stream ends, followed by ``turn_end``."""
        import litellm

        params = self._request(
            messages, temperature=temperature, max_tokens=max_tokens,
            system_prompt=system_prompt, think=think,
        )
        params["stream"] = True
        params["stream_options"] = {"include_usage": True}
        if tools:
            params["tools"] = to_ollama_tools(tools)

        started = time.monotonic()
        text: list[str] = []
        calls: dict[int, dict] = {}
        usage = None
        try:
            stream = await litellm.acompletion(**params)
            async for chunk in stream:
                usage = getattr(chunk, "usage", None) or usage
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning and think:
                    yield StreamChunk(type="thinking", text=reasoning)
                if delta.content:
                    text.append(delta.content)
                    yield StreamChunk(type="text", text=delta.content)
                for tc in getattr(delta, "tool_calls", None) or []:
                    slot = calls.setdefault(tc.index or 0, {"id": None, "name": "", "arguments": ""})
                    slot["id"] = slot["id"] or tc.id
                    if tc.function is not None:
                        slot["name"] = slot["name"] or (tc.function.name or "")
                        slot["arguments"] += tc.function.arguments or ""
        except Exception as e:
            logger.error("LiteLLM streaming failed | model=%s | %s", self._model, e)
            yield StreamChunk(type="text", text="")

        assistant_turn: dict | None = None
        if calls:
            tool_calls = []
            for index, slot in sorted(calls.items()):
                call_id = slot["id"] or f"call_{index}"
                try:
                    args = json.loads(slot["arguments"]) if slot["arguments"] else {}
                except json.JSONDecodeError:
                    logger.warning("LiteLLM tool call arguments are not JSON: %r", slot["arguments"])
                    args = {}
                tool_calls.append({
                    "id": call_id,
                    "type": "function",
                    "function": {"name": slot["name"], "arguments": slot["arguments"] or "{}"},
                })
                yield StreamChunk(
                    type="function_call",
                    function_call={"name": slot["name"], "args": args if isinstance(args, dict) else {}, "id": call_id},
                )
            assistant_turn = {"role": "assistant", "content": "".join(text) or None, "tool_calls": tool_calls}

        if usage is not None:
            yield StreamChunk(type="usage", usage=self._record_usage(usage, started))
        yield StreamChunk(type="turn_end", assistant_turn=assistant_turn)

    def build_tool_turn(
        self,
        assistant_turn: object | None,
        calls: list[dict],
        result_text: str,
        images: list[LLMImagePart] | None = None,
    ) -> list[LLMMessage]:
        """Replay the assistant tool_calls message and answer every tool call
        id (the API requires it); only the first call was run."""
        tool_ids = [c["id"] for c in calls if c.get("id")]
        if assistant_turn is None or not tool_ids:
            return super().build_tool_turn(assistant_turn, calls, result_text, images)
        msgs = [LLMMessage(role="assistant", _raw_provider_content=assistant_turn)]
        for i, tool_id in enumerate(tool_ids):
            content = result_text if i == 0 else "Only one tool call is run per step; see the first result."
            msgs.append(LLMMessage(
                role="tool",
                _raw_provider_content={"role": "tool", "tool_call_id": tool_id, "content": content},
            ))
        if images:
            msgs.append(LLMMessage(role="user", content="Referenced document images:", images=list(images)))
        return msgs

    def build_tool_results(
        self,
        assistant_turn: object | None,
        results: list[ToolCallResult],
    ) -> list[LLMMessage]:
        """Replay the assistant tool_calls message, then one ``tool`` message
        per call id, then any images as a user message."""
        if assistant_turn is None or not all(r.call.get("id") for r in results):
            return super().build_tool_results(assistant_turn, results)
        msgs = [LLMMessage(role="assistant", _raw_provider_content=assistant_turn)]
        for r in results:
            text = r.text or "(no output)"
            msgs.append(LLMMessage(
                role="tool",
                _raw_provider_content={
                    "role": "tool",
                    "tool_call_id": r.call["id"],
                    "content": f"Error: {text}" if r.is_error else text,
                },
            ))
        images = [img for r in results for img in r.images]
        if images:
            msgs.append(LLMMessage(role="user", content="Referenced document images:", images=images))
        return msgs

    def supports_vision(self) -> bool:
        return bool(self._model_info().get("supports_vision"))

    def supports_thinking(self) -> bool:
        return bool(self._model_info().get("supports_reasoning"))

    def supports_native_tools(self) -> bool:
        # Unknown models default to native tools: the prompt-based fallback is
        # meant for small local models, not the hosted ones LiteLLM routes to.
        return self._model_info().get("supports_function_calling") is not False


class LiteLLMEmbeddingProvider(EmbeddingProvider):
    """Text embedding through ``litellm.embedding`` (e.g. OpenAI, Bedrock, a proxy alias)."""

    _BATCH_SIZE = 100

    def __init__(self, model: str, api_key: str = "", api_base: str = ""):
        self._model = model
        self._api_key = api_key
        self._api_base = api_base.rstrip("/")
        self._dimension: Optional[int] = None

    def _params(self, texts: list[str]) -> dict:
        params: dict = {"model": self._model, "input": texts, "drop_params": True}
        if self._api_key:
            params["api_key"] = self._api_key
        if self._api_base:
            params["api_base"] = self._api_base
        return params

    @staticmethod
    def _vectors(response) -> list[list[float]]:
        data = sorted(response.data, key=lambda d: d["index"] if isinstance(d, dict) else d.index)
        return [d["embedding"] if isinstance(d, dict) else d.embedding for d in data]

    def embed_sync(self, texts: list[str]) -> np.ndarray:
        import litellm

        vectors: list[list[float]] = []
        for i in range(0, len(texts), self._BATCH_SIZE):
            batch = [t if t.strip() else "[empty]" for t in texts[i : i + self._BATCH_SIZE]]
            try:
                vectors.extend(self._vectors(litellm.embedding(**self._params(batch))))
            except Exception as e:
                logger.error("LiteLLM embedding failed for batch %d: %s", i, e)
                vectors.extend([0.0] * self.get_dimension() for _ in batch)
        return np.array(vectors, dtype=np.float32)

    async def embed(self, texts: list[str]) -> np.ndarray:
        import litellm

        vectors: list[list[float]] = []
        for i in range(0, len(texts), self._BATCH_SIZE):
            batch = [t if t.strip() else "[empty]" for t in texts[i : i + self._BATCH_SIZE]]
            try:
                vectors.extend(self._vectors(await litellm.aembedding(**self._params(batch))))
            except Exception as e:
                logger.error("LiteLLM async embedding failed for batch %d: %s", i, e)
                vectors.extend([0.0] * self.get_dimension() for _ in batch)
        return np.array(vectors, dtype=np.float32)

    def get_dimension(self) -> int:
        """Probe the model once; fall back to ``KG_EMBEDDING_DIMENSION``."""
        if self._dimension is None:
            import litellm

            try:
                self._dimension = len(self._vectors(litellm.embedding(**self._params(["dimension probe"])))[0])
                logger.info("Detected LiteLLM embedding dimension: %d for %s", self._dimension, self._model)
            except Exception as e:
                from app.core.config import settings

                logger.warning("LiteLLM embedding dimension probe failed (%s); using config", e)
                self._dimension = settings.KG_EMBEDDING_DIMENSION
        return self._dimension
