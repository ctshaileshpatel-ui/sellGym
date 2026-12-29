"""Deterministic Date-Triggered Automation & Annual Recurrence Engine.

Reuses the existing Campaign, CampaignLead, durable_jobs, approval gate,
prospect_local_timezone resolution, stop_on_reply, and suppression checks.
It NEVER sends emails directly and NEVER activates unapproved campaigns.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.campaign_approval import is_campaign_authorized_to_send
from app.durable_jobs import enqueue_job
from app.models import (
    Campaign,
    CampaignLead,
    DateAutomation,
    DateAutomationRun,
    EmailValidationRecord,
    Lead,
)
from app.time import utcnow

log = logging.getLogger(__name__)

TRIGGER_TYPES = frozenset(
    {"renewal_date", "birthday", "anniversary", "next_followup_date", "festival"}
)

BLOCKED_LEAD_STATUSES = frozenset({"bounced", "unsubscribed", "invalid", "suppressed"})
BLOCKED_VALIDATION_STATUSES = frozenset(
    {"HARD_BOUNCED", "UNSUBSCRIBED", "SUPPRESSED", "INVALID", "DISPOSABLE"}
)
BLOCKED_ENROLLMENT_STATUSES = frozenset({"bounced", "unsubscribed", "wrong_person"})

# Editable festival reference calendar (fixed Gregorian dates + editable lunar estimates).
FESTIVAL_CALENDAR: list[dict[str, Any]] = [
    {"key": "new_year", "label": "New Year's Day", "default_date": "2027-01-01", "fixed": True},
    {"key": "holi", "label": "Holi (confirm lunar date)", "default_date": "2027-03-22", "fixed": False},
    {"key": "eid_fitr", "label": "Eid al-Fitr (confirm lunar date)", "default_date": "2027-03-10", "fixed": False},
    {"key": "diwali", "label": "Diwali (confirm lunar date)", "default_date": "2027-10-29", "fixed": False},
    {"key": "christmas", "label": "Christmas Day", "default_date": "2027-12-25", "fixed": True},
]

AUTOMATION_PRESETS: list[dict[str, Any]] = [
    {"key": "renewal_30d", "name": "Renewal Reminder (30 days before)", "trigger_type": "renewal_date", "days_offset": -30, "repeat_annually": False},
    {"key": "renewal_15d", "name": "Renewal Reminder (15 days before)", "trigger_type": "renewal_date", "days_offset": -15, "repeat_annually": False},
    {"key": "renewal_7d", "name": "Renewal Reminder (7 days before)", "trigger_type": "renewal_date", "days_offset": -7, "repeat_annually": False},
    {"key": "birthday_day", "name": "Birthday Wishes (on the day)", "trigger_type": "birthday", "days_offset": 0, "repeat_annually": True},
    {"key": "anniversary_day", "name": "Anniversary Wishes (on the day)", "trigger_type": "anniversary", "days_offset": 0, "repeat_annually": True},
    {"key": "followup_due", "name": "Follow-Up Due Today", "trigger_type": "next_followup_date", "days_offset": 0, "repeat_annually": False},
    {"key": "diwali_greet", "name": "Diwali Greeting (1 day before)", "trigger_type": "festival", "festival_key": "diwali", "festival_date": "2027-10-29", "days_offset": -1, "repeat_annually": False},
    {"key": "christmas_greet", "name": "Christmas Greeting", "trigger_type": "festival", "festival_key": "christmas", "festival_date": "2027-12-25", "days_offset": 0, "repeat_annually": True},
    {"key": "new_year_greet", "name": "New Year Wishes", "trigger_type": "festival", "festival_key": "new_year", "festival_date": "2027-01-01", "days_offset": 0, "repeat_annually": True},
]


def _lead_local_today(lead: Lead, fallback_utc_date: dt.date, now_utc: Optional[dt.datetime] = None) -> dt.date:
    """Resolve the prospect's local calendar date if they have a valid IANA timezone."""
    tz_name = (getattr(lead, "timezone", None) or "").strip()
    if tz_name:
        try:
            tz = ZoneInfo(tz_name)
            base_utc = now_utc or utcnow()
            if base_utc.tzinfo is None:
                base_utc = base_utc.replace(tzinfo=dt.timezone.utc)
            return base_utc.astimezone(tz).date()
        except Exception:
            pass
    return fallback_utc_date


def _safe_date_in_year(month: int, day: int, year: int) -> dt.date:
    try:
        return dt.date(year, month, day)
    except ValueError:
        # Feb 29 maps cleanly to Feb 28 in non-leap years
        return dt.date(year, 2, 28)


def resolve_trigger_occurrence(
    automation: DateAutomation,
    lead: Lead,
    local_today: dt.date,
) -> Optional[str]:
    """Return ``occurrence_key`` (``YYYY-MM-DD``) if *lead* fires on *local_today*, else None."""
    ttype = (automation.trigger_type or "").lower()
    raw_date: Optional[str] = None
    if ttype == "festival":
        raw_date = automation.festival_date
    elif ttype == "renewal_date":
        raw_date = lead.renewal_date
    elif ttype == "birthday":
        raw_date = lead.birthday
    elif ttype == "anniversary":
        raw_date = lead.anniversary
    elif ttype == "next_followup_date":
        raw_date = lead.next_followup_date
    else:
        return None

    if not raw_date:
        return None
    try:
        parsed = dt.date.fromisoformat(str(raw_date).strip())
    except ValueError:
        return None

    offset = int(automation.days_offset or 0)
    if not automation.repeat_annually:
        send_on = parsed + dt.timedelta(days=offset)
        return parsed.isoformat() if send_on == local_today else None

    # Annual recurrence: check adjacent years so offsets crossing Dec/Jan match properly
    for year in (local_today.year - 1, local_today.year, local_today.year + 1):
        occ = _safe_date_in_year(parsed.month, parsed.day, year)
        if occ + dt.timedelta(days=offset) == local_today:
            return occ.isoformat()
    return None


def _matches_filters(automation: DateAutomation, lead: Lead) -> bool:
    stage_f = (automation.stage_filter or "").strip().lower()
    if stage_f and (lead.client_stage or "active").lower() != stage_f:
        return False
    tag_f = (automation.tag_filter or "").strip().lower()
    if tag_f:
        lead_tags = {str(t).strip().lower() for t in (lead.tags or []) if t}
        if tag_f not in lead_tags:
            return False
    return True


async def evaluate_automation_matches(
    db: AsyncSession,
    automation: DateAutomation,
    *,
    now_utc: Optional[dt.datetime] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Evaluate (and optionally enroll) all leads matching *automation* today."""
    ref_utc = now_utc or utcnow()
    fallback_date = ref_utc.date()

    campaign = (
        await db.execute(
            select(Campaign).where(
                Campaign.id == automation.campaign_id,
                Campaign.owner_id == automation.owner_id,
            )
        )
    ).scalar_one_or_none()
    if campaign is None:
        return {
            "automation_id": automation.id,
            "campaign_id": automation.campaign_id,
            "campaign_authorized": False,
            "campaign_reason": "Target campaign not found",
            "dry_run": dry_run,
            "matched": 0,
            "enrolled": 0,
            "skipped": 0,
            "items": [],
        }

    camp_ok, camp_reason = is_campaign_authorized_to_send(campaign)

    leads = (
        await db.execute(
            select(Lead)
            .where(Lead.owner_id == automation.owner_id)
            .order_by(Lead.id.asc())
        )
    ).scalars().all()

    existing_runs_rows = (
        await db.execute(
            select(DateAutomationRun.lead_id, DateAutomationRun.occurrence_key, DateAutomationRun.status)
            .where(DateAutomationRun.automation_id == automation.id)
        )
    ).all()
    already_processed = {(r.lead_id, r.occurrence_key): r.status for r in existing_runs_rows}

    enrollments = (
        await db.execute(
            select(CampaignLead).where(CampaignLead.campaign_id == campaign.id)
        )
    ).scalars().all()
    enrollment_by_lead = {e.lead_id: e for e in enrollments}

    val_rows = (
        await db.execute(
            select(EmailValidationRecord.email_normalized, EmailValidationRecord.status)
            .where(EmailValidationRecord.owner_id == automation.owner_id)
        )
    ).all()
    val_status_map = {r.email_normalized.lower(): (r.status or "").upper() for r in val_rows if r.email_normalized}

    items: list[dict[str, Any]] = []
    enrolled_count = 0
    skipped_count = 0
    matched_count = 0

    for lead in leads:
        if not _matches_filters(automation, lead):
            continue
        local_today = _lead_local_today(lead, fallback_date, ref_utc)
        occ_key = resolve_trigger_occurrence(automation, lead, local_today)
        if not occ_key:
            continue

        matched_count += 1
        prev_status = already_processed.get((lead.id, occ_key))
        if prev_status == "enrolled":
            skipped_count += 1
            items.append({
                "lead_id": lead.id,
                "email": lead.email,
                "name": lead.name or "",
                "occurrence_key": occ_key,
                "action": "skipped_duplicate",
                "reason": "Already enrolled for this occurrence",
            })
            continue

        # Hard bounce / unsubscribe / invalid / Email Health suppression check
        lead_st = (lead.status or "").lower()
        norm_email = (lead.email or "").strip().lower()
        val_st = val_status_map.get(norm_email, "")
        if lead_st in BLOCKED_LEAD_STATUSES or val_st in BLOCKED_VALIDATION_STATUSES:
            reason = (
                f"Lead status is '{lead_st}'"
                if lead_st in BLOCKED_LEAD_STATUSES
                else f"Email Health status is '{val_st}'"
            )
            skipped_count += 1
            items.append({
                "lead_id": lead.id,
                "email": lead.email,
                "name": lead.name or "",
                "occurrence_key": occ_key,
                "action": "skipped_suppressed",
                "reason": reason,
            })
            if not dry_run and (lead.id, occ_key) not in already_processed:
                db.add(DateAutomationRun(
                    automation_id=automation.id,
                    lead_id=lead.id,
                    owner_id=automation.owner_id,
                    occurrence_key=occ_key,
                    status="skipped_suppressed",
                    reason=reason[:255],
                ))
            continue

        # Existing CampaignLead check: preserve history, never re-enroll opted-out/completed rows
        existing_cl = enrollment_by_lead.get(lead.id)
        if existing_cl is not None:
            cl_st = (existing_cl.enrollment_status or "").lower()
            action = "skipped_opted_out" if cl_st in BLOCKED_ENROLLMENT_STATUSES else "skipped_duplicate"
            reason = (
                f"Campaign status is '{cl_st}' (protected)"
                if action == "skipped_opted_out"
                else "Already enrolled in target campaign (history preserved)"
            )
            skipped_count += 1
            items.append({
                "lead_id": lead.id,
                "email": lead.email,
                "name": lead.name or "",
                "occurrence_key": occ_key,
                "action": action,
                "reason": reason,
            })
            if not dry_run and (lead.id, occ_key) not in already_processed:
                db.add(DateAutomationRun(
                    automation_id=automation.id,
                    lead_id=lead.id,
                    owner_id=automation.owner_id,
                    occurrence_key=occ_key,
                    status=action,
                    reason=reason[:255],
                ))
            continue

        # Campaign approval safety gate: NEVER bypass approval
        if not camp_ok:
            skipped_count += 1
            items.append({
                "lead_id": lead.id,
                "email": lead.email,
                "name": lead.name or "",
                "occurrence_key": occ_key,
                "action": "skipped_unapproved",
                "reason": camp_reason,
            })
            if not dry_run and (lead.id, occ_key) not in already_processed:
                db.add(DateAutomationRun(
                    automation_id=automation.id,
                    lead_id=lead.id,
                    owner_id=automation.owner_id,
                    occurrence_key=occ_key,
                    status="skipped_unapproved",
                    reason=camp_reason[:255],
                ))
            continue

        # Safe to enroll
        items.append({
            "lead_id": lead.id,
            "email": lead.email,
            "name": lead.name or "",
            "occurrence_key": occ_key,
            "action": "would_enroll" if dry_run else "enrolled",
            "reason": "Matched trigger date and passed safety checks",
        })
        if not dry_run:
            db.add(CampaignLead(
                campaign_id=campaign.id,
                lead_id=lead.id,
                enrollment_status="active",
            ))
            db.add(DateAutomationRun(
                automation_id=automation.id,
                lead_id=lead.id,
                owner_id=automation.owner_id,
                occurrence_key=occ_key,
                status="enrolled",
                reason="Enrolled via date automation",
            ))
            enrolled_count += 1

    if not dry_run:
        automation.last_run_at = ref_utc
        automation.last_enrolled_count = enrolled_count
        if enrolled_count > 0:
            await db.flush()
            # Reuse the existing durable queue & APScheduler recalculation job
            await enqueue_job(
                db,
                "recalculate_campaign",
                {"campaign_id": campaign.id},
                dedupe_key=f"recalc:campaign:{campaign.id}",
            )
        await db.commit()

    return {
        "automation_id": automation.id,
        "campaign_id": campaign.id,
        "campaign_authorized": camp_ok,
        "campaign_reason": camp_reason,
        "dry_run": dry_run,
        "matched": matched_count,
        "enrolled": enrolled_count,
        "skipped": skipped_count,
        "items": items[:200],
    }


async def run_due_date_automations(db: AsyncSession, *, now_utc: Optional[dt.datetime] = None) -> dict[str, int]:
    """Run all enabled DateAutomation rules across tenants (isolated per automation)."""
    rules = (
        await db.execute(
            select(DateAutomation)
            .where(DateAutomation.enabled.is_(True))
            .order_by(DateAutomation.id.asc())
        )
    ).scalars().all()
    total_enrolled = 0
    total_skipped = 0
    for rule in rules:
        try:
            res = await evaluate_automation_matches(db, rule, now_utc=now_utc, dry_run=False)
            total_enrolled += int(res.get("enrolled", 0))
            total_skipped += int(res.get("skipped", 0))
        except Exception:
            await db.rollback()
            log.exception("[DATE-AUTO] Failed evaluating automation id=%s", rule.id)
    return {"rules_checked": len(rules), "enrolled": total_enrolled, "skipped": total_skipped}
