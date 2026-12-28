"""One-time secure CLI script to create or update the initial ADMIN account.

Usage (PowerShell):
    # Option A: Interactive masked prompt (recommended)
    python -m app.create_admin

    # Option B: Environment variables (good for automated setup/Render shell)
    $env:ADMIN_EMAIL="admin@example.edu"
    $env:ADMIN_USERNAME="admin"
    $env:ADMIN_PASSWORD="YourStrongPassword123!"
    python -m app.create_admin

Never hardcode admin passwords inside source code or commit them to GitHub.
"""

from __future__ import annotations

import getpass
import os
import sys

from app.database import SessionLocal, init_db
from app.models import ROLE_ADMIN, User
from app.services.auth_service import hash_password, log_activity


def main() -> int:
    init_db()

    email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    username = os.getenv("ADMIN_USERNAME", "").strip().lower()
    full_name = os.getenv("ADMIN_FULL_NAME", "RGUKT Administrator").strip() or "RGUKT Administrator"
    password = os.getenv("ADMIN_PASSWORD", "")

    if not email:
        email = input("Admin email: ").strip().lower()
    if not username:
        username = input("Admin username (e.g., admin): ").strip().lower()
    if not password:
        password = getpass.getpass("Admin password (min 8 chars): ")
        confirm = getpass.getpass("Confirm admin password: ")
        if password != confirm:
            print("Error: Passwords do not match.", file=sys.stderr)
            return 1

    if not email or "@" not in email:
        print("Error: A valid admin email is required.", file=sys.stderr)
        return 1
    if not username or len(username) < 3:
        print("Error: Admin username must be at least 3 characters.", file=sys.stderr)
        return 1
    if len(password) < 8:
        print("Error: Admin password must be at least 8 characters.", file=sys.stderr)
        return 1

    db = SessionLocal()
    try:
        existing = db.query(User).filter(
            (User.email == email) | (User.username == username)
        ).first()

        if existing:
            existing.full_name = full_name
            existing.email = email
            existing.username = username
            existing.role = ROLE_ADMIN
            existing.is_active = True
            existing.password_hash = hash_password(password)
            db.commit()
            db.refresh(existing)
            log_activity(db, existing.id, "admin_updated", f"Updated admin account: {username}")
            print(f"Updated existing ADMIN account: {existing.username} ({existing.email})")
        else:
            admin_user = User(
                full_name=full_name,
                username=username,
                email=email,
                student_id=None,
                password_hash=hash_password(password),
                role=ROLE_ADMIN,
                is_active=True,
            )
            db.add(admin_user)
            db.commit()
            db.refresh(admin_user)
            log_activity(db, admin_user.id, "admin_created", f"Created initial admin account: {username}")
            print(f"Created ADMIN account successfully: {admin_user.username} ({admin_user.email})")
    finally:
        db.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
