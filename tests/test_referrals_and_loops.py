"""Tests covering all 6 sellGym word-of-mouth growth loops."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import Campaign, EmailLog, Lead, LeadReply, User
from app.routers import referrals as ref_router
from app.unsubscribe_footer import ensure_visible_unsubscribe_footer


def _build_app(user_obj: User | None = None):
    app = FastAPI()
    app.include_router(ref_router.public_router)
    app.include_router(ref_router.router)
    app.include_router(ref_router.admin_router)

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


def test_powered_by_footer_html_and_plain_text():
    html = ensure_visible_unsubscribe_footer(
        "<html><body><p>Hello</p></body></html>",
        "https://app.sellgym.in/u/tok123456",
        is_html=True,
        powered_by_url="https://www.sellgym.in/?ref=SG-TEST1",
    )
    assert "Unsubscribe" in html
    assert "Sent safely with" in html
    assert "https://www.sellgym.in/?ref=SG-TEST1" in html

    txt = ensure_visible_unsubscribe_footer(
        "Hi there",
        "https://app.sellgym.in/u/tok123456",
        is_html=False,
        powered_by_url="https://www.sellgym.in/?ref=SG-TEST1",
    )
    assert "Unsubscribe: https://app.sellgym.in/u/tok123456" in txt
    assert "Sent safely with sellGym: https://www.sellgym.in/?ref=SG-TEST1" in txt


@pytest.mark.asyncio
async def test_referrals_partners_shared_reports_and_tenant_isolation():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        alice = User(email="ref-alice@test.io", username="refalice", role="user", is_active=True)
        bob = User(email="ref-bob@test.io", username="refbob", role="user", is_active=True)
        admin = User(email="ref-admin@test.io", username="refadmin", role="admin", is_active=True, is_admin=True)
        db.add_all([alice, bob, admin])
        await db.flush()
        camp = Campaign(owner_id=alice.id, name="Agency Outreach", status="paused")
        lead = Lead(owner_id=alice.id, email="secret-client@private.org", name="Secret Client", status="active")
        db.add_all([camp, lead])
        await db.flush()
        db.add(EmailLog(lead_id=lead.id, campaign_id=camp.id, sequence_index=0, subject="Hi"))
        db.add(LeadReply(lead_id=lead.id, campaign_id=camp.id, classification="HUMAN_REPLY"))
        db.add(LeadReply(lead_id=lead.id, campaign_id=camp.id, classification="OUT_OF_OFFICE"))
        await db.commit()
        cid = camp.id

    # 1. Alice gets auto-provisioned code & toggles footer + PayPal payout email
    async with AsyncClient(transport=ASGITransport(app=_build_app(alice)), base_url="http://test") as ac:
        me = (await ac.get("/api/referrals/me")).json()
        code = me["code"]
        assert code.startswith("SG-")
        assert me["show_powered_by"] is True
        assert me["win_moment"]["total_sent"] == 1
        assert me["win_moment"]["genuine_human_replies"] == 1

        # Self-referral blocked
        assert (await ac.post("/api/referrals/claim", json={"code": code})).status_code == 400

        # Settings toggle
        upd = await ac.patch("/api/referrals/settings", json={"show_powered_by": False, "paypal_payout_email": "alice.pp@test.io"})
        assert upd.status_code == 200
        assert upd.json()["show_powered_by"] is False

        # Create zero-PII shared report
        rep = await ac.post(f"/api/referrals/campaigns/{cid}/share-report", json={})
        assert rep.status_code == 200
        rep_id = rep.json()["id"]
        rep_token = rep.json()["token"]

    # 2. Bob cannot claim share report on Alice's campaign (404) & can claim Alice's referral code once
    async with AsyncClient(transport=ASGITransport(app=_build_app(bob)), base_url="http://test") as bc:
        assert (await bc.post(f"/api/referrals/campaigns/{cid}/share-report", json={})).status_code == 404
        assert (await bc.delete(f"/api/referrals/share-reports/{rep_id}")).status_code == 404
        c1 = await bc.post("/api/referrals/claim", json={"code": code})
        assert c1.status_code == 200 and c1.json()["attributed"] is True
        c2 = await bc.post("/api/referrals/claim", json={"code": code})
        assert c2.status_code == 200 and c2.json()["already_attributed"] is True

    # 3. Public read-only report exposes aggregate counts ONLY — ZERO lead PII!
    async with AsyncClient(transport=ASGITransport(app=_build_app()), base_url="http://test") as pc:
        pub = await pc.get(f"/api/public/reports/{rep_token}")
        assert pub.status_code == 200
        txt = pub.text
        assert "secret-client@private.org" not in txt
        assert "Secret Client" not in txt
        body = pub.json()
        assert body["metrics"]["emails_sent"] == 1
        assert body["metrics"]["genuine_human_replies"] == 1
        assert body["metrics"]["automated_noise_filtered"] == 1
        assert body["attribution"]["label"] == "Deliverability report by sellGym"

    # 4. Admin grants +30d reward (regular user gets 403) & promotes partner
    async with AsyncClient(transport=ASGITransport(app=_build_app(alice)), base_url="http://test") as ac:
        assert (await ac.get("/api/admin/referrals/overview")).status_code == 403

    async with AsyncClient(transport=ASGITransport(app=_build_app(admin)), base_url="http://test") as adc:
        ov = (await adc.get("/api/admin/referrals/overview")).json()
        assert ov["total_events"] >= 1
        ev_id = ov["events"][0]["id"]
        g1 = await adc.post(f"/api/admin/referrals/{ev_id}/grant-reward")
        assert g1.status_code == 200 and "new_period_end" in g1.json()
        g2 = await adc.post(f"/api/admin/referrals/{ev_id}/grant-reward")
        assert g2.status_code == 200 and g2.json()["already_rewarded"] is True

        p_res = await adc.post(f"/api/admin/referrals/partners/{alice.id}", json={"is_partner": True, "commission_pct": 20})
        assert p_res.status_code == 200 and p_res.json()["is_partner"] is True

    # 5. Revoke shared report -> public URL returns 404
    async with AsyncClient(transport=ASGITransport(app=_build_app(alice)), base_url="http://test") as ac:
        assert (await ac.delete(f"/api/referrals/share-reports/{rep_id}")).status_code == 200
    async with AsyncClient(transport=ASGITransport(app=_build_app()), base_url="http://test") as pc:
        assert (await pc.get(f"/api/public/reports/{rep_token}")).status_code == 404
