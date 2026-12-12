"""
NexusRAG API router — aggregates workspace, document, and RAG endpoints.

Every router except the public part of ``/auth`` requires an authenticated
principal (a no-op in single-user mode); per-route checks then apply
workspace roles and document access rules.
"""
from fastapi import APIRouter, Depends

from app.core.auth import get_principal
from app.api.workspaces import router as workspaces_router
from app.api.documents import router as documents_router
from app.api.rag import router as rag_router
from app.api.suggestions import router as suggestions_router
from app.api.prompts import router as prompts_router
from app.api.skills import router as skills_router
from app.api.mcp import router as mcp_router
from app.api.catalog import router as catalog_router
from app.api.catalog_connectors import router as catalog_connectors_router
from app.api.config import router as config_router
from app.api.connectors import router as connectors_router
from app.api.auth import router as auth_router, users_router
from app.api.notifications import me_router, router as notifications_router

_authenticated = [Depends(get_principal)]

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(workspaces_router, dependencies=_authenticated)
api_router.include_router(documents_router, dependencies=_authenticated)
api_router.include_router(rag_router, dependencies=_authenticated)
api_router.include_router(suggestions_router, dependencies=_authenticated)
api_router.include_router(prompts_router, dependencies=_authenticated)
api_router.include_router(skills_router, dependencies=_authenticated)
api_router.include_router(mcp_router, dependencies=_authenticated)
api_router.include_router(catalog_router, dependencies=_authenticated)
api_router.include_router(catalog_connectors_router, dependencies=_authenticated)
api_router.include_router(config_router, dependencies=_authenticated)
api_router.include_router(connectors_router, dependencies=_authenticated)
api_router.include_router(notifications_router, dependencies=_authenticated)
api_router.include_router(me_router, dependencies=_authenticated)
