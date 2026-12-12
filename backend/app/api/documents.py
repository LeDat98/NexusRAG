from __future__ import annotations

import os
import re
import uuid
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, BackgroundTasks, Form
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession
import json
from sqlalchemy import select

from app.core.auth import Principal, get_principal
from app.core.authz import (can_manage_document_access, require_document, require_workspace,
                            visible_document_ids)
from app.core.config import settings
from app.core.deps import get_db
from app.models.auth import DocumentGrant, WorkspaceMember
from app.models.document import Document, DocumentImage, DocumentStatus
from app.schemas.document import (DocumentAccessResponse, DocumentAccessUpdate, DocumentResponse,
                                  DocumentUpdate, DocumentUploadResponse)
from app.schemas.rag import DocumentImageResponse

logger = logging.getLogger(__name__)


def _inject_images_from_db(
    markdown: str,
    images: list[DocumentImage],
    workspace_id: int,
) -> str:
    """Replace remaining <!-- image --> placeholders with real image markdown.

    Used as a safety net when the parser didn't inject them during processing.
    Images are matched in insertion order (by primary key) which mirrors the
    order of pictures in the original Docling document.
    """
    img_iter = iter(images)

    def _replacer(match):
        try:
            img = next(img_iter)
            url = f"/static/doc-images/kb_{workspace_id}/images/{img.image_id}.png"
            caption = (img.caption or "").replace("[", "").replace("]", "")
            return f"\n![{caption}]({url})\n"
        except StopIteration:
            return ""

    return re.sub(r"<!--\s*image\s*-->", _replacer, markdown)

router = APIRouter(prefix="/documents", tags=["documents"])

UPLOAD_DIR = settings.BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

ALLOWED_EXTENSIONS = {
    ".pdf", ".txt", ".md", ".docx", ".pptx",
    # L4 formats (app.services.format_converters)
    ".csv", ".tsv", ".xlsx", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".html", ".htm", ".epub", ".eml",
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
    ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".mp4", ".mov", ".mkv", ".webm",
}
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB

# File signatures: the content must match the extension, so a renamed
# executable or archive is not handed to the parsers.
_ZIP_MAGIC = b"PK\x03\x04"
_MAGIC = {".pdf": [b"%PDF-"], ".docx": [_ZIP_MAGIC], ".pptx": [_ZIP_MAGIC], ".xlsx": [_ZIP_MAGIC],
          ".epub": [_ZIP_MAGIC], ".png": [b"\x89PNG\r\n\x1a\n"], ".jpg": [b"\xff\xd8\xff"],
          ".jpeg": [b"\xff\xd8\xff"], ".gif": [b"GIF87a", b"GIF89a"], ".webp": [b"RIFF"]}
_TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".tsv", ".json", ".html", ".htm", ".eml", ".xml", ".yaml", ".yml"}


def safe_filename(name: str) -> str:
    """Display name for an upload: no directories, control characters or
    leading dots, at most 200 characters (the stored file uses a UUID)."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip().lstrip(".")
    if len(name) > 200:
        stem, ext = Path(name).stem, Path(name).suffix
        name = stem[: 200 - len(ext)] + ext
    return name or "upload"


def content_mismatch(ext: str, content: bytes) -> str | None:
    """Why ``content`` does not look like a ``ext`` file, or None."""
    if not content:
        return "File is empty"
    if ext in _MAGIC:
        if not any(content.startswith(m) for m in _MAGIC[ext]):
            return f"File content does not match its {ext} extension"
    elif ext in _TEXT_EXTENSIONS:
        if b"\x00" in content[:8192]:
            return f"File content does not look like {ext} text"
    return None


@router.get("/workspace/{workspace_id}", response_model=list[DocumentResponse])
async def list_documents(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Documents of a workspace that the caller may read."""
    await require_workspace(db, principal, workspace_id)
    q = select(Document).where(Document.workspace_id == workspace_id).order_by(Document.created_at.desc())
    visible = await visible_document_ids(db, principal, workspace_id)
    if visible is not None:
        q = q.where(Document.id.in_(visible))
    return (await db.execute(q)).scalars().all()


@router.post("/upload/{workspace_id}", response_model=DocumentUploadResponse)
async def upload_document(
    workspace_id: int,
    file: UploadFile = File(...),
    custom_metadata: str | None = Form(None),
    access: str = Form("workspace"),
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Upload a document to a knowledge base (editor). Processing must be
    triggered separately. ``access=restricted`` hides it from members other
    than the owners and the uploader until it is shared."""
    await require_workspace(db, principal, workspace_id, "editor")
    if access not in ("workspace", "restricted"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="access must be workspace or restricted")
    
    parsed_metadata = None
    if custom_metadata:
        try:
            raw_metadata = json.loads(custom_metadata)
            if not isinstance(raw_metadata, list):
                raise ValueError("Metadata must be a list of key-value objects")
            
            parsed_metadata = {}
            for item in raw_metadata:
                if not isinstance(item, dict) or "key" not in item or "value" not in item:
                    raise ValueError("Each metadata item must contain 'key' and 'value' fields")
                parsed_metadata[item["key"]] = item["value"]
        except (json.JSONDecodeError, ValueError) as e:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid custom_metadata format: {e}"
            )
            
    original_name = safe_filename(file.filename or "")
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File type {ext} not allowed. Allowed: {sorted(ALLOWED_EXTENSIONS)}"
        )

    # Read in chunks so an oversized upload is refused without buffering it all.
    buf = bytearray()
    while chunk := await file.read(1024 * 1024):
        buf.extend(chunk)
        if len(buf) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File too large. Max size: {MAX_FILE_SIZE // 1024 // 1024}MB"
            )
    content = bytes(buf)
    problem = content_mismatch(ext, content)
    if problem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)

    filename = f"{uuid.uuid4()}{ext}"
    file_path = UPLOAD_DIR / filename

    import aiofiles
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content)

    document = Document(
        workspace_id=workspace_id,
        filename=filename,
        original_filename=original_name,
        file_type=ext[1:],
        file_size=len(content),
        status=DocumentStatus.PENDING,
        custom_metadata=parsed_metadata,
        access=access,
        uploaded_by=principal.user_id,
    )
    db.add(document)
    await db.commit()
    await db.refresh(document)

    return DocumentUploadResponse(
        id=document.id,
        filename=document.original_filename,
        status=document.status,
        message="Document uploaded. Click 'Process' to extract and index content."
    )


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Get document by ID"""
    document = await require_document(db, principal, document_id)

    return document


@router.patch("/{document_id}", response_model=DocumentResponse)
async def update_document(
    document_id: int,
    body: DocumentUpdate,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Rename a document (editors). The file name is kept; only the name
    shown in the UI and in citations changes."""
    document = await require_document(db, principal, document_id, "editor")
    name = " ".join(body.display_name.split())
    document.display_name = name or None
    await db.commit()
    await db.refresh(document)
    return document


@router.get("/{document_id}/markdown")
async def get_document_markdown(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Get the full structured markdown content of a document (NexusRAG parsed)."""
    document = await require_document(db, principal, document_id)

    if not document.markdown_content:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No markdown content available. Document may not have been processed with NexusRAG."
        )

    markdown = document.markdown_content

    # Safety net: if image placeholders remain, inject real references on-the-fly
    if "<!-- image" in markdown:
        img_result = await db.execute(
            select(DocumentImage)
            .where(DocumentImage.document_id == document_id)
            .order_by(DocumentImage.id)
        )
        images = img_result.scalars().all()
        if images:
            markdown = _inject_images_from_db(markdown, images, document.workspace_id)

    return PlainTextResponse(
        content=markdown,
        media_type="text/markdown",
    )


@router.get("/{document_id}/images", response_model=list[DocumentImageResponse])
async def get_document_images(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """List all extracted images for a document."""
    document = await require_document(db, principal, document_id)

    result = await db.execute(
        select(DocumentImage)
        .where(DocumentImage.document_id == document_id)
        .order_by(DocumentImage.page_no)
    )
    images = result.scalars().all()

    return [
        DocumentImageResponse(
            image_id=img.image_id,
            document_id=img.document_id,
            page_no=img.page_no,
            caption=img.caption or "",
            width=img.width,
            height=img.height,
            url=f"/static/doc-images/kb_{document.workspace_id}/images/{img.image_id}.png",
        )
        for img in images
    ]


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Delete a document and its chunks from vector store"""
    document = await require_document(db, principal, document_id, "editor")

    if document.status == DocumentStatus.INDEXED:
        try:
            from app.services.rag_service import get_rag_service
            rag_service = get_rag_service(db, document.workspace_id)
            await rag_service.delete_document(document_id)
        except Exception as e:
            logger.warning(f"Failed to delete chunks from vector store: {e}")

    file_path = UPLOAD_DIR / document.filename
    try:
        if file_path.exists():
            os.remove(file_path)
    except OSError as e:
        logger.warning(f"Failed to remove uploaded file {file_path}: {e}")

    await db.delete(document)
    await db.commit()


@router.get("/{document_id}/access", response_model=DocumentAccessResponse)
async def get_document_access(document_id: int, db: AsyncSession = Depends(get_db),
                              principal: Principal = Depends(get_principal)):
    document = await require_document(db, principal, document_id)
    rows = await db.execute(select(DocumentGrant.user_id).where(DocumentGrant.document_id == document_id))
    return DocumentAccessResponse(document_id=document_id, access=document.access or "workspace",
                                  user_ids=sorted(r[0] for r in rows))


@router.put("/{document_id}/access", response_model=DocumentAccessResponse)
async def set_document_access(document_id: int, body: DocumentAccessUpdate,
                              db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    """Make a document visible to the whole workspace, or restrict it to the
    owners, its uploader and ``user_ids`` (workspace owners, or editors for
    their own uploads). Grants only go to members of the workspace."""
    from sqlalchemy import delete as sa_delete

    document = await require_document(db, principal, document_id)
    if not await can_manage_document_access(db, principal, document):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only workspace owners, or the editor who uploaded it, can change access")
    user_ids = sorted(set(body.user_ids))
    if user_ids:
        members = {r[0] for r in await db.execute(select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == document.workspace_id, WorkspaceMember.user_id.in_(user_ids)))}
        outsiders = [u for u in user_ids if u not in members]
        if outsiders:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f"Not members of this workspace: {outsiders}")
    document.access = body.access
    await db.execute(sa_delete(DocumentGrant).where(DocumentGrant.document_id == document_id))
    if body.access == "restricted":
        for uid in user_ids:
            db.add(DocumentGrant(document_id=document_id, user_id=uid))
    await db.commit()
    # Cached retrieval artefacts (file-search mirror) are rebuilt per request
    # from visible documents, so nothing else to invalidate.
    return DocumentAccessResponse(document_id=document_id, access=document.access,
                                  user_ids=user_ids if body.access == "restricted" else [])
