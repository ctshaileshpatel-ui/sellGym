"""Regression tests for open-rate (>100% IP bug) and human-only reply analytics."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import (
    Campaign,
    CampaignLead,
    EmailLog,
    EmailOpen,
    Inbox,
    Lead,
    LeadReply,
    User,
)
from app.routers.analytics import router as analytics_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(analytics_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


@pytest.mark.asyncio
async def test_unique_opens_counts_email_logs_not_ips_and_excludes_proxies(session: AsyncSession):
    u = User(email="a@test.co", username="auser", role="user", is_active=True)
    session.add(u)
    await session.flush()

    camp = Campaign(owner_id=u.id, name="Open Test", paused=False, status="active", approval_status="APPROVED", approved_version=1, config_version=1)
    inb = Inbox(owner_id=u.id, email="s@test.co", provider="gmail")
    l1 = Lead(owner_id=u.id, email="p1@acme.com")
    l2 = Lead(owner_id=u.id, email="p2@acme.com")
    session.add_all([camp, inb, l1, l2])
    await session.flush()

    today = dt.datetime(2026, 12, 29, 10, 0, 0)
    log1 = EmailLog(lead_id=l1.id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, sent_at=today, opened=True)
    log2 = EmailLog(lead_id=l2.id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, sent_at=today, opened=True)
    session.add_all([log1, log2])
    await session.flush()

    # Recipient 1 opens from 4 DIFFERENT IP addresses (previously counted as 4 unique opens = 200%!)
    for i in range(4):
        session.add(EmailOpen(email_log_id=log1.id, ip_address=f"10.0.0.{i+1}", opened_at=today + dt.timedelta(minutes=i + 1), classification="HUMAN_LIKELY", is_unique=(i == 0)))
    # Recipient 2 only triggered an automated/proxy prefetch
    session.add(EmailOpen(email_log_id=log2.id, ip_address="192.0.2.99", opened_at=today + dt.timedelta(seconds=1), classification="AUTOMATED_OR_PROXY", is_unique=True))
    await session.commit()

    app = _make_app(session, u)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_sum = await client.get("/api/analytics/summary?start_date=2026-12-29&end_date=2026-12-29")
        assert r_sum.status_code == 200
        row = r_sum.json()[0]
        assert row["sent"] == 2
        assert row["total_opens"] == 5
        # Only log1 had a non-proxy open -> 1 unique open (50%, NEVER 200% or 250%!)
        assert row["unique_opens"] == 1
        assert row["automated_opens"] == 1

        r_lb = await client.get("/api/analytics/campaigns?start_date=2026-12-29&end_date=2026-12-29")
        assert r_lb.status_code == 200
        item = r_lb.json()["items"][0]
        assert item["sent"] == 2
        assert item["unique_opens"] == 1
        assert item["unique_opens"] <= item["sent"]

        r_daily = await client.get("/api/analytics/daily?start_date=2026-12-29&end_date=2026-12-29")
        assert r_daily.status_code == 200
        assert r_daily.json()[0]["unique_opens"] == 1


@pytest.mark.asyncio
async def test_reply_analytics_strictly_human_unique_and_excludes_null_legacy(session: AsyncSession):
    u = User(email="r@test.co", username="ruser", role="user", is_active=True)
    session.add(u)
    await session.flush()

    camp = Campaign(owner_id=u.id, name="Reply Test", paused=False, status="active", approval_status="APPROVED", approved_version=1, config_version=1)
    inb = Inbox(owner_id=u.id, email="rs@test.co", provider="gmail")
    session.add_all([camp, inb])
    await session.flush()

    today = dt.datetime(2026, 12, 29, 12, 0, 0)
    leads = [Lead(owner_id=u.id, email=f"l{i}@acme.com") for i in range(6)]
    session.add_all(leads)
    await session.flush()

    enrollments = [
        CampaignLead(campaign_id=camp.id, lead_id=leads[0].id, enrollment_status="contacted"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[1].id, enrollment_status="contacted"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[2].id, enrollment_status="contacted"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[3].id, enrollment_status="bounced"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[4].id, enrollment_status="contacted", interest_status="out_of_office"),
        CampaignLead(campaign_id=camp.id, lead_id=leads[5].id, enrollment_status="unsubscribed"),
    ]
    session.add_all(enrollments)
    await session.flush()

    # Need EmailLog rows for campaign leaderboard to include the campaign
    session.add_all([EmailLog(lead_id=l.id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, sent_at=today) for l in leads])

    # Lead 0: 3 genuine human replies -> MUST count as 1 unique replying prospect
    for m in range(3):
        session.add(LeadReply(lead_id=leads[0].id, campaign_id=camp.id, replied_at=today + dt.timedelta(minutes=m), classification="HUMAN_REPLY"))
    # Lead 1: BOUNCE -> excluded
    session.add(LeadReply(lead_id=leads[1].id, campaign_id=camp.id, replied_at=today, classification="BOUNCE"))
    # Lead 2: UNKNOWN classification -> MUST NOT inflate HUMAN_REPLY
    session.add(LeadReply(lead_id=leads[2].id, campaign_id=camp.id, replied_at=today, classification="UNKNOWN"))
    # Lead 3: marked bounced even if classification says HUMAN_REPLY -> excluded
    session.add(LeadReply(lead_id=leads[3].id, campaign_id=camp.id, replied_at=today, classification="HUMAN_REPLY"))
    # Lead 4: OUT_OF_OFFICE -> excluded
    session.add(LeadReply(lead_id=leads[4].id, campaign_id=camp.id, replied_at=today, classification="OUT_OF_OFFICE"))
    # Lead 5: UNSUBSCRIBE -> excluded
    session.add(LeadReply(lead_id=leads[5].id, campaign_id=camp.id, replied_at=today, classification="UNSUBSCRIBE"))
    await session.commit()

    app = _make_app(session, u)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_sum = await client.get("/api/analytics/summary?start_date=2026-12-29&end_date=2026-12-29")
        assert r_sum.status_code == 200
        assert r_sum.json()[0]["total_replies"] == 1

        r_lb = await client.get("/api/analytics/campaigns?start_date=2026-12-29&end_date=2026-12-29")
        assert r_lb.status_code == 200
        assert r_lb.json()["items"][0]["replies"] == 1

        r_bd = await client.get("/api/analytics/breakdown?start_date=2026-12-29&end_date=2026-12-29")
        assert r_bd.status_code == 200
        replies_bd = r_bd.json()["replies"]
        assert replies_bd["UNKNOWN"] >= 1
        assert replies_bd["OUT_OF_OFFICE"] == 1
        assert replies_bd["BOUNCE"] >= 1
        assert replies_bd["UNSUBSCRIBE"] >= 1
