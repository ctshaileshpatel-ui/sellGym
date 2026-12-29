"""Tests for role-adaptive workspace presets, checklists (pending/received) & WhatsApp links."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import Lead, User
from app.routers.checklists import router as checklists_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(checklists_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


@pytest.mark.asyncio
async def test_workspace_role_switching_and_checklist_lifecycle(session: AsyncSession):
    u = User(email="ca@firm.in", username="capartner", role="user", is_active=True)
    session.add(u)
    await session.flush()

    client_lead = Lead(owner_id=u.id, email="owner@trader.in", name="Raj Patel", company="Patel Traders", phone="+91 98765 43210")
    session.add(client_lead)
    await session.commit()

    app = _make_app(session, u)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Default workspace is accounting
        r_ws = await client.get("/api/crm/workspace")
        assert r_ws.status_code == 200
        assert r_ws.json()["industry"] == "accounting"
        assert r_ws.json()["preset"]["labels"]["checklists"] == "Document Checklists"

        # Switch to agency -> labels & templates adapt
        r_sw = await client.put("/api/crm/workspace", json={"industry": "agency"})
        assert r_sw.status_code == 200
        assert r_sw.json()["preset"]["labels"]["checklists"] == "Onboarding & Assets"

        # Switch back to accounting
        assert (await client.put("/api/crm/workspace", json={"industry": "accounting"})).status_code == 200

        # Create checklist from GST starter preset with past due date
        overdue_date = (dt.date.today() - dt.timedelta(days=2)).isoformat()
        r_cc = await client.post(
            "/api/crm/checklists",
            json={"lead_id": client_lead.id, "preset_key": "gst_monthly", "due_date": overdue_date},
        )
        assert r_cc.status_code == 201
        cc = r_cc.json()
        assert cc["title"] == "GST Monthly Return"
        assert cc["pending_count"] == 4
        assert cc["overdue"] is True
        assert cc["whatsapp_url"].startswith("https://wa.me/919876543210?text=")
        assert "Sales" in cc["reminder_text"]

        # Mark first 3 items received, last item waived -> auto-completes parent
        for idx, it in enumerate(cc["items"]):
            next_st = "waived" if idx == len(cc["items"]) - 1 else "received"
            r_up = await client.patch(f"/api/crm/checklists/{cc['id']}/items/{it['id']}", json={"status": next_st})
            assert r_up.status_code == 200
            last = r_up.json()
        assert last["status"] == "completed"
        assert last["pending_count"] == 0
        assert last["overdue"] is False

        # Adding a new item reopens checklist
        r_add = await client.post(f"/api/crm/checklists/{cc['id']}/items", json={"label": "GSTR-2B PDF"})
        assert r_add.status_code == 201
        r_list = await client.get("/api/crm/checklists")
        assert r_list.json()["items"][0]["status"] == "open"
        assert r_list.json()["summary"]["pending_items"] == 1


@pytest.mark.asyncio
async def test_checklists_tenant_isolation(session: AsyncSession):
    u1 = User(email="c1@test.co", username="c1u", role="user", is_active=True)
    u2 = User(email="c2@test.co", username="c2u", role="user", is_active=True)
    session.add_all([u1, u2])
    await session.flush()

    l1 = Lead(owner_id=u1.id, email="a@b.com", name="Client A")
    session.add(l1)
    await session.commit()

    app1 = _make_app(session, u1)
    async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as client:
        r_cc = await client.post("/api/crm/checklists", json={"lead_id": l1.id, "title": "Private", "items": ["Secret doc"]})
        assert r_cc.status_code == 201
        cc_id = r_cc.json()["id"]
        item_id = r_cc.json()["items"][0]["id"]

    app2 = _make_app(session, u2)
    async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as client:
        assert (await client.get("/api/crm/checklists")).json()["items"] == []
        assert (await client.patch(f"/api/crm/checklists/{cc_id}", json={"title": "Hack"})).status_code == 404
        assert (await client.patch(f"/api/crm/checklists/{cc_id}/items/{item_id}", json={"status": "received"})).status_code == 404
        assert (await client.delete(f"/api/crm/checklists/{cc_id}")).status_code == 404
