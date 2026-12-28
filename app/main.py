"""Main FastAPI application for RGUKT RK Valley Smart Student Assistant."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from app.config import (
    ALLOWED_ORIGINS,
    APP_NAME,
    APP_VERSION,
    FRONTEND_DIR,
    GEMINI_MODEL,
    LOGO_URL,
    SESSION_COOKIE_NAME,
    STATIC_IMAGES_DIR,
    is_gemini_configured,
)
from app.database import SessionLocal, get_db, init_db
from app.models import FAQEntry, PDFChunk, PDFDocument, ROLE_ADMIN
from app.routers import admin, auth, chat, documents, faqs
from app.schemas import HealthOut
from app.services.auth_service import get_user_by_token
from app.services.faq_service import seed_faqs_if_empty

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize SQLite tables, run safe additive migrations, and seed FAQs."""
    init_db()
    db = SessionLocal()
    try:
        added = seed_faqs_if_empty(db)
        if added:
            logger.info("Seeded %d starter FAQ entries into SQLite.", added)
    finally:
        db.close()
    yield


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description=(
        "University Student Support Portal for IIIT RGUKT RK Valley using FastAPI, "
        "Google Gemini (official google-genai SDK with streaming), SQLite/SQLAlchemy, and PyMuPDF."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# Register API routers
app.include_router(auth.router)
app.include_router(admin.router)
app.include_router(chat.router)
app.include_router(faqs.router)
app.include_router(documents.router)


@app.get("/api/health", response_model=HealthOut, tags=["System"])
def health_check(db: Session = Depends(get_db)) -> HealthOut:
    """Return safe system status (never exposes API keys or secrets)."""
    return HealthOut(
        status="ok",
        app_name=APP_NAME,
        version=APP_VERSION,
        logo_url=LOGO_URL,
        gemini_configured=is_gemini_configured(),
        gemini_model=GEMINI_MODEL,
        faq_count=db.query(FAQEntry).count(),
        document_count=db.query(PDFDocument).count(),
        chunk_count=db.query(PDFChunk).count(),
    )


def _page(filename: str) -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / filename))


# Public pages
@app.get("/", include_in_schema=False)
def landing_page():
    return _page("index.html")


@app.get("/login", include_in_schema=False)
def student_login_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if user:
        return RedirectResponse("/admin" if user.role == ROLE_ADMIN else "/dashboard", status_code=302)
    return _page("student-login.html")


@app.get("/register", include_in_schema=False)
def student_register_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if user:
        return RedirectResponse("/admin" if user.role == ROLE_ADMIN else "/dashboard", status_code=302)
    return _page("register.html")


@app.get("/admin/login", include_in_schema=False)
def admin_login_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if user and user.role == ROLE_ADMIN:
        return RedirectResponse("/admin", status_code=302)
    return _page("admin-login.html")


# Protected student / authenticated pages (server-side role guards!)
@app.get("/dashboard", include_in_schema=False)
def student_dashboard_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if not user:
        return RedirectResponse("/login", status_code=302)
    if user.role == ROLE_ADMIN:
        return RedirectResponse("/admin", status_code=302)
    return _page("student-dashboard.html")


@app.get("/chat", include_in_schema=False)
def chat_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if not user:
        return RedirectResponse("/login", status_code=302)
    return _page("chat.html")


@app.get("/documents", include_in_schema=False)
def documents_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if not user:
        return RedirectResponse("/login", status_code=302)
    return _page("documents.html")


# Strictly ADMIN-only page (students are redirected away on the server!)
@app.get("/admin", include_in_schema=False)
def admin_dashboard_page(request: Request, db: Session = Depends(get_db)):
    user = get_user_by_token(db, request.cookies.get(SESSION_COOKIE_NAME))
    if not user:
        return RedirectResponse("/admin/login", status_code=302)
    if user.role != ROLE_ADMIN:
        return RedirectResponse("/dashboard", status_code=302)
    return _page("admin-dashboard.html")


# Mount static/images BEFORE /static so /static/images/rgukt-logo.png resolves directly
if STATIC_IMAGES_DIR.exists():
    app.mount("/static/images", StaticFiles(directory=str(STATIC_IMAGES_DIR)), name="static-images")

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
