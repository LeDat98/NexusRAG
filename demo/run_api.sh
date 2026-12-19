#!/usr/bin/env bash
# Starts the NexusRAG API on :8080 with the settings the demo was recorded with.
# The Vite dev server (cd frontend && npm run dev, port 5174) proxies /api to this port.
#
# Needs: Postgres, Chroma on CHROMA_PORT (default 8002), the backend's Python environment.
# Reads from the environment; nothing secret is stored in this file:
#   ANTHROPIC_API_KEY      required for answers (the Markdown clip does not need it)
#   DATABASE_URL           default postgresql+asyncpg://postgres:postgres@localhost:5432/nexusrag_demo
#   NEXUSRAG_SECRET_KEY    signs sessions and encrypts stored keys; if unset, one is made once
#                          in demo/.demo/secret_key (mode 600, git-ignored) and reused
#   PYTHON                 interpreter with the backend requirements, default python3
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HERE/.demo"
if [ -z "${NEXUSRAG_SECRET_KEY:-}" ]; then
  if [ ! -s "$HERE/.demo/secret_key" ]; then
    (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(48))' > "$HERE/.demo/secret_key")
  fi
  NEXUSRAG_SECRET_KEY="$(cat "$HERE/.demo/secret_key")"
fi
if [ -z "${ANTHROPIC_API_KEY:-}" ]; then
  echo "warning: ANTHROPIC_API_KEY is not set; chat answers will fail" >&2
fi
export NEXUSRAG_SECRET_KEY
export DATABASE_URL="${DATABASE_URL:-postgresql+asyncpg://postgres:postgres@localhost:5432/nexusrag_demo}"
export LLM_PROVIDER=anthropic
export KG_EMBEDDING_PROVIDER=sentence_transformers KG_EMBEDDING_MODEL=BAAI/bge-m3 KG_EMBEDDING_DIMENSION=1024
export CHROMA_HOST="${CHROMA_HOST:-localhost}" CHROMA_PORT="${CHROMA_PORT:-8002}" HF_HUB_DISABLE_PROGRESS_BARS=1
export NEXUSRAG_ENABLE_KG=false NEXUSRAG_ENABLE_IMAGE_CAPTIONING=false NEXUSRAG_CONTEXTUAL_CHUNKS="${CTX:-true}"
export NEXUSRAG_RATE_LIMIT_PER_MINUTE=0 NEXUSRAG_AGENT_TOOLS=all
# the demo's ops MCP server runs on 127.0.0.1, which MCP refuses unless private addresses are allowed
export NEXUSRAG_MCP=true NEXUSRAG_MCP_ALLOW_PRIVATE=true
export NEXUSRAG_AUTH_MODE=required NEXUSRAG_WEB_SEARCH_ENABLED=true NEXUSRAG_CODE_EXECUTION_ENABLED=true
cd "$HERE/../backend"
exec "${PYTHON:-python3}" -m uvicorn app.main:app --port "${API_PORT:-8080}"
