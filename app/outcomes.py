"""Prompt 2: One-Click Outcome Buttons service (scanner-safe, hash-only tokens).

Feature flag: ``OUTCOME_BUTTONS_ENABLED`` (defaults to ``False``).
Security guarantees:
- Raw tokens are NEVER stored in the DB (SHA-256 hash only).
- GET renders a confirmation page and mutates NOTHING (scanner-safe).
- POST records the answer idempotently (double-POST = 1 event).
- Unsubscribe ALWAYS wins and cannot be undone by any outcome button.
- Reported paid is NEVER counted as verified revenue until owner confirms.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import html as _html
import os
import secrets
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import delete, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Campaign,
    CampaignLead,
    Lead,
    OutcomeEvent,
    OutcomeToken,
    OwnerFollowUpTask,
    QueueSlot,
)
from app.time import utcnow

OUTCOME_SETS: dict[str, list[dict[str, str]]] = {
    "payment": [
        {"key": "reported_paid", "label": "I've Paid (Report Payment)", "tone": "emerald"},
        {"key": "pay_next_week", "label": "Pay Next Week", "tone": "amber"},
        {"key": "resend_invoice", "label": "Resend Invoice", "tone": "slate"},
    ],
    "proposal": [
        {"key": "approve", "label": "Approve & Proceed", "tone": "emerald"},
        {"key": "ask_question", "label": "Ask a Question", "tone": "sky"},
        {"key": "check_back_90d", "label": "Check Back in 90 Days", "tone": "amber"},
    ],
    "sales": [
        {"key": "interested", "label": "Interested", "tone": "emerald"},
        {"key": "not_priority", "label": "Not a Priority", "tone": "slate"},
        {"key": "wrong_person", "label": "Wrong Person", "tone": "rose"},
    ],
}

ACTION_META: dict[str, tuple[str, str]] = {
    item["key"]: (set_name, item["label"])
    for set_name, items in OUTCOME_SETS.items()
    for item in items
}

DEFAULT_TOKEN_TTL_DAYS = 45


def is_outcome_buttons_enabled() -> bool:
    raw = (os.getenv("OUTCOME_BUTTONS_ENABLED") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _signing_secret() -> bytes:
    raw = (os.getenv("OUTCOME_TOKEN_SECRET") or os.getenv("JWT_SECRET") or os.getenv("SECRET_KEY") or "sellgym-outcome-dev-key").strip()
    return raw.encode("utf-8")


def hash_outcome_token(raw_token: str) -> str:
    """Compute keyed SHA-256 hash stored in DB (raw token never persisted)."""
    return hmac.new(_signing_secret(), (raw_token or "").strip().encode("utf-8"), hashlib.sha256).hexdigest()


async def create_outcome_tokens_for_send(
    db: AsyncSession,
    *,
    owner_id: int,
    lead_id: int,
    campaign_id: int,
    email_log_id: Optional[int],
    action_set: str,
    base_url: str,
    ttl_days: int = DEFAULT_TOKEN_TTL_DAYS,
) -> list[dict[str, str]]:
    """Create expiring hash-only tokens for every button in *action_set*."""
    items = OUTCOME_SETS.get((action_set or "").strip().lower())
    if not items:
        raise ValueError(f"Unknown outcome action_set '{action_set}'")

    now = utcnow()
    expires = now + dt.timedelta(days=max(1, min(180, int(ttl_days))))
    base = (base_url or "https://app.sellgym.in").rstrip("/")

    out: list[dict[str, str]] = []
    for item in items:
        raw_tok = secrets.token_urlsafe(28)
        tok_hash = hash_outcome_token(raw_tok)
        db.add(
            OutcomeToken(
                token_hash=tok_hash,
                owner_id=owner_id,
                lead_id=lead_id,
                campaign_id=campaign_id,
                email_log_id=email_log_id,
                action_set=action_set.lower(),
                action_key=item["key"],
                expires_at=expires,
            )
        )
        out.append({
            "action_key": item["key"],
            "label": item["label"],
            "tone": item["tone"],
            "url": f"{base}/a/{raw_tok}",
        })
    await db.flush()
    return out


def render_outcome_buttons_block(
    buttons: list[dict[str, str]],
    *,
    is_html: bool = True,
) -> str:
    """Render clean email-safe HTML buttons or plain-text links (never drops unsubscribe)."""
    if not buttons:
        return ""
    if not is_html:
        lines = ["Quick response (no login needed):"]
        for b in buttons:
            lines.append(f"- {b['label']}: {b['url']}")
        return "\n".join(lines)

    tone_bg = {
        "emerald": "#059669",
        "amber": "#D97706",
        "sky": "#0284C7",
        "rose": "#DC2626",
        "slate": "#334155",
    }
    cells = []
    for b in buttons:
        bg = tone_bg.get(b.get("tone", "slate"), "#334155")
        url = _html.escape(b["url"], quote=True)
        lbl = _html.escape(b["label"], quote=True)
        cells.append(
            f'<td style="padding:4px 6px 4px 0;">'
            f'<a href="{url}" style="display:inline-block;padding:9px 14px;border-radius:8px;'
            f'background-color:{bg};color:#ffffff;font-family:Arial,Helvetica,sans-serif;'
            f'font-size:12px;font-weight:700;text-decoration:none;white-space:nowrap;">{lbl}</a>'
            f'</td>'
        )
    return (
        '<table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin:18px 0 8px;">'
        '<tr><td style="font-family:Arial,Helvetica,sans-serif;font-size:11px;font-weight:700;'
        'color:#64748b;padding-bottom:6px;">QUICK 1-CLICK RESPONSE</td></tr>'
        f'<tr><td><table role="presentation" cellspacing="0" cellpadding="0" border="0"><tr>{"".join(cells)}</tr></table></td></tr>'
        '</table>'
    )


def _compute_future_date(days_ahead: int, tz_name: Optional[str]) -> str:
    try:
        tz = ZoneInfo(tz_name) if tz_name else dt.timezone.utc
    except Exception:
        tz = dt.timezone.utc
    return (dt.datetime.now(tz).date() + dt.timedelta(days=days_ahead)).isoformat()


async def confirm_outcome_token(
    db: AsyncSession,
    raw_token: str,
    *,
    now_utc: Optional[dt.datetime] = None,
) -> dict[str, Any]:
    """Atomically record outcome on explicit POST (idempotent + unsubscribe wins)."""
    now = now_utc or utcnow()
    tok_hash = hash_outcome_token(raw_token)

    tok_row = (
        await db.execute(select(OutcomeToken).where(OutcomeToken.token_hash == tok_hash))
    ).scalar_one_or_none()
    if tok_row is None:
        return {"ok": False, "status_code": 404, "code": "invalid_token", "message": "This link is invalid."}
    if tok_row.expires_at < now:
        return {"ok": False, "status_code": 410, "code": "expired_token", "message": "This link has expired."}

    lead = await db.get(Lead, tok_row.lead_id)
    if lead is None:
        return {"ok": False, "status_code": 404, "code": "invalid_token", "message": "This link is invalid."}

    # Unsubscribe ALWAYS wins and cannot be undone by any outcome button.
    cl = (
        await db.execute(
            select(CampaignLead).where(
                CampaignLead.lead_id == tok_row.lead_id,
                CampaignLead.campaign_id == tok_row.campaign_id,
            )
        )
    ).scalar_one_or_none()
    if (lead.status or "").lower() == "unsubscribed" or (cl is not None and (cl.enrollment_status or "").lower() == "unsubscribed"):
        return {
            "ok": False,
            "status_code": 409,
            "code": "unsubscribed_precedence",
            "message": "This contact is unsubscribed. No further action was taken.",
        }

    # Idempotency check: double POST returns the exact existing event
    existing = (
        await db.execute(select(OutcomeEvent).where(OutcomeEvent.token_hash == tok_hash))
    ).scalar_one_or_none()
    if existing is not None:
        return {
            "ok": True,
            "status_code": 200,
            "duplicate": True,
            "action_key": existing.action_key,
            "label": ACTION_META.get(existing.action_key, ("", existing.action_key))[1],
            "verification_state": existing.verification_state,
            "message": "Your response was already recorded.",
        }

    # Record immutable event
    sched_date: Optional[str] = None
    if tok_row.action_key == "pay_next_week":
        sched_date = _compute_future_date(7, getattr(lead, "timezone", None))
    elif tok_row.action_key == "check_back_90d":
        sched_date = _compute_future_date(90, getattr(lead, "timezone", None))

    ev = OutcomeEvent(
        token_hash=tok_hash,
        owner_id=tok_row.owner_id,
        lead_id=tok_row.lead_id,
        campaign_id=tok_row.campaign_id,
        email_log_id=tok_row.email_log_id,
        action_set=tok_row.action_set,
        action_key=tok_row.action_key,
        verification_state="reported",  # Reported paid NEVER counts as verified revenue!
        scheduled_draft_date=sched_date,
        created_at=now,
    )
    tok_row.used_at = now
    db.add(ev)

    # Atomically cancel pending follow-ups for this campaign enrollment (including queued jobs)
    all_cl_res = await db.execute(
        select(CampaignLead.id).where(
            CampaignLead.lead_id == tok_row.lead_id,
            CampaignLead.campaign_id == tok_row.campaign_id,
        )
    )
    cl_ids = [r[0] for r in all_cl_res.all()]
    if cl_ids:
        await db.execute(delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(cl_ids)))

    if cl is not None and (cl.enrollment_status or "").lower() != "unsubscribed":
        if tok_row.action_key == "wrong_person":
            cl.enrollment_status = "wrong_person"
        elif tok_row.action_key in ("reported_paid", "approve", "interested", "not_priority"):
            cl.enrollment_status = "replied"
            if tok_row.action_key == "interested":
                cl.interest_status = "interested"
            elif tok_row.action_key == "not_priority":
                cl.interest_status = "not_interested"
        elif tok_row.action_key in ("pay_next_week", "check_back_90d"):
            cl.sending_paused = True

    # Create owner draft/task (never auto-sends without approval!)
    if tok_row.action_key in ("pay_next_week", "check_back_90d"):
        db.add(
            OwnerFollowUpTask(
                owner_id=tok_row.owner_id,
                lead_id=tok_row.lead_id,
                campaign_id=tok_row.campaign_id,
                task_type="draft_followup",
                status="draft",
                title=(
                    "Draft payment follow-up (snoozed +7d)"
                    if tok_row.action_key == "pay_next_week"
                    else "Draft check-back follow-up (+90d)"
                ),
                details="Created automatically from recipient 1-click outcome. Review and approve before sending.",
                due_date=sched_date,
                timezone=getattr(lead, "timezone", None) or "UTC",
            )
        )
    elif tok_row.action_key == "resend_invoice":
        db.add(
            OwnerFollowUpTask(
                owner_id=tok_row.owner_id,
                lead_id=tok_row.lead_id,
                campaign_id=tok_row.campaign_id,
                task_type="resend_invoice",
                status="open",
                title="Resend invoice requested",
                details="Recipient clicked 'Resend Invoice'. Attach the current invoice file and send manually.",
            )
        )
    elif tok_row.action_key == "ask_question":
        db.add(
            OwnerFollowUpTask(
                owner_id=tok_row.owner_id,
                lead_id=tok_row.lead_id,
                campaign_id=tok_row.campaign_id,
                task_type="ask_question",
                status="open",
                title="Recipient has a question",
                details="Recipient clicked 'Ask a Question'. Follow up directly via Unibox.",
            )
        )

    await db.commit()
    return {
        "ok": True,
        "status_code": 200,
        "duplicate": False,
        "action_key": tok_row.action_key,
        "label": ACTION_META.get(tok_row.action_key, ("", tok_row.action_key))[1],
        "verification_state": "reported",
        "scheduled_draft_date": sched_date,
        "message": "Thank you — your response has been recorded.",
    }
