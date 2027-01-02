"""Prompt 1 tests: Pre-Flight Launch Gate & Per-Inbox Circuit Breaker."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.email_health.circuit_breaker import evaluate_inbox_circuit_breaker, resume_inbox_breaker_manual
from app.email_health.preflight import run_campaign_preflight
from app.models import Campaign, CampaignInbox, CampaignLead, EmailDeliveryEvent, EmailLog, Inbox, Lead, Sequence, User
from app.routers import email_health as email_health_router


@pytest.mark.asyncio
async def test_circuit_breaker_sample_minimum_and_log_only_vs_enforce(monkeypatch):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setenv("CIRCUIT_BREAKER_ENFORCE", "false")
    now = dt.datetime.utcnow()
    async with AsyncSessionLocal() as db:
        u = User(email="cb-u@test.io", username="cbu", role="user", is_active=True)
        db.add(u)
        await db.flush()
        inb = Inbox(owner_id=u.id, email="cb@company.io", provider="gmail", paused=False)
        camp = Campaign(owner_id=u.id, name="CBCamp", status="active")
        lead = Lead(owner_id=u.id, email="l@company.io", name="L", status="active")
        db.add_all([inb, camp, lead])
        await db.flush()

        # 1 bounce in 10 sends = 10%, BUT min_hard_bounces=3 -> MUST NOT trip!
        for _ in range(10):
            db.add(EmailLog(lead_id=lead.id, campaign_id=camp.id, inbox_id=inb.id, sent_at=now))
        db.add(EmailDeliveryEvent(owner_id=u.id, inbox_id=inb.id, event_type="hard_bounce", is_permanent=True, occurred_at=now))
        await db.flush()

        r1 = await evaluate_inbox_circuit_breaker(db, inb, now_utc=now)
        assert r1["should_trip"] is False
        assert inb.paused is False
        assert "gmail.send" in r1["blind_spot_disclosure"]

        # Add 2 more hard bounces (3/10 = 30% >= 2% AND >= 3) in LOG-ONLY mode -> does NOT pause!
        db.add(EmailDeliveryEvent(owner_id=u.id, inbox_id=inb.id, event_type="hard_bounce", is_permanent=True, occurred_at=now))
        db.add(EmailDeliveryEvent(owner_id=u.id, inbox_id=inb.id, event_type="hard_bounce", is_permanent=True, occurred_at=now))
        await db.flush()

        r2 = await evaluate_inbox_circuit_breaker(db, inb, now_utc=now)
        assert r2["should_trip"] is True
        assert r2["mode"] == "log_only"
        assert inb.paused is False

        # Enable enforce -> pauses ONLY this inbox
        monkeypatch.setenv("CIRCUIT_BREAKER_ENFORCE", "true")
        r3 = await evaluate_inbox_circuit_breaker(db, inb, now_utc=now)
        assert r3["tripped_now"] is True
        assert inb.paused is True

        # Manual audit-logged resume
        ev = await resume_inbox_breaker_manual(db, inbox=inb, actor_user_id=u.id, note="Cleaned list")
        assert ev.event_type == "manual_resume"
        assert inb.paused is False

        # 2 limit errors within 60m trips even with 0 bounces
        inb2 = Inbox(owner_id=u.id, email="cb2@company.io", provider="gmail", paused=False)
        db.add(inb2)
        await db.flush()
        for _ in range(2):
            db.add(EmailDeliveryEvent(
                owner_id=u.id, inbox_id=inb2.id, event_type="quota_exceeded",
                error_code="SENDER_LIMIT_EXCEEDED", occurred_at=now - dt.timedelta(minutes=10),
            ))
        await db.flush()
        r_lim = await evaluate_inbox_circuit_breaker(db, inb2, now_utc=now)
        assert r_lim["should_trip"] is True
        assert r_lim["tripped_now"] is True
        assert inb2.paused is True


@pytest.mark.asyncio
async def test_preflight_unknown_dkim_and_tenant_isolation():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        alice = User(email="pf-a@test.io", username="pfa", role="user", is_active=True)
        bob = User(email="pf-b@test.io", username="pfb", role="user", is_active=True)
        db.add_all([alice, bob])
        await db.flush()
        inb = Inbox(owner_id=alice.id, email="sender@example.org", provider="gmail", max_emails_per_day=20, paused=False)
        camp = Campaign(owner_id=alice.id, name="PFCamp", status="draft", sending_days=[0, 1, 2, 3, 4])
        lead = Lead(owner_id=alice.id, email="good@example.org", name="Good", status="active")
        db.add_all([inb, camp, lead])
        await db.flush()
        db.add(CampaignInbox(campaign_id=camp.id, inbox_id=inb.id))
        db.add(CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active"))
        db.add(Sequence(campaign_id=camp.id, position=0, subject="Hi", body="Hello world https://sellgym.in"))
        await db.commit()
        cid = camp.id

        res = await run_campaign_preflight(db, camp, skip_dns=True)
        by_key = {c["key"]: c for c in res["checks"]}
        assert by_key["dkim"]["status"] == "UNKNOWN"
        assert by_key["mx"]["status"] == "UNKNOWN"
        assert res["mode"] == "log_only"
        assert "Estimate only" in res["estimate"]["label"]

    app = FastAPI()
    app.include_router(email_health_router.router)

    async def _ov_bob():
        return bob

    async def _ov_db():
        async with AsyncSessionLocal() as db:
            yield db

    app.dependency_overrides[get_current_user] = _ov_bob
    app.dependency_overrides[get_db] = _ov_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bc:
        assert (await bc.get(f"/api/email-health/campaigns/{cid}/preflight?skip_dns=true")).status_code == 404
