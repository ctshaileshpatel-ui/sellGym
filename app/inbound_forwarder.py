"""Scalable original-MIME relay forwarding for dual delivery to Client Gmail + Unibox.

When a prospect replies to ``r+<token>@reply.sellgym.in``, Cloudflare Workers
forwards the full RFC-822 MIME payload to SellGym's backend. After resolving the
cryptographic token strictly from DB (never trusting inbound headers), this
module delivers the original incoming email (original Subject, Reply-To
pointing directly to the prospect, original HTML & plain text, all original
attachments & inline CIDs, plus threading headers) to the client's verified
Gmail inbox over scalable HTTPS relays (Brevo, Resend, SendGrid, Cloudflare
Email Sending) or authenticated SMTP — bypassing Cloudflare Email Routing's
200-destination account cap and avoiding any additional Gmail OAuth scopes.
"""
from __future__ import annotations

import asyncio
import base64
import html as _html
import json
import logging
import os
import ssl
import zlib
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.inbound_providers import NormalizedInboundEmail, extract_raw_mime_forwarding_parts
from app.models import GmailAccount, InboundForwardOutbox, InboundWebhookEvent, Inbox, ReplyRoutingToken
from app.time import utcnow
from app.transactional_email import (
    SUPPORT_EMAIL,
    _IPv4SMTP,
    _IPv4SMTPSSL,
    mask_email,
    smtp_transport_config,
    smtp_transport_settings,
)

log = logging.getLogger("quickly.inbound_forwarder")


@dataclass
class ForwardDeliveryResult:
    ok: bool
    provider: str
    message_id: str = ""
    error: str = ""
    transient: bool = True


def _sanitize_header_text(val: str | None, max_len: int = 240) -> str:
    cleaned = " ".join((val or "").replace("\r", " ").replace("\n", " ").split())
    return cleaned[:max_len]


def _cloudflare_email_sending_enabled() -> bool:
    flag = os.getenv("CLOUDFLARE_EMAIL_SENDING_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")
    acct = bool((os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip())
    tok = bool((os.getenv("CLOUDFLARE_API_TOKEN") or "").strip())
    return flag and acct and tok


def resolve_forward_provider() -> str:
    """Resolve the active scalable forwarding transport (never customer Gmail read scopes)."""
    explicit = (
        os.getenv("SELLGYM_FORWARD_PROVIDER")
        or os.getenv("CUSTOMER_EMAIL_PROVIDER")
        or os.getenv("EMAIL_PROVIDER")
        or ""
    ).strip().lower()
    if explicit in ("brevo", "resend", "sendgrid", "cloudflare_email", "smtp"):
        return explicit
    if (os.getenv("BREVO_API_KEY") or "").strip():
        return "brevo"
    if (os.getenv("RESEND_API_KEY") or "").strip():
        return "resend"
    if (os.getenv("SENDGRID_API_KEY") or "").strip():
        return "sendgrid"
    if _cloudflare_email_sending_enabled():
        return "cloudflare_email"
    return "smtp"


def get_forward_from_email() -> str:
    _, _, _, _, smtp_sender = smtp_transport_config(prefer_auth=False)
    for val in (
        os.getenv("SELLGYM_FORWARD_FROM_EMAIL"),
        os.getenv("CUSTOMER_EMAIL_FROM"),
        smtp_sender,
        SUPPORT_EMAIL,
    ):
        if val and val.strip():
            return val.strip()
    return SUPPORT_EMAIL


def get_forward_provider_status() -> dict[str, Any]:
    """Return non-secret relay readiness metadata for System Health and UI."""
    provider = resolve_forward_provider()
    brevo_ready = bool((os.getenv("BREVO_API_KEY") or "").strip())
    resend_ready = bool((os.getenv("RESEND_API_KEY") or "").strip())
    sendgrid_ready = bool((os.getenv("SENDGRID_API_KEY") or "").strip())
    cf_ready = _cloudflare_email_sending_enabled()
    _host, _port, smtp_user, smtp_pass, _sender = smtp_transport_config(prefer_auth=False)
    smtp_ready = bool(smtp_user and smtp_pass)
    configured = (
        (provider == "brevo" and brevo_ready)
        or (provider == "resend" and resend_ready)
        or (provider == "sendgrid" and sendgrid_ready)
        or (provider == "cloudflare_email" and cf_ready)
        or (provider == "smtp" and smtp_ready)
    )
    return {
        "active_provider": provider,
        "configured": configured,
        "from_address": get_forward_from_email(),
        "providers": {
            "brevo": brevo_ready,
            "resend": resend_ready,
            "sendgrid": sendgrid_ready,
            "cloudflare_email": cf_ready,
            "smtp": smtp_ready,
        },
        "reason": "" if configured else "No HTTPS email relay (BREVO_API_KEY / RESEND_API_KEY / SENDGRID_API_KEY) or SMTP relay configured for Gmail forwarding.",
    }


def serialize_outbox_payload(
    *,
    inbound: NormalizedInboundEmail,
    outbound_message_id: str | None = None,
    original_to: str = "",
) -> str:
    """Compress structured inbound + raw MIME payload for encrypted outbox storage."""
    doc = {
        "from_email": inbound.from_email or "",
        "from_name": inbound.from_name or "",
        "subject": inbound.subject or "",
        "date_header": inbound.date_header or "",
        "rfc_message_id": inbound.rfc_message_id or "",
        "in_reply_to": inbound.in_reply_to or "",
        "references": list(inbound.references or []),
        "text_body": inbound.text_body or "",
        "html_body": inbound.raw_html_body or inbound.html_body or "",
        "recipient_candidates": list(inbound.recipient_candidates or [])[:5],
        "original_to": original_to or "",
        "outbound_message_id": outbound_message_id or "",
        "raw_mime_b64": inbound.raw_mime_b64 or "",
    }
    compressed = zlib.compress(json.dumps(doc).encode("utf-8"), level=6)
    return base64.b64encode(compressed).decode("ascii")


def deserialize_outbox_payload(encoded: str) -> dict[str, Any]:
    raw = zlib.decompress(base64.b64decode(encoded.encode("ascii")))
    data = json.loads(raw.decode("utf-8"))
    return data if isinstance(data, dict) else {}


def _build_threading_headers(
    *,
    outbound_message_id: str,
    in_reply_to: str,
    references: list[str],
    original_from: str,
    original_to: str,
    original_date: str,
    original_msg_id: str,
    event_id: int,
) -> dict[str, str]:
    headers: dict[str, str] = {
        "X-SellGym-Reply-Forward": "1",
        "X-SellGym-Inbound-Event": str(event_id),
    }
    target_reply_to = _sanitize_header_text(in_reply_to or outbound_message_id, 500)
    if target_reply_to:
        headers["In-Reply-To"] = target_reply_to

    ref_tokens: list[str] = []
    for tok in ([outbound_message_id] + list(references or []) + ([in_reply_to] if in_reply_to else [])):
        cleaned = _sanitize_header_text(tok, 300)
        if cleaned and cleaned not in ref_tokens:
            ref_tokens.append(cleaned)
    if ref_tokens:
        headers["References"] = " ".join(ref_tokens)[:900]

    if original_from:
        headers["X-SellGym-Original-From"] = _sanitize_header_text(original_from, 320)
    if original_to:
        headers["X-SellGym-Original-To"] = _sanitize_header_text(original_to, 320)
    if original_date:
        headers["X-SellGym-Original-Date"] = _sanitize_header_text(original_date, 160)
    if original_msg_id:
        headers["X-SellGym-Original-Message-ID"] = _sanitize_header_text(original_msg_id, 500)
    return headers


def _extract_forwarding_message(outbox_data: dict[str, Any]) -> dict[str, Any]:
    """Hydrate exact MIME content + binary attachments when raw MIME is present."""
    raw_mime_b64 = (outbox_data.get("raw_mime_b64") or "").strip()
    parsed_mime: dict[str, Any] = {}
    raw_mime_bytes: bytes | None = None
    if raw_mime_b64:
        try:
            raw_mime_bytes = base64.b64decode(raw_mime_b64)
            parsed_mime = extract_raw_mime_forwarding_parts(raw_mime_bytes)
        except Exception as exc:
            log.warning("Failed parsing raw MIME for Gmail forward; falling back to structured fields: %s", exc)

    from_email = _sanitize_header_text(parsed_mime.get("from_email") or outbox_data.get("from_email") or "", 320)
    from_name = _sanitize_header_text(parsed_mime.get("from_name") or outbox_data.get("from_name") or "", 160)
    subject = _sanitize_header_text(parsed_mime.get("subject") or outbox_data.get("subject") or "(no subject)", 500) or "(no subject)"
    text_body = str(parsed_mime.get("text_body") or outbox_data.get("text_body") or "").strip()
    html_body = str(parsed_mime.get("raw_html_body") or outbox_data.get("html_body") or "").strip()
    if not html_body and text_body:
        html_body = f"<pre style=\"font-family:inherit;white-space:pre-wrap;margin:0;\">{_html.escape(text_body)}</pre>"
    if not text_body and html_body:
        text_body = "(HTML email reply — view in Gmail)"

    attachments: list[dict[str, Any]] = list(parsed_mime.get("attachments") or [])
    if (
        raw_mime_bytes is not None
        and os.getenv("SELLGYM_FORWARD_ATTACH_ORIGINAL_EML", "false").strip().lower() in ("1", "true", "yes")
    ):
        attachments.append({
            "filename": "original-message.eml",
            "mime_type": "message/rfc822",
            "content_bytes": raw_mime_bytes,
            "content_id": None,
            "is_inline": False,
        })

    return {
        "from_email": from_email,
        "from_name": from_name,
        "original_to": _sanitize_header_text(parsed_mime.get("to_header") or outbox_data.get("original_to") or "", 320),
        "date_header": _sanitize_header_text(parsed_mime.get("date_header") or outbox_data.get("date_header") or "", 160),
        "rfc_message_id": _sanitize_header_text(parsed_mime.get("rfc_message_id") or outbox_data.get("rfc_message_id") or "", 500),
        "in_reply_to": _sanitize_header_text(parsed_mime.get("in_reply_to") or outbox_data.get("in_reply_to") or "", 500),
        "references": list(parsed_mime.get("references") or outbox_data.get("references") or []),
        "outbound_message_id": _sanitize_header_text(outbox_data.get("outbound_message_id") or "", 500),
        "subject": subject,
        "text_body": text_body,
        "html_body": html_body,
        "attachments": attachments,
    }


def forward_original_reply_sync(
    *,
    destination_email: str,
    event_id: int,
    outbox_data: dict[str, Any],
) -> ForwardDeliveryResult:
    """Deliver original incoming prospect reply to the client's Gmail inbox synchronously."""
    provider = resolve_forward_provider()
    relay_from_email = get_forward_from_email()
    msg = _extract_forwarding_message(outbox_data)
    prospect_email = msg["from_email"]
    prospect_name = msg["from_name"]

    if prospect_name and prospect_email:
        display_from_name = f"{prospect_name} ({prospect_email})"
    elif prospect_email:
        display_from_name = prospect_email
    else:
        display_from_name = "Prospect Reply"
    display_from_name = _sanitize_header_text(display_from_name.replace('"', ""), 180)

    original_from_header = (
        formataddr((prospect_name, prospect_email)) if (prospect_name and prospect_email) else (prospect_email or display_from_name)
    )
    reply_to_email = prospect_email or relay_from_email
    reply_to_name = prospect_name or prospect_email or display_from_name

    headers = _build_threading_headers(
        outbound_message_id=msg["outbound_message_id"],
        in_reply_to=msg["in_reply_to"],
        references=msg["references"],
        original_from=original_from_header,
        original_to=msg["original_to"],
        original_date=msg["date_header"],
        original_msg_id=msg["rfc_message_id"],
        event_id=event_id,
    )
    attachments = [
        att for att in msg["attachments"] if att.get("content_bytes")
    ]

    if provider == "brevo":
        api_key = (os.getenv("BREVO_API_KEY") or "").strip()
        if not api_key:
            return ForwardDeliveryResult(False, "brevo", error="BREVO_API_KEY not configured", transient=False)
        payload: dict[str, Any] = {
            "sender": {"name": display_from_name, "email": relay_from_email},
            "to": [{"email": destination_email}],
            "replyTo": {"email": reply_to_email, "name": reply_to_name},
            "subject": msg["subject"],
            "htmlContent": msg["html_body"],
            "textContent": msg["text_body"],
            "headers": headers,
        }
        if attachments:
            payload["attachment"] = [
                {
                    "name": str(att["filename"])[:255],
                    "content": base64.b64encode(att["content_bytes"]).decode("ascii"),
                }
                for att in attachments
            ]
        try:
            with httpx.Client(timeout=25.0) as client:
                r = client.post(
                    "https://api.brevo.com/v3/smtp/email",
                    headers={"api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                data = r.json() if r.content else {}
                return ForwardDeliveryResult(True, "brevo", message_id=str(data.get("messageId") or ""))
            transient = r.status_code >= 500 or r.status_code in (408, 429)
            return ForwardDeliveryResult(False, "brevo", error=f"Brevo HTTP {r.status_code}: {r.text[:240]}", transient=transient)
        except Exception as exc:
            return ForwardDeliveryResult(False, "brevo", error=str(exc)[:240], transient=True)

    if provider == "resend":
        api_key = (os.getenv("RESEND_API_KEY") or "").strip()
        if not api_key:
            return ForwardDeliveryResult(False, "resend", error="RESEND_API_KEY not configured", transient=False)
        payload = {
            "from": formataddr((display_from_name, relay_from_email)),
            "to": [destination_email],
            "reply_to": formataddr((reply_to_name, reply_to_email)) if prospect_email else relay_from_email,
            "subject": msg["subject"],
            "html": msg["html_body"],
            "text": msg["text_body"],
            "headers": headers,
        }
        if attachments:
            att_list: list[dict[str, Any]] = []
            for att in attachments:
                entry: dict[str, Any] = {
                    "filename": str(att["filename"])[:255],
                    "content": base64.b64encode(att["content_bytes"]).decode("ascii"),
                }
                if att.get("content_id"):
                    entry["content_id"] = str(att["content_id"])
                att_list.append(entry)
            payload["attachments"] = att_list
        try:
            with httpx.Client(timeout=25.0) as client:
                r = client.post(
                    "https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                data = r.json() if r.content else {}
                return ForwardDeliveryResult(True, "resend", message_id=str(data.get("id") or ""))
            transient = r.status_code >= 500 or r.status_code in (408, 429)
            return ForwardDeliveryResult(False, "resend", error=f"Resend HTTP {r.status_code}: {r.text[:240]}", transient=transient)
        except Exception as exc:
            return ForwardDeliveryResult(False, "resend", error=str(exc)[:240], transient=True)

    if provider == "sendgrid":
        api_key = (os.getenv("SENDGRID_API_KEY") or "").strip()
        if not api_key:
            return ForwardDeliveryResult(False, "sendgrid", error="SENDGRID_API_KEY not configured", transient=False)
        payload = {
            "personalizations": [{"to": [{"email": destination_email}]}],
            "from": {"email": relay_from_email, "name": display_from_name},
            "reply_to": {"email": reply_to_email, "name": reply_to_name},
            "subject": msg["subject"],
            "content": [
                {"type": "text/plain", "value": msg["text_body"]},
                {"type": "text/html", "value": msg["html_body"]},
            ],
            "headers": headers,
        }
        if attachments:
            att_list = []
            for att in attachments:
                entry = {
                    "filename": str(att["filename"])[:255],
                    "content": base64.b64encode(att["content_bytes"]).decode("ascii"),
                    "type": str(att.get("mime_type") or "application/octet-stream"),
                    "disposition": "inline" if att.get("is_inline") and att.get("content_id") else "attachment",
                }
                if att.get("content_id"):
                    entry["content_id"] = str(att["content_id"])
                att_list.append(entry)
            payload["attachments"] = att_list
        try:
            with httpx.Client(timeout=25.0) as client:
                r = client.post(
                    "https://api.sendgrid.com/v3/mail/send",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                return ForwardDeliveryResult(True, "sendgrid", message_id=r.headers.get("X-Message-Id", ""))
            transient = r.status_code >= 500 or r.status_code in (408, 429)
            return ForwardDeliveryResult(False, "sendgrid", error=f"SendGrid HTTP {r.status_code}: {r.text[:240]}", transient=transient)
        except Exception as exc:
            return ForwardDeliveryResult(False, "sendgrid", error=str(exc)[:240], transient=True)

    if provider == "cloudflare_email":
        account_id = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
        cf_token = (os.getenv("CLOUDFLARE_API_TOKEN") or "").strip()
        if not account_id or not cf_token:
            return ForwardDeliveryResult(False, "cloudflare_email", error="CLOUDFLARE_ACCOUNT_ID/CLOUDFLARE_API_TOKEN not configured", transient=False)
        cf_headers = {k: v for k, v in headers.items() if k.lower().startswith("x-")}
        payload = {
            "from": {"address": relay_from_email, "name": display_from_name},
            "to": [destination_email],
            "reply_to": {"address": reply_to_email, "name": reply_to_name},
            "subject": msg["subject"],
            "html": msg["html_body"],
            "text": msg["text_body"],
            "headers": cf_headers,
        }
        if attachments:
            payload["attachments"] = [
                {
                    "filename": str(att["filename"])[:255],
                    "type": str(att.get("mime_type") or "application/octet-stream"),
                    "content": base64.b64encode(att["content_bytes"]).decode("ascii"),
                    "disposition": "inline" if att.get("is_inline") and att.get("content_id") else "attachment",
                    **({"content_id": str(att["content_id"])} if att.get("content_id") else {}),
                }
                for att in attachments
            ]
        try:
            with httpx.Client(timeout=25.0) as client:
                r = client.post(
                    f"https://api.cloudflare.com/client/v4/accounts/{account_id}/email/sending/send",
                    headers={"Authorization": f"Bearer {cf_token}", "Content-Type": "application/json"},
                    json=payload,
                )
            if 200 <= r.status_code < 300:
                data = r.json() if r.content else {}
                res_id = str(((data.get("result") or {}).get("id") or "")) if isinstance(data, dict) else ""
                return ForwardDeliveryResult(True, "cloudflare_email", message_id=res_id)
            transient = r.status_code >= 500 or r.status_code in (408, 429)
            return ForwardDeliveryResult(False, "cloudflare_email", error=f"Cloudflare Email HTTP {r.status_code}: {r.text[:240]}", transient=transient)
        except Exception as exc:
            return ForwardDeliveryResult(False, "cloudflare_email", error=str(exc)[:240], transient=True)

    # SMTP fallback (preserving full multipart/related/attachment MIME structure)
    cfg = smtp_transport_settings(prefer_auth=False)
    host = str(cfg["host"])
    port = int(cfg["port"])
    use_ssl = bool(cfg["use_ssl"])
    smtp_user = str(cfg["user"])
    smtp_password = str(cfg["password"])
    if not smtp_user or not smtp_password:
        return ForwardDeliveryResult(
            False,
            "smtp",
            error="No email relay configured (set BREVO_API_KEY, RESEND_API_KEY, SENDGRID_API_KEY, or SMTP credentials)",
            transient=False,
        )

    mime_msg = EmailMessage()
    mime_msg["From"] = formataddr((display_from_name, relay_from_email))
    mime_msg["To"] = destination_email
    mime_msg["Reply-To"] = formataddr((reply_to_name, reply_to_email)) if prospect_email else relay_from_email
    mime_msg["Subject"] = msg["subject"]
    mime_msg["Message-ID"] = make_msgid(domain=relay_from_email.split("@")[-1]) if "@" in relay_from_email else make_msgid()
    for hk, hv in headers.items():
        mime_msg[hk] = hv
    mime_msg.set_content(msg["text_body"])
    mime_msg.add_alternative(msg["html_body"], subtype="html")

    html_part = mime_msg.get_payload()[1]
    for att in attachments:
        mime_type = str(att.get("mime_type") or "application/octet-stream")
        maintype, _, subtype = mime_type.partition("/")
        maintype = maintype or "application"
        subtype = subtype or "octet-stream"
        if att.get("is_inline") and att.get("content_id") and maintype == "image":
            html_part.add_related(att["content_bytes"], maintype=maintype, subtype=subtype, cid=f"<{att['content_id']}>")
        else:
            mime_msg.add_attachment(
                att["content_bytes"],
                maintype=maintype,
                subtype=subtype,
                filename=str(att["filename"])[:255],
            )

    ctx = ssl.create_default_context()
    try:
        if use_ssl or port == 465:
            with _IPv4SMTPSSL(host, port, timeout=15, context=ctx) as client:
                client.login(smtp_user, smtp_password)
                client.send_message(mime_msg)
        else:
            with _IPv4SMTP(host, port, timeout=15) as client:
                client.ehlo()
                client.starttls(context=ctx)
                client.ehlo()
                client.login(smtp_user, smtp_password)
                client.send_message(mime_msg)
        return ForwardDeliveryResult(True, "smtp", message_id=str(mime_msg["Message-ID"] or ""))
    except Exception as exc:
        return ForwardDeliveryResult(False, "smtp", error=str(exc)[:240], transient=True)


async def deliver_inbound_gmail_forward(db: AsyncSession, event_id: int) -> ForwardDeliveryResult:
    """Deliver a durable inbound reply forward to the backend-verified Gmail inbox."""
    ev = await db.get(InboundWebhookEvent, int(event_id))
    if ev is None:
        return ForwardDeliveryResult(False, "none", error=f"InboundWebhookEvent {event_id} not found", transient=False)

    if ev.gmail_forward_status == "delivered":
        return ForwardDeliveryResult(True, ev.gmail_forward_provider or "none", message_id=ev.gmail_forward_message_id or "")

    inbox = await db.get(Inbox, ev.inbox_id) if ev.inbox_id else None
    if inbox is None or getattr(inbox, "is_deleted", False):
        ev.gmail_forward_status = "disabled"
        ev.gmail_forward_last_error = "Target inbox deleted or unavailable"
        await db.flush()
        return ForwardDeliveryResult(False, "none", error="Target inbox unavailable", transient=False)

    if (inbox.provider or "").lower() != "gmail" or not bool(getattr(inbox, "dual_delivery_enabled", True)):
        ev.gmail_forward_status = "disabled"
        ev.gmail_forward_last_error = "Dual delivery disabled or non-Gmail inbox"
        outbox_row = (
            await db.execute(select(InboundForwardOutbox).where(InboundForwardOutbox.inbound_event_id == ev.id))
        ).scalar_one_or_none()
        if outbox_row is not None and ev.unibox_status == "delivered":
            outbox_row.encrypted_payload = None
        await db.flush()
        return ForwardDeliveryResult(False, "none", error="Dual delivery disabled", transient=False)

    # Resolve verified destination strictly from DB (never from incoming headers)
    ga = (
        await db.execute(select(GmailAccount).where(GmailAccount.inbox_id == inbox.id))
    ).scalar_one_or_none()
    destination_email = (getattr(ga, "google_email", None) or inbox.email or "").strip().lower()
    if not destination_email or "@" not in destination_email:
        ev.gmail_forward_status = "failed"
        ev.gmail_forward_last_error = "Verified Gmail address missing on inbox"
        await db.flush()
        return ForwardDeliveryResult(False, "none", error="Verified Gmail address missing", transient=False)

    # Cross-tenant safety check on outbox / token
    if ev.reply_token_id:
        tok = await db.get(ReplyRoutingToken, ev.reply_token_id)
        if tok is not None and int(tok.inbox_id) != int(inbox.id):
            ev.gmail_forward_status = "failed"
            ev.gmail_forward_last_error = "Cross-tenant token/inbox mismatch blocked"
            await db.flush()
            return ForwardDeliveryResult(False, "none", error="Cross-tenant mismatch blocked", transient=False)

    outbox_row = (
        await db.execute(select(InboundForwardOutbox).where(InboundForwardOutbox.inbound_event_id == ev.id))
    ).scalar_one_or_none()
    if outbox_row is None or not outbox_row.encrypted_payload:
        ev.gmail_forward_status = "failed"
        ev.gmail_forward_last_error = "Outbox payload missing or already purged"
        await db.flush()
        return ForwardDeliveryResult(False, "none", error="Outbox payload missing", transient=False)

    if outbox_row.inbox_id != inbox.id or (
        inbox.owner_id is not None and outbox_row.owner_id is not None and int(outbox_row.owner_id) != int(inbox.owner_id)
    ):
        ev.gmail_forward_status = "failed"
        ev.gmail_forward_last_error = "Outbox tenant ownership check failed"
        await db.flush()
        return ForwardDeliveryResult(False, "none", error="Outbox tenant mismatch", transient=False)

    outbox_data = deserialize_outbox_payload(outbox_row.encrypted_payload)
    ev.recipient_email = destination_email
    ev.gmail_forward_attempts = int(ev.gmail_forward_attempts or 0) + 1

    result = await asyncio.to_thread(
        forward_original_reply_sync,
        destination_email=destination_email,
        event_id=ev.id,
        outbox_data=outbox_data,
    )

    ev.gmail_forward_provider = result.provider
    if result.ok:
        ev.gmail_forward_status = "delivered"
        ev.gmail_forwarded_at = utcnow()
        ev.gmail_forward_last_error = None
        ev.gmail_forward_message_id = (result.message_id or "")[:500] or None
        if ev.unibox_status == "delivered":
            outbox_row.encrypted_payload = None
        log.info(
            "Dual-delivery Gmail forward succeeded event_id=%s inbox_id=%s to=%s provider=%s",
            ev.id,
            inbox.id,
            mask_email(destination_email),
            result.provider,
        )
    else:
        ev.gmail_forward_status = "failed"
        ev.gmail_forward_last_error = (result.error or "Forwarding failed")[:500]
        log.warning(
            "Dual-delivery Gmail forward failed event_id=%s inbox_id=%s to=%s provider=%s transient=%s err=%s",
            ev.id,
            inbox.id,
            mask_email(destination_email),
            result.provider,
            result.transient,
            result.error,
        )
    await db.flush()
    return result
