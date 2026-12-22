"""Cryptographic Reply-To routing tokens and Gmail scope-mode helpers.

Enables Gmail Send-Only operation (`gmail.send`) by routing prospect replies to
unique, non-guessable addresses at ``r+<token>@reply.sellgym.in`` instead of
reading users' personal Gmail mailboxes via ``gmail.readonly``.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import secrets
from datetime import timedelta
from email.utils import getaddresses
from typing import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Inbox, ReplyRoutingToken
from app.time import utcnow

log = logging.getLogger("quickly.reply_routing")

DEFAULT_INBOUND_REPLY_DOMAIN = "reply.sellgym.in"
DEFAULT_REPLY_TOKEN_TTL_DAYS = 365
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_READ_SCOPES = frozenset({
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://mail.google.com/",
})

_TOKEN_PART_RE = re.compile(r"^r\+([A-Za-z0-9_-]{12,128})$")


def get_gmail_scope_mode() -> str:
    """Return active Gmail OAuth mode: ``send_only`` or ``legacy_read_send``.

    If ``SELLGYM_GMAIL_SCOPE_MODE`` (or ``GMAIL_SCOPE_MODE``) is explicitly set,
    that value always wins. When unset, ``send_only`` activates only once
    ``SELLGYM_INBOUND_WEBHOOK_SECRET`` is configured so deploying code to Render
    before setting the inbound webhook secret cannot drop prospect replies.
    """
    explicit = (
        os.getenv("SELLGYM_GMAIL_SCOPE_MODE")
        or os.getenv("GMAIL_SCOPE_MODE")
        or ""
    ).strip().lower()
    if explicit in ("legacy", "legacy_read_send", "read_send"):
        return "legacy_read_send"
    if explicit in ("send_only", "sendonly", "send-only"):
        return "send_only"
    has_secret = bool(
        (os.getenv("SELLGYM_INBOUND_WEBHOOK_SECRET") or os.getenv("INBOUND_WEBHOOK_SECRET") or "").strip()
    )
    return "send_only" if has_secret else "legacy_read_send"


def is_gmail_send_only_mode() -> bool:
    return get_gmail_scope_mode() == "send_only"


def parse_oauth_scopes(scopes_str: str | None) -> list[str]:
    """Parse space-, comma-, or JSON-array-formatted OAuth scope strings."""
    import json

    if not scopes_str:
        return []
    raw = scopes_str.strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return [str(s).strip() for s in data if str(s).strip()]
        except Exception:
            pass
    return [s for s in re.split(r"[\s,]+", raw) if s]


def has_gmail_read_scope(scopes_str: str | None) -> bool:
    """Return True only when *scopes_str* explicitly carries a Gmail read scope."""
    if not scopes_str:
        return False
    granted = set(parse_oauth_scopes(scopes_str))
    return bool(granted & GMAIL_READ_SCOPES)


def get_inbound_reply_domain() -> str:
    """Return normalized reply-routing domain (default ``reply.sellgym.in``)."""
    raw = (
        os.getenv("SELLGYM_INBOUND_REPLY_DOMAIN")
        or os.getenv("INBOUND_REPLY_DOMAIN")
        or DEFAULT_INBOUND_REPLY_DOMAIN
    ).strip().lower()
    return raw.lstrip("@") or DEFAULT_INBOUND_REPLY_DOMAIN


def is_inbound_reply_routing_enabled() -> bool:
    """Whether outbound emails should include cryptographic Reply-To addresses."""
    raw = os.getenv("SELLGYM_INBOUND_REPLY_ENABLED", "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def should_use_inbound_reply_routing(provider: str | None, ga=None) -> bool:
    """Return True when an outbound send should attach ``Reply-To: r+<token>@reply.sellgym.in``.

    Requires an active inbound webhook secret (unless a Gmail account is already
    send-only or ``SELLGYM_FORCE_INBOUND_REPLY=true``) so deploying the backend
    before Cloudflare/Render secret setup cannot emit unroutable Reply-To headers.
    """
    if not is_inbound_reply_routing_enabled():
        return False
    has_secret = bool(
        (os.getenv("SELLGYM_INBOUND_WEBHOOK_SECRET") or os.getenv("INBOUND_WEBHOOK_SECRET") or "").strip()
    )
    force_emit = os.getenv("SELLGYM_FORCE_INBOUND_REPLY", "false").strip().lower() in ("1", "true", "yes")
    prov = (provider or "gmail").strip().lower()
    if prov == "http_api":
        return has_secret or force_emit
    if prov in ("smtp", "office365"):
        return False
    # Default: Gmail
    scopes_str = getattr(ga, "scopes", None) if ga is not None else None
    if not has_gmail_read_scope(scopes_str):
        return has_secret or force_emit or is_gmail_send_only_mode()
    if not (has_secret or force_emit):
        return False
    return os.getenv("SELLGYM_INBOUND_REPLY_FOR_LEGACY_GMAIL", "false").strip().lower() in (
        "1", "true", "yes", "on",
    )


def get_reply_token_ttl_days() -> int:
    raw = os.getenv("SELLGYM_REPLY_TOKEN_TTL_DAYS", str(DEFAULT_REPLY_TOKEN_TTL_DAYS)).strip()
    try:
        days = int(raw)
        return max(7, min(days, 3650))
    except ValueError:
        return DEFAULT_REPLY_TOKEN_TTL_DAYS


def generate_reply_token() -> str:
    """Generate a 144-bit URL/email-safe cryptographic token (24 chars)."""
    return secrets.token_urlsafe(18)


def hash_reply_token(raw_token: str) -> str:
    """Return lowercase SHA-256 hex digest of *raw_token*."""
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def build_reply_to_address(raw_token: str, domain: str | None = None) -> str:
    reply_domain = (domain or get_inbound_reply_domain()).strip().lower()
    return f"r+{raw_token}@{reply_domain}"


def extract_reply_tokens_from_addresses(
    addresses: Iterable[str | None],
    *,
    allowed_domains: Iterable[str] | None = None,
) -> list[str]:
    """Extract unique raw tokens from ``r+<token>@<reply_domain>`` recipient headers."""
    domains = {
        d.strip().lower()
        for d in (allowed_domains or [get_inbound_reply_domain()])
        if d and d.strip()
    }
    raw_items = [str(a) for a in addresses if a]
    if not raw_items:
        return []

    tokens: list[str] = []
    seen: set[str] = set()
    for _display, addr in getaddresses(raw_items):
        cleaned = (addr or "").strip()
        if "@" not in cleaned:
            continue
        local_part, domain_part = cleaned.rsplit("@", 1)
        if domain_part.strip().lower() not in domains:
            continue
        match = _TOKEN_PART_RE.match(local_part.strip())
        if not match:
            continue
        tok = match.group(1)
        if tok not in seen:
            seen.add(tok)
            tokens.append(tok)
    return tokens


async def create_reply_routing_token(
    db: AsyncSession,
    *,
    owner_id: int | None,
    inbox_id: int,
    lead_id: int | None = None,
    campaign_id: int | None = None,
    email_log_id: int | None = None,
    thread_id: str | None = None,
    outbound_message_id: str | None = None,
) -> tuple[ReplyRoutingToken, str]:
    """Mint, hash-store, and return ``(ReplyRoutingToken, 'r+<token>@reply.sellgym.in')``."""
    raw_token = generate_reply_token()
    token_hash = hash_reply_token(raw_token)
    now = utcnow()
    row = ReplyRoutingToken(
        token_hash=token_hash,
        token_prefix=raw_token[:8],
        owner_id=owner_id,
        inbox_id=inbox_id,
        lead_id=lead_id,
        campaign_id=campaign_id,
        email_log_id=email_log_id,
        thread_id=(thread_id or "")[:128] or None,
        outbound_message_id=(outbound_message_id or "")[:512] or None,
        created_at=now,
        expires_at=now + timedelta(days=get_reply_token_ttl_days()),
    )
    db.add(row)
    await db.flush()
    return row, build_reply_to_address(raw_token)


async def resolve_reply_routing_token(
    db: AsyncSession,
    raw_tokens: Iterable[str],
) -> tuple[ReplyRoutingToken | None, Inbox | None, str | None]:
    """Resolve the first valid, non-expired, non-revoked token matching an active inbox."""
    now = utcnow()
    for raw_token in raw_tokens:
        tok_hash = hash_reply_token(raw_token)
        row_res = await db.execute(
            select(ReplyRoutingToken).where(ReplyRoutingToken.token_hash == tok_hash)
        )
        row = row_res.scalar_one_or_none()
        if row is None:
            continue
        if row.revoked_at is not None:
            continue
        if row.expires_at is not None and row.expires_at <= now:
            continue
        inbox_res = await db.execute(
            select(Inbox).where(Inbox.id == row.inbox_id, Inbox.is_deleted.isnot(True))
        )
        inbox = inbox_res.scalar_one_or_none()
        if inbox is None:
            continue
        # Strict cross-tenant ownership verification: if both carry owner_id, they must match.
        if (
            row.owner_id is not None
            and inbox.owner_id is not None
            and int(row.owner_id) != int(inbox.owner_id)
        ):
            log.warning(
                "Cross-tenant mismatch on reply routing token prefix=%s inbox_id=%s",
                row.token_prefix,
                inbox.id,
            )
            continue
        row.last_used_at = now
        await db.flush()
        return row, inbox, tok_hash
    return None, None, None


async def revoke_reply_tokens_for_inbox(db: AsyncSession, inbox_id: int) -> int:
    """Revoke all active reply routing tokens belonging to *inbox_id*."""
    now = utcnow()
    res = await db.execute(
        update(ReplyRoutingToken)
        .where(
            ReplyRoutingToken.inbox_id == inbox_id,
            ReplyRoutingToken.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    await db.flush()
    return int(res.rowcount or 0)
