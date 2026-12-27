"""Tests for USD billing plans, quota enforcement, Razorpay signatures, receipts, and renewal lifecycle."""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException, Request
from sqlalchemy import select

from app import time as time_provider
from app.billing import (
    PLAN_CONFIG,
    activate_paid_plan_for_payment,
    assign_initial_trial_for_new_user,
    check_send_quota,
    compute_billing_snapshot,
    enforce_contact_quota,
    enforce_inbox_quota,
    enforce_send_quota_or_raise,
    ensure_user_billing_defaults,
    is_user_plan_expired,
    mask_email,
    run_billing_lifecycle_sweep,
    soft_pause_expired_user_campaigns,
    verify_razorpay_payment_signature,
    verify_razorpay_subscription_signature,
    verify_razorpay_webhook_signature,
)
from app.models import (
    BillingReminder,
    Campaign,
    CampaignLead,
    EmailLog,
    Inbox,
    Lead,
    Payment,
    PaymentReceipt,
    QueueSlot,
    User,
)


def test_plan_catalog_pricing_and_limits():
    assert PLAN_CONFIG["trial"]["amount_usd_cents"] == 0
    assert PLAN_CONFIG["trial"]["duration_days"] == 14
    assert PLAN_CONFIG["trial"]["max_inboxes"] == 2
    assert PLAN_CONFIG["trial"]["max_emails_limit"] == 500
    assert PLAN_CONFIG["trial"]["max_contacts_limit"] == 500

    assert PLAN_CONFIG["solo_monthly"]["amount_usd_cents"] == 2099
    assert PLAN_CONFIG["solo_monthly"]["duration_days"] == 30
    assert PLAN_CONFIG["solo_monthly"]["max_inboxes"] == 5
    assert PLAN_CONFIG["solo_monthly"]["max_emails_limit"] == 7500
    assert PLAN_CONFIG["solo_monthly"]["max_contacts_limit"] == 2500

    assert PLAN_CONFIG["solo_yearly"]["amount_usd_cents"] == 20900
    assert PLAN_CONFIG["solo_yearly"]["duration_days"] == 365
    assert PLAN_CONFIG["solo_yearly"]["max_inboxes"] == 5
    assert PLAN_CONFIG["solo_yearly"]["max_emails_limit"] == 7500
    assert PLAN_CONFIG["solo_yearly"]["max_contacts_limit"] == 2500

    assert PLAN_CONFIG["agency_monthly"]["amount_usd_cents"] == 4900
    assert PLAN_CONFIG["agency_monthly"]["duration_days"] == 30
    assert PLAN_CONFIG["agency_monthly"]["max_inboxes"] == 10
    assert PLAN_CONFIG["agency_monthly"]["max_emails_limit"] == 25000
    assert PLAN_CONFIG["agency_monthly"]["max_contacts_limit"] == 10000

    assert PLAN_CONFIG["agency_yearly"]["amount_usd_cents"] == 49000
    assert PLAN_CONFIG["agency_yearly"]["duration_days"] == 365
    assert PLAN_CONFIG["agency_yearly"]["max_inboxes"] == 10
    assert PLAN_CONFIG["agency_yearly"]["max_emails_limit"] == 25000
    assert PLAN_CONFIG["agency_yearly"]["max_contacts_limit"] == 10000

    # Legacy paid tiers retained read-only for existing customers
    assert PLAN_CONFIG["monthly"]["amount_usd_cents"] == 2099
    assert PLAN_CONFIG["yearly"]["amount_usd_cents"] == 20990
    assert "mega_3yr" not in PLAN_CONFIG


@pytest.mark.asyncio
async def test_create_order_rejects_retired_mega_plan_and_legacy_receipt_renders(session):
    from app.billing import get_plan_display_name
    from app.routers.billing import CreateOrderRequest, billing_history, create_billing_order, verify_receipt_public

    now = time_provider.utcnow()
    user = User(
        username="legacyuser",
        email="legacy@sellgym.in",
        password_hash="x",
        plan_tier="trial",
        plan_started_at=now,
        plan_expires_at=now + timedelta(days=30),
        max_inboxes=1,
    )
    session.add(user)
    await session.flush()

    with pytest.raises(HTTPException) as exc:
        await create_billing_order(CreateOrderRequest(plan_tier="mega_3yr"), db=session, user=user)
    assert exc.value.status_code == 400
    assert "no longer available" in str(exc.value.detail).lower()

    # Historical mega_3yr payment & receipt rows continue rendering cleanly
    assert get_plan_display_name("mega_3yr") == "3-Year Plan (Legacy)"
    pay = Payment(
        user_id=user.id,
        plan_tier="mega_3yr",
        amount_usd_cents=49900,
        currency="USD",
        razorpay_order_id="order_legacy_499",
        razorpay_payment_id="pay_legacy_499",
        status="captured",
        billing_period_start=now,
        billing_period_end=now + timedelta(days=1095),
    )
    session.add(pay)
    await session.flush()
    rec = PaymentReceipt(
        payment_id=pay.id,
        user_id=user.id,
        receipt_number="SG-2026-000001",
        verification_token="tok_legacy_123456",
    )
    session.add(rec)
    await session.flush()

    hist = await billing_history(db=session, user=user)
    assert hist["items"][0]["plan_name"] == "3-Year Plan (Legacy)"
    fake_req = Request({"type": "http", "method": "GET", "path": "/api/billing/verify-receipt/tok_legacy_123456", "headers": [], "client": ("127.0.0.1", 1234)})
    ver = await verify_receipt_public(fake_req, "tok_legacy_123456", db=session)
    assert ver["valid"] is True
    assert ver["plan_name"] == "3-Year Plan (Legacy)"


def test_razorpay_signatures_and_masking():
    secret = "super_secret_key_123"
    order_id = "order_AbC123"
    payment_id = "pay_XyZ789"
    valid_sig = hmac.new(
        secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    assert verify_razorpay_payment_signature(order_id, payment_id, valid_sig, secret) is True
    assert verify_razorpay_payment_signature(order_id, payment_id, valid_sig + "bad", secret) is False
    assert verify_razorpay_payment_signature(order_id, "pay_other", valid_sig, secret) is False

    body = b'{"event":"payment.captured","payload":{}}'
    wh_sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    assert verify_razorpay_webhook_signature(body, wh_sig, secret) is True
    assert verify_razorpay_webhook_signature(body + b" ", wh_sig, secret) is False

    assert mask_email("shailesh@sellgym.in") == "sh***@sellgym.in"
    assert mask_email("a@example.com") == "a***@example.com"


@pytest.mark.asyncio
async def test_inbox_quota_and_expiry_enforcement(session):
    now = time_provider.utcnow()
    user = User(
        username="trialuser",
        email="trial@sellgym.in",
        role="user",
        is_active=True,
    )
    ensure_user_billing_defaults(user, now)
    session.add(user)
    await session.flush()

    assert user.plan_tier == "trial"
    assert user.max_inboxes == 2
    assert abs((user.plan_expires_at - (now + timedelta(days=14))).total_seconds()) < 2
    assert is_user_plan_expired(user, now) is False

    # Up to 2 inboxes allowed on 14-day trial
    await enforce_inbox_quota(session, user)
    session.add(Inbox(owner_id=user.id, email="sender1@sellgym.in", provider="smtp"))
    await session.flush()
    await enforce_inbox_quota(session, user)
    session.add(Inbox(owner_id=user.id, email="sender2@sellgym.in", provider="smtp"))
    await session.flush()

    # 3rd inbox blocked on trial with HTTP 402
    with pytest.raises(HTTPException) as exc:
        await enforce_inbox_quota(session, user)
    assert exc.value.status_code == 402

    # Reconnect existing inbox allowed while trial is active
    await enforce_inbox_quota(session, user, allow_existing=True)

    # Expired user blocked even with allow_existing=True
    user.plan_expires_at = now - timedelta(hours=1)
    with pytest.raises(HTTPException) as exc_exp:
        await enforce_inbox_quota(session, user, allow_existing=True)
    assert exc_exp.value.status_code == 402


@pytest.mark.asyncio
async def test_existing_30d_trial_preserved_and_alias_trial_abuse_blocked(session):
    now = time_provider.utcnow()
    # Existing 30-day user created prior to pricing v2 keeps original expiry
    existing_30d = User(
        username="legacy30",
        email="legacy30@sellgym.in",
        role="user",
        is_active=True,
        plan_tier="trial",
        plan_started_at=now - timedelta(days=5),
        plan_expires_at=now + timedelta(days=25),
        max_inboxes=1,
        trial_days_granted=30,
    )
    session.add(existing_30d)
    await session.flush()
    ensure_user_billing_defaults(existing_30d, now)
    assert abs((existing_30d.plan_expires_at - (now + timedelta(days=25))).total_seconds()) < 2

    # New Gmail signup gets 14-day trial once; dotted/+tag alias gets zero extra free trial
    u1 = User(username="g1", email="founder.test+one@gmail.com", role="user", is_active=True)
    session.add(u1)
    await session.flush()
    granted1 = await assign_initial_trial_for_new_user(session, u1, oauth_provider="google", oauth_sub="sub_1", now=now)
    assert granted1 is True
    assert u1.plan_tier == "trial"
    assert abs((u1.plan_expires_at - (now + timedelta(days=14))).total_seconds()) < 2
    assert u1.max_inboxes == 2

    u2 = User(username="g2", email="foundertest+two@gmail.com", role="user", is_active=True)
    session.add(u2)
    await session.flush()
    granted2 = await assign_initial_trial_for_new_user(session, u2, oauth_provider="google", oauth_sub="sub_2", now=now)
    assert granted2 is False
    assert u2.plan_tier == "expired"
    assert u2.trial_eligible is False


@pytest.mark.asyncio
async def test_send_and_contact_quotas_and_monthly_reset(session):
    now = time_provider.utcnow()
    user = User(username="quser", email="quser@sellgym.in", role="user", is_active=True)
    session.add(user)
    await session.flush()
    await assign_initial_trial_for_new_user(session, user, now=now)

    camp = Campaign(owner_id=user.id, name="Quota Camp", paused=False, status="active")
    inb = Inbox(owner_id=user.id, email="qsender@sellgym.in", provider="smtp")
    session.add_all([camp, inb])
    await session.flush()

    # Contact quota (trial max 500): bulk adding >500 contacts blocked with HTTP 402
    with pytest.raises(HTTPException) as c_exc:
        await enforce_contact_quota(session, user, adding_count=501, now=now)
    assert c_exc.value.status_code == 402

    # Unsubscribed/bounced contacts do not consume active contact slots
    l1 = Lead(owner_id=user.id, email="active@acme.com", status="active")
    l2 = Lead(owner_id=user.id, email="unsub@acme.com", status="unsubscribed")
    session.add_all([l1, l2])
    await session.flush()
    await enforce_contact_quota(session, user, adding_count=499, now=now)
    with pytest.raises(HTTPException):
        await enforce_contact_quota(session, user, adding_count=500, now=now)

    # Send quota (trial max 500)
    session.add_all([
        EmailLog(
            lead_id=l1.id,
            campaign_id=camp.id,
            inbox_id=inb.id,
            sequence_index=0,
            subject="Hi",
            body="Test",
            sent_at=now - timedelta(hours=1),
        )
        for _ in range(500)
    ])
    await session.flush()
    allowed, reason, used, limit = await check_send_quota(session, user, now=now)
    assert allowed is False
    assert reason == "send_quota_exceeded"
    assert used == 500 and limit == 500
    with pytest.raises(HTTPException) as s_exc:
        await enforce_send_quota_or_raise(session, user, now=now)
    assert s_exc.value.status_code == 402

    # Upgrading to Solo Monthly ($20.99, 7,500 sends/mo) immediately unlocks sending & higher contact limit
    user.plan_tier = "solo_monthly"
    user.plan_started_at = now
    user.plan_expires_at = now + timedelta(days=30)
    user.max_inboxes = 5
    await session.flush()
    allowed_solo, _, used_solo, limit_solo = await check_send_quota(session, user, now=now)
    assert allowed_solo is True
    assert limit_solo == 7500
    assert used_solo == 0  # new cycle starts at plan_started_at = now

    # Simulating 7,500 sends in month 1, then advancing 31 days resets monthly quota
    session.add_all([
        EmailLog(
            lead_id=l1.id,
            campaign_id=camp.id,
            inbox_id=inb.id,
            sequence_index=0,
            subject="Hi",
            body="Cycle1",
            sent_at=now + timedelta(minutes=1),
        )
        for _ in range(7500)
    ])
    await session.flush()
    assert (await check_send_quota(session, user, now=now + timedelta(days=10)))[0] is False
    # Extend expiry for next month cycle check -> day 31 resets count to 0
    user.plan_expires_at = now + timedelta(days=60)
    allowed_m2, _, used_m2, _ = await check_send_quota(session, user, now=now + timedelta(days=31))
    assert allowed_m2 is True
    assert used_m2 == 0


@pytest.mark.asyncio
async def test_soft_pause_and_payment_auto_resume_idempotent(session):
    now = time_provider.utcnow()
    user = User(
        username="paidflow",
        email="founder@sellgym.in",
        role="user",
        is_active=True,
        plan_tier="trial",
        plan_started_at=now - timedelta(days=31),
        plan_expires_at=now - timedelta(hours=2),
        max_inboxes=1,
    )
    session.add(user)
    await session.flush()

    inbox = Inbox(owner_id=user.id, email="out@sellgym.in", provider="smtp")
    session.add(inbox)
    await session.flush()

    active_camp = Campaign(owner_id=user.id, name="Active", paused=False, status="active")
    manual_paused = Campaign(owner_id=user.id, name="Manual Pause", paused=True, status="paused")
    session.add_all([active_camp, manual_paused])
    await session.flush()

    lead = Lead(owner_id=user.id, email="prospect@acme.com")
    session.add(lead)
    await session.flush()
    cl = CampaignLead(campaign_id=active_camp.id, lead_id=lead.id, enrollment_status="active")
    session.add(cl)
    await session.flush()
    session.add(
        QueueSlot(
            campaign_lead_id=cl.id,
            inbox_id=inbox.id,
            sequence_index=0,
            scheduled_date=now + timedelta(minutes=10),
            position_in_day=1,
        )
    )
    await session.flush()

    paused_cnt = await soft_pause_expired_user_campaigns(session, user, now)
    assert paused_cnt == 1
    assert user.plan_tier == "expired"
    assert active_camp.paused is True
    assert active_camp.status == "paused_billing"
    assert manual_paused.paused is True
    assert manual_paused.status == "paused"

    remaining_slots = (await session.execute(select(QueueSlot))).scalars().all()
    assert len(remaining_slots) == 0

    # Payment capture upgrades plan, generates QR receipt, resumes paused_billing only
    payment = Payment(
        user_id=user.id,
        plan_tier="yearly",
        amount_usd_cents=20990,
        currency="USD",
        razorpay_order_id="order_yearly_1",
        status="created",
    )
    session.add(payment)
    await session.flush()

    receipt, resumed = await activate_paid_plan_for_payment(
        session,
        payment,
        razorpay_payment_id="pay_yearly_1",
        razorpay_signature="sig_ok",
        now=now,
    )
    assert payment.status == "captured"
    assert receipt.receipt_number.startswith(f"SG-{now.year}-")
    assert len(receipt.verification_token) >= 32
    assert user.plan_tier == "yearly"
    assert user.max_inboxes == 5
    assert abs((user.plan_expires_at - (now + timedelta(days=365))).total_seconds()) < 2
    assert resumed == [active_camp.id]
    assert active_camp.paused is False
    assert active_camp.status == "active"
    assert manual_paused.paused is True
    assert manual_paused.status == "paused"

    # Second webhook / verify call must be completely idempotent
    receipt2, resumed2 = await activate_paid_plan_for_payment(
        session,
        payment,
        razorpay_payment_id="pay_yearly_1",
        razorpay_signature="sig_ok",
        now=now,
    )
    assert receipt2.id == receipt.id
    assert resumed2 == []

    # Renewing while active extends from existing plan_expires_at
    renewal = Payment(
        user_id=user.id,
        plan_tier="monthly",
        amount_usd_cents=2099,
        currency="USD",
        razorpay_order_id="order_monthly_2",
        status="created",
    )
    session.add(renewal)
    await session.flush()
    prev_exp = user.plan_expires_at
    await activate_paid_plan_for_payment(session, renewal, razorpay_payment_id="pay_m2", now=now)
    assert abs((user.plan_expires_at - (prev_exp + timedelta(days=30))).total_seconds()) < 2

    snap = compute_billing_snapshot(user, 1, now=now)
    assert snap["plan_tier"] == "monthly"
    assert snap["max_inboxes"] == 5
    assert snap["is_expired"] is False


@pytest.mark.asyncio
async def test_renewal_reminder_drip_deduplicated(session, monkeypatch):
    sent_calls = []

    async def fake_send_reminder(db, user, reminder_type, expires_at):
        sent_calls.append((user.id, reminder_type))
        return True

    monkeypatch.setattr("app.billing._send_renewal_drip_email", fake_send_reminder)

    now = time_provider.utcnow()
    founder = User(
        username="founder",
        email="ct.shaileshpatel@gmail.com",
        role="admin",
        is_admin=True,
        is_active=True,
        plan_tier="admin_unlimited",
        max_inboxes=9999,
        plan_expires_at=None,
    )
    u15 = User(
        username="u15",
        email="u15@sellgym.in",
        role="user",
        is_admin=False,
        is_active=True,
        plan_tier="trial",
        plan_started_at=now - timedelta(days=15),
        plan_expires_at=now + timedelta(days=14, hours=12),
        max_inboxes=1,
    )
    u7 = User(
        username="u7",
        email="u7@sellgym.in",
        role="user",
        is_admin=False,
        is_active=True,
        plan_tier="monthly",
        plan_started_at=now - timedelta(days=23),
        plan_expires_at=now + timedelta(days=6, hours=12),
        max_inboxes=5,
    )
    session.add_all([founder, u15, u7])
    await session.flush()

    summary1 = await run_billing_lifecycle_sweep(session, now=now, send_reminders=True)
    assert summary1["reminders_sent"] == 2
    assert (u15.id, "T_MINUS_15D") in sent_calls
    assert (u7.id, "T_MINUS_7D") in sent_calls
    assert all(uid != founder.id for uid, _ in sent_calls)

    # Second sweep at same snapshot sends zero duplicate reminders
    summary2 = await run_billing_lifecycle_sweep(session, now=now, send_reminders=True)
    assert summary2["reminders_sent"] == 0
    rows = (await session.execute(select(BillingReminder))).scalars().all()
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_super_admin_bypass_rbac_and_tenant_isolation(session):
    from fastapi.testclient import TestClient
    from app.auth import create_access_token, ensure_owner, is_super_admin, owner_clause, require_admin
    from app.main import app

    now = time_provider.utcnow()
    founder = User(
        username="shailesh",
        email="CT.SHAILESHPATEL@gmail.com",
        role="user",
        is_admin=False,
        is_active=True,
    )
    regular = User(
        username="customer",
        email="customer@sellgym.in",
        role="user",
        is_admin=False,
        is_active=True,
    )
    session.add_all([founder, regular])
    await session.flush()

    # Case-insensitive email match elevates founder automatically
    assert is_super_admin(founder) is True
    assert is_super_admin(regular) is False

    ensure_user_billing_defaults(founder, now)
    ensure_user_billing_defaults(regular, now)
    assert founder.is_admin is True
    assert founder.role == "admin"
    assert founder.plan_tier == "admin_unlimited"
    assert founder.max_inboxes == 9999
    assert founder.plan_expires_at is None
    assert is_user_plan_expired(founder, now + timedelta(days=5000)) is False

    assert regular.is_admin is False
    assert regular.plan_tier == "trial"
    assert regular.max_inboxes == 2

    # Super-admin bypasses inbox cap and never soft-pauses campaigns
    for idx in range(6):
        await enforce_inbox_quota(session, founder)
        session.add(Inbox(owner_id=founder.id, email=f"f{idx}@sellgym.in", provider="smtp"))
    founder_camp = Campaign(owner_id=founder.id, name="Founder Camp", paused=False, status="active")
    session.add(founder_camp)
    await session.flush()

    assert await soft_pause_expired_user_campaigns(session, founder, now) == 0
    assert founder_camp.paused is False
    assert founder_camp.status == "active"

    # require_admin dependency blocks regular users with HTTP 403 and allows founder
    assert await require_admin(founder) is founder
    with pytest.raises(HTTPException) as exc:
        await require_admin(regular)
    assert exc.value.status_code == 403

    # Tenant isolation: regular user cannot access founder's resources
    with pytest.raises(HTTPException) as exc_own:
        ensure_owner(founder_camp, regular)
    assert exc_own.value.status_code == 404
    reg_camps = (
        await session.execute(select(Campaign).where(owner_clause(Campaign, regular)))
    ).scalars().all()
    assert reg_camps == []

    # HTTP integration check for /api/admin/billing/*, /api/auth/users, /api/system-health
    await session.commit()
    client = TestClient(app)
    if True:
        reg_token = create_access_token(regular.id, regular.role)
        adm_token = create_access_token(founder.id, founder.role)
        for path in ("/api/admin/billing/overview", "/api/auth/users", "/api/system-health"):
            res_reg = client.get(path, headers={"Authorization": f"Bearer {reg_token}"})
            assert res_reg.status_code == 403, f"{path} returned {res_reg.status_code} for non-admin"
            res_adm = client.get(path, headers={"Authorization": f"Bearer {adm_token}"})
            assert res_adm.status_code == 200, f"{path} returned {res_adm.status_code} for super-admin"


@pytest.mark.asyncio
async def test_end_to_end_checkout_receipt_qr_pdf_refund_and_webhook_security(engine, monkeypatch):
    import asyncio
    import json
    from fastapi.testclient import TestClient
    from app import database as adb
    from app.auth import create_access_token, hash_password
    from app.billing import hash_verification_token
    from app.main import app
    from app.models import BillingWebhookEvent

    key_id = "rzp_test_unit_123456"
    key_secret = "rzp_test_secret_abcdef"
    wh_secret = "rzp_test_webhook_secret_xyz"
    monkeypatch.setenv("RAZORPAY_KEY_ID", key_id)
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", key_secret)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", wh_secret)
    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-unit-test-key")

    email_calls: list[dict] = []

    class _FakeAsyncResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            body = kwargs.get("json") or {}
            if "/v1/orders" in url:
                return _FakeAsyncResp(
                    201,
                    {
                        "id": f"order_test_{body['amount']}",
                        "amount": body["amount"],
                        "currency": body["currency"],
                        "status": "created",
                    },
                )
            return _FakeAsyncResp(404, {})

        async def get(self, url, **kwargs):
            if "/v1/payments/pay_mismatch_amt" in url:
                return _FakeAsyncResp(
                    200,
                    {
                        "id": "pay_mismatch_amt",
                        "order_id": "order_test_2099",
                        "amount": 100,
                        "currency": "USD",
                        "status": "captured",
                        "amount_refunded": 0,
                    },
                )
            if "/v1/payments/pay_valid_monthly" in url:
                return _FakeAsyncResp(
                    200,
                    {
                        "id": "pay_valid_monthly",
                        "order_id": "order_test_2099",
                        "amount": 2099,
                        "currency": "USD",
                        "status": "captured",
                        "amount_refunded": 0,
                    },
                )
            return _FakeAsyncResp(404, {})

    monkeypatch.setattr("app.routers.billing.httpx.AsyncClient", _FakeAsyncClient)
    monkeypatch.setattr("app.billing.httpx.AsyncClient", _FakeAsyncClient)

    def _fake_send_email_sync(**kwargs):
        email_calls.append(kwargs)
        return True

    monkeypatch.setattr("app.billing._send_smtp_html_email_sync", _fake_send_email_sync)

    client = TestClient(app)
    if True:
        now = time_provider.utcnow()
        async with adb.AsyncSessionLocal() as db:
            alice = User(
                username="alice_pay",
                email="alice.buyer@sellgym.in",
                password_hash=hash_password("BuyerPass123"),
                role="user",
                is_admin=False,
                is_active=True,
                plan_tier="trial",
                plan_started_at=now - timedelta(days=2),
                plan_expires_at=now + timedelta(days=28),
                max_inboxes=1,
            )
            bob = User(
                username="bob_other",
                email="bob.other@sellgym.in",
                password_hash=hash_password("OtherPass123"),
                role="user",
                is_admin=False,
                is_active=True,
                plan_tier="trial",
                plan_started_at=now,
                plan_expires_at=now + timedelta(days=30),
                max_inboxes=1,
            )
            founder = User(
                username="founder_admin",
                email="ct.shaileshpatel@gmail.com",
                password_hash=hash_password("AdminPass123"),
                role="admin",
                is_admin=True,
                is_active=True,
            )
            db.add_all([alice, bob, founder])
            await db.flush()
            alice_camp = Campaign(owner_id=alice.id, name="Paused Billing Camp", paused=True, status="paused_billing")
            db.add(alice_camp)
            await db.commit()
            alice_id, bob_id = alice.id, bob.id
            alice_tok = create_access_token(alice.id, alice.role)
            bob_tok = create_access_token(bob.id, bob.role)
            adm_tok = create_access_token(founder.id, founder.role)

        # 1. Create order (solo_monthly $20.99 USD)
        ord_res = client.post(
            "/api/billing/create-order",
            json={"plan_tier": "solo_monthly"},
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert ord_res.status_code == 200
        ord_data = ord_res.json()
        assert ord_data["order_id"] == "order_test_2099"
        assert ord_data["amount"] == 2099
        assert ord_data["currency"] == "USD"
        assert "key_secret" not in json.dumps(ord_data)

        # 2. Invalid payment signature rejected
        bad_sig = client.post(
            "/api/billing/verify",
            json={
                "razorpay_order_id": "order_test_2099",
                "razorpay_payment_id": "pay_valid_monthly",
                "razorpay_signature": "0" * 64,
            },
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert bad_sig.status_code == 400

        # 3. Amount mismatch from Razorpay API rejected even with valid HMAC
        mismatch_sig = hmac.new(
            key_secret.encode("utf-8"),
            b"order_test_2099|pay_mismatch_amt",
            hashlib.sha256,
        ).hexdigest()
        bad_amt = client.post(
            "/api/billing/verify",
            json={
                "razorpay_order_id": "order_test_2099",
                "razorpay_payment_id": "pay_mismatch_amt",
                "razorpay_signature": mismatch_sig,
            },
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert bad_amt.status_code == 400

        # 4. Other customer cannot verify Alice's order (ownership check)
        valid_sig = hmac.new(
            key_secret.encode("utf-8"),
            b"order_test_2099|pay_valid_monthly",
            hashlib.sha256,
        ).hexdigest()
        wrong_owner = client.post(
            "/api/billing/verify",
            json={
                "razorpay_order_id": "order_test_2099",
                "razorpay_payment_id": "pay_valid_monthly",
                "razorpay_signature": valid_sig,
            },
            headers={"Authorization": f"Bearer {bob_tok}"},
        )
        assert wrong_owner.status_code == 404

        # 5. Successful verified capture -> activates plan, resumes campaign, issues 1 unique receipt & emails PDF
        ok_res = client.post(
            "/api/billing/verify",
            json={
                "razorpay_order_id": "order_test_2099",
                "razorpay_payment_id": "pay_valid_monthly",
                "razorpay_signature": valid_sig,
            },
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert ok_res.status_code == 200
        ok_body = ok_res.json()
        assert ok_body["ok"] is True
        assert ok_body["receipt_number"].startswith("SG-")
        assert ok_body["resumed_campaigns"] == 1
        assert ok_body["billing"]["plan_tier"] == "solo_monthly"
        assert ok_body["billing"]["max_inboxes"] == 5
        raw_token = ok_body["verification_token"]
        assert len(raw_token) == 64
        assert "/verify/receipt/" in ok_body["verify_url"]
        assert len(email_calls) == 1
        assert email_calls[0]["attachments"][0][0].endswith(".pdf")

        # Verify token stored as SHA-256 hash in DB (not raw plaintext in verification_token_hash)
        async with adb.AsyncSessionLocal() as db:
            rec_row = (await db.execute(select(PaymentReceipt).where(PaymentReceipt.user_id == alice_id))).scalar_one()
            assert rec_row.verification_token_hash == hash_verification_token(raw_token)
            assert rec_row.verification_token == rec_row.verification_token_hash

        # 6. Duplicate verification callback does NOT create second receipt or second email
        dup_verify = client.post(
            "/api/billing/verify",
            json={
                "razorpay_order_id": "order_test_2099",
                "razorpay_payment_id": "pay_valid_monthly",
                "razorpay_signature": valid_sig,
            },
            headers={"Authorization": f"Bearer {alice_tok}"},
        )
        assert dup_verify.status_code == 200
        assert dup_verify.json()["receipt_number"] == ok_body["receipt_number"]
        assert len(email_calls) == 1

        # 7. Public QR verification endpoint returns VALID, masked PII, zero internal DB IDs
        pub_ok = client.get(f"/api/billing/verify-receipt/{raw_token}")
        assert pub_ok.status_code == 200
        pub_json = pub_ok.json()
        assert pub_json["valid"] is True
        assert pub_json["verification_status"] == "VALID"
        assert pub_json["receipt_number"] == ok_body["receipt_number"]
        assert pub_json["masked_email"] == "al***@sellgym.in"
        assert "alice.buyer@sellgym.in" not in json.dumps(pub_json)
        assert pub_json["amount_display"] == "$20.99 USD"
        assert pub_json["provider"] == "Razorpay"

        # Copied QR URL resolves to exact same receipt and never creates another receipt
        pub_copy = client.get(f"/api/billing/verify-receipt/{raw_token}")
        assert pub_copy.status_code == 200
        assert pub_copy.json()["receipt_number"] == ok_body["receipt_number"]

        # 8. Tampered / modified token returns INVALID
        tampered = raw_token[:-1] + ("0" if raw_token[-1] != "0" else "1")
        pub_bad = client.get(f"/api/billing/verify-receipt/{tampered}")
        assert pub_bad.status_code == 200
        assert pub_bad.json()["valid"] is False
        assert pub_bad.json()["verification_status"] == "INVALID"

        # 9. QR PNG & PDF downloads work; customer isolation blocks Bob from Alice's authenticated PDF
        qr_png_res = client.get(f"/api/billing/receipts/{raw_token}/qr.png")
        assert qr_png_res.status_code == 200
        assert qr_png_res.content[:4] == b"\x89PNG"

        pub_pdf_res = client.get(f"/api/billing/receipts/{raw_token}/pdf")
        assert pub_pdf_res.status_code == 200
        assert pub_pdf_res.content[:4] == b"%PDF"

        alice_hist = client.get("/api/billing/history", headers={"Authorization": f"Bearer {alice_tok}"}).json()
        alice_pay_id = alice_hist["items"][0]["id"]
        assert client.get(f"/api/billing/payments/{alice_pay_id}/pdf", headers={"Authorization": f"Bearer {alice_tok}"}).status_code == 200
        assert client.get(f"/api/billing/payments/{alice_pay_id}/pdf", headers={"Authorization": f"Bearer {bob_tok}"}).status_code == 404

        # 10. Admin overview & admin PDF download enforce RBAC and expose full receipt metadata
        assert client.get("/api/admin/billing/overview", headers={"Authorization": f"Bearer {bob_tok}"}).status_code == 403
        adm_ov = client.get("/api/admin/billing/overview", headers={"Authorization": f"Bearer {adm_tok}"})
        assert adm_ov.status_code == 200
        ledger_item = adm_ov.json()["payments_ledger"][0]
        assert ledger_item["razorpay_payment_id"] == "pay_valid_monthly"
        assert ledger_item["verification_status"] == "VALID"
        assert ledger_item["receipt_created_at"] is not None
        assert client.get(ledger_item["pdf_url"], headers={"Authorization": f"Bearer {adm_tok}"}).status_code == 200

        # 11. Webhook signature, missing secret, event deduplication, out-of-order failure, and refund handling
        cap_payload = json.dumps({
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_valid_monthly",
                        "order_id": "order_test_2099",
                        "amount": 2099,
                        "currency": "USD",
                        "status": "captured",
                    }
                }
            },
        }).encode("utf-8")
        cap_sig = hmac.new(wh_secret.encode("utf-8"), cap_payload, hashlib.sha256).hexdigest()

        # Invalid webhook sig -> 401
        assert client.post(
            "/api/billing/webhook",
            content=cap_payload,
            headers={"X-Razorpay-Signature": "bad", "X-Razorpay-Event-Id": "evt_bad_1"},
        ).status_code == 401

        # Replay captured webhook -> idempotent, deduped on second call
        w1 = client.post(
            "/api/billing/webhook",
            content=cap_payload,
            headers={"X-Razorpay-Signature": cap_sig, "X-Razorpay-Event-Id": "evt_cap_1"},
        )
        assert w1.status_code == 200
        w2 = client.post(
            "/api/billing/webhook",
            content=cap_payload,
            headers={"X-Razorpay-Signature": cap_sig, "X-Razorpay-Event-Id": "evt_cap_1"},
        )
        assert w2.status_code == 200
        assert w2.json().get("duplicate") is True
        assert len(email_calls) == 1

        # Out-of-order payment.failed must NOT downgrade already-captured payment
        fail_payload = json.dumps({
            "event": "payment.failed",
            "payload": {"payment": {"entity": {"id": "pay_retry", "order_id": "order_test_2099", "error_description": "late failure"}}},
        }).encode("utf-8")
        fail_sig = hmac.new(wh_secret.encode("utf-8"), fail_payload, hashlib.sha256).hexdigest()
        assert client.post(
            "/api/billing/webhook",
            content=fail_payload,
            headers={"X-Razorpay-Signature": fail_sig, "X-Razorpay-Event-Id": "evt_fail_late"},
        ).status_code == 200
        assert client.get(f"/api/billing/verify-receipt/{raw_token}").json()["verification_status"] == "VALID"

        # Refund webhook marks payment refunded, pauses campaigns, and public verify shows REFUNDED (valid=False)
        ref_payload = json.dumps({
            "event": "payment.refunded",
            "payload": {
                "payment": {"entity": {"id": "pay_valid_monthly", "order_id": "order_test_2099"}},
                "refund": {"entity": {"id": "rfnd_test_1", "payment_id": "pay_valid_monthly"}},
            },
        }).encode("utf-8")
        ref_sig = hmac.new(wh_secret.encode("utf-8"), ref_payload, hashlib.sha256).hexdigest()
        ref_res = client.post(
            "/api/billing/webhook",
            content=ref_payload,
            headers={"X-Razorpay-Signature": ref_sig, "X-Razorpay-Event-Id": "evt_refund_1"},
        )
        assert ref_res.status_code == 200
        assert ref_res.json()["status"] == "refunded"

        pub_ref = client.get(f"/api/billing/verify-receipt/{raw_token}").json()
        assert pub_ref["valid"] is False
        assert pub_ref["verification_status"] == "REFUNDED"
        assert pub_ref["status"] == "REFUNDED"

        # Missing webhook secret -> 503
        monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET", raising=False)
        assert client.post("/api/billing/webhook", content=cap_payload, headers={"X-Razorpay-Signature": cap_sig}).status_code == 503

        # Confirm unique webhook events and single receipt persisted
        async with adb.AsyncSessionLocal() as db:
            rec_count = len((await db.execute(select(PaymentReceipt).where(PaymentReceipt.user_id == alice_id))).scalars().all())
            evt_count = len((await db.execute(select(BillingWebhookEvent))).scalars().all())
            alice_row = await db.get(User, alice_id)
            assert rec_count == 1
            assert evt_count >= 3
            assert alice_row.plan_tier == "expired"
            assert bob_id != alice_id


@pytest.mark.asyncio
async def test_yearly_plan_interrupted_checkout_failed_webhook_and_cross_order_replay(engine, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from app import database as adb
    from app.auth import create_access_token, hash_password
    from app.main import app

    key_id = "rzp_test_unit_yr"
    key_secret = "rzp_test_secret_yr"
    wh_secret = "rzp_test_wh_yr"
    monkeypatch.setenv("RAZORPAY_KEY_ID", key_id)
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", key_secret)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", wh_secret)

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            b = kwargs.get("json") or {}
            if "/v1/orders" in url:
                suffix = "yr1" if b["amount"] == 20900 else "mo2"
                return _FakeResp(201, {"id": f"order_{suffix}", "amount": b["amount"], "currency": "USD", "status": "created"})
            return _FakeResp(404, {})

        async def get(self, url, **kwargs):
            if "/v1/payments/pay_yr_ok" in url:
                return _FakeResp(200, {"id": "pay_yr_ok", "order_id": "order_yr1", "amount": 20900, "currency": "USD", "status": "captured", "amount_refunded": 0})
            return _FakeResp(404, {})

    monkeypatch.setattr("app.routers.billing.httpx.AsyncClient", _FakeClient)
    monkeypatch.setattr("app.billing.httpx.AsyncClient", _FakeClient)
    monkeypatch.setattr("app.billing._send_smtp_html_email_sync", lambda **kw: True)

    client = TestClient(app)
    now = time_provider.utcnow()
    async with adb.AsyncSessionLocal() as db:
        u = User(
            username="yruser",
            email="yruser@sellgym.in",
            password_hash=hash_password("YearlyPass1"),
            role="user",
            is_admin=False,
            is_active=True,
            plan_tier="trial",
            plan_started_at=now,
            plan_expires_at=now + timedelta(days=14),
            max_inboxes=2,
        )
        db.add(u)
        await db.commit()
        u_id = u.id
        u_tok = create_access_token(u.id, u.role)

    # Interrupted checkout (order created, never paid): trial stays intact, zero receipts
    o1 = client.post("/api/billing/create-order", json={"plan_tier": "solo_yearly"}, headers={"Authorization": f"Bearer {u_tok}"})
    assert o1.status_code == 200
    assert o1.json()["order_id"] == "order_yr1"
    st_mid = client.get("/api/billing/status", headers={"Authorization": f"Bearer {u_tok}"}).json()
    assert st_mid["plan_tier"] == "trial"
    assert client.get("/api/billing/history", headers={"Authorization": f"Bearer {u_tok}"}).json()["items"][0]["receipt_number"] is None

    # Yearly payment capture succeeds -> 365 days + 5 inboxes
    sig_yr = hmac.new(key_secret.encode(), b"order_yr1|pay_yr_ok", hashlib.sha256).hexdigest()
    v1 = client.post(
        "/api/billing/verify",
        json={"razorpay_order_id": "order_yr1", "razorpay_payment_id": "pay_yr_ok", "razorpay_signature": sig_yr},
        headers={"Authorization": f"Bearer {u_tok}"},
    )
    assert v1.status_code == 200
    assert v1.json()["billing"]["plan_tier"] == "solo_yearly"
    assert v1.json()["billing"]["max_inboxes"] == 5

    # Second order + attempt to replay pay_yr_ok across order_mo2 -> 409 Conflict
    o2 = client.post("/api/billing/create-order", json={"plan_tier": "solo_monthly"}, headers={"Authorization": f"Bearer {u_tok}"})
    assert o2.status_code == 200
    sig_replay = hmac.new(key_secret.encode(), b"order_mo2|pay_yr_ok", hashlib.sha256).hexdigest()
    v_replay = client.post(
        "/api/billing/verify",
        json={"razorpay_order_id": "order_mo2", "razorpay_payment_id": "pay_yr_ok", "razorpay_signature": sig_replay},
        headers={"Authorization": f"Bearer {u_tok}"},
    )
    assert v_replay.status_code == 409

    # payment.failed webhook marks order_mo2 failed without creating receipt
    fail_body = json.dumps({"event": "payment.failed", "payload": {"payment": {"entity": {"id": "pay_fail_2", "order_id": "order_mo2", "error_description": "card_declined"}}}}).encode()
    fail_sig = hmac.new(wh_secret.encode(), fail_body, hashlib.sha256).hexdigest()
    fw = client.post("/api/billing/webhook", content=fail_body, headers={"X-Razorpay-Signature": fail_sig, "X-Razorpay-Event-Id": "evt_fail_mo2"})
    assert fw.status_code == 200

    async with adb.AsyncSessionLocal() as db:
        recs = (await db.execute(select(PaymentReceipt).where(PaymentReceipt.user_id == u_id))).scalars().all()
        assert len(recs) == 1
        mo2 = (await db.execute(select(Payment).where(Payment.razorpay_order_id == "order_mo2"))).scalar_one()
        assert mo2.status == "failed"


@pytest.mark.asyncio
async def test_brevo_https_receipt_email_sends_pdf_attachment(session, monkeypatch):
    from app.billing import send_payment_receipt_email

    monkeypatch.setenv("BREVO_API_KEY", "xkeysib-test-receipt-key")
    monkeypatch.setenv("CUSTOMER_EMAIL_FROM", "ct.shaileshpatel@gmail.com")
    captured_requests: list[dict] = []

    class _Resp:
        status_code = 201
        text = '{"messageId":"<msg-1>"}'

    class _SyncClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, **kwargs):
            captured_requests.append({"url": url, "json": kwargs.get("json")})
            return _Resp()

    monkeypatch.setattr("app.transactional_email.httpx.Client", _SyncClient)

    now = time_provider.utcnow()
    u = User(username="brevo_buyer", email="buyer@example.com", role="user", is_active=True)
    session.add(u)
    await session.flush()
    pay = Payment(
        user_id=u.id,
        plan_tier="monthly",
        amount_usd_cents=2099,
        currency="USD",
        razorpay_order_id="order_brevo_1",
        status="created",
    )
    session.add(pay)
    await session.flush()

    receipt, _ = await activate_paid_plan_for_payment(session, pay, razorpay_payment_id="pay_brevo_1", now=now)
    ok = await send_payment_receipt_email(receipt, pay, u)
    assert ok is True
    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req["url"] == "https://api.brevo.com/v3/smtp/email"
    assert req["json"]["sender"]["email"] == "ct.shaileshpatel@gmail.com"
    assert len(req["json"]["attachment"]) == 1
    assert req["json"]["attachment"][0]["name"].endswith(".pdf")
    assert "/verify/receipt/" in req["json"]["htmlContent"]
    assert "/api/billing/receipts/" in req["json"]["htmlContent"]


@pytest.mark.asyncio
async def test_razorpay_subscriptions_lifecycle_and_all_webhooks(engine, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from app import database as adb
    from app.auth import create_access_token, hash_password
    from app.main import app

    key_id = "rzp_test_sub_key"
    key_secret = "rzp_test_sub_secret"
    wh_secret = "rzp_test_sub_wh"
    monkeypatch.setenv("RAZORPAY_KEY_ID", key_id)
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", key_secret)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", wh_secret)
    monkeypatch.setenv("RAZORPAY_PLAN_AGENCY_MONTHLY", "plan_agency_mo_123")
    monkeypatch.setenv("RAZORPAY_PLAN_SOLO_MONTHLY", "plan_solo_mo_123")

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            if "/v1/subscriptions/sub_ag_1/cancel" in url:
                return _FakeResp(200, {"id": "sub_ag_1", "status": "cancelled"})
            if "/v1/subscriptions" in url:
                b = kwargs.get("json") or {}
                return _FakeResp(201, {"id": "sub_ag_1", "plan_id": b["plan_id"], "status": "created"})
            return _FakeResp(404, {})

        async def get(self, url, **kwargs):
            if "/v1/subscriptions/sub_ag_1" in url:
                return _FakeResp(200, {"id": "sub_ag_1", "plan_id": "plan_agency_mo_123", "status": "active"})
            if "/v1/payments/pay_sub_1" in url:
                return _FakeResp(200, {"id": "pay_sub_1", "order_id": "order_sub_1", "amount": 4900, "currency": "USD", "status": "captured", "amount_refunded": 0})
            return _FakeResp(404, {})

    monkeypatch.setattr("app.routers.billing.httpx.AsyncClient", _FakeClient)
    monkeypatch.setattr("app.billing.httpx.AsyncClient", _FakeClient)
    monkeypatch.setattr("app.billing._send_smtp_html_email_sync", lambda **kw: True)

    client = TestClient(app)
    now = time_provider.utcnow()
    async with adb.AsyncSessionLocal() as db:
        u = User(
            username="agency_user",
            email="agency@sellgym.in",
            password_hash=hash_password("AgencyPass1"),
            role="user",
            is_admin=False,
            is_active=True,
            plan_tier="trial",
            plan_started_at=now,
            plan_expires_at=now + timedelta(days=14),
            max_inboxes=2,
        )
        db.add(u)
        await db.commit()
        u_id = u.id
        u_tok = create_access_token(u.id, u.role)

    # Create subscription
    s_res = client.post("/api/billing/create-subscription", json={"plan_tier": "agency_monthly"}, headers={"Authorization": f"Bearer {u_tok}"})
    assert s_res.status_code == 200
    assert s_res.json()["subscription_id"] == "sub_ag_1"

    # Verify initial subscription charge -> Agency 10 inboxes, 25k emails/mo, 10k contacts
    sig = hmac.new(key_secret.encode(), b"pay_sub_1|sub_ag_1", hashlib.sha256).hexdigest()
    assert verify_razorpay_subscription_signature("pay_sub_1", "sub_ag_1", sig, key_secret) is True
    v_res = client.post(
        "/api/billing/verify-subscription",
        json={"razorpay_subscription_id": "sub_ag_1", "razorpay_payment_id": "pay_sub_1", "razorpay_signature": sig, "plan_tier": "agency_monthly"},
        headers={"Authorization": f"Bearer {u_tok}"},
    )
    assert v_res.status_code == 200
    v_body = v_res.json()
    assert v_body["billing"]["plan_tier"] == "agency_monthly"
    assert v_body["billing"]["max_inboxes"] == 10
    assert v_body["billing"]["max_emails_limit"] == 25000
    assert v_body["billing"]["max_contacts_limit"] == 10000

    # All 10 subscription webhook events handled idempotently
    future_ts = int((now + timedelta(days=60)).timestamp())
    for idx, evt in enumerate([
        "subscription.authenticated",
        "subscription.activated",
        "subscription.pending",
        "subscription.halted",
        "subscription.resumed",
        "subscription.updated",
        "subscription.paused",
        "subscription.charged",
        "subscription.cancelled",
        "subscription.completed",
    ]):
        body = json.dumps({
            "event": evt,
            "payload": {
                "subscription": {"entity": {"id": "sub_ag_1", "plan_id": "plan_agency_mo_123", "status": "active", "current_end": future_ts, "notes": {"user_id": str(u_id), "plan_tier": "agency_monthly"}}},
                "payment": {"entity": {"id": f"pay_wh_{idx}", "order_id": f"ord_wh_{idx}", "invoice_id": f"inv_{idx}"}} if evt == "subscription.charged" else {},
            },
        }).encode("utf-8")
        wh_sig = hmac.new(wh_secret.encode(), body, hashlib.sha256).hexdigest()
        r = client.post("/api/billing/webhook", content=body, headers={"X-Razorpay-Signature": wh_sig, "X-Razorpay-Event-Id": f"evt_sub_{idx}"})
        assert r.status_code == 200

    # Cancel subscription at cycle end
    c_res = client.post("/api/billing/cancel-subscription", headers={"Authorization": f"Bearer {u_tok}"})
    assert c_res.status_code == 200
    assert c_res.json()["subscription_status"] == "cancelled"
