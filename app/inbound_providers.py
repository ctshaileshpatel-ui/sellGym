"""Provider-independent inbound email adapters, MIME parser, and HTML sanitizer.

Allows ``POST /api/inbound/reply`` to receive prospect replies from Cloudflare
Email Routing / Email Workers (primary default) or swap cleanly to another
inbound provider without modifying campaigns, queues, or Unibox.
"""
from __future__ import annotations

import base64
import email
import email.policy
import hashlib
import hmac
import html as _html
import json
import logging
import os
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from email.parser import BytesParser
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger("quickly.inbound_providers")

DEFAULT_MAX_RAW_EMAIL_BYTES = 10 * 1024 * 1024  # 10 MiB raw RFC-822 ceiling
DEFAULT_MAX_INBOUND_BYTES = 15 * 1024 * 1024  # 15 MiB HTTP body ceiling (~14 MiB base64 JSON for 10 MiB raw MIME)
DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS = 300  # 5 minutes replay window

_ALLOWED_HTML_TAGS = frozenset({
    "a", "b", "blockquote", "br", "code", "div", "em", "h1", "h2", "h3", "h4",
    "hr", "i", "li", "ol", "p", "pre", "s", "span", "strong", "table", "tbody",
    "td", "th", "thead", "tr", "u", "ul",
})
_VOID_HTML_TAGS = frozenset({"br", "hr"})
_DROP_CONTENT_TAGS = frozenset({
    "script", "style", "iframe", "object", "embed", "svg", "math", "template",
    "noscript", "head",
})
_ALLOWED_LINK_SCHEMES = frozenset({"http", "https", "mailto"})

_MAILER_DAEMON_RE = re.compile(
    r"^(?:mailer-daemon|postmaster|mail-?delivery|noreply-dmarc|bounce[^@]*)@",
    re.IGNORECASE,
)
_BOUNCE_SUBJECT_RE = re.compile(
    r"(?:delivery\s+status\s+notification|undeliverable|undelivered\s+mail|"
    r"mail\s+delivery\s+failed|returned\s+mail|failure\s+notice|delivery\s+failure)",
    re.IGNORECASE,
)
_OOO_HINT_RE = re.compile(
    r"(?:\bout\s+of\s+(?:the\s+)?office\b|\bautomatic\s+reply\b|\bauto[- ]?reply\b|"
    r"\bon\s+(?:vacation|pto|annual\s+leave)\b|\bi\s+am\s+currently\s+away\b)",
    re.IGNORECASE,
)
_UNSUB_HINT_RE = re.compile(
    r"(?:\bunsubscribe\b|\bremove\s+me\b|\btake\s+me\s+off\b|\bstop\s+emailing\b|"
    r"\bopt\s+out\b|\bdo\s+not\s+contact\b)",
    re.IGNORECASE,
)
_FINAL_RECIPIENT_RE = re.compile(
    r"(?:Final-Recipient|Original-Recipient)\s*:\s*(?:rfc822\s*;\s*)?([^\s<>]+@[^\s<>]+)",
    re.IGNORECASE,
)


def get_max_raw_email_bytes() -> int:
    raw = os.getenv("SELLGYM_INBOUND_MAX_RAW_BYTES", str(DEFAULT_MAX_RAW_EMAIL_BYTES)).strip()
    try:
        return max(1024, min(int(raw), 25 * 1024 * 1024))
    except ValueError:
        return DEFAULT_MAX_RAW_EMAIL_BYTES


def get_max_inbound_bytes() -> int:
    raw = os.getenv("SELLGYM_INBOUND_MAX_BYTES", str(DEFAULT_MAX_INBOUND_BYTES)).strip()
    try:
        return max(1024, min(int(raw), 35 * 1024 * 1024))
    except ValueError:
        return DEFAULT_MAX_INBOUND_BYTES


def get_inbound_webhook_secret() -> str:
    return (
        os.getenv("SELLGYM_INBOUND_WEBHOOK_SECRET")
        or os.getenv("INBOUND_WEBHOOK_SECRET")
        or ""
    ).strip()


def get_max_timestamp_skew_seconds() -> int:
    raw = os.getenv("SELLGYM_INBOUND_MAX_SKEW_SECONDS", str(DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS)).strip()
    try:
        return max(30, min(int(raw), 3600))
    except ValueError:
        return DEFAULT_MAX_TIMESTAMP_SKEW_SECONDS


class _SafeHtmlSanitizer(HTMLParser):
    """Allowlist HTML sanitizer stripping scripts, event handlers, and unsafe URLs."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._out: list[str] = []
        self._drop_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            self._drop_depth += 1
            return
        if self._drop_depth > 0:
            return
        if t not in _ALLOWED_HTML_TAGS:
            return

        rendered_attrs: list[str] = []
        if t == "a":
            for k, v in attrs:
                if (k or "").lower() == "href" and v:
                    cleaned_url = _safe_href(v)
                    if cleaned_url:
                        rendered_attrs.append(f'href="{_html.escape(cleaned_url, quote=True)}"')
                        rendered_attrs.append('rel="noopener noreferrer"')
                        rendered_attrs.append('target="_blank"')
                    break
        attr_str = (" " + " ".join(rendered_attrs)) if rendered_attrs else ""
        if t in _VOID_HTML_TAGS:
            self._out.append(f"<{t}{attr_str} />")
        else:
            self._out.append(f"<{t}{attr_str}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS or self._drop_depth > 0:
            return
        if t in _VOID_HTML_TAGS:
            self._out.append(f"<{t} />")
        elif t in _ALLOWED_HTML_TAGS:
            self.handle_starttag(tag, attrs)
            self._out.append(f"</{t}>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _DROP_CONTENT_TAGS:
            if self._drop_depth > 0:
                self._drop_depth -= 1
            return
        if self._drop_depth > 0 or t in _VOID_HTML_TAGS or t not in _ALLOWED_HTML_TAGS:
            return
        self._out.append(f"</{t}>")

    def handle_data(self, data: str) -> None:
        if self._drop_depth == 0:
            self._out.append(_html.escape(data, quote=False))

    def handle_entityref(self, name: str) -> None:
        if self._drop_depth == 0:
            self._out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if self._drop_depth == 0:
            self._out.append(f"&#{name};")

    def get_html(self) -> str:
        return "".join(self._out).strip()


def _safe_href(raw_url: str) -> str | None:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return None
    # Reject control characters and protocol-relative JS tricks
    if any(ord(ch) < 32 for ch in cleaned):
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme and parsed.scheme.lower() in _ALLOWED_LINK_SCHEMES:
        return cleaned
    return None


def sanitize_inbound_html(raw_html: str) -> str:
    """Sanitize inbound email HTML for safe display inside Unibox."""
    if not raw_html:
        return ""
    parser = _SafeHtmlSanitizer()
    try:
        parser.feed(raw_html)
        parser.close()
        return parser.get_html()
    except Exception:
        return _html.escape(re.sub(r"<[^>]+>", " ", raw_html))


def html_to_plain_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    without_blocks = re.sub(
        r"<(script|style)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    stripped = re.sub(r"<[^>]+>", " ", without_blocks)
    return re.sub(r"\s+", " ", _html.unescape(stripped)).strip()


def _normalise_msg_id(value: str | None) -> str:
    val = (value or "").strip()
    if not val:
        return ""
    if not val.startswith("<"):
        val = f"<{val}"
    if not val.endswith(">"):
        val = f"{val}>"
    return val


def _extract_email_addr(header_val: str | None) -> tuple[str, str]:
    display, addr = parseaddr(header_val or "")
    return (addr or "").strip().lower(), (display or "").strip()


def parse_raw_mime_email(raw_bytes: bytes) -> dict[str, Any]:
    """Parse raw RFC-822 / MIME bytes into structured email fields safely."""
    msg = BytesParser(policy=email.policy.default).parsebytes(raw_bytes)
    headers_map: dict[str, str] = {}
    for k, v in msg.items():
        key_l = str(k).lower()
        val_s = str(v)
        if key_l in headers_map:
            headers_map[key_l] = f"{headers_map[key_l]}, {val_s}"
        else:
            headers_map[key_l] = val_s

    from_email, from_name = _extract_email_addr(str(msg.get("From", "") or ""))
    recipient_candidates = [
        str(val)
        for hdr in ("To", "Delivered-To", "X-Original-To", "Envelope-To", "Cc")
        for val in (msg.get_all(hdr) or [])
        if val
    ]

    subject = str(msg.get("Subject", "") or "").strip()
    rfc_message_id = _normalise_msg_id(str(msg.get("Message-ID", "") or ""))
    in_reply_to = _normalise_msg_id(str(msg.get("In-Reply-To", "") or ""))
    refs_raw = str(msg.get("References", "") or "")
    references = [_normalise_msg_id(tok) for tok in re.findall(r"<[^>]+>", refs_raw)]

    text_parts: list[str] = []
    html_parts: list[str] = []
    dsn_parts: list[str] = []
    attachments_meta: list[dict[str, Any]] = []
    is_dsn_report = msg.get_content_type().lower() == "multipart/report"

    for part in msg.walk():
        if part.is_multipart():
            if part.get_content_type().lower() == "multipart/report":
                is_dsn_report = True
            continue
        ctype = (part.get_content_type() or "").lower()
        disp = (part.get_content_disposition() or "").lower()
        filename = part.get_filename() or ""
        if disp == "attachment" or disp == "inline" and ctype not in ("text/plain", "text/html") or (filename and ctype not in ("text/plain", "text/html")):
            payload = part.get_payload(decode=True) or b""
            cid = str(part.get("Content-ID") or "").strip().strip("<>")
            attachments_meta.append({
                "filename": str(filename or (f"inline-{len(attachments_meta)+1}" if disp == "inline" else "attachment"))[:255],
                "mime_type": ctype,
                "size": len(payload),
                "content_id": cid or None,
                "is_inline": disp == "inline" or bool(cid),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            continue
        if ctype in ("message/delivery-status", "text/rfc822-headers"):
            is_dsn_report = True
            raw_p = part.get_payload(decode=True)
            if isinstance(raw_p, bytes):
                dsn_parts.append(raw_p.decode("utf-8", errors="replace"))
            else:
                dsn_parts.append(str(part.get_payload() or ""))
            continue
        try:
            content = part.get_content()
            if isinstance(content, bytes):
                content = content.decode("utf-8", errors="replace")
            content_str = str(content or "")
        except Exception:
            raw_p = part.get_payload(decode=True) or b""
            content_str = raw_p.decode("utf-8", errors="replace")

        if ctype == "text/plain":
            text_parts.append(content_str)
        elif ctype == "text/html":
            html_parts.append(content_str)

    raw_html_joined = "\n".join(p for p in html_parts if p).strip()
    text_body = "\n".join(p.strip() for p in text_parts if p and p.strip()).strip()
    html_body = sanitize_inbound_html(raw_html_joined)
    if not text_body and html_body:
        text_body = html_to_plain_text(html_body)

    dsn_blob = "\n".join(dsn_parts + [text_body])
    bounced_recipient = ""
    if is_dsn_report or _MAILER_DAEMON_RE.match(from_email) or _BOUNCE_SUBJECT_RE.search(subject):
        m_rec = _FINAL_RECIPIENT_RE.search(dsn_blob)
        if m_rec:
            bounced_recipient = m_rec.group(1).strip().lower()

    auto_submitted = headers_map.get("auto-submitted", "").strip().lower()
    x_auto_resp = headers_map.get("x-auto-response-suppress", "").strip().lower()
    precedence = headers_map.get("precedence", "").strip().lower()
    is_auto_submitted = bool(
        (auto_submitted and auto_submitted != "no")
        or x_auto_resp
        or precedence in ("auto_reply", "bulk", "junk")
    )
    is_dsn_bounce = bool(
        is_dsn_report
        or _MAILER_DAEMON_RE.match(from_email)
        or (_BOUNCE_SUBJECT_RE.search(subject) and bounced_recipient)
    )

    return {
        "from_email": from_email,
        "from_name": from_name,
        "recipient_candidates": recipient_candidates,
        "subject": subject,
        "rfc_message_id": rfc_message_id,
        "in_reply_to": in_reply_to,
        "references": references,
        "date_header": headers_map.get("date", ""),
        "text_body": text_body,
        "html_body": html_body,
        "raw_html_body": raw_html_joined,
        "raw_headers": headers_map,
        "is_auto_submitted": is_auto_submitted,
        "is_dsn_bounce": is_dsn_bounce,
        "bounced_recipient": bounced_recipient,
        "attachments_meta": attachments_meta,
    }


def extract_raw_mime_forwarding_parts(raw_bytes: bytes) -> dict[str, Any]:
    """Extract original HTML, text, headers, and binary attachments from raw MIME for Gmail forwarding."""
    msg = BytesParser(policy=email.policy.default).parsebytes(raw_bytes)
    from_email, from_name = _extract_email_addr(str(msg.get("From", "") or ""))
    to_hdr = ", ".join(str(v) for v in (msg.get_all("To") or []) if v)
    cc_hdr = ", ".join(str(v) for v in (msg.get_all("Cc") or []) if v)
    subject = str(msg.get("Subject", "") or "").strip()
    rfc_message_id = _normalise_msg_id(str(msg.get("Message-ID", "") or ""))
    in_reply_to = _normalise_msg_id(str(msg.get("In-Reply-To", "") or ""))
    refs_raw = str(msg.get("References", "") or "")
    references = [_normalise_msg_id(tok) for tok in re.findall(r"<[^>]+>", refs_raw)]
    date_header = str(msg.get("Date", "") or "").strip()

    text_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = (part.get_content_type() or "application/octet-stream").lower()
        disp = (part.get_content_disposition() or "").lower()
        filename = (part.get_filename() or "").strip()
        cid = str(part.get("Content-ID") or "").strip().strip("<>")

        is_binary_part = (
            disp == "attachment"
            or (disp == "inline" and ctype not in ("text/plain", "text/html"))
            or (filename and ctype not in ("text/plain", "text/html"))
            or (cid and ctype not in ("text/plain", "text/html"))
        )
        if is_binary_part:
            payload = part.get_payload(decode=True)
            if payload is None:
                raw_p = part.get_payload()
                payload = raw_p.encode("utf-8", errors="replace") if isinstance(raw_p, str) else b""
            ext = ctype.split("/", 1)[-1].split(";")[0] if "/" in ctype else "bin"
            safe_name = (filename or (f"inline-{len(attachments)+1}.{ext}" if disp == "inline" or cid else f"attachment-{len(attachments)+1}.{ext}"))[:255]
            attachments.append({
                "filename": safe_name,
                "mime_type": ctype,
                "content_bytes": payload,
                "content_id": cid or None,
                "is_inline": disp == "inline" or bool(cid),
            })
            continue

        if ctype in ("message/delivery-status", "text/rfc822-headers"):
            raw_p = part.get_payload(decode=True)
            decoded = raw_p.decode("utf-8", errors="replace") if isinstance(raw_p, bytes) else str(part.get_payload() or "")
            if decoded.strip():
                text_parts.append(decoded)
            continue

        try:
            content = part.get_content()
            if isinstance(content, bytes):
                content = content.decode("utf-8", errors="replace")
            content_str = str(content or "")
        except Exception:
            raw_p = part.get_payload(decode=True) or b""
            content_str = raw_p.decode("utf-8", errors="replace")

        if ctype == "text/plain":
            text_parts.append(content_str)
        elif ctype == "text/html":
            html_parts.append(content_str)

    return {
        "from_email": from_email,
        "from_name": from_name,
        "to_header": to_hdr,
        "cc_header": cc_hdr,
        "subject": subject,
        "date_header": date_header,
        "rfc_message_id": rfc_message_id,
        "in_reply_to": in_reply_to,
        "references": references,
        "text_body": "\n".join(p.strip() for p in text_parts if p and p.strip()).strip(),
        "raw_html_body": "\n".join(p for p in html_parts if p).strip(),
        "attachments": attachments,
    }


def compute_canonical_inbound_dedupe_key(
    *,
    routing_token_hash: str,
    inbound: "NormalizedInboundEmail",
) -> str:
    """Compute a stable dedupe hash independent of mutable SMTP hop headers."""
    att_hashes = sorted(
        str(a.get("sha256") or f"{a.get('filename','')}:{a.get('size',0)}")
        for a in (inbound.attachments_meta or [])
    )
    material = "|".join([
        (routing_token_hash or "").strip().lower(),
        (inbound.rfc_message_id or "").strip().lower(),
        (inbound.from_email or "").strip().lower(),
        (inbound.subject or "").strip(),
        (inbound.date_header or "").strip(),
        hashlib.sha256((inbound.text_body or "").encode("utf-8")).hexdigest(),
        hashlib.sha256((inbound.raw_html_body or inbound.html_body or "").encode("utf-8")).hexdigest(),
        ",".join(att_hashes),
    ])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@dataclass
class NormalizedInboundEmail:
    provider: str
    external_event_id: str
    recipient_candidates: list[str]
    from_email: str
    from_name: str = ""
    subject: str = ""
    rfc_message_id: str = ""
    in_reply_to: str = ""
    references: list[str] = field(default_factory=list)
    date_header: str = ""
    text_body: str = ""
    html_body: str = ""
    raw_headers: dict[str, str] = field(default_factory=dict)
    is_auto_submitted: bool = False
    is_dsn_bounce: bool = False
    bounced_recipient: str = ""
    attachments_meta: list[dict[str, Any]] = field(default_factory=list)
    raw_html_body: str = ""
    raw_mime_b64: str = ""


class InboundAuthError(Exception):
    """Raised when an inbound webhook fails signature or replay checks."""


class InboundPayloadError(Exception):
    """Raised when an inbound webhook payload cannot be parsed cleanly."""


class InboundPayloadTooLargeError(InboundPayloadError):
    """Raised when decoded MIME content exceeds the raw email size ceiling."""


class InboundEmailAdapter(ABC):
    """Abstract adapter interface isolating webhook provider wire format."""

    provider_name: str = "generic"

    @abstractmethod
    def verify_request(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
        secret: str,
        now_ts: float | None = None,
    ) -> None:
        """Raise ``InboundAuthError`` if signature/timestamp verification fails."""

    @abstractmethod
    def parse_payload(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
    ) -> NormalizedInboundEmail:
        """Parse provider-specific body into ``NormalizedInboundEmail``."""


def verify_hmac_timestamp_signature(
    *,
    headers: dict[str, str],
    raw_body: bytes,
    secret: str,
    now_ts: float | None = None,
) -> None:
    """Verify HMAC-SHA256 ``<ts>.<body>`` signature + timestamp replay window."""
    if not secret:
        raise InboundAuthError("Inbound webhook secret is not configured")

    norm_headers = {k.lower(): v for k, v in headers.items()}
    ts_raw = (norm_headers.get("x-sellgym-timestamp") or "").strip()
    sig_raw = (norm_headers.get("x-sellgym-signature") or "").strip()
    if not ts_raw or not sig_raw:
        raise InboundAuthError("Missing webhook timestamp or signature header")

    try:
        ts_val = int(float(ts_raw))
    except ValueError as exc:
        raise InboundAuthError("Invalid webhook timestamp header") from exc

    cur_ts = time.time() if now_ts is None else float(now_ts)
    skew = abs(cur_ts - ts_val)
    if skew > get_max_timestamp_skew_seconds():
        raise InboundAuthError("Webhook timestamp outside permitted replay window")

    provided_sig = sig_raw[7:].strip() if sig_raw.lower().startswith("sha256=") else sig_raw
    signing_input = f"{ts_raw}.".encode("utf-8") + raw_body
    expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig.lower(), provided_sig.lower()):
        raise InboundAuthError("Invalid webhook HMAC signature")


class CloudflareInboundAdapter(InboundEmailAdapter):
    """Adapter for Cloudflare Email Routing Workers forwarding replies via HTTPS."""

    provider_name = "cloudflare"

    def verify_request(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
        secret: str,
        now_ts: float | None = None,
    ) -> None:
        verify_hmac_timestamp_signature(
            headers=headers,
            raw_body=raw_body,
            secret=secret,
            now_ts=now_ts,
        )

    def parse_payload(
        self,
        *,
        headers: dict[str, str],
        raw_body: bytes,
    ) -> NormalizedInboundEmail:
        norm_headers = {k.lower(): v for k, v in headers.items()}
        ctype = (norm_headers.get("content-type") or "").lower()
        body_hash = hashlib.sha256(raw_body).hexdigest()

        if "message/rfc822" in ctype:
            parsed = parse_raw_mime_email(raw_body)
            rcpts = list(parsed["recipient_candidates"])
            hdr_to = norm_headers.get("x-sellgym-envelope-to")
            if hdr_to:
                rcpts.insert(0, hdr_to)
            ext_id = (
                norm_headers.get("x-sellgym-event-id")
                or parsed["rfc_message_id"]
                or f"cf-{body_hash[:32]}"
            )
            return NormalizedInboundEmail(
                provider=self.provider_name,
                external_event_id=str(ext_id)[:250],
                recipient_candidates=rcpts,
                from_email=parsed["from_email"],
                from_name=parsed["from_name"],
                subject=parsed["subject"],
                rfc_message_id=parsed["rfc_message_id"],
                in_reply_to=parsed["in_reply_to"],
                references=parsed["references"],
                date_header=parsed["date_header"],
                text_body=parsed["text_body"],
                html_body=parsed["html_body"],
                raw_html_body=parsed.get("raw_html_body", ""),
                raw_mime_b64=base64.b64encode(raw_body).decode("ascii"),
                raw_headers=parsed["raw_headers"],
                is_auto_submitted=parsed["is_auto_submitted"],
                is_dsn_bounce=parsed["is_dsn_bounce"],
                bounced_recipient=parsed["bounced_recipient"],
                attachments_meta=parsed["attachments_meta"],
            )

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise InboundPayloadError("Invalid JSON webhook body") from exc
        if not isinstance(payload, dict):
            raise InboundPayloadError("Webhook body must be a JSON object")

        raw_mime_bytes: bytes | None = None
        if isinstance(payload.get("raw_mime_b64"), str) and payload["raw_mime_b64"].strip():
            try:
                raw_mime_bytes = base64.b64decode(payload["raw_mime_b64"], validate=False)
            except Exception as exc:
                raise InboundPayloadError("Invalid base64 MIME content") from exc
        elif isinstance(payload.get("raw_mime"), str) and payload["raw_mime"].strip():
            raw_mime_bytes = payload["raw_mime"].encode("utf-8", errors="replace")

        if raw_mime_bytes is not None and len(raw_mime_bytes) > get_max_raw_email_bytes():
            raise InboundPayloadTooLargeError("Decoded raw email exceeds 10 MiB limit")

        parsed_mime: dict[str, Any] = parse_raw_mime_email(raw_mime_bytes) if raw_mime_bytes else {}
        rcpt_candidates: list[str] = []
        for field_name in ("to", "envelope_to", "rcpt_to", "delivered_to"):
            val = payload.get(field_name)
            if isinstance(val, list):
                rcpt_candidates.extend(str(item) for item in val if item)
            elif isinstance(val, str) and val.strip():
                rcpt_candidates.append(val)
        rcpt_candidates.extend(parsed_mime.get("recipient_candidates") or [])

        raw_headers_dict = dict(parsed_mime.get("raw_headers") or {})
        if isinstance(payload.get("headers"), dict):
            for hk, hv in payload["headers"].items():
                raw_headers_dict[str(hk).lower()] = str(hv)

        from_email, from_name = _extract_email_addr(str(payload.get("from") or ""))
        if not from_email:
            from_email = parsed_mime.get("from_email", "")
        if not from_name:
            from_name = parsed_mime.get("from_name", "")

        subject = str(payload.get("subject") or parsed_mime.get("subject") or "").strip()
        rfc_msg_id = _normalise_msg_id(
            str(payload.get("message_id") or parsed_mime.get("rfc_message_id") or raw_headers_dict.get("message-id") or "")
        )
        in_reply_to = _normalise_msg_id(
            str(payload.get("in_reply_to") or parsed_mime.get("in_reply_to") or raw_headers_dict.get("in-reply-to") or "")
        )
        refs = parsed_mime.get("references") or [
            _normalise_msg_id(tok)
            for tok in re.findall(r"<[^>]+>", str(payload.get("references") or raw_headers_dict.get("references") or ""))
        ]

        text_body = str(payload.get("text") or payload.get("text_body") or parsed_mime.get("text_body") or "").strip()
        raw_html = str(payload.get("html") or payload.get("html_body") or "")
        raw_html_unsanitized = raw_html or str(parsed_mime.get("raw_html_body") or "")
        html_body = sanitize_inbound_html(raw_html) if raw_html else str(parsed_mime.get("html_body") or "")
        if not text_body and html_body:
            text_body = html_to_plain_text(html_body)

        auto_sub = raw_headers_dict.get("auto-submitted", "").strip().lower()
        x_auto = raw_headers_dict.get("x-auto-response-suppress", "").strip().lower()
        prec = raw_headers_dict.get("precedence", "").strip().lower()
        is_auto = bool(
            parsed_mime.get("is_auto_submitted")
            or (auto_sub and auto_sub != "no")
            or x_auto
            or prec in ("auto_reply", "bulk", "junk")
        )
        bounced_recipient = str(parsed_mime.get("bounced_recipient") or payload.get("bounced_recipient") or "").strip().lower()
        is_dsn = bool(
            parsed_mime.get("is_dsn_bounce")
            or payload.get("is_bounce")
            or _MAILER_DAEMON_RE.match(from_email)
            or (_BOUNCE_SUBJECT_RE.search(subject) and bounced_recipient)
        )

        ext_event_id = str(
            payload.get("event_id")
            or norm_headers.get("x-sellgym-event-id")
            or rfc_msg_id
            or f"cf-{body_hash[:32]}"
        )[:250]

        return NormalizedInboundEmail(
            provider=self.provider_name,
            external_event_id=ext_event_id,
            recipient_candidates=rcpt_candidates,
            from_email=from_email,
            from_name=from_name,
            subject=subject,
            rfc_message_id=rfc_msg_id,
            in_reply_to=in_reply_to,
            references=refs,
            date_header=str(payload.get("date") or parsed_mime.get("date_header") or raw_headers_dict.get("date") or ""),
            text_body=text_body,
            html_body=html_body,
            raw_html_body=raw_html_unsanitized,
            raw_mime_b64=base64.b64encode(raw_mime_bytes).decode("ascii") if raw_mime_bytes is not None else "",
            raw_headers=raw_headers_dict,
            is_auto_submitted=is_auto,
            is_dsn_bounce=is_dsn,
            bounced_recipient=bounced_recipient,
            attachments_meta=list(parsed_mime.get("attachments_meta") or []),
        )


class GenericInboundAdapter(CloudflareInboundAdapter):
    """Fallback adapter for generic JSON/MIME inbound forwarders."""

    provider_name = "generic"


def get_inbound_adapter(provider_header: str | None = None) -> InboundEmailAdapter:
    name = (provider_header or os.getenv("SELLGYM_INBOUND_PROVIDER") or "cloudflare").strip().lower()
    if name in ("", "cloudflare", "cf"):
        return CloudflareInboundAdapter()
    return GenericInboundAdapter()


def classify_deterministic_reply(email_obj: NormalizedInboundEmail) -> str | None:
    """Fast deterministic classification for DSN bounces, auto-replies, OOO, and unsubscribes."""
    if email_obj.is_dsn_bounce:
        return "bounce"
    combined = f"{email_obj.subject}\n{email_obj.text_body[:2000]}"
    if email_obj.is_auto_submitted:
        if _OOO_HINT_RE.search(combined):
            return "out_of_office"
        return "auto_reply"
    if _OOO_HINT_RE.search(email_obj.subject or ""):
        return "out_of_office"
    if _UNSUB_HINT_RE.search(combined) and len((email_obj.text_body or "").strip()) <= 600:
        return "unsubscribed"
    return None
