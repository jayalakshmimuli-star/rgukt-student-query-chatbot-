"""FAQ knowledge base endpoints (read for authenticated users, create for ADMIN only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import FAQEntry, User
from app.schemas import FAQCreate, FAQOut
from app.services.auth_service import get_current_user, log_activity, require_admin

router = APIRouter(prefix="/api/faqs", tags=["FAQs"])


@router.get("", response_model=list[FAQOut])
def list_faqs(
    q: str = Query(default="", description="Optional keyword search"),
    _user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[FAQOut]:
    """List all FAQs or filter by keyword (authenticated users)."""
    query = db.query(FAQEntry)
    term = q.strip()
    if term:
        pattern = f"%{term}%"
        query = query.filter(
            or_(
                FAQEntry.question.ilike(pattern),
                FAQEntry.answer.ilike(pattern),
                FAQEntry.category.ilike(pattern),
                FAQEntry.keywords.ilike(pattern),
            )
        )
    return query.order_by(FAQEntry.category.asc(), FAQEntry.id.asc()).all()


@router.post("", response_model=FAQOut, status_code=status.HTTP_201_CREATED)
def create_faq(
    payload: FAQCreate,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> FAQOut:
    """ADMIN ONLY: Add a new verified FAQ entry to SQLite."""
    question = payload.question.strip()
    existing = db.query(FAQEntry).filter(FAQEntry.question == question).first()
    if existing:
        raise HTTPException(status_code=409, detail="An FAQ with this question already exists.")

    entry = FAQEntry(
        category=payload.category.strip(),
        question=question,
        answer=payload.answer.strip(),
        keywords=payload.keywords.strip(),
        source_label=payload.source_label.strip() or "Verified Campus FAQ",
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    log_activity(db, admin.id, "faq_created", f"Added FAQ: {entry.question[:80]}")
    return entry
