"""Serialize local model inference (embeddings, cross-encoder reranking).

The embedder and reranker run in worker threads (asyncio.to_thread). Each torch
call already spreads one batch over every CPU core, so two calls at once only
fight over the same cores: on a 4-core host two concurrent chats took ~75 s each
against ~5 s alone. One lock queues the calls instead, which keeps a single
call's speed and makes concurrent requests degrade linearly.
"""
import threading

MODEL_LOCK = threading.Lock()
