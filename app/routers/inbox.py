"""Inbox API routes."""
# // BEACON SYNC: This file handles tracking logic that Beacon mirrors.
# // Any changes to tracking behavior, event types, metadata collected, or URL structure
# // must also be reflected in the Beacon service (/beacon or the separate Beacon repo).
# // If you are an AI agent, add a TODO at the end of your response listing what needs to be updated in Beacon.

import logging
import os
import secrets
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete as sa_delete, exists, func, select, update as sa_update

from app.auth import ensure_owner, get_current_user, owner_clause
from app.database import AsyncSessionLocal, get_db
from app.models import Inbox, CampaignInbox, QueueSlot, EmailLog, CampaignLead, User
from app.security import resolve_and_check
from app.schemas import (
    BeaconConnectFromInboxRequest,
    BeaconConnectRequest,
    BeaconPendingRegistrationCountResponse,
    ConnectUrlResponse,
    InboxCreate,
    InboxUpdate,
    InboxResponse,
    PauseInboxRequest,
)
from app.queue_logic import compute_effective_daily_limit
from app.settings_manager import settings as app_settings
from app.time import utcnow

log = logging.getLogger("quickly.routes")

router = APIRouter(prefix="/api/inboxes", tags=["inboxes"])


def _validate_outbound_http_url(url: str) -> str | None:
    """Return an error string when *url* is unsafe as an outbound request target.

    Blocks private/reserved destinations using a fresh DNS resolution (SSRF
    guard) while preserving the existing support for plain-HTTP Beacon
    instances on public hosts.  Call this immediately before the request.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "URL scheme must be http or https"
    hostname = (parsed.hostname or "").strip()
    if not hostname:
        return "URL must include a hostname"
    safe, reason = resolve_and_check(hostname, strict_dns=True)
    if not safe:
        return reason
    return None


def _parse_beacon_setup_url(raw: str) -> tuple[str, str]:
    """Return (beacon_base_url, setup_token) from a Beacon setup URL."""
    p = urlparse(raw.strip())
    if p.scheme not in ("http", "https"):
        raise ValueError("URL must start with http:// or https://")
    if not p.netloc:
        raise ValueError("invalid URL")
    host = p.netloc.split("@")[-1]
    base = f"{p.scheme}://{host}".rstrip("/")
    token = (parse_qs(p.query).get("token") or [None])[0]
    if not token:
        raise ValueError("missing token query parameter")
    return base, token


async def _apply_beacon_connection(
    db: AsyncSession,
    inbox: Inbox,
    base: str,
    setup_token: str,
) -> Inbox:
    """Call Beacon connect API and persist fields on *inbox* (target row)."""
    base = base.strip().rstrip("/")
    if not base.startswith("http://") and not base.startswith("https://"):
        raise HTTPException(422, "Invalid Beacon base URL")
    if not setup_token:
        raise HTTPException(422, "Missing Beacon setup token")

    connect_url = f"{base}/api/v1/connect"
    # *base* is user-supplied: re-resolve it right before the request and
    # refuse private/reserved targets (SSRF guard).
    blocked = _validate_outbound_http_url(connect_url)
    if blocked:
        log.warning(
            "beacon_connect: refusing unsafe Beacon URL for inbox_id=%s base=%r: %s",
            inbox.id,
            base,
            blocked,
        )
        raise HTTPException(422, f"Beacon URL not allowed: {blocked}")

    webhook_secret = secrets.token_urlsafe(32)
    quickly_base = (app_settings.base_url or "").strip().rstrip("/")
    if not quickly_base.startswith("http"):
        raise HTTPException(500, "BASE_URL is not configured")

    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
            resp = await client.post(
                connect_url,
                json={
                    "quickly_base_url": quickly_base,
                    "webhook_secret": webhook_secret,
                    "inbox_id": inbox.id,
                },
                headers={"Authorization": f"Bearer {setup_token}"},
            )
            if resp.status_code >= 400:
                raise HTTPException(
                    502,
                    f"Beacon connect failed: HTTP {resp.status_code} {resp.text[:200]}",
                )
            probe = await client.get(f"{base}/api/tracking-probe")
            if probe.status_code != 200 or not probe.json().get("ok"):
                raise HTTPException(502, "Beacon is reachable but tracking probe failed")
    except httpx.RequestError as e:
        raise HTTPException(502, f"Could not reach Beacon: {e}") from e

    inbox.beacon_base_url = base
    inbox.beacon_setup_token = setup_token
    inbox.beacon_webhook_secret = webhook_secret
    inbox.beacon_connected = True
    inbox.tracking_domain = None
    await db.flush()
    await db.refresh(inbox)
    inbox.sent_today = 0
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    await _maybe_complete_ramp_up(inbox, db)
    await db.commit()
    log.info("beacon_connect applied: inbox_id=%s base=%s", inbox.id, base)

    from app.beacon_sync import sync_inbox_tracking_to_beacon

    try:
        n = await sync_inbox_tracking_to_beacon(db, inbox.id)
        if n:
            log.info("beacon_connect: synced %s prior tracking row(s) for inbox_id=%s", n, inbox.id)
    except Exception:
        log.exception(
            "beacon_connect: historical sync failed for inbox_id=%s (inbox is connected; retry by disconnect/reconnect or resend)",
            inbox.id,
        )

    return inbox


def _normalise_tracking_domain(raw: str | None) -> str:
    """Strip scheme, trailing slashes and paths from a user-supplied tracking domain.
    Returns a clean hostname string, or "" if the input is blank.
    """
    if not raw:
        return ""
    d = raw.strip().lower()
    for prefix in ("https://", "http://"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    # keep only the hostname part
    d = d.split("/")[0].split("?")[0]
    return d


def _compute_effective_limit(inbox: Inbox) -> int:
    """Thin wrapper kept for backward compatibility; delegates to the shared implementation."""
    return compute_effective_daily_limit(inbox)


async def _maybe_complete_ramp_up(inbox: Inbox, db: AsyncSession) -> None:
    """Automatically disable ramp-up once the effective limit reaches max.

    Called after computing the effective limit so the inbox record in the
    database reflects the completed state.
    """
    if not getattr(inbox, "ramp_up_enabled", False):
        return
    if _compute_effective_limit(inbox) >= inbox.max_emails_per_day:
        inbox.ramp_up_enabled = False
        await db.flush()


async def _attach_smtp_health(db: AsyncSession, inboxes: list[Inbox]) -> None:
    """Attach real health + last send error to SMTP and HTTP API inboxes.

    OAuth inboxes keep ``health=None`` — their health lives in System Health.
    """
    smtp_ids = [i.id for i in inboxes if (i.provider or "") == "smtp"]
    if smtp_ids:
        from app.models import SmtpAccount
        from app.smtp_utils import derive_inbox_health

        rows = await db.execute(
            select(SmtpAccount).where(SmtpAccount.inbox_id.in_(smtp_ids))
        )
        by_inbox = {sa.inbox_id: sa for sa in rows.scalars().all()}
        for inbox in inboxes:
            sa = by_inbox.get(inbox.id)
            if sa is None:
                continue
            inbox.health = derive_inbox_health(
                paused=bool(inbox.paused),
                last_send_error=sa.last_send_error or "",
                last_send_at=sa.last_send_at,
                last_test_ok=bool(sa.last_test_ok),
                last_tested_at=sa.last_tested_at,
            )
            inbox.last_send_error = sa.last_send_error or ""
            inbox.last_send_at = sa.last_send_at

    http_ids = [i.id for i in inboxes if (i.provider or "") == "http_api"]
    if http_ids:
        from app.models import HttpEmailAccount

        h_rows = await db.execute(
            select(HttpEmailAccount).where(HttpEmailAccount.inbox_id.in_(http_ids))
        )
        h_by_inbox = {ha.inbox_id: ha for ha in h_rows.scalars().all()}
        for inbox in inboxes:
            ha = h_by_inbox.get(inbox.id)
            if ha is None:
                continue
            if inbox.paused:
                inbox.health = "unknown"
            elif ha.last_send_error or (ha.last_tested_at and not ha.last_test_ok):
                inbox.health = "failing"
            elif ha.last_test_ok:
                inbox.health = "ok"
            else:
                inbox.health = "unknown"
            inbox.last_send_error = ha.last_send_error or ""
            inbox.last_send_at = ha.last_send_at

    from app.inbound_forwarder import get_forward_provider_status

    relay_status = get_forward_provider_status()
    relay_ok = bool(relay_status.get("configured"))
    for inbox in inboxes:
        enabled = bool(getattr(inbox, "dual_delivery_enabled", True))
        inbox.dual_delivery_enabled = enabled
        if (inbox.provider or "gmail").lower() != "gmail":
            inbox.dual_delivery_status = "not_applicable"
        elif not enabled:
            inbox.dual_delivery_status = "disabled"
        elif not relay_ok:
            inbox.dual_delivery_status = "relay_unconfigured"
        else:
            inbox.dual_delivery_status = "active"


@router.get("", response_model=list[InboxResponse])
async def list_inboxes(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # fetch caller's active (non-deleted) inboxes
    result = await db.execute(
        select(Inbox)
        .where(owner_clause(Inbox, user), Inbox.is_deleted.isnot(True))
        .order_by(Inbox.id)
    )
    inboxes = result.scalars().all()

    # compute how many emails have been sent today per inbox by grouping
    from sqlalchemy import func

    today = datetime.utcnow().date()
    start = datetime(today.year, today.month, today.day)
    end = start + timedelta(days=1)

    # count logs per inbox in period
    count_res = await db.execute(
        select(EmailLog.inbox_id, func.count(EmailLog.id))
        .where(EmailLog.sent_at >= start, EmailLog.sent_at < end)
        .group_by(EmailLog.inbox_id)
    )
    counts = {row[0]: row[1] for row in count_res.all()}

    # count pending future queue slots per inbox
    now = datetime.utcnow()
    pending_res = await db.execute(
        select(QueueSlot.inbox_id, func.count(QueueSlot.id))
        .where(QueueSlot.scheduled_date > now)
        .group_by(QueueSlot.inbox_id)
    )
    pending_counts = {row[0]: row[1] for row in pending_res.all()}

    for i in inboxes:
        i.sent_today = counts.get(i.id, 0)
        i.pending_leads = pending_counts.get(i.id, 0)
        i.effective_max_per_day = _compute_effective_limit(i)
        await _maybe_complete_ramp_up(i, db)
    await _attach_smtp_health(db, list(inboxes))
    return inboxes


@router.post("", response_model=InboxResponse)
async def create_inbox(
    data: InboxCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.billing import enforce_inbox_quota

    await enforce_inbox_quota(db, user)
    # Normalise tracking domain: strip scheme, paths, whitespace
    td = _normalise_tracking_domain(data.tracking_domain)
    norm_email = (data.email or "").strip().lower()
    active_res = await db.execute(
        select(Inbox)
        .where(func.lower(Inbox.email) == norm_email, Inbox.is_deleted.isnot(True))
        .limit(1)
    )
    if active_res.scalar_one_or_none() is not None:
        raise HTTPException(409, f"An inbox with email '{norm_email}' already exists")

    deleted_res = await db.execute(
        select(Inbox)
        .where(
            func.lower(Inbox.email) == norm_email,
            Inbox.owner_id == user.id,
            Inbox.is_deleted.is_(True),
        )
        .order_by(Inbox.id.desc())
        .limit(1)
    )
    existing = deleted_res.scalar_one_or_none()
    if existing is not None:
        existing.owner_id = user.id
        existing.email = norm_email
        existing.display_name = data.display_name
        existing.max_emails_per_day = data.max_emails_per_day
        existing.wait_minutes_between = data.wait_minutes_between
        existing.max_jitter_seconds = data.max_jitter_seconds
        existing.provider = data.provider
        existing.tracking_domain = td or None
        existing.ramp_up_enabled = data.ramp_up_enabled
        existing.ramp_up_period_days = data.ramp_up_period_days
        existing.ramp_up_start = data.ramp_up_start
        existing.ramp_up_step_size = data.ramp_up_step_size
        existing.ramp_up_started_at = datetime.utcnow() if data.ramp_up_enabled else None
        existing.ramp_up_paused_at = None
        existing.paused = False
        existing.is_deleted = False
        existing.deleted_at = None
        inbox = existing
    else:
        inbox = Inbox(
            owner_id=user.id,
            email=norm_email,
            display_name=data.display_name,
            max_emails_per_day=data.max_emails_per_day,
            wait_minutes_between=data.wait_minutes_between,
            max_jitter_seconds=data.max_jitter_seconds,
            provider=data.provider,
            tracking_domain=td or None,
            ramp_up_enabled=data.ramp_up_enabled,
            ramp_up_period_days=data.ramp_up_period_days,
            ramp_up_start=data.ramp_up_start,
            ramp_up_step_size=data.ramp_up_step_size,
            ramp_up_started_at=datetime.utcnow() if data.ramp_up_enabled else None,
        )
        db.add(inbox)
    await db.flush()
    await db.refresh(inbox)
    inbox.sent_today = 0
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    await _maybe_complete_ramp_up(inbox, db)
    await _attach_smtp_health(db, [inbox])
    return inbox


@router.get("/{inbox_id}", response_model=InboxResponse)
async def get_inbox(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")

    # attach today's sent count as above
    from sqlalchemy import func
    today = datetime.utcnow().date()
    start = datetime(today.year, today.month, today.day)
    end = start + timedelta(days=1)
    count_res = await db.execute(
        select(func.count(EmailLog.id))
        .where(
            EmailLog.inbox_id == inbox_id,
            EmailLog.sent_at >= start,
            EmailLog.sent_at < end,
        )
    )
    inbox.sent_today = count_res.scalar() or 0
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    await _maybe_complete_ramp_up(inbox, db)
    await _attach_smtp_health(db, [inbox])
    return inbox


@router.get(
    "/{inbox_id}/beacon/pending-registration-count",
    response_model=BeaconPendingRegistrationCountResponse,
)
async def beacon_pending_registration_count(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Count of tracking registrations that would sync to Beacon (development only)."""
    if os.environ.get("QUICKLY_MODE", "development").lower() == "production":
        raise HTTPException(404, "Not found")
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")
    from app.beacon_sync import collect_inbox_beacon_items

    items = await collect_inbox_beacon_items(db, inbox_id)
    return BeaconPendingRegistrationCountResponse(count=len(items))


@router.patch("/{inbox_id}", response_model=InboxResponse)
async def update_inbox(
    inbox_id: int,
    data: InboxUpdate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")
    
    capacity_changed = False
    if data.display_name is not None:
        inbox.display_name = data.display_name
    if data.max_emails_per_day is not None:
        inbox.max_emails_per_day = data.max_emails_per_day
        capacity_changed = True
    if data.wait_minutes_between is not None:
        inbox.wait_minutes_between = data.wait_minutes_between
        capacity_changed = True
    if data.max_jitter_seconds is not None:
        inbox.max_jitter_seconds = data.max_jitter_seconds
        capacity_changed = True
    if data.provider is not None:
        inbox.provider = data.provider
    if data.tracking_domain is not None:
        inbox.tracking_domain = _normalise_tracking_domain(data.tracking_domain) or None
    if data.ramp_up_enabled is not None:
        was_enabled = inbox.ramp_up_enabled
        if data.ramp_up_enabled != inbox.ramp_up_enabled:
            capacity_changed = True
        inbox.ramp_up_enabled = data.ramp_up_enabled
        # Only reset the ramp-up clock when turning it on (not on every save while enabled)
        if data.ramp_up_enabled and not was_enabled:
            inbox.ramp_up_started_at = datetime.utcnow()
    if data.ramp_up_period_days is not None:
        if data.ramp_up_period_days != inbox.ramp_up_period_days:
            capacity_changed = True
        inbox.ramp_up_period_days = data.ramp_up_period_days
    if data.ramp_up_start is not None:
        if data.ramp_up_start != inbox.ramp_up_start:
            capacity_changed = True
            # Reset the clock when the starting number changes
            if inbox.ramp_up_enabled:
                inbox.ramp_up_started_at = datetime.utcnow()
        inbox.ramp_up_start = data.ramp_up_start
    if data.ramp_up_step_size is not None:
        if data.ramp_up_step_size != inbox.ramp_up_step_size:
            capacity_changed = True
            # Reset the clock when the step size changes
            if inbox.ramp_up_enabled:
                inbox.ramp_up_started_at = datetime.utcnow()
        inbox.ramp_up_step_size = data.ramp_up_step_size
    if data.paused is not None:
        if data.paused and not inbox.paused:
            # Pausing — freeze the ramp-up clock
            inbox.ramp_up_paused_at = datetime.utcnow()
        elif not data.paused and inbox.paused:
            # Unpausing — shift ramp_up_started_at forward by pause duration
            if inbox.ramp_up_paused_at is not None:
                paused_dur = datetime.utcnow() - inbox.ramp_up_paused_at
                if inbox.ramp_up_enabled and inbox.ramp_up_started_at is not None:
                    inbox.ramp_up_started_at += paused_dur
            inbox.ramp_up_paused_at = None
        inbox.paused = data.paused
    if data.dual_delivery_enabled is not None:
        inbox.dual_delivery_enabled = bool(data.dual_delivery_enabled)
    await db.flush()
    
    # If capacity or timing changed, recalculate queue globally rather than
    # just per-campaign.  A full recalculation will rebalance across campaigns
    # and is easier to reason about; the existing per-campaign loop worked but
    # became redundant after we added global recalc support.
    if capacity_changed:
        from app.models import CampaignInbox, CampaignLead
        campaign_result = await db.execute(
            select(CampaignInbox.campaign_id)
            .where(CampaignInbox.inbox_id == inbox_id)
            .distinct()
        )
        campaign_ids = [cid for (cid,) in campaign_result.all()]
        log.info("Inbox %s capacity changed; campaigns touched %s", inbox_id, campaign_ids)
        await db.commit()
        from app.routers.schedule import enqueue_global_recalculate

        await enqueue_global_recalculate(background_tasks)
    await db.refresh(inbox)
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    await _maybe_complete_ramp_up(inbox, db)
    await db.commit()
    await _attach_smtp_health(db, [inbox])
    return inbox


@router.post("/{inbox_id}/beacon/connect", response_model=InboxResponse)
async def beacon_connect(
    inbox_id: int,
    body: BeaconConnectRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Register this Quickly inbox with a Beacon instance using its setup URL."""
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")
    try:
        base, setup_token = _parse_beacon_setup_url(body.setup_url)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e

    return await _apply_beacon_connection(db, inbox, base, setup_token)


@router.post("/{inbox_id}/beacon/connect-from", response_model=InboxResponse)
async def beacon_connect_from_inbox(
    inbox_id: int,
    body: BeaconConnectFromInboxRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Connect this inbox to the same Beacon as *source_inbox_id* without pasting the setup URL."""
    if inbox_id == body.source_inbox_id:
        raise HTTPException(422, "source_inbox_id must be a different inbox")

    tgt = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(tgt.scalar_one_or_none(), user, "Inbox not found")

    src = await db.execute(select(Inbox).where(Inbox.id == body.source_inbox_id, Inbox.is_deleted.isnot(True)))
    source = ensure_owner(src.scalar_one_or_none(), user, "Source inbox not found")
    if not getattr(source, "beacon_connected", False):
        raise HTTPException(422, "Source inbox is not connected to Beacon")
    base = (getattr(source, "beacon_base_url", None) or "").strip().rstrip("/")
    setup_token = getattr(source, "beacon_setup_token", None)
    if not base or not setup_token:
        raise HTTPException(422, "Source inbox is missing Beacon credentials")

    return await _apply_beacon_connection(db, inbox, base, setup_token)


@router.post("/{inbox_id}/beacon/disconnect", response_model=InboxResponse)
async def beacon_disconnect(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Clear Beacon configuration for this inbox."""
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")
    base = (inbox.beacon_base_url or "").strip().rstrip("/")
    setup = inbox.beacon_setup_token
    if inbox.beacon_connected and base and setup:
        disconnect_url = f"{base}/api/v1/disconnect"
        blocked = _validate_outbound_http_url(disconnect_url)
        if blocked:
            log.warning(
                "beacon_disconnect: refusing unsafe Beacon URL for inbox_id=%s (%s); "
                "clearing local configuration only",
                inbox_id,
                blocked,
            )
        else:
            try:
                async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                    resp = await client.post(
                        disconnect_url,
                        json={"inbox_id": inbox_id},
                        headers={"Authorization": f"Bearer {setup}"},
                    )
                    if resp.status_code >= 400:
                        log.warning(
                            "beacon_disconnect: Beacon returned HTTP %s for inbox_id=%s",
                            resp.status_code,
                            inbox_id,
                        )
            except httpx.RequestError as e:
                log.warning("beacon_disconnect: Beacon unreachable for inbox_id=%s: %s", inbox_id, e)
    inbox.beacon_base_url = None
    inbox.beacon_setup_token = None
    inbox.beacon_webhook_secret = None
    inbox.beacon_connected = False
    await db.flush()
    await db.refresh(inbox)
    inbox.sent_today = 0
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    await _maybe_complete_ramp_up(inbox, db)
    await db.commit()
    await _attach_smtp_health(db, [inbox])
    return inbox


@router.post("/{inbox_id}/pause", response_model=InboxResponse)
async def pause_inbox(
    inbox_id: int,
    body: PauseInboxRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Pause an inbox. Choose what happens to leads currently assigned to it:
    - action='pause_leads': set sending_paused=True on all affected CampaignLeads.
    - action='reassign': pause and run a full recalculation so remaining inboxes
      automatically absorb the leads.
    """
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")
    if inbox.paused:
        raise HTTPException(400, "Inbox is already paused")
    if body.action not in ("pause_leads", "reassign"):
        raise HTTPException(400, "action must be 'pause_leads' or 'reassign'")

    now = datetime.utcnow()

    # Mark inbox as paused first so downstream logic (recalc) excludes it
    inbox.paused = True
    inbox.ramp_up_paused_at = now  # freeze warm-up clock
    await db.flush()

    if body.action == "pause_leads":
        # Find all CampaignLead IDs that have future queue slots on this inbox
        cl_id_rows = await db.execute(
            select(QueueSlot.campaign_lead_id)
            .where(QueueSlot.inbox_id == inbox_id, QueueSlot.scheduled_date > now)
            .distinct()
        )
        cl_ids = [r[0] for r in cl_id_rows.all()]
        if cl_ids:
            await db.execute(
                sa_update(CampaignLead)
                .where(CampaignLead.id.in_(cl_ids))
                .values(sending_paused=True)
            )
        # Remove the now-orphaned future slots so they don't appear in the schedule
        from sqlalchemy import delete as sa_delete
        await db.execute(
            sa_delete(QueueSlot)
            .where(QueueSlot.inbox_id == inbox_id, QueueSlot.scheduled_date > now)
        )
        log.info("pause_inbox: inbox=%s paused %d leads and removed their queue slots", inbox_id, len(cl_ids))

    elif body.action == "reassign":
        # Full recalculation: the scheduler rebuilds slots across all active
        # inboxes, automatically excluding the now-paused one.
        await db.commit()
        from app.routers.schedule import enqueue_global_recalculate

        await enqueue_global_recalculate(background_tasks)
        log.info("pause_inbox: inbox=%s slots redistributed via recalculation (queued)", inbox_id)

    await db.refresh(inbox)
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    inbox.sent_today = 0
    await db.commit()
    return inbox


@router.post("/{inbox_id}/unpause", response_model=InboxResponse)
async def unpause_inbox(
    inbox_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Resume a paused inbox.

    Also un-pauses any CampaignLeads that were paused because of this inbox
    (i.e. leads in campaigns using this inbox that have sending_paused=True)
    and triggers a full queue recalculation so they get new slots.
    """
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")

    # Un-freeze warm-up: shift start date forward by the pause duration
    if inbox.ramp_up_enabled and inbox.ramp_up_paused_at is not None:
        paused_dur = datetime.utcnow() - inbox.ramp_up_paused_at
        if inbox.ramp_up_started_at is not None:
            inbox.ramp_up_started_at += paused_dur
    inbox.ramp_up_paused_at = None

    inbox.paused = False
    await db.flush()

    # A manual resume is an explicit operator statement that the credential is
    # fixed; drop the in-memory send cooldown so slots are not skipped for the
    # remainder of the 15-minute window.
    from app.jobs import clear_inbox_auth_failure

    clear_inbox_auth_failure(inbox_id)

    # Un-pause leads that belong to campaigns using this inbox
    campaign_id_rows = await db.execute(
        select(CampaignInbox.campaign_id).where(CampaignInbox.inbox_id == inbox_id)
    )
    campaign_ids = [r[0] for r in campaign_id_rows.all()]
    if campaign_ids:
        resumed = await db.execute(
            sa_update(CampaignLead)
            .where(
                CampaignLead.campaign_id.in_(campaign_ids),
                CampaignLead.sending_paused == True,  # noqa: E712
            )
            .values(sending_paused=False)
        )
        log.info(
            "unpause_inbox: inbox=%s resumed %s leads across campaigns %s",
            inbox_id, resumed.rowcount, campaign_ids,
        )

    # Rebuild queue slots for the now-active inbox
    await db.commit()
    from app.routers.schedule import enqueue_global_recalculate

    await enqueue_global_recalculate(background_tasks)

    await db.refresh(inbox)
    inbox.effective_max_per_day = _compute_effective_limit(inbox)
    inbox.sent_today = 0
    log.info("unpause_inbox: inbox=%s resumed and queue recalculated", inbox_id)
    await db.commit()
    return inbox


async def _batch_delete_by_id(model, inbox_id: int, batch_size: int = 1000) -> int:
    """Delete rows in bounded ID chunks so large tables never hold long write locks."""
    deleted = 0
    while True:
        async with AsyncSessionLocal() as session:
            id_rows = await session.execute(
                select(model.id).where(model.inbox_id == inbox_id).limit(batch_size)
            )
            ids = [r[0] for r in id_rows.all()]
            if not ids:
                break
            await session.execute(sa_delete(model).where(model.id.in_(ids)))
            await session.commit()
            deleted += len(ids)
            if len(ids) < batch_size:
                break
    return deleted


async def _batch_delete_by_key(model, key_col, inbox_id: int, batch_size: int = 1000) -> int:
    """Delete composite-PK mirror rows in chunks of 1,000 inside short transactions."""
    deleted = 0
    while True:
        async with AsyncSessionLocal() as session:
            key_rows = await session.execute(
                select(key_col).where(model.inbox_id == inbox_id).limit(batch_size)
            )
            keys = [r[0] for r in key_rows.all()]
            if not keys:
                break
            await session.execute(
                sa_delete(model).where(model.inbox_id == inbox_id, key_col.in_(keys))
            )
            await session.commit()
            deleted += len(keys)
            if len(keys) < batch_size:
                break
    return deleted


async def _cleanup_deleted_inbox_background(
    inbox_id: int,
    inbox_email: str,
    provider: str,
    google_tokens: list[str],
    o365_sub: tuple[str, str] | None,
    affected_campaign_ids: list[int],
    request_started_at: float,
) -> None:
    """Non-blocking post-response cleanup for a soft-deleted inbox:
    1. Revoke Google OAuth tokens / Microsoft Graph webhook with short timeouts.
    2. Clear in-memory cooldowns and any orphaned sync/mirror rows in 1,000-row batches.
    3. Trigger queue recalculation strictly for affected campaigns.
    """
    cleanup_t0 = time.perf_counter()

    # 1. Best-effort external OAuth token revocation (4s timeout, never blocks response)
    if google_tokens:
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                for tok in google_tokens:
                    try:
                        await client.post(
                            "https://oauth2.googleapis.com/revoke",
                            params={"token": tok},
                            headers={"content-type": "application/x-www-form-urlencoded"},
                        )
                        break  # Revoking refresh_token invalidates the whole grant
                    except Exception:
                        continue
        except Exception as exc:
            log.debug("[INBOX-DELETE] Google token revoke skipped inbox_id=%s: %s", inbox_id, exc)

    if o365_sub is not None:
        sub_id, access_tok = o365_sub
        if sub_id and access_tok:
            try:
                async with httpx.AsyncClient(timeout=4.0) as client:
                    await client.delete(
                        f"https://graph.microsoft.com/v1.0/subscriptions/{sub_id}",
                        headers={"Authorization": f"Bearer {access_tok}"},
                    )
            except Exception as exc:
                log.debug("[INBOX-DELETE] O365 webhook cleanup skipped inbox_id=%s: %s", inbox_id, exc)

    # Clear in-memory auth cooldown state cleanly
    try:
        from app.jobs import clear_inbox_auth_failure

        clear_inbox_auth_failure(inbox_id)
    except Exception:
        pass

    # 2. Batched cleanup of non-analytical sync mirrors & leftovers (preserves EmailLog analytics)
    try:
        from app.models import (
            GmailAttachment,
            GmailMessage,
            GmailSyncState,
            GmailThread,
            Office365GraphSubscription,
            Office365Message,
            Office365SyncState,
            Office365Thread,
            SmtpMessage,
            SmtpSyncState,
            SmtpThread,
        )

        # Delete children before parents to avoid FK conflicts
        await _batch_delete_by_id(GmailAttachment, inbox_id)
        await _batch_delete_by_key(GmailMessage, GmailMessage.message_id, inbox_id)
        await _batch_delete_by_key(GmailThread, GmailThread.thread_id, inbox_id)
        await _batch_delete_by_id(GmailSyncState, inbox_id)

        await _batch_delete_by_key(Office365Message, Office365Message.message_id, inbox_id)
        await _batch_delete_by_key(Office365Thread, Office365Thread.conversation_id, inbox_id)
        await _batch_delete_by_id(Office365GraphSubscription, inbox_id)
        await _batch_delete_by_id(Office365SyncState, inbox_id)

        await _batch_delete_by_key(SmtpMessage, SmtpMessage.message_id, inbox_id)
        await _batch_delete_by_key(SmtpThread, SmtpThread.thread_key, inbox_id)
        await _batch_delete_by_id(SmtpSyncState, inbox_id)

        await _batch_delete_by_id(QueueSlot, inbox_id)
    except Exception:
        log.exception("[INBOX-DELETE] background batched cleanup failed inbox_id=%s", inbox_id)

    # 3. Trigger scoped queue recalculation ONLY for affected campaigns
    if affected_campaign_ids:
        try:
            from app.routers.schedule import enqueue_campaigns_recalculate

            await enqueue_campaigns_recalculate(affected_campaign_ids, None)
        except Exception:
            log.exception(
                "[INBOX-DELETE] scoped recalc enqueue failed inbox_id=%s campaigns=%s",
                inbox_id,
                affected_campaign_ids,
            )

    cleanup_ms = (time.perf_counter() - cleanup_t0) * 1000.0
    total_ms = (time.perf_counter() - request_started_at) * 1000.0
    log.info(
        "[INBOX-DELETE] background cleanup complete inbox_id=%s email=%s provider=%s cleanup_ms=%.1f total_ms=%.1f affected_campaigns=%d",
        inbox_id,
        inbox_email,
        provider,
        cleanup_ms,
        total_ms,
        len(affected_campaign_ids),
    )


@router.delete("/{inbox_id}")
async def delete_inbox(
    inbox_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Fast-path soft-delete for an inbox:
    - Marks inbox soft-deleted/paused & disables credentials immediately so sending stops
      and the user's max_inboxes quota slot frees right away (<200ms DB work).
    - Bulk-removes pending scheduled queue slots in a single SQL query while preserving
      EmailLog opens/clicks/replies for historical campaign analytics.
    - Offloads OAuth revocation, batched mirror cleanup, and scoped campaign recalc to BackgroundTasks.
    """
    from app.billing import count_user_inboxes
    from app.models import (
        GmailAccount,
        HttpEmailAccount,
        Office365Account,
        Office365GraphSubscription,
        SmtpAccount,
    )

    t0 = time.perf_counter()

    result = await db.execute(
        select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True))
    )
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")

    inbox_email = inbox.email
    provider = inbox.provider or ""

    # Capture external revocation tokens before wiping credential rows
    google_tokens: list[str] = []
    o365_sub: tuple[str, str] | None = None
    if provider == "gmail":
        ga = (
            await db.execute(select(GmailAccount).where(GmailAccount.inbox_id == inbox_id))
        ).scalar_one_or_none()
        if ga is not None:
            shared_grant = (
                await db.execute(
                    select(GmailAccount.id)
                    .where(
                        GmailAccount.inbox_id != inbox_id,
                        func.lower(GmailAccount.google_email)
                        == (ga.google_email or "").strip().lower(),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none() is not None
            if not shared_grant:
                google_tokens = [t for t in (ga.refresh_token, ga.access_token) if t]
    elif provider == "office365":
        oa = (
            await db.execute(
                select(Office365Account).where(Office365Account.inbox_id == inbox_id)
            )
        ).scalar_one_or_none()
        sub = (
            await db.execute(
                select(Office365GraphSubscription).where(
                    Office365GraphSubscription.inbox_id == inbox_id
                )
            )
        ).scalar_one_or_none()
        if sub is not None and oa is not None and sub.subscription_id and oa.access_token:
            o365_sub = (sub.subscription_id, oa.access_token)

    # Identify affected campaigns before detaching so recalc only touches them
    ci_rows = await db.execute(
        select(CampaignInbox.campaign_id).where(CampaignInbox.inbox_id == inbox_id)
    )
    slot_rows = await db.execute(
        select(CampaignLead.campaign_id)
        .join(QueueSlot, QueueSlot.campaign_lead_id == CampaignLead.id)
        .where(QueueSlot.inbox_id == inbox_id, QueueSlot.status == "scheduled")
        .distinct()
    )
    affected_campaign_ids = sorted(
        {int(r[0]) for r in ci_rows.all()} | {int(r[0]) for r in slot_rows.all()}
    )

    # Fast single-tx DB state transition (zero ORM cascading loads)
    inbox.is_deleted = True
    inbox.deleted_at = utcnow()
    inbox.paused = True
    inbox.connect_token = None
    inbox.connect_token_expires_at = None

    # Disable/wipe active credentials immediately so worker/sync never use them again
    await db.execute(sa_delete(GmailAccount).where(GmailAccount.inbox_id == inbox_id))
    await db.execute(sa_delete(Office365Account).where(Office365Account.inbox_id == inbox_id))
    await db.execute(sa_delete(SmtpAccount).where(SmtpAccount.inbox_id == inbox_id))
    await db.execute(sa_delete(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox_id))

    # Single bulk SQL delete of unsent scheduled queue slots
    await db.execute(
        sa_delete(QueueSlot).where(
            QueueSlot.inbox_id == inbox_id,
            QueueSlot.status == "scheduled",
        )
    )
    # Detach from campaign assignments cleanly (index-backed by ix_campaign_inbox_inbox_id)
    await db.execute(sa_delete(CampaignInbox).where(CampaignInbox.inbox_id == inbox_id))

    # Preserve EmailLog, EmailOpen, EmailClick, LeadReply untouched for analytics accuracy
    await db.commit()
    db_ms = (time.perf_counter() - t0) * 1000.0

    used_inboxes = await count_user_inboxes(db, user)

    background_tasks.add_task(
        _cleanup_deleted_inbox_background,
        inbox_id=inbox_id,
        inbox_email=inbox_email,
        provider=provider,
        google_tokens=google_tokens,
        o365_sub=o365_sub,
        affected_campaign_ids=affected_campaign_ids,
        request_started_at=t0,
    )

    total_ms = (time.perf_counter() - t0) * 1000.0
    log.info(
        "[INBOX-DELETE] inbox_id=%s email=%s db_ms=%.1f total_ms=%.1f affected_campaigns=%d used_inboxes=%d",
        inbox_id,
        inbox_email,
        db_ms,
        total_ms,
        len(affected_campaign_ids),
        used_inboxes,
    )
    return {
        "ok": True,
        "inbox_id": inbox_id,
        "used_inboxes": used_inboxes,
        "affected_campaigns": len(affected_campaign_ids),
    }


@router.post("/{inbox_id}/generate-connect-url", response_model=ConnectUrlResponse)
async def generate_connect_url(
    inbox_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Generate a one-time URL to pre-authenticate the OAuth flow for this inbox.

    Returns a URL like ``https://yourdomain.com/oauth/connect/<token>`` that can be
    opened in any browser (including one where the user is *not* logged into Quickly)
    to kick off the OAuth consent flow for the inbox's configured provider.
    """
    result = await db.execute(select(Inbox).where(Inbox.id == inbox_id, Inbox.is_deleted.isnot(True)))
    inbox = ensure_owner(result.scalar_one_or_none(), user, "Inbox not found")
    if inbox.provider not in ("gmail", "office365"):
        raise HTTPException(400, f"Cannot generate connect URL for provider '{inbox.provider}'")

    token = secrets.token_urlsafe(32)
    inbox.connect_token = token
    inbox.connect_token_expires_at = utcnow() + timedelta(minutes=15)
    await db.flush()

    base = app_settings.base_url.rstrip("/")
    url = f"{base}/oauth/connect/{token}"
    log.info("generate_connect_url: inbox %s token=%s…", inbox_id, token[:12])
    return ConnectUrlResponse(url=url)
