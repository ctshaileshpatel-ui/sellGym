"""Admin-Only Internal Animated Marketing Templates for sellGym outreach.

Strictly reserved for founder/super-admin outbound promotion of sellGym.
Never import or expose this module in customer-facing template catalogs.
"""
from __future__ import annotations

import html as _html
import re
from typing import Any

BRAND_NAVY = "#001B5E"
BRAND_LIME = "#7CFF00"
BRAND_BG = "#F4F7FA"
BRAND_CARD = "#FFFFFF"
BRAND_TEXT = "#0F172A"
BRAND_MUTED = "#475569"
BRAND_LOGO_URL = "https://www.sellgym.in/assets/brand/sellgym-logo.png"
DEFAULT_CTA_URL = "https://www.sellgym.in/"
FOUNDER_LINKEDIN_URL = "https://www.linkedin.com/in/shailesh-patel-3102bb277/"

SUPPORTED_MERGE_TAGS = ("{{name}}", "{{companyname}}")
DEFAULT_SAMPLE_VALUES = {
    "name": "Alex",
    "companyname": "Apex Digital",
}

_UNSAFE_HTML_RE = re.compile(
    r"(<script\b|</script>|javascript:|vbscript:|\bon[a-z]+\s*=)",
    re.IGNORECASE,
)
_BRACE_RE = re.compile(r"\{\{[^{}]*\}\}|\{[^{}]*\}")


def _esc(val: Any) -> str:
    return _html.escape(str(val or ""), quote=True)


def _apply_preview_vars(
    text: str,
    *,
    sample_mode: bool,
    sample_name: str,
    sample_company: str,
) -> str:
    raw = str(text or "")
    if not sample_mode:
        return raw
    s_name = (sample_name or DEFAULT_SAMPLE_VALUES["name"]).strip()
    s_company = (sample_company or DEFAULT_SAMPLE_VALUES["companyname"]).strip()
    return raw.replace("{{name}}", s_name).replace("{{companyname}}", s_company)


def _render_val(
    value: Any,
    *,
    sample_mode: bool,
    sample_name: str,
    sample_company: str,
) -> str:
    substituted = _apply_preview_vars(
        str(value or ""),
        sample_mode=sample_mode,
        sample_name=sample_name,
        sample_company=sample_company,
    )
    return _esc(substituted)


def _sanitize_cta_url(url: str | None) -> str:
    cleaned = (url or DEFAULT_CTA_URL).strip()
    if cleaned.lower().startswith(("https://", "http://")):
        return _esc(cleaned)
    return _esc(DEFAULT_CTA_URL)


ADMIN_MARKETING_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "cut-outbound-bill",
        "name": "Cut Your Outbound Bill",
        "audience": "Agencies & Founders",
        "purpose": "Flat workspace pricing comparison ($20.99 Solo / $49 Agency) vs per-seat bloat.",
        "badge_color": BRAND_LIME,
        "default_subject": "Quick question about {{companyname}}'s outbound stack",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Opening Paragraph", "type": "textarea"},
            {"key": "solo_title", "label": "Solo Tier Label", "type": "text"},
            {"key": "solo_price", "label": "Solo Price", "type": "text"},
            {"key": "solo_summary", "label": "Solo Details", "type": "text"},
            {"key": "agency_title", "label": "Agency Tier Label", "type": "text"},
            {"key": "agency_price", "label": "Agency Price", "type": "text"},
            {"key": "agency_summary", "label": "Agency Details", "type": "text"},
            {"key": "benefit_1_title", "label": "Benefit 1 Title", "type": "text"},
            {"key": "benefit_1_desc", "label": "Benefit 1 Description", "type": "text"},
            {"key": "benefit_2_title", "label": "Benefit 2 Title", "type": "text"},
            {"key": "benefit_2_desc", "label": "Benefit 2 Description", "type": "text"},
            {"key": "benefit_3_title", "label": "Benefit 3 Title", "type": "text"},
            {"key": "benefit_3_desc", "label": "Benefit 3 Description", "type": "text"},
            {"key": "closing", "label": "Closing Question", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "AUTOPILOT READY",
            "headline": "Scale outbound at {{companyname}} without per-seat software taxes",
            "greeting": "Hi {{name}},",
            "intro": (
                "Most outreach platforms charge steep per-inbox or per-seat markups the moment your team adds "
                "new domains. We built sellGym so agencies and founders keep simple flat USD pricing while running "
                "disciplined daily follow-ups."
            ),
            "solo_title": "sellGym Solo",
            "solo_price": "$20.99/month",
            "solo_summary": "5 connected inboxes · 7,500 emails/mo · 2,500 active contacts",
            "agency_title": "sellGym Agency",
            "agency_price": "$49/month",
            "agency_summary": "10 connected inboxes · 25,000 emails/mo · 10,000 active contacts",
            "benefit_1_title": "Gmail-Connected Sending",
            "benefit_1_desc": "Send directly from your connected Gmail OAuth, Microsoft 365, SMTP, or HTTP API inboxes.",
            "benefit_2_title": "Smart Sending Intervals",
            "benefit_2_desc": "Built-in daily caps, warm-up ramp, timezone windows, and randomized send intervals.",
            "benefit_3_title": "Unibox & Reply Auto-Stop",
            "benefit_3_desc": "Track prospect replies inside Unibox and cancel remaining sequence follow-ups automatically.",
            "closing": "Open to testing a 14-day trial on {{companyname}}'s outbound workflow — no card required?",
            "cta_label": "Start 14-Day Free Trial",
            "cta_url": DEFAULT_CTA_URL,
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "live-autopilot-proof",
        "name": "Live Autopilot Proof",
        "audience": "Founders, Agencies & Sales Teams",
        "purpose": "3-stage visual workflow: Gmail Connected -> Email Sent -> Reply Auto-Stopped.",
        "badge_color": BRAND_LIME,
        "default_subject": "I sent this to {{companyname}} using sellGym",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Opening Paragraph", "type": "textarea"},
            {"key": "step_1_title", "label": "Stage 1 Title", "type": "text"},
            {"key": "step_1_desc", "label": "Stage 1 Description", "type": "text"},
            {"key": "step_2_title", "label": "Stage 2 Title", "type": "text"},
            {"key": "step_2_desc", "label": "Stage 2 Description", "type": "text"},
            {"key": "step_3_title", "label": "Stage 3 Title", "type": "text"},
            {"key": "step_3_desc", "label": "Stage 3 Description", "type": "text"},
            {"key": "closing", "label": "Closing Note", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "LIVE AUTOPILOT WORKFLOW",
            "headline": "A quick look at how sellGym paces outreach for {{companyname}}",
            "greeting": "Hi {{name}},",
            "intro": (
                "Manual follow-ups break down when reminders are tracked in spreadsheets or keep sending after a "
                "prospect replies. Here is the exact 3-stage pipeline sellGym runs inside your workspace:"
            ),
            "step_1_title": "1. Gmail Connected",
            "step_1_desc": "Authorize Gmail OAuth sending (plus Microsoft 365, SMTP, or API relays) with daily caps configured.",
            "step_2_title": "2. Email Sent",
            "step_2_desc": "Sequences schedule inside your business hours with natural random intervals between messages.",
            "step_3_title": "3. Reply Detected — Campaign Auto-Stopped",
            "step_3_desc": "Incoming replies route into Unibox and cancel queued follow-ups automatically for that prospect.",
            "closing": "You stay in full control of your own mailboxes, message copy, and daily pacing from start to finish.",
            "cta_label": "See How sellGym Works",
            "cta_url": DEFAULT_CTA_URL,
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "reply-first-founder-note",
        "name": "Simple Founder Question (High Reply)",
        "audience": "Business Owners & Decision-Makers",
        "purpose": "Short, human-feeling plain note engineered to earn genuine replies with zero hype.",
        "badge_color": BRAND_LIME,
        "default_subject": "Quick question for {{companyname}}",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Short Message", "type": "textarea"},
            {"key": "closing", "label": "Reply Question", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "QUICK NOTE",
            "headline": "Still chasing follow-ups & client greetings manually?",
            "greeting": "Hi {{name}},",
            "intro": (
                "Quick question — how does {{companyname}} handle branded follow-ups, country-wise "
                "holiday greetings, and invoice reminders right now? Most teams tell us it's scattered "
                "across Gmail drafts and spreadsheets."
            ),
            "closing": (
                "If you'd like to see a 60-second look at how sellGym keeps contacts, animated brand "
                "templates, and polite follow-ups in one clean screen, just reply 'yes' — happy to share."
            ),
            "cta_label": "See How sellGym Works",
            "cta_url": "https://www.sellgym.in/solutions",
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "animated-brand-showcase",
        "name": "3-Pane Animated Brand Studio",
        "audience": "Marketing & Client Teams",
        "purpose": "High-CTR showcase of 5 animated templates + drag-and-drop logo/banner upload.",
        "badge_color": BRAND_LIME,
        "default_subject": "Branded emails for {{companyname}} in 60 seconds",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Opening Paragraph", "type": "textarea"},
            {"key": "closing", "label": "Reply-Driven Closing", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "NEW · TEMPLATE STUDIO",
            "headline": "Drag in your logo & send animated brand emails",
            "greeting": "Hi {{name}},",
            "intro": (
                "Most email tools force you to paste image URLs or settle for plain, boxy emails. "
                "Inside sellGym's new 3-pane Studio, just drop your logo & banner, pick from 6 distinct "
                "layouts (including 5 animated styles), and preview Desktop & Mobile live."
            ),
            "closing": "Want me to mock up one branded template with {{companyname}}'s colors? Just hit reply.",
            "cta_label": "Try Studio Free (14 Days)",
            "cta_url": DEFAULT_CTA_URL,
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "country-festival-engine",
        "name": "Country-Wise Festival Greetings",
        "audience": "Global & Multi-Country Teams",
        "purpose": "High-engagement angle: Diwali to India, Christmas to US/UK/AU/DE, Eid to MENA automatically.",
        "badge_color": BRAND_LIME,
        "default_subject": "Right greeting, right country for {{companyname}}",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Opening Paragraph", "type": "textarea"},
            {"key": "closing", "label": "Reply Prompt", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "SMART GLOBAL CRM",
            "headline": "Send Diwali to India & Christmas to the US — automatically",
            "greeting": "Hi {{name}},",
            "intro": (
                "If {{companyname}} works with clients across countries, manual festival wishes always get missed. "
                "sellGym filters contacts by country and local timezone so every client receives the right seasonal "
                "greeting once a year — inside a campaign you explicitly approve."
            ),
            "closing": "Which countries are most of your clients in? Reply and I'll share a ready setup.",
            "cta_label": "Explore Country Greetings",
            "cta_url": "https://www.sellgym.in/solutions",
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "invoice-followup-helper",
        "name": "Polite Payment Follow-Ups",
        "audience": "Founders, Freelancers & Teams",
        "purpose": "Revenue-recovery pitch: scheduled due, +7d overdue, and friendly final payment reminders.",
        "badge_color": BRAND_LIME,
        "default_subject": "Stop awkward overdue invoice emails",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Opening Paragraph", "type": "textarea"},
            {"key": "closing", "label": "Reply Prompt", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "PAYMENT FOLLOW-UPS",
            "headline": "Polite, scheduled invoice reminders that get replies",
            "greeting": "Hi {{name}},",
            "intro": (
                "Chasing unpaid invoices manually wastes hours every month. sellGym includes structured "
                "Invoice Spotlight templates (with amount, invoice number, and due date) and scheduled "
                "due / +7d overdue follow-ups that stop the instant a client replies."
            ),
            "closing": "Are you currently tracking payment reminders manually? Reply 'yes' if you want a quick demo.",
            "cta_label": "Preview Payment Templates",
            "cta_url": "https://www.sellgym.in/solutions",
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "visual-flow-optout-trust",
        "name": "Visual Sequences + Opt-Out Trust",
        "audience": "Deliverability-Focused Teams",
        "purpose": "Addresses Toni's feedback head-on: visible unsubscribe on every email + visual flow + Email Health.",
        "badge_color": BRAND_LIME,
        "default_subject": "Email automation that respects every recipient",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Opening Paragraph", "type": "textarea"},
            {"key": "closing", "label": "Reply Prompt", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "BUILT FOR TRUST",
            "headline": "Visual flows, Email Health & guaranteed visible unsubscribe",
            "greeting": "Hi {{name}},",
            "intro": (
                "Nothing hurts a brand faster than missing an opt-out link or sending a follow-up after "
                "someone already replied. Every sellGym campaign runs on a visual dotted-grid flow builder, "
                "enforces explicit approval before sending, checks Email Health, and guarantees a visible "
                "Unsubscribe link in every email footer."
            ),
            "closing": "Curious how clean your current campaign setup is? Hit reply or test free for 14 days — no card required.",
            "cta_label": "Start Free — Zero Risk",
            "cta_url": DEFAULT_CTA_URL,
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
    {
        "id": "trial-nudge-14d",
        "name": "14-Day Trial Nudge",
        "audience": "Prospects & Potential Customers",
        "purpose": "Short follow-up showcasing the 14-day, 500-email risk-free trial.",
        "badge_color": BRAND_LIME,
        "default_subject": "Worth a 2-minute look for {{companyname}}?",
        "field_definitions": [
            {"key": "badge_text", "label": "Hero Badge", "type": "text"},
            {"key": "headline", "label": "Hero Headline", "type": "text"},
            {"key": "greeting", "label": "Greeting", "type": "text"},
            {"key": "intro", "label": "Follow-Up Message", "type": "textarea"},
            {"key": "meter_title", "label": "Meter Heading", "type": "text"},
            {"key": "meter_highlight", "label": "Usage Allowance", "type": "text"},
            {"key": "meter_subtext", "label": "Trial Details Line", "type": "text"},
            {"key": "closing", "label": "Closing Paragraph", "type": "textarea"},
            {"key": "cta_label", "label": "CTA Button Label", "type": "text"},
            {"key": "cta_url", "label": "CTA URL", "type": "url"},
            {"key": "signature_name", "label": "Signature Name", "type": "text"},
            {"key": "signature_title", "label": "Signature Title", "type": "text"},
        ],
        "default_fields": {
            "badge_text": "14-DAY FREE TRIAL",
            "headline": "Everything {{companyname}} needs to test automated outreach risk-free",
            "greeting": "Hi {{name}},",
            "intro": (
                "Wanted to share a quick note in case {{companyname}} is evaluating a lightweight CRM and branded email setup. "
                "You can test sellGym live for 14 days with zero credit card required."
            ),
            "meter_title": "Starter Trial Allowance · $0 for 14 Days",
            "meter_highlight": "500 Total Emails",
            "meter_subtext": "Up to 2 connected Gmail inboxes · 500 active contacts · No credit card required",
            "closing": (
                "Connect an inbox, import a small CSV batch, preview every scheduled slot, and see how Unibox "
                "auto-stops follow-ups the moment someone replies."
            ),
            "cta_label": "Claim 14-Day Free Trial",
            "cta_url": DEFAULT_CTA_URL,
            "signature_name": "Shailesh Patel",
            "signature_title": "Founder, sellGym",
        },
    },
]

_TEMPLATE_MAP: dict[str, dict[str, Any]] = {t["id"]: t for t in ADMIN_MARKETING_TEMPLATES}


def get_template_definition(template_id: str) -> dict[str, Any] | None:
    return _TEMPLATE_MAP.get((template_id or "").strip())


def list_admin_marketing_templates() -> list[dict[str, Any]]:
    return [dict(t) for t in ADMIN_MARKETING_TEMPLATES]


def validate_marketing_template_inputs(
    *,
    subject: str,
    fields: dict[str, Any],
    rendered_html: str | None = None,
) -> dict[str, Any]:
    """Validate merge tags and ensure zero unsafe markup/scripts exist."""
    errors: list[str] = []
    warnings: list[str] = []

    all_texts = [str(subject or "")] + [str(v or "") for v in (fields or {}).values()]
    for txt in all_texts:
        if _UNSAFE_HTML_RE.search(txt):
            errors.append("Unsafe HTML, script tags, or event handlers are not allowed.")
            break
        for token_match in _BRACE_RE.finditer(txt):
            token = token_match.group(0)
            if token not in SUPPORTED_MERGE_TAGS:
                errors.append(
                    f"Unsupported or malformed variable '{token}'. Use only {{{{name}}}} or {{{{companyname}}}}."
                )

    cta_url = str((fields or {}).get("cta_url") or DEFAULT_CTA_URL).strip()
    if not cta_url.lower().startswith(("https://", "http://")):
        errors.append("CTA URL must start with https:// or http://.")

    if not str(subject or "").strip():
        errors.append("Subject line cannot be empty.")

    if rendered_html:
        if "<script" in rendered_html.lower():
            errors.append("Rendered HTML must not contain <script> tags.")
        if BRAND_LOGO_URL not in rendered_html:
            errors.append("Brand logo URL is missing from rendered HTML.")
        if len(rendered_html.encode("utf-8")) > 120 * 1024:
            warnings.append("HTML exceeds 120 KB; consider tightening text.")

    has_name = any("{{name}}" in t for t in all_texts)
    has_company = any("{{companyname}}" in t for t in all_texts)
    if not has_name and not has_company:
        warnings.append("No merge tags ({{name}} or {{companyname}}) detected in current copy.")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "merge_tags_found": [tag for tag in SUPPORTED_MERGE_TAGS if any(tag in t for t in all_texts)],
    }


def _email_shell_open(*, preheader: str, badge: str, headline: str, logo_src: str) -> str:
    return f"""<!doctype html>
<html lang="en" xmlns="http://www.w3.org/1999/xhtml" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1.0" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge" />
  <meta name="x-apple-disable-message-reformatting" />
  <title>sellGym</title>
  <!--[if mso]>
  <noscript>
    <xml>
      <o:OfficeDocumentSettings>
        <o:PixelsPerInch>96</o:PixelsPerInch>
      </o:OfficeDocumentSettings>
    </xml>
  </noscript>
  <![endif]-->
  <style type="text/css">
    @keyframes sgPulse {{
      0%, 100% {{ opacity: 1; transform: scale(1); }}
      50% {{ opacity: 0.72; transform: scale(1.08); }}
    }}
    @keyframes sgGlowSlide {{
      0% {{ opacity: 0.86; }}
      50% {{ opacity: 1; }}
      100% {{ opacity: 0.86; }}
    }}
    .sg-pulse {{ animation: sgPulse 2.4s ease-in-out infinite; }}
    .sg-bar-anim {{ animation: sgGlowSlide 2.8s ease-in-out infinite; }}
    @media (prefers-reduced-motion: reduce) {{
      .sg-pulse, .sg-bar-anim {{ animation: none !important; }}
    }}
    @media only screen and (max-width: 620px) {{
      .sg-container {{ width: 100% !important; max-width: 100% !important; }}
      .sg-pad {{ padding-left: 18px !important; padding-right: 18px !important; }}
      .sg-hero-pad {{ padding: 24px 18px !important; }}
      .sg-stack {{ display: block !important; width: 100% !important; max-width: 100% !important; padding-left: 0 !important; padding-right: 0 !important; }}
      .sg-stack-gap {{ padding-bottom: 12px !important; }}
      .sg-h1 {{ font-size: 22px !important; line-height: 28px !important; }}
    }}
  </style>
</head>
<body style="margin:0;padding:0;background-color:{BRAND_BG};font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:{BRAND_TEXT};-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;mso-hide:all;">{preheader}&nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;</div>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:{BRAND_BG};width:100%;border-collapse:collapse;">
    <tr>
      <td align="center" style="padding:24px 12px;">
        <!--[if mso]><table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0"><tr><td><![endif]-->
        <table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" class="sg-container" style="width:100%;max-width:600px;background-color:{BRAND_CARD};border-radius:16px;border:1px solid #dbe3ef;overflow:hidden;border-collapse:separate;">
          <!-- Header / Navy Hero -->
          <tr>
            <td class="sg-hero-pad" style="background-color:{BRAND_NAVY};padding:26px 28px;border-bottom:3px solid {BRAND_LIME};">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                <tr>
                  <td align="left" valign="middle">
                    <table role="presentation" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td valign="middle" style="padding-right:10px;">
                          <img src="{_esc(logo_src)}" width="34" height="34" alt="sellGym" style="display:block;width:34px;height:34px;border:0;border-radius:8px;" />
                        </td>
                        <td valign="middle">
                          <div style="font-size:20px;line-height:22px;font-weight:800;color:#ffffff;letter-spacing:-0.02em;">sell<span style="color:{BRAND_LIME};">G</span>ym</div>
                          <div style="font-size:11px;line-height:14px;color:#cbd5e1;font-weight:500;">Sales, on autopilot.</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td align="right" valign="middle">
                    <span class="sg-pulse" style="display:inline-block;background-color:{BRAND_LIME};color:{BRAND_NAVY};font-size:10px;line-height:14px;font-weight:800;letter-spacing:0.06em;text-transform:uppercase;padding:5px 10px;border-radius:999px;">&#9679; {badge}</span>
                  </td>
                </tr>
              </table>
              <h1 class="sg-h1" style="margin:20px 0 0;font-size:24px;line-height:31px;font-weight:800;color:#ffffff;letter-spacing:-0.02em;">{headline}</h1>
            </td>
          </tr>"""


def _email_shell_close(*, cta_label: str, cta_url: str, sig_name: str, sig_title: str) -> str:
    return f"""          <!-- CTA + Founder Signature -->
          <tr>
            <td class="sg-pad" style="padding:4px 28px 26px;">
              <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="margin:14px 0 22px;">
                <tr>
                  <td align="center" bgcolor="{BRAND_NAVY}" style="border-radius:10px;background-color:{BRAND_NAVY};">
                    <a href="{cta_url}" target="_blank" rel="noopener noreferrer" style="display:inline-block;padding:13px 24px;font-size:14px;line-height:18px;font-weight:800;color:{BRAND_LIME};text-decoration:none;border-radius:10px;border:1px solid {BRAND_NAVY};">{cta_label} &rarr;</a>
                  </td>
                </tr>
              </table>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-top:1px solid #e2e8f0;padding-top:16px;">
                <tr>
                  <td style="padding-top:14px;font-size:13px;line-height:20px;color:{BRAND_TEXT};vertical-align:middle;">
                    <div style="font-weight:800;color:{BRAND_NAVY};">{sig_name}</div>
                    <div style="color:{BRAND_MUTED};font-size:12px;">{sig_title} &middot; <a href="{_esc(DEFAULT_CTA_URL)}" target="_blank" rel="noopener noreferrer" style="color:{BRAND_NAVY};text-decoration:underline;">www.sellgym.in</a></div>
                  </td>
                  <td align="right" style="padding-top:14px;vertical-align:middle;white-space:nowrap;">
                    <a href="{_esc(FOUNDER_LINKEDIN_URL)}" target="_blank" rel="noopener noreferrer" aria-label="Connect with Shailesh Patel on LinkedIn" style="text-decoration:none;display:inline-block;">
                      <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="display:inline-table;vertical-align:middle;">
                        <tr>
                          <td align="center" valign="middle" width="28" height="28" bgcolor="#0A66C2" style="width:28px;height:28px;background-color:#0A66C2;border-radius:6px;font-family:Arial,Helvetica,sans-serif;font-size:14px;font-weight:800;color:#ffffff;line-height:28px;text-align:center;">
                            in
                          </td>
                          <td style="padding-left:7px;font-family:Arial,Helvetica,sans-serif;font-size:12px;font-weight:700;color:#0A66C2;">
                            LinkedIn
                          </td>
                        </tr>
                      </table>
                    </a>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <!-- Footer -->
          <tr>
            <td class="sg-pad" style="background-color:#f8fafc;border-top:1px solid #e2e8f0;padding:14px 28px;font-size:11px;line-height:17px;color:#64748b;text-align:center;">
              Sent by <strong>sellGym</strong> &middot; Unified Client CRM, Branded Email Studio &amp; Follow-Up Automation &middot;
              <a href="{_esc(DEFAULT_CTA_URL)}" target="_blank" rel="noopener noreferrer" style="color:{BRAND_NAVY};text-decoration:underline;">sellgym.in</a><br />
              Don&#39;t want future emails? Reply &ldquo;unsubscribe&rdquo; or use the one-click Unsubscribe link added automatically on send.
            </td>
          </tr>
        </table>
        <!--[if mso]></td></tr></table><![endif]-->
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_admin_marketing_html(
    template_id: str,
    *,
    fields: dict[str, Any] | None = None,
    subject: str | None = None,
    sample_mode: bool = False,
    sample_name: str = "Alex",
    sample_company: str = "Apex Digital",
    logo_url: str = BRAND_LOGO_URL,
) -> dict[str, Any]:
    """Compile a standalone, table-based responsive HTML email for *template_id*."""
    tpl = get_template_definition(template_id)
    if tpl is None:
        raise KeyError(f"Unknown marketing template '{template_id}'")

    merged = dict(tpl["default_fields"])
    for k, v in (fields or {}).items():
        if k in merged and v is not None:
            merged[k] = str(v)

    subj_raw = str(subject if subject is not None else tpl["default_subject"])
    subj_out = _apply_preview_vars(
        subj_raw,
        sample_mode=sample_mode,
        sample_name=sample_name,
        sample_company=sample_company,
    )

    def r(key: str) -> str:
        return _render_val(
            merged.get(key, ""),
            sample_mode=sample_mode,
            sample_name=sample_name,
            sample_company=sample_company,
        )

    cta_url = _sanitize_cta_url(merged.get("cta_url"))
    shell_open = _email_shell_open(
        preheader=r("headline"),
        badge=r("badge_text"),
        headline=r("headline"),
        logo_src=logo_url,
    )
    shell_close = _email_shell_close(
        cta_label=r("cta_label"),
        cta_url=cta_url,
        sig_name=r("signature_name"),
        sig_title=r("signature_title"),
    )

    if template_id == "cut-outbound-bill":
        body = f"""
          <tr>
            <td class="sg-pad" style="padding:26px 28px 10px;">
              <p style="margin:0 0 12px;font-size:15px;line-height:23px;font-weight:700;color:{BRAND_NAVY};">{r("greeting")}</p>
              <p style="margin:0 0 18px;font-size:14px;line-height:22px;color:{BRAND_MUTED};">{r("intro")}</p>

              <!-- Pricing Comparison Cards (Table-based) -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:18px;">
                <tr>
                  <td width="49%" valign="top" class="sg-stack sg-stack-gap" style="padding-right:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:{BRAND_BG};border:1px solid #cbd5e1;border-radius:12px;">
                      <tr>
                        <td style="padding:16px;">
                          <div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:0.05em;color:{BRAND_NAVY};">{r("solo_title")}</div>
                          <div class="sg-bar-anim" style="font-size:22px;line-height:28px;font-weight:800;color:{BRAND_NAVY};margin-top:4px;">{r("solo_price")}</div>
                          <div style="font-size:12px;line-height:18px;color:{BRAND_MUTED};margin-top:6px;">{r("solo_summary")}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="49%" valign="top" class="sg-stack" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:{BRAND_NAVY};border:2px solid {BRAND_LIME};border-radius:12px;">
                      <tr>
                        <td style="padding:16px;">
                          <div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:0.05em;color:{BRAND_LIME};">{r("agency_title")}</div>
                          <div class="sg-bar-anim" style="font-size:22px;line-height:28px;font-weight:800;color:#ffffff;margin-top:4px;">{r("agency_price")}</div>
                          <div style="font-size:12px;line-height:18px;color:#e2e8f0;margin-top:6px;">{r("agency_summary")}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>

              <!-- 3 Concise Product Benefits -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:{BRAND_BG};border-radius:12px;border:1px solid #e2e8f0;margin-bottom:18px;">
                <tr>
                  <td style="padding:14px 16px;border-bottom:1px solid #e2e8f0;">
                    <div style="font-size:13px;font-weight:800;color:{BRAND_NAVY};"><span style="color:#4d9e00;font-weight:900;">&#10003;</span>&nbsp; {r("benefit_1_title")}</div>
                    <div style="font-size:12px;line-height:18px;color:{BRAND_MUTED};margin-top:3px;">{r("benefit_1_desc")}</div>
                  </td>
                </tr>
                <tr>
                  <td style="padding:14px 16px;border-bottom:1px solid #e2e8f0;">
                    <div style="font-size:13px;font-weight:800;color:{BRAND_NAVY};"><span style="color:#4d9e00;font-weight:900;">&#10003;</span>&nbsp; {r("benefit_2_title")}</div>
                    <div style="font-size:12px;line-height:18px;color:{BRAND_MUTED};margin-top:3px;">{r("benefit_2_desc")}</div>
                  </td>
                </tr>
                <tr>
                  <td style="padding:14px 16px;">
                    <div style="font-size:13px;font-weight:800;color:{BRAND_NAVY};"><span style="color:#4d9e00;font-weight:900;">&#10003;</span>&nbsp; {r("benefit_3_title")}</div>
                    <div style="font-size:12px;line-height:18px;color:{BRAND_MUTED};margin-top:3px;">{r("benefit_3_desc")}</div>
                  </td>
                </tr>
              </table>

              <p style="margin:0;font-size:14px;line-height:22px;color:{BRAND_TEXT};font-weight:600;">{r("closing")}</p>
            </td>
          </tr>"""
    elif template_id == "live-autopilot-proof":
        body = f"""
          <tr>
            <td class="sg-pad" style="padding:26px 28px 10px;">
              <p style="margin:0 0 12px;font-size:15px;line-height:23px;font-weight:700;color:{BRAND_NAVY};">{r("greeting")}</p>
              <p style="margin:0 0 18px;font-size:14px;line-height:22px;color:{BRAND_MUTED};">{r("intro")}</p>

              <!-- 3-Stage Connected Workflow -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:18px;">
                <tr>
                  <td style="background-color:{BRAND_BG};border:1px solid #cbd5e1;border-left:4px solid {BRAND_NAVY};border-radius:10px;padding:14px 16px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td align="left" style="font-size:14px;font-weight:800;color:{BRAND_NAVY};">{r("step_1_title")}</td>
                        <td align="right"><span class="sg-pulse" style="display:inline-block;background-color:{BRAND_NAVY};color:{BRAND_LIME};font-size:10px;font-weight:800;padding:3px 8px;border-radius:999px;">CONNECTED</span></td>
                      </tr>
                    </table>
                    <div style="font-size:12px;line-height:18px;color:{BRAND_MUTED};margin-top:5px;">{r("step_1_desc")}</div>
                  </td>
                </tr>
                <tr><td align="center" style="padding:4px 0;font-size:14px;font-weight:800;color:{BRAND_NAVY};">&#8595;</td></tr>
                <tr>
                  <td style="background-color:{BRAND_BG};border:1px solid #cbd5e1;border-left:4px solid {BRAND_NAVY};border-radius:10px;padding:14px 16px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td align="left" style="font-size:14px;font-weight:800;color:{BRAND_NAVY};">{r("step_2_title")}</td>
                        <td align="right"><span class="sg-bar-anim" style="display:inline-block;background-color:#dbeafe;color:{BRAND_NAVY};font-size:10px;font-weight:800;padding:3px 8px;border-radius:999px;">PACED INTERVAL</span></td>
                      </tr>
                    </table>
                    <div style="font-size:12px;line-height:18px;color:{BRAND_MUTED};margin-top:5px;">{r("step_2_desc")}</div>
                  </td>
                </tr>
                <tr><td align="center" style="padding:4px 0;font-size:14px;font-weight:800;color:{BRAND_NAVY};">&#8595;</td></tr>
                <tr>
                  <td style="background-color:{BRAND_NAVY};border:2px solid {BRAND_LIME};border-radius:10px;padding:14px 16px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td align="left" style="font-size:14px;font-weight:800;color:#ffffff;">{r("step_3_title")}</td>
                        <td align="right"><span class="sg-pulse" style="display:inline-block;background-color:{BRAND_LIME};color:{BRAND_NAVY};font-size:10px;font-weight:800;padding:3px 8px;border-radius:999px;">AUTO-STOPPED</span></td>
                      </tr>
                    </table>
                    <div style="font-size:12px;line-height:18px;color:#e2e8f0;margin-top:5px;">{r("step_3_desc")}</div>
                  </td>
                </tr>
              </table>

              <p style="margin:0;font-size:14px;line-height:22px;color:{BRAND_TEXT};">{r("closing")}</p>
            </td>
          </tr>"""
    elif template_id == "trial-nudge-14d":
        body = f"""
          <tr>
            <td class="sg-pad" style="padding:26px 28px 10px;">
              <p style="margin:0 0 12px;font-size:15px;line-height:23px;font-weight:700;color:{BRAND_NAVY};">{r("greeting")}</p>
              <p style="margin:0 0 18px;font-size:14px;line-height:22px;color:{BRAND_MUTED};">{r("intro")}</p>

              <!-- 500-Email Trial Allowance Progress Graphic -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:{BRAND_NAVY};border-radius:12px;border:1px solid {BRAND_NAVY};margin-bottom:18px;">
                <tr>
                  <td style="padding:18px 18px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0">
                      <tr>
                        <td align="left" style="font-size:12px;font-weight:700;color:#cbd5e1;text-transform:uppercase;letter-spacing:0.05em;">{r("meter_title")}</td>
                        <td align="right" style="font-size:14px;font-weight:800;color:{BRAND_LIME};">{r("meter_highlight")}</td>
                      </tr>
                    </table>
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-top:10px;background-color:#13317a;border-radius:999px;overflow:hidden;">
                      <tr>
                        <td width="76%" class="sg-bar-anim" bgcolor="{BRAND_LIME}" style="height:10px;background-color:{BRAND_LIME};border-radius:999px;font-size:1px;line-height:10px;">&nbsp;</td>
                        <td width="24%" style="height:10px;font-size:1px;line-height:10px;">&nbsp;</td>
                      </tr>
                    </table>
                    <div style="margin-top:10px;font-size:12px;line-height:18px;color:#e2e8f0;font-weight:600;">{r("meter_subtext")}</div>
                  </td>
                </tr>
              </table>

              <p style="margin:0;font-size:14px;line-height:22px;color:{BRAND_TEXT};">{r("closing")}</p>
            </td>
          </tr>"""
    else:
        # Clean high-CTR reply-focused layout for the 5 new marketing templates
        body = f"""
          <tr>
            <td class="sg-pad" style="padding:26px 28px 10px;">
              <p style="margin:0 0 12px;font-size:15px;line-height:23px;font-weight:700;color:{BRAND_NAVY};">{r("greeting")}</p>
              <p style="margin:0 0 16px;font-size:14px;line-height:22px;color:{BRAND_MUTED};">{r("intro")}</p>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="margin-bottom:16px;background-color:{BRAND_BG};border-left:4px solid {BRAND_LIME};border-radius:0 10px 10px 0;">
                <tr>
                  <td style="padding:14px 16px;font-size:13px;line-height:20px;font-weight:700;color:{BRAND_NAVY};">{r("closing")}</td>
                </tr>
              </table>
            </td>
          </tr>"""

    full_html = f"{shell_open}{body}{shell_close}"
    return {
        "template_id": template_id,
        "subject": subj_out,
        "html": full_html,
        "validation": validate_marketing_template_inputs(
            subject=subj_raw,
            fields=merged,
            rendered_html=full_html if not sample_mode else None,
        ),
    }
