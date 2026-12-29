"""API for 100% editable Festival & Stay-in-Touch Templates (logo, colors, campaign insert)."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user
from app.campaign_approval import invalidate_campaign_approval
from app.crm_template_engine import (
    DEFAULT_SAMPLE_DATA,
    TEMPLATE_CATALOG,
    get_catalog_template,
    render_crm_template,
)
from app.database import get_db
from app.models import Campaign, SavedCrmTemplate, Sequence, User

router = APIRouter(prefix="/api/crm/template-library", tags=["crm-templates"])


class TemplateRenderPayload(BaseModel):
    fields: dict[str, Any] = Field(default_factory=dict)
    sample_mode: bool = True


class SavedTemplateCreatePayload(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    category: str = Field(default="Custom", max_length=64)
    base_template_key: Optional[str] = Field(default=None, max_length=64)
    fields: dict[str, Any] = Field(default_factory=dict)


class SavedTemplatePatchPayload(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=160)
    category: Optional[str] = Field(default=None, max_length=64)
    fields: Optional[dict[str, Any]] = None


class ApplyToCampaignPayload(BaseModel):
    campaign_id: int
    fields: dict[str, Any] = Field(default_factory=dict)
    wait_days_after_previous: int = Field(default=0, ge=0, le=365)


def _serialize_saved(row: SavedCrmTemplate) -> dict[str, Any]:
    return {
        "id": row.id,
        "base_template_key": row.base_template_key,
        "title": row.title,
        "category": row.category,
        "fields": dict(row.fields_json or {}),
        "created_at": row.created_at.isoformat() + "Z" if row.created_at else None,
        "updated_at": row.updated_at.isoformat() + "Z" if row.updated_at else None,
    }


@router.get("")
async def get_template_library(
    category: Optional[str] = Query(default=None),
    industry: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cat_low = (category or "").strip().lower()
    ind_low = (industry or "").strip().lower()

    starters = TEMPLATE_CATALOG
    if cat_low and cat_low != "all":
        starters = [t for t in starters if t["category"].lower() == cat_low]
    if ind_low and ind_low != "all":
        starters = [t for t in starters if ind_low in (t.get("industries") or [])]

    saved_rows = (
        await db.execute(
            select(SavedCrmTemplate)
            .where(SavedCrmTemplate.owner_id == user.id)
            .order_by(SavedCrmTemplate.updated_at.desc(), SavedCrmTemplate.id.desc())
        )
    ).scalars().all()

    categories = sorted(list({t["category"] for t in TEMPLATE_CATALOG}))
    return {
        "starters": starters,
        "saved": [_serialize_saved(r) for r in saved_rows],
        "categories": categories,
        "sample_data": DEFAULT_SAMPLE_DATA,
    }


@router.post("/render")
async def render_template_preview(
    payload: TemplateRenderPayload,
    user: User = Depends(get_current_user),
):
    return render_crm_template(payload.fields, sample_mode=payload.sample_mode)


@router.post("/saved", status_code=201)
async def create_saved_template(
    payload: SavedTemplateCreatePayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if payload.base_template_key and get_catalog_template(payload.base_template_key) is None:
        raise HTTPException(400, f"Unknown base_template_key '{payload.base_template_key}'")
    row = SavedCrmTemplate(
        owner_id=user.id,
        base_template_key=payload.base_template_key,
        title=payload.title.strip(),
        category=(payload.category or "Custom").strip()[:64],
        fields_json=dict(payload.fields or {}),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _serialize_saved(row)


@router.put("/saved/{template_id}")
async def update_saved_template(
    template_id: int,
    payload: SavedTemplatePatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(SavedCrmTemplate).where(
                SavedCrmTemplate.id == template_id,
                SavedCrmTemplate.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Saved template not found")
    if payload.title is not None:
        row.title = payload.title.strip()
    if payload.category is not None:
        row.category = payload.category.strip()[:64] or "Custom"
    if payload.fields is not None:
        row.fields_json = dict(payload.fields)
    await db.commit()
    await db.refresh(row)
    return _serialize_saved(row)


@router.delete("/saved/{template_id}")
async def delete_saved_template(
    template_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(SavedCrmTemplate).where(
                SavedCrmTemplate.id == template_id,
                SavedCrmTemplate.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Saved template not found")
    await db.delete(row)
    await db.commit()
    return {"deleted": True, "id": template_id}


@router.post("/apply-to-campaign", status_code=201)
async def apply_template_to_campaign(
    payload: ApplyToCampaignPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Insert a rendered template (with {{merge_tags}} preserved) as a campaign Sequence step."""
    campaign = (await db.execute(select(Campaign).where(Campaign.id == payload.campaign_id))).scalar_one_or_none()
    ensure_owner(campaign, user, "Campaign not found")

    rendered = render_crm_template(payload.fields, sample_mode=False)
    if not rendered["subject"].strip():
        raise HTTPException(400, "Template subject cannot be empty")

    max_pos = int(
        await db.scalar(
            select(func.coalesce(func.max(Sequence.position), -1)).where(Sequence.campaign_id == campaign.id)
        )
        or -1
    )
    seq = Sequence(
        campaign_id=campaign.id,
        position=max_pos + 1,
        subject=rendered["subject"][:512],
        body=rendered["html"],
        is_html=True,
        wait_days_after_previous=int(payload.wait_days_after_previous or 0),
    )
    db.add(seq)
    # Adding a new step to an already approved campaign safely requires re-approval
    reapproval_required = invalidate_campaign_approval(campaign)
    await db.commit()
    await db.refresh(seq)
    return {
        "sequence_id": seq.id,
        "campaign_id": campaign.id,
        "position": seq.position,
        "subject": seq.subject,
        "reapproval_required": reapproval_required,
    }
