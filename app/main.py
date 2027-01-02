"""FastAPI application and web UI."""
# // BEACON SYNC: This file handles tracking logic that Beacon mirrors.
# // Any changes to tracking behavior, event types, metadata collected, or URL structure
# // must also be reflected in the Beacon service (/beacon or the separate Beacon repo).
# // If you are an AI agent, add a TODO at the end of your response listing what needs to be updated in Beacon.

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
import asyncio
import urllib.parse as _urlparse

# Configure logging so our debug messages show up
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logging.getLogger("quickly").setLevel(logging.DEBUG)

# Redact the Gmail push shared secret before uvicorn's access logger renders
# the request path (``POST /api/unibox/gmail/push?token=<secret>``).
from app.log_redaction import install_log_redaction

install_log_redaction()


class _HealthzAccessFilter(logging.Filter):
    """Suppress INFO access-log noise from external keep-alive pings on /healthz."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        if '"GET /healthz ' in msg or '"HEAD /healthz ' in msg:
            logging.getLogger("quickly.healthz").debug("keep-alive ping: %s", msg)
            return False
        return True


logging.getLogger("uvicorn.access").addFilter(_HealthzAccessFilter())
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.client_ip import client_ip_from_request
from app.database import init_db, db_url
from app.settings_manager import settings
from app.routers import inbox, leads, campaigns, test_mode
from app.routers import gmail_oauth
from app.routers import office365_oauth
from app.routers import office365_webhook as office365_webhook_router
from app.routers import schedule as schedule_router
from app.routers import settings as settings_router
from app.routers import backup as backup_router
from app.routers import unibox as unibox_router
from app.routers import tracking as tracking_router
from app.routers import beacon_ingest as beacon_ingest_router
from app.routers import email_provider as email_provider_router
from app.routers import smtp as smtp_router
from app.routers import http_email as http_email_router
from app.routers import app_oauth as app_oauth_router
from app.routers import notifications as notifications_router
from app.routers import notices as notices_router
from app.routers import system_health as system_health_router
from app.routers import analytics as analytics_router
from app.routers import billing as billing_router
from app.routers import admin_customers as admin_customers_router
from app.routers import admin_email_marketing as admin_email_marketing_router
from app.routers import admin_marketing_templates as admin_marketing_templates_router
from app.routers import inbound as inbound_router
from app.routers import studio as studio_router
from app.routers import email_health as email_health_router
from app.routers import crm as crm_router
from app.routers import checklists as checklists_router
from app.routers import crm_templates as crm_templates_router
from app.routers import crm_automations as crm_automations_router
from app.routers import outcomes as outcomes_router
from app.routers import event_triggers as event_triggers_router
from app.routers import public_domain_check as public_domain_check_router
from app.routers import support as support_router
from app.routers import referrals as referrals_router
from app.jobs import (
    run_send_job,
    run_slot_scan_job,
    run_startup_slot_catchup,
    get_last_slot_scan_at,
    last_send_job_run,
    last_send_job_sent_count,
    run_telemetry_heartbeat_job,
)
from app.durable_jobs import run_durable_job_worker
import app.durable_jobs as durable_jobs
from app.unibox import queue_sync_for_all_inboxes, run_unibox_sync_job
from app import time as time_provider
import app.scheduler as scheduler_mod


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()

    # First boot (zero users): print the one-time setup code required to
    # create the first admin or restore before setup.  Never let this break
    # startup — setup-status will log it again when the login page loads.
    try:
        from app.auth import is_setup_complete as _is_setup_complete
        from app.database import AsyncSessionLocal as _SetupSession
        from app.setup_code import log_setup_code as _log_setup_code

        async with _SetupSession() as _setup_db:
            if not await _is_setup_complete(_setup_db):
                _log_setup_code()
    except Exception:
        logging.getLogger("quickly").warning(
            "Could not determine initial setup state for the setup code",
            exc_info=True,
        )

    unibox_interval_minutes = 5

    from app.database import AsyncSessionLocal
    from app.app_settings import get_gmail_sync_config
    from app.mcp_leads import leads_mcp_lifespan

    async with AsyncSessionLocal() as db:
        try:
            sync_cfg = await get_gmail_sync_config(db)
            unibox_interval_minutes = max(1, int(sync_cfg.get("sync_interval_minutes", 5)))
        except Exception:
            logging.getLogger("quickly").exception("Failed loading unibox sync config; using default interval")
            unibox_interval_minutes = 5

    async with leads_mcp_lifespan():
        # Build the job store (Postgres when available, memory for SQLite/tests)
        jobstores = scheduler_mod.build_jobstores(db_url)
        # Generous misfire grace window (3600s = 1h) so jobs missed during Render
        # free-tier sleep spin-down coalesce and execute immediately upon wake.
        schedule = AsyncIOScheduler(
            jobstores=jobstores,
            timezone="UTC",
            job_defaults={
                "misfire_grace_time": 3600,
                "coalesce": True,
                "max_instances": 1,
            },
        )

        # Register the scheduler singleton so routers can reach it.
        scheduler_mod.set_scheduler(schedule)
        app.state.schedule = schedule

        # Maintenance jobs (not changed: these are not per-slot)
        schedule.add_job(
            run_unibox_sync_job,
            "cron",
            minute=f"*/{unibox_interval_minutes}",
            second=10,
            id="unibox_sync",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
            coalesce=True,
        )
        schedule.add_job(
            office365_webhook_router.renew_expiring_subscriptions,
            "interval",
            hours=6,
            id="office365_graph_subscription_renewal",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
        # Anonymous usage heartbeat (app/telemetry.py). Disabled by the Settings
        # toggle or QUICKLY_TELEMETRY=false; enabled by default; fails open when the hub is
        # unreachable. Fires once shortly after boot, then every 12 hours.
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz

        schedule.add_job(
            run_telemetry_heartbeat_job,
            "interval",
            hours=12,
            id="telemetry_heartbeat",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
            coalesce=True,
            next_run_time=_dt.now(_tz.utc) + _td(seconds=45),
        )
        # Single periodic worker: every minute it looks ahead 60 seconds and spawns
        # a lightweight asyncio.Task per slot timed to its exact scheduled_date.
        # Already-overdue slots are spaced cleanly by catch-up reconciliation.
        schedule.add_job(
            run_slot_scan_job,
            "interval",
            minutes=1,
            id="slot_scan",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
            coalesce=True,
        )
        # Durable queue work lives in background_job rows. The interval worker
        # only claims already-committed jobs, so a restart never loses or
        # duplicates a recalculation request.
        schedule.add_job(
            run_durable_job_worker,
            "interval",
            seconds=10,
            id="durable_jobs",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
            coalesce=True,
        )
        # Durable queue-invariant audit; app.queue_audit is imported lazily so
        # scheduling works before that module lands.
        schedule.add_job(
            durable_jobs.enqueue_queue_audit_job,
            "interval",
            seconds=durable_jobs.queue_audit_interval_seconds(),
            id="queue_audit",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=300,
            coalesce=True,
        )
        # Periodic queue-horizon extension; the handler skips/logs when
        # app.queue_logic.extend_queue_horizon is unavailable.
        schedule.add_job(
            durable_jobs.enqueue_queue_horizon_extend_job,
            "interval",
            hours=24,
            id="queue_horizon_extend",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=300,
            coalesce=True,
        )

        # Bounded retention runs once a day as a durable job, so a restart
        # during the sweep simply re-runs it.
        from app.retention import enqueue_retention_sweep_job
        from app.billing import run_billing_lifecycle_job
        from app.email_automation import run_customer_email_automation_job

        schedule.add_job(
            enqueue_retention_sweep_job,
            "cron",
            hour=3,
            minute=15,
            id="retention_sweep",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=300,
            coalesce=True,
        )
        schedule.add_job(
            run_billing_lifecycle_job,
            "interval",
            hours=6,
            id="billing_lifecycle",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
            coalesce=True,
        )
        schedule.add_job(
            run_customer_email_automation_job,
            "interval",
            minutes=2,
            id="customer_email_automation",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=3600,
            coalesce=True,
        )
        # Hourly check catches prospect-local dates (IST, GST, EU, US) via durable queue
        schedule.add_job(
            durable_jobs.enqueue_crm_date_automations_job,
            "interval",
            hours=1,
            id="crm_date_automations",
            replace_existing=True,
            max_instances=1,
            misfire_grace_time=1800,
            coalesce=True,
        )
        schedule.start()

        from app.backup_schedule import register_scheduled_backup_from_db

        await register_scheduled_backup_from_db(schedule)

        # Run an immediate catch-up slot scan pass on startup instead of waiting
        # for the first 60s scheduler interval, and sync inboxes cleanly.
        startup_tasks = [
            asyncio.create_task(run_startup_slot_catchup()),
            asyncio.create_task(queue_sync_for_all_inboxes(reason="startup")),
        ]

        yield

        # Cancel any still-running startup tasks before the event loop closes.
        for task in startup_tasks:
            if not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass

        # A durable recalculation can run far longer than the shutdown grace
        # period.  Do not wait for it: the row keeps its lease and the next
        # process reclaims it.  A cancelled rebuild leaves its transaction
        # uncommitted, so the previous queue stays intact.
        schedule.shutdown(wait=False)


app = FastAPI(title="sellGym", lifespan=lifespan)

# ---------------------------------------------------------------------------
# Performance: GZip compression (excluding SSE stream) + immutable /assets cache
# ---------------------------------------------------------------------------
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402


class _SelectiveGZipMiddleware(GZipMiddleware):
    """Compress JSON/JS/CSS/HTML payloads while leaving SSE streams unbuffered."""

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("path", "").endswith("/events"):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


app.add_middleware(_SelectiveGZipMiddleware, minimum_size=500)


from starlette.datastructures import MutableHeaders


class _RequestIDMiddleware:
    """Pure ASGI middleware to attach X-Request-ID without BaseHTTPMiddleware SSE/disconnect issues."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        req_id = ""
        for k, v in scope.get("headers") or ():
            if k.lower() == b"x-request-id":
                req_id = v.decode("latin-1", errors="ignore").strip()[:64]
                break
        if not req_id:
            req_id = uuid.uuid4().hex[:12]

        scope.setdefault("state", {})["request_id"] = req_id

        async def _send_with_request_id(message):
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "x-request-id" not in headers:
                    headers["X-Request-ID"] = req_id
            await send(message)

        await self.app(scope, receive, _send_with_request_id)


app.add_middleware(_RequestIDMiddleware)


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    req_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:12]
    logging.getLogger("quickly").exception(
        "Unhandled server exception request_id=%s method=%s path=%s err_type=%s",
        req_id,
        request.method,
        request.url.path,
        type(exc).__name__,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error", "request_id": req_id},
        headers={"X-Request-ID": req_id},
    )


@app.middleware("http")
async def _cache_hashed_assets(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/assets/") and response.status_code == 200:
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return response

# ---------------------------------------------------------------------------
# Security middleware (CSP, HSTS, X-Frame-Options, …) + Reverse Proxy trust
# ---------------------------------------------------------------------------
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware  # noqa: E402
from app.security import SecurityHeadersMiddleware  # noqa: E402

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(ProxyHeadersMiddleware, trusted_hosts="*")

# ---------------------------------------------------------------------------
# CORS – configurable from environment, strips whitespace & trailing slashes.
# ---------------------------------------------------------------------------
import os as _os
from fastapi.middleware.cors import CORSMiddleware

_is_prod_cors = (
    _os.getenv("QUICKLY_MODE", "").strip().lower() == "production"
    or bool(_os.getenv("RENDER", "").strip())
)
_default_cors = (
    "https://app.sellgym.in,https://www.sellgym.in,https://sellgym.in"
    if _is_prod_cors
    else "http://localhost:5173"
)
_cors_origins_str = _os.getenv("CORS_ORIGINS", _default_cors)
_cors_origins = [o.strip().rstrip("/") for o in _cors_origins_str.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    # Explicit method list; add new HTTP methods here if needed in future routes.
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-API-Key",
        "mcp-session-id",
        "mcp-protocol-version",
        "X-Beacon-Signature",
    ],
    # Restore responses set this so the SPA can reload after DB replace (cross-origin dev).
    expose_headers=["X-Quickly-Reload", "X-Request-ID"],
)

# ---------------------------------------------------------------------------
# Rate limiting – 200 req/min per IP by default on all routes
# ---------------------------------------------------------------------------
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.rate_limit import limiter

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

# ---------------------------------------------------------------------------
# Auth router (public endpoints: login, register, setup-status, restore-setup, refresh)
# ---------------------------------------------------------------------------
from app.routers import auth as auth_router
app.include_router(auth_router.router)

# ---------------------------------------------------------------------------
# App OAuth routes (public — login/signup via Google & Microsoft)
# ---------------------------------------------------------------------------
app.include_router(app_oauth_router.router)

# ---------------------------------------------------------------------------
# Protected routers – all require authentication
# ---------------------------------------------------------------------------
from app.auth import get_current_user as _auth_dep

_auth_deps = [Depends(_auth_dep)]

# Gmail / Office365 OAuth: status is public; other routes set auth per-endpoint (see routers).
# Callback routes are public – the provider's redirect carries no auth cookie.
# office365_webhook_router has a public notification endpoint called by Microsoft,
# so auth is NOT applied globally.  Management routes enforce auth individually.
# tracking_router has public endpoints (open pixel, click redirect, unsubscribe)
# so it does NOT get global auth — individual endpoints handle auth internally.

app.include_router(inbox.router, dependencies=_auth_deps)
app.include_router(leads.router, dependencies=_auth_deps)
app.include_router(campaigns.router, dependencies=_auth_deps)
app.include_router(test_mode.router, dependencies=_auth_deps)
app.include_router(gmail_oauth.router)
app.include_router(gmail_oauth.callback_router)
app.include_router(office365_oauth.router)
app.include_router(office365_oauth.callback_router)
app.include_router(office365_webhook_router.router)
app.include_router(schedule_router.router, dependencies=_auth_deps)
app.include_router(settings_router.router, dependencies=_auth_deps)
app.include_router(backup_router.router, dependencies=_auth_deps)
app.include_router(unibox_router.router, dependencies=_auth_deps)
# Gmail Pub/Sub push endpoint is called by Google (no session cookie); it
# validates its own shared token — see gmail_push_webhook.
app.include_router(unibox_router.public_router)
app.include_router(smtp_router.router, dependencies=_auth_deps)
app.include_router(http_email_router.router, dependencies=_auth_deps)
app.include_router(tracking_router.router)
app.include_router(beacon_ingest_router.router)
app.include_router(notifications_router.router, dependencies=_auth_deps)
app.include_router(notices_router.router, dependencies=_auth_deps)
app.include_router(system_health_router.router, dependencies=_auth_deps)
app.include_router(analytics_router.router, dependencies=_auth_deps)
app.include_router(billing_router.router, dependencies=_auth_deps)
app.include_router(billing_router.admin_router, dependencies=_auth_deps)
app.include_router(billing_router.public_router)
app.include_router(admin_customers_router.router, dependencies=_auth_deps)
app.include_router(admin_email_marketing_router.admin_router, dependencies=_auth_deps)
app.include_router(admin_email_marketing_router.public_router)
app.include_router(admin_marketing_templates_router.router)

# lightweight public utility for MX-based provider detection
app.include_router(email_provider_router.router)

# Public inbound reply webhook (HMAC-verified, provider-independent)
app.include_router(inbound_router.router)
app.include_router(inbound_router.admin_router, dependencies=_auth_deps)

# Email Design Studio (public image media/assets + authenticated CRUD/preview/test)
app.include_router(studio_router.public_router)
app.include_router(studio_router.router, dependencies=_auth_deps)

# Email Health Intelligence & Campaign Protection (strictly tenant-isolated)
app.include_router(email_health_router.router, dependencies=_auth_deps)

# Smart Client CRM (tags, notes timeline, key dates, upcoming reminders)
app.include_router(crm_router.router, dependencies=_auth_deps)

# Role-adaptive Checklists (Pending/Received) & Starter Templates
app.include_router(checklists_router.router, dependencies=_auth_deps)

# Editable Branded Template Studio (public image serving + authenticated CRUD)
app.include_router(crm_templates_router.public_router)
app.include_router(crm_templates_router.router, dependencies=_auth_deps)

# Date-Triggered Automations & Annual Recurrence
app.include_router(crm_automations_router.router, dependencies=_auth_deps)

# One-Click Outcome Buttons (scanner-safe public GET/POST + tenant dashboard)
app.include_router(outcomes_router.public_router)
app.include_router(outcomes_router.router, dependencies=_auth_deps)

# Per-Tenant HMAC Inbound Event Triggers (invoice.overdue / payment.succeeded)
app.include_router(event_triggers_router.public_router)
app.include_router(event_triggers_router.router, dependencies=_auth_deps)

# Public Domain & Email Health Teaser Scanner + Embeddable SVG Badge (SSRF-safe)
app.include_router(public_domain_check_router.router)

# All-in-One Contact, Support & Feedback Hub (public POST + admin inbox)
app.include_router(support_router.public_router)
app.include_router(support_router.admin_router, dependencies=_auth_deps)

# Word-of-Mouth Referral, Partner & Shareable Client Report Engine
app.include_router(referrals_router.public_router)
app.include_router(referrals_router.router, dependencies=_auth_deps)
app.include_router(referrals_router.admin_router, dependencies=_auth_deps)

# ---------------------------------------------------------------------------
# Public health check endpoints (must precede SPA fallback & exempt from auth/rate-limit)
# ---------------------------------------------------------------------------


@app.api_route("/healthz", methods=["GET", "HEAD"])
@limiter.exempt
async def healthz():
    """Fast unauthenticated liveness check (<100ms, no DB work) for Render/keep-alive pings."""
    return JSONResponse(
        content={"status": "ok"},
        status_code=200,
        headers={"Cache-Control": "no-store"},
    )


@app.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
@limiter.exempt
async def app_robots_txt():
    """Disallow search engine indexing of the authenticated SaaS application."""
    body = (
        "User-agent: *\n"
        "Disallow: /\n"
        "Allow: /verify/receipt/\n"
        "Allow: /verify-receipt/\n"
    )
    return PlainTextResponse(content=body, status_code=200)


@app.get("/healthz/deep")
@limiter.exempt
async def healthz_deep(request: Request):
    """Unauthenticated deep readiness probe returning booleans + last_scan_at only."""
    from datetime import datetime as _dt, timedelta as _td
    from sqlalchemy import text as _sa_text
    from app import database as _db_mod
    from app.models import SchedulerHeartbeat as _SchedulerHeartbeat

    db_ok = False
    last_scan = get_last_slot_scan_at()

    async def _probe_db():
        async with _db_mod.AsyncSessionLocal() as session:
            await session.execute(_sa_text("SELECT 1"))
            hb = await session.get(_SchedulerHeartbeat, 1)
            return hb.last_scan_at if hb is not None else None

    try:
        db_last_scan = await asyncio.wait_for(_probe_db(), timeout=3.0)
        db_ok = True
        if db_last_scan is not None and (last_scan is None or db_last_scan > last_scan):
            last_scan = db_last_scan
    except Exception:
        db_ok = False

    schedule = getattr(request.app.state, "schedule", None)
    scheduler_ok = bool(schedule is not None and getattr(schedule, "running", False))

    utc_now = time_provider.utcnow()
    scan_recent = bool(last_scan is not None and (utc_now - last_scan) <= _td(minutes=3))

    healthy = db_ok and scheduler_ok and scan_recent
    payload = {
        "ok": healthy,
        "database": db_ok,
        "scheduler": scheduler_ok,
        "scan_recent": scan_recent,
        "last_scan_at": (last_scan.isoformat() + "Z") if last_scan is not None else None,
    }
    return JSONResponse(
        content=payload,
        status_code=200 if healthy else 503,
        headers={"Cache-Control": "no-store"},
    )


# ---------------------------------------------------------------------------
# Static assets and SPA fallback
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent

# Serve compiled frontend assets.  Mounted at /assets so API routes are never
# shadowed.  The SPA entrypoint and catch-all are handled by explicit routes
# below so that /api/* is always matched by the routers first.
app.mount(
    "/assets",
    StaticFiles(directory=str(BASE_DIR / "frontend" / "dist" / "assets")),
    name="assets",
)

if (BASE_DIR / "static").exists():
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

@app.get("/api/status")
async def api_status(request: Request, user=Depends(_auth_dep)):
    """Schedule and send-job status so you can verify the worker is running."""
    import os
    schedule = getattr(request.app.state, "schedule", None)
    job = schedule.get_job("send_queue") if (schedule and schedule.running) else None
    next_run = job.next_run_time.isoformat() if (job and getattr(job, "next_run_time", None)) else None
    return {
        "schedule_running": schedule is not None and schedule.running,
        "queue_check_interval_minutes": settings.queue_check_interval_minutes,
        "last_send_job_run": (last_send_job_run.isoformat() + "Z") if last_send_job_run else None,
        "last_send_job_sent_count": last_send_job_sent_count,
        "next_send_job_run": next_run,
        # include a server timestamp so the frontend can display true server time
        # (useful during development when the UI and backend may be running on
        # different machines or when the clock is offset via time_offset_days).
        # The 'Z' suffix lets browsers treat the value as UTC automatically.
        "server_time": time_provider.now().isoformat() + "Z",
        "test_mode": settings.test_mode,
        "app_mode": os.environ.get("QUICKLY_MODE", "development").lower(),
    }


@app.get("/darkmode-init.js")
async def darkmode_init_js():
    return FileResponse(
        str(BASE_DIR / "frontend" / "dist" / "darkmode-init.js"),
        media_type="application/javascript",
    )


@app.get("/", response_class=FileResponse)
async def index(request: Request):
    # ── Custom tracking domain guard (same logic as the SPA catch-all) ────
    host = request.headers.get("host", "").split(":")[0]
    own_host = (
        _urlparse.urlparse(settings.base_url).netloc.split(":")[0]
        if settings.base_url
        else ""
    )
    if host and own_host and host != own_host:
        from app.database import AsyncSessionLocal
        from app.models import Inbox
        from sqlalchemy import select as _select
        async with AsyncSessionLocal() as _db:
            _res = await _db.execute(_select(Inbox).where(Inbox.tracking_domain == host))
            if _res.scalar_one_or_none() is not None:
                return JSONResponse({"ts": None, "ref": 0}, status_code=200)
    return FileResponse(str(BASE_DIR / "frontend" / "dist" / "index.html"))


import re as _re

# Reject any path that looks like a probe for sensitive files or a traversal.
# This ensures scanners get 404 instead of the SPA shell (200), which would
# falsely signal that a resource exists.
_SENSITIVE_PATH_RE = _re.compile(
    r"(\.\.|%2e%2e|%252e|%5c|%255c)"  # path traversal variants
    r"|/\.(env|git|aws|ssh|htaccess|htpasswd|dockerenv|npmrc|yarnrc|svn)"  # dot-files
    r"|(credentials|id_rsa|authorized_keys|passwd|shadow|\.pem|\.key|\.pfx|\.p12)"  # secrets
    r"|(wp-config|php\.ini|web\.config|server\.xml|\.DS_Store)"  # CMS / server configs
    r"|(info\.php|phpinfo|\.well-known/acme-challenge)",  # common scanner probes
    _re.IGNORECASE,
)


@app.get("/{full_path:path}", response_class=FileResponse)
async def spa(request: Request, full_path: str):
    # ── Custom tracking domain guard ─────────────────────────────────────────
    # Requests arriving on a custom tracking domain (CNAME'd to this server)
    # should only ever hit the known tracking routes (/o/, /c/, /u/, …).
    # Any other path is silently answered with a deliberately vague JSON so
    # a recipient who stumbles on the URL cannot tell what the server is.
    host = request.headers.get("host", "").split(":")[0]
    own_host = (
        _urlparse.urlparse(settings.base_url).netloc.split(":")[0]
        if settings.base_url
        else ""
    )
    if host and own_host and host != own_host:
        from app.database import AsyncSessionLocal
        from app.models import Inbox
        from sqlalchemy import select as _select
        async with AsyncSessionLocal() as _db:
            _res = await _db.execute(_select(Inbox).where(Inbox.tracking_domain == host))
            if _res.scalar_one_or_none() is not None:
                return JSONResponse({"ts": None, "ref": 0}, status_code=200)

    # ── Sensitive-path / path-traversal guard ─────────────────────────────────
    # Decode percent-encoding before pattern matching so %2e%2e == ..
    decoded_path = _urlparse.unquote(request.url.path)
    if _SENSITIVE_PATH_RE.search(decoded_path) or _SENSITIVE_PATH_RE.search(request.url.path):
        raise HTTPException(status_code=404)

    # ── Normal SPA / API routing ─────────────────────────────────────────────
    # Guard: let the normal routing machinery handle API / asset requests.
    if (
        request.url.path.startswith("/api")
        or request.url.path.startswith("/assets")
        or request.url.path.startswith("/oauth")
        or request.url.path.startswith("/o/")
        or request.url.path.startswith("/c/")
    ):
        raise HTTPException(status_code=404)
    return FileResponse(str(BASE_DIR / "frontend" / "dist" / "index.html"))


def _register_mcp_http_routes() -> None:
    """Wire /api/mcp without Starlette Mount — Mount only matches /api/mcp/<extra>, not /api/mcp."""
    from starlette.routing import Route

    from app.mcp_leads import leads_mcp_http_asgi

    routes = app.router.routes
    for i, r in enumerate(routes):
        if getattr(r, "path", None) == "/{full_path:path}":
            routes.insert(i, Route("/api/mcp/{path:path}", endpoint=leads_mcp_http_asgi))
            routes.insert(i, Route("/api/mcp", endpoint=leads_mcp_http_asgi))
            return
    raise RuntimeError("Could not find SPA catch-all route to insert MCP routes before")


_register_mcp_http_routes()

