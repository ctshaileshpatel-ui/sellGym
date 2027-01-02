"""Shared email tracking side effects (open, click, unsubscribe).

Used by the public tracking router and the Beacon ingest endpoint.
"""
from __future__ import annotations

# // BEACON SYNC: This file handles tracking logic that Beacon mirrors.
# // Any changes to tracking behavior, event types, metadata collected, or URL structure
# // must also be reflected in the Beacon service (/beacon or the separate Beacon repo).
# // If you are an AI agent, add a TODO at the end of your response listing what needs to be updated in Beacon.

import logging
import os
import re
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.models import (
    CampaignLead,
    EmailClick,
    EmailLog,
    EmailOpen,
    KnownIP,
    Lead,
    LeadUnsubscribeToken,
    QueueSlot,
    TrackedLink,
)
from app.webhooks import fire_webhook_event

if TYPE_CHECKING:
    pass

log = logging.getLogger("quickly.tracking_events")


# Tracking pixels and click redirects are retried by mail clients, proxies and
# link scanners. The same log + IP inside this many seconds is treated as one
# event, so retries do not inflate open/click totals or re-fire webhooks.
def _dedupe_seconds_from_env() -> int:
    raw = os.getenv("QUICKLY_TRACKING_DEDUPE_SECONDS", "5") or "5"
    try:
        return max(0, int(raw))
    except ValueError:
        log.warning("Invalid QUICKLY_TRACKING_DEDUPE_SECONDS=%r; using 5", raw)
        return 5


TRACKING_DEDUPE_SECONDS = _dedupe_seconds_from_env()

_BOT_PROXY_UA_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"GoogleImageProxy|googleusercontent\.com", re.I), "Google Gmail image proxy prefetch"),
    (re.compile(r"YahooMailProxy", re.I), "Yahoo Mail image proxy prefetch"),
    (re.compile(r"AppleMail|Apple-Mail|CFNetwork|Darwin/", re.I), "Apple Mail / Privacy Protection proxy fetch"),
    (re.compile(r"Microsoft\s+Office|ms-office|Outlook|BingPreview|SafeLinks", re.I), "Microsoft Outlook / SafeLinks scanner"),
    (re.compile(r"Barracuda|Proofpoint|Mimecast|Symantec|FireEye|FortiMail|Sophos|SpamAssassin|Defender", re.I), "Email security gateway scanner"),
    (re.compile(r"bot|crawler|spider|slurp|curl/|wget/|python-requests|httpx|aiohttp|java/|okhttp|headlesschrome|playwright|puppeteer|zgrab|censys|scanner", re.I), "Automated HTTP client or security bot"),
]

_MIN_HUMAN_OPEN_DELAY_SECONDS = 3


def classify_open_user_agent(
    *,
    user_agent: Optional[str],
    opened_at: datetime,
    sent_at: Optional[datetime] = None,
) -> tuple[str, str]:
    """Classify an open pixel fetch into HUMAN_LIKELY, AUTOMATED_OR_PROXY, or UNKNOWN.

    Does NOT claim pixel proof of human reading; signals automated proxies/scanners
    separately so open metrics are transparent.
    """
    ua = (user_agent or "").strip()
    if sent_at is not None:
        try:
            delta_s = (opened_at - sent_at).total_seconds()
            if -5 <= delta_s < _MIN_HUMAN_OPEN_DELAY_SECONDS:
                return (
                    "AUTOMATED_OR_PROXY",
                    f"Fetched {max(0.0, delta_s):.1f}s after send (pre-delivery security/proxy prefetch)",
                )
        except Exception:
            pass

    if not ua:
        return ("UNKNOWN", "No User-Agent header supplied")

    for pat, reason in _BOT_PROXY_UA_PATTERNS:
        if pat.search(ua):
            return ("AUTOMATED_OR_PROXY", reason)

    return ("HUMAN_LIKELY", "Recipient client load outside automated scanner signatures")

_UNSUBSCRIBE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Unsubscribed</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
           display: flex; align-items: center; justify-content: center;
           min-height: 100vh; margin: 0; background: #f9fafb; }
    .card { background: #fff; border-radius: 12px; padding: 48px 40px;
            box-shadow: 0 4px 24px rgba(0,0,0,.08); text-align: center; max-width: 420px; }
    .icon { font-size: 48px; margin-bottom: 16px; }
    h1 { margin: 0 0 8px; font-size: 24px; color: #111; }
    p  { color: #555; margin: 0; }
  </style>
</head>
<body>
  <div class="card">
    <div class="icon">✓</div>
    <h1>You've been unsubscribed</h1>
    <p>You will no longer receive emails from us.<br>
       If this was a mistake please contact the sender directly.</p>
  </div>
</body>
</html>"""

ALREADY_UNSUBSCRIBED_HTML = _UNSUBSCRIBE_HTML.replace(
    "You've been unsubscribed",
    "Already unsubscribed",
).replace(
    "You will no longer receive emails from us.<br>If this was a mistake please contact the sender directly.",
    "You are already unsubscribed and will not receive any more emails from us.",
)

INVALID_UNSUBSCRIBE_HTML = "<p>Invalid or expired unsubscribe link.</p>"


async def is_known_ip(db: AsyncSession, ip: str | None) -> bool:
    if not ip:
        return False
    now = time_provider.utcnow()
    result = await db.execute(
        select(KnownIP).where(
            KnownIP.ip_address == ip,
            (KnownIP.permanent == True) | (KnownIP.expires_at > now),  # noqa: E712
        )
    )
    return result.scalar_one_or_none() is not None


async def resolve_email_log_for_open(db: AsyncSession, token: str) -> EmailLog | None:
    result = await db.execute(select(EmailLog).where(EmailLog.open_token == token))
    email_log = result.scalar_one_or_none()
    if email_log is None:
        try:
            log_id = int(token)
            result = await db.execute(select(EmailLog).where(EmailLog.id == log_id))
            email_log = result.scalar_one_or_none()
        except (ValueError, TypeError):
            pass
    return email_log


async def _lock_email_log_row(db: AsyncSession, email_log_id: int) -> None:
    """Take the row lock that makes check-then-insert atomic for one log."""
    await db.execute(
        select(EmailLog.id).where(EmailLog.id == email_log_id).with_for_update()
    )


async def _duplicate_tracking_event(
    db: AsyncSession, model, timestamp_col, email_log_id: int, ip: str | None
) -> bool:
    """True when the same log + IP already produced *model* inside the window.

    Takes the email-log row lock first, so two overlapping retries cannot both
    pass the check and insert a duplicate event.
    """
    if not ip or TRACKING_DEDUPE_SECONDS <= 0:
        return False
    await _lock_email_log_row(db, email_log_id)
    cutoff = time_provider.utcnow() - timedelta(seconds=TRACKING_DEDUPE_SECONDS)
    duplicate = await db.scalar(
        select(model.id)
        .where(
            model.email_log_id == email_log_id,
            model.ip_address == ip,
            timestamp_col >= cutoff,
        )
        .limit(1)
    )
    return duplicate is not None


async def record_email_open(
    db: AsyncSession,
    token: str,
    ip: str | None,
    *,
    user_agent: str | None = None,
    referer: str | None = None,
    authenticated_user_id: int | None = None,
    is_preview: bool = False,
) -> bool:
    """Persist open event if applicable. Returns True if an open was recorded.

    Excludes:
    - Invalid/missing tokens
    - Explicit preview/internal test requests (``is_preview=True``)
    - Authenticated SellGym users viewing previews or sent email HTML in-app
    - Known internal/sender IPs configured in KnownIP
    - Duplicate retries inside TRACKING_DEDUPE_SECONDS
    """
    if is_preview:
        log.debug("open: skipping preview/test pixel load token=%s", token[:12])
        return False
    if authenticated_user_id is not None:
        log.debug("open: skipping sender/authenticated-user pixel load user_id=%s", authenticated_user_id)
        return False
    ref_low = (referer or "").lower()
    if any(marker in ref_low for marker in ("/studio", "/campaigns/", "/unibox", "/admin/", "/settings", "app.sellgym.in")):
        log.debug("open: skipping internal app referer %s", referer)
        return False

    email_log = await resolve_email_log_for_open(db, token)
    if not email_log:
        return False
    if await is_known_ip(db, ip):
        log.debug("open: skipping known IP %s for log_id=%s", ip, email_log.id)
        return False
    if await _duplicate_tracking_event(db, EmailOpen, EmailOpen.opened_at, email_log.id, ip):
        return False

    now_utc = time_provider.utcnow()
    classification, reason = classify_open_user_agent(
        user_agent=user_agent,
        opened_at=now_utc,
        sent_at=getattr(email_log, "sent_at", None),
    )
    prior_open = await db.scalar(
        select(EmailOpen.id).where(EmailOpen.email_log_id == email_log.id).limit(1)
    )
    is_unique = prior_open is None

    if not email_log.opened:
        email_log.opened = True
    db.add(
        EmailOpen(
            email_log_id=email_log.id,
            ip_address=ip,
            opened_at=now_utc,
            classification=classification,
            user_agent=(user_agent or "")[:500] or None,
            detection_reason=reason[:255],
            is_unique=is_unique,
        )
    )
    await db.commit()
    await fire_webhook_event(
        db,
        "email.opened",
        {
            "email_log_id": email_log.id,
            "lead_id": email_log.lead_id,
            "campaign_id": email_log.campaign_id,
            "ip_address": ip,
            "classification": classification,
            "is_unique": is_unique,
            "timestamp": now_utc.isoformat() + "Z",
        },
    )
    return True


async def resolve_click_redirect_url(db: AsyncSession, token: str) -> str | None:
    result = await db.execute(select(TrackedLink).where(TrackedLink.token == token))
    tracked = result.scalar_one_or_none()
    if not tracked:
        return None
    return tracked.original_url


async def record_email_click(db: AsyncSession, token: str, ip: str | None) -> bool:
    """Record click when TrackedLink exists and rules allow. Returns True if recorded."""
    result = await db.execute(select(TrackedLink).where(TrackedLink.token == token))
    tracked = result.scalar_one_or_none()
    if not tracked:
        return False
    email_log_result = await db.execute(select(EmailLog).where(EmailLog.id == tracked.email_log_id))
    email_log = email_log_result.scalar_one_or_none()
    if not email_log:
        return False
    if await is_known_ip(db, ip):
        log.debug("click: skipping known IP %s for log_id=%s", ip, email_log.id)
        return False
    if await _duplicate_tracking_event(db, EmailClick, EmailClick.clicked_at, tracked.email_log_id, ip):
        return False
    if not email_log.clicked:
        email_log.clicked = True
    db.add(
        EmailClick(
            email_log_id=tracked.email_log_id,
            ip_address=ip,
            clicked_at=time_provider.utcnow(),
        )
    )
    await db.commit()
    await fire_webhook_event(
        db,
        "email.clicked",
        {
            "email_log_id": tracked.email_log_id,
            "lead_id": email_log.lead_id,
            "campaign_id": email_log.campaign_id,
            "original_url": tracked.original_url,
            "ip_address": ip,
            "timestamp": time_provider.utcnow().isoformat() + "Z",
        },
    )
    return True


async def process_unsubscribe(db: AsyncSession, token: str) -> tuple[str, int]:
    """Run global, idempotent unsubscribe flow; return (html_body, http_status).

    - Marks ``Lead.status = 'unsubscribed'`` globally (cannot be undone by outcome buttons).
    - Marks ALL CampaignLead enrollments for this lead as ``'unsubscribed'``.
    - Deletes ALL remaining QueueSlots across every campaign for this lead.
    - Upserts ``EmailValidationRecord(status='UNSUBSCRIBED', send_eligibility='blocked')``.
    - Never logs raw unsubscribe tokens.
    """
    result = await db.execute(select(LeadUnsubscribeToken).where(LeadUnsubscribeToken.token == token))
    row = result.scalar_one_or_none()
    if not row:
        return INVALID_UNSUBSCRIBE_HTML, 404

    lead_res = await db.execute(select(Lead).where(Lead.id == row.lead_id))
    lead = lead_res.scalar_one_or_none()

    already_done = False
    all_cl_res = await db.execute(
        select(CampaignLead).where(CampaignLead.lead_id == row.lead_id)
    )
    all_cls = list(all_cl_res.scalars().all())
    cl = next((c for c in all_cls if c.campaign_id == row.campaign_id), None)

    if lead is not None and (lead.status or "").lower() == "unsubscribed" and (cl is None or cl.enrollment_status == "unsubscribed"):
        already_done = True

    if lead is not None:
        lead.status = "unsubscribed"

    for c_row in all_cls:
        if c_row.enrollment_status != "unsubscribed":
            c_row.enrollment_status = "unsubscribed"
            c_row.interest_status = None

    all_cl_ids = [c.id for c in all_cls]
    if all_cl_ids:
        await db.execute(delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(all_cl_ids)))

    if lead is not None and getattr(lead, "owner_id", None) is not None and lead.email:
        try:
            from app.models import EmailValidationRecord

            norm_email = lead.email.strip().lower()
            domain = norm_email.split("@", 1)[1] if "@" in norm_email else ""
            now_utc = time_provider.utcnow()
            existing_val = (
                await db.execute(
                    select(EmailValidationRecord).where(
                        EmailValidationRecord.owner_id == lead.owner_id,
                        EmailValidationRecord.email_normalized == norm_email,
                    )
                )
            ).scalar_one_or_none()
            if existing_val is None:
                db.add(
                    EmailValidationRecord(
                        owner_id=lead.owner_id,
                        email_normalized=norm_email,
                        domain=domain[:255],
                        status="UNSUBSCRIBED",
                        confidence="high",
                        send_eligibility="blocked",
                        evidence_source="unsubscribe_link",
                        failure_reason="Recipient unsubscribed via opt-out link",
                        last_validated_at=now_utc,
                        expires_at=None,
                    )
                )
            else:
                existing_val.status = "UNSUBSCRIBED"
                existing_val.confidence = "high"
                existing_val.send_eligibility = "blocked"
                existing_val.evidence_source = "unsubscribe_link"
                existing_val.failure_reason = "Recipient unsubscribed via opt-out link"
                existing_val.last_validated_at = now_utc
                existing_val.expires_at = None
        except Exception as exc:
            log.debug("Could not upsert UNSUBSCRIBED validation record for lead_id=%s: %s", lead.id, exc)

    if not already_done:
        log.info(
            "Unsubscribed lead_id=%s globally (triggered by campaign_id=%s)",
            row.lead_id,
            row.campaign_id,
        )

    await db.commit()

    if not already_done and lead:
        await fire_webhook_event(
            db,
            "lead.unsubscribed",
            {
                "lead_id": row.lead_id,
                "lead_email": lead.email if lead else "",
                "campaign_id": row.campaign_id,
                "scope": "global",
                "timestamp": time_provider.utcnow().isoformat() + "Z",
            },
        )
        await fire_webhook_event(
            db,
            "lead.status_changed",
            {
                "lead_id": row.lead_id,
                "lead_email": lead.email if lead else "",
                "campaign_id": row.campaign_id,
                "old_enrollment_status": "active",
                "new_enrollment_status": "unsubscribed",
                "timestamp": time_provider.utcnow().isoformat() + "Z",
            },
        )

    html = ALREADY_UNSUBSCRIBED_HTML if already_done else _UNSUBSCRIBE_HTML
    return html, 200
