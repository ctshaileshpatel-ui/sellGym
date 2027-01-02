"""Prompt 1: Deterministic Pre-Flight Launch Gate (NO AI, zero arbitrary 0-100 score).

Feature flag: ``PREFLIGHT_GATE_ENFORCE`` (defaults to ``False`` = log-only mode).
Every check returns ``BLOCK | WARN | PASS | UNKNOWN`` with a plain-language
reason and concrete fix. DNS timeouts ALWAYS yield ``UNKNOWN`` (never PASS/FAIL).
DKIM returns ``UNKNOWN`` when selector is not known.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import re
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.email_health.domain_diagnostics import check_sender_domain_diagnostics
from app.email_health.quota import get_inbox_quota_snapshot
from app.email_health.validator import (
    DISPOSABLE_DOMAINS,
    normalize_email_and_domain,
    validate_single_email,
)
from app.models import (
    Campaign,
    CampaignInbox,
    CampaignLead,
    Inbox,
    Lead,
    Sequence,
)
from app.time import utcnow

_LINK_RE = re.compile(r"https?://[^\s\"'<>)]+", re.I)


def is_preflight_enforcement_enabled() -> bool:
    raw = (os.getenv("PREFLIGHT_GATE_ENFORCE") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _check_item(
    key: str,
    label: str,
    status: str,  # PASS | WARN | BLOCK | UNKNOWN
    reason: str,
    fix: str = "",
) -> dict[str, str]:
    return {"key": key, "label": label, "status": status, "reason": reason, "fix": fix}


def _estimate_finish_date(
    *,
    eligible_count: int,
    steps_count: int,
    total_daily_cap: int,
    sending_days: Optional[list[int]],
    now_utc: dt.datetime,
) -> dict[str, Any]:
    """Honest estimated finish date based on recipients, steps, cap, and sending days."""
    if eligible_count <= 0 or steps_count <= 0 or total_daily_cap <= 0:
        return {
            "estimated_finish_date": None,
            "estimated_days": None,
            "label": "Estimate unavailable (add contacts, steps, and an active inbox).",
        }
    allowed_weekdays = set(sending_days if sending_days else [0, 1, 2, 3, 4])
    active_days_needed = max(1, math.ceil((eligible_count * steps_count) / total_daily_cap))
    cursor = now_utc.date()
    counted = 0
    safety = 0
    while counted < active_days_needed and safety < 730:
        if cursor.weekday() in allowed_weekdays:
            counted += 1
        if counted < active_days_needed:
            cursor += dt.timedelta(days=1)
        safety += 1
    return {
        "estimated_finish_date": cursor.isoformat(),
        "estimated_days": (cursor - now_utc.date()).days + 1,
        "label": f"Estimate only — depends on inbox health, replies, and Gmail's independent limits (~{cursor.isoformat()}).",
    }


async def run_campaign_preflight(
    db: AsyncSession,
    campaign: Campaign,
    *,
    skip_dns: bool = False,
) -> dict[str, Any]:
    """Run all deterministic Pre-Flight checks for *campaign*."""
    now = utcnow()
    checks: list[dict[str, str]] = []

    # 1. Load enrolled leads & sequences & inboxes (tenant-scoped by campaign.owner_id)
    lead_rows = (
        await db.execute(
            select(Lead, CampaignLead)
            .join(CampaignLead, CampaignLead.lead_id == Lead.id)
            .where(CampaignLead.campaign_id == campaign.id, Lead.owner_id == campaign.owner_id)
        )
    ).all()
    sequences = (
        await db.execute(select(Sequence).where(Sequence.campaign_id == campaign.id).order_by(Sequence.position.asc()))
    ).scalars().all()
    inboxes = (
        await db.execute(
            select(Inbox)
            .join(CampaignInbox, CampaignInbox.inbox_id == Inbox.id)
            .where(CampaignInbox.campaign_id == campaign.id, Inbox.owner_id == campaign.owner_id, Inbox.is_deleted.is_(False))
        )
    ).scalars().all()

    total_leads = len(lead_rows)
    seen_emails: set[str] = set()
    syntax_bad = 0
    disposable_cnt = 0
    duplicate_cnt = 0
    suppressed_cnt = 0
    eligible_cnt = 0
    missing_mx_cnt = 0
    dns_unknown_cnt = 0

    for lead, cl in lead_rows:
        norm, dom, _local, ok, _err = normalize_email_and_domain(lead.email or "")
        if not ok:
            syntax_bad += 1
            continue
        if norm in seen_emails:
            duplicate_cnt += 1
        seen_emails.add(norm)
        if dom in DISPOSABLE_DOMAINS:
            disposable_cnt += 1
            continue
        st = (lead.status or "").lower()
        enr = (cl.enrollment_status or "").lower()
        if st in ("unsubscribed", "bounced", "invalid") or enr in ("unsubscribed", "bounced", "wrong_person"):
            suppressed_cnt += 1
            continue
        if not skip_dns and eligible_cnt < 50:
            v = await validate_single_email(norm, db=db, owner_id=campaign.owner_id, skip_dns=False, persist=False)
            if v.status == "INVALID":
                missing_mx_cnt += 1
                continue
            if v.status in ("TEMPORARY_CHECK_FAILURE", "UNKNOWN"):
                dns_unknown_cnt += 1
        eligible_cnt += 1

    checks.append(
        _check_item(
            "syntax",
            "Email syntax",
            "BLOCK" if syntax_bad > 0 and eligible_cnt == 0 else ("WARN" if syntax_bad > 0 else "PASS"),
            f"{syntax_bad} invalid email address(es) found." if syntax_bad else "All checked addresses have valid syntax.",
            "Remove or fix invalid addresses in Contacts & Leads." if syntax_bad else "",
        )
    )
    checks.append(
        _check_item(
            "disposable",
            "Disposable domains",
            "WARN" if disposable_cnt > 0 else "PASS",
            f"{disposable_cnt} disposable email address(es) detected." if disposable_cnt else "No known disposable addresses detected.",
            "Suppress disposable contacts before launching." if disposable_cnt else "",
        )
    )
    checks.append(
        _check_item(
            "duplicates",
            "Duplicate contacts",
            "WARN" if duplicate_cnt > 0 else "PASS",
            f"{duplicate_cnt} duplicate email address(es) in this campaign." if duplicate_cnt else "No duplicate email addresses.",
            "Deduplicate contacts in Contacts & Leads." if duplicate_cnt else "",
        )
    )
    checks.append(
        _check_item(
            "suppressed",
            "Suppressed / bounced / unsubscribed",
            "WARN" if suppressed_cnt > 0 else "PASS",
            f"{suppressed_cnt} contact(s) are already unsubscribed, bounced, or suppressed (auto-blocked on send)." if suppressed_cnt else "No suppressed contacts in list.",
            "Remove suppressed contacts or keep them — they remain blocked at send time." if suppressed_cnt else "",
        )
    )
    if skip_dns:
        checks.append(_check_item("mx", "Recipient MX lookup", "UNKNOWN", "DNS lookup skipped for this check.", "Run full pre-flight with DNS enabled."))
    elif missing_mx_cnt > 0:
        checks.append(_check_item("mx", "Recipient MX lookup", "WARN", f"{missing_mx_cnt} address(es) have missing/null MX records.", "Clean flagged addresses before sending."))
    elif dns_unknown_cnt > 0:
        checks.append(_check_item("mx", "Recipient MX lookup", "UNKNOWN", f"DNS timed out or was inconclusive for {dns_unknown_cnt} address(es). Never treated as PASS or FAIL.", "Retry pre-flight check shortly."))
    else:
        checks.append(_check_item("mx", "Recipient MX lookup", "PASS", "Checked recipient domains have usable MX records (does not guarantee individual mailbox existence).", ""))

    # 2. Content & visible unsubscribe check
    max_links = 0
    missing_unsub_steps = 0
    for seq in sequences:
        body = seq.body or ""
        links = _LINK_RE.findall(body)
        max_links = max(max_links, len(links))
        if "unsubscribe" not in body.lower() and "/u/" not in body.lower():
            missing_unsub_steps += 1
    checks.append(
        _check_item(
            "unsubscribe_link",
            "Visible unsubscribe footer",
            "PASS" if missing_unsub_steps == 0 else "WARN",
            (
                "Every sequence step contains an unsubscribe reference."
                if missing_unsub_steps == 0
                else f"{missing_unsub_steps} step(s) omit an inline unsubscribe link (sellGym auto-appends one at send time)."
            ),
            "Keep 'Include unsubscribe header' enabled or add {{unsubscribe_link}} explicitly." if missing_unsub_steps else "",
        )
    )
    checks.append(
        _check_item(
            "link_count",
            "Link count per email",
            "WARN" if max_links > 4 else "PASS",
            f"Highest link count in a single step is {max_links}." + (" High link counts can increase spam filtering." if max_links > 4 else ""),
            "Keep cold/follow-up emails to 1–3 relevant links." if max_links > 4 else "",
        )
    )

    # 3. Sender inbox, rolling 24h quota, SPF / DKIM / DMARC
    total_cap = 0
    total_remaining = 0
    for inb in inboxes:
        snap = await get_inbox_quota_snapshot(db, inb, now_utc=now)
        if not inb.paused:
            total_cap += snap["configured_daily_limit"]
            total_remaining += snap["remaining_app_quota"]

    if not inboxes:
        checks.append(_check_item("inboxes", "Connected sender inbox", "BLOCK", "No sender inbox is assigned to this campaign.", "Assign at least one connected inbox in Campaign Settings."))
    elif total_cap == 0:
        checks.append(_check_item("inboxes", "Connected sender inbox", "BLOCK", "All assigned sender inboxes are paused.", "Resume or fix the paused inbox before launching."))
    else:
        checks.append(
            _check_item(
                "quota_24h",
                "Rolling 24h inbox quota (all campaigns)",
                "WARN" if total_remaining == 0 else "PASS",
                f"{total_remaining} of {total_cap} rolling-24h app send slots remaining across assigned inbox(es).",
                "Wait for rolling 24h slots to free up — sellGym shares quota across all campaigns." if total_remaining == 0 else "",
            )
        )

    if inboxes:
        dom = (inboxes[0].email or "").split("@", 1)[-1].lower()
        diag = await check_sender_domain_diagnostics(dom, db=db, skip_dns=skip_dns)
        for key, label, fld in (
            ("spf", "Sender SPF record", "spf_status"),
            ("dmarc", "Sender DMARC record", "dmarc_status"),
            ("dkim", "Sender DKIM record", "dkim_status"),
        ):
            raw_st = str(diag.get(fld) or "UNKNOWN").upper()
            if raw_st == "PASS":
                checks.append(_check_item(key, label, "PASS", f"{label} detected.", ""))
            elif raw_st in ("UNKNOWN", "TEMP_ERROR", ""):
                extra = " (DKIM requires a known selector to verify — shown as UNKNOWN, not FAIL.)" if key == "dkim" else ""
                checks.append(_check_item(key, label, "UNKNOWN", f"{label} could not be confirmed{extra}", "Verify DNS settings in your domain provider."))
            elif raw_st == "WARNING":
                checks.append(_check_item(key, label, "WARN", f"{label} has a configuration warning.", "Review DNS alignment / policy."))
            else:
                checks.append(_check_item(key, label, "WARN", f"{label} appears missing or misconfigured.", f"Publish a valid {key.upper()} DNS TXT record."))

    has_block = any(c["status"] == "BLOCK" for c in checks)
    has_warn = any(c["status"] == "WARN" for c in checks)
    overall = "BLOCK" if has_block else ("WARN" if has_warn else "PASS")

    estimate = _estimate_finish_date(
        eligible_count=eligible_cnt,
        steps_count=len(sequences),
        total_daily_cap=total_cap,
        sending_days=getattr(campaign, "sending_days", None),
        now_utc=now,
    )

    return {
        "campaign_id": campaign.id,
        "overall_status": overall,
        "mode": "enforce" if is_preflight_enforcement_enabled() else "log_only",
        "total_contacts": total_leads,
        "eligible_contacts": eligible_cnt,
        "sequence_steps": len(sequences),
        "checks": checks,
        "estimate": estimate,
        "disclaimer": (
            "Checks reduce avoidable failures using deterministic rules only. "
            "No check can guarantee inbox placement or observe external Gmail sending activity."
        ),
    }
