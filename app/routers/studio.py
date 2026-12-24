"""Email Design Studio API routes (Templates, Signatures, Assets, Preview, Test Email)."""
from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete, func, or_, select, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user, owner_clause
from app.billing import is_user_plan_expired
from app.database import get_db
from app.models import (
    Campaign,
    CampaignInbox,
    EmailSignature,
    EmailTemplate,
    EmailTemplateFavorite,
    GmailAccount,
    HttpEmailAccount,
    Inbox,
    InboxSignatureAssignment,
    Lead,
    Office365Account,
    SmtpAccount,
    StudioAsset,
    User,
)
from app.sender import RenderContext, send_email
from app.studio_catalog import (
    SAMPLE_PREVIEW_LEAD,
    SOCIAL_PLATFORMS,
    SUPPORTED_PERSONALIZATION_VARIABLES,
    SYSTEM_EMAIL_TEMPLATES,
    SYSTEM_SIGNATURE_LAYOUTS,
    TEMPLATE_CATEGORIES,
)
from app.studio_engine import (
    assemble_complete_email,
    build_studio_lead_data,
    render_signature_html,
    render_template_html,
    sync_system_templates,
)
from app.studio_sanitizer import (
    sanitize_studio_html,
    validate_and_optimize_image,
    validate_safe_url,
)
from app.time import utcnow

log = logging.getLogger("quickly.studio")

router = APIRouter(prefix="/api/studio", tags=["studio"])
public_router = APIRouter(prefix="/api/studio/public", tags=["studio-public"])

_STATIC_MEDIA_ROOT = (Path(__file__).resolve().parent.parent / "static_studio" / "media").resolve()

_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _request_base_url(request: Request | None = None) -> str:
    if request is not None:
        base = str(request.base_url).rstrip("/")
        if base:
            return base
    return ""


_SEED_LOCK = asyncio.Lock()
_EXPECTED_SYSTEM_SLUGS: list[str] = [s["slug"] for s in SYSTEM_EMAIL_TEMPLATES]
_SYSTEM_ORDER_MAP: dict[str, int] = {slug: idx for idx, slug in enumerate(_EXPECTED_SYSTEM_SLUGS)}


async def _ensure_system_templates_seeded(db: AsyncSession, base_url: str = "") -> None:
    existing_slugs = set(
        (await db.execute(select(EmailTemplate.slug).where(EmailTemplate.is_system.is_(True)))).scalars().all()
    )
    if existing_slugs == set(_EXPECTED_SYSTEM_SLUGS):
        return
    async with _SEED_LOCK:
        existing_slugs_2 = set(
            (await db.execute(select(EmailTemplate.slug).where(EmailTemplate.is_system.is_(True)))).scalars().all()
        )
        if existing_slugs_2 != set(_EXPECTED_SYSTEM_SLUGS):
            await sync_system_templates(db, base_url=base_url)


def _sanitize_design_json(design_json: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(design_json, dict):
        return {}
    cleaned = dict(design_json)
    for html_key in ("body_html", "secondary_body_html", "contrast_body_html"):
        if isinstance(cleaned.get(html_key), str):
            cleaned[html_key] = sanitize_studio_html(cleaned[html_key])
    for url_key in ("cta_url", "hero_image", "static_fallback_image", "animated_gif_url", "secondary_image", "logo_url"):
        val = cleaned.get(url_key)
        if isinstance(val, str) and val.strip():
            cleaned[url_key] = validate_safe_url(val, allow_relative=True)
    if isinstance(cleaned.get("modules"), list):
        safe_mods: list[dict[str, Any]] = []
        for mod in cleaned["modules"][:20]:
            if not isinstance(mod, dict):
                continue
            m = dict(mod)
            if isinstance(m.get("body_html"), str):
                m["body_html"] = sanitize_studio_html(m["body_html"])
            for u_k in ("image_url", "cta_url"):
                if isinstance(m.get(u_k), str) and m[u_k].strip():
                    m[u_k] = validate_safe_url(m[u_k], allow_relative=True)
            safe_mods.append(m)
        cleaned["modules"] = safe_mods
    for col_key in ("left_col", "right_col"):
        col = cleaned.get(col_key)
        if isinstance(col, dict):
            c = dict(col)
            if isinstance(c.get("body_html"), str):
                c["body_html"] = sanitize_studio_html(c["body_html"])
            for u_k in ("image_url", "cta_url"):
                if isinstance(c.get(u_k), str) and c[u_k].strip():
                    c[u_k] = validate_safe_url(c[u_k], allow_relative=True)
            cleaned[col_key] = c
    return cleaned


def _validate_signature_payload(fields: dict[str, Any], socials: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    clean_fields = dict(fields or {})
    for url_key in ("website", "cta_url", "photo_url", "logo_url"):
        raw = str(clean_fields.get(url_key) or "").strip()
        if raw:
            try:
                clean_fields[url_key] = validate_safe_url(raw, allow_relative=True)
            except ValueError as exc:
                raise HTTPException(422, f"Invalid {url_key.replace('_', ' ')}: {exc}") from exc
        else:
            clean_fields[url_key] = ""

    clean_socials: dict[str, Any] = {}
    if isinstance(socials, dict):
        valid_keys = {p["key"] for p in SOCIAL_PLATFORMS}
        for key in valid_keys:
            entry = socials.get(key)
            if isinstance(entry, dict):
                enabled = bool(entry.get("enabled", False))
                url = str(entry.get("url") or "").strip()
            elif isinstance(entry, str):
                enabled = bool(entry.strip())
                url = entry.strip()
            else:
                continue
            if url:
                try:
                    url = validate_safe_url(url, allow_relative=False)
                except ValueError as exc:
                    raise HTTPException(422, f"Invalid {key} URL: {exc}") from exc
            elif enabled:
                raise HTTPException(422, f"Please enter a valid URL for {key} or disable it.")
            clean_socials[key] = {"enabled": enabled, "url": url}

        raw_custom = socials.get("custom_links") or []
        clean_custom: list[dict[str, Any]] = []
        if isinstance(raw_custom, list):
            for idx, item in enumerate(raw_custom[:6]):
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                label = str(item.get("label") or f"Link {idx + 1}").strip()[:40]
                enabled = bool(item.get("enabled", True))
                if url:
                    try:
                        url = validate_safe_url(url, allow_relative=False)
                    except ValueError as exc:
                        raise HTTPException(422, f"Invalid custom link URL ({label}): {exc}") from exc
                elif enabled:
                    continue
                clean_custom.append({"label": label, "url": url, "enabled": enabled})
        if clean_custom:
            clean_socials["custom_links"] = clean_custom

    return clean_fields, clean_socials


def _serialize_template(
    tpl: EmailTemplate,
    fav: EmailTemplateFavorite | None = None,
    *,
    base_url: str = "",
) -> dict[str, Any]:
    is_fav = fav.is_favorite if fav is not None else bool(tpl.is_favorite)
    last_used = fav.last_used_at if fav is not None else tpl.last_used_at
    dj = tpl.design_json or {}
    preview_html = tpl.html_template or ""
    if dj and isinstance(dj, dict) and dj.get("layout_key"):
        try:
            ldata = build_studio_lead_data(use_sample=True)
            assembled = assemble_complete_email(
                subject=tpl.subject_default or "",
                body=dj.get("body_html") or "",
                is_html=True,
                design_json=dj,
                lead_data=ldata,
                base_url=base_url,
                strict_missing=True,
            )
            preview_html = assembled["html_body"]
        except Exception:
            pass
    return {
        "id": tpl.id,
        "public_id": tpl.public_id,
        "slug": tpl.slug,
        "name": tpl.name,
        "category": tpl.category,
        "description": tpl.description,
        "is_system": bool(tpl.is_system),
        "owner_id": tpl.owner_id,
        "thumbnail_key": tpl.thumbnail_key,
        "subject_default": tpl.subject_default,
        "preview_text": tpl.preview_text,
        "design_json": dj,
        "html_template": tpl.html_template,
        "preview_html": preview_html,
        "text_template": tpl.text_template,
        "has_animation": bool(tpl.has_animation),
        "animation_gif_url": tpl.animation_gif_url,
        "is_favorite": bool(is_fav),
        "last_used_at": last_used.isoformat() + "Z" if last_used else None,
        "created_at": tpl.created_at.isoformat() + "Z" if tpl.created_at else None,
        "updated_at": tpl.updated_at.isoformat() + "Z" if tpl.updated_at else None,
    }


def _serialize_signature(sig: EmailSignature, inbox_ids: list[int] | None = None, base_url: str = "") -> dict[str, Any]:
    data = {
        "layout_key": sig.layout_key,
        "fields_json": sig.fields_json or {},
        "socials_json": sig.socials_json or {},
        "style_json": sig.style_json or {},
    }
    preview_html, preview_text = render_signature_html(data, base_url=base_url)
    return {
        "id": sig.id,
        "public_id": sig.public_id,
        "name": sig.name,
        "layout_key": sig.layout_key,
        "is_default": bool(sig.is_default),
        "fields_json": sig.fields_json or {},
        "socials_json": sig.socials_json or {},
        "style_json": sig.style_json or {},
        "rendered_html": preview_html,
        "rendered_text": preview_text,
        "assigned_inbox_ids": inbox_ids or [],
        "created_at": sig.created_at.isoformat() + "Z" if sig.created_at else None,
        "updated_at": sig.updated_at.isoformat() + "Z" if sig.updated_at else None,
    }


# ---------------------------------------------------------------------------
# Public Static Studio Media & Uploaded Assets (unauthenticated for mail clients)
# ---------------------------------------------------------------------------


@public_router.get("/media/{subpath:path}")
async def serve_studio_media(subpath: str):
    cleaned = (subpath or "").strip().lstrip("/")
    if not cleaned or ".." in cleaned:
        raise HTTPException(404, "Asset not found")
    target = (_STATIC_MEDIA_ROOT / cleaned).resolve()
    try:
        target.relative_to(_STATIC_MEDIA_ROOT)
    except ValueError:
        raise HTTPException(404, "Asset not found")
    if not target.is_file():
        raise HTTPException(404, "Asset not found")
    media_type = _MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return FileResponse(
        target,
        media_type=media_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@public_router.get("/assets/{public_id_ext}")
async def serve_studio_asset(public_id_ext: str, db: AsyncSession = Depends(get_db)):
    public_id = re.sub(r"\.(png|jpg|jpeg|webp|gif)$", "", (public_id_ext or "").strip(), flags=re.IGNORECASE)
    if not public_id or not re.match(r"^[A-Za-z0-9_-]{4,40}$", public_id):
        raise HTTPException(404, "Asset not found")
    asset = (await db.execute(select(StudioAsset).where(StudioAsset.public_id == public_id))).scalar_one_or_none()
    if asset is None:
        raise HTTPException(404, "Asset not found")
    return Response(
        content=asset.data,
        media_type=asset.content_type or "image/png",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


@router.get("/meta")
async def get_studio_meta(_user: User = Depends(get_current_user)):
    return {
        "categories": TEMPLATE_CATEGORIES,
        "variables": SUPPORTED_PERSONALIZATION_VARIABLES,
        "social_platforms": SOCIAL_PLATFORMS,
        "signature_layouts": SYSTEM_SIGNATURE_LAYOUTS,
        "sample_lead": SAMPLE_PREVIEW_LEAD,
    }


# ---------------------------------------------------------------------------
# Asset Uploads (Profile photos, Company logos, Inline images)
# ---------------------------------------------------------------------------


@router.post("/assets", status_code=201)
async def upload_studio_asset(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    raw = await file.read(800 * 1024)
    if len(raw) > 750 * 1024:
        raise HTTPException(413, "Image exceeds 750 KB maximum upload size")
    try:
        optimized, content_type, ext = validate_and_optimize_image(
            raw, file.filename or "upload.png"
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    asset = StudioAsset(
        owner_id=user.id,
        filename=(file.filename or f"upload.{ext}")[:240],
        content_type=content_type,
        byte_size=len(optimized),
        data=optimized,
    )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)

    rel_url = f"/api/studio/public/assets/{asset.public_id}.{ext}"
    base = _request_base_url(request)
    return {
        "id": asset.id,
        "public_id": asset.public_id,
        "url": rel_url,
        "full_url": f"{base}{rel_url}" if base else rel_url,
        "content_type": content_type,
        "byte_size": asset.byte_size,
    }


# ---------------------------------------------------------------------------
# Email Templates CRUD + Favorites
# ---------------------------------------------------------------------------


class TemplatePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    category: str = Field("professional", max_length=64)
    description: str = ""
    subject_default: str = ""
    preview_text: str = ""
    design_json: dict[str, Any] = Field(default_factory=dict)
    html_template: str = ""
    text_template: str = ""


class TemplateUpdatePayload(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=160)
    category: Optional[str] = None
    description: Optional[str] = None
    subject_default: Optional[str] = None
    preview_text: Optional[str] = None
    design_json: Optional[dict[str, Any]] = None
    html_template: Optional[str] = None
    text_template: Optional[str] = None


@router.get("/templates")
async def list_templates(
    request: Request,
    category: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    favorites_only: bool = Query(False),
    recent_only: bool = Query(False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    base = _request_base_url(request)
    await _ensure_system_templates_seeded(db, base_url=base)
    stmt = select(EmailTemplate).where(
        or_(EmailTemplate.is_system.is_(True), EmailTemplate.owner_id == user.id)
    )
    if category and category != "all":
        stmt = stmt.where(EmailTemplate.category == category)
    rows = (await db.execute(stmt.order_by(EmailTemplate.is_system.desc(), EmailTemplate.id.asc()))).scalars().all()
    rows.sort(
        key=lambda t: (
            0 if t.is_system else 1,
            _SYSTEM_ORDER_MAP.get(t.slug or "", 999) if t.is_system else (t.id or 0),
        )
    )

    fav_rows = (
        await db.execute(select(EmailTemplateFavorite).where(EmailTemplateFavorite.user_id == user.id))
    ).scalars().all()
    fav_map = {f.template_id: f for f in fav_rows}

    q_clean = (q or "").strip().lower()
    items = []
    for tpl in rows:
        fav = fav_map.get(tpl.id)
        item = _serialize_template(tpl, fav, base_url=base)
        if favorites_only and not item["is_favorite"]:
            continue
        if recent_only and not item["last_used_at"]:
            continue
        if q_clean:
            hay = f"{item['name']} {item['category']} {item['description']} {item['subject_default']}".lower()
            if q_clean not in hay:
                continue
        items.append(item)

    if recent_only:
        items.sort(key=lambda x: x["last_used_at"] or "", reverse=True)

    return {"items": items, "total": len(items)}


@router.get("/templates/{template_id}")
async def get_template(
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _ensure_system_templates_seeded(db)
    tpl = await db.get(EmailTemplate, template_id)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    if not tpl.is_system:
        ensure_owner(tpl, user, "Template not found")
    fav = (
        await db.execute(
            select(EmailTemplateFavorite).where(
                EmailTemplateFavorite.user_id == user.id,
                EmailTemplateFavorite.template_id == tpl.id,
            )
        )
    ).scalar_one_or_none()
    return _serialize_template(tpl, fav)


@router.post("/templates", status_code=201)
async def create_template(
    data: TemplatePayload,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        clean_design = _sanitize_design_json(data.design_json)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    base_url = _request_base_url(request)
    if clean_design.get("layout_key"):
        compiled_html = render_template_html(clean_design, base_url=base_url)
    else:
        compiled_html = sanitize_studio_html(data.html_template)

    tpl = EmailTemplate(
        owner_id=user.id,
        name=data.name.strip(),
        category=data.category.strip() or "professional",
        description=data.description.strip(),
        is_system=False,
        thumbnail_key=str(clean_design.get("layout_key") or "custom"),
        subject_default=data.subject_default,
        preview_text=data.preview_text,
        design_json=clean_design,
        html_template=compiled_html,
        text_template=data.text_template or "",
        has_animation=bool(clean_design.get("hero_image", "").endswith(".gif")),
        animation_gif_url=clean_design.get("hero_image") if str(clean_design.get("hero_image", "")).endswith(".gif") else None,
    )
    db.add(tpl)
    await db.commit()
    await db.refresh(tpl)
    return _serialize_template(tpl)


@router.patch("/templates/{template_id}")
async def update_template(
    template_id: int,
    data: TemplateUpdatePayload,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tpl = await db.get(EmailTemplate, template_id)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    if tpl.is_system:
        raise HTTPException(403, "System templates cannot be edited directly — duplicate to customize.")
    ensure_owner(tpl, user, "Template not found")

    if data.name is not None:
        tpl.name = data.name.strip()
    if data.category is not None:
        tpl.category = data.category.strip() or tpl.category
    if data.description is not None:
        tpl.description = data.description.strip()
    if data.subject_default is not None:
        tpl.subject_default = data.subject_default
    if data.preview_text is not None:
        tpl.preview_text = data.preview_text
    if data.design_json is not None:
        try:
            clean_design = _sanitize_design_json(data.design_json)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        tpl.design_json = clean_design
        if clean_design.get("layout_key") and data.html_template is None:
            tpl.html_template = render_template_html(clean_design, base_url=_request_base_url(request))
    if data.html_template is not None:
        tpl.html_template = sanitize_studio_html(data.html_template)
    if data.text_template is not None:
        tpl.text_template = data.text_template

    tpl.updated_at = utcnow()
    await db.commit()
    await db.refresh(tpl)
    return _serialize_template(tpl)


@router.post("/templates/{template_id}/duplicate", status_code=201)
async def duplicate_template(
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _ensure_system_templates_seeded(db)
    src = await db.get(EmailTemplate, template_id)
    if src is None:
        raise HTTPException(404, "Template not found")
    if not src.is_system:
        ensure_owner(src, user, "Template not found")

    copy = EmailTemplate(
        owner_id=user.id,
        slug=None,
        name=f"{src.name} (Copy)"[:160],
        category=src.category,
        description=src.description,
        is_system=False,
        thumbnail_key=src.thumbnail_key,
        subject_default=src.subject_default,
        preview_text=src.preview_text,
        design_json=dict(src.design_json or {}),
        html_template=src.html_template,
        text_template=src.text_template,
        has_animation=src.has_animation,
        animation_gif_url=src.animation_gif_url,
    )
    db.add(copy)
    await db.commit()
    await db.refresh(copy)
    return _serialize_template(copy)


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tpl = await db.get(EmailTemplate, template_id)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    if tpl.is_system:
        raise HTTPException(403, "Built-in system templates cannot be deleted.")
    ensure_owner(tpl, user, "Template not found")

    await db.delete(tpl)
    await db.commit()
    return {"ok": True}


@router.post("/templates/{template_id}/favorite")
async def toggle_template_favorite(
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tpl = await db.get(EmailTemplate, template_id)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    if not tpl.is_system:
        ensure_owner(tpl, user, "Template not found")

    fav = (
        await db.execute(
            select(EmailTemplateFavorite).where(
                EmailTemplateFavorite.user_id == user.id,
                EmailTemplateFavorite.template_id == tpl.id,
            )
        )
    ).scalar_one_or_none()
    if fav is None:
        fav = EmailTemplateFavorite(user_id=user.id, template_id=tpl.id, is_favorite=True)
        db.add(fav)
    else:
        fav.is_favorite = not bool(fav.is_favorite)
    await db.commit()
    return {"ok": True, "template_id": tpl.id, "is_favorite": bool(fav.is_favorite)}


@router.post("/templates/{template_id}/mark-used")
async def mark_template_used(
    template_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    tpl = await db.get(EmailTemplate, template_id)
    if tpl is None:
        raise HTTPException(404, "Template not found")
    if not tpl.is_system:
        ensure_owner(tpl, user, "Template not found")

    now = utcnow()
    fav = (
        await db.execute(
            select(EmailTemplateFavorite).where(
                EmailTemplateFavorite.user_id == user.id,
                EmailTemplateFavorite.template_id == tpl.id,
            )
        )
    ).scalar_one_or_none()
    if fav is None:
        fav = EmailTemplateFavorite(user_id=user.id, template_id=tpl.id, is_favorite=False, last_used_at=now)
        db.add(fav)
    else:
        fav.last_used_at = now
    await db.commit()
    return {"ok": True, "last_used_at": now.isoformat() + "Z"}


# ---------------------------------------------------------------------------
# Email Signatures CRUD + Default / Inbox Assignment
# ---------------------------------------------------------------------------


class SignaturePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    layout_key: str = Field("classic_corporate", max_length=64)
    is_default: bool = False
    fields_json: dict[str, Any] = Field(default_factory=dict)
    socials_json: dict[str, Any] = Field(default_factory=dict)
    style_json: dict[str, Any] = Field(default_factory=dict)


class SignatureUpdatePayload(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=160)
    layout_key: Optional[str] = None
    is_default: Optional[bool] = None
    fields_json: Optional[dict[str, Any]] = None
    socials_json: Optional[dict[str, Any]] = None
    style_json: Optional[dict[str, Any]] = None


class InboxSignatureAssignPayload(BaseModel):
    signature_id: Optional[int] = None


@router.get("/signatures")
async def list_signatures(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sigs = (
        await db.execute(
            select(EmailSignature)
            .where(owner_clause(EmailSignature, user))
            .order_by(EmailSignature.is_default.desc(), EmailSignature.id.asc())
        )
    ).scalars().all()
    assigns = (
        await db.execute(
            select(InboxSignatureAssignment).where(
                InboxSignatureAssignment.owner_id == user.id
            )
        )
    ).scalars().all()
    by_sig: dict[int, list[int]] = {}
    inbox_map: dict[int, int] = {}
    for a in assigns:
        by_sig.setdefault(a.signature_id, []).append(a.inbox_id)
        inbox_map[a.inbox_id] = a.signature_id

    base = _request_base_url(request)
    return {
        "items": [_serialize_signature(s, by_sig.get(s.id, []), base_url=base) for s in sigs],
        "inbox_assignments": inbox_map,
    }


@router.post("/signatures", status_code=201)
async def create_signature(
    data: SignaturePayload,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    clean_fields, clean_socials = _validate_signature_payload(data.fields_json, data.socials_json)
    if data.is_default:
        await db.execute(
            sa_update(EmailSignature)
            .where(EmailSignature.owner_id == user.id)
            .values(is_default=False)
        )

    base = _request_base_url(request)
    rendered_html, _ = render_signature_html(
        {
            "layout_key": data.layout_key,
            "fields_json": clean_fields,
            "socials_json": clean_socials,
            "style_json": data.style_json or {},
        },
        base_url=base,
    )
    sig = EmailSignature(
        owner_id=user.id,
        name=data.name.strip(),
        layout_key=data.layout_key.strip() or "classic_corporate",
        is_default=bool(data.is_default),
        fields_json=clean_fields,
        socials_json=clean_socials,
        style_json=dict(data.style_json or {}),
        rendered_html_cache=rendered_html,
    )
    db.add(sig)
    await db.commit()
    await db.refresh(sig)
    return _serialize_signature(sig, [], base_url=base)


@router.patch("/signatures/{signature_id}")
async def update_signature(
    signature_id: int,
    data: SignatureUpdatePayload,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sig = await db.get(EmailSignature, signature_id)
    ensure_owner(sig, user, "Signature not found")

    next_fields = data.fields_json if data.fields_json is not None else (sig.fields_json or {})
    next_socials = data.socials_json if data.socials_json is not None else (sig.socials_json or {})
    clean_fields, clean_socials = _validate_signature_payload(next_fields, next_socials)

    if data.is_default is True:
        await db.execute(
            sa_update(EmailSignature)
            .where(EmailSignature.owner_id == user.id, EmailSignature.id != sig.id)
            .values(is_default=False)
        )

    if data.name is not None:
        sig.name = data.name.strip()
    if data.layout_key is not None:
        sig.layout_key = data.layout_key.strip() or sig.layout_key
    if data.is_default is not None:
        sig.is_default = bool(data.is_default)
    sig.fields_json = clean_fields
    sig.socials_json = clean_socials
    if data.style_json is not None:
        sig.style_json = dict(data.style_json)

    base = _request_base_url(request)
    sig.rendered_html_cache, _ = render_signature_html(
        {
            "layout_key": sig.layout_key,
            "fields_json": sig.fields_json,
            "socials_json": sig.socials_json,
            "style_json": sig.style_json,
        },
        base_url=base,
    )
    sig.updated_at = utcnow()
    await db.commit()
    await db.refresh(sig)

    assign_ids = [
        r[0]
        for r in (
            await db.execute(
                select(InboxSignatureAssignment.inbox_id).where(
                    InboxSignatureAssignment.signature_id == sig.id
                )
            )
        ).all()
    ]
    return _serialize_signature(sig, assign_ids, base_url=base)


@router.post("/signatures/{signature_id}/duplicate", status_code=201)
async def duplicate_signature(
    signature_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    src = await db.get(EmailSignature, signature_id)
    ensure_owner(src, user, "Signature not found")

    copy = EmailSignature(
        owner_id=user.id,
        name=f"{src.name} (Copy)"[:160],
        layout_key=src.layout_key,
        is_default=False,
        fields_json=dict(src.fields_json or {}),
        socials_json=dict(src.socials_json or {}),
        style_json=dict(src.style_json or {}),
        rendered_html_cache=src.rendered_html_cache,
    )
    db.add(copy)
    await db.commit()
    await db.refresh(copy)
    return _serialize_signature(copy, [], base_url=_request_base_url(request))


@router.delete("/signatures/{signature_id}")
async def delete_signature(
    signature_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sig = await db.get(EmailSignature, signature_id)
    ensure_owner(sig, user, "Signature not found")
    await db.execute(
        sa_delete(InboxSignatureAssignment).where(InboxSignatureAssignment.signature_id == sig.id)
    )
    await db.delete(sig)
    await db.commit()
    return {"ok": True}


@router.post("/signatures/{signature_id}/set-default")
async def set_default_signature(
    signature_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    sig = await db.get(EmailSignature, signature_id)
    ensure_owner(sig, user, "Signature not found")
    await db.execute(
        sa_update(EmailSignature)
        .where(EmailSignature.owner_id == user.id)
        .values(is_default=False)
    )
    sig.is_default = True
    await db.commit()
    return {"ok": True, "default_signature_id": sig.id}


@router.post("/signatures/clear-default")
async def clear_default_signature(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        sa_update(EmailSignature)
        .where(EmailSignature.owner_id == user.id)
        .values(is_default=False)
    )
    await db.commit()
    return {"ok": True}


@router.put("/inboxes/{inbox_id}/signature")
async def assign_inbox_signature(
    inbox_id: int,
    data: InboxSignatureAssignPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    inbox = await db.get(Inbox, inbox_id)
    ensure_owner(inbox, user, "Inbox not found")

    if data.signature_id is None:
        await db.execute(
            sa_delete(InboxSignatureAssignment).where(InboxSignatureAssignment.inbox_id == inbox.id)
        )
        await db.commit()
        return {"ok": True, "inbox_id": inbox.id, "signature_id": None}

    sig = await db.get(EmailSignature, data.signature_id)
    ensure_owner(sig, user, "Signature not found")

    existing = (
        await db.execute(
            select(InboxSignatureAssignment).where(InboxSignatureAssignment.inbox_id == inbox.id)
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            InboxSignatureAssignment(
                owner_id=user.id, inbox_id=inbox.id, signature_id=sig.id
            )
        )
    else:
        existing.signature_id = sig.id
        existing.updated_at = utcnow()
    await db.commit()
    return {"ok": True, "inbox_id": inbox.id, "signature_id": sig.id}


# ---------------------------------------------------------------------------
# Preview Studio & Standalone Test Email
# ---------------------------------------------------------------------------


class StudioPreviewRequest(BaseModel):
    template_id: Optional[int] = None
    design_json: Optional[dict[str, Any]] = None
    subject: str = ""
    body: str = ""
    preview_text: str = ""
    is_html: bool = True
    signature_id: Optional[int] = None
    signature_mode: str = "default"  # default | specific | none
    signature_data: Optional[dict[str, Any]] = None
    lead_id: Optional[int] = None
    inbox_id: Optional[int] = None
    sample_overrides: Optional[dict[str, Any]] = None
    use_sample: bool = True
    preserve_placeholders: bool = False


class StudioSendTestRequest(BaseModel):
    to_email: str
    inbox_id: Optional[int] = None
    template_id: Optional[int] = None
    design_json: Optional[dict[str, Any]] = None
    subject: str = "SellGym Studio Preview"
    body: str = ""
    preview_text: str = ""
    is_html: bool = True
    signature_id: Optional[int] = None
    signature_mode: str = "default"
    signature_data: Optional[dict[str, Any]] = None
    lead_id: Optional[int] = None
    sample_overrides: Optional[dict[str, Any]] = None
    use_sample: bool = True


async def _resolve_studio_inputs(
    db: AsyncSession,
    user: User,
    *,
    template_id: int | None,
    design_json: dict[str, Any] | None,
    signature_id: int | None,
    signature_mode: str,
    signature_data: dict[str, Any] | None,
    inbox_id: int | None,
    lead_id: int | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, Inbox | None, Lead | None]:
    resolved_design = design_json
    if resolved_design is None and template_id is not None:
        tpl = await db.get(EmailTemplate, template_id)
        if tpl is not None and (tpl.is_system or tpl.owner_id == user.id):
            resolved_design = tpl.design_json

    inbox: Inbox | None = None
    if inbox_id is not None:
        inb = await db.get(Inbox, inbox_id)
        ensure_owner(inb, user, "Inbox not found")
        inbox = inb
    else:
        inbox = (
            await db.execute(
                select(Inbox)
                .where(
                    owner_clause(Inbox, user),
                    Inbox.is_deleted.isnot(True),
                    Inbox.paused.is_(False),
                )
                .order_by(Inbox.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()

    resolved_sig: dict[str, Any] | None = None
    mode = (signature_mode or "default").strip().lower()
    if mode != "none":
        if signature_data is not None:
            resolved_sig = signature_data
        elif mode == "specific" and signature_id is not None:
            sig = await db.get(EmailSignature, signature_id)
            if sig is not None:
                ensure_owner(sig, user, "Signature not found")
                resolved_sig = {
                    "layout_key": sig.layout_key,
                    "fields_json": sig.fields_json,
                    "socials_json": sig.socials_json,
                    "style_json": sig.style_json,
                }
        elif mode == "default":
            assigned_sig: EmailSignature | None = None
            if inbox is not None:
                assign = (
                    await db.execute(
                        select(InboxSignatureAssignment).where(
                            InboxSignatureAssignment.inbox_id == inbox.id
                        )
                    )
                ).scalar_one_or_none()
                if assign is not None:
                    assigned_sig = await db.get(EmailSignature, assign.signature_id)
            if assigned_sig is None:
                assigned_sig = (
                    await db.execute(
                        select(EmailSignature)
                        .where(
                            EmailSignature.owner_id == user.id,
                            EmailSignature.is_default.is_(True),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if assigned_sig is not None:
                resolved_sig = {
                    "layout_key": assigned_sig.layout_key,
                    "fields_json": assigned_sig.fields_json,
                    "socials_json": assigned_sig.socials_json,
                    "style_json": assigned_sig.style_json,
                }

    lead: Lead | None = None
    if lead_id is not None:
        ld = await db.get(Lead, lead_id)
        if ld is not None:
            ensure_owner(ld, user, "Lead not found")
            lead = ld

    return resolved_design, resolved_sig, inbox, lead


@router.post("/preview")
async def studio_preview_email(
    data: StudioPreviewRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _ensure_system_templates_seeded(db)
    design, sig_data, inbox, lead = await _resolve_studio_inputs(
        db,
        user,
        template_id=data.template_id,
        design_json=data.design_json,
        signature_id=data.signature_id,
        signature_mode=data.signature_mode,
        signature_data=data.signature_data,
        inbox_id=data.inbox_id,
        lead_id=data.lead_id,
    )

    lead_data = build_studio_lead_data(
        lead,
        sender_name=(inbox.display_name if inbox else "") or user.full_name or user.username or "",
        sender_email=(inbox.email if inbox else "") or user.email or "",
        sample_overrides=data.sample_overrides,
        use_sample=data.use_sample and lead is None,
        preserve_placeholders=data.preserve_placeholders,
    )
    base = _request_base_url(request)
    assembled = assemble_complete_email(
        subject=data.subject,
        body=data.body,
        is_html=data.is_html,
        preview_text=data.preview_text,
        design_json=design,
        signature_data=sig_data,
        lead_data=lead_data,
        context=RenderContext(),
        base_url=base,
        strict_missing=not data.preserve_placeholders,
        preserve_placeholders=data.preserve_placeholders,
    )
    sig_only_html, _ = render_signature_html(
        sig_data,
        base_url=base,
        lead_data=lead_data,
        strict_missing=not data.preserve_placeholders,
        preserve_placeholders=data.preserve_placeholders,
    )
    return {
        **assembled,
        "signature_html": sig_only_html,
        "lead_data": lead_data,
    }


@router.post("/send-test")
async def studio_send_test_email(
    data: StudioSendTestRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send a real rendered test email via a connected user inbox without recording
    any Campaign/EmailLog/QueueSlot/Analytics side effects.
    """
    if is_user_plan_expired(user):
        raise HTTPException(402, "Your sellGym plan has expired. Upgrade in Billing to send test emails.")

    to_addr = (data.to_email or "").strip()
    if not to_addr or "@" not in to_addr:
        raise HTTPException(422, "Enter a valid recipient email address for the test email.")

    await _ensure_system_templates_seeded(db)
    design, sig_data, inbox, lead = await _resolve_studio_inputs(
        db,
        user,
        template_id=data.template_id,
        design_json=data.design_json,
        signature_id=data.signature_id,
        signature_mode=data.signature_mode,
        signature_data=data.signature_data,
        inbox_id=data.inbox_id,
        lead_id=data.lead_id,
    )
    if inbox is None:
        raise HTTPException(400, "Connect at least one active inbox before sending a test email.")

    lead_data = build_studio_lead_data(
        lead,
        sender_name=inbox.display_name or user.full_name or user.username or "",
        sender_email=inbox.email or "",
        sample_overrides=data.sample_overrides,
        use_sample=data.use_sample and lead is None,
        preserve_placeholders=False,
    )
    base = _request_base_url(request)
    assembled = assemble_complete_email(
        subject=data.subject or "SellGym Studio Test Email",
        body=data.body,
        is_html=data.is_html,
        preview_text=data.preview_text,
        design_json=design,
        signature_data=sig_data,
        lead_data=lead_data,
        context=RenderContext(),
        base_url=base,
        strict_missing=True,
        preserve_placeholders=False,
    )

    provider = (getattr(inbox, "provider", "") or "").strip()
    gmail_account = None
    office365_account = None
    smtp_account = None
    http_email_account = None
    if provider == "gmail":
        gmail_account = (
            await db.execute(select(GmailAccount).where(GmailAccount.inbox_id == inbox.id))
        ).scalar_one_or_none()
    elif provider == "office365":
        office365_account = (
            await db.execute(select(Office365Account).where(Office365Account.inbox_id == inbox.id))
        ).scalar_one_or_none()
    elif provider == "smtp":
        smtp_account = (
            await db.execute(select(SmtpAccount).where(SmtpAccount.inbox_id == inbox.id))
        ).scalar_one_or_none()
    elif provider == "http_api":
        http_email_account = (
            await db.execute(select(HttpEmailAccount).where(HttpEmailAccount.inbox_id == inbox.id))
        ).scalar_one_or_none()

    loop = asyncio.get_running_loop()
    result = await loop.run_in_executor(
        None,
        lambda: send_email(
            to_email=to_addr,
            subject=f"[TEST] {assembled['subject'] or 'SellGym Studio Preview'}",
            body=assembled["html_body"] if assembled["is_html"] else assembled["text_body"],
            from_email=inbox.email or "",
            from_name=inbox.display_name or "",
            is_html=bool(assembled["is_html"]),
            provider=provider or "gmail",
            gmail_account=gmail_account,
            office365_account=office365_account,
            smtp_account=smtp_account,
            http_email_account=http_email_account,
        ),
    )

    if not result:
        detail_msg = getattr(result, "message", None)
        raise HTTPException(
            500,
            f"Failed to send test email: {detail_msg}" if detail_msg else "Failed to send test email — check inbox credentials.",
        )

    return {
        "ok": True,
        "message_id": result.message_id,
        "from_inbox": inbox.email,
        "to_email": to_addr,
    }
