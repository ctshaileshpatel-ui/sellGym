"""Smart Client CRM API: client profiles, tags, key dates, notes & upcoming reminders."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.campaign_approval import is_campaign_authorized_to_send
from app.crm_automations import FESTIVAL_CALENDAR
from app.crm_presets import DEFAULT_INDUSTRY, INDUSTRY_PRESETS, get_preset, list_presets_summary
from app.database import get_db
from app.models import (
    AppSetting,
    Campaign,
    ClientChecklist,
    ClientChecklistItem,
    ClientNote,
    DateAutomation,
    Lead,
    User,
)

router = APIRouter(prefix="/api/crm", tags=["crm"])

CLIENT_STAGES = frozenset({"active", "renewal_due", "follow_up", "at_risk", "past_client", "prospect"})
NOTE_TYPES = frozenset({"note", "call", "whatsapp", "meeting", "renewal", "document"})
INDUSTRY_PRESETS = frozenset({"agency", "accounting", "insurance_amc", "clinic", "general"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_iso_date(val: Optional[str], field_name: str) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    if not _ISO_DATE_RE.fullmatch(s):
        raise HTTPException(400, f"{field_name} must be in YYYY-MM-DD format")
    try:
        dt.date.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid calendar date for {field_name}: {s}") from exc
    return s


def _clean_tags(raw_tags: Optional[list[str]]) -> list[str]:
    if not raw_tags:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for t in raw_tags:
        s = str(t or "").strip()[:40]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:25]


def _serialize_client(lead: Lead) -> dict[str, Any]:
    return {
        "id": lead.id,
        "email": lead.email,
        "name": lead.name or "",
        "company": lead.company or ((lead.custom_data or {}).get("company") if isinstance(lead.custom_data, dict) else None) or "",
        "phone": lead.phone or "",
        "status": lead.status or "active",
        "client_stage": lead.client_stage or "active",
        "tags": list(lead.tags or []),
        "birthday": lead.birthday,
        "anniversary": lead.anniversary,
        "renewal_date": lead.renewal_date,
        "next_followup_date": lead.next_followup_date,
        "deal_value": lead.deal_value or "",
        "industry_preset": lead.industry_preset or "general",
        "email_verification_status": lead.email_verification_status,
        "timezone": lead.timezone,
        "country_name": lead.country_name,
        "city": lead.city,
        "created_at": lead.created_at.isoformat() + "Z" if lead.created_at else None,
    }


def _serialize_note(note: ClientNote) -> dict[str, Any]:
    return {
        "id": note.id,
        "lead_id": note.lead_id,
        "note_type": note.note_type,
        "body": note.body,
        "created_at": note.created_at.isoformat() + "Z" if note.created_at else None,
    }


def _wa_url(phone: Optional[str], message: str) -> Optional[str]:
    digits = re.sub(r"[^0-9]", "", phone or "")
    if not digits:
        return None
    return f"https://wa.me/{digits}?text={quote(message)}"


@router.get("/today")
async def get_today_hub(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Unified 'Today's Follow-Ups' home dashboard aggregated strictly from real DB records."""
    today = dt.date.today()

    # Workspace role preset + whether user explicitly picked one during onboarding
    sk = f"crm_industry_{user.id}"
    ws_row = (await db.execute(select(AppSetting).where(AppSetting.key == sk))).scalar_one_or_none()
    industry_chosen = bool(ws_row and ws_row.value and ws_row.value in INDUSTRY_PRESETS)
    industry_key = ws_row.value if industry_chosen else DEFAULT_INDUSTRY

    leads = (await db.execute(select(Lead).where(Lead.owner_id == user.id))).scalars().all()
    lead_map = {l.id: l for l in leads}

    checklists = (
        await db.execute(
            select(ClientChecklist).where(
                ClientChecklist.owner_id == user.id,
                ClientChecklist.status == "open",
            )
        )
    ).scalars().all()
    cl_ids = [c.id for c in checklists]
    cl_items_by_parent: dict[int, list[ClientChecklistItem]] = {cid: [] for cid in cl_ids}
    if cl_ids:
        all_items = (
            await db.execute(
                select(ClientChecklistItem).where(ClientChecklistItem.checklist_id.in_(cl_ids))
            )
        ).scalars().all()
        for it in all_items:
            cl_items_by_parent.setdefault(it.checklist_id, []).append(it)

    campaigns = (await db.execute(select(Campaign).where(Campaign.owner_id == user.id))).scalars().all()
    camp_map = {c.id: c for c in campaigns}

    automations = (
        await db.execute(select(DateAutomation).where(DateAutomation.owner_id == user.id))
    ).scalars().all()

    action_items: list[dict[str, Any]] = []
    overdue_checklists = 0
    due_today_checklists = 0
    pending_items_total = 0

    for cc in checklists:
        pending_labels = [it.label for it in cl_items_by_parent.get(cc.id, []) if it.status == "pending"]
        if not pending_labels:
            continue
        pending_items_total += len(pending_labels)
        days_left: Optional[int] = None
        if cc.due_date:
            try:
                days_left = (dt.date.fromisoformat(cc.due_date) - today).days
            except ValueError:
                days_left = None
        if days_left is not None and days_left < 0:
            overdue_checklists += 1
        elif days_left == 0:
            due_today_checklists += 1
        elif days_left is not None and days_left > 7:
            continue

        lead = lead_map.get(cc.lead_id)
        if lead is None:
            continue
        first_name = (lead.name or lead.company or lead.email or "there").split(" ")[0]
        due_str = cc.due_date or "soon"
        wa_msg = (
            f"Hi {first_name}, quick reminder for {cc.title} (due {due_str}). "
            f"Still pending: {', '.join(pending_labels[:5])}. Please reply once sent. Thanks!"
        )
        priority_bucket = 0 if (days_left is not None and days_left < 0) else (1 if days_left == 0 else 2)
        action_items.append({
            "kind": "checklist",
            "id": f"cl-{cc.id}",
            "checklist_id": cc.id,
            "lead_id": lead.id,
            "client_name": lead.name or lead.email,
            "client_email": lead.email,
            "company": lead.company or "",
            "title": cc.title,
            "date": cc.due_date,
            "days_away": days_left,
            "overdue": bool(days_left is not None and days_left < 0),
            "pending_count": len(pending_labels),
            "reason": (
                f"{len(pending_labels)} pending item(s)"
                + (f" · {abs(days_left)}d overdue" if days_left is not None and days_left < 0 else "")
                + (" · due today" if days_left == 0 else "")
                + (f" · due in {days_left}d" if days_left is not None and days_left > 0 else "")
            ),
            "whatsapp_url": _wa_url(lead.phone, wa_msg),
            "link": "/checklists",
            "_sort": (priority_bucket, days_left if days_left is not None else 999),
        })

    due_followups = 0
    upcoming_renewals_7d = 0
    celebrations_today = 0

    for lead in leads:
        if (lead.status or "").lower() in ("bounced", "unsubscribed", "invalid"):
            continue
        first_name = (lead.name or lead.company or lead.email or "there").split(" ")[0]

        if lead.next_followup_date:
            d_away = _days_until_exact(lead.next_followup_date, today)
            if d_away is not None and -90 <= d_away <= 7:
                if d_away <= 0:
                    due_followups += 1
                action_items.append({
                    "kind": "follow_up",
                    "id": f"fu-{lead.id}",
                    "lead_id": lead.id,
                    "client_name": lead.name or lead.email,
                    "client_email": lead.email,
                    "company": lead.company or "",
                    "title": "Client Follow-Up",
                    "date": lead.next_followup_date,
                    "days_away": d_away,
                    "overdue": d_away < 0,
                    "reason": (
                        f"Follow-up {abs(d_away)}d overdue"
                        if d_away < 0
                        else ("Follow-up due today" if d_away == 0 else f"Follow-up in {d_away}d")
                    ),
                    "whatsapp_url": _wa_url(lead.phone, f"Hi {first_name}, checking in as planned. Is there anything you need from our side?"),
                    "link": f"/leads/{lead.id}",
                    "_sort": (0 if d_away < 0 else (1 if d_away == 0 else 2), d_away),
                })

        if lead.renewal_date:
            d_away = _days_until_exact(lead.renewal_date, today)
            if d_away is not None and -30 <= d_away <= 7:
                upcoming_renewals_7d += 1
                action_items.append({
                    "kind": "renewal",
                    "id": f"ren-{lead.id}",
                    "lead_id": lead.id,
                    "client_name": lead.name or lead.email,
                    "client_email": lead.email,
                    "company": lead.company or "",
                    "title": f"Renewal{f' ({lead.deal_value})' if lead.deal_value else ''}",
                    "date": lead.renewal_date,
                    "days_away": d_away,
                    "overdue": d_away < 0,
                    "reason": (
                        f"Renewal {abs(d_away)}d overdue"
                        if d_away < 0
                        else ("Renewal due today" if d_away == 0 else f"Renewal in {d_away}d")
                    ),
                    "whatsapp_url": _wa_url(lead.phone, f"Hi {first_name}, friendly reminder that your renewal date is {lead.renewal_date}. Let us know if you'd like to confirm or discuss."),
                    "link": f"/leads/{lead.id}",
                    "_sort": (0 if d_away < 0 else (1 if d_away == 0 else 2), d_away),
                })

        if lead.birthday:
            d_away = _days_until_annual(lead.birthday, today)
            if d_away is not None and d_away <= 7:
                if d_away == 0:
                    celebrations_today += 1
                action_items.append({
                    "kind": "celebration",
                    "id": f"bday-{lead.id}",
                    "lead_id": lead.id,
                    "client_name": lead.name or lead.email,
                    "client_email": lead.email,
                    "company": lead.company or "",
                    "title": "Birthday",
                    "date": lead.birthday,
                    "days_away": d_away,
                    "overdue": False,
                    "reason": "Birthday today!" if d_away == 0 else f"Birthday in {d_away}d",
                    "whatsapp_url": _wa_url(lead.phone, f"Happy Birthday {first_name}! Wishing you a wonderful year ahead."),
                    "link": f"/leads/{lead.id}",
                    "_sort": (1 if d_away == 0 else 3, d_away),
                })

        if lead.anniversary:
            d_away = _days_until_annual(lead.anniversary, today)
            if d_away is not None and d_away <= 7:
                if d_away == 0:
                    celebrations_today += 1
                action_items.append({
                    "kind": "celebration",
                    "id": f"ann-{lead.id}",
                    "lead_id": lead.id,
                    "client_name": lead.name or lead.email,
                    "client_email": lead.email,
                    "company": lead.company or "",
                    "title": "Anniversary",
                    "date": lead.anniversary,
                    "days_away": d_away,
                    "overdue": False,
                    "reason": "Anniversary today!" if d_away == 0 else f"Anniversary in {d_away}d",
                    "whatsapp_url": _wa_url(lead.phone, f"Happy Anniversary {first_name}! Wishing you continued success and happiness."),
                    "link": f"/leads/{lead.id}",
                    "_sort": (1 if d_away == 0 else 3, d_away),
                })

    action_items.sort(key=lambda x: x["_sort"])
    for it in action_items:
        it.pop("_sort", None)

    active_autos = sum(1 for a in automations if a.enabled)
    waiting_approval_autos = 0
    for a in automations:
        if not a.enabled:
            continue
        ok, _ = is_campaign_authorized_to_send(camp_map.get(a.campaign_id))
        if not ok:
            waiting_approval_autos += 1

    festivals_soon: list[dict[str, Any]] = []
    for f in FESTIVAL_CALENDAR:
        d_away = _days_until_annual(f["default_date"], today)
        if d_away is not None:
            festivals_soon.append({
                "key": f["key"],
                "label": f["label"],
                "default_date": f["default_date"],
                "fixed": bool(f["fixed"]),
                "days_away": d_away,
            })
    festivals_soon.sort(key=lambda x: x["days_away"])

    return {
        "today": today.isoformat(),
        "workspace": {
            "industry": industry_key,
            "industry_chosen": industry_chosen,
            "preset": get_preset(industry_key),
            "available_industries": list_presets_summary(),
        },
        "summary": {
            "total_clients": len(leads),
            "overdue_checklists": overdue_checklists,
            "due_today_checklists": due_today_checklists,
            "pending_items_total": pending_items_total,
            "due_followups": due_followups,
            "upcoming_renewals_7d": upcoming_renewals_7d,
            "celebrations_today": celebrations_today,
            "active_automations": active_autos,
            "automations_waiting_approval": waiting_approval_autos,
            "total_campaigns": len(campaigns),
        },
        "action_items": action_items[:150],
        "festivals_soon": festivals_soon[:3],
    }


def _days_until_annual(iso_date: str, today: dt.date) -> Optional[int]:
    """Days from *today* until the next annual occurrence (handles Feb 29 safely)."""
    try:
        d = dt.date.fromisoformat(iso_date)
    except ValueError:
        return None
    for yr in (today.year, today.year + 1):
        try:
            cand = dt.date(yr, d.month, d.day)
        except ValueError:
            cand = dt.date(yr, 2, 28)
        if cand >= today:
            return (cand - today).days
    return None


def _days_until_exact(iso_date: str, today: dt.date) -> Optional[int]:
    try:
        return (dt.date.fromisoformat(iso_date) - today).days
    except ValueError:
        return None


class ClientProfilePatch(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    company: Optional[str] = Field(default=None, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=64)
    client_stage: Optional[str] = None
    tags: Optional[list[str]] = None
    birthday: Optional[str] = None
    anniversary: Optional[str] = None
    renewal_date: Optional[str] = None
    next_followup_date: Optional[str] = None
    deal_value: Optional[str] = Field(default=None, max_length=64)
    industry_preset: Optional[str] = None


class ClientNoteCreate(BaseModel):
    note_type: str = Field(default="note")
    body: str = Field(..., min_length=1, max_length=5000)


@router.get("/clients")
async def list_crm_clients(
    q: Optional[str] = None,
    stage: Optional[str] = None,
    tag: Optional[str] = None,
    preset: Optional[str] = None,
    has_renewal: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(Lead).where(Lead.owner_id == user.id)
    if stage:
        st_norm = stage.strip().lower()
        if st_norm not in CLIENT_STAGES:
            raise HTTPException(400, f"Invalid stage '{stage}'")
        stmt = stmt.where(Lead.client_stage == st_norm)
    if preset:
        p_norm = preset.strip().lower()
        if p_norm not in INDUSTRY_PRESETS:
            raise HTTPException(400, f"Invalid preset '{preset}'")
        stmt = stmt.where(Lead.industry_preset == p_norm)
    if has_renewal:
        stmt = stmt.where(Lead.renewal_date.isnot(None), Lead.renewal_date != "")
    if q and q.strip():
        pat = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Lead.email).like(pat),
                func.lower(Lead.name).like(pat),
                func.lower(func.coalesce(Lead.company, "")).like(pat),
                func.lower(func.coalesce(Lead.phone, "")).like(pat),
            )
        )

    all_rows = (await db.execute(stmt.order_by(Lead.id.desc()))).scalars().all()
    if tag and tag.strip():
        t_low = tag.strip().lower()
        all_rows = [r for r in all_rows if any(str(x).lower() == t_low for x in (r.tags or []))]

    total = len(all_rows)
    page_rows = all_rows[offset : offset + limit]

    # Collect distinct tags for filter chips
    tag_set: set[str] = set()
    for r in all_rows:
        for t in (r.tags or []):
            if t:
                tag_set.add(str(t))

    return {
        "total": total,
        "items": [_serialize_client(r) for r in page_rows],
        "available_tags": sorted(tag_set, key=lambda x: x.lower()),
    }


@router.get("/upcoming")
async def get_upcoming_client_dates(
    days: int = Query(default=30, ge=1, le=365),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return upcoming renewals, birthdays, anniversaries, and due/overdue follow-ups."""
    today = dt.date.today()
    rows = (await db.execute(select(Lead).where(Lead.owner_id == user.id))).scalars().all()

    stage_counts = {s: 0 for s in CLIENT_STAGES}
    events: list[dict[str, Any]] = []

    for lead in rows:
        st = (lead.client_stage or "active").lower()
        stage_counts[st if st in stage_counts else "active"] += 1

        if lead.renewal_date:
            d_away = _days_until_exact(lead.renewal_date, today)
            if d_away is not None and -30 <= d_away <= days:
                events.append({
                    "lead_id": lead.id,
                    "name": lead.name or lead.email,
                    "email": lead.email,
                    "company": lead.company or "",
                    "deal_value": lead.deal_value or "",
                    "event_type": "renewal",
                    "date": lead.renewal_date,
                    "days_away": d_away,
                    "overdue": d_away < 0,
                })

        if lead.next_followup_date:
            d_away = _days_until_exact(lead.next_followup_date, today)
            if d_away is not None and -90 <= d_away <= days:
                events.append({
                    "lead_id": lead.id,
                    "name": lead.name or lead.email,
                    "email": lead.email,
                    "company": lead.company or "",
                    "deal_value": lead.deal_value or "",
                    "event_type": "follow_up",
                    "date": lead.next_followup_date,
                    "days_away": d_away,
                    "overdue": d_away < 0,
                })

        if lead.birthday:
            d_away = _days_until_annual(lead.birthday, today)
            if d_away is not None and d_away <= days:
                events.append({
                    "lead_id": lead.id,
                    "name": lead.name or lead.email,
                    "email": lead.email,
                    "company": lead.company or "",
                    "deal_value": lead.deal_value or "",
                    "event_type": "birthday",
                    "date": lead.birthday,
                    "days_away": d_away,
                    "overdue": False,
                })

        if lead.anniversary:
            d_away = _days_until_annual(lead.anniversary, today)
            if d_away is not None and d_away <= days:
                events.append({
                    "lead_id": lead.id,
                    "name": lead.name or lead.email,
                    "email": lead.email,
                    "company": lead.company or "",
                    "deal_value": lead.deal_value or "",
                    "event_type": "anniversary",
                    "date": lead.anniversary,
                    "days_away": d_away,
                    "overdue": False,
                })

    events.sort(key=lambda e: (e["days_away"], e["event_type"]))
    return {
        "window_days": days,
        "today": today.isoformat(),
        "total_clients": len(rows),
        "stage_counts": stage_counts,
        "events": events,
    }


@router.get("/clients/{lead_id}")
async def get_crm_client(
    lead_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    lead = (await db.execute(select(Lead).where(Lead.id == lead_id))).scalar_one_or_none()
    ensure_owner(lead, user, "Client not found")
    notes = (
        await db.execute(
            select(ClientNote)
            .where(ClientNote.owner_id == user.id, ClientNote.lead_id == lead.id)
            .order_by(ClientNote.created_at.desc(), ClientNote.id.desc())
        )
    ).scalars().all()
    return {
        "client": _serialize_client(lead),
        "notes": [_serialize_note(n) for n in notes],
    }


@router.patch("/clients/{lead_id}")
async def update_crm_client(
    lead_id: int,
    payload: ClientProfilePatch,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    lead = (await db.execute(select(Lead).where(Lead.id == lead_id))).scalar_one_or_none()
    ensure_owner(lead, user, "Client not found")

    if payload.name is not None:
        lead.name = payload.name.strip()
    if payload.company is not None:
        lead.company = payload.company.strip() or None
    if payload.phone is not None:
        lead.phone = payload.phone.strip() or None
    if payload.deal_value is not None:
        lead.deal_value = payload.deal_value.strip() or None
    if payload.client_stage is not None:
        st = payload.client_stage.strip().lower()
        if st not in CLIENT_STAGES:
            raise HTTPException(400, f"Invalid client_stage '{payload.client_stage}'")
        lead.client_stage = st
    if payload.industry_preset is not None:
        pr = payload.industry_preset.strip().lower()
        if pr and pr not in INDUSTRY_PRESETS:
            raise HTTPException(400, f"Invalid industry_preset '{payload.industry_preset}'")
        lead.industry_preset = pr or None
    if payload.tags is not None:
        lead.tags = _clean_tags(payload.tags)
    if payload.birthday is not None:
        lead.birthday = _clean_iso_date(payload.birthday, "birthday")
    if payload.anniversary is not None:
        lead.anniversary = _clean_iso_date(payload.anniversary, "anniversary")
    if payload.renewal_date is not None:
        lead.renewal_date = _clean_iso_date(payload.renewal_date, "renewal_date")
    if payload.next_followup_date is not None:
        lead.next_followup_date = _clean_iso_date(payload.next_followup_date, "next_followup_date")

    await db.commit()
    await db.refresh(lead)
    return _serialize_client(lead)


@router.post("/clients/{lead_id}/notes", status_code=201)
async def add_client_note(
    lead_id: int,
    payload: ClientNoteCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    lead = (await db.execute(select(Lead).where(Lead.id == lead_id))).scalar_one_or_none()
    ensure_owner(lead, user, "Client not found")
    nt = payload.note_type.strip().lower()
    if nt not in NOTE_TYPES:
        raise HTTPException(400, f"Invalid note_type '{payload.note_type}'")
    body = payload.body.strip()
    if not body:
        raise HTTPException(400, "Note body cannot be empty")
    note = ClientNote(owner_id=user.id, lead_id=lead.id, note_type=nt, body=body)
    db.add(note)
    await db.commit()
    await db.refresh(note)
    return _serialize_note(note)


@router.delete("/clients/{lead_id}/notes/{note_id}")
async def delete_client_note(
    lead_id: int,
    note_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    note = (
        await db.execute(
            select(ClientNote).where(
                ClientNote.id == note_id,
                ClientNote.lead_id == lead_id,
                ClientNote.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if note is None:
        raise HTTPException(404, "Note not found")
    await db.delete(note)
    await db.commit()
    return {"deleted": True, "id": note_id}
