"""Prompt 4 tests: Per-tenant HMAC Inbound Event Triggers (replay, idempotency, out-of-order)."""
from __future__ import annotations

import datetime as dt
import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import Campaign, CampaignLead, InboundTriggerEvent, Inbox, Lead, OwnerFollowUpTask, QueueSlot, User
from app.routers import event_triggers as trig_router
from app.routers.event_triggers import compute_trigger_signature


def _make_app(user: User | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(trig_router.public_router)
    app.include_router(trig_router.router)

    async def _ov_db():
        async with AsyncSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = _ov_db
    if user is not None:
        async def _ov_u():
            return user
        app.dependency_overrides[get_current_user] = _ov_u
    return app


@pytest.mark.asyncio
async def test_event_triggers_hmac_replay_idempotency_and_out_of_order(monkeypatch):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setenv("EVENT_TRIGGERS_ENABLED", "true")

    async with AsyncSessionLocal() as db:
        alice = User(email="trig-a@test.io", username="triga", role="user", is_active=True)
        bob = User(email="trig-b@test.io", username="trigb", role="user", is_active=True)
        db.add_all([alice, bob])
        await db.flush()
        inb = Inbox(owner_id=alice.id, email="s@trig.io", provider="gmail")
        camp = Campaign(owner_id=alice.id, name="InvCamp", status="active")
        lead = Lead(owner_id=alice.id, email="buyer@trig.io", name="Buyer", status="active")
        db.add_all([inb, camp, lead])
        await db.flush()
        cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
        db.add(cl)
        await db.flush()
        db.add(QueueSlot(campaign_lead_id=cl.id, inbox_id=inb.id, sequence_index=0, scheduled_date=dt.datetime.utcnow(), position_in_day=1, status="scheduled"))
        await db.commit()
        alice_id, camp_id, cl_id = alice.id, camp.id, cl.id

    # Alice generates per-tenant secret
    async with AsyncClient(transport=ASGITransport(app=_make_app(alice)), base_url="http://test") as ac:
        r_sec = await ac.post("/api/triggers/secret/rotate")
        assert r_sec.status_code == 200
        secret = r_sec.json()["secret"]

    now_ts = str(int(dt.datetime.utcnow().timestamp()))
    pub = _make_app()
    async with AsyncClient(transport=ASGITransport(app=pub), base_url="http://test") as pc:
        paid_body = json.dumps({
            "event_id": "evt-paid-1",
            "event_type": "payment.succeeded",
            "invoice_ref": "INV-900",
            "contact_email": "buyer@trig.io",
            "campaign_id": camp_id,
        }).encode("utf-8")

        # 1. Bad signature rejected
        r_bad = await pc.post(
            "/api/triggers/inbound",
            content=paid_body,
            headers={"X-SellGym-Tenant": str(alice_id), "X-SellGym-Timestamp": now_ts, "X-SellGym-Signature": "sha256=bad", "Content-Type": "application/json"},
        )
        assert r_bad.status_code == 401

        # 2. Stale timestamp rejected (replay protection)
        stale_ts = str(int(dt.datetime.utcnow().timestamp()) - 900)
        r_stale = await pc.post(
            "/api/triggers/inbound",
            content=paid_body,
            headers={"X-SellGym-Tenant": str(alice_id), "X-SellGym-Timestamp": stale_ts, "X-SellGym-Signature": compute_trigger_signature(secret, stale_ts, paid_body), "Content-Type": "application/json"},
        )
        assert r_stale.status_code == 400

        # 3. Valid payment.succeeded stops invoice sequence & records event
        sig_paid = compute_trigger_signature(secret, now_ts, paid_body)
        r_ok = await pc.post(
            "/api/triggers/inbound",
            content=paid_body,
            headers={"X-SellGym-Tenant": str(alice_id), "X-SellGym-Timestamp": now_ts, "X-SellGym-Signature": sig_paid, "Content-Type": "application/json"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "processed"

        # 4. Duplicate event_id is harmless
        r_dup = await pc.post(
            "/api/triggers/inbound",
            content=paid_body,
            headers={"X-SellGym-Tenant": str(alice_id), "X-SellGym-Timestamp": now_ts, "X-SellGym-Signature": sig_paid, "Content-Type": "application/json"},
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicate"] is True

        # 5. Out-of-order late invoice.overdue for INV-900 MUST be ignored!
        overdue_body = json.dumps({
            "event_id": "evt-over-1",
            "event_type": "invoice.overdue",
            "invoice_ref": "INV-900",
            "contact_email": "buyer@trig.io",
            "campaign_id": camp_id,
        }).encode("utf-8")
        r_late = await pc.post(
            "/api/triggers/inbound",
            content=overdue_body,
            headers={"X-SellGym-Tenant": str(alice_id), "X-SellGym-Timestamp": now_ts, "X-SellGym-Signature": compute_trigger_signature(secret, now_ts, overdue_body), "Content-Type": "application/json"},
        )
        assert r_late.status_code == 200
        assert r_late.json()["status"] == "ignored_already_paid"

        # 6. Fresh invoice INV-901 overdue creates DRAFT approval task (never auto-sends)
        new_inv_body = json.dumps({
            "event_id": "evt-over-2",
            "event_type": "invoice.overdue",
            "invoice_ref": "INV-901",
            "contact_email": "buyer@trig.io",
            "campaign_id": camp_id,
            "amount_display": "$1,200",
        }).encode("utf-8")
        r_new = await pc.post(
            "/api/triggers/inbound",
            content=new_inv_body,
            headers={"X-SellGym-Tenant": str(alice_id), "X-SellGym-Timestamp": now_ts, "X-SellGym-Signature": compute_trigger_signature(secret, now_ts, new_inv_body), "Content-Type": "application/json"},
        )
        assert r_new.status_code == 200
        assert r_new.json()["status"] == "processed"

    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl_id))).scalars().all() == []
        tasks = (await db.execute(select(OwnerFollowUpTask).where(OwnerFollowUpTask.owner_id == alice_id))).scalars().all()
        assert len(tasks) == 1
        assert tasks[0].status == "draft"
        assert tasks[0].invoice_ref == "INV-901"

    # Tenant isolation: Bob sees zero of Alice's trigger logs
    async with AsyncClient(transport=ASGITransport(app=_make_app(bob)), base_url="http://test") as bc:
        rb = await bc.get("/api/triggers/config")
        assert rb.status_code == 200
        assert rb.json()["events"] == []
        assert rb.json()["has_secret"] is False
