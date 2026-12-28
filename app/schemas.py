"""Pydantic request and response schemas for the FastAPI API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


# --- Auth & Users ---

class StudentRegisterRequest(BaseModel):
    """Request body for POST /api/auth/register."""

    full_name: str = Field(..., min_length=2, max_length=120)
    student_id: str = Field(..., min_length=3, max_length=40)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=72)
    confirm_password: str = Field(..., min_length=8, max_length=72)


class StudentLoginRequest(BaseModel):
    """Request body for POST /api/auth/login (Student ID or Email)."""

    identifier: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=1, max_length=72)


class AdminLoginRequest(BaseModel):
    """Request body for POST /api/auth/admin/login (Admin Email or Username)."""

    identifier: str = Field(..., min_length=2, max_length=160)
    password: str = Field(..., min_length=1, max_length=72)


class UserOut(BaseModel):
    """Public user profile (never exposes password_hash!)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    student_id: str | None = None
    username: str | None = None
    email: str
    role: Literal["STUDENT", "ADMIN"]
    is_active: bool = True
    created_at: datetime
    last_login_at: datetime | None = None


class AuthResponse(BaseModel):
    """Response returned after login or registration."""

    user: UserOut
    redirect_url: str


# --- Chat & Sources ---

class SourceItem(BaseModel):
    """A verified source (FAQ or PDF excerpt) cited alongside an assistant answer."""

    type: Literal["faq", "pdf"]
    title: str
    subtitle: str = ""
    page_number: int | None = None
    excerpt: str
    score: float = 0.0
    document_id: int | None = None


class ChatRequest(BaseModel):
    """Request body for POST /api/chat and POST /api/chat/stream."""

    message: str = Field(..., min_length=1, max_length=4000, description="Student question")
    session_id: int | None = Field(default=None, description="Optional existing chat session ID")


class MessageOut(BaseModel):
    """Serialized chat message returned to the frontend."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    session_id: int
    role: Literal["user", "assistant"]
    content: str
    sources: list[SourceItem] = Field(default_factory=list)
    mode: str = "gemini"
    created_at: datetime


class ChatResponse(BaseModel):
    """Response body for POST /api/chat."""

    session_id: int
    session_title: str
    user_message: MessageOut
    assistant_message: MessageOut
    mode: str


class SessionOut(BaseModel):
    """Summary of a chat session for the sidebar list."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class SessionDetailOut(BaseModel):
    """Full chat session with all saved messages."""

    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut] = Field(default_factory=list)


# --- FAQs ---

class FAQCreate(BaseModel):
    """Request body for adding a custom FAQ item (ADMIN only)."""

    category: str = Field(..., min_length=2, max_length=80)
    question: str = Field(..., min_length=5, max_length=300)
    answer: str = Field(..., min_length=5, max_length=3000)
    keywords: str = Field(default="", max_length=500)
    source_label: str = Field(default="Verified Campus FAQ", max_length=200)


class FAQOut(BaseModel):
    """Serialized FAQ entry."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    category: str
    question: str
    answer: str
    keywords: str
    source_label: str
    created_at: datetime


# --- Documents ---

class DocumentOut(BaseModel):
    """Serialized uploaded PDF metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    original_filename: str
    page_count: int
    chunk_count: int
    file_size_bytes: int
    uploaded_by: int | None = None
    status: str = "processed"
    error_message: str | None = None
    uploaded_at: datetime


class DocumentChunkOut(BaseModel):
    """A single extracted chunk for document preview."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    page_number: int
    chunk_index: int
    content: str


# --- Admin Dashboard ---

class ActivityLogOut(BaseModel):
    """Serialized audit/activity item for admin dashboard."""

    id: int
    user_id: int | None = None
    user_name: str = "System"
    user_role: str = ""
    action: str
    details: str
    created_at: datetime


class DailyChatPoint(BaseModel):
    """Single day bucket for the admin activity chart."""

    date: str
    label: str
    messages: int


class AdminStudentOut(BaseModel):
    """Registered student summary shown in admin panel."""

    id: int
    full_name: str
    student_id: str | None = None
    email: str
    chat_session_count: int = 0
    is_active: bool = True
    created_at: datetime
    last_login_at: datetime | None = None


class AdminStatsOut(BaseModel):
    """Aggregated analytics for the admin dashboard."""

    total_students: int
    total_documents: int
    total_chunks: int
    total_chat_sessions: int
    total_messages: int
    total_faqs: int
    legacy_unowned_sessions: int
    recent_documents: list[DocumentOut] = Field(default_factory=list)
    recent_activity: list[ActivityLogOut] = Field(default_factory=list)
    daily_messages: list[DailyChatPoint] = Field(default_factory=list)


# --- Health ---

class HealthOut(BaseModel):
    """Public health status (never exposes API keys or secrets!)."""

    status: str
    app_name: str
    version: str
    logo_url: str
    gemini_configured: bool
    gemini_model: str
    faq_count: int
    document_count: int
    chunk_count: int
