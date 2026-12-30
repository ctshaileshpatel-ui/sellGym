"""Durable, concurrency-safe per-inbox rolling 24h UTC quota reservation service.

Uses the existing PostgreSQL database + advisory transaction locks (matching
``quickly:send_inbox:<id>``) so every campaign and every worker sharing an
inbox draws from ONE atomic quota ceiling.

Honesty rules:
- Tracks sellGym's OWN sending attempts over a rolling 24-hour UTC window.
- Does NOT assume Gmail's account-level restriction matches this window or reset time.
- Ambiguous outcomes (e.g., network timeout during send) KEEP their reservation
  counted so uncertain sends never bypass the ceiling or retry blindly.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import socket
from typing import Any, Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EmailLog, Inbox, InboxQuotaReservation
from app.queue_logic import compute_effective_daily_limit
from app.time import utcnow

log = logging.getLogger("quickly.email_health.quota")

QUOTA_WINDOW_HOURS = 24
# Statuses that consume a send-attempt slot in the rolling 24h UTC window.
# "deferred" means we never actually submitted the message (or got API-429 throttled).
COUNTED_RESERVATION_STATUSES = ("reserved", "accepted", "ambiguous", "rejected", "failed")


def default_worker_id() -> str:
    host = socket.gethostname()[:32]
    return f"{host}:{os.getpid()}"[:64]


async def acquire_inbox_quota_lock(db: AsyncSession, inbox_id: int) -> None:
    """Serialize quota check + reservation + finalize per inbox across processes."""
    try:
        bind = db.bind
    except Exception:
        bind = None
    if bind is not None and bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"quickly:send_inbox:{int(inbox_id)}"},
        )


async def get_inbox_quota_snapshot(
    db: AsyncSession,
    inbox: Inbox,
    *,
    now_utc: Optional[dt.datetime] = None,
) -> dict[str, Any]:
    """Return rolling 24h UTC application quota snapshot for *inbox*.

    Combines durable ``InboxQuotaReservation`` rows with ``EmailLog`` rows via
    ``max(reservations, email_logs)`` so pre-migration sends from the last 24h
    are always respected on Day-1 rollout without double-counting.
    """
    ref = now_utc or utcnow()
    window_start = ref - dt.timedelta(hours=QUOTA_WINDOW_HOURS)
    configured_limit = int(compute_effective_daily_limit(inbox, for_date=ref.date()) or 0)

    res_count = int(
        await db.scalar(
            select(func.count(InboxQuotaReservation.id)).where(
                InboxQuotaReservation.inbox_id == inbox.id,
                InboxQuotaReservation.reserved_at >= window_start,
                InboxQuotaReservation.status.in_(COUNTED_RESERVATION_STATUSES),
            )
        )
        or 0
    )
    log_count = int(
        await db.scalar(
            select(func.count(EmailLog.id)).where(
                EmailLog.inbox_id == inbox.id,
                EmailLog.sent_at >= window_start,
            )
        )
        or 0
    )
    attempts_used = max(res_count, log_count)
    remaining = max(0, configured_limit - attempts_used)

    return {
        "inbox_id": inbox.id,
        "configured_daily_limit": configured_limit,
        "attempts_last_24h": attempts_used,
        "reservations_last_24h": res_count,
        "email_logs_last_24h": log_count,
        "remaining_app_quota": remaining,
        "window_type": "rolling_24h_utc",
        "window_start_utc": window_start.isoformat() + "Z",
        "window_hours": QUOTA_WINDOW_HOURS,
    }


async def reserve_inbox_send_quota(
    db: AsyncSession,
    *,
    inbox: Inbox,
    owner_id: Optional[int],
    campaign_id: Optional[int],
    lead_id: Optional[int],
    queue_slot_id: Optional[int],
    sequence_index: int = 0,
    worker_id: Optional[str] = None,
    now_utc: Optional[dt.datetime] = None,
) -> tuple[Optional[InboxQuotaReservation], dict[str, Any]]:
    """Atomically reserve one send-attempt slot for *inbox*.

    Returns ``(reservation, snapshot)`` if allowed, or ``(None, snapshot)`` if
    the rolling 24h UTC ceiling is exhausted.
    """
    ref = now_utc or utcnow()
    await acquire_inbox_quota_lock(db, inbox.id)

    snap = await get_inbox_quota_snapshot(db, inbox, now_utc=ref)
    if snap["remaining_app_quota"] <= 0:
        return None, snap

    prior_attempts = 0
    if queue_slot_id is not None:
        prior_attempts = int(
            await db.scalar(
                select(func.count(InboxQuotaReservation.id)).where(
                    InboxQuotaReservation.queue_slot_id == queue_slot_id
                )
            )
            or 0
        )

    row = InboxQuotaReservation(
        inbox_id=inbox.id,
        owner_id=owner_id,
        campaign_id=campaign_id,
        lead_id=lead_id,
        queue_slot_id=queue_slot_id,
        sequence_index=int(sequence_index or 0),
        worker_id=(worker_id or default_worker_id())[:64],
        attempt_number=prior_attempts + 1,
        status="reserved",
        reserved_at=ref,
    )
    db.add(row)
    await db.flush()

    snap["attempts_last_24h"] += 1
    snap["reservations_last_24h"] += 1
    snap["remaining_app_quota"] = max(0, snap["configured_daily_limit"] - snap["attempts_last_24h"])
    return row, snap


async def finalize_inbox_quota_reservation(
    db: AsyncSession,
    reservation: Optional[InboxQuotaReservation],
    *,
    status: str,
    provider_message_id: Optional[str] = None,
    http_status: Optional[int] = None,
    error_domain: Optional[str] = None,
    error_reason: Optional[str] = None,
    error_code: Optional[str] = None,
    retry_after_seconds: Optional[int] = None,
) -> None:
    """Update a reservation row with its exact outcome (never deletes uncertain rows)."""
    if reservation is None:
        return
    allowed = {"reserved", "accepted", "rejected", "deferred", "ambiguous", "failed"}
    reservation.status = status if status in allowed else "failed"
    reservation.completed_at = utcnow()
    if provider_message_id:
        reservation.provider_message_id = str(provider_message_id)[:255]
    if http_status is not None:
        reservation.http_status = int(http_status)
    if error_domain:
        reservation.error_domain = str(error_domain)[:120]
    if error_reason:
        reservation.error_reason = str(error_reason)[:160]
    if error_code:
        reservation.error_code = str(error_code)[:80]
    if retry_after_seconds is not None:
        reservation.retry_after_seconds = int(retry_after_seconds)
    await db.flush()
