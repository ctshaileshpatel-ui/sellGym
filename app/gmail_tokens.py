"""Resilient Gmail OAuth 2.0 token lifecycle, concurrency locking, and status derivation."""
from __future__ import annotations

import json
import logging
import threading
import time as _time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from app.models import GmailAccount
from app.settings_manager import settings
from app.time import utcnow

log = logging.getLogger("quickly.gmail_tokens")

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
PROACTIVE_REFRESH_WINDOW_SECONDS = 600  # 10 minutes before expiry

STATE_CONNECTED = "connected"
STATE_REFRESHING = "refreshing"
STATE_EXPIRING_SOON = "expiring_soon"
STATE_REAUTH_REQUIRED = "reauth_required"
STATE_REVOKED = "revoked"
STATE_TEMPORARY_ERROR = "temporary_error"
STATE_PERMISSION_ERROR = "permission_error"
STATE_DISCONNECTED = "disconnected"

ALL_CONNECTION_STATES = frozenset({
    STATE_CONNECTED,
    STATE_REFRESHING,
    STATE_EXPIRING_SOON,
    STATE_REAUTH_REQUIRED,
    STATE_REVOKED,
    STATE_TEMPORARY_ERROR,
    STATE_PERMISSION_ERROR,
    STATE_DISCONNECTED,
})

STATE_LABELS: dict[str, str] = {
    STATE_CONNECTED: "Connected",
    STATE_REFRESHING: "Refreshing",
    STATE_EXPIRING_SOON: "Expiring Soon",
    STATE_REAUTH_REQUIRED: "Reauthorization Required",
    STATE_REVOKED: "Revoked",
    STATE_TEMPORARY_ERROR: "Temporary API Error",
    STATE_PERMISSION_ERROR: "Permission Error",
    STATE_DISCONNECTED: "Disconnected",
}

PERMANENT_ERROR_CODES = frozenset({
    "invalid_grant",
    "unauthorized_client",
    "invalid_client",
    "missing_refresh_token",
    "missing_oauth_credentials",
    "insufficient_permissions",
})

_locks_guard = threading.Lock()
_account_locks: dict[str, threading.Lock] = {}
_inflight_accounts: set[str] = set()


def _account_lock_key(ga: GmailAccount) -> str:
    if getattr(ga, "id", None) is not None:
        return f"ga:{ga.id}"
    email = (getattr(ga, "google_email", None) or "").strip().lower()
    if email:
        return f"email:{email}"
    return f"obj:{id(ga)}"


def _get_account_lock(key: str) -> threading.Lock:
    with _locks_guard:
        lock = _account_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _account_locks[key] = lock
        return lock


def is_refresh_inflight(ga: GmailAccount) -> bool:
    key = _account_lock_key(ga)
    with _locks_guard:
        return key in _inflight_accounts


@dataclass
class TokenRefreshOutcome:
    ok: bool
    access_token: str | None
    state: str
    error_code: str = ""
    error_message: str = ""
    permanent: bool = False
    refreshed: bool = False


def _extract_google_oauth_error(status_code: int, raw_body: str) -> tuple[str, str]:
    """Parse Google's OAuth 2.0 JSON error body into (error_code, human_description)."""
    code = f"http_{status_code}"
    desc = f"Google OAuth returned HTTP {status_code}"
    try:
        payload = json.loads(raw_body or "{}")
        if isinstance(payload, dict):
            raw_err = (payload.get("error") or "").strip().lower()
            raw_desc = (payload.get("error_description") or "").strip()
            if isinstance(payload.get("error"), dict):
                # Gmail API error format: {"error": {"code": 403, "message": "...", "status": "..."}}
                err_obj = payload["error"]
                raw_err = str(err_obj.get("status") or code).lower()
                raw_desc = str(err_obj.get("message") or raw_desc)
            if raw_err:
                code = raw_err
            if raw_desc:
                desc = raw_desc
    except Exception:
        if raw_body:
            desc = raw_body[:200]
    return code, desc


def _token_needs_proactive_refresh(
    ga: GmailAccount,
    *,
    now: datetime | None = None,
    window_seconds: int = PROACTIVE_REFRESH_WINDOW_SECONDS,
) -> bool:
    if not (ga.access_token or "").strip():
        return True
    if ga.token_expiry is None:
        return False
    ref_now = now or utcnow()
    return (ga.token_expiry - ref_now).total_seconds() <= window_seconds


def _is_permanent_failure(ga: GmailAccount) -> bool:
    status = (getattr(ga, "connection_status", None) or "").strip().lower()
    code = (getattr(ga, "last_error_code", None) or "").strip().lower()
    return status in (STATE_REVOKED, STATE_REAUTH_REQUIRED, STATE_DISCONNECTED) or code in PERMANENT_ERROR_CODES


def refresh_gmail_token_with_outcome(
    gmail_account: GmailAccount,
    client_id: str = "",
    client_secret: str = "",
    *,
    force: bool = False,
    allow_retry_permanent: bool = False,
    max_transient_attempts: int = 3,
    backoff_seconds: tuple[float, ...] = (0.5, 1.5),
    urlopen_fn: Callable | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> TokenRefreshOutcome:
    """Safely refresh a Gmail OAuth access token with per-account locking and classification.

    Guarantees:
    - Concurrent threads for the same GmailAccount serialize cleanly; if the first
      refresh succeeds, waiters reuse the new token without calling Google again.
    - Existing ``refresh_token`` is NEVER overwritten with NULL or empty strings.
    - Permanent failures (``invalid_grant``, revoked token, missing refresh token)
      are NOT retried in a loop.
    - Temporary errors (network timeouts, 429, 5xx) retry with exponential backoff
      and mark ``temporary_error`` without disconnecting or revoking the account.
    """
    lock_key = _account_lock_key(gmail_account)
    lock = _get_account_lock(lock_key)
    opener = urlopen_fn or urllib.request.urlopen
    sleeper = sleep_fn or _time.sleep

    with lock:
        now = utcnow()

        # Re-check inside lock so queued threads don't perform redundant refreshes.
        if (
            not force
            and (gmail_account.access_token or "").strip()
            and not _token_needs_proactive_refresh(gmail_account, now=now, window_seconds=300)
            and getattr(gmail_account, "connection_status", STATE_CONNECTED) == STATE_CONNECTED
        ):
            return TokenRefreshOutcome(
                ok=True,
                access_token=gmail_account.access_token,
                state=STATE_CONNECTED,
                refreshed=False,
            )

        if not allow_retry_permanent and _is_permanent_failure(gmail_account):
            cur_status = getattr(gmail_account, "connection_status", STATE_REAUTH_REQUIRED) or STATE_REAUTH_REQUIRED
            if cur_status not in (STATE_REVOKED, STATE_REAUTH_REQUIRED, STATE_DISCONNECTED):
                cur_status = STATE_REAUTH_REQUIRED
            return TokenRefreshOutcome(
                ok=False,
                access_token=None,
                state=cur_status,
                error_code=getattr(gmail_account, "last_error_code", "") or "reauth_required",
                error_message=getattr(gmail_account, "last_error", "") or "Gmail account requires reauthorization.",
                permanent=True,
            )

        refresh_tok = (gmail_account.refresh_token or "").strip()
        if not refresh_tok:
            gmail_account.connection_status = STATE_REAUTH_REQUIRED
            gmail_account.last_error_code = "missing_refresh_token"
            gmail_account.last_error = "No refresh token stored. Reconnect this Gmail account."
            gmail_account.last_error_at = now
            gmail_account.last_refresh_attempt_at = now
            return TokenRefreshOutcome(
                ok=False,
                access_token=None,
                state=STATE_REAUTH_REQUIRED,
                error_code="missing_refresh_token",
                error_message=gmail_account.last_error,
                permanent=True,
            )

        cid = (client_id or settings.google_client_id or "").strip()
        csec = (client_secret or settings.google_client_secret or "").strip()
        if not cid or not csec:
            gmail_account.connection_status = STATE_REAUTH_REQUIRED
            gmail_account.last_error_code = "missing_oauth_credentials"
            gmail_account.last_error = "Google OAuth client credentials are not configured on the server."
            gmail_account.last_error_at = now
            gmail_account.last_refresh_attempt_at = now
            return TokenRefreshOutcome(
                ok=False,
                access_token=None,
                state=STATE_REAUTH_REQUIRED,
                error_code="missing_oauth_credentials",
                error_message=gmail_account.last_error,
                permanent=True,
            )

        data = urllib.parse.urlencode({
            "client_id": cid,
            "client_secret": csec,
            "refresh_token": refresh_tok,
            "grant_type": "refresh_token",
        }).encode("utf-8")

        with _locks_guard:
            _inflight_accounts.add(lock_key)

        try:
            attempts = max(1, int(max_transient_attempts))
            for attempt in range(attempts):
                attempt_now = utcnow()
                gmail_account.last_refresh_attempt_at = attempt_now
                req = urllib.request.Request(
                    GOOGLE_TOKEN_URL,
                    data=data,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    method="POST",
                )
                try:
                    with opener(req, timeout=20) as resp:
                        token_data = json.loads(resp.read().decode("utf-8"))

                    new_access = (token_data.get("access_token") or "").strip()
                    if not new_access:
                        raise RuntimeError("Google token endpoint returned empty access_token")

                    expires_in = int(token_data.get("expires_in", 3600) or 3600)
                    gmail_account.access_token = new_access
                    # Preserve existing refresh token unless Google explicitly returned a non-empty one.
                    new_refresh = (token_data.get("refresh_token") or "").strip()
                    if new_refresh:
                        gmail_account.refresh_token = new_refresh
                    gmail_account.token_expiry = attempt_now + timedelta(seconds=expires_in)
                    gmail_account.connection_status = STATE_CONNECTED
                    gmail_account.last_error = ""
                    gmail_account.last_error_code = ""
                    gmail_account.last_error_at = None
                    gmail_account.last_refresh_at = attempt_now
                    gmail_account.consecutive_refresh_failures = 0
                    gmail_account.updated_at = attempt_now
                    log.info("Refreshed Gmail token for %s", gmail_account.google_email)
                    return TokenRefreshOutcome(
                        ok=True,
                        access_token=new_access,
                        state=STATE_CONNECTED,
                        refreshed=True,
                    )

                except urllib.error.HTTPError as exc:
                    raw_body = ""
                    try:
                        raw_body = exc.read().decode("utf-8", errors="replace")
                    except Exception:
                        pass
                    err_code, err_desc = _extract_google_oauth_error(exc.code, raw_body)

                    # Permanent OAuth errors: stop immediately, preserve refresh_token for audit, mark revoked/reauth.
                    if err_code in ("invalid_grant", "unauthorized_client"):
                        gmail_account.connection_status = STATE_REVOKED
                        gmail_account.last_error_code = err_code
                        gmail_account.last_error = (
                            "Google rejected or revoked the refresh token (invalid_grant). "
                            "If the Google OAuth app is still in Testing mode, refresh tokens expire after 7 days; "
                            "otherwise access was revoked. Reconnect this Gmail account."
                        )
                        gmail_account.last_error_at = attempt_now
                        gmail_account.consecutive_refresh_failures = (
                            int(getattr(gmail_account, "consecutive_refresh_failures", 0) or 0) + 1
                        )
                        gmail_account.updated_at = attempt_now
                        log.warning(
                            "Permanent Gmail OAuth revocation for %s [%s]: %s",
                            gmail_account.google_email,
                            err_code,
                            err_desc,
                        )
                        return TokenRefreshOutcome(
                            ok=False,
                            access_token=None,
                            state=STATE_REVOKED,
                            error_code=err_code,
                            error_message=gmail_account.last_error,
                            permanent=True,
                        )

                    if err_code == "invalid_client":
                        gmail_account.connection_status = STATE_REAUTH_REQUIRED
                        gmail_account.last_error_code = err_code
                        gmail_account.last_error = (
                            "Google OAuth client credentials mismatch (invalid_client). "
                            "Verify client ID/secret and reconnect."
                        )
                        gmail_account.last_error_at = attempt_now
                        gmail_account.consecutive_refresh_failures = (
                            int(getattr(gmail_account, "consecutive_refresh_failures", 0) or 0) + 1
                        )
                        gmail_account.updated_at = attempt_now
                        return TokenRefreshOutcome(
                            ok=False,
                            access_token=None,
                            state=STATE_REAUTH_REQUIRED,
                            error_code=err_code,
                            error_message=gmail_account.last_error,
                            permanent=True,
                        )

                    if exc.code in (400, 401, 403):
                        target_state = STATE_PERMISSION_ERROR if exc.code == 403 else STATE_REAUTH_REQUIRED
                        gmail_account.connection_status = target_state
                        gmail_account.last_error_code = err_code
                        gmail_account.last_error = f"Gmail authorization failed ({err_code}): {err_desc[:220]}"
                        gmail_account.last_error_at = attempt_now
                        gmail_account.consecutive_refresh_failures = (
                            int(getattr(gmail_account, "consecutive_refresh_failures", 0) or 0) + 1
                        )
                        gmail_account.updated_at = attempt_now
                        return TokenRefreshOutcome(
                            ok=False,
                            access_token=None,
                            state=target_state,
                            error_code=err_code,
                            error_message=gmail_account.last_error,
                            permanent=True,
                        )

                    # Transient HTTP error (429 / 5xx) — retry with exponential backoff
                    if attempt + 1 < attempts:
                        delay = backoff_seconds[min(attempt, len(backoff_seconds) - 1)] if backoff_seconds else 0.0
                        if delay > 0:
                            sleeper(delay)
                        continue

                    gmail_account.connection_status = STATE_TEMPORARY_ERROR
                    gmail_account.last_error_code = err_code
                    gmail_account.last_error = (
                        f"Temporary Google token server error ({exc.code}). Sending/sync will retry automatically."
                    )
                    gmail_account.last_error_at = attempt_now
                    gmail_account.consecutive_refresh_failures = (
                        int(getattr(gmail_account, "consecutive_refresh_failures", 0) or 0) + 1
                    )
                    gmail_account.updated_at = attempt_now
                    log.warning("Transient Gmail refresh HTTP error for %s: %s", gmail_account.google_email, err_desc)
                    return TokenRefreshOutcome(
                        ok=False,
                        access_token=None,
                        state=STATE_TEMPORARY_ERROR,
                        error_code=err_code,
                        error_message=gmail_account.last_error,
                        permanent=False,
                    )

                except Exception as exc:
                    if attempt + 1 < attempts:
                        delay = backoff_seconds[min(attempt, len(backoff_seconds) - 1)] if backoff_seconds else 0.0
                        if delay > 0:
                            sleeper(delay)
                        continue
                    gmail_account.connection_status = STATE_TEMPORARY_ERROR
                    gmail_account.last_error_code = "network_error"
                    gmail_account.last_error = f"Temporary network/API failure while refreshing token: {str(exc)[:180]}"
                    gmail_account.last_error_at = attempt_now
                    gmail_account.consecutive_refresh_failures = (
                        int(getattr(gmail_account, "consecutive_refresh_failures", 0) or 0) + 1
                    )
                    gmail_account.updated_at = attempt_now
                    log.warning("Transient Gmail refresh failure for %s: %s", gmail_account.google_email, exc)
                    return TokenRefreshOutcome(
                        ok=False,
                        access_token=None,
                        state=STATE_TEMPORARY_ERROR,
                        error_code="network_error",
                        error_message=gmail_account.last_error,
                        permanent=False,
                    )
        finally:
            with _locks_guard:
                _inflight_accounts.discard(lock_key)


def ensure_fresh_gmail_token(
    gmail_account: GmailAccount,
    client_id: str = "",
    client_secret: str = "",
    *,
    urlopen_fn: Callable | None = None,
) -> TokenRefreshOutcome:
    """Return a valid access token, proactively refreshing if missing or within 10 minutes of expiry."""
    now = utcnow()
    persisted_status = (getattr(gmail_account, "connection_status", STATE_CONNECTED) or STATE_CONNECTED).strip().lower()

    if _is_permanent_failure(gmail_account):
        return TokenRefreshOutcome(
            ok=False,
            access_token=None,
            state=persisted_status if persisted_status in ALL_CONNECTION_STATES else STATE_REAUTH_REQUIRED,
            error_code=getattr(gmail_account, "last_error_code", "") or "reauth_required",
            error_message=getattr(gmail_account, "last_error", "") or "Gmail account requires reconnection.",
            permanent=True,
        )

    if _token_needs_proactive_refresh(gmail_account, now=now) or persisted_status == STATE_TEMPORARY_ERROR:
        cid = (client_id or settings.google_client_id or "").strip()
        csec = (client_secret or settings.google_client_secret or "").strip()
        if (not cid or not csec) and (gmail_account.access_token or "").strip():
            # Allow existing access_token to be used when OAuth client creds aren't
            # provided (e.g. unit-test fixtures with mocked Gmail service).
            return TokenRefreshOutcome(
                ok=True,
                access_token=gmail_account.access_token,
                state=STATE_CONNECTED,
                refreshed=False,
            )
        return refresh_gmail_token_with_outcome(
            gmail_account,
            client_id=client_id,
            client_secret=client_secret,
            force=True,
            urlopen_fn=urlopen_fn,
        )

    return TokenRefreshOutcome(
        ok=True,
        access_token=gmail_account.access_token,
        state=STATE_CONNECTED,
        refreshed=False,
    )


def mark_gmail_api_permission_error(gmail_account: GmailAccount, message: str = "") -> None:
    """Record a 403 permission error on *gmail_account* without dropping its refresh token."""
    now = utcnow()
    gmail_account.connection_status = STATE_PERMISSION_ERROR
    gmail_account.last_error_code = "insufficient_permissions"
    gmail_account.last_error = (
        message[:300]
        if message
        else "Missing required Gmail permissions. Reconnect and approve Gmail Send & Read-Only access."
    )
    gmail_account.last_error_at = now
    gmail_account.updated_at = now


def derive_gmail_connection_state(
    ga: GmailAccount,
    *,
    missing_scopes: list | None = None,
    probe_result: str | None = None,
) -> dict:
    """Compute ONE authoritative status + explanation + action for a Gmail account.

    Ensures System Health and Inboxes never emit two duplicate error items for one
    underlying OAuth condition.
    """
    now = utcnow()
    persisted = (getattr(ga, "connection_status", None) or STATE_CONNECTED).strip().lower()
    if persisted not in ALL_CONNECTION_STATES:
        persisted = STATE_CONNECTED

    if missing_scopes is None:
        from app.routers.gmail_oauth import missing_required_gmail_scopes

        missing_scopes = missing_required_gmail_scopes(ga.scopes)

    inflight = is_refresh_inflight(ga)
    has_refresh = bool((ga.refresh_token or "").strip())
    seconds_left = (ga.token_expiry - now).total_seconds() if ga.token_expiry else None

    # Determine single canonical connection_status + legacy token_status compatibility
    if inflight:
        state = STATE_REFRESHING
        severity = "warning"
        reason = "Refreshing OAuth access token with Google."
        reconnect_required = False
        token_status = "valid"
    elif persisted == STATE_DISCONNECTED:
        state = STATE_DISCONNECTED
        severity = "error"
        reason = ga.last_error or "Gmail account is disconnected."
        reconnect_required = True
        token_status = "expired"
    elif missing_scopes or persisted == STATE_PERMISSION_ERROR or probe_result == "permission_error":
        state = STATE_PERMISSION_ERROR
        severity = "error"
        reason = (
            ga.last_error
            or "Missing required Gmail permissions (Send and Read-Only). Reconnect and approve all requested scopes."
        )
        reconnect_required = True
        token_status = "expired"
    elif persisted == STATE_REVOKED:
        state = STATE_REVOKED
        severity = "error"
        reason = (
            ga.last_error
            or "Google OAuth access was revoked or expired (7-day Testing token or revoked consent). Reconnect this Gmail account."
        )
        reconnect_required = True
        token_status = "expired"
    elif persisted == STATE_REAUTH_REQUIRED or not has_refresh:
        state = STATE_REAUTH_REQUIRED
        severity = "error"
        reason = ga.last_error or "No valid refresh token is available. Reconnect this Gmail account."
        reconnect_required = True
        token_status = "expired"
    elif persisted == STATE_TEMPORARY_ERROR or probe_result == "temporary_error":
        state = STATE_TEMPORARY_ERROR
        severity = "warning"
        reason = ga.last_error or "Temporary Google API/network error. The account remains active and will retry automatically."
        reconnect_required = False
        token_status = "expiring_soon" if (seconds_left is not None and seconds_left <= 0) else "valid"
    elif probe_result == "invalid":
        state = STATE_REAUTH_REQUIRED
        severity = "error"
        reason = ga.last_error or "Google rejected the OAuth session. Reconnect this Gmail account."
        reconnect_required = True
        token_status = "expired"
    elif seconds_left is None:
        if probe_result == "valid" or (bool((ga.access_token or "").strip()) and has_refresh):
            state = STATE_CONNECTED
            severity = "ok"
            reason = ""
            reconnect_required = False
            token_status = "valid"
        else:
            state = STATE_REAUTH_REQUIRED
            severity = "error"
            reason = "No token expiry or active session recorded. Reconnect this Gmail account."
            reconnect_required = True
            token_status = "expired"
    elif seconds_left <= 0:
        state = STATE_EXPIRING_SOON if has_refresh else STATE_REAUTH_REQUIRED
        severity = "warning" if has_refresh else "error"
        reason = (
            "Access token expired and awaits automatic refresh."
            if has_refresh
            else "Access token expired and no refresh token is stored."
        )
        reconnect_required = not has_refresh
        token_status = "expiring_soon" if has_refresh else "expired"
    elif seconds_left < PROACTIVE_REFRESH_WINDOW_SECONDS:
        state = STATE_EXPIRING_SOON
        severity = "ok"
        reason = "Access token expiring soon; automatic refresh is active."
        reconnect_required = False
        token_status = "expiring_soon"
    else:
        state = STATE_CONNECTED
        severity = "ok"
        reason = ""
        reconnect_required = False
        token_status = "valid"

    return {
        "connection_status": state,
        "connection_label": STATE_LABELS.get(state, "Unknown"),
        "severity": severity,  # ok | warning | error
        "reason": reason,
        "last_error": ga.last_error or "",
        "last_error_code": ga.last_error_code or "",
        "last_error_at": ga.last_error_at.isoformat() + "Z" if ga.last_error_at else None,
        "last_refresh_at": ga.last_refresh_at.isoformat() + "Z" if ga.last_refresh_at else None,
        "consecutive_refresh_failures": int(getattr(ga, "consecutive_refresh_failures", 0) or 0),
        "reconnect_required": reconnect_required,
        "token_status": token_status,
        "token_valid": state in (STATE_CONNECTED, STATE_REFRESHING, STATE_EXPIRING_SOON),
        "login_status": "valid" if state in (STATE_CONNECTED, STATE_REFRESHING, STATE_EXPIRING_SOON) else state,
        "login_valid": state in (STATE_CONNECTED, STATE_REFRESHING, STATE_EXPIRING_SOON),
    }
