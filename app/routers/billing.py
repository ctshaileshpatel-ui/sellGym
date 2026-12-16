"""USD billing, Razorpay checkout/webhook, QR/PDF receipts, and founder revenue routes."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.auth import get_current_user
from app.billing import (
    PAID_PLANS,
    PLAN_CONFIG,
    activate_paid_plan_for_payment,
    compute_billing_snapshot,
    count_user_inboxes,
    ensure_user_billing_defaults,
    format_usd_cents,
    generate_qr_svg_data_uri,
    generate_receipt_pdf_bytes,
    get_razorpay_credentials,
    is_billing_admin,
    mask_email,
    run_billing_lifecycle_sweep,
    send_payment_receipt_email,
    verify_razorpay_payment_signature,
    verify_razorpay_webhook_signature,
)
from app.database import get_db
from app.models import BillingReminder, Payment, PaymentReceipt, User
from app.settings_manager import settings

log = logging.getLogger("quickly.billing.router")

router = APIRouter(prefix="/api/billing", tags=["billing"])
public_router = APIRouter(prefix="/api/billing", tags=["billing"])
admin_router = APIRouter(prefix="/api/admin/billing", tags=["admin-billing"])


class CreateOrderRequest(BaseModel):
    plan_tier: Literal["monthly", "yearly", "mega_3yr"]


class VerifyPaymentRequest(BaseModel):
    razorpay_order_id: str = Field(..., min_length=4, max_length=128)
    razorpay_payment_id: str = Field(..., min_length=4, max_length=128)
    razorpay_signature: str = Field(..., min_length=16, max_length=256)


def _require_billing_admin(user: User = Depends(get_current_user)) -> User:
    if not is_billing_admin(user):
        raise HTTPException(status_code=403, detail="Admin billing access required")
    return user


def _public_plan_catalog() -> list[dict]:
    order = ("trial", "monthly", "yearly", "mega_3yr")
    return [
        {
            "tier": PLAN_CONFIG[k]["tier"],
            "name": PLAN_CONFIG[k]["name"],
            "amount_usd_cents": PLAN_CONFIG[k]["amount_usd_cents"],
            "amount_display": PLAN_CONFIG[k]["amount_display"],
            "duration_days": PLAN_CONFIG[k]["duration_days"],
            "max_inboxes": PLAN_CONFIG[k]["max_inboxes"],
            "paid": PLAN_CONFIG[k]["paid"],
        }
        for k in order
    ]


@router.get("/status")
async def billing_status(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ensure_user_billing_defaults(user)
    used_inboxes = await count_user_inboxes(db, user)
    snapshot = compute_billing_snapshot(user, used_inboxes)
    key_id, key_secret, _wh = get_razorpay_credentials()
    snapshot["razorpay_configured"] = bool(key_id and key_secret)
    snapshot["plans"] = _public_plan_catalog()
    await db.commit()
    return snapshot


@router.post("/create-order")
async def create_billing_order(
    payload: CreateOrderRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    plan = PLAN_CONFIG.get(payload.plan_tier)
    if not plan or not plan.get("paid"):
        raise HTTPException(400, "Unsupported paid plan tier")

    key_id, key_secret, _ = get_razorpay_credentials()
    if not key_id or not key_secret:
        raise HTTPException(
            503,
            "Billing checkout is not configured on this server (missing RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET).",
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
            "plan_tier": payload.plan_tier,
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

    payment = Payment(
        user_id=user.id,
        plan_tier=payload.plan_tier,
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
        "plan_tier": payload.plan_tier,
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
    _, key_secret, _ = get_razorpay_credentials()
    if not key_secret:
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

    already_captured = payment.status == "captured"
    receipt, resumed_ids = await activate_paid_plan_for_payment(
        db,
        payment,
        razorpay_payment_id=payload.razorpay_payment_id,
        razorpay_signature=payload.razorpay_signature,
    )
    await db.commit()

    if not already_captured:
        await _after_capture_side_effects(db, receipt, payment, user, resumed_ids, background_tasks)

    used_inboxes = await count_user_inboxes(db, user)
    return {
        "ok": True,
        "receipt_number": receipt.receipt_number,
        "verification_token": receipt.verification_token,
        "pdf_url": receipt.pdf_url,
        "resumed_campaigns": len(resumed_ids),
        "billing": compute_billing_snapshot(user, used_inboxes),
    }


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
        plan = PLAN_CONFIG.get(p.plan_tier, {})
        items.append({
            "id": p.id,
            "plan_tier": p.plan_tier,
            "plan_name": plan.get("name", p.plan_tier),
            "amount_usd_cents": p.amount_usd_cents,
            "amount_display": format_usd_cents(p.amount_usd_cents),
            "currency": p.currency,
            "status": p.status,
            "razorpay_order_id": p.razorpay_order_id,
            "razorpay_payment_id": p.razorpay_payment_id,
            "billing_period_start": p.billing_period_start.isoformat() + "Z" if p.billing_period_start else None,
            "billing_period_end": p.billing_period_end.isoformat() + "Z" if p.billing_period_end else None,
            "created_at": p.created_at.isoformat() + "Z" if p.created_at else None,
            "receipt_number": r.receipt_number if r else None,
            "verification_token": r.verification_token if r else None,
            "pdf_url": r.pdf_url if r else None,
        })
    return {"items": items}


@public_router.post("/webhook")
async def billing_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Idempotent Razorpay webhook fallback for payment.captured."""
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

    event_name = str(event.get("event") or "")
    if event_name != "payment.captured":
        return {"ok": True, "ignored": event_name}

    entity = ((event.get("payload") or {}).get("payment") or {}).get("entity") or {}
    order_id = str(entity.get("order_id") or "")
    payment_id = str(entity.get("id") or "")
    if not order_id:
        return {"ok": True, "ignored": "missing_order_id"}

    payment = (
        await db.execute(
            select(Payment).where(Payment.razorpay_order_id == order_id).with_for_update()
        )
    ).scalar_one_or_none()
    if payment is None:
        return {"ok": True, "ignored": "unknown_order"}

    already_captured = payment.status == "captured"
    receipt, resumed_ids = await activate_paid_plan_for_payment(
        db,
        payment,
        razorpay_payment_id=payment_id or None,
    )
    user = await db.get(User, payment.user_id)
    await db.commit()

    if not already_captured and user is not None:
        await _after_capture_side_effects(db, receipt, payment, user, resumed_ids, background_tasks)

    return {"ok": True, "receipt_number": receipt.receipt_number}


@public_router.get("/verify-receipt/{verification_token}")
async def verify_receipt_public(
    verification_token: str,
    db: AsyncSession = Depends(get_db),
):
    """Public anti-fraud verification endpoint for QR receipt tokens."""
    row = (
        await db.execute(
            select(PaymentReceipt, Payment, User)
            .join(Payment, PaymentReceipt.payment_id == Payment.id)
            .join(User, PaymentReceipt.user_id == User.id)
            .where(PaymentReceipt.verification_token == verification_token.strip())
        )
    ).first()
    if row is None:
        return {"valid": False}

    receipt, payment, user = row
    plan = PLAN_CONFIG.get(payment.plan_tier, {})
    base = (settings.base_url or "https://app.sellgym.in").strip().rstrip("/")
    verify_url = f"{base}/verify-receipt/{receipt.verification_token}"
    return {
        "valid": True,
        "receipt_number": receipt.receipt_number,
        "masked_email": mask_email(user.email),
        "plan_tier": payment.plan_tier,
        "plan_name": plan.get("name", payment.plan_tier),
        "amount_usd_cents": payment.amount_usd_cents,
        "amount_display": format_usd_cents(payment.amount_usd_cents),
        "currency": payment.currency,
        "status": str(payment.status or "captured").upper(),
        "issued_at": receipt.issued_at.isoformat() + "Z" if receipt.issued_at else None,
        "billing_period_start": payment.billing_period_start.isoformat() + "Z" if payment.billing_period_start else None,
        "billing_period_end": payment.billing_period_end.isoformat() + "Z" if payment.billing_period_end else None,
        "transaction_ref": payment.razorpay_payment_id or payment.razorpay_order_id,
        "pdf_url": f"/api/billing/receipts/{receipt.verification_token}/pdf",
        "qr_data_uri": generate_qr_svg_data_uri(verify_url),
    }


@public_router.get("/receipts/{verification_token}/pdf")
async def download_receipt_pdf(
    verification_token: str,
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            select(PaymentReceipt, Payment, User)
            .join(Payment, PaymentReceipt.payment_id == Payment.id)
            .join(User, PaymentReceipt.user_id == User.id)
            .where(PaymentReceipt.verification_token == verification_token.strip())
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Receipt not found")

    receipt, payment, user = row
    pdf_bytes = generate_receipt_pdf_bytes(receipt, payment, user)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="sellGym-Receipt-{receipt.receipt_number}.pdf"',
            "Cache-Control": "no-store",
        },
    )


@admin_router.get("/overview")
async def admin_billing_overview(
    search: str = Query("", max_length=120),
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(_require_billing_admin),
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
        if not expired and u.plan_tier in PAID_PLANS:
            active_paid_users += 1
        elif not expired and u.plan_tier == "trial":
            active_trials += 1

        days_left = 0
        if exp is not None and exp > now:
            days_left = max(1, int(((exp - now).total_seconds() + 86399) // 86400))

        if not expired and exp is not None and exp <= next_15d:
            expiring_next_15d_count += 1
            if u.plan_tier in PAID_PLANS:
                expected_renewals_cents += int(PLAN_CONFIG[u.plan_tier]["amount_usd_cents"])
            else:
                expected_renewals_cents += int(PLAN_CONFIG["monthly"]["amount_usd_cents"])

        if q and q not in (u.email or "").lower() and q not in (u.username or "").lower() and q not in (u.plan_tier or "").lower():
            continue

        sent_types = rem_map.get((u.id, exp), set()) if exp else set()
        upcoming_renewals.append({
            "user_id": u.id,
            "email": u.email,
            "username": u.username,
            "plan_tier": "expired" if expired else u.plan_tier,
            "plan_name": PLAN_CONFIG.get("expired" if expired else u.plan_tier, {}).get("name", u.plan_tier),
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
        if q and q not in (u.email or "").lower() and q not in (r.receipt_number.lower() if r else "") and q not in (p.plan_tier or "").lower():
            continue
        payments_ledger.append({
            "id": p.id,
            "created_at": p.created_at.isoformat() + "Z" if p.created_at else None,
            "user_email": u.email,
            "plan_tier": p.plan_tier,
            "plan_name": PLAN_CONFIG.get(p.plan_tier, {}).get("name", p.plan_tier),
            "amount_usd_cents": p.amount_usd_cents,
            "amount_display": format_usd_cents(p.amount_usd_cents),
            "currency": p.currency,
            "status": p.status,
            "razorpay_payment_id": p.razorpay_payment_id,
            "receipt_number": r.receipt_number if r else None,
            "verification_token": r.verification_token if r else None,
            "pdf_url": r.pdf_url if r else None,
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


@admin_router.post("/run-lifecycle")
async def admin_run_billing_lifecycle(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(_require_billing_admin),
):
    summary = await run_billing_lifecycle_sweep(db, send_reminders=True)
    return {"ok": True, **summary}
