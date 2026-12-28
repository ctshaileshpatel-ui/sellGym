"""Queue and sent-history pagination for a single campaign."""
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

from app import time as time_provider
from app.models import LeadReply, User
from app.routers.campaigns import (
    list_queue,
    list_sent_emails_page,
    queue_summary,
)
from tests.conftest import (
    make_campaign,
    make_campaign_lead,
    make_email_log,
    make_inbox,
    make_lead,
    make_queue_slot,
    make_sequence,
)


@pytest.mark.asyncio
async def test_queue_page_returns_one_page_and_total(session):
    inbox = await make_inbox(session)
    campaign = await make_campaign(session)
    await make_sequence(session, campaign.id, position=0)
    slots = []
    for day in (2, 3, 4):
        lead = await make_lead(session, email=f"lead{day}@test.com")
        cl = await make_campaign_lead(session, campaign.id, lead.id)
        slots.append(
            await make_queue_slot(
                session, cl.id, inbox.id, scheduled_date=datetime(2026, 3, day, 9, 0)
            )
        )

    page = await list_queue(campaign.id, page=1, page_size=2, lead_email="", db=session)

    assert page["total"] == 3
    assert page["page"] == 1
    assert page["has_more"] is True
    assert [item["slot_id"] for item in page["items"]] == [slots[0].id, slots[1].id]

    last = await list_queue(campaign.id, page=2, page_size=2, lead_email="", db=session)
    assert last["has_more"] is False
    assert [item["slot_id"] for item in last["items"]] == [slots[2].id]


@pytest.mark.asyncio
async def test_queue_page_filters_by_lead_email(session):
    inbox = await make_inbox(session)
    campaign = await make_campaign(session)
    await make_sequence(session, campaign.id, position=0)
    wanted = await make_lead(session, email="wanted@test.com")
    other = await make_lead(session, email="other@test.com")
    cl_wanted = await make_campaign_lead(session, campaign.id, wanted.id)
    cl_other = await make_campaign_lead(session, campaign.id, other.id)
    await make_queue_slot(session, cl_wanted.id, inbox.id)
    await make_queue_slot(
        session,
        cl_other.id,
        inbox.id,
        scheduled_date=datetime(2026, 3, 3, 9, 0),
    )

    page = await list_queue(
        campaign.id, page=1, page_size=100, lead_email="wanted@test.com", db=session
    )

    assert page["total"] == 1
    assert [item["lead_email"] for item in page["items"]] == ["wanted@test.com"]


@pytest.mark.asyncio
async def test_queue_summary_reports_gap_and_load(session):
    inbox = await make_inbox(session)
    campaign = await make_campaign(session)
    await make_sequence(session, campaign.id, position=0)
    await make_sequence(session, campaign.id, position=1, wait_days_after_previous=7)

    started = await make_lead(session, email="started@test.com")
    cl_started = await make_campaign_lead(session, campaign.id, started.id)
    await make_email_log(session, started.id, campaign.id, sequence_index=0)
    await make_queue_slot(
        session,
        cl_started.id,
        inbox.id,
        sequence_index=1,
        scheduled_date=datetime(2026, 3, 10, 9, 0),
    )

    skipped = await make_lead(session, email="skipped@test.com")
    cl_skipped = await make_campaign_lead(session, campaign.id, skipped.id)
    await make_queue_slot(
        session,
        cl_skipped.id,
        inbox.id,
        sequence_index=1,
        scheduled_date=datetime(2026, 3, 2, 9, 0),
    )

    summary = await queue_summary(campaign.id, db=session)

    assert summary["total_slots"] == 2
    assert summary["first_scheduled_date"] == "2026-03-02"
    assert summary["last_scheduled_date"] == "2026-03-10"
    assert summary["incomplete_leads"] == 1
    assert summary["total_leads"] == 2
    assert summary["slots_per_inbox"] == [
        {"inbox_id": inbox.id, "inbox_email": inbox.email, "count": 2}
    ]
    assert [d["date"] for d in summary["slots_per_day"]] == ["2026-03-02", "2026-03-10"]


@pytest.mark.asyncio
async def test_sent_page_returns_one_page_and_total(session):
    inbox = await make_inbox(session)
    campaign = await make_campaign(session)
    for day in (2, 3, 4):
        lead = await make_lead(session, email=f"sent{day}@test.com")
        await make_campaign_lead(session, campaign.id, lead.id)
        await make_email_log(
            session,
            lead.id,
            campaign.id,
            inbox_id=inbox.id,
            sent_at=datetime(2026, 3, day, 9, 0),
        )

    page = await list_sent_emails_page(
        campaign.id, page=1, page_size=2, lead_email="", db=session
    )

    assert page["total"] == 3
    assert page["has_more"] is True
    assert len(page["items"]) == 2
    # Newest first.
    assert page["items"][0]["lead_email"] == "sent4@test.com"

    last = await list_sent_emails_page(
        campaign.id, page=2, page_size=2, lead_email="", db=session
    )
    assert last["has_more"] is False
    assert [i["lead_email"] for i in last["items"]] == ["sent2@test.com"]


async def _sent_fixture(session):
    """One campaign with a row for every Sent Emails filter."""
    inbox = await make_inbox(session)
    campaign = await make_campaign(session)
    rows = {}

    async def add(key, *, email, sent_at, opened=False, clicked=False,
                  interest=None, enrollment="active"):
        lead = await make_lead(session, email=email)
        cl = await make_campaign_lead(session, campaign.id, lead.id)
        cl.enrollment_status = enrollment
        cl.interest_status = interest
        log = await make_email_log(
            session, lead.id, campaign.id, inbox_id=inbox.id, sent_at=sent_at
        )
        log.opened = opened
        log.clicked = clicked
        await session.flush()
        rows[key] = (lead, log)
        return lead, log

    await add(
        "opened_replied_interested", email="one@test.com",
        sent_at=datetime(2026, 3, 5, 9, 0), opened=True, clicked=True,
        interest="interested",
    )
    await add(
        "opened_bounced", email="two@test.com",
        sent_at=datetime(2026, 3, 4, 9, 0), opened=True, enrollment="bounced",
    )
    await add(
        "not_opened_unsubscribed", email="three@test.com",
        sent_at=datetime(2026, 3, 3, 9, 0), enrollment="unsubscribed",
    )
    await add("not_opened", email="four@test.com", sent_at=datetime(2026, 3, 2, 9, 0))

    session.add(
        LeadReply(
            lead_id=rows["opened_replied_interested"][0].id,
            campaign_id=campaign.id,
            replied_at=datetime(2026, 3, 5, 10, 0),
        )
    )
    await session.flush()
    return campaign, rows


@pytest.mark.asyncio
async def test_sent_page_filters_match_display_semantics(session):
    campaign, rows = await _sent_fixture(session)

    async def page(filter_name):
        return await list_sent_emails_page(
            campaign.id, page=1, page_size=100, lead_email="", filter=filter_name, db=session
        )

    assert (await page("all"))["total"] == 4
    assert (await page("opened"))["total"] == 2
    assert (await page("not_opened"))["total"] == 2
    assert (await page("clicked"))["total"] == 1
    assert (await page("replied"))["total"] == 1
    assert (await page("interested"))["total"] == 1
    assert (await page("bounced"))["total"] == 1
    assert (await page("unsubscribed"))["total"] == 1

    opened = await page("opened")
    assert [item["log_id"] for item in opened["items"]] == [
        rows["opened_replied_interested"][1].id,
        rows["opened_bounced"][1].id,
    ]
    by_email = {item["lead_email"]: item for item in opened["items"]}
    assert by_email["one@test.com"]["replied"] is True
    assert by_email["two@test.com"]["replied"] is False


@pytest.mark.asyncio
async def test_sent_page_paginates_within_a_filter(session):
    campaign, _rows = await _sent_fixture(session)

    first = await list_sent_emails_page(
        campaign.id, page=1, page_size=1, lead_email="", filter="opened", db=session
    )
    second = await list_sent_emails_page(
        campaign.id, page=2, page_size=1, lead_email="", filter="opened", db=session
    )

    assert first["total"] == second["total"] == 2
    assert first["has_more"] is True
    assert second["has_more"] is False
    assert first["items"][0]["lead_email"] == "one@test.com"
    assert second["items"][0]["lead_email"] == "two@test.com"


@pytest.mark.asyncio
async def test_sent_page_replied_flag_only_maps_page_rows(session):
    inbox = await make_inbox(session)
    campaign = await make_campaign(session)
    replied_lead = await make_lead(session, email="replied@test.com")
    plain_lead = await make_lead(session, email="plain@test.com")
    await make_campaign_lead(session, campaign.id, replied_lead.id)
    await make_campaign_lead(session, campaign.id, plain_lead.id)
    await make_email_log(
        session, plain_lead.id, campaign.id, inbox_id=inbox.id,
        sent_at=datetime(2026, 3, 5, 9, 0),
    )
    await make_email_log(
        session, replied_lead.id, campaign.id, inbox_id=inbox.id,
        sent_at=datetime(2026, 3, 4, 9, 0),
    )
    session.add(
        LeadReply(
            lead_id=replied_lead.id,
            campaign_id=campaign.id,
            replied_at=datetime(2026, 3, 4, 10, 0),
        )
    )
    await session.flush()

    newest = await list_sent_emails_page(
        campaign.id, page=1, page_size=1, lead_email="", filter="all", db=session
    )
    older = await list_sent_emails_page(
        campaign.id, page=2, page_size=1, lead_email="", filter="all", db=session
    )

    assert newest["items"][0]["lead_email"] == "plain@test.com"
    assert newest["items"][0]["replied"] is False
    assert older["items"][0]["lead_email"] == "replied@test.com"
    assert older["items"][0]["replied"] is True


async def _make_user(session, *, email: str, plan_tier: str = "trial", expired: bool = False) -> User:
    now = time_provider.utcnow()
    expires_at = (now - timedelta(days=1)) if expired else (now + timedelta(days=14))
    user = User(
        username=email,
        email=email,
        password_hash="x",
        role="user",
        is_active=True,
        is_admin=False,
        plan_tier="expired" if expired else plan_tier,
        plan_started_at=now - timedelta(days=15),
        plan_expires_at=expires_at,
    )
    session.add(user)
    await session.flush()
    return user


@pytest.mark.asyncio
async def test_recalculate_campaign_queue_succeeds_reopens_and_ignores_contact_cap(
    session, monkeypatch
):
    """Regression: recalculate-queue must load Campaign ORM object (no AttributeError)
    and allow rebuilding queues even when contact cap (500/500) is full."""
    from app.auth import get_current_user
    from app.database import get_db
    from app.main import app

    user = await _make_user(session, email="owner-queue@test.com", plan_tier="trial")
    inbox = await make_inbox(session, email="sender@test.com")
    inbox.owner_id = user.id
    campaign = await make_campaign(session, name="Followup")
    campaign.owner_id = user.id
    await make_sequence(session, campaign.id, position=0)
    await make_sequence(session, campaign.id, position=1, wait_days_after_previous=2)

    # Create a completed lead with only Seq 0 sent so Seq 1 should reopen
    lead = await make_lead(session, email="lead-reopen@test.com")
    lead.owner_id = user.id
    await make_email_log(session, lead.id, campaign.id, inbox_id=inbox.id, sequence_index=0)
    cl = await make_campaign_lead(session, campaign.id, lead.id)
    cl.enrollment_status = "completed"
    await session.flush()

    # Simulate contact cap full (500 active contacts on trial)
    monkeypatch.setattr(
        "app.billing.count_user_active_contacts",
        AsyncMock(return_value=500),
    )
    enqueued = []

    async def _fake_enqueue(cid, _bg):
        enqueued.append(cid)

    monkeypatch.setattr("app.routers.schedule.enqueue_campaign_recalculate", _fake_enqueue)

    async def _override_user():
        return user

    async def _override_db():
        yield session

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_db] = _override_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.post(f"/api/campaigns/{campaign.id}/recalculate-queue")
            assert res.status_code == 200, res.text
            body = res.json()
            assert body == {"queued": True, "reopened": 1}
            assert res.headers.get("X-Request-ID")
            assert enqueued == [campaign.id]
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_recalculate_campaign_queue_blocks_expired_plan_and_cross_tenant(
    session, monkeypatch
):
    from app.auth import get_current_user
    from app.database import get_db
    from app.main import app

    owner = await _make_user(session, email="expired-owner@test.com", expired=True)
    other = await _make_user(session, email="other-tenant@test.com", plan_tier="trial")
    campaign = await make_campaign(session, name="Owned Campaign")
    campaign.owner_id = owner.id
    await session.flush()

    monkeypatch.setattr("app.routers.schedule.enqueue_campaign_recalculate", AsyncMock())

    current = {"user": owner}

    async def _override_user():
        return current["user"]

    async def _override_db():
        yield session

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_db] = _override_db
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Expired owner gets clean 402 payment required
            res_exp = await client.post(f"/api/campaigns/{campaign.id}/recalculate-queue")
            assert res_exp.status_code == 402
            assert "expired" in res_exp.json()["detail"].lower()

            # Cross-tenant user gets 404 on queue, summary, sent, and recalculate-queue
            current["user"] = other
            for method, path in (
                ("POST", f"/api/campaigns/{campaign.id}/recalculate-queue"),
                ("GET", f"/api/campaigns/{campaign.id}/queue?page=1&page_size=20"),
                ("GET", f"/api/campaigns/{campaign.id}/queue/summary"),
                ("GET", f"/api/campaigns/{campaign.id}/sent/page?page=1&page_size=20"),
            ):
                r = await client.request(method, path)
                assert r.status_code == 404, f"{method} {path} returned {r.status_code}"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_request_id_and_safe_json_500_handler(monkeypatch):
    from fastapi import APIRouter
    from app.main import app

    probe = APIRouter()

    @probe.get("/api/__test_boom_probe")
    async def _boom():
        raise RuntimeError("secret-db-password-must-not-leak")

    # Insert before SPA catch-all so HTTP GET matches this route cleanly
    app.include_router(probe)
    # Move newly added route before /{full_path:path}
    boom_route = app.router.routes.pop()
    for i, r in enumerate(app.router.routes):
        if getattr(r, "path", None) == "/{full_path:path}":
            app.router.routes.insert(i, boom_route)
            break

    try:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/__test_boom_probe", headers={"X-Request-ID": "req-abc-123"})
            assert res.status_code == 500
            assert res.headers.get("X-Request-ID") == "req-abc-123"
            body = res.json()
            assert body == {"detail": "Internal server error", "request_id": "req-abc-123"}
            assert "secret-db-password-must-not-leak" not in res.text
    finally:
        app.router.routes.remove(boom_route)
