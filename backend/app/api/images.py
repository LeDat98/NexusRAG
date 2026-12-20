"""Document images under ``/static/doc-images`` with access control.

Single-user mode serves the directory as static files. In multi-user mode
every image is looked up by id, mapped to its document, and served only if
the caller may read that document. Browsers load images with ``<img>``, which
cannot send an Authorization header, so this route alone also accepts the
session from the HttpOnly ``nexusrag_session`` cookie (path-scoped to here).
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import IMAGE_PATH_PREFIX, resolve_principal
from app.core.authz import require_document
from app.core.deps import get_db

IMAGES_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "docling"
_IMAGE_PATH = re.compile(r"^kb_(\d+)/images/([0-9A-Za-z_-]{8,80})\.(png|jpg|jpeg|webp)$")

router = APIRouter()


@router.get(IMAGE_PATH_PREFIX + "/{path:path}", include_in_schema=False)
async def document_image(path: str, request: Request, db: AsyncSession = Depends(get_db)):
    from app.models.document import Document, DocumentImage

    m = _IMAGE_PATH.match(path)
    if not m:
        raise HTTPException(404, "Not found")
    principal = await resolve_principal(request, db, allow_cookie=True)
    row = (await db.execute(
        select(DocumentImage.document_id, Document.workspace_id)
        .join(Document, Document.id == DocumentImage.document_id)
        .where(DocumentImage.image_id == m.group(2))
    )).first()
    if row is None or row.workspace_id != int(m.group(1)):
        raise HTTPException(404, "Not found")
    await require_document(db, principal, row.document_id)
    file = (IMAGES_DIR / path).resolve()
    if not file.is_relative_to(IMAGES_DIR.resolve()) or not file.is_file():
        raise HTTPException(404, "Not found")
    return FileResponse(file, headers={"Cache-Control": "private, max-age=300"})
