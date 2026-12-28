"""Student registration, student login, separate admin login, logout, and profile endpoints."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import SESSION_COOKIE_NAME
from app.database import get_db
from app.models import ROLE_ADMIN, ROLE_STUDENT, User
from app.schemas import (
    AdminLoginRequest,
    AuthResponse,
    StudentLoginRequest,
    StudentRegisterRequest,
    UserOut,
)
from app.services.auth_service import (
    clear_session_cookie,
    create_auth_session,
    get_current_user,
    hash_password,
    log_activity,
    revoke_auth_session,
    set_session_cookie,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
STUDENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,40}$")


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register_student(
    payload: StudentRegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    """Register a new STUDENT account. Role is ALWAYS forced to STUDENT on the backend."""
    full_name = " ".join(payload.full_name.strip().split())
    student_id = payload.student_id.strip().upper()
    email = payload.email.strip().lower()

    if len(full_name) < 2:
        raise HTTPException(status_code=400, detail="Please enter your full name.")
    if not STUDENT_ID_RE.match(student_id):
        raise HTTPException(
            status_code=400,
            detail="Student ID must be 3–40 letters, digits, hyphens, or underscores.",
        )
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if payload.password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Password and confirm password do not match.")
    if len(payload.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long.")

    existing = (
        db.query(User)
        .filter(
            or_(
                func.lower(User.email) == email,
                func.upper(User.student_id) == student_id,
            )
        )
        .first()
    )
    if existing:
        if existing.email.lower() == email:
            raise HTTPException(status_code=409, detail="An account with this email already exists.")
        raise HTTPException(status_code=409, detail="An account with this Student ID already exists.")

    try:
        pw_hash = hash_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    user = User(
        full_name=full_name,
        student_id=student_id,
        username=None,
        email=email,
        password_hash=pw_hash,
        role=ROLE_STUDENT,  # NEVER trust role from frontend!
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_auth_session(db, user)
    set_session_cookie(response, token)
    log_activity(db, user.id, "student_registered", f"Registered student {student_id}")

    return AuthResponse(
        user=UserOut.model_validate(user),
        redirect_url="/dashboard",
    )


@router.post("/login", response_model=AuthResponse)
def login_student(
    payload: StudentLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    """Authenticate a STUDENT account using Student ID or Email."""
    ident = payload.identifier.strip()
    user = (
        db.query(User)
        .filter(
            or_(
                func.lower(User.email) == ident.lower(),
                func.upper(User.student_id) == ident.upper(),
            )
        )
        .first()
    )

    if not user or user.role != ROLE_STUDENT or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Student ID/email or password.",
        )

    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Student ID/email or password.",
        )

    token = create_auth_session(db, user)
    set_session_cookie(response, token)
    log_activity(db, user.id, "student_login", f"Student logged in: {user.student_id}")

    return AuthResponse(
        user=UserOut.model_validate(user),
        redirect_url="/dashboard",
    )


@router.post("/admin/login", response_model=AuthResponse)
def login_admin(
    payload: AdminLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    """Authenticate an ADMIN account using Admin Email or Username."""
    ident = payload.identifier.strip().lower()
    user = (
        db.query(User)
        .filter(
            User.role == ROLE_ADMIN,
            or_(
                func.lower(User.email) == ident,
                func.lower(User.username) == ident,
            ),
        )
        .first()
    )

    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid administrator credentials.",
        )

    token = create_auth_session(db, user)
    set_session_cookie(response, token)
    log_activity(db, user.id, "admin_login", f"Admin logged in: {user.username or user.email}")

    return AuthResponse(
        user=UserOut.model_validate(user),
        redirect_url="/admin",
    )


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Revoke server-side session token and clear session cookie."""
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    revoke_auth_session(db, raw_token)
    clear_session_cookie(response)
    return {"status": "logged_out"}


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    """Return the currently authenticated user's profile."""
    return UserOut.model_validate(current_user)
