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
