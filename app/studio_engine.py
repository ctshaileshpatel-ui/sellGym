"""Centralized Email Design Studio rendering, personalization, and seeding engine.

Used identically by:
- Interactive Preview Studio (desktop, mobile, template-only, signature-only, combined)
- Test Email dispatch
- Production campaign first-touch & follow-up sending
"""
from __future__ import annotations

import html as _html
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.email_html import normalize_email_html
from app.models import EmailTemplate
from app.sender import RenderContext, _strip_html_tags, get_lead_data, render_body
from app.settings_manager import settings
from app.studio_catalog import (
    DEFAULT_VARIABLE_FALLBACKS,
    SAMPLE_PREVIEW_LEAD,
    SOCIAL_PLATFORMS,
    SYSTEM_EMAIL_TEMPLATES,
)
from app.studio_sanitizer import sanitize_hex_color, sanitize_studio_html, validate_safe_url

__all__ = [
    "SIGNATURE_MARKER",
    "SIGNATURE_SLOT_COMMENT",
    "resolve_studio_media_url",
    "build_studio_lead_data",
    "render_studio_text",
    "extract_variables_from_text",
    "detect_missing_variables",
    "render_social_bar_html",
    "render_signature_html",
    "render_template_html",
    "assemble_complete_email",
    "resolve_sequence_studio_payload",
    "sync_system_templates",
]

SIGNATURE_MARKER = 'data-sellgym-signature="1"'
SIGNATURE_SLOT_COMMENT = '<div data-sellgym-signature-slot="1"></div>'

_TOKEN_SCAN_RE = re.compile(r"\{\{([^{}]+)\}\}")
_ANY_BRACED_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)(?:\s*\|[^{}]+)?\s*\}\}")


def _default_public_base_url(base_url: str = "") -> str:
    candidate = (base_url or "").strip().rstrip("/")
    if candidate:
        return candidate
    tb = (getattr(settings, "tracking_base_url", "") or "").strip().rstrip("/")
    if tb and "localhost" not in tb and "127.0.0.1" not in tb:
        return tb
    return "https://app.sellgym.in"


def resolve_studio_media_url(path: str | None, base_url: str = "") -> str:
    """Resolve relative ``/api/studio/public/...`` media paths into full URLs."""
    raw = (path or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://", "{{")):
        return raw
    if raw.startswith("/"):
        base = (base_url or "").strip().rstrip("/")
        if base:
            return f"{base}{raw}"
        return f"{_default_public_base_url()}{raw}"
    return raw


def _esc(val: Any) -> str:
    return _html.escape("" if val is None else str(val), quote=True)


def _safe_url_for_render(url: str | None, default: str = "#", *, base_url: str = "") -> str:
    raw = (url or "").strip()
    if not raw:
        return default
    if raw.startswith("/api/studio/public/"):
        return resolve_studio_media_url(raw, base_url)
    try:
        validated = validate_safe_url(raw, allow_relative=True)
        return resolve_studio_media_url(validated, base_url) or default
    except ValueError:
        return default


def build_studio_lead_data(
    lead=None,
    *,
    sender_name: str = "",
    sender_email: str = "",
    unsubscribe_link: str = "#unsubscribe-preview",
    sample_overrides: dict[str, Any] | None = None,
    use_sample: bool = False,
    preserve_placeholders: bool = False,
) -> dict[str, str]:
    """Build a complete, consistent variable dictionary for template rendering."""
    if preserve_placeholders:
        data: dict[str, str] = {
            "first_name": "{{first_name}}",
            "last_name": "{{last_name}}",
            "name": "{{name}}",
            "email": "{{email}}",
            "company": "{{company}}",
            "company_name": "{{company_name}}",
            "website": "{{website}}",
            "job_title": "{{job_title}}",
            "title": "{{job_title}}",
            "sender_name": sender_name or "{{sender_name}}",
            "sender_email": sender_email or "{{sender_email}}",
            "unsubscribe_link": unsubscribe_link or "{{unsubscribe_link}}",
        }
        return data

    if lead is not None:
        raw = get_lead_data(lead)
        data = {k: ("" if v is None else str(v)) for k, v in raw.items()}
    elif use_sample:
        data = dict(SAMPLE_PREVIEW_LEAD)
    else:
        data = {"name": "", "email": ""}

    if sender_name:
        data["sender_name"] = sender_name
    elif "sender_name" not in data:
        data["sender_name"] = SAMPLE_PREVIEW_LEAD["sender_name"] if use_sample else ""

    if sender_email:
        data["sender_email"] = sender_email
    elif "sender_email" not in data:
        data["sender_email"] = SAMPLE_PREVIEW_LEAD["sender_email"] if use_sample else ""

    if unsubscribe_link:
        data["unsubscribe_link"] = unsubscribe_link

    if sample_overrides and isinstance(sample_overrides, dict):
        for k, v in sample_overrides.items():
            if v is not None and str(v).strip():
                data[str(k)] = str(v).strip()

    # Keep alias consistency after overrides
    if data.get("company_name") and not data.get("company"):
        data["company"] = data["company_name"]
    elif data.get("company") and not data.get("company_name"):
        data["company_name"] = data["company"]
    if data.get("first_name") and not data.get("name"):
        data["name"] = " ".join(p for p in (data.get("first_name", ""), data.get("last_name", "")) if p).strip()
    if data.get("job_title") and not data.get("title"):
        data["title"] = data["job_title"]
    elif data.get("title") and not data.get("job_title"):
        data["job_title"] = data["title"]

    return data


def _clean_empty_variable_artifacts(text: str, is_html: bool = False) -> str:
    """Tidy double spaces or awkward spaces before commas caused by empty fallback substitutions."""
    if not text:
        return ""
    if is_html:
        cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
        return cleaned
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    cleaned = re.sub(r"[ \t]+([,.;:!?])", r"\1", cleaned)
    return cleaned


def render_studio_text(
    text: str | None,
    lead_data: dict[str, Any],
    *,
    context: RenderContext | None = None,
    strict_missing: bool = True,
    preserve_placeholders: bool = False,
    fallbacks: dict[str, str] | None = None,
    is_html: bool = False,
) -> str:
    """Substitute variables safely.

    When ``strict_missing=True`` and ``preserve_placeholders=False``, guarantees
    no raw unresolved ``{{variable}}`` placeholder escapes into sent emails.
    """
    if not text:
        return ""
    ctx = context if context is not None else RenderContext()
    rendered = render_body(text, lead_data, context=ctx)
    if preserve_placeholders or not strict_missing:
        return rendered

    fb_map = dict(DEFAULT_VARIABLE_FALLBACKS)
    if fallbacks:
        fb_map.update(fallbacks)

    def _replace_leftover(m: re.Match) -> str:
        key = m.group(1)
        if key in lead_data and str(lead_data[key] or "").strip():
            return str(lead_data[key])
        return fb_map.get(key, "")

    swept = _ANY_BRACED_RE.sub(_replace_leftover, rendered)
    return _clean_empty_variable_artifacts(swept, is_html=is_html)


def extract_variables_from_text(*texts: str | None) -> list[str]:
    """Return sorted unique lead variable keys referenced in *texts*."""
    found: set[str] = set()
    for t in texts:
        if not t:
            continue
        for m in _TOKEN_SCAN_RE.finditer(t):
            raw = m.group(1).strip()
            if raw.lower().startswith("random:"):
                continue
            key = raw.split("|", 1)[0].strip()
            if re.match(r"^[a-zA-Z0-9_]+$", key):
                found.add(key)
    return sorted(found)


def detect_missing_variables(
    sequences: list[Any],
    leads: list[Any],
    *,
    sender_name: str = "",
    sender_email: str = "",
) -> dict[str, Any]:
    """Inspect sequences & signatures against active leads and report missing values."""
    texts: list[str] = []
    for seq in sequences:
        texts.append(getattr(seq, "subject", None) or "")
        texts.append(getattr(seq, "body", None) or "")
        texts.append(getattr(seq, "preview_text", None) or "")
        sig_snap = getattr(seq, "signature_snapshot_json", None) or {}
        if isinstance(sig_snap, dict):
            fields = sig_snap.get("fields_json") or sig_snap.get("fields") or sig_snap
            if isinstance(fields, dict):
                for v in fields.values():
                    if isinstance(v, str):
                        texts.append(v)

    vars_used = [
        v for v in extract_variables_from_text(*texts)
        if v not in ("unsubscribe_link", "sender_name", "sender_email", "signature")
    ]
    missing_counts: dict[str, int] = {}
    affected_lead_ids: set[int] = set()
    sample_leads = leads[:500]
    for idx, lead in enumerate(sample_leads):
        ldata = build_studio_lead_data(
            lead,
            sender_name=sender_name,
            sender_email=sender_email,
            use_sample=False,
        )
        for v in vars_used:
            if not str(ldata.get(v, "") or "").strip():
                missing_counts[v] = missing_counts.get(v, 0) + 1
                lid = getattr(lead, "id", None)
                affected_lead_ids.add(int(lid) if lid is not None else -(idx + 1))

    warnings: list[str] = []
    if missing_counts and sample_leads:
        parts = [f"{{{{{k}}}}} missing on {cnt} lead(s)" for k, cnt in sorted(missing_counts.items())]
        warnings.append(
            "Fallback values will be applied automatically for missing fields: " + ", ".join(parts)
        )

    return {
        "variables_used": vars_used,
        "total_leads_checked": len(sample_leads),
        "leads_affected": len(affected_lead_ids),
        "missing_counts": missing_counts,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Social Media Icon Bar Renderer (Table-based, Zero SVG, Gmail/Outlook Safe)
# ---------------------------------------------------------------------------

_PLATFORM_LABELS = {p["key"]: p["label"] for p in SOCIAL_PLATFORMS}


def _collect_active_socials(socials_json: Any) -> list[dict[str, str]]:
    """Normalize enabled social entries with validated URLs (empty URLs omitted)."""
    items: list[dict[str, str]] = []
    if not socials_json:
        return items

    if isinstance(socials_json, dict):
        for p in SOCIAL_PLATFORMS:
            key = p["key"]
            entry = socials_json.get(key)
            if isinstance(entry, dict):
                enabled = bool(entry.get("enabled", True))
                url = (entry.get("url") or "").strip()
            elif isinstance(entry, str):
                enabled = bool(entry.strip())
                url = entry.strip()
            else:
                continue
            if not enabled or not url:
                continue
            try:
                safe_url = validate_safe_url(url, allow_relative=False)
            except ValueError:
                continue
            items.append({"key": key, "label": p["label"], "url": safe_url, "color": p["default_color"]})

        for cl in socials_json.get("custom_links") or []:
            if not isinstance(cl, dict):
                continue
            if not cl.get("enabled", True):
                continue
            url = (cl.get("url") or "").strip()
            label = (cl.get("label") or "Link").strip()[:32] or "Link"
            if not url:
                continue
            try:
                safe_url = validate_safe_url(url, allow_relative=False)
            except ValueError:
                continue
            items.append({"key": "custom", "label": label, "url": safe_url, "color": "#062056"})
    return items


def render_social_bar_html(
    socials_json: Any,
    style_json: dict[str, Any] | None = None,
    *,
    base_url: str = "",
) -> str:
    """Render an email-safe horizontal table of enabled social links.

    Returns an empty string when no enabled links are configured.
    """
    active = _collect_active_socials(socials_json)
    if not active:
        return ""

    style = style_json or {}
    icon_style = str(style.get("icon_style") or "rounded_square").strip().lower()
    custom_color = sanitize_hex_color(style.get("icon_color"), "#062056")
    use_brand_colors = bool(style.get("use_brand_colors", False))
    alignment = str(style.get("icon_alignment") or "left").strip().lower()
    if alignment not in ("left", "center", "right"):
        alignment = "left"

    cells: list[str] = []
    for item in active:
        bg = item["color"] if use_brand_colors else custom_color
        icon_variant = "dark" if icon_style in ("outline", "pill_label") else "white"
        icon_src = resolve_studio_media_url(
            f"/api/studio/public/media/social/{item['key']}-{icon_variant}.png",
            base_url,
        )
        href = _esc(item["url"])
        label = _esc(item["label"])

        if icon_style == "pill_label":
            cells.append(
                f'<td style="padding:0 6px 4px 0;">'
                f'<a href="{href}" target="_blank" rel="noopener noreferrer" '
                f'style="display:inline-block;padding:4px 10px;border:1px solid {bg};border-radius:999px;'
                f'font-family:Arial,Helvetica,sans-serif;font-size:11px;font-weight:bold;color:{bg};'
                f'text-decoration:none;background-color:#ffffff;">'
                f'<img src="{_esc(icon_src)}" width="12" height="12" alt="" '
                f'style="vertical-align:middle;border:0;margin-right:4px;" />{label}</a></td>'
            )
        elif icon_style == "outline":
            cells.append(
                f'<td style="padding:0 6px 4px 0;">'
                f'<a href="{href}" target="_blank" rel="noopener noreferrer" title="{label}" '
                f'style="display:inline-block;width:28px;height:28px;line-height:28px;text-align:center;'
                f'border:1px solid {bg};border-radius:50%;background-color:#ffffff;text-decoration:none;">'
                f'<img src="{_esc(icon_src)}" width="15" height="15" alt="{label}" '
                f'style="vertical-align:middle;border:0;display:inline-block;" /></a></td>'
            )
        else:
            radius = "50%" if icon_style == "filled_circle" else "6px"
            cells.append(
                f'<td style="padding:0 6px 4px 0;">'
                f'<a href="{href}" target="_blank" rel="noopener noreferrer" title="{label}" '
                f'style="display:inline-block;width:28px;height:28px;line-height:28px;text-align:center;'
                f'border-radius:{radius};background-color:{bg};text-decoration:none;">'
                f'<img src="{_esc(icon_src)}" width="15" height="15" alt="{label}" '
                f'style="vertical-align:middle;border:0;display:inline-block;" /></a></td>'
            )

    table_align = {"left": "left", "center": "center", "right": "right"}[alignment]
    margin_css = {"left": "0", "center": "0 auto", "right": "0 0 0 auto"}[alignment]
    return (
        f'<div style="margin-top:8px;text-align:{table_align};">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" align="{table_align}" '
        f'style="border-collapse:collapse;margin:{margin_css};">'
        f'<tr>{"".join(cells)}</tr></table>'
        f'<div style="clear:both;font-size:0;line-height:0;height:0;"></div>'
        f'</div>'
    )


# ---------------------------------------------------------------------------
# 10 Distinct Email Signature Layout Renderers
# ---------------------------------------------------------------------------

def _sig_contact_line(fields: dict[str, str], accent: str, text_color: str) -> str:
    parts: list[str] = []
    if fields.get("email"):
        e = _esc(fields["email"])
        parts.append(f'<a href="mailto:{e}" style="color:{text_color};text-decoration:none;">{e}</a>')
    if fields.get("phone"):
        p = _esc(fields["phone"])
        parts.append(f'<span>{p}</span>')
    if fields.get("website"):
        w = fields["website"]
        w_safe = _esc(_safe_url_for_render(w))
        disp = _esc(re.sub(r"^https?://", "", w).rstrip("/"))
        parts.append(f'<a href="{w_safe}" target="_blank" rel="noopener noreferrer" style="color:{accent};text-decoration:none;font-weight:bold;">{disp}</a>')
    if fields.get("location"):
        parts.append(f'<span>{_esc(fields["location"])}</span>')
    return f' <span style="color:#cbd5e1;">&nbsp;|&nbsp;</span> '.join(parts)


def _sig_cta_html(fields: dict[str, str], primary: str, accent: str) -> str:
    lbl = (fields.get("cta_label") or "").strip()
    url = (fields.get("cta_url") or "").strip()
    if not lbl or not url:
        return ""
    safe_u = _esc(_safe_url_for_render(url))
    return (
        f'<div style="margin-top:8px;">'
        f'<a href="{safe_u}" target="_blank" rel="noopener noreferrer" '
        f'style="display:inline-block;padding:6px 12px;border-radius:6px;background-color:{primary};'
        f'color:#ffffff;font-size:12px;font-weight:bold;text-decoration:none;">{_esc(lbl)}</a>'
        f'</div>'
    )


def render_signature_html(
    signature_data: dict[str, Any] | None,
    *,
    base_url: str = "",
    lead_data: dict[str, Any] | None = None,
    context: RenderContext | None = None,
    strict_missing: bool = True,
    preserve_placeholders: bool = False,
) -> tuple[str, str]:
    """Render any of the 10 Email Signature layouts into ``(html, plain_text)``."""
    if not signature_data:
        return "", ""

    raw_fields = signature_data.get("fields_json") or signature_data.get("fields") or signature_data
    socials_json = signature_data.get("socials_json") or signature_data.get("socials") or {}
    style_json = signature_data.get("style_json") or signature_data.get("style") or {}
    layout_key = str(signature_data.get("layout_key") or "classic_corporate").strip().lower()

    ldata = lead_data or {}
    ctx = context if context is not None else RenderContext()

    def _val(key: str) -> str:
        raw = raw_fields.get(key)
        if not raw:
            return ""
        return render_studio_text(
            str(raw),
            ldata,
            context=ctx,
            strict_missing=strict_missing,
            preserve_placeholders=preserve_placeholders,
        ).strip()

    fields = {
        "full_name": _val("full_name"),
        "job_title": _val("job_title"),
        "company": _val("company"),
        "email": _val("email"),
        "phone": _val("phone"),
        "website": _val("website"),
        "location": _val("location"),
        "description": _val("description"),
        "custom_text": _val("custom_text"),
        "cta_label": _val("cta_label"),
        "cta_url": _val("cta_url"),
        "photo_url": _safe_url_for_render(_val("photo_url"), default="", base_url=base_url),
        "logo_url": _safe_url_for_render(_val("logo_url"), default="", base_url=base_url),
    }

    primary = sanitize_hex_color(style_json.get("primary_color"), "#062056")
    accent = sanitize_hex_color(style_json.get("accent_color"), "#84f500")
    text_col = sanitize_hex_color(style_json.get("text_color"), "#334155")
    font_fam = (style_json.get("font_family") or "Arial, Helvetica, sans-serif").replace('"', "'")

    social_html = render_social_bar_html(socials_json, style_json, base_url=base_url)
    contact_line = _sig_contact_line(fields, primary, text_col)
    cta_html = _sig_cta_html(fields, primary, accent)

    role_parts = [p for p in (fields["job_title"], fields["company"]) if p]
    full_name_esc = _esc(fields["full_name"])
    role_str_esc = _esc(" · ".join(role_parts))
    name_html = f'<div style="font-size:15px;font-weight:bold;color:{primary};line-height:1.25;">{full_name_esc}</div>' if fields["full_name"] else ""
    role_html = f'<div style="font-size:12px;color:#64748b;margin-top:2px;">{role_str_esc}</div>' if role_parts else ""
    desc_html = f'<div style="font-size:12px;color:#475569;margin-top:6px;font-style:italic;">{_esc(fields["description"])}</div>' if fields["description"] else ""
    custom_html = f'<div style="font-size:11px;color:#64748b;margin-top:6px;">{_esc(fields["custom_text"])}</div>' if fields["custom_text"] else ""

    photo_circle = (
        f'<img src="{_esc(fields["photo_url"])}" width="64" height="64" alt="{_esc(fields["full_name"] or "Profile")}" '
        f'style="width:64px;height:64px;border-radius:50%;object-fit:cover;display:block;border:2px solid {accent};" />'
        if fields["photo_url"] else ""
    )
    photo_square = (
        f'<img src="{_esc(fields["photo_url"])}" width="68" height="68" alt="{_esc(fields["full_name"] or "Profile")}" '
        f'style="width:68px;height:68px;border-radius:10px;object-fit:cover;display:block;border:1px solid #cbd5e1;" />'
        if fields["photo_url"] else ""
    )
    logo_img = (
        f'<img src="{_esc(fields["logo_url"])}" height="28" alt="{_esc(fields["company"] or "Company Logo")}" '
        f'style="max-height:28px;max-width:130px;width:auto;display:block;border:0;" />'
        if fields["logo_url"] else ""
    )

    body_block = ""
    if layout_key == "modern_minimal":
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;border-left:3px solid {accent};padding-left:14px;">'
            f'<tr><td style="padding-left:14px;">{name_html}{role_html}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:8px;line-height:1.5;\">{contact_line}</div>" if contact_line else ""}'
            f'{desc_html}{cta_html}{social_html}{custom_html}'
            f'{f"<div style=\"margin-top:8px;\">{logo_img}</div>" if logo_img else ""}</td></tr></table>'
        )
    elif layout_key == "profile_photo":
        left_cell = (
            f'<td valign="top" style="padding-right:16px;width:72px;">{photo_circle}</td>'
            if photo_circle else ""
        )
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">'
            f'<tr>{left_cell}<td valign="top">'
            f'{name_html}{role_html}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:6px;line-height:1.5;\">{contact_line}</div>" if contact_line else ""}'
            f'{desc_html}{cta_html}{social_html}{custom_html}'
            f'</td></tr></table>'
        )
    elif layout_key == "executive_business":
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:500px;border-collapse:collapse;border:1px solid #cbd5e1;border-radius:8px;overflow:hidden;">'
            f'<tr><td style="background-color:{primary};padding:12px 16px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td valign="middle">'
            f'{f"<div style=\"font-size:16px;font-weight:bold;color:#ffffff;\">{full_name_esc}</div>" if fields["full_name"] else ""}'
            f'{f"<div style=\"font-size:12px;color:{accent};margin-top:2px;\">{role_str_esc}</div>" if role_parts else ""}'
            f'</td>'
            f'{f"<td align=\"right\" valign=\"middle\">{logo_img}</td>" if logo_img else ""}'
            f'</tr></table></td></tr>'
            f'<tr><td style="background-color:#ffffff;padding:12px 16px;">'
            f'{f"<div style=\"font-size:12px;color:{text_col};line-height:1.5;\">{contact_line}</div>" if contact_line else ""}'
            f'{desc_html}{cta_html}{social_html}{custom_html}</td></tr></table>'
        )
    elif layout_key == "modern_saas":
        left_av = f'<td valign="top" style="padding-right:12px;width:72px;">{photo_circle}</td>' if photo_circle else ""
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;">'
            f'<tr><td style="padding:14px 16px;">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>{left_av}<td valign="top">'
            f'{name_html}{role_html}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:6px;line-height:1.5;\">{contact_line}</div>" if contact_line else ""}'
            f'{desc_html}{cta_html}{social_html}{custom_html}'
            f'</td></tr></table></td></tr></table>'
        )
    elif layout_key == "creative_personal_brand":
        left_av = f'<td valign="top" style="padding-right:14px;width:76px;">{photo_square}</td>' if photo_square else ""
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;border-left:4px solid {primary};">'
            f'<tr><td style="padding:4px 0 4px 14px;">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>{left_av}<td valign="top">'
            f'{f"<div style=\"font-size:18px;font-weight:800;color:{primary};letter-spacing:-0.3px;\">{full_name_esc}</div>" if fields["full_name"] else ""}'
            f'{role_html}{desc_html}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:6px;\">{contact_line}</div>" if contact_line else ""}'
            f'{cta_html}{social_html}{custom_html}</td></tr></table></td></tr></table>'
        )
    elif layout_key == "horizontal_professional":
        media_col = ""
        if photo_circle or logo_img:
            media_col = (
                f'<td valign="top" style="padding-right:14px;border-right:1px solid #e2e8f0;">'
                f'{photo_circle}{f"<div style=\"margin-top:6px;\">{logo_img}</div>" if logo_img else ""}</td>'
            )
        horiz_pad = "14px" if media_col else "0"
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">'
            f'<tr>{media_col}'
            f'<td valign="top" style="padding:0 16px 0 {horiz_pad};border-right:1px solid #e2e8f0;">'
            f'{name_html}{role_html}{desc_html}</td>'
            f'<td valign="top" style="padding-left:14px;">'
            f'{f"<div style=\"font-size:12px;color:{text_col};line-height:1.5;\">{contact_line}</div>" if contact_line else ""}'
            f'{cta_html}{social_html}{custom_html}</td></tr></table>'
        )
    elif layout_key == "compact_minimal":
        head = " · ".join(p for p in (fields["full_name"], fields["job_title"], fields["company"]) if p)
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">'
            f'<tr><td>'
            f'{f"<div style=\"font-size:13px;font-weight:bold;color:{primary};\">{_esc(head)}</div>" if head else ""}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:3px;\">{contact_line}</div>" if contact_line else ""}'
            f'{social_html}{custom_html}</td></tr></table>'
        )
    elif layout_key == "corporate_logo_social":
        left_logo = f'<td valign="middle" style="padding-right:16px;border-right:2px solid {primary};">{logo_img or photo_square}</td>' if (logo_img or photo_square) else ""
        corp_pad = "14px" if left_logo else "0"
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">'
            f'<tr>{left_logo}<td valign="top" style="padding-left:{corp_pad};">'
            f'{name_html}{role_html}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:5px;\">{contact_line}</div>" if contact_line else ""}'
            f'{desc_html}{cta_html}</td></tr>'
            f'{f"<tr><td colspan=\"2\" style=\"padding-top:8px;\">{social_html}{custom_html}</td></tr>" if (social_html or custom_html) else ""}'
            f'</table>'
        )
    elif layout_key == "premium_illustrated":
        left_av = f'<td valign="top" style="padding-right:14px;">{photo_circle}</td>' if photo_circle else ""
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:500px;border-collapse:collapse;border:1px solid #dbeafe;border-radius:10px;background-color:#ffffff;">'
            f'<tr><td style="height:5px;background-color:{primary};font-size:0;line-height:0;">&nbsp;</td></tr>'
            f'<tr><td style="padding:14px 16px;">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>{left_av}<td valign="top">'
            f'{name_html}{role_html}{desc_html}'
            f'{f"<div style=\"font-size:12px;color:{text_col};margin-top:6px;line-height:1.5;\">{contact_line}</div>" if contact_line else ""}'
            f'{cta_html}{social_html}{custom_html}'
            f'{f"<div style=\"margin-top:8px;\">{logo_img}</div>" if logo_img else ""}</td></tr></table>'
            f'</td></tr></table>'
        )
    else:
        # classic_corporate (default)
        body_block = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;">'
            f'<tr><td>{name_html}{role_html}'
            f'<div style="height:2px;width:48px;background-color:{primary};margin:8px 0;"></div>'
            f'{f"<div style=\"font-size:12px;color:{text_col};line-height:1.55;\">{contact_line}</div>" if contact_line else ""}'
            f'{desc_html}{cta_html}{social_html}'
            f'{f"<div style=\"margin-top:8px;\">{logo_img}</div>" if logo_img else ""}{custom_html}</td></tr></table>'
        )

    full_html = (
        f'<div {SIGNATURE_MARKER} style="margin-top:20px;padding-top:14px;border-top:1px solid #e2e8f0;'
        f'font-family:{font_fam};color:{text_col};">{body_block}</div>'
    )

    # Plain-text representation
    plain_lines = []
    if fields["full_name"]:
        plain_lines.append(fields["full_name"])
    if role_parts:
        plain_lines.append(" · ".join(role_parts))
    c_plain = " | ".join(p for p in (fields["email"], fields["phone"], fields["website"], fields["location"]) if p)
    if c_plain:
        plain_lines.append(c_plain)
    if fields["description"]:
        plain_lines.append(fields["description"])
    if fields["cta_label"] and fields["cta_url"]:
        plain_lines.append(f"{fields['cta_label']}: {fields['cta_url']}")
    for s in _collect_active_socials(socials_json):
        plain_lines.append(f"{s['label']}: {s['url']}")
    if fields["custom_text"]:
        plain_lines.append(fields["custom_text"])

    return full_html, ("\n-- \n" + "\n".join(plain_lines) if plain_lines else "")


# ---------------------------------------------------------------------------
# 10 Distinct Email Template Renderers (Table-Based, Inline CSS, Accessible)
# ---------------------------------------------------------------------------

def _cta_button_table(label: str, url: str, bg: str, fg: str = "#ffffff", radius: str = "8px", border: str = "") -> str:
    if not label:
        return ""
    safe_u = _esc(_safe_url_for_render(url))
    bdr = f"border:{border};" if border else ""
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:20px 0 8px 0;">'
        f'<tr><td align="center" style="border-radius:{radius};background-color:{bg};{bdr}">'
        f'<a href="{safe_u}" target="_blank" rel="noopener noreferrer" '
        f'style="display:inline-block;padding:12px 24px;font-family:Arial,Helvetica,sans-serif;font-size:14px;'
        f'font-weight:bold;color:{fg};text-decoration:none;border-radius:{radius};">{_esc(label)}</a>'
        f'</td></tr></table>'
    )


def render_template_html(
    design_json: dict[str, Any] | None,
    *,
    body_override_html: str | None = None,
    base_url: str = "",
) -> str:
    """Compile a structured ``design_json`` (from any of the 10 Email Templates)
    into compact, table-safe, inline-styled HTML with ``<!--SELLGYM_SIGNATURE_SLOT-->``.
    """
    d = design_json or {}
    layout = str(d.get("layout_key") or "executive_minimal").strip().lower()
    primary = sanitize_hex_color(d.get("primary_color"), "#062056")
    accent = sanitize_hex_color(d.get("accent_color"), "#84f500")
    bg_color = sanitize_hex_color(d.get("bg_color"), "#f8fafc")
    card_bg = sanitize_hex_color(d.get("card_bg"), "#ffffff")
    text_color = sanitize_hex_color(d.get("text_color"), "#1e293b")
    head_font = (d.get("font_family") or "Arial, Helvetica, sans-serif").replace('"', "'")
    body_font = (d.get("body_font") or "Arial, Helvetica, sans-serif").replace('"', "'")
    pad_y = {"compact": "20px", "comfortable": "28px", "airy": "34px"}.get(str(d.get("spacing") or "comfortable"), "28px")

    kicker = _esc(d.get("kicker") or "")
    headline = _esc(d.get("headline") or "")
    subheadline = _esc(d.get("subheadline") or "")
    footer_text = _esc(d.get("footer_text") or "")
    cta_label = str(d.get("cta_label") or "").strip()
    cta_url = str(d.get("cta_url") or "https://www.sellgym.in").strip()
    show_cta = bool(d.get("show_cta", True)) and bool(cta_label)
    hero_src = _safe_url_for_render(d.get("hero_image"), default="", base_url=base_url)
    hero_alt = _esc(d.get("hero_alt") or d.get("headline") or "SellGym visual header")

    raw_inner_html = body_override_html if body_override_html is not None else (d.get("body_html") or "")
    inner_html = sanitize_studio_html(raw_inner_html)
    # Ensure paragraphs look clean in every mail client without waiting for outer CSS
    inner_styled = f'<div style="font-family:{body_font};font-size:15px;line-height:1.65;color:{text_color};">{inner_html}</div>'

    if layout == "executive_minimal":
        cta = (
            f'<p style="margin:18px 0 6px 0;"><a href="{_esc(_safe_url_for_render(cta_url))}" target="_blank" rel="noopener noreferrer" '
            f'style="color:{primary};font-weight:bold;text-decoration:underline;font-family:{body_font};font-size:14px;">{_esc(cta_label)}</a></p>'
            if show_cta else ""
        )
        quote = (
            f'<div style="margin:16px 0;padding:10px 14px;border-left:2px solid {primary};color:#475569;font-style:italic;font-size:14px;">'
            f'{_esc(d.get("quote_callout"))}</div>'
            if d.get("quote_callout") else ""
        )
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;background-color:{card_bg};border-top:3px solid {primary};">'
            f'<tr><td style="padding:{pad_y} 28px;">'
            f'{f"<div style=\"font-size:11px;letter-spacing:1.4px;font-weight:bold;color:#64748b;margin-bottom:8px;\">{kicker}</div>" if kicker else ""}'
            f'{f"<h1 style=\"margin:0 0 6px 0;font-family:{head_font};font-size:24px;line-height:1.25;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0 0 18px 0;font-size:13px;color:#64748b;\">{subheadline}</p>" if subheadline else ""}'
            f'{inner_styled}{quote}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:20px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#94a3b8;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )
    elif layout == "modern_saas":
        feats = d.get("features") or []
        feat_cells = "".join(
            f'<td width="50%" valign="top" style="padding:10px 12px;background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">'
            f'<div style="font-size:13px;font-weight:bold;color:{primary};margin-bottom:4px;">{_esc(f.get("title"))}</div>'
            f'<div style="font-size:12px;line-height:1.5;color:#475569;">{_esc(f.get("text"))}</div></td>'
            for f in feats[:2] if isinstance(f, dict)
        )
        feat_row = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="8" border="0" style="margin:14px -8px 6px -8px;"><tr>{feat_cells}</tr></table>' if feat_cells else ""
        hero = (
            f'<tr><td style="padding:0 24px 16px 24px;"><img src="{_esc(hero_src)}" alt="{hero_alt}" width="552" '
            f'style="width:100%;max-width:552px;height:auto;display:block;border-radius:10px;border:1px solid #e2e8f0;" /></td></tr>'
            if hero_src else ""
        )
        cta = _cta_button_table(cta_label, cta_url, primary, "#ffffff", "999px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;background-color:{card_bg};border:1px solid #cbd5e1;border-radius:14px;overflow:hidden;">'
            f'<tr><td style="background-color:{primary};padding:14px 24px;">'
            f'<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background-color:{accent};margin-right:8px;"></span>'
            f'<span style="font-size:12px;font-weight:bold;letter-spacing:0.8px;color:#ffffff;">{kicker or "PRODUCT UPDATE"}</span>'
            f'</td></tr>'
            f'<tr><td style="padding:24px 24px 12px 24px;">'
            f'{f"<h1 style=\"margin:0 0 6px 0;font-family:{head_font};font-size:23px;line-height:1.25;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0;font-size:14px;color:#475569;\">{subheadline}</p>" if subheadline else ""}'
            f'</td></tr>{hero}'
            f'<tr><td style="padding:4px 24px {pad_y} 24px;">{inner_styled}{feat_row}{cta}{SIGNATURE_SLOT_COMMENT}</td></tr>'
            f'{f"<tr><td style=\"background-color:#f8fafc;padding:12px 24px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;\">{footer_text}</td></tr>" if footer_text else ""}'
            f'</table>'
        )
    elif layout == "corporate_editorial":
        pts = "".join(
            f'<tr><td valign="top" width="34" style="padding:8px 0;font-family:{head_font};font-size:16px;font-weight:bold;color:{accent};">{_esc(p.get("num"))}</td>'
            f'<td valign="top" style="padding:8px 0;border-bottom:1px solid #e7e5e4;">'
            f'<div style="font-size:14px;font-weight:bold;color:{primary};">{_esc(p.get("title"))}</div>'
            f'<div style="font-size:13px;color:#44403c;margin-top:2px;">{_esc(p.get("text"))}</div></td></tr>'
            for p in (d.get("points") or []) if isinstance(p, dict)
        )
        pts_tbl = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:14px 0;">{pts}</table>' if pts else ""
        quote = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:16px 0;">'
            f'<tr><td style="padding:12px 16px;background-color:#f5f5f4;border-left:3px solid {primary};font-family:{head_font};font-size:15px;font-style:italic;color:{primary};">'
            f'"{_esc(d.get("quote_callout"))}"</td></tr></table>'
            if d.get("quote_callout") else ""
        )
        cta = _cta_button_table(cta_label, cta_url, "#ffffff", primary, "4px", border=f"2px solid {primary}") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:620px;background-color:{card_bg};border:1px solid #d6d3d1;">'
            f'<tr><td style="padding:26px 32px;border-bottom:2px solid {primary};">'
            f'<div style="font-size:11px;letter-spacing:1.6px;font-weight:bold;color:#78716c;">{kicker}</div>'
            f'{f"<h1 style=\"margin:8px 0 6px 0;font-family:{head_font};font-size:26px;line-height:1.2;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<div style=\"font-size:13px;color:#57534e;font-style:italic;\">{subheadline}</div>" if subheadline else ""}'
            f'</td></tr>'
            f'<tr><td style="padding:{pad_y} 32px;">{inner_styled}{quote}{pts_tbl}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:22px;padding-top:12px;border-top:1px solid #e7e5e4;font-size:11px;color:#78716c;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )
    elif layout == "premium_sales_pitch":
        m_rows = "".join(
            f'<tr><td style="padding:10px 14px;font-size:13px;color:#475569;border-bottom:1px solid #e2e8f0;">{_esc(m.get("label"))}</td>'
            f'<td align="right" style="padding:10px 14px;font-size:13px;font-weight:bold;color:{primary};border-bottom:1px solid #e2e8f0;">{_esc(m.get("value"))}</td></tr>'
            for m in (d.get("metrics") or []) if isinstance(m, dict)
        )
        m_tbl = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:16px 0;background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;">{m_rows}</table>' if m_rows else ""
        cta = _cta_button_table(cta_label, cta_url, accent, primary, "10px") if show_cta else ""
        sec = f'<div style="font-size:12px;color:#64748b;margin-top:4px;">{_esc(d.get("secondary_label"))}</div>' if d.get("secondary_label") else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;background-color:{card_bg};border-radius:14px;overflow:hidden;border:1px solid #cbd5e1;">'
            f'<tr><td style="background-color:{primary};padding:26px 28px;">'
            f'{f"<div style=\"display:inline-block;padding:4px 10px;border-radius:999px;background-color:{accent};color:{primary};font-size:11px;font-weight:bold;letter-spacing:0.8px;\">{kicker}</div>" if kicker else ""}'
            f'{f"<h1 style=\"margin:12px 0 6px 0;font-family:{head_font};font-size:25px;line-height:1.25;color:#ffffff;\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0;font-size:13px;color:#cbd5e1;\">{subheadline}</p>" if subheadline else ""}'
            f'</td></tr>'
            f'<tr><td style="padding:{pad_y} 28px;">{inner_styled}{m_tbl}{cta}{sec}{SIGNATURE_SLOT_COMMENT}</td></tr>'
            f'{f"<tr><td style=\"background-color:#f8fafc;padding:12px 28px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;\">{footer_text}</td></tr>" if footer_text else ""}'
            f'</table>'
        )
    elif layout == "relationship_builder":
        ps = (
            f'<div style="margin-top:16px;padding:10px 14px;background-color:#f8fafc;border-left:3px solid {accent};font-size:13px;color:#334155;">'
            f'{_esc(d.get("ps_note"))}</div>'
            if d.get("ps_note") else ""
        )
        cta = _cta_button_table(cta_label, cta_url, primary, "#ffffff", "6px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:560px;background-color:#ffffff;">'
            f'<tr><td style="padding:16px 20px;">{inner_styled}{ps}{cta}{SIGNATURE_SLOT_COMMENT}</td></tr></table>'
        )
    elif layout == "creative_illustrated":
        hl_cards = "".join(
            f'<tr><td valign="top" width="32" style="padding:8px 0;">'
            f'<span style="display:inline-block;width:24px;height:24px;line-height:24px;text-align:center;border-radius:6px;background-color:{accent};color:#ffffff;font-size:11px;font-weight:bold;">{_esc(h.get("badge"))}</span>'
            f'</td><td style="padding:8px 0 8px 10px;">'
            f'<div style="font-size:14px;font-weight:bold;color:{primary};">{_esc(h.get("title"))}</div>'
            f'<div style="font-size:13px;color:#475569;">{_esc(h.get("text"))}</div></td></tr>'
            for h in (d.get("highlights") or []) if isinstance(h, dict)
        )
        hl_tbl = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:12px 0;">{hl_cards}</table>' if hl_cards else ""
        hero = (
            f'<tr><td><img src="{_esc(hero_src)}" alt="{hero_alt}" width="600" '
            f'style="width:100%;max-width:600px;height:auto;display:block;border:0;" /></td></tr>'
            if hero_src else ""
        )
        cta = _cta_button_table(cta_label, cta_url, accent, "#ffffff", "10px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;background-color:{card_bg};border-radius:16px;overflow:hidden;border:1px solid #fed7aa;">'
            f'{hero}'
            f'<tr><td style="padding:{pad_y} 26px;">'
            f'{f"<div style=\"font-size:11px;font-weight:bold;letter-spacing:1.2px;color:{accent};\">{kicker}</div>" if kicker else ""}'
            f'{f"<h1 style=\"margin:6px 0 6px 0;font-family:{head_font};font-size:22px;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0 0 14px 0;font-size:13px;color:#64748b;\">{subheadline}</p>" if subheadline else ""}'
            f'{inner_styled}{hl_tbl}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:18px;padding-top:12px;border-top:1px solid #ffedd5;font-size:11px;color:#78716c;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )
    elif layout == "animated_motion":
        step_cells = "".join(
            f'<td width="50%" valign="top" style="padding:12px;background-color:#f8fafc;border-radius:10px;border:1px solid #e2e8f0;">'
            f'<div style="font-size:10px;font-weight:bold;color:{primary};letter-spacing:1px;">{_esc(st.get("step"))}</div>'
            f'<div style="font-size:14px;font-weight:bold;color:{primary};margin-top:3px;">{_esc(st.get("title"))}</div>'
            f'<div style="font-size:12px;color:#475569;margin-top:3px;">{_esc(st.get("text"))}</div></td>'
            for st in (d.get("steps") or [])[:2] if isinstance(st, dict)
        )
        steps_tbl = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="8" border="0" style="margin:12px -8px;"><tr>{step_cells}</tr></table>' if step_cells else ""
        hero = (
            f'<tr><td style="background-color:{primary};"><img src="{_esc(hero_src)}" alt="{hero_alt}" width="600" '
            f'style="width:100%;max-width:600px;height:auto;display:block;border:0;color:#ffffff;font-family:Arial,sans-serif;font-size:18px;font-weight:bold;" /></td></tr>'
            if hero_src else ""
        )
        cta = _cta_button_table(cta_label, cta_url, accent, primary, "8px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;background-color:{card_bg};border-radius:14px;overflow:hidden;border:1px solid #334155;">'
            f'{hero}'
            f'<tr><td style="padding:{pad_y} 26px;">'
            f'{f"<h1 style=\"margin:0 0 6px 0;font-family:{head_font};font-size:22px;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0 0 14px 0;font-size:13px;color:#475569;\">{subheadline}</p>" if subheadline else ""}'
            f'{inner_styled}{steps_tbl}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:18px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )
    elif layout == "gradient_abstract":
        hero = (
            f'<tr><td style="background-color:{primary};"><img src="{_esc(hero_src)}" alt="{hero_alt}" width="600" '
            f'style="width:100%;max-width:600px;height:auto;display:block;border:0;color:#ffffff;font-family:Arial,sans-serif;font-size:18px;font-weight:bold;" /></td></tr>'
            if hero_src else ""
        )
        cta = _cta_button_table(cta_label, cta_url, primary, "#ffffff", "999px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;background-color:{card_bg};border-radius:16px;overflow:hidden;border:1px solid #cbd5e1;">'
            f'{hero}'
            f'<tr><td style="padding:{pad_y} 28px;">'
            f'{f"<span style=\"display:inline-block;padding:3px 10px;border-radius:999px;background-color:#ecfdf5;color:#065f46;font-size:11px;font-weight:bold;\">{kicker}</span>" if kicker else ""}'
            f'{f"<h1 style=\"margin:10px 0 6px 0;font-family:{head_font};font-size:22px;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0 0 14px 0;font-size:13px;color:#64748b;\">{subheadline}</p>" if subheadline else ""}'
            f'{inner_styled}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:18px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )
    elif layout == "infographic_inspired":
        stat_rows = ""
        for st in (d.get("stats") or []):
            if not isinstance(st, dict):
                continue
            pct = max(8, min(100, int(st.get("pct", 60))))
            note_esc = _esc(st.get("note"))
            stat_rows += (
                f'<tr><td style="padding:10px 14px;border-bottom:1px solid #e2e8f0;">'
                f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td style="font-size:13px;font-weight:bold;color:{primary};">{_esc(st.get("label"))}</td>'
                f'<td align="right" style="font-size:16px;font-weight:bold;color:{accent};">{_esc(st.get("value"))}</td>'
                f'</tr></table>'
                f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:6px;background-color:#e2e8f0;border-radius:4px;">'
                f'<tr><td width="{pct}%" style="height:6px;background-color:{primary};border-radius:4px;font-size:0;line-height:0;">&nbsp;</td><td width="{100 - pct}%"></td></tr></table>'
                f'{f"<div style=\"font-size:11px;color:#64748b;margin-top:4px;\">{note_esc}</div>" if note_esc else ""}'
                f'</td></tr>'
            )
        stats_tbl = f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:14px 0;background-color:#f8fafc;border:1px solid #cbd5e1;border-radius:10px;">{stat_rows}</table>' if stat_rows else ""
        hero = (
            f'<tr><td style="padding:12px 24px 0 24px;"><img src="{_esc(hero_src)}" alt="{hero_alt}" width="572" '
            f'style="width:100%;max-width:572px;height:auto;display:block;border-radius:10px;border:1px solid #e2e8f0;" /></td></tr>'
            if hero_src else ""
        )
        cta = _cta_button_table(cta_label, cta_url, primary, "#ffffff", "8px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:620px;background-color:{card_bg};border:1px solid #cbd5e1;border-radius:12px;overflow:hidden;">'
            f'<tr><td style="padding:20px 24px 8px 24px;border-bottom:1px solid #e2e8f0;">'
            f'{f"<div style=\"font-size:11px;font-weight:bold;color:{accent};letter-spacing:1.2px;\">{kicker}</div>" if kicker else ""}'
            f'{f"<h1 style=\"margin:6px 0 4px 0;font-family:{head_font};font-size:21px;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0;font-size:13px;color:#64748b;\">{subheadline}</p>" if subheadline else ""}'
            f'</td></tr>{hero}'
            f'<tr><td style="padding:18px 24px {pad_y} 24px;">{inner_styled}{stats_tbl}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:16px;padding-top:10px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )
    else:
        # event_announcement
        hero = (
            f'<tr><td style="background-color:#0f172a;"><img src="{_esc(hero_src)}" alt="{hero_alt}" width="600" '
            f'style="width:100%;max-width:600px;height:auto;display:block;border:0;color:#ffffff;font-family:Arial,sans-serif;font-size:18px;font-weight:bold;" /></td></tr>'
            if hero_src else ""
        )
        ev_grid = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:14px 0;background-color:#f8fafc;border:1px solid #cbd5e1;border-radius:10px;">'
            f'<tr><td width="50%" style="padding:12px 14px;border-bottom:1px solid #e2e8f0;border-right:1px solid #e2e8f0;">'
            f'<div style="font-size:10px;font-weight:bold;color:#64748b;">DATE</div><div style="font-size:13px;font-weight:bold;color:{primary};margin-top:2px;">{_esc(d.get("event_date") or "TBD")}</div></td>'
            f'<td width="50%" style="padding:12px 14px;border-bottom:1px solid #e2e8f0;">'
            f'<div style="font-size:10px;font-weight:bold;color:#64748b;">TIME</div><div style="font-size:13px;font-weight:bold;color:{primary};margin-top:2px;">{_esc(d.get("event_time") or "30 Minutes")}</div></td></tr>'
            f'<tr><td width="50%" style="padding:12px 14px;border-right:1px solid #e2e8f0;">'
            f'<div style="font-size:10px;font-weight:bold;color:#64748b;">FORMAT</div><div style="font-size:13px;font-weight:bold;color:{primary};margin-top:2px;">{_esc(d.get("event_format") or "Live Session")}</div></td>'
            f'<td width="50%" style="padding:12px 14px;">'
            f'<div style="font-size:10px;font-weight:bold;color:#64748b;">HOST</div><div style="font-size:13px;font-weight:bold;color:{primary};margin-top:2px;">{_esc(d.get("event_host") or "Leadership Team")}</div></td></tr>'
            f'</table>'
        )
        cta = _cta_button_table(cta_label, cta_url, accent, primary, "8px") if show_cta else ""
        card = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="max-width:600px;background-color:{card_bg};border:1px solid #cbd5e1;border-radius:14px;overflow:hidden;">'
            f'{hero}'
            f'<tr><td style="padding:{pad_y} 26px;">'
            f'{f"<div style=\"font-size:11px;font-weight:bold;color:{primary};letter-spacing:1.2px;\">{kicker}</div>" if kicker else ""}'
            f'{f"<h1 style=\"margin:6px 0 6px 0;font-family:{head_font};font-size:22px;color:{primary};\">{headline}</h1>" if headline else ""}'
            f'{f"<p style=\"margin:0 0 14px 0;font-size:13px;color:#475569;\">{subheadline}</p>" if subheadline else ""}'
            f'{ev_grid}{inner_styled}{cta}{SIGNATURE_SLOT_COMMENT}'
            f'{f"<div style=\"margin-top:18px;padding-top:12px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;\">{footer_text}</div>" if footer_text else ""}'
            f'</td></tr></table>'
        )

    outer_pad = "16px 8px" if layout != "relationship_builder" else "6px 0"
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background-color:{bg_color};margin:0;padding:{outer_pad};font-family:{body_font};">'
        f'<tr><td align="{ "center" if layout != "relationship_builder" else "left" }">{card}</td></tr>'
        f'</table>'
    )


def assemble_complete_email(
    *,
    subject: str,
    body: str,
    is_html: bool,
    preview_text: str = "",
    design_json: dict[str, Any] | None = None,
    signature_data: dict[str, Any] | None = None,
    lead_data: dict[str, Any] | None = None,
    context: RenderContext | None = None,
    base_url: str = "",
    strict_missing: bool = True,
    preserve_placeholders: bool = False,
    fallbacks: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Centralized Email Rendering Pipeline shared by Preview, Test Email, and Campaign Sends.

    Guarantees:
    - Personalization variables resolve cleanly in subject, template, body, CTA, and signature.
    - Never leaves broken unresolved ``{{placeholders}}`` when ``strict_missing=True``.
    - Never double-appends a signature (guarded via ``SIGNATURE_MARKER`` and ``SIGNATURE_SLOT_COMMENT``).
    - Produces both clean email-client HTML and readable plain-text fallback.
    """
    ctx = context if context is not None else RenderContext()
    ldata = lead_data if lead_data is not None else {}

    rendered_subject = render_studio_text(
        subject or "",
        ldata,
        context=ctx,
        strict_missing=strict_missing,
        preserve_placeholders=preserve_placeholders,
        fallbacks=fallbacks,
    )

    sig_html, sig_plain = render_signature_html(
        signature_data,
        base_url=base_url,
        lead_data=ldata,
        context=ctx,
        strict_missing=strict_missing,
        preserve_placeholders=preserve_placeholders,
    )

    if not is_html:
        # Plain text mode: substitute variables & append plain-text signature once
        rendered_plain = render_studio_text(
            body or "",
            ldata,
            context=ctx,
            strict_missing=strict_missing,
            preserve_placeholders=preserve_placeholders,
            fallbacks=fallbacks,
        )
        if sig_plain and sig_plain.strip() not in rendered_plain:
            rendered_plain = rendered_plain.rstrip() + "\n" + sig_plain
        return {
            "subject": rendered_subject,
            "html_body": rendered_plain,
            "text_body": rendered_plain,
            "is_html": False,
            "has_signature": bool(sig_plain),
        }

    # HTML mode: either compile structured template design_json OR normalize custom HTML
    body_str = body or ""
    body_is_full_template = (
        "<table" in body_str.lower()
        or "data-sellgym-signature-slot" in body_str
        or "<!--SELLGYM_SIGNATURE_SLOT-->" in body_str
    )
    if design_json and isinstance(design_json, dict) and design_json.get("layout_key") and not body_is_full_template:
        raw_html = render_template_html(
            design_json,
            body_override_html=body_str if body_str.strip() else None,
            base_url=base_url,
        )
    else:
        raw_html = sanitize_studio_html(body_str)

    rendered_html = render_studio_text(
        raw_html,
        ldata,
        context=ctx,
        strict_missing=strict_missing,
        preserve_placeholders=preserve_placeholders,
        fallbacks=fallbacks,
        is_html=True,
    )

    # Inject signature strictly ONCE
    has_sig = bool(sig_html)
    if has_sig and SIGNATURE_MARKER not in rendered_html:
        if SIGNATURE_SLOT_COMMENT in rendered_html:
            rendered_html = rendered_html.replace(SIGNATURE_SLOT_COMMENT, sig_html, 1)
        elif "<!--SELLGYM_SIGNATURE_SLOT-->" in rendered_html:
            rendered_html = rendered_html.replace("<!--SELLGYM_SIGNATURE_SLOT-->", sig_html, 1)
        elif "{{signature}}" in rendered_html:
            rendered_html = rendered_html.replace("{{signature}}", sig_html, 1)
        else:
            rendered_html = rendered_html + sig_html

    rendered_html = rendered_html.replace(SIGNATURE_SLOT_COMMENT, "").replace("<!--SELLGYM_SIGNATURE_SLOT-->", "")

    # Normalize bare rich-text fragments cleanly (skips if already table-styled)
    if "<table" not in rendered_html.lower()[:240]:
        rendered_html = normalize_email_html(rendered_html)

    if preview_text:
        rendered_preview = render_studio_text(
            preview_text,
            ldata,
            context=ctx,
            strict_missing=strict_missing,
            preserve_placeholders=preserve_placeholders,
            fallbacks=fallbacks,
        )
        if rendered_preview:
            preheader = (
                '<div style="display:none !important; visibility:hidden; '
                'font-size:1px; overflow:hidden; max-height:0; mso-hide:all;">'
                f"{_esc(rendered_preview)}</div>"
            )
            rendered_html = preheader + rendered_html

    text_body = _strip_html_tags(rendered_html)
    return {
        "subject": rendered_subject,
        "html_body": rendered_html,
        "text_body": text_body,
        "is_html": True,
        "has_signature": has_sig,
    }


async def resolve_sequence_studio_payload(
    db: AsyncSession,
    *,
    owner_id: int | None,
    inbox_id: int | None,
    seq: Any,
    override_template_snapshot: dict[str, Any] | None = None,
    override_template_id: int | None = None,
    override_signature_mode: str | None = None,
    override_signature_id: int | None = None,
    override_signature_snapshot: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve ``(design_json, signature_data)`` for a sequence step safely.

    Deleted custom templates/signatures gracefully fall back to the sequence's
    saved snapshot so live campaigns never break.
    """
    from app.models import EmailSignature, InboxSignatureAssignment

    design_json = override_template_snapshot
    if design_json is None:
        design_json = getattr(seq, "template_snapshot_json", None)
    tpl_id = override_template_id if override_template_id is not None else getattr(seq, "template_id", None)
    if design_json is None and tpl_id is not None:
        tpl = await db.get(EmailTemplate, int(tpl_id))
        if tpl is not None and (tpl.is_system or owner_id is None or tpl.owner_id == owner_id):
            design_json = tpl.design_json

    sig_mode = (
        override_signature_mode
        if override_signature_mode is not None
        else getattr(seq, "signature_mode", None) or "none"
    ).strip().lower()

    if sig_mode == "none":
        return design_json, None

    if override_signature_snapshot is not None:
        return design_json, override_signature_snapshot

    sig_data: dict[str, Any] | None = None
    if sig_mode == "specific":
        sig_id = override_signature_id if override_signature_id is not None else getattr(seq, "signature_id", None)
        if sig_id is not None:
            sig = await db.get(EmailSignature, int(sig_id))
            if sig is not None and (owner_id is None or sig.owner_id == owner_id):
                sig_data = {
                    "layout_key": sig.layout_key,
                    "fields_json": sig.fields_json,
                    "socials_json": sig.socials_json,
                    "style_json": sig.style_json,
                }
        if sig_data is None:
            sig_data = getattr(seq, "signature_snapshot_json", None)
        return design_json, sig_data

    # sig_mode == "default": inbox-specific assignment -> user default -> snapshot
    assigned_sig = None
    if inbox_id is not None:
        assign = (
            await db.execute(
                select(InboxSignatureAssignment).where(
                    InboxSignatureAssignment.inbox_id == int(inbox_id)
                )
            )
        ).scalar_one_or_none()
        if assign is not None:
            cand = await db.get(EmailSignature, assign.signature_id)
            if cand is not None and (owner_id is None or cand.owner_id == owner_id):
                assigned_sig = cand

    if assigned_sig is None and owner_id is not None:
        assigned_sig = (
            await db.execute(
                select(EmailSignature)
                .where(
                    EmailSignature.owner_id == owner_id,
                    EmailSignature.is_default.is_(True),
                )
                .limit(1)
            )
        ).scalar_one_or_none()

    if assigned_sig is not None:
        sig_data = {
            "layout_key": assigned_sig.layout_key,
            "fields_json": assigned_sig.fields_json,
            "socials_json": assigned_sig.socials_json,
            "style_json": assigned_sig.style_json,
        }
    elif getattr(seq, "signature_snapshot_json", None):
        sig_data = getattr(seq, "signature_snapshot_json", None)

    return design_json, sig_data


async def sync_system_templates(db: AsyncSession, *, base_url: str = "") -> int:
    """Idempotently ensure the 10 system Email Templates exist and stay current."""
    existing_rows = (
        await db.execute(select(EmailTemplate).where(EmailTemplate.is_system.is_(True)))
    ).scalars().all()
    by_slug = {t.slug: t for t in existing_rows if t.slug}

    changed = 0
    for spec in SYSTEM_EMAIL_TEMPLATES:
        slug = spec["slug"]
        compiled_html = render_template_html(spec["design_json"], base_url=base_url)
        compiled_text = _strip_html_tags(compiled_html)
        existing = by_slug.get(slug)
        if existing is None:
            tpl = EmailTemplate(
                owner_id=None,
                slug=slug,
                name=spec["name"],
                category=spec["category"],
                description=spec["description"],
                is_system=True,
                thumbnail_key=spec["thumbnail_key"],
                subject_default=spec["subject_default"],
                preview_text=spec["preview_text"],
                design_json=spec["design_json"],
                html_template=compiled_html,
                text_template=compiled_text,
                has_animation=bool(spec["has_animation"]),
                animation_gif_url=spec["animation_gif_url"],
            )
            db.add(tpl)
            changed += 1
        else:
            # Update system metadata/rendered html cleanly if catalog changed
            if (
                existing.name != spec["name"]
                or existing.category != spec["category"]
                or existing.design_json != spec["design_json"]
                or not existing.html_template
            ):
                existing.name = spec["name"]
                existing.category = spec["category"]
                existing.description = spec["description"]
                existing.thumbnail_key = spec["thumbnail_key"]
                existing.subject_default = spec["subject_default"]
                existing.preview_text = spec["preview_text"]
                existing.design_json = spec["design_json"]
                existing.html_template = compiled_html
                existing.text_template = compiled_text
                existing.has_animation = bool(spec["has_animation"])
                existing.animation_gif_url = spec["animation_gif_url"]
                changed += 1
    if changed:
        await db.commit()
    return changed
