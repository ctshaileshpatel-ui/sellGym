"""Deterministic, 100% editable Email Template Engine with 6 DISTINCT layouts.

Layouts (genuinely different HTML structures, NOT the same box recolored):
- ``banner_hero``      Full-bleed gradient hero header with oversized title & pill badge
- ``split_card``       Editorial card with bold left accent bar & highlighted callout box
- ``festive_ornament`` Celebratory double-bordered frame with top decorative ribbon & warm tint
- ``invoice_receipt``  Structured dark-bar invoice card with Amount / Due Date summary box
- ``executive_letter`` Clean personal letter with subtle top rule, logo left & generous whitespace
- ``minimal_reply``    Plain-feel ultra-high-reply note with tiny logo footer & zero boxy bloat

Includes 5 professional animated branded templates, 3 payment follow-up templates,
5 regional festival templates, 2 milestone templates, 3 renewal templates, and
2 blank/scratch custom layouts.
"""
from __future__ import annotations

import html
import re
from typing import Any, Optional

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

LAYOUT_OPTIONS: list[dict[str, str]] = [
    {"key": "banner_hero", "label": "Gradient Banner Hero"},
    {"key": "split_card", "label": "Editorial Callout Card"},
    {"key": "festive_ornament", "label": "Festive Framed Card"},
    {"key": "invoice_receipt", "label": "Invoice Summary Card"},
    {"key": "executive_letter", "label": "Executive Letter"},
    {"key": "minimal_reply", "label": "Minimal High-Reply"},
]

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
    # ── 5 Distinct Animated Branded Templates ───────────────────────────────
    {
        "key": "anim_gradient_hero",
        "category": "Animated",
        "animated": True,
        "layout_style": "banner_hero",
        "animation_style": "shimmer_hero",
        "title": "Gradient Launch Hero",
        "defaults": {
            "layout_style": "banner_hero",
            "brand_name": "Your Brand",
            "badge_text": "JUST LAUNCHED",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#EEF2F7",
            "text_color": "#1E293B",
            "content_padding": 30,
            "animation_style": "shimmer_hero",
            "show_unsubscribe": True,
            "subject": "Something new from {{company}} — made for {{name}}",
            "heading": "Ready for what's next?",
            "body": "Hi {{name}},\n\nWe're excited to share a fresh update tailored for {{company}}. Designed to save you time and keep every detail organized in one place.\n\nTake a quick look and hit reply with your thoughts.",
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
        "layout_style": "split_card",
        "animation_style": "pulse_accent",
        "title": "Editorial Spotlight",
        "defaults": {
            "layout_style": "split_card",
            "brand_name": "Your Brand",
            "badge_text": "SPOTLIGHT",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "primary_color": "#1E1B4B",
            "accent_color": "#6366F1",
            "bg_color": "#F5F3FF",
            "text_color": "#1E293B",
            "content_padding": 28,
            "animation_style": "pulse_accent",
            "show_unsubscribe": True,
            "subject": "Quick idea for {{company}}, {{name}}",
            "heading": "Built to match your brand",
            "body": "Hi {{name}},\n\nWe put together a clean editorial spotlight for {{company}}.\n\nDrag and drop your logo and banner image right in the studio — zero coding or URLs needed.",
            "callout_text": "Tip: Personalized visual emails earn higher attention without looking like generic blasts.",
            "cta_label": "See How It Works",
            "cta_url": "https://yourbrand.com",
            "signature_name": "Your Name",
            "footer_text": "Sent with care by our team.",
        },
    },
    {
        "key": "anim_festive_sparkle",
        "category": "Animated",
        "animated": True,
        "layout_style": "festive_ornament",
        "animation_style": "festive_glow",
        "title": "Festive Glow Frame",
        "defaults": {
            "layout_style": "festive_ornament",
            "brand_name": "Your Brand",
            "badge_text": "SEASON'S WISHES",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "primary_color": "#78350F",
            "accent_color": "#F59E0B",
            "bg_color": "#FFFBEB",
            "text_color": "#1E293B",
            "content_padding": 30,
            "animation_style": "festive_glow",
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
        "layout_style": "invoice_receipt",
        "animation_style": "status_badge",
        "title": "Invoice Spotlight Card",
        "defaults": {
            "layout_style": "invoice_receipt",
            "brand_name": "Your Brand",
            "badge_text": "PAYMENT DUE",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "primary_color": "#0F172A",
            "accent_color": "#059669",
            "bg_color": "#F1F5F9",
            "text_color": "#1E293B",
            "content_padding": 28,
            "animation_style": "status_badge",
            "show_unsubscribe": True,
            "subject": "Invoice {{invoice_no}} ({{amount}}) due {{due_date}}",
            "heading": "Friendly Payment Summary",
            "body": "Hi {{name}},\n\nHere's a quick summary for invoice {{invoice_no}} for {{company}}. If you've already sent payment, thank you — just reply with your reference so we update records.",
            "cta_label": "View & Pay Invoice",
            "cta_url": "https://yourbrand.com/pay",
            "signature_name": "Billing Team",
            "footer_text": "Questions about this invoice? Reply directly to this email.",
        },
    },
    {
        "key": "anim_executive_letter",
        "category": "Animated",
        "animated": True,
        "layout_style": "executive_letter",
        "animation_style": "slide_bar",
        "title": "Executive Personal Note",
        "defaults": {
            "layout_style": "executive_letter",
            "brand_name": "Your Brand",
            "badge_text": "PERSONAL NOTE",
            "logo_url": "",
            "hero_image_url": "",
            "website_url": "https://yourbrand.com",
            "primary_color": "#111827",
            "accent_color": "#84CC16",
            "bg_color": "#F8FAFC",
            "text_color": "#1F2937",
            "content_padding": 34,
            "animation_style": "slide_bar",
            "show_unsubscribe": True,
            "subject": "Quick check-in with {{company}}, {{name}}",
            "heading": "A short note from our team",
            "body": "Hi {{name}},\n\nI wanted to personally check in and see how things are going at {{company}}.\n\nIf there's anything upcoming we can help plan or support, just hit reply — I read every message.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Founder, Your Brand",
            "footer_text": "Direct note from our leadership team.",
        },
    },
    # ── 3 Payment Follow-Up Templates (Distinct Invoice Layout) ─────────────
    {
        "key": "payment_due_reminder",
        "category": "Payments",
        "animated": False,
        "layout_style": "invoice_receipt",
        "title": "Payment Due Reminder",
        "defaults": {
            "layout_style": "invoice_receipt",
            "brand_name": "Your Company",
            "badge_text": "UPCOMING DUE",
            "primary_color": "#062056",
            "accent_color": "#0EA5E9",
            "bg_color": "#F1F5F9",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Reminder: Invoice {{invoice_no}} due {{due_date}}",
            "heading": "Payment Due Soon",
            "body": "Hi {{name}},\n\nJust a polite reminder that invoice {{invoice_no}} for {{company}} is coming due on {{due_date}}. Reply if you need another copy.",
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
        "layout_style": "invoice_receipt",
        "title": "Overdue Invoice (7 Days)",
        "defaults": {
            "layout_style": "invoice_receipt",
            "brand_name": "Your Company",
            "badge_text": "PAST DUE",
            "primary_color": "#78350F",
            "accent_color": "#D97706",
            "bg_color": "#FFFBEB",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Follow-up: Invoice {{invoice_no}} past due ({{amount}})",
            "heading": "Quick Invoice Check-In",
            "body": "Hi {{name}},\n\nOur records show invoice {{invoice_no}} is still open for {{company}}. If already paid, reply with the reference and we'll mark it settled right away.",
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
        "layout_style": "minimal_reply",
        "title": "Friendly Final Follow-Up",
        "defaults": {
            "layout_style": "minimal_reply",
            "brand_name": "Your Company",
            "primary_color": "#0F172A",
            "accent_color": "#DC2626",
            "bg_color": "#FFFFFF",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Quick check on invoice {{invoice_no}}",
            "heading": "",
            "body": "Hi {{name}},\n\nFollowing up one last time on invoice {{invoice_no}} ({{amount}}, due {{due_date}}).\n\nCould you reply with an expected payment date or let me know if anything needs clarification?",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Accounts Team",
            "footer_text": "Reply directly to resolve this quickly.",
        },
    },
    # ── 5 Distinct Festival Templates (Festive Ornate / Unique Palettes) ────
    {
        "key": "diwali",
        "category": "Festivals",
        "animated": True,
        "layout_style": "festive_ornament",
        "animation_style": "festive_glow",
        "title": "Diwali Greeting (India)",
        "defaults": {
            "layout_style": "festive_ornament",
            "brand_name": "Your Company",
            "badge_text": "🪔 FESTIVAL OF LIGHTS",
            "primary_color": "#7C2D12",
            "accent_color": "#D97706",
            "bg_color": "#FFFBEB",
            "text_color": "#1E293B",
            "animation_style": "festive_glow",
            "show_unsubscribe": True,
            "subject": "Warm Diwali wishes to you & your team, {{name}}",
            "heading": "Happy Diwali!",
            "body": "Hi {{name}},\n\nWishing you, your family, and everyone at {{company}} a joyful, bright, and prosperous Diwali.\n\nThank you for trusting us this year. We look forward to building together in the year ahead.",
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
        "layout_style": "festive_ornament",
        "animation_style": "festive_glow",
        "title": "Merry Christmas (Global)",
        "defaults": {
            "layout_style": "festive_ornament",
            "brand_name": "Your Company",
            "badge_text": "🎄 SEASON'S GREETINGS",
            "primary_color": "#14532D",
            "accent_color": "#B91C1C",
            "bg_color": "#F0FDF4",
            "text_color": "#1E293B",
            "animation_style": "festive_glow",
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
        "animated": True,
        "layout_style": "banner_hero",
        "animation_style": "shimmer_hero",
        "title": "New Year Launch (Global)",
        "defaults": {
            "layout_style": "banner_hero",
            "brand_name": "Your Company",
            "badge_text": "✨ HELLO 2027",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#EEF2FF",
            "text_color": "#1E293B",
            "animation_style": "shimmer_hero",
            "show_unsubscribe": True,
            "subject": "Wishing you a brilliant New Year, {{name}}",
            "heading": "Happy New Year!",
            "body": "Hi {{name}},\n\nHere's to a healthy, peaceful, and successful year ahead for you and everyone at {{company}}.\n\nWhenever you're ready to plan your next milestone, just reply to this email.",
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
        "layout_style": "split_card",
        "title": "Holi Greeting (India)",
        "defaults": {
            "layout_style": "split_card",
            "brand_name": "Your Company",
            "badge_text": "🎨 FESTIVAL OF COLORS",
            "primary_color": "#6D28D9",
            "accent_color": "#EC4899",
            "bg_color": "#FDF2F8",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Happy Holi, {{name}}!",
            "heading": "Happy Holi!",
            "body": "Hi {{name}},\n\nWishing you and everyone at {{company}} a colorful, happy, and joyful Holi!\n\nThank you for your continued trust and partnership.",
            "callout_text": "May this season bring fresh energy, bright ideas, and great wins to your team.",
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
        "layout_style": "festive_ornament",
        "title": "Eid Mubarak (MENA)",
        "defaults": {
            "layout_style": "festive_ornament",
            "brand_name": "Your Company",
            "badge_text": "🌙 EID MUBARAK",
            "primary_color": "#065F46",
            "accent_color": "#D97706",
            "bg_color": "#ECFDF5",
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
    # ── Milestones, Renewals & Blank Scratch ────────────────────────────────
    {
        "key": "birthday",
        "category": "Milestones",
        "animated": False,
        "layout_style": "festive_ornament",
        "title": "Birthday Wishes",
        "defaults": {
            "layout_style": "festive_ornament",
            "brand_name": "Your Company",
            "badge_text": "🎉 HAPPY BIRTHDAY",
            "primary_color": "#1E3A8A",
            "accent_color": "#F59E0B",
            "bg_color": "#EFF6FF",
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
        "layout_style": "executive_letter",
        "title": "Anniversary Wishes",
        "defaults": {
            "layout_style": "executive_letter",
            "brand_name": "Your Company",
            "badge_text": "MILESTONE",
            "primary_color": "#312E81",
            "accent_color": "#6366F1",
            "bg_color": "#F5F3FF",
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
        "layout_style": "invoice_receipt",
        "title": "Renewal Reminder (30d)",
        "defaults": {
            "layout_style": "invoice_receipt",
            "brand_name": "Your Company",
            "badge_text": "RENEWAL IN 30 DAYS",
            "primary_color": "#062056",
            "accent_color": "#10B981",
            "bg_color": "#F1F5F9",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Heads up: {{company}} renewal on {{renewal_date}}",
            "heading": "Renewal Coming Up",
            "body": "Hi {{name}},\n\nFriendly reminder that your renewal for {{company}} is scheduled for {{renewal_date}}. Reply anytime if you'd like to update your plan.",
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
        "layout_style": "split_card",
        "title": "Renewal Reminder (15d)",
        "defaults": {
            "layout_style": "split_card",
            "brand_name": "Your Company",
            "badge_text": "2 WEEKS LEFT",
            "primary_color": "#062056",
            "accent_color": "#F59E0B",
            "bg_color": "#F8FAFC",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Reminder: {{company}} renewal due {{renewal_date}}",
            "heading": "2 Weeks Until Renewal",
            "body": "Hi {{name}},\n\nChecking in ahead of your {{renewal_date}} renewal date for {{company}}. Let us know if everything looks good to continue.",
            "callout_text": "Renewal Date: {{renewal_date}} — reply 'Confirmed' to keep everything uninterrupted.",
            "cta_label": "",
            "cta_url": "",
            "signature_name": "Your Team",
            "footer_text": "Here to make renewal effortless.",
        },
    },
    {
        "key": "renewal_7d",
        "category": "Renewals",
        "animated": False,
        "layout_style": "minimal_reply",
        "title": "Renewal Check-In (7d)",
        "defaults": {
            "layout_style": "minimal_reply",
            "brand_name": "Your Company",
            "primary_color": "#062056",
            "accent_color": "#DC2626",
            "bg_color": "#FFFFFF",
            "text_color": "#1E293B",
            "show_unsubscribe": True,
            "subject": "Quick confirmation: {{company}} renewal",
            "heading": "",
            "body": "Hi {{name}},\n\nYour renewal for {{company}} comes up in 7 days ({{renewal_date}}).\n\nJust reply to confirm so we keep everything running smoothly.",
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
        "@keyframes sgGlow{0%,100%{box-shadow:0 0 0 0 rgba(245,158,11,0.14)}50%{box-shadow:0 0 26px 2px rgba(245,158,11,0.34)}}"
        f".sg-hero-anim{{background:linear-gradient(120deg,{primary},{accent},{primary});background-size:200% 200%;animation:sgShimmer 6s ease infinite;}}"
        ".sg-cta-anim{animation:sgPulse 2.8s ease-in-out infinite;}"
        ".sg-glow-anim{animation:sgGlow 3.2s ease-in-out infinite;}"
        "@media only screen and (max-width:600px){.sg-pad{padding:20px!important}.sg-h1{font-size:22px!important}}"
        "</style>"
    )


def render_crm_template(fields: dict[str, Any], *, sample_mode: bool = False) -> dict[str, str]:
    """Render one of 6 genuinely distinct responsive HTML email layouts."""
    layout = str(fields.get("layout_style") or "banner_hero").strip()
    brand_name = str(fields.get("brand_name") or "Your Company").strip()[:120]
    badge_raw = _apply_sample(str(fields.get("badge_text") or "").strip()[:48], sample_mode)
    callout_raw = _apply_sample(str(fields.get("callout_text") or "").strip()[:320], sample_mode)
    logo_url = _safe_url(fields.get("logo_url"))
    hero_image_url = _safe_url(fields.get("hero_image_url"))
    website_url = _safe_url(fields.get("website_url"))
    linkedin_url = _safe_url(fields.get("linkedin_url"))
    instagram_url = _safe_url(fields.get("instagram_url"))
    twitter_url = _safe_url(fields.get("twitter_url"))

    primary = _safe_color(fields.get("primary_color"), "#062056")
    accent = _safe_color(fields.get("accent_color"), "#10B981")
    bg = _safe_color(fields.get("bg_color"), "#F1F5F9")
    text_col = _safe_color(fields.get("text_color"), "#1E293B")
    animation_style = str(fields.get("animation_style") or "").strip()
    show_unsub = bool(fields.get("show_unsubscribe", True))

    try:
        pad = max(14, min(48, int(fields.get("content_padding", 28) or 28)))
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
    esc_badge = html.escape(badge_raw)
    esc_heading = html.escape(heading)
    esc_sig = html.escape(sig)
    esc_footer = html.escape(footer)
    esc_cta_label = html.escape(cta_label_raw)
    esc_callout = html.escape(callout_raw)

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    body_html = "\n".join(
        f'<p style="margin:0 0 14px 0;font-size:15px;line-height:1.65;color:{text_col};">'
        f'{html.escape(p).replace(chr(10), "<br>")}</p>'
        for p in paragraphs
    )

    logo_img_dark_bg = (
        f'<img src="{html.escape(logo_url, quote=True)}" alt="{esc_brand}" style="max-height:38px;max-width:170px;display:block;border:0;margin:0 auto;" />'
        if logo_url
        else f'<span style="font-size:18px;font-weight:800;color:#ffffff;letter-spacing:-0.3px;">{esc_brand}</span>'
    )
    logo_img_light_bg = (
        f'<img src="{html.escape(logo_url, quote=True)}" alt="{esc_brand}" style="max-height:34px;max-width:160px;display:block;border:0;" />'
        if logo_url
        else f'<span style="font-size:17px;font-weight:800;color:{primary};letter-spacing:-0.2px;">{esc_brand}</span>'
    )
    hero_img_row = (
        f'<tr><td style="padding:0;"><img src="{html.escape(hero_image_url, quote=True)}" alt="{esc_heading or esc_brand}" style="width:100%;max-width:600px;height:auto;display:block;border:0;" /></td></tr>'
        if hero_image_url
        else ""
    )

    cta_cls = "sg-cta-anim" if animation_style in ("shimmer_hero", "pulse_accent", "status_badge") else ""
    cta_block = (
        f'<div style="margin:22px 0 6px 0;">'
        f'<a class="{cta_cls}" href="{html.escape(cta_url, quote=True)}" target="_blank" '
        f'style="display:inline-block;padding:13px 28px;background-color:{accent};color:#ffffff;'
        f'font-size:14px;font-weight:700;text-decoration:none;border-radius:10px;">{esc_cta_label}</a></div>'
        if cta_label_raw and cta_url
        else ""
    )
    sig_block = (
        f'<p style="margin:18px 0 0 0;font-size:14px;line-height:1.5;color:{text_col};font-weight:700;">{esc_sig}</p>'
        if sig
        else ""
    )

    socials = [("Website", website_url), ("LinkedIn", linkedin_url), ("Instagram", instagram_url), ("X", twitter_url)]
    social_links_html = " &middot; ".join(
        f'<a href="{html.escape(url, quote=True)}" target="_blank" style="color:{primary};text-decoration:none;font-weight:600;">{lbl}</a>'
        for lbl, url in socials if url
    )
    social_row = f'<div style="margin-bottom:8px;font-size:12px;">{social_links_html}</div>' if social_links_html else ""
    unsub_target = DEFAULT_SAMPLE_DATA["unsubscribe_link"] if sample_mode else "{{unsubscribe_link}}"
    unsub_html = (
        f'<div style="margin-top:8px;font-size:11px;color:#64748b;">'
        f'Don&#39;t want these emails? <a href="{html.escape(unsub_target, quote=True)}" style="color:#475569;text-decoration:underline;">Unsubscribe</a></div>'
        if show_unsub else ""
    )
    footer_td = f'<tr><td style="padding:16px {pad}px;background-color:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;text-align:center;">{social_row}{esc_footer}{unsub_html}</td></tr>'

    # ── 6 Genuinely Distinct Layouts ────────────────────────────────────────
    if layout == "festive_ornament":
        badge_pill = f'<div style="display:inline-block;padding:5px 14px;border-radius:999px;background-color:{accent};color:#ffffff;font-size:11px;font-weight:800;letter-spacing:0.8px;margin-bottom:14px;">{esc_badge}</div>' if esc_badge else ""
        card_html = (
            f'<table class="sg-glow-anim" role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:580px;background-color:#ffffff;border:2px solid {accent};border-radius:18px;overflow:hidden;">'
            f'<tr><td style="padding:8px;background-color:#ffffff;">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="border:1px dashed {accent};border-radius:12px;">'
            f'{hero_img_row}'
            f'<tr><td class="sg-pad" style="padding:{pad}px;text-align:center;">'
            f'<div style="margin-bottom:16px;">{logo_img_light_bg}</div>'
            f'{badge_pill}'
            + (f'<h1 class="sg-h1" style="margin:0 0 14px 0;font-size:30px;line-height:1.2;font-weight:800;color:{primary};">{esc_heading}</h1>' if esc_heading else "")
            + f'<div style="width:64px;height:3px;background-color:{accent};margin:0 auto 20px auto;border-radius:2px;"></div>'
            f'<div style="text-align:center;">{body_html}{cta_block}{sig_block}</div>'
            f'</td></tr>{footer_td}</table></td></tr></table>'
        )
    elif layout == "invoice_receipt":
        amt_val = html.escape(_apply_sample("{{amount}}", sample_mode))
        inv_val = html.escape(_apply_sample("{{invoice_no}}", sample_mode))
        due_val = html.escape(_apply_sample("{{due_date}}", sample_mode))
        badge_pill = f'<span style="display:inline-block;padding:4px 10px;border-radius:999px;background-color:{accent};color:#ffffff;font-size:10px;font-weight:800;letter-spacing:0.6px;">{esc_badge}</span>' if esc_badge else ""
        card_html = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:600px;background-color:#ffffff;border:1px solid #cbd5e1;border-radius:14px;overflow:hidden;">'
            f'<tr><td style="background-color:{primary};padding:18px {pad}px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
            f'<td align="left" valign="middle">{logo_img_dark_bg.replace("margin:0 auto;", "")}</td>'
            f'<td align="right" valign="middle">{badge_pill}</td>'
            f'</tr></table></td></tr>{hero_img_row}'
            f'<tr><td class="sg-pad" style="padding:{pad}px;">'
            + (f'<h1 class="sg-h1" style="margin:0 0 12px 0;font-size:22px;font-weight:800;color:{primary};">{esc_heading}</h1>' if esc_heading else "")
            + f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;margin:14px 0 18px 0;"><tr>'
            f'<td style="padding:14px 16px;border-right:1px solid #e2e8f0;"><div style="font-size:10px;font-weight:700;text-transform:uppercase;color:#64748b;">Invoice</div><div style="font-size:14px;font-weight:800;color:{primary};margin-top:2px;">{inv_val}</div></td>'
            f'<td style="padding:14px 16px;border-right:1px solid #e2e8f0;"><div style="font-size:10px;font-weight:700;text-transform:uppercase;color:#64748b;">Amount</div><div style="font-size:16px;font-weight:800;color:{accent};margin-top:2px;">{amt_val}</div></td>'
            f'<td style="padding:14px 16px;"><div style="font-size:10px;font-weight:700;text-transform:uppercase;color:#64748b;">Due Date</div><div style="font-size:14px;font-weight:800;color:{primary};margin-top:2px;">{due_val}</div></td>'
            f'</tr></table>{body_html}{cta_block}{sig_block}</td></tr>{footer_td}</table>'
        )
    elif layout == "split_card":
        callout_box = (
            f'<div style="margin:18px 0;padding:14px 16px;background-color:#f8fafc;border-left:4px solid {accent};border-radius:0 8px 8px 0;font-size:13px;line-height:1.55;color:{primary};font-weight:600;">{esc_callout}</div>'
            if esc_callout else ""
        )
        card_html = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:600px;background-color:#ffffff;border:1px solid #e2e8f0;border-left:6px solid {primary};border-radius:12px;overflow:hidden;">'
            f'{hero_img_row}'
            f'<tr><td class="sg-pad" style="padding:{pad}px;">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:18px;"><tr>'
            f'<td align="left" valign="middle">{logo_img_light_bg}</td>'
            + (f'<td align="right" valign="middle"><span style="font-size:10px;font-weight:800;letter-spacing:0.8px;color:{accent};text-transform:uppercase;">{esc_badge}</span></td>' if esc_badge else "")
            + f'</tr></table>'
            + (f'<h1 class="sg-h1" style="margin:0 0 14px 0;font-size:25px;line-height:1.25;font-weight:800;color:{primary};">{esc_heading}</h1>' if esc_heading else "")
            + f'{body_html}{callout_box}{cta_block}{sig_block}</td></tr>{footer_td}</table>'
        )
    elif layout == "executive_letter":
        card_html = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:580px;background-color:#ffffff;border-top:4px solid {accent};border-bottom:1px solid #e2e8f0;border-left:1px solid #e2e8f0;border-right:1px solid #e2e8f0;border-radius:6px;overflow:hidden;">'
            f'<tr><td style="padding:20px {pad}px 10px {pad}px;border-bottom:1px solid #f1f5f9;">{logo_img_light_bg}</td></tr>'
            f'{hero_img_row}'
            f'<tr><td class="sg-pad" style="padding:{pad}px;">'
            + (f'<h1 class="sg-h1" style="margin:0 0 16px 0;font-size:21px;font-weight:700;color:{primary};letter-spacing:-0.2px;">{esc_heading}</h1>' if esc_heading else "")
            + f'{body_html}{cta_block}{sig_block}</td></tr>{footer_td}</table>'
        )
    elif layout == "minimal_reply":
        card_html = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:580px;background-color:#ffffff;">'
            f'<tr><td class="sg-pad" style="padding:{pad}px 22px;">'
            + (f'<h1 style="margin:0 0 12px 0;font-size:19px;font-weight:700;color:{primary};">{esc_heading}</h1>' if esc_heading else "")
            + f'{body_html}{cta_block}{sig_block}'
            f'<div style="margin-top:26px;padding-top:14px;border-top:1px solid #e2e8f0;font-size:11px;color:#64748b;">'
            f'<strong style="color:{primary};">{esc_brand}</strong>'
            + (f' &middot; {esc_footer}' if esc_footer else "")
            + (f' &middot; <a href="{html.escape(unsub_target, quote=True)}" style="color:#64748b;text-decoration:underline;">Unsubscribe</a>' if show_unsub else "")
            + f'</div></td></tr></table>'
        )
    else:
        # banner_hero (full-bleed gradient hero banner)
        badge_pill = f'<div style="display:inline-block;padding:4px 12px;border-radius:999px;background-color:rgba(255,255,255,0.18);color:#ffffff;font-size:10px;font-weight:800;letter-spacing:1px;margin-bottom:12px;">{esc_badge}</div>' if esc_badge else ""
        card_html = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="max-width:600px;background-color:#ffffff;border-radius:16px;overflow:hidden;border:1px solid #e2e8f0;">'
            f'<tr><td class="sg-hero-anim" style="background:linear-gradient(120deg,{primary},{accent});padding:34px {pad}px;text-align:center;">'
            f'<div style="margin-bottom:14px;">{logo_img_dark_bg}</div>'
            f'{badge_pill}'
            + (f'<h1 class="sg-h1" style="margin:0;font-size:28px;line-height:1.2;font-weight:800;color:#ffffff;">{esc_heading}</h1>' if esc_heading else "")
            + f'</td></tr>{hero_img_row}'
            f'<tr><td class="sg-pad" style="padding:{pad}px;">{body_html}{cta_block}{sig_block}</td></tr>{footer_td}</table>'
        )

    anim_style_tag = _animation_css(animation_style, primary, accent)
    doc_html = (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{html.escape(subject)}</title>{anim_style_tag}</head>'
        f'<body style="margin:0;padding:0;background-color:{bg};font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,Arial,sans-serif;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color:{bg};padding:24px 12px;">'
        f'<tr><td align="center">{card_html}</td></tr></table></body></html>'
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

    return {"subject": subject, "html": doc_html, "plain_text": "\n\n".join(plain_lines)}
