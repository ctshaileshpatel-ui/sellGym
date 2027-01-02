"""All-in-One Contact, Support & Feedback API.

Delivers submissions directly to ``sellgym.support@gmail.com`` using the
existing ``app.transactional_email`` transport (Resend/Brevo/SendGrid HTTPS
or SMTP fallback) AND persists every submission in PostgreSQL so zero user
requests or feedback are ever lost.

Security:
- Public submission endpoint is rate-limited (10/minute per IP).
- Includes a silent honeypot field to filter automated bots.
- Never sends auto-replies to arbitrary third-party email addresses (prevents
  email-bombing abuse); sets ``Reply-To`` to the submitter's email instead.
- Never logs raw message bodies or unmasked email addresses.
- Admin list endpoint requires admin/super-admin privileges.
"""
from __future__ import annotations

import asyncio
import html as _html
import logging
import re
import secrets
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user, is_super_admin
from app.database import get_db
from app.models import SupportSubmission, User
from app.rate_limit import limiter
from app.time import utcnow
from app.transactional_email import SUPPORT_EMAIL, mask_email, send_smtp_html_email_sync

log = logging.getLogger("quickly.support")

public_router = APIRouter(prefix="/api/public", tags=["support-public"])
admin_router = APIRouter(prefix="/api/admin/support", tags=["support-admin"])

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

CATEGORY_LABELS: dict[str, str] = {
    "contact": "General / Sales",
    "support": "Customer Support",
    "feedback": "Product Feedback & Ideas",
    "bug": "Bug Report",
    "billing": "Billing / Refund Help",
    "security": "Security / Abuse Report",
}

ALLOWED_IMPROVE_AREAS = {
    "Email Templates",
    "Follow-Up Sequences",
    "Deliverability & Health",
    "Pricing & Billing",
    "Onboarding & UX",
    "Reporting & Analytics",
    "Contacts & CSV Import",
    "Integrations & API",
}


class SupportSubmissionRequest(BaseModel):
    category: Literal["contact", "support", "feedback", "bug", "billing", "security"] = "feedback"
    name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=255)
    company: Optional[str] = Field(default=None, max_length=120)
    subject: str = Field(..., min_length=3, max_length=200)
    message: str = Field(..., min_length=10, max_length=5000)
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    improve_areas: list[str] = Field(default_factory=list, max_length=10)
    priority: Literal["low", "normal", "high"] = "normal"
    page_url: Optional[str] = Field(default=None, max_length=500)
    source: Literal["marketing", "app"] = "marketing"
    # Silent honeypot — real users leave empty
    website: Optional[str] = Field(default="", max_length=200)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        clean = (v or "").strip().lower()
        if not _EMAIL_RE.match(clean):
            raise ValueError("Please enter a valid email address.")
        return clean

    @field_validator("name", "subject", "message")
    @classmethod
    def _strip_required(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("improve_areas")
    @classmethod
    def _clean_areas(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items or []:
            s = str(raw).strip()[:60]
            if s in ALLOWED_IMPROVE_AREAS and s not in out:
                out.append(s)
        return out


def _generate_reference_code() -> str:
    return f"SG-{secrets.token_hex(3).upper()}"


def _build_support_email(sub: SupportSubmission) -> tuple[str, str, str]:
    cat_label = CATEGORY_LABELS.get(sub.category, sub.category.title())
    subject = f"[{sub.reference_code}] [{cat_label}] {sub.subject}"
    areas_list = list(sub.improve_areas or [])
    areas_text = ", ".join(areas_list) if areas_list else "None selected"
    rating_text = f"{sub.rating}/5" if sub.rating else "Not rated"

    text_body = (
        f"New sellGym {cat_label} submission\n"
        f"Reference: {sub.reference_code}\n"
        f"Source: {sub.source}\n"
        f"Priority: {sub.priority.upper()}\n"
        f"From: {sub.name} <{sub.email}>\n"
        f"Company: {sub.company or '—'}\n"
        f"Rating: {rating_text}\n"
        f"Areas to improve: {areas_text}\n"
        f"Page URL: {sub.page_url or '—'}\n"
        f"Submitted at (UTC): {sub.created_at.isoformat()}Z\n\n"
        f"Subject: {sub.subject}\n\n"
        f"Message:\n{sub.message}\n"
    )

    safe_name = _html.escape(sub.name)
    safe_email = _html.escape(sub.email)
    safe_company = _html.escape(sub.company or "—")
    safe_subject = _html.escape(sub.subject)
    safe_message = _html.escape(sub.message).replace("\n", "<br />")
    safe_areas = _html.escape(areas_text)
    safe_page = _html.escape(sub.page_url or "—")

    badge_bg = {
        "high": "#FEE2E2",
        "normal": "#E0F2FE",
        "low": "#F1F5F9",
    }.get(sub.priority, "#E0F2FE")
    badge_fg = {
        "high": "#991B1B",
        "normal": "#075985",
        "low": "#334155",
    }.get(sub.priority, "#075985")

    html_body = (
        '<!doctype html><html><body style="margin:0;padding:24px;background:#f8fafc;'
        'font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,sans-serif;color:#0f172a;">'
        '<div style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;'
        'border-radius:16px;overflow:hidden;">'
        '<div style="background:#062056;padding:20px 26px;color:#ffffff;">'
        '<div style="font-size:20px;font-weight:800;">sell<span style="color:#84F500;">G</span>ym · Support Hub</div>'
        f'<div style="font-size:12px;color:#cbd5e1;margin-top:4px;">{_html.escape(cat_label)} · Ref {_html.escape(sub.reference_code)}</div>'
        '</div>'
        '<div style="padding:24px 26px;">'
        f'<div style="margin-bottom:14px;"><span style="display:inline-block;padding:4px 10px;border-radius:999px;font-size:11px;font-weight:700;background:{badge_bg};color:{badge_fg};">PRIORITY: {_html.escape(sub.priority.upper())}</span></div>'
        f'<h2 style="margin:0 0 14px;font-size:18px;color:#062056;">{safe_subject}</h2>'
        '<table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:18px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;">'
        f'<tr><td style="padding:8px 12px;color:#64748b;width:130px;">From</td><td style="padding:8px 12px;font-weight:600;">{safe_name} ({safe_email})</td></tr>'
        f'<tr><td style="padding:8px 12px;color:#64748b;">Company</td><td style="padding:8px 12px;">{safe_company}</td></tr>'
        f'<tr><td style="padding:8px 12px;color:#64748b;">Rating</td><td style="padding:8px 12px;">{_html.escape(rating_text)}</td></tr>'
        f'<tr><td style="padding:8px 12px;color:#64748b;">Improve Areas</td><td style="padding:8px 12px;">{safe_areas}</td></tr>'
        f'<tr><td style="padding:8px 12px;color:#64748b;">Source / Page</td><td style="padding:8px 12px;">{_html.escape(sub.source)} · {safe_page}</td></tr>'
        '</table>'
        '<div style="font-size:12px;font-weight:700;color:#475569;text-transform:uppercase;letter-spacing:0.04em;margin-bottom:8px;">Message</div>'
        f'<div style="padding:16px;border-radius:12px;border:1px solid #e2e8f0;background:#ffffff;font-size:14px;line-height:1.6;color:#0f172a;">{safe_message}</div>'
        '<p style="margin:18px 0 0;font-size:12px;color:#64748b;">Hit <strong>Reply</strong> in Gmail to respond directly to this user.</p>'
        '</div></div></body></html>'
    )
    return subject, html_body, text_body


@public_router.post("/support")
@limiter.limit("10/minute")
async def submit_support_request(
    request: Request,
    payload: SupportSubmissionRequest,
    db: AsyncSession = Depends(get_db),
):
    """Accept public or in-app contact, support & feedback submissions."""
    # Silent honeypot drop for bots
    if (payload.website or "").strip():
        return {
            "ok": True,
            "reference_code": "SG-RECEIVED",
            "email_delivered": False,
            "support_email": SUPPORT_EMAIL,
            "message": "Thank you! Your message has been received.",
        }

    ref_code = _generate_reference_code()
    now = utcnow()
    sub = SupportSubmission(
        reference_code=ref_code,
        category=payload.category,
        name=payload.name,
        email=payload.email,
        company=(payload.company or "").strip() or None,
        subject=payload.subject,
        message=payload.message,
        rating=payload.rating,
        improve_areas=payload.improve_areas or None,
        priority=payload.priority,
        page_url=(payload.page_url or "").strip()[:500] or None,
        source=payload.source,
        email_delivered=False,
        created_at=now,
    )
    db.add(sub)
    await db.flush()

    mail_subject, mail_html, mail_text = _build_support_email(sub)
    delivered = False
    try:
        delivered = await asyncio.to_thread(
            send_smtp_html_email_sync,
            to_email=SUPPORT_EMAIL,
            subject=mail_subject,
            html_body=mail_html,
            text_body=mail_text,
            from_name="sellGym Support Hub",
            reply_to=payload.email,
        )
    except Exception as exc:
        log.warning("Support email relay error ref=%s from=%s: %s", ref_code, mask_email(payload.email), exc)
        delivered = False

    sub.email_delivered = bool(delivered)
    await db.commit()

    log.info(
        "Support submission saved ref=%s category=%s source=%s delivered=%s from=%s",
        ref_code,
        sub.category,
        sub.source,
        sub.email_delivered,
        mask_email(sub.email),
    )

    return {
        "ok": True,
        "reference_code": ref_code,
        "email_delivered": sub.email_delivered,
        "support_email": SUPPORT_EMAIL,
        "message": (
            f"Thanks {payload.name}! Your request ({ref_code}) was sent to our support team."
            if sub.email_delivered
            else f"Thanks {payload.name}! Your request ({ref_code}) was saved for our team. You can also email {SUPPORT_EMAIL} directly."
        ),
    }


@admin_router.get("/submissions")
async def list_support_submissions(
    category: Optional[str] = None,
    limit: int = 100,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Admin-only view of all saved contact, support & feedback submissions."""
    if not (is_super_admin(user) or bool(getattr(user, "is_admin", False))):
        raise HTTPException(403, "Admin access required")
    safe_limit = max(1, min(limit, 250))
    q = select(SupportSubmission).order_by(desc(SupportSubmission.created_at)).limit(safe_limit)
    if category and category in CATEGORY_LABELS:
        q = q.where(SupportSubmission.category == category)
    rows = (await db.execute(q)).scalars().all()
    return {
        "total": len(rows),
        "items": [
            {
                "id": r.id,
                "reference_code": r.reference_code,
                "category": r.category,
                "name": r.name,
                "email": r.email,
                "company": r.company,
                "subject": r.subject,
                "message": r.message,
                "rating": r.rating,
                "improve_areas": list(r.improve_areas or []),
                "priority": r.priority,
                "page_url": r.page_url,
                "source": r.source,
                "email_delivered": bool(r.email_delivered),
                "created_at": r.created_at.isoformat() + "Z" if r.created_at else None,
            }
            for r in rows
        ],
    }
