"""Tests for the all-in-one Contact, Support & Feedback API."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import SupportSubmission, User
from app.routers import support as support_router


def _build_app(user_obj: User | None = None):
    app = FastAPI()
    app.include_router(support_router.public_router)
    app.include_router(support_router.admin_router)

    async def _ov_db():
        async with AsyncSessionLocal() as db:
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise

    app.dependency_overrides[get_db] = _ov_db
    if user_obj is not None:
        async def _ov_u():
            return user_obj
        app.dependency_overrides[get_current_user] = _ov_u
    return app


@pytest.mark.asyncio
async def test_support_submission_saves_emails_and_enforces_admin_access():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    sent_calls = []

    def _fake_send(**kwargs):
        sent_calls.append(kwargs)
        return True

    # 1. Valid submission -> saved + emailed to sellgym.support@gmail.com with Reply-To
    with patch.object(support_router, "send_smtp_html_email_sync", side_effect=_fake_send):
        async with AsyncClient(transport=ASGITransport(app=_build_app()), base_url="http://test") as ac:
            res = await ac.post(
                "/api/public/support",
                json={
                    "category": "feedback",
                    "name": "Priya Patel",
                    "email": "priya@example.com",
                    "company": "Acme Corp",
                    "subject": "Please add dark theme option",
                    "message": "Loving sellGym! A toggle for compact table spacing would help us review leads faster.",
                    "rating": 5,
                    "improve_areas": ["Onboarding & UX", "InvalidInjectedTag"],
                    "priority": "normal",
                    "source": "marketing",
                },
            )
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True
            assert data["reference_code"].startswith("SG-")
            assert data["email_delivered"] is True
            ref = data["reference_code"]

            # 2. Honeypot bot silently dropped (no email sent)
            bot = await ac.post(
                "/api/public/support",
                json={
                    "category": "contact",
                    "name": "Spam Bot",
                    "email": "bot@spam.example",
                    "subject": "Buy links now",
                    "message": "Automated spam payload attempting to trigger email send.",
                    "website": "https://spam.example",
                },
            )
            assert bot.status_code == 200
            assert len(sent_calls) == 1

            # 3. Invalid email rejected cleanly
            bad = await ac.post(
                "/api/public/support",
                json={
                    "category": "support",
                    "name": "Bad Email",
                    "email": "not-an-email",
                    "subject": "Help me",
                    "message": "This should fail Pydantic email validation.",
                },
            )
            assert bad.status_code == 422

    assert sent_calls[0]["to_email"] == "sellgym.support@gmail.com"
    assert sent_calls[0]["reply_to"] == "priya@example.com"
    assert ref in sent_calls[0]["subject"]
    assert "Onboarding &amp; UX" in sent_calls[0]["html_body"]
    assert "InvalidInjectedTag" not in sent_calls[0]["html_body"]

    # 4. Graceful save-only fallback when email transport fails
    with patch.object(support_router, "send_smtp_html_email_sync", return_value=False):
        async with AsyncClient(transport=ASGITransport(app=_build_app()), base_url="http://test") as ac:
            fb = await ac.post(
                "/api/public/support",
                json={
                    "category": "bug",
                    "name": "Alex Doe",
                    "email": "alex@example.com",
                    "subject": "CSV preview stuck",
                    "message": "When uploading a 2,000 row CSV the spinner stays visible briefly.",
                },
            )
            assert fb.status_code == 200
            assert fb.json()["email_delivered"] is False

    # 5. Admin-only list guard
    async with AsyncSessionLocal() as db:
        regular = User(email="sup-reg@test.io", username="supreg", role="user", is_active=True)
        admin = User(email="sup-admin@test.io", username="supadmin", role="admin", is_active=True, is_admin=True)
        db.add_all([regular, admin])
        await db.commit()
        await db.refresh(regular)
        await db.refresh(admin)

        saved_count = len((await db.execute(select(SupportSubmission))).scalars().all())
        assert saved_count >= 2

    async with AsyncClient(transport=ASGITransport(app=_build_app(regular)), base_url="http://test") as rc:
        assert (await rc.get("/api/admin/support/submissions")).status_code == 403

    async with AsyncClient(transport=ASGITransport(app=_build_app(admin)), base_url="http://test") as ac:
        ok = await ac.get("/api/admin/support/submissions")
        assert ok.status_code == 200
        assert ok.json()["total"] >= 2
