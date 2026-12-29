"""Automated tests for Smart Client CRM (profiles, tags, key dates, notes & tenant isolation)."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import Lead, User
from app.routers.crm import router as crm_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(crm_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


@pytest.mark.asyncio
async def test_crm_profile_tags_notes_and_upcoming_dates(session: AsyncSession):
    u = User(email="crm@test.co", username="crmowner", role="user", is_active=True)
    session.add(u)
    await session.flush()

    lead = Lead(owner_id=u.id, email="priya@agency.in", name="Priya Shah")
    session.add(lead)
    await session.commit()

    today = dt.date.today()
    in_5_days = (today + dt.timedelta(days=5)).isoformat()
    overdue_3_days = (today - dt.timedelta(days=3)).isoformat()
    bday_soon = dt.date(1992, (today + dt.timedelta(days=10)).month, (today + dt.timedelta(days=10)).day).isoformat()

    app = _make_app(session, u)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Update CRM profile
        r_patch = await client.patch(
            f"/api/crm/clients/{lead.id}",
            json={
                "company": "PixelCraft Agency",
                "phone": "+91 98765 00001",
                "client_stage": "renewal_due",
                "industry_preset": "agency",
                "deal_value": "₹45,000/mo",
                "tags": ["VIP", "vip", "Retainer", "Diwali List"],
                "renewal_date": in_5_days,
                "next_followup_date": overdue_3_days,
                "birthday": bday_soon,
            },
        )
        assert r_patch.status_code == 200
        data = r_patch.json()
        assert data["company"] == "PixelCraft Agency"
        assert data["client_stage"] == "renewal_due"
        assert data["tags"] == ["VIP", "Retainer", "Diwali List"]

        # Reject invalid date & stage
        r_bad_date = await client.patch(f"/api/crm/clients/{lead.id}", json={"renewal_date": "29-12-2026"})
        assert r_bad_date.status_code == 400
        r_bad_stage = await client.patch(f"/api/crm/clients/{lead.id}", json={"client_stage": "bogus"})
        assert r_bad_stage.status_code == 400

        # Add & fetch note
        r_note = await client.post(
            f"/api/crm/clients/{lead.id}/notes",
            json={"note_type": "whatsapp", "body": "Sent Q1 retainer proposal on WhatsApp."},
        )
        assert r_note.status_code == 201
        note_id = r_note.json()["id"]

        r_get = await client.get(f"/api/crm/clients/{lead.id}")
        assert r_get.status_code == 200
        assert len(r_get.json()["notes"]) == 1

        # Upcoming dates feed
        r_up = await client.get("/api/crm/upcoming?days=30")
        assert r_up.status_code == 200
        up = r_up.json()
        assert up["stage_counts"]["renewal_due"] == 1
        ev_types = {e["event_type"] for e in up["events"]}
        assert {"renewal", "follow_up", "birthday"}.issubset(ev_types)
        overdue_ev = next(e for e in up["events"] if e["event_type"] == "follow_up")
        assert overdue_ev["overdue"] is True

        # Client directory filter by stage + tag + preset
        r_list = await client.get("/api/crm/clients?stage=renewal_due&tag=retainer&preset=agency")
        assert r_list.status_code == 200
        assert r_list.json()["total"] == 1

        # Delete note
        r_del = await client.delete(f"/api/crm/clients/{lead.id}/notes/{note_id}")
        assert r_del.status_code == 200


@pytest.mark.asyncio
async def test_crm_tenant_isolation(session: AsyncSession):
    u1 = User(email="t1@test.co", username="t1user", role="user", is_active=True)
    u2 = User(email="t2@test.co", username="t2user", role="user", is_active=True)
    session.add_all([u1, u2])
    await session.flush()

    l1 = Lead(owner_id=u1.id, email="secret@client.com", name="Secret Client", client_stage="active")
    session.add(l1)
    await session.commit()

    app2 = _make_app(session, u2)
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client:
        assert (await client.get(f"/api/crm/clients/{l1.id}")).status_code in (403, 404)
        assert (await client.patch(f"/api/crm/clients/{l1.id}", json={"company": "Hacked"})).status_code in (403, 404)
        assert (await client.post(f"/api/crm/clients/{l1.id}/notes", json={"note_type": "note", "body": "x"})).status_code in (403, 404)
        assert (await client.get("/api/crm/clients")).json()["total"] == 0
        assert (await client.get("/api/crm/upcoming")).json()["total_clients"] == 0
