"""Prompt 4: Per-tenant HMAC-signed Inbound Event Triggers.

Supported events: ``invoice.overdue`` | ``payment.succeeded``
Feature flag: ``EVENT_TRIGGERS_ENABLED`` (defaults to ``False``).
Security:
- Per-tenant secret stored encrypted at rest (``TenantWebhookSecret``).
- HMAC-SHA256 verified over ``f"{timestamp}.{raw_body}"``.
- 300s timestamp replay window.
- Unique ``(owner_id, event_id)`` idempotency.
- Out-of-order safety: once ``payment.succeeded`` is recorded for an
  ``invoice_ref``, a late ``invoice.overdue`` event NEVER re-enters reminders.
- ``invoice.overdue`` creates a DRAFT owner approval task (never auto-sends!).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import desc, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models import (
    CampaignLead,
    InboundTriggerEvent,
    Lead,
    OwnerFollowUpTask,
    QueueSlot,
    TenantWebhookSecret,
    User,
)
from app.rate_limit import limiter
from app.time import utcnow

public_router = APIRouter(prefix="/api/triggers", tags=["event-triggers-public"])
router = APIRouter(prefix="/api/triggers", tags=["event-triggers"])

REPLAY_WINDOW_SECONDS = 300


def is_event_triggers_enabled() -> bool:
    raw = (os.getenv("EVENT_TRIGGERS_ENABLED") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


class InboundTriggerPayload(BaseModel):
    event_id: str = Field(..., min_length=3, max_length=128)
    event_type: Literal["invoice.overdue", "payment.succeeded"]
    invoice_ref: str = Field(..., min_length=1, max_length=128)
    contact_email: str = Field(..., min_length=3, max_length=255)
    campaign_id: Optional[int] = Field(default=None, ge=1)
    amount_display: Optional[str] = Field(default=None, max_length=64)
    due_date: Optional[str] = Field(default=None, max_length=10)


def compute_trigger_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    msg = f"{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@router.get("/config")
async def get_trigger_config(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(select(TenantWebhookSecret).where(TenantWebhookSecret.owner_id == user.id))
    ).scalar_one_or_none()
    logs = (
        await db.execute(
            select(InboundTriggerEvent)
            .where(InboundTriggerEvent.owner_id == user.id)
            .order_by(desc(InboundTriggerEvent.received_at))
            .limit(50)
        )
    ).scalars().all()
    return {
        "enabled": is_event_triggers_enabled(),
        "has_secret": row is not None,
        "secret_prefix": row.secret_prefix if row else None,
        "tenant_id": user.id,
        "endpoint": "/api/triggers/inbound",
        "headers": ["X-SellGym-Tenant", "X-SellGym-Timestamp", "X-SellGym-Signature"],
        "events": [
            {
                "id": e.id,
                "event_id": e.event_id,
                "event_type": e.event_type,
                "invoice_ref": e.invoice_ref,
                "status": e.status,
                "reason": e.reason,
                "received_at": e.received_at.isoformat() + "Z" if e.received_at else None,
            }
            for e in logs
        ],
    }


@router.post("/secret/rotate")
async def rotate_trigger_secret(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Create or rotate this tenant's HMAC signing secret (shown ONCE)."""
    raw_secret = f"whsec_{secrets.token_urlsafe(32)}"
    prefix = raw_secret[:12]
    row = (
        await db.execute(select(TenantWebhookSecret).where(TenantWebhookSecret.owner_id == user.id))
    ).scalar_one_or_none()
    now = utcnow()
    if row is None:
        row = TenantWebhookSecret(owner_id=user.id, secret_enc=raw_secret, secret_prefix=prefix, created_at=now)
        db.add(row)
    else:
        row.secret_enc = raw_secret
        row.secret_prefix = prefix
        row.rotated_at = now
    await db.commit()
    return {
        "ok": True,
        "tenant_id": user.id,
        "secret": raw_secret,
        "secret_prefix": prefix,
        "note": "Copy this secret now — it will not be shown again.",
    }


@public_router.post("/inbound")
@limiter.limit("60/minute")
async def receive_inbound_trigger(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not is_event_triggers_enabled():
        raise HTTPException(503, "Inbound event triggers are currently disabled.")

    tenant_hdr = (request.headers.get("x-sellgym-tenant") or "").strip()
    ts_hdr = (request.headers.get("x-sellgym-timestamp") or "").strip()
    sig_hdr = (request.headers.get("x-sellgym-signature") or "").strip()

    if not tenant_hdr.isdigit() or not ts_hdr.isdigit() or not sig_hdr:
        raise HTTPException(400, "Missing required webhook headers")

    owner_id = int(tenant_hdr)
    ts_int = int(ts_hdr)
    now_ts = int(utcnow().timestamp())
    if abs(now_ts - ts_int) > REPLAY_WINDOW_SECONDS:
        raise HTTPException(400, "Webhook timestamp outside replay window")

    raw_body = await request.body()
    secret_row = (
        await db.execute(select(TenantWebhookSecret).where(TenantWebhookSecret.owner_id == owner_id))
    ).scalar_one_or_none()
    if secret_row is None or not secret_row.secret_enc:
        raise HTTPException(401, "Invalid webhook credentials")

    expected = compute_trigger_signature(secret_row.secret_enc, ts_hdr, raw_body)
    if not hmac.compare_digest(expected, sig_hdr):
        raise HTTPException(401, "Invalid webhook signature")

    try:
        payload = InboundTriggerPayload.model_validate(json.loads(raw_body.decode("utf-8")))
    except (ValidationError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(422, f"Invalid payload schema: {str(exc)[:200]}")

    # Idempotency check
    dup = (
        await db.execute(
            select(InboundTriggerEvent.id).where(
                InboundTriggerEvent.owner_id == owner_id,
                InboundTriggerEvent.event_id == payload.event_id,
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        return {"ok": True, "duplicate": True, "event_id": payload.event_id}

    norm_email = payload.contact_email.strip().lower()
    lead = (
        await db.execute(
            select(Lead).where(Lead.owner_id == owner_id, Lead.email == norm_email).limit(1)
        )
    ).scalar_one_or_none()
    inv_ref = payload.invoice_ref.strip()
    now = utcnow()

    if payload.event_type == "payment.succeeded":
        # Stop ONLY this invoice's open draft tasks / campaign slots (when scoped)
        open_tasks = (
            await db.execute(
                select(OwnerFollowUpTask).where(
                    OwnerFollowUpTask.owner_id == owner_id,
                    OwnerFollowUpTask.invoice_ref == inv_ref,
                    OwnerFollowUpTask.status.in_(("draft", "open")),
                )
            )
        ).scalars().all()
        for t in open_tasks:
            t.status = "completed"
            t.completed_at = now

        if lead is not None and payload.campaign_id is not None:
            cl_ids = [
                r[0]
                for r in (
                    await db.execute(
                        select(CampaignLead.id).where(
                            CampaignLead.lead_id == lead.id,
                            CampaignLead.campaign_id == payload.campaign_id,
                        )
                    )
                ).all()
            ]
            if cl_ids:
                await db.execute(delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids)))

        db.add(
            InboundTriggerEvent(
                owner_id=owner_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                invoice_ref=inv_ref,
                contact_email=norm_email,
                campaign_id=payload.campaign_id,
                lead_id=lead.id if lead else None,
                status="processed",
                reason="Invoice marked paid; scoped follow-up reminders stopped.",
                received_at=now,
            )
        )
        await db.commit()
        return {"ok": True, "status": "processed", "invoice_ref": inv_ref}

    # invoice.overdue — check out-of-order safety first!
    already_paid = (
        await db.execute(
            select(InboundTriggerEvent.id).where(
                InboundTriggerEvent.owner_id == owner_id,
                InboundTriggerEvent.invoice_ref == inv_ref,
                InboundTriggerEvent.event_type == "payment.succeeded",
            )
        )
    ).scalar_one_or_none()
    if already_paid is not None:
        db.add(
            InboundTriggerEvent(
                owner_id=owner_id,
                event_id=payload.event_id,
                event_type=payload.event_type,
                invoice_ref=inv_ref,
                contact_email=norm_email,
                campaign_id=payload.campaign_id,
                lead_id=lead.id if lead else None,
                status="ignored_already_paid",
                reason="Ignored out-of-order invoice.overdue because payment.succeeded was already recorded.",
                received_at=now,
            )
        )
        await db.commit()
        return {"ok": True, "status": "ignored_already_paid", "invoice_ref": inv_ref}

    # Never auto-send: create a DRAFT owner approval task (when lead exists & not unsubscribed)
    if lead is not None and (lead.status or "").lower() == "unsubscribed":
        status_out = "ignored_unsubscribed"
        reason_out = "Contact is globally unsubscribed — no reminder draft created."
    elif lead is None:
        status_out = "logged_no_matching_lead"
        reason_out = "No matching contact in this tenant workspace; logged for review."
    else:
        db.add(
            OwnerFollowUpTask(
                owner_id=owner_id,
                lead_id=lead.id,
                campaign_id=payload.campaign_id,
                task_type="draft_enrolment",
                status="draft",
                title=f"Approve overdue reminder ({inv_ref})",
                details=f"Triggered by invoice.overdue webhook{f' · {payload.amount_display}' if payload.amount_display else ''}. Requires explicit approval before sending.",
                due_date=payload.due_date,
                invoice_ref=inv_ref,
            )
        )
        status_out = "processed"
        reason_out = "Created DRAFT enrolment task requiring owner approval."

    db.add(
        InboundTriggerEvent(
            owner_id=owner_id,
            event_id=payload.event_id,
            event_type=payload.event_type,
            invoice_ref=inv_ref,
            contact_email=norm_email,
            campaign_id=payload.campaign_id,
            lead_id=lead.id if lead else None,
            status=status_out,
            reason=reason_out,
            received_at=now,
        )
    )
    await db.commit()
    return {"ok": True, "status": status_out, "invoice_ref": inv_ref}
