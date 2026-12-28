"""Admin-only Internal Marketing Templates API (strictly hidden with 404 for non-admins)."""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_marketing_templates import (
    BRAND_LOGO_URL,
    DEFAULT_SAMPLE_VALUES,
    get_template_definition,
    list_admin_marketing_templates,
    render_admin_marketing_html,
    validate_marketing_template_inputs,
)
from app.auth import is_super_admin, resolve_current_user
from app.database import get_db
from app.models import User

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
