"""Secure authentication and role-based access control (RBAC) service.

Security design:
- Uses bcrypt directly for password hashing (never stores plain-text passwords).
- Stores only SHA-256 hashes of opaque session tokens in SQLite (`auth_sessions`).
- Sets HttpOnly, SameSite=Lax cookies (and Secure when SESSION_COOKIE_SECURE=true).
- Verifies user existence, active status, token expiry, and role on the backend
  for EVERY protected endpoint (never trusts frontend roles).
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.config import (
    SESSION_COOKIE_NAME,
    SESSION_COOKIE_SECURE,
    SESSION_TTL_HOURS,
)
from app.database import get_db
from app.models import ActivityLog, AuthSession, ROLE_ADMIN, User, utc_now


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password using bcrypt."""
    pw_bytes = plain_password.encode("utf-8")
    if len(pw_bytes) > 72:
        raise ValueError("Password must be 72 bytes or fewer.")
    hashed = bcrypt.hashpw(pw_bytes, bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Constant-time password check using bcrypt."""
    try:
        pw_bytes = plain_password.encode("utf-8")
        if len(pw_bytes) > 72:
            return False
        return bcrypt.checkpw(pw_bytes, password_hash.encode("utf-8"))
    except Exception:
        return False


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _as_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive datetimes to UTC for safe comparison."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_auth_session(db: Session, user: User) -> str:
    """Create a new server-side session token and return the raw cookie value."""
    # Clean up expired sessions for this user opportunistically
    now = utc_now()
    db.query(AuthSession).filter(
        AuthSession.user_id == user.id,
        AuthSession.expires_at <= now,
    ).delete(synchronize_session=False)

    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    expires_at = now + timedelta(hours=SESSION_TTL_HOURS)

    session_row = AuthSession(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=expires_at,
    )
    user.last_login_at = now
    db.add(session_row)
    db.commit()
    return raw_token


def revoke_auth_session(db: Session, raw_token: str | None) -> None:
    """Delete a session row from SQLite so the cookie immediately stops working."""
    if not raw_token:
        return
    token_hash = _hash_token(raw_token)
    db.query(AuthSession).filter(AuthSession.token_hash == token_hash).delete(
        synchronize_session=False
    )
    db.commit()


def set_session_cookie(response: Response, raw_token: str) -> None:
    """Attach the secure HttpOnly session cookie to the response."""
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=SESSION_COOKIE_SECURE,
        samesite="lax",
        max_age=SESSION_TTL_HOURS * 3600,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Clear the session cookie in the browser."""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=SESSION_COOKIE_SECURE,
        samesite="lax",
    )


def get_user_by_token(db: Session, raw_token: str | None) -> User | None:
    """Return the authenticated active User for a raw cookie token, or None."""
    if not raw_token:
        return None
    token_hash = _hash_token(raw_token)
    auth_session = (
        db.query(AuthSession).filter(AuthSession.token_hash == token_hash).first()
    )
    if not auth_session:
        return None

    if _as_utc(auth_session.expires_at) <= utc_now():
        db.delete(auth_session)
        db.commit()
        return None

    user = auth_session.user
    if not user or not user.is_active:
        return None
    return user


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """Dependency returning the logged-in user or None without raising."""
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    return get_user_by_token(db, raw_token)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Dependency requiring any authenticated user (STUDENT or ADMIN)."""
    user = get_optional_user(request, db)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Please log in to continue.",
        )
    return user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Dependency strictly requiring an authenticated ADMIN user."""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access is required for this action.",
        )
    return current_user


def log_activity(
    db: Session,
    user_id: int | None,
    action: str,
    details: str = "",
) -> None:
    """Record an audit/activity event safely without breaking primary requests."""
    try:
        db.add(ActivityLog(user_id=user_id, action=action, details=details[:500]))
        db.commit()
    except Exception:
        db.rollback()
