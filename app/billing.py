"""USD billing, plan entitlements, Razorpay verification, QR/PDF receipts, and renewal lifecycle."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import logging
import os
import secrets
import smtplib
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.auth import FOUNDER_ADMIN_EMAIL, is_super_admin, owner_clause
from app.models import (
    BillingReminder,
    Campaign,
    CampaignLead,
    EmailLog,
    Inbox,
    LeadReply,
    Payment,
    PaymentReceipt,
    QueueSlot,
    User,
)
from app.settings_manager import settings

log = logging.getLogger("quickly.billing")

SUPPORT_EMAIL = "shaileshvpatel18@gmail.com"

PLAN_CONFIG: dict[str, dict[str, Any]] = {
    "trial": {
        "tier": "trial",
        "name": "1-Month Free Trial",
        "amount_usd_cents": 0,
        "amount_display": "$0.00",
        "duration_days": 30,
        "max_inboxes": 1,
        "paid": False,
    },
    "monthly": {
        "tier": "monthly",
        "name": "Pro Monthly",
        "amount_usd_cents": 2099,
        "amount_display": "$20.99",
        "duration_days": 30,
        "max_inboxes": 5,
        "paid": True,
    },
    "yearly": {
        "tier": "yearly",
        "name": "Pro Yearly",
        "amount_usd_cents": 20990,
        "amount_display": "$209.90",
        "duration_days": 365,
        "max_inboxes": 5,
        "paid": True,
    },
    "admin_unlimited": {
        "tier": "admin_unlimited",
        "name": "Admin — Unlimited Access",
        "amount_usd_cents": 0,
        "amount_display": "$0.00",
        "duration_days": 36500,
        "max_inboxes": 9999,
        "paid": True,
    },
    "expired": {
        "tier": "expired",
        "name": "Expired",
        "amount_usd_cents": 0,
        "amount_display": "$0.00",
        "duration_days": 0,
        "max_inboxes": 0,
        "paid": False,
    },
}

PAID_PLANS = ("monthly", "yearly")

# Read-only formatting fallback so historical ledger/receipt rows never crash
LEGACY_PLAN_DISPLAY_NAMES: dict[str, str] = {
    "mega_3yr": "3-Year Plan (Legacy)",
}


def get_plan_display_name(plan_tier: str | None) -> str:
    key = (plan_tier or "").strip().lower()
    if key in PLAN_CONFIG:
        return str(PLAN_CONFIG[key]["name"])
    if key in LEGACY_PLAN_DISPLAY_NAMES:
        return LEGACY_PLAN_DISPLAY_NAMES[key]
    return plan_tier or "Unknown"


is_billing_admin = is_super_admin


def format_usd_cents(cents: int) -> str:
    return f"${(int(cents or 0) / 100):.2f} USD"


def mask_email(address: str) -> str:
    addr = (address or "").strip()
    local, sep, domain = addr.partition("@")
    if not sep:
        return "***"
    prefix = local[:2] if len(local) > 2 else local[:1]
    return f"{prefix}***@{domain}"


def get_razorpay_credentials() -> tuple[str, str, str]:
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
    webhook_secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
    return key_id, key_secret, webhook_secret


def ensure_user_billing_defaults(user: User, now: datetime | None = None) -> None:
    """Ensure super-admins hold unlimited access and regular users get 30-day trial defaults."""
    ref = now or time_provider.utcnow()
    if is_super_admin(user):
        user.is_admin = True
        user.role = "admin"
        user.plan_tier = "admin_unlimited"
        user.max_inboxes = 9999
        user.plan_expires_at = None
        if not getattr(user, "plan_started_at", None):
            user.plan_started_at = getattr(user, "created_at", None) or ref
        return
    if getattr(user, "is_admin", None) is None:
        user.is_admin = False
    if not getattr(user, "plan_tier", None) or user.plan_tier == "admin_unlimited":
        user.plan_tier = "trial"
    if not getattr(user, "plan_started_at", None):
        user.plan_started_at = getattr(user, "created_at", None) or ref
    if not getattr(user, "plan_expires_at", None):
        user.plan_expires_at = user.plan_started_at + timedelta(days=30)
    if getattr(user, "max_inboxes", None) is None:
        plan = PLAN_CONFIG.get(user.plan_tier, PLAN_CONFIG["trial"])
        user.max_inboxes = int(plan["max_inboxes"])


def is_user_plan_expired(user: User, now: datetime | None = None) -> bool:
    if is_super_admin(user):
        return False
    ref = now or time_provider.utcnow()
    tier = (getattr(user, "plan_tier", None) or "trial").lower()
    if tier == "expired":
        return True
    exp = getattr(user, "plan_expires_at", None)
    if exp is not None and ref > exp:
        return True
    return False


def compute_billing_snapshot(user: User, used_inboxes: int, now: datetime | None = None) -> dict[str, Any]:
    ref = now or time_provider.utcnow()
    if is_super_admin(user):
        started = getattr(user, "plan_started_at", None) or getattr(user, "created_at", None)
        plan_meta = PLAN_CONFIG["admin_unlimited"]
        return {
            "plan_tier": "admin_unlimited",
            "plan_name": plan_meta["name"],
            "plan_started_at": started.isoformat() + "Z" if started else None,
            "plan_expires_at": None,
            "days_remaining": None,
            "hours_remaining": None,
            "is_expired": False,
            "expiring_soon": False,
            "max_inboxes": 9999,
            "used_inboxes": int(used_inboxes),
            "is_admin": True,
            "is_super_admin": True,
            "is_billing_admin": True,
        }

    tier = (getattr(user, "plan_tier", None) or "trial").lower()
    exp = getattr(user, "plan_expires_at", None)
    started = getattr(user, "plan_started_at", None) or getattr(user, "created_at", None)
    expired = is_user_plan_expired(user, ref)
    effective_tier = "expired" if expired else tier
    plan_meta = PLAN_CONFIG.get(effective_tier)
    plan_name = get_plan_display_name(effective_tier)
    default_max_inboxes = int(plan_meta["max_inboxes"]) if plan_meta else (5 if effective_tier in LEGACY_PLAN_DISPLAY_NAMES else 1)

    days_remaining = 0
    hours_remaining = 0
    if exp is not None and exp > ref:
        delta = exp - ref
        hours_remaining = max(0, int(delta.total_seconds() // 3600))
        days_remaining = max(1 if delta.total_seconds() > 0 else 0, int((delta.total_seconds() + 86399) // 86400))

    max_inboxes = int(getattr(user, "max_inboxes", None) or default_max_inboxes)
    return {
        "plan_tier": effective_tier,
        "plan_name": plan_name,
        "plan_started_at": started.isoformat() + "Z" if started else None,
        "plan_expires_at": exp.isoformat() + "Z" if exp else None,
        "days_remaining": days_remaining,
        "hours_remaining": hours_remaining,
        "is_expired": expired,
        "expiring_soon": (not expired) and days_remaining <= 7,
        "max_inboxes": max_inboxes,
        "used_inboxes": int(used_inboxes),
        "is_admin": False,
        "is_super_admin": False,
        "is_billing_admin": False,
    }


async def count_user_inboxes(db: AsyncSession, user: User) -> int:
    stmt = select(func.count(Inbox.id)).where(
        owner_clause(Inbox, user),
        Inbox.is_deleted.isnot(True),
    )
    return int((await db.execute(stmt)).scalar() or 0)


async def enforce_inbox_quota(
    db: AsyncSession,
    user: User,
    *,
    allow_existing: bool = False,
) -> None:
    """Enforce plan expiry and inbox cap with HTTP 402 Payment Required."""
    if is_super_admin(user):
        return
    now = time_provider.utcnow()
    if is_user_plan_expired(user, now):
        raise HTTPException(
            status_code=402,
            detail="Your sellGym plan has expired. Upgrade in Billing to connect or add inboxes.",
        )
    if allow_existing:
        return
    used = await count_user_inboxes(db, user)
    max_allowed = int(getattr(user, "max_inboxes", 1) or 1)
    if used >= max_allowed:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Inbox limit reached ({used}/{max_allowed} used on your "
                f"{PLAN_CONFIG.get(user.plan_tier, PLAN_CONFIG['trial'])['name']} plan). "
                "Upgrade in Billing to connect up to 5 inboxes."
            ),
        )


async def soft_pause_expired_user_campaigns(
    db: AsyncSession,
    user: User,
    now: datetime | None = None,
) -> int:
    """Expire *user* if past plan_expires_at and soft-pause active campaigns."""
    if is_super_admin(user):
        return 0
    ref = now or time_provider.utcnow()
    if not is_user_plan_expired(user, ref):
        return 0
    if user.plan_tier != "expired":
        user.plan_tier = "expired"

    camp_stmt = select(Campaign).where(
        Campaign.owner_id == user.id,
        (Campaign.paused.is_(False)) | (Campaign.status == "active"),
    )
    campaigns = list((await db.execute(camp_stmt)).scalars().all())
    paused_count = 0
    camp_ids: list[int] = []
    for camp in campaigns:
        camp.paused = True
        camp.status = "paused_billing"
        camp_ids.append(camp.id)
        paused_count += 1

    if camp_ids:
        cl_ids = list(
            (
                await db.execute(
                    select(CampaignLead.id).where(CampaignLead.campaign_id.in_(camp_ids))
                )
            ).scalars().all()
        )
        if cl_ids:
            await db.execute(
                delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids))
            )
    await db.flush()
    return paused_count


def verify_razorpay_payment_signature(
    order_id: str,
    payment_id: str,
    signature: str,
    key_secret: str,
) -> bool:
    if not (order_id and payment_id and signature and key_secret):
        return False
    expected = hmac.new(
        key_secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def verify_razorpay_webhook_signature(
    raw_body: bytes,
    header_signature: str,
    webhook_secret: str,
) -> bool:
    if not (raw_body and header_signature and webhook_secret):
        return False
    expected = hmac.new(
        webhook_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, header_signature.strip())


async def activate_paid_plan_for_payment(
    db: AsyncSession,
    payment: Payment,
    *,
    razorpay_payment_id: str | None = None,
    razorpay_signature: str | None = None,
    now: datetime | None = None,
) -> tuple[PaymentReceipt, list[int]]:
    """Idempotently capture *payment*, extend/upgrade User plan, resume paused_billing campaigns, and issue receipt."""
    ref = now or time_provider.utcnow()

    existing_receipt = (
        await db.execute(select(PaymentReceipt).where(PaymentReceipt.payment_id == payment.id))
    ).scalar_one_or_none()
    if payment.status == "captured" and existing_receipt is not None:
        return existing_receipt, []

    plan = PLAN_CONFIG.get(payment.plan_tier)
    if not plan or not plan.get("paid"):
        raise HTTPException(400, f"Invalid paid plan tier '{payment.plan_tier}'")

    user = await db.get(User, payment.user_id)
    if user is None:
        raise HTTPException(404, "Payment owner account not found")

    base = user.plan_expires_at if (user.plan_expires_at and user.plan_expires_at > ref) else ref
    period_end = base + timedelta(days=int(plan["duration_days"]))

    payment.status = "captured"
    if razorpay_payment_id:
        payment.razorpay_payment_id = razorpay_payment_id
    if razorpay_signature:
        payment.razorpay_signature = razorpay_signature
    payment.billing_period_start = base
    payment.billing_period_end = period_end

    user.plan_tier = payment.plan_tier
    user.plan_started_at = ref
    user.plan_expires_at = period_end
    user.max_inboxes = int(plan["max_inboxes"])

    # Auto-resume campaigns paused specifically due to billing expiration.
    paused_billing_camps = list(
        (
            await db.execute(
                select(Campaign).where(
                    Campaign.owner_id == user.id,
                    Campaign.status == "paused_billing",
                )
            )
        ).scalars().all()
    )
    resumed_campaign_ids: list[int] = []
    for camp in paused_billing_camps:
        camp.paused = False
        camp.status = "active"
        resumed_campaign_ids.append(camp.id)

    await db.flush()

    receipt = existing_receipt
    if receipt is None:
        token = secrets.token_hex(32)
        receipt_number = f"SG-{ref.year}-{100 + int(payment.id):06d}"
        receipt = PaymentReceipt(
            payment_id=payment.id,
            user_id=user.id,
            receipt_number=receipt_number,
            verification_token=token,
            issued_at=ref,
            pdf_url=f"/api/billing/receipts/{token}/pdf",
        )
        db.add(receipt)
        await db.flush()

    return receipt, resumed_campaign_ids


def _verify_receipt_url(verification_token: str) -> str:
    base = (settings.base_url or "https://app.sellgym.in").strip().rstrip("/")
    return f"{base}/verify-receipt/{verification_token}"


def generate_qr_png_bytes(url: str) -> bytes:
    """Render a crisp PNG QR code for *url* using segno (with empty fallback if missing)."""
    try:
        import segno

        qr = segno.make(url, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="png", scale=6, border=2, dark="#062056", light="#ffffff")
        return buf.getvalue()
    except Exception as exc:
        log.warning("Could not render QR PNG via segno: %s", exc)
        return b""


def generate_qr_svg_data_uri(url: str) -> str:
    try:
        import segno

        qr = segno.make(url, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=4, border=2, dark="#062056", light="#ffffff")
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/svg+xml;base64,{encoded}"
    except Exception:
        return ""


def generate_receipt_pdf_bytes(receipt: PaymentReceipt, payment: Payment, user: User) -> bytes:
    """Build a branded sellGym PDF receipt containing customer, plan, USD total, and QR code."""
    plan = PLAN_CONFIG.get(payment.plan_tier, {})
    plan_name = get_plan_display_name(payment.plan_tier)
    verify_url = _verify_receipt_url(receipt.verification_token)
    qr_png = generate_qr_png_bytes(verify_url)

    try:
        from fpdf import FPDF

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        # Header banner
        pdf.set_fill_color(6, 32, 86)  # #062056
        pdf.rect(0, 0, 210, 34, "F")
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 20)
        pdf.set_xy(15, 10)
        pdf.cell(100, 10, "sellGym", ln=False)
        pdf.set_font("Helvetica", "", 10)
        pdf.set_xy(15, 20)
        pdf.cell(100, 6, "Sales, on autopilot. | Official Payment Receipt", ln=False)

        pdf.set_xy(135, 12)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(60, 8, receipt.receipt_number, align="R")

        pdf.set_text_color(25, 35, 55)
        pdf.set_xy(15, 44)
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 8, "Payment Receipt (USD)", ln=True)

        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(80, 95, 115)
        issued_str = receipt.issued_at.strftime("%Y-%m-%d %H:%M UTC") if receipt.issued_at else ""
        pdf.cell(0, 6, f"Issued: {issued_str}", ln=True)
        pdf.ln(6)

        period_start = payment.billing_period_start.strftime("%Y-%m-%d") if payment.billing_period_start else "—"
        period_end = payment.billing_period_end.strftime("%Y-%m-%d") if payment.billing_period_end else "—"
        rows = [
            ("Customer", f"{user.username} ({user.email})"),
            ("Plan", f"{plan_name} (Up to {plan.get('max_inboxes', 5)} inboxes)"),
            ("Billing Period", f"{period_start} to {period_end}"),
            ("Amount Paid", format_usd_cents(payment.amount_usd_cents)),
            ("Status", str(payment.status or "captured").upper()),
            ("Transaction Ref", payment.razorpay_payment_id or payment.razorpay_order_id),
            ("Order Ref", payment.razorpay_order_id),
        ]
        for label, val in rows:
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(6, 32, 86)
            pdf.cell(48, 8, f"{label}:", border="B")
            pdf.set_font("Helvetica", "", 10)
            pdf.set_text_color(30, 41, 59)
            pdf.cell(0, 8, str(val), border="B", ln=True)

        pdf.ln(10)
        if qr_png:
            qr_stream = io.BytesIO(qr_png)
            y_pos = pdf.get_y()
            pdf.image(qr_stream, x=15, y=y_pos, w=34, h=34)
            pdf.set_xy(54, y_pos + 4)
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(6, 32, 86)
            pdf.cell(0, 6, "Cryptographic QR Receipt Verification", ln=True)
            pdf.set_x(54)
            pdf.set_font("Helvetica", "", 9)
            pdf.set_text_color(71, 85, 105)
            pdf.multi_cell(140, 5, f"Scan this QR code or visit:\n{verify_url}\nto verify authenticity against sellGym billing records.")
            pdf.set_y(max(pdf.get_y(), y_pos + 38))

        pdf.ln(8)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(0, 5, f"sellGym · Support: {SUPPORT_EMAIL} · https://www.sellgym.in", ln=True)

        raw_pdf = pdf.output()
        return bytes(raw_pdf) if isinstance(raw_pdf, (bytes, bytearray)) else str(raw_pdf).encode("latin1")
    except Exception as exc:
        log.warning("fpdf2 receipt PDF fallback triggered: %s", exc)
        # Minimal valid single-page PDF fallback so download always succeeds even without optional deps.
        text_line = (
            f"sellGym Receipt {receipt.receipt_number} | {user.email} | "
            f"{plan_name} | {format_usd_cents(payment.amount_usd_cents)} | Verify: {verify_url}"
        ).replace("(", "[").replace(")", "]")
        stream = f"BT /F1 11 Tf 36 740 Td ({text_line[:180]}) Tj ET".encode("latin1", errors="replace")
        objs = [
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
            f"4 0 obj << /Length {len(stream)} >> stream\n".encode("ascii") + stream + b"\nendstream endobj\n",
            b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        ]
        out = bytearray(b"%PDF-1.4\n")
        offsets = []
        for obj in objs:
            offsets.append(len(out))
            out.extend(obj)
        xref_start = len(out)
        out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF".encode("ascii"))
        return bytes(out)


def _smtp_transport_config() -> tuple[str, int, str, str, str]:
    host = (os.getenv("BILLING_SMTP_HOST") or os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    port_raw = (os.getenv("BILLING_SMTP_PORT") or os.getenv("SMTP_PORT") or "587").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    user = (os.getenv("BILLING_SMTP_USER") or os.getenv("SMTP_USER") or "").strip()
    password = (os.getenv("BILLING_SMTP_PASSWORD") or os.getenv("SMTP_PASSWORD") or "").strip()
    sender = (os.getenv("BILLING_SMTP_FROM") or os.getenv("SMTP_FROM") or user or SUPPORT_EMAIL).strip()
    return host, port, user, password, sender


def _send_smtp_html_email_sync(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    inline_images: list[tuple[str, bytes, str]] | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> bool:
    host, port, smtp_user, smtp_password, from_addr = _smtp_transport_config()
    if not (smtp_user and smtp_password):
        log.info("Billing email skipped (SMTP credentials not configured): to=%s subject=%s", mask_email(to_email), subject)
        return False

    msg = EmailMessage()
    msg["From"] = f"sellGym Billing <{from_addr}>"
    msg["To"] = to_email
    msg["Reply-To"] = SUPPORT_EMAIL
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if inline_images:
        html_part = msg.get_payload()[1]
        for cid, data, subtype in inline_images:
            if data:
                html_part.add_related(data, maintype="image", subtype=subtype, cid=f"<{cid}>")

    if attachments:
        for filename, data, mime in attachments:
            maintype, _, subtype = mime.partition("/")
            msg.add_attachment(data, maintype=maintype or "application", subtype=subtype or "pdf", filename=filename)

    ctx = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=ctx) as client:
                client.login(smtp_user, smtp_password)
                client.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as client:
                client.ehlo()
                client.starttls(context=ctx)
                client.ehlo()
                client.login(smtp_user, smtp_password)
                client.send_message(msg)
        return True
    except Exception as exc:
        log.warning("Failed sending billing email to %s: %s", mask_email(to_email), exc)
        return False


async def send_payment_receipt_email(
    receipt: PaymentReceipt,
    payment: Payment,
    user: User,
) -> bool:
    plan_name = get_plan_display_name(payment.plan_tier)
    verify_url = _verify_receipt_url(receipt.verification_token)
    period_start = payment.billing_period_start.strftime("%Y-%m-%d") if payment.billing_period_start else "—"
    period_end = payment.billing_period_end.strftime("%Y-%m-%d") if payment.billing_period_end else "—"
    amount_str = format_usd_cents(payment.amount_usd_cents)
    tx_ref = payment.razorpay_payment_id or payment.razorpay_order_id

    qr_png = generate_qr_png_bytes(verify_url)
    pdf_bytes = generate_receipt_pdf_bytes(receipt, payment, user)

    qr_html = (
        '<img src="cid:receipt_qr" alt="Receipt Verification QR Code" style="width:140px;height:140px;border:1px solid #e2e8f0;border-radius:10px;padding:6px;background:#fff;" />'
        if qr_png
        else ""
    )

    html = f"""
    <div style="font-family:Inter,Arial,sans-serif;background:#f8fafc;padding:28px;color:#0f172a;">
      <div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;">
        <div style="background:#062056;padding:24px 28px;color:#ffffff;">
          <div style="font-size:22px;font-weight:800;letter-spacing:-0.02em;">sell<span style="color:#84F500;">G</span>ym</div>
          <div style="font-size:13px;color:#cbd5e1;margin-top:4px;">Payment Receipt · {receipt.receipt_number}</div>
        </div>
        <div style="padding:28px;">
          <h2 style="margin:0 0 8px;color:#062056;font-size:20px;">Thank you for upgrading your sellGym plan</h2>
          <p style="margin:0 0 20px;color:#475569;font-size:14px;">Your workspace is active with up to 5 connected inboxes and any paused campaigns have resumed automatically.</p>
          <table style="width:100%;border-collapse:collapse;font-size:14px;margin-bottom:24px;">
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Receipt Number</td><td style="padding:8px 0;font-weight:700;text-align:right;border-bottom:1px solid #f1f5f9;">{receipt.receipt_number}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Customer</td><td style="padding:8px 0;font-weight:600;text-align:right;border-bottom:1px solid #f1f5f9;">{user.email}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Plan</td><td style="padding:8px 0;font-weight:700;text-align:right;border-bottom:1px solid #f1f5f9;">{plan_name}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Billing Period</td><td style="padding:8px 0;text-align:right;border-bottom:1px solid #f1f5f9;">{period_start} – {period_end}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;border-bottom:1px solid #f1f5f9;">Amount Paid</td><td style="padding:8px 0;font-weight:800;color:#062056;text-align:right;border-bottom:1px solid #f1f5f9;">{amount_str}</td></tr>
            <tr><td style="padding:8px 0;color:#64748b;">Transaction Ref</td><td style="padding:8px 0;font-family:monospace;font-size:12px;text-align:right;">{tx_ref}</td></tr>
          </table>
          <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:12px;padding:16px;text-align:center;">
            {qr_html}
            <div style="font-size:12px;color:#475569;margin-top:10px;">
              Verify authenticity online anytime:<br/>
              <a href="{verify_url}" style="color:#0B2F70;font-weight:700;">{verify_url}</a>
            </div>
          </div>
          <p style="margin:20px 0 0;font-size:12px;color:#64748b;">Need help? Contact us at <a href="mailto:{SUPPORT_EMAIL}" style="color:#0B2F70;">{SUPPORT_EMAIL}</a>.</p>
        </div>
      </div>
    </div>
    """
    text_body = (
        f"sellGym Official Receipt {receipt.receipt_number}\n"
        f"Customer: {user.email}\nPlan: {plan_name}\n"
        f"Period: {period_start} - {period_end}\nAmount Paid: {amount_str}\n"
        f"Transaction Ref: {tx_ref}\nVerify online: {verify_url}\nSupport: {SUPPORT_EMAIL}\n"
    )
    return await asyncio.to_thread(
        _send_smtp_html_email_sync,
        to_email=user.email,
        subject=f"sellGym Payment Receipt {receipt.receipt_number} ({amount_str})",
        html_body=html,
        text_body=text_body,
        inline_images=[("receipt_qr", qr_png, "png")] if qr_png else None,
        attachments=[(f"sellGym-Receipt-{receipt.receipt_number}.pdf", pdf_bytes, "application/pdf")],
    )


async def _user_stats_recap(db: AsyncSession, user: User) -> tuple[int, int]:
    camp_ids = list(
        (await db.execute(select(Campaign.id).where(Campaign.owner_id == user.id))).scalars().all()
    )
    if not camp_ids:
        return 0, 0
    sent_count = int(
        (await db.execute(select(func.count(EmailLog.id)).where(EmailLog.campaign_id.in_(camp_ids)))).scalar() or 0
    )
    reply_count = int(
        (await db.execute(select(func.count(LeadReply.id)).where(LeadReply.campaign_id.in_(camp_ids)))).scalar() or 0
    )
    return sent_count, reply_count


async def _send_renewal_drip_email(
    db: AsyncSession,
    user: User,
    reminder_type: str,
    expires_at: datetime,
) -> bool:
    billing_url = f"{(settings.base_url or 'https://app.sellgym.in').rstrip('/')}/billing"
    sent_count, reply_count = await _user_stats_recap(db, user)
    exp_str = expires_at.strftime("%Y-%m-%d")

    if reminder_type == "T_MINUS_15D":
        subject = f"Your sellGym plan renews/expires on {exp_str} — Save 2 months with Yearly"
        headline = "15 days left on your current sellGym cycle"
        copy = (
            f"You've already sent <strong>{sent_count:,} emails</strong> and captured "
            f"<strong>{reply_count:,} replies</strong> in sellGym. Keep your outbound momentum running smoothly by choosing "
            "<strong>Pro Monthly ($20.99/mo)</strong> or <strong>Pro Yearly ($209.90/yr — save 2 months)</strong> for up to 5 connected inboxes."
        )
    elif reminder_type == "T_MINUS_7D":
        subject = f"7 days left before active sellGym campaigns auto-pause ({exp_str})"
        headline = "7 days remaining on your sellGym plan"
        copy = (
            f"Your sellGym plan expires on <strong>{exp_str}</strong>. Active outbound sequences automatically soft-pause "
            "when a plan expires to protect your queue integrity. Renew now so follow-ups keep dispatching on schedule."
        )
    elif reminder_type == "T_MINUS_3D":
        subject = f"Urgent: Only 3 days left on your sellGym plan ({exp_str})"
        headline = "Action required: 3 days left before pause"
        copy = (
            f"Your sellGym access expires on <strong>{exp_str}</strong>. Upgrade or renew today to keep all connected inboxes "
            "and automated follow-up steps running without interruption."
        )
    else:  # EXPIRED_DAY_0
        subject = "Your sellGym plan has expired — active campaigns paused safely"
        headline = "Your sellGym plan expired today"
        copy = (
            "Your active outbound campaigns have been safely paused so no queued follow-ups are lost. "
            "You still have full read &amp; reply access to Unibox, Leads, and Analytics. Renew anytime to resume campaigns in one click."
        )

    html = f"""
    <div style="font-family:Inter,Arial,sans-serif;background:#f8fafc;padding:28px;color:#0f172a;">
      <div style="max-width:580px;margin:0 auto;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;">
        <div style="background:#062056;padding:22px 26px;color:#ffffff;">
          <div style="font-size:22px;font-weight:800;">sell<span style="color:#84F500;">G</span>ym</div>
        </div>
        <div style="padding:26px;">
          <h2 style="margin:0 0 10px;color:#062056;font-size:20px;">{headline}</h2>
          <p style="margin:0 0 18px;color:#475569;font-size:14px;line-height:1.6;">{copy}</p>
          <a href="{billing_url}" style="display:inline-block;background:#84F500;color:#062056;font-weight:800;text-decoration:none;padding:12px 22px;border-radius:10px;font-size:14px;">Manage Billing &amp; Renew →</a>
          <p style="margin:22px 0 0;font-size:12px;color:#64748b;">Questions? Reply or email <a href="mailto:{SUPPORT_EMAIL}" style="color:#0B2F70;">{SUPPORT_EMAIL}</a>.</p>
        </div>
      </div>
    </div>
    """
    text_body = f"sellGym — {headline}\n\nManage billing: {billing_url}\nSupport: {SUPPORT_EMAIL}\n"
    return await asyncio.to_thread(
        _send_smtp_html_email_sync,
        to_email=user.email,
        subject=subject,
        html_body=html,
        text_body=text_body,
    )


async def _record_and_send_reminder(
    db: AsyncSession,
    user: User,
    reminder_type: str,
    expires_snapshot: datetime,
    now: datetime,
) -> bool:
    exists_row = (
        await db.execute(
            select(BillingReminder.id).where(
                BillingReminder.user_id == user.id,
                BillingReminder.reminder_type == reminder_type,
                BillingReminder.plan_expires_at_snapshot == expires_snapshot,
            )
        )
    ).scalar_one_or_none()
    if exists_row is not None:
        return False

    reminder = BillingReminder(
        user_id=user.id,
        reminder_type=reminder_type,
        plan_expires_at_snapshot=expires_snapshot,
        sent_at=now,
    )
    try:
        async with db.begin_nested():
            db.add(reminder)
            await db.flush()
    except IntegrityError:
        return False

    await _send_renewal_drip_email(db, user, reminder_type, expires_snapshot)
    return True


async def run_billing_lifecycle_sweep(
    db: AsyncSession,
    *,
    send_reminders: bool = True,
    now: datetime | None = None,
) -> dict[str, int]:
    """Enforce plan expiry (soft-pause campaigns) and dispatch pre-expiry renewal reminders."""
    ref = now or time_provider.utcnow()
    users = list((await db.execute(select(User).where(User.is_active.is_(True)))).scalars().all())

    expired_users = 0
    paused_campaigns = 0
    reminders_sent = 0

    for user in users:
        ensure_user_billing_defaults(user, ref)
        if is_super_admin(user):
            continue
        exp = user.plan_expires_at
        if exp is None:
            continue

        if ref > exp:
            was_expired = user.plan_tier == "expired"
            paused_now = await soft_pause_expired_user_campaigns(db, user, ref)
            if not was_expired or paused_now > 0:
                expired_users += 1
                paused_campaigns += paused_now
            if send_reminders:
                if await _record_and_send_reminder(db, user, "EXPIRED_DAY_0", exp, ref):
                    reminders_sent += 1
            continue

        if not send_reminders:
            continue

        seconds_left = (exp - ref).total_seconds()
        days_left = seconds_left / 86400.0
        reminder_type: str | None = None
        if 13.5 <= days_left <= 15.5:
            reminder_type = "T_MINUS_15D"
        elif 5.5 <= days_left <= 7.5:
            reminder_type = "T_MINUS_7D"
        elif 0.0 < days_left <= 3.5:
            reminder_type = "T_MINUS_3D"

        if reminder_type is not None:
            if await _record_and_send_reminder(db, user, reminder_type, exp, ref):
                reminders_sent += 1

    await db.commit()
    summary = {
        "expired_users": expired_users,
        "paused_campaigns": paused_campaigns,
        "reminders_sent": reminders_sent,
    }
    log.info("billing lifecycle sweep: %s", summary)
    return summary


async def run_billing_lifecycle_job() -> None:
    """APScheduler job entrypoint for expiry enforcement + renewal drip."""
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        try:
            await run_billing_lifecycle_sweep(db, send_reminders=True)
        except Exception:
            log.exception("Scheduled billing lifecycle job failed")
