"""Idempotent, non-destructive SQLite schema migrations.

Adds new columns and indexes to existing tables without dropping or overwriting
any existing chat sessions, messages, FAQs, or PDF records.
"""

from __future__ import annotations

import logging
from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)


def _existing_columns(conn, table_name: str) -> set[str]:
    rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
    return {row[1] for row in rows}


def run_migrations(engine: Engine) -> list[str]:
    """Apply safe additive migrations to SQLite. Returns list of applied changes."""
    applied: list[str] = []

    if not str(engine.url).startswith("sqlite"):
        return applied

    with engine.begin() as conn:
        # 1. chat_sessions.user_id (nullable so existing unowned sessions remain user_id = NULL)
        chat_cols = _existing_columns(conn, "chat_sessions")
        if chat_cols and "user_id" not in chat_cols:
            conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE SET NULL"))
            applied.append("Added chat_sessions.user_id")
        if chat_cols:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_sessions_user_id ON chat_sessions (user_id)"))

        # 2. pdf_documents extra metadata columns
        pdf_cols = _existing_columns(conn, "pdf_documents")
        if pdf_cols and "uploaded_by" not in pdf_cols:
            conn.execute(text("ALTER TABLE pdf_documents ADD COLUMN uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL"))
            applied.append("Added pdf_documents.uploaded_by")
        if pdf_cols and "status" not in pdf_cols:
            conn.execute(text("ALTER TABLE pdf_documents ADD COLUMN status VARCHAR(30) NOT NULL DEFAULT 'processed'"))
            applied.append("Added pdf_documents.status")
        if pdf_cols and "error_message" not in pdf_cols:
            conn.execute(text("ALTER TABLE pdf_documents ADD COLUMN error_message TEXT"))
            applied.append("Added pdf_documents.error_message")
        if pdf_cols:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_pdf_documents_uploaded_by ON pdf_documents (uploaded_by)"))

    for item in applied:
        logger.info("Migration applied: %s", item)
    return applied
