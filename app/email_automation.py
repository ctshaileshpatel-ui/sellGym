"""Branded lifecycle & marketing email automation engine for sellGym."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html as _html
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import time as time_provider
from app.auth import SECRET_KEY, is_super_admin
from app.models import (
    CustomerEmailCampaign,
    CustomerEmailDelivery,
    CustomerEmailSuppression,
    CustomerEmailTemplate,
    User,
)
from app.transactional_email import (
    SUPPORT_EMAIL,
    get_trusted_base_url,
    mask_email,
    send_smtp_html_email_sync,
    smtp_transport_config,
)

log = logging.getLogger("quickly.email_automation")

MARKETING_SITE_URL = "https://www.sellgym.in"
PRIVACY_URL = "https://www.sellgym.in/privacy"

TEMPLATE_CATEGORIES = ("transactional", "onboarding", "marketing")
CAMPAIGN_SEGMENTS = (
    "eligible_all",
    "trial",
    "paid",
    "expired",
    "recent",
    "inactive",
)

BUILTIN_TEMPLATES: list[dict[str, str]] = [
    {
        "key": "welcome",
        "name": "Welcome & Getting Started",
        "category": "onboarding",
        "subject": "Welcome to sellGym — Launch your first outreach campaign in 3 minutes",
        "preheader": "Connect your inbox, upload leads, and automate follow-ups on autopilot.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Welcome to <strong>sellGym</strong>! Your <strong>30-day free trial</strong> is now active (1 connected inbox included, zero credit card required).</p>"
            "<p>Here is your 3-step launch checklist:</p>"
            "<ol>"
            "<li><strong>Connect an inbox</strong> in <em>Inboxes</em> via Gmail OAuth, Microsoft, HTTP Email API, or SMTP.</li>"
            "<li><strong>Import your leads CSV</strong> with personalization columns like <code>{{first_name}}</code> and <code>{{company}}</code>.</li>"
            "<li><strong>Create &amp; activate a campaign</strong> — sellGym automatically sends staggered follow-ups and stops the moment a prospect replies.</li>"
            "</ol>"
        ),
        "text_body": (
            "Welcome to sellGym, {{full_name}}!\n\n"
            "Your 30-day free trial is active. Connect an inbox, upload your leads CSV, and activate your first sequence at {{app_url}}."
        ),
    },
    {
        "key": "onboarding_first_inbox",
        "name": "Onboarding: Connect Your First Inbox",
        "category": "onboarding",
        "subject": "Quick step: Connect your first sending inbox in sellGym",
        "preheader": "Connect Gmail or SMTP in 30 seconds to unlock outreach.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>You created your sellGym workspace, and you're one step away from launching outbound sequences.</p>"
            "<p>Open <strong>Inboxes → Add Inbox</strong> to connect Gmail OAuth, SMTP, or an HTTP Email API sender, then enable safe daily warm-up limits.</p>"
        ),
        "text_body": "Hi {{full_name}}, connect your first inbox inside sellGym at {{app_url}}/inboxes to start sending.",
    },
    {
        "key": "onboarding_first_campaign",
        "name": "Onboarding: Launch Your First Campaign",
        "category": "onboarding",
        "subject": "Your inbox is ready — let's schedule your first campaign",
        "preheader": "Best-performing B2B cold email structure inside.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Now that your workspace is set up, keep your first campaign simple and human:</p>"
            "<ul>"
            "<li>Short 3–5 word subject lines using <code>{{first_name}}</code> or <code>{{company}}</code>.</li>"
            "<li>Body under 90 words focused on one concrete problem.</li>"
            "<li>Add 2–3 polite follow-ups spaced 3–5 days apart — sellGym stops automatically on reply.</li>"
            "</ul>"
        ),
        "text_body": "Hi {{full_name}}, create your first multi-step campaign at {{app_url}}/campaigns/add.",
    },
    {
        "key": "trial_started",
        "name": "Trial Started Confirmation",
        "category": "transactional",
        "subject": "Your 30-day sellGym free trial has started",
        "preheader": "Explore multi-step sequences, Unibox, and reply detection free for 30 days.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Your <strong>30-day sellGym free trial</strong> is live with 1 connected inbox and full access to sequences, send jitter, and Unibox auto-stop reply detection.</p>"
        ),
        "text_body": "Hi {{full_name}}, your 30-day sellGym trial has started at {{app_url}}.",
    },
    {
        "key": "trial_halfway",
        "name": "Trial Halfway Check-In",
        "category": "onboarding",
        "subject": "15 days left on your sellGym trial — optimization checklist",
        "preheader": "Make sure follow-up threading and daily warmup are tuned.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>You're halfway through your 30-day sellGym trial. Check your Campaign Analytics and Unibox replies, and consider scaling to 5 inboxes with Pro Monthly ($20.99/mo) or Pro Yearly ($209.90/yr — 2 months free).</p>"
        ),
        "text_body": "Hi {{full_name}}, you are halfway through your sellGym trial. View billing options at {{app_url}}/billing.",
    },
    {
        "key": "trial_ending",
        "name": "Trial Ending Soon",
        "category": "transactional",
        "subject": "Action required: Your sellGym free trial is ending soon",
        "preheader": "Upgrade before expiry so active outbound campaigns stay running.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Your 30-day sellGym trial is ending soon. Active campaigns pause automatically upon expiry to protect queue integrity. Upgrade anytime for up to 5 connected inboxes.</p>"
        ),
        "text_body": "Hi {{full_name}}, your sellGym trial is ending soon. Upgrade at {{app_url}}/billing.",
    },
    {
        "key": "trial_expired",
        "name": "Trial Expired Notice",
        "category": "transactional",
        "subject": "Your sellGym free trial has ended — campaigns paused safely",
        "preheader": "Renew anytime to resume your campaigns in one click.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Your 30-day sellGym trial has expired. Your leads, sequences, and Unibox history remain safe; upgrade in Billing to resume active sending.</p>"
        ),
        "text_body": "Hi {{full_name}}, your sellGym trial expired. Renew at {{app_url}}/billing.",
    },
    {
        "key": "subscription_activated",
        "name": "Subscription Activated",
        "category": "transactional",
        "subject": "Your sellGym subscription is active!",
        "preheader": "Up to 5 connected inboxes are unlocked.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Your paid <strong>sellGym</strong> subscription is now active! Up to 5 connected inboxes and any paused campaigns have been unlocked.</p>"
        ),
        "text_body": "Hi {{full_name}}, your sellGym subscription is active at {{app_url}}/billing.",
    },
    {
        "key": "subscription_renewed",
        "name": "Subscription Renewed",
        "category": "transactional",
        "subject": "Your sellGym subscription has been renewed",
        "preheader": "Thank you for staying with sellGym.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Your sellGym subscription cycle has been renewed seamlessly with uninterrupted inbox sending.</p>"
        ),
        "text_body": "Hi {{full_name}}, your sellGym subscription has been renewed.",
    },
    {
        "key": "subscription_cancelled",
        "name": "Subscription Cancelled",
        "category": "transactional",
        "subject": "Your sellGym subscription cancellation confirmation",
        "preheader": "Details about your workspace access.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>We've confirmed the cancellation of your sellGym subscription. Your Unibox, leads, and historical analytics remain accessible in read-only mode.</p>"
        ),
        "text_body": "Hi {{full_name}}, your sellGym subscription cancellation has been recorded.",
    },
    {
        "key": "payment_failed",
        "name": "Payment Failed Alert",
        "category": "transactional",
        "subject": "Payment failed for your sellGym subscription",
        "preheader": "Retry checkout in Billing to avoid campaign interruption.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>A recent payment attempt for your sellGym subscription did not succeed. Please retry payment from your Billing page.</p>"
        ),
        "text_body": "Hi {{full_name}}, a payment attempt for sellGym failed. Retry at {{app_url}}/billing.",
    },
    {
        "key": "refund_confirmed",
        "name": "Refund Confirmation",
        "category": "transactional",
        "subject": "Your sellGym refund has been processed",
        "preheader": "Confirmation of your refunded transaction.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>Your refund request has been processed cleanly. Depending on your card issuer or bank, funds typically appear within 5–7 business days.</p>"
        ),
        "text_body": "Hi {{full_name}}, your sellGym refund has been processed.",
    },
    {
        "key": "security_alert",
        "name": "Account Security Notification",
        "category": "transactional",
        "subject": "Important security notice for your sellGym account",
        "preheader": "Review recent security activity on your workspace.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>We're writing to let you know about an important security update on your sellGym account. If you did not expect this, reset your password immediately.</p>"
        ),
        "text_body": "Hi {{full_name}}, important security notice for your sellGym account at {{app_url}}.",
    },
    {
        "key": "product_update",
        "name": "Product Updates & Outbound Tips",
        "category": "marketing",
        "subject": "What's new in sellGym — stronger Gmail reliability & deliverability",
        "preheader": "New improvements to help your outbound campaigns land in primary inboxes.",
        "html_body": (
            "<p>Hi {{full_name}},</p>"
            "<p>We've rolled out new upgrades across sellGym to keep your Gmail connections rock-solid, reduce bounce rates, and help your sequences win more replies.</p>"
        ),
        "text_body": "Hi {{full_name}}, check out the latest updates inside sellGym at {{app_url}}.",
    },
]


def _render_vars(template_str: str, variables: dict[str, Any]) -> str:
    out = template_str or ""
    for key, val in variables.items():
        token = "{{" + str(key) + "}}"
        out = out.replace(token, str(val or ""))
    return out


def make_email_unsubscribe_token(email: str, user_id: int | None = None, campaign_id: int | None = None) -> str:
    payload = json.dumps(
        {"e": (email or "").strip().lower(), "u": user_id, "c": campaign_id},
        separators=(",", ":"),
    )
    import base64

    b64 = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(SECRET_KEY.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()[:24]
    return f"{b64}.{sig}"


def verify_email_unsubscribe_token(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    import base64

    b64, sig = token.strip().rsplit(".", 1)
    expected = hmac.new(SECRET_KEY.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()[:24]
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        pad = "=" * ((4 - len(b64) % 4) % 4)
        data = json.loads(base64.urlsafe_b64decode((b64 + pad).encode("ascii")).decode("utf-8"))
        if not isinstance(data, dict) or not data.get("e"):
            return None
        return data
    except Exception:
        return None


def render_branded_email_html(
    *,
    title: str,
    body_html: str,
    preheader: str = "",
    cta_label: str = "Open sellGym",
    cta_url: str | None = None,
    unsubscribe_url: str | None = None,
) -> str:
    """Wrap any HTML email fragment in the responsive sellGym branded frame (or pass through complete documents cleanly)."""
    app_url = get_trusted_base_url()
    raw_trimmed = (body_html or "").lstrip()
    if raw_trimmed.lower().startswith(("<!doctype", "<html")):
        if unsubscribe_url:
            safe_unsub = _html.escape(unsubscribe_url, quote=True)
            unsub_footer = (
                f'<div style="text-align:center;font-family:Arial,sans-serif;font-size:11px;color:#64748b;padding:12px;">'
                f'<a href="{safe_unsub}" style="color:#64748b;text-decoration:underline;">'
                "Unsubscribe from product &amp; marketing emails</a></div>"
            )
            if "</body>" in raw_trimmed.lower():
                return re.sub(r"</body>", f"{unsub_footer}</body>", raw_trimmed, count=1, flags=re.IGNORECASE)
            return raw_trimmed + unsub_footer
        return raw_trimmed
    safe_title = _html.escape(title)
    safe_preheader = _html.escape(preheader)
    target_cta = _html.escape(cta_url or app_url, quote=True)
    safe_cta_label = _html.escape(cta_label)
    unsub_block = ""
    if unsubscribe_url:
        safe_unsub = _html.escape(unsubscribe_url, quote=True)
        unsub_block = (
            f" &middot; <a href=\"{safe_unsub}\" style=\"color:#64748b;text-decoration:underline;\">"
            "Unsubscribe from product &amp; marketing emails</a>"
        )

    preheader_html = (
        f"<div style=\"display:none;max-height:0;overflow:hidden;opacity:0;\">{safe_preheader}</div>"
        if safe_preheader
        else ""
    )

    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1.0"/></head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
{preheader_html}
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f1f5f9;padding:28px 12px;">
  <tr>
    <td align="center">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background:#ffffff;border-radius:16px;border:1px solid #e2e8f0;overflow:hidden;">
        <tr>
          <td style="background:#062056;padding:22px 28px;">
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
              <tr>
                <td>
                  <span style="display:inline-block;vertical-align:middle;width:28px;height:28px;border-radius:8px;background:#84F500;color:#062056;font-weight:900;font-size:16px;line-height:28px;text-align:center;margin-right:8px;">S</span>
                  <span style="font-size:21px;font-weight:800;color:#ffffff;vertical-align:middle;letter-spacing:-0.02em;">sell<span style="color:#84F500;">G</span>ym</span>
                </td>
                <td align="right" style="font-size:11px;color:#cbd5e1;font-weight:600;">Sales, on autopilot.</td>
              </tr>
            </table>
          </td>
        </tr>
        <tr>
          <td style="padding:30px 28px 24px;">
            <h1 style="margin:0 0 16px;font-size:21px;line-height:1.3;color:#062056;font-weight:800;">{safe_title}</h1>
            <div style="font-size:14px;line-height:1.65;color:#334155;">
              {body_html}
            </div>
            <div style="margin-top:24px;">
              <a href="{target_cta}" style="display:inline-block;background:#84F500;color:#062056;font-weight:800;font-size:14px;text-decoration:none;padding:12px 22px;border-radius:10px;">{safe_cta_label} &rarr;</a>
            </div>
          </td>
        </tr>
        <tr>
          <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:18px 28px;font-size:12px;line-height:1.6;color:#64748b;">
            <div>Need help? Contact <a href="mailto:{SUPPORT_EMAIL}" style="color:#062056;font-weight:600;">{SUPPORT_EMAIL}</a></div>
            <div style="margin-top:4px;">
              <a href="{MARKETING_SITE_URL}" style="color:#64748b;text-decoration:none;">sellGym</a> &middot;
              <a href="{PRIVACY_URL}" style="color:#64748b;text-decoration:underline;">Privacy Policy</a>{unsub_block}
            </div>
          </td>
        </tr>
      </table>
    </td>
  </tr>
</table>
</body>
</html>"""


@dataclass
class ProviderSendResult:
    ok: bool
    provider: str
    message_id: str = ""
    error: str = ""
    transient: bool = True


def resolve_customer_email_provider() -> str:
    """Resolve active transactional/marketing provider (never customer Gmail accounts)."""
    explicit = (os.getenv("CUSTOMER_EMAIL_PROVIDER") or os.getenv("EMAIL_PROVIDER") or "").strip().lower()
    if explicit in ("resend", "brevo", "sendgrid", "smtp"):
        return explicit
    if (os.getenv("RESEND_API_KEY") or "").strip():
        return "resend"
    if (os.getenv("BREVO_API_KEY") or "").strip():
        return "brevo"
    if (os.getenv("SENDGRID_API_KEY") or "").strip():
        return "sendgrid"
    return "smtp"


def get_email_provider_status() -> dict[str, Any]:
    provider = resolve_customer_email_provider()
    resend_key = bool((os.getenv("RESEND_API_KEY") or "").strip())
    brevo_key = bool((os.getenv("BREVO_API_KEY") or "").strip())
    sendgrid_key = bool((os.getenv("SENDGRID_API_KEY") or "").strip())
    _host, _port, smtp_user, smtp_pass, smtp_from = smtp_transport_config(prefer_auth=True)
    smtp_ready = bool(smtp_user and smtp_pass)
    configured = (
        (provider == "resend" and resend_key)
        or (provider == "brevo" and brevo_key)
        or (provider == "sendgrid" and sendgrid_key)
        or (provider == "smtp" and smtp_ready)
    )
    return {
        "active_provider": provider,
        "configured": configured,
        "from_address": (os.getenv("CUSTOMER_EMAIL_FROM") or smtp_from or SUPPORT_EMAIL).strip(),
        "providers": {
            "resend": resend_key,
            "brevo": brevo_key,
            "sendgrid": sendgrid_key,
            "smtp": smtp_ready,
        },
    }


def send_provider_email_sync(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    unsubscribe_url: str | None = None,
) -> ProviderSendResult:
    """Deliver a single branded customer email via HTTP email API or transactional SMTP."""
    provider = resolve_customer_email_provider()
    from_addr = (os.getenv("CUSTOMER_EMAIL_FROM") or "").strip()
    if not from_addr:
        _, _, _, _, smtp_sender = smtp_transport_config(prefer_auth=True)
        from_addr = smtp_sender or SUPPORT_EMAIL

    if provider == "resend":
        api_key = (os.getenv("RESEND_API_KEY") or "").strip()
        if not api_key:
            return ProviderSendResult(False, "resend", error="RESEND_API_KEY not configured", transient=False)
        payload: dict[str, Any] = {
            "from": f"sellGym <{from_addr}>",
            "to": [to_email],
            "reply_to": SUPPORT_EMAIL,
            "subject": subject,
            "html": html_body,
            "text": text_body,
        }
        if unsubscribe_url:
            payload["headers"] = {"List-Unsubscribe": f"<{unsubscribe_url}>"}
        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                data = r.json() if r.content else {}
                return ProviderSendResult(True, "resend", message_id=str(data.get("id") or ""))
            return ProviderSendResult(False, "resend", error=f"Resend HTTP {r.status_code}: {r.text[:220]}", transient=r.status_code >= 500 or r.status_code == 429)
        except Exception as exc:
            return ProviderSendResult(False, "resend", error=str(exc)[:220], transient=True)

    if provider == "brevo":
        api_key = (os.getenv("BREVO_API_KEY") or "").strip()
        if not api_key:
            return ProviderSendResult(False, "brevo", error="BREVO_API_KEY not configured", transient=False)
        payload = {
            "sender": {"name": "sellGym", "email": from_addr},
            "to": [{"email": to_email}],
            "replyTo": {"email": SUPPORT_EMAIL, "name": "sellGym Support"},
            "subject": subject,
            "htmlContent": html_body,
            "textContent": text_body,
        }
        if unsubscribe_url:
            payload["headers"] = {"List-Unsubscribe": f"<{unsubscribe_url}>"}
        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.post(
                    "https://api.brevo.com/v3/smtp/email",
                    headers={"api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                data = r.json() if r.content else {}
                return ProviderSendResult(True, "brevo", message_id=str(data.get("messageId") or ""))
            return ProviderSendResult(False, "brevo", error=f"Brevo HTTP {r.status_code}: {r.text[:220]}", transient=r.status_code >= 500 or r.status_code == 429)
        except Exception as exc:
            return ProviderSendResult(False, "brevo", error=str(exc)[:220], transient=True)

    if provider == "sendgrid":
        api_key = (os.getenv("SENDGRID_API_KEY") or "").strip()
        if not api_key:
            return ProviderSendResult(False, "sendgrid", error="SENDGRID_API_KEY not configured", transient=False)
        payload = {
            "personalizations": [{"to": [{"email": to_email}]}],
            "from": {"email": from_addr, "name": "sellGym"},
            "reply_to": {"email": SUPPORT_EMAIL, "name": "sellGym Support"},
            "subject": subject,
            "content": [
                {"type": "text/plain", "value": text_body},
                {"type": "text/html", "value": html_body},
            ],
        }
        if unsubscribe_url:
            payload["headers"] = {"List-Unsubscribe": f"<{unsubscribe_url}>"}
        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.post(
                    "https://api.sendgrid.com/v3/mail/send",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                msg_id = r.headers.get("X-Message-Id", "")
                return ProviderSendResult(True, "sendgrid", message_id=msg_id)
            return ProviderSendResult(False, "sendgrid", error=f"SendGrid HTTP {r.status_code}: {r.text[:220]}", transient=r.status_code >= 500 or r.status_code == 429)
        except Exception as exc:
            return ProviderSendResult(False, "sendgrid", error=str(exc)[:220], transient=True)

    smtp_from_name = (os.getenv("SMTP_FROM_NAME") or "SellGym").strip() or "SellGym"
    ok = send_smtp_html_email_sync(
        to_email=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        from_name=smtp_from_name,
        reply_to=SUPPORT_EMAIL,
        prefer_auth=True,
    )
    if ok:
        return ProviderSendResult(True, "smtp", message_id="")
    return ProviderSendResult(False, "smtp", error="SMTP delivery failed or credentials unconfigured", transient=True)


async def ensure_default_templates(db: AsyncSession) -> list[CustomerEmailTemplate]:
    existing_keys = set(
        (await db.execute(select(CustomerEmailTemplate.key).where(CustomerEmailTemplate.key.isnot(None)))).scalars().all()
    )
    created = False
    for tpl in BUILTIN_TEMPLATES:
        if tpl["key"] not in existing_keys:
            db.add(
                CustomerEmailTemplate(
                    key=tpl["key"],
                    name=tpl["name"],
                    category=tpl["category"],
                    subject=tpl["subject"],
                    preheader=tpl["preheader"],
                    html_body=tpl["html_body"],
                    text_body=tpl["text_body"],
                    is_active=True,
                )
            )
            created = True
    if created:
        await db.flush()
    rows = (await db.execute(select(CustomerEmailTemplate).order_by(CustomerEmailTemplate.id))).scalars().all()
    return list(rows)


async def is_email_suppressed(db: AsyncSession, email: str) -> bool:
    clean = (email or "").strip().lower()
    if not clean:
        return True
    row = (
        await db.execute(select(CustomerEmailSuppression.id).where(func.lower(CustomerEmailSuppression.email) == clean))
    ).scalar_one_or_none()
    return row is not None


async def is_user_eligible_for_category(db: AsyncSession, user: User, category: str) -> tuple[bool, str]:
    cat = (category or "marketing").strip().lower()
    if not user.is_active:
        return False, "account_suspended"
    if cat == "transactional":
        return True, ""
    if await is_email_suppressed(db, user.email):
        return False, "suppressed"
    if cat == "onboarding":
        if not getattr(user, "lifecycle_opt_in", True):
            return False, "lifecycle_opted_out"
        return True, ""
    # Marketing / product_update requires explicit opt-in and non-unsubscribed state.
    if not getattr(user, "marketing_opt_in", False) or getattr(user, "marketing_unsubscribed_at", None) is not None:
        return False, "not_opted_in"
    return True, ""


def _render_user_message(
    user: User,
    *,
    subject_tpl: str,
    preheader_tpl: str,
    html_tpl: str,
    text_tpl: str,
    category: str,
    campaign_id: int | None = None,
    extra_vars: dict[str, Any] | None = None,
) -> tuple[str, str, str, str | None]:
    app_url = get_trusted_base_url()
    full_name = (getattr(user, "full_name", None) or user.username or user.email.split("@")[0]).strip()
    variables = {
        "full_name": _html.escape(full_name),
        "first_name": _html.escape(full_name.split()[0] if full_name else "there"),
        "email": _html.escape(user.email),
        "app_url": app_url,
        "support_email": SUPPORT_EMAIL,
        **(extra_vars or {}),
    }
    subject = _render_vars(subject_tpl, variables)
    preheader = _render_vars(preheader_tpl, variables)
    raw_body_html = _render_vars(html_tpl, variables)
    unsub_url: str | None = None
    if category != "transactional":
        tok = make_email_unsubscribe_token(user.email, user.id, campaign_id=campaign_id)
        unsub_url = f"{app_url}/api/email/unsubscribe?token={tok}"
    rendered_html = render_branded_email_html(
        title=subject,
        body_html=raw_body_html,
        preheader=preheader,
        cta_url=app_url,
        unsubscribe_url=unsub_url,
    )
    raw_text = _render_vars(text_tpl or re.sub(r"<[^>]+>", " ", raw_body_html), variables)
    if unsub_url:
        raw_text += f"\n\nUnsubscribe: {unsub_url}"
    return subject, rendered_html, raw_text, unsub_url


async def enqueue_lifecycle_email(
    db: AsyncSession,
    *,
    user: User,
    template_key: str,
    dedupe_key: str | None = None,
    send_immediately: bool = True,
    extra_vars: dict[str, Any] | None = None,
) -> CustomerEmailDelivery | None:
    """Queue (and optionally dispatch) a branded lifecycle email with dedupe safety."""
    await ensure_default_templates(db)
    tpl = (
        await db.execute(select(CustomerEmailTemplate).where(CustomerEmailTemplate.key == template_key))
    ).scalar_one_or_none()
    if tpl is None:
        return None

    eligible, reason = await is_user_eligible_for_category(db, user, tpl.category)
    if not eligible:
        log.info("Lifecycle email %s skipped for %s (%s)", template_key, mask_email(user.email), reason)
        return None

    subject, html_body, text_body, unsub_url = _render_user_message(
        user,
        subject_tpl=tpl.subject,
        preheader_tpl=tpl.preheader,
        html_tpl=tpl.html_body,
        text_tpl=tpl.text_body,
        category=tpl.category,
        extra_vars=extra_vars,
    )

    delivery = CustomerEmailDelivery(
        user_id=user.id,
        recipient_email=user.email,
        event_key=template_key,
        category=tpl.category,
        dedupe_key=dedupe_key,
        status="queued",
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        provider=resolve_customer_email_provider(),
        created_at=time_provider.utcnow(),
        updated_at=time_provider.utcnow(),
    )
    try:
        async with db.begin_nested():
            db.add(delivery)
            await db.flush()
    except IntegrityError:
        log.debug("Duplicate lifecycle email skipped (dedupe_key=%s)", dedupe_key)
        return None

    if send_immediately:
        res = await asyncio.to_thread(
            send_provider_email_sync,
            to_email=user.email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            unsubscribe_url=unsub_url,
        )
        now = time_provider.utcnow()
        delivery.attempts += 1
        delivery.provider = res.provider
        delivery.updated_at = now
        if res.ok:
            delivery.status = "sent"
            delivery.sent_at = now
            delivery.provider_message_id = res.message_id
            delivery.last_error = ""
        elif res.transient and delivery.attempts < delivery.max_attempts:
            delivery.status = "queued"
            delivery.next_retry_at = now + timedelta(minutes=2)
            delivery.last_error = res.error
        else:
            delivery.status = "failed"
            delivery.last_error = res.error
        await db.flush()

    return delivery


async def select_segment_recipients(
    db: AsyncSession,
    *,
    segment: str,
    category: str,
) -> list[User]:
    """Select eligible workspace customers for a segment while respecting consent & suppressions."""
    now = time_provider.utcnow()
    rows = list((await db.execute(select(User).order_by(User.id))).scalars().all())
    out: list[User] = []
    for u in rows:
        if is_super_admin(u):
            continue
        eligible, _reason = await is_user_eligible_for_category(db, u, category)
        if not eligible:
            continue
        tier = (getattr(u, "plan_tier", "trial") or "trial").lower()
        exp = getattr(u, "plan_expires_at", None)
        is_expired = tier == "expired" or (exp is not None and now > exp)
        if segment == "eligible_all":
            out.append(u)
        elif segment == "trial":
            if tier == "trial" and not is_expired:
                out.append(u)
        elif segment == "paid":
            if tier in ("monthly", "yearly", "mega_3yr") and not is_expired:
                out.append(u)
        elif segment == "expired":
            if is_expired:
                out.append(u)
        elif segment == "recent":
            if u.created_at and u.created_at >= now - timedelta(days=7):
                out.append(u)
        elif segment == "inactive":
            last_act = getattr(u, "last_activity_at", None) or getattr(u, "last_login_at", None) or u.created_at
            if last_act and last_act <= now - timedelta(days=14):
                out.append(u)
    return out


async def enqueue_campaign_deliveries(db: AsyncSession, campaign: CustomerEmailCampaign) -> int:
    recipients = await select_segment_recipients(db, segment=campaign.segment, category=campaign.category)
    now = time_provider.utcnow()
    queued = 0
    for u in recipients:
        dedupe = f"camp:{campaign.id}:u:{u.id}"
        subject, html_body, text_body, _unsub = _render_user_message(
            u,
            subject_tpl=campaign.subject,
            preheader_tpl=campaign.preheader,
            html_tpl=campaign.html_body,
            text_tpl=campaign.text_body,
            category=campaign.category,
            campaign_id=campaign.id,
        )
        delivery = CustomerEmailDelivery(
            campaign_id=campaign.id,
            user_id=u.id,
            recipient_email=u.email,
            event_key=f"campaign_{campaign.id}",
            category=campaign.category,
            dedupe_key=dedupe,
            status="queued",
            next_retry_at=None,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            provider=resolve_customer_email_provider(),
            created_at=now,
            updated_at=now,
        )
        try:
            async with db.begin_nested():
                db.add(delivery)
                await db.flush()
            queued += 1
        except IntegrityError:
            continue

    campaign.total_targeted = max(int(campaign.total_targeted or 0), queued)
    campaign.started_at = campaign.started_at or now
    campaign.status = "sending" if queued > 0 else "sent"
    if queued == 0:
        campaign.completed_at = now
    campaign.updated_at = now
    await db.flush()
    return queued


async def process_customer_email_queue(db: AsyncSession, *, batch_limit: int = 25) -> dict[str, int]:
    """Process due scheduled marketing campaigns and queued/retry customer email deliveries."""
    now = time_provider.utcnow()

    # 1. Trigger due scheduled campaigns
    due_campaigns = list(
        (
            await db.execute(
                select(CustomerEmailCampaign).where(
                    CustomerEmailCampaign.status == "scheduled",
                    CustomerEmailCampaign.scheduled_at.isnot(None),
                    CustomerEmailCampaign.scheduled_at <= now,
                )
            )
        ).scalars().all()
    )
    campaigns_triggered = 0
    for camp in due_campaigns:
        await enqueue_campaign_deliveries(db, camp)
        campaigns_triggered += 1

    # 2. Dispatch queued deliveries (up to batch_limit per tick for gentle rate limiting)
    deliveries = list(
        (
            await db.execute(
                select(CustomerEmailDelivery)
                .where(
                    CustomerEmailDelivery.status == "queued",
                    (CustomerEmailDelivery.next_retry_at.is_(None)) | (CustomerEmailDelivery.next_retry_at <= now),
                )
                .order_by(CustomerEmailDelivery.id.asc())
                .limit(batch_limit)
            )
        ).scalars().all()
    )

    sent = 0
    retried = 0
    failed = 0
    suppressed = 0
    affected_campaigns: set[int] = set()

    for d in deliveries:
        if d.campaign_id:
            affected_campaigns.add(d.campaign_id)
        if d.category != "transactional" and await is_email_suppressed(db, d.recipient_email):
            d.status = "suppressed"
            d.last_error = "Recipient suppressed or unsubscribed"
            d.updated_at = now
            suppressed += 1
            continue

        unsub_url: str | None = None
        if d.category != "transactional":
            tok = make_email_unsubscribe_token(d.recipient_email, d.user_id, campaign_id=d.campaign_id)
            unsub_url = f"{get_trusted_base_url()}/api/email/unsubscribe?token={tok}"

        res = await asyncio.to_thread(
            send_provider_email_sync,
            to_email=d.recipient_email,
            subject=d.subject,
            html_body=d.html_body,
            text_body=d.text_body,
            unsubscribe_url=unsub_url,
        )
        d.attempts = int(d.attempts or 0) + 1
        d.provider = res.provider
        d.updated_at = now
        if res.ok:
            d.status = "sent"
            d.sent_at = now
            d.provider_message_id = res.message_id
            d.last_error = ""
            sent += 1
        elif res.transient and d.attempts < int(d.max_attempts or 3):
            backoff_mins = 2 * (3 ** (d.attempts - 1))
            d.status = "queued"
            d.next_retry_at = now + timedelta(minutes=backoff_mins)
            d.last_error = res.error
            retried += 1
        else:
            d.status = "failed"
            d.last_error = res.error
            failed += 1

    # 3. Update campaign aggregate counters
    for cid in affected_campaigns:
        camp = await db.get(CustomerEmailCampaign, cid)
        if camp is None:
            continue
        counts_rows = (
            await db.execute(
                select(CustomerEmailDelivery.status, func.count())
                .where(CustomerEmailDelivery.campaign_id == cid)
                .group_by(CustomerEmailDelivery.status)
            )
        ).all()
        counts = {st: int(cnt) for st, cnt in counts_rows}
        camp.sent_count = counts.get("sent", 0)
        camp.failed_count = counts.get("failed", 0)
        camp.bounce_count = counts.get("bounced", 0)
        camp.complaint_count = counts.get("complained", 0)
        if counts.get("queued", 0) == 0 and counts.get("sending", 0) == 0:
            camp.status = "sent"
            camp.completed_at = camp.completed_at or now
        camp.updated_at = now

    await db.commit()
    return {
        "campaigns_triggered": campaigns_triggered,
        "sent": sent,
        "retried": retried,
        "failed": failed,
        "suppressed": suppressed,
    }


async def run_customer_email_automation_job() -> None:
    """APScheduler background job for scheduled email campaigns and retry queue."""
    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        try:
            await process_customer_email_queue(db)
        except Exception:
            log.exception("Customer email automation worker failed cleanly without affecting core sending")
