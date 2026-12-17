"""Tests for USD billing plans, quota enforcement, Razorpay signatures, receipts, and renewal lifecycle."""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import time as time_provider
from app.billing import (
    PLAN_CONFIG,
    activate_paid_plan_for_payment,
    compute_billing_snapshot,
    enforce_inbox_quota,
    ensure_user_billing_defaults,
    is_user_plan_expired,
    mask_email,
    run_billing_lifecycle_sweep,
    soft_pause_expired_user_campaigns,
    verify_razorpay_payment_signature,
    verify_razorpay_webhook_signature,
)
from app.models import (
    BillingReminder,
    Campaign,
    CampaignLead,
    Inbox,
    Lead,
    Payment,
    PaymentReceipt,
    QueueSlot,
    User,
)


def test_plan_catalog_pricing_and_limits():
    assert PLAN_CONFIG["trial"]["amount_usd_cents"] == 0
    assert PLAN_CONFIG["trial"]["duration_days"] == 30
    assert PLAN_CONFIG["trial"]["max_inboxes"] == 1

    assert PLAN_CONFIG["monthly"]["amount_usd_cents"] == 2099
    assert PLAN_CONFIG["monthly"]["duration_days"] == 30
    assert PLAN_CONFIG["monthly"]["max_inboxes"] == 5

    assert PLAN_CONFIG["yearly"]["amount_usd_cents"] == 20990
    assert PLAN_CONFIG["yearly"]["duration_days"] == 365
    assert PLAN_CONFIG["yearly"]["max_inboxes"] == 5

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
    ver = await verify_receipt_public("tok_legacy_123456", db=session)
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
    assert user.max_inboxes == 1
    assert is_user_plan_expired(user, now) is False

    # 1st inbox allowed on trial
    await enforce_inbox_quota(session, user)
    session.add(Inbox(owner_id=user.id, email="sender1@sellgym.in", provider="smtp"))
    await session.flush()

    # 2nd inbox blocked on trial with HTTP 402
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
    cl = CampaignLead(campaign_id=active_camp.id, lead_id=lead.id, status="active")
    session.add(cl)
    await session.flush()
    session.add(
        QueueSlot(
            campaign_lead_id=cl.id,
            inbox_id=inbox.id,
            sequence_index=0,
            scheduled_date=now + timedelta(minutes=10),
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
    assert regular.max_inboxes == 1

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
    reg_token = create_access_token(regular.id, regular.role)
    adm_token = create_access_token(founder.id, founder.role)
    with TestClient(app) as client:
        for path in ("/api/admin/billing/overview", "/api/auth/users", "/api/system-health"):
            res_reg = client.get(path, headers={"Authorization": f"Bearer {reg_token}"})
            assert res_reg.status_code == 403, f"{path} returned {res_reg.status_code} for non-admin"
            res_adm = client.get(path, headers={"Authorization": f"Bearer {adm_token}"})
            assert res_adm.status_code == 200, f"{path} returned {res_adm.status_code} for super-admin"
