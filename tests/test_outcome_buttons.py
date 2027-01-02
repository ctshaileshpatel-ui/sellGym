"""Prompt 2 tests: One-Click Outcome Buttons (scanner-safe, idempotent, unsubscribe wins, tenant-isolated)."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import Campaign, CampaignLead, Inbox, Lead, OutcomeEvent, OutcomeToken, OwnerFollowUpTask, QueueSlot, User
from app.outcomes import create_outcome_tokens_for_send, render_outcome_buttons_block
from app.routers import outcomes as outcomes_router


def _make_app(user: User | None = None) -> FastAPI:
    app = FastAPI()
    app.include_router(outcomes_router.public_router)
    app.include_router(outcomes_router.router)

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
async def test_outcome_buttons_security_lifecycle_and_tenant_isolation():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        alice = User(email="out-alice@test.io", username="outalice", role="user", is_active=True)
        bob = User(email="out-bob@test.io", username="outbob", role="user", is_active=True)
        db.add_all([alice, bob])
        await db.flush()
        inb = Inbox(owner_id=alice.id, email="s@out.io", provider="gmail")
        camp = Campaign(owner_id=alice.id, name="OutCamp", status="active")
        lead = Lead(owner_id=alice.id, email="client@out.io", name="Client Secret", status="active", timezone="Asia/Kolkata")
        unsub_lead = Lead(owner_id=alice.id, email="no@out.io", name="No Contact", status="unsubscribed")
        db.add_all([inb, camp, lead, unsub_lead])
        await db.flush()
        cl = CampaignLead(campaign_id=camp.id, lead_id=lead.id, enrollment_status="active")
        db.add(cl)
        await db.flush()
        db.add(QueueSlot(campaign_lead_id=cl.id, inbox_id=inb.id, sequence_index=1, scheduled_date=dt.datetime.utcnow(), position_in_day=1, status="scheduled"))

        btns = await create_outcome_tokens_for_send(
            db, owner_id=alice.id, lead_id=lead.id, campaign_id=camp.id,
            email_log_id=None, action_set="payment", base_url="https://app.sellgym.in",
        )
        unsub_btns = await create_outcome_tokens_for_send(
            db, owner_id=alice.id, lead_id=unsub_lead.id, campaign_id=camp.id,
            email_log_id=None, action_set="payment", base_url="https://app.sellgym.in",
        )
        expired_btns = await create_outcome_tokens_for_send(
            db, owner_id=alice.id, lead_id=lead.id, campaign_id=camp.id,
            email_log_id=None, action_set="sales", base_url="https://app.sellgym.in", ttl_days=1,
        )
        # Force expiry on expired token
        exp_tok_raw = expired_btns[0]["url"].split("/a/")[1]
        from app.outcomes import hash_outcome_token
        exp_row = (await db.execute(select(OutcomeToken).where(OutcomeToken.token_hash == hash_outcome_token(exp_tok_raw)))).scalar_one()
        exp_row.expires_at = dt.datetime.utcnow() - dt.timedelta(days=2)
        await db.commit()
        alice_id, cl_id, lead_id = alice.id, cl.id, lead.id

    # Plain-text & HTML rendering checks
    txt_block = render_outcome_buttons_block(btns, is_html=False)
    html_block = render_outcome_buttons_block(btns, is_html=True)
    assert "https://app.sellgym.in/a/" in txt_block
    assert "QUICK 1-CLICK RESPONSE" in html_block

    paid_tok = btns[0]["url"].split("/a/")[1]       # reported_paid
    snooze_tok = btns[1]["url"].split("/a/")[1]     # pay_next_week
    unsub_tok = unsub_btns[0]["url"].split("/a/")[1]

    pub_app = _make_app()
    async with AsyncClient(transport=ASGITransport(app=pub_app), base_url="http://test") as ac:
        # 1. Scanner GET changes NOTHING and leaks ZERO PII
        r_get = await ac.get(f"/a/{paid_tok}")
        assert r_get.status_code == 200
        assert "viewport" in r_get.text
        assert "Client Secret" not in r_get.text
        assert "client@out.io" not in r_get.text
        assert "out-alice@test.io" not in r_get.text

        # 2. Tampered & expired tokens rejected
        assert (await ac.get("/a/tampered-token-xyz")).status_code == 404
        assert (await ac.post("/a/tampered-token-xyz")).status_code == 404
        assert (await ac.post(f"/a/{exp_tok_raw}")).status_code == 410

        # 3. Unsubscribe ALWAYS wins
        assert (await ac.post(f"/a/{unsub_tok}")).status_code == 409

        # 4. Double POST creates ONE event & cancels queued slots
        r_p1 = await ac.post(f"/a/{paid_tok}")
        r_p2 = await ac.post(f"/a/{paid_tok}")
        assert r_p1.status_code == 200
        assert r_p2.status_code == 200

        # 5. Snooze creates DRAFT follow-up task with timezone
        r_sn = await ac.post(f"/a/{snooze_tok}")
        assert r_sn.status_code == 200

    async with AsyncSessionLocal() as db:
        evs = (await db.execute(select(OutcomeEvent).where(OutcomeEvent.owner_id == alice_id))).scalars().all()
        assert len(evs) == 2
        paid_ev = next(e for e in evs if e.action_key == "reported_paid")
        assert paid_ev.verification_state == "reported"  # Never verified revenue automatically!
        paid_ev_id = paid_ev.id
        # Queued slots cancelled
        assert (await db.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id == cl_id))).scalars().all() == []
        # Raw tokens NEVER stored in DB
        stored_hashes = [t.token_hash for t in (await db.execute(select(OutcomeToken))).scalars().all()]
        assert paid_tok not in stored_hashes
        # Draft task created with IST timezone
        tasks = (await db.execute(select(OwnerFollowUpTask).where(OwnerFollowUpTask.owner_id == alice_id))).scalars().all()
        assert len(tasks) == 1
        assert tasks[0].status == "draft"
        assert tasks[0].timezone == "Asia/Kolkata"

    # Tenant isolation: Bob sees zero of Alice's outcomes and gets 404 reviewing Alice's event
    async with AsyncClient(transport=ASGITransport(app=_make_app(bob)), base_url="http://test") as bc:
        rb = await bc.get("/api/outcomes/summary")
        assert rb.status_code == 200
        assert rb.json()["payment_verification"]["reported_paid_pending"] == 0
        assert (await bc.post(f"/api/outcomes/events/{paid_ev_id}/review", json={"decision": "confirmed"})).status_code == 404

    # Alice confirms reported_paid -> moves from pending to confirmed
    async with AsyncClient(transport=ASGITransport(app=_make_app(alice)), base_url="http://test") as ac:
        rc = await ac.post(f"/api/outcomes/events/{paid_ev_id}/review", json={"decision": "confirmed"})
        assert rc.status_code == 200
        rs = await ac.get("/api/outcomes/summary")
        assert rs.json()["payment_verification"]["reported_paid_pending"] == 0
        assert rs.json()["payment_verification"]["confirmed_paid"] == 1
