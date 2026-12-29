"""Tests for Step 3: Date-Triggered Automations & Annual Recurrence."""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.crm_automations import (
    evaluate_automation_matches,
    resolve_trigger_occurrence,
)
from app.database import get_db
from app.models import (
    BackgroundJob,
    Campaign,
    CampaignLead,
    DateAutomation,
    EmailValidationRecord,
    Lead,
    User,
)
from app.routers.crm_automations import router as crm_automations_router


def _make_app(db: AsyncSession, user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(crm_automations_router)

    async def _db():
        yield db

    async def _user():
        return user

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user
    return app


def test_resolve_trigger_occurrence_offsets_annual_and_leap_year():
    # Renewal 30 days before (exact, non-annual)
    auto_ren = SimpleNamespace(
        trigger_type="renewal_date", days_offset=-30, festival_date=None, repeat_annually=False
    )
    lead_ren = SimpleNamespace(renewal_date="2027-01-31", birthday=None, anniversary=None, next_followup_date=None)
    assert resolve_trigger_occurrence(auto_ren, lead_ren, dt.date(2027, 1, 1)) == "2027-01-31"
    assert resolve_trigger_occurrence(auto_ren, lead_ren, dt.date(2027, 1, 2)) is None

    # Birthday annual recurrence with Feb 29 mapping safely to Feb 28 in non-leap years
    auto_bday = SimpleNamespace(
        trigger_type="birthday", days_offset=0, festival_date=None, repeat_annually=True
    )
    lead_bday = SimpleNamespace(renewal_date=None, birthday="1992-02-29", anniversary=None, next_followup_date=None)
    assert resolve_trigger_occurrence(auto_bday, lead_bday, dt.date(2027, 2, 28)) == "2027-02-28"
    assert resolve_trigger_occurrence(auto_bday, lead_bday, dt.date(2028, 2, 29)) == "2028-02-29"

    # Festival offset crossing Dec -> Jan (New Year -1 day fires on Dec 31)
    auto_ny = SimpleNamespace(
        trigger_type="festival", days_offset=-1, festival_date="2027-01-01", repeat_annually=True
    )
    assert resolve_trigger_occurrence(auto_ny, lead_bday, dt.date(2026, 12, 31)) == "2027-01-01"
    assert resolve_trigger_occurrence(auto_ny, lead_bday, dt.date(2027, 12, 31)) == "2028-01-01"


def test_country_filter_matches_code_name_and_timezone():
    from app.crm_automations import _matches_filters

    auto_in = SimpleNamespace(stage_filter=None, tag_filter=None, country_filter="IN")
    auto_west = SimpleNamespace(stage_filter=None, tag_filter=None, country_filter="US,GB,AU,DE")

    l_in = SimpleNamespace(client_stage="active", tags=[], country_code=None, country_name="India", timezone="Asia/Kolkata")
    l_us = SimpleNamespace(client_stage="active", tags=[], country_code=None, country_name=None, timezone="America/New_York")
    l_gb = SimpleNamespace(client_stage="active", tags=[], country_code="GB", country_name=None, timezone=None)
    l_unk = SimpleNamespace(client_stage="active", tags=[], country_code=None, country_name=None, timezone=None)

    assert _matches_filters(auto_in, l_in) is True
    assert _matches_filters(auto_in, l_us) is False
    assert _matches_filters(auto_in, l_unk) is False
    assert _matches_filters(auto_west, l_us) is True
    assert _matches_filters(auto_west, l_gb) is True
    assert _matches_filters(auto_west, l_in) is False


@pytest.mark.asyncio
async def test_automation_safety_gates_idempotency_and_tenant_isolation(session: AsyncSession):
    alice = User(email="alice_auto@example.com", username="alice_auto", role="user", is_active=True)
    bob = User(email="bob_auto@example.com", username="bob_auto", role="user", is_active=True)
    session.add_all([alice, bob])
    await session.commit()
    await session.refresh(alice)
    await session.refresh(bob)

    # Unapproved campaign vs Approved campaign
    draft_camp = Campaign(
        owner_id=alice.id,
        name="Draft Renewal Campaign",
        paused=True,
        status="draft",
        approval_status="DRAFT",
        config_version=1,
        approved_version=None,
    )
    live_camp = Campaign(
        owner_id=alice.id,
        name="Approved Birthday Campaign",
        paused=False,
        status="active",
        approval_status="APPROVED",
        config_version=1,
        approved_version=1,
    )
    session.add_all([draft_camp, live_camp])
    await session.commit()
    await session.refresh(draft_camp)
    await session.refresh(live_camp)

    today_utc = dt.datetime(2027, 3, 15, 6, 0, 0)
    eligible = Lead(
        owner_id=alice.id,
        email="ok@client.in",
        name="Good Client",
        status="active",
        client_stage="active",
        tags=["retainer"],
        birthday="1990-03-15",
        renewal_date="2027-04-14",  # 30 days after Mar 15
        timezone="Asia/Kolkata",
    )
    unsub = Lead(
        owner_id=alice.id,
        email="unsub@client.in",
        name="Unsub Client",
        status="unsubscribed",
        client_stage="active",
        tags=["retainer"],
        birthday="1988-03-15",
    )
    suppressed = Lead(
        owner_id=alice.id,
        email="hb@client.in",
        name="Hard Bounced",
        status="active",
        client_stage="active",
        tags=["retainer"],
        birthday="1985-03-15",
    )
    session.add_all([eligible, unsub, suppressed])
    session.add(
        EmailValidationRecord(
            owner_id=alice.id,
            email_normalized="hb@client.in",
            domain="client.in",
            status="HARD_BOUNCED",
            send_eligibility="block",
        )
    )
    await session.commit()

    # 1. Draft campaign MUST skip enrollment (never auto-activates or bypasses approval)
    draft_rule = DateAutomation(
        owner_id=alice.id,
        campaign_id=draft_camp.id,
        name="Renewal 30d Draft",
        trigger_type="renewal_date",
        days_offset=-30,
        repeat_annually=False,
        enabled=True,
    )
    session.add(draft_rule)
    await session.commit()
    await session.refresh(draft_rule)

    res_draft = await evaluate_automation_matches(session, draft_rule, now_utc=today_utc, dry_run=False)
    assert res_draft["campaign_authorized"] is False
    assert res_draft["matched"] == 1
    assert res_draft["enrolled"] == 0
    assert res_draft["items"][0]["action"] == "skipped_unapproved"
    assert (await session.execute(select(CampaignLead).where(CampaignLead.campaign_id == draft_camp.id))).scalars().all() == []

    # 2. Approved campaign enrolls ONLY eligible lead, skips unsub + hard-bounced, queues recalculate_campaign
    bday_rule = DateAutomation(
        owner_id=alice.id,
        campaign_id=live_camp.id,
        name="Birthday Wishes",
        trigger_type="birthday",
        days_offset=0,
        repeat_annually=True,
        tag_filter="retainer",
        enabled=True,
    )
    session.add(bday_rule)
    await session.commit()
    await session.refresh(bday_rule)

    res_live = await evaluate_automation_matches(session, bday_rule, now_utc=today_utc, dry_run=False)
    assert res_live["matched"] == 3
    assert res_live["enrolled"] == 1
    assert res_live["skipped"] == 2
    by_email = {it["email"]: it["action"] for it in res_live["items"]}
    assert by_email == {
        "ok@client.in": "enrolled",
        "unsub@client.in": "skipped_suppressed",
        "hb@client.in": "skipped_suppressed",
    }

    jobs = (await session.execute(select(BackgroundJob).where(BackgroundJob.kind == "recalculate_campaign"))).scalars().all()
    assert len(jobs) == 1
    assert jobs[0].payload["campaign_id"] == live_camp.id

    # 3. Re-running same day is idempotent -> 0 new enrollments
    res_dup = await evaluate_automation_matches(session, bday_rule, now_utc=today_utc, dry_run=False)
    assert res_dup["enrolled"] == 0
    assert res_dup["skipped"] == 3

    # 4. API & tenant isolation check
    alice_app = _make_app(session, alice)
    bob_app = _make_app(session, bob)

    async with AsyncClient(transport=ASGITransport(app=bob_app), base_url="http://test") as b_client:
        b_list = await b_client.get("/api/crm/automations")
        assert b_list.status_code == 200
        assert b_list.json()["items"] == []

        assert (await b_client.put(f"/api/crm/automations/{bday_rule.id}", json={"enabled": False})).status_code == 404
        assert (await b_client.delete(f"/api/crm/automations/{bday_rule.id}")).status_code == 404
        assert (await b_client.post(f"/api/crm/automations/{bday_rule.id}/run-now")).status_code == 404
        assert (await b_client.get(f"/api/crm/automations/{bday_rule.id}/runs")).status_code == 404

    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as a_client:
        runs = await a_client.get(f"/api/crm/automations/{bday_rule.id}/runs")
        assert runs.status_code == 200
        assert len(runs.json()["items"]) == 3

        preview = await a_client.post(
            "/api/crm/automations",
            json={
                "name": "Diwali 2027",
                "trigger_type": "festival",
                "festival_date": "2027-10-29",
                "festival_key": "diwali",
                "days_offset": -1,
                "repeat_annually": False,
                "campaign_id": draft_camp.id,
            },
        )
        assert preview.status_code == 201
        assert preview.json()["enabled"] is False  # Safe default
