"""Tests for Step 2: Festival & Stay-in-Touch Template Library."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.crm_template_engine import TEMPLATE_CATALOG, render_crm_template
from app.database import get_db
from app.models import Campaign, Sequence, User
from app.routers.crm_templates import router as crm_templates_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(crm_templates_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


def test_render_engine_escapes_html_blocks_bad_urls_and_handles_merge_tags():
    fields = {
        "brand_name": "<script>alert(1)</script> Co",
        "logo_url": "javascript:alert(1)",
        "website_url": "data:text/html,<script>",
        "primary_color": "not-a-color",
        "accent_color": "#10B981",
        "subject": "Happy Diwali, {{name}}",
        "heading": "<b>Cheers</b>",
        "body": "Hi {{name}} at {{company}}\n\n<img src=x onerror=alert(1)>",
        "cta_label": "Open",
        "cta_url": "javascript:evil()",
        "signature_name": "Team",
        "footer_text": "Footer",
    }

    # Merge-tag mode keeps tokens intact
    raw = render_crm_template(fields, sample_mode=False)
    assert "{{name}}" in raw["subject"]
    assert "{{company}}" in raw["html"]
    assert "<script>" not in raw["html"]
    assert "<img " not in raw["html"]
    assert "&lt;img src=x" in raw["html"]
    assert "javascript:" not in raw["html"]
    assert "data:text/html" not in raw["html"]
    assert "#062056" in raw["html"]  # fallback primary color

    # Sample mode replaces tokens with realistic preview values
    sampled = render_crm_template(fields, sample_mode=True)
    assert "{{name}}" not in sampled["subject"]
    assert "Priya Shah" in sampled["subject"]
    assert "Acme Studio" in sampled["html"]


@pytest.mark.asyncio
async def test_template_library_catalog_saved_crud_and_tenant_isolation(session: AsyncSession):
    alice = User(email="alice_tpl@example.com", username="alice_tpl", role="user", is_active=True)
    bob = User(email="bob_tpl@example.com", username="bob_tpl", role="user", is_active=True)
    session.add_all([alice, bob])
    await session.commit()
    await session.refresh(alice)
    await session.refresh(bob)

    alice_app = _make_app(session, alice)
    bob_app = _make_app(session, bob)

    # Full 18-template catalog (5 animated + 3 payment + 5 festivals + 2 milestones + 3 renewals)
    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as a_client:
        res = await a_client.get("/api/crm/template-library")
        assert res.status_code == 200
        data = res.json()
        assert len(data["starters"]) == len(TEMPLATE_CATALOG) == 18
        assert sum(1 for t in data["starters"] if t.get("animated")) >= 5
        assert data["saved"] == []

        # Category filtering
        fest = await a_client.get("/api/crm/template-library?category=Festivals")
        assert fest.status_code == 200
        assert {t["key"] for t in fest.json()["starters"]} >= {"diwali", "christmas", "new_year", "holi", "eid"}

        pay = await a_client.get("/api/crm/template-library?category=Payments")
        assert pay.status_code == 200
        assert {t["key"] for t in pay.json()["starters"]} == {
            "payment_due_reminder",
            "payment_overdue_7d",
            "payment_final_reminder",
        }

        # Render endpoint
        r = await a_client.post(
            "/api/crm/template-library/render",
            json={"fields": {"subject": "Hi {{name}}", "body": "Hello {{company}}"}, "sample_mode": True},
        )
        assert r.status_code == 200
        assert "Priya Shah" in r.json()["subject"]

        # Create saved branded template for Alice
        created = await a_client.post(
            "/api/crm/template-library/saved",
            json={
                "title": "Alice Diwali 2027",
                "category": "Festivals",
                "base_template_key": "diwali",
                "fields": {"brand_name": "Alice CA", "subject": "Diwali wishes, {{name}}", "body": "Best wishes!"},
            },
        )
        assert created.status_code == 201
        tpl_id = created.json()["id"]

    # Bob cannot see, edit, or delete Alice's saved template
    async with AsyncClient(transport=ASGITransport(app=bob_app), base_url="http://test") as b_client:
        bob_list = await b_client.get("/api/crm/template-library")
        assert bob_list.status_code == 200
        assert bob_list.json()["saved"] == []

        bob_put = await b_client.put(
            f"/api/crm/template-library/saved/{tpl_id}",
            json={"title": "Hijacked"},
        )
        assert bob_put.status_code == 404

        bob_del = await b_client.delete(f"/api/crm/template-library/saved/{tpl_id}")
        assert bob_del.status_code == 404

    # Alice updates and deletes her template
    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as a_client:
        upd = await a_client.put(
            f"/api/crm/template-library/saved/{tpl_id}",
            json={"title": "Alice Diwali Updated"},
        )
        assert upd.status_code == 200
        assert upd.json()["title"] == "Alice Diwali Updated"

        deleted = await a_client.delete(f"/api/crm/template-library/saved/{tpl_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True


@pytest.mark.asyncio
async def test_apply_to_campaign_inserts_html_step_and_invalidates_approval(session: AsyncSession):
    alice = User(email="alice_apply@example.com", username="alice_apply", role="user", is_active=True)
    bob = User(email="bob_apply@example.com", username="bob_apply", role="user", is_active=True)
    session.add_all([alice, bob])
    await session.commit()
    await session.refresh(alice)
    await session.refresh(bob)

    camp = Campaign(
        owner_id=alice.id,
        name="Annual Renewals",
        paused=False,
        status="active",
        approval_status="APPROVED",
        config_version=2,
        approved_version=2,
    )
    session.add(camp)
    await session.commit()
    await session.refresh(camp)

    # Bob blocked from Alice's campaign
    bob_app = _make_app(session, bob)
    async with AsyncClient(transport=ASGITransport(app=bob_app), base_url="http://test") as b_client:
        cross = await b_client.post(
            "/api/crm/template-library/apply-to-campaign",
            json={
                "campaign_id": camp.id,
                "fields": {"subject": "Test {{name}}", "body": "Body"},
            },
        )
        assert cross.status_code in (403, 404)

    # Alice applies template -> creates HTML sequence & pauses approved campaign
    alice_app = _make_app(session, alice)
    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as a_client:
        applied = await a_client.post(
            "/api/crm/template-library/apply-to-campaign",
            json={
                "campaign_id": camp.id,
                "wait_days_after_previous": 7,
                "fields": {
                    "brand_name": "Alice Advisory",
                    "subject": "Renewal reminder for {{name}}",
                    "heading": "Renewal Due Soon",
                    "body": "Hi {{name}}, your renewal is due on {{renewal_date}}.",
                },
            },
        )
        assert applied.status_code == 201
        out = applied.json()
        assert out["position"] == 0
        assert out["reapproval_required"] is True

    await session.refresh(camp)
    assert camp.paused is True
    assert camp.approval_status == "PENDING_APPROVAL"
    assert camp.config_version == 3

    seq = (await session.execute(select(Sequence).where(Sequence.id == out["sequence_id"]))).scalar_one()
    assert seq.is_html is True
    assert seq.wait_days_after_previous == 7
    assert "{{name}}" in seq.subject
    assert "{{renewal_date}}" in seq.body


@pytest.mark.asyncio
async def test_6_distinct_layouts_upload_asset_and_admin_marketing_templates(session: AsyncSession):
    from app.admin_marketing_templates import list_admin_marketing_templates, render_admin_marketing_html
    from app.routers.crm_templates import public_router

    # 1. All 6 layouts produce distinct HTML signatures
    layouts = ["banner_hero", "split_card", "festive_ornament", "invoice_receipt", "executive_letter", "minimal_reply"]
    rendered = {
        lay: render_crm_template({"layout_style": lay, "subject": "Hi", "heading": "H", "body": "B"}, sample_mode=True)["html"]
        for lay in layouts
    }
    assert len(set(rendered.values())) == 6
    assert "border:1px dashed" in rendered["festive_ornament"]
    assert "Invoice" in rendered["invoice_receipt"]
    assert "border-left:6px solid" in rendered["split_card"]

    # 2. All 8 admin marketing templates render cleanly with visible opt-out note
    admin_tpls = list_admin_marketing_templates()
    assert len(admin_tpls) == 8
    for t in admin_tpls:
        out = render_admin_marketing_html(t["id"], sample_mode=True)
        assert "unsubscribe" in out["html"].lower(), f"Missing opt-out in {t['id']}"

    # 3. Upload asset endpoint validates image bytes & serves publicly via token
    alice = User(email="alice_img@example.com", username="alice_img", role="user", is_active=True)
    session.add(alice)
    await session.commit()
    await session.refresh(alice)

    app = _make_app(session, alice)
    app.include_router(public_router)

    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://app.sellgym.in") as client:
        bad = await client.post(
            "/api/crm/template-library/upload-asset",
            files={"file": ("evil.txt", b"not an image", "text/plain")},
        )
        assert bad.status_code == 400

        ok = await client.post(
            "/api/crm/template-library/upload-asset",
            files={"file": ("logo.png", png_bytes, "image/png")},
        )
        assert ok.status_code == 201
        data = ok.json()
        assert data["url"].startswith("https://app.sellgym.in/api/crm/template-library/assets/")

        served = await client.get(f"/api/crm/template-library/assets/{data['token']}")
        assert served.status_code == 200
        assert served.headers["content-type"] == "image/png"
        assert served.content == png_bytes
