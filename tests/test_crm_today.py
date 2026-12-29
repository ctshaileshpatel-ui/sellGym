"""Tests for Step 4: Onboarding Industry Presets & 'Today's Follow-Ups' Hub."""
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
    ClientChecklist,
    ClientChecklistItem,
    DateAutomation,
    Lead,
    User,
)
from app.routers.checklists import router as checklists_router
from app.routers.crm import router as crm_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(crm_router)
    app.include_router(checklists_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


@pytest.mark.asyncio
async def test_today_hub_onboarding_aggregation_and_tenant_isolation(session: AsyncSession):
    alice = User(email="alice_today@example.com", username="alice_today", role="user", is_active=True)
    bob = User(email="bob_today@example.com", username="bob_today", role="user", is_active=True)
    session.add_all([alice, bob])
    await session.commit()
    await session.refresh(alice)
    await session.refresh(bob)

    today = dt.date.today()
    alice_app = _make_app(session, alice)
    bob_app = _make_app(session, bob)

    # 1. Brand-new user sees empty real data & industry_chosen=False
    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as c:
        r0 = await c.get("/api/crm/today")
        assert r0.status_code == 200
        d0 = r0.json()
        assert d0["workspace"]["industry_chosen"] is False
        assert d0["summary"]["total_clients"] == 0
        assert d0["action_items"] == []
        assert len(d0["festivals_soon"]) == 3

        # User picks 'clinic' role -> industry_chosen flips True
        r_pick = await c.put("/api/crm/workspace", json={"industry": "clinic"})
        assert r_pick.status_code == 200
        assert r_pick.json()["industry"] == "clinic"
        assert r_pick.json()["industry_chosen"] is True

    # 2. Seed real overdue checklist, due follow-up, renewal in 3d, birthday today & unapproved automation
    lead = Lead(
        owner_id=alice.id,
        email="patient@example.com",
        name="Riya Verma",
        phone="+91 99999 88888",
        status="active",
        next_followup_date=today.isoformat(),
        renewal_date=(today + dt.timedelta(days=3)).isoformat(),
        birthday=dt.date(1994, today.month, today.day).isoformat(),
    )
    bounced_lead = Lead(
        owner_id=alice.id,
        email="dead@example.com",
        name="Bounced Person",
        status="bounced",
        next_followup_date=today.isoformat(),
    )
    session.add_all([lead, bounced_lead])
    await session.commit()
    await session.refresh(lead)

    cc = ClientChecklist(
        owner_id=alice.id,
        lead_id=lead.id,
        title="Dental Checkup Intake",
        due_date=(today - dt.timedelta(days=2)).isoformat(),
        status="open",
    )
    session.add(cc)
    await session.commit()
    await session.refresh(cc)
    session.add(ClientChecklistItem(owner_id=alice.id, checklist_id=cc.id, label="Consent form", status="pending", sort_order=0))
    session.add(ClientChecklistItem(owner_id=alice.id, checklist_id=cc.id, label="ID verified", status="received", sort_order=1))

    draft_camp = Campaign(
        owner_id=alice.id,
        name="Recall Draft",
        paused=True,
        status="draft",
        approval_status="DRAFT",
        config_version=1,
    )
    session.add(draft_camp)
    await session.commit()
    await session.refresh(draft_camp)
    session.add(
        DateAutomation(
            owner_id=alice.id,
            campaign_id=draft_camp.id,
            name="Birthday Draft Rule",
            trigger_type="birthday",
            days_offset=0,
            repeat_annually=True,
            enabled=True,
        )
    )
    await session.commit()

    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as c:
        r1 = await c.get("/api/crm/today")
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["workspace"]["industry"] == "clinic"
        assert d1["workspace"]["industry_chosen"] is True
        s = d1["summary"]
        assert s["overdue_checklists"] == 1
        assert s["pending_items_total"] == 1
        assert s["due_followups"] == 1
        assert s["upcoming_renewals_7d"] == 1
        assert s["celebrations_today"] == 1
        assert s["active_automations"] == 1
        assert s["automations_waiting_approval"] == 1
        # Bounced lead MUST be excluded from action_items
        assert all(it["client_email"] != "dead@example.com" for it in d1["action_items"])
        # Overdue checklist floats to top with WhatsApp link
        assert d1["action_items"][0]["kind"] == "checklist"
        assert d1["action_items"][0]["whatsapp_url"].startswith("https://wa.me/919999988888?text=")

    # 3. Bob sees zero of Alice's data
    async with AsyncClient(transport=ASGITransport(app=bob_app), base_url="http://test") as bc:
        rb = await bc.get("/api/crm/today")
        assert rb.status_code == 200
        assert rb.json()["summary"]["total_clients"] == 0
        assert rb.json()["action_items"] == []
