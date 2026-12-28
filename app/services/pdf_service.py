"""PDF text extraction (PyMuPDF), chunking, storage, and retrieval service."""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

try:
    import pymupdf  # Modern PyMuPDF import name
except ImportError:  # pragma: no cover
    import fitz as pymupdf  # Fallback for older PyMuPDF installs

from app.config import MAX_PDF_RESULTS, MAX_PDF_SIZE_BYTES, PDF_UPLOAD_DIR
from app.models import PDFChunk, PDFDocument
from app.schemas import SourceItem
from app.services.text_search import make_excerpt, score_documents

logger = logging.getLogger(__name__)

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


class PDFProcessingError(ValueError):
    """Raised when an uploaded PDF cannot be validated or extracted."""


def sanitize_filename(filename: str) -> str:
    """Return a clean display filename without directory components."""
    base = Path(filename or "document.pdf").name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip()
    if not cleaned:
        cleaned = "document.pdf"
    if not cleaned.lower().endswith(".pdf"):
        cleaned += ".pdf"
    return cleaned[:200]


def clean_pdf_text(text: str) -> str:
    """Normalize PDF whitespace while preserving paragraph breaks."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_into_chunks(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    """Split page text into overlapping chunks without breaking mid-word if avoidable."""
    if not text:
        return []
    if len(text) <= chunk_size:
        return [text]

    chunks: list[str] = []
    start = 0
    length = len(text)

    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            # Prefer splitting on a paragraph break, sentence end, or space
            split_at = max(
                text.rfind("\n\n", start + chunk_size // 2, end),
                text.rfind(". ", start + chunk_size // 2, end),
                text.rfind(" ", start + chunk_size // 2, end),
            )
            if split_at > start:
                end = split_at + 1

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)

        if end >= length:
            break
        start = max(start + 1, end - overlap)

    return chunks


def extract_pdf_chunks(file_bytes: bytes) -> tuple[int, list[tuple[int, int, str]]]:
    """Extract text page by page using PyMuPDF and return (page_count, chunks).

    Each chunk tuple is (page_number, chunk_index, content).
    """
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFProcessingError("Could not open file as a valid PDF.") from exc

    try:
        if doc.is_encrypted:
            raise PDFProcessingError("Encrypted/password-protected PDFs are not supported yet.")

        page_count = len(doc)
        if page_count == 0:
            raise PDFProcessingError("The uploaded PDF contains zero pages.")

        extracted: list[tuple[int, int, str]] = []
        for page_idx in range(page_count):
            page = doc[page_idx]
            raw_text = page.get_text("text") or ""
            cleaned = clean_pdf_text(raw_text)
            if not cleaned:
                continue

            page_chunks = split_into_chunks(cleaned)
            for chunk_idx, chunk_text in enumerate(page_chunks):
                extracted.append((page_idx + 1, chunk_idx, chunk_text))

        if not extracted:
            raise PDFProcessingError(
                "No selectable text was found in this PDF. It may be a scanned image PDF (OCR is not included in this MVP)."
            )

        return page_count, extracted
    finally:
        doc.close()


def ingest_pdf_bytes(
    db: Session,
    original_filename: str,
    file_bytes: bytes,
    uploaded_by: int | None = None,
) -> PDFDocument:
    """Validate, save to disk, extract text with PyMuPDF, and store chunks in SQLite."""
    if not file_bytes:
        raise PDFProcessingError("Uploaded file is empty.")

    if len(file_bytes) > MAX_PDF_SIZE_BYTES:
        max_mb = MAX_PDF_SIZE_BYTES // (1024 * 1024)
        raise PDFProcessingError(f"PDF is too large. Maximum allowed size is {max_mb} MB.")

    if not file_bytes.lstrip().startswith(b"%PDF-"):
        raise PDFProcessingError("Invalid file format. Please upload a genuine PDF file.")

    display_name = sanitize_filename(original_filename)
    page_count, chunks = extract_pdf_chunks(file_bytes)

    stored_name = f"{uuid.uuid4().hex}.pdf"
    stored_path = (PDF_UPLOAD_DIR / stored_name).resolve()
    if stored_path.parent != PDF_UPLOAD_DIR.resolve():
        raise PDFProcessingError("Unsafe storage path detected.")
    stored_path.write_bytes(file_bytes)

    try:
        document = PDFDocument(
            original_filename=display_name,
            stored_filename=stored_name,
            page_count=page_count,
            chunk_count=len(chunks),
            file_size_bytes=len(file_bytes),
            uploaded_by=uploaded_by,
            status="processed",
            error_message=None,
        )
        db.add(document)
        db.flush()  # Populate document.id before inserting chunks

        for page_number, chunk_index, content in chunks:
            db.add(
                PDFChunk(
                    document_id=document.id,
                    page_number=page_number,
                    chunk_index=chunk_index,
                    content=content,
                )
            )

        db.commit()
        db.refresh(document)
        return document
    except Exception:
        db.rollback()
        if stored_path.exists():
            stored_path.unlink(missing_ok=True)
        raise


def get_safe_pdf_path(document: PDFDocument) -> Path:
    """Resolve stored PDF path safely, preventing path traversal."""
    candidate = (PDF_UPLOAD_DIR / document.stored_filename).resolve()
    base = PDF_UPLOAD_DIR.resolve()
    if candidate.parent != base or not candidate.is_file():
        raise FileNotFoundError("Stored PDF file is not available on disk.")
    return candidate


def delete_pdf_document(db: Session, document: PDFDocument) -> None:
    """Remove PDF metadata/chunks from SQLite and delete the stored file on disk."""
    stored_path = (PDF_UPLOAD_DIR / document.stored_filename).resolve()
    safe_base = PDF_UPLOAD_DIR.resolve()
    db.delete(document)
    db.commit()
    if stored_path.parent == safe_base and stored_path.exists():
        try:
            stored_path.unlink()
        except OSError as exc:
            logger.warning("Could not delete PDF file %s: %s", stored_path, exc)


def search_pdf_chunks(
    db: Session,
    query: str,
    top_k: int = MAX_PDF_RESULTS,
    min_score: float = 0.45,
) -> list[SourceItem]:
    """Search extracted PDF chunks and return the best-matching excerpts with page numbers."""
    rows = (
        db.query(PDFChunk, PDFDocument.original_filename)
        .join(PDFDocument, PDFChunk.document_id == PDFDocument.id)
        .all()
    )
    if not rows:
        return []

    corpus = [f"{filename} {chunk.content}" for chunk, filename in rows]
    ranked = score_documents(query, corpus)

    results: list[SourceItem] = []
    for idx, score in ranked[:top_k]:
        if score < min_score:
            continue
        chunk, filename = rows[idx]
        results.append(
            SourceItem(
                type="pdf",
                title=filename,
                subtitle=f"Uploaded PDF · Page {chunk.page_number}",
                page_number=chunk.page_number,
                excerpt=make_excerpt(chunk.content, query, max_length=420),
                score=score,
                document_id=chunk.document_id,
            )
        )
    return results
