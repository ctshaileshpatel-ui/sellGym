"""Prompt 1: Per-Inbox Circuit Breaker (log-only by default, manual audit-logged resume).

Thresholds (configurable via env vars):
- Hard bounce rate >= 2.0% AND hard bounces >= 3 over the last 100 accepted sends
  (prevents tripping on tiny samples like 1 bounce in 10 sends = 10%!).
- OR >= 2 sender limit/reject errors within the last 60 minutes.

Honest blind spot disclosure (verified in Prompt 0 audit):
- With ``gmail.send``-only OAuth, sellGym CANNOT read asynchronous bounces or
  limit notices Google delivers exclusively into the sender's Gmail inbox.
- Only synchronous Gmail API errors + DSNs reaching ``r+<token>@reply.sellgym.in``
  (plus SMTP/IMAP/O365/legacy ``gmail.readonly`` sync) are observable.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
from typing import Any, Optional

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CircuitBreakerEvent, EmailDeliveryEvent, EmailLog, Inbox
from app.time import utcnow

log = logging.getLogger("quickly.email_health.circuit_breaker")


def is_circuit_breaker_enforced() -> bool:
    raw = (os.getenv("CIRCUIT_BREAKER_ENFORCE") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def breaker_thresholds() -> dict[str, Any]:
    def _num(name: str, default: float, cast=float):
        try:
            return cast((os.getenv(name) or str(default)).strip())
        except ValueError:
            return default

    return {
        "bounce_rate_pct": max(0.5, float(_num("CB_BOUNCE_RATE_PCT", 2.0, float))),
        "min_hard_bounces": max(1, int(_num("CB_MIN_HARD_BOUNCES", 3, int))),
        "sample_window": max(10, int(_num("CB_SAMPLE_WINDOW", 100, int))),
        "limit_errors_60m": max(1, int(_num("CB_LIMIT_ERRORS_60M", 2, int))),
        "limit_window_minutes": max(5, int(_num("CB_LIMIT_WINDOW_MINUTES", 60, int))),
    }


BLIND_SPOT_DISCLOSURE = (
    "Observable signals: synchronous Gmail API errors and DSNs sent to Reply-To "
    "(plus legacy gmail.readonly / SMTP / O365 sync). With gmail.send-only OAuth, "
    "asynchronous bounces arriving strictly inside the sender's Gmail inbox cannot be detected."
)


async def evaluate_inbox_circuit_breaker(
    db: AsyncSession,
    inbox: Inbox,
    *,
    now_utc: Optional[dt.datetime] = None,
    apply_action: bool = True,
) -> dict[str, Any]:
    """Evaluate circuit breaker for one inbox; respects log-only vs enforce flag."""
    now = now_utc or utcnow()
    cfg = breaker_thresholds()
    enforced = is_circuit_breaker_enforced()

    recent_sends = list(
        (
            await db.execute(
                select(EmailLog.id)
                .where(EmailLog.inbox_id == inbox.id)
                .order_by(desc(EmailLog.sent_at), desc(EmailLog.id))
                .limit(cfg["sample_window"])
            )
        ).scalars().all()
    )
    sample_size = len(recent_sends)
    hard_bounces = 0
    if recent_sends:
        hard_bounces = int(
            await db.scalar(
                select(func.count(EmailDeliveryEvent.id)).where(
                    EmailDeliveryEvent.inbox_id == inbox.id,
                    EmailDeliveryEvent.event_type == "hard_bounce",
                    EmailDeliveryEvent.is_permanent.is_(True),
                    EmailDeliveryEvent.occurred_at >= now - dt.timedelta(days=30),
                )
            )
            or 0
        )
    bounce_rate_pct = round((hard_bounces / sample_size) * 100.0, 2) if sample_size > 0 else 0.0

    limit_since = now - dt.timedelta(minutes=cfg["limit_window_minutes"])
    limit_errors = int(
        await db.scalar(
            select(func.count(EmailDeliveryEvent.id)).where(
                EmailDeliveryEvent.inbox_id == inbox.id,
                EmailDeliveryEvent.event_type.in_(("quota_exceeded", "rate_limited")),
                EmailDeliveryEvent.error_code.in_(("SENDER_LIMIT_EXCEEDED", "QUOTA_EXCEEDED", "sender_limit_exceeded")),
                EmailDeliveryEvent.occurred_at >= limit_since,
            )
        )
        or 0
    )

    trip_bounce = hard_bounces >= cfg["min_hard_bounces"] and bounce_rate_pct >= cfg["bounce_rate_pct"]
    trip_limit = limit_errors >= cfg["limit_errors_60m"]
    should_trip = trip_bounce or trip_limit

    reasons: list[str] = []
    if trip_bounce:
        reasons.append(
            f"Hard bounce rate {bounce_rate_pct}% ({hard_bounces}/{sample_size}) exceeded "
            f"threshold (>= {cfg['bounce_rate_pct']}% AND >= {cfg['min_hard_bounces']} hard bounces)."
        )
    if trip_limit:
        reasons.append(
            f"{limit_errors} sender limit/quota rejections in the last {cfg['limit_window_minutes']} min "
            f"(threshold: {cfg['limit_errors_60m']})."
        )
    reason_text = " ".join(reasons) or "Within configured safety thresholds."

    tripped_now = False
    if should_trip and apply_action:
        ev_type = "tripped" if enforced else "would_trip_log_only"
        db.add(
            CircuitBreakerEvent(
                owner_id=inbox.owner_id,
                inbox_id=inbox.id,
                event_type=ev_type,
                reason=reason_text[:500],
                hard_bounces=hard_bounces,
                sample_size=sample_size,
                limit_errors_60m=limit_errors,
                created_at=now,
            )
        )
        if enforced and not inbox.paused:
            inbox.paused = True
            tripped_now = True
            try:
                from app.notifications import create_notification
                await create_notification(
                    db,
                    "daily_limit",
                    title=f"Circuit breaker paused {inbox.email}",
                    message=f"{reason_text} Resume manually after reviewing the cause.",
                    owner_id=inbox.owner_id,
                )
            except Exception as exc:
                log.debug("Circuit breaker notification skipped for inbox %s: %s", inbox.id, exc)
        await db.flush()

    return {
        "inbox_id": inbox.id,
        "mode": "enforce" if enforced else "log_only",
        "should_trip": should_trip,
        "tripped_now": tripped_now,
        "paused": bool(inbox.paused),
        "sample_size": sample_size,
        "hard_bounces": hard_bounces,
        "bounce_rate_pct": bounce_rate_pct,
        "limit_errors_window": limit_errors,
        "thresholds": cfg,
        "reason": reason_text,
        "blind_spot_disclosure": BLIND_SPOT_DISCLOSURE,
    }


async def resume_inbox_breaker_manual(
    db: AsyncSession,
    *,
    inbox: Inbox,
    actor_user_id: int,
    note: str = "",
) -> CircuitBreakerEvent:
    """Manually resume a breaker-paused inbox with an explicit audit-log record."""
    inbox.paused = False
    ev = CircuitBreakerEvent(
        owner_id=inbox.owner_id,
        inbox_id=inbox.id,
        event_type="manual_resume",
        reason=(note.strip() or "Manually resumed by owner after review.")[:500],
        actor_user_id=actor_user_id,
        created_at=utcnow(),
    )
    db.add(ev)
    await db.flush()
    return ev
