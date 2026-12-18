"""Shared transactional SMTP email helper for billing and account security."""
from __future__ import annotations

import asyncio
import html as _html
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

from app.settings_manager import _normalize_base_url, settings

log = logging.getLogger("quickly.transactional_email")

SUPPORT_EMAIL = "shaileshvpatel18@gmail.com"


def mask_email(address: str) -> str:
    """Mask an email address for safe operational logs."""
    addr = (address or "").strip()
    local, sep, domain = addr.partition("@")
    if not sep:
        return "***"
    prefix = local[:2] if len(local) > 2 else local[:1]
    return f"{prefix}***@{domain}"


def _first_env(*names: str, default: str = "") -> str:
    for name in names:
        val = (os.getenv(name) or "").strip()
        if val:
            return val
    return default


def smtp_transport_config(*, prefer_auth: bool = False) -> tuple[str, int, str, str, str]:
    """Resolve transactional SMTP settings from env vars (AUTH_SMTP_* / BILLING_SMTP_* / SMTP_*)."""
    prefixes = ("AUTH_SMTP", "BILLING_SMTP", "SMTP") if prefer_auth else ("BILLING_SMTP", "SMTP")
    host = _first_env(*(f"{p}_HOST" for p in prefixes), default="smtp.gmail.com")
    port_raw = _first_env(*(f"{p}_PORT" for p in prefixes), default="587")
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    user = _first_env(*(f"{p}_USER" for p in prefixes))
    password = _first_env(*(f"{p}_PASSWORD" for p in prefixes))
    sender = _first_env(*(f"{p}_FROM" for p in prefixes), default=(user or SUPPORT_EMAIL))
    return host, port, user, password, sender


def missing_smtp_config_keys(*, prefer_auth: bool = False) -> list[str]:
    """Return missing SMTP configuration items when transactional email cannot send."""
    _host, _port, user, password, _sender = smtp_transport_config(prefer_auth=prefer_auth)
    missing: list[str] = []
    if not user:
        missing.append("SMTP_USER (or BILLING_SMTP_USER / AUTH_SMTP_USER)")
    if not password:
        missing.append("SMTP_PASSWORD (or BILLING_SMTP_PASSWORD / AUTH_SMTP_PASSWORD)")
    return missing


def get_trusted_base_url() -> str:
    """Return the server-configured trusted BASE_URL (never derived from Host headers)."""
    return _normalize_base_url(getattr(settings, "base_url", "") or os.getenv("BASE_URL", ""))


def send_smtp_html_email_sync(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    from_name: str = "sellGym",
    reply_to: str = SUPPORT_EMAIL,
    inline_images: list[tuple[str, bytes, str]] | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
    prefer_auth: bool = False,
) -> bool:
    """Send a multipart plain-text + HTML email via configured transactional SMTP."""
    host, port, smtp_user, smtp_password, from_addr = smtp_transport_config(prefer_auth=prefer_auth)
    missing = []
    if not smtp_user:
        missing.append("SMTP_USER")
    if not smtp_password:
        missing.append("SMTP_PASSWORD")
    if missing:
        log.error(
            "Transactional email NOT sent — missing SMTP configuration (%s): to=%s subject=%s",
            ", ".join(missing),
            mask_email(to_email),
            subject,
        )
        return False

    msg = EmailMessage()
    msg["From"] = f"{from_name} <{from_addr}>"
    msg["To"] = to_email
    msg["Reply-To"] = reply_to
    msg["Subject"] = subject
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if inline_images:
        html_part = msg.get_payload()[1]
        for cid, data, subtype in inline_images:
            if data:
                html_part.add_related(data, maintype="image", subtype=subtype, cid=f"<{cid}>")

    if attachments:
        for filename, data, mime in attachments:
            maintype, _, subtype = mime.partition("/")
            msg.add_attachment(
                data,
                maintype=maintype or "application",
                subtype=subtype or "pdf",
                filename=filename,
            )

    ctx = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=ctx) as client:
                client.login(smtp_user, smtp_password)
                client.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as client:
                client.ehlo()
                client.starttls(context=ctx)
                client.ehlo()
                client.login(smtp_user, smtp_password)
                client.send_message(msg)
        return True
    except Exception as exc:
        log.warning("Failed sending transactional email to %s: %s", mask_email(to_email), exc)
        return False


async def send_password_reset_email(
    *,
    to_email: str,
    reset_url: str,
    expires_minutes: int = 20,
) -> bool:
    """Send a password reset link email over transactional SMTP."""
    safe_url = _html.escape(reset_url, quote=True)
    safe_email = _html.escape(to_email)
    subject = "Reset your sellGym password"
    text_body = (
        "Reset your sellGym password\n\n"
        f"We received a request to reset the password for your sellGym account ({to_email}).\n\n"
        f"Reset link (expires in {expires_minutes} minutes, single use):\n"
        f"{reset_url}\n\n"
        "If you did not request a password reset, you can safely ignore this email. "
        "Your password will remain unchanged.\n\n"
        f"Need help? Contact {SUPPORT_EMAIL}\n"
    )
    html_body = (
        "<!doctype html><html><body style=\"margin:0;padding:24px;background:#f8fafc;"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;\">"
        "<div style=\"max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
        "border-radius:16px;overflow:hidden;\">"
        "<div style=\"background:#062056;padding:22px 28px;color:#ffffff;\">"
        "<div style=\"font-size:20px;font-weight:700;letter-spacing:-0.01em;\">"
        "sell<span style=\"color:#84F500;\">Gym</span></div>"
        "<div style=\"font-size:12px;color:#cbd5e1;margin-top:4px;\">Account Security</div>"
        "</div>"
        "<div style=\"padding:28px;\">"
        "<h1 style=\"margin:0 0 12px;font-size:20px;color:#062056;\">Reset your password</h1>"
        f"<p style=\"margin:0 0 16px;font-size:14px;line-height:1.6;color:#334155;\">"
        f"We received a request to reset the password for <strong>{safe_email}</strong>.</p>"
        f"<p style=\"margin:0 0 22px;font-size:14px;line-height:1.6;color:#334155;\">"
        f"Click the button below to choose a new password. This link expires in "
        f"<strong>{expires_minutes} minutes</strong> and can only be used once.</p>"
        f"<p style=\"margin:0 0 24px;\">"
        f"<a href=\"{safe_url}\" style=\"display:inline-block;background:#84F500;color:#062056;"
        "font-weight:700;font-size:14px;text-decoration:none;padding:12px 22px;border-radius:10px;\">"
        "Reset Password</a></p>"
        "<p style=\"margin:0 0 8px;font-size:12px;color:#64748b;\">"
        "If the button doesn't work, copy and paste this link into your browser:</p>"
        f"<p style=\"margin:0 0 20px;font-size:12px;word-break:break-all;color:#0f172a;\">{safe_url}</p>"
        "<hr style=\"border:none;border-top:1px solid #e2e8f0;margin:20px 0;\"/>"
        "<p style=\"margin:0;font-size:12px;line-height:1.5;color:#64748b;\">"
        "If you did not request a password reset, no further action is required and your password remains unchanged. "
        f"Questions? Reply to <a href=\"mailto:{SUPPORT_EMAIL}\" style=\"color:#062056;\">{SUPPORT_EMAIL}</a>.</p>"
        "</div></div></body></html>"
    )
    return await asyncio.to_thread(
        send_smtp_html_email_sync,
        to_email=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        from_name="sellGym Security",
        prefer_auth=True,
    )


async def send_password_changed_email(*, to_email: str) -> bool:
    """Send a security confirmation notice after a user's password is changed."""
    safe_email = _html.escape(to_email)
    subject = "Your sellGym password was changed"
    text_body = (
        f"Your sellGym password for {to_email} was just changed.\n\n"
        "All existing active sessions have been signed out for your security.\n\n"
        f"If you did not make this change, please contact {SUPPORT_EMAIL} immediately.\n"
    )
    html_body = (
        "<!doctype html><html><body style=\"margin:0;padding:24px;background:#f8fafc;"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;\">"
        "<div style=\"max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
        "border-radius:16px;overflow:hidden;\">"
        "<div style=\"background:#062056;padding:22px 28px;color:#ffffff;\">"
        "<div style=\"font-size:20px;font-weight:700;\">sell<span style=\"color:#84F500;\">Gym</span></div>"
        "<div style=\"font-size:12px;color:#cbd5e1;margin-top:4px;\">Account Security</div>"
        "</div>"
        "<div style=\"padding:28px;\">"
        "<h1 style=\"margin:0 0 12px;font-size:20px;color:#062056;\">Password updated</h1>"
        f"<p style=\"margin:0 0 14px;font-size:14px;line-height:1.6;color:#334155;\">"
        f"The password for <strong>{safe_email}</strong> was successfully reset. "
        "All previous active sessions have been signed out.</p>"
        f"<p style=\"margin:0;font-size:13px;line-height:1.6;color:#64748b;\">"
        f"If you did not authorize this change, contact us immediately at "
        f"<a href=\"mailto:{SUPPORT_EMAIL}\" style=\"color:#062056;\">{SUPPORT_EMAIL}</a>.</p>"
        "</div></div></body></html>"
    )
    return await asyncio.to_thread(
        send_smtp_html_email_sync,
        to_email=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        from_name="sellGym Security",
        prefer_auth=True,
    )
