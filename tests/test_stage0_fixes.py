"""Stage 0 regression tests: global unsubscribe, scanner-safe GET /u, and campaign delete FK fix."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailClick,
    EmailLog,
    EmailOpen,
    Inbox,
    Lead,
    LeadReply,
    LeadUnsubscribeToken,
    QueueSlot,
    Sequence,
    SequenceVariant,
    User,
)
from app.routers import campaigns as campaigns_router
from app.routers import tracking as tracking_router
from app.tracking_events import process_unsubscribe


@pytest.mark.asyncio
async def test_global_unsubscribe_and_scanner_safe_get():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        u = User(email="unsub-owner@test.io", username="unsubowner", role="user", is_active=True)
        db.add(u)
        await db.flush()
        inb = Inbox(owner_id=u.id, email="s@unsub.io", provider="gmail")
        c1 = Campaign(owner_id=u.id, name="C1", status="active")
        c2 = Campaign(owner_id=u.id, name="C2", status="active")
        lead = Lead(owner_id=u.id, email="victim@example.org", name="V", status="active")
        db.add_all([inb, c1, c2, lead])
        await db.flush()
        cl1 = CampaignLead(campaign_id=c1.id, lead_id=lead.id, enrollment_status="active")
        cl2 = CampaignLead(campaign_id=c2.id, lead_id=lead.id, enrollment_status="active")
        db.add_all([cl1, cl2])
        await db.flush()
        db.add_all([
            QueueSlot(campaign_lead_id=cl1.id, inbox_id=inb.id, sequence_index=0, scheduled_date=dt.datetime.utcnow(), position_in_day=1, status="scheduled"),
            QueueSlot(campaign_lead_id=cl2.id, inbox_id=inb.id, sequence_index=0, scheduled_date=dt.datetime.utcnow(), position_in_day=2, status="scheduled"),
            LeadUnsubscribeToken(token="tok-global-unsub-test-1234", lead_id=lead.id, campaign_id=c1.id),
        ])
        await db.commit()
        lead_id, cl1_id, cl2_id = lead.id, cl1.id, cl2.id

    app = FastAPI()
    app.include_router(tracking_router.router)

    async def _ov_db():
        async with AsyncSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = _ov_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Scanner GET MUST NOT unsubscribe
        r_get = await ac.get("/u/tok-global-unsub-test-1234")
        assert r_get.status_code == 200
        assert "Confirm unsubscribe" in r_get.text

    async with AsyncSessionLocal() as db:
        assert (await db.get(Lead, lead_id)).status == "active"

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Explicit / RFC 8058 POST unsubscribes globally across BOTH campaigns
        r_post = await ac.post("/u/tok-global-unsub-test-1234")
        assert r_post.status_code == 200

    async with AsyncSessionLocal() as db:
        assert (await db.get(Lead, lead_id)).status == "unsubscribed"
        assert (await db.get(CampaignLead, cl1_id)).enrollment_status == "unsubscribed"
        assert (await db.get(CampaignLead, cl2_id)).enrollment_status == "unsubscribed"
        rem = (await db.execute(select(QueueSlot).where(QueueSlot.campaign_lead_id.in_([cl1_id, cl2_id])))).scalars().all()
        assert rem == []


@pytest.mark.asyncio
async def test_delete_campaign_with_full_history_and_suppressed_lead():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as db:
        u = User(email="del-owner@test.io", username="delowner", role="user", is_active=True)
        other = User(email="del-other@test.io", username="delother", role="user", is_active=True)
        db.add_all([u, other])
        await db.flush()
        inb = Inbox(owner_id=u.id, email="s@del.io", provider="gmail")
        camp = Campaign(owner_id=u.id, name="DelMe", status="paused")
        active_lead = Lead(owner_id=u.id, email="a@del.io", name="A", status="active")
        unsub_lead = Lead(owner_id=u.id, email="u@del.io", name="U", status="unsubscribed")
        db.add_all([inb, camp, active_lead, unsub_lead])
        await db.flush()
        seq = Sequence(campaign_id=camp.id, position=0, subject="Hi", body="Body")
        db.add(seq)
        db.add(CampaignInbox(campaign_id=camp.id, inbox_id=inb.id))
        cl_a = CampaignLead(campaign_id=camp.id, lead_id=active_lead.id, enrollment_status="active")
        cl_u = CampaignLead(campaign_id=camp.id, lead_id=unsub_lead.id, enrollment_status="unsubscribed")
        db.add_all([cl_a, cl_u])
        await db.flush()
        db.add(SequenceVariant(sequence_id=seq.id, label="B", subject="Hi B", body="Body B"))
        el = EmailLog(lead_id=active_lead.id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, subject="Hi")
        db.add(el)
        await db.flush()
        db.add(EmailOpen(email_log_id=el.id))
        db.add(EmailClick(email_log_id=el.id, ip_address="127.0.0.1"))
        db.add(LeadReply(lead_id=active_lead.id, campaign_id=camp.id, classification="HUMAN_REPLY"))
        db.add(QueueSlot(campaign_lead_id=cl_a.id, inbox_id=inb.id, sequence_index=1, scheduled_date=dt.datetime.utcnow(), position_in_day=1, status="scheduled"))
        db.add(LeadUnsubscribeToken(token="tok-del-camp-1", lead_id=active_lead.id, campaign_id=camp.id))
        await db.commit()
        cid, owner_id, unsub_id, active_id = camp.id, u.id, unsub_lead.id, active_lead.id

    def _app_for(user_obj: User):
        app = FastAPI()
        app.include_router(campaigns_router.router)

        async def _ov_u():
            return user_obj

        async def _ov_db():
            async with AsyncSessionLocal() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_current_user] = _ov_u
        app.dependency_overrides[get_db] = _ov_db
        return app

    # Tenant isolation: Bob gets 404 trying to delete Alice's campaign
    async with AsyncClient(transport=ASGITransport(app=_app_for(other)), base_url="http://test") as bc:
        assert (await bc.delete(f"/api/campaigns/{cid}")).status_code == 404

    # Alice deletes campaign cleanly with zero FK errors
    async with AsyncClient(transport=ASGITransport(app=_app_for(u)), base_url="http://test") as ac:
        res = await ac.delete(f"/api/campaigns/{cid}")
        assert res.status_code == 200
        assert res.json()["ok"] is True

    async with AsyncSessionLocal() as db:
        assert await db.get(Campaign, cid) is None
        assert await db.get(Lead, active_id) is None
        # Suppressed contact MUST be preserved!
        preserved = await db.get(Lead, unsub_id)
        assert preserved is not None
        assert preserved.status == "unsubscribed"
