"""Deterministic, 100% editable Branded, Animated, Payment & Festival Email Template Engine.

Zero AI slop, zero permanently locked text, email-client-safe table HTML with
pure-CSS animation accents (graceful static fallback in Outlook/older clients),
strict HTML escaping & URL validation, visible opt-out footer support, and
preserved ``{{merge_tags}}``.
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
    "amount": "$1,250",
    "invoice_no": "INV-2027-042",
    "pending_items": "- Signed agreement\n- Brand logo\n- Billing details",
    "pending_count": "3",
    "checklist_title": "Project Kickoff",
    "unsubscribe_link": "https://app.sellgym.in/u/preview-optout",
}

TEMPLATE_CATALOG: list[dict[str, Any]] = [
    # ── 5 Professional Animated Branded Templates ───────────────────────────
    {
        "key": "anim_gradient_hero",
        "category": "Animated",
        "animated": True,
        "animation_style": "shimmer_hero",
        "title": "Animated Gradient Launch",
        "defaults": {
            "brand_name": "Your Brand",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "linkedin_url": "",
            "instagram_url": "",
            "twitter_url": "",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#F1F5F9",
            "text_color": "#1E293B",
            "content_padding": 28,
            "show_unsubscribe": True,
            "subject": "Something new from {{company}} — made for {{name}}",
            "heading": "Ready for what's next?",
            "body": "Hi {{name}},\n\nWe're excited to share a fresh update tailored for {{company}}. Designed to save you time and keep every detail organized in one place.\n\nTake a quick look and let us know what you think.",
            "cta_label": "Explore Now",
            "cta_url": "https://yourbrand.com",
            "signature_name": "The Team",
            "footer_text": "You're receiving this update because you're connected with our team.",
        },
    },
    {
        "key": "anim_product_card",
        "category": "Animated",
        "animated": True,
        "animation_style": "pulse_accent",
        "title": "Brand Spotlight Card",
        "defaults": {
            "brand_name": "Your Brand",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "linkedin_url": "",
            "instagram_url": "",
            "twitter_url": "",
            "primary_color": "#1E1B4B",
            "accent_color": "#6366F1",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "content_padding": 28,
            "show_unsubscribe": True,
            "subject": "Quick idea for {{company}}, {{name}}",
            "heading": "Built to fit your brand",
            "body": "Hi {{name}},\n\nWe put together a clean, branded spotlight for {{company}}.\n\nSwap in your logo, hero image, colors, and call-to-action link directly inside our studio — zero design tools required.",
            "cta_label": "View Details",
            "cta_url": "https://yourbrand.com",
            "signature_name": "Your Name",
            "footer_text": "Sent with care by our team.",
        },
    },
    {
        "key": "anim_festive_sparkle",
        "category": "Animated",
        "animated": True,
        "animation_style": "festive_glow",
        "title": "Festive Glow Greeting",
        "defaults": {
            "brand_name": "Your Brand",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "linkedin_url": "",
            "instagram_url": "",
            "twitter_url": "",
            "primary_color": "#062056",
            "accent_color": "#F59E0B",
            "bg_color": "#FFFBEB",
            "text_color": "#1E293B",
            "content_padding": 28,
            "show_unsubscribe": True,
            "subject": "Warm seasonal wishes to you & {{company}}, {{name}}",
            "heading": "Celebrating together!",
            "body": "Hi {{name}},\n\nWishing you and everyone at {{company}} a joyful, bright, and prosperous season ahead.\n\nThank you for trusting us — we're grateful to work with you.",
            "cta_label": "Say Hello",
            "cta_url": "https://yourbrand.com",
            "signature_name": "Warmly, Your Team",
            "footer_text": "Seasonal greetings to our valued clients.",
        },
    },
    {
        "key": "anim_payment_spotlight",
        "category": "Animated",
        "animated": True,
        "animation_style": "status_badge",
        "title": "Invoice & Payment Spotlight",
        "defaults": {
            "brand_name": "Your Brand",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "linkedin_url": "",
            "instagram_url": "",
            "twitter_url": "",
            "primary_color": "#0F172A",
            "accent_color": "#059669",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "content_padding": 28,
            "show_unsubscribe": True,
            "subject": "Invoice {{invoice_no}} ({{amount}}) due {{due_date}}",
            "heading": "Friendly Payment Reminder",
            "body": "Hi {{name}},\n\nThis is a quick reminder for invoice {{invoice_no}} for {{company}}.\n\nAmount due: {{amount}}\nDue date: {{due_date}}\n\nIf you've already sent payment, thank you — please disregard this message or reply with your reference.",
            "cta_label": "View Invoice",
            "cta_url": "https://yourbrand.com/pay",
            "signature_name": "Billing Team",
            "footer_text": "Questions about this invoice? Reply directly to this email.",
        },
    },
    {
        "key": "anim_executive_letter",
        "category": "Animated",
        "animated": True,
        "animation_style": "slide_bar",
        "title": "Minimal Executive Note",
        "defaults": {
            "brand_name": "Your Brand",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "linkedin_url": "",
            "instagram_url": "",
            "twitter_url": "",
            "primary_color": "#111827",
            "accent_color": "#84CC16",
            "bg_color": "#FFFFFF",
            "text_color": "#1F2937",
            "content_padding": 30,
            "show_unsubscribe": True,
            "subject": "Checking in with {{company}}, {{name}}",
            "heading": "A quick note from our team",
            "body": "Hi {{name}},\n\nI wanted to personally check in and see how things are going at {{company}}.\n\nIf there's anything upcoming we can help plan or support, just hit reply — I read every message.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Founder, Your Brand",
            "footer_text": "Direct note from our leadership team.",
        },
    },
    # ── 3 Payment Follow-Up Templates ───────────────────────────────────────
    {
        "key": "payment_due_reminder",
        "category": "Payments",
        "animated": False,
        "title": "Payment Due Reminder",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#0EA5E9",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Reminder: Invoice {{invoice_no}} due {{due_date}}",
            "heading": "Payment Due Soon",
            "body": "Hi {{name}},\n\nJust a polite reminder that invoice {{invoice_no}} ({{amount}}) for {{company}} is due on {{due_date}}.\n\nPlease let us know if you need another copy of the invoice or payment details.",
            "cta_label": "Pay Invoice",
            "cta_url": "",
            "signature_name": "Accounts Team",
            "footer_text": "Thank you for your business.",
        },
    },
    {
        "key": "payment_overdue_7d",
        "category": "Payments",
        "animated": False,
        "title": "Overdue Invoice (7 Days)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#D97706",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Follow-up: Invoice {{invoice_no}} past due ({{amount}})",
            "heading": "Quick Invoice Check-In",
            "body": "Hi {{name}},\n\nOur records show invoice {{invoice_no}} for {{amount}} (due {{due_date}}) is still open for {{company}}.\n\nIf payment has already been processed, please reply with the transaction reference so we can update our records right away.",
            "cta_label": "Complete Payment",
            "cta_url": "",
            "signature_name": "Accounts Team",
            "footer_text": "We appreciate your prompt attention.",
        },
    },
    {
        "key": "payment_final_reminder",
        "category": "Payments",
        "animated": False,
        "title": "Friendly Final Payment Follow-Up",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#0F172A",
            "accent_color": "#DC2626",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Final reminder: Invoice {{invoice_no}} — {{company}}",
            "heading": "Please Confirm Payment Status",
            "body": "Hi {{name}},\n\nWe're following up one final time regarding invoice {{invoice_no}} ({{amount}}, due {{due_date}}).\n\nCould you share an expected payment date or let us know if anything needs clarification on the invoice?",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Accounts Team",
            "footer_text": "Reply directly to resolve this quickly.",
        },
    },
    # ── Country-Wise Festival & Stay-in-Touch Templates ─────────────────────
    {
        "key": "diwali",
        "category": "Festivals",
        "animated": True,
        "animation_style": "festive_glow",
        "title": "Diwali Greeting (India)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#D97706",
            "bg_color": "#FFFBEB",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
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
        "animated": True,
        "animation_style": "festive_glow",
        "title": "Merry Christmas (Global)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#14532D",
            "accent_color": "#B91C1C",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Warm Christmas wishes, {{name}}",
            "heading": "Merry Christmas!",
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
        "animated": False,
        "title": "New Year Wishes (Global)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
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
        "animated": False,
        "title": "Holi Greeting (India)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#6D28D9",
            "accent_color": "#EC4899",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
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
        "animated": False,
        "title": "Eid Mubarak (MENA / Global)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#065F46",
            "accent_color": "#D97706",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Eid Mubarak, {{name}}",
            "heading": "Eid Mubarak",
            "body": "Hi {{name}},\n\nWishing you, your loved ones, and everyone at {{company}} peace, joy, and blessings this Eid.\n\nThank you for working with us.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Warm wishes from our team.",
        },
    },
    # ── Milestones & Renewals ───────────────────────────────────────────────
    {
        "key": "birthday",
        "category": "Milestones",
        "animated": False,
        "title": "Birthday Wishes",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#F59E0B",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Happy Birthday, {{name}}!",
            "heading": "Wishing you a wonderful birthday!",
            "body": "Hi {{name}},\n\nJust wanted to send a quick note wishing you a happy birthday and a fantastic year ahead.\n\nNo pitch today — hope you get to enjoy the day!",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Warm wishes from everyone here.",
        },
    },
    {
        "key": "anniversary",
        "category": "Milestones",
        "animated": False,
        "title": "Anniversary Wishes",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#6366F1",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Happy Anniversary, {{name}}!",
            "heading": "Congratulations on another milestone",
            "body": "Hi {{name}},\n\nWishing you and {{company}} continued success and happiness on your anniversary!\n\nIt's a pleasure working together.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Thank you for being a valued client.",
        },
    },
    {
        "key": "renewal_30d",
        "category": "Renewals",
        "animated": False,
        "title": "Renewal Reminder (30 Days)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Heads up: {{company}} renewal on {{renewal_date}}",
            "heading": "Renewal Coming Up in 30 Days",
            "body": "Hi {{name}},\n\nFriendly reminder that your renewal for {{company}} is scheduled for {{renewal_date}}.\n\nIf you'd like to review terms or make any updates before then, just reply to this email.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Reply anytime with questions.",
        },
    },
    {
        "key": "renewal_15d",
        "category": "Renewals",
        "animated": False,
        "title": "Renewal Reminder (15 Days)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#F59E0B",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Reminder: {{company}} renewal due {{renewal_date}}",
            "heading": "2 Weeks Until Renewal",
            "body": "Hi {{name}},\n\nChecking in ahead of your {{renewal_date}} renewal date for {{company}}.\n\nLet us know if everything looks good to continue or if you'd like a quick call.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Here to help make renewal effortless.",
        },
    },
    {
        "key": "renewal_7d",
        "category": "Renewals",
        "animated": False,
        "title": "Renewal Reminder (7 Days)",
        "defaults": {
            "brand_name": "Your Company",
            "logo_url": "",
            "website_url": "",
            "primary_color": "#062056",
            "accent_color": "#DC2626",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Action needed: {{company}} renewal on {{renewal_date}}",
            "heading": "Final Week Before Renewal",
            "body": "Hi {{name}},\n\nYour renewal for {{company}} is due in 7 days ({{renewal_date}}).\n\nPlease reply to confirm so we keep everything running smoothly without interruption.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Thank you for your prompt reply.",
        },
    },
]


def _safe_color(val: Any, fallback: str) -> str:
    s = str(val or "").strip()
    return s if _HEX_COLOR_RE.fullmatch(s) else fallback


def _safe_url(val: Any) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if s.startswith("https://") or s.startswith("http://"):
        return s
    return ""


def _apply_sample(text: str, sample_mode: bool) -> str:
    if not sample_mode or not text:
        return text
    out = text
    for k, v in DEFAULT_SAMPLE_DATA.items():
        out = out.replace("{{" + k + "}}", v)
    return out


def get_catalog_template(key: str) -> Optional[dict[str, Any]]:
    k = (key or "").strip().lower()
    for t in TEMPLATE_CATALOG:
        if t["key"] == k:
            return t
    return None


def _animation_css(style: str, primary: str, accent: str) -> str:
    if not style:
        return ""
    return (
        "<style>"
        "@keyframes sgShimmer{0%{background-position:0% 50%}50%{background-position:100% 50%}100%{background-position:0% 50%}}"
        "@keyframes sgPulse{0%,100%{transform:scale(1)}50%{transform:scale(1.03)}}"
        "@keyframes sgGlow{0%,100%{box-shadow:0 0 0 0 rgba(245,158,11,0.15)}50%{box-shadow:0 0 22px 2px rgba(245,158,11,0.35)}}"
        f".sg-hero-anim{{background:linear-gradient(120deg,{primary},{accent},{primary});background-size:200% 200%;animation:sgShimmer 6s ease infinite;}}"
        ".sg-cta-anim{animation:sgPulse 2.8s ease-in-out infinite;}"
        ".sg-glow-anim{animation:sgGlow 3.2s ease-in-out infinite;}"
        "</style>"
    )


def render_crm_template(fields: dict[str, Any], *, sample_mode: bool = False) -> dict[str, str]:
    """Deterministically render email-safe table HTML + plain text from editable fields."""
    brand_name = str(fields.get("brand_name") or "Your Company").strip()[:120]
    logo_url = _safe_url(fields.get("logo_url"))
    hero_image_url = _safe_url(fields.get("hero_image_url"))
    website_url = _safe_url(fields.get("website_url"))
    linkedin_url = _safe_url(fields.get("linkedin_url"))
    instagram_url = _safe_url(fields.get("instagram_url"))
    twitter_url = _safe_url(fields.get("twitter_url"))

    primary = _safe_color(fields.get("primary_color"), "#062056")
    accent = _safe_color(fields.get("accent_color"), "#10B981")
    bg = _safe_color(fields.get("bg_color"), "#F8FAFC")
    text_col = _safe_color(fields.get("text_color"), "#1E293B")
    animation_style = str(fields.get("animation_style") or "").strip()
    show_unsub = bool(fields.get("show_unsubscribe", True))

    try:
        pad = max(12, min(48, int(fields.get("content_padding", 28) or 28)))
    except (TypeError, ValueError):
        pad = 28

    subject = _apply_sample(str(fields.get("subject") or "").strip(), sample_mode)
    heading = _apply_sample(str(fields.get("heading") or "").strip(), sample_mode)
    body = _apply_sample(str(fields.get("body") or "").strip(), sample_mode)
    cta_label_raw = str(fields.get("cta_label") or "").strip()[:80]
    cta_url = _safe_url(fields.get("cta_url"))
    sig = _apply_sample(str(fields.get("signature_name") or "").strip()[:120], sample_mode)
    footer = _apply_sample(str(fields.get("footer_text") or "").strip()[:300], sample_mode)

    esc_brand = html.escape(brand_name)
    esc_heading = html.escape(heading)
    esc_sig = html.escape(sig)
    esc_footer = html.escape(footer)
    esc_cta_label = html.escape(cta_label_raw)

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    body_html = "\n".join(
        f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.65;color:{text_col};">'
        f'{html.escape(p).replace(chr(10), "<br>")}</p>'
        for p in paragraphs
    )

    header_inner = (
        f'<img src="{html.escape(logo_url, quote=True)}" alt="{esc_brand}" '
        f'style="max-height:42px;max-width:180px;display:block;border:0;margin:0 auto;" />'
        if logo_url
        else f'<span style="font-size:18px;font-weight:700;color:#ffffff;letter-spacing:-0.2px;">{esc_brand}</span>'
    )
    if website_url:
        header_inner = (
            f'<a href="{html.escape(website_url, quote=True)}" target="_blank" '
            f'style="text-decoration:none;color:#ffffff;">{header_inner}</a>'
        )

    hero_img_block = (
        f'<tr><td style="padding:0;"><img src="{html.escape(hero_image_url, quote=True)}" '
        f'alt="{esc_heading or esc_brand}" style="width:100%;max-width:600px;height:auto;display:block;border:0;" /></td></tr>'
        if hero_image_url
        else ""
    )

    header_cls = "sg-hero-anim" if animation_style == "shimmer_hero" else ""
    card_cls = "sg-glow-anim" if animation_style == "festive_glow" else ""
    cta_cls = "sg-cta-anim" if animation_style in ("shimmer_hero", "pulse_accent", "status_badge") else ""

    heading_block = (
        f'<h1 style="margin:0 0 16px 0;font-size:24px;line-height:1.3;font-weight:700;color:{primary};">{esc_heading}</h1>'
        if heading
        else ""
    )
    cta_block = (
        f'<div style="margin:22px 0 8px 0;">'
        f'<a class="{cta_cls}" href="{html.escape(cta_url, quote=True)}" target="_blank" '
        f'style="display:inline-block;padding:12px 26px;background-color:{accent};color:#ffffff;'
        f'font-size:14px;font-weight:700;text-decoration:none;border-radius:10px;">{esc_cta_label}</a></div>'
        if cta_label_raw and cta_url
        else ""
    )
    sig_block = (
        f'<p style="margin:18px 0 0 0;font-size:14px;line-height:1.5;color:{text_col};font-weight:600;">{esc_sig}</p>'
        if sig
        else ""
    )

    socials = [
        ("Website", website_url),
        ("LinkedIn", linkedin_url),
        ("Instagram", instagram_url),
        ("X", twitter_url),
    ]
    social_links_html = " &middot; ".join(
        f'<a href="{html.escape(url, quote=True)}" target="_blank" style="color:{primary};text-decoration:none;font-weight:600;">{lbl}</a>'
        for lbl, url in socials
        if url
    )
    social_row = (
        f'<div style="margin-bottom:8px;font-size:12px;">{social_links_html}</div>'
        if social_links_html
        else ""
    )

    unsub_target = DEFAULT_SAMPLE_DATA["unsubscribe_link"] if sample_mode else "{{unsubscribe_link}}"
    unsub_html = (
        f'<div style="margin-top:8px;font-size:11px;color:#64748b;">'
        f'Don&#39;t want these emails? '
        f'<a href="{html.escape(unsub_target, quote=True)}" style="color:#475569;text-decoration:underline;">Unsubscribe</a>'
        f'</div>'
        if show_unsub
        else ""
    )

    anim_style_tag = _animation_css(animation_style, primary, accent)

    doc_html = (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{html.escape(subject)}</title>{anim_style_tag}</head>'
        f'<body style="margin:0;padding:0;background-color:{bg};font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Arial,sans-serif;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color:{bg};padding:24px 12px;">'
        f'<tr><td align="center">'
        f'<table class="{card_cls}" role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:600px;background-color:#ffffff;border-radius:14px;overflow:hidden;border:1px solid #e2e8f0;">'
        f'<tr><td class="{header_cls}" style="background-color:{primary};padding:22px 24px;text-align:center;">{header_inner}</td></tr>'
        f'<tr><td style="height:4px;background-color:{accent};font-size:0;line-height:0;">&nbsp;</td></tr>'
        f'{hero_img_block}'
        f'<tr><td style="padding:{pad}px;">{heading_block}{body_html}{cta_block}{sig_block}</td></tr>'
        f'<tr><td style="padding:16px {pad}px;background-color:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;text-align:center;">'
        f'{social_row}{esc_footer}{unsub_html}</td></tr>'
        f'</table></td></tr></table></body></html>'
    )

    plain_lines = [p for p in [heading, body] if p]
    if cta_label_raw and cta_url:
        plain_lines.append(f"{cta_label_raw}: {cta_url}")
    if sig:
        plain_lines.append(f"— {sig}")
    if website_url:
        plain_lines.append(website_url)
    if show_unsub:
        plain_lines.append(f"Unsubscribe: {unsub_target}")

    return {
        "subject": subject,
        "html": doc_html,
        "plain_text": "\n\n".join(plain_lines),
    }
