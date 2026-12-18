"""Super Admin Email Marketing & Lifecycle Automation routes + public unsubscribe/webhooks."""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.activity_log import record_admin_audit
from app.auth import get_current_user, require_admin
from app.database import get_db
from app.email_automation import (
    CAMPAIGN_SEGMENTS,
    TEMPLATE_CATEGORIES,
    enqueue_campaign_deliveries,
    ensure_default_templates,
    get_email_provider_status,
    process_customer_email_queue,
    render_branded_email_html,
    select_segment_recipients,
    send_provider_email_sync,
    verify_email_unsubscribe_token,
)
from app.models import (
    CustomerEmailCampaign,
    CustomerEmailDelivery,
    CustomerEmailSuppression,
    CustomerEmailTemplate,
    User,
)

log = logging.getLogger("quickly.admin_email_marketing")

admin_router = APIRouter(prefix="/api/admin/email-marketing", tags=["admin-email-marketing"])
public_router = APIRouter(tags=["email-automation-public"])


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt is not None else None


class TemplateUpsertRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    category: Literal["transactional", "onboarding", "marketing"] = "marketing"
    subject: str = Field(..., min_length=1, max_length=512)
    preheader: str = Field(default="", max_length=512)
    html_body: str = Field(..., min_length=1)
    text_body: str = Field(default="")
    is_active: bool = True


class PreviewEmailRequest(BaseModel):
    subject: str = Field(..., min_length=1, max_length=512)
    preheader: str = Field(default="", max_length=512)
    html_body: str = Field(..., min_length=1)
    text_body: str = Field(default="")
    category: Literal["transactional", "onboarding", "marketing"] = "marketing"


class TestSendEmailRequest(PreviewEmailRequest):
    to_email: str = Field(..., min_length=5, max_length=255)


class CampaignCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    template_id: int | None = None
    subject: str = Field(..., min_length=1, max_length=512)
    preheader: str = Field(default="", max_length=512)
    html_body: str = Field(..., min_length=1)
    text_body: str = Field(default="")
    category: Literal["marketing", "onboarding", "product_update"] = "marketing"
    segment: Literal["eligible_all", "trial", "paid", "expired", "recent", "inactive"] = "eligible_all"
    scheduled_at: datetime | None = None


class ScheduleCampaignRequest(BaseModel):
    scheduled_at: datetime | None = None


class SuppressEmailRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    reason: Literal["unsubscribe", "hard_bounce", "complaint", "manual"] = "manual"


class EmailPreferenceUpdateRequest(BaseModel):
    marketing_opt_in: bool | None = None
    lifecycle_opt_in: bool | None = None


class ProviderWebhookEvent(BaseModel):
    event_type: Literal["delivered", "bounced", "complained"]
    recipient_email: str = Field(..., min_length=3, max_length=255)
    provider_message_id: str = ""
    delivery_id: int | None = None
    error: str = ""


@admin_router.get("/overview")
async def get_email_marketing_overview(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    templates = await ensure_default_templates(db)
    campaigns = list(
        (await db.execute(select(CustomerEmailCampaign).order_by(desc(CustomerEmailCampaign.created_at), desc(CustomerEmailCampaign.id)))).scalars().all()
    )
    deliveries = list(
        (await db.execute(select(CustomerEmailDelivery).order_by(desc(CustomerEmailDelivery.created_at), desc(CustomerEmailDelivery.id)).limit(50))).scalars().all()
    )
    suppressions = list(
        (await db.execute(select(CustomerEmailSuppression).order_by(desc(CustomerEmailSuppression.created_at)))).scalars().all()
    )
    await db.commit()

    segment_counts = {}
    for seg in CAMPAIGN_SEGMENTS:
        recipients = await select_segment_recipients(db, segment=seg, category="marketing")
        segment_counts[seg] = len(recipients)

    return {
        "provider_status": get_email_provider_status(),
        "segment_counts": segment_counts,
        "templates": [
            {
                "id": t.id,
                "key": t.key,
                "name": t.name,
                "category": t.category,
                "subject": t.subject,
                "preheader": t.preheader,
                "html_body": t.html_body,
                "text_body": t.text_body,
                "is_active": bool(t.is_active),
                "updated_at": _iso(t.updated_at),
            }
            for t in templates
        ],
        "campaigns": [
            {
                "id": c.id,
                "name": c.name,
                "template_id": c.template_id,
                "subject": c.subject,
                "preheader": c.preheader,
                "html_body": c.html_body,
                "text_body": c.text_body,
                "category": c.category,
                "segment": c.segment,
                "status": c.status,
                "scheduled_at": _iso(c.scheduled_at),
                "started_at": _iso(c.started_at),
                "completed_at": _iso(c.completed_at),
                "total_targeted": int(c.total_targeted or 0),
                "sent_count": int(c.sent_count or 0),
                "failed_count": int(c.failed_count or 0),
                "bounce_count": int(c.bounce_count or 0),
                "complaint_count": int(c.complaint_count or 0),
                "unsubscribe_count": int(c.unsubscribe_count or 0),
                "created_at": _iso(c.created_at),
            }
            for c in campaigns
        ],
        "recent_deliveries": [
            {
                "id": d.id,
                "campaign_id": d.campaign_id,
                "user_id": d.user_id,
                "recipient_email": d.recipient_email,
                "event_key": d.event_key,
                "category": d.category,
                "status": d.status,
                "attempts": d.attempts,
                "provider": d.provider,
                "subject": d.subject,
                "last_error": d.last_error,
                "sent_at": _iso(d.sent_at),
                "created_at": _iso(d.created_at),
            }
            for d in deliveries
        ],
        "suppressions": [
            {
                "id": s.id,
                "email": s.email,
                "reason": s.reason,
                "source": s.source,
                "created_at": _iso(s.created_at),
            }
            for s in suppressions
        ],
    }


@admin_router.post("/templates", status_code=201)
async def create_template(
    body: TemplateUpsertRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    tpl = CustomerEmailTemplate(
        name=body.name.strip(),
        category=body.category,
        subject=body.subject.strip(),
        preheader=body.preheader.strip(),
        html_body=body.html_body,
        text_body=body.text_body,
        is_active=body.is_active,
    )
    db.add(tpl)
    await db.flush()
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="create_email_template",
        request=request,
        details={"template_id": tpl.id, "name": tpl.name},
    )
    await db.commit()
    return {"id": tpl.id, "name": tpl.name, "category": tpl.category}


@admin_router.put("/templates/{template_id}")
async def update_template(
    template_id: int,
    body: TemplateUpsertRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    tpl = await db.get(CustomerEmailTemplate, template_id)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    tpl.name = body.name.strip()
    tpl.category = body.category
    tpl.subject = body.subject.strip()
    tpl.preheader = body.preheader.strip()
    tpl.html_body = body.html_body
    tpl.text_body = body.text_body
    tpl.is_active = body.is_active
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="update_email_template",
        request=request,
        details={"template_id": tpl.id, "name": tpl.name},
    )
    await db.commit()
    return {"ok": True, "id": tpl.id}


@admin_router.post("/preview")
async def preview_email_template(
    body: PreviewEmailRequest,
    admin: User = Depends(require_admin),
):
    sample_body = (
        body.html_body
        .replace("{{full_name}}", "Alex Rivera")
        .replace("{{first_name}}", "Alex")
        .replace("{{email}}", "alex@company.com")
        .replace("{{app_url}}", "https://app.sellgym.in")
    )
    sample_subj = (
        body.subject
        .replace("{{full_name}}", "Alex Rivera")
        .replace("{{first_name}}", "Alex")
    )
    html = render_branded_email_html(
        title=sample_subj,
        body_html=sample_body,
        preheader=body.preheader,
        unsubscribe_url="https://app.sellgym.in/api/email/unsubscribe?token=preview"
        if body.category != "transactional"
        else None,
    )
    return {"subject": sample_subj, "html": html}


@admin_router.post("/test-send")
async def send_test_email(
    body: TestSendEmailRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    to_addr = body.to_email.strip().lower()
    if "@" not in to_addr or "." not in to_addr.split("@")[-1]:
        raise HTTPException(400, "Invalid test email address")
    rendered_html = render_branded_email_html(
        title=f"[TEST] {body.subject.strip()}",
        body_html=body.html_body,
        preheader=body.preheader,
        unsubscribe_url="https://app.sellgym.in/api/email/unsubscribe?token=test"
        if body.category != "transactional"
        else None,
    )
    text_body = body.text_body.strip() or f"[TEST] {body.subject.strip()}"
    res = await asyncio.to_thread(
        send_provider_email_sync,
        to_email=to_addr,
        subject=f"[TEST] {body.subject.strip()}",
        html_body=rendered_html,
        text_body=text_body,
    )
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="send_test_marketing_email",
        request=request,
        details={"to_email": to_addr, "ok": res.ok, "provider": res.provider},
    )
    await db.commit()
    if not res.ok:
        raise HTTPException(502, f"Test email delivery failed via {res.provider}: {res.error}")
    return {"ok": True, "provider": res.provider, "message_id": res.message_id}


@admin_router.post("/campaigns", status_code=201)
async def create_campaign(
    body: CampaignCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    status = "scheduled" if body.scheduled_at is not None else "draft"
    camp = CustomerEmailCampaign(
        name=body.name.strip(),
        template_id=body.template_id,
        subject=body.subject.strip(),
        preheader=body.preheader.strip(),
        html_body=body.html_body,
        text_body=body.text_body,
        category=body.category,
        segment=body.segment,
        status=status,
        scheduled_at=body.scheduled_at,
        created_by_user_id=admin.id,
    )
    db.add(camp)
    await db.flush()
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="create_email_campaign",
        request=request,
        details={"campaign_id": camp.id, "segment": camp.segment, "status": camp.status},
    )
    await db.commit()
    return {"id": camp.id, "status": camp.status, "segment": camp.segment}


@admin_router.post("/campaigns/{campaign_id}/send")
async def launch_campaign_now(
    campaign_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    camp = await db.get(CustomerEmailCampaign, campaign_id)
    if camp is None:
        raise HTTPException(404, "Campaign not found")
    if camp.status in ("sent", "cancelled"):
        raise HTTPException(400, f"Campaign is already {camp.status}")
    queued = await enqueue_campaign_deliveries(db, camp)
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="launch_email_campaign",
        request=request,
        details={"campaign_id": camp.id, "queued_recipients": queued},
    )
    await db.commit()
    stats = await process_customer_email_queue(db)
    return {"ok": True, "queued": queued, "dispatch": stats}


@admin_router.post("/campaigns/{campaign_id}/schedule")
async def schedule_campaign(
    campaign_id: int,
    body: ScheduleCampaignRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    camp = await db.get(CustomerEmailCampaign, campaign_id)
    if camp is None:
        raise HTTPException(404, "Campaign not found")
    if body.scheduled_at is None:
        raise HTTPException(400, "scheduled_at timestamp is required")
    camp.scheduled_at = body.scheduled_at
    camp.status = "scheduled"
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="schedule_email_campaign",
        request=request,
        details={"campaign_id": camp.id, "scheduled_at": _iso(camp.scheduled_at)},
    )
    await db.commit()
    return {"ok": True, "status": camp.status, "scheduled_at": _iso(camp.scheduled_at)}


@admin_router.post("/process-queue")
async def trigger_queue_processing(
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    stats = await process_customer_email_queue(db)
    return {"ok": True, **stats}


@admin_router.post("/suppress")
async def add_suppression(
    body: SuppressEmailRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    clean = body.email.strip().lower()
    existing = (
        await db.execute(select(CustomerEmailSuppression).where(func.lower(CustomerEmailSuppression.email) == clean))
    ).scalar_one_or_none()
    if existing is None:
        u = (await db.execute(select(User).where(func.lower(User.email) == clean))).scalar_one_or_none()
        db.add(CustomerEmailSuppression(email=clean, user_id=u.id if u else None, reason=body.reason, source="admin"))
        if u is not None:
            u.marketing_opt_in = False
            u.marketing_unsubscribed_at = time_provider.utcnow()
    await record_admin_audit(
        db,
        admin_user_id=admin.id,
        target_user_id=None,
        action="suppress_customer_email",
        request=request,
        details={"email": clean, "reason": body.reason},
    )
    await db.commit()
    return {"ok": True, "email": clean}


@admin_router.delete("/suppress/{suppression_id}")
async def remove_suppression(
    suppression_id: int,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin),
):
    row = await db.get(CustomerEmailSuppression, suppression_id)
    if row is None:
        raise HTTPException(404, "Suppression entry not found")
    await db.delete(row)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Public unsubscribe, user preference toggle & provider bounce/complaint webhook
# ---------------------------------------------------------------------------


async def _apply_unsubscribe_token(db: AsyncSession, token: str) -> str:
    data = verify_email_unsubscribe_token(token)
    if not data:
        raise HTTPException(400, "Invalid unsubscribe token")
    email = str(data["e"]).strip().lower()
    now = time_provider.utcnow()
    u = (await db.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
    if u is not None:
        u.marketing_opt_in = False
        u.marketing_unsubscribed_at = now

    existing = (
        await db.execute(select(CustomerEmailSuppression).where(func.lower(CustomerEmailSuppression.email) == email))
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            CustomerEmailSuppression(
                email=email,
                user_id=u.id if u else None,
                reason="unsubscribe",
                source="user_link",
            )
        )
    cid = data.get("c")
    if cid:
        camp = await db.get(CustomerEmailCampaign, int(cid))
        if camp is not None:
            camp.unsubscribe_count = int(camp.unsubscribe_count or 0) + 1
    await db.commit()
    return email


@public_router.get("/api/email/unsubscribe", response_class=HTMLResponse)
async def unsubscribe_get(token: str = Query(...), db: AsyncSession = Depends(get_db)):
    email = await _apply_unsubscribe_token(db, token)
    return HTMLResponse(
        "<!doctype html><html><body style='font-family:sans-serif;background:#f8fafc;padding:40px;'>"
        "<div style='max-width:460px;margin:0 auto;background:#fff;border:1px solid #e2e8f0;border-radius:14px;padding:28px;text-align:center;'>"
        "<h1 style='color:#062056;font-size:20px;'>Unsubscribed Successfully</h1>"
        f"<p style='color:#475569;font-size:14px;'>{email} has been unsubscribed from sellGym promotional and onboarding emails. "
        "Important transactional billing and password-security notices remain active for account safety.</p>"
        "</div></body></html>"
    )


@public_router.post("/api/email/unsubscribe")
async def unsubscribe_post(token: str = Query(...), db: AsyncSession = Depends(get_db)):
    email = await _apply_unsubscribe_token(db, token)
    return {"ok": True, "email": email, "unsubscribed": True}


@public_router.put("/api/auth/email-preferences")
async def update_email_preferences(
    body: EmailPreferenceUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    now = time_provider.utcnow()
    if body.marketing_opt_in is not None:
        user.marketing_opt_in = bool(body.marketing_opt_in)
        if body.marketing_opt_in:
            user.marketing_unsubscribed_at = None
            sup = (
                await db.execute(
                    select(CustomerEmailSuppression).where(
                        func.lower(CustomerEmailSuppression.email) == user.email.lower(),
                        CustomerEmailSuppression.reason == "unsubscribe",
                    )
                )
            ).scalar_one_or_none()
            if sup is not None:
                await db.delete(sup)
        else:
            user.marketing_unsubscribed_at = now
    if body.lifecycle_opt_in is not None:
        user.lifecycle_opt_in = bool(body.lifecycle_opt_in)
    await db.commit()
    return {
        "ok": True,
        "marketing_opt_in": bool(user.marketing_opt_in),
        "lifecycle_opt_in": bool(user.lifecycle_opt_in),
    }


@public_router.post("/api/email-automation/webhook")
async def ingest_provider_webhook(
    body: ProviderWebhookEvent,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Handle delivery/bounce/complaint events from HTTP email providers."""
    secret = (os.getenv("EMAIL_WEBHOOK_SECRET") or "").strip()
    if secret:
        supplied = (request.headers.get("X-Email-Webhook-Secret") or "").strip()
        if not hmac.compare_digest(supplied, secret):
            raise HTTPException(401, "Invalid email webhook secret")

    now = time_provider.utcnow()
    clean_email = body.recipient_email.strip().lower()
    delivery: CustomerEmailDelivery | None = None
    if body.delivery_id is not None:
        delivery = await db.get(CustomerEmailDelivery, body.delivery_id)
    elif body.provider_message_id:
        delivery = (
            await db.execute(
                select(CustomerEmailDelivery).where(
                    CustomerEmailDelivery.provider_message_id == body.provider_message_id
                )
            )
        ).scalar_one_or_none()

    if delivery is not None:
        delivery.status = body.event_type
        delivery.updated_at = now
        if body.event_type == "bounced":
            delivery.bounced_at = now
            delivery.last_error = body.error[:300]
            if delivery.campaign_id:
                camp = await db.get(CustomerEmailCampaign, delivery.campaign_id)
                if camp is not None:
                    camp.bounce_count = int(camp.bounce_count or 0) + 1
        elif body.event_type == "complained":
            delivery.complained_at = now
            delivery.last_error = body.error[:300]
            if delivery.campaign_id:
                camp = await db.get(CustomerEmailCampaign, delivery.campaign_id)
                if camp is not None:
                    camp.complaint_count = int(camp.complaint_count or 0) + 1

    if body.event_type in ("bounced", "complained"):
        reason = "hard_bounce" if body.event_type == "bounced" else "complaint"
        exists = (
            await db.execute(
                select(CustomerEmailSuppression).where(func.lower(CustomerEmailSuppression.email) == clean_email)
            )
        ).scalar_one_or_none()
        if exists is None:
            u = (await db.execute(select(User).where(func.lower(User.email) == clean_email))).scalar_one_or_none()
            db.add(
                CustomerEmailSuppression(
                    email=clean_email,
                    user_id=u.id if u else None,
                    reason=reason,
                    source="provider_webhook",
                )
            )

    await db.commit()
    return {"ok": True, "event_type": body.event_type}
