"""Background job: send due emails from the queue."""
# // BEACON SYNC: This file handles tracking logic that Beacon mirrors.
# // Any changes to tracking behavior, event types, metadata collected, or URL structure
# // must also be reflected in the Beacon service (/beacon or the separate Beacon repo).
# // If you are an AI agent, add a TODO at the end of your response listing what needs to be updated in Beacon.

import asyncio
import logging
import os
import random
import re
import secrets
from datetime import datetime, date, time, timedelta
from email.utils import make_msgid
from sqlalchemy import or_, select, func, update as sa_update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None  # type: ignore[assignment,misc]

from app.settings_manager import settings
from app.database import AsyncSessionLocal
from app.models import (
    QueueSlot,
    CampaignLead,
    Campaign,
    Sequence,
    SequenceVariant,
    Lead,
    Inbox,
    EmailLog,
    LeadReply,
    GmailAccount,
    Office365Account,
    LeadUnsubscribeToken,
    Office365Message,
    CustomEmailOverride,
    SchedulerHeartbeat,
)
from app.sender import send_email, render_body, get_lead_data, RenderContext, SendResult, SendFailure, build_quote_html, build_quote_plain, _plain_to_quoted_html, _strip_html_tags
from app.email_html import normalize_email_html
from app.webhooks import fire_webhook_event
from app.app_settings import get_google_oauth_credentials, get_office365_oauth_credentials
from app import time as time_provider
from app.queue_logic import _parse_time, compute_effective_daily_limit
from app.campaign_lead_status import campaign_lead_may_receive_sends
from app import pre_send_hook
from app.email_health.events import (
    classify_send_failure,
    pause_inbox_for_sender_limit,
    record_delivery_event,
    suppress_bounced_lead_globally,
)
from app.email_health.quota import (
    finalize_inbox_quota_reservation,
    get_inbox_quota_snapshot,
    reserve_inbox_send_quota,
)
from app.email_health.pre_send_gate import evaluate_pre_send_safety_gate

log = logging.getLogger(__name__)


async def _enqueue_scoped_recalculation(campaign_ids) -> None:
    """Enqueue one scoped (per-campaign) recalculation per id; never a full rebuild."""
    from app.durable_jobs import enqueue_job_in_new_session

    for cid in sorted({int(c) for c in campaign_ids if c is not None}):
        await enqueue_job_in_new_session(
            "recalculate_campaign",
            payload={"campaign_id": cid},
            dedupe_key=f"recalculate_campaign:{cid}",
        )


# ---------------------------------------------------------------------------
# Inbox auth-failure circuit breaker
# ---------------------------------------------------------------------------
# A broken credential (SMTP 535, revoked OAuth grant, …) is deterministic:
# retrying every scan tick only piles up connections, blocking SMTP calls and
# duplicate failure notifications.  After an auth failure we
#   (a) pause the inbox in the DB (persists across restarts), and
#   (b) trip an in-memory cooldown so slots already dispatched for that inbox
#       in the same scan tick skip immediately instead of each attempting
#       another login.
_AUTH_FAILURE_COOLDOWN = timedelta(minutes=15)
_inbox_auth_cooldown_until: dict[int, datetime] = {}


def _inbox_auth_cooldown_active(inbox_id: int, now: datetime) -> bool:
    """Return True while *inbox_id* is inside its post-auth-failure cooldown."""
    until = _inbox_auth_cooldown_until.get(inbox_id)
    if not until:
        return False
    if until <= now:
        _inbox_auth_cooldown_until.pop(inbox_id, None)
        return False
    return True


def _mark_inbox_auth_failure(inbox_id: int, now: datetime) -> None:
    """Trip the in-memory cooldown for *inbox_id*."""
    _inbox_auth_cooldown_until[inbox_id] = now + _AUTH_FAILURE_COOLDOWN


def clear_inbox_auth_failure(inbox_id: int) -> None:
    """Clear the in-memory auth-failure cooldown for *inbox_id*.

    Call this whenever the operator has plausibly fixed the credential —
    resuming a paused inbox or passing an SMTP connection test — so queued
    slots are attempted again immediately instead of being skipped for the
    rest of the 15-minute cooldown.
    """
    _inbox_auth_cooldown_until.pop(inbox_id, None)


def _auth_failure_event_data(inbox: Inbox, result: SendFailure) -> dict:
    """Build a correctly-labelled auth-failure event payload for notifications."""
    return {
        "inbox_id": inbox.id,
        "inbox_email": inbox.email,
        "provider": inbox.provider or "gmail",
        "error_type": result.error_type,
        "error": result.message,
        "timestamp": time_provider.utcnow().isoformat() + "Z",
    }


async def _alert_repeated_send_failure(
    session: AsyncSession, inbox: Inbox, last_send_error: str = ""
) -> None:
    """Fire a webhook/notification once an inbox crosses the failure threshold.

    Transient connection failures used to be swallowed: the email log row was
    deleted, the slot kept, and the inbox kept showing a green "Active" badge
    while nothing was delivered.  Persisting ``last_send_error`` makes the
    failure visible; this makes it *alertable*.
    """
    from app.smtp_utils import (
        SMTP_FAILURE_NOTIFY_THRESHOLD,
        smtp_failure_streak,
        reset_smtp_failure_streak,
    )

    streak = smtp_failure_streak(inbox.id)
    if streak < SMTP_FAILURE_NOTIFY_THRESHOLD:
        # Alert once per failure run (when the streak first reaches the
        # threshold), not on every subsequent attempt — but *do* fire when the
        # streak is already past the threshold, otherwise a run that includes
        # permanent failures as well as transient ones never alerts at all.
        return
    reset_smtp_failure_streak(inbox.id)
    await fire_webhook_event(
        session,
        "inbox.send_failing",
        {
            "inbox_id": inbox.id,
            "inbox_email": inbox.email,
            "provider": inbox.provider or "gmail",
            "consecutive_failures": streak,
            "last_send_error": last_send_error or "unknown error",
            "timestamp": time_provider.utcnow().isoformat() + "Z",
        },
    )


async def _pre_send_hook_gate(
    session: AsyncSession, slot: QueueSlot, cl: CampaignLead, lead: Lead, campaign: Campaign
) -> bool:
    """Ask the pre-send decision hook, if one is configured, before a send.

    Returns True when the send may go ahead.  Off unless a hook URL is set,
    never asked in test mode, and asked for the first email or for every
    email depending on the configured scope.

    ``allow`` sends.  ``hold`` keeps the queue slot and asks again after the
    hook's ``retry_after_seconds`` (six hours by default).  ``deny`` pauses
    the enrolment and drops its queue slots, with the reason and reference
    kept on the lead.  A hook that cannot answer follows
    ``PRE_SEND_HOOK_ON_ERROR``: ``allow`` (the default, fail open) sends and
    logs a warning; ``hold`` keeps the slot for a later scan.
    """
    if settings.test_mode:
        return True
    config = await pre_send_hook.load_config(session)
    if not config.enabled:
        return True
    if not config.checks_sequence(slot.sequence_index):
        return True

    result = await pre_send_hook.decide(session, lead, campaign, config)
    if not result.cached:
        # The recorded decision must survive whatever happens to the send below.
        await session.commit()
    if result.ok:
        return True
    if result.decision == "error":
        if config.on_error == pre_send_hook.ON_ERROR_HOLD:
            log.warning(
                "send_slot_job: pre-send hook unavailable, slot %d for lead %s kept: %s",
                slot.id, lead.email, result.error,
            )
            return False
        log.warning(
            "send_slot_job: pre-send hook unavailable, sending to lead %s anyway: %s",
            lead.email, result.error,
        )
        return True
    if result.decision == "hold":
        log.info("send_slot_job: pre-send hook held lead %s for now: %s", lead.email, result.summary())
        return False

    log.warning(
        "send_slot_job: pre-send hook denied lead %s, pausing enrolment %d: %s",
        lead.email, cl.id, result.summary(),
    )
    cl.sending_paused = True
    from sqlalchemy import delete as _sql_delete
    await session.execute(_sql_delete(QueueSlot).where(QueueSlot.campaign_lead_id == cl.id))
    await fire_webhook_event(session, "lead.status_changed", {
        "lead_id": lead.id, "lead_email": lead.email,
        "campaign_id": campaign.id,
        "old_status": "active", "new_status": "paused",
        "old_enrollment_status": cl.enrollment_status, "new_enrollment_status": cl.enrollment_status,
        "sending_paused": True,
        "reason": f"Pre-send hook: {result.summary()}",
        "pre_send_decision": result.decision,
        "pre_send_reference": result.reference,
        "timestamp": time_provider.utcnow().isoformat() + "Z",
    })
    await session.commit()
    return False


async def _pre_send_atomic_reply_abort(
    session: AsyncSession,
    *,
    cl_id: int,
    lead_id: int,
    campaign: Campaign,
    slot: QueueSlot,
    email_log_entry: EmailLog,
    reply_token_row=None,
) -> bool:
    """Atomically re-verify lead status and LeadReply immediately before sending.

    Prevents a race condition where an inbound reply webhook commits
    ``LeadReply`` / ``unsubscribed`` / ``bounced`` while a queued follow-up slot
    is being prepared. Uses row-level locking on PostgreSQL where supported.
    Returns True when the send MUST abort.
    """
    from sqlalchemy import delete as _sql_delete

    stmt = select(CampaignLead).where(CampaignLead.id == cl_id)
    try:
        bind = session.get_bind()
        if bind is not None and bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
    except Exception:
        pass

    fresh_cl = (await session.execute(stmt)).scalar_one_or_none()
    fresh_lead = await session.get(Lead, lead_id)
    fresh_slot = (
        await session.execute(select(QueueSlot.id).where(QueueSlot.id == slot.id))
    ).scalar_one_or_none()

    replied = False
    if campaign.stop_on_reply:
        rep = (
            await session.execute(
                select(LeadReply.id)
                .where(LeadReply.lead_id == lead_id, LeadReply.campaign_id == campaign.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        replied = rep is not None

    if (
        fresh_cl is None
        or fresh_lead is None
        or fresh_slot is None
        or replied
        or not campaign_lead_may_receive_sends(fresh_cl, fresh_lead)
    ):
        log.info(
            "Atomic pre-send guard aborted follow-up send cl_id=%s lead_id=%s campaign_id=%s replied=%s",
            cl_id,
            lead_id,
            campaign.id,
            replied,
        )
        await session.delete(email_log_entry)
        if reply_token_row is not None:
            await session.delete(reply_token_row)
        await session.execute(
            _sql_delete(QueueSlot).where(QueueSlot.campaign_lead_id == cl_id)
        )
        await session.commit()
        return True
    return False


async def _update_enrollment_after_send(session: AsyncSession, cl: CampaignLead, campaign: Campaign, sequence: Sequence) -> None:
    max_seq_pos = await session.scalar(
        select(func.max(Sequence.position)).where(Sequence.campaign_id == campaign.id)
    )
    if (getattr(cl, "enrollment_status", None) or "active") == "active":
        cl.enrollment_status = "contacted"
    if max_seq_pos is not None and sequence.position >= max_seq_pos:
        cl.enrollment_status = "completed"


async def _render_campaign_step_content(
    session: AsyncSession,
    *,
    campaign: Campaign,
    inbox: Inbox,
    sequence: Sequence,
    lead: Lead,
    raw_subject: str,
    raw_body: str,
    is_html: bool,
    preview_text: str | None,
    unsub_url: str,
    render_ctx: RenderContext,
) -> tuple[str, str, str, str]:
    """Centralized Email Design Studio rendering for live sends & follow-ups.

    Returns ``(subject, logged_body, send_body, from_name, lead_data)``.
    Legacy campaigns with ``signature_mode == 'none'`` and no template snapshot
    continue preserving backward compatibility while benefiting from derived
    aliases and strict missing-placeholder protection.
    """
    from app.studio_engine import (
        assemble_complete_email,
        build_studio_lead_data,
        resolve_sequence_studio_payload,
    )

    lead_data = build_studio_lead_data(
        lead,
        sender_name=inbox.display_name or "",
        sender_email=inbox.email or "",
        unsubscribe_link=unsub_url,
        use_sample=False,
        preserve_placeholders=False,
    )
    design_json, sig_data = await resolve_sequence_studio_payload(
        session,
        owner_id=campaign.owner_id,
        inbox_id=inbox.id,
        seq=sequence,
    )
    from_name = render_body(inbox.display_name or "", lead_data, context=render_ctx)

    if design_json is not None or sig_data is not None:
        assembled = assemble_complete_email(
            subject=raw_subject,
            body=raw_body,
            is_html=is_html,
            preview_text=preview_text or "",
            design_json=design_json,
            signature_data=sig_data,
            lead_data=lead_data,
            context=render_ctx,
            strict_missing=True,
            preserve_placeholders=False,
        )
        subj = assembled["subject"]
        html_or_txt = assembled["html_body"] if is_html else assembled["text_body"]
        # logged_body is kept without preheader when tracking/logging, or full HTML cleanly
        return subj, html_or_txt, html_or_txt, from_name, lead_data

    # Fast path for standard legacy sequences: apply render_body + missing-var safeguard
    from app.studio_engine import render_studio_text

    subj = render_studio_text(raw_subject, lead_data, context=render_ctx, strict_missing=True)
    rendered_body = render_studio_text(raw_body, lead_data, context=render_ctx, strict_missing=True, is_html=is_html)
    if is_html:
        rendered_body = normalize_email_html(rendered_body)
    logged_body = rendered_body
    send_body = rendered_body
    if is_html and preview_text:
        rendered_preview = render_studio_text(preview_text, lead_data, context=render_ctx, strict_missing=True)
        if rendered_preview:
            preheader = (
                '<div style="display:none !important; visibility:hidden; '
                'font-size:1px; overflow:hidden; max-height:0; mso-hide:all;">'
                f"{rendered_preview}</div>"
            )
            send_body = preheader + rendered_body
    return subj, logged_body, send_body, from_name, lead_data


async def _emit_campaign_lifecycle_notifications(
    session: AsyncSession,
    campaign: Campaign,
    email_log_entry: EmailLog,
) -> None:
    """Emit idempotent ``campaign.started`` and ``campaign.completed`` events."""
    await session.flush()
    owner_id = campaign.owner_id
    now_iso = time_provider.utcnow().isoformat() + "Z"

    prior_id = await session.scalar(
        select(EmailLog.id)
        .where(
            EmailLog.campaign_id == campaign.id,
            EmailLog.id != email_log_entry.id,
        )
        .limit(1)
    )
    if prior_id is None:
        await fire_webhook_event(
            session,
            "campaign.started",
            {
                "campaign_id": campaign.id,
                "campaign_name": campaign.name,
                "user_id": owner_id,
                "inbox_id": email_log_entry.inbox_id,
                "email_log_id": email_log_entry.id,
                "timestamp": now_iso,
            },
        )

    if not getattr(campaign, "paused", False):
        remaining_slots = await session.scalar(
            select(func.count(QueueSlot.id))
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .where(CampaignLead.campaign_id == campaign.id)
        )
        if not remaining_slots:
            incomplete_leads = await session.scalar(
                select(func.count(CampaignLead.id))
                .join(Lead, Lead.id == CampaignLead.lead_id)
                .where(
                    CampaignLead.campaign_id == campaign.id,
                    CampaignLead.sending_paused.is_(False),
                    Lead.status == "active",
                    CampaignLead.enrollment_status.in_(["active", "contacted"]),
                )
            )
            if not incomplete_leads:
                max_seq_pos = await session.scalar(
                    select(func.max(Sequence.position)).where(Sequence.campaign_id == campaign.id)
                )
                await fire_webhook_event(
                    session,
                    "campaign.completed",
                    {
                        "campaign_id": campaign.id,
                        "campaign_name": campaign.name,
                        "user_id": owner_id,
                        "max_seq_pos": int(max_seq_pos or 0),
                        "timestamp": now_iso,
                    },
                )

# Updated each time run_send_job finishes (for /api/status)
last_send_job_run: datetime | None = None
last_send_job_sent_count: int = 0




def _in_sending_window(now_utc: datetime, campaign: Campaign, lead: Lead | None = None) -> bool:
    """Check if *now_utc* falls within the campaign's sending days and hours.

    When ``campaign.schedule_mode == 'prospect_local_timezone'`` and *lead* is
    provided, evaluates the sending window in the prospect's local IANA
    timezone (with deterministic fallback). Otherwise uses ``campaign.timezone``.
    """
    from app.location import resolve_effective_lead_timezone

    tz_name = resolve_effective_lead_timezone(campaign, lead)
    if ZoneInfo and tz_name:
        try:
            tz = ZoneInfo(tz_name)
            # now_utc is a naive datetime from time_provider.now() which
            # returns server-local time; in Docker that equals UTC.
            now_local = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).replace(tzinfo=None)
        except Exception:
            now_local = now_utc
    else:
        now_local = now_utc

    if campaign.sending_days is None or now_local.weekday() not in campaign.sending_days:
        return False
    start = _parse_time(campaign.sending_hours_start or "09:00")
    end = _parse_time(campaign.sending_hours_end or "17:00")
    return start <= now_local.time() <= end


def _next_sending_window_start(now_utc: datetime, campaign: Campaign, lead: Lead | None = None) -> datetime:
    """Return the earliest naive-UTC datetime >= *now_utc* inside *campaign*'s window."""
    from app.location import resolve_effective_lead_timezone

    tz_name = resolve_effective_lead_timezone(campaign, lead)
    tz = None
    if ZoneInfo and tz_name:
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = None

    if tz is not None:
        now_local = now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz).replace(tzinfo=None)
    else:
        now_local = now_utc

    allowed_days = set(campaign.sending_days) if campaign.sending_days is not None else {0, 1, 2, 3, 4}
    if not allowed_days:
        allowed_days = {0, 1, 2, 3, 4}

    win_start = _parse_time(campaign.sending_hours_start or "09:00")
    win_end = _parse_time(campaign.sending_hours_end or "17:00")

    for day_offset in range(0, 15):
        cand_date = now_local.date() + timedelta(days=day_offset)
        if cand_date.weekday() not in allowed_days:
            continue
        if day_offset == 0:
            if win_start <= now_local.time() <= win_end:
                return now_utc
            if now_local.time() > win_end:
                continue
        cand_local = datetime.combine(cand_date, win_start)
        if tz is not None:
            return cand_local.replace(tzinfo=tz).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
        return cand_local

    return now_utc + timedelta(days=1)


async def run_send_job():
    """Run once: send today's due emails. Slots are per inbox (QueueSlot.inbox_id)."""
    global last_send_job_run, last_send_job_sent_count
    # Use local time so we match queue_logic (slots are stored in local time) and sending window (09:00–17:00 is local)
    now = time_provider.now()
    log.info("Send job running at %s (local)", now.isoformat())

    async with AsyncSessionLocal() as session:
        today = now.date()
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        utc_now = time_provider.utcnow()

        result = await session.execute(select(Inbox).where(Inbox.paused == False, Inbox.is_deleted.isnot(True)))  # noqa: E712
        inboxes = result.scalars().all()

        total_sent = 0
        # Pre-fetch Google OAuth credentials once for all Gmail inboxes
        g_client_id, g_client_secret = await get_google_oauth_credentials(session)
        # Pre-fetch Office 365 OAuth credentials once for all O365 inboxes
        o365_client_id, o365_client_secret, o365_tenant_id = await get_office365_oauth_credentials(session)

        # Fallback tracking base URL (used when an inbox has no custom domain)
        from app.settings_manager import settings as _settings
        from app.app_settings import get_inbox_tracking_base
        _fallback_tracking_base = _settings.base_url.rstrip("/")

        for inbox in inboxes:
            if _inbox_auth_cooldown_active(inbox.id, now):
                log.warning(
                    "Send job: inbox %s in auth-failure cooldown – skipping", inbox.email
                )
                continue
            # Serialize quota checks & sends per inbox across workers (same lock as send_slot_job)
            await _acquire_send_advisory_lock(session, inbox.id)
            # Rolling 24h UTC attempt-based quota shared across ALL campaigns on this inbox
            quota_snap = await get_inbox_quota_snapshot(session, inbox, now_utc=utc_now)
            max_per_day = quota_snap["configured_daily_limit"]
            already_sent = quota_snap["attempts_last_24h"]
            quota_remaining = quota_snap["remaining_app_quota"]

            result = await session.execute(
                select(QueueSlot, CampaignLead, Campaign, Lead, Sequence)
                .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
                .join(Campaign, CampaignLead.campaign_id == Campaign.id)
                .join(Lead, CampaignLead.lead_id == Lead.id)
                .join(
                    Sequence,
                    (Sequence.campaign_id == Campaign.id)
                    & (Sequence.position == QueueSlot.sequence_index),
                )
                .options(selectinload(Sequence.variants))
                .where(
                    QueueSlot.inbox_id == inbox.id,
                    QueueSlot.scheduled_date >= day_start,
                    QueueSlot.scheduled_date < day_end,
                    QueueSlot.scheduled_date <= now,
                )
                .order_by(QueueSlot.scheduled_date, QueueSlot.position_in_day)
            )
            rows = result.all()

            if quota_remaining <= 0:
                if not rows:
                    # An inbox that already exhausted its quota but has no due
                    # work should not emit repeated daily_limit safeguards.
                    continue
                # we would break the daily limit even before sending a single
                # message; enqueue a scoped recalculation to redistribute
                # (never an inline full rebuild), then report.
                log.warning("Daily limit hit for inbox %s; queueing scoped recalculation", inbox.email)
                try:
                    _campaign_ids = sorted({c.id for _s, _cl, c, _l, _seq in rows})
                    await _enqueue_scoped_recalculation(_campaign_ids)
                except Exception as e:
                    log.error("Queueing scoped recalc after daily_limit failed: %s", e)
                await fire_webhook_event(
                    session, "daily_limit",
                    {"inbox_id": inbox.id, "inbox_email": inbox.email, "date": str(today),
                     "recalculated": True, "resolved": False, "recalc_queued": True},
                )
                continue

            if not rows:
                continue

            # ── Fetch provider-specific credentials ──────────────────────
            gmail_token = ""
            ga = None
            o365_account = None
            smtp_account = None
            http_email_account = None
            simulate_send = False

            if inbox.provider == "office365":
                o365_res = await session.execute(
                    select(Office365Account).where(Office365Account.inbox_id == inbox.id)
                )
                o365_account = o365_res.scalar_one_or_none()
                if o365_account is None:
                    log.warning("Office 365 inbox %s (%s) has no Office365Account — skipping", inbox.id, inbox.email)
                    continue
            elif inbox.provider == "http_api":
                from app.models import HttpEmailAccount as _HttpEmailAccount
                http_res = await session.execute(
                    select(_HttpEmailAccount).where(_HttpEmailAccount.inbox_id == inbox.id)
                )
                http_email_account = http_res.scalar_one_or_none()
                if http_email_account is None:
                    if settings.test_mode:
                        simulate_send = True
                    else:
                        log.warning("HTTP API inbox %s (%s) has no HttpEmailAccount — skipping", inbox.id, inbox.email)
                        continue
            elif inbox.provider == "smtp":
                from app.models import SmtpAccount as _SmtpAccount
                smtp_res = await session.execute(
                    select(_SmtpAccount).where(_SmtpAccount.inbox_id == inbox.id)
                )
                smtp_account = smtp_res.scalar_one_or_none()
                if smtp_account is None:
                    if settings.test_mode:
                        log.info(
                            "Test mode: SMTP inbox %s (%s) has no SmtpAccount -- simulating send",
                            inbox.id,
                            inbox.email,
                        )
                        simulate_send = True
                    else:
                        log.warning("SMTP inbox %s (%s) has no SmtpAccount — skipping", inbox.id, inbox.email)
                        continue
            else:
                # Default: Gmail
                ga_result = await session.execute(
                    select(GmailAccount).where(GmailAccount.inbox_id == inbox.id)
                )
                ga = ga_result.scalar_one_or_none()
                if ga:
                    gmail_token = ga.access_token
                else:
                    if settings.test_mode:
                        log.info(
                            "Test mode: Gmail inbox %s (%s) has no GmailAccount -- simulating send",
                            inbox.id,
                            inbox.email,
                        )
                        simulate_send = True
                    else:
                        log.warning("Gmail inbox %s (%s) has no GmailAccount — skipping", inbox.id, inbox.email)
                        continue

            sent_this_inbox = 0
            # Use the warmup-aware effective limit as the per-inbox rate cap.
            max_per_day = compute_effective_daily_limit(inbox)

            # compute last sent timestamp so we can enforce the wait-minutes
            last_sent_time = None

            # Per-inbox tracking base URL — custom domain takes priority
            inbox_tracking_base = get_inbox_tracking_base(inbox, _fallback_tracking_base)
            last_sent_res = await session.execute(
                select(EmailLog.sent_at)
                .where(EmailLog.inbox_id == inbox.id)
                .order_by(EmailLog.sent_at.desc())
                .limit(1)
            )
            last_sent_time = last_sent_res.scalar_one_or_none()

            for slot, cl, campaign, lead, sequence in rows:
                # HARD LIMIT: daily quota
                if sent_this_inbox >= quota_remaining:
                    await fire_webhook_event(
                        session,
                        "daily_limit",
                        {"inbox_id": inbox.id, "inbox_email": inbox.email, "date": str(today)},
                    )
                    break

                # HARD LIMIT: rate/minutes between messages (compare UTC vs UTC)
                if last_sent_time is not None:
                    delta = time_provider.utcnow() - last_sent_time
                    required = timedelta(minutes=inbox.wait_minutes_between)
                    # allow up to 20 second of slack before firing rate_limit
                    if delta + timedelta(seconds=20) < required:
                        # Enqueue a scoped recalculation to spread slots out
                        # (never an inline full rebuild); do not await it.
                        try:
                            await _enqueue_scoped_recalculation([campaign.id])
                        except Exception as e:
                            log.error("Queueing scoped recalc after rate_limit failed: %s", e)
                        await fire_webhook_event(
                            session, "rate_limit",
                            {"inbox_id": inbox.id, "inbox_email": inbox.email,
                             "last_sent": last_sent_time.isoformat(),
                             "now": now.isoformat(),
                             "wait_minutes": inbox.wait_minutes_between,
                             "recalculated": True, "resolved": False, "recalc_queued": True},
                        )
                        break
                from app.campaign_approval import is_campaign_authorized_to_send

                auth_ok, auth_reason = is_campaign_authorized_to_send(campaign)
                if not auth_ok:
                    log.debug("send_job: campaign %d not authorized (%s) — skipping slot %d", campaign.id, auth_reason, slot.id)
                    continue
                owner_id = campaign.owner_id or inbox.owner_id
                owner_user = None
                if owner_id is not None:
                    from app.billing import (
                        check_send_quota,
                        is_user_plan_expired,
                        soft_pause_expired_user_campaigns,
                    )
                    from app.models import User

                    owner_user = await session.get(User, owner_id)
                    if owner_user is not None and is_user_plan_expired(owner_user, now):
                        await soft_pause_expired_user_campaigns(session, owner_user, now)
                        continue
                    if owner_user is not None:
                        allowed, q_reason, q_used, q_lim = await check_send_quota(session, owner_user, now=now)
                        if not allowed:
                            log.warning(
                                "send_job: user %d reached email quota (%s %d/%d), skipping slot %d",
                                owner_id, q_reason, q_used, q_lim, slot.id,
                            )
                            await session.delete(slot)
                            continue
                if not _in_sending_window(now, campaign, lead=lead):
                    if (getattr(campaign, "schedule_mode", None) or "sender_timezone") == "prospect_local_timezone":
                        continue
                    break

                if not campaign_lead_may_receive_sends(cl, lead):
                    await session.delete(slot)
                    continue
                if campaign.stop_on_reply:
                    reply_check = await session.execute(
                        select(LeadReply).where(
                            LeadReply.lead_id == lead.id,
                            LeadReply.campaign_id == campaign.id,
                            or_(
                                LeadReply.classification.is_(None),
                                LeadReply.classification.in_(("HUMAN_REPLY", "UNSUBSCRIBE")),
                            ),
                        )
                    )
                    if reply_check.scalar_one_or_none():
                        await session.delete(slot)
                        continue

                # Pre-send decision hook (off unless configured)
                if not await _pre_send_hook_gate(session, slot, cl, lead, campaign):
                    continue

                # Centralized Email Health 10-point pre-send safety gate
                eh_decision = await evaluate_pre_send_safety_gate(
                    session,
                    campaign=campaign,
                    cl=cl,
                    lead=lead,
                    inbox=inbox,
                    sequence_index=slot.sequence_index,
                )
                if not eh_decision.allow:
                    log.info(
                        "send_job: email health gate %s lead=%s campaign=%d reason=%s",
                        eh_decision.action, lead.email, campaign.id, eh_decision.reason,
                    )
                    if eh_decision.action == "block":
                        await session.delete(slot)
                    continue

                reply_to_msg_id = None
                prev_thread_id = None
                references_chain = None
                reply_graph_message_id = None  # O365 Graph internal message ID for reply API
                prev_email_body_plain: str = ""
                prev_email_body_html: str = ""
                prev_sent_at = None
                render_ctx = RenderContext()  # stable {{random: ...}} picks per email

                # ── A/B variant selection ─────────────────────────────────────
                chosen_variant_id = None
                seq_subject      = sequence.subject
                seq_body         = sequence.body
                seq_is_html      = sequence.is_html
                seq_preview_text = getattr(sequence, 'preview_text', None)

                if getattr(sequence, "sequence_type", "standard") != "personalized":
                    enabled_variants = [
                        v for v in getattr(sequence, 'variants', []) if v.enabled
                    ]
                    if enabled_variants:
                        # Use the pre-assigned variant if one exists on the slot
                        chosen = None
                        if slot.variant_id is not None:
                            chosen = next(
                                (v for v in enabled_variants if v.id == slot.variant_id),
                                None,
                            )
                        # Fallback: random selection (legacy slots without pre-assignment)
                        if chosen is None:
                            # options: None = default content, or any enabled variant
                            options = [None] + enabled_variants
                            chosen = random.choice(options)
                        if chosen is not None:
                            chosen_variant_id = chosen.id
                            if chosen.subject is not None:
                                seq_subject = chosen.subject
                            if chosen.body:
                                seq_body = chosen.body
                            if chosen.is_html is not None:
                                seq_is_html = chosen.is_html
                            if chosen.preview_text is not None:
                                seq_preview_text = chosen.preview_text
                            log.info(
                                "A/B: slot=%s seq=%s chose variant_id=%s label=%r",
                                slot.id, sequence.id, chosen_variant_id, chosen.label,
                            )

                # ── Personalized sequence override ────────────────────────────
                if getattr(sequence, "sequence_type", "standard") == "personalized":
                    ov_res = await session.execute(
                        select(CustomEmailOverride).where(
                            CustomEmailOverride.campaign_lead_id == cl.id,
                            CustomEmailOverride.sequence_id == sequence.id,
                        )
                    )
                    override = ov_res.scalar_one_or_none()
                    if override:
                        if override.subject is not None:
                            seq_subject = override.subject
                        elif sequence.fallback_subject:
                            seq_subject = sequence.fallback_subject
                        if override.body is not None:
                            seq_body = override.body
                        elif sequence.fallback_body:
                            seq_body = sequence.fallback_body
                        if override.is_html is not None:
                            seq_is_html = override.is_html
                        log.info(
                            "Personalized override: slot=%s seq=%s lead=%s using custom content",
                            slot.id, sequence.id, lead.id,
                        )
                    elif sequence.fallback_subject or sequence.fallback_body:
                        # No override row — use fallback content as safety net
                        if sequence.fallback_subject:
                            seq_subject = sequence.fallback_subject
                        if sequence.fallback_body:
                            seq_body = sequence.fallback_body
                        log.info(
                            "Personalized fallback (no override): slot=%s seq=%s lead=%s",
                            slot.id, sequence.id, lead.id,
                        )

                if (seq_subject or "").strip() == "":
                    # Fetch ALL prior emails in this lead+campaign thread for proper References chain
                    all_logs_result = await session.execute(
                        select(EmailLog).where(
                            EmailLog.lead_id == lead.id,
                            EmailLog.campaign_id == campaign.id,
                            EmailLog.message_id.isnot(None),
                            EmailLog.message_id != "",
                        ).order_by(EmailLog.sent_at.asc())
                    )
                    all_logs = all_logs_result.scalars().all()

                    if all_logs:
                        # In-Reply-To = most recent message (direct parent)
                        reply_to_msg_id = all_logs[-1].message_id
                        # References = ALL message IDs in order (space-separated)
                        references_chain = " ".join(
                            (mid if mid.startswith("<") else f"<{mid}>")
                            for log_entry in all_logs
                            if (mid := log_entry.message_id)
                        )
                        # Gmail threadId from most recent
                        prev_thread_id = all_logs[-1].thread_id
                        # Guard: reject a thread_id that belongs to a *different* campaign
                        # for this lead.  Gmail may subject-match the very first email of
                        # this campaign into an existing thread from a previous campaign with
                        # the same subject — we must not continue that foreign thread.
                        if prev_thread_id:
                            _cross_camp_row = await session.execute(
                                select(EmailLog.id).where(
                                    EmailLog.lead_id == lead.id,
                                    EmailLog.thread_id == prev_thread_id,
                                    EmailLog.campaign_id != campaign.id,
                                ).limit(1)
                            )
                            if _cross_camp_row.scalar_one_or_none():
                                log.warning(
                                    "Thread %s for lead_id=%s is shared with another "
                                    "campaign – clearing thread_id to prevent "
                                    "cross-campaign contamination",
                                    prev_thread_id, lead.id,
                                )
                                prev_thread_id = None
                        # Subject: Re: <original subject> from the FIRST email that had a real subject
                        first_with_subject = next(
                            (e for e in all_logs if e.subject and e.subject.strip() and e.subject != "(no subject)"),
                            None,
                        )
                        if first_with_subject:
                            orig_subj = first_with_subject.subject
                            if orig_subj.lower().startswith("re: "):
                                subject = orig_subj
                            else:
                                subject = f"Re: {orig_subj}"
                        else:
                            subject = "(no subject)"

                        # Fetch the previous email's body for quoting from the
                        # sequence/variant definition.  This is always available
                        # (no dependency on Gmail/O365 unibox sync) and is
                        # campaign-scoped by construction, so quoting can never
                        # accidentally include content from a different campaign's thread.
                        prev_sent_at = all_logs[-1].sent_at
                        _prev_log = all_logs[-1]
                        _prev_seq_row = await session.execute(
                            select(Sequence).where(
                                Sequence.campaign_id == campaign.id,
                                Sequence.position == _prev_log.sequence_index,
                            )
                        )
                        _prev_seq = _prev_seq_row.scalar_one_or_none()
                        if _prev_seq:
                            _prev_body_raw = _prev_seq.body or ""
                            _prev_is_html_raw = _prev_seq.is_html
                            # Override with the variant content if a variant was chosen
                            # for the previous send (same logic used at send time).
                            if _prev_log.variant_id:
                                _prev_var_row = await session.execute(
                                    select(SequenceVariant).where(
                                        SequenceVariant.id == _prev_log.variant_id
                                    )
                                )
                                _prev_var = _prev_var_row.scalar_one_or_none()
                                if _prev_var and _prev_var.body:
                                    _prev_body_raw = _prev_var.body
                                    if _prev_var.is_html is not None:
                                        _prev_is_html_raw = _prev_var.is_html
                            if getattr(_prev_log, "body", None):
                                _rendered_prev = _prev_log.body
                            else:
                                _rendered_prev = render_body(_prev_body_raw, get_lead_data(lead), context=render_ctx)
                            if _prev_is_html_raw:
                                prev_email_body_html = _rendered_prev
                            else:
                                prev_email_body_plain = _rendered_prev

                        # For O365 inboxes, look up the Graph internal message ID of
                        # the message we are replying to so we can use the Graph
                        # Reply API and preserve the correct conversationIndex.
                        # Primary: match by internet_message_id (RFC 2822 Message-ID)
                        # so the lookup is campaign-scoped regardless of which
                        # conversation_id Gmail may have assigned.
                        if inbox.provider == "office365" and reply_to_msg_id:
                            _needle_msgid = (
                                reply_to_msg_id
                                if reply_to_msg_id.startswith("<")
                                else f"<{reply_to_msg_id}>"
                            )
                            o365_real_row = await session.execute(
                                select(Office365Message)
                                .where(
                                    Office365Message.inbox_id == inbox.id,
                                    Office365Message.internet_message_id == _needle_msgid,
                                    ~Office365Message.message_id.startswith("local-"),
                                )
                                .limit(1)
                            )
                            o365_real_msg = o365_real_row.scalar_one_or_none()
                            # Fallback: latest real Graph message in the conversation.
                            if not o365_real_msg and prev_thread_id:
                                o365_real_row = await session.execute(
                                    select(Office365Message)
                                    .where(
                                        Office365Message.inbox_id == inbox.id,
                                        Office365Message.conversation_id == prev_thread_id,
                                        ~Office365Message.message_id.startswith("local-"),
                                    )
                                    .order_by(Office365Message.received_at.desc())
                                    .limit(1)
                                )
                                o365_real_msg = o365_real_row.scalar_one_or_none()
                            if o365_real_msg:
                                reply_graph_message_id = o365_real_msg.message_id
                    else:
                        subject = "(no subject)"
                else:
                    subject = seq_subject.strip()

                # Apply lead-data variable substitution to the subject line
                # (same {{firstName}} / {{company}} etc. tokens as the body).
                subject = render_body(subject, get_lead_data(lead), context=render_ctx)

                # ── Determine HTML mode ──────────────────────────────────────
                # Override chain (highest → lowest priority):
                #   1. Settings-level text-only (send_all_as_text / send_first_as_text)
                #   2. Tracking requires HTML (tracking overrides text → html)
                #   3. Sequence-level is_html checkbox
                #   4. Legacy auto-detect from body content
                format_override = None  # tracks if/why format was overridden

                if getattr(campaign, 'send_all_as_text', False):
                    is_html = False
                    # Check if tracking would have wanted HTML
                    wants_tracking = (
                        getattr(campaign, 'track_opens', False)
                        or getattr(campaign, 'track_clicks', False)
                    )
                    if wants_tracking:
                        format_override = "text_forced_tracking_disabled"
                elif getattr(campaign, 'send_first_as_text', False) and slot.sequence_index == 0:
                    is_html = False
                    wants_tracking = (
                        getattr(campaign, 'track_opens', False)
                        or getattr(campaign, 'track_clicks', False)
                    )
                    if wants_tracking:
                        format_override = "first_text_tracking_disabled"
                else:
                    # Determine base format from sequence or auto-detect
                    if seq_is_html is not None:
                        is_html = bool(seq_is_html)
                    else:
                        is_html = bool(re.search(r'<[a-zA-Z][^>]*>', seq_body or ""))

                    # Tracking override: if tracking is on and sequence is plain text,
                    # upgrade to HTML so the pixel/links can be injected
                    if not is_html and (
                        getattr(campaign, 'track_opens', False)
                        or getattr(campaign, 'track_clicks', False)
                    ):
                        is_html = True
                        format_override = "tracking_upgraded_to_html"

                # ── Unsubscribe token (fetch or create) ──────────────────────
                unsub_token_res = await session.execute(
                    select(LeadUnsubscribeToken).where(
                        LeadUnsubscribeToken.lead_id == lead.id,
                        LeadUnsubscribeToken.campaign_id == campaign.id,
                    )
                )
                unsub_row = unsub_token_res.scalar_one_or_none()
                if unsub_row is None:
                    unsub_row = LeadUnsubscribeToken(
                        lead_id=lead.id,
                        campaign_id=campaign.id,
                        token=secrets.token_urlsafe(32),
                    )
                    session.add(unsub_row)
                    await session.flush()  # get the token persisted

                unsub_url = f"{inbox_tracking_base}/u/{unsub_row.token}"

                # Build lead data + render subject, body, template & signature cleanly
                subject, logged_body, body, from_name, lead_data = await _render_campaign_step_content(
                    session,
                    campaign=campaign,
                    inbox=inbox,
                    sequence=sequence,
                    lead=lead,
                    raw_subject=subject,
                    raw_body=seq_body,
                    is_html=is_html,
                    preview_text=seq_preview_text,
                    unsub_url=unsub_url,
                    render_ctx=render_ctx,
                )
                from_addr = inbox.email

                # ── phase 1: atomic quota guard + pre-create EmailLog to get an ID for tracking ──
                if owner_id is not None and owner_user is not None:
                    from app.billing import check_send_quota, get_send_quota_lock

                    async with get_send_quota_lock(owner_id):
                        allowed_now, q_reason2, q_used2, q_lim2 = await check_send_quota(session, owner_user, now=now)
                        if not allowed_now:
                            log.warning(
                                "send_job: concurrent send quota gate triggered for user %d (%s %d/%d), skipping slot %d",
                                owner_id, q_reason2, q_used2, q_lim2, slot.id,
                            )
                            await session.delete(slot)
                            continue
                        email_log_entry = EmailLog(
                            lead_id=lead.id,
                            campaign_id=campaign.id,
                            inbox_id=inbox.id,
                            sequence_index=slot.sequence_index,
                            variant_id=chosen_variant_id,
                            subject=subject,
                            body=logged_body,
                            format_override=format_override,
                            message_id="",      # filled in after successful send
                            thread_id=prev_thread_id,
                        )
                        session.add(email_log_entry)
                        await session.flush()  # acquire email_log_entry.id
                else:
                    email_log_entry = EmailLog(
                        lead_id=lead.id,
                        campaign_id=campaign.id,
                        inbox_id=inbox.id,
                        sequence_index=slot.sequence_index,
                        variant_id=chosen_variant_id,
                        subject=subject,
                        body=logged_body,
                        format_override=format_override,
                        message_id="",      # filled in after successful send
                        thread_id=prev_thread_id,
                    )
                    session.add(email_log_entry)
                    await session.flush()  # acquire email_log_entry.id

                # ── phase 2: inject open/click tracking into HTML bodies ────
                send_body = body
                link_pairs: list = []
                do_track = is_html and (
                    getattr(campaign, 'track_opens', False)
                    or getattr(campaign, 'track_clicks', False)
                )
                if do_track:
                    from app.tracking import inject_tracking_html
                    from app.models import TrackedLink as _TrackedLink
                    send_body, link_pairs = inject_tracking_html(
                        body,
                        email_log_entry.id,
                        inbox_tracking_base,
                        track_opens=getattr(campaign, 'track_opens', False),
                        track_clicks=getattr(campaign, 'track_clicks', False),
                        open_token=email_log_entry.open_token,
                    )
                    for _token, _url in link_pairs:
                        session.add(
                            _TrackedLink(
                                email_log_id=email_log_entry.id,
                                token=_token,
                                original_url=_url,
                            )
                        )

                if getattr(inbox, "beacon_connected", False):
                    from app.beacon_client import register_beacon_mappings

                    iid = inbox.id
                    b_items: list[dict] = [
                        {"kind": "unsubscribe", "token": unsub_row.token, "inbox_id": iid}
                    ]
                    if do_track:
                        b_items.insert(0, {"kind": "open", "token": email_log_entry.open_token, "inbox_id": iid})
                        for _token, _url in link_pairs:
                            b_items.append(
                                {"kind": "click", "token": _token, "original_url": _url, "inbox_id": iid}
                            )
                    try:
                        await register_beacon_mappings(inbox, b_items)
                    except Exception:
                        log.exception(
                            "Beacon register failed for email_log_id=%s; aborting send",
                            email_log_entry.id,
                        )
                        await session.delete(email_log_entry)
                        continue

                # ── Append quoted previous email (follow-up sequences only) ──
                if prev_sent_at and (prev_email_body_html or prev_email_body_plain):
                    _from_name = render_body(inbox.display_name or inbox.email, lead_data, context=render_ctx)
                    _from_email = inbox.email
                    if is_html:
                        _prev_html = prev_email_body_html or _plain_to_quoted_html(prev_email_body_plain)
                        send_body = send_body + build_quote_html(
                            _prev_html, _from_name, _from_email, prev_sent_at
                        )
                    else:
                        _prev_plain = prev_email_body_plain or _strip_html_tags(prev_email_body_html)
                        if _prev_plain:
                            send_body = send_body + build_quote_plain(
                                _prev_plain, _from_name, _from_email, prev_sent_at
                            )

                # Unsubscribe header + guaranteed visible opt-out footer link
                include_unsub = bool(getattr(campaign, 'add_unsubscribe_header', True))
                if include_unsub and unsub_url:
                    from app.unsubscribe_footer import ensure_visible_unsubscribe_footer
                    _powered_by_url = None
                    try:
                        from app.routers.referrals import get_powered_by_url_for_owner
                        _powered_by_url = await get_powered_by_url_for_owner(db, getattr(campaign, "owner_id", None))
                    except Exception:
                        _powered_by_url = None
                    send_body = ensure_visible_unsubscribe_footer(
                        send_body, unsub_url, is_html=is_html, powered_by_url=_powered_by_url
                    )
                list_unsub_url = unsub_url if include_unsub else None
                list_unsub_one_click = bool(getattr(campaign, "add_one_click_unsubscribe", True))

                # Cryptographic Reply-To routing token (gmail.send / http_api)
                reply_to_routing_addr: str | None = None
                reply_token_row = None
                from app.reply_routing import (
                    create_reply_routing_token,
                    should_use_inbound_reply_routing,
                )

                if should_use_inbound_reply_routing(inbox.provider, ga):
                    reply_token_row, reply_to_routing_addr = await create_reply_routing_token(
                        session,
                        owner_id=campaign.owner_id if campaign.owner_id is not None else inbox.owner_id,
                        inbox_id=inbox.id,
                        lead_id=lead.id,
                        campaign_id=campaign.id,
                        email_log_id=email_log_entry.id,
                        thread_id=prev_thread_id,
                    )

                if await _pre_send_atomic_reply_abort(
                    session,
                    cl_id=cl.id,
                    lead_id=lead.id,
                    campaign=campaign,
                    slot=slot,
                    email_log_entry=email_log_entry,
                    reply_token_row=reply_token_row,
                ):
                    continue

                # ── phase 3: atomic quota reservation + send ────────────────
                # Reserve a durable rolling-24h UTC attempt slot BEFORE network I/O
                # so concurrent workers/campaigns cannot exceed the inbox limit.
                quota_res, q_after = await reserve_inbox_send_quota(
                    session,
                    inbox=inbox,
                    owner_id=campaign.owner_id if campaign.owner_id is not None else inbox.owner_id,
                    campaign_id=campaign.id,
                    lead_id=lead.id,
                    queue_slot_id=slot.id,
                    sequence_index=slot.sequence_index,
                    now_utc=time_provider.utcnow(),
                )
                if quota_res is None:
                    log.warning(
                        "Send job: rolling 24h quota exhausted for inbox_id=%s (%d/%d); stopping inbox",
                        inbox.id, q_after["attempts_last_24h"], q_after["configured_daily_limit"],
                    )
                    await session.delete(email_log_entry)
                    if reply_token_row is not None:
                        await session.delete(reply_token_row)
                    await session.commit()
                    break

                # Commit before the network call so DB connections aren't held idle in transaction.
                await session.commit()
                if simulate_send:
                    fake_thread_id = prev_thread_id or f"test-thread-{email_log_entry.id}"
                    result = SendResult(
                        message_id=make_msgid(domain="test.local"),
                        thread_id=fake_thread_id,
                        gmail_message_id=f"test-gmail-{email_log_entry.id}",
                    )
                else:
                    # ``send_email`` is synchronous (smtplib / urllib / Gmail
                    # client) — run it in a worker thread so a slow or hanging
                    # relay cannot stall the event loop (and every HTTP request
                    # served by it).
                    try:
                        result = await asyncio.to_thread(
                            send_email,
                            to_email=lead.email,
                            subject=subject,
                            body=send_body,
                            from_email=from_addr,
                            from_name=from_name,
                            reply_to_msg_id=reply_to_msg_id,
                            references=references_chain,
                            is_html=is_html,
                            provider=inbox.provider or "gmail",
                            gmail_access_token=gmail_token,
                            gmail_account=ga,
                            thread_id=prev_thread_id,
                            list_unsubscribe_url=list_unsub_url,
                            list_unsubscribe_one_click=list_unsub_one_click,
                            google_client_id=g_client_id,
                            google_client_secret=g_client_secret,
                            office365_account=o365_account,
                            office365_client_id=o365_client_id,
                            office365_client_secret=o365_client_secret,
                            office365_tenant_id=o365_tenant_id,
                            conversation_id=prev_thread_id if inbox.provider == "office365" else None,
                            reply_graph_message_id=reply_graph_message_id if inbox.provider == "office365" else None,
                            smtp_account=smtp_account,
                            http_email_account=http_email_account,
                            reply_to_email=reply_to_routing_addr,
                        )
                    except Exception:
                        # ``send_email`` handles the expected failures itself,
                        # so reaching here means an unexpected error.  The
                        # pre-created EmailLog row was already committed above;
                        # leaving it behind would count against the inbox's
                        # daily quota, inflate campaign ``emails_sent`` and make
                        # queue recalculation think this step had been sent.
                        # Remove it, then let the caller's handler log the error
                        # (the slot stays queued for a retry).
                        log.exception(
                            "Send job: send_email raised for lead_id=%s inbox=%s; "
                            "rolling back pre-created email log",
                            lead.id, inbox.email,
                        )
                        await session.delete(email_log_entry)
                        if reply_token_row is not None:
                            await session.delete(reply_token_row)
                        await session.commit()
                        raise

                # ── Handle classified failures ───────────────────────────────
                if isinstance(result, SendFailure):
                    log.warning(
                        "Send failure lead_id=%s campaign_id=%s inbox_id=%s slot_id=%s res_id=%s "
                        "type=%s http=%s reason=%s domain=%s retry_after=%s",
                        lead.id, campaign.id, inbox.id, slot.id, quota_res.id,
                        result.error_type, result.http_status, result.error_reason or "-",
                        result.error_domain or "-", result.retry_after_seconds,
                    )
                    res_status = (
                        "ambiguous" if result.error_type == "ambiguous_outcome"
                        else "deferred" if result.error_type in ("api_rate_limited", "temporary_error")
                        else "rejected"
                    )
                    await finalize_inbox_quota_reservation(
                        session,
                        quota_res,
                        status=res_status,
                        http_status=result.http_status,
                        error_domain=result.error_domain,
                        error_reason=result.error_reason,
                        error_code=result.error_type,
                        retry_after_seconds=result.retry_after_seconds,
                    )
                    ev_t, ev_perm, ev_code = classify_send_failure(result.error_type, result.message)
                    await record_delivery_event(
                        session,
                        owner_id=campaign.owner_id,
                        campaign_id=campaign.id,
                        inbox_id=inbox.id,
                        lead_id=lead.id,
                        recipient_email=lead.email,
                        event_type=ev_t,
                        error_code=result.error_reason or ev_code,
                        reason=result.message,
                        is_permanent=ev_perm,
                        source="send_worker",
                    )
                    # Delete the pre-created log entry (EmailLog tracks accepted sends only;
                    # InboxQuotaReservation preserves the durable attempt record!)
                    await session.delete(email_log_entry)
                    if reply_token_row is not None:
                        await session.delete(reply_token_row)

                    # Mark lead as bounced globally and delete remaining queue slots
                    if result.error_type in ("bounce", "invalid_recipient"):
                        prev_enr = getattr(cl, "enrollment_status", None) or "active"
                        affected_rows = await suppress_bounced_lead_globally(
                            session,
                            lead=lead,
                            reason=result.message,
                            owner_id=campaign.owner_id,
                            evidence_source="send_worker_bounce",
                        )
                        if cl.enrollment_status not in ("bounced", "unsubscribed"):
                            cl.enrollment_status = "bounced"
                        await fire_webhook_event(session, "email.bounced", {
                            "lead_id": lead.id,
                            "lead_email": lead.email,
                            "campaign_id": campaign.id,
                            "inbox_id": inbox.id,
                            "error_type": result.error_type,
                            "error_message": result.message,
                            "timestamp": time_provider.utcnow().isoformat() + "Z",
                        })
                        await fire_webhook_event(session, "lead.status_changed", {
                            "lead_id": lead.id,
                            "lead_email": lead.email,
                            "campaign_id": campaign.id,
                            "old_enrollment_status": prev_enr,
                            "new_enrollment_status": "bounced",
                            "reason": result.message,
                            "timestamp": time_provider.utcnow().isoformat() + "Z",
                        })
                    elif result.error_type == "sender_limit_exceeded":
                        await pause_inbox_for_sender_limit(
                            session,
                            inbox=inbox,
                            owner_id=campaign.owner_id,
                            campaign_id=campaign.id,
                            lead_id=lead.id,
                            recipient_email=lead.email,
                            reason=result.message,
                            source="send_worker",
                        )
                        # Stop processing this inbox immediately; innocent lead is untouched
                        break
                    elif result.error_type == "api_rate_limited":
                        backoff_s = result.retry_after_seconds or min(900, 60 * (2 ** min(4, quota_res.attempt_number)))
                        jitter_s = random.randint(5, 30)
                        slot.scheduled_date = now + timedelta(seconds=backoff_s + jitter_s)
                        await session.commit()
                        # Stop hitting Gmail API on this inbox during this tick
                        break
                    elif result.error_type == "temporary_error":
                        backoff_s = result.retry_after_seconds or min(1800, 120 * (2 ** min(4, quota_res.attempt_number)))
                        slot.scheduled_date = now + timedelta(seconds=backoff_s)
                        await session.commit()
                    elif result.error_type == "ambiguous_outcome":
                        # Do NOT blindly retry immediately; mark slot held so operator/recovery reconciles
                        slot.status = "ambiguous"
                        slot.processing_started_at = None
                        await session.commit()
                    elif result.error_type in ("auth_failed", "permission_denied"):
                        _mark_inbox_auth_failure(inbox.id, now)
                        if not inbox.paused:
                            log.warning(
                                "Send job: pausing inbox %s after %s — sending stops until "
                                "credentials are fixed and the inbox is resumed",
                                inbox.email, result.error_type,
                            )
                            inbox.paused = True
                        await fire_webhook_event(
                            session, "token_expired", _auth_failure_event_data(inbox, result)
                        )
                        # Stop processing this inbox — auth is broken
                        break
                    continue

                if not result:
                    # Transient failure — roll back the pre-created log; keep reservation counted
                    err_hint = getattr(smtp_account, "last_send_error", "") or getattr(http_email_account, "last_send_error", "") or ""
                    await finalize_inbox_quota_reservation(
                        session, quota_res, status="deferred", error_code="transient_unknown", error_reason=err_hint[:160]
                    )
                    ev_t, ev_perm, ev_code = classify_send_failure("temporary", err_hint)
                    await record_delivery_event(
                        session,
                        owner_id=campaign.owner_id,
                        campaign_id=campaign.id,
                        inbox_id=inbox.id,
                        lead_id=lead.id,
                        recipient_email=lead.email,
                        event_type=ev_t,
                        error_code=ev_code,
                        reason=err_hint or "Transient send failure",
                        is_permanent=ev_perm,
                        source="send_worker",
                    )
                    await session.delete(email_log_entry)
                    if reply_token_row is not None:
                        await session.delete(reply_token_row)
                    await _alert_repeated_send_failure(
                        session, inbox, err_hint
                    )
                    continue

                # ── success: update log, reservation, and consume the slot ──
                await finalize_inbox_quota_reservation(
                    session,
                    quota_res,
                    status="accepted",
                    provider_message_id=result.gmail_message_id or result.message_id,
                    http_status=200,
                )
                email_log_entry.message_id = result.message_id
                email_log_entry.thread_id = result.thread_id or prev_thread_id
                if reply_token_row is not None:
                    reply_token_row.outbound_message_id = result.message_id
                    reply_token_row.thread_id = email_log_entry.thread_id
                await record_delivery_event(
                    session,
                    owner_id=campaign.owner_id,
                    campaign_id=campaign.id,
                    inbox_id=inbox.id,
                    lead_id=lead.id,
                    email_log_id=email_log_entry.id,
                    recipient_email=lead.email,
                    event_type="sent_api_accepted",
                    reason="Submitted to provider API (acceptance does not confirm inbox delivery)",
                    is_permanent=False,
                    source="send_worker",
                    dedupe_key=f"sent_log:{email_log_entry.id}",
                )
                await session.delete(slot)
                await _update_enrollment_after_send(session, cl, campaign, sequence)
                sent_this_inbox += 1
                total_sent += 1
                quota_remaining -= 1
                # update last_sent_time (UTC) for rate-limit comparisons
                last_sent_time = time_provider.utcnow()

                # For Gmail: save the sent message to the local mirror so the body
                # is available for quoting in future follow-up emails.
                if inbox.provider not in ("office365", "smtp", "http_api") and email_log_entry.thread_id:
                    try:
                        from app.unibox import upsert_sent_message as _upsert_sent_gmail
                        await _upsert_sent_gmail(
                            session,
                            inbox_id=inbox.id,
                            thread_id=email_log_entry.thread_id,
                            gmail_message_id=result.gmail_message_id,
                            rfc_message_id=result.message_id,
                            subject=subject,
                            to_email=lead.email,
                            from_email=inbox.email,
                            body=send_body,
                            is_html=is_html,
                        )
                    except Exception:
                        log.exception(
                            "Failed to upsert sent Gmail message to unibox "
                            "inbox_id=%s lead=%s",
                            inbox.id, lead.email,
                        )

                # For Office 365: immediately save the sent message to the local
                # mirror so it appears in the unibox thread before the next sync.
                if inbox.provider == "office365" and email_log_entry.thread_id:
                    try:
                        from app.unibox import upsert_sent_o365_message
                        await upsert_sent_o365_message(
                            session,
                            inbox_id=inbox.id,
                            conversation_id=email_log_entry.thread_id,
                            internet_message_id=result.message_id,
                            subject=subject,
                            to_email=lead.email,
                            from_email=inbox.email,
                            body=send_body,
                            is_html=is_html,
                        )
                    except Exception:
                        log.exception(
                            "Failed to upsert sent O365 message to unibox "
                            "inbox_id=%s lead=%s",
                            inbox.id, lead.email,
                        )

                # For SMTP: immediately save the sent message to the local
                # mirror so it appears in the unibox thread before the next sync.
                if inbox.provider == "smtp" and email_log_entry.thread_id:
                    try:
                        from app.unibox import upsert_sent_smtp_message
                        await upsert_sent_smtp_message(
                            session,
                            inbox_id=inbox.id,
                            thread_key=email_log_entry.thread_id,
                            internet_message_id=result.message_id,
                            subject=subject,
                            to_email=lead.email,
                            from_email=inbox.email,
                            body=send_body,
                            is_html=is_html,
                        )
                    except Exception:
                        log.exception(
                            "Failed to upsert sent SMTP message to unibox "
                            "inbox_id=%s lead=%s",
                            inbox.id, lead.email,
                        )

                # Fire email.sent webhook
                await fire_webhook_event(session, "email.sent", {
                    "email_log_id": email_log_entry.id,
                    "lead_id": lead.id,
                    "lead_email": lead.email,
                    "campaign_id": campaign.id,
                    "inbox_id": inbox.id,
                    "inbox_email": inbox.email,
                    "subject": subject,
                    "sequence_index": slot.sequence_index,
                    "message_id": result.message_id,
                    "thread_id": result.thread_id,
                    "timestamp": time_provider.utcnow().isoformat() + "Z",
                })
                await _emit_campaign_lifecycle_notifications(session, campaign, email_log_entry)

                # ── Test mode: simulate random engagement events ─────────
                if settings.test_mode:
                    from app.models import EmailOpen, EmailClick, TrackedLink as _TL
                    fake_ip = f"10.0.{random.randint(0,255)}.{random.randint(1,254)}"

                    # ~40% chance of open
                    if random.random() < 0.4:
                        email_log_entry.opened = True
                        session.add(EmailOpen(
                            email_log_id=email_log_entry.id,
                            ip_address=fake_ip,
                        ))
                        await fire_webhook_event(session, "email.opened", {
                            "email_log_id": email_log_entry.id,
                            "lead_id": lead.id,
                            "campaign_id": campaign.id,
                            "ip_address": fake_ip,
                            "timestamp": time_provider.utcnow().isoformat() + "Z",
                        })
                        log.info("TEST MODE: simulated open for email_log_id=%s", email_log_entry.id)

                    # ~20% chance of click (only if opened)
                    if email_log_entry.opened and random.random() < 0.5:
                        email_log_entry.clicked = True
                        session.add(EmailClick(
                            email_log_id=email_log_entry.id,
                            ip_address=fake_ip,
                            clicked_at=time_provider.utcnow(),
                        ))
                        await fire_webhook_event(session, "email.clicked", {
                            "email_log_id": email_log_entry.id,
                            "lead_id": lead.id,
                            "campaign_id": campaign.id,
                            "original_url": "https://example.com/test-link",
                            "ip_address": fake_ip,
                            "timestamp": time_provider.utcnow().isoformat() + "Z",
                        })
                        log.info("TEST MODE: simulated click for email_log_id=%s", email_log_entry.id)

                    # ~15% chance of reply
                    if random.random() < 0.15:
                        fake_reply = LeadReply(
                            lead_id=lead.id, campaign_id=campaign.id,
                            replied_at=time_provider.utcnow(),
                        )
                        session.add(fake_reply)
                        await session.flush()
                        await fire_webhook_event(session, "lead.replied", {
                            "lead_id": lead.id,
                            "lead_email": lead.email,
                            "lead_name": lead.name or "",
                            "thread_id": email_log_entry.thread_id,
                            "inbox_id": inbox.id,
                            "inbox_email": inbox.email,
                            "reply_id": fake_reply.id,
                            "timestamp": time_provider.utcnow().isoformat() + "Z",
                        })
                        log.info("TEST MODE: simulated reply for email_log_id=%s lead_id=%s", email_log_entry.id, lead.id)

        await session.commit()

    last_send_job_run = time_provider.now()
    last_send_job_sent_count = total_sent
    log.info("Send job finished: %d email(s) sent (next run in %d min)", total_sent, settings.queue_check_interval_minutes)


# ---------------------------------------------------------------------------
# Per-slot job: fired by APScheduler at the slot's exact scheduled_date
# ---------------------------------------------------------------------------

# Queue rule #5 (docs/QUEUE_RULES.md — no capacity abuse): concurrent dispatch
# must never exceed a inbox's effective daily limit or min-gap.  Cap concurrent
# sends and serialize per inbox; quota + rate checks re-run under the lock
# (check-then-act across parallel slots is not enough).
SEND_DISPATCH_CONCURRENCY = max(1, int(os.environ.get("QUICKLY_MAX_CONCURRENT_SENDS", "8")))


def _send_dispatch_semaphore() -> asyncio.Semaphore:
    """Per-loop semaphore: a module-level one binds to whichever loop first used it."""
    loop = asyncio.get_running_loop()
    semaphore = getattr(loop, "_quickly_send_dispatch_semaphore", None)
    if semaphore is None:
        semaphore = asyncio.Semaphore(SEND_DISPATCH_CONCURRENCY)
        loop._quickly_send_dispatch_semaphore = semaphore
    return semaphore


def _inbox_send_lock(inbox_id: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = getattr(loop, "_quickly_inbox_send_locks", None)
    if locks is None:
        locks = {}
        loop._quickly_inbox_send_locks = locks
    lock = locks.get(inbox_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[inbox_id] = lock
    return lock


async def _acquire_send_advisory_lock(session: AsyncSession, inbox_id: int) -> None:
    """Cross-process per-inbox serialization (Postgres advisory xact lock)."""
    try:
        bind = session.bind
    except Exception:
        bind = None
    if bind is not None and bind.dialect.name == "postgresql":
        from sqlalchemy import text as _sa_text

        await session.execute(
            _sa_text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"quickly:send_inbox:{inbox_id}"},
        )


async def _peek_slot_inbox_id(slot_id: int):
    async with AsyncSessionLocal() as session:
        row = await session.execute(select(QueueSlot.inbox_id).where(QueueSlot.id == slot_id))
        return row.scalar_one_or_none()


async def send_slot_job(slot_id: int) -> None:
    """Send a single queue slot identified by *slot_id*.

    Called by APScheduler as a DateTrigger job at the slot's ``scheduled_date``.
    All business-rule checks (quota, rate limit, sending window, etc.) are
    applied here; a slot that cannot be sent at fire time is simply skipped –
    the slot row remains in the database so the next recalculation can
    reschedule it.

    Queue rule #5: concurrent dispatches for the same inbox are serialized
    (asyncio lock + Postgres advisory xact lock) and quota/min-gap are
    re-checked while holding it; total concurrency is capped.
    """
    inbox_id = await _peek_slot_inbox_id(slot_id)
    if inbox_id is None:
        log.info("send_slot_job: slot %d not found – already sent or cancelled", slot_id)
        return
    async with _inbox_send_lock(inbox_id):
        await _send_slot_job_unlocked(slot_id)


async def _send_slot_job_unlocked(slot_id: int) -> None:
    global last_send_job_run, last_send_job_sent_count

    now = time_provider.now()
    log.info("send_slot_job: slot_id=%d firing at %s", slot_id, now.isoformat())

    async with AsyncSessionLocal() as session:
        # ── Atomically claim QueueSlot (scheduled -> sending) ─────────────
        utc_claim_now = time_provider.utcnow()
        bind = session.bind
        if bind is not None and bind.dialect.name == "postgresql":
            lock_res = await session.execute(
                select(QueueSlot.id)
                .where(QueueSlot.id == slot_id, QueueSlot.status == "scheduled")
                .with_for_update(skip_locked=True)
            )
            if lock_res.scalar_one_or_none() is None:
                log.info("send_slot_job: slot %d locked, claimed, or already sent", slot_id)
                return

        claim_res = await session.execute(
            sa_update(QueueSlot)
            .where(QueueSlot.id == slot_id, QueueSlot.status == "scheduled")
            .values(status="sending", processing_started_at=utc_claim_now)
        )
        if (claim_res.rowcount or 0) == 0:
            await session.rollback()
            log.info("send_slot_job: slot %d already claimed or sent – skipping", slot_id)
            return

        # ── Load slot + all related entities in one query ────────────────
        slot_res = await session.execute(
            select(QueueSlot, CampaignLead, Campaign, Lead, Sequence, Inbox)
            .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
            .join(Campaign, CampaignLead.campaign_id == Campaign.id)
            .join(Lead, CampaignLead.lead_id == Lead.id)
            .join(
                Sequence,
                (Sequence.campaign_id == Campaign.id)
                & (Sequence.position == QueueSlot.sequence_index),
            )
            .join(Inbox, QueueSlot.inbox_id == Inbox.id)
            .options(selectinload(Sequence.variants))
            .where(QueueSlot.id == slot_id)
        )
        row = slot_res.first()
        if not row:
            await session.rollback()
            log.info("send_slot_job: slot %d not found – already sent or cancelled", slot_id)
            return

        slot, cl, campaign, lead, sequence, inbox = row

        # Queue rule #5: serialize capacity checks + send per inbox.
        await _acquire_send_advisory_lock(session, inbox.id)

        async def _release_claim(new_scheduled_date: datetime | None = None) -> None:
            slot.status = "scheduled"
            slot.processing_started_at = None
            if new_scheduled_date is not None:
                slot.scheduled_date = new_scheduled_date
            await session.commit()

        # Idempotency guard against hard crashes right after relay delivery:
        already_delivered = await session.execute(
            select(EmailLog.id).where(
                EmailLog.lead_id == lead.id,
                EmailLog.campaign_id == campaign.id,
                EmailLog.sequence_index == slot.sequence_index,
                EmailLog.message_id.isnot(None),
                EmailLog.message_id != "",
            ).limit(1)
        )
        if already_delivered.scalar_one_or_none() is not None:
            log.warning(
                "send_slot_job: slot %d already has a completed EmailLog; deleting without duplicate send",
                slot_id,
            )
            slot.status = "sent"
            await session.delete(slot)
            await session.commit()
            return

        # ── Pre-flight checks ────────────────────────────────────────────
        if getattr(inbox, "is_deleted", False):
            log.info("send_slot_job: inbox %s deleted, dropping slot %d", inbox.email, slot_id)
            await session.delete(slot)
            await session.commit()
            return
        if inbox.paused:
            log.info("send_slot_job: inbox %s paused, releasing slot %d", inbox.email, slot_id)
            await _release_claim()
            return
        if _inbox_auth_cooldown_active(inbox.id, now):
            log.warning(
                "send_slot_job: inbox %s in auth-failure cooldown, releasing slot %d",
                inbox.email, slot_id,
            )
            await _release_claim()
            return
        from app.campaign_approval import is_campaign_authorized_to_send

        auth_ok, auth_reason = is_campaign_authorized_to_send(campaign)
        if not auth_ok:
            log.info("send_slot_job: campaign %d not authorized (%s), releasing slot %d", campaign.id, auth_reason, slot_id)
            await _release_claim()
            return
        owner_id = campaign.owner_id or inbox.owner_id
        owner_user = None
        if owner_id is not None:
            from app.billing import (
                check_send_quota,
                is_user_plan_expired,
                soft_pause_expired_user_campaigns,
            )
            from app.models import User

            owner_user = await session.get(User, owner_id)
            if owner_user is not None and is_user_plan_expired(owner_user, now):
                await soft_pause_expired_user_campaigns(session, owner_user, now)
                await session.commit()
                log.info("send_slot_job: owner %d expired, soft-paused campaigns and dropped slot %d", owner_id, slot_id)
                return
            if owner_user is not None:
                allowed, q_reason, q_used, q_lim = await check_send_quota(session, owner_user, now=now)
                if not allowed:
                    log.warning(
                        "send_slot_job: owner %d email quota reached (%s %d/%d), dropping slot %d",
                        owner_id, q_reason, q_used, q_lim, slot_id,
                    )
                    await session.delete(slot)
                    await session.commit()
                    return
        if not campaign_lead_may_receive_sends(cl, lead):
            log.info(
                "send_slot_job: lead %d not sendable for campaign_lead %d, dropping slot %d",
                lead.id, cl.id, slot_id,
            )
            await session.delete(slot)
            await session.commit()
            return
        if not _in_sending_window(now, campaign, lead=lead):
            next_win = _next_sending_window_start(now, campaign, lead=lead)
            log.info(
                "send_slot_job: outside sending window for campaign %d, moving slot %d to %s",
                campaign.id, slot_id, next_win.isoformat(),
            )
            await _release_claim(new_scheduled_date=next_win)
            return

        # ── Rolling 24h UTC attempt-based quota check ────────────────────
        utc_now = time_provider.utcnow()
        today = utc_now.date()
        quota_snap = await get_inbox_quota_snapshot(session, inbox, now_utc=utc_now)
        max_per_day = quota_snap["configured_daily_limit"]
        already_sent = quota_snap["attempts_last_24h"]
        if quota_snap["remaining_app_quota"] <= 0:
            next_day_win = _next_sending_window_start(
                datetime.combine(now.date() + timedelta(days=1), time(0, 0)),
                campaign,
                lead=lead,
            )
            log.warning(
                "send_slot_job: rolling 24h quota exhausted for inbox_id=%s (attempts=%d cap=%d), moving slot %d to %s",
                inbox.id, already_sent, max_per_day, slot_id, next_day_win.isoformat(),
            )
            await fire_webhook_event(
                session, "daily_limit",
                {"inbox_id": inbox.id, "inbox_email": inbox.email, "date": str(today)},
            )
            await _release_claim(new_scheduled_date=next_day_win)
            return

        # ── Rate-limit check ─────────────────────────────────────────────
        last_sent_res = await session.execute(
            select(EmailLog.sent_at)
            .where(EmailLog.inbox_id == inbox.id)
            .order_by(EmailLog.sent_at.desc())
            .limit(1)
        )
        last_sent_time = last_sent_res.scalar_one_or_none()
        if last_sent_time is not None:
            delta = utc_now - last_sent_time
            required = timedelta(minutes=inbox.wait_minutes_between)
            if delta + timedelta(seconds=20) < required:
                next_due = now + (required - delta)
                if not _in_sending_window(next_due, campaign, lead=lead):
                    next_due = _next_sending_window_start(next_due, campaign, lead=lead)
                log.info(
                    "send_slot_job: rate limit for inbox %s – "
                    "last sent %s ago (need %s), rescheduling slot %d to %s",
                    inbox.email, delta, required, slot_id, next_due.isoformat(),
                )
                await fire_webhook_event(
                    session, "rate_limit",
                    {
                        "inbox_id": inbox.id, "inbox_email": inbox.email,
                        "last_sent": last_sent_time.isoformat(),
                        "now": now.isoformat(),
                        "wait_minutes": inbox.wait_minutes_between,
                    },
                )
                await _release_claim(new_scheduled_date=next_due)
                return

        # ── stop_on_reply check ──────────────────────────────────────────
        if campaign.stop_on_reply:
            reply_check = await session.execute(
                select(LeadReply).where(
                    LeadReply.lead_id == lead.id, LeadReply.campaign_id == campaign.id
                )
            )
            if reply_check.scalar_one_or_none():
                log.info(
                    "send_slot_job: lead %d already replied to campaign %d, dropping slot %d",
                    lead.id, campaign.id, slot_id,
                )
                await session.delete(slot)
                await session.commit()
                return

        # ── OAuth credentials ────────────────────────────────────────────
        g_client_id, g_client_secret = await get_google_oauth_credentials(session)
        o365_client_id, o365_client_secret, o365_tenant_id = await get_office365_oauth_credentials(session)

        gmail_token = ""
        ga = None
        o365_account = None
        smtp_account = None
        http_email_account = None
        simulate_send = False

        from app.settings_manager import settings as _settings
        from app.app_settings import get_inbox_tracking_base
        _fallback_tracking_base = _settings.base_url.rstrip("/")
        inbox_tracking_base = get_inbox_tracking_base(inbox, _fallback_tracking_base)

        if inbox.provider == "office365":
            o365_res = await session.execute(
                select(Office365Account).where(Office365Account.inbox_id == inbox.id)
            )
            o365_account = o365_res.scalar_one_or_none()
            if o365_account is None:
                log.warning(
                    "send_slot_job: O365 inbox %s has no Office365Account – releasing slot %d",
                    inbox.email, slot_id,
                )
                await _release_claim()
                return
        elif inbox.provider == "http_api":
            from app.models import HttpEmailAccount as _HttpEmailAccount2
            http_res = await session.execute(
                select(_HttpEmailAccount2).where(_HttpEmailAccount2.inbox_id == inbox.id)
            )
            http_email_account = http_res.scalar_one_or_none()
            if http_email_account is None:
                if settings.test_mode:
                    simulate_send = True
                else:
                    log.warning(
                        "send_slot_job: HTTP API inbox %s has no HttpEmailAccount – releasing slot %d",
                        inbox.email, slot_id,
                    )
                    await _release_claim()
                    return
        elif inbox.provider == "smtp":
            from app.models import SmtpAccount as _SmtpAccount2
            smtp_res = await session.execute(
                select(_SmtpAccount2).where(_SmtpAccount2.inbox_id == inbox.id)
            )
            smtp_account = smtp_res.scalar_one_or_none()
            if smtp_account is None:
                if settings.test_mode:
                    log.info(
                        "send_slot_job: test mode SMTP inbox %s has no SmtpAccount -- simulating send",
                        inbox.email,
                    )
                    simulate_send = True
                else:
                    log.warning(
                        "send_slot_job: SMTP inbox %s has no SmtpAccount – releasing slot %d",
                        inbox.email, slot_id,
                    )
                    await _release_claim()
                    return
        else:
            ga_result = await session.execute(
                select(GmailAccount).where(GmailAccount.inbox_id == inbox.id)
            )
            ga = ga_result.scalar_one_or_none()
            if ga:
                gmail_token = ga.access_token
            else:
                if settings.test_mode:
                    log.info(
                        "send_slot_job: test mode Gmail inbox %s has no GmailAccount -- simulating send",
                        inbox.email,
                    )
                    simulate_send = True
                else:
                    log.warning(
                        "send_slot_job: Gmail inbox %s has no GmailAccount – releasing slot %d",
                        inbox.email, slot_id,
                    )
                    await _release_claim()
                    return

        # ── Pre-send decision hook (off unless configured) ───────────────
        if not await _pre_send_hook_gate(session, slot, cl, lead, campaign):
            if slot in session:
                slot.status = "scheduled"
                slot.processing_started_at = None
                await session.commit()
            return

        # ── Centralized Email Health 10-point pre-send safety gate ───────
        eh_decision = await evaluate_pre_send_safety_gate(
            session,
            campaign=campaign,
            cl=cl,
            lead=lead,
            inbox=inbox,
            sequence_index=slot.sequence_index,
        )
        if not eh_decision.allow:
            log.info(
                "send_slot_job: email health gate %s lead=%s campaign=%d reason=%s",
                eh_decision.action, lead.email, campaign.id, eh_decision.reason,
            )
            if eh_decision.action == "block":
                await session.delete(slot)
            elif slot in session:
                slot.status = "scheduled"
                slot.processing_started_at = None
            await session.commit()
            return

        # ── A/B variant selection ────────────────────────────────────────
        chosen_variant_id = None
        seq_subject      = sequence.subject
        seq_body         = sequence.body
        seq_is_html      = sequence.is_html
        seq_preview_text = getattr(sequence, "preview_text", None)

        if getattr(sequence, "sequence_type", "standard") != "personalized":
            enabled_variants = [v for v in getattr(sequence, "variants", []) if v.enabled]
            if enabled_variants:
                # Use the pre-assigned variant if one exists on the slot
                chosen = None
                if slot.variant_id is not None:
                    chosen = next(
                        (v for v in enabled_variants if v.id == slot.variant_id),
                        None,
                    )
                # Fallback: random selection (legacy slots without pre-assignment)
                if chosen is None:
                    options = [None] + enabled_variants
                    chosen = random.choice(options)
                if chosen is not None:
                    chosen_variant_id = chosen.id
                    if chosen.subject is not None:
                        seq_subject = chosen.subject
                    if chosen.body:
                        seq_body = chosen.body
                    if chosen.is_html is not None:
                        seq_is_html = chosen.is_html
                    if chosen.preview_text is not None:
                        seq_preview_text = chosen.preview_text
                    log.info(
                        "send_slot_job: A/B: slot=%s seq=%s chose variant_id=%s label=%r",
                        slot.id, sequence.id, chosen_variant_id, chosen.label,
                    )

        # ── Personalized sequence override ───────────────────────────────
        if getattr(sequence, "sequence_type", "standard") == "personalized":
            ov_res = await session.execute(
                select(CustomEmailOverride).where(
                    CustomEmailOverride.campaign_lead_id == cl.id,
                    CustomEmailOverride.sequence_id == sequence.id,
                )
            )
            override = ov_res.scalar_one_or_none()
            if override:
                if override.subject is not None:
                    seq_subject = override.subject
                elif sequence.fallback_subject:
                    seq_subject = sequence.fallback_subject
                if override.body is not None:
                    seq_body = override.body
                elif sequence.fallback_body:
                    seq_body = sequence.fallback_body
                if override.is_html is not None:
                    seq_is_html = override.is_html
                log.info(
                    "send_slot_job: Personalized override: slot=%s seq=%s lead=%s",
                    slot.id, sequence.id, lead.id,
                )
            elif sequence.fallback_subject or sequence.fallback_body:
                if sequence.fallback_subject:
                    seq_subject = sequence.fallback_subject
                if sequence.fallback_body:
                    seq_body = sequence.fallback_body
                log.info(
                    "send_slot_job: Personalized fallback (no override): slot=%s seq=%s lead=%s",
                    slot.id, sequence.id, lead.id,
                )

        # ── Thread / reply chain for follow-up sequences ─────────────────
        reply_to_msg_id = None
        prev_thread_id = None
        references_chain = None
        reply_graph_message_id = None
        prev_email_body_plain: str = ""
        prev_email_body_html: str = ""
        prev_sent_at = None
        render_ctx = RenderContext()  # stable {{random: ...}} picks per email

        if (seq_subject or "").strip() == "":
            all_logs_result = await session.execute(
                select(EmailLog).where(
                    EmailLog.lead_id == lead.id,
                    EmailLog.campaign_id == campaign.id,
                    EmailLog.message_id.isnot(None),
                    EmailLog.message_id != "",
                ).order_by(EmailLog.sent_at.asc())
            )
            all_logs = all_logs_result.scalars().all()

            if all_logs:
                reply_to_msg_id = all_logs[-1].message_id
                references_chain = " ".join(
                    (mid if mid.startswith("<") else f"<{mid}>")
                    for log_entry in all_logs
                    if (mid := log_entry.message_id)
                )
                prev_thread_id = all_logs[-1].thread_id
                if prev_thread_id:
                    _cross_camp_row = await session.execute(
                        select(EmailLog.id).where(
                            EmailLog.lead_id == lead.id,
                            EmailLog.thread_id == prev_thread_id,
                            EmailLog.campaign_id != campaign.id,
                        ).limit(1)
                    )
                    if _cross_camp_row.scalar_one_or_none():
                        log.warning(
                            "send_slot_job: thread %s for lead_id=%s shared with another "
                            "campaign – clearing thread_id",
                            prev_thread_id, lead.id,
                        )
                        prev_thread_id = None

                first_with_subject = next(
                    (e for e in all_logs if e.subject and e.subject.strip()
                     and e.subject != "(no subject)"),
                    None,
                )
                if first_with_subject:
                    orig_subj = first_with_subject.subject
                    subject = orig_subj if orig_subj.lower().startswith("re: ") else f"Re: {orig_subj}"
                else:
                    subject = "(no subject)"

                prev_sent_at = all_logs[-1].sent_at
                _prev_log = all_logs[-1]
                _prev_seq_row = await session.execute(
                    select(Sequence).where(
                        Sequence.campaign_id == campaign.id,
                        Sequence.position == _prev_log.sequence_index,
                    )
                )
                _prev_seq = _prev_seq_row.scalar_one_or_none()
                if _prev_seq:
                    _prev_body_raw = _prev_seq.body or ""
                    _prev_is_html_raw = _prev_seq.is_html
                    if _prev_log.variant_id:
                        _prev_var_row = await session.execute(
                            select(SequenceVariant).where(SequenceVariant.id == _prev_log.variant_id)
                        )
                        _prev_var = _prev_var_row.scalar_one_or_none()
                        if _prev_var and _prev_var.body:
                            _prev_body_raw = _prev_var.body
                            if _prev_var.is_html is not None:
                                _prev_is_html_raw = _prev_var.is_html
                    if getattr(_prev_log, "body", None):
                        _rendered_prev = _prev_log.body
                    else:
                        _rendered_prev = render_body(_prev_body_raw, get_lead_data(lead), context=render_ctx)
                    if _prev_is_html_raw:
                        prev_email_body_html = _rendered_prev
                    else:
                        prev_email_body_plain = _rendered_prev

                if inbox.provider == "office365" and reply_to_msg_id:
                    _needle_msgid = (
                        reply_to_msg_id
                        if reply_to_msg_id.startswith("<")
                        else f"<{reply_to_msg_id}>"
                    )
                    o365_real_row = await session.execute(
                        select(Office365Message)
                        .where(
                            Office365Message.inbox_id == inbox.id,
                            Office365Message.internet_message_id == _needle_msgid,
                            ~Office365Message.message_id.startswith("local-"),
                        )
                        .limit(1)
                    )
                    o365_real_msg = o365_real_row.scalar_one_or_none()
                    if not o365_real_msg and prev_thread_id:
                        o365_real_row = await session.execute(
                            select(Office365Message)
                            .where(
                                Office365Message.inbox_id == inbox.id,
                                Office365Message.conversation_id == prev_thread_id,
                                ~Office365Message.message_id.startswith("local-"),
                            )
                            .order_by(Office365Message.received_at.desc())
                            .limit(1)
                        )
                        o365_real_msg = o365_real_row.scalar_one_or_none()
                    if o365_real_msg:
                        reply_graph_message_id = o365_real_msg.message_id
            else:
                subject = "(no subject)"
        else:
            subject = seq_subject.strip()

        subject = render_body(subject, get_lead_data(lead), context=render_ctx)

        # ── HTML / plain-text decision ────────────────────────────────────
        format_override = None
        if getattr(campaign, "send_all_as_text", False):
            is_html = False
            if getattr(campaign, "track_opens", False) or getattr(campaign, "track_clicks", False):
                format_override = "text_forced_tracking_disabled"
        elif getattr(campaign, "send_first_as_text", False) and slot.sequence_index == 0:
            is_html = False
            if getattr(campaign, "track_opens", False) or getattr(campaign, "track_clicks", False):
                format_override = "first_text_tracking_disabled"
        else:
            if seq_is_html is not None:
                is_html = bool(seq_is_html)
            else:
                is_html = bool(re.search(r"<[a-zA-Z][^>]*>", seq_body or ""))
            if not is_html and (
                getattr(campaign, "track_opens", False) or getattr(campaign, "track_clicks", False)
            ):
                is_html = True
                format_override = "tracking_upgraded_to_html"

        # ── Unsubscribe token ─────────────────────────────────────────────
        unsub_token_res = await session.execute(
            select(LeadUnsubscribeToken).where(
                LeadUnsubscribeToken.lead_id == lead.id,
                LeadUnsubscribeToken.campaign_id == campaign.id,
            )
        )
        unsub_row = unsub_token_res.scalar_one_or_none()
        if unsub_row is None:
            unsub_row = LeadUnsubscribeToken(
                lead_id=lead.id,
                campaign_id=campaign.id,
                token=secrets.token_urlsafe(32),
            )
            session.add(unsub_row)
            await session.flush()

        unsub_url = f"{inbox_tracking_base}/u/{unsub_row.token}"
        subject, logged_body, body, from_name, lead_data = await _render_campaign_step_content(
            session,
            campaign=campaign,
            inbox=inbox,
            sequence=sequence,
            lead=lead,
            raw_subject=subject,
            raw_body=seq_body,
            is_html=is_html,
            preview_text=seq_preview_text,
            unsub_url=unsub_url,
            render_ctx=render_ctx,
        )
        from_addr = inbox.email

        # ── Atomic quota guard + Pre-create EmailLog to get an ID for tracking ─────────────────
        if owner_id is not None and owner_user is not None:
            from app.billing import check_send_quota, get_send_quota_lock

            async with get_send_quota_lock(owner_id):
                allowed_now, q_reason2, q_used2, q_lim2 = await check_send_quota(session, owner_user, now=now)
                if not allowed_now:
                    log.warning(
                        "send_slot_job: concurrent send quota gate triggered for owner %d (%s %d/%d), dropping slot %d",
                        owner_id, q_reason2, q_used2, q_lim2, slot_id,
                    )
                    await session.delete(slot)
                    await session.commit()
                    return
                email_log_entry = EmailLog(
                    lead_id=lead.id,
                    campaign_id=campaign.id,
                    inbox_id=inbox.id,
                    sequence_index=slot.sequence_index,
                    variant_id=chosen_variant_id,
                    subject=subject,
                    body=logged_body,
                    format_override=format_override,
                    message_id="",
                    thread_id=prev_thread_id,
                )
                session.add(email_log_entry)
                await session.flush()
        else:
            email_log_entry = EmailLog(
                lead_id=lead.id,
                campaign_id=campaign.id,
                inbox_id=inbox.id,
                sequence_index=slot.sequence_index,
                variant_id=chosen_variant_id,
                subject=subject,
                body=logged_body,
                format_override=format_override,
                message_id="",
                thread_id=prev_thread_id,
            )
            session.add(email_log_entry)
            await session.flush()

        # ── Inject open/click tracking ────────────────────────────────────
        send_body = body
        link_pairs: list = []
        do_track = is_html and (
            getattr(campaign, "track_opens", False) or getattr(campaign, "track_clicks", False)
        )
        if do_track:
            from app.tracking import inject_tracking_html
            from app.models import TrackedLink as _TrackedLink
            send_body, link_pairs = inject_tracking_html(
                body,
                email_log_entry.id,
                inbox_tracking_base,
                track_opens=getattr(campaign, "track_opens", False),
                track_clicks=getattr(campaign, "track_clicks", False),
                open_token=email_log_entry.open_token,
            )
            for _token, _url in link_pairs:
                session.add(_TrackedLink(email_log_id=email_log_entry.id, token=_token, original_url=_url))

        if getattr(inbox, "beacon_connected", False):
            from app.beacon_client import register_beacon_mappings

            iid = inbox.id
            b_items: list[dict] = [
                {"kind": "unsubscribe", "token": unsub_row.token, "inbox_id": iid}
            ]
            if do_track:
                b_items.insert(0, {"kind": "open", "token": email_log_entry.open_token, "inbox_id": iid})
                for _token, _url in link_pairs:
                    b_items.append(
                        {"kind": "click", "token": _token, "original_url": _url, "inbox_id": iid}
                    )
            try:
                await register_beacon_mappings(inbox, b_items)
            except Exception:
                log.exception(
                    "Beacon register failed for email_log_id=%s; aborting send",
                    email_log_entry.id,
                )
                await session.delete(email_log_entry)
                await _release_claim()
                return

        # ── Append quoted previous email ──────────────────────────────────
        if prev_sent_at and (prev_email_body_html or prev_email_body_plain):
            _from_name = render_body(inbox.display_name or inbox.email, lead_data, context=render_ctx)
            _from_email = inbox.email
            if is_html:
                _prev_html = prev_email_body_html or _plain_to_quoted_html(prev_email_body_plain)
                send_body = send_body + build_quote_html(_prev_html, _from_name, _from_email, prev_sent_at)
            else:
                _prev_plain = prev_email_body_plain or _strip_html_tags(prev_email_body_html)
                if _prev_plain:
                    send_body = send_body + build_quote_plain(_prev_plain, _from_name, _from_email, prev_sent_at)

        # Unsubscribe header + guaranteed visible opt-out footer link
        include_unsub = bool(getattr(campaign, "add_unsubscribe_header", True))
        if include_unsub and unsub_url:
            from app.unsubscribe_footer import ensure_visible_unsubscribe_footer
            _powered_by_url = None
            try:
                from app.routers.referrals import get_powered_by_url_for_owner
                _powered_by_url = await get_powered_by_url_for_owner(db, getattr(campaign, "owner_id", None))
            except Exception:
                _powered_by_url = None
            send_body = ensure_visible_unsubscribe_footer(
                send_body, unsub_url, is_html=is_html, powered_by_url=_powered_by_url
            )
        list_unsub_url = unsub_url if include_unsub else None
        list_unsub_one_click = bool(getattr(campaign, "add_one_click_unsubscribe", True))

        # Cryptographic Reply-To routing token (gmail.send / http_api)
        reply_to_routing_addr: str | None = None
        reply_token_row = None
        from app.reply_routing import (
            create_reply_routing_token,
            should_use_inbound_reply_routing,
        )

        if should_use_inbound_reply_routing(inbox.provider, ga):
            reply_token_row, reply_to_routing_addr = await create_reply_routing_token(
                session,
                owner_id=campaign.owner_id if campaign.owner_id is not None else inbox.owner_id,
                inbox_id=inbox.id,
                lead_id=lead.id,
                campaign_id=campaign.id,
                email_log_id=email_log_entry.id,
                thread_id=prev_thread_id,
            )

        if await _pre_send_atomic_reply_abort(
            session,
            cl_id=cl.id,
            lead_id=lead.id,
            campaign=campaign,
            slot=slot,
            email_log_entry=email_log_entry,
            reply_token_row=reply_token_row,
        ):
            return

        # ── Atomic quota reservation + Send ──────────────────────────────
        quota_res, q_after = await reserve_inbox_send_quota(
            session,
            inbox=inbox,
            owner_id=campaign.owner_id if campaign.owner_id is not None else inbox.owner_id,
            campaign_id=campaign.id,
            lead_id=lead.id,
            queue_slot_id=slot.id,
            sequence_index=slot.sequence_index,
            now_utc=time_provider.utcnow(),
        )
        if quota_res is None:
            next_day_win = _next_sending_window_start(
                datetime.combine(now.date() + timedelta(days=1), time(0, 0)),
                campaign,
                lead=lead,
            )
            log.warning(
                "send_slot_job: rolling 24h quota exhausted at reservation for inbox_id=%s (%d/%d); deferring slot %d",
                inbox.id, q_after["attempts_last_24h"], q_after["configured_daily_limit"], slot_id,
            )
            await session.delete(email_log_entry)
            if reply_token_row is not None:
                await session.delete(reply_token_row)
            await _release_claim(new_scheduled_date=next_day_win)
            return

        # Commit before the network call so DB connections aren't held idle in transaction.
        await session.commit()
        if simulate_send:
            fake_thread_id = prev_thread_id or f"test-thread-{email_log_entry.id}"
            result = SendResult(
                message_id=make_msgid(domain="test.local"),
                thread_id=fake_thread_id,
                gmail_message_id=f"test-gmail-{email_log_entry.id}",
            )
        else:
            # ``send_email`` is synchronous (smtplib / urllib / Gmail client) —
            # run it in a worker thread so a slow or hanging relay cannot stall
            # the event loop (and every HTTP request served by it).
            try:
                result = await asyncio.to_thread(
                    send_email,
                    to_email=lead.email,
                    subject=subject,
                    body=send_body,
                    from_email=from_addr,
                    from_name=from_name,
                    reply_to_msg_id=reply_to_msg_id,
                    references=references_chain,
                    is_html=is_html,
                    provider=inbox.provider or "gmail",
                    gmail_access_token=gmail_token,
                    gmail_account=ga,
                    thread_id=prev_thread_id,
                    list_unsubscribe_url=list_unsub_url,
                    list_unsubscribe_one_click=list_unsub_one_click,
                    google_client_id=g_client_id,
                    google_client_secret=g_client_secret,
                    office365_account=o365_account,
                    office365_client_id=o365_client_id,
                    office365_client_secret=o365_client_secret,
                    office365_tenant_id=o365_tenant_id,
                    conversation_id=prev_thread_id if inbox.provider == "office365" else None,
                    reply_graph_message_id=reply_graph_message_id if inbox.provider == "office365" else None,
                    smtp_account=smtp_account,
                    http_email_account=http_email_account,
                    reply_to_email=reply_to_routing_addr,
                )
            except Exception:
                # Unexpected error from send_email: the pre-created EmailLog row
                # was committed before the network call.  Drop it so it does not
                # consume daily quota / count as a sent campaign step, then release
                # the slot claim so the next scan can retry safely.
                log.exception(
                    "send_slot_job: send_email raised for slot %d (lead_id=%s); "
                    "rolling back pre-created email log",
                    slot_id, lead.id,
                )
                await session.delete(email_log_entry)
                if reply_token_row is not None:
                    await session.delete(reply_token_row)
                await _release_claim()
                raise

        # ── Classified failure handling ───────────────────────────────────
        if isinstance(result, SendFailure):
            log.warning(
                "send_slot_job failure lead_id=%s campaign_id=%s inbox_id=%s slot_id=%s res_id=%s "
                "type=%s http=%s reason=%s domain=%s retry_after=%s",
                lead.id, campaign.id, inbox.id, slot_id, quota_res.id,
                result.error_type, result.http_status, result.error_reason or "-",
                result.error_domain or "-", result.retry_after_seconds,
            )
            res_status = (
                "ambiguous" if result.error_type == "ambiguous_outcome"
                else "deferred" if result.error_type in ("api_rate_limited", "temporary_error")
                else "rejected"
            )
            await finalize_inbox_quota_reservation(
                session,
                quota_res,
                status=res_status,
                http_status=result.http_status,
                error_domain=result.error_domain,
                error_reason=result.error_reason,
                error_code=result.error_type,
                retry_after_seconds=result.retry_after_seconds,
            )
            ev_t, ev_perm, ev_code = classify_send_failure(result.error_type, result.message)
            await record_delivery_event(
                session,
                owner_id=campaign.owner_id,
                campaign_id=campaign.id,
                inbox_id=inbox.id,
                lead_id=lead.id,
                recipient_email=lead.email,
                event_type=ev_t,
                error_code=result.error_reason or ev_code,
                reason=result.message,
                is_permanent=ev_perm,
                source="send_worker",
            )
            await session.delete(email_log_entry)
            if reply_token_row is not None:
                await session.delete(reply_token_row)
            if result.error_type in ("bounce", "invalid_recipient"):
                prev_enr = getattr(cl, "enrollment_status", None) or "active"
                await suppress_bounced_lead_globally(
                    session,
                    lead=lead,
                    reason=result.message,
                    owner_id=campaign.owner_id,
                    evidence_source="send_worker_bounce",
                )
                if cl.enrollment_status not in ("bounced", "unsubscribed"):
                    cl.enrollment_status = "bounced"
                await fire_webhook_event(session, "email.bounced", {
                    "lead_id": lead.id, "lead_email": lead.email,
                    "campaign_id": campaign.id, "inbox_id": inbox.id,
                    "error_type": result.error_type, "error_message": result.message,
                    "timestamp": time_provider.utcnow().isoformat() + "Z",
                })
                await fire_webhook_event(session, "lead.status_changed", {
                    "lead_id": lead.id, "lead_email": lead.email,
                    "campaign_id": campaign.id,
                    "old_enrollment_status": prev_enr, "new_enrollment_status": "bounced",
                    "reason": result.message,
                    "timestamp": time_provider.utcnow().isoformat() + "Z",
                })
            elif result.error_type == "sender_limit_exceeded":
                await pause_inbox_for_sender_limit(
                    session,
                    inbox=inbox,
                    owner_id=campaign.owner_id,
                    campaign_id=campaign.id,
                    lead_id=lead.id,
                    recipient_email=lead.email,
                    reason=result.message,
                    source="send_slot_job",
                )
                slot.status = "scheduled"
                slot.processing_started_at = None
            elif result.error_type == "api_rate_limited":
                backoff_s = result.retry_after_seconds or min(900, 60 * (2 ** min(4, quota_res.attempt_number)))
                jitter_s = random.randint(5, 30)
                slot.status = "scheduled"
                slot.processing_started_at = None
                slot.scheduled_date = now + timedelta(seconds=backoff_s + jitter_s)
            elif result.error_type == "temporary_error":
                backoff_s = result.retry_after_seconds or min(1800, 120 * (2 ** min(4, quota_res.attempt_number)))
                slot.status = "scheduled"
                slot.processing_started_at = None
                slot.scheduled_date = now + timedelta(seconds=backoff_s)
            elif result.error_type == "ambiguous_outcome":
                # Keep slot held to prevent duplicate sends when Gmail acceptance is uncertain
                slot.status = "ambiguous"
                slot.processing_started_at = None
            elif result.error_type in ("auth_failed", "permission_denied"):
                _mark_inbox_auth_failure(inbox.id, now)
                if not inbox.paused:
                    log.warning(
                        "send_slot_job: pausing inbox %s after %s — sending stops until "
                        "credentials are fixed and the inbox is resumed",
                        inbox.email, result.error_type,
                    )
                    inbox.paused = True
                slot.status = "scheduled"
                slot.processing_started_at = None
                await fire_webhook_event(
                    session, "token_expired", _auth_failure_event_data(inbox, result)
                )
            else:
                slot.status = "scheduled"
                slot.processing_started_at = None
            await session.commit()
            return

        if not result:
            # Transient failure – roll back pre-created EmailLog; keep reservation deferred
            err_hint = getattr(smtp_account, "last_send_error", "") or getattr(http_email_account, "last_send_error", "") or ""
            await finalize_inbox_quota_reservation(
                session, quota_res, status="deferred", error_code="transient_unknown", error_reason=err_hint[:160]
            )
            ev_t, ev_perm, ev_code = classify_send_failure("temporary", err_hint)
            await record_delivery_event(
                session,
                owner_id=campaign.owner_id,
                campaign_id=campaign.id,
                inbox_id=inbox.id,
                lead_id=lead.id,
                recipient_email=lead.email,
                event_type=ev_t,
                error_code=ev_code,
                reason=err_hint or "Transient send failure",
                is_permanent=ev_perm,
                source="send_worker",
            )
            await session.delete(email_log_entry)
            if reply_token_row is not None:
                await session.delete(reply_token_row)
            slot.status = "scheduled"
            slot.processing_started_at = None
            await _alert_repeated_send_failure(
                session, inbox, err_hint
            )
            await session.commit()
            log.warning("send_slot_job: transient failure for slot %d, slot retained for retry", slot_id)
            return

        # ── Success ───────────────────────────────────────────────────────
        await finalize_inbox_quota_reservation(
            session,
            quota_res,
            status="accepted",
            provider_message_id=result.gmail_message_id or result.message_id,
            http_status=200,
        )
        email_log_entry.message_id = result.message_id
        email_log_entry.thread_id = result.thread_id or prev_thread_id
        if reply_token_row is not None:
            reply_token_row.outbound_message_id = result.message_id
            reply_token_row.thread_id = email_log_entry.thread_id
        slot.status = "sent"
        await session.flush()
        await record_delivery_event(
            session,
            owner_id=campaign.owner_id,
            campaign_id=campaign.id,
            inbox_id=inbox.id,
            lead_id=lead.id,
            email_log_id=email_log_entry.id,
            recipient_email=lead.email,
            event_type="sent_api_accepted",
            reason="Submitted to provider API (acceptance does not confirm inbox delivery)",
            is_permanent=False,
            source="send_worker",
            dedupe_key=f"sent_log:{email_log_entry.id}",
        )
        await session.delete(slot)
        await _update_enrollment_after_send(session, cl, campaign, sequence)

        if inbox.provider not in ("office365", "smtp", "http_api") and email_log_entry.thread_id:
            try:
                from app.unibox import upsert_sent_message as _upsert_sent_gmail
                await _upsert_sent_gmail(
                    session,
                    inbox_id=inbox.id,
                    thread_id=email_log_entry.thread_id,
                    gmail_message_id=result.gmail_message_id,
                    rfc_message_id=result.message_id,
                    subject=subject,
                    to_email=lead.email,
                    from_email=inbox.email,
                    body=send_body,
                    is_html=is_html,
                )
            except Exception:
                log.exception(
                    "send_slot_job: failed to upsert sent Gmail message "
                    "inbox_id=%s lead=%s", inbox.id, lead.email,
                )

        if inbox.provider == "office365" and email_log_entry.thread_id:
            try:
                from app.unibox import upsert_sent_o365_message
                await upsert_sent_o365_message(
                    session,
                    inbox_id=inbox.id,
                    conversation_id=email_log_entry.thread_id,
                    internet_message_id=result.message_id,
                    subject=subject,
                    to_email=lead.email,
                    from_email=inbox.email,
                    body=send_body,
                    is_html=is_html,
                )
            except Exception:
                log.exception(
                    "send_slot_job: failed to upsert sent O365 message "
                    "inbox_id=%s lead=%s", inbox.id, lead.email,
                )

        if inbox.provider == "smtp" and email_log_entry.thread_id:
            try:
                from app.unibox import upsert_sent_smtp_message
                await upsert_sent_smtp_message(
                    session,
                    inbox_id=inbox.id,
                    thread_key=email_log_entry.thread_id,
                    internet_message_id=result.message_id,
                    subject=subject,
                    to_email=lead.email,
                    from_email=inbox.email,
                    body=send_body,
                    is_html=is_html,
                )
            except Exception:
                log.exception(
                    "send_slot_job: failed to upsert sent SMTP message "
                    "inbox_id=%s lead=%s", inbox.id, lead.email,
                )

        await fire_webhook_event(session, "email.sent", {
            "email_log_id": email_log_entry.id,
            "lead_id": lead.id, "lead_email": lead.email,
            "campaign_id": campaign.id, "inbox_id": inbox.id, "inbox_email": inbox.email,
            "subject": subject, "sequence_index": slot.sequence_index,
            "message_id": result.message_id, "thread_id": result.thread_id,
            "timestamp": time_provider.utcnow().isoformat() + "Z",
        })
        await _emit_campaign_lifecycle_notifications(session, campaign, email_log_entry)

        # ── Test mode: simulate engagement events ─────────────────────────
        if settings.test_mode:
            from app.models import EmailOpen, EmailClick, TrackedLink as _TL
            fake_ip = f"10.0.{random.randint(0, 255)}.{random.randint(1, 254)}"
            if random.random() < 0.4:
                email_log_entry.opened = True
                session.add(EmailOpen(email_log_id=email_log_entry.id, ip_address=fake_ip))
                await fire_webhook_event(session, "email.opened", {
                    "email_log_id": email_log_entry.id,
                    "lead_id": lead.id, "campaign_id": campaign.id,
                    "ip_address": fake_ip, "timestamp": time_provider.utcnow().isoformat() + "Z",
                })
                if random.random() < 0.5:
                    email_log_entry.clicked = True
                    session.add(EmailClick(
                        email_log_id=email_log_entry.id, ip_address=fake_ip,
                        clicked_at=time_provider.utcnow(),
                    ))
                    await fire_webhook_event(session, "email.clicked", {
                        "email_log_id": email_log_entry.id,
                        "lead_id": lead.id, "campaign_id": campaign.id,
                        "original_url": "https://example.com/test-link",
                        "ip_address": fake_ip, "timestamp": time_provider.utcnow().isoformat() + "Z",
                    })
            if random.random() < 0.15:
                fake_reply = LeadReply(
                    lead_id=lead.id, campaign_id=campaign.id,
                    replied_at=time_provider.utcnow(),
                )
                session.add(fake_reply)
                await session.flush()  # get the assigned id
                await fire_webhook_event(session, "lead.replied", {
                    "lead_id": lead.id, "lead_email": lead.email, "lead_name": lead.name or "",
                    "thread_id": email_log_entry.thread_id or "fake-thread",
                    "inbox_id": inbox.id, "inbox_email": inbox.email,
                    "reply_id": fake_reply.id,
                    "timestamp": time_provider.utcnow().isoformat() + "Z",
                })

        await session.commit()

    last_send_job_run = time_provider.now()
    last_send_job_sent_count += 1
    log.info("send_slot_job: slot %d sent successfully", slot_id)


# ---------------------------------------------------------------------------
# Periodic slot-scan worker – 1 APScheduler job, exact-second asyncio Tasks
# ---------------------------------------------------------------------------

# Tracks slot IDs that already have a live asyncio Task so that two
# consecutive scans overlapping at the 60-second boundary don't double-send.
_pending_slot_ids: set[int] = set()

# Timestamp (naive UTC) of the last completed run_slot_scan_job DB cycle.
_last_slot_scan_at: datetime | None = None

# Slots stuck in "sending" longer than this window (e.g. abrupt process kill on
# Render restart/redeploy) are reset to "scheduled" so they can be retried.
STUCK_SENDING_TIMEOUT_SECONDS = 600

# Upper bound on slots dispatched per scan tick.  Without it a backlog of tens
# of thousands of overdue slots would be loaded and spawned in one tick.
SLOT_SCAN_BATCH = 500

# Rotation through overdue rows prevents a permanent unsendable prefix from
# starving the rest of the backlog. Upcoming rows are always selected first.
_overdue_scan_cursor: tuple[datetime, int, int] | None = None


def get_last_slot_scan_at() -> datetime | None:
    """Return the naive-UTC timestamp of the last completed slot scan, if any."""
    return _last_slot_scan_at


async def _recover_stuck_sending_slots(session: AsyncSession, utc_now: datetime) -> int:
    """Reset slots left in 'sending' for >10 minutes back to 'scheduled'."""
    cutoff = utc_now - timedelta(seconds=STUCK_SENDING_TIMEOUT_SECONDS)
    res = await session.execute(
        sa_update(QueueSlot)
        .where(
            QueueSlot.status == "sending",
            (
                (QueueSlot.processing_started_at <= cutoff)
                | QueueSlot.processing_started_at.is_(None)
            ),
        )
        .values(status="scheduled", processing_started_at=None)
    )
    recovered = int(res.rowcount or 0)
    if recovered:
        log.warning(
            "run_slot_scan_job: recovered %d slot(s) stuck in 'sending' for >%d min back to 'scheduled'",
            recovered,
            STUCK_SENDING_TIMEOUT_SECONDS // 60,
        )
    return recovered


async def _reconcile_overdue_slots(
    session: AsyncSession,
    now: datetime,
    utc_now: datetime,
    *,
    space_backlog: bool = False,
) -> int:
    """Reconcile overdue 'scheduled' slots per inbox without dropping sends.

    - Always moves overdue slots whose campaign sending window has closed or
      whose inbox daily cap is already exhausted into ``_next_sending_window_start``.
    - When ``space_backlog=True`` (startup catch-up after sleep/restart), keeps
      at most one immediately eligible overdue slot per inbox at ``now`` and
      persistently spaces remaining overdue backlog slots by
      ``inbox.wait_minutes_between`` + jitter so a restart never bursts.
    """
    res = await session.execute(
        select(QueueSlot, Campaign, Inbox, Lead)
        .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
        .join(Campaign, CampaignLead.campaign_id == Campaign.id)
        .join(Lead, CampaignLead.lead_id == Lead.id)
        .join(Inbox, QueueSlot.inbox_id == Inbox.id)
        .where(
            QueueSlot.status == "scheduled",
            QueueSlot.scheduled_date <= now,
            Campaign.paused.isnot(True),
            Campaign.status.in_(("active", "scheduled", "running")),
            Campaign.approval_status == "APPROVED",
            Campaign.approved_version.isnot(None),
            Campaign.approved_version == Campaign.config_version,
            Inbox.paused.isnot(True),
            Inbox.is_deleted.isnot(True),
        )
        .order_by(QueueSlot.inbox_id, QueueSlot.scheduled_date, QueueSlot.position_in_day, QueueSlot.id)
        .limit(SLOT_SCAN_BATCH)
    )
    overdue_rows = res.all()
    if not overdue_rows:
        return 0

    by_inbox: dict[int, list[tuple[QueueSlot, Campaign, Inbox, Lead]]] = {}
    for slot, campaign, inbox, lead in overdue_rows:
        if slot.id in _pending_slot_ids:
            continue
        by_inbox.setdefault(inbox.id, []).append((slot, campaign, inbox, lead))

    if not by_inbox:
        return 0

    day_start = utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    reconciled = 0

    for inbox_id, items in by_inbox.items():
        inbox = items[0][2]
        wait_mins = max(0, int(inbox.wait_minutes_between or 0))
        max_jitter = max(0, int(getattr(inbox, "max_jitter_seconds", 0) or 0))
        max_per_day = compute_effective_daily_limit(inbox)

        sent_count_res = await session.execute(
            select(func.count(EmailLog.id)).where(
                EmailLog.inbox_id == inbox_id,
                EmailLog.sent_at >= day_start,
                EmailLog.sent_at < day_end,
            )
        )
        used_on_day = int(sent_count_res.scalar() or 0)

        last_sent_res = await session.execute(
            select(EmailLog.sent_at)
            .where(EmailLog.inbox_id == inbox_id)
            .order_by(EmailLog.sent_at.desc())
            .limit(1)
        )
        last_sent_time = last_sent_res.scalar_one_or_none()

        cursor = now
        if space_backlog and last_sent_time is not None and wait_mins > 0:
            delta = utc_now - last_sent_time
            required = timedelta(minutes=wait_mins)
            if delta + timedelta(seconds=20) < required:
                cursor = now + (required - delta)

        tracked_day = cursor.date()
        for idx, (slot, campaign, _inbox, lead) in enumerate(items):
            in_win = _in_sending_window(cursor, campaign, lead=lead)
            if not in_win:
                cursor = _next_sending_window_start(cursor, campaign, lead=lead)
            if cursor.date() != tracked_day:
                tracked_day = cursor.date()
                used_on_day = 0

            cap_hit = used_on_day >= max_per_day
            if cap_hit:
                next_day_midnight = datetime.combine(cursor.date() + timedelta(days=1), time(0, 0))
                cursor = _next_sending_window_start(next_day_midnight, campaign, lead=lead)
                tracked_day = cursor.date()
                used_on_day = 0

            if not space_backlog:
                # Regular 60s scan tick: only reschedule out-of-window or
                # cap-exhausted overdue slots so ready overdue slots stay
                # selectable in priority/round-robin order.
                if (not in_win or cap_hit) and cursor > now:
                    if slot.scheduled_date != cursor:
                        slot.scheduled_date = cursor
                        reconciled += 1
                    used_on_day += 1
                    jitter_secs = random.randint(0, max_jitter) if max_jitter > 0 else 0
                    cursor = cursor + timedelta(minutes=wait_mins, seconds=jitter_secs)
                continue

            # Keep the first ready overdue slot immediately due (or move forward
            # if window closed / rate-limited / capped); push remaining backlog
            # slots into future spaced intervals so wake-up never bursts.
            if idx == 0 and cursor <= now:
                target_dt = slot.scheduled_date
            else:
                target_dt = cursor
                if slot.scheduled_date != target_dt:
                    slot.scheduled_date = target_dt
                    reconciled += 1

            used_on_day += 1
            jitter_secs = random.randint(0, max_jitter) if max_jitter > 0 else 0
            base_from = now if target_dt <= now else target_dt
            cursor = base_from + timedelta(minutes=wait_mins, seconds=jitter_secs)

    if reconciled:
        log.info(
            "run_slot_scan_job: reconciled %d overdue slot(s) across %d inbox(es)",
            reconciled,
            len(by_inbox),
        )
    return reconciled


async def _record_slot_scan_heartbeat(session: AsyncSession, utc_now: datetime) -> None:
    """Persist the latest completed slot scan timestamp for /healthz/deep."""
    row = await session.get(SchedulerHeartbeat, 1)
    if row is None:
        session.add(SchedulerHeartbeat(id=1, last_scan_at=utc_now, updated_at=utc_now))
        try:
            await session.flush()
        except SQLAlchemyError:
            await session.rollback()
            row = await session.get(SchedulerHeartbeat, 1)
            if row is not None:
                row.last_scan_at = utc_now
                row.updated_at = utc_now
    else:
        row.last_scan_at = utc_now
        row.updated_at = utc_now


def _slot_scan_stmt(
    now: datetime,
    limit: int = SLOT_SCAN_BATCH,
    exclude_ids=(),
    *,
    upcoming_only: bool = False,
    overdue_only: bool = False,
    after: tuple[datetime, int, int] | None = None,
):
    """Due slots for the next 60 s, ignoring paused campaigns/inboxes.

    Paused flags are checked again in ``send_slot_job``; this only keeps the
    scan from dispatching work that is certain to be skipped.  ``paused`` is
    nullable on campaigns, and send-time truthiness treats NULL as active, so
    the filter is ``IS NOT TRUE``.
    """
    conditions = [
        QueueSlot.status == "scheduled",
        QueueSlot.scheduled_date <= now + timedelta(seconds=60),
        Campaign.paused.isnot(True),
        Campaign.status.in_(("active", "scheduled", "running")),
        Campaign.approval_status == "APPROVED",
        Campaign.approved_version.isnot(None),
        Campaign.approved_version == Campaign.config_version,
        Inbox.paused.isnot(True),
        Inbox.is_deleted.isnot(True),
    ]
    if upcoming_only:
        conditions.append(QueueSlot.scheduled_date > now)
    if overdue_only:
        conditions.append(QueueSlot.scheduled_date <= now)
    if after is not None:
        after_date, after_position, after_id = after
        conditions.append(
            (QueueSlot.scheduled_date > after_date)
            | (
                (QueueSlot.scheduled_date == after_date)
                & (
                    (QueueSlot.position_in_day > after_position)
                    | (
                        (QueueSlot.position_in_day == after_position)
                        & (QueueSlot.id > after_id)
                    )
                )
            )
        )
    stmt = (
        select(QueueSlot.id, QueueSlot.scheduled_date, QueueSlot.position_in_day)
        .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
        .join(Campaign, CampaignLead.campaign_id == Campaign.id)
        .join(Inbox, QueueSlot.inbox_id == Inbox.id)
        .where(*conditions)
        .order_by(QueueSlot.scheduled_date, QueueSlot.position_in_day, QueueSlot.id)
        .limit(limit)
    )
    if exclude_ids:
        stmt = stmt.where(QueueSlot.id.notin_(list(exclude_ids)))
    return stmt


async def _dispatch_slot(slot_id: int, delay: float) -> None:
    """Sleep for *delay* seconds then call send_slot_job.  Removes from pending set."""
    try:
        if delay > 0:
            await asyncio.sleep(delay)
        # Queue rule #5: bound total concurrent dispatches.
        async with _send_dispatch_semaphore():
            await send_slot_job(slot_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        # Never let a failed task take the scheduler down (or die silently):
        # the slot stays queued and the next scan retries it.
        log.exception("send_slot_job: unhandled error for slot_id=%s", slot_id)
    finally:
        _pending_slot_ids.discard(slot_id)


async def run_slot_scan_job() -> None:
    """Dispatch a bounded, fair mix of upcoming and overdue slots."""
    global _overdue_scan_cursor, _last_slot_scan_at

    retry_delays = (0.5, 1.5)
    now = time_provider.now()
    upcoming = []
    overdue = []
    last_exc: Exception | None = None

    for attempt in range(len(retry_delays) + 1):
        try:
            now = time_provider.now()
            utc_now = time_provider.utcnow()
            pending = set(_pending_slot_ids)
            async with AsyncSessionLocal() as session:
                await _recover_stuck_sending_slots(session, utc_now)
                await _reconcile_overdue_slots(session, now, utc_now, space_backlog=False)

                upcoming = (
                    await session.execute(
                        _slot_scan_stmt(
                            now,
                            limit=SLOT_SCAN_BATCH,
                            exclude_ids=pending,
                            upcoming_only=True,
                        )
                    )
                ).all()

                overdue = []
                remaining = SLOT_SCAN_BATCH - len(upcoming)
                if remaining:
                    excluded = pending | {row.id for row in upcoming}
                    overdue = (
                        await session.execute(
                            _slot_scan_stmt(
                                now,
                                limit=remaining,
                                exclude_ids=excluded,
                                overdue_only=True,
                                after=_overdue_scan_cursor,
                            )
                        )
                    ).all()
                    if len(overdue) < remaining and _overdue_scan_cursor is not None:
                        excluded |= {row.id for row in overdue}
                        wrapped = (
                            await session.execute(
                                _slot_scan_stmt(
                                    now,
                                    limit=remaining - len(overdue),
                                    exclude_ids=excluded,
                                    overdue_only=True,
                                )
                            )
                        ).all()
                        overdue.extend(wrapped)

                overdue_delays: dict[int, float] = {}
                if len(overdue) > 1:
                    meta_res = await session.execute(
                        select(QueueSlot.id, Inbox.id, Inbox.wait_minutes_between, Inbox.max_jitter_seconds)
                        .join(Inbox, QueueSlot.inbox_id == Inbox.id)
                        .where(QueueSlot.id.in_([r.id for r in overdue]))
                    )
                    meta_map = {row[0]: (row[1], int(row[2] or 0), int(row[3] or 0)) for row in meta_res.all()}
                    per_inbox_offset: dict[int, float] = {}
                    for r in overdue:
                        meta = meta_map.get(r.id)
                        if meta is None:
                            continue
                        inbox_id, wait_mins, max_jitter = meta
                        offset = per_inbox_offset.get(inbox_id, 0.0)
                        overdue_delays[r.id] = offset
                        step = max(0, wait_mins) * 60 + (random.randint(0, max_jitter) if max_jitter > 0 else 0)
                        per_inbox_offset[inbox_id] = offset + float(step)

                await _record_slot_scan_heartbeat(session, utc_now)
                await session.commit()

            _last_slot_scan_at = utc_now
            last_exc = None
            break
        except (SQLAlchemyError, OSError) as exc:
            last_exc = exc
            if attempt < len(retry_delays):
                wait_s = retry_delays[attempt]
                log.warning(
                    "run_slot_scan_job: transient DB error (attempt %d/%d), retrying in %.1fs: %s",
                    attempt + 1,
                    len(retry_delays) + 1,
                    wait_s,
                    exc,
                )
                await asyncio.sleep(wait_s)

    if last_exc is not None:
        log.error("run_slot_scan_job: failed after retries: %s", last_exc)
        return

    if overdue:
        last = overdue[-1]
        _overdue_scan_cursor = (last.scheduled_date, last.position_in_day, last.id)
    elif not upcoming:
        _overdue_scan_cursor = None

    rows = [*upcoming, *overdue]
    dispatched = 0
    for slot_id, scheduled_date, _position in rows:
        if slot_id in _pending_slot_ids:
            continue
        delay = (scheduled_date - now).total_seconds()
        if slot_id in overdue_delays:
            delay = max(delay, overdue_delays[slot_id])
        _pending_slot_ids.add(slot_id)
        asyncio.create_task(_dispatch_slot(slot_id, delay))
        dispatched += 1

    if dispatched:
        log.info(
            "run_slot_scan_job: dispatched %d task(s) (window %s → +60 s)",
            dispatched, now.isoformat(),
        )


async def run_startup_slot_catchup() -> None:
    """Count overdue slots at startup, space backlog safely, and run an immediate scan."""
    try:
        now = time_provider.now()
        utc_now = time_provider.utcnow()
        async with AsyncSessionLocal() as session:
            count_res = await session.execute(
                select(func.count(QueueSlot.id))
                .join(CampaignLead, QueueSlot.campaign_lead_id == CampaignLead.id)
                .join(Campaign, CampaignLead.campaign_id == Campaign.id)
                .join(Inbox, QueueSlot.inbox_id == Inbox.id)
                .where(
                    QueueSlot.status == "scheduled",
                    QueueSlot.scheduled_date <= now,
                    Campaign.paused.isnot(True),
                    Campaign.status.in_(("active", "scheduled", "running")),
                    Campaign.approval_status == "APPROVED",
                    Campaign.approved_version.isnot(None),
                    Campaign.approved_version == Campaign.config_version,
                    Inbox.paused.isnot(True),
                    Inbox.is_deleted.isnot(True),
                )
            )
            overdue_count = int(count_res.scalar() or 0)
            log.info("startup catch-up: %d overdue slots found", overdue_count)
            if overdue_count > 0:
                await _reconcile_overdue_slots(session, now, utc_now, space_backlog=True)
                await session.commit()
        await run_slot_scan_job()
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("startup catch-up: slot scan failed")


async def run_telemetry_heartbeat_job() -> None:
    """Periodic anonymous usage heartbeat (see app/telemetry.py).

    Registered in main.py. Sends only when telemetry is enabled and configured;
    every error is swallowed so an unreachable hub can never affect the app.
    """
    from app import telemetry

    if not telemetry.telemetry_active():
        return
    try:
        async with AsyncSessionLocal() as session:
            if await telemetry.send_telemetry(session):
                log.info("telemetry: heartbeat sent")
    except Exception:
        log.debug("telemetry: heartbeat failed", exc_info=True)
