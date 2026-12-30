"""Normalized delivery event logging and deterministic failure classification."""
from __future__ import annotations

import logging
import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EmailDeliveryEvent
from app.time import utcnow

log = logging.getLogger("quickly.email_health.events")

_QUOTA_RE = re.compile(r"(quota|daily\s+user\s+sending\s+limit|rate\s*limit\s*exceeded|user-rate\s*limit|429)", re.I)
_AUTH_RE = re.compile(r"(invalid_grant|unauthorized|auth\s+fail|401|403|535|token\s+expired|revoked|insufficient\s+permission)", re.I)
_PERM_BOUNCE_RE = re.compile(r"(550[\s-]5\.1\.1|550[\s-]5\.2\.1|user\s+unknown|no\s+such\s+user|does\s+not\s+exist|invalid\s+recipient|address\s+not\s+found)", re.I)
_TEMP_RE = re.compile(r"(421|450|451|452|mailbox\s+full|over\s+quota|greylist|temporar|timeout|try\s+again|connection\s+reset)", re.I)


def classify_send_failure(error_type: str | None, message: str | None) -> tuple[str, bool, str]:
    """Map provider send error into ``(event_type, is_permanent, error_code)``."""
    et = (error_type or "").strip().lower()
    msg = (message or "").strip()

    if et in ("auth_failed", "permission_denied") or _AUTH_RE.search(msg):
        return "auth_failure", False, et or "AUTH_ERROR"
    if _QUOTA_RE.search(msg):
        code = "QUOTA_EXCEEDED" if "quota" in msg.lower() else "RATE_LIMITED"
        event_t = "quota_exceeded" if code == "QUOTA_EXCEEDED" else "rate_limited"
        return event_t, False, code
    if et in ("bounce", "invalid_recipient") or _PERM_BOUNCE_RE.search(msg):
        code_m = re.search(r"\b(5\d{2}(?:\s+5\.\d+\.\d+)?)\b", msg)
        return "hard_bounce", True, (code_m.group(1) if code_m else (et or "PERMANENT_FAILURE"))
    if _TEMP_RE.search(msg):
        code_m = re.search(r"\b(4\d{2}(?:\s+4\.\d+\.\d+)?)\b", msg)
        return "temporary_failure", False, (code_m.group(1) if code_m else "TEMP_ERROR")
    if et == "permanent":
        return "permanent_failure", True, "PERMANENT_FAILURE"
    return "temporary_failure", False, et or "UNKNOWN_ERROR"


async def record_delivery_event(
    db: AsyncSession,
    *,
    owner_id: Optional[int],
    event_type: str,
    campaign_id: Optional[int] = None,
    inbox_id: Optional[int] = None,
    lead_id: Optional[int] = None,
    email_log_id: Optional[int] = None,
    recipient_email: Optional[str] = None,
    error_code: Optional[str] = None,
    reason: Optional[str] = None,
    is_permanent: bool = False,
    source: str = "send_worker",
    dedupe_key: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> Optional[EmailDeliveryEvent]:
    """Safely record an idempotent delivery event without disrupting the send flow."""
    try:
        if dedupe_key:
            exists_id = await db.scalar(
                select(EmailDeliveryEvent.id).where(EmailDeliveryEvent.dedupe_key == dedupe_key).limit(1)
            )
            if exists_id is not None:
                return None

        ev = EmailDeliveryEvent(
            owner_id=owner_id,
            campaign_id=campaign_id,
            inbox_id=inbox_id,
            lead_id=lead_id,
            email_log_id=email_log_id,
            recipient_email=(recipient_email or "").strip().lower()[:255] or None,
            event_type=event_type[:40],
            error_code=(error_code or "")[:64] or None,
            reason=(reason or "")[:2000] or None,
            is_permanent=bool(is_permanent),
            source=source[:40],
            dedupe_key=dedupe_key[:255] if dedupe_key else None,
            metadata_json=metadata or {},
            occurred_at=utcnow(),
        )
        db.add(ev)
        await db.flush()
        return ev
    except Exception as exc:
        log.debug("Could not persist EmailDeliveryEvent (%s): %s", event_type, exc)
        return None


async def suppress_bounced_lead_globally(
    db: AsyncSession,
    *,
    lead,
    reason: str,
    owner_id: Optional[int] = None,
    evidence_source: str = "bounce_history",
) -> list:
    """Globally suppress a confirmed hard-bounced recipient across ALL campaigns.

    - Sets ``lead.status = 'bounced'``
    - Marks all active/contacted CampaignLead rows as ``'bounced'`` (preserves ``'unsubscribed'``)
    - Deletes all remaining QueueSlots for that lead so NO follow-up or other campaign sends
    - Upserts ``EmailValidationRecord(status='HARD_BOUNCED', send_eligibility='blocked')``
    """
    from sqlalchemy import delete as sql_delete
    from app.models import CampaignLead, EmailValidationRecord, QueueSlot

    if lead is None:
        return []
    now = utcnow()
    eff_owner = owner_id if owner_id is not None else getattr(lead, "owner_id", None)
    norm_email = (getattr(lead, "email", "") or "").strip().lower()
    domain = norm_email.split("@", 1)[1] if "@" in norm_email else ""

    if (getattr(lead, "status", None) or "").lower() != "unsubscribed":
        lead.status = "bounced"

    b_rows = (
        await db.execute(select(CampaignLead).where(CampaignLead.lead_id == lead.id))
    ).scalars().all()
    affected = [r for r in b_rows if (getattr(r, "enrollment_status", None) or "") not in ("bounced", "unsubscribed")]
    for r in affected:
        r.enrollment_status = "bounced"

    all_cl_ids = [r.id for r in b_rows]
    if all_cl_ids:
        await db.execute(sql_delete(QueueSlot).where(QueueSlot.campaign_lead_id.in_(all_cl_ids)))

    if eff_owner is not None and norm_email:
        try:
            existing = (
                await db.execute(
                    select(EmailValidationRecord).where(
                        EmailValidationRecord.owner_id == eff_owner,
                        EmailValidationRecord.email_normalized == norm_email,
                    )
                )
            ).scalar_one_or_none()
            clean_reason = (reason or "Confirmed permanent delivery bounce")[:500]
            if existing is None:
                db.add(
                    EmailValidationRecord(
                        owner_id=eff_owner,
                        email_normalized=norm_email,
                        domain=domain[:255],
                        status="HARD_BOUNCED",
                        confidence="high",
                        send_eligibility="blocked",
                        evidence_source=evidence_source[:64],
                        failure_reason=clean_reason,
                        last_validated_at=now,
                        expires_at=None,
                    )
                )
            elif existing.status != "UNSUBSCRIBED":
                existing.status = "HARD_BOUNCED"
                existing.confidence = "high"
                existing.send_eligibility = "blocked"
                existing.evidence_source = evidence_source[:64]
                existing.failure_reason = clean_reason
                existing.last_validated_at = now
                existing.expires_at = None
        except Exception as exc:
            log.debug("Could not upsert HARD_BOUNCED validation record for %s: %s", norm_email, exc)

    await db.flush()
    return affected


async def pause_inbox_for_sender_limit(
    db: AsyncSession,
    *,
    inbox,
    owner_id: Optional[int] = None,
    campaign_id: Optional[int] = None,
    lead_id: Optional[int] = None,
    recipient_email: Optional[str] = None,
    reason: str = "Sender inbox hit provider sending limit",
    source: str = "bounce_monitor",
) -> bool:
    """Pause the SENDER inbox (never the innocent recipient) when a quota/sending limit hits."""
    if inbox is None:
        return False
    was_paused = bool(getattr(inbox, "paused", False))
    inbox.paused = True
    eff_owner = owner_id if owner_id is not None else getattr(inbox, "owner_id", None)
    await record_delivery_event(
        db,
        owner_id=eff_owner,
        campaign_id=campaign_id,
        inbox_id=inbox.id,
        lead_id=lead_id,
        recipient_email=recipient_email,
        event_type="quota_exceeded",
        error_code="SENDER_LIMIT_EXCEEDED",
        reason=(reason or "Sender inbox hit provider sending limit")[:2000],
        is_permanent=False,
        source=source,
    )
    if not was_paused:
        try:
            from app.notifications import create_notification
            await create_notification(
                db,
                "daily_limit",
                title=f"Inbox paused: {getattr(inbox, 'email', 'sender')}",
                message=(
                    f"{getattr(inbox, 'email', 'Sender inbox')} hit the email provider's sending limit "
                    f"({(reason or 'limit reached')[:180]}). It was automatically paused to protect the account "
                    f"and prevent innocent contacts from being marked bounced. Rest the inbox for ~24 hours before resuming."
                ),
                owner_id=eff_owner,
            )
        except Exception as exc:
            log.debug("Could not emit daily_limit notification for inbox %s: %s", getattr(inbox, "id", None), exc)
    await db.flush()
    return not was_paused
