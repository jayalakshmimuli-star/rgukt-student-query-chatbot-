# RGUKT RK Valley Smart Student Assistant

A secure, maroon-and-white university student support portal for **IIIT RGUKT RK Valley** built with **FastAPI**, **HTML/CSS/Vanilla JavaScript**, **Google Gemini (`google-genai` SDK with genuine SSE streaming)**, **SQLite + SQLAlchemy**, and **PyMuPDF**.

---

## Key Features

- **Official University Branding** — Maroon (`#800000`) and white theme featuring `static/images/rgukt-logo.png` in the top-left corner across every page.
- **Role-Based Authentication & Security**
  - Separate **Student Login** (`/login`), **Student Registration** (`/register`), and **Admin Login** (`/admin/login`).
  - Passwords hashed with `bcrypt` (zero plain-text storage).
  - Server-side `HttpOnly` session cookies (`auth_sessions` stores SHA-256 token hashes only) with instant revocation on logout.
  - Strict backend RBAC (`STUDENT` vs `ADMIN`). Public admin registration is disabled.
- **Student Dashboard & Document Library**
  - Personal dashboard (`/dashboard`), chat history, profile, and searchable Study Materials library (`/documents`) with preview & download.
- **Admin Dashboard & Admin-Only PDF Uploads**
  - Dedicated portal (`/admin`) with statistics, 7-day chat activity chart, drag-and-drop PDF upload, document management/deletion, registered students table, and recent activity feed.
  - Only `ADMIN` users can upload/delete PDFs or add FAQs (enforced strictly in FastAPI backend endpoints).
- **Optimized Gemini Speed & Genuine Streaming**
  - Reusable singleton `genai.Client` with hidden SDK retries disabled (`attempts=1`).
  - Explicit per-call timeouts, bounded exponential backoff + jitter for transient `503`/`429` errors, and automatic model fallback.
  - Genuine SSE streaming (`/api/chat/stream`) using `client.interactions.create(..., stream=True)`.
  - Verified retrieval-only fallback when Gemini is unavailable — **never invents official RGUKT rules, fees, dates, or contacts**.
  - Timing logs for DB lookup, FAQ/PDF retrieval, TTFT, and total Gemini latency.
- **Data Preservation**
  - Non-destructive additive migrations (`app/migrations.py`) keep all existing FAQs, chat messages, and legacy unowned chat sessions (`user_id = NULL`).

---

## Technology Stack

- **Frontend:** HTML5, CSS3, Vanilla JavaScript
- **Backend:** Python, FastAPI, Uvicorn
- **AI:** Google Gemini API (`google-genai` official SDK, Interactions API)
- **Database:** SQLite + SQLAlchemy
- **PDF Processing:** PyMuPDF (`pymupdf`)
- **Security:** `bcrypt` + SHA-256 hashed DB session tokens + `HttpOnly` cookies
- **Deployment:** GitHub + Render (`render.yaml` included)

---

## Project Structure

```text
RGUKT-Student-Query-Chatbot/
├── app/
│   ├── main.py                # FastAPI app, routes, server-side page guards, static mounts
│   ├── config.py              # Environment configuration (secrets stay backend-only)
│   ├── database.py            # SQLAlchemy engine & init_db()
│   ├── migrations.py          # Idempotent non-destructive SQLite migrations
│   ├── models.py              # User, AuthSession, ActivityLog, ChatSession, ChatMessage, FAQEntry, PDFDocument, PDFChunk
│   ├── schemas.py             # Pydantic schemas
│   ├── create_admin.py        # One-time secure CLI script to create/update initial ADMIN
│   ├── routers/
│   │   ├── auth.py            # /api/auth/*
│   │   ├── admin.py           # /api/admin/* (ADMIN only)
│   │   ├── chat.py            # /api/chat, /api/chat/stream, /api/sessions/*
│   │   ├── documents.py       # /api/documents/* (upload/delete ADMIN only)
│   │   └── faqs.py            # /api/faqs/* (create ADMIN only)
│   └── services/
│       ├── auth_service.py    # bcrypt hashing, session tokens, RBAC dependencies
│       ├── gemini_service.py  # Pooled client, timeouts, controlled retries, SSE streaming
│       ├── pdf_service.py     # PyMuPDF extraction, validation, safe file storage, retrieval
│       ├── faq_service.py     # FAQ seeding & retrieval
│       └── text_search.py     # Lightweight BM25-inspired keyword scoring
├── data/
│   ├── faqs.json              # Starter safe FAQs (no invented rules)
│   ├── chatbot.db             # SQLite DB (ignored by Git)
│   └── pdfs/                  # Uploaded PDFs (ignored by Git)
├── frontend/
│   ├── index.html             # Landing page
│   ├── student-login.html     # Student login
│   ├── register.html          # Student registration
│   ├── admin-login.html       # Separate admin login
│   ├── student-dashboard.html # Student dashboard
│   ├── documents.html         # Study materials library
│   ├── admin-dashboard.html   # Admin portal & PDF uploader
│   ├── chat.html              # Streaming AI chatbot UI
│   ├── styles.css             # Maroon & white design system
│   └── common.js              # Shared helpers
├── static/
│   └── images/
│       └── rgukt-logo.png     # Official RGUKT college logo
├── tests/
│   └── test_app.py            # Comprehensive pytest suite
├── pytest.ini
├── render.yaml
├── requirements.txt
├── .env.example
└── README.md
```

---

## Windows Setup & Run Commands (PowerShell)

### 1. Create and activate a virtual environment (recommended)
```powershell
cd C:\Users\admin\Desktop\RGUKT-Student-Query-Chatbot
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 2. Install dependencies
```powershell
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Configure `.env`
```powershell
Copy-Item .env.example .env
notepad .env
```
Add your `GEMINI_API_KEY` from [Google AI Studio](https://aistudio.google.com/apikey).

> **Speed tip:** If your existing `.env` still has `GEMINI_MODEL=gemini-4-hydrogen`, update it to:
> ```env
> GEMINI_MODEL=gemini-3.1-flash-lite
> GEMINI_THINKING_LEVEL=minimal
> GEMINI_FALLBACK_MODEL=gemini-4-hydrogen
> ```
> On this account, `gemini-3.1-flash-lite` (`minimal`) benchmarked at **~3.4s TTFT / 4.1s total** compared to >35s on `gemini-4-hydrogen`.

### 4. Initialize database & create the initial Admin account
```powershell
python -m app.create_admin
```
Enter your admin email, username, and strong password when prompted (input is masked). No admin password is ever hardcoded in the project.

### 5. Start the server
```powershell
uvicorn app.main:app --reload
```

Open:
- Landing Page: `http://127.0.0.1:8000`
- Student Login: `http://127.0.0.1:8000/login`
- Admin Login: `http://127.0.0.1:8000/admin/login`
- API Docs: `http://127.0.0.1:8000/docs`

### 6. Run automated tests
```powershell
pytest -v
```

---

## GitHub & Render Deployment

1. Verify secrets and local files are NOT tracked before pushing:
   ```powershell
   git status
   ```
   Confirm `.env`, `backups/`, `data/chatbot.db`, and `data/pdfs/*.pdf` are ignored.
2. Push to GitHub and create a new **Web Service** on [Render](https://render.com) (Render will detect `render.yaml`).
3. Set `GEMINI_API_KEY` and `ALLOWED_ORIGINS` (your Render URL) in the Render dashboard.
4. Open the Render Shell once after deploy and run `python -m app.create_admin` to create your production admin account.
5. Note: On free Render instances without a persistent disk, SQLite resets on redeploy.
