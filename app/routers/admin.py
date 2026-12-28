"""Admin-only dashboard statistics, student management, and activity endpoints.

Every single endpoint in this router enforces `require_admin` on the backend.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import (
    ActivityLog,
    ChatMessage,
    ChatSession,
    FAQEntry,
    PDFChunk,
    PDFDocument,
    ROLE_STUDENT,
    User,
)
from app.schemas import (
    ActivityLogOut,
    AdminStatsOut,
    AdminStudentOut,
    DailyChatPoint,
    DocumentOut,
)
from app.services.auth_service import require_admin

router = APIRouter(prefix="/api/admin", tags=["Admin"])


def _build_activity_out(rows: list[tuple[ActivityLog, User | None]]) -> list[ActivityLogOut]:
    out: list[ActivityLogOut] = []
    for log, user in rows:
        out.append(
            ActivityLogOut(
                id=log.id,
                user_id=log.user_id,
                user_name=user.full_name if user else "System",
                user_role=user.role if user else "",
                action=log.action,
                details=log.details,
                created_at=log.created_at,
            )
        )
    return out


@router.get("/stats", response_model=AdminStatsOut)
def get_admin_stats(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminStatsOut:
    """Return university portal analytics and recent activity (ADMIN only)."""
    total_students = db.query(func.count(User.id)).filter(User.role == ROLE_STUDENT).scalar() or 0
    total_documents = db.query(func.count(PDFDocument.id)).scalar() or 0
    total_chunks = db.query(func.count(PDFChunk.id)).scalar() or 0
    total_chat_sessions = db.query(func.count(ChatSession.id)).scalar() or 0
    total_messages = db.query(func.count(ChatMessage.id)).scalar() or 0
    total_faqs = db.query(func.count(FAQEntry.id)).scalar() or 0
    legacy_unowned = (
        db.query(func.count(ChatSession.id)).filter(ChatSession.user_id.is_(None)).scalar() or 0
    )

    recent_docs = (
        db.query(PDFDocument)
        .order_by(PDFDocument.uploaded_at.desc(), PDFDocument.id.desc())
        .limit(6)
        .all()
    )

    activity_rows = (
        db.query(ActivityLog, User)
        .outerjoin(User, ActivityLog.user_id == User.id)
        .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
        .limit(12)
        .all()
    )

    # Simple 7-day message trend
    today = datetime.now(timezone.utc).date()
    start_dt = datetime.combine(today - timedelta(days=6), datetime.min.time(), tzinfo=timezone.utc)
    recent_msg_dates = (
        db.query(ChatMessage.created_at)
        .filter(ChatMessage.created_at >= start_dt)
        .all()
    )
    bucket_counts: dict[str, int] = {}
    for (created_at,) in recent_msg_dates:
        if created_at is None:
            continue
        key = created_at.date().isoformat()
        bucket_counts[key] = bucket_counts.get(key, 0) + 1

    daily_points: list[DailyChatPoint] = []
    for offset in range(6, -1, -1):
        day = today - timedelta(days=offset)
        key = day.isoformat()
        daily_points.append(
            DailyChatPoint(
                date=key,
                label=day.strftime("%b %d"),
                messages=bucket_counts.get(key, 0),
            )
        )

    return AdminStatsOut(
        total_students=int(total_students),
        total_documents=int(total_documents),
        total_chunks=int(total_chunks),
        total_chat_sessions=int(total_chat_sessions),
        total_messages=int(total_messages),
        total_faqs=int(total_faqs),
        legacy_unowned_sessions=int(legacy_unowned),
        recent_documents=[DocumentOut.model_validate(d) for d in recent_docs],
        recent_activity=_build_activity_out(activity_rows),
        daily_messages=daily_points,
    )


@router.get("/students", response_model=list[AdminStudentOut])
def list_students(
    q: str = Query(default="", description="Optional search by name, student ID, or email"),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[AdminStudentOut]:
    """List registered STUDENT accounts and their chat session counts (ADMIN only)."""
    query = (
        db.query(User, func.count(ChatSession.id).label("chat_count"))
        .outerjoin(ChatSession, ChatSession.user_id == User.id)
        .filter(User.role == ROLE_STUDENT)
    )
    term = q.strip()
    if term:
        pattern = f"%{term}%"
        query = query.filter(
            or_(
                User.full_name.ilike(pattern),
                User.student_id.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    rows = (
        query.group_by(User.id)
        .order_by(User.created_at.desc(), User.id.desc())
        .all()
    )
    return [
        AdminStudentOut(
            id=user.id,
            full_name=user.full_name,
            student_id=user.student_id,
            email=user.email,
            chat_session_count=int(chat_count),
            is_active=user.is_active,
            created_at=user.created_at,
            last_login_at=user.last_login_at,
        )
        for user, chat_count in rows
    ]


@router.get("/activity", response_model=list[ActivityLogOut])
def list_activity(
    limit: int = Query(default=30, ge=1, le=100),
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[ActivityLogOut]:
    """List recent portal activity events (ADMIN only)."""
    rows = (
        db.query(ActivityLog, User)
        .outerjoin(User, ActivityLog.user_id == User.id)
        .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
        .limit(limit)
        .all()
    )
    return _build_activity_out(rows)
