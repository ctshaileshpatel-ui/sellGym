"""SRE resilience tests for public /healthz endpoints, scheduler catch-up, and atomic slot locking."""

import asyncio
import logging
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import database as db_mod
from app import jobs as jobs_mod
from app.main import _HealthzAccessFilter, app
from app.models import EmailLog, GmailAccount, Inbox, QueueSlot, SchedulerHeartbeat
from app.sender import SendResult
from tests.conftest import (
    make_campaign,
    make_campaign_inbox,
    make_campaign_lead,
    make_email_log,
    make_inbox,
    make_lead,
    make_queue_slot,
    make_sequence,
)


class _SessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        return None


@pytest.fixture(autouse=True)
def _reset_healthz_state():
    jobs_mod._pending_slot_ids.clear()
    jobs_mod._overdue_scan_cursor = None
    prev_scan = jobs_mod._last_slot_scan_at
    yield
    jobs_mod._pending_slot_ids.clear()
    jobs_mod._overdue_scan_cursor = None
    jobs_mod._last_slot_scan_at = prev_scan


# ---------------------------------------------------------------------------
# Public /healthz and /healthz/deep tests
# ---------------------------------------------------------------------------


def test_healthz_get_and_head_unauthenticated_and_not_spa(engine):
    with TestClient(app) as client:
        resp_get = client.get("/healthz")
        assert resp_get.status_code == 200
        assert resp_get.json() == {"status": "ok"}
        assert "no-store" in resp_get.headers.get("cache-control", "")
        assert "text/html" not in resp_get.headers.get("content-type", "")

        resp_head = client.head("/healthz")
        assert resp_head.status_code == 200
        assert "no-store" in resp_head.headers.get("cache-control", "")


def test_healthz_access_log_filter_suppresses_info_spam():
    flt = _HealthzAccessFilter()
    rec_get = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '1.2.3.4 - "GET /healthz HTTP/1.1" 200', (), None)
    rec_head = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '1.2.3.4 - "HEAD /healthz HTTP/1.1" 200', (), None)
    rec_deep = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '1.2.3.4 - "GET /healthz/deep HTTP/1.1" 200', (), None)

    assert flt.filter(rec_get) is False
    assert flt.filter(rec_head) is False
    assert flt.filter(rec_deep) is True


def test_healthz_deep_healthy_and_unhealthy_states(engine, monkeypatch):
    with TestClient(app) as client:
        now_utc = datetime(2026, 3, 2, 12, 0)
        monkeypatch.setattr(jobs_mod.time_provider, "utcnow", lambda: now_utc)
        monkeypatch.setattr(jobs_mod, "_last_slot_scan_at", now_utc - timedelta(seconds=30))

        resp = client.get("/healthz/deep")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["database"] is True
        assert data["scheduler"] is True
        assert data["scan_recent"] is True
        assert set(data.keys()) == {"ok", "database", "scheduler", "scan_recent", "last_scan_at"}

        # 1) Stale last_scan_at (> 3 minutes) -> 503
        monkeypatch.setattr(jobs_mod, "_last_slot_scan_at", now_utc - timedelta(minutes=4))
        resp_stale = client.get("/healthz/deep")
        assert resp_stale.status_code == 503
        assert resp_stale.json()["scan_recent"] is False
        assert resp_stale.json()["ok"] is False

        # Restore recent scan
        monkeypatch.setattr(jobs_mod, "_last_slot_scan_at", now_utc - timedelta(seconds=10))

        # 2) Scheduler stopped -> 503
        class _StoppedSched:
            running = False

        monkeypatch.setattr(app.state, "schedule", _StoppedSched())
        resp_sched = client.get("/healthz/deep")
        assert resp_sched.status_code == 503
        assert resp_sched.json()["scheduler"] is False
        assert resp_sched.json()["ok"] is False

        # 3) Database failing -> 503
        class _BrokenSessionCtx:
            async def __aenter__(self):
                raise RuntimeError("db unavailable")

            async def __aexit__(self, exc_type, exc, tb):
                return None

        monkeypatch.setattr(db_mod, "AsyncSessionLocal", lambda: _BrokenSessionCtx())
        resp_db = client.get("/healthz/deep")
        assert resp_db.status_code == 503
        assert resp_db.json()["database"] is False
        assert resp_db.json()["ok"] is False


# ---------------------------------------------------------------------------
# Overdue slot catch-up, daily caps, spacing, and window roll-forward
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_overdue_catchup_respects_daily_cap_and_spacing(session, monkeypatch):
    # Monday 2026-03-02 10:00 UTC (inside 09:00-17:00 window)
    now = datetime(2026, 3, 2, 10, 0)
    monkeypatch.setattr(jobs_mod.time_provider, "now", lambda: now)
    monkeypatch.setattr(jobs_mod.time_provider, "utcnow", lambda: now)
    monkeypatch.setattr(jobs_mod, "AsyncSessionLocal", lambda: _SessionCtx(session))
    monkeypatch.setattr(jobs_mod.random, "randint", lambda a, b: 0)

    inbox = await make_inbox(
        session,
        email="catchup@test.com",
        max_emails_per_day=2,
        wait_minutes_between=10,
    )
    campaign = await make_campaign(
        session,
        name="Catchup",
        sending_days=[0, 1, 2, 3, 4],
        sending_hours_start="09:00",
        sending_hours_end="17:00",
    )
    await make_sequence(session, campaign.id, position=0)
    await make_campaign_inbox(session, campaign.id, inbox.id)

    slots = []
    for i in range(3):
        lead = await make_lead(session, email=f"lead{i}@test.com")
        cl = await make_campaign_lead(session, campaign.id, lead.id)
        if i == 0:
            # Already 1 email sent today -> only 1 more remaining in daily cap=2
            await make_email_log(
                session,
                lead.id,
                campaign.id,
                inbox_id=inbox.id,
                sent_at=now - timedelta(minutes=25),
            )
        slot = await make_queue_slot(
            session,
            cl.id,
            inbox.id,
            scheduled_date=now - timedelta(minutes=20 - i),
            position_in_day=i + 1,
        )
        slots.append(slot)
    await session.flush()

    dispatched: list[int] = []
    tasks = []

    async def fake_dispatch(slot_id, delay):
        dispatched.append(slot_id)

    def capture_task(coro):
        t = asyncio.get_running_loop().create_task(coro)
        tasks.append(t)
        return t

    monkeypatch.setattr(jobs_mod, "_dispatch_slot", fake_dispatch)
    monkeypatch.setattr(jobs_mod.asyncio, "create_task", capture_task)

    await jobs_mod.run_startup_slot_catchup()
    for t in tasks:
        await t

    await session.refresh(slots[0])
    await session.refresh(slots[1])
    await session.refresh(slots[2])

    # Slot 0 stays immediately due today; Slot 1 overflows daily cap (2/day) so moves
    # to next day window start (Tuesday 09:00); Slot 2 is spaced +10 min after Slot 1!
    assert dispatched == [slots[0].id]
    assert slots[0].scheduled_date <= now
    assert slots[1].scheduled_date == datetime(2026, 3, 3, 9, 0)
    assert slots[2].scheduled_date == datetime(2026, 3, 3, 9, 10)


@pytest.mark.asyncio
async def test_overdue_slot_outside_window_moves_to_next_valid_window(session, monkeypatch):
    # Monday 2026-03-02 18:30 UTC (after 17:00 window closed)
    now = datetime(2026, 3, 2, 18, 30)
    monkeypatch.setattr(jobs_mod.time_provider, "now", lambda: now)
    monkeypatch.setattr(jobs_mod.time_provider, "utcnow", lambda: now)
    monkeypatch.setattr(jobs_mod, "AsyncSessionLocal", lambda: _SessionCtx(session))
    monkeypatch.setattr(jobs_mod.random, "randint", lambda a, b: 0)

    inbox = await make_inbox(session, email="window@test.com", wait_minutes_between=5)
    campaign = await make_campaign(
        session,
        name="WindowRoll",
        sending_days=[0, 1, 2, 3, 4],
        sending_hours_start="09:00",
        sending_hours_end="17:00",
    )
    await make_sequence(session, campaign.id, position=0)
    lead = await make_lead(session, email="afterhours@test.com")
    cl = await make_campaign_lead(session, campaign.id, lead.id)
    slot = await make_queue_slot(
        session,
        cl.id,
        inbox.id,
        scheduled_date=datetime(2026, 3, 2, 16, 45),
    )
    await session.flush()

    await jobs_mod.run_slot_scan_job()
    await session.refresh(slot)

    # Not dropped, moved cleanly to Tuesday 09:00 UTC
    assert slot.status == "scheduled"
    assert slot.scheduled_date == datetime(2026, 3, 3, 9, 0)


# ---------------------------------------------------------------------------
# Concurrent atomic claiming + stuck-state recovery + scan retry backoff
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_scans_never_double_send_same_slot(engine, monkeypatch):
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(jobs_mod, "AsyncSessionLocal", maker)

    now = datetime(2026, 3, 2, 12, 0)
    monkeypatch.setattr(jobs_mod.time_provider, "now", lambda: now)
    monkeypatch.setattr(jobs_mod.time_provider, "utcnow", lambda: now)

    async with maker() as setup_sess:
        inbox = await make_inbox(setup_sess, email="concurrent@test.com", wait_minutes_between=0)
        setup_sess.add(
            GmailAccount(
                inbox_id=inbox.id,
                google_email=inbox.email,
                access_token="tok",
                refresh_token="ref",
            )
        )
        campaign = await make_campaign(
            setup_sess,
            name="Concurrent",
            sending_days=[0, 1, 2, 3, 4, 5, 6],
            sending_hours_start="00:00",
            sending_hours_end="23:59",
        )
        await make_sequence(setup_sess, campaign.id, position=0, subject="Hi", body="Body")
        await make_campaign_inbox(setup_sess, campaign.id, inbox.id)
        lead = await make_lead(setup_sess, email="target@test.com")
        cl = await make_campaign_lead(setup_sess, campaign.id, lead.id)
        slot = await make_queue_slot(
            setup_sess,
            cl.id,
            inbox.id,
            scheduled_date=now - timedelta(minutes=5),
        )
        await setup_sess.commit()
        slot_id = slot.id
        inbox_id = inbox.id

    send_calls = 0

    async def fake_send_email(**kwargs):
        nonlocal send_calls
        send_calls += 1
        await asyncio.sleep(0.02)
        return SendResult(message_id=f"<msg-{send_calls}@test>")

    monkeypatch.setattr(jobs_mod, "send_email", fake_send_email)

    # Bypass the in-process inbox lock cleanly to simulate two overlapping workers racing on DB claim
    await asyncio.gather(
        jobs_mod._send_slot_job_unlocked(slot_id),
        jobs_mod._send_slot_job_unlocked(slot_id),
    )

    assert send_calls == 1
    async with maker() as verify_sess:
        log_count = await verify_sess.scalar(
            select(func.count(EmailLog.id)).where(EmailLog.inbox_id == inbox_id)
        )
        remaining_slot = await verify_sess.get(QueueSlot, slot_id)
        assert log_count == 1
        assert remaining_slot is None


@pytest.mark.asyncio
async def test_stuck_sending_slot_recovered_after_10_minutes(session, monkeypatch):
    now = datetime(2026, 3, 2, 12, 0)
    monkeypatch.setattr(jobs_mod.time_provider, "now", lambda: now)
    monkeypatch.setattr(jobs_mod.time_provider, "utcnow", lambda: now)

    inbox = await make_inbox(session, email="stuck@test.com")
    campaign = await make_campaign(session, name="Stuck")
    await make_sequence(session, campaign.id, position=0)
    lead = await make_lead(session, email="stucklead@test.com")
    cl = await make_campaign_lead(session, campaign.id, lead.id)
    stuck_slot = await make_queue_slot(
        session,
        cl.id,
        inbox.id,
        scheduled_date=now - timedelta(minutes=20),
    )
    stuck_slot.status = "sending"
    stuck_slot.processing_started_at = now - timedelta(minutes=11)
    await session.flush()

    recovered = await jobs_mod._recover_stuck_sending_slots(session, now)
    await session.refresh(stuck_slot)

    assert recovered == 1
    assert stuck_slot.status == "scheduled"
    assert stuck_slot.processing_started_at is None


@pytest.mark.asyncio
async def test_slot_scan_retries_on_transient_db_error(session, monkeypatch):
    from sqlalchemy.exc import OperationalError

    now = datetime(2026, 3, 2, 12, 0)
    monkeypatch.setattr(jobs_mod.time_provider, "now", lambda: now)
    monkeypatch.setattr(jobs_mod.time_provider, "utcnow", lambda: now)

    sleep_calls: list[float] = []

    async def fake_sleep(secs):
        sleep_calls.append(secs)

    monkeypatch.setattr(jobs_mod.asyncio, "sleep", fake_sleep)

    attempts = 0

    class _FlakySessionCtx:
        async def __aenter__(self):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise OperationalError("SELECT 1", {}, Exception("transient disconnect"))
            return session

        async def __aexit__(self, exc_type, exc, tb):
            return None

    monkeypatch.setattr(jobs_mod, "AsyncSessionLocal", lambda: _FlakySessionCtx())

    await jobs_mod.run_slot_scan_job()

    assert attempts == 2
    assert sleep_calls == [0.5]
    assert jobs_mod.get_last_slot_scan_at() == now
    hb = await session.get(SchedulerHeartbeat, 1)
    assert hb is not None
    assert hb.last_scan_at == now
