"""Comprehensive end-to-end automated tests for RGUKT RK Valley Smart Student Assistant."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import config
from app.database import Base, get_db
from app.main import app
from app.models import ChatSession, ROLE_ADMIN, User
from app.services.auth_service import hash_password
from app.services.faq_service import seed_faqs_if_empty
from app.services.gemini_service import reset_client_cache


def _make_sample_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=12)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide an isolated TestClient + SessionLocal + seeded FAQs + initial ADMIN user."""
    db_file = tmp_path / "test_portal.db"
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()

    monkeypatch.setattr("app.services.pdf_service.PDF_UPLOAD_DIR", pdf_dir)
    monkeypatch.setattr(config, "PDF_UPLOAD_DIR", pdf_dir)
    monkeypatch.setattr("app.routers.chat.SessionLocal", None)

    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(test_engine, "connect")
    def _enable_fk(dbapi_conn, _rec):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSessionLocal = sessionmaker(
        autocommit=False, autoflush=False, bind=test_engine, future=True
    )
    Base.metadata.create_all(bind=test_engine)

    # Seed FAQs, an ADMIN account, and one legacy unowned chat session (user_id=NULL)
    with TestingSessionLocal() as db:
        seed_faqs_if_empty(db)
        db.add(
            User(
                full_name="Test Admin",
                username="adminuser",
                email="admin@rgukt.test",
                student_id=None,
                password_hash=hash_password("AdminPass123!"),
                role=ROLE_ADMIN,
                is_active=True,
            )
        )
        db.add(ChatSession(title="Legacy Unowned Session", user_id=None))
        db.commit()

    monkeypatch.setattr("app.routers.chat.SessionLocal", TestingSessionLocal)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    reset_client_cache()
    with TestClient(app, follow_redirects=False) as client:
        yield client, TestingSessionLocal
    app.dependency_overrides.clear()
    reset_client_cache()
    test_engine.dispose()


def _register_student(
    client: TestClient,
    student_id: str = "R200101",
    email: str = "student1@rgukt.test",
    password: str = "StudentPass123!",
    extra: dict | None = None,
):
    body = {
        "full_name": "Asha Reddy",
        "student_id": student_id,
        "email": email,
        "password": password,
        "confirm_password": password,
    }
    if extra:
        body.update(extra)
    return client.post("/api/auth/register", json=body)


def _login_admin(client: TestClient):
    return client.post(
        "/api/auth/admin/login",
        json={"identifier": "admin@rgukt.test", "password": "AdminPass123!"},
    )


def test_public_pages_logo_and_maroon_theme(test_env):
    client, _ = test_env

    for route in ["/", "/login", "/register", "/admin/login"]:
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} failed"
        assert "/static/images/rgukt-logo.png" in resp.text
        assert 'alt="RGUKT College Logo"' in resp.text

    logo = client.get("/static/images/rgukt-logo.png")
    assert logo.status_code == 200
    assert "image/png" in logo.headers.get("content-type", "")

    css = client.get("/static/styles.css")
    assert css.status_code == 200
    assert "#800000" in css.text

    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["logo_url"] == "/static/images/rgukt-logo.png"
    assert "api_key" not in health

    # Logged-out redirects on protected pages
    for protected in ["/dashboard", "/chat", "/documents", "/admin"]:
        assert client.get(protected).status_code == 302


def test_auth_student_register_login_logout_and_role_spoof(test_env):
    client, _ = test_env

    # Attempt role spoofing during registration -> MUST remain STUDENT
    reg = _register_student(client, extra={"role": "ADMIN"})
    assert reg.status_code == 201
    assert reg.json()["user"]["role"] == "STUDENT"

    # Duplicate email / ID rejected
    assert _register_student(client).status_code == 409

    # Password mismatch rejected
    bad_pw = client.post(
        "/api/auth/register",
        json={
            "full_name": "Bad User",
            "student_id": "R200999",
            "email": "bad@rgukt.test",
            "password": "Password123!",
            "confirm_password": "DifferentPassword!",
        },
    )
    assert bad_pw.status_code == 400

    # Logout revokes session token
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    # Login by Student ID (case-insensitive)
    login_id = client.post("/api/auth/login", json={"identifier": "r200101", "password": "StudentPass123!"})
    assert login_id.status_code == 200
    assert login_id.json()["user"]["student_id"] == "R200101"

    # Student CANNOT log in through admin login endpoint
    wrong_portal = client.post("/api/auth/admin/login", json={"identifier": "student1@rgukt.test", "password": "StudentPass123!"})
    assert wrong_portal.status_code == 401

    # Invalid password rejected
    assert client.post("/api/auth/login", json={"identifier": "student1@rgukt.test", "password": "Wrong!"}).status_code == 401

    # Protected student pages accessible after login; /admin still blocked!
    assert client.get("/dashboard").status_code == 200
    assert client.get("/chat").status_code == 200
    assert client.get("/documents").status_code == 200
    admin_redirect = client.get("/admin")
    assert admin_redirect.status_code == 302
    assert admin_redirect.headers["location"] == "/dashboard"


def test_rbac_admin_only_pdf_upload_delete_and_stats(test_env):
    client, _ = test_env
    pdf_bytes = _make_sample_pdf_bytes(
        [
            "Academic Notice: Mid exam timetable published on portal.",
            "Hostel Circular: Weekend outpass forms must be submitted to the warden office.",
        ]
    )

    # 1. Unauthenticated blocked
    assert client.get("/api/documents").status_code == 401
    assert client.get("/api/admin/stats").status_code == 401

    # 2. Student blocked from admin endpoints, PDF upload, PDF delete, FAQ create
    _register_student(client)
    assert client.get("/api/admin/stats").status_code == 403
    assert client.get("/api/admin/students").status_code == 403
    assert client.get("/api/admin/activity").status_code == 403
    assert (
        client.post(
            "/api/documents/upload",
            files={"file": ("hack.pdf", pdf_bytes, "application/pdf")},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/faqs",
            json={"category": "Test", "question": "Can student add FAQ?", "answer": "No, only admin."},
        ).status_code
        == 403
    )

    # 3. Admin logs in and manages PDFs + views stats
    client.post("/api/auth/logout")
    adm = _login_admin(client)
    assert adm.status_code == 200
    assert adm.json()["user"]["role"] == "ADMIN"
    assert client.get("/admin").status_code == 200

    # Invalid files rejected
    assert (
        client.post(
            "/api/documents/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/documents/upload",
            files={"file": ("fake.pdf", b"not a real pdf", "application/pdf")},
        ).status_code
        == 400
    )

    upload = client.post(
        "/api/documents/upload",
        files={"file": ("official_circular.pdf", pdf_bytes, "application/pdf")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    # Check admin stats preserve legacy unowned session!
    stats = client.get("/api/admin/stats").json()
    assert stats["total_students"] == 1
    assert stats["total_documents"] == 1
    assert stats["legacy_unowned_sessions"] == 1

    # Admin creates FAQ
    faq = client.post(
        "/api/faqs",
        json={
            "category": "Clubs",
            "question": "How do I join the coding club?",
            "answer": "Check the Student Activities notice board.",
        },
    )
    assert faq.status_code == 201

    # 4. Student can view, search, preview, download — but NOT delete!
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"identifier": "R200101", "password": "StudentPass123!"})
    docs = client.get("/api/documents?q=official").json()
    assert len(docs) == 1
    assert client.get(f"/api/documents/{doc_id}/chunks").status_code == 200
    dl = client.get(f"/api/documents/{doc_id}/download")
    assert dl.status_code == 200
    assert dl.content.startswith(b"%PDF-")
    assert client.delete(f"/api/documents/{doc_id}").status_code == 403

    # 5. Admin deletes PDF cleanly
    client.post("/api/auth/logout")
    _login_admin(client)
    assert client.delete(f"/api/documents/{doc_id}").status_code == 200
    assert client.get("/api/documents").json() == []


def test_chat_gemini_success_streaming_isolation_and_error_fallbacks(test_env):
    client, _ = test_env

    # Admin uploads PDF for grounded answers
    _login_admin(client)
    pdf_bytes = _make_sample_pdf_bytes(
        ["RGUKT Circular: Submit weekend outpass form to the hostel warden before Friday."]
    )
    assert (
        client.post(
            "/api/documents/upload",
            files={"file": ("hostel_outpass.pdf", pdf_bytes, "application/pdf")},
        ).status_code
        == 201
    )
    client.post("/api/auth/logout")

    # Student 1 registers & sends a mocked streaming Gemini request
    _register_student(client, student_id="R200201", email="s1@rgukt.test")

    def fake_stream_create(**kwargs):
        assert kwargs.get("stream") is True
        assert kwargs.get("store") is False
        yield SimpleNamespace(event_type="step.delta", delta=SimpleNamespace(type="text", text="Submit your "))
        yield SimpleNamespace(event_type="step.delta", delta=SimpleNamespace(type="text", text="outpass form before Friday."))
        yield SimpleNamespace(event_type="interaction.completed")

    fake_client = SimpleNamespace(interactions=SimpleNamespace(create=fake_stream_create))

    with (
        patch("app.services.gemini_service.is_gemini_configured", return_value=True),
        patch("app.services.gemini_service.get_client", return_value=fake_client),
    ):
        resp = client.post(
            "/api/chat/stream",
            json={"message": "What does the hostel outpass circular say?"},
        )
    assert resp.status_code == 200
    body = resp.text
    assert "event: sources" in body
    assert "hostel_outpass.pdf" in body
    assert "event: delta" in body
    assert "Submit your " in body
    assert "event: done" in body

    sessions = client.get("/api/sessions").json()
    assert len(sessions) == 1
    sid = sessions[0]["id"]
    detail = client.get(f"/api/sessions/{sid}").json()
    assert len(detail["messages"]) == 2
    assert "outpass form before Friday" in detail["messages"][1]["content"]

    # HTTP 503 retry + graceful retrieval fallback
    err_503 = genai_errors.ServerError(503, {"error": {"message": "Service unavailable"}})
    with (
        patch("app.services.gemini_service.is_gemini_configured", return_value=True),
        patch("app.services.gemini_service.get_client", return_value=SimpleNamespace(interactions=SimpleNamespace(create=lambda **_k: (_ for _ in ()).throw(err_503)))),
        patch("app.services.gemini_service.time.sleep"),
    ):
        r503 = client.post("/api/chat", json={"message": "weekend outpass form", "session_id": sid})
    assert r503.status_code == 200
    assert r503.json()["mode"] == "gemini_error_fallback"
    assert "hostel_outpass.pdf" in r503.json()["assistant_message"]["content"]

    # HTTP 429 fallback
    err_429 = genai_errors.ClientError(429, {"error": {"message": "Rate limited"}})
    with (
        patch("app.services.gemini_service.is_gemini_configured", return_value=True),
        patch("app.services.gemini_service.get_client", return_value=SimpleNamespace(interactions=SimpleNamespace(create=lambda **_k: (_ for _ in ()).throw(err_429)))),
        patch("app.services.gemini_service.time.sleep"),
    ):
        r429 = client.post("/api/chat", json={"message": "weekend outpass form", "session_id": sid})
    assert r429.status_code == 200
    assert r429.json()["mode"] == "gemini_error_fallback"

    # Timeout fallback
    with (
        patch("app.services.gemini_service.is_gemini_configured", return_value=True),
        patch("app.services.gemini_service.get_client", return_value=SimpleNamespace(interactions=SimpleNamespace(create=lambda **_k: (_ for _ in ()).throw(httpx.ReadTimeout("timed out"))))),
    ):
        r_to = client.post("/api/chat", json={"message": "weekend outpass form", "session_id": sid})
    assert r_to.status_code == 200
    assert r_to.json()["mode"] == "gemini_error_fallback"
    assert "timed out" in r_to.json()["assistant_message"]["content"]

    # User 2 CANNOT access or delete User 1's chat session!
    client.post("/api/auth/logout")
    _register_student(client, student_id="R200202", email="s2@rgukt.test")
    assert client.get(f"/api/sessions/{sid}").status_code == 404
    assert client.delete(f"/api/sessions/{sid}").status_code == 404
    assert client.delete(f"/api/sessions/{sid}/messages").status_code == 404

    # User 1 clears conversation cleanly
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"identifier": "R200201", "password": "StudentPass123!"})
    assert client.delete(f"/api/sessions/{sid}/messages").status_code == 200
    assert client.get(f"/api/sessions/{sid}").json()["messages"] == []
