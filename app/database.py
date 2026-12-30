"""Database connection and session."""
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
import logging

from app.settings_manager import settings
import os

# use TEST_DATABASE_URL during testing, otherwise fall back to configured URL
# in settings.  The application expects a PostgreSQL compatible URI; old
# SQLite logic has been removed as this project now starts fresh with
# Postgres only.
db_url = os.getenv("TEST_DATABASE_URL", settings.database_url)

# Railway (and some other platforms) provide DATABASE_URL as plain
# "postgresql://" or "postgres://".  SQLAlchemy's async engine requires the
# asyncpg dialect, so rewrite the scheme when it is missing.
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql+asyncpg://", 1)
elif db_url.startswith("postgresql://"):
    db_url = db_url.replace("postgresql://", "postgresql+asyncpg://", 1)

# If the database URL refers to SQLite we need the StaticPool/"
# check_same_thread" combination so that an in-memory database survives
# across multiple connections.  This is primarily for the test suite when
# ``TEST_DATABASE_URL`` is set to a memory URL; production (Postgres) is
# unaffected.
engine_kwargs: dict = {"echo": False}


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        logging.getLogger("quickly.database").warning(
            "invalid %s=%r; using default %s", name, raw, default
        )
        return default


if not db_url.startswith("sqlite"):
    # Keep pool footprint compact for managed poolers (e.g. Supabase free tier)
    # while enabling pre_ping and 5-minute connection recycling so idle wake-ups
    # never fail on closed server sockets.
    engine_kwargs.update(
        {
            "pool_size": _int_env("QUICKLY_DB_POOL_SIZE", 3),
            "max_overflow": _int_env("QUICKLY_DB_MAX_OVERFLOW", 5),
            "pool_timeout": _int_env("QUICKLY_DB_POOL_TIMEOUT", 20),
            "pool_recycle": _int_env("QUICKLY_DB_POOL_RECYCLE", 300),
            "pool_pre_ping": os.getenv("QUICKLY_DB_POOL_PRE_PING", "true").strip().lower()
            not in ("0", "false", "no", "off"),
        }
    )

if db_url.startswith("sqlite"):
    from sqlalchemy.pool import StaticPool

    # treat URL as URI (needed when using query params like cache=shared)
    engine_kwargs.update(
        {
            "connect_args": {"check_same_thread": False, "uri": True},
            "poolclass": StaticPool,
        }
    )

engine = create_async_engine(
    db_url,
    **engine_kwargs,
)
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)
Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


# SQLite-specific migration helpers removed: starting fresh with PostgreSQL.
# A clean database will be created by init_db() using SQLAlchemy metadata.


async def _set_ddl_timeouts(conn) -> None:
    """Apply explicit statement and lock timeouts for startup DDL operations."""
    from sqlalchemy import text

    await conn.execute(text("SET statement_timeout = '60s'"))
    await conn.execute(text("SET lock_timeout = '8s'"))


async def _terminate_idle_in_transactions(conn, log: logging.Logger) -> int:
    """Safely terminate abandoned idle-in-transaction blockers older than 10 seconds."""
    from sqlalchemy import text

    try:
        res = await conn.execute(
            text(
                """
                SELECT pg_terminate_backend(pid)
                FROM pg_stat_activity
                WHERE datname = current_database()
                  AND pid <> pg_backend_pid()
                  AND state = 'idle in transaction'
                  AND state_change < now() - interval '10 seconds'
                """
            )
        )
        rows = res.fetchall()
        terminated = sum(1 for r in rows if r and r[0])
        if terminated:
            log.warning(
                "[DB-MIGRATION] Cleared %d stuck idle-in-transaction backend(s)",
                terminated,
            )
        return terminated
    except Exception as exc:
        log.debug("[DB-MIGRATION] Skipping idle-in-transaction cleanup: %s", exc)
        return 0


async def _run_migrations(conn) -> None:
    """Apply incremental schema changes to existing databases.

    Postgres migrations execute on an isolated AUTOCOMMIT connection so every
    DDL statement runs outside a long-lived transaction. Before running any
    ALTER/CREATE/DROP statement, ``information_schema`` / ``pg_indexes`` is
    queried lock-free so already-applied schema incurs zero table locks. When
    DDL is actually needed, stuck ``idle in transaction`` blockers are safely
    cleared and each statement retries up to 5 times under explicit
    ``statement_timeout`` and ``lock_timeout`` guards.
    """
    import asyncio
    import re
    from sqlalchemy import text

    log = logging.getLogger("quickly.database")

    # Postgres-only: ADD COLUMN IF NOT EXISTS is not valid on SQLite builds used in CI;
    # tests use create_all() from models (schema already current).
    if conn.dialect.name != "postgresql":
        return

    await _set_ddl_timeouts(conn)

    async def _terminate_idle_in_tx() -> int:
        return await _terminate_idle_in_transactions(conn, log)

    async def _column_nullable(table_name: str, column_name: str) -> str | None:
        res = await conn.execute(
            text(
                """
                SELECT is_nullable
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = :table
                  AND column_name = :col
                LIMIT 1
                """
            ),
            {"table": table_name.lower(), "col": column_name.lower()},
        )
        row = res.first()
        return str(row[0]).upper() if row and row[0] is not None else None

    async def _column_exists(table_name: str, column_name: str) -> bool:
        return (await _column_nullable(table_name, column_name)) is not None

    async def _table_exists(table_name: str) -> bool:
        res = await conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = current_schema()
                  AND table_name = :table
                LIMIT 1
                """
            ),
            {"table": table_name.lower()},
        )
        return res.first() is not None

    async def _index_exists(index_name: str) -> bool:
        res = await conn.execute(
            text(
                """
                SELECT 1
                FROM pg_indexes
                WHERE schemaname = current_schema()
                  AND indexname = :idx
                LIMIT 1
                """
            ),
            {"idx": index_name.lower()},
        )
        return res.first() is not None

    async def _exec_ddl_with_retry(stmt: str, label: str, recheck_skip_fn=None) -> None:
        max_attempts = 5
        for attempt in range(1, max_attempts + 1):
            if recheck_skip_fn is not None and await recheck_skip_fn():
                log.info("[DB-MIGRATION] Already exists: %s", label)
                return
            await _terminate_idle_in_tx()
            await _set_ddl_timeouts(conn)
            try:
                await conn.execute(text(stmt))
                log.info("[DB-MIGRATION] Applied: %s", label)
                return
            except Exception as exc:
                if attempt >= max_attempts:
                    log.error(
                        "[DB-MIGRATION] Failed %s after %d attempts: %s",
                        label,
                        max_attempts,
                        exc,
                    )
                    raise
                log.warning(
                    "[DB-MIGRATION] Attempt %d/%d failed for %s (%s); retrying in 2s...",
                    attempt,
                    max_attempts,
                    label,
                    exc,
                )
                await asyncio.sleep(2)

    _RE_ADD_COL = re.compile(
        r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(\w+)\b",
        re.IGNORECASE,
    )
    _RE_DROP_NOT_NULL = re.compile(
        r"^\s*ALTER\s+TABLE\s+(\w+)\s+ALTER\s+COLUMN\s+(\w+)\s+DROP\s+NOT\s+NULL\b",
        re.IGNORECASE,
    )
    _RE_CREATE_TABLE = re.compile(
        r"^\s*CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+)\b",
        re.IGNORECASE,
    )
    _RE_CREATE_INDEX = re.compile(
        r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?IF\s+NOT\s+EXISTS\s+(\w+)\b",
        re.IGNORECASE,
    )
    _RE_DROP_INDEX = re.compile(
        r"^\s*DROP\s+INDEX\s+IF\s+EXISTS\s+(\w+)\b",
        re.IGNORECASE,
    )

    async def _apply_ddl_statement(stmt: str) -> None:
        m = _RE_ADD_COL.match(stmt)
        if m:
            tbl, col = m.group(1), m.group(2)
            label = f"{tbl}.{col}"
            log.info("[DB-MIGRATION] Checking column %s...", label)
            if await _column_exists(tbl, col):
                log.info("[DB-MIGRATION] Already exists: %s", label)
                return
            await _exec_ddl_with_retry(
                stmt,
                label,
                recheck_skip_fn=lambda t=tbl, c=col: _column_exists(t, c),
            )
            return

        m = _RE_DROP_NOT_NULL.match(stmt)
        if m:
            tbl, col = m.group(1), m.group(2)
            label = f"{tbl}.{col} (DROP NOT NULL)"
            log.info("[DB-MIGRATION] Checking column %s...", label)
            if (await _column_nullable(tbl, col)) != "NO":
                log.info("[DB-MIGRATION] Already exists: %s", label)
                return
            await _exec_ddl_with_retry(
                stmt,
                label,
                recheck_skip_fn=lambda t=tbl, c=col: _nullable_is_yes(t, c),
            )
            return

        m = _RE_CREATE_TABLE.match(stmt)
        if m:
            tbl = m.group(1)
            label = f"table {tbl}"
            log.info("[DB-MIGRATION] Checking %s...", label)
            if await _table_exists(tbl):
                log.info("[DB-MIGRATION] Already exists: %s", label)
                return
            await _exec_ddl_with_retry(
                stmt,
                label,
                recheck_skip_fn=lambda t=tbl: _table_exists(t),
            )
            return

        m = _RE_CREATE_INDEX.match(stmt)
        if m:
            idx = m.group(1)
            label = f"index {idx}"
            if await _index_exists(idx):
                log.info("[DB-MIGRATION] Already exists: %s", label)
                return
            await _exec_ddl_with_retry(
                stmt,
                label,
                recheck_skip_fn=lambda i=idx: _index_exists(i),
            )
            return

        m = _RE_DROP_INDEX.match(stmt)
        if m:
            idx = m.group(1)
            if not await _index_exists(idx):
                return
            await _exec_ddl_with_retry(stmt, f"drop index {idx}")
            return

        await _exec_ddl_with_retry(stmt, stmt.strip().splitlines()[0][:80])

    async def _nullable_is_yes(table_name: str, column_name: str) -> bool:
        return (await _column_nullable(table_name, column_name)) != "NO"

    pg_alters = [
        # 2026-03-24: ramp-up starting number (default 1 preserves old behaviour)
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS ramp_up_start INTEGER NOT NULL DEFAULT 1",
        # 2026-03-24: track when ramp-up was last enabled (NULL = use created_at as fallback)
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS ramp_up_started_at TIMESTAMP WITHOUT TIME ZONE NULL",
        # 2026-03-25: per-campaign enrollment status (lead.status is no longer used for this)
        "ALTER TABLE campaign_lead ADD COLUMN IF NOT EXISTS enrollment_status VARCHAR(32) NOT NULL DEFAULT 'active'",
        # 2026-03-29: Beacon standalone tracking proxy (per inbox)
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS beacon_base_url VARCHAR(512) NULL",
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS beacon_setup_token VARCHAR(128) NULL",
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS beacon_webhook_secret VARCHAR(256) NULL",
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS beacon_connected BOOLEAN NOT NULL DEFAULT FALSE",
        # 2026-05-21: one-time OAuth connect URL tokens
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS connect_token VARCHAR(256) NULL",
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS connect_token_expires_at TIMESTAMP WITHOUT TIME ZONE NULL",
        # 2026-05-21: ramp-up step size (emails added per day during warm-up)
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS ramp_up_step_size INTEGER NOT NULL DEFAULT 1",
        # 2026-05-21: track when ramp-up was paused (for freezing warm-up)
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS ramp_up_paused_at TIMESTAMP WITHOUT TIME ZONE NULL",
        # 2026-05-22: personalized sequence fallbacks
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS fallback_subject VARCHAR(512)",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS fallback_body TEXT",
        # 2026-05-22: custom email override body made nullable (optional body)
        "ALTER TABLE custom_email_override ALTER COLUMN body DROP NOT NULL",
        # 2026-05-22: personalized sequence type column (standard|personalized)
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS sequence_type VARCHAR(32) NOT NULL DEFAULT 'standard'",
        # 2026-05-23: pre-assigned A/B variant on queue slots
        "ALTER TABLE queue_slot ADD COLUMN IF NOT EXISTS variant_id INTEGER NULL REFERENCES sequence_variant(id)",
        # 2026-05-24: custom sequence mode for personalized sequences (wait_for_all | asap)
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS custom_sequence_mode VARCHAR(32) NOT NULL DEFAULT 'wait_for_all'",
        # 2026-05-24: notification table for in-app notification center
        """
        CREATE TABLE IF NOT EXISTS notification (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            event_type VARCHAR(64) NOT NULL,
            title VARCHAR(255) NOT NULL,
            message TEXT NOT NULL,
            data_json JSONB DEFAULT '{}',
            lead_id INTEGER REFERENCES lead(id) ON DELETE SET NULL,
            campaign_id INTEGER REFERENCES campaign(id) ON DELETE SET NULL,
            inbox_id INTEGER REFERENCES inbox(id) ON DELETE SET NULL,
            read_at TIMESTAMP WITHOUT TIME ZONE,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_notification_user_created ON notification (user_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_notification_user_read ON notification (user_id, read_at)",
        "CREATE INDEX IF NOT EXISTS ix_notification_event ON notification (event_type)",
        # 2026-09-04: generic SMTP / IMAP provider (per-inbox credentials + mirrors)
        """
        CREATE TABLE IF NOT EXISTS smtp_account (
            id SERIAL PRIMARY KEY,
            inbox_id INTEGER NOT NULL UNIQUE REFERENCES inbox(id) ON DELETE CASCADE,
            smtp_host VARCHAR(255) NOT NULL DEFAULT '',
            smtp_port INTEGER NOT NULL DEFAULT 587,
            smtp_username VARCHAR(255) NOT NULL DEFAULT '',
            smtp_password TEXT NOT NULL DEFAULT '',
            smtp_use_tls BOOLEAN NOT NULL DEFAULT TRUE,
            smtp_use_ssl BOOLEAN NOT NULL DEFAULT FALSE,
            imap_host VARCHAR(255) NOT NULL DEFAULT '',
            imap_port INTEGER NOT NULL DEFAULT 993,
            imap_username VARCHAR(255) NOT NULL DEFAULT '',
            imap_password TEXT NOT NULL DEFAULT '',
            imap_use_ssl BOOLEAN NOT NULL DEFAULT TRUE,
            last_tested_at TIMESTAMP WITHOUT TIME ZONE,
            last_test_ok BOOLEAN NOT NULL DEFAULT FALSE,
            last_test_error TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS smtp_sync_state (
            id SERIAL PRIMARY KEY,
            inbox_id INTEGER NOT NULL UNIQUE REFERENCES inbox(id) ON DELETE CASCADE,
            uidvalidity BIGINT,
            last_uid INTEGER NOT NULL DEFAULT 0,
            last_sync_at TIMESTAMP WITHOUT TIME ZONE,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS smtp_thread (
            inbox_id INTEGER NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
            thread_key VARCHAR(512) NOT NULL,
            subject TEXT NOT NULL DEFAULT '',
            last_received_at TIMESTAMP WITHOUT TIME ZONE,
            is_lead_thread BOOLEAN NOT NULL DEFAULT FALSE,
            unread_lead_reply BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            PRIMARY KEY (inbox_id, thread_key)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS smtp_message (
            inbox_id INTEGER NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
            message_id VARCHAR(512) NOT NULL,
            thread_key VARCHAR(512) NOT NULL,
            rfc_message_id VARCHAR(512),
            in_reply_to VARCHAR(512),
            received_at TIMESTAMP WITHOUT TIME ZONE,
            subject TEXT NOT NULL DEFAULT '',
            from_address VARCHAR(255) NOT NULL DEFAULT '',
            to_addresses TEXT NOT NULL DEFAULT '',
            body_plain TEXT NOT NULL DEFAULT '',
            body_html TEXT NOT NULL DEFAULT '',
            is_read BOOLEAN NOT NULL DEFAULT FALSE,
            direction VARCHAR(16) NOT NULL DEFAULT 'received',
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            PRIMARY KEY (inbox_id, message_id),
            CONSTRAINT fk_smtp_message_thread FOREIGN KEY (inbox_id, thread_key)
                REFERENCES smtp_thread(inbox_id, thread_key) ON DELETE CASCADE
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_smtp_thread_inbox_last_date ON smtp_thread (inbox_id, last_received_at)",
        "CREATE INDEX IF NOT EXISTS ix_smtp_message_inbox_thread_date ON smtp_message (inbox_id, thread_key, received_at)",
        "CREATE INDEX IF NOT EXISTS ix_smtp_message_inbox_received ON smtp_message (inbox_id, received_at)",
        "CREATE INDEX IF NOT EXISTS ix_smtp_message_rfc_id ON smtp_message (rfc_message_id)",
        # 2026-09-22: SMTP diagnose + send observability
        #   last_diagnostic_*: staged diagnostic report (Diagnose button / CLI)
        #   last_send_*:       last real send failure + timestamp (all failures,
        #                      including the previously-swallowed transient ones)
        "ALTER TABLE smtp_account ADD COLUMN IF NOT EXISTS last_diagnostic_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE smtp_account ADD COLUMN IF NOT EXISTS last_diagnostic_json TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE smtp_account ADD COLUMN IF NOT EXISTS last_send_error TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE smtp_account ADD COLUMN IF NOT EXISTS last_send_at TIMESTAMP WITHOUT TIME ZONE NULL",
        # 2026-09-22: per-campaign RFC 8058 one-click unsubscribe toggle
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS add_one_click_unsubscribe BOOLEAN NOT NULL DEFAULT TRUE",
        # 2026-09-23: exact rendered body sent on each EmailLog.  Lets the Sent
        # view and quoted follow-ups reproduce what was actually sent even when
        # the template uses {{random: ...}} (which cannot be re-derived later).
        "ALTER TABLE email_log ADD COLUMN IF NOT EXISTS body TEXT NULL",
        # pre-send hook outcome per lead
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS pre_send_decision VARCHAR(16) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS pre_send_check JSON NULL",
        # 2026-11-23: app-login OAuth notification tokens are encrypted at rest
        # by EncryptedText (app_user.notif_access_token / notif_refresh_token).
        # The SQL type stays TEXT, so only existence needs guaranteeing for
        # databases created before these columns existed.  Legacy plaintext
        # values keep working through app.security.decrypt's fallback and are
        # rewritten as ciphertext on the next OAuth login / token refresh.
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS notif_access_token TEXT NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS notif_refresh_token TEXT NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS notif_token_expiry TIMESTAMP WITHOUT TIME ZONE NULL",
        # 2026-11-26: scale indexes for campaign analytics and the send loop.
        "CREATE INDEX IF NOT EXISTS ix_email_log_campaign_sent_at ON email_log (campaign_id, sent_at)",
        "CREATE INDEX IF NOT EXISTS ix_email_open_log_opened ON email_open (email_log_id, opened_at)",
        "CREATE INDEX IF NOT EXISTS ix_email_click_log_clicked ON email_click (email_log_id, clicked_at)",
        "CREATE INDEX IF NOT EXISTS ix_lead_reply_campaign_replied ON lead_reply (campaign_id, replied_at)",
        "CREATE INDEX IF NOT EXISTS ix_campaign_lead_campaign_enrolled ON campaign_lead (campaign_id, enrolled_at)",
        # 2026-11-26: bounded slot scan orders by (scheduled_date, position_in_day, id);
        # the two-column index is a strict prefix of this one.
        "DROP INDEX IF EXISTS ix_queue_slot_scheduled_date_pos",
        "CREATE INDEX IF NOT EXISTS ix_queue_slot_scheduled_date_pos_id ON queue_slot (scheduled_date, position_in_day, id)",
        # Durable background jobs are created from app.models.BackgroundJob;
        # only columns added after the first release need an ALTER here.
        # Enqueue-while-running coalescing: a state change that lands mid-flight
        # re-queues the job once after completion instead of being dropped.
        "ALTER TABLE background_job ADD COLUMN IF NOT EXISTS rerun_requested BOOLEAN NOT NULL DEFAULT FALSE",
        # 2026-12-11: Phase 3 multi-tenancy ownership + HTTP Email API provider
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS owner_id INTEGER NULL",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS owner_id INTEGER NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS owner_id INTEGER NULL",
        "ALTER TABLE webhook ADD COLUMN IF NOT EXISTS owner_id INTEGER NULL",
        "CREATE INDEX IF NOT EXISTS ix_inbox_owner_id ON inbox (owner_id)",
        "CREATE INDEX IF NOT EXISTS ix_campaign_owner_id ON campaign (owner_id)",
        "CREATE INDEX IF NOT EXISTS ix_lead_owner_id ON lead (owner_id)",
        "CREATE INDEX IF NOT EXISTS ix_webhook_owner_id ON webhook (owner_id)",
        """
        CREATE TABLE IF NOT EXISTS http_email_account (
            id SERIAL PRIMARY KEY,
            inbox_id INTEGER NOT NULL UNIQUE REFERENCES inbox(id) ON DELETE CASCADE,
            provider_type VARCHAR(32) NOT NULL DEFAULT 'resend',
            api_key TEXT NOT NULL DEFAULT '',
            last_tested_at TIMESTAMP WITHOUT TIME ZONE,
            last_test_ok BOOLEAN NOT NULL DEFAULT FALSE,
            last_test_error TEXT NOT NULL DEFAULT '',
            last_send_error TEXT NOT NULL DEFAULT '',
            last_send_at TIMESTAMP WITHOUT TIME ZONE,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
        )
        """,
        # 2026-12-12: SRE scheduler resilience (atomic slot claims + scan heartbeat)
        "ALTER TABLE queue_slot ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'scheduled'",
        "ALTER TABLE queue_slot ADD COLUMN IF NOT EXISTS processing_started_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "CREATE INDEX IF NOT EXISTS ix_queue_slot_status_scheduled ON queue_slot (status, scheduled_date)",
        """
        CREATE TABLE IF NOT EXISTS scheduler_heartbeat (
            id INTEGER PRIMARY KEY,
            last_scan_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL
        )
        """,
        # 2026-12-16: USD billing, entitlements, Razorpay payments, QR receipts, and renewal reminders
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS plan_tier VARCHAR(32) NOT NULL DEFAULT 'trial'",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS plan_started_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS plan_expires_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS max_inboxes INTEGER NOT NULL DEFAULT 2",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS trial_days_granted INTEGER NULL DEFAULT 14",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS trial_eligible BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS razorpay_customer_id VARCHAR(128) NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS razorpay_subscription_id VARCHAR(128) NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS subscription_status VARCHAR(32) NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS subscription_current_end TIMESTAMP WITHOUT TIME ZONE NULL",
        """
        CREATE TABLE IF NOT EXISTS payments (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            plan_tier VARCHAR(32) NOT NULL,
            amount_usd_cents INTEGER NOT NULL,
            currency VARCHAR(8) NOT NULL DEFAULT 'USD',
            razorpay_order_id VARCHAR(128) NOT NULL UNIQUE,
            razorpay_payment_id VARCHAR(128) UNIQUE,
            razorpay_signature VARCHAR(256),
            status VARCHAR(32) NOT NULL DEFAULT 'created',
            billing_period_start TIMESTAMP WITHOUT TIME ZONE,
            billing_period_end TIMESTAMP WITHOUT TIME ZONE,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_subscription_id VARCHAR(128) NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS razorpay_invoice_id VARCHAR(128) NULL",
        """
        CREATE TABLE IF NOT EXISTS trial_identity_claim (
            id SERIAL PRIMARY KEY,
            canonical_email_hash VARCHAR(64) NOT NULL UNIQUE,
            oauth_provider VARCHAR(32) NULL,
            oauth_sub_hash VARCHAR(64) NULL,
            first_user_id INTEGER NULL,
            claimed_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_trial_identity_claim_email ON trial_identity_claim (canonical_email_hash)",
        "CREATE INDEX IF NOT EXISTS ix_trial_identity_claim_sub ON trial_identity_claim (oauth_sub_hash)",
        "CREATE INDEX IF NOT EXISTS ix_app_user_rzp_sub_id ON app_user (razorpay_subscription_id)",
        "CREATE INDEX IF NOT EXISTS ix_payments_rzp_sub_id ON payments (razorpay_subscription_id)",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'active'",
        "CREATE INDEX IF NOT EXISTS ix_payments_user_id ON payments (user_id)",
        """
        CREATE TABLE IF NOT EXISTS payment_receipts (
            id SERIAL PRIMARY KEY,
            payment_id INTEGER NOT NULL UNIQUE REFERENCES payments(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            receipt_number VARCHAR(64) NOT NULL UNIQUE,
            verification_token VARCHAR(64) NOT NULL UNIQUE,
            issued_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            pdf_url VARCHAR(512)
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_payment_receipts_user_id ON payment_receipts (user_id)",
        """
        CREATE TABLE IF NOT EXISTS billing_reminders (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            reminder_type VARCHAR(32) NOT NULL,
            plan_expires_at_snapshot TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            sent_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_billing_reminder_snapshot UNIQUE (user_id, reminder_type, plan_expires_at_snapshot)
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_billing_reminders_user_id ON billing_reminders (user_id)",
        # 2026-12-17: Fast-path soft-delete on inbox + lock-safe CONCURRENT FK indexes
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_inbox_is_deleted ON inbox (is_deleted)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_campaign_inbox_inbox_id ON campaign_inbox (inbox_id)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_queue_slot_inbox_status ON queue_slot (inbox_id, status)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_email_log_inbox_id ON email_log (inbox_id)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_gmail_attachment_inbox_id ON gmail_attachment (inbox_id)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_notification_inbox_id ON notification (inbox_id)",
        # 2026-12-18: Password reset tokens + JWT session token versioning
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0",
        """
        CREATE TABLE IF NOT EXISTS password_reset_token (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            token_hash VARCHAR(64) NOT NULL UNIQUE,
            expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            used_at TIMESTAMP WITHOUT TIME ZONE NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_password_reset_token_user_id ON password_reset_token (user_id)",
        "CREATE INDEX IF NOT EXISTS ix_password_reset_token_expires_at ON password_reset_token (expires_at)",
        "ALTER TABLE password_reset_token ADD COLUMN IF NOT EXISTS purpose VARCHAR(32) NOT NULL DEFAULT 'forgot_password'",
        "ALTER TABLE password_reset_token ADD COLUMN IF NOT EXISTS failed_attempts INTEGER NOT NULL DEFAULT 0",
        # 2026-12-18: Gmail OAuth resilience status + Customer Management + Email Automation
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS connection_status VARCHAR(32) NOT NULL DEFAULT 'connected'",
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS last_error_code VARCHAR(64) NOT NULL DEFAULT ''",
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS last_error_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS last_refresh_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS last_refresh_attempt_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE gmail_account ADD COLUMN IF NOT EXISTS consecutive_refresh_failures INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS full_name VARCHAR(255) NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS last_activity_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS suspended_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS marketing_opt_in BOOLEAN NOT NULL DEFAULT FALSE",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS marketing_unsubscribed_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE app_user ADD COLUMN IF NOT EXISTS lifecycle_opt_in BOOLEAN NOT NULL DEFAULT TRUE",
        # 2026-12-19: Hardened payment receipts (token hashing, refunds, webhook idempotency)
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS captured_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS refunded_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS refund_id VARCHAR(128) NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS failure_reason VARCHAR(512) NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS provider VARCHAR(32) NOT NULL DEFAULT 'razorpay'",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS paypal_order_id VARCHAR(128) NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS paypal_capture_id VARCHAR(128) NULL",
        "ALTER TABLE payments ADD COLUMN IF NOT EXISTS paypal_subscription_id VARCHAR(128) NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_payments_paypal_order_id ON payments (paypal_order_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_payments_paypal_capture_id ON payments (paypal_capture_id)",
        "CREATE INDEX IF NOT EXISTS ix_payments_paypal_subscription_id ON payments (paypal_subscription_id)",
        "ALTER TABLE payment_receipts ADD COLUMN IF NOT EXISTS verification_token_hash VARCHAR(64) NULL",
        "ALTER TABLE payment_receipts ADD COLUMN IF NOT EXISTS verification_token_enc TEXT NULL",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_payment_receipts_token_hash ON payment_receipts (verification_token_hash)",
        """
        CREATE TABLE IF NOT EXISTS billing_webhook_events (
            id SERIAL PRIMARY KEY,
            event_id VARCHAR(128) NOT NULL UNIQUE,
            event_type VARCHAR(64) NOT NULL,
            order_id VARCHAR(128) NULL,
            payment_id VARCHAR(128) NULL,
            payload_hash VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'processed',
            received_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            processed_at TIMESTAMP WITHOUT TIME ZONE NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_billing_webhook_events_order ON billing_webhook_events (order_id)",
        "CREATE INDEX IF NOT EXISTS ix_billing_webhook_events_payment ON billing_webhook_events (payment_id)",
        # 2026-12-22: Gmail Send-Only migration + Reply-To inbound webhook routing
        "ALTER TABLE gmail_message ADD COLUMN IF NOT EXISTS source VARCHAR(32) NOT NULL DEFAULT 'gmail_sync'",
        "ALTER TABLE gmail_message ADD COLUMN IF NOT EXISTS inbound_event_id INTEGER NULL",
        """
        CREATE TABLE IF NOT EXISTS reply_routing_token (
            id SERIAL PRIMARY KEY,
            token_hash VARCHAR(64) NOT NULL UNIQUE,
            token_prefix VARCHAR(16) NOT NULL DEFAULT '',
            owner_id INTEGER NULL REFERENCES app_user(id) ON DELETE SET NULL,
            inbox_id INTEGER NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
            lead_id INTEGER NULL REFERENCES lead(id) ON DELETE SET NULL,
            campaign_id INTEGER NULL REFERENCES campaign(id) ON DELETE SET NULL,
            email_log_id INTEGER NULL REFERENCES email_log(id) ON DELETE SET NULL,
            thread_id VARCHAR(128) NULL,
            outbound_message_id VARCHAR(512) NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
            revoked_at TIMESTAMP WITHOUT TIME ZONE NULL,
            last_used_at TIMESTAMP WITHOUT TIME ZONE NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_reply_routing_token_owner ON reply_routing_token (owner_id)",
        "CREATE INDEX IF NOT EXISTS ix_reply_routing_token_inbox_lead ON reply_routing_token (inbox_id, lead_id)",
        "CREATE INDEX IF NOT EXISTS ix_reply_routing_token_thread ON reply_routing_token (thread_id)",
        """
        CREATE TABLE IF NOT EXISTS inbound_webhook_event (
            id SERIAL PRIMARY KEY,
            provider VARCHAR(32) NOT NULL DEFAULT 'cloudflare',
            external_event_id VARCHAR(255) NOT NULL,
            rfc_message_id_hash VARCHAR(64) NULL,
            payload_hash VARCHAR(64) NOT NULL,
            routing_token_hash VARCHAR(64) NULL,
            inbox_id INTEGER NULL REFERENCES inbox(id) ON DELETE SET NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'received',
            classification VARCHAR(64) NULL,
            error_detail VARCHAR(512) NULL,
            received_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            processed_at TIMESTAMP WITHOUT TIME ZONE NULL,
            UNIQUE (provider, external_event_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_inbound_webhook_msg_hash ON inbound_webhook_event (rfc_message_id_hash)",
        "CREATE INDEX IF NOT EXISTS ix_inbound_webhook_token_hash ON inbound_webhook_event (routing_token_hash)",
        "CREATE INDEX IF NOT EXISTS ix_inbound_webhook_inbox ON inbound_webhook_event (inbox_id)",
        # 2026-12-23: Durable Dual Delivery (Unibox + Client Gmail Inbox)
        "ALTER TABLE inbox ADD COLUMN IF NOT EXISTS dual_delivery_enabled BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS canonical_dedupe_key VARCHAR(64) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS rfc_message_id VARCHAR(512) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS reply_token_id INTEGER NULL REFERENCES reply_routing_token(id) ON DELETE SET NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS owner_id INTEGER NULL REFERENCES app_user(id) ON DELETE SET NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS from_email VARCHAR(320) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS recipient_email VARCHAR(320) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS subject VARCHAR(512) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS unibox_status VARCHAR(32) NOT NULL DEFAULT 'pending'",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS unibox_error VARCHAR(512) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS unibox_delivered_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS gmail_forward_status VARCHAR(32) NOT NULL DEFAULT 'pending'",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS gmail_forward_provider VARCHAR(32) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS gmail_forward_attempts INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS gmail_forward_last_error VARCHAR(512) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS gmail_forward_message_id VARCHAR(512) NULL",
        "ALTER TABLE inbound_webhook_event ADD COLUMN IF NOT EXISTS gmail_forwarded_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "CREATE INDEX IF NOT EXISTS ix_inbound_webhook_canonical_dedupe ON inbound_webhook_event (canonical_dedupe_key)",
        "CREATE INDEX IF NOT EXISTS ix_inbound_webhook_owner ON inbound_webhook_event (owner_id)",
        "CREATE INDEX IF NOT EXISTS ix_inbound_webhook_gmail_status ON inbound_webhook_event (gmail_forward_status)",
        """
        CREATE TABLE IF NOT EXISTS inbound_forward_outbox (
            id SERIAL PRIMARY KEY,
            inbound_event_id INTEGER NOT NULL UNIQUE REFERENCES inbound_webhook_event(id) ON DELETE CASCADE,
            inbox_id INTEGER NOT NULL REFERENCES inbox(id) ON DELETE CASCADE,
            owner_id INTEGER NULL REFERENCES app_user(id) ON DELETE SET NULL,
            encrypted_payload TEXT NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_inbound_forward_outbox_inbox ON inbound_forward_outbox (inbox_id)",
        "CREATE INDEX IF NOT EXISTS ix_inbound_forward_outbox_owner ON inbound_forward_outbox (owner_id)",
        # 2026-12-23: High-signal deduplicated notifications + composite analytics/job indexes
        "ALTER TABLE notification ADD COLUMN IF NOT EXISTS priority VARCHAR(16) NOT NULL DEFAULT 'normal'",
        "ALTER TABLE notification ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(160) NULL",
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS ix_notification_dedupe_key ON notification (dedupe_key)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_email_open_opened_at ON email_open (opened_at)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_email_click_clicked_at ON email_click (clicked_at)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_campaign_lead_camp_status ON campaign_lead (campaign_id, enrollment_status)",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_background_job_status_run_at ON background_job (status, run_at)",
        # 2026-12-24: Email Design Studio (Templates, Favorites, Signatures, Assets, Sequence associations)
        """
        CREATE TABLE IF NOT EXISTS email_template (
            id SERIAL PRIMARY KEY,
            public_id VARCHAR(36) NOT NULL UNIQUE,
            owner_id INTEGER NULL REFERENCES app_user(id) ON DELETE CASCADE,
            slug VARCHAR(80) NULL,
            name VARCHAR(160) NOT NULL,
            category VARCHAR(64) NOT NULL DEFAULT 'professional',
            description TEXT NOT NULL DEFAULT '',
            is_system BOOLEAN NOT NULL DEFAULT FALSE,
            thumbnail_key VARCHAR(80) NOT NULL DEFAULT '',
            subject_default VARCHAR(512) NOT NULL DEFAULT '',
            preview_text VARCHAR(512) NOT NULL DEFAULT '',
            design_json JSONB NOT NULL DEFAULT '{}',
            html_template TEXT NOT NULL DEFAULT '',
            text_template TEXT NOT NULL DEFAULT '',
            has_animation BOOLEAN NOT NULL DEFAULT FALSE,
            animation_gif_url VARCHAR(512) NULL,
            is_favorite BOOLEAN NOT NULL DEFAULT FALSE,
            last_used_at TIMESTAMP WITHOUT TIME ZONE NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_email_template_owner_cat ON email_template (owner_id, category)",
        "CREATE INDEX IF NOT EXISTS ix_email_template_system_slug ON email_template (is_system, slug)",
        """
        CREATE TABLE IF NOT EXISTS email_template_favorite (
            id SERIAL PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            template_id INTEGER NOT NULL REFERENCES email_template(id) ON DELETE CASCADE,
            is_favorite BOOLEAN NOT NULL DEFAULT FALSE,
            last_used_at TIMESTAMP WITHOUT TIME ZONE NULL,
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            UNIQUE (user_id, template_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_email_template_fav_user ON email_template_favorite (user_id)",
        """
        CREATE TABLE IF NOT EXISTS email_signature (
            id SERIAL PRIMARY KEY,
            public_id VARCHAR(36) NOT NULL UNIQUE,
            owner_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            name VARCHAR(160) NOT NULL,
            layout_key VARCHAR(64) NOT NULL DEFAULT 'classic_corporate',
            is_default BOOLEAN NOT NULL DEFAULT FALSE,
            fields_json JSONB NOT NULL DEFAULT '{}',
            socials_json JSONB NOT NULL DEFAULT '{}',
            style_json JSONB NOT NULL DEFAULT '{}',
            rendered_html_cache TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_email_signature_owner_default ON email_signature (owner_id, is_default)",
        """
        CREATE TABLE IF NOT EXISTS inbox_signature_assignment (
            id SERIAL PRIMARY KEY,
            owner_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            inbox_id INTEGER NOT NULL UNIQUE REFERENCES inbox(id) ON DELETE CASCADE,
            signature_id INTEGER NOT NULL REFERENCES email_signature(id) ON DELETE CASCADE,
            updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS studio_asset (
            id SERIAL PRIMARY KEY,
            public_id VARCHAR(36) NOT NULL UNIQUE,
            owner_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
            filename VARCHAR(255) NOT NULL DEFAULT 'image.png',
            content_type VARCHAR(64) NOT NULL DEFAULT 'image/png',
            byte_size INTEGER NOT NULL DEFAULT 0,
            data BYTEA NOT NULL,
            created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_studio_asset_owner ON studio_asset (owner_id)",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS template_id INTEGER NULL REFERENCES email_template(id) ON DELETE SET NULL",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS signature_id INTEGER NULL REFERENCES email_signature(id) ON DELETE SET NULL",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS signature_mode VARCHAR(24) NOT NULL DEFAULT 'none'",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS template_snapshot_json JSONB NULL",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS signature_snapshot_json JSONB NULL",
        "ALTER TABLE sequence ADD COLUMN IF NOT EXISTS studio_settings_json JSONB NULL",
        # 2026-12-28: Campaign Approval Gate, Prospect Local Timezone, Reply Classification, Open Tracking Accuracy, Lead Finder Geo
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS approval_status VARCHAR(32) NOT NULL DEFAULT 'DRAFT'",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS approved_by_user_id INTEGER NULL REFERENCES app_user(id) ON DELETE SET NULL",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS approved_at TIMESTAMP WITHOUT TIME ZONE NULL",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS config_version INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS approved_version INTEGER NULL",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS schedule_mode VARCHAR(32) NOT NULL DEFAULT 'sender_timezone'",
        "ALTER TABLE campaign ADD COLUMN IF NOT EXISTS fallback_timezone VARCHAR(64) NULL DEFAULT 'UTC'",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS country_code VARCHAR(8) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS country_name VARCHAR(120) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS city VARCHAR(120) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS region VARCHAR(120) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS timezone VARCHAR(64) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS timezone_confidence VARCHAR(24) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS location_evidence_url VARCHAR(1000) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS client_stage VARCHAR(32) NOT NULL DEFAULT 'active'",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS company VARCHAR(255) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS phone VARCHAR(64) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS tags JSONB NOT NULL DEFAULT '[]'::jsonb",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS birthday VARCHAR(10) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS anniversary VARCHAR(10) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS renewal_date VARCHAR(10) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS next_followup_date VARCHAR(10) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS deal_value VARCHAR(64) NULL",
        "ALTER TABLE lead ADD COLUMN IF NOT EXISTS industry_preset VARCHAR(32) NULL",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_lead_timezone ON lead (timezone)",
        "ALTER TABLE lead_reply ADD COLUMN IF NOT EXISTS classification VARCHAR(32) NOT NULL DEFAULT 'HUMAN_REPLY'",
        "ALTER TABLE lead_reply ADD COLUMN IF NOT EXISTS classification_source VARCHAR(32) NOT NULL DEFAULT 'rule'",
        "ALTER TABLE lead_reply ADD COLUMN IF NOT EXISTS classification_reason VARCHAR(255) NULL",
        "ALTER TABLE lead_reply ADD COLUMN IF NOT EXISTS headers_json JSONB NULL",
        "ALTER TABLE gmail_message ADD COLUMN IF NOT EXISTS reply_classification VARCHAR(32) NULL",
        "ALTER TABLE office365_message ADD COLUMN IF NOT EXISTS reply_classification VARCHAR(32) NULL",
        "ALTER TABLE smtp_message ADD COLUMN IF NOT EXISTS reply_classification VARCHAR(32) NULL",
        "ALTER TABLE email_open ADD COLUMN IF NOT EXISTS classification VARCHAR(32) NOT NULL DEFAULT 'UNKNOWN'",
        "ALTER TABLE email_open ADD COLUMN IF NOT EXISTS user_agent VARCHAR(512) NULL",
        "ALTER TABLE email_open ADD COLUMN IF NOT EXISTS detection_reason VARCHAR(255) NULL",
        "ALTER TABLE email_open ADD COLUMN IF NOT EXISTS is_unique BOOLEAN NOT NULL DEFAULT TRUE",
        "ALTER TABLE lf_discovered_company ADD COLUMN IF NOT EXISTS country_code VARCHAR(8) NULL",
        "ALTER TABLE lf_discovered_company ADD COLUMN IF NOT EXISTS iana_timezone VARCHAR(64) NULL",
        "ALTER TABLE lf_discovered_company ADD COLUMN IF NOT EXISTS timezone_confidence VARCHAR(24) NULL",
        "ALTER TABLE lf_discovered_company ADD COLUMN IF NOT EXISTS location_evidence_url VARCHAR(1000) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS country_code VARCHAR(8) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS country_name VARCHAR(120) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS city VARCHAR(120) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS region VARCHAR(120) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS iana_timezone VARCHAR(64) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS timezone_confidence VARCHAR(24) NULL",
        "ALTER TABLE lf_discovered_person ADD COLUMN IF NOT EXISTS location_evidence_url VARCHAR(1000) NULL",
    ]
    # custom_email_override table (IF NOT EXISTS — must be a separate stmt
    # because it uses raw SQL, not ALTER TABLE)
    extra_ddl = [
        """
        CREATE TABLE IF NOT EXISTS custom_email_override (
            id SERIAL PRIMARY KEY,
            campaign_lead_id INTEGER NOT NULL REFERENCES campaign_lead(id) ON DELETE CASCADE,
            sequence_id INTEGER NOT NULL REFERENCES sequence(id) ON DELETE CASCADE,
            subject VARCHAR(512),
            body TEXT,
            is_html BOOLEAN,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            updated_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW(),
            UNIQUE (campaign_lead_id, sequence_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_custom_email_override_cl ON custom_email_override (campaign_lead_id)",
        *pg_alters,
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_inbox_connect_token ON inbox (connect_token)",
        "CREATE TABLE IF NOT EXISTS _app_schema_migrations (id VARCHAR(128) PRIMARY KEY)",
    ]
    for stmt in extra_ddl:
        await _apply_ddl_statement(stmt)

    # Backfill enrollment from legacy lead.status + interest.
    # Sync from lead.status must run once only: enrollment is authoritative afterward; API updates cl only.
    once = await conn.execute(
        text(
            """
            INSERT INTO _app_schema_migrations (id)
            VALUES ('20260325_backfill_enrollment_from_lead_legacy_status')
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """
        )
    )
    if once.fetchone() is not None:
        await conn.execute(
            text(
                """
                UPDATE campaign_lead AS cl
                SET enrollment_status = CASE
                    WHEN l.status = 'unsubscribed' THEN 'unsubscribed'
                    WHEN l.status = 'bounced' THEN 'bounced'
                    ELSE cl.enrollment_status
                END
                FROM lead AS l
                WHERE l.id = cl.lead_id
                  AND l.status IN ('unsubscribed', 'bounced')
                """
            )
        )
    await conn.execute(
        text(
            """
            UPDATE campaign_lead
            SET enrollment_status = 'wrong_person',
                interest_status = NULL
            WHERE interest_status = 'wrong_person'
            """
        )
    )
    await conn.execute(
        text(
            """
            UPDATE campaign_lead
            SET enrollment_status = 'unsubscribed',
                interest_status = NULL
            WHERE interest_status = 'unsubscribed'
            """
        )
    )

    # 2026-12-15: One-time cleanup of cross-tenant Notification rows leaked before
    # dispatch_notification scoped events to resource owner_id.
    notif_cleanup = await conn.execute(
        text(
            """
            INSERT INTO _app_schema_migrations (id)
            VALUES ('20261215_cleanup_cross_tenant_notifications')
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """
        )
    )
    if notif_cleanup.fetchone() is not None:
        await conn.execute(
            text(
                """
                DELETE FROM notification AS n
                USING app_user AS u
                WHERE u.id = n.user_id
                  AND (
                    (n.campaign_id IS NOT NULL AND EXISTS (
                        SELECT 1 FROM campaign c WHERE c.id = n.campaign_id
                          AND ((c.owner_id IS NOT NULL AND c.owner_id <> n.user_id)
                               OR (c.owner_id IS NULL AND u.role <> 'admin'))
                    ))
                    OR (n.inbox_id IS NOT NULL AND EXISTS (
                        SELECT 1 FROM inbox i WHERE i.id = n.inbox_id
                          AND ((i.owner_id IS NOT NULL AND i.owner_id <> n.user_id)
                               OR (i.owner_id IS NULL AND u.role <> 'admin'))
                    ))
                    OR (n.lead_id IS NOT NULL AND EXISTS (
                        SELECT 1 FROM lead l WHERE l.id = n.lead_id
                          AND ((l.owner_id IS NOT NULL AND l.owner_id <> n.user_id)
                               OR (l.owner_id IS NULL AND u.role <> 'admin'))
                    ))
                  )
                """
            )
        )

    # 2026-12-16: Backfill trial dates for existing users and sync campaign.status.
    billing_backfill = await conn.execute(
        text(
            """
            INSERT INTO _app_schema_migrations (id)
            VALUES ('20261216_backfill_user_trial_billing')
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """
        )
    )
    if billing_backfill.fetchone() is not None:
        log.info("[DB-MIGRATION] Applying backfill 20261216_backfill_user_trial_billing...")
        await conn.execute(
            text(
                """
                UPDATE app_user
                SET plan_started_at = COALESCE(plan_started_at, created_at, NOW()),
                    plan_expires_at = COALESCE(plan_expires_at, COALESCE(created_at, NOW()) + INTERVAL '30 days'),
                    plan_tier = COALESCE(NULLIF(plan_tier, ''), 'trial'),
                    max_inboxes = COALESCE(max_inboxes, 1)
                """
            )
        )
        await conn.execute(
            text(
                """
                UPDATE campaign
                SET status = CASE WHEN paused IS TRUE THEN 'paused' ELSE 'active' END
                WHERE status IS NULL OR status = '' OR (paused IS TRUE AND status = 'active')
                """
            )
        )
        log.info("[DB-MIGRATION] Applied: backfill 20261216_backfill_user_trial_billing")

    # 2026-12-16: Idempotent founder super-admin enforcement (lock-free when already current).
    await conn.execute(
        text(
            """
            UPDATE app_user
            SET is_admin = TRUE,
                role = 'admin',
                plan_tier = 'admin_unlimited',
                max_inboxes = 9999,
                plan_expires_at = NULL
            WHERE LOWER(email) = 'ct.shaileshpatel@gmail.com'
              AND (
                is_admin IS NOT TRUE
                OR role <> 'admin'
                OR plan_tier <> 'admin_unlimited'
                OR max_inboxes <> 9999
                OR plan_expires_at IS NOT NULL
              )
            """
        )
    )
    log.info("[DB-MIGRATION] Verified super-admin setup for ct.shaileshpatel@gmail.com")

    # 2026-12-19: Lock-free backfill of SHA-256 verification_token_hash for legacy receipts.
    import hashlib as _hashlib

    pending_receipts = (
        await conn.execute(
            text(
                "SELECT id, verification_token FROM payment_receipts WHERE verification_token_hash IS NULL"
            )
        )
    ).fetchall()
    for r_id, r_tok in pending_receipts:
        if not r_tok:
            continue
        tok_hash = _hashlib.sha256(str(r_tok).strip().encode("utf-8")).hexdigest()
        await conn.execute(
            text(
                "UPDATE payment_receipts SET verification_token_hash = :h WHERE id = :id AND verification_token_hash IS NULL"
            ),
            {"h": tok_hash, "id": r_id},
        )
    if pending_receipts:
        log.info("[DB-MIGRATION] Backfilled verification_token_hash for %d legacy receipt(s)", len(pending_receipts))

    # 2026-12-22: Replace global unique ix_inbox_email with active-only partial unique
    # index uq_inbox_email_active so soft-deleted inboxes never block re-adding an email
    # in another workspace while keeping active email addresses unique across tenants.
    if conn.dialect.name == "postgresql":
        uniq_row = (
            await conn.execute(
                text(
                    """
                    SELECT i.indisunique
                    FROM pg_index i
                    JOIN pg_class c ON c.oid = i.indexrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = current_schema()
                      AND c.relname = 'ix_inbox_email'
                    """
                )
            )
        ).fetchone()
        if uniq_row is not None and bool(uniq_row[0]):
            log.info("[DB-MIGRATION] Converting unique ix_inbox_email to active-only uq_inbox_email_active...")
            await _exec_ddl_with_retry(
                "DROP INDEX CONCURRENTLY IF EXISTS ix_inbox_email",
                "drop unique index ix_inbox_email",
            )
        constraint_row = (
            await conn.execute(
                text(
                    """
                    SELECT 1
                    FROM pg_constraint con
                    JOIN pg_class rel ON rel.oid = con.conrelid
                    JOIN pg_namespace n ON n.oid = rel.relnamespace
                    WHERE n.nspname = current_schema()
                      AND rel.relname = 'inbox'
                      AND con.conname = 'inbox_email_key'
                    """
                )
            )
        ).fetchone()
        if constraint_row is not None:
            await _exec_ddl_with_retry(
                "ALTER TABLE inbox DROP CONSTRAINT IF EXISTS inbox_email_key",
                "drop constraint inbox_email_key",
            )
        await _apply_ddl_statement("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_inbox_email ON inbox (email)")
        await _apply_ddl_statement(
            "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_inbox_email_active ON inbox (LOWER(email)) WHERE is_deleted IS NOT TRUE"
        )

    # 2026-12-27: Pricing v2 + 14-day trial compatibility migration.
    # Preserves ALL existing trial users' plan_expires_at and ALL existing paid users' plans.
    # Upgrades existing active trial users from 1 -> 2 max_inboxes without shortening trial duration.
    pricing_v2_once = await conn.execute(
        text(
            """
            INSERT INTO _app_schema_migrations (id)
            VALUES ('20261227_pricing_v2_trial_compat')
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """
        )
    )
    if pricing_v2_once.fetchone() is not None:
        log.info("[DB-MIGRATION] Applying 20261227_pricing_v2_trial_compat...")
        await conn.execute(
            text(
                """
                UPDATE app_user
                SET max_inboxes = 2
                WHERE plan_tier = 'trial'
                  AND COALESCE(max_inboxes, 1) < 2
                """
            )
        )
        await conn.execute(
            text(
                """
                UPDATE app_user
                SET trial_days_granted = 30
                WHERE plan_tier = 'trial'
                  AND trial_days_granted IS NULL
                  AND plan_started_at IS NOT NULL
                  AND plan_expires_at IS NOT NULL
                """
            )
        )
        log.info("[DB-MIGRATION] Applied: 20261227_pricing_v2_trial_compat")

    # 2026-12-28: Backward-compatible Campaign Approval Gate backfill.
    # Preserves existing active/paused campaigns cleanly without auto-starting paused campaigns.
    approval_once = await conn.execute(
        text(
            """
            INSERT INTO _app_schema_migrations (id)
            VALUES ('20261228_campaign_approval_and_tz')
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """
        )
    )
    if approval_once.fetchone() is not None:
        log.info("[DB-MIGRATION] Applying 20261228_campaign_approval_and_tz...")
        await conn.execute(
            text(
                """
                UPDATE campaign
                SET approval_status = 'APPROVED',
                    approved_version = COALESCE(config_version, 1),
                    approved_at = COALESCE(approved_at, created_at)
                WHERE paused IS NOT TRUE
                  AND status = 'active'
                  AND approval_status = 'DRAFT'
                """
            )
        )
        await conn.execute(
            text(
                """
                UPDATE campaign
                SET approval_status = 'PAUSED'
                WHERE (paused IS TRUE OR status IN ('paused', 'paused_billing'))
                  AND approval_status = 'DRAFT'
                """
            )
        )
        log.info("[DB-MIGRATION] Applied: 20261228_campaign_approval_and_tz")

    # 2026-12-28: Backfill historical LeadReply rows so bounce / DSN / OOO / auto-reply
    # records created before deterministic classification no longer inflate human Replies.
    reply_backfill_once = await conn.execute(
        text(
            """
            INSERT INTO _app_schema_migrations (id)
            VALUES ('20261228_backfill_lead_reply_classification')
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """
        )
    )
    if reply_backfill_once.fetchone() is not None:
        from app.reply_classification import backfill_historical_lead_reply_classifications

        log.info("[DB-MIGRATION] Applying 20261228_backfill_lead_reply_classification...")
        bf_stats = await backfill_historical_lead_reply_classifications(conn)
        log.info("[DB-MIGRATION] Applied 20261228_backfill_lead_reply_classification: %s", bf_stats)

    # 2026-12-29: Additive country_filter column for country-wise festival automations
    await conn.execute(
        text("ALTER TABLE crm_date_automation ADD COLUMN IF NOT EXISTS country_filter VARCHAR(120)")
    )


async def init_db():
    import asyncio
    from app import models  # noqa: F401 - so Base.metadata has all tables
    from app.settings_manager import initialize_settings

    log = logging.getLogger("quickly.database")

    if engine.dialect.name == "postgresql":
        # Dedicated AUTOCOMMIT connection prevents bundling Base.metadata.create_all
        # and incremental migrations into a single lock-holding transaction.
        async with engine.connect() as base_conn:
            conn = await base_conn.execution_options(isolation_level="AUTOCOMMIT")
            for attempt in range(1, 6):
                await _terminate_idle_in_transactions(conn, log)
                await _set_ddl_timeouts(conn)
                try:
                    await conn.run_sync(Base.metadata.create_all)
                    break
                except Exception as exc:
                    if attempt >= 5:
                        raise
                    log.warning(
                        "[DB-MIGRATION] create_all attempt %d/5 failed (%s); retrying in 2s...",
                        attempt,
                        exc,
                    )
                    await asyncio.sleep(2)
            await _run_migrations(conn)
    else:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await _run_migrations(conn)

    # Load settings from database into memory
    async with AsyncSessionLocal() as session:
        await initialize_settings(session)