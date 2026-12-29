"""Deterministic Date-Triggered Automation & Annual Recurrence Engine.

Supports renewals, birthdays, anniversaries, follow-up dates, country-wise
festival greetings (IN / US / GB / AU / AE / DE / etc.), and scheduled payment
follow-ups. Reuses the existing Campaign, CampaignLead, durable_jobs, approval
gate, prospect_local_timezone resolution, stop_on_reply, and suppression checks.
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

# Map common country names & IANA timezone prefixes -> ISO 2-letter country code
_COUNTRY_NAME_TO_CODE: dict[str, str] = {
    "india": "IN",
    "united states": "US",
    "united states of america": "US",
    "usa": "US",
    "u.s.": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "england": "GB",
    "australia": "AU",
    "canada": "CA",
    "germany": "DE",
    "deutschland": "DE",
    "france": "FR",
    "united arab emirates": "AE",
    "uae": "AE",
    "saudi arabia": "SA",
    "qatar": "QA",
    "singapore": "SG",
    "netherlands": "NL",
    "new zealand": "NZ",
}

_TZ_TO_COUNTRY: dict[str, str] = {
    "Asia/Kolkata": "IN",
    "Asia/Calcutta": "IN",
    "Asia/Dubai": "AE",
    "Asia/Riyadh": "SA",
    "Asia/Qatar": "QA",
    "Asia/Singapore": "SG",
    "Europe/London": "GB",
    "Europe/Berlin": "DE",
    "Europe/Paris": "FR",
    "Europe/Amsterdam": "NL",
    "Australia/": "AU",
    "Pacific/Auckland": "NZ",
    "America/Toronto": "CA",
    "America/Vancouver": "CA",
    "America/Montreal": "CA",
    "America/": "US",
}

COUNTRY_OPTIONS: list[dict[str, str]] = [
    {"code": "IN", "label": "India (IN)"},
    {"code": "US", "label": "United States (US)"},
    {"code": "GB", "label": "United Kingdom (GB)"},
    {"code": "AU", "label": "Australia (AU)"},
    {"code": "CA", "label": "Canada (CA)"},
    {"code": "AE", "label": "UAE (AE)"},
    {"code": "DE", "label": "Germany (DE)"},
    {"code": "SG", "label": "Singapore (SG)"},
]

FESTIVAL_CALENDAR: list[dict[str, Any]] = [
    {"key": "new_year", "label": "New Year's Day (Global)", "default_date": "2027-01-01", "fixed": True, "countries": ""},
    {"key": "holi", "label": "Holi (India — confirm lunar date)", "default_date": "2027-03-22", "fixed": False, "countries": "IN"},
    {"key": "eid_fitr", "label": "Eid al-Fitr (confirm lunar date)", "default_date": "2027-03-10", "fixed": False, "countries": "AE,SA,QA,IN"},
    {"key": "diwali", "label": "Diwali (India — confirm lunar date)", "default_date": "2027-10-29", "fixed": False, "countries": "IN"},
    {"key": "christmas", "label": "Christmas Day (Global / West)", "default_date": "2027-12-25", "fixed": True, "countries": "US,GB,AU,CA,DE,FR,NZ"},
]

AUTOMATION_PRESETS: list[dict[str, Any]] = [
    {"key": "payment_due_0", "name": "Payment Due Reminder (on due date)", "trigger_type": "renewal_date", "days_offset": 0, "repeat_annually": False, "country_filter": ""},
    {"key": "payment_overdue_7", "name": "Overdue Invoice Follow-Up (+7 days)", "trigger_type": "renewal_date", "days_offset": 7, "repeat_annually": False, "country_filter": ""},
    {"key": "payment_final_14", "name": "Friendly Final Payment Reminder (+14 days)", "trigger_type": "renewal_date", "days_offset": 14, "repeat_annually": False, "country_filter": ""},
    {"key": "renewal_30d", "name": "Renewal Reminder (30 days before)", "trigger_type": "renewal_date", "days_offset": -30, "repeat_annually": False, "country_filter": ""},
    {"key": "renewal_7d", "name": "Renewal Reminder (7 days before)", "trigger_type": "renewal_date", "days_offset": -7, "repeat_annually": False, "country_filter": ""},
    {"key": "birthday_day", "name": "Birthday Wishes (Annual)", "trigger_type": "birthday", "days_offset": 0, "repeat_annually": True, "country_filter": ""},
    {"key": "anniversary_day", "name": "Anniversary Wishes (Annual)", "trigger_type": "anniversary", "days_offset": 0, "repeat_annually": True, "country_filter": ""},
    {"key": "followup_due", "name": "Follow-Up Due Today", "trigger_type": "next_followup_date", "days_offset": 0, "repeat_annually": False, "country_filter": ""},
    {"key": "diwali_in", "name": "Diwali Greeting — India (IN)", "trigger_type": "festival", "festival_key": "diwali", "festival_date": "2027-10-29", "days_offset": -1, "repeat_annually": False, "country_filter": "IN"},
    {"key": "holi_in", "name": "Holi Greeting — India (IN)", "trigger_type": "festival", "festival_key": "holi", "festival_date": "2027-03-22", "days_offset": 0, "repeat_annually": False, "country_filter": "IN"},
    {"key": "christmas_west", "name": "Merry Christmas — US/UK/AU/CA/DE", "trigger_type": "festival", "festival_key": "christmas", "festival_date": "2027-12-25", "days_offset": -1, "repeat_annually": True, "country_filter": "US,GB,AU,CA,DE"},
    {"key": "eid_mena", "name": "Eid Mubarak — UAE/SA/QA", "trigger_type": "festival", "festival_key": "eid_fitr", "festival_date": "2027-03-10", "days_offset": 0, "repeat_annually": False, "country_filter": "AE,SA,QA"},
    {"key": "new_year_global", "name": "Happy New Year — Global", "trigger_type": "festival", "festival_key": "new_year", "festival_date": "2027-01-01", "days_offset": 0, "repeat_annually": True, "country_filter": ""},
]


def _resolve_lead_country_code(lead: Lead) -> str:
    """Deterministically infer 2-letter ISO code from country_code, country_name, or timezone."""
    cc = (getattr(lead, "country_code", None) or "").strip().upper()
    if len(cc) == 2 and cc.isalpha():
        return cc
    cname = (getattr(lead, "country_name", None) or "").strip().lower()
    if cname:
        if len(cname) == 2 and cname.isalpha():
            return cname.upper()
        if cname in _COUNTRY_NAME_TO_CODE:
            return _COUNTRY_NAME_TO_CODE[cname]
    tz_name = (getattr(lead, "timezone", None) or "").strip()
    if tz_name:
        for prefix, code in _TZ_TO_COUNTRY.items():
            if tz_name == prefix or (prefix.endswith("/") and tz_name.startswith(prefix)):
                return code
    return ""


def _parse_country_filter(raw: Optional[str]) -> set[str]:
    if not raw:
        return set()
    tokens: set[str] = set()
    for part in str(raw).split(","):
        p = part.strip()
        if not p:
            continue
        low = p.lower()
        if len(p) == 2 and p.isalpha():
            tokens.add(p.upper())
        elif low in _COUNTRY_NAME_TO_CODE:
            tokens.add(_COUNTRY_NAME_TO_CODE[low])
        else:
            tokens.add(p.upper())
    return tokens


def _lead_local_today(lead: Lead, fallback_utc_date: dt.date, now_utc: Optional[dt.datetime] = None) -> dt.date:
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
    allowed_countries = _parse_country_filter(getattr(automation, "country_filter", None))
    if allowed_countries:
        lead_cc = _resolve_lead_country_code(lead)
        if not lead_cc or lead_cc not in allowed_countries:
            return False
    return True


async def evaluate_automation_matches(
    db: AsyncSession,
    automation: DateAutomation,
    *,
    now_utc: Optional[dt.datetime] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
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
                "country": _resolve_lead_country_code(lead),
                "occurrence_key": occ_key,
                "action": "skipped_duplicate",
                "reason": "Already enrolled for this occurrence",
            })
            continue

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
                "country": _resolve_lead_country_code(lead),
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
                "country": _resolve_lead_country_code(lead),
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

        if not camp_ok:
            skipped_count += 1
            items.append({
                "lead_id": lead.id,
                "email": lead.email,
                "name": lead.name or "",
                "country": _resolve_lead_country_code(lead),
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

        items.append({
            "lead_id": lead.id,
            "email": lead.email,
            "name": lead.name or "",
            "country": _resolve_lead_country_code(lead),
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
