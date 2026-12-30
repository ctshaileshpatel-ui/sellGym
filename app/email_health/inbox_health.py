"""Individual connected sender inbox health and campaign-to-inbox diagnostics."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.email_health.config import inbox_pause_failure_threshold
from app.email_health.domain_diagnostics import check_sender_domain_diagnostics
from app.models import (
    Campaign,
    EmailDeliveryEvent,
    EmailLog,
    GmailAccount,
    HttpEmailAccount,
    Inbox,
    LeadReply,
    Office365Account,
    SmtpAccount,
)
from app.time import utcnow


def _evaluate_connection_health(
    inbox: Inbox,
    *,
    gmail_acct: Optional[GmailAccount],
    o365_acct: Optional[Office365Account],
    smtp_acct: Optional[SmtpAccount],
    http_acct: Optional[HttpEmailAccount],
    auth_failures_recent: int,
    now: dt.datetime,
) -> dict[str, Any]:
    provider = (inbox.provider or "gmail").lower()
    connected = False
    token_valid: Optional[bool] = None
    requires_reconnect = False
    status_reason = ""
    token_expiry_iso: Optional[str] = None

    if provider == "gmail":
        if gmail_acct is None:
            status_reason = "No Gmail OAuth account linked to this inbox."
            requires_reconnect = True
        else:
            has_refresh = bool(getattr(gmail_acct, "refresh_token", None))
            has_access = bool(getattr(gmail_acct, "access_token", None))
            expiry = getattr(gmail_acct, "token_expiry", None) or getattr(gmail_acct, "expires_at", None)
            if expiry:
                token_expiry_iso = expiry.isoformat() + "Z"
            if not has_access and not has_refresh:
                status_reason = "Gmail OAuth tokens are missing. Reconnect required."
                requires_reconnect = True
                token_valid = False
            elif expiry and expiry < now and not has_refresh:
                status_reason = "Gmail OAuth token expired with no refresh token. Reconnect required."
                requires_reconnect = True
                token_valid = False
            else:
                connected = True
                token_valid = True
                status_reason = "Gmail OAuth authorized (does not imply inbox placement or reputation)."
    elif provider == "office365":
        if o365_acct is None:
            status_reason = "No Office 365 OAuth account linked."
            requires_reconnect = True
        else:
            has_refresh = bool(getattr(o365_acct, "refresh_token", None))
            has_access = bool(getattr(o365_acct, "access_token", None))
            expiry = getattr(o365_acct, "token_expiry", None) or getattr(o365_acct, "expires_at", None)
            if expiry:
                token_expiry_iso = expiry.isoformat() + "Z"
            if not has_access and not has_refresh:
                status_reason = "Office 365 OAuth tokens are missing. Reconnect required."
                requires_reconnect = True
                token_valid = False
            elif expiry and expiry < now and not has_refresh:
                status_reason = "Office 365 OAuth token expired with no refresh token."
                requires_reconnect = True
                token_valid = False
            else:
                connected = True
                token_valid = True
                status_reason = "Office 365 OAuth authorized (does not imply inbox placement or reputation)."
    elif provider == "smtp":
        if smtp_acct is None:
            status_reason = "SMTP credentials are missing."
            requires_reconnect = True
        else:
            connected = True
            token_valid = None
            last_err = getattr(smtp_acct, "last_send_error", None)
            if last_err:
                status_reason = f"SMTP configured; recent send error: {last_err[:140]}"
            else:
                status_reason = "SMTP credentials configured (no recent auth check)."
    elif provider == "http_api":
        if http_acct is None:
            status_reason = "HTTP email provider account missing."
            requires_reconnect = True
        else:
            connected = True
            token_valid = None
            status_reason = "HTTP email API configured."
    else:
        status_reason = f"Provider '{provider}' connection state unknown."

    if auth_failures_recent > 0:
        requires_reconnect = True
        token_valid = False
        status_reason = f"{auth_failures_recent} recent authentication failure(s) recorded. Reconnect or verify credentials."

    return {
        "provider": provider,
        "connected": connected,
        "paused": bool(inbox.paused),
        "token_valid": token_valid,
        "token_expiry": token_expiry_iso,
        "auth_failures_recent": auth_failures_recent,
        "requires_reconnect": requires_reconnect,
        "status_reason": status_reason,
    }


def _classify_inbox_status(
    conn: dict[str, Any],
    sending: dict[str, Any],
    domain_diag: dict[str, Any],
) -> tuple[str, int, list[str]]:
    """Return ``(HEALTHY | WARNING | CRITICAL | DISCONNECTED | UNKNOWN, score, reasons)``."""
    reasons: list[str] = []
    threshold = inbox_pause_failure_threshold()

    if not conn["connected"] or conn["requires_reconnect"]:
        reasons.append(conn["status_reason"])
        return "DISCONNECTED", 10, reasons

    score = 100
    perm = int(sending["permanent_failures"]) + int(sending["bounce_events"])
    temp = int(sending["temporary_failures"])
    rate = int(sending["rate_limit_errors"]) + int(sending["quota_errors"])
    attempted = int(sending["total_attempted_sends"])

    if perm >= threshold:
        score -= 45
        reasons.append(f"{perm} permanent failure/bounce event(s) (threshold: {threshold}).")
    elif perm >= 2:
        score -= 20
        reasons.append(f"{perm} permanent failure/bounce event(s) observed.")

    if rate >= 2:
        score -= 25
        reasons.append(f"Repeated API rate-limit or quota errors ({rate}).")
    elif rate == 1:
        score -= 10
        reasons.append("1 API rate-limit or quota error observed.")

    if temp >= 5:
        score -= 15
        reasons.append(f"{temp} temporary delivery failure(s) observed.")
    elif temp >= 1:
        score -= 5
        reasons.append(f"{temp} temporary delivery failure(s) observed.")

    if conn["paused"]:
        score -= 15
        reasons.append("Inbox is currently paused.")

    if domain_diag.get("spf_status") == "MISSING":
        score -= 15
        reasons.append("Sender domain has no detectable SPF record.")
    elif domain_diag.get("spf_status") == "WARNING":
        score -= 8
        reasons.append("Sender domain SPF record has configuration warnings.")

    if domain_diag.get("dmarc_status") == "MISSING":
        score -= 15
        reasons.append("Sender domain has no detectable DMARC record.")
    elif domain_diag.get("dmarc_status") == "WARNING":
        score -= 5
        reasons.append("Sender domain DMARC policy is p=none (monitoring only).")

    score = max(0, min(100, score))

    if attempted == 0 and domain_diag.get("spf_status") == "UNKNOWN" and domain_diag.get("dmarc_status") == "UNKNOWN":
        reasons.append("No sending activity and insufficient domain DNS evidence yet.")
        return "UNKNOWN", score, reasons

    if perm >= threshold or score < 50:
        return "CRITICAL", score, reasons
    if conn["paused"] or rate >= 1 or perm >= 2 or domain_diag.get("spf_status") == "MISSING" or domain_diag.get("dmarc_status") == "MISSING" or score < 80:
        return "WARNING", score, reasons

    if not reasons:
        reasons.append("OAuth connected, no recent send errors detected. Note: API acceptance is not proof of inbox placement.")
    return "HEALTHY", score, reasons


async def build_inboxes_health(
    db: AsyncSession,
    owner_id: int,
    *,
    days: int = 30,
    campaign_id: Optional[int] = None,
    inbox_id: Optional[int] = None,
    skip_dns: bool = False,
) -> list[dict[str, Any]]:
    """Return full health card data for every connected sender inbox owned by tenant."""
    now = utcnow()
    since = now - dt.timedelta(days=max(1, min(365, days)))

    stmt = select(Inbox).where(
        Inbox.owner_id == owner_id,
        Inbox.is_deleted.is_(False),
    )
    if inbox_id is not None:
        stmt = stmt.where(Inbox.id == inbox_id)
    inboxes = (await db.execute(stmt.order_by(Inbox.id.asc()))).scalars().all()
    if not inboxes:
        return []

    inbox_ids = [i.id for i in inboxes]

    # Batch-load provider accounts
    gmail_map = {
        a.inbox_id: a
        for a in (await db.execute(select(GmailAccount).where(GmailAccount.inbox_id.in_(inbox_ids)))).scalars().all()
    }
    o365_map = {
        a.inbox_id: a
        for a in (await db.execute(select(Office365Account).where(Office365Account.inbox_id.in_(inbox_ids)))).scalars().all()
    }
    smtp_map = {
        a.inbox_id: a
        for a in (await db.execute(select(SmtpAccount).where(SmtpAccount.inbox_id.in_(inbox_ids)))).scalars().all()
    }
    http_map = {
        a.inbox_id: a
        for a in (await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id.in_(inbox_ids)))).scalars().all()
    }

    # Aggregate EmailLog sends per inbox (and per campaign)
    log_stmt = select(
        EmailLog.inbox_id,
        func.count(EmailLog.id),
        func.max(EmailLog.sent_at),
    ).where(
        EmailLog.inbox_id.in_(inbox_ids),
        EmailLog.sent_at >= since,
    )
    if campaign_id is not None:
        log_stmt = log_stmt.where(EmailLog.campaign_id == campaign_id)
    log_rows = (await db.execute(log_stmt.group_by(EmailLog.inbox_id))).all()
    log_stats = {iid: (int(cnt or 0), max_dt) for iid, cnt, max_dt in log_rows}

    # Aggregate EmailDeliveryEvent counts per inbox
    ev_stmt = select(
        EmailDeliveryEvent.inbox_id,
        EmailDeliveryEvent.event_type,
        func.count(EmailDeliveryEvent.id),
    ).where(
        EmailDeliveryEvent.owner_id == owner_id,
        EmailDeliveryEvent.inbox_id.in_(inbox_ids),
        EmailDeliveryEvent.occurred_at >= since,
    )
    if campaign_id is not None:
        ev_stmt = ev_stmt.where(EmailDeliveryEvent.campaign_id == campaign_id)
    ev_rows = (await db.execute(ev_stmt.group_by(EmailDeliveryEvent.inbox_id, EmailDeliveryEvent.event_type))).all()
    ev_map: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for iid, ev_t, cnt in ev_rows:
        if iid is not None:
            ev_map[iid][ev_t] += int(cnt or 0)

    # Campaigns using each inbox
    camp_rows = (
        await db.execute(
            select(EmailLog.inbox_id, Campaign.id, Campaign.name, func.count(EmailLog.id))
            .join(Campaign, Campaign.id == EmailLog.campaign_id)
            .where(
                EmailLog.inbox_id.in_(inbox_ids),
                Campaign.owner_id == owner_id,
                EmailLog.sent_at >= since,
            )
            .group_by(EmailLog.inbox_id, Campaign.id, Campaign.name)
        )
    ).all()
    camps_by_inbox: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for iid, cid, cname, cnt in camp_rows:
        camps_by_inbox[iid].append({"campaign_id": cid, "campaign_name": cname, "sends": int(cnt or 0)})

    # Recent bounce count derived from LeadReply linked through EmailLog
    bounce_stmt = (
        select(EmailLog.inbox_id, func.count(func.distinct(LeadReply.id)))
        .join(
            LeadReply,
            (LeadReply.lead_id == EmailLog.lead_id) & (LeadReply.campaign_id == EmailLog.campaign_id),
        )
        .where(
            EmailLog.inbox_id.in_(inbox_ids),
            LeadReply.classification.in_(("BOUNCE", "MAIL_BLOCKED")),
            LeadReply.replied_at >= since,
        )
    )
    if campaign_id is not None:
        bounce_stmt = bounce_stmt.where(EmailLog.campaign_id == campaign_id)
    reply_bounce_map = {
        iid: int(cnt or 0) for iid, cnt in (await db.execute(bounce_stmt.group_by(EmailLog.inbox_id))).all()
    }

    # Check domain diagnostics once per unique sender domain
    domain_diag_cache: dict[str, dict[str, Any]] = {}
    out: list[dict[str, Any]] = []

    for inb in inboxes:
        evc = ev_map[inb.id]
        api_accepted, last_send_at = log_stats.get(inb.id, (0, None))
        auth_fails = evc.get("auth_failure", 0)
        rate_errs = evc.get("rate_limited", 0)
        quota_errs = evc.get("quota_exceeded", 0)
        temp_fails = evc.get("temporary_failure", 0)
        perm_fails = evc.get("permanent_failure", 0) + evc.get("hard_bounce", 0) + evc.get("mail_blocked", 0)
        bounce_events = max(evc.get("hard_bounce", 0), reply_bounce_map.get(inb.id, 0))
        total_attempted = api_accepted + auth_fails + rate_errs + quota_errs + temp_fails + perm_fails

        conn = _evaluate_connection_health(
            inb,
            gmail_acct=gmail_map.get(inb.id),
            o365_acct=o365_map.get(inb.id),
            smtp_acct=smtp_map.get(inb.id),
            http_acct=http_map.get(inb.id),
            auth_failures_recent=auth_fails,
            now=now,
        )

        dom = (inb.email or "").split("@", 1)[-1].lower()
        if dom not in domain_diag_cache:
            domain_diag_cache[dom] = await check_sender_domain_diagnostics(
                dom, db=db, skip_dns=skip_dns
            )
        dom_diag = domain_diag_cache[dom]

        sending = {
            "total_attempted_sends": total_attempted,
            "api_accepted_sends": api_accepted,
            "provider_confirmed_deliveries": None,  # Gmail API acceptance does not confirm final delivery
            "temporary_failures": temp_fails,
            "permanent_failures": perm_fails,
            "bounce_events": bounce_events,
            "rate_limit_errors": rate_errs,
            "quota_errors": quota_errs,
            "last_successful_send": last_send_at.isoformat() + "Z" if last_send_at else None,
            "last_health_check": now.isoformat() + "Z",
            "note": "Gmail/Provider API acceptance confirms submission only, not final inbox delivery.",
        }

        status, score, reasons = _classify_inbox_status(conn, sending, dom_diag)

        from app.email_health.quota import get_inbox_quota_snapshot
        quota_snap = await get_inbox_quota_snapshot(db, inb, now_utc=now)
        gmail_restricted = bool(quota_errs > 0 and inb.paused)
        recovery_note = (
            "Google has not provided a confirmed recovery time. Check your Gmail account activity and retry when Google allows sending again."
            if gmail_restricted
            else None
        )
        if gmail_restricted:
            reasons.insert(
                0,
                "Gmail has temporarily restricted sending from this inbox. Sending is paused to prevent repeated failures. Google has not provided a confirmed recovery time.",
            )

        out.append({
            "id": inb.id,
            "email": inb.email,
            "display_name": inb.display_name or inb.email,
            "provider": conn["provider"],
            "status": "CRITICAL" if gmail_restricted else status,
            "health_score": score,
            "reasons": reasons,
            "connection": conn,
            "sending": sending,
            "quota": {
                **quota_snap,
                "gmail_limit_restricted": gmail_restricted,
                "recovery_note": recovery_note,
            },
            "domain_diagnostics": dom_diag,
            "campaigns": camps_by_inbox.get(inb.id, []),
            "daily_limit": int(inb.max_emails_per_day or 0),
            "auto_pause_rule": {
                "threshold": inbox_pause_failure_threshold(),
                "description": (
                    f"Inbox is flagged critical or recommended to pause after {inbox_pause_failure_threshold()} "
                    "permanent/auth failures. Unrelated recipient bounces never pause a healthy inbox."
                ),
            },
        })

    return out


async def build_campaign_inbox_matrix(
    db: AsyncSession,
    owner_id: int,
    *,
    days: int = 30,
    campaign_id: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Build exact sender-inbox performance rows scoped to campaigns using EmailLog & events."""
    since = utcnow() - dt.timedelta(days=max(1, min(365, days)))

    stmt = (
        select(
            EmailLog.campaign_id,
            Campaign.name,
            EmailLog.inbox_id,
            Inbox.email,
            Inbox.provider,
            func.count(EmailLog.id),
        )
        .join(Campaign, Campaign.id == EmailLog.campaign_id)
        .outerjoin(Inbox, Inbox.id == EmailLog.inbox_id)
        .where(
            Campaign.owner_id == owner_id,
            EmailLog.sent_at >= since,
        )
    )
    if campaign_id is not None:
        stmt = stmt.where(EmailLog.campaign_id == campaign_id)
    stmt = stmt.group_by(
        EmailLog.campaign_id, Campaign.name, EmailLog.inbox_id, Inbox.email, Inbox.provider
    )
    rows = (await db.execute(stmt)).all()

    # Failure counts per (campaign_id, inbox_id)
    ev_stmt = select(
        EmailDeliveryEvent.campaign_id,
        EmailDeliveryEvent.inbox_id,
        func.count(EmailDeliveryEvent.id),
    ).where(
        EmailDeliveryEvent.owner_id == owner_id,
        EmailDeliveryEvent.occurred_at >= since,
        EmailDeliveryEvent.event_type.in_(
            ("hard_bounce", "permanent_failure", "temporary_failure", "auth_failure", "rate_limited", "quota_exceeded", "mail_blocked")
        ),
    )
    if campaign_id is not None:
        ev_stmt = ev_stmt.where(EmailDeliveryEvent.campaign_id == campaign_id)
    ev_rows = (
        await db.execute(ev_stmt.group_by(EmailDeliveryEvent.campaign_id, EmailDeliveryEvent.inbox_id))
    ).all()
    fail_map = {(cid, iid): int(cnt or 0) for cid, iid, cnt in ev_rows}

    # Reply bounce counts per (campaign_id, inbox_id)
    rb_stmt = (
        select(
            EmailLog.campaign_id,
            EmailLog.inbox_id,
            func.count(func.distinct(LeadReply.id)),
        )
        .join(
            LeadReply,
            (LeadReply.lead_id == EmailLog.lead_id) & (LeadReply.campaign_id == EmailLog.campaign_id),
        )
        .where(
            LeadReply.classification.in_(("BOUNCE", "MAIL_BLOCKED")),
            LeadReply.replied_at >= since,
        )
    )
    if campaign_id is not None:
        rb_stmt = rb_stmt.where(EmailLog.campaign_id == campaign_id)
    rb_rows = (await db.execute(rb_stmt.group_by(EmailLog.campaign_id, EmailLog.inbox_id))).all()
    rb_map = {(cid, iid): int(cnt or 0) for cid, iid, cnt in rb_rows}

    out: list[dict[str, Any]] = []
    for cid, cname, iid, iemail, iprov, sends in rows:
        sends_int = int(sends or 0)
        fails = max(fail_map.get((cid, iid), 0), rb_map.get((cid, iid), 0))
        fail_rate = round((fails / sends_int * 100.0), 1) if sends_int > 0 else 0.0
        health = "CRITICAL" if fail_rate >= 10 else ("WARNING" if fail_rate >= 3 or fails >= 2 else "HEALTHY")
        out.append({
            "campaign_id": cid,
            "campaign_name": cname,
            "inbox_id": iid,
            "inbox_email": iemail or "Unknown / deleted inbox",
            "provider": iprov or "unknown",
            "sends": sends_int,
            "failures": fails,
            "failure_rate_pct": fail_rate,
            "health": health,
        })

    out.sort(key=lambda r: (r["failures"], r["sends"]), reverse=True)
    return out
