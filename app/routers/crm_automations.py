"""API router for Date-Triggered Automations & Annual Recurrence."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.campaign_approval import is_campaign_authorized_to_send
from app.crm_automations import (
    AUTOMATION_PRESETS,
    COUNTRY_OPTIONS,
    FESTIVAL_CALENDAR,
    TRIGGER_TYPES,
    evaluate_automation_matches,
)
from app.database import get_db
from app.models import Campaign, DateAutomation, DateAutomationRun, Lead, User

router = APIRouter(prefix="/api/crm/automations", tags=["crm-automations"])

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validate_iso_date(val: Optional[str]) -> Optional[str]:
    if val is None or not str(val).strip():
        return None
    s = str(val).strip()
    if not _ISO_DATE_RE.fullmatch(s):
        raise HTTPException(400, "festival_date must be YYYY-MM-DD")
    try:
        dt.date.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid calendar date: {s}") from exc
    return s


def _serialize(row: DateAutomation, campaign: Optional[Campaign] = None) -> dict[str, Any]:
    ok, reason = is_campaign_authorized_to_send(campaign) if campaign else (False, "Campaign missing")
    return {
        "id": row.id,
        "name": row.name,
        "trigger_type": row.trigger_type,
        "days_offset": row.days_offset,
        "festival_date": row.festival_date,
        "festival_key": row.festival_key,
        "repeat_annually": bool(row.repeat_annually),
        "campaign_id": row.campaign_id,
        "campaign_name": campaign.name if campaign else "",
        "campaign_status": campaign.status if campaign else "missing",
        "campaign_approval_status": campaign.approval_status if campaign else "DRAFT",
        "campaign_authorized": ok,
        "campaign_auth_reason": reason,
        "tag_filter": row.tag_filter or "",
        "stage_filter": row.stage_filter or "",
        "country_filter": getattr(row, "country_filter", None) or "",
        "enabled": bool(row.enabled),
        "last_run_at": row.last_run_at.isoformat() + "Z" if row.last_run_at else None,
        "last_enrolled_count": int(row.last_enrolled_count or 0),
        "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
        "updated_at": row.updated_at.isoformat() + "Z" if row.updated_at else None,
    }


class AutomationCreatePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    trigger_type: str
    days_offset: int = Field(default=0, ge=-365, le=365)
    festival_date: Optional[str] = None
    festival_key: Optional[str] = Field(default=None, max_length=48)
    repeat_annually: bool = True
    campaign_id: int
    tag_filter: Optional[str] = Field(default=None, max_length=64)
    stage_filter: Optional[str] = Field(default=None, max_length=32)
    country_filter: Optional[str] = Field(default=None, max_length=120)
    enabled: bool = False


class AutomationPatchPayload(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    trigger_type: Optional[str] = None
    days_offset: Optional[int] = Field(default=None, ge=-365, le=365)
    festival_date: Optional[str] = None
    festival_key: Optional[str] = Field(default=None, max_length=48)
    repeat_annually: Optional[bool] = None
    campaign_id: Optional[int] = None
    tag_filter: Optional[str] = Field(default=None, max_length=64)
    stage_filter: Optional[str] = Field(default=None, max_length=32)
    country_filter: Optional[str] = Field(default=None, max_length=120)
    enabled: Optional[bool] = None


@router.get("")
async def list_automations(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = (
        await db.execute(
            select(DateAutomation)
            .where(DateAutomation.owner_id == user.id)
            .order_by(DateAutomation.created_at.desc(), DateAutomation.id.desc())
        )
    ).scalars().all()

    camps = (
        await db.execute(select(Campaign).where(Campaign.owner_id == user.id))
    ).scalars().all()
    camp_map = {c.id: c for c in camps}

    serialized = [_serialize(r, camp_map.get(r.campaign_id)) for r in rows]
    summary = {
        "total": len(serialized),
        "enabled": sum(1 for s in serialized if s["enabled"]),
        "waiting_approval": sum(1 for s in serialized if s["enabled"] and not s["campaign_authorized"]),
        "last_enrolled_total": sum(s["last_enrolled_count"] for s in serialized),
    }
    return {
        "items": serialized,
        "summary": summary,
        "presets": AUTOMATION_PRESETS,
        "festival_calendar": FESTIVAL_CALENDAR,
        "country_options": COUNTRY_OPTIONS,
        "trigger_types": sorted(TRIGGER_TYPES),
    }


@router.post("", status_code=201)
async def create_automation(
    payload: AutomationCreatePayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ttype = payload.trigger_type.strip().lower()
    if ttype not in TRIGGER_TYPES:
        raise HTTPException(400, f"Invalid trigger_type '{payload.trigger_type}'")
    f_date = _validate_iso_date(payload.festival_date)
    if ttype == "festival" and not f_date:
        raise HTTPException(400, "festival_date (YYYY-MM-DD) is required for festival automations")

    camp = (await db.execute(select(Campaign).where(Campaign.id == payload.campaign_id))).scalar_one_or_none()
    ensure_owner(camp, user, "Campaign not found")

    row = DateAutomation(
        owner_id=user.id,
        campaign_id=camp.id,
        name=payload.name.strip(),
        trigger_type=ttype,
        days_offset=int(payload.days_offset),
        festival_date=f_date if ttype == "festival" else None,
        festival_key=(payload.festival_key or "").strip() or None,
        repeat_annually=bool(payload.repeat_annually),
        tag_filter=(payload.tag_filter or "").strip() or None,
        stage_filter=(payload.stage_filter or "").strip().lower() or None,
        country_filter=(payload.country_filter or "").strip().upper() or None,
        enabled=bool(payload.enabled),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _serialize(row, camp)


@router.put("/{automation_id}")
async def update_automation(
    automation_id: int,
    payload: AutomationPatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(DateAutomation).where(
                DateAutomation.id == automation_id,
                DateAutomation.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Automation not found")

    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.trigger_type is not None:
        ttype = payload.trigger_type.strip().lower()
        if ttype not in TRIGGER_TYPES:
            raise HTTPException(400, f"Invalid trigger_type '{payload.trigger_type}'")
        row.trigger_type = ttype
    if payload.days_offset is not None:
        row.days_offset = int(payload.days_offset)
    if payload.festival_date is not None:
        row.festival_date = _validate_iso_date(payload.festival_date)
    if payload.festival_key is not None:
        row.festival_key = payload.festival_key.strip() or None
    if payload.repeat_annually is not None:
        row.repeat_annually = bool(payload.repeat_annually)
    if payload.tag_filter is not None:
        row.tag_filter = payload.tag_filter.strip() or None
    if payload.stage_filter is not None:
        row.stage_filter = payload.stage_filter.strip().lower() or None
    if payload.country_filter is not None:
        row.country_filter = payload.country_filter.strip().upper() or None
    if payload.enabled is not None:
        row.enabled = bool(payload.enabled)
    if payload.campaign_id is not None:
        camp = (await db.execute(select(Campaign).where(Campaign.id == payload.campaign_id))).scalar_one_or_none()
        ensure_owner(camp, user, "Campaign not found")
        row.campaign_id = camp.id

    if row.trigger_type == "festival" and not row.festival_date:
        raise HTTPException(400, "festival_date (YYYY-MM-DD) is required for festival automations")

    camp = (
        await db.execute(
            select(Campaign).where(Campaign.id == row.campaign_id, Campaign.owner_id == user.id)
        )
    ).scalar_one_or_none()
    await db.commit()
    await db.refresh(row)
    return _serialize(row, camp)


@router.delete("/{automation_id}")
async def delete_automation(
    automation_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(DateAutomation).where(
                DateAutomation.id == automation_id,
                DateAutomation.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Automation not found")
    await db.delete(row)
    await db.commit()
    return {"deleted": True, "id": automation_id}


@router.post("/{automation_id}/preview")
async def preview_automation(
    automation_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(DateAutomation).where(
                DateAutomation.id == automation_id,
                DateAutomation.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Automation not found")
    return await evaluate_automation_matches(db, row, dry_run=True)


@router.post("/{automation_id}/run-now")
async def run_automation_now(
    automation_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(DateAutomation).where(
                DateAutomation.id == automation_id,
                DateAutomation.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Automation not found")
    return await evaluate_automation_matches(db, row, dry_run=False)


@router.get("/{automation_id}/runs")
async def list_automation_runs(
    automation_id: int,
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(DateAutomation).where(
                DateAutomation.id == automation_id,
                DateAutomation.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Automation not found")

    runs = (
        await db.execute(
            select(DateAutomationRun, Lead.email, Lead.name)
            .join(Lead, Lead.id == DateAutomationRun.lead_id)
            .where(
                DateAutomationRun.automation_id == automation_id,
                DateAutomationRun.owner_id == user.id,
            )
            .order_by(DateAutomationRun.created_at.desc(), DateAutomationRun.id.desc())
            .limit(limit)
        )
    ).all()

    return {
        "items": [
            {
                "id": r.DateAutomationRun.id,
                "lead_id": r.DateAutomationRun.lead_id,
                "email": r.email,
                "name": r.name or "",
                "occurrence_key": r.DateAutomationRun.occurrence_key,
                "status": r.DateAutomationRun.status,
                "reason": r.DateAutomationRun.reason or "",
                "created_at": r.DateAutomationRun.created_at.isoformat() + "Z" if r.DateAutomationRun.created_at else None,
            }
            for r in runs
        ]
    }
