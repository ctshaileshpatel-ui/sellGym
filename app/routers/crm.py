"""Smart Client CRM API: client profiles, tags, key dates, notes & upcoming reminders."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.database import get_db
from app.models import ClientNote, Lead, User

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
