"""Shared transactional SMTP email helper for billing and account security."""
from __future__ import annotations

import asyncio
import base64
import html as _html
import logging
import os
import smtplib
import socket
import ssl
from email.message import EmailMessage

import httpx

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


def _parse_bool_env(raw: str | None) -> bool | None:
    if raw is None or not raw.strip():
        return None
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    return None


def smtp_transport_settings(*, prefer_auth: bool = False) -> dict[str, object]:
    """Resolve transactional SMTP settings from env vars (AUTH_SMTP_* / BILLING_SMTP_* / SMTP_*)."""
    prefixes = ("AUTH_SMTP", "BILLING_SMTP", "SMTP") if prefer_auth else ("BILLING_SMTP", "SMTP")
    host = _first_env(*(f"{p}_HOST" for p in prefixes), default="smtp.gmail.com")
    port_raw = _first_env(*(f"{p}_PORT" for p in prefixes), default="587")
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    secure_flag = None
    for p in prefixes:
        parsed = _parse_bool_env(os.getenv(f"{p}_SECURE"))
        if parsed is not None:
            secure_flag = parsed
            break
    use_ssl = bool(secure_flag) if secure_flag is not None else (port == 465)
    if port == 465:
        use_ssl = True
    user = _first_env(*(f"{p}_USER" for p in prefixes))
    password_keys: list[str] = []
    for p in prefixes:
        password_keys.extend((f"{p}_PASSWORD", f"{p}_PASS"))
    password = _first_env(*password_keys)
    sender = _first_env(*(f"{p}_FROM" for p in prefixes), default=(user or SUPPORT_EMAIL))
    from_name = _first_env(*(f"{p}_FROM_NAME" for p in prefixes), default="")
    return {
        "host": host,
        "port": port,
        "use_ssl": use_ssl,
        "user": user,
        "password": password,
        "sender": sender,
        "from_name": from_name,
    }


def smtp_transport_config(*, prefer_auth: bool = False) -> tuple[str, int, str, str, str]:
    """Resolve transactional SMTP settings tuple (host, port, user, password, sender)."""
    cfg = smtp_transport_settings(prefer_auth=prefer_auth)
    return (
        str(cfg["host"]),
        int(cfg["port"]),
        str(cfg["user"]),
        str(cfg["password"]),
        str(cfg["sender"]),
    )


def _has_http_transactional_provider() -> bool:
    return bool(
        (os.getenv("RESEND_API_KEY") or "").strip()
        or (os.getenv("BREVO_API_KEY") or "").strip()
        or (os.getenv("SENDGRID_API_KEY") or "").strip()
    )


def missing_smtp_config_keys(*, prefer_auth: bool = False) -> list[str]:
    """Return missing delivery configuration items when transactional email cannot send."""
    if _has_http_transactional_provider():
        return []
    _host, _port, user, password, _sender = smtp_transport_config(prefer_auth=prefer_auth)
    missing: list[str] = []
    if not user:
        missing.append("SMTP_USER (or BILLING_SMTP_USER / AUTH_SMTP_USER)")
    if not password:
        missing.append("SMTP_PASSWORD / SMTP_PASS (or BILLING_SMTP_PASSWORD / AUTH_SMTP_PASSWORD)")
    return missing


def _send_via_http_provider_sync(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    from_name: str,
    from_addr: str,
    reply_to: str,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> bool | None:
    """Try Resend / Brevo / SendGrid over HTTPS port 443 when configured.

    Returns True on delivery, False if configured provider rejected/errored, or None
    if no HTTPS provider API key is present.
    """
    explicit = (os.getenv("CUSTOMER_EMAIL_PROVIDER") or os.getenv("EMAIL_PROVIDER") or "").strip().lower()
    order: list[str] = []
    if explicit in ("resend", "brevo", "sendgrid"):
        order.append(explicit)
    for k, name in (("RESEND_API_KEY", "resend"), ("BREVO_API_KEY", "brevo"), ("SENDGRID_API_KEY", "sendgrid")):
        if (os.getenv(k) or "").strip() and name not in order:
            order.append(name)
    if not order:
        return None

    clean_attachments = [(fn, data, mime) for fn, data, mime in (attachments or []) if fn and data]

    for prov in order:
        try:
            if prov == "resend":
                api_key = (os.getenv("RESEND_API_KEY") or "").strip()
                payload: dict[str, object] = {
                    "from": f"{from_name} <{from_addr}>",
                    "to": [to_email],
                    "reply_to": reply_to,
                    "subject": subject,
                    "html": html_body,
                    "text": text_body,
                }
                if clean_attachments:
                    payload["attachments"] = [
                        {"filename": fn, "content": base64.b64encode(data).decode("ascii")}
                        for fn, data, _mime in clean_attachments
                    ]
                with httpx.Client(timeout=20.0) as client:
                    r = client.post(
                        "https://api.resend.com/emails",
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json=payload,
                    )
                if 200 <= r.status_code < 300:
                    return True
                log.warning("Resend transactional email failed (%s): %s", r.status_code, r.text[:200])
            elif prov == "brevo":
                api_key = (os.getenv("BREVO_API_KEY") or "").strip()
                payload = {
                    "sender": {"name": from_name, "email": from_addr},
                    "to": [{"email": to_email}],
                    "replyTo": {"email": reply_to, "name": from_name},
                    "subject": subject,
                    "htmlContent": html_body,
                    "textContent": text_body,
                }
                if clean_attachments:
                    payload["attachment"] = [
                        {"name": fn, "content": base64.b64encode(data).decode("ascii")}
                        for fn, data, _mime in clean_attachments
                    ]
                with httpx.Client(timeout=20.0) as client:
                    r = client.post(
                        "https://api.brevo.com/v3/smtp/email",
                        headers={"api-key": api_key, "Content-Type": "application/json"},
                        json=payload,
                    )
                if 200 <= r.status_code < 300:
                    return True
                log.warning("Brevo transactional email failed (%s): %s", r.status_code, r.text[:200])
            elif prov == "sendgrid":
                api_key = (os.getenv("SENDGRID_API_KEY") or "").strip()
                payload = {
                    "personalizations": [{"to": [{"email": to_email}]}],
                    "from": {"email": from_addr, "name": from_name},
                    "reply_to": {"email": reply_to, "name": from_name},
                    "subject": subject,
                    "content": [
                        {"type": "text/plain", "value": text_body},
                        {"type": "text/html", "value": html_body},
                    ],
                }
                if clean_attachments:
                    payload["attachments"] = [
                        {
                            "content": base64.b64encode(data).decode("ascii"),
                            "filename": fn,
                            "type": mime or "application/pdf",
                            "disposition": "attachment",
                        }
                        for fn, data, mime in clean_attachments
                    ]
                with httpx.Client(timeout=20.0) as client:
                    r = client.post(
                        "https://api.sendgrid.com/v3/mail/send",
                        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                        json=payload,
                    )
                if 200 <= r.status_code < 300:
                    return True
                log.warning("SendGrid transactional email failed (%s): %s", r.status_code, r.text[:200])
        except Exception as exc:
            log.warning("%s transactional request error to %s: %s", prov, mask_email(to_email), exc)
    return False


class _IPv4SMTP(smtplib.SMTP):
    """SMTP client that prefers IPv4 addresses to avoid broken Docker IPv6 routes."""

    def _get_socket(self, host, port, timeout):
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            return super()._get_socket(host, port, timeout)
        last_err: Exception | None = None
        for af, socktype, proto, _canonname, sa in infos:
            sock = None
            try:
                sock = socket.socket(af, socktype, proto)
                if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    sock.settimeout(timeout)
                sock.connect(sa)
                return sock
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        if last_err is not None:
            raise last_err
        return super()._get_socket(host, port, timeout)


class _IPv4SMTPSSL(smtplib.SMTP_SSL):
    """SMTP_SSL client that prefers IPv4 addresses to avoid broken Docker IPv6 routes."""

    def _get_socket(self, host, port, timeout):
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if not infos:
            return super()._get_socket(host, port, timeout)
        last_err: Exception | None = None
        for af, socktype, proto, _canonname, sa in infos:
            sock = None
            try:
                sock = socket.socket(af, socktype, proto)
                if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                    sock.settimeout(timeout)
                sock.connect(sa)
                return self.context.wrap_socket(sock, server_hostname=self._host or host)
            except OSError as exc:
                last_err = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
        if last_err is not None:
            raise last_err
        return super()._get_socket(host, port, timeout)


def get_trusted_base_url() -> str:
    """Return the server-configured trusted BASE_URL (never derived from Host headers)."""
    return _normalize_base_url(getattr(settings, "base_url", "") or os.getenv("BASE_URL", ""))


def send_smtp_html_email_sync(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    from_name: str = "SellGym",
    reply_to: str = SUPPORT_EMAIL,
    inline_images: list[tuple[str, bytes, str]] | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
    prefer_auth: bool = False,
) -> bool:
    """Send a multipart plain-text + HTML email via configured transactional SMTP."""
    cfg = smtp_transport_settings(prefer_auth=prefer_auth)
    host = str(cfg["host"])
    port = int(cfg["port"])
    use_ssl = bool(cfg["use_ssl"])
    smtp_user = str(cfg["user"])
    smtp_password = str(cfg["password"])
    from_addr = (os.getenv("CUSTOMER_EMAIL_FROM") or str(cfg["sender"]) or SUPPORT_EMAIL).strip()
    configured_from_name = str(cfg["from_name"] or "").strip() or from_name

    # Prefer HTTPS transactional providers (port 443) when configured — works
    # reliably on PaaS hosts (such as Render Free) where outbound SMTP is blocked.
    if not inline_images:
        http_sent = _send_via_http_provider_sync(
            to_email=to_email,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            from_name=configured_from_name,
            from_addr=from_addr,
            reply_to=reply_to,
            attachments=attachments,
        )
        if http_sent is True:
            return True

    missing = []
    if not smtp_user:
        missing.append("SMTP_USER")
    if not smtp_password:
        missing.append("SMTP_PASSWORD/SMTP_PASS")
    if missing:
        log.error(
            "Transactional email NOT sent — missing SMTP/HTTPS configuration (%s): to=%s subject=%s",
            ", ".join(missing),
            mask_email(to_email),
            subject,
        )
        return False

    msg = EmailMessage()
    msg["From"] = f"{configured_from_name} <{from_addr}>"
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
        if use_ssl or port == 465:
            with _IPv4SMTPSSL(host, port, timeout=15, context=ctx) as client:
                client.login(smtp_user, smtp_password)
                client.send_message(msg)
        else:
            with _IPv4SMTP(host, port, timeout=15) as client:
                client.ehlo()
                client.starttls(context=ctx)
                client.ehlo()
                client.login(smtp_user, smtp_password)
                client.send_message(msg)
        return True
    except Exception as exc:
        log.warning(
            "Failed sending transactional email via SMTP (%s:%s) to %s: %s "
            "(Note: Render Free blocks outbound SMTP ports 25/465/587; set BREVO_API_KEY or RESEND_API_KEY for HTTPS port 443 delivery)",
            host,
            port,
            mask_email(to_email),
            exc,
        )
        return False


async def send_password_otp_email(
    *,
    to_email: str,
    otp_code: str,
    expires_minutes: int = 15,
    purpose: str = "forgot_password",
) -> bool:
    """Send a 6-digit OTP verification code over transactional SMTP for password reset/update."""
    safe_email = _html.escape(to_email)
    safe_otp = _html.escape(otp_code)
    action_label = "update your SellGym password" if purpose == "update_password" else "reset your SellGym password"
    subject = f"Your SellGym verification code: {otp_code}"
    text_body = (
        f"SellGym Password Verification Code\n\n"
        f"Use this 6-digit OTP to {action_label} for {to_email}:\n\n"
        f"OTP Code: {otp_code}\n\n"
        f"This code expires in {expires_minutes} minutes and can only be used once.\n"
        "If you did not request this, you can safely ignore this email.\n\n"
        f"Support: {SUPPORT_EMAIL}\n"
    )
    html_body = (
        "<!doctype html><html><body style=\"margin:0;padding:24px;background:#f8fafc;"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;\">"
        "<div style=\"max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;"
        "border-radius:16px;overflow:hidden;\">"
        "<div style=\"background:#062056;padding:22px 28px;color:#ffffff;\">"
        "<div style=\"font-size:20px;font-weight:700;letter-spacing:-0.01em;\">"
        "sell<span style=\"color:#84F500;\">G</span>ym</div>"
        "<div style=\"font-size:12px;color:#cbd5e1;margin-top:4px;\">Account Security Verification</div>"
        "</div>"
        "<div style=\"padding:28px;\">"
        "<h1 style=\"margin:0 0 12px;font-size:20px;color:#062056;\">Your 6-digit verification OTP</h1>"
        f"<p style=\"margin:0 0 16px;font-size:14px;line-height:1.6;color:#334155;\">"
        f"Enter the verification code below to {action_label} for <strong>{safe_email}</strong>:</p>"
        "<div style=\"margin:20px 0;padding:18px;background:#f1f5f9;border:1px dashed #94a3b8;border-radius:12px;text-align:center;\">"
        f"<span style=\"font-size:32px;font-weight:800;letter-spacing:8px;color:#062056;font-family:monospace;\">{safe_otp}</span>"
        "</div>"
        f"<p style=\"margin:0 0 18px;font-size:13px;line-height:1.6;color:#475569;\">"
        f"This OTP expires in <strong>{expires_minutes} minutes</strong> and works only once.</p>"
        "<hr style=\"border:none;border-top:1px solid #e2e8f0;margin:20px 0;\"/>"
        "<p style=\"margin:0;font-size:12px;line-height:1.5;color:#64748b;\">"
        "If you did not request this code, ignore this email — your password will remain unchanged. "
        f"Need help? Email <a href=\"mailto:{SUPPORT_EMAIL}\" style=\"color:#062056;\">{SUPPORT_EMAIL}</a>.</p>"
        "</div></div></body></html>"
    )
    return await asyncio.to_thread(
        send_smtp_html_email_sync,
        to_email=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        from_name="SellGym",
        prefer_auth=True,
    )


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
