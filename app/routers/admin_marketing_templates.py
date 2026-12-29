"""Admin-only Internal Marketing Templates API (strictly hidden with 404 for non-admins)."""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_marketing_templates import (
    BRAND_LOGO_URL,
    DEFAULT_SAMPLE_VALUES,
    get_template_definition,
    list_admin_marketing_templates,
    render_admin_marketing_html,
    validate_marketing_template_inputs,
)
from app.auth import ensure_owner, is_super_admin, resolve_current_user
from app.database import get_db
from app.models import Campaign, CampaignLead, Sequence, User

log = logging.getLogger("quickly.admin_marketing_templates")

router = APIRouter(prefix="/api/admin/marketing-templates", tags=["admin-marketing-templates"])
_bearer_optional = HTTPBearer(auto_error=False)


async def require_admin_silent(
    request: Request,
    db: AsyncSession = Depends(get_db),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_optional),
) -> User:
    """Authenticate and verify super-admin; return non-disclosing 404 to everyone else."""
    try:
        user = await resolve_current_user(request, db, credentials)
    except HTTPException:
        log.warning(
            "Unauthorized admin marketing template request path=%s (unauthenticated)",
            request.url.path,
        )
        raise HTTPException(status_code=404, detail="Not found")
    if not is_super_admin(user):
        log.warning(
            "Unauthorized admin marketing template request user_id=%s path=%s",
            getattr(user, "id", None),
            request.url.path,
        )
        raise HTTPException(status_code=404, detail="Not found")
    return user


class RenderTemplateRequest(BaseModel):
    template_id: str = Field(..., min_length=1, max_length=64)
    subject: str | None = Field(default=None, max_length=512)
    fields: dict[str, Any] = Field(default_factory=dict)
    sample_mode: bool = False
    sample_name: str = Field(default=DEFAULT_SAMPLE_VALUES["name"], max_length=120)
    sample_company: str = Field(default=DEFAULT_SAMPLE_VALUES["companyname"], max_length=120)


def _preview_logo_url(request: Request) -> str:
    base = str(request.base_url).rstrip("/")
    if base:
        return f"{base}/assets/brand/sellgym-logo.png"
    return BRAND_LOGO_URL


@router.get("")
async def get_admin_marketing_templates(
    request: Request,
    _admin: User = Depends(require_admin_silent),
):
    templates = list_admin_marketing_templates()
    preview_logo = _preview_logo_url(request)
    rendered_defaults: dict[str, dict[str, Any]] = {}
    rendered_preview_defaults: dict[str, dict[str, Any]] = {}
    for tpl in templates:
        rendered_defaults[tpl["id"]] = render_admin_marketing_html(
            tpl["id"],
            sample_mode=False,
            logo_url=BRAND_LOGO_URL,
        )
        rendered_preview_defaults[tpl["id"]] = render_admin_marketing_html(
            tpl["id"],
            sample_mode=False,
            logo_url=preview_logo,
        )
    return {
        "templates": templates,
        "defaults_rendered": rendered_defaults,
        "defaults_preview": rendered_preview_defaults,
        "sample_defaults": DEFAULT_SAMPLE_VALUES,
        "logo_url": BRAND_LOGO_URL,
    }


@router.post("/render")
async def render_admin_marketing_template(
    body: RenderTemplateRequest,
    request: Request,
    _admin: User = Depends(require_admin_silent),
):
    tpl = get_template_definition(body.template_id)
    if tpl is None:
        raise HTTPException(status_code=404, detail="Not found")

    preview_res = render_admin_marketing_html(
        body.template_id,
        fields=body.fields,
        subject=body.subject,
        sample_mode=body.sample_mode,
        sample_name=body.sample_name,
        sample_company=body.sample_company,
        logo_url=_preview_logo_url(request),
    )
    copy_res = render_admin_marketing_html(
        body.template_id,
        fields=body.fields,
        subject=body.subject,
        sample_mode=False,
    )
    validation = validate_marketing_template_inputs(
        subject=copy_res["subject"],
        fields=body.fields or tpl["default_fields"],
        rendered_html=copy_res["html"],
    )
    return {
        "template_id": body.template_id,
        "preview_subject": preview_res["subject"],
        "preview_html": preview_res["html"],
        "copy_subject": copy_res["subject"],
        "copy_html": copy_res["html"],
        "validation": validation,
    }


class ApplyTemplateStep(BaseModel):
    template_id: str = Field(..., min_length=1, max_length=64)
    subject: str | None = Field(default=None, max_length=512)
    fields: dict[str, Any] = Field(default_factory=dict)
    wait_days_after_previous: int = Field(default=0, ge=0, le=365)


class ApplyToCampaignRequest(BaseModel):
    campaign_id: int = Field(..., ge=1)
    steps: list[ApplyTemplateStep] = Field(..., min_length=1, max_length=10)
    replace_existing: bool = False


@router.post("/apply-sequence")
async def apply_admin_marketing_templates_to_campaign(
    body: ApplyToCampaignRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(require_admin_silent),
):
    """Apply 1+ admin-only marketing templates directly as HTML Sequence steps on a campaign."""
    campaign = ensure_owner(
        (await db.execute(select(Campaign).where(Campaign.id == body.campaign_id))).scalar_one_or_none(),
        admin,
        "Campaign not found",
    )

    rendered_steps: list[dict[str, Any]] = []
    for step in body.steps:
        tpl = get_template_definition(step.template_id)
        if tpl is None:
            raise HTTPException(status_code=404, detail=f"Unknown template: {step.template_id}")
        copy_res = render_admin_marketing_html(
            step.template_id,
            fields=step.fields,
            subject=step.subject,
            sample_mode=False,
            logo_url=BRAND_LOGO_URL,
        )
        validation = validate_marketing_template_inputs(
            subject=copy_res["subject"],
            fields=step.fields or tpl["default_fields"],
            rendered_html=copy_res["html"],
        )
        if not validation.get("valid", True):
            raise HTTPException(
                status_code=400,
                detail="; ".join(validation.get("errors") or ["Invalid template configuration"]),
            )
        merged_fields = {**tpl["default_fields"], **(step.fields or {})}
        rendered_steps.append({
            "template_id": step.template_id,
            "subject": copy_res["subject"],
            "html": copy_res["html"],
            "preview_text": str(merged_fields.get("headline") or "")[:150],
            "wait_days_after_previous": int(step.wait_days_after_previous or 0),
        })

    if body.replace_existing:
        await db.execute(delete(Sequence).where(Sequence.campaign_id == campaign.id))
        await db.flush()
        start_pos = 0
    else:
        max_pos = await db.scalar(
            select(func.max(Sequence.position)).where(Sequence.campaign_id == campaign.id)
        )
        start_pos = (int(max_pos) + 1) if max_pos is not None else 0

    created: list[dict[str, Any]] = []
    for offset, rs in enumerate(rendered_steps):
        pos = start_pos + offset
        seq = Sequence(
            campaign_id=campaign.id,
            position=pos,
            subject=rs["subject"],
            body=rs["html"],
            wait_days_after_previous=0 if pos == 0 else rs["wait_days_after_previous"],
            is_html=True,
            preview_text=rs["preview_text"],
            sequence_type="standard",
            signature_mode="none",
        )
        db.add(seq)
        await db.flush()
        created.append({
            "id": seq.id,
            "position": seq.position,
            "subject": seq.subject,
            "wait_days_after_previous": seq.wait_days_after_previous,
            "template_id": rs["template_id"],
        })

    from app.campaign_approval import invalidate_campaign_approval
    from app.queue_logic import reopen_completed_leads_for_new_steps
    from app.routers.schedule import enqueue_campaign_recalculate

    reapproval_required = invalidate_campaign_approval(campaign)
    reopened = await reopen_completed_leads_for_new_steps(db, campaign.id)
    has_leads = (
        await db.scalar(
            select(CampaignLead.id).where(CampaignLead.campaign_id == campaign.id).limit(1)
        )
    ) is not None
    await db.commit()

    if has_leads:
        await enqueue_campaign_recalculate(campaign.id, background_tasks)

    log.info(
        "Applied %d admin marketing template step(s) to campaign_id=%s replace=%s reopened=%s reapproval=%s admin_id=%s",
        len(created),
        campaign.id,
        body.replace_existing,
        reopened,
        reapproval_required,
        admin.id,
    )
    return {
        "ok": True,
        "campaign_id": campaign.id,
        "campaign_name": campaign.name,
        "created_steps": created,
        "reopened": reopened,
        "reapproval_required": reapproval_required,
        "queue_recalculation_queued": has_leads,
    }
