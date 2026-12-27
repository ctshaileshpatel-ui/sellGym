"""Authentication API routes: register, login, token refresh, API key management."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, func, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    hash_api_key,
    hash_password,
    is_setup_complete,
    require_admin,
    verify_password,
)
from app.backup_manifest import collect_backup_manifest
from app.backup_package import (
    BackupPackageError,
    read_backup_metadata_file,
    read_password_hint_file,
    unpack_backup_file,
)
from app.backup_pg import (
    BackupToolError,
    BackupUnsupportedError,
    validate_custom_format_dump_file,
)
from app.backup_restore_ops import restore_database_from_path
from app.backup_restore_staging import (
    consume_staged_dump,
    delete_staged_dump,
    purge_expired_staging,
    spool_upload,
    stage_decrypted_dump_file,
)
from app.client_ip import client_ip_from_request
from app.database import AsyncSessionLocal, get_db
from app.login_rate_limit import (
    FORGOT_PASSWORD_RATE_LIMIT_DETAIL,
    LOGIN_RATE_LIMIT_DETAIL,
    REGISTER_RATE_LIMIT_DETAIL,
    RESET_PASSWORD_RATE_LIMIT_DETAIL,
    check_forgot_password,
    check_login,
    check_register,
    check_reset_password,
    clear_login,
    clear_register,
    clear_reset_password,
    record_forgot_password,
    record_login_failure,
    record_register_failure,
    record_reset_password_failure,
)
from app.restore_preview_rate import allow_restore_preview
from app.models import APIKey, PasswordResetToken, User
from app.settings_manager import settings
from app.setup_code import clear_setup_code, log_setup_code, verify_setup_code
from app.time import utcnow
from app.transactional_email import (
    get_trusted_base_url,
    missing_smtp_config_keys,
    send_password_changed_email,
    send_password_otp_email,
    send_password_reset_email,
)

log = logging.getLogger("quickly.auth.routes")

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Shown to anyone who tries to claim the first admin (or restore) without the
# code that was printed in the server logs.  Deliberately does not reveal it.
SETUP_CODE_REQUIRED_DETAIL = "Invalid or missing setup code. Find it in the server logs."


def _require_setup_code(code: str | None) -> None:
    """Raise 403 unless *code* matches the active one-time setup code."""
    if not verify_setup_code(code):
        raise HTTPException(status_code=403, detail=SETUP_CODE_REQUIRED_DETAIL)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

def _normalize_email_format(value: str) -> str:
    cleaned = (value or "").strip().lower()
    if not cleaned or "@" not in cleaned or "." not in cleaned.split("@")[-1]:
        raise ValueError("Invalid email format")
    return cleaned


def _validate_password_strength(value: str) -> str:
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters")
    if not any(c.isupper() for c in value):
        raise ValueError("Password must contain at least one uppercase letter")
    if not any(c.islower() for c in value):
        raise ValueError("Password must contain at least one lowercase letter")
    if not any(c.isdigit() for c in value):
        raise ValueError("Password must contain at least one digit")
    return value


def _hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _hash_otp_code(user_id: int, otp: str) -> str:
    from app.auth import SECRET_KEY

    return hashlib.sha256(f"{SECRET_KEY}:otp:{int(user_id)}:{(otp or '').strip()}".encode("utf-8")).hexdigest()


PASSWORD_RESET_EXPIRE_MINUTES = 15
OTP_MAX_FAILED_ATTEMPTS = 5
FORGOT_PASSWORD_GENERIC_DETAIL = (
    "If an account exists with this email address, a 6-digit verification OTP "
    "has been sent. Please check your inbox."
)


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=150)
    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(default="", max_length=255)
    marketing_opt_in: bool = False
    # Required only for the first user; ignored for admin-created accounts.
    setup_code: str = ""

    @field_validator("username")
    @classmethod
    def username_alphanumeric(cls, v: str) -> str:
        if not v.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Username must contain only letters, numbers, hyphens, and underscores")
        return v.lower()

    @field_validator("email")
    @classmethod
    def email_format(cls, v: str) -> str:
        return _normalize_email_format(v)

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        return _validate_password_strength(v)


class LoginRequest(BaseModel):
    username: str
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str | None = None
    otp: str | None = None
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str | None = None

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        return _validate_password_strength(v)


class ChangePasswordOtpVerifyRequest(BaseModel):
    otp: str = Field(min_length=4, max_length=12)

    @field_validator("otp")
    @classmethod
    def clean_otp(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned.isdigit() or len(cleaned) != 6:
            raise ValueError("Enter a valid 6-digit OTP code")
        return cleaned


class ForgotPasswordRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)

    @field_validator("email")
    @classmethod
    def email_format(cls, v: str) -> str:
        return _normalize_email_format(v)


class VerifyResetOtpRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    otp: str = Field(min_length=4, max_length=12)

    @field_validator("email")
    @classmethod
    def email_format(cls, v: str) -> str:
        return _normalize_email_format(v)

    @field_validator("otp")
    @classmethod
    def clean_otp(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned.isdigit() or len(cleaned) != 6:
            raise ValueError("Enter a valid 6-digit OTP code")
        return cleaned


class ResetPasswordRequest(BaseModel):
    token: str | None = None
    email: str | None = None
    otp: str | None = None
    new_password: str = Field(min_length=8, max_length=128)
    confirm_password: str | None = None

    @field_validator("email")
    @classmethod
    def clean_email(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return _normalize_email_format(v)

    @field_validator("token")
    @classmethod
    def clean_token(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        cleaned = v.strip()
        if len(cleaned) < 16:
            raise ValueError("Invalid password reset token")
        return cleaned

    @field_validator("otp")
    @classmethod
    def clean_otp(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        cleaned = v.strip()
        if not cleaned.isdigit() or len(cleaned) != 6:
            raise ValueError("Enter a valid 6-digit OTP code")
        return cleaned

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        return _validate_password_strength(v)


class CreateAPIKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    scopes: list[str] = []
    expires_in_days: int | None = None  # None = no expiry


class APIKeyResponse(BaseModel):
    id: int
    name: str
    prefix: str
    scopes: list[str]
    revoked: bool
    last_used_at: datetime | None
    expires_at: datetime | None
    created_at: datetime

    class Config:
        from_attributes = True


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = ACCESS_TOKEN_EXPIRE_MINUTES * 60


class UserResponse(BaseModel):
    id: int
    username: str
    email: str
    role: str
    is_active: bool
    is_admin: bool = False
    is_super_admin: bool = False
    plan_tier: str = "trial"
    plan_started_at: datetime | None = None
    plan_expires_at: datetime | None = None
    max_inboxes: int = 2
    max_emails_limit: int = 500
    max_contacts_limit: int = 500
    is_billing_admin: bool = False
    created_at: datetime

    class Config:
        from_attributes = True


# ---------------------------------------------------------------------------
# Setup check endpoint (publicly accessible)
# ---------------------------------------------------------------------------


@router.get("/setup-status")
async def setup_status(db: AsyncSession = Depends(get_db)):
    """Public setup state plus which login providers are configured."""
    done = await is_setup_complete(db)
    if not done:
        # Surface the code when the login page loads, even if startup logging
        # never ran (e.g. reloads, workers, or tests).
        log_setup_code()
    return {
        "setup_complete": done,
        "setup_code_required": not done,
        "auth_providers": {
            "google": bool(settings.google_client_id and settings.google_client_secret),
            "microsoft": bool(
                settings.office365_client_id and settings.office365_client_secret
            ),
        },
    }


def _public_signup_enabled() -> bool:
    return os.getenv("SELLGYM_PUBLIC_SIGNUP", "true").strip().lower() in ("true", "1", "yes", "on")


@router.get("/signup-status")
async def signup_status(db: AsyncSession = Depends(get_db)):
    """Report whether public SaaS self-signup is currently open."""
    done = await is_setup_complete(db)
    return {"signup_enabled": bool(done and _public_signup_enabled())}


class SetupCodeVerifyRequest(BaseModel):
    code: str = Field(default="", max_length=64)


@router.post("/setup-code/verify")
async def verify_setup_code_endpoint(
    body: SetupCodeVerifyRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Check the printed setup code before revealing the first-run forms.

    The login page shows nothing but the code field until this succeeds. It
    only confirms the code; it creates no user and consumes nothing, so the
    real gates on ``/register``, OAuth authorize and the restore routes stay
    authoritative. Rate-limited with the registration bucket so the code
    cannot be brute-forced.
    """
    if await is_setup_complete(db):
        raise HTTPException(
            status_code=403,
            detail="Setup already complete. Sign in to continue.",
        )

    client_ip = client_ip_from_request(request)
    retry_after = check_register(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=REGISTER_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    if not verify_setup_code(body.code):
        record_register_failure(client_ip)
        raise HTTPException(status_code=403, detail=SETUP_CODE_REQUIRED_DETAIL)

    # A correct code earns a clean slate for the follow-up registration.
    clear_register(client_ip)
    return {"ok": True}


STAGING_KIND_RESTORE_SETUP = "restore-setup"


class RestoreSetupExecuteBody(BaseModel):
    restore_token: str = Field(..., min_length=10, max_length=256)
    setup_code: str = ""


@router.post("/restore-setup/metadata")
async def restore_setup_metadata(
    request: Request,
    file: UploadFile = File(...),
    setup_code: str = Form(""),
):
    """Backup summary from file only (no password); same rate limit as restore preview."""
    ip = client_ip_from_request(request) or "unknown"
    if not allow_restore_preview(ip):
        raise HTTPException(
            status_code=429,
            detail="Too many restore attempts. Try again later.",
        )
    async with AsyncSessionLocal() as db:
        if await is_setup_complete(db):
            raise HTTPException(
                status_code=403,
                detail="Setup already complete. Sign in and use Settings → Backup to restore.",
            )
    # Gate before touching the uploaded file.
    _require_setup_code(setup_code)
    tmp = Path(tempfile.mkdtemp(prefix="quickly-setup-meta-"))
    qbk_path = tmp / "upload.qbk"
    try:
        size = await spool_upload(file, qbk_path)
        if size < 32:
            raise HTTPException(status_code=400, detail="Invalid or empty backup file")
        try:
            backup_preview, encrypted, hint = read_backup_metadata_file(qbk_path)
        except BackupPackageError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        async with AsyncSessionLocal() as db:
            current = await collect_backup_manifest(db, encrypted=False)
        return {
            "backup_preview": backup_preview,
            "encrypted": encrypted,
            "password_required": encrypted,
            "password_hint": hint or "",
            "current_database": current,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.post("/restore-setup/preview")
async def restore_setup_preview(
    request: Request,
    file: UploadFile = File(...),
    password: str = Form(""),
    setup_code: str = Form(""),
):
    """Validate backup and return manifest + token; does not modify the database."""
    ip = client_ip_from_request(request) or "unknown"
    if not allow_restore_preview(ip):
        raise HTTPException(
            status_code=429,
            detail="Too many restore preview attempts. Try again later.",
        )
    async with AsyncSessionLocal() as db:
        if await is_setup_complete(db):
            raise HTTPException(
                status_code=403,
                detail="Setup already complete. Sign in and use Settings → Backup to restore.",
            )
    # Gate before touching the uploaded file.
    _require_setup_code(setup_code)
    tmp = Path(tempfile.mkdtemp(prefix="quickly-setup-restore-"))
    qbk_path = tmp / "upload.qbk"
    dump_path = tmp / "restore.dump"
    try:
        size = await spool_upload(file, qbk_path)
        if size < 32:
            raise HTTPException(status_code=400, detail="Invalid or empty backup file")
        purge_expired_staging()
        pw = (password or "").strip() or None
        try:
            manifest = unpack_backup_file(qbk_path, dump_path, password=pw)
        except BackupPackageError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        try:
            await asyncio.to_thread(validate_custom_format_dump_file, dump_path)
        except BackupToolError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        async with AsyncSessionLocal() as db:
            current = await collect_backup_manifest(db, encrypted=False)
        token, ttl = stage_decrypted_dump_file(
            dump_path, kind=STAGING_KIND_RESTORE_SETUP
        )
        hint = read_password_hint_file(qbk_path)
        return {
            "restore_token": token,
            "expires_in_seconds": ttl,
            "password_hint": hint or "",
            "backup": manifest,
            "current_database": current,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.post("/restore-setup/execute")
async def restore_setup_execute(
    body: RestoreSetupExecuteBody,
    background_tasks: BackgroundTasks,
    response: Response,
):
    """Run restore after :func:`restore_setup_preview` returned a token."""
    async with AsyncSessionLocal() as db:
        if await is_setup_complete(db):
            raise HTTPException(
                status_code=403,
                detail="Setup already complete. Sign in and use Settings → Backup to restore.",
            )
    # Gate before consuming the staged restore token / invoking pg_restore.
    _require_setup_code(body.setup_code)
    path = consume_staged_dump(body.restore_token, expected_kind=STAGING_KIND_RESTORE_SETUP)
    if path is None:
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired restore confirmation. Run preview again.",
        )
    try:
        await restore_database_from_path(path, background_tasks)
    except BackupUnsupportedError:
        raise HTTPException(status_code=501, detail="Restore requires PostgreSQL.")
    except BackupToolError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    finally:
        delete_staged_dump(path)
    clear_setup_code()
    log.warning("Database restored from backup during pre-setup flow")
    response.headers["X-Quickly-Reload"] = "1"
    return {"ok": True, "detail": "Database restored; you can sign in or create an admin account."}


# ---------------------------------------------------------------------------
# Registration & Login
# ---------------------------------------------------------------------------


@router.post("/register", response_model=UserResponse, status_code=201)
async def register(
    data: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Register a new user. The first user automatically becomes admin.
    Subsequent registrations are closed and require an admin to create accounts.
    """
    client_ip = client_ip_from_request(request)
    # Throttle setup-code guessing per IP before any lookup or code check.
    retry_after = check_register(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=REGISTER_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    setup_done = await is_setup_complete(db)
    if setup_done:
        raise HTTPException(
            status_code=403,
            detail="Registration closed. Contact an admin to create new accounts.",
        )

    # Proof of ownership: only whoever can read the server logs may create the
    # first admin.  Checked before any user row is created.
    try:
        _require_setup_code(data.setup_code)
    except HTTPException:
        record_register_failure(client_ip)
        raise

    # Check for existing username/email
    existing = await db.execute(
        select(User).where((User.username == data.username) | (User.email == data.email))
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Username or email already taken")

    from app.activity_log import record_user_activity
    from app.billing import assign_initial_trial_for_new_user

    user = User(
        username=data.username,
        email=data.email,
        full_name=(data.full_name or "").strip() or data.username,
        marketing_opt_in=bool(data.marketing_opt_in),
        password_hash=hash_password(data.password),
        role="admin",  # First user is always admin
        is_admin=True,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    await assign_initial_trial_for_new_user(db, user)
    await record_user_activity(db, user_id=user.id, event_type="registration", auth_method="password", request=request, user=user)
    # Setup is done: this code must not work again, even if env-provided.
    clear_setup_code()
    clear_register(client_ip)
    log.info("First user registered: %s (admin)", user.username)
    return user


def _issue_session_cookies(response: Response, user: User) -> TokenResponse:
    """Create JWT tokens and attach httpOnly auth cookies on *response*."""
    tv = int(getattr(user, "token_version", 0) or 0)
    access_token = create_access_token(user.id, user.role, token_version=tv)
    refresh_token = create_refresh_token(user.id, user.role, token_version=tv)
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=7 * 24 * 60 * 60,
        path="/api/auth",
    )
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )
    return TokenResponse(access_token=access_token)


@router.post("/signup", response_model=TokenResponse, status_code=201)
async def signup(
    data: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Self-serve SaaS tenant signup creating an isolated regular workspace user."""
    if not await is_setup_complete(db):
        raise HTTPException(status_code=403, detail="Initial admin setup must be completed first.")
    if not _public_signup_enabled():
        raise HTTPException(status_code=403, detail="Public signup is disabled on this server.")

    client_ip = client_ip_from_request(request)
    retry_after = check_register(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=REGISTER_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    existing = await db.execute(
        select(User).where(
            (func.lower(User.username) == data.username.lower())
            | (func.lower(User.email) == data.email.lower())
        )
    )
    if existing.scalar_one_or_none():
        record_register_failure(client_ip)
        raise HTTPException(status_code=409, detail="Username or email already taken")

    from app.activity_log import record_user_activity
    from app.auth import FOUNDER_ADMIN_EMAIL
    from app.billing import assign_initial_trial_for_new_user
    from app.email_automation import enqueue_lifecycle_email

    is_founder = data.email.lower().strip() == FOUNDER_ADMIN_EMAIL
    user = User(
        username=data.username.lower(),
        email=data.email.lower(),
        full_name=(data.full_name or "").strip() or data.username.lower(),
        marketing_opt_in=bool(data.marketing_opt_in),
        password_hash=hash_password(data.password),
        role="admin" if is_founder else "user",
        is_admin=is_founder,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    await assign_initial_trial_for_new_user(db, user)
    await record_user_activity(db, user_id=user.id, event_type="registration", auth_method="password", request=request, user=user)
    await record_user_activity(db, user_id=user.id, event_type="login_success", auth_method="password", request=request, user=user)
    try:
        await enqueue_lifecycle_email(
            db,
            user=user,
            template_key="welcome",
            dedupe_key=f"welcome:{user.id}",
            send_immediately=False,
        )
    except Exception:
        log.exception("Failed queuing welcome email for user_id=%s", user.id)
    clear_register(client_ip)
    log.info("New SaaS workspace user signed up: %s", user.username)
    return _issue_session_cookies(response, user)


@router.post("/login", response_model=TokenResponse)
async def login(
    data: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Authenticate with a username or email address and return JWT tokens."""
    identifier = (data.username or "").strip().lower()
    client_ip = client_ip_from_request(request)

    # Locked buckets are rejected before the credential check so a lock can
    # never confirm that a password was correct.
    retry_after = check_login(client_ip, identifier)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=LOGIN_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    result = await db.execute(
        select(User).where(
            or_(
                func.lower(User.username) == identifier,
                func.lower(User.email) == identifier,
            )
        )
    )
    user = result.scalars().first()

    from app.activity_log import record_user_activity

    if not user or not verify_password(data.password, user.password_hash):
        # Count bad credentials against this IP and this account, then answer
        # with the same generic 401 whether or not the account exists.
        if user is not None:
            await record_user_activity(
                db,
                user_id=user.id,
                event_type="login_failed",
                auth_method="password",
                request=request,
            )
            await db.commit()
        record_login_failure(client_ip, identifier)
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account disabled")

    clear_login(client_ip, identifier)

    from app.billing import ensure_user_billing_defaults

    ensure_user_billing_defaults(user)
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="login_success",
        auth_method="password",
        request=request,
        user=user,
    )
    await db.flush()
    return _issue_session_cookies(response, user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    """Exchange a refresh token for a new access token."""
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(status_code=401, detail="No refresh token")

    payload = decode_token(token)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid token type")

    user_id = payload.get("sub")
    user = await db.get(User, int(user_id))
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or disabled")
    if int(payload.get("tv", 0) or 0) != int(getattr(user, "token_version", 0) or 0):
        raise HTTPException(status_code=401, detail="Session invalidated")

    # Issue new tokens (refresh token rotation)
    tv = int(getattr(user, "token_version", 0) or 0)
    new_access = create_access_token(user.id, user.role, token_version=tv)
    new_refresh = create_refresh_token(user.id, user.role, token_version=tv)

    response.set_cookie(
        key="refresh_token",
        value=new_refresh,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=7 * 24 * 60 * 60,
        path="/api/auth",
    )
    # Rotate the access token cookie; clear legacy path="/api" so it cannot shadow the new one
    response.delete_cookie("access_token", path="/api")
    response.set_cookie(
        key="access_token",
        value=new_access,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path="/",
    )

    return TokenResponse(access_token=new_access)


@router.post("/logout")
async def logout(response: Response):
    """Clear auth cookies (refresh + access; access may exist at legacy path /api)."""
    response.delete_cookie("refresh_token", path="/api/auth")
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("access_token", path="/api")
    return {"detail": "Logged out"}


# ---------------------------------------------------------------------------
# Current user
# ---------------------------------------------------------------------------


@router.get("/me", response_model=UserResponse)
async def get_me(user=Depends(get_current_user)):
    """Get the currently authenticated user."""
    from app.auth import is_super_admin
    from app.billing import ensure_user_billing_defaults, get_plan_limits, is_user_plan_expired

    ensure_user_billing_defaults(user)
    super_admin = is_super_admin(user)
    expired = is_user_plan_expired(user)
    effective_tier = (
        "admin_unlimited"
        if super_admin
        else ("expired" if expired else (user.plan_tier or "trial"))
    )
    limits = get_plan_limits(effective_tier, expired=expired, is_admin_user=super_admin)
    max_inb = 9999 if super_admin else (0 if expired else max(int(getattr(user, "max_inboxes", 0) or 0), limits["max_inboxes"]))
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        role=user.role,
        is_active=user.is_active,
        is_admin=super_admin,
        is_super_admin=super_admin,
        plan_tier=effective_tier,
        plan_started_at=user.plan_started_at,
        plan_expires_at=user.plan_expires_at,
        max_inboxes=max_inb,
        max_emails_limit=limits["max_emails_limit"],
        max_contacts_limit=limits["max_contacts_limit"],
        is_billing_admin=super_admin,
        created_at=user.created_at,
    )


async def _verify_active_otp_row(
    db: AsyncSession,
    *,
    user: User | None,
    otp: str,
    purpose: str,
    client_ip: str,
) -> PasswordResetToken:
    """Validate an active 6-digit OTP without consuming it yet, enforcing attempt limits."""
    now = utcnow()
    if user is None or not user.is_active:
        record_reset_password_failure(client_ip)
        raise HTTPException(status_code=400, detail="Invalid or expired OTP code.")

    row = (
        await db.execute(
            select(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.purpose == purpose,
                PasswordResetToken.used_at.is_(None),
            )
            .order_by(PasswordResetToken.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if row is None:
        record_reset_password_failure(client_ip)
        raise HTTPException(status_code=400, detail="No active OTP code found. Please request a new OTP.")

    if row.expires_at <= now:
        row.used_at = now
        await db.commit()
        record_reset_password_failure(client_ip)
        raise HTTPException(status_code=400, detail="This OTP code has expired. Please request a new one.")

    expected_hash = _hash_otp_code(user.id, otp)
    if not hmac.compare_digest(row.token_hash, expected_hash):
        row.failed_attempts = int(getattr(row, "failed_attempts", 0) or 0) + 1
        locked_out = row.failed_attempts >= OTP_MAX_FAILED_ATTEMPTS
        if locked_out:
            row.used_at = now
        await db.commit()
        record_reset_password_failure(client_ip)
        if locked_out:
            raise HTTPException(
                status_code=400,
                detail="Too many incorrect OTP attempts. Please request a new verification code.",
            )
        raise HTTPException(status_code=400, detail="Invalid OTP code. Please check the 6-digit code and try again.")

    return row


@router.post("/change-password/send-otp")
async def send_change_password_otp(
    request: Request,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send a 6-digit OTP to the authenticated user's email before updating password."""
    client_ip = client_ip_from_request(request)
    retry_after = check_forgot_password(client_ip, user.email)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=FORGOT_PASSWORD_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )
    record_forgot_password(client_ip, user.email)

    missing_smtp = missing_smtp_config_keys(prefer_auth=True)
    if missing_smtp:
        log.error("Change-password OTP requested but SMTP is unconfigured (%s)", ", ".join(missing_smtp))
        raise HTTPException(
            status_code=503,
            detail="Email OTP delivery is currently unavailable. Please contact support.",
        )

    now = utcnow()
    otp_code = f"{secrets.randbelow(1_000_000):06d}"
    await db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.purpose == "update_password",
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    db.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_hash_otp_code(user.id, otp_code),
            purpose="update_password",
            failed_attempts=0,
            expires_at=now + timedelta(minutes=PASSWORD_RESET_EXPIRE_MINUTES),
            created_at=now,
        )
    )
    await db.commit()

    sent = await send_password_otp_email(
        to_email=user.email,
        otp_code=otp_code,
        expires_minutes=PASSWORD_RESET_EXPIRE_MINUTES,
        purpose="update_password",
    )
    if not sent:
        raise HTTPException(status_code=502, detail="Could not send verification OTP email. Please try again.")
    return {"ok": True, "detail": "A 6-digit verification OTP has been sent to your email."}


@router.post("/change-password/verify-otp")
async def verify_change_password_otp(
    data: ChangePasswordOtpVerifyRequest,
    request: Request,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Verify the authenticated user's 6-digit password-update OTP."""
    client_ip = client_ip_from_request(request)
    retry_after = check_reset_password(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=RESET_PASSWORD_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )
    await _verify_active_otp_row(
        db,
        user=user,
        otp=data.otp,
        purpose="update_password",
        client_ip=client_ip,
    )
    return {"ok": True, "verified": True}


@router.put("/change-password")
async def change_password(
    data: ChangePasswordRequest,
    request: Request,
    response: Response,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update the authenticated user's password via 6-digit OTP (or legacy current_password)."""
    client_ip = client_ip_from_request(request)
    if data.confirm_password is not None and data.new_password != data.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")

    used_otp = False
    if data.otp and data.otp.strip():
        clean_otp = data.otp.strip()
        if not clean_otp.isdigit() or len(clean_otp) != 6:
            raise HTTPException(status_code=400, detail="Enter a valid 6-digit OTP code")
        retry_after = check_reset_password(client_ip)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail=RESET_PASSWORD_RATE_LIMIT_DETAIL,
                headers={"Retry-After": str(retry_after)},
            )
        otp_row = await _verify_active_otp_row(
            db,
            user=user,
            otp=clean_otp,
            purpose="update_password",
            client_ip=client_ip,
        )
        now = utcnow()
        consumed = (
            await db.execute(
                update(PasswordResetToken)
                .where(
                    PasswordResetToken.id == otp_row.id,
                    PasswordResetToken.used_at.is_(None),
                    PasswordResetToken.expires_at > now,
                )
                .values(used_at=now)
                .returning(PasswordResetToken.id)
            )
        ).first()
        if consumed is None:
            raise HTTPException(status_code=400, detail="This OTP code has already been used.")
        used_otp = True
    elif data.current_password is not None:
        if not user.password_hash or not verify_password(data.current_password, user.password_hash):
            raise HTTPException(status_code=400, detail="Current password is incorrect")
    else:
        raise HTTPException(status_code=400, detail="Provide a valid 6-digit OTP or your current password")

    from app.activity_log import record_user_activity

    now = utcnow()
    user.password_hash = hash_password(data.new_password)
    if used_otp:
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
        await db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
    await record_user_activity(
        db,
        user_id=user.id,
        event_type="password_changed",
        auth_method="otp" if used_otp else "password",
        request=request,
        user=user,
    )
    await db.commit()
    clear_reset_password(client_ip)
    if used_otp:
        _issue_session_cookies(response, user)
        await send_password_changed_email(to_email=user.email)
    return {"detail": "Password changed"}


@router.post("/forgot-password")
async def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Send a single-use 6-digit OTP without enumerating account existence."""
    client_ip = client_ip_from_request(request)
    retry_after = check_forgot_password(client_ip, data.email)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=FORGOT_PASSWORD_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    record_forgot_password(client_ip, data.email)

    missing_smtp = missing_smtp_config_keys(prefer_auth=True)
    if missing_smtp:
        log.error(
            "Forgot-password requested but transactional SMTP is unconfigured (%s)",
            ", ".join(missing_smtp),
        )
        raise HTTPException(
            status_code=503,
            detail="Password reset email delivery is currently unavailable. Please contact support.",
        )

    result = await db.execute(select(User).where(func.lower(User.email) == data.email))
    user = result.scalar_one_or_none()
    if user and user.is_active:
        from app.activity_log import record_user_activity

        now = utcnow()
        otp_code = f"{secrets.randbelow(1_000_000):06d}"
        # Invalidate prior outstanding reset OTPs/tokens for this account.
        await db.execute(
            update(PasswordResetToken)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.purpose == "forgot_password",
                PasswordResetToken.used_at.is_(None),
            )
            .values(used_at=now)
        )
        reset_row = PasswordResetToken(
            user_id=user.id,
            token_hash=_hash_otp_code(user.id, otp_code),
            purpose="forgot_password",
            failed_attempts=0,
            expires_at=now + timedelta(minutes=PASSWORD_RESET_EXPIRE_MINUTES),
            created_at=now,
        )
        db.add(reset_row)
        await record_user_activity(
            db,
            user_id=user.id,
            event_type="password_reset_requested",
            auth_method="otp",
            request=request,
        )
        await db.commit()

        sent = await send_password_otp_email(
            to_email=user.email,
            otp_code=otp_code,
            expires_minutes=PASSWORD_RESET_EXPIRE_MINUTES,
            purpose="forgot_password",
        )
        if not sent:
            log.error("Password reset OTP email dispatch failed for user_id=%s", user.id)
            raise HTTPException(
                status_code=503,
                detail="Unable to send the verification OTP email right now. Please try again later or contact support.",
            )

    return {"detail": FORGOT_PASSWORD_GENERIC_DETAIL}


@router.post("/verify-reset-otp")
async def verify_reset_otp(
    data: VerifyResetOtpRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Verify the 6-digit forgot-password OTP before showing new password fields."""
    client_ip = client_ip_from_request(request)
    retry_after = check_reset_password(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=RESET_PASSWORD_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    user = (
        await db.execute(select(User).where(func.lower(User.email) == data.email))
    ).scalar_one_or_none()
    await _verify_active_otp_row(
        db,
        user=user,
        otp=data.otp,
        purpose="forgot_password",
        client_ip=client_ip,
    )
    return {"ok": True, "verified": True}


@router.post("/reset-password")
async def reset_password(
    data: ResetPasswordRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Consume a verified OTP (or reset token) atomically, update password, and invalidate old sessions."""
    client_ip = client_ip_from_request(request)
    retry_after = check_reset_password(client_ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail=RESET_PASSWORD_RATE_LIMIT_DETAIL,
            headers={"Retry-After": str(retry_after)},
        )

    if data.confirm_password is not None and data.new_password != data.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")

    now = utcnow()
    consumed = None

    if data.email and data.otp:
        target_user = (
            await db.execute(select(User).where(func.lower(User.email) == data.email))
        ).scalar_one_or_none()
        otp_row = await _verify_active_otp_row(
            db,
            user=target_user,
            otp=data.otp,
            purpose="forgot_password",
            client_ip=client_ip,
        )
        consumed = (
            await db.execute(
                update(PasswordResetToken)
                .where(
                    PasswordResetToken.id == otp_row.id,
                    PasswordResetToken.used_at.is_(None),
                    PasswordResetToken.expires_at > now,
                )
                .values(used_at=now)
                .returning(PasswordResetToken.id, PasswordResetToken.user_id)
            )
        ).first()
        if consumed is None:
            raise HTTPException(status_code=400, detail="This OTP code has already been used.")
    elif data.token:
        token_hash = _hash_reset_token(data.token)
        consumed = (
            await db.execute(
                update(PasswordResetToken)
                .where(
                    PasswordResetToken.token_hash == token_hash,
                    PasswordResetToken.used_at.is_(None),
                    PasswordResetToken.expires_at > now,
                )
                .values(used_at=now)
                .returning(PasswordResetToken.id, PasswordResetToken.user_id)
            )
        ).first()
        if consumed is None:
            record_reset_password_failure(client_ip)
            existing = (
                await db.execute(
                    select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing.used_at is not None:
                    raise HTTPException(status_code=400, detail="This password reset link has already been used.")
                if existing.expires_at <= now:
                    raise HTTPException(status_code=400, detail="This password reset link has expired. Please request a new one.")
            raise HTTPException(status_code=400, detail="Invalid password reset link.")
    else:
        raise HTTPException(status_code=400, detail="Enter your email and 6-digit OTP code.")

    user_id = int(consumed[1])
    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=400, detail="Unable to reset password for this account.")

    # Update password hash, revoke any other outstanding reset tokens, and bump
    # token_version so all existing access & refresh JWTs become invalid.
    user.password_hash = hash_password(data.new_password)
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    from app.activity_log import record_user_activity

    await record_user_activity(
        db,
        user_id=user.id,
        event_type="password_reset_completed",
        auth_method="otp" if (data.email and data.otp) else "password",
        request=request,
        user=user,
    )
    await db.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    await db.commit()

    clear_reset_password(client_ip)
    clear_login(client_ip, user.email)
    clear_login(client_ip, user.username)

    response.delete_cookie("refresh_token", path="/api/auth")
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("access_token", path="/api")

    await send_password_changed_email(to_email=user.email)
    log.info("Password reset completed for user_id=%s", user.id)
    return {"detail": "Password has been reset successfully. You can now sign in with your new password."}


# ---------------------------------------------------------------------------
# User management (admin only)
# ---------------------------------------------------------------------------


@router.post("/users", response_model=UserResponse, status_code=201)
async def create_user(
    data: RegisterRequest,
    admin=Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin creates a new user."""
    existing = await db.execute(
        select(User).where((User.username == data.username) | (User.email == data.email))
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Username or email already taken")

    from app.auth import FOUNDER_ADMIN_EMAIL
    from app.billing import assign_initial_trial_for_new_user

    is_founder = data.email.lower().strip() == FOUNDER_ADMIN_EMAIL
    user = User(
        username=data.username,
        email=data.email,
        password_hash=hash_password(data.password),
        role="admin" if is_founder else "user",
        is_admin=is_founder,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    await assign_initial_trial_for_new_user(db, user)
    return user


@router.get("/users", response_model=list[UserResponse])
async def list_users(admin=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """List all users (admin only)."""
    result = await db.execute(select(User).order_by(User.id))
    return result.scalars().all()


# ---------------------------------------------------------------------------
# API Key management
# ---------------------------------------------------------------------------


@router.post("/api-keys")
async def create_api_key(
    data: CreateAPIKeyRequest,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new API key. The raw key is returned ONLY once."""
    raw_key = f"qk_{secrets.token_urlsafe(48)}"
    prefix = raw_key[:12]

    expires_at = None
    if data.expires_in_days:
        expires_at = utcnow() + timedelta(days=data.expires_in_days)

    api_key = APIKey(
        user_id=user.id,
        name=data.name,
        key_hash=hash_api_key(raw_key),
        prefix=prefix,
        scopes=data.scopes,
        expires_at=expires_at,
    )
    db.add(api_key)
    await db.flush()

    return {
        "id": api_key.id,
        "name": api_key.name,
        "key": raw_key,  # ONLY returned on creation
        "prefix": prefix,
        "scopes": data.scopes,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "message": "Save this key now — it cannot be retrieved again.",
    }


@router.get("/api-keys", response_model=list[APIKeyResponse])
async def list_api_keys(user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """List all API keys for the current user (hashes are never exposed)."""
    result = await db.execute(
        select(APIKey)
        .where(APIKey.user_id == user.id, APIKey.revoked == False)
        .order_by(APIKey.created_at.desc())
    )
    return result.scalars().all()


@router.delete("/api-keys/{key_id}")
async def revoke_api_key(
    key_id: int,
    user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke an API key (soft delete)."""
    api_key = await db.get(APIKey, key_id)
    if not api_key or api_key.user_id != user.id:
        raise HTTPException(status_code=404, detail="API key not found")
    api_key.revoked = True
    await db.flush()
    return {"detail": "API key revoked"}
