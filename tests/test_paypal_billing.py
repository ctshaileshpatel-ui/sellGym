"""Deterministic test suite for PayPal REST API integration (coexisting with Razorpay).

Uses mocked PayPal HTTP responses — zero real charges and zero external network calls.
"""
from __future__ import annotations

import datetime as dt
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app import paypal as pp
from app.auth import get_current_user
from app.database import AsyncSessionLocal, Base, engine, get_db
from app.models import BillingWebhookEvent, Payment, PaymentReceipt, User
from app.routers import billing as billing_router


def _make_app(current_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(billing_router.router)
    app.include_router(billing_router.public_router)

    async def _override_user():
        return current_user

    async def _override_db():
        async with AsyncSessionLocal() as db:
            yield db

    app.dependency_overrides[get_current_user] = _override_user
    app.dependency_overrides[get_db] = _override_db
    return app


def test_paypal_host_routing_and_default_disabled(monkeypatch):
    monkeypatch.delenv("PAYPAL_CHECKOUT_ENABLED", raising=False)
    monkeypatch.setenv("PAYPAL_MODE", "live")
    monkeypatch.setenv("PAYPAL_CLIENT_ID", "test-cid")
    monkeypatch.setenv("PAYPAL_CLIENT_SECRET", "test-sec")
    assert pp.get_paypal_api_base() == "https://api-m.paypal.com"
    assert pp.is_paypal_checkout_enabled() is False
    st = pp.get_public_paypal_status()
    assert st["api_base"] == "https://api-m.paypal.com"
    assert st["checkout_enabled"] is False
    assert "client_secret" not in st
    assert "client_id" not in st

    monkeypatch.setenv("PAYPAL_MODE", "sandbox")
    assert pp.get_paypal_api_base() == "https://api-m.sandbox.paypal.com"


@pytest.mark.asyncio
async def test_paypal_oauth_token_caching(monkeypatch):
    monkeypatch.setenv("PAYPAL_MODE", "sandbox")
    monkeypatch.setenv("PAYPAL_CLIENT_ID", "cid-cache-1")
    monkeypatch.setenv("PAYPAL_CLIENT_SECRET", "sec-cache-1")
    pp._TOKEN_CACHE.update({"token": None, "expires_at": 0.0, "mode": None, "client_id_hash": None})

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"access_token": "tok-abc-123", "expires_in": 3600}

    with patch("app.paypal.httpx.AsyncClient.post", new_callable=AsyncMock, return_value=mock_resp) as m_post:
        t1 = await pp.get_paypal_access_token()
        t2 = await pp.get_paypal_access_token()
        assert t1 == "tok-abc-123"
        assert t2 == "tok-abc-123"
        assert m_post.await_count == 1


@pytest.mark.asyncio
async def test_paypal_full_checkout_ownership_idempotency_webhook_and_refund(monkeypatch):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setenv("PAYPAL_MODE", "live")
    monkeypatch.setenv("PAYPAL_CLIENT_ID", "live-cid-mock")
    monkeypatch.setenv("PAYPAL_CLIENT_SECRET", "live-sec-mock")
    monkeypatch.setenv("PAYPAL_WEBHOOK_ID", "wh-id-mock")
    monkeypatch.setenv("PAYPAL_CHECKOUT_ENABLED", "false")

    async with AsyncSessionLocal() as db:
        alice = User(email="pp-alice@test.io", username="ppalice", role="user", is_active=True, plan_tier="trial")
        bob = User(email="pp-bob@test.io", username="ppbob", role="user", is_active=True, plan_tier="trial")
        db.add_all([alice, bob])
        await db.commit()
        await db.refresh(alice)
        await db.refresh(bob)

    alice_app = _make_app(alice)
    bob_app = _make_app(bob)

    # 1. Blocked when PAYPAL_CHECKOUT_ENABLED=false
    async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as ac:
        r_off = await ac.post("/api/billing/paypal/create-order", json={"plan_tier": "solo_monthly"})
        assert r_off.status_code == 503

    # 2. Enable for controlled test
    monkeypatch.setenv("PAYPAL_CHECKOUT_ENABLED", "true")

    fake_create = {
        "order_id": "PP-ORD-1001",
        "status": "PAYER_ACTION_REQUIRED",
        "approve_url": "https://www.paypal.com/checkoutnow?token=PP-ORD-1001",
        "amount_usd": "20.99",
        "currency": "USD",
        "raw": {},
    }
    fake_order_approved = {
        "id": "PP-ORD-1001",
        "status": "APPROVED",
        "purchase_units": [
            {
                "reference_id": "solo_monthly",
                "custom_id": str(alice.id),
                "amount": {"currency_code": "USD", "value": "20.99"},
            }
        ],
    }
    fake_captured = {
        "id": "PP-ORD-1001",
        "status": "COMPLETED",
        "purchase_units": [
            {
                "reference_id": "solo_monthly",
                "custom_id": str(alice.id),
                "payments": {
                    "captures": [
                        {
                            "id": "PP-CAP-9001",
                            "status": "COMPLETED",
                            "amount": {"currency_code": "USD", "value": "20.99"},
                        }
                    ]
                },
            }
        ],
    }

    with (
        patch("app.paypal.create_paypal_order", new_callable=AsyncMock, return_value=fake_create),
        patch("app.paypal.get_paypal_order", new_callable=AsyncMock, return_value=fake_order_approved),
        patch("app.paypal.capture_paypal_order", new_callable=AsyncMock, return_value=fake_captured),
        patch("app.routers.billing.send_payment_receipt_email", return_value=None),
    ):
        async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as ac:
            r_cr = await ac.post("/api/billing/paypal/create-order", json={"plan_tier": "solo_monthly"})
            assert r_cr.status_code == 200
            assert r_cr.json()["order_id"] == "PP-ORD-1001"
            assert r_cr.json()["amount_display"] == "$20.99"

        # Ownership enforcement: Bob CANNOT capture or cancel Alice's order
        async with AsyncClient(transport=ASGITransport(app=bob_app), base_url="http://test") as bc:
            r_steal = await bc.post("/api/billing/paypal/capture-order", json={"paypal_order_id": "PP-ORD-1001"})
            assert r_steal.status_code == 403
            r_cancel_steal = await bc.post("/api/billing/paypal/cancel-order", json={"paypal_order_id": "PP-ORD-1001"})
            assert r_cancel_steal.status_code == 403

        # Alice captures & activates plan + issues receipt
        async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as ac:
            r_cap = await ac.post("/api/billing/paypal/capture-order", json={"paypal_order_id": "PP-ORD-1001"})
            assert r_cap.status_code == 200
            cap_data = r_cap.json()
            assert cap_data["ok"] is True
            assert cap_data["provider"] == "paypal"
            assert cap_data["receipt_number"].startswith("SG-")

            # Duplicate capture is 100% idempotent
            r_dup = await ac.post("/api/billing/paypal/capture-order", json={"paypal_order_id": "PP-ORD-1001"})
            assert r_dup.status_code == 200
            assert r_dup.json()["already_captured"] is True

    # Verify DB state & public receipt shows provider="PayPal"
    async with AsyncSessionLocal() as db:
        alice_db = await db.get(User, alice.id)
        assert alice_db.plan_tier == "solo_monthly"
        assert alice_db.max_inboxes == 5
        pay = (await db.execute(select(Payment).where(Payment.paypal_order_id == "PP-ORD-1001"))).scalar_one()
        assert pay.provider == "paypal"
        assert pay.status == "captured"
        assert pay.paypal_capture_id == "PP-CAP-9001"
        rec_rows = (await db.execute(select(PaymentReceipt).where(PaymentReceipt.payment_id == pay.id))).scalars().all()
        assert len(rec_rows) == 1

    # Webhook signature failure rejected
    with patch("app.paypal.verify_paypal_webhook_signature", new_callable=AsyncMock, return_value=False):
        async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as ac:
            r_bad = await ac.post("/api/billing/paypal/webhook", json={"id": "EVT-BAD", "event_type": "PAYMENT.CAPTURE.COMPLETED"})
            assert r_bad.status_code == 400

    # Valid refund webhook + duplicate event idempotency
    refund_evt = {
        "id": "EVT-REFUND-1",
        "event_type": "PAYMENT.CAPTURE.REFUNDED",
        "resource": {
            "id": "PP-REF-1",
            "supplementary_data": {"related_ids": {"order_id": "PP-ORD-1001"}},
        },
    }
    with patch("app.paypal.verify_paypal_webhook_signature", new_callable=AsyncMock, return_value=True):
        async with AsyncClient(transport=ASGITransport(app=alice_app), base_url="http://test") as ac:
            r_ref = await ac.post("/api/billing/paypal/webhook", json=refund_evt)
            assert r_ref.status_code == 200
            r_ref_dup = await ac.post("/api/billing/paypal/webhook", json=refund_evt)
            assert r_ref_dup.status_code == 200
            assert r_ref_dup.json()["duplicate"] is True

    async with AsyncSessionLocal() as db:
        alice_db = await db.get(User, alice.id)
        pay = (await db.execute(select(Payment).where(Payment.paypal_order_id == "PP-ORD-1001"))).scalar_one()
        assert pay.status == "refunded"
        assert alice_db.plan_tier == "expired"
        ev_rows = (
            await db.execute(select(BillingWebhookEvent).where(BillingWebhookEvent.event_id == "paypal:EVT-REFUND-1"))
        ).scalars().all()
        assert len(ev_rows) == 1


@pytest.mark.asyncio
async def test_paypal_partial_refund_preserves_plan_and_admin_health_safe(monkeypatch):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    monkeypatch.setenv("PAYPAL_MODE", "live")
    monkeypatch.setenv("PAYPAL_CLIENT_ID", "cid-part")
    monkeypatch.setenv("PAYPAL_CLIENT_SECRET", "sec-part")
    monkeypatch.setenv("PAYPAL_WEBHOOK_ID", "wh-part")

    async with AsyncSessionLocal() as db:
        u = User(email="pp-partial@test.io", username="pppartial", role="user", is_active=True, plan_tier="solo_monthly", max_inboxes=5)
        db.add(u)
        await db.flush()
        p = Payment(
            user_id=u.id,
            plan_tier="solo_monthly",
            amount_usd_cents=2099,
            currency="USD",
            provider="paypal",
            paypal_order_id="PP-ORD-PART-1",
            paypal_capture_id="PP-CAP-PART-1",
            razorpay_order_id="paypal:PP-ORD-PART-1",
            razorpay_payment_id="paypal:PP-CAP-PART-1",
            status="captured",
            billing_period_end=dt.datetime.utcnow() + dt.timedelta(days=20),
        )
        db.add(p)
        await db.commit()
        uid = u.id

    app = _make_app(u)
    partial_evt = {
        "id": "EVT-PARTIAL-1",
        "event_type": "PAYMENT.CAPTURE.REFUNDED",
        "resource": {
            "id": "PP-REF-PART-1",
            "amount": {"currency_code": "USD", "value": "5.00"},
            "supplementary_data": {"related_ids": {"order_id": "PP-ORD-PART-1"}},
        },
    }
    with patch("app.paypal.verify_paypal_webhook_signature", new_callable=AsyncMock, return_value=True):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r = await ac.post("/api/billing/paypal/webhook", json=partial_evt)
            assert r.status_code == 200
            assert r.json()["partial_refund"] is True

    async with AsyncSessionLocal() as db:
        u_db = await db.get(User, uid)
        p_db = (await db.execute(select(Payment).where(Payment.paypal_order_id == "PP-ORD-PART-1"))).scalar_one()
        # Partial refund MUST NOT revoke active access
        assert u_db.plan_tier == "solo_monthly"
        assert p_db.status == "captured"

    # Read-only health check leaks zero secrets and reports subscriptions probe
    mock_tok = MagicMock()
    mock_tok.status_code = 200
    mock_tok.json.return_value = {"access_token": "tok-health", "expires_in": 3600}
    mock_plans = MagicMock()
    mock_plans.status_code = 200
    with (
        patch("app.paypal.get_paypal_access_token", new_callable=AsyncMock, return_value="tok-health"),
        patch("app.paypal.httpx.AsyncClient.get", new_callable=AsyncMock, return_value=mock_plans),
    ):
        health = await pp.check_paypal_live_connectivity()
        assert health["oauth_ok"] is True
        assert health["api_base"] == "https://api-m.paypal.com"
        assert health["subscriptions_api_accessible"] is True
        assert "client_secret" not in health
        assert "sec-part" not in json.dumps(health)
