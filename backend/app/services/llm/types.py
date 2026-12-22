"""
LLM Provider Types
==================
Shared data classes for the multi-provider LLM abstraction.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class LLMResult:
    """Result from an LLM call, optionally including thinking text."""
    content: str
    thinking: str = ""


@dataclass
class LLMImagePart:
    """An image attachment for an LLM message."""
    data: bytes
    mime_type: str = "image/png"


@dataclass
class LLMMessage:
    """A single message in a conversation."""
    role: str  # "system" | "user" | "assistant"
    content: str = ""
    images: list[LLMImagePart] = field(default_factory=list)
    # Opaque provider-specific content (e.g. Gemini Content with
    # thought_signature).  When set, providers should use this directly
    # instead of building from ``content``/``images``.
    _raw_provider_content: object | None = field(default=None, repr=False)


@dataclass
class StreamChunk:
    """A single chunk from streaming LLM output.

    Types:
      - ``text`` / ``thinking``: incremental output in ``text``.
      - ``function_call``: a tool call; ``function_call`` is
        ``{"name": str, "args": dict, "id": str | None}``.
      - ``turn_end``: emitted once when the stream finishes. ``assistant_turn``
        holds the provider-native assistant turn (opaque to callers) that must
        be passed back to :meth:`LLMProvider.build_tool_turn` to continue the
        conversation after a tool call. Keeping it on the chunk — not on the
        shared provider instance — makes concurrent requests safe.
      - ``usage``: token accounting for the request, in ``usage``.
      - ``error``: the provider refused or failed the request; the reason is in
        ``text``. An empty ``text`` chunk follows, as before.
      - ``restart``: drop the ``text`` of this request received so far; the
        provider is asking again (or an ``error`` follows).
    """
    type: str  # "text" | "thinking" | "function_call" | "turn_end" | "usage" | "error" | "refusal" | "restart"
    text: str = ""
    function_call: dict | None = None  # {"name": str, "args": dict, "id": str | None}
    assistant_turn: object | None = field(default=None, repr=False)
    usage: "LLMUsage | None" = None


@dataclass
class ToolSpec:
    """Provider-neutral tool definition.

    ``parameters`` is a JSON Schema object (lower-case types). Each provider
    converts it to its native format.
    """
    name: str
    description: str
    parameters: dict
    # strict: the provider may hold the model to the schema. Only for schemas we
    # write; outside (MCP) schemas use JSON Schema features strict modes refuse.
    strict: bool = True


@dataclass
class ToolCallResult:
    """The outcome of executing one tool call of an assistant turn.

    ``call`` is the ``function_call`` dict from the stream (``name``, ``args``
    and, for native tool calling, ``id``). ``images`` belong to the result.
    """
    call: dict
    text: str
    images: list[LLMImagePart] = field(default_factory=list)
    is_error: bool = False


@dataclass
class LLMUsage:
    """Token usage and latency of one LLM request."""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    latency_ms: int = 0
    # Time spent writing the answer and the tokens written in it, for
    # providers that report it (Ollama's eval_duration): the speed of a
    # local model without the time it spent reading the prompt.
    gen_tokens: int = 0
    gen_ms: int = 0
    # Server tools billed per use (web search), counted per request.
    web_search_requests: int = 0
    # Cost summed request by request, so a total over several models (an
    # orchestrator and its workers) is priced correctly. 0 = not priced.
    cost_usd: float = 0.0
    # Provider that served the request ("anthropic", "gemini", "ollama").
    provider: str = ""
    # Requests per billing kind (app.services.llm.pricing); all 0 = not
    # classified yet.
    paid_requests: int = 0
    local_requests: int = 0
    unpriced_requests: int = 0

    @property
    def classified(self) -> bool:
        return bool(self.paid_requests or self.local_requests or self.unpriced_requests)

    @property
    def billing(self) -> str | None:
        from app.services.llm.pricing import combine
        return combine({"paid": self.paid_requests, "local": self.local_requests,
                        "unpriced": self.unpriced_requests})

    def add(self, other: "LLMUsage") -> None:
        self.web_search_requests += other.web_search_requests
        self.cost_usd += other.cost_usd
        self.paid_requests += other.paid_requests
        self.local_requests += other.local_requests
        self.unpriced_requests += other.unpriced_requests
        if other.provider:
            self.provider = other.provider
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens
        self.latency_ms += other.latency_ms
        self.gen_tokens += other.gen_tokens
        self.gen_ms += other.gen_ms
        if other.model:
            self.model = other.model
