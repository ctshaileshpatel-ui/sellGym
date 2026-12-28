"""Comprehensive tests for Priorities 1-5 (Campaign Approval, Admin Lead Finder & Geo, Prospect-Local TZ + DST, Reply Classification, Open Tracking Accuracy)."""
from __future__ import annotations

import datetime as dt
import json
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import database as adb
from app.auth import create_access_token, hash_password
from app.jobs import _in_sending_window, _next_sending_window_start
from app.lead_finder.location import resolve_country_and_timezone, resolve_effective_lead_timezone
from app.main import app
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    EmailLog,
    EmailOpen,
    Inbox,
    Lead,
    LeadReply,
    QueueSlot,
    Sequence,
    User,
)
from app.queue_logic import reserve_slots_for_lead
from app.reply_classification import classify_reply_deterministic


async def _mk_user(username: str, email: str, *, is_admin: bool = False) -> tuple[User, str]:
    async with adb.AsyncSessionLocal() as db:
        u = User(
            username=username,
            email=email,
            password_hash=hash_password("StrongPass123!"),
            role="admin" if is_admin else "user",
            is_admin=is_admin,
            is_active=True,
            plan_tier="admin_unlimited" if is_admin else "trial",
            plan_expires_at=None if is_admin else dt.datetime.utcnow() + dt.timedelta(days=14),
            max_inboxes=9999 if is_admin else 2,
        )
        db.add(u)
        await db.commit()
        await db.refresh(u)
        return u, create_access_token(u.id, u.role)


# ── PRIORITY 1: Campaign Start Approval Gate ─────────────────────────────────


@pytest.mark.asyncio
async def test_campaign_approval_gate_and_version_invalidation(engine):
    u, tok = await _mk_user("p1_owner", "p1@example.com")
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {tok}"}

    async with adb.AsyncSessionLocal() as db:
        inbox = Inbox(owner_id=u.id, email="sender@example.com", max_emails_per_day=50, wait_minutes_between=1, paused=False)
        lead = Lead(owner_id=u.id, email="prospect@target.io", name="Sam", status="active")
        db.add_all([inbox, lead])
        await db.commit()
        inbox_id, lead_id = inbox.id, lead.id

    # 1. Created campaign starts as DRAFT, paused=True, approved_version=None
    r_create = client.post(
        "/api/campaigns",
        headers=hdr,
        json={
            "name": "Safety Gate Campaign",
            "inbox_ids": [inbox_id],
            "timezone": "Asia/Kolkata",
            "sending_hours_start": "09:00",
            "sending_hours_end": "18:00",
            "schedule_mode": "prospect_local_timezone",
            "fallback_timezone": "America/New_York",
        },
    )
    assert r_create.status_code in (200, 201), r_create.text
    camp_data = r_create.json()
    cid = camp_data["id"]
    assert camp_data["paused"] is True
    assert camp_data["approval_status"] == "DRAFT"
    assert camp_data["config_version"] == 1
    assert camp_data["approved_version"] is None
    assert camp_data["schedule_mode"] == "prospect_local_timezone"
    assert camp_data["fallback_timezone"] == "America/New_York"

    # 2. Direct PATCH paused=False rejected without explicit /start approval
    r_bypass = client.patch(f"/api/campaigns/{cid}", headers=hdr, json={"paused": False})
    assert r_bypass.status_code == 400

    # Add sequence step + enroll lead while DRAFT -> ZERO QueueSlots may be reserved!
    r_seq = client.post(
        f"/api/campaigns/{cid}/sequences",
        headers=hdr,
        json={"position": 0, "subject": "Hi {{first_name}}", "body": "Quick note", "wait_days_after_previous": 0},
    )
    assert r_seq.status_code in (200, 201), r_seq.text

    r_add = client.post(
        f"/api/campaigns/{cid}/leads",
        headers=hdr,
        json=[{"email": "prospect@target.io", "name": "Sam"}],
    )
    assert r_add.status_code == 200

    async with adb.AsyncSessionLocal() as db:
        slot_cnt = await db.scalar(
            select(func.count(QueueSlot.id))
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .where(CampaignLead.campaign_id == cid)
        )
        assert slot_cnt == 0

    # 3. Approval summary before /start returns full confirmation details
    r_sum = client.get(f"/api/campaigns/{cid}/approval-summary", headers=hdr)
    assert r_sum.status_code == 200
    sum_j = r_sum.json()
    assert sum_j["total_leads"] == 1
    assert sum_j["sequence_steps"] == 1
    assert sum_j["active_inboxes"] == 1
    assert sum_j["ready"] is True

    # 4. Unconfirmed /start fails (400), confirmed /start approves & reserves queue
    assert client.post(f"/api/campaigns/{cid}/start", headers=hdr, json={"confirm": False}).status_code == 400
    r_start = client.post(f"/api/campaigns/{cid}/start", headers=hdr, json={"confirm": True})
    assert r_start.status_code == 200, r_start.text
    started = r_start.json()
    assert started["paused"] is False
    assert started["approval_status"] == "APPROVED"
    assert started["approved_version"] == started["config_version"]

    async with adb.AsyncSessionLocal() as db:
        slot_cnt_after = await db.scalar(
            select(func.count(QueueSlot.id))
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .where(CampaignLead.campaign_id == cid)
        )
        assert slot_cnt_after >= 1

    # 5. Editing sequence invalidates prior approval -> reverts to PENDING_APPROVAL & clears queue
    seq_id = r_seq.json()["id"]
    r_edit_seq = client.patch(
        f"/api/campaigns/{cid}/sequences/{seq_id}",
        headers=hdr,
        json={"subject": "Edited subject requires re-approval"},
    )
    assert r_edit_seq.status_code == 200
    r_get = client.get(f"/api/campaigns/{cid}", headers=hdr).json()
    assert r_get["paused"] is True
    assert r_get["approval_status"] == "PENDING_APPROVAL"
    assert r_get["config_version"] >= 2
    assert r_get["approved_version"] is None

    async with adb.AsyncSessionLocal() as db:
        slot_cnt_inv = await db.scalar(
            select(func.count(QueueSlot.id))
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .where(CampaignLead.campaign_id == cid)
        )
        assert slot_cnt_inv == 0

    # 6. Re-start approves new version, then /cancel revokes sending permanently
    assert client.post(f"/api/campaigns/{cid}/start", headers=hdr, json={"confirm": True}).status_code == 200
    r_cancel = client.post(f"/api/campaigns/{cid}/cancel", headers=hdr)
    assert r_cancel.status_code == 200
    assert r_cancel.json()["approval_status"] == "CANCELLED"
    assert r_cancel.json()["paused"] is True


# ── PRIORITY 2: Mandatory Country/Timezone Detection (No TLD Guessing) ───────


def test_deterministic_country_and_timezone_no_tld_guessing():
    # India evidence -> IN / Asia/Kolkata
    loc_in = resolve_country_and_timezone(address_text="Koramangala 4th Block, Bengaluru, Karnataka, India")
    assert loc_in.country_code == "IN"
    assert loc_in.iana_timezone == "Asia/Kolkata"
    assert loc_in.timezone_confidence == "high"

    # US California -> America/Los_Angeles
    loc_ca = resolve_country_and_timezone(explicit_country="United States", explicit_region="CA", explicit_city="San Francisco")
    assert loc_ca.country_code == "US"
    assert loc_ca.iana_timezone == "America/Los_Angeles"

    # US Texas -> America/Chicago
    loc_tx = resolve_country_and_timezone(explicit_country="USA", explicit_region="TX", explicit_city="Austin")
    assert loc_tx.iana_timezone == "America/Chicago"

    # US New York -> America/New_York
    loc_ny = resolve_country_and_timezone(address_text="New York, NY 10001")
    assert loc_ny.country_code == "US"
    assert loc_ny.iana_timezone == "America/New_York"

    # UAE -> Asia/Dubai
    loc_ae = resolve_country_and_timezone(address_text="Business Bay, Dubai, UAE")
    assert loc_ae.country_code == "AE"
    assert loc_ae.iana_timezone == "Asia/Dubai"

    # Never guess from domain TLD (.com or .in with empty address evidence -> unknown)
    loc_unk = resolve_country_and_timezone(evidence_url="https://acme-unknown.com/contact")
    assert loc_unk.country_code is None
    assert loc_unk.iana_timezone is None
    assert loc_unk.timezone_confidence == "unknown"


# ── PRIORITY 3: Prospect-Local Timezone Scheduling & DST ──────────────────────


@pytest.mark.asyncio
async def test_prospect_local_timezone_scheduling_and_dst_conversion(engine):
    u, _ = await _mk_user("p3_owner", "p3@example.com")

    async with adb.AsyncSessionLocal() as db:
        inbox = Inbox(owner_id=u.id, email="tz@example.com", max_emails_per_day=50, wait_minutes_between=1, max_jitter_seconds=0, paused=False)
        camp = Campaign(
            owner_id=u.id,
            name="Prospect Local TZ",
            paused=False,
            status="active",
            approval_status="APPROVED",
            config_version=1,
            approved_version=1,
            timezone="UTC",
            schedule_mode="prospect_local_timezone",
            fallback_timezone="America/New_York",
            sending_days=[0, 1, 2, 3, 4],
            sending_hours_start="09:00",
            sending_hours_end="17:00",
        )
        lead_in = Lead(owner_id=u.id, email="ind@example.in", timezone="Asia/Kolkata", country_code="IN", status="active")
        lead_ny = Lead(owner_id=u.id, email="ny@example.com", timezone="America/New_York", country_code="US", status="active")
        lead_unk = Lead(owner_id=u.id, email="unk@example.com", timezone=None, status="active")
        db.add_all([inbox, camp, lead_in, lead_ny, lead_unk])
        await db.flush()

        seq = Sequence(campaign_id=camp.id, position=0, subject="Hi", body="Body", wait_days_after_previous=0)
        cl_in = CampaignLead(campaign_id=camp.id, lead_id=lead_in.id, enrollment_status="active")
        cl_ny = CampaignLead(campaign_id=camp.id, lead_id=lead_ny.id, enrollment_status="active")
        cl_unk = CampaignLead(campaign_id=camp.id, lead_id=lead_unk.id, enrollment_status="active")
        db.add_all([seq, cl_in, cl_ny, cl_unk])
        await db.flush()

        # Unknown lead falls back cleanly to campaign.fallback_timezone
        assert resolve_effective_lead_timezone(camp, lead_in) == "Asia/Kolkata"
        assert resolve_effective_lead_timezone(camp, lead_ny) == "America/New_York"
        assert resolve_effective_lead_timezone(camp, lead_unk) == "America/New_York"

        # Window verification before DST jump (2026-03-06 is EST = UTC-5; 09:00 EST = 14:00 UTC)
        assert _in_sending_window(dt.datetime(2026, 3, 6, 14, 5), camp, lead=lead_ny) is True
        assert _in_sending_window(dt.datetime(2026, 3, 6, 13, 5), camp, lead=lead_ny) is False

        # Window verification after US DST spring forward (2026-03-09 is EDT = UTC-4; 09:00 EDT = 13:00 UTC)
        assert _in_sending_window(dt.datetime(2026, 3, 9, 13, 5), camp, lead=lead_ny) is True
        # India 09:00 IST = 03:30 UTC (not 13:00 UTC — outside 17:00 IST = 11:30 UTC!)
        assert _in_sending_window(dt.datetime(2026, 3, 9, 4, 0), camp, lead=lead_in) is True
        assert _in_sending_window(dt.datetime(2026, 3, 9, 13, 5), camp, lead=lead_in) is False

        # _next_sending_window_start honors EST vs EDT automatically
        nxt_est = _next_sending_window_start(dt.datetime(2026, 3, 6, 12, 0), camp, lead=lead_ny)
        assert nxt_est == dt.datetime(2026, 3, 6, 14, 0)
        nxt_edt = _next_sending_window_start(dt.datetime(2026, 3, 9, 12, 0), camp, lead=lead_ny)
        assert nxt_edt == dt.datetime(2026, 3, 9, 13, 0)

        # Schedule future day slots for India vs NY lead on same inbox -> valid UTC times inside respective local windows
        cache: dict = {}
        target_future_day = dt.date(2026, 3, 9)
        await reserve_slots_for_lead(
            db, cl_in.id, camp, [(inbox.id, inbox, 1)], [seq], lead_id=lead_in.id, start_date=target_future_day, cache=cache, lead=lead_in
        )
        await reserve_slots_for_lead(
            db, cl_ny.id, camp, [(inbox.id, inbox, 1)], [seq], lead_id=lead_ny.id, start_date=target_future_day, cache=cache, lead=lead_ny
        )
        await db.flush()

        s_in = await db.scalar(select(QueueSlot.scheduled_date).where(QueueSlot.campaign_lead_id == cl_in.id))
        s_ny = await db.scalar(select(QueueSlot.scheduled_date).where(QueueSlot.campaign_lead_id == cl_ny.id))
        assert s_in is not None and s_ny is not None
        # Convert stored naive UTC back to each prospect's local timezone and verify >=09:00 and <=17:00
        in_local = s_in.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo("Asia/Kolkata"))
        ny_local = s_ny.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo("America/New_York"))
        assert 9 <= in_local.hour <= 17
        assert 9 <= ny_local.hour <= 17


# ── PRIORITY 4: Reply Classification & Analytics Accuracy ─────────────────────


@pytest.mark.asyncio
async def test_reply_classification_all_categories_and_human_only_analytics(engine):
    # Deterministic tests for all 8 classes
    assert classify_reply_deterministic(from_email="alex@co.com", subject="Re: Proposal", text_body="Sounds good, Tuesday at 2pm works.").classification == "HUMAN_REPLY"
    assert classify_reply_deterministic(from_email="alex@co.com", subject="Automatic reply: OOO", text_body="I am out of office until Monday.", raw_headers={"Auto-Submitted": "auto-replied"}).classification == "OUT_OF_OFFICE"
    assert classify_reply_deterministic(from_email="support@co.com", subject="Request received [#4819]", text_body="Thank you for contacting us, we have received your email.", raw_headers={"Auto-Submitted": "auto-generated"}).classification == "AUTOMATED_REPLY"
    assert classify_reply_deterministic(from_email="mailer-daemon@mx.com", subject="Mail Delivery Delay", text_body="451 4.4.1 Temporary lookup failure; delivery delayed.").classification == "DELIVERY_FAILURE"
    assert classify_reply_deterministic(from_email="mailer-daemon@mx.com", subject="Undeliverable", text_body="550 5.1.1 The email account does not exist.").classification == "BOUNCE"
    assert classify_reply_deterministic(from_email="mailer-daemon@mx.com", subject="Delivery Status Notification", text_body="550 5.7.1 Message blocked by policy rejection Spamhaus.").classification == "MAIL_BLOCKED"
    assert classify_reply_deterministic(from_email="alex@co.com", subject="Re: Intro", text_body="Please unsubscribe me from your list.").classification == "UNSUBSCRIBE"
    assert classify_reply_deterministic(from_email="alex@co.com", subject="", text_body="").classification == "UNKNOWN"

    # Analytics summary counts ONLY HUMAN_REPLY while breakdown shows all classes
    u, tok = await _mk_user("p4_owner", "p4@example.com")
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {tok}"}

    async with adb.AsyncSessionLocal() as db:
        camp = Campaign(owner_id=u.id, name="Reply Accuracy", paused=False, status="active", approval_status="APPROVED", config_version=1, approved_version=1)
        inbox = Inbox(owner_id=u.id, email="racc@example.com")
        l1 = Lead(owner_id=u.id, email="human@co.com")
        l2 = Lead(owner_id=u.id, email="ooo@co.com")
        l3 = Lead(owner_id=u.id, email="auto@co.com")
        l4 = Lead(owner_id=u.id, email="unsub@co.com")
        db.add_all([camp, inbox, l1, l2, l3, l4])
        await db.flush()

        for ld, int_st in ((l1, None), (l2, "out_of_office"), (l3, "auto_reply"), (l4, None)):
            db.add(CampaignLead(campaign_id=camp.id, lead_id=ld.id, enrollment_status="unsubscribed" if ld == l4 else "contacted", interest_status=int_st))
            db.add(EmailLog(campaign_id=camp.id, lead_id=ld.id, inbox_id=inbox.id, sequence_index=0, subject="Hi", sent_at=dt.datetime(2026, 12, 10, 10, 0)))

        db.add_all([
            LeadReply(lead_id=l1.id, campaign_id=camp.id, replied_at=dt.datetime(2026, 12, 10, 11, 0), classification="HUMAN_REPLY"),
            LeadReply(lead_id=l2.id, campaign_id=camp.id, replied_at=dt.datetime(2026, 12, 10, 11, 5), classification="OUT_OF_OFFICE"),
            LeadReply(lead_id=l3.id, campaign_id=camp.id, replied_at=dt.datetime(2026, 12, 10, 11, 10), classification="AUTOMATED_REPLY"),
            LeadReply(lead_id=l4.id, campaign_id=camp.id, replied_at=dt.datetime(2026, 12, 10, 11, 15), classification="UNSUBSCRIBE"),
        ])
        await db.commit()
        cid = camp.id

    sum_res = client.get(f"/api/analytics/summary?start_date=2026-12-10&end_date=2026-12-10&campaign_id={cid}", headers=hdr)
    assert sum_res.status_code == 200
    assert sum_res.json()[0]["total_replies"] == 1  # HUMAN_REPLY ONLY!

    bd_res = client.get(f"/api/analytics/breakdown?start_date=2026-12-10&end_date=2026-12-10&campaign_id={cid}", headers=hdr)
    assert bd_res.status_code == 200
    bd = bd_res.json()
    assert bd["replies"]["HUMAN_REPLY"] == 1
    assert bd["replies"]["OUT_OF_OFFICE"] == 1
    assert bd["replies"]["AUTOMATED_REPLY"] == 1
    assert bd["replies"]["UNSUBSCRIBE"] == 1


# ── PRIORITY 5: Email Open Tracking Accuracy ─────────────────────────────────


@pytest.mark.asyncio
async def test_email_open_tracking_excludes_sender_and_classifies_proxies_vs_humans(engine):
    u, tok = await _mk_user("p5_owner", "p5@example.com")
    client = TestClient(app)

    async with adb.AsyncSessionLocal() as db:
        camp = Campaign(owner_id=u.id, name="Open Accuracy", paused=False, status="active", approval_status="APPROVED", config_version=1, approved_version=1)
        inbox = Inbox(owner_id=u.id, email="openacc@example.com")
        lead = Lead(owner_id=u.id, email="reader@co.com")
        db.add_all([camp, inbox, lead])
        await db.flush()
        el = EmailLog(
            campaign_id=camp.id,
            lead_id=lead.id,
            inbox_id=inbox.id,
            sequence_index=0,
            subject="Hello",
            open_token="tok-open-acc-1",
            sent_at=dt.datetime.utcnow() - dt.timedelta(minutes=5),
        )
        db.add(el)
        await db.commit()
        el_id = el.id
        cid = camp.id

    # 1. Authenticated sender open pixel load is excluded
    r_sender = client.get("/o/tok-open-acc-1", headers={"Authorization": f"Bearer {tok}", "User-Agent": "Mozilla/5.0 Chrome/120.0"})
    assert r_sender.status_code == 200

    # 2. Preview query / internal app referer loads are excluded
    r_preview = client.get("/o/tok-open-acc-1?preview=1", headers={"User-Agent": "Mozilla/5.0 Chrome/120.0"})
    assert r_preview.status_code == 200
    r_ref = client.get("/o/tok-open-acc-1", headers={"Referer": "https://app.sellgym.in/campaigns/1", "User-Agent": "Mozilla/5.0 Chrome/120.0"})
    assert r_ref.status_code == 200

    async with adb.AsyncSessionLocal() as db:
        assert await db.scalar(select(func.count(EmailOpen.id)).where(EmailOpen.email_log_id == el_id)) == 0

    # 3. GoogleImageProxy fetch -> AUTOMATED_OR_PROXY
    from app import time as time_provider
    r_proxy = client.get("/o/tok-open-acc-1", headers={"User-Agent": "Mozilla/5.0 (via ggpht.com GoogleImageProxy)"})
    assert r_proxy.status_code == 200

    # Advance clock past TRACKING_DEDUPE_SECONDS (5s) for repeat open from human browser client -> HUMAN_LIKELY
    orig_utcnow = time_provider.utcnow
    client.app  # ensure app ref
    monkeypatch_time = dt.datetime.utcnow() + dt.timedelta(seconds=30)
    time_provider.utcnow = lambda: monkeypatch_time  # type: ignore[assignment]
    try:
        r_human = client.get("/o/tok-open-acc-1", headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"})
        assert r_human.status_code == 200
    finally:
        time_provider.utcnow = orig_utcnow  # type: ignore[assignment]

    async with adb.AsyncSessionLocal() as db:
        opens = (await db.execute(select(EmailOpen).where(EmailOpen.email_log_id == el_id).order_by(EmailOpen.id.asc()))).scalars().all()
        assert len(opens) == 2
        assert opens[0].classification == "AUTOMATED_OR_PROXY"
        assert opens[0].is_unique is True
        assert opens[1].classification == "HUMAN_LIKELY"
        assert opens[1].is_unique is False

    today_str = dt.datetime.utcnow().strftime("%Y-%m-%d")
    bd_res = client.get(f"/api/analytics/breakdown?start_date={today_str}&end_date={today_str}&campaign_id={cid}", headers={"Authorization": f"Bearer {tok}"})
    assert bd_res.status_code == 200
    bd = bd_res.json()
    assert bd["opens"]["total_tracked"] == 2
    assert bd["opens"]["human_likely"] == 1
    assert bd["opens"]["automated_or_proxy"] == 1
    assert "cannot guarantee" in bd["open_tracking_disclaimer"].lower()


@pytest.mark.asyncio
async def test_razorpay_live_collection_blocked_by_default(engine, monkeypatch):
    _u, tok = await _mk_user("rzp_guard", "rzp_guard@example.com")
    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {tok}"}

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_live_blocked_123")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "rzp_live_secret_xyz")
    monkeypatch.delenv("RAZORPAY_LIVE_COLLECTION_ENABLED", raising=False)

    st = client.get("/api/billing/status", headers=hdr)
    assert st.status_code == 200
    sj = st.json()
    assert sj["checkout_mode"] == "live_blocked"
    assert sj["live_collection_blocked"] is True
    assert sj["razorpay_configured"] is False

    r_ord = client.post("/api/billing/create-order", headers=hdr, json={"plan_tier": "solo_monthly"})
    assert r_ord.status_code == 503
    r_sub = client.post("/api/billing/create-subscription", headers=hdr, json={"plan_tier": "solo_monthly"})
    assert r_sub.status_code == 503

    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_ok_123")
    st_test = client.get("/api/billing/status", headers=hdr)
    assert st_test.status_code == 200
    assert st_test.json()["checkout_mode"] == "test_only"
    assert st_test.json()["razorpay_configured"] is True


def test_postgresql_ddl_and_migration_compatibility():
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable

    dialect = postgresql.dialect()
    for table in adb.Base.metadata.sorted_tables:
        ddl_sql = str(CreateTable(table).compile(dialect=dialect))
        assert f"CREATE TABLE {table.name}" in ddl_sql
        for idx in table.indexes:
            idx_sql = str(CreateIndex(idx).compile(dialect=dialect))
            assert "CREATE" in idx_sql

    with open("app/database.py", encoding="utf-8") as fh:
        db_src = fh.read()
    pos_create_payments = db_src.find("CREATE TABLE IF NOT EXISTS payments")
    pos_alter_payments = db_src.find("ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_subscription_id")
    assert 0 < pos_create_payments < pos_alter_payments
    assert "engine.dialect.name" not in db_src.split("async def _run_migrations", 1)[1].split("async def init_db", 1)[0]


@pytest.mark.asyncio
async def test_backfill_historical_bounces_excludes_legacy_delivery_failures(engine):
    import json
    from app.models import GmailAccount, GmailMessage, GmailThread
    from app.reply_classification import (
        backfill_historical_lead_reply_classifications,
        classify_reply_deterministic,
    )

    # 1. Display-name Mail Delivery Subsystem <mailer-daemon@googlemail.com> must classify as bounce/DSN
    r_disp = classify_reply_deterministic(
        from_email="Mail Delivery Subsystem <mailer-daemon@googlemail.com>",
        subject="Delivery Status Notification (Failure)",
        text_body="Your message wasn't delivered to target@bad.example because the address couldn't be found.",
    )
    assert r_disp.classification in ("BOUNCE", "DELIVERY_FAILURE")

    u, tok = await _mk_user("bf_owner", "bf@example.com")
    async with adb.AsyncSessionLocal() as db:
        inb = Inbox(owner_id=u.id, email="sender@example.com", provider="gmail", paused=False)
        camp = Campaign(owner_id=u.id, name="Legacy Camp 8", paused=False, status="active", approval_status="APPROVED", approved_version=1)
        l_bounce = Lead(owner_id=u.id, email="bad1@invalid.example", name="Bad")
        l_human = Lead(owner_id=u.id, email="good@valid.example", name="Good")
        db.add_all([inb, camp, l_bounce, l_human])
        await db.flush()
        db.add(GmailAccount(inbox_id=inb.id, google_email="sender@example.com", access_token="a", refresh_token="r", scopes="https://www.googleapis.com/auth/gmail.send"))
        db.add_all([
            CampaignLead(campaign_id=camp.id, lead_id=l_bounce.id, enrollment_status="active"),
            CampaignLead(campaign_id=camp.id, lead_id=l_human.id, enrollment_status="replied"),
            EmailLog(lead_id=l_bounce.id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, message_id="<m1@s>", thread_id="th-bounce"),
            EmailLog(lead_id=l_human.id, campaign_id=camp.id, inbox_id=inb.id, sequence_index=0, message_id="<m2@s>", thread_id="th-human"),
            GmailThread(inbox_id=inb.id, thread_id="th-bounce", snippet="Address not found"),
            GmailThread(inbox_id=inb.id, thread_id="th-human", snippet="Sounds great"),
            GmailMessage(
                inbox_id=inb.id,
                message_id="gm-dsn-1",
                thread_id="th-bounce",
                headers_json=json.dumps([
                    {"name": "From", "value": "Mail Delivery Subsystem <mailer-daemon@googlemail.com>"},
                    {"name": "Subject", "value": "Delivery Status Notification (Failure)"},
                ]),
                snippet="550 5.1.1 The email account that you tried to reach does not exist.",
                body_plain="550 5.1.1 The email account that you tried to reach does not exist.",
            ),
            GmailMessage(
                inbox_id=inb.id,
                message_id="gm-hum-1",
                thread_id="th-human",
                headers_json=json.dumps([
                    {"name": "From", "value": "Good Prospect <good@valid.example>"},
                    {"name": "Subject", "value": "Re: Quick question"},
                ]),
                snippet="Yes let's chat Thursday.",
                body_plain="Yes let's chat Thursday.",
            ),
            # Simulate legacy migration stamping existing rows with DEFAULT 'HUMAN_REPLY'
            LeadReply(lead_id=l_bounce.id, campaign_id=camp.id, classification="HUMAN_REPLY"),
            LeadReply(lead_id=l_human.id, campaign_id=camp.id, classification="HUMAN_REPLY"),
        ])
        await db.commit()
        cid, lid_b, lid_h = camp.id, l_bounce.id, l_human.id

    async with engine.begin() as conn:
        stats = await backfill_historical_lead_reply_classifications(conn)
        assert stats["from_messages"] >= 1

    async with adb.AsyncSessionLocal() as db:
        lr_b = (await db.execute(select(LeadReply).where(LeadReply.lead_id == lid_b))).scalar_one()
        lr_h = (await db.execute(select(LeadReply).where(LeadReply.lead_id == lid_h))).scalar_one()
        cl_b = (await db.execute(select(CampaignLead).where(CampaignLead.lead_id == lid_b))).scalar_one()
        assert lr_b.classification == "BOUNCE"
        assert cl_b.enrollment_status == "bounced"
        assert lr_h.classification == "HUMAN_REPLY"

    client = TestClient(app)
    hdr = {"Authorization": f"Bearer {tok}"}
    steps_r = client.get(f"/api/campaigns/{cid}/analytics/steps", headers=hdr)
    assert steps_r.status_code == 200
    today_str = dt.datetime.utcnow().strftime("%Y-%m-%d")
    daily_r = client.get(f"/api/analytics/daily?start_date={today_str}&end_date={today_str}&campaign_id={cid}", headers=hdr)
    assert daily_r.status_code == 200
    assert sum(r["total_replies"] for r in daily_r.json()) == 1
