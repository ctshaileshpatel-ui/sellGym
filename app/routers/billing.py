"""USD billing, Razorpay checkout/webhook, QR/PDF receipts, and founder revenue routes."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.auth import get_current_user, is_super_admin, require_admin
from app.billing import (
    CHECKOUT_PAID_PLANS,
    LEGACY_CHECKOUT_ALIASES,
    PAID_PLANS,
    PLAN_CONFIG,
    _verify_receipt_url,
    activate_paid_plan_for_payment,
    apply_failure_for_payment,
    apply_refund_for_payment,
    cancel_razorpay_subscription,
    capture_razorpay_payment,
    compute_billing_snapshot,
    count_user_inboxes,
    create_razorpay_subscription,
    ensure_user_billing_defaults,
    fetch_razorpay_payment,
    fetch_razorpay_subscription,
    find_receipt_by_token,
    format_usd_cents,
    generate_qr_png_bytes,
    generate_qr_svg_data_uri,
    generate_receipt_pdf_bytes,
    get_plan_display_name,
    get_plan_limits,
    get_razorpay_checkout_mode,
    get_razorpay_credentials,
    get_razorpay_plan_id,
    get_receipt_raw_token,
    get_tier_by_razorpay_plan_id,
    get_user_usage_counters,
    is_billing_admin,
    mask_email,
    run_billing_lifecycle_sweep,
    send_payment_receipt_email,
    soft_pause_expired_user_campaigns,
    validate_razorpay_payment_entity,
    verify_razorpay_payment_signature,
    verify_razorpay_subscription_signature,
    verify_razorpay_webhook_signature,
)
from app.database import get_db
from app.models import BillingReminder, BillingWebhookEvent, Payment, PaymentReceipt, User
from app.rate_limit import limiter
from app.settings_manager import settings

log = logging.getLogger("quickly.billing.router")

router = APIRouter(prefix="/api/billing", tags=["billing"])
public_router = APIRouter(prefix="/api/billing", tags=["billing"])
admin_router = APIRouter(prefix="/api/admin/billing", tags=["admin-billing"])


class CreateOrderRequest(BaseModel):
    plan_tier: str = Field(..., min_length=1, max_length=32)


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str = Field(..., min_length=4, max_length=128)
    razorpay_payment_id: str = Field(..., min_length=4, max_length=128)
    razorpay_signature: str = Field(..., min_length=16, max_length=256)


class VerifySubscriptionRequest(BaseModel):
    razorpay_subscription_id: str = Field(..., min_length=4, max_length=128)
    razorpay_payment_id: str = Field(..., min_length=4, max_length=128)
    razorpay_signature: str = Field(..., min_length=16, max_length=256)
    plan_tier: str | None = Field(None, max_length=32)


def _public_plan_catalog() -> list[dict]:
    order = ("trial", "solo_monthly", "solo_yearly", "agency_monthly", "agency_yearly")
    return [
        {
            "tier": PLAN_CONFIG[k]["tier"],
            "name": PLAN_CONFIG[k]["name"],
            "family": PLAN_CONFIG[k].get("family", k),
            "interval": PLAN_CONFIG[k].get("interval", k),
            "amount_usd_cents": PLAN_CONFIG[k]["amount_usd_cents"],
            "amount_display": PLAN_CONFIG[k]["amount_display"],
            "duration_days": PLAN_CONFIG[k]["duration_days"],
            "max_inboxes": PLAN_CONFIG[k]["max_inboxes"],
            "max_emails_limit": PLAN_CONFIG[k]["max_emails_limit"],
            "emails_period": PLAN_CONFIG[k]["emails_period"],
            "max_contacts_limit": PLAN_CONFIG[k]["max_contacts_limit"],
            "paid": PLAN_CONFIG[k]["paid"],
            "subscription_enabled": bool(get_razorpay_plan_id(k)) if PLAN_CONFIG[k]["paid"] else False,
        }
        for k in order
    ]


@router.get("/status")
async def billing_status(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ensure_user_billing_defaults(user)
    snapshot = await get_user_usage_counters(db, user)
    key_id, key_secret, _wh = get_razorpay_credentials()
    checkout_mode = get_razorpay_checkout_mode(key_id, key_secret)
    catalog = _public_plan_catalog()
    live_blocked = checkout_mode == "live_blocked"
    snapshot["razorpay_configured"] = bool(key_id and key_secret) and not live_blocked
    snapshot["checkout_mode"] = checkout_mode
    snapshot["live_collection_blocked"] = live_blocked
    snapshot["subscriptions_configured"] = (not live_blocked) and any(
        p["subscription_enabled"] for p in catalog if p["paid"]
    )
    snapshot["checkout_paths"] = {
        "order_based": checkout_mode if (key_id and key_secret) else "inactive",
        "recurring_subscription": (
            checkout_mode if (key_id and key_secret and any(p["subscription_enabled"] for p in catalog if p["paid"])) else "inactive"
        ),
    }
    snapshot["plans"] = catalog
    from app.paypal import get_public_paypal_status
    snapshot["paypal"] = get_public_paypal_status()
    await db.commit()
    return snapshot


@router.post("/create-order")
async def create_billing_order(
    payload: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    requested_tier = (payload.plan_tier or "").strip().lower()
    if requested_tier == "mega_3yr":
        raise HTTPException(400, "Selected plan is no longer available")
    plan = PLAN_CONFIG.get(requested_tier)
    if not plan or requested_tier not in CHECKOUT_PAID_PLANS or not plan.get("paid"):
        raise HTTPException(400, "Unsupported paid plan tier")

    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(
            503,
            "Billing checkout is not configured on this server (missing RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET).",
        )
    if get_razorpay_checkout_mode(key_id, key_secret) == "live_blocked":
        raise HTTPException(
            503,
            "Live Razorpay collection is disabled pending payment provider eligibility approval.",
        )

    amount_cents = int(plan["amount_usd_cents"])
    receipt_ref = f"sg_u{user.id}_{int(time_provider.utcnow().timestamp())}"[:40]
    order_body = {
        "amount": amount_cents,
        "currency": "USD",
        "receipt": receipt_ref,
        "notes": {
            "user_id": str(user.id),
            "user_email": user.email,
            "plan_tier": requested_tier,
        },
    }

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.razorpay.com/v1/orders",
                auth=(key_id, key_secret),
                json=order_body,
            )
    except Exception as exc:
        log.error("Razorpay order creation failed for user=%s: %s", user.id, exc)
        raise HTTPException(502, "Could not reach payment processor. Please try again.") from exc

    if resp.status_code not in (200, 201):
        log.error("Razorpay /v1/orders returned %s: %s", resp.status_code, resp.text[:300])
        raise HTTPException(502, "Payment order initialization failed.")

    order_data = resp.json()
    order_id = str(order_data.get("id") or "")
    if not order_id:
        raise HTTPException(502, "Payment order response missing id")
    if int(order_data.get("amount") or amount_cents) != amount_cents or str(order_data.get("currency") or "USD").upper() != "USD":
        log.error("Razorpay /v1/orders returned unexpected amount/currency: %s", order_data)
        raise HTTPException(502, "Payment order validation failed.")

    payment = Payment(
        user_id=user.id,
        plan_tier=requested_tier,
        amount_usd_cents=amount_cents,
        currency="USD",
        razorpay_order_id=order_id,
        status="created",
    )
    db.add(payment)
    await db.commit()

    return {
        "order_id": order_id,
        "amount": amount_cents,
        "currency": "USD",
        "key_id": key_id,
        "user_email": user.email,
        "user_name": user.username,
        "plan_tier": requested_tier,
        "plan_name": plan["name"],
    }


async def _after_capture_side_effects(
    db: AsyncSession,
    receipt: PaymentReceipt,
    payment: Payment,
    user: User,
    resumed_campaign_ids: list[int],
    background_tasks: BackgroundTasks,
) -> None:
    if resumed_campaign_ids:
        from app.routers.schedule import enqueue_campaigns_recalculate

        await enqueue_campaigns_recalculate(resumed_campaign_ids, background_tasks)
    background_tasks.add_task(send_payment_receipt_email, receipt, payment, user)


@router.post("/verify")
async def verify_billing_payment(
    payload: VerifyPaymentRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(503, "Billing verification key not configured")

    if not verify_razorpay_payment_signature(
        payload.razorpay_order_id,
        payload.razorpay_payment_id,
        payload.razorpay_signature,
        key_secret,
    ):
        raise HTTPException(400, "Invalid payment verification signature")

    payment = (
        await db.execute(
            select(Payment)
            .where(
                Payment.razorpay_order_id == payload.razorpay_order_id,
                Payment.user_id == user.id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(404, "Payment order not found")

    # Guard against replaying a captured payment_id across a different order.
    dup_pay = (
        await db.execute(
            select(Payment.id).where(
                Payment.razorpay_payment_id == payload.razorpay_payment_id,
                Payment.id != payment.id,
            )
        )
    ).scalar_one_or_none()
    if dup_pay is not None:
        raise HTTPException(409, "Razorpay payment ID is already linked to another order")

    if payment.status == "refunded":
        raise HTTPException(409, "This payment has been refunded and cannot be activated.")
    if payment.status == "failed":
        raise HTTPException(409, "This payment failed and cannot be activated.")

    already_captured = payment.status == "captured"
    if not already_captured:
        rp_payment = await fetch_razorpay_payment(payload.razorpay_payment_id, key_id, key_secret)
        if str(rp_payment.get("status") or "").lower() == "authorized":
            rp_payment = await capture_razorpay_payment(
                payload.razorpay_payment_id,
                int(payment.amount_usd_cents),
                str(payment.currency or "USD"),
                key_id,
                key_secret,
            )
        err = validate_razorpay_payment_entity(rp_payment, payment, require_captured=True)
        if err:
            raise HTTPException(400, err)

    receipt, resumed_ids = await activate_paid_plan_for_payment(
        db,
        payment,
        razorpay_payment_id=payload.razorpay_payment_id,
        razorpay_signature=payload.razorpay_signature,
    )
    await db.commit()

    if not already_captured:
        await _after_capture_side_effects(db, receipt, payment, user, resumed_ids, background_tasks)

    usage_snap = await get_user_usage_counters(db, user)
    raw_token = get_receipt_raw_token(receipt)
    verify_url = _verify_receipt_url(raw_token) if raw_token else None
    return {
        "ok": True,
        "receipt_number": receipt.receipt_number,
        "verification_token": raw_token,
        "verify_url": verify_url,
        "pdf_url": f"/api/billing/payments/{payment.id}/pdf",
        "qr_data_uri": generate_qr_svg_data_uri(verify_url) if verify_url else "",
        "plan_name": get_plan_display_name(payment.plan_tier),
        "amount_display": format_usd_cents(payment.amount_usd_cents),
        "currency": payment.currency,
        "status": str(payment.status or "captured").upper(),
        "transaction_ref": payment.razorpay_payment_id or payment.razorpay_order_id,
        "payment_date": (payment.captured_at or receipt.issued_at).isoformat() + "Z"
        if (payment.captured_at or receipt.issued_at)
        else None,
        "resumed_campaigns": len(resumed_ids),
        "billing": usage_snap,
    }


@router.post("/create-subscription")
async def create_billing_subscription(
    payload: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    requested_tier = (payload.plan_tier or "").strip().lower()
    if requested_tier == "mega_3yr":
        raise HTTPException(400, "Selected plan is no longer available")
    plan = PLAN_CONFIG.get(requested_tier)
    if not plan or requested_tier not in CHECKOUT_PAID_PLANS or not plan.get("paid"):
        raise HTTPException(400, "Unsupported paid plan tier")

    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(
            503,
            "Billing checkout is not configured on this server (missing RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET).",
        )
    if get_razorpay_checkout_mode(key_id, key_secret) == "live_blocked":
        raise HTTPException(
            503,
            "Live Razorpay collection is disabled pending payment provider eligibility approval.",
        )

    plan_id = get_razorpay_plan_id(requested_tier)
    if not plan_id:
        raise HTTPException(
            400,
            f"Recurring Razorpay Plan ID is not configured for '{requested_tier}'. Set RAZORPAY_PLAN_{requested_tier.upper()} or use one-time order checkout.",
        )

    total_count = 10 if plan.get("interval") == "yearly" else 120
    sub_data = await create_razorpay_subscription(
        plan_id=plan_id,
        user=user,
        total_count=total_count,
        notes={"plan_tier": requested_tier},
    )
    sub_id = str(sub_data.get("id") or "")
    if not sub_id:
        raise HTTPException(502, "Razorpay subscription response missing id")

    user.razorpay_subscription_id = sub_id
    user.subscription_status = str(sub_data.get("status") or "created")
    await db.commit()

    return {
        "subscription_id": sub_id,
        "plan_id": plan_id,
        "amount": int(plan["amount_usd_cents"]),
        "currency": "USD",
        "key_id": key_id,
        "user_email": user.email,
        "user_name": user.username,
        "plan_tier": requested_tier,
        "plan_name": plan["name"],
    }


@router.post("/verify-subscription")
async def verify_billing_subscription(
    payload: VerifySubscriptionRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(503, "Billing verification key not configured")

    if not verify_razorpay_subscription_signature(
        payload.razorpay_payment_id,
        payload.razorpay_subscription_id,
        payload.razorpay_signature,
        key_secret,
    ):
        raise HTTPException(400, "Invalid subscription payment verification signature")

    sub_data = await fetch_razorpay_subscription(payload.razorpay_subscription_id)
    plan_id = str((sub_data or {}).get("plan_id") or "")
    resolved_tier = (
        get_tier_by_razorpay_plan_id(plan_id)
        or ((sub_data or {}).get("notes") or {}).get("plan_tier")
        or (payload.plan_tier or "").strip().lower()
    )
    if resolved_tier not in CHECKOUT_PAID_PLANS:
        raise HTTPException(400, "Unable to match Razorpay subscription to an active sellGym plan tier")

    plan = PLAN_CONFIG[resolved_tier]
    rp_payment = await fetch_razorpay_payment(payload.razorpay_payment_id, key_id, key_secret)
    if str(rp_payment.get("status") or "").lower() == "authorized":
        rp_payment = await capture_razorpay_payment(
            payload.razorpay_payment_id,
            int(plan["amount_usd_cents"]),
            "USD",
            key_id,
            key_secret,
        )

    existing_payment = (
        await db.execute(
            select(Payment)
            .where(Payment.razorpay_payment_id == payload.razorpay_payment_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if existing_payment is not None and existing_payment.user_id != user.id:
        raise HTTPException(409, "Razorpay payment ID is already linked to another account")

    order_id_val = str(rp_payment.get("order_id") or f"subpay:{payload.razorpay_payment_id}")[:128]
    if existing_payment is None:
        existing_payment = Payment(
            user_id=user.id,
            plan_tier=resolved_tier,
            amount_usd_cents=int(plan["amount_usd_cents"]),
            currency="USD",
            razorpay_order_id=order_id_val,
            razorpay_subscription_id=payload.razorpay_subscription_id,
            razorpay_invoice_id=str(rp_payment.get("invoice_id") or "") or None,
            status="created",
        )
        db.add(existing_payment)
        await db.flush()

    err = validate_razorpay_payment_entity(rp_payment, existing_payment, require_captured=True)
    if err:
        raise HTTPException(400, err)

    already_captured = existing_payment.status == "captured"
    receipt, resumed_ids = await activate_paid_plan_for_payment(
        db,
        existing_payment,
        razorpay_payment_id=payload.razorpay_payment_id,
        razorpay_signature=payload.razorpay_signature,
    )
    user.razorpay_subscription_id = payload.razorpay_subscription_id
    user.subscription_status = "active"
    user.subscription_current_end = existing_payment.billing_period_end
    await db.commit()

    if not already_captured:
        await _after_capture_side_effects(db, receipt, existing_payment, user, resumed_ids, background_tasks)

    usage_snap = await get_user_usage_counters(db, user)
    raw_token = get_receipt_raw_token(receipt)
    verify_url = _verify_receipt_url(raw_token) if raw_token else None
    return {
        "ok": True,
        "receipt_number": receipt.receipt_number,
        "verification_token": raw_token,
        "verify_url": verify_url,
        "pdf_url": f"/api/billing/payments/{existing_payment.id}/pdf",
        "qr_data_uri": generate_qr_svg_data_uri(verify_url) if verify_url else "",
        "plan_name": get_plan_display_name(existing_payment.plan_tier),
        "amount_display": format_usd_cents(existing_payment.amount_usd_cents),
        "currency": existing_payment.currency,
        "status": str(existing_payment.status or "captured").upper(),
        "transaction_ref": existing_payment.razorpay_payment_id or existing_payment.razorpay_subscription_id,
        "payment_date": (existing_payment.captured_at or receipt.issued_at).isoformat() + "Z"
        if (existing_payment.captured_at or receipt.issued_at)
        else None,
        "resumed_campaigns": len(resumed_ids),
        "billing": usage_snap,
    }


@router.post("/cancel-subscription")
async def cancel_billing_subscription(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sub_id = (getattr(user, "razorpay_subscription_id", None) or "").strip()
    if not sub_id:
        raise HTTPException(400, "No active recurring subscription linked to your account.")
    res = await cancel_razorpay_subscription(sub_id, cancel_at_cycle_end=True)
    user.subscription_status = str(res.get("status") or "cancelled")
    await db.commit()
    return {
        "ok": True,
        "subscription_id": sub_id,
        "subscription_status": user.subscription_status,
        "plan_expires_at": user.plan_expires_at.isoformat() + "Z" if user.plan_expires_at else None,
    }


def _verification_status_for_payment(payment: Payment) -> str:
    st = str(payment.status or "").lower()
    if st == "captured":
        return "VALID"
    if st == "refunded":
        return "REFUNDED"
    return "INVALID"


@router.get("/history")
async def billing_history(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = (
        await db.execute(
            select(Payment, PaymentReceipt)
            .outerjoin(PaymentReceipt, PaymentReceipt.payment_id == Payment.id)
            .where(Payment.user_id == user.id)
            .order_by(desc(Payment.created_at), desc(Payment.id))
            .limit(100)
        )
    ).all()

    items = []
    for p, r in rows:
        raw_tok = get_receipt_raw_token(r)
        items.append({
            "id": p.id,
            "plan_tier": p.plan_tier,
            "plan_name": get_plan_display_name(p.plan_tier),
            "amount_usd_cents": p.amount_usd_cents,
            "amount_display": format_usd_cents(p.amount_usd_cents),
            "currency": p.currency,
            "status": p.status,
            "provider": getattr(p, "provider", "razorpay") or "razorpay",
            "verification_status": _verification_status_for_payment(p) if r else "UNVERIFIED",
            "razorpay_order_id": p.razorpay_order_id,
            "razorpay_payment_id": p.razorpay_payment_id,
            "paypal_order_id": getattr(p, "paypal_order_id", None),
            "paypal_capture_id": getattr(p, "paypal_capture_id", None),
            "paypal_subscription_id": getattr(p, "paypal_subscription_id", None),
            "billing_period_start": p.billing_period_start.isoformat() + "Z" if p.billing_period_start else None,
            "billing_period_end": p.billing_period_end.isoformat() + "Z" if p.billing_period_end else None,
            "captured_at": p.captured_at.isoformat() + "Z" if getattr(p, "captured_at", None) else None,
            "refunded_at": p.refunded_at.isoformat() + "Z" if getattr(p, "refunded_at", None) else None,
            "created_at": p.created_at.isoformat() + "Z" if p.created_at else None,
            "receipt_number": r.receipt_number if r else None,
            "receipt_created_at": r.issued_at.isoformat() + "Z" if r and r.issued_at else None,
            "verification_token": raw_tok,
            "verify_url": f"/verify/receipt/{raw_tok}" if raw_tok else None,
            "pdf_url": f"/api/billing/payments/{p.id}/pdf" if r else None,
        })
    return {"items": items}


@router.get("/payments/{payment_id}/pdf")
async def download_own_receipt_pdf(
    payment_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Authenticated receipt PDF download enforced by payment ownership or super-admin role."""
    stmt = (
        select(PaymentReceipt, Payment, User)
        .join(Payment, PaymentReceipt.payment_id == Payment.id)
        .join(User, PaymentReceipt.user_id == User.id)
        .where(Payment.id == payment_id)
    )
    if not is_super_admin(user):
        stmt = stmt.where(Payment.user_id == user.id)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise HTTPException(404, "Receipt not found")

    receipt, payment, owner = row
    pdf_bytes = generate_receipt_pdf_bytes(
        receipt,
        payment,
        owner,
        raw_token=get_receipt_raw_token(receipt),
        include_customer_email=True,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="sellGym-Receipt-{receipt.receipt_number}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@public_router.post("/webhook")
async def billing_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Idempotent, signature-verified Razorpay webhook for capture, failure, and refund events."""
    _, _, webhook_secret = get_razorpay_credentials()
    if not webhook_secret:
        raise HTTPException(503, "Webhook secret not configured")

    raw_body = await request.body()
    sig = request.headers.get("X-Razorpay-Signature", "")
    if not verify_razorpay_webhook_signature(raw_body, sig, webhook_secret):
        raise HTTPException(401, "Invalid webhook signature")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(400, "Invalid JSON webhook payload") from exc

    event_name = str(event.get("event") or "").strip()
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    header_event_id = (request.headers.get("X-Razorpay-Event-Id") or "").strip()
    event_id = header_event_id or f"sha256:{payload_hash}"

    pay_entity = ((event.get("payload") or {}).get("payment") or {}).get("entity") or {}
    refund_entity = ((event.get("payload") or {}).get("refund") or {}).get("entity") or {}
    order_entity = ((event.get("payload") or {}).get("order") or {}).get("entity") or {}

    order_id = str(pay_entity.get("order_id") or order_entity.get("id") or "")
    payment_id = str(refund_entity.get("payment_id") or pay_entity.get("id") or "")

    # Durably record the event ID before processing; duplicate replays exit immediately.
    wh_row = BillingWebhookEvent(
        event_id=event_id[:128],
        event_type=event_name[:64] or "unknown",
        order_id=order_id[:128] or None,
        payment_id=payment_id[:128] or None,
        payload_hash=payload_hash,
        status="processing",
    )
    try:
        async with db.begin_nested():
            db.add(wh_row)
            await db.flush()
    except IntegrityError:
        return {"ok": True, "duplicate": True, "event_id": event_id}

    now = time_provider.utcnow()

    if event_name in ("payment.captured", "order.paid"):
        if not order_id:
            wh_row.status = "ignored_missing_order"
            wh_row.processed_at = now
            await db.commit()
            return {"ok": True, "ignored": "missing_order_id"}

        payment = (
            await db.execute(
                select(Payment).where(Payment.razorpay_order_id == order_id).with_for_update()
            )
        ).scalar_one_or_none()
        if payment is None:
            wh_row.status = "ignored_unknown_order"
            wh_row.processed_at = now
            await db.commit()
            return {"ok": True, "ignored": "unknown_order"}

        if payment.status == "refunded":
            wh_row.status = "ignored_already_refunded"
            wh_row.processed_at = now
            await db.commit()
            return {"ok": True, "ignored": "already_refunded"}

        if pay_entity:
            err = validate_razorpay_payment_entity(pay_entity, payment, require_captured=True)
            if err:
                log.warning("Webhook %s rejected for order %s: %s", event_name, order_id, err)
                wh_row.status = "rejected_validation"
                wh_row.processed_at = now
                await db.commit()
                return {"ok": True, "ignored": err}

        if payment_id:
            dup_pay = (
                await db.execute(
                    select(Payment.id).where(
                        Payment.razorpay_payment_id == payment_id,
                        Payment.id != payment.id,
                    )
                )
            ).scalar_one_or_none()
            if dup_pay is not None:
                wh_row.status = "rejected_duplicate_payment_id"
                wh_row.processed_at = now
                await db.commit()
                return {"ok": True, "ignored": "duplicate_payment_id"}

        already_captured = payment.status == "captured"
        receipt, resumed_ids = await activate_paid_plan_for_payment(
            db,
            payment,
            razorpay_payment_id=payment_id or None,
        )
        user = await db.get(User, payment.user_id)
        wh_row.status = "processed"
        wh_row.processed_at = time_provider.utcnow()
        await db.commit()

        if not already_captured and user is not None:
            await _after_capture_side_effects(db, receipt, payment, user, resumed_ids, background_tasks)

        return {"ok": True, "receipt_number": receipt.receipt_number}

    if event_name == "payment.failed":
        payment = None
        if order_id:
            payment = (
                await db.execute(
                    select(Payment).where(Payment.razorpay_order_id == order_id).with_for_update()
                )
            ).scalar_one_or_none()
        if payment is not None:
            reason = pay_entity.get("error_description") or pay_entity.get("error_reason") or "Payment failed"
            await apply_failure_for_payment(db, payment, reason=str(reason))
        wh_row.status = "processed"
        wh_row.processed_at = now
        await db.commit()
        return {"ok": True, "event": event_name}

    if event_name in ("payment.refunded", "refund.processed", "refund.created"):
        payment = None
        if payment_id:
            payment = (
                await db.execute(
                    select(Payment).where(Payment.razorpay_payment_id == payment_id).with_for_update()
                )
            ).scalar_one_or_none()
        if payment is None and order_id:
            payment = (
                await db.execute(
                    select(Payment).where(Payment.razorpay_order_id == order_id).with_for_update()
                )
            ).scalar_one_or_none()
        if payment is None:
            wh_row.status = "ignored_unknown_payment"
            wh_row.processed_at = now
            await db.commit()
            return {"ok": True, "ignored": "unknown_payment"}

        refund_id = str(refund_entity.get("id") or "")
        await apply_refund_for_payment(db, payment, refund_id=refund_id or None, now=now)
        wh_row.status = "processed"
        wh_row.processed_at = time_provider.utcnow()
        await db.commit()
        return {"ok": True, "status": "refunded", "order_id": payment.razorpay_order_id}

    if event_name.startswith("subscription."):
        sub_entity = ((event.get("payload") or {}).get("subscription") or {}).get("entity") or {}
        sub_id = str(sub_entity.get("id") or "")
        sub_notes = sub_entity.get("notes") or {}
        sub_plan_id = str(sub_entity.get("plan_id") or "")
        resolved_tier = (
            get_tier_by_razorpay_plan_id(sub_plan_id)
            or str(sub_notes.get("plan_tier") or "").strip().lower()
        )
        sub_user: User | None = None
        if sub_id:
            sub_user = (
                await db.execute(select(User).where(User.razorpay_subscription_id == sub_id))
            ).scalar_one_or_none()
        if sub_user is None and sub_notes.get("user_id"):
            try:
                sub_user = await db.get(User, int(sub_notes["user_id"]))
            except (TypeError, ValueError):
                sub_user = None

        if sub_user is None:
            wh_row.status = "ignored_unknown_subscription_user"
            wh_row.processed_at = now
            await db.commit()
            return {"ok": True, "ignored": "unknown_subscription_user"}

        if sub_id and not sub_user.razorpay_subscription_id:
            sub_user.razorpay_subscription_id = sub_id

        current_end_ts = sub_entity.get("current_end")
        current_end_dt = (
            datetime.fromtimestamp(int(current_end_ts), tz=timezone.utc).replace(tzinfo=None)
            if current_end_ts
            else None
        )

        if event_name == "subscription.authenticated":
            sub_user.subscription_status = "authenticated"
            if current_end_dt:
                sub_user.subscription_current_end = current_end_dt
        elif event_name in ("subscription.activated", "subscription.resumed"):
            sub_user.subscription_status = "active"
            if resolved_tier in CHECKOUT_PAID_PLANS and not is_super_admin(sub_user):
                sub_user.plan_tier = resolved_tier
                sub_user.max_inboxes = int(PLAN_CONFIG[resolved_tier]["max_inboxes"])
                if current_end_dt and (sub_user.plan_expires_at is None or current_end_dt > sub_user.plan_expires_at):
                    sub_user.plan_expires_at = current_end_dt
            if current_end_dt:
                sub_user.subscription_current_end = current_end_dt
            # Resume paused_billing campaigns if expiry is in future
            if sub_user.plan_expires_at is None or sub_user.plan_expires_at > now:
                from app.models import Campaign
                paused_camps = list(
                    (
                        await db.execute(
                            select(Campaign).where(
                                Campaign.owner_id == sub_user.id,
                                Campaign.status == "paused_billing",
                            )
                        )
                    ).scalars().all()
                )
                resumed_ids = []
                for camp in paused_camps:
                    camp.paused = False
                    camp.status = "active"
                    resumed_ids.append(camp.id)
                wh_row.status = "processed"
                wh_row.processed_at = time_provider.utcnow()
                await db.commit()
                if resumed_ids:
                    from app.routers.schedule import enqueue_campaigns_recalculate
                    await enqueue_campaigns_recalculate(resumed_ids, background_tasks)
                return {"ok": True, "event": event_name, "resumed_campaigns": len(resumed_ids)}
        elif event_name == "subscription.charged":
            pay_id = str(pay_entity.get("id") or "")
            inv_id = str(pay_entity.get("invoice_id") or sub_entity.get("latest_invoice") or "")
            if resolved_tier not in CHECKOUT_PAID_PLANS:
                resolved_tier = sub_user.plan_tier if sub_user.plan_tier in CHECKOUT_PAID_PLANS else "solo_monthly"
            plan_meta = PLAN_CONFIG[resolved_tier]
            existing_pay = (
                await db.execute(
                    select(Payment)
                    .where(Payment.razorpay_payment_id == pay_id)
                    .with_for_update()
                )
            ).scalar_one_or_none() if pay_id else None
            if existing_pay is None:
                syn_order_id = str(order_id or f"subpay:{pay_id or wh_row.event_id}")[:128]
                existing_pay = Payment(
                    user_id=sub_user.id,
                    plan_tier=resolved_tier,
                    amount_usd_cents=int(plan_meta["amount_usd_cents"]),
                    currency="USD",
                    razorpay_order_id=syn_order_id,
                    razorpay_subscription_id=sub_id or None,
                    razorpay_invoice_id=inv_id or None,
                    razorpay_payment_id=pay_id or None,
                    status="created",
                )
                db.add(existing_pay)
                await db.flush()
            already_captured = existing_pay.status == "captured"
            receipt, resumed_ids = await activate_paid_plan_for_payment(
                db,
                existing_pay,
                razorpay_payment_id=pay_id or None,
                now=now,
            )
            sub_user.subscription_status = "active"
            if current_end_dt:
                sub_user.subscription_current_end = current_end_dt
                if current_end_dt > (sub_user.plan_expires_at or now):
                    sub_user.plan_expires_at = current_end_dt
            wh_row.status = "processed"
            wh_row.processed_at = time_provider.utcnow()
            await db.commit()
            if not already_captured:
                await _after_capture_side_effects(db, receipt, existing_pay, sub_user, resumed_ids, background_tasks)
            return {"ok": True, "event": event_name, "receipt_number": receipt.receipt_number}
        elif event_name == "subscription.pending":
            sub_user.subscription_status = "pending"
        elif event_name == "subscription.halted":
            sub_user.subscription_status = "halted"
            if not is_super_admin(sub_user):
                await soft_pause_expired_user_campaigns(db, sub_user, now)
        elif event_name == "subscription.updated":
            sub_user.subscription_status = str(sub_entity.get("status") or sub_user.subscription_status or "active")
            if resolved_tier in CHECKOUT_PAID_PLANS and not is_super_admin(sub_user):
                sub_user.plan_tier = resolved_tier
                sub_user.max_inboxes = int(PLAN_CONFIG[resolved_tier]["max_inboxes"])
            if current_end_dt:
                sub_user.subscription_current_end = current_end_dt
        elif event_name == "subscription.cancelled":
            sub_user.subscription_status = "cancelled"
        elif event_name == "subscription.completed":
            sub_user.subscription_status = "completed"
        elif event_name == "subscription.paused":
            sub_user.subscription_status = "paused"

        wh_row.status = "processed"
        wh_row.processed_at = time_provider.utcnow()
        await db.commit()
        return {"ok": True, "event": event_name, "subscription_status": sub_user.subscription_status}

    wh_row.status = "ignored"
    wh_row.processed_at = now
    await db.commit()
    return {"ok": True, "ignored": event_name}


@public_router.get("/verify-receipt/{verification_token}")
@limiter.limit("30/minute")
async def verify_receipt_public(
    request: Request,
    verification_token: str,
    db: AsyncSession = Depends(get_db),
):
    """Public anti-fraud verification endpoint for QR receipt tokens (never leaks PII)."""
    row = await find_receipt_by_token(db, verification_token)
    if row is None:
        return {"valid": False, "verification_status": "INVALID"}

    receipt, payment, user = row
    pay_status = str(payment.status or "").lower()
    if pay_status == "refunded":
        verification_status = "REFUNDED"
        is_valid = False
    elif pay_status == "captured":
        verification_status = "VALID"
        is_valid = True
    else:
        return {"valid": False, "verification_status": "INVALID"}

    clean_token = verification_token.strip()
    verify_url = _verify_receipt_url(clean_token)
    payment_dt = getattr(payment, "captured_at", None) or receipt.issued_at
    return {
        "valid": is_valid,
        "verification_status": verification_status,
        "receipt_number": receipt.receipt_number,
        "masked_email": mask_email(user.email),
        "plan_tier": payment.plan_tier,
        "plan_name": get_plan_display_name(payment.plan_tier),
        "amount_usd_cents": payment.amount_usd_cents,
        "amount_display": format_usd_cents(payment.amount_usd_cents),
        "currency": payment.currency,
        "status": pay_status.upper(),
        "provider": "PayPal" if getattr(payment, "provider", "razorpay") == "paypal" else "Razorpay",
        "payment_date": payment_dt.isoformat() + "Z" if payment_dt else None,
        "issued_at": receipt.issued_at.isoformat() + "Z" if receipt.issued_at else None,
        "refunded_at": payment.refunded_at.isoformat() + "Z" if getattr(payment, "refunded_at", None) else None,
        "billing_period_start": payment.billing_period_start.isoformat() + "Z" if payment.billing_period_start else None,
        "billing_period_end": payment.billing_period_end.isoformat() + "Z" if payment.billing_period_end else None,
        "transaction_ref": (
            (payment.paypal_capture_id or payment.paypal_order_id)
            if getattr(payment, "provider", "razorpay") == "paypal"
            else (payment.razorpay_payment_id or payment.razorpay_order_id)
        ),
        "pdf_url": f"/api/billing/receipts/{clean_token}/pdf",
        "qr_data_uri": generate_qr_svg_data_uri(verify_url),
    }


@public_router.get("/receipts/{verification_token}/pdf")
@limiter.limit("30/minute")
async def download_receipt_pdf(
    request: Request,
    verification_token: str,
    db: AsyncSession = Depends(get_db),
):
    row = await find_receipt_by_token(db, verification_token)
    if row is None:
        raise HTTPException(404, "Receipt not found")

    receipt, payment, user = row
    if str(payment.status or "").lower() not in ("captured", "refunded"):
        raise HTTPException(404, "Receipt not found")

    pdf_bytes = generate_receipt_pdf_bytes(
        receipt,
        payment,
        user,
        raw_token=verification_token.strip(),
        include_customer_email=False,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="sellGym-Receipt-{receipt.receipt_number}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@public_router.get("/receipts/{verification_token}/qr.png")
@limiter.limit("60/minute")
async def download_receipt_qr_png(
    request: Request,
    verification_token: str,
    db: AsyncSession = Depends(get_db),
):
    row = await find_receipt_by_token(db, verification_token)
    if row is None:
        raise HTTPException(404, "Receipt not found")

    receipt, payment, _user = row
    if str(payment.status or "").lower() not in ("captured", "refunded"):
        raise HTTPException(404, "Receipt not found")

    png = generate_qr_png_bytes(_verify_receipt_url(verification_token.strip()))
    if not png:
        raise HTTPException(500, "Could not render QR image")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@admin_router.get("/overview")
async def admin_billing_overview(
    search: str = Query("", max_length=120),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    now = time_provider.utcnow()
    month_start = datetime(now.year, now.month, 1)
    next_15d = now + timedelta(days=15)

    captured_payments = list(
        (
            await db.execute(
                select(Payment).where(Payment.status == "captured")
            )
        ).scalars().all()
    )
    all_time_revenue_cents = sum(int(p.amount_usd_cents or 0) for p in captured_payments)
    month_revenue_cents = sum(
        int(p.amount_usd_cents or 0)
        for p in captured_payments
        if (p.created_at or now) >= month_start
    )

    users = list((await db.execute(select(User).order_by(User.created_at.desc()))).scalars().all())
    reminders = list((await db.execute(select(BillingReminder))).scalars().all())
    rem_map: dict[tuple[int, datetime], set[str]] = {}
    for rem in reminders:
        rem_map.setdefault((rem.user_id, rem.plan_expires_at_snapshot), set()).add(rem.reminder_type)

    active_paid_users = 0
    active_trials = 0
    expiring_next_15d_count = 0
    expected_renewals_cents = 0
    upcoming_renewals = []
    q = search.strip().lower()

    for u in users:
        ensure_user_billing_defaults(u, now)
        exp = u.plan_expires_at
        expired = (u.plan_tier == "expired") or (exp is not None and now > exp)
        if not expired and (u.plan_tier in PAID_PLANS or u.plan_tier == "mega_3yr"):
            active_paid_users += 1
        elif not expired and u.plan_tier == "trial":
            active_trials += 1

        days_left = 0
        if exp is not None and exp > now:
            days_left = max(1, int(((exp - now).total_seconds() + 86399) // 86400))

        if not expired and exp is not None and exp <= next_15d:
            expiring_next_15d_count += 1
            if u.plan_tier in PLAN_CONFIG and u.plan_tier in PAID_PLANS:
                expected_renewals_cents += int(PLAN_CONFIG[u.plan_tier]["amount_usd_cents"])
            else:
                expected_renewals_cents += int(PLAN_CONFIG["solo_monthly"]["amount_usd_cents"])

        if q and q not in (u.email or "").lower() and q not in (u.username or "").lower() and q not in (u.plan_tier or "").lower():
            continue

        sent_types = rem_map.get((u.id, exp), set()) if exp else set()
        effective_admin_tier = "expired" if expired else u.plan_tier
        upcoming_renewals.append({
            "user_id": u.id,
            "email": u.email,
            "username": u.username,
            "plan_tier": effective_admin_tier,
            "plan_name": get_plan_display_name(effective_admin_tier),
            "plan_expires_at": exp.isoformat() + "Z" if exp else None,
            "days_remaining": days_left,
            "is_expired": expired,
            "reminders": {
                "T_MINUS_15D": "T_MINUS_15D" in sent_types,
                "T_MINUS_7D": "T_MINUS_7D" in sent_types,
                "T_MINUS_3D": "T_MINUS_3D" in sent_types,
                "EXPIRED_DAY_0": "EXPIRED_DAY_0" in sent_types,
            },
        })

    # Sort upcoming renewals: expiring soonest first, expired next
    upcoming_renewals.sort(key=lambda r: (r["is_expired"], r["days_remaining"]))

    ledger_rows = (
        await db.execute(
            select(Payment, PaymentReceipt, User)
            .join(User, Payment.user_id == User.id)
            .outerjoin(PaymentReceipt, PaymentReceipt.payment_id == Payment.id)
            .order_by(desc(Payment.created_at), desc(Payment.id))
            .limit(200)
        )
    ).all()

    payments_ledger = []
    for p, r, u in ledger_rows:
        if (
            q
            and q not in (u.email or "").lower()
            and q not in (r.receipt_number.lower() if r else "")
            and q not in (p.plan_tier or "").lower()
            and q not in (p.razorpay_payment_id or "").lower()
            and q not in (p.razorpay_order_id or "").lower()
        ):
            continue
        raw_tok = get_receipt_raw_token(r)
        payments_ledger.append({
            "id": p.id,
            "created_at": p.created_at.isoformat() + "Z" if p.created_at else None,
            "receipt_created_at": r.issued_at.isoformat() + "Z" if r and r.issued_at else None,
            "user_id": u.id,
            "user_email": u.email,
            "plan_tier": p.plan_tier,
            "plan_name": get_plan_display_name(p.plan_tier),
            "amount_usd_cents": p.amount_usd_cents,
            "amount_display": format_usd_cents(p.amount_usd_cents),
            "currency": p.currency,
            "status": p.status,
            "provider": getattr(p, "provider", "razorpay") or "razorpay",
            "verification_status": _verification_status_for_payment(p) if r else "UNVERIFIED",
            "razorpay_order_id": p.razorpay_order_id,
            "razorpay_payment_id": p.razorpay_payment_id,
            "paypal_order_id": getattr(p, "paypal_order_id", None),
            "paypal_capture_id": getattr(p, "paypal_capture_id", None),
            "paypal_subscription_id": getattr(p, "paypal_subscription_id", None),
            "receipt_number": r.receipt_number if r else None,
            "verification_token": raw_tok,
            "verify_url": f"/verify/receipt/{raw_tok}" if raw_tok else None,
            "pdf_url": f"/api/admin/billing/payments/{p.id}/pdf" if r else None,
        })

    return {
        "kpis": {
            "revenue_this_month_cents": month_revenue_cents,
            "revenue_this_month_display": format_usd_cents(month_revenue_cents),
            "all_time_revenue_cents": all_time_revenue_cents,
            "all_time_revenue_display": format_usd_cents(all_time_revenue_cents),
            "active_paid_users": active_paid_users,
            "active_trials": active_trials,
            "expiring_next_15d_count": expiring_next_15d_count,
            "expected_renewals_cents": expected_renewals_cents,
            "expected_renewals_display": format_usd_cents(expected_renewals_cents),
        },
        "upcoming_renewals": upcoming_renewals,
        "payments_ledger": payments_ledger,
    }


@admin_router.get("/payments/{payment_id}/pdf")
async def admin_download_receipt_pdf(
    payment_id: int,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    """Super-admin receipt PDF download for any customer payment."""
    row = (
        await db.execute(
            select(PaymentReceipt, Payment, User)
            .join(Payment, PaymentReceipt.payment_id == Payment.id)
            .join(User, PaymentReceipt.user_id == User.id)
            .where(Payment.id == payment_id)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Receipt not found")

    receipt, payment, owner = row
    pdf_bytes = generate_receipt_pdf_bytes(
        receipt,
        payment,
        owner,
        raw_token=get_receipt_raw_token(receipt),
        include_customer_email=True,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="sellGym-Receipt-{receipt.receipt_number}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@admin_router.post("/run-lifecycle")
async def admin_run_billing_lifecycle(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(require_admin),
):
    summary = await run_billing_lifecycle_sweep(db, send_reminders=True)
    return {"ok": True, **summary}


# ---------------------------------------------------------------------------
# PayPal REST API (Orders v2 one-time USD checkout + verified webhooks)
# Coexists cleanly with Razorpay inside payments / payment_receipts /
# billing_webhook_events. Gated behind PAYPAL_CHECKOUT_ENABLED=true.
# ---------------------------------------------------------------------------

class PayPalCreateOrderRequest(BaseModel):
    plan_tier: str = Field(..., min_length=1, max_length=32)


class PayPalOrderIdRequest(BaseModel):
    paypal_order_id: str = Field(..., min_length=4, max_length=128)


@router.post("/paypal/create-order")
@limiter.limit("20/minute")
async def paypal_create_billing_order(
    request: Request,
    payload: PayPalCreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.paypal import (
        create_paypal_order,
        is_paypal_checkout_enabled,
        is_paypal_configured,
    )

    if not is_paypal_configured():
        raise HTTPException(503, "PayPal credentials are not configured.")
    if not is_paypal_checkout_enabled():
        raise HTTPException(503, "PayPal checkout is currently disabled pending final activation.")

    requested_tier = (payload.plan_tier or "").strip().lower()
    tier = LEGACY_CHECKOUT_ALIASES.get(requested_tier, requested_tier)
    if tier not in CHECKOUT_PAID_PLANS:
        raise HTTPException(400, f"Invalid plan tier '{requested_tier}'")
    plan = PLAN_CONFIG[tier]

    app_base = (settings.base_url or "https://app.sellgym.in").strip().rstrip("/")
    return_url = f"{app_base}/billing?paypal=return&tier={tier}"
    cancel_url = f"{app_base}/billing?paypal=cancel&tier={tier}"
    req_id = hashlib.sha256(
        f"pp-create:{user.id}:{tier}:{int(time_provider.utcnow().timestamp() // 30)}".encode("utf-8")
    ).hexdigest()[:48]

    pp_order = await create_paypal_order(
        plan_tier=tier,
        user_id=user.id,
        return_url=return_url,
        cancel_url=cancel_url,
        request_id=req_id,
    )
    order_id = pp_order["order_id"]

    # Idempotently record pending Payment in the existing shared payments table
    existing = (
        await db.execute(select(Payment).where(Payment.paypal_order_id == order_id))
    ).scalar_one_or_none()
    if existing is None:
        payment = Payment(
            user_id=user.id,
            plan_tier=tier,
            amount_usd_cents=int(plan["amount_usd_cents"]),
            currency="USD",
            provider="paypal",
            paypal_order_id=order_id,
            razorpay_order_id=f"paypal:{order_id}",
            status="created",
        )
        db.add(payment)
        await db.commit()
    else:
        if existing.user_id != user.id:
            raise HTTPException(403, "Order ownership mismatch")

    return {
        "order_id": order_id,
        "approve_url": pp_order["approve_url"],
        "plan_tier": tier,
        "amount_usd_cents": int(plan["amount_usd_cents"]),
        "amount_display": plan["amount_display"],
        "currency": "USD",
    }


@router.post("/paypal/capture-order")
@limiter.limit("20/minute")
async def paypal_capture_billing_order(
    request: Request,
    payload: PayPalOrderIdRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.paypal import (
        capture_paypal_order,
        extract_capture_details,
        get_paypal_order,
        is_paypal_configured,
    )

    if not is_paypal_configured():
        raise HTTPException(503, "PayPal credentials are not configured.")

    order_id = payload.paypal_order_id.strip()
    payment = (
        await db.execute(select(Payment).where(Payment.paypal_order_id == order_id))
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(404, "PayPal order not found")
    if payment.user_id != user.id:
        raise HTTPException(403, "You do not own this PayPal order")

    # Idempotency: already captured -> return existing receipt cleanly
    if payment.status == "captured":
        existing_receipt = (
            await db.execute(select(PaymentReceipt).where(PaymentReceipt.payment_id == payment.id))
        ).scalar_one_or_none()
        if existing_receipt is not None:
            raw_tok = get_receipt_raw_token(existing_receipt)
            return {
                "ok": True,
                "already_captured": True,
                "provider": "paypal",
                "receipt_number": existing_receipt.receipt_number,
                "verify_url": _verify_receipt_url(raw_tok) if raw_tok else None,
                "pdf_url": f"/api/billing/receipts/{raw_tok}/pdf" if raw_tok else None,
            }

    if payment.status in ("refunded", "failed"):
        raise HTTPException(409, f"Cannot capture a {payment.status} payment")

    # Verify order state directly from PayPal API (never trust frontend redirect alone)
    remote = await get_paypal_order(order_id)
    details = extract_capture_details(remote)
    if details["custom_id"] and details["custom_id"] != str(user.id):
        raise HTTPException(403, "PayPal order user mismatch")

    if details["order_status"] != "COMPLETED":
        cap_resp = await capture_paypal_order(
            order_id,
            request_id=f"pp-cap-{order_id}",
        )
        details = extract_capture_details(cap_resp)

    if details["capture_status"] != "COMPLETED" or details["order_status"] != "COMPLETED":
        await apply_failure_for_payment(
            db, payment, reason=f"PayPal capture status: {details['capture_status'] or details['order_status']}"
        )
        await db.commit()
        raise HTTPException(402, "PayPal payment was not completed.")

    if details["currency"] != "USD" or int(details["amount_usd_cents"]) != int(payment.amount_usd_cents):
        raise HTTPException(400, "Captured PayPal amount or currency does not match plan configuration.")

    if details["capture_id"]:
        payment.paypal_capture_id = details["capture_id"]
        payment.razorpay_payment_id = f"paypal:{details['capture_id']}"

    receipt, resumed_ids = await activate_paid_plan_for_payment(db, payment)
    await db.commit()

    raw_tok = get_receipt_raw_token(receipt)
    try:
        background_tasks.add_task(send_payment_receipt_email, user, payment, receipt, raw_tok)
    except Exception:
        log.exception("Failed scheduling PayPal receipt email for payment_id=%s", payment.id)

    return {
        "ok": True,
        "provider": "paypal",
        "plan_tier": payment.plan_tier,
        "receipt_number": receipt.receipt_number,
        "verify_url": _verify_receipt_url(raw_tok) if raw_tok else None,
        "pdf_url": f"/api/billing/receipts/{raw_tok}/pdf" if raw_tok else None,
        "resumed_campaigns": len(resumed_ids),
    }


@router.post("/paypal/cancel-order")
async def paypal_cancel_billing_order(
    payload: PayPalOrderIdRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    order_id = payload.paypal_order_id.strip()
    payment = (
        await db.execute(select(Payment).where(Payment.paypal_order_id == order_id))
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(404, "PayPal order not found")
    if payment.user_id != user.id:
        raise HTTPException(403, "You do not own this PayPal order")
    if payment.status == "created":
        await apply_failure_for_payment(db, payment, reason="Checkout cancelled by user")
        await db.commit()
    return {"ok": True, "status": payment.status}


@public_router.post("/paypal/webhook")
@limiter.limit("60/minute")
async def paypal_billing_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Verified, idempotent PayPal webhook receiver reusing BillingWebhookEvent."""
    from app.paypal import verify_paypal_webhook_signature

    raw_body = await request.body()
    payload_hash = hashlib.sha256(raw_body).hexdigest()
    try:
        event_body = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(400, "Invalid JSON payload")

    ok_sig = await verify_paypal_webhook_signature(
        headers=dict(request.headers),
        event_body=event_body,
    )
    if not ok_sig:
        raise HTTPException(400, "Invalid PayPal webhook signature")

    raw_event_id = str(event_body.get("id") or "").strip()
    event_type = str(event_body.get("event_type") or "").strip().upper()
    if not raw_event_id:
        raise HTTPException(400, "Webhook missing event id")

    event_id = f"paypal:{raw_event_id}"
    exists = (
        await db.execute(select(BillingWebhookEvent.id).where(BillingWebhookEvent.event_id == event_id))
    ).scalar_one_or_none()
    if exists is not None:
        return {"ok": True, "duplicate": True, "event_id": event_id}

    resource = event_body.get("resource") or {}
    rel = (resource.get("supplementary_data") or {}).get("related_ids") or {}
    order_id = str(rel.get("order_id") or resource.get("id") or "").strip() or None
    capture_id = str(resource.get("id") or "").strip() if "CAPTURE" in event_type else None

    wh_row = BillingWebhookEvent(
        event_id=event_id,
        event_type=f"paypal.{event_type}"[:64],
        order_id=order_id,
        payment_id=capture_id,
        payload_hash=payload_hash,
        status="received",
    )
    db.add(wh_row)
    await db.flush()

    payment = None
    if capture_id:
        payment = (
            await db.execute(select(Payment).where(Payment.paypal_capture_id == capture_id))
        ).scalar_one_or_none()
    if payment is None and order_id:
        payment = (
            await db.execute(select(Payment).where(Payment.paypal_order_id == order_id))
        ).scalar_one_or_none()

    if payment is not None:
        if event_type == "PAYMENT.CAPTURE.COMPLETED":
            amt = resource.get("amount") or {}
            currency = str(amt.get("currency_code") or "").upper()
            val_str = str(amt.get("value") or "").strip()
            cents = int(round(float(val_str) * 100)) if val_str else 0
            custom_id = str(resource.get("custom_id") or "").strip()
            if custom_id and custom_id != str(payment.user_id):
                wh_row.status = "rejected_user_mismatch"
                wh_row.processed_at = time_provider.utcnow()
                await db.commit()
                return {"ok": False, "reason": "user_mismatch"}
            if currency == "USD" and cents == int(payment.amount_usd_cents):
                if capture_id:
                    payment.paypal_capture_id = capture_id
                    payment.razorpay_payment_id = f"paypal:{capture_id}"
                receipt, _ = await activate_paid_plan_for_payment(db, payment)
                wh_row.status = "processed"
                wh_row.processed_at = time_provider.utcnow()
                await db.commit()
                owner = await db.get(User, payment.user_id)
                if owner is not None:
                    raw_tok = get_receipt_raw_token(receipt)
                    try:
                        background_tasks.add_task(send_payment_receipt_email, owner, payment, receipt, raw_tok)
                    except Exception:
                        log.exception("Failed scheduling webhook PayPal receipt email payment_id=%s", payment.id)
                return {"ok": True, "event_type": event_type, "receipt_number": receipt.receipt_number}
            wh_row.status = "rejected_amount_mismatch"
            wh_row.processed_at = time_provider.utcnow()
            await db.commit()
            return {"ok": False, "reason": "amount_mismatch"}

        if event_type in ("PAYMENT.CAPTURE.DENIED", "PAYMENT.CAPTURE.DECLINED"):
            await apply_failure_for_payment(db, payment, reason=f"PayPal webhook: {event_type}")
            wh_row.status = "processed"
            wh_row.processed_at = time_provider.utcnow()
            await db.commit()
            return {"ok": True, "event_type": event_type}

        if event_type in ("PAYMENT.CAPTURE.REFUNDED", "PAYMENT.CAPTURE.REVERSED"):
            from app.paypal import extract_refund_details

            ref_info = extract_refund_details(resource, int(payment.amount_usd_cents or 0))
            if ref_info["is_partial"]:
                # Never revoke active access on a partial refund; log for founder review.
                wh_row.status = "partial_refund_logged"
                wh_row.processed_at = time_provider.utcnow()
                payment.failure_reason = (
                    f"Partial refund recorded ({ref_info['refunded_cents']} / {payment.amount_usd_cents} cents)"
                )[:500]
                await db.commit()
                return {
                    "ok": True,
                    "event_type": event_type,
                    "partial_refund": True,
                    "refunded_cents": ref_info["refunded_cents"],
                }
            refund_id = ref_info["refund_id"]
            await apply_refund_for_payment(db, payment, refund_id=f"paypal:{refund_id}" if refund_id else None)
            wh_row.status = "processed"
            wh_row.processed_at = time_provider.utcnow()
            await db.commit()
            return {"ok": True, "event_type": event_type, "partial_refund": False}

    # PayPal Subscription lifecycle events (active once Plan IDs & recurring approval are live)
    if event_type.startswith("BILLING.SUBSCRIPTION.") or event_type == "PAYMENT.SALE.COMPLETED":
        from app.paypal import get_tier_by_paypal_plan_id

        sub_id = str(
            resource.get("billing_agreement_id")
            if event_type == "PAYMENT.SALE.COMPLETED"
            else resource.get("id") or ""
        ).strip()
        if sub_id:
            sub_pay = (
                await db.execute(
                    select(Payment)
                    .where(Payment.paypal_subscription_id == sub_id)
                    .order_by(desc(Payment.id))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if event_type == "PAYMENT.SALE.COMPLETED" and sub_pay is not None:
                sale_id = str(resource.get("id") or "").strip()
                amt = resource.get("amount") or {}
                currency = str(amt.get("currency") or amt.get("currency_code") or "").upper()
                val_str = str(amt.get("total") or amt.get("value") or "").strip()
                cents = int(round(float(val_str) * 100)) if val_str else 0
                if sale_id and currency == "USD" and cents > 0:
                    dup_sale = (
                        await db.execute(select(Payment.id).where(Payment.paypal_capture_id == sale_id))
                    ).scalar_one_or_none()
                    if dup_sale is None:
                        plan_tier = sub_pay.plan_tier
                        plan = PLAN_CONFIG.get(plan_tier)
                        if plan and cents == int(plan["amount_usd_cents"]):
                            renewal_pay = Payment(
                                user_id=sub_pay.user_id,
                                plan_tier=plan_tier,
                                amount_usd_cents=cents,
                                currency="USD",
                                provider="paypal",
                                paypal_order_id=f"sub-sale:{sale_id}",
                                paypal_capture_id=sale_id,
                                paypal_subscription_id=sub_id,
                                razorpay_order_id=f"paypal:sub-sale:{sale_id}",
                                razorpay_payment_id=f"paypal:{sale_id}",
                                status="created",
                            )
                            db.add(renewal_pay)
                            await db.flush()
                            receipt, _ = await activate_paid_plan_for_payment(db, renewal_pay)
                            wh_row.status = "processed"
                            wh_row.processed_at = time_provider.utcnow()
                            await db.commit()
                            owner = await db.get(User, renewal_pay.user_id)
                            if owner is not None:
                                raw_tok = get_receipt_raw_token(receipt)
                                try:
                                    background_tasks.add_task(send_payment_receipt_email, owner, renewal_pay, receipt, raw_tok)
                                except Exception:
                                    log.exception("Failed scheduling PayPal renewal receipt")
                            return {"ok": True, "event_type": event_type, "receipt_number": receipt.receipt_number}
            elif event_type in ("BILLING.SUBSCRIPTION.CANCELLED", "BILLING.SUBSCRIPTION.SUSPENDED", "BILLING.SUBSCRIPTION.EXPIRED"):
                if sub_pay is not None:
                    sub_pay.failure_reason = f"PayPal subscription state: {event_type}"
                wh_row.status = "processed"
                wh_row.processed_at = time_provider.utcnow()
                await db.commit()
                return {"ok": True, "event_type": event_type, "subscription_id": sub_id}
            elif event_type in ("BILLING.SUBSCRIPTION.CREATED", "BILLING.SUBSCRIPTION.ACTIVATED"):
                wh_row.status = "processed"
                wh_row.processed_at = time_provider.utcnow()
                await db.commit()
                return {"ok": True, "event_type": event_type, "subscription_id": sub_id}

    wh_row.status = "ignored"
    wh_row.processed_at = time_provider.utcnow()
    await db.commit()
    return {"ok": True, "ignored": event_type}


@admin_router.get("/paypal/health")
async def admin_paypal_health(
    _admin: User = Depends(require_admin),
):
    """Read-only admin diagnostic verifying Live OAuth 2.0 & Subscriptions eligibility."""
    from app.paypal import check_paypal_live_connectivity

    return await check_paypal_live_connectivity()


@router.post("/paypal/create-subscription")
@limiter.limit("20/minute")
async def paypal_create_billing_subscription(
    request: Request,
    payload: PayPalCreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.paypal import (
        create_paypal_subscription,
        is_paypal_checkout_enabled,
        is_paypal_configured,
        is_paypal_subscriptions_enabled,
    )

    if not is_paypal_configured() or not is_paypal_checkout_enabled():
        raise HTTPException(503, "PayPal checkout is currently disabled pending final activation.")
    if not is_paypal_subscriptions_enabled():
        raise HTTPException(503, "PayPal recurring subscriptions are not configured on this account yet.")

    requested_tier = (payload.plan_tier or "").strip().lower()
    tier = LEGACY_CHECKOUT_ALIASES.get(requested_tier, requested_tier)
    if tier not in CHECKOUT_PAID_PLANS:
        raise HTTPException(400, f"Invalid plan tier '{requested_tier}'")
    plan = PLAN_CONFIG[tier]

    app_base = (settings.base_url or "https://app.sellgym.in").strip().rstrip("/")
    req_id = hashlib.sha256(
        f"pp-sub:{user.id}:{tier}:{int(time_provider.utcnow().timestamp() // 30)}".encode("utf-8")
    ).hexdigest()[:48]
    sub = await create_paypal_subscription(
        plan_tier=tier,
        user_id=user.id,
        return_url=f"{app_base}/billing?paypal_sub=return&tier={tier}",
        cancel_url=f"{app_base}/billing?paypal_sub=cancel&tier={tier}",
        request_id=req_id,
    )
    sub_id = sub["subscription_id"]
    if not sub_id:
        raise HTTPException(502, "PayPal subscription ID missing from response.")

    db.add(
        Payment(
            user_id=user.id,
            plan_tier=tier,
            amount_usd_cents=int(plan["amount_usd_cents"]),
            currency="USD",
            provider="paypal",
            paypal_order_id=f"sub:{sub_id}",
            paypal_subscription_id=sub_id,
            razorpay_order_id=f"paypal:sub:{sub_id}",
            status="created",
        )
    )
    await db.commit()
    return {"subscription_id": sub_id, "approve_url": sub["approve_url"], "plan_tier": tier}


class PayPalSubIdRequest(BaseModel):
    subscription_id: str = Field(..., min_length=4, max_length=128)


@router.post("/paypal/verify-subscription")
async def paypal_verify_billing_subscription(
    payload: PayPalSubIdRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.paypal import get_paypal_subscription, get_tier_by_paypal_plan_id

    sub_id = payload.subscription_id.strip()
    payment = (
        await db.execute(
            select(Payment).where(Payment.paypal_subscription_id == sub_id).order_by(desc(Payment.id)).limit(1)
        )
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(404, "PayPal subscription record not found")
    if payment.user_id != user.id:
        raise HTTPException(403, "You do not own this PayPal subscription")

    remote = await get_paypal_subscription(sub_id)
    remote_status = str(remote.get("status") or "").upper()
    remote_custom = str(remote.get("custom_id") or "").strip()
    if remote_custom and remote_custom != str(user.id):
        raise HTTPException(403, "PayPal subscription user mismatch")
    if remote_status != "ACTIVE":
        raise HTTPException(402, f"PayPal subscription is not active (status: {remote_status})")

    mapped_tier = get_tier_by_paypal_plan_id(remote.get("plan_id"))
    if mapped_tier and mapped_tier != payment.plan_tier:
        raise HTTPException(400, "PayPal subscription plan mismatch")

    receipt, resumed_ids = await activate_paid_plan_for_payment(db, payment)
    await db.commit()
    raw_tok = get_receipt_raw_token(receipt)
    try:
        background_tasks.add_task(send_payment_receipt_email, user, payment, receipt, raw_tok)
    except Exception:
        log.exception("Failed scheduling PayPal subscription receipt")
    return {
        "ok": True,
        "provider": "paypal",
        "subscription_id": sub_id,
        "plan_tier": payment.plan_tier,
        "receipt_number": receipt.receipt_number,
        "resumed_campaigns": len(resumed_ids),
    }


@router.post("/paypal/cancel-subscription")
async def paypal_cancel_billing_subscription(
    payload: PayPalSubIdRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.paypal import cancel_paypal_subscription

    sub_id = payload.subscription_id.strip()
    payment = (
        await db.execute(
            select(Payment).where(Payment.paypal_subscription_id == sub_id).order_by(desc(Payment.id)).limit(1)
        )
    ).scalar_one_or_none()
    if payment is None:
        raise HTTPException(404, "PayPal subscription not found")
    if payment.user_id != user.id:
        raise HTTPException(403, "You do not own this PayPal subscription")
    ok = await cancel_paypal_subscription(sub_id)
    if not ok:
        raise HTTPException(502, "Could not cancel subscription with PayPal.")
    payment.failure_reason = "Cancelled by customer via sellGym"
    await db.commit()
    return {"ok": True, "subscription_id": sub_id, "cancelled": True}

