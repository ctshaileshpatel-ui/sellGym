"""Deterministic, 100% editable Festival & Stay-in-Touch Email Template Engine.

Zero AI slop, zero permanently locked text, email-client-safe table HTML,
strict HTML escaping & URL validation, preserving ``{{merge_tags}}`` cleanly.
"""
from __future__ import annotations

import html
import re
from typing import Any, Optional

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULT_SAMPLE_DATA: dict[str, str] = {
    "name": "Priya Shah",
    "company": "Acme Studio",
    "due_date": "15 Jan 2027",
    "renewal_date": "31 Jan 2027",
    "pending_items": "- Sales register\n- Bank statement\n- Credit notes",
    "pending_count": "3",
    "checklist_title": "GST Monthly Return",
}

TEMPLATE_CATALOG: list[dict[str, Any]] = [
    {
        "key": "diwali",
        "category": "Festivals",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "Diwali Greeting",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#D97706",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Warm Diwali wishes to you & your team, {{name}}",
            "heading": "Happy Diwali!",
            "body": "Hi {{name}},\n\nWishing you, your family, and everyone at {{company}} a joyful, bright, and prosperous Diwali.\n\nThank you for trusting us this year. We look forward to supporting you in the year ahead.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Sent with appreciation to our valued clients.",
        },
    },
    {
        "key": "christmas",
        "category": "Festivals",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "Christmas Greeting",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#14532D",
            "accent_color": "#B91C1C",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Warm Christmas wishes, {{name}}",
            "heading": "Season's Greetings",
            "body": "Hi {{name}},\n\nWishing you and everyone at {{company}} a peaceful Christmas and joyful holiday season.\n\nThank you for being a valued part of our year.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Wishing you warmth and rest this season.",
        },
    },
    {
        "key": "new_year",
        "category": "Festivals",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "New Year Wishes",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Wishing you a great New Year, {{name}}",
            "heading": "Happy New Year!",
            "body": "Hi {{name}},\n\nHere's to a healthy, peaceful, and successful new year for you and the {{company}} team.\n\nWhenever you're ready to plan ahead, just reply to this email.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Thank you for working with us.",
        },
    },
    {
        "key": "holi",
        "category": "Festivals",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "Holi Greeting",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#6D28D9",
            "accent_color": "#EC4899",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Happy Holi, {{name}}!",
            "heading": "Happy Holi",
            "body": "Hi {{name}},\n\nWishing you and everyone at {{company}} a colorful, happy, and joyful Holi!\n\nThank you for your continued trust and partnership.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Wishing you happiness and good times.",
        },
    },
    {
        "key": "eid",
        "category": "Festivals",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "Eid Mubarak",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#065F46",
            "accent_color": "#D97706",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Eid Mubarak to you & your family, {{name}}",
            "heading": "Eid Mubarak",
            "body": "Hi {{name}},\n\nWishing you, your family, and everyone at {{company}} peace, joy, and prosperity on this joyous occasion of Eid.\n\nWarm regards to all of you.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Warm festive wishes.",
        },
    },
    {
        "key": "birthday",
        "category": "Milestones",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "Client Birthday",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#0B2F70",
            "accent_color": "#F59E0B",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Happy Birthday, {{name}}!",
            "heading": "Happy Birthday",
            "body": "Hi {{name}},\n\nWishing you a wonderful birthday and a great year ahead! No work talk today — just hoping you get time to celebrate with the people you care about.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Cheers to another great year!",
        },
    },
    {
        "key": "anniversary",
        "category": "Milestones",
        "industries": ["accounting", "agency", "insurance_amc", "clinic"],
        "title": "Client / Work Anniversary",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#0EA5E9",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Celebrating another year together, {{name}}",
            "heading": "Happy Anniversary!",
            "body": "Hi {{name}},\n\nThank you for another wonderful year of working together with {{company}}.\n\nWe truly value your trust and look forward to building even more together in the year ahead.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Grateful for your partnership.",
        },
    },
    {
        "key": "renewal_30d",
        "category": "Renewals",
        "industries": ["agency", "insurance_amc", "accounting"],
        "title": "Renewal Reminder — 30 Days",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#0EA5E9",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Upcoming renewal for {{company}} on {{renewal_date}}",
            "heading": "Renewal Coming Up (30 Days)",
            "body": "Hi {{name}},\n\nJust a quick heads-up that your renewal date is coming up on {{renewal_date}}.\n\nIf you'd like to review your plan, update details, or ask any questions ahead of time, simply reply to this email.",
            "cta_label": "Confirm Renewal",
            "cta_url": "",
            "signature_name": "Account Team",
            "footer_text": "Reply anytime if you need changes.",
        },
    },
    {
        "key": "renewal_15d",
        "category": "Renewals",
        "industries": ["agency", "insurance_amc", "accounting"],
        "title": "Renewal Reminder — 15 Days",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#D97706",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "15 days left before renewal — {{company}}",
            "heading": "Friendly Renewal Reminder",
            "body": "Hi {{name}},\n\nWe're 15 days away from your upcoming renewal on {{renewal_date}}.\n\nPlease reply to confirm you're all set or let us know if you'd like to schedule a quick call to adjust anything.",
            "cta_label": "Review Details",
            "cta_url": "",
            "signature_name": "Account Team",
            "footer_text": "Here to keep everything running smoothly.",
        },
    },
    {
        "key": "renewal_7d",
        "category": "Renewals",
        "industries": ["agency", "insurance_amc", "accounting"],
        "title": "Renewal Reminder — 7 Days (Final)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#7F1D1D",
            "accent_color": "#DC2626",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Final reminder: renewal due {{renewal_date}}",
            "heading": "7 Days Left Until Renewal",
            "body": "Hi {{name}},\n\nThis is a final reminder that your renewal for {{company}} is due on {{renewal_date}}.\n\nTo avoid any pause or gap in service/coverage, please reply today to confirm.",
            "cta_label": "Confirm Now",
            "cta_url": "",
            "signature_name": "Account Team",
            "footer_text": "Let us know if you already completed this.",
        },
    },
    {
        "key": "document_chase",
        "category": "Documents",
        "industries": ["accounting", "insurance_amc", "agency"],
        "title": "Document Chase / Missing Items",
        "defaults": {
            "brand_name": "Your Firm",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#059669",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Documents still pending for {{checklist_title}} (Due {{due_date}})",
            "heading": "Pending Items Checklist",
            "body": "Hi {{name}},\n\nTo keep {{checklist_title}} on track before {{due_date}}, we are still waiting on:\n\n{{pending_items}}\n\nReply directly to this email once shared (or send your Drive link) and we'll mark them received.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Client Support Team",
            "footer_text": "Track status only — never share passwords over email.",
        },
    },
    {
        "key": "clinic_recall",
        "category": "Clinic Recall",
        "industries": ["clinic"],
        "title": "6-Month Clinic Checkup Recall",
        "defaults": {
            "brand_name": "Your Clinic",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#0F766E",
            "accent_color": "#0EA5E9",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "subject": "Time to schedule your routine visit, {{name}}",
            "heading": "Routine Check-In Reminder",
            "body": "Hi {{name}},\n\nIt's almost time for your routine 6-month visit around {{due_date}}.\n\nReply to this email or contact our front desk to pick a convenient slot.",
            "cta_label": "Request Appointment",
            "cta_url": "",
            "signature_name": "Front Desk Team",
            "footer_text": "Non-clinical reminder only — do not reply with medical records.",
        },
    },
]


def get_catalog_template(key: str) -> Optional[dict[str, Any]]:
    norm = (key or "").strip().lower()
    return next((t for t in TEMPLATE_CATALOG if t["key"] == norm), None)


def _safe_color(val: str | None, fallback: str) -> str:
    s = (val or "").strip()
    return s if _HEX_COLOR_RE.fullmatch(s) else fallback


def _safe_url(val: str | None) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if s.startswith(("https://", "http://")):
        return s
    return ""


def _apply_sample(text: str, sample_mode: bool) -> str:
    if not sample_mode:
        return text
    out = text
    for k, v in DEFAULT_SAMPLE_DATA.items():
        out = out.replace("{{" + k + "}}", v)
    return out


def render_crm_template(fields: dict[str, Any], *, sample_mode: bool = False) -> dict[str, str]:
    """Deterministically render email-safe table HTML + plain text from editable fields."""
    brand_name = str(fields.get("brand_name") or "Your Company").strip()[:120]
    logo_url = _safe_url(fields.get("logo_url"))
    website_url = _safe_url(fields.get("website_url"))
    primary = _safe_color(fields.get("primary_color"), "#062056")
    accent = _safe_color(fields.get("accent_color"), "#10B981")
    bg = _safe_color(fields.get("bg_color"), "#F8FAFC")
    text_col = _safe_color(fields.get("text_color"), "#1E293B")

    subject_raw = str(fields.get("subject") or "").strip()
    heading_raw = str(fields.get("heading") or "").strip()
    body_raw = str(fields.get("body") or "").strip()
    cta_label_raw = str(fields.get("cta_label") or "").strip()[:80]
    cta_url = _safe_url(fields.get("cta_url"))
    sig_raw = str(fields.get("signature_name") or "").strip()[:120]
    footer_raw = str(fields.get("footer_text") or "").strip()[:300]

    subject = _apply_sample(subject_raw, sample_mode)
    heading = _apply_sample(heading_raw, sample_mode)
    body = _apply_sample(body_raw, sample_mode)
    sig = _apply_sample(sig_raw, sample_mode)
    footer = _apply_sample(footer_raw, sample_mode)

    # Escape all user-provided text safely (leaves {{tokens}} untouched visually)
    esc_brand = html.escape(brand_name)
    esc_heading = html.escape(heading)
    esc_sig = html.escape(sig)
    esc_footer = html.escape(footer)
    esc_cta_label = html.escape(cta_label_raw)

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    body_html_parts = []
    for p in paragraphs:
        esc_p = html.escape(p).replace("\n", "<br>")
        body_html_parts.append(
            f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.6;color:{text_col};">{esc_p}</p>'
        )
    body_html = "\n".join(body_html_parts)

    header_inner = (
        f'<img src="{html.escape(logo_url, quote=True)}" alt="{esc_brand}" '
        f'style="max-height:42px;max-width:180px;display:block;border:0;margin:0 auto;" />'
        if logo_url
        else f'<span style="font-size:18px;font-weight:700;color:#ffffff;letter-spacing:-0.2px;">{esc_brand}</span>'
    )
    if website_url:
        header_inner = f'<a href="{html.escape(website_url, quote=True)}" target="_blank" style="text-decoration:none;color:#ffffff;">{header_inner}</a>'

    heading_block = (
        f'<h1 style="margin:0 0 16px 0;font-size:24px;line-height:1.3;font-weight:700;color:{primary};">{esc_heading}</h1>'
        if heading
        else ""
    )
    cta_block = (
        f'<div style="margin:22px 0 6px 0;">'
        f'<a href="{html.escape(cta_url, quote=True)}" target="_blank" '
        f'style="display:inline-block;padding:12px 24px;background-color:{accent};color:#ffffff;'
        f'font-size:14px;font-weight:700;text-decoration:none;border-radius:8px;">{esc_cta_label}</a></div>'
        if cta_label_raw and cta_url
        else ""
    )
    sig_block = (
        f'<p style="margin:18px 0 0 0;font-size:14px;line-height:1.5;color:{text_col};font-weight:600;">{esc_sig}</p>'
        if sig
        else ""
    )
    website_footer = (
        f' &middot; <a href="{html.escape(website_url, quote=True)}" target="_blank" style="color:{primary};text-decoration:underline;">{html.escape(website_url)}</a>'
        if website_url
        else ""
    )

    doc_html = (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{html.escape(subject)}</title></head>'
        f'<body style="margin:0;padding:0;background-color:{bg};font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Arial,sans-serif;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color:{bg};padding:24px 12px;">'
        f'<tr><td align="center">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:600px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">'
        f'<tr><td style="background-color:{primary};padding:22px 24px;text-align:center;">{header_inner}</td></tr>'
        f'<tr><td style="height:4px;background-color:{accent};font-size:0;line-height:0;">&nbsp;</td></tr>'
        f'<tr><td style="padding:28px 28px 24px 28px;">{heading_block}{body_html}{cta_block}{sig_block}</td></tr>'
        f'<tr><td style="padding:16px 28px;background-color:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;text-align:center;">'
        f'{esc_footer}{website_footer}</td></tr>'
        f'</table></td></tr></table></body></html>'
    )

    plain_lines = [p for p in [heading, body] if p]
    if cta_label_raw and cta_url:
        plain_lines.append(f"{cta_label_raw}: {cta_url}")
    if sig:
        plain_lines.append(f"— {sig}")
    if website_url:
        plain_lines.append(website_url)

    return {
        "subject": subject,
        "html": doc_html,
        "plain_text": "\n\n".join(plain_lines),
    }
