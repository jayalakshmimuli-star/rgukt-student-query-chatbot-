"""PDF document library endpoints with strict ADMIN-only upload and delete RBAC."""

from __future__ import annotations

import anyio
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import PDFChunk, PDFDocument, User
from app.schemas import DocumentChunkOut, DocumentOut
from app.services.auth_service import get_current_user, log_activity, require_admin
from app.services.pdf_service import (
    PDFProcessingError,
    delete_pdf_document,
    get_safe_pdf_path,
    ingest_pdf_bytes,
)

router = APIRouter(prefix="/api/documents", tags=["Documents"])


@router.get("", response_model=list[DocumentOut])
def list_documents(
    q: str = Query(default="", description="Optional filename search"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DocumentOut]:
    """List available PDF documents for authenticated students and admins."""
    query = db.query(PDFDocument)
    term = q.strip()
    if term:
        query = query.filter(PDFDocument.original_filename.ilike(f"%{term}%"))
    return query.order_by(PDFDocument.uploaded_at.desc(), PDFDocument.id.desc()).all()


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_pdf(
    file: UploadFile = File(...),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> DocumentOut:
    """ADMIN ONLY: Validate, extract text in a worker thread with PyMuPDF, and store PDF."""
    filename = file.filename or "document.pdf"
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=400,
            detail="Only PDF files (.pdf) are supported.",
        )

    file_bytes = await file.read()
    try:
        # Run CPU-bound PyMuPDF extraction in a worker thread so chat stays responsive
        document = await anyio.to_thread.run_sync(
            ingest_pdf_bytes,
            db,
            filename,
            file_bytes,
            admin.id,
        )
    except PDFProcessingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    log_activity(
        db,
        admin.id,
        "pdf_uploaded",
        f"Uploaded {document.original_filename} ({document.page_count} pages, {document.chunk_count} chunks)",
    )
    return document


@router.get("/{document_id}/download")
def download_document(
    document_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Download an uploaded study material PDF (authenticated users only)."""
    document = db.get(PDFDocument, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    try:
        pdf_path = get_safe_pdf_path(document)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=document.original_filename,
    )


@router.get("/{document_id}/chunks", response_model=list[DocumentChunkOut])
def preview_document_chunks(
    document_id: int,
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DocumentChunkOut]:
    """Preview extracted text chunks for an uploaded PDF (authenticated users only)."""
    document = db.get(PDFDocument, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    return (
        db.query(PDFChunk)
        .filter(PDFChunk.document_id == document_id)
        .order_by(PDFChunk.page_number.asc(), PDFChunk.chunk_index.asc())
        .limit(50)
        .all()
    )


@router.delete("/{document_id}", status_code=status.HTTP_200_OK)
def remove_document(
    document_id: int,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """ADMIN ONLY: Delete an uploaded PDF and all of its extracted chunks."""
    document = db.get(PDFDocument, document_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found.")

    filename = document.original_filename
    delete_pdf_document(db, document)
    log_activity(db, admin.id, "pdf_deleted", f"Deleted PDF: {filename}")
    return {"status": "deleted"}
