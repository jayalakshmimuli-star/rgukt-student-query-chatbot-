"""Application configuration loaded safely from environment variables / .env."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

# Base project directory (one level above app/)
BASE_DIR = Path(__file__).resolve().parent.parent

# Load .env file if present (never commit .env to GitHub)
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
PDF_UPLOAD_DIR = DATA_DIR / "pdfs"
FAQ_SEED_PATH = DATA_DIR / "faqs.json"
FRONTEND_DIR = BASE_DIR / "frontend"
STATIC_DIR = BASE_DIR / "static"
STATIC_IMAGES_DIR = STATIC_DIR / "images"
LOGO_FILENAME = "rgukt-logo.png"
LOGO_URL = f"/static/images/{LOGO_FILENAME}"

# Ensure required runtime directories exist
DATA_DIR.mkdir(parents=True, exist_ok=True)
PDF_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _clean_env_value(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if value is not None else default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _clean_env_value(name, "true" if default else "false").lower()
    return raw in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = _clean_env_value(name, str(default))
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = _clean_env_value(name, str(default))
    try:
        return int(raw)
    except ValueError:
        return default


# Gemini API configuration (NEVER expose GEMINI_API_KEY to the frontend!)
# Default model gemini-3.1-flash-lite was benchmarked on this account at ~3.4s TTFT / 4.1s total.
GEMINI_API_KEY: str = _clean_env_value("GEMINI_API_KEY", "")
GEMINI_MODEL: str = _clean_env_value("GEMINI_MODEL", "gemini-3.1-flash-lite") or "gemini-3.1-flash-lite"
GEMINI_FALLBACK_MODEL: str = _clean_env_value("GEMINI_FALLBACK_MODEL", "gemini-4-hydrogen")
GEMINI_THINKING_LEVEL: str = _clean_env_value("GEMINI_THINKING_LEVEL", "minimal")
GEMINI_MAX_OUTPUT_TOKENS: int = max(128, _env_int("GEMINI_MAX_OUTPUT_TOKENS", 900))
GEMINI_TIMEOUT_SECONDS: float = max(5.0, _env_float("GEMINI_TIMEOUT_SECONDS", 18.0))
GEMINI_MAX_RETRIES: int = max(0, min(2, _env_int("GEMINI_MAX_RETRIES", 1)))

# Authentication & session cookie configuration
SESSION_COOKIE_NAME: str = _clean_env_value("SESSION_COOKIE_NAME", "rgukt_session") or "rgukt_session"
SESSION_COOKIE_SECURE: bool = _env_bool("SESSION_COOKIE_SECURE", False)
SESSION_TTL_HOURS: int = max(1, _env_int("SESSION_TTL_HOURS", 24))

# Placeholder values that count as "not configured"
_PLACEHOLDER_KEYS = {
    "",
    "your_gemini_api_key_here",
    "YOUR_GEMINI_API_KEY",
    "replace_me",
}


def is_gemini_configured() -> bool:
    """Return True if a non-placeholder Gemini API key is configured."""
    return GEMINI_API_KEY not in _PLACEHOLDER_KEYS


# Database URL (defaults to SQLite inside data/chatbot.db)
_default_db_path = (DATA_DIR / "chatbot.db").resolve().as_posix()
DATABASE_URL: str = _clean_env_value("DATABASE_URL", f"sqlite:///{_default_db_path}")

# PDF upload settings
MAX_PDF_SIZE_MB: int = max(1, _env_int("MAX_PDF_SIZE_MB", 15))
MAX_PDF_SIZE_BYTES: int = MAX_PDF_SIZE_MB * 1024 * 1024

# Retrieval & context limits (kept tight for fast Gemini responses)
MAX_HISTORY_MESSAGES: int = 6
MAX_FAQ_RESULTS: int = 3
MAX_PDF_RESULTS: int = 3

# CORS origins
ALLOWED_ORIGINS: list[str] = [
    origin.strip()
    for origin in _clean_env_value(
        "ALLOWED_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if origin.strip()
]

# App metadata
APP_NAME: str = "RGUKT RK Valley Smart Student Assistant"
APP_VERSION: str = "2.0.0"
