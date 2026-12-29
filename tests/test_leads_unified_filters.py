"""Tests for unified Contacts & Leads CRM fields and filters (campaign, stage, country, dates)."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import Campaign, CampaignLead, Lead, User
from app.routers.leads import router as leads_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(leads_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


@pytest.mark.asyncio
async def test_unified_leads_crm_fields_and_filters(session: AsyncSession):
    alice = User(email="alice_lf@example.com", username="alice_lf", role="user", is_active=True)
    bob = User(email="bob_lf@example.com", username="bob_lf", role="user", is_active=True)
    session.add_all([alice, bob])
    await session.commit()
    await session.refresh(alice)
    await session.refresh(bob)

    c1 = Campaign(owner_id=alice.id, name="Alpha Campaign", status="draft")
    c2 = Campaign(owner_id=alice.id, name="Beta Campaign", status="draft")
    session.add_all([c1, c2])
    await session.commit()
    await session.refresh(c1)
    await session.refresh(c2)

    l_in = Lead(
        owner_id=alice.id,
        email="raj@acme.in",
        name="Raj",
        company="Acme India",
        client_stage="renewal_due",
        renewal_date="2027-01-20",
        country_name="India",
        timezone="Asia/Kolkata",
        tags=["vip"],
    )
    l_us = Lead(
        owner_id=alice.id,
        email="sam@uscorp.com",
        name="Sam",
        company="US Corp",
        client_stage="prospect",
        timezone="America/New_York",
    )
    bob_lead = Lead(
        owner_id=bob.id,
        email="secret@bob.com",
        name="Bob Private",
        client_stage="renewal_due",
    )
    session.add_all([l_in, l_us, bob_lead])
    await session.commit()
    await session.refresh(l_in)
    await session.refresh(l_us)

    session.add_all([
        CampaignLead(campaign_id=c1.id, lead_id=l_in.id, enrollment_status="active"),
        CampaignLead(campaign_id=c2.id, lead_id=l_us.id, enrollment_status="active"),
    ])
    await session.commit()

    app = _make_app(session, alice)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # All Alice leads (must exclude Bob)
        all_res = await client.get("/api/leads/page?page=1&page_size=20")
        assert all_res.status_code == 200
        assert all_res.json()["total"] == 2
        by_email = {x["email"]: x for x in all_res.json()["items"]}
        assert by_email["raj@acme.in"]["client_stage"] == "renewal_due"
        assert by_email["raj@acme.in"]["company"] == "Acme India"
        assert by_email["raj@acme.in"]["renewal_date"] == "2027-01-20"
        assert "secret@bob.com" not in by_email

        # Campaign filter
        r_camp = await client.get(f"/api/leads/page?campaign_id={c1.id}")
        assert [x["email"] for x in r_camp.json()["items"]] == ["raj@acme.in"]

        # Stage filter
        r_stage = await client.get("/api/leads/page?stage=prospect")
        assert [x["email"] for x in r_stage.json()["items"]] == ["sam@uscorp.com"]

        # Country filter (matches country_name / timezone)
        r_in = await client.get("/api/leads/page?country=IN")
        assert [x["email"] for x in r_in.json()["items"]] == ["raj@acme.in"]
        r_us = await client.get("/api/leads/page?country=US")
        assert [x["email"] for x in r_us.json()["items"]] == ["sam@uscorp.com"]

        # Has renewal date filter
        r_ren = await client.get("/api/leads/page?has_dates=renewal")
        assert [x["email"] for x in r_ren.json()["items"]] == ["raj@acme.in"]

        # Search by company
        r_q = await client.get("/api/leads/page?q=US%20Corp")
        assert [x["email"] for x in r_q.json()["items"]] == ["sam@uscorp.com"]
