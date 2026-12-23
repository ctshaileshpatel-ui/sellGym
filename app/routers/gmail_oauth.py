"""Gmail / G Suite OAuth 2.0 routes for connecting accounts."""
import hmac
import json
import logging
import re
import secrets
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import delete as sa_delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, get_current_user, is_super_admin, owner_clause
from app.settings_manager import settings
from app.database import get_db
from app.models import Inbox, GmailAccount, OAuthState, PendingOAuthConnect
from app.schemas import ConnectUrlRequest, ConnectUrlResponse

log = logging.getLogger("quickly.gmail_oauth")

router = APIRouter(tags=["gmail-oauth"])
# Public router – no auth required. Google redirects the browser here
# after the user consents; the httpOnly cookie may not be present on the
# callback request (cross-site redirect, session expiry, dev overrides).
callback_router = APIRouter(tags=["gmail-oauth"])

# Google OAuth endpoints
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_OPENID_SCOPES = ("openid", "email")
GMAIL_REQUIRED_SCOPES = (GMAIL_SEND_SCOPE,)
GMAIL_AUTH_SCOPES = (GMAIL_SEND_SCOPE, *GMAIL_OPENID_SCOPES)
GMAIL_LEGACY_FULL_SCOPES = {
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/gmail.modify",
}
GMAIL_SCOPE = " ".join(GMAIL_AUTH_SCOPES)


def _parse_scopes(scopes_str: str | None) -> list[str]:
    """Parse space-, comma-, or JSON-array-formatted OAuth scope strings."""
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
        except json.JSONDecodeError:
            pass
    return [s for s in re.split(r"[\s,]+", raw) if s]


def missing_required_gmail_scopes(scopes_str: str | None) -> list[str]:
    """Return required Gmail scopes missing from *scopes_str*.

    Requires ``gmail.send`` (or legacy supersets ``mail.google.com`` /
    ``gmail.modify``). Both existing ``gmail.send + gmail.readonly`` accounts
    and newer ``gmail.send``-only accounts remain valid without forcing
    disconnection or reauthorization.
    """
    granted = set(_parse_scopes(scopes_str))
    if granted & GMAIL_LEGACY_FULL_SCOPES:
        return []
    return [scope for scope in GMAIL_REQUIRED_SCOPES if scope not in granted]


def active_gmail_auth_scope_string() -> str:
    """Return the space-separated Google OAuth scope string for inbox connection."""
    from app.reply_routing import is_gmail_send_only_mode

    if is_gmail_send_only_mode():
        return " ".join((GMAIL_SEND_SCOPE, *GMAIL_OPENID_SCOPES))
    return " ".join((GMAIL_SEND_SCOPE, GMAIL_READONLY_SCOPE))


@router.get("/api/gmail/status")
async def gmail_oauth_status(db: AsyncSession = Depends(get_db)):
    """Check if Google OAuth credentials are configured."""
    from app.app_settings import get_google_oauth_credentials
    client_id, client_secret = await get_google_oauth_credentials(db)
    configured = bool(client_id and client_secret)
    return {
        "configured": configured,
        "redirect_uri": settings.google_redirect_uri,
    }


@router.get("/api/gmail/accounts")
async def list_gmail_accounts(
    db: AsyncSession = Depends(get_db),
    _user=Depends(get_current_user),
):
    """List all connected Gmail accounts."""
    result = await db.execute(
        select(GmailAccount, Inbox)
        .join(Inbox, GmailAccount.inbox_id == Inbox.id)
        .where(owner_clause(Inbox, _user))
        .order_by(GmailAccount.created_at.desc())
    )
    rows = result.all()
    return [
        {
            "id": ga.id,
            "inbox_id": ga.inbox_id,
            "google_email": ga.google_email,
            "inbox_email": inbox.email,
            "inbox_display_name": inbox.display_name,
            "max_emails_per_day": inbox.max_emails_per_day,
            "token_expiry": ga.token_expiry.isoformat() if ga.token_expiry else None,
            "connected_at": ga.created_at.isoformat() if ga.created_at else None,
        }
        for ga, inbox in rows
    ]


@router.get("/api/gmail/permissions")
async def check_gmail_permissions(
    db: AsyncSession = Depends(get_db),
    _user=Depends(get_current_user),
):
    """Check permissions/scopes for all connected Gmail accounts."""
    result = await db.execute(
        select(GmailAccount, Inbox)
        .join(Inbox, GmailAccount.inbox_id == Inbox.id)
        .where(owner_clause(Inbox, _user))
        .order_by(GmailAccount.created_at.desc())
    )
    rows = result.all()
    
    # Available Gmail API scopes
    available_scopes = {
        "https://www.googleapis.com/auth/gmail.send": {
            "name": "Send Email",
            "description": "Send email on your behalf",
            "category": "Send"
        },
        "https://www.googleapis.com/auth/gmail.readonly": {
            "name": "Read Email",
            "description": "Read all your email messages and settings",
            "category": "Read"
        },
        "https://www.googleapis.com/auth/gmail.modify": {
            "name": "Modify Email",
            "description": "Read, compose, send, and modify email",
            "category": "Full Access"
        },
        "https://www.googleapis.com/auth/gmail.compose": {
            "name": "Compose Email",
            "description": "Manage drafts and send emails",
            "category": "Compose"
        },
        "https://www.googleapis.com/auth/gmail.labels": {
            "name": "Manage Labels",
            "description": "Manage mailbox labels",
            "category": "Organization"
        },
        "https://www.googleapis.com/auth/gmail.settings.basic": {
            "name": "Basic Settings",
            "description": "Manage your basic mail settings",
            "category": "Settings"
        },
        "https://www.googleapis.com/auth/userinfo.email": {
            "name": "Email Address",
            "description": "See your primary email address",
            "category": "Profile"
        },
        "https://www.googleapis.com/auth/userinfo.profile": {
            "name": "Personal Info",
            "description": "See your personal info",
            "category": "Profile"
        }
    }

    accounts_data = []
    from app.gmail_tokens import derive_gmail_connection_state
    from app.inbound_forwarder import get_forward_provider_status

    relay_status = get_forward_provider_status()

    for ga, inbox in rows:
        # Parse the scopes stored in the database (space-separated)
        granted_scopes = _parse_scopes(ga.scopes)
        granted_set = set(granted_scopes)
        
        # Build granted scopes details
        granted_details = []
        for scope in granted_scopes:
            if scope in available_scopes:
                granted_details.append({
                    "scope": scope,
                    **available_scopes[scope]
                })
            else:
                granted_details.append({
                    "scope": scope,
                    "name": scope.split('/')[-1],
                    "description": "Legacy or custom scope",
                    "category": "Other"
                })
        
        # Validate required Gmail send + readonly scopes (legacy supersets stay valid)
        missing_scopes = []
        for req_scope in missing_required_gmail_scopes(ga.scopes):
            missing_scopes.append({
                "scope": req_scope,
                **available_scopes[req_scope],
            })

        derived = derive_gmail_connection_state(ga, missing_scopes=missing_scopes)
        
        accounts_data.append({
            "id": ga.id,
            "inbox_id": ga.inbox_id,
            "google_email": ga.google_email,
            "inbox_display_name": inbox.display_name,
            "token_status": derived["token_status"],
            "token_valid": derived["token_valid"],
            "connection_status": derived["connection_status"],
            "connection_label": derived["connection_label"],
            "severity": derived["severity"],
            "reason": derived["reason"],
            "reconnect_required": derived["reconnect_required"],
            "last_error": derived["last_error"],
            "last_error_code": derived["last_error_code"],
            "last_refresh_at": derived["last_refresh_at"],
            "token_expiry": ga.token_expiry.isoformat() if ga.token_expiry else None,
            "granted_scopes": granted_details,
            "missing_scopes": missing_scopes,
            "reauth_recommended": bool(
                granted_set & (GMAIL_LEGACY_FULL_SCOPES | {GMAIL_READONLY_SCOPE})
            ),
            "send_only": GMAIL_SEND_SCOPE in granted_set and not bool(
                granted_set & (GMAIL_LEGACY_FULL_SCOPES | {GMAIL_READONLY_SCOPE})
            ),
            "can_refresh": bool(ga.refresh_token),
            "dual_delivery_enabled": bool(getattr(inbox, "dual_delivery_enabled", True)),
            "dual_delivery_status": (
                "disabled"
                if not bool(getattr(inbox, "dual_delivery_enabled", True))
                else ("active" if relay_status.get("configured") else "relay_unconfigured")
            ),
            "dual_delivery_provider": relay_status.get("active_provider"),
            "connected_at": ga.created_at.isoformat() if ga.created_at else None,
        })
    
    return {
        "accounts": accounts_data,
        "dual_delivery_relay": relay_status,
        "available_scopes": [
            {"scope": scope, **details}
            for scope, details in available_scopes.items()
        ]
    }


@router.get("/oauth/google/authorize")
async def google_authorize(
    display_name: str = "",
    max_per_day: int = 50,
    ramp_up_enabled: bool = False,
    ramp_up_start: int = 1,
    ramp_up_step_size: int = 1,
    reconnect: bool = False,
    db: AsyncSession = Depends(get_db),
    _user=Depends(get_current_user),
):
    """Redirect user to Google consent screen."""
    from app.billing import enforce_inbox_quota
    from app.app_settings import get_google_oauth_credentials

    await enforce_inbox_quota(db, _user, allow_existing=reconnect)
    client_id, client_secret = await get_google_oauth_credentials(db)
    if not client_id or not client_secret:
        raise HTTPException(400, "Google OAuth not configured. Save your credentials in Settings first.")

    # CSRF nonce
    from app.time import utcnow
    csrf_token = secrets.token_urlsafe(32)
    csrf_state = OAuthState(
        state_token=csrf_token,
        purpose="inbox_google",
        metadata_json=json.dumps({
            "display_name": display_name,
            "max_per_day": max_per_day,
            "ramp_up_enabled": ramp_up_enabled,
            "ramp_up_start": ramp_up_start,
            "ramp_up_step_size": ramp_up_step_size,
            "owner_id": _user.id,
        }),
        expires_at=utcnow() + timedelta(minutes=10),
    )
    db.add(csrf_state)
    await db.flush()

    # Embed the nonce as the OAuth state parameter
    state_data = json.dumps({
        "display_name": display_name,
        "max_per_day": max_per_day,
        "ramp_up_enabled": ramp_up_enabled,
        "ramp_up_start": ramp_up_start,
        "ramp_up_step_size": ramp_up_step_size,
        "owner_id": _user.id,
        "_csrf": csrf_token,
    })

    params = {
        "client_id": client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": active_gmail_auth_scope_string(),
        "access_type": "offline",
        "prompt": "consent",
        "state": state_data,
    }
    url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    return RedirectResponse(url)


@callback_router.get("/oauth/google/callback")
async def google_callback(
    request: Request,
    background_tasks: BackgroundTasks,
    code: str = "",
    error: str = "",
    state: str = "{}",
    db: AsyncSession = Depends(get_db),
):
    """Handle Google OAuth callback — exchange code for tokens, create inbox + gmail_account."""
    if error:
        raise HTTPException(400, f"Google OAuth error: {error}")
    if not code:
        raise HTTPException(400, "No authorization code received")

    # Parse state
    try:
        state_data = json.loads(state)
    except (json.JSONDecodeError, TypeError):
        state_data = {}
    display_name = state_data.get("display_name", "")
    max_per_day = state_data.get("max_per_day", 50)
    wait_minutes_between = state_data.get("wait_minutes_between", 5)
    max_jitter_seconds = state_data.get("max_jitter_seconds", 180)
    tracking_domain = state_data.get("tracking_domain", "") or None
    ramp_up_enabled = bool(state_data.get("ramp_up_enabled", False))
    ramp_up_start = int(state_data.get("ramp_up_start", 1))
    ramp_up_step_size = int(state_data.get("ramp_up_step_size", 1))
    source = state_data.get("source", "")
    owner_id = state_data.get("owner_id")

    # Validate CSRF nonce (single-use)
    csrf_token = state_data.get("_csrf", "")
    if not csrf_token:
        raise HTTPException(403, "Missing CSRF token in OAuth state")
    csrf_result = await db.execute(
        select(OAuthState).where(OAuthState.state_token == csrf_token)
    )
    csrf_record = csrf_result.scalar_one_or_none()
    if csrf_record is None:
        raise HTTPException(403, "Invalid or expired OAuth state")
    from app.time import utcnow as _utcnow_fn
    if not hmac.compare_digest(csrf_record.purpose, "inbox_google"):
        await db.delete(csrf_record)
        await db.flush()
        raise HTTPException(403, "Invalid OAuth state purpose")
    if csrf_record.expires_at < _utcnow_fn():
        await db.delete(csrf_record)
        await db.flush()
        raise HTTPException(403, "OAuth state expired")
    await db.delete(csrf_record)
    await db.flush()

    # Fetch OAuth credentials from DB
    from app.app_settings import get_google_oauth_credentials
    client_id, client_secret = await get_google_oauth_credentials(db)

    # Exchange code for tokens
    token_data = _exchange_code(code, client_id, client_secret, settings.google_redirect_uri)
    if not token_data:
        raise HTTPException(502, "Failed to exchange authorization code for tokens")

    access_token = (token_data.get("access_token") or "").strip()
    refresh_token = (token_data.get("refresh_token") or "").strip()
    id_token = (token_data.get("id_token") or "").strip()
    expires_in = int(token_data.get("expires_in", 3600) or 3600)
    raw_returned_scope = (token_data.get("scope") or "").strip()
    scopes_str = raw_returned_scope or active_gmail_auth_scope_string()
    now_utc = _utcnow_fn()
    token_expiry = now_utc + timedelta(seconds=expires_in)

    if raw_returned_scope:
        missing = missing_required_gmail_scopes(raw_returned_scope)
        if missing:
            log.warning(
                "Gmail OAuth rejected insufficient scopes (missing=%s)",
                [s.rsplit("/", 1)[-1] for s in missing],
            )
            base = settings.base_url.rstrip("/")
            if source == "connect_url":
                return HTMLResponse(
                    "<h3>Insufficient Gmail permissions granted</h3>"
                    "<p>sellGym requires Gmail Send permission to send your outreach "
                    "campaigns. Please reopen your connection link and approve the permission.</p>",
                    status_code=403,
                )
            missing_names = ",".join(s.rsplit("/", 1)[-1] for s in missing)
            target = (
                f"{base}/inboxes?oauth_error=missing_permissions"
                f"&missing={urllib.parse.quote(missing_names)}"
            )
            return RedirectResponse(target, status_code=303)

    # Get user email from Google without calling gmail.readonly endpoints in send-only mode
    try:
        email = (
            _get_user_email(access_token, id_token=id_token or None, scopes_str=scopes_str)
            or ""
        ).strip().lower()
    except TypeError:
        # Backward-compat for tests monkeypatching _get_user_email(token)
        email = (_get_user_email(access_token) or "").strip().lower()
    if not email:
        raise HTTPException(502, "Failed to get email address from Google")

    # Check if an ACTIVE inbox already exists for this email (across all users)
    base = settings.base_url.rstrip("/")
    active_res = await db.execute(
        select(Inbox)
        .where(func.lower(Inbox.email) == email, Inbox.is_deleted.isnot(True))
        .limit(1)
    )
    active_inbox = active_res.scalar_one_or_none()

    if (
        active_inbox is not None
        and owner_id is not None
        and active_inbox.owner_id is not None
        and int(active_inbox.owner_id) != int(owner_id)
    ):
        if source == "connect_url":
            return HTMLResponse(
                "<h3>Email already connected</h3>"
                f"<p><strong>{email}</strong> is already connected to another sellGym workspace. "
                "Please disconnect or delete it from that workspace before connecting it here.</p>",
                status_code=409,
            )
        target = (
            f"{base}/inboxes?oauth_error=inbox_in_use"
            f"&email={urllib.parse.quote(email)}"
        )
        return RedirectResponse(target, status_code=303)

    if active_inbox is not None:
        inbox = active_inbox
        if inbox.owner_id is None and owner_id is not None:
            inbox.owner_id = int(owner_id)
    elif owner_id is not None:
        # Reactivate this user's own soft-deleted inbox row if present; otherwise create a fresh row.
        deleted_res = await db.execute(
            select(Inbox)
            .where(
                func.lower(Inbox.email) == email,
                Inbox.owner_id == int(owner_id),
                Inbox.is_deleted.is_(True),
            )
            .order_by(Inbox.id.desc())
            .limit(1)
        )
        inbox = deleted_res.scalar_one_or_none()
    else:
        inbox = None

    existing_ga = None
    if inbox is not None:
        existing_ga = (
            await db.execute(select(GmailAccount).where(GmailAccount.inbox_id == inbox.id))
        ).scalar_one_or_none()

    # Preserve an existing valid refresh token if Google omits one on reconnect,
    # and never overwrite a non-empty refresh token with NULL or an empty string.
    effective_refresh_token = refresh_token or (existing_ga.refresh_token.strip() if existing_ga and existing_ga.refresh_token else "")
    if not effective_refresh_token:
        raise HTTPException(
            400,
            "No refresh token received. Revoke access at https://myaccount.google.com/permissions and try again.",
        )

    if owner_id is not None:
        from app.billing import enforce_inbox_quota
        from app.models import User

        owner_user = await db.get(User, int(owner_id))
        if owner_user is not None:
            await enforce_inbox_quota(
                db,
                owner_user,
                allow_existing=bool(inbox and not getattr(inbox, "is_deleted", False)),
            )

    if inbox:
        # Update existing (or reactivate previously soft-deleted) inbox to gmail provider
        inbox.provider = "gmail"
        if getattr(inbox, "is_deleted", False):
            inbox.is_deleted = False
            inbox.deleted_at = None
            inbox.paused = False
        if display_name:
            inbox.display_name = display_name
        # Update or create GmailAccount
        ga = existing_ga
        if ga:
            ga.access_token = access_token
            if refresh_token:
                ga.refresh_token = refresh_token
            ga.token_expiry = token_expiry
            if scopes_str:
                ga.scopes = scopes_str
            ga.google_email = email
            ga.connection_status = "connected"
            ga.last_error = ""
            ga.last_error_code = ""
            ga.last_error_at = None
            ga.last_refresh_at = now_utc
            ga.consecutive_refresh_failures = 0
            ga.updated_at = now_utc
        else:
            ga = GmailAccount(
                inbox_id=inbox.id,
                google_email=email,
                access_token=access_token,
                refresh_token=effective_refresh_token,
                token_expiry=token_expiry,
                scopes=scopes_str or None,
                connection_status="connected",
                last_error="",
                last_error_code="",
                last_refresh_at=now_utc,
                consecutive_refresh_failures=0,
            )
            db.add(ga)
    else:
        # Create new inbox + gmail account
        inbox = Inbox(
            owner_id=int(owner_id) if owner_id is not None else None,
            email=email,
            display_name=display_name or email.split("@")[0],
            max_emails_per_day=max_per_day,
            wait_minutes_between=wait_minutes_between,
            max_jitter_seconds=max_jitter_seconds,
            provider="gmail",
            tracking_domain=tracking_domain,
            ramp_up_enabled=ramp_up_enabled,
            ramp_up_start=ramp_up_start,
            ramp_up_step_size=ramp_up_step_size,
            ramp_up_started_at=now_utc if ramp_up_enabled else None,
        )
        db.add(inbox)
        await db.flush()

        ga = GmailAccount(
            inbox_id=inbox.id,
            google_email=email,
            access_token=access_token,
            refresh_token=effective_refresh_token,
            token_expiry=token_expiry,
            scopes=scopes_str or None,
            connection_status="connected",
            last_error="",
            last_error_code="",
            last_refresh_at=now_utc,
            consecutive_refresh_failures=0,
        )
        db.add(ga)

    await db.flush()
    log.info("Gmail OAuth connected: %s (inbox_id=%s)", email, inbox.id)
    from app.reply_routing import has_gmail_read_scope
    from app.unibox import queue_sync_for_inbox

    if has_gmail_read_scope(scopes_str):
        background_tasks.add_task(queue_sync_for_inbox, inbox.id, "oauth-connect")

    # schedule a background synchronization of the new inbox and ensure any
    # existing push watches are registered.  use a separate session so the
    # request commit isn't tied to the long‑running work.

    # Redirect to the front‑end inboxes page or a public success page for connect-URL flows
    base = settings.base_url.rstrip('/')
    if source == "connect_url":
        from app.auth import SECRET_KEY
        sig = hmac.new(SECRET_KEY.encode(), email.encode(), "sha256").hexdigest()[:12]
        target = f"{base}/oauth/connected?email=" + urllib.parse.quote(email) + "&sig=" + sig
    else:
        target = f"{base}/inboxes?connected=" + urllib.parse.quote(email)
    return RedirectResponse(target, status_code=303)


async def _revoke_google_tokens_bg(tokens: list[str], inbox_id: int) -> None:
    """Best-effort Google OAuth token revocation with short timeout.

    Revoking the ``refresh_token`` invalidates the entire OAuth grant.  If
    Google returns an error (for example ``invalid_token`` because access was
    already revoked via Google Account permissions) or is temporarily
    unreachable, log safely without ever exposing token values.
    """
    if not tokens:
        return
    import httpx

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            for tok in tokens:
                if not tok:
                    continue
                try:
                    resp = await client.post(
                        GOOGLE_REVOKE_URL,
                        data={"token": tok},
                        headers={"content-type": "application/x-www-form-urlencoded"},
                    )
                    if resp.status_code in (200, 400):
                        # 200 = revoked cleanly; 400 = already revoked/expired
                        return
                except Exception:
                    continue
    except Exception as exc:
        log.debug("Google token revoke skipped inbox_id=%s: %s", inbox_id, exc)


@router.delete("/api/gmail/accounts/{account_id}")
async def disconnect_gmail(
    account_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    _user=Depends(get_current_user),
):
    """Disconnect a Gmail account (ownership enforced, local wipe + upstream revoke)."""
    from app.models import GmailAttachment, GmailMessage, GmailSyncState, GmailThread

    result = await db.execute(
        select(GmailAccount).where(GmailAccount.id == account_id)
    )
    ga = result.scalar_one_or_none()
    if not ga:
        raise HTTPException(404, "Gmail account not found")

    # Enforce strict inbox ownership (404 prevents cross-tenant enumeration).
    result2 = await db.execute(select(Inbox).where(Inbox.id == ga.inbox_id))
    inbox = result2.scalar_one_or_none()
    if inbox is not None:
        ensure_owner(inbox, _user, "Gmail account not found")
    elif not is_super_admin(_user):
        raise HTTPException(404, "Gmail account not found")

    email = ga.google_email
    inbox_id = ga.inbox_id
    tokens_to_revoke = [t for t in (ga.refresh_token, ga.access_token) if t]

    # Guard against revoking a shared Google grant if another active inbox uses
    # the same Google account email.
    shared_row = await db.execute(
        select(GmailAccount.id)
        .where(
            GmailAccount.id != ga.id,
            func.lower(GmailAccount.google_email) == (email or "").strip().lower(),
        )
        .limit(1)
    )
    has_shared_grant = shared_row.scalar_one_or_none() is not None

    # Purge OAuth tokens, reply routing tokens, and mirrored Gmail content immediately before commit.
    from app.reply_routing import revoke_reply_tokens_for_inbox

    await revoke_reply_tokens_for_inbox(db, inbox_id)
    await db.execute(sa_delete(GmailAccount).where(GmailAccount.id == ga.id))
    await db.execute(sa_delete(GmailSyncState).where(GmailSyncState.inbox_id == inbox_id))
    await db.execute(sa_delete(GmailAttachment).where(GmailAttachment.inbox_id == inbox_id))
    await db.execute(sa_delete(GmailMessage).where(GmailMessage.inbox_id == inbox_id))
    await db.execute(sa_delete(GmailThread).where(GmailThread.inbox_id == inbox_id))

    if inbox and inbox.provider == "gmail":
        inbox.provider = "resend"  # revert so non-OAuth config remains usable if needed
    await db.commit()

    if tokens_to_revoke and not has_shared_grant:
        background_tasks.add_task(_revoke_google_tokens_bg, tokens_to_revoke, inbox_id)
    elif has_shared_grant:
        log.info(
            "Gmail disconnected locally for inbox_id=%s (%s); skipping upstream revoke due to shared grant",
            inbox_id,
            email,
        )

    log.info("Gmail disconnected: %s (inbox_id=%s)", email, inbox_id)
    return {"ok": True, "email": email}


# ---- Helper functions ----

def _exchange_code(code: str, client_id: str, client_secret: str, redirect_uri: str) -> dict | None:
    """Exchange authorization code for access/refresh tokens."""
    data = urllib.parse.urlencode({
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode()

    req = urllib.request.Request(
        GOOGLE_TOKEN_URL,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        log.error("Google token exchange error: %s", e)
        return None


def _extract_email_from_id_token(id_token: str | None) -> str | None:
    """Decode email claim from Google's direct TLS token-exchange ``id_token``."""
    import base64

    if not id_token or id_token.count(".") < 2:
        return None
    try:
        payload_b64 = id_token.split(".")[1]
        padding = "=" * (-len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode((payload_b64 + padding).encode("ascii")).decode("utf-8"))
        email = (claims.get("email") or "").strip().lower()
        if email and claims.get("email_verified") is not False:
            return email
    except Exception:
        return None
    return None


def _get_user_email(
    access_token: str,
    *,
    id_token: str | None = None,
    scopes_str: str | None = None,
) -> str | None:
    """Resolve the connected mailbox email without requiring ``gmail.readonly``.

    In Send-Only mode, uses Google's OpenID Connect UserInfo endpoint (or the
    ``id_token`` returned alongside ``access_token`` during code exchange).
    Falls back to Gmail ``users.getProfile`` ONLY when the token explicitly
    carries a Gmail read scope.
    """
    from app.reply_routing import has_gmail_read_scope

    lookup_url = GMAIL_PROFILE_URL if has_gmail_read_scope(scopes_str) else GOOGLE_USERINFO_URL
    req = urllib.request.Request(
        lookup_url,
        headers={"Authorization": f"Bearer {access_token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
            email = (data.get("email") or data.get("emailAddress") or "").strip().lower()
            if email:
                return email
    except Exception as e:
        log.warning("Google user email lookup (%s) failed: %s", lookup_url, e)

    return _extract_email_from_id_token(id_token)


def refresh_access_token(
    gmail_account: GmailAccount,
    client_id: str = "",
    client_secret: str = "",
    *,
    force: bool = True,
    allow_retry_permanent: bool = False,
) -> str | None:
    """Refresh the access token using the refresh token. Updates the model in-place.

    Uses per-account locking, exponential backoff on transient failures, strict
    classification of ``invalid_grant`` vs temporary API errors, and preserves
    the existing refresh token whenever Google does not return a replacement.
    """
    from app.gmail_tokens import refresh_gmail_token_with_outcome

    outcome = refresh_gmail_token_with_outcome(
        gmail_account,
        client_id=client_id,
        client_secret=client_secret,
        force=force,
        allow_retry_permanent=allow_retry_permanent,
        urlopen_fn=urllib.request.urlopen,
    )
    return outcome.access_token if outcome.ok else None


# ── One-time connect URL for OAuth flows ──────────────────────────────────────


@router.post("/api/oauth/connect-url", response_model=ConnectUrlResponse)
async def generate_connect_url_new_inbox(
    data: ConnectUrlRequest,
    db: AsyncSession = Depends(get_db),
    _user=Depends(get_current_user),
):
    """Generate a one-time connect URL for a *new* inbox whose email isn't known yet."""
    from app.billing import enforce_inbox_quota

    await enforce_inbox_quota(db, _user)
    if data.provider not in ("gmail", "office365"):
        raise HTTPException(400, f"Unsupported provider '{data.provider}'")
    if data.max_per_day < 1 or data.max_per_day > 1000:
        raise HTTPException(400, "max_per_day must be between 1 and 1000")

    from app.time import utcnow

    token = secrets.token_urlsafe(32)
    metadata = json.dumps({
        "provider": data.provider,
        "display_name": data.display_name,
        "max_per_day": data.max_per_day,
        "wait_minutes_between": data.wait_minutes_between,
        "max_jitter_seconds": data.max_jitter_seconds,
        "tracking_domain": data.tracking_domain or "",
        "ramp_up_enabled": data.ramp_up_enabled,
        "ramp_up_start": data.ramp_up_start,
        "ramp_up_step_size": data.ramp_up_step_size,
        "owner_id": _user.id,
    })
    pending = PendingOAuthConnect(
        token=token,
        expires_at=utcnow() + timedelta(minutes=15),
        metadata_json=metadata,
    )
    db.add(pending)
    await db.flush()

    base = settings.base_url.rstrip("/")
    url = f"{base}/oauth/connect/{token}"
    log.info("generate_connect_url (new): token=%s… provider=%s", token[:12], data.provider)
    return ConnectUrlResponse(url=url)


@callback_router.get("/oauth/connect/{token}")
async def oauth_connect_redirect(
    token: str,
    db: AsyncSession = Depends(get_db),
):
    """Validate a one-time connect token and redirect to the OAuth consent screen."""
    from app.time import utcnow
    now = utcnow()

    # 1. Try existing inbox (connect_token on the Inbox model)
    result = await db.execute(
        select(Inbox).where(
            Inbox.connect_token == token,
            Inbox.connect_token_expires_at > now,
        )
    )
    inbox = result.scalar_one_or_none()

    if inbox:
        inbox.connect_token = None
        inbox.connect_token_expires_at = None
        await db.flush()
        log.info("oauth_connect_redirect: existing inbox %s (provider=%s)", inbox.id, inbox.provider)
        provider = inbox.provider
        display_name = inbox.display_name
        max_per_day = inbox.max_emails_per_day
        wait_minutes_between = inbox.wait_minutes_between
        max_jitter_seconds = inbox.max_jitter_seconds
        tracking_domain = inbox.tracking_domain or ""
        ramp_up_enabled = inbox.ramp_up_enabled
        ramp_up_start = inbox.ramp_up_start
        ramp_up_step_size = inbox.ramp_up_step_size
        owner_id = inbox.owner_id
        is_existing_inbox = True
    else:
        # 2. Try pending connect (new inbox flow)
        result = await db.execute(
            select(PendingOAuthConnect).where(
                PendingOAuthConnect.token == token,
                PendingOAuthConnect.expires_at > now,
                PendingOAuthConnect.used == False,
            )
        )
        pending = result.scalar_one_or_none()
        if not pending:
            raise HTTPException(400, "Invalid or expired connect token")

        pending.used = True
        await db.flush()
        log.info("oauth_connect_redirect: new inbox (token=%s…)", token[:12])

        metadata = json.loads(pending.metadata_json)
        provider = metadata["provider"]
        display_name = metadata.get("display_name", "")
        max_per_day = metadata.get("max_per_day", 50)
        wait_minutes_between = metadata.get("wait_minutes_between", 5)
        max_jitter_seconds = metadata.get("max_jitter_seconds", 180)
        tracking_domain = metadata.get("tracking_domain", "")
        ramp_up_enabled = metadata.get("ramp_up_enabled", False)
        ramp_up_start = metadata.get("ramp_up_start", 1)
        ramp_up_step_size = metadata.get("ramp_up_step_size", 1)
        owner_id = metadata.get("owner_id")
        is_existing_inbox = False

    if owner_id is not None:
        from app.billing import enforce_inbox_quota
        from app.models import User

        owner_user = await db.get(User, int(owner_id))
        if owner_user is not None:
            await enforce_inbox_quota(db, owner_user, allow_existing=is_existing_inbox)

    # Build CSRF state and redirect
    csrf_token = secrets.token_urlsafe(32)

    if provider == "gmail":
        from app.app_settings import get_google_oauth_credentials
        client_id, client_secret = await get_google_oauth_credentials(db)
        if not client_id or not client_secret:
            raise HTTPException(400, "Google OAuth not configured.")

        state_data = json.dumps({
            "display_name": display_name,
            "max_per_day": max_per_day,
            "wait_minutes_between": wait_minutes_between,
            "max_jitter_seconds": max_jitter_seconds,
            "tracking_domain": tracking_domain,
            "ramp_up_enabled": ramp_up_enabled,
            "ramp_up_start": ramp_up_start,
            "ramp_up_step_size": ramp_up_step_size,
            "owner_id": owner_id,
            "source": "connect_url",
            "_csrf": csrf_token,
        })

        csrf_state = OAuthState(
            state_token=csrf_token,
            purpose="inbox_google",
            metadata_json=state_data,
            expires_at=now + timedelta(minutes=10),
        )
        db.add(csrf_state)
        await db.flush()

        params = {
            "client_id": client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": GMAIL_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state_data,
        }
        url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
        return RedirectResponse(url)

    elif provider == "office365":
        from app.app_settings import get_office365_oauth_credentials
        client_id, client_secret, tenant_id = await get_office365_oauth_credentials(db)
        if not client_id or not client_secret:
            raise HTTPException(400, "Office 365 OAuth not configured.")

        state_data = json.dumps({
            "display_name": display_name,
            "max_per_day": max_per_day,
            "wait_minutes_between": wait_minutes_between,
            "max_jitter_seconds": max_jitter_seconds,
            "tracking_domain": tracking_domain,
            "ramp_up_enabled": ramp_up_enabled,
            "ramp_up_start": ramp_up_start,
            "ramp_up_step_size": ramp_up_step_size,
            "owner_id": owner_id,
            "source": "connect_url",
            "_csrf": csrf_token,
        })

        csrf_state = OAuthState(
            state_token=csrf_token,
            purpose="inbox_microsoft",
            metadata_json=state_data,
            expires_at=now + timedelta(minutes=10),
        )
        db.add(csrf_state)
        await db.flush()

        from app.routers.office365_oauth import OFFICE365_SCOPES, MICROSOFT_AUTHORITY_BASE

        authority = f"{MICROSOFT_AUTHORITY_BASE}/{tenant_id or 'common'}"
        params = {
            "client_id": client_id,
            "redirect_uri": settings.office365_redirect_uri,
            "response_type": "code",
            "scope": " ".join(OFFICE365_SCOPES),
            "response_mode": "query",
            "state": state_data,
            "prompt": "consent",
        }
        url = f"{authority}/oauth2/v2.0/authorize?{urllib.parse.urlencode(params)}"
        return RedirectResponse(url)

    else:
        raise HTTPException(400, f"Unknown provider '{provider}'")


@callback_router.get("/oauth/connected")
async def oauth_connected(email: str = "", sig: str = ""):
    """Public success page shown after connecting an inbox via a one-time connect URL.

    The ``sig`` parameter is an HMAC-SHA256 prefix of the email, signed with
    ``QUICKLY_SECRET_KEY``, to prevent unauthorized third parties from fabricating
    success confirmations.
    """
    if not email or not sig:
        return HTMLResponse("Missing parameters", status_code=400)
    from app.auth import SECRET_KEY
    expected = hmac.new(SECRET_KEY.encode(), email.encode(), "sha256").hexdigest()[:12]
    if not hmac.compare_digest(expected, sig):
        return HTMLResponse("Invalid link", status_code=400)
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Connected!</title>
  <style>
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; background: #f9fafb; color: #1f2937; }}
    .card {{ background: white; border-radius: 12px; padding: 48px; text-align: center; box-shadow: 0 1px 3px rgba(0,0,0,0.1), 0 1px 2px rgba(0,0,0,0.06); max-width: 420px; }}
    .check {{ width: 64px; height: 64px; margin: 0 auto 24px; background: #d1fae5; border-radius: 50%; display: flex; align-items: center; justify-content: center; }}
    .check svg {{ width: 32px; height: 32px; stroke: #059669; }}
    h1 {{ font-size: 24px; font-weight: 700; margin-bottom: 8px; }}
    p {{ font-size: 14px; color: #6b7280; line-height: 1.5; }}
    .email {{ font-weight: 600; color: #1f2937; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="check">
      <svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
    </div>
    <h1>Successfully Connected!</h1>
    <p>Your inbox <span class="email">{email}</span> has been connected. You can close this tab and return to sellGym.</p>
  </div>
</body>
</html>"""
    return HTMLResponse(html)

