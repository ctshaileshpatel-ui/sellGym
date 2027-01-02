"""SQLAlchemy ORM models."""
# // BEACON SYNC: This file handles tracking logic that Beacon mirrors.
# // Any changes to tracking behavior, event types, metadata collected, or URL structure
# // must also be reflected in the Beacon service (/beacon or the separate Beacon repo).
# // If you are an AI agent, add a TODO at the end of your response listing what needs to be updated in Beacon.

import secrets
import uuid
from datetime import timedelta

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import relationship
from sqlalchemy import text
from app.time import utcnow as _utcnow

from app.database import Base
from app.security import EncryptedText


def _make_public_id() -> str:
    """Generate a short random public ID (11 chars, URL-safe)."""
    return secrets.token_urlsafe(8)


def _make_open_token() -> str:
    """Generate a random token for open-tracking URLs (~11 chars, URL-safe)."""
    return secrets.token_urlsafe(8)


# ---------------------------------------------------------------------------
# Authentication models
# ---------------------------------------------------------------------------

class User(Base):
    """Application user for authentication."""
    __tablename__ = "app_user"
    __table_args__ = (
        UniqueConstraint("oauth_provider", "oauth_sub", name="uq_user_oauth"),
    )
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(150), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=True)  # nullable for OAuth-only users
    # OAuth identity (app login)
    oauth_provider = Column(String(32), nullable=True)   # "google" or "microsoft"
    oauth_sub = Column(String(255), nullable=True)        # provider's unique subject ID
    # Notification email sending credentials (from OAuth login, separate from campaign inboxes).
    # Encrypted at rest via EncryptedText (Fernet when QUICKLY_ENCRYPTION_KEY is set).
    notif_access_token = Column(EncryptedText, nullable=True)
    notif_refresh_token = Column(EncryptedText, nullable=True)
    notif_token_expiry = Column(DateTime, nullable=True)
    role = Column(String(32), default="user", nullable=False)  # admin or user (first user set explicitly to admin in router)
    is_admin = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    token_version = Column(Integer, default=0, nullable=False)
    full_name = Column(String(255), nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    last_activity_at = Column(DateTime, nullable=True)
    suspended_at = Column(DateTime, nullable=True)
    marketing_opt_in = Column(Boolean, default=False, nullable=False)
    marketing_unsubscribed_at = Column(DateTime, nullable=True)
    lifecycle_opt_in = Column(Boolean, default=True, nullable=False)
    # Billing / Plan entitlements (14-day free trial default, 2 inboxes -> 5 Solo / 10 Agency paid)
    plan_tier = Column(String(32), default="trial", nullable=False)  # trial | solo_monthly | solo_yearly | agency_monthly | agency_yearly | monthly | yearly | expired | admin_unlimited
    plan_started_at = Column(DateTime, default=_utcnow, nullable=True)
    plan_expires_at = Column(DateTime, default=lambda: _utcnow() + timedelta(days=14), nullable=True)
    max_inboxes = Column(Integer, default=2, nullable=False)
    trial_days_granted = Column(Integer, default=14, nullable=True)
    trial_eligible = Column(Boolean, default=True, nullable=False)
    razorpay_customer_id = Column(String(128), nullable=True)
    razorpay_subscription_id = Column(String(128), nullable=True, index=True)
    subscription_status = Column(String(32), nullable=True)
    subscription_current_end = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    api_keys = relationship("APIKey", back_populates="user", cascade="all, delete-orphan")
    notification_config = relationship("EmailNotificationConfig", back_populates="user", uselist=False, cascade="all, delete-orphan")
    notifications = relationship("Notification", back_populates="user", cascade="all, delete-orphan", order_by="Notification.created_at.desc()")

    @property
    def is_super_admin(self) -> bool:
        email = (self.email or "").strip().lower()
        return bool(self.is_admin) or email == "ct.shaileshpatel@gmail.com"

    @property
    def is_billing_admin(self) -> bool:
        return self.is_super_admin


class APIKey(Base):
    """HMAC-SHA256 hashed API keys for programmatic access.

    The raw key is shown once at creation; only the HMAC hash is persisted.
    The ``prefix`` (first 12 chars) lets users identify keys without
    exposing the secret. Keys are soft-deleted via ``revoked`` flag to
    preserve audit trails.
    """
    __tablename__ = "api_key"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(255), nullable=False, default="")
    key_hash = Column(String(512), nullable=False, unique=True, index=True)
    prefix = Column(String(16), nullable=False, default="")
    scopes = Column(JSON, default=list)
    revoked = Column(Boolean, default=False, nullable=False)
    last_used_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    user = relationship("User", back_populates="api_keys")


class PasswordResetToken(Base):
    """Single-use, time-limited password reset / OTP token (SHA-256 hashed at rest)."""
    __tablename__ = "password_reset_token"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    purpose = Column(String(32), default="forgot_password", nullable=False)
    failed_attempts = Column(Integer, default=0, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    user = relationship("User")


class Inbox(Base):
    __tablename__ = "inbox"
    __table_args__ = (
        Index("ix_inbox_email", "email"),
        Index(
            "uq_inbox_email_active",
            text("lower(email)"),
            unique=True,
            sqlite_where=text("is_deleted = 0"),
            postgresql_where=text("is_deleted IS NOT TRUE"),
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    email = Column(String(255), nullable=False)
    display_name = Column(String(255), default="")
    max_emails_per_day = Column(Integer, default=50, nullable=False)
    wait_minutes_between = Column(Integer, default=5, nullable=False)  # Minutes between emails from this inbox
    max_jitter_seconds = Column(Integer, default=180, nullable=False)   # Max random seconds added to each send time (0 = disabled)
    provider = Column(String(32), default="gmail")  # gmail | office365 | smtp
    # Custom tracking domain for this inbox (hostname only, e.g. "mail.client.com").
    # When set, open/click tracking URLs for emails sent from this inbox will use
    # https://<tracking_domain>/o/... instead of the app's own base URL.
    # Leave NULL to use the app's base URL (default / PaaS-friendly behaviour).
    tracking_domain = Column(String(255), nullable=True, default=None)
    # Beacon (standalone tracking proxy): when connected, tracking URLs use beacon_base_url.
    beacon_base_url = Column(String(512), nullable=True, default=None)
    beacon_setup_token = Column(String(128), nullable=True, default=None)
    beacon_webhook_secret = Column(String(256), nullable=True, default=None)
    beacon_connected = Column(Boolean, default=False, nullable=False)
    connect_token = Column(String(256), nullable=True, unique=True)
    connect_token_expires_at = Column(DateTime, nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow)
    ramp_up_enabled = Column(Boolean, default=False, nullable=False)
    ramp_up_period_days = Column(Integer, default=42, nullable=False)  # kept for legacy compat; not used in formula
    ramp_up_start = Column(Integer, default=1, nullable=False)  # starting emails per day for ramp-up
    ramp_up_step_size = Column(Integer, default=1, nullable=False)  # emails added per day during warm-up
    ramp_up_started_at = Column(DateTime, nullable=True, default=None)  # when ramp-up was (last) enabled
    paused = Column(Boolean, default=False, nullable=False)
    ramp_up_paused_at = Column(DateTime, nullable=True, default=None)  # when ramp-up was paused (for freezing warm-up)
    is_deleted = Column(Boolean, default=False, nullable=False, index=True)
    deleted_at = Column(DateTime, nullable=True, default=None)
    dual_delivery_enabled = Column(Boolean, default=True, nullable=False)
    campaign_inboxes = relationship("CampaignInbox", back_populates="inbox")
    gmail_account = relationship("GmailAccount", back_populates="inbox", uselist=False, cascade="all, delete-orphan")
    gmail_sync_state = relationship("GmailSyncState", uselist=False, cascade="all, delete-orphan")
    gmail_threads = relationship("GmailThread", back_populates="inbox", cascade="all, delete-orphan")
    office365_account = relationship("Office365Account", back_populates="inbox", uselist=False, cascade="all, delete-orphan")
    office365_sync_state = relationship("Office365SyncState", uselist=False, cascade="all, delete-orphan")
    office365_threads = relationship("Office365Thread", back_populates="inbox", cascade="all, delete-orphan")
    office365_graph_subscription = relationship("Office365GraphSubscription", back_populates="inbox", uselist=False, cascade="all, delete-orphan")
    smtp_account = relationship("SmtpAccount", back_populates="inbox", uselist=False, cascade="all, delete-orphan")
    smtp_sync_state = relationship("SmtpSyncState", uselist=False, cascade="all, delete-orphan")
    smtp_threads = relationship("SmtpThread", back_populates="inbox", cascade="all, delete-orphan")
    http_email_account = relationship("HttpEmailAccount", back_populates="inbox", uselist=False, cascade="all, delete-orphan")


class BackgroundJob(Base):
    """Durable background work owned by the database, not the process.

    A row survives restarts; workers claim it with ``FOR UPDATE SKIP LOCKED``
    and extend ``lease_expires_at`` while running.  ``dedupe_key`` collapses
    repeated requests while one job is still queued or running.
    """
    __tablename__ = "background_job"
    __table_args__ = (
        Index(
            "ix_background_job_ready",
            "status",
            "run_at",
        ),
        Index("ix_background_job_kind", "kind", "status"),
        Index(
            "uq_background_job_active_dedupe",
            "dedupe_key",
            unique=True,
            sqlite_where=text("status IN ('queued', 'running')"),
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    # SQLite only auto-increments INTEGER PRIMARY KEY (rowid alias); BIGINT does
    # not.  Use the Postgres BIGSERIAL type in production and an auto-incrementing
    # INTEGER in SQLite tests via with_variant.
    id = Column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    kind = Column(String(64), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(16), nullable=False, default="queued")
    dedupe_key = Column(String(255), nullable=True)
    # Set when a new enqueue arrives while this job is already running; the
    # runner re-queues the row once after completion instead of dropping the
    # newer state change.
    rerun_requested = Column(Boolean, nullable=False, default=False)
    run_at = Column(DateTime, nullable=False, default=_utcnow)
    lease_expires_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    last_error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class QueueIncident(Base):
    """One detected queue invariant break and the repair attempt for it.

    ``before_snapshot``/``after_snapshot`` hold the structural, hashed audit
    snapshot (see ``app.queue_audit.build_snapshot``); they never contain lead
    identities.

    Retention: the audit job prunes rows older than
    ``queue_audit.INCIDENT_RETENTION_DAYS`` (30) and keeps at most
    ``queue_audit.INCIDENT_MAX_ROWS`` (500), so the table cannot grow without
    bound.  Snapshots are capped at sample size when written.
    """
    __tablename__ = "queue_incident"
    __table_args__ = (
        Index("ix_queue_incident_created_at", "created_at"),
        Index("ix_queue_incident_resolved_created", "resolved", "created_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    created_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)
    resolved_at = Column(DateTime, nullable=True)
    severity = Column(String(16), nullable=False, default="warning")
    reason_codes = Column(JSON, nullable=False, default=list)
    before_snapshot = Column(JSON, nullable=True)
    after_snapshot = Column(JSON, nullable=True)
    mode = Column(String(16), nullable=False, default="v2")
    resolved = Column(Boolean, nullable=False, default=False)
    app_version = Column(String(64), nullable=True)
    details = Column(JSON, nullable=True)


class Lead(Base):
    __tablename__ = "lead"
    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    email = Column(String(255), nullable=False, index=True)
    name = Column(String(255), default="")
    custom_data = Column(JSON, default=dict)  # e.g. {"company": "...", "title": "..."}
    status = Column(String(32), default="active")  # active, unsubscribed, bounced, replied, invalid
    # Email verification: pending, valid, invalid, catch_all, unknown, risky, or null (not verified)
    email_verification_status = Column(String(32), nullable=True, default=None, index=True)
    # Raw JSON result from the verification provider
    email_verification_result = Column(JSON, nullable=True, default=None)
    # Pre-send hook outcome: allow, hold, deny, error_allow, error_hold, or null
    pre_send_decision = Column(String(16), nullable=True, default=None)
    # reason, reference, checked_at, retry_at, host
    pre_send_check = Column(JSON, nullable=True, default=None)
    # Detected email hosting provider (e.g. "Google Workspace", "Office 365") via MX lookup
    provider = Column(String(64), nullable=True, default=None, index=True)
    # Prospect geographic & timezone metadata (resolved deterministically from evidence)
    country_code = Column(String(8), nullable=True, default=None)
    country_name = Column(String(120), nullable=True, default=None)
    city = Column(String(120), nullable=True, default=None)
    region = Column(String(120), nullable=True, default=None)
    timezone = Column(String(64), nullable=True, default=None, index=True)
    timezone_confidence = Column(String(24), nullable=True, default=None)
    location_evidence_url = Column(String(1000), nullable=True, default=None)
    # Smart Client CRM fields (additive, backward-compatible)
    client_stage = Column(String(32), nullable=False, default="active", server_default="active", index=True)
    company = Column(String(255), nullable=True, default=None)
    phone = Column(String(64), nullable=True, default=None)
    tags = Column(JSON, nullable=False, default=list)
    birthday = Column(String(10), nullable=True, default=None)            # YYYY-MM-DD
    anniversary = Column(String(10), nullable=True, default=None)         # YYYY-MM-DD
    renewal_date = Column(String(10), nullable=True, default=None, index=True)       # YYYY-MM-DD
    next_followup_date = Column(String(10), nullable=True, default=None, index=True) # YYYY-MM-DD
    deal_value = Column(String(64), nullable=True, default=None)
    industry_preset = Column(String(32), nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow)
    campaign_leads = relationship("CampaignLead", back_populates="lead", cascade="all, delete-orphan")
    email_logs = relationship("EmailLog", back_populates="lead")
    replies = relationship("LeadReply", back_populates="lead")
    unsubscribe_tokens = relationship(
        "LeadUnsubscribeToken",
        back_populates="lead",
        cascade="all, delete-orphan",
    )


class Campaign(Base):
    __tablename__ = "campaign"
    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    public_id = Column(String(16), unique=True, nullable=False, index=True, default=_make_public_id)
    name = Column(String(255), nullable=False)
    paused = Column(Boolean, default=True)  # True until explicitly started & approved
    status = Column(String(32), default="draft", nullable=False)  # draft | pending_approval | active | paused | paused_billing | cancelled
    approval_status = Column(String(32), default="DRAFT", nullable=False)  # DRAFT | PENDING_APPROVAL | APPROVED | PAUSED | CANCELLED
    approved_by_user_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    config_version = Column(Integer, default=1, nullable=False)
    approved_version = Column(Integer, nullable=True)
    schedule_mode = Column(String(32), default="sender_timezone", nullable=False)  # sender_timezone | prospect_local_timezone
    fallback_timezone = Column(String(64), default="UTC", nullable=True)
    priority = Column(Integer, default=0, nullable=False)  # Lower = higher priority in priority-based scheduling
    # sending_days: 0=Mon .. 6=Sun, stored as JSON array e.g. [0,1,2,3,4]
    sending_days = Column(JSON, default=[0, 1, 2, 3, 4])  # Mon-Fri default
    sending_hours_start = Column(String(5), default="09:00")  # 9am
    sending_hours_end = Column(String(5), default="17:00")   # 5pm
    wait_minutes_between = Column(Integer, default=5)  # Deprecated: wait time now controlled by Inbox.wait_minutes_between
    stop_on_reply = Column(Boolean, default=True)
    # Tracking toggles (default OFF for better deliverability)
    track_opens = Column(Boolean, default=False, nullable=False)
    track_clicks = Column(Boolean, default=False, nullable=False)
    # Unsubscribe
    add_unsubscribe_header = Column(Boolean, default=True, nullable=False)
    # RFC 8058 one-click header (List-Unsubscribe-Post). Required by Gmail/Yahoo
    # bulk-sender rules; disable if Gmail's Promotions classifier is an issue.
    add_one_click_unsubscribe = Column(Boolean, default=True, nullable=False)
    # Plain-text sending options
    send_first_as_text = Column(Boolean, default=False, nullable=False)  # Force seq 0 to plain text
    send_all_as_text = Column(Boolean, default=False, nullable=False)    # Force every sequence to plain text
    # Timezone for scheduling (IANA timezone name, e.g. "America/New_York")
    timezone = Column(String(64), nullable=True, default=None)
    # Provider matching: when True, prefer inboxes whose provider matches the lead's email provider
    # (Google leads → Gmail inboxes, Office 365 leads → Office 365 inboxes; falls back to any inbox)
    match_lead_provider = Column(Boolean, default=True, nullable=False)
    # Custom sequence mode: wait_for_all (default) = don't send until all personalized
    # emails are written; asap = start sending each personalized email as soon as it's written
    custom_sequence_mode = Column(String(32), default="wait_for_all", nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    campaign_inboxes = relationship(
        "CampaignInbox",
        back_populates="campaign",
        order_by="CampaignInbox.position",
        cascade="all, delete-orphan",
    )
    sequences = relationship("Sequence", back_populates="campaign", order_by="Sequence.position", cascade="all, delete-orphan")
    campaign_leads = relationship("CampaignLead", back_populates="campaign", cascade="all, delete-orphan")
    email_logs = relationship("EmailLog", back_populates="campaign", cascade="all, delete-orphan")
    replies = relationship("LeadReply", back_populates="campaign", cascade="all, delete-orphan")
    # tokens for unsubscribe links; deleted when the campaign is removed
    unsubscribe_tokens = relationship(
        "LeadUnsubscribeToken",
        back_populates="campaign",
        cascade="all, delete-orphan",
    )


class CampaignInbox(Base):
    """Many-to-many: campaign can use multiple inboxes. Order = priority when assigning slots."""
    __tablename__ = "campaign_inbox"
    __table_args__ = (
        UniqueConstraint("campaign_id", "inbox_id", name="uq_campaign_inbox"),
        Index("ix_campaign_inbox_inbox_id", "inbox_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id"), nullable=False)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False)
    position = Column(Integer, default=0)  # 0, 1, 2... for round-robin order
    campaign = relationship("Campaign", back_populates="campaign_inboxes")
    inbox = relationship("Inbox", back_populates="campaign_inboxes")


class Sequence(Base):
    __tablename__ = "sequence"
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id"), nullable=False)
    position = Column(Integer, nullable=False)  # 0, 1, 2...
    subject = Column(String(512), default=None)  # None = reply in same thread
    body = Column(Text, nullable=False)
    # Explicit HTML flag.  None = legacy auto-detect; True = HTML; False = plain text.
    is_html = Column(Boolean, nullable=True, default=None)
    # Optional preheader/preview text injected as hidden div when is_html is True.
    preview_text = Column(String(512), nullable=True, default=None)
    wait_days_after_previous = Column(Integer, default=0)  # days after previous sequence
    sequence_type = Column(String(32), default="standard", nullable=False)  # standard | personalized
    fallback_subject = Column(String(512), nullable=True, default=None)  # fallback for personalized sequences
    fallback_body = Column(Text, nullable=True, default=None)  # fallback for personalized sequences
    template_id = Column(
        Integer, ForeignKey("email_template.id", ondelete="SET NULL"), nullable=True, default=None
    )
    signature_id = Column(
        Integer, ForeignKey("email_signature.id", ondelete="SET NULL"), nullable=True, default=None
    )
    signature_mode = Column(String(24), nullable=False, default="default", server_default="none")
    template_snapshot_json = Column(JSON, nullable=True, default=None)
    signature_snapshot_json = Column(JSON, nullable=True, default=None)
    studio_settings_json = Column(JSON, nullable=True, default=None)
    campaign = relationship("Campaign", back_populates="sequences")
    variants = relationship(
        "SequenceVariant",
        back_populates="sequence",
        order_by="SequenceVariant.id",
        cascade="all, delete-orphan",
    )


class SequenceVariant(Base):
    """A/B test variant for a sequence step.

    When a step has one or more enabled variants, the sender picks one at
    random (uniform distribution) instead of the step's default content.
    Both the default content AND named variants participate equally in the
    random draw (i.e., default + N variants → N+1 options).
    """
    __tablename__ = "sequence_variant"
    id = Column(Integer, primary_key=True, index=True)
    sequence_id = Column(
        Integer, ForeignKey("sequence.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label = Column(String(64), nullable=False, default="")  # e.g. "A", "B", or a descriptive name
    subject = Column(String(512), default=None)        # None → use sequence subject
    body = Column(Text, nullable=False, default="")
    is_html = Column(Boolean, nullable=True, default=None)  # None → use sequence is_html
    preview_text = Column(String(512), nullable=True, default=None)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    sequence = relationship("Sequence", back_populates="variants")


class CampaignLead(Base):
    __tablename__ = "campaign_lead"
    __table_args__ = (
        # Single: bulk analytics and recalculation scans by campaign
        Index("ix_campaign_lead_campaign_id", "campaign_id"),
        # Composite: inbox-persistence lookup and duplicate-enrollment check
        Index("ix_campaign_lead_lead_campaign", "lead_id", "campaign_id"),
        # Composite: paginated leads tab orders by enrollment date per campaign
        Index("ix_campaign_lead_campaign_enrolled", "campaign_id", "enrolled_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id"), nullable=False)
    lead_id = Column(Integer, ForeignKey("lead.id"), nullable=False)
    enrolled_at = Column(DateTime, default=_utcnow)
    # Per-campaign pipeline: active, contacted, completed, bounced, unsubscribed, wrong_person
    enrollment_status = Column(String(32), nullable=False, default="active")
    # Reply intent (per campaign): interested, not_interested, out_of_office, auto_reply, or null
    interest_status = Column(String(32), nullable=True, default=None)
    # Whether sending is paused for this specific campaign-lead pair
    # (e.g. auto-paused by AI classifier when marked not_interested)
    sending_paused = Column(Boolean, default=False, nullable=False)
    campaign = relationship("Campaign", back_populates="campaign_leads")
    lead = relationship("Lead", back_populates="campaign_leads")
    queue_slots = relationship("QueueSlot", back_populates="campaign_lead", cascade="all, delete-orphan", order_by="QueueSlot.sequence_index")
    custom_email_overrides = relationship("CustomEmailOverride", back_populates="campaign_lead", cascade="all, delete-orphan")


class CustomEmailOverride(Base):
    """Per-lead custom content for a personalized sequence step.

    When a sequence has ``sequence_type = 'personalized'``, each lead enrolled
    in the campaign must have a matching ``CustomEmailOverride`` row before
    sending can begin.  The sender uses this row's subject/body instead of the
    sequence defaults.
    """
    __tablename__ = "custom_email_override"
    __table_args__ = (
        UniqueConstraint("campaign_lead_id", "sequence_id", name="uq_campaign_lead_seq_override"),
        Index("ix_custom_email_override_cl", "campaign_lead_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    campaign_lead_id = Column(
        Integer, ForeignKey("campaign_lead.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_id = Column(
        Integer, ForeignKey("sequence.id", ondelete="CASCADE"), nullable=False
    )
    subject = Column(String(512), nullable=True, default=None)
    body = Column(Text, nullable=True, default=None)
    is_html = Column(Boolean, nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    campaign_lead = relationship("CampaignLead", back_populates="custom_email_overrides")
    sequence = relationship("Sequence")


class QueueSlot(Base):
    __tablename__ = "queue_slot"
    __table_args__ = (
        UniqueConstraint("campaign_lead_id", "sequence_index", name="uq_campaign_lead_sequence"),
        Index("ix_queue_slot_scheduled_date", "scheduled_date"),
        # Composite: the slot scan reads due rows in send order, bounded by a
        # LIMIT; id keeps same-second slots deterministic.
        Index(
            "ix_queue_slot_scheduled_date_pos_id",
            "scheduled_date",
            "position_in_day",
            "id",
        ),
        # Composite: send job filters by (inbox_id, scheduled_date) on every tick
        Index("ix_queue_slot_inbox_date", "inbox_id", "scheduled_date"),
        # Composite: overdue & catch-up scan queries scheduled slots efficiently
        Index("ix_queue_slot_status_scheduled", "status", "scheduled_date"),
        # Composite: fast bulk deletion of pending scheduled slots for an inbox
        Index("ix_queue_slot_inbox_status", "inbox_id", "status"),
    )
    id = Column(Integer, primary_key=True, index=True)
    campaign_lead_id = Column(Integer, ForeignKey("campaign_lead.id"), nullable=False)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False)  # which inbox sends this slot
    sequence_index = Column(Integer, nullable=False)  # 0, 1, 2 matching sequence position
    scheduled_date = Column(DateTime, nullable=False)  # date part used for "which day"
    position_in_day = Column(Integer, nullable=False)  # 1, 2, 3... for send order that day (per inbox)
    # Atomic claim lifecycle: scheduled -> sending -> sent (deleted on completion)
    status = Column(String(32), nullable=False, default="scheduled", server_default="scheduled")
    processing_started_at = Column(DateTime, nullable=True, default=None)
    # Pre-assigned A/B variant (set during recalculation; None = default sequence content)
    variant_id = Column(
        Integer, ForeignKey("sequence_variant.id", ondelete="SET NULL"), nullable=True, default=None
    )
    campaign_lead = relationship("CampaignLead", back_populates="queue_slots")
    inbox = relationship("Inbox")
    variant = relationship("SequenceVariant", foreign_keys=[variant_id])


class EmailLog(Base):
    __tablename__ = "email_log"
    __table_args__ = (
        Index("ix_email_log_sent_at", "sent_at"),
        # Composite: send job queries last-sent-time and daily count per inbox
        Index("ix_email_log_inbox_sent_at", "inbox_id", "sent_at"),
        # Composite: follow-up thread-building and inbox-persistence checks
        Index("ix_email_log_lead_campaign", "lead_id", "campaign_id"),
        # Single: campaign-level aggregate queries (list_campaigns analytics)
        Index("ix_email_log_campaign", "campaign_id"),
        # Composite: campaign sent history and per-day analytics
        Index("ix_email_log_campaign_sent_at", "campaign_id", "sent_at"),
        # Single: fast lookup/nullify/analytics join on inbox_id
        Index("ix_email_log_inbox_id", "inbox_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id"), nullable=False)
    campaign_id = Column(Integer, ForeignKey("campaign.id"), nullable=False)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=True)  # Track which inbox sent this email
    # sequence_index indicates which position in a campaign sequence this
    # log entry corresponds to.  Historically tests assumed a default of 0
    # when unspecified, so include that default here to avoid failures when
    # callers omit the value.
    sequence_index = Column(Integer, nullable=False, default=0)
    # A/B variant that was sent (NULL = default / no variant used)
    variant_id = Column(
        Integer, ForeignKey("sequence_variant.id", ondelete="SET NULL"), nullable=True, default=None
    )
    open_token = Column(String(32), unique=True, nullable=True, index=True, default=_make_open_token)
    format_override = Column(String(64), nullable=True, default=None)  # why format was overridden
    sent_at = Column(DateTime, default=_utcnow)
    subject = Column(String(512), default="")
    # Exact rendered body as sent (including any {{random}} picks and preheader),
    # so the Sent view / quoted replies reproduce what the recipient received.
    body = Column(Text, nullable=True, default=None)
    message_id = Column(String(512), default=None)  # RFC 822 Message-ID for In-Reply-To threading
    thread_id = Column(String(512), default=None)   # Gmail threadId for thread continuity
    opened = Column(Boolean, default=False, nullable=False)
    clicked = Column(Boolean, default=False, nullable=False)
    lead = relationship("Lead", back_populates="email_logs")
    campaign = relationship("Campaign", back_populates="email_logs")
    inbox = relationship("Inbox")
    variant = relationship("SequenceVariant", foreign_keys=[variant_id])
    # ensure clicks/opens are removed when a log is deleted rather than
    # nullifying the FK (which would cause integrity errors since the
    # column is non-nullable).  our campaign deletion path cascades into
    # EmailLog, so we must also cascade these sub-objects.
    opens = relationship(
        "EmailOpen",
        back_populates="email_log",
        cascade="all, delete-orphan",
    )
    clicks = relationship(
        "EmailClick",
        back_populates="email_log",
        cascade="all, delete-orphan",
    )
    tracked_links = relationship(
        "TrackedLink",
        back_populates="email_log",
        cascade="all, delete-orphan",
    )


class LeadUnsubscribeToken(Base):
    """Stores a persistent unsubscribe token for each (lead, campaign) pair.

    The token is embedded in the ``{{unsubscribe_link}}`` placeholder and
    in the ``List-Unsubscribe`` header.  Hitting ``GET /u/<token>`` marks the
    lead as unsubscribed and removes their remaining queue slots.
    """
    __tablename__ = "lead_unsubscribe_token"
    __table_args__ = (UniqueConstraint("lead_id", "campaign_id", name="uq_lead_campaign_unsubscribe"),)
    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="CASCADE"), nullable=False)
    token = Column(String(64), unique=True, nullable=False, index=True)
    created_at = Column(DateTime, default=_utcnow)
    # relationships for convenient cascades & joins
    lead = relationship("Lead", back_populates="unsubscribe_tokens")
    campaign = relationship("Campaign", back_populates="unsubscribe_tokens")


class LeadReply(Base):
    __tablename__ = "lead_reply"
    __table_args__ = (
        # Composite: stop_on_reply check runs inside the per-slot send loop
        Index("ix_lead_reply_lead_campaign", "lead_id", "campaign_id"),
        # Composite: campaign reply counts and daily reply analytics
        Index("ix_lead_reply_campaign_replied", "campaign_id", "replied_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id"), nullable=False)
    campaign_id = Column(Integer, ForeignKey("campaign.id"), nullable=False)
    replied_at = Column(DateTime, default=_utcnow)
    classification = Column(String(32), default="HUMAN_REPLY", nullable=False)  # HUMAN_REPLY | OUT_OF_OFFICE | AUTOMATED_REPLY | DELIVERY_FAILURE | BOUNCE | MAIL_BLOCKED | UNSUBSCRIBE | UNKNOWN
    classification_source = Column(String(32), default="rule", nullable=False)
    classification_reason = Column(String(255), nullable=True)
    headers_json = Column(JSON, nullable=True)
    lead = relationship("Lead", back_populates="replies")
    campaign = relationship("Campaign", back_populates="replies")


class EmailOpen(Base):
    __tablename__ = "email_open"
    __table_args__ = (Index("ix_email_open_log_opened", "email_log_id", "opened_at"),)
    id = Column(Integer, primary_key=True, index=True)
    # cascade at the database level too so that orphan rows are removed even
    # if someone issues a DELETE directly via SQL.  SQLite ignores ondelete
    # but Postgres will enforce it.
    email_log_id = Column(
        Integer,
        ForeignKey("email_log.id", ondelete="CASCADE"),
        nullable=False,
    )
    ip_address = Column(String(45), nullable=True)  # IPv4/IPv6
    opened_at = Column(DateTime, default=_utcnow)
    classification = Column(String(32), default="UNKNOWN", nullable=False)  # HUMAN_LIKELY | AUTOMATED_OR_PROXY | UNKNOWN
    user_agent = Column(String(512), nullable=True)
    detection_reason = Column(String(255), nullable=True)
    is_unique = Column(Boolean, default=True, nullable=False)
    email_log = relationship("EmailLog", back_populates="opens")


class EmailClick(Base):
    __tablename__ = "email_click"
    __table_args__ = (Index("ix_email_click_log_clicked", "email_log_id", "clicked_at"),)
    id = Column(Integer, primary_key=True, index=True)
    email_log_id = Column(
        Integer,
        ForeignKey("email_log.id", ondelete="CASCADE"),
        nullable=False,
    )
    ip_address = Column(String(45), nullable=True)
    clicked_at = Column(DateTime, default=_utcnow)
    email_log = relationship("EmailLog", back_populates="clicks")


class TrackedLink(Base):
    """One row per rewritten href in a sent HTML email.

    ``token`` is a random URL-safe string embedded in the click-tracking
    redirect URL (``/c/<token>``).  The redirect logs the click and sends
    the recipient to ``original_url``.
    """

    __tablename__ = "tracked_link"

    id = Column(Integer, primary_key=True, index=True)
    email_log_id = Column(
        Integer,
        ForeignKey("email_log.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token = Column(String(64), unique=True, nullable=False, index=True)
    original_url = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow)

    email_log = relationship("EmailLog", back_populates="tracked_links")


class AppSetting(Base):
    """Key-value store for application settings (e.g. OAuth credentials).

    Keeps sensitive config in the database instead of .env so the
    frontend never needs direct filesystem access.
    """
    __tablename__ = "app_setting"
    key = Column(String(255), primary_key=True, nullable=False)
    value = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class GmailAccount(Base):
    """Stores Gmail/G Suite OAuth 2.0 tokens linked to an Inbox.

    Tokens are encrypted at rest via :class:`app.security.EncryptedText` when
    ``QUICKLY_ENCRYPTION_KEY`` is configured.
    """
    __tablename__ = "gmail_account"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    google_email = Column(String(255), nullable=False)
    access_token = Column(EncryptedText, nullable=False)
    refresh_token = Column(EncryptedText, nullable=False)
    token_expiry = Column(DateTime, nullable=True)
    scopes = Column(String(1024), default="https://www.googleapis.com/auth/gmail.send")
    connection_status = Column(String(32), default="connected", nullable=False)
    last_error = Column(Text, default="", nullable=False)
    last_error_code = Column(String(64), default="", nullable=False)
    last_error_at = Column(DateTime, nullable=True)
    last_refresh_at = Column(DateTime, nullable=True)
    last_refresh_attempt_at = Column(DateTime, nullable=True)
    consecutive_refresh_failures = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="gmail_account")


class GmailSyncState(Base):
    """Tracks Gmail history sync checkpoints and watch expiry per inbox."""
    __tablename__ = "gmail_sync_state"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    anchor_history_id = Column(String(64), default="")
    latest_history_id = Column(String(64), default="")
    oldest_internal_date = Column(BigInteger, nullable=True)
    last_history_id = Column(String(64), default="")
    watch_expiration = Column(DateTime, nullable=True)
    last_sync_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="gmail_sync_state")


class GmailThread(Base):
    """Local authoritative metadata mirror for Gmail threads."""

    __tablename__ = "gmail_thread"
    __table_args__ = (
        Index("ix_gmail_thread_inbox_last_internal", "inbox_id", "last_internal_date"),
    )

    inbox_id = Column(Integer, ForeignKey("inbox.id"), primary_key=True)
    thread_id = Column(String(128), primary_key=True)
    history_id = Column(String(64), nullable=False, default="")
    snippet = Column(Text, default="")
    last_internal_date = Column(BigInteger, nullable=True)
    # Lead notification tracking
    is_lead_thread = Column(Boolean, default=False, nullable=False)
    unread_lead_reply = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    inbox = relationship("Inbox", back_populates="gmail_threads")
    messages = relationship("GmailMessage", back_populates="thread", cascade="all, delete-orphan")


class GmailMessage(Base):
    """Local Gmail message mirror (metadata eager, bodies lazy)."""

    __tablename__ = "gmail_message"
    __table_args__ = (
        ForeignKeyConstraint(
            ["inbox_id", "thread_id"],
            ["gmail_thread.inbox_id", "gmail_thread.thread_id"],
            name="fk_gmail_message_thread",
            ondelete="CASCADE",
        ),
        Index("ix_gmail_message_inbox_thread_date", "inbox_id", "thread_id", "internal_date"),
        Index("ix_gmail_message_inbox_internal_date", "inbox_id", "internal_date"),
    )

    inbox_id = Column(Integer, ForeignKey("inbox.id"), primary_key=True)
    message_id = Column(String(128), primary_key=True)
    thread_id = Column(String(128), nullable=False)
    internal_date = Column(BigInteger, nullable=True)
    snippet = Column(Text, default="")
    headers_json = Column(Text, default="[]")
    label_ids_json = Column(Text, default="[]")

    body_fetched = Column(Boolean, default=False, nullable=False)
    body_plain = Column(Text, default="")
    body_html = Column(Text, default="")
    source = Column(String(32), default="gmail_sync", nullable=False)
    inbound_event_id = Column(Integer, nullable=True)
    reply_classification = Column(String(32), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    inbox = relationship("Inbox")
    thread = relationship("GmailThread", back_populates="messages")
    attachments = relationship("GmailAttachment", back_populates="message", cascade="all, delete-orphan")


class GmailAttachment(Base):
    """Attachment metadata and optional downloaded bytes (lazy)."""

    __tablename__ = "gmail_attachment"
    __table_args__ = (
        UniqueConstraint(
            "inbox_id",
            "message_id",
            "attachment_id",
            name="uq_gmail_attachment_message_attachment",
        ),
        ForeignKeyConstraint(
            ["inbox_id", "message_id"],
            ["gmail_message.inbox_id", "gmail_message.message_id"],
            name="fk_gmail_attachment_message",
            ondelete="CASCADE",
        ),
        Index("ix_gmail_attachment_inbox_message", "inbox_id", "message_id"),
        Index("ix_gmail_attachment_inbox_id", "inbox_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False)
    attachment_id = Column(String(256), nullable=False)
    message_id = Column(String(128), nullable=False)
    filename = Column(String(1024), default="")
    mime_type = Column(String(255), default="")
    size = Column(Integer, default=0)
    data = Column(LargeBinary, nullable=True)
    downloaded = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    message = relationship("GmailMessage", back_populates="attachments")


# ---------------------------------------------------------------------------
# Office 365 / Microsoft Graph integration models
# ---------------------------------------------------------------------------

class Office365Account(Base):
    """Stores Microsoft Office 365 OAuth 2.0 tokens linked to an Inbox.

    Tokens are encrypted at rest via :class:`app.security.EncryptedText` when
    ``QUICKLY_ENCRYPTION_KEY`` is configured.
    """
    __tablename__ = "office365_account"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    microsoft_email = Column(String(255), nullable=False)
    access_token = Column(EncryptedText, nullable=False)
    refresh_token = Column(EncryptedText, nullable=False)
    token_expiry = Column(DateTime, nullable=True)
    scopes = Column(String(1024), default="Mail.ReadWrite Mail.Send User.Read offline_access")
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="office365_account")


class Office365SyncState(Base):
    """Tracks Microsoft Graph delta sync checkpoints per inbox."""
    __tablename__ = "office365_sync_state"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    delta_link = Column(Text, default="")            # Graph API delta link for Inbox
    sent_delta_link = Column(Text, default="")       # Graph API delta link for SentItems
    junk_delta_link = Column(Text, default="")        # Graph API delta link for JunkEmail
    last_sync_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="office365_sync_state")


class Office365Thread(Base):
    """Local metadata mirror for Office 365 conversation threads."""
    __tablename__ = "office365_thread"
    __table_args__ = (
        Index("ix_o365_thread_inbox_last_date", "inbox_id", "last_received_at"),
    )
    inbox_id = Column(Integer, ForeignKey("inbox.id"), primary_key=True)
    conversation_id = Column(String(256), primary_key=True)
    subject = Column(Text, default="")
    last_received_at = Column(DateTime, nullable=True)
    is_lead_thread = Column(Boolean, default=False, nullable=False)
    unread_lead_reply = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="office365_threads")
    messages = relationship("Office365Message", back_populates="thread", cascade="all, delete-orphan")


class Office365Message(Base):
    """Local Office 365 message mirror (metadata eager, bodies lazy)."""
    __tablename__ = "office365_message"
    __table_args__ = (
        ForeignKeyConstraint(
            ["inbox_id", "conversation_id"],
            ["office365_thread.inbox_id", "office365_thread.conversation_id"],
            name="fk_o365_message_thread",
            ondelete="CASCADE",
        ),
        Index("ix_o365_message_inbox_conv_date", "inbox_id", "conversation_id", "received_at"),
        Index("ix_o365_message_inbox_received", "inbox_id", "received_at"),
    )
    inbox_id = Column(Integer, ForeignKey("inbox.id"), primary_key=True)
    message_id = Column(String(256), primary_key=True)  # Graph API message id
    conversation_id = Column(String(256), nullable=False)
    internet_message_id = Column(String(512), nullable=True)  # RFC 822 Message-ID
    received_at = Column(DateTime, nullable=True)
    subject = Column(Text, default="")
    from_address = Column(String(255), default="")
    to_addresses = Column(Text, default="")  # JSON array of recipients
    body_plain = Column(Text, default="")
    body_html = Column(Text, default="")
    is_read = Column(Boolean, default=False, nullable=False)
    has_attachments = Column(Boolean, default=False, nullable=False)
    reply_classification = Column(String(32), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox")
    thread = relationship("Office365Thread", back_populates="messages")


class Office365GraphSubscription(Base):
    """Microsoft Graph change notification subscription for an Office 365 inbox.

    Subscriptions notify Quickly in real time when new mail arrives,
    eliminating the polling delay for reply detection and unibox updates.
    Subscriptions are valid for up to ~3 days and must be periodically renewed.
    """
    __tablename__ = "office365_graph_subscription"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    subscription_id = Column(String(256), nullable=False, index=True)  # Microsoft-assigned GUID
    client_state = Column(String(128), nullable=False)  # Random secret for notification validation
    resource = Column(String(512), default="me/mailFolders/Inbox/messages")
    change_type = Column(String(64), default="created")
    expiry = Column(DateTime, nullable=False)  # UTC expiry from Microsoft Graph
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="office365_graph_subscription")


# ---------------------------------------------------------------------------
# Generic SMTP / IMAP integration models
# ---------------------------------------------------------------------------

class SmtpAccount(Base):
    """Stores per-inbox SMTP (outbound) + IMAP (inbound reply sync) credentials.

    Passwords use :class:`app.security.EncryptedText` so they are encrypted
    with Fernet when ``QUICKLY_ENCRYPTION_KEY`` is configured and stored as
    plaintext otherwise (same fallback behaviour as the rest of the app).
    """
    __tablename__ = "smtp_account"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    # Outbound SMTP
    smtp_host = Column(String(255), nullable=False, default="")
    smtp_port = Column(Integer, nullable=False, default=587)
    smtp_username = Column(String(255), nullable=False, default="")
    smtp_password = Column(EncryptedText, nullable=False, default="")
    smtp_use_tls = Column(Boolean, default=True, nullable=False)  # STARTTLS on port 587
    smtp_use_ssl = Column(Boolean, default=False, nullable=False)  # implicit SSL on port 465
    # Inbound IMAP (reply sync into Unibox; optional but recommended)
    imap_host = Column(String(255), nullable=False, default="")
    imap_port = Column(Integer, nullable=False, default=993)
    imap_username = Column(String(255), nullable=False, default="")
    imap_password = Column(EncryptedText, nullable=False, default="")
    imap_use_ssl = Column(Boolean, default=True, nullable=False)
    # Last connection-test result (surfaced in system health + inbox UI)
    last_tested_at = Column(DateTime, nullable=True)
    last_test_ok = Column(Boolean, default=False, nullable=False)
    last_test_error = Column(Text, default="")
    # Last full staged diagnostic (Diagnose button / CLI).  JSON report so the
    # inbox UI can redraw the per-stage breakdown without re-probing.
    last_diagnostic_at = Column(DateTime, nullable=True)
    last_diagnostic_json = Column(Text, default="")
    # Last real send failure (written for permanent AND transient failures, so
    # "active but nothing sends" is visible instead of silently retried).
    last_send_error = Column(Text, default="")
    last_send_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="smtp_account")


class SmtpSyncState(Base):
    """Tracks IMAP sync checkpoints per SMTP inbox (UIDVALIDITY + last seen UID)."""
    __tablename__ = "smtp_sync_state"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id"), nullable=False, unique=True)
    uidvalidity = Column(BigInteger, nullable=True)
    last_uid = Column(Integer, nullable=False, default=0)
    last_sync_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="smtp_sync_state")


class SmtpThread(Base):
    """Local thread mirror for SMTP inboxes, keyed by the root RFC Message-ID."""
    __tablename__ = "smtp_thread"
    __table_args__ = (
        Index("ix_smtp_thread_inbox_last_date", "inbox_id", "last_received_at"),
    )
    inbox_id = Column(Integer, ForeignKey("inbox.id"), primary_key=True)
    thread_key = Column(String(512), primary_key=True)  # normalised root Message-ID (with <>)
    subject = Column(Text, default="")
    last_received_at = Column(DateTime, nullable=True)
    is_lead_thread = Column(Boolean, default=False, nullable=False)
    unread_lead_reply = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="smtp_threads")
    messages = relationship("SmtpMessage", back_populates="thread", cascade="all, delete-orphan")


class SmtpMessage(Base):
    """Local SMTP/IMAP message mirror (sent + received)."""
    __tablename__ = "smtp_message"
    __table_args__ = (
        ForeignKeyConstraint(
            ["inbox_id", "thread_key"],
            ["smtp_thread.inbox_id", "smtp_thread.thread_key"],
            name="fk_smtp_message_thread",
            ondelete="CASCADE",
        ),
        Index("ix_smtp_message_inbox_thread_date", "inbox_id", "thread_key", "received_at"),
        Index("ix_smtp_message_inbox_received", "inbox_id", "received_at"),
        Index("ix_smtp_message_rfc_id", "rfc_message_id"),
    )
    inbox_id = Column(Integer, ForeignKey("inbox.id"), primary_key=True)
    message_id = Column(String(512), primary_key=True)  # IMAP "uidvalidity:uid" or "local-<hash>" for sent
    thread_key = Column(String(512), nullable=False)
    rfc_message_id = Column(String(512), nullable=True)  # RFC 822 Message-ID (with <>)
    in_reply_to = Column(String(512), nullable=True)
    received_at = Column(DateTime, nullable=True)
    subject = Column(Text, default="")
    from_address = Column(String(255), default="")
    to_addresses = Column(Text, default="")  # JSON array of recipients
    body_plain = Column(Text, default="")
    body_html = Column(Text, default="")
    is_read = Column(Boolean, default=False, nullable=False)
    direction = Column(String(16), default="received", nullable=False)  # received | sent
    reply_classification = Column(String(32), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox")
    thread = relationship("SmtpThread", back_populates="messages")


class HttpEmailAccount(Base):
    """Stores per-inbox HTTP Email API credentials (Resend, Brevo, SendGrid)."""
    __tablename__ = "http_email_account"
    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="CASCADE"), nullable=False, unique=True)
    provider_type = Column(String(32), nullable=False, default="resend")  # resend | brevo | sendgrid
    api_key = Column(EncryptedText, nullable=False, default="")
    last_tested_at = Column(DateTime, nullable=True)
    last_test_ok = Column(Boolean, default=False, nullable=False)
    last_test_error = Column(Text, default="")
    last_send_error = Column(Text, default="")
    last_send_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    inbox = relationship("Inbox", back_populates="http_email_account")


class Webhook(Base):
    """User-defined outbound webhook endpoints.

    Each webhook can subscribe to specific event types. When an event occurs,
    all active webhooks subscribed to that event type receive a POST request
    with a JSON payload containing the event name and data.
    """
    __tablename__ = "webhook"
    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    url = Column(String(1024), nullable=False)
    secret = Column(String(512), default="")  # Bearer token for authentication
    events = Column(JSON, default=list)  # e.g. ["email.sent", "email.opened"]
    active = Column(Boolean, default=True, nullable=False)
    description = Column(String(255), default="")  # optional human-readable label
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class KnownIP(Base):
    """IP addresses belonging to the app user (collected from sessions).

    Opens/clicks from these IPs are silently ignored to avoid inflating
    analytics.  Addresses expire after ``expires_at`` unless ``permanent``
    is ``True``.
    """
    __tablename__ = "known_ip"
    id = Column(Integer, primary_key=True, index=True)
    ip_address = Column(String(45), nullable=False, index=True)
    permanent = Column(Boolean, default=False, nullable=False)
    last_seen_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    expires_at = Column(DateTime, nullable=True)  # NULL for permanent entries
    created_at = Column(DateTime, default=_utcnow)


class OAuthState(Base):
    """CSRF nonce for OAuth flows (app login + inbox connections).

    Each record is single-use: validated once then deleted.  Records
    expire after 10 minutes to prevent stale state replay.
    """
    __tablename__ = "oauth_state"
    id = Column(Integer, primary_key=True, index=True)
    state_token = Column(String(64), unique=True, nullable=False, index=True)
    purpose = Column(String(32), nullable=False)  # app_login | inbox_google | inbox_microsoft
    metadata_json = Column(Text, default="{}")
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=_utcnow)


class PendingOAuthConnect(Base):
    """Temporary storage for a one-time OAuth connect URL (new inbox flow).

    A token is generated and stored here when an authenticated user requests a
    connect URL for a *new* inbox (whose email is not yet known).  The public
    ``GET /oauth/connect/{token}`` handler reads this record, marks it used, and
    redirects to the appropriate OAuth provider with the stored inbox parameters
    encoded in the CSRF state.
    """
    __tablename__ = "pending_oauth_connect"
    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(256), unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    metadata_json = Column(Text, nullable=False)
    used = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=_utcnow)


class Notification(Base):
    """Persisted in-app notification for a user.

    Each row represents one event the user should be notified about.
    When ``read_at`` is NULL the notification is unread.
    Foreign keys to lead / campaign / inbox enable deep-linking in the UI.
    """
    __tablename__ = "notification"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=False)
    data_json = Column(JSON, default=dict)  # raw payload snapshot
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="SET NULL"), nullable=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="SET NULL"), nullable=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="SET NULL"), nullable=True, index=True)
    priority = Column(String(16), nullable=False, default="normal")
    dedupe_key = Column(String(160), nullable=True, unique=True, index=True)
    read_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=_utcnow)
    user = relationship("User", back_populates="notifications")


class EmailNotificationConfig(Base):
    """Per-user notification preferences (channels: in-app + optional email).

    Controls which event types generate notifications and whether an
    email is also sent for each event type.
    """
    __tablename__ = "email_notification_config"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, unique=True)
    enabled = Column(Boolean, default=False, nullable=False)  # master toggle for email channel
    notification_email = Column(String(255), default="")  # override recipient; empty = user.email
    events = Column(JSON, default=list)  # empty list = all events
    rate_limit_per_hour = Column(Integer, default=10, nullable=False)
    notifications_sent_this_hour = Column(Integer, default=0, nullable=False)
    rate_window_start = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
    user = relationship("User", back_populates="notification_config")


class SchedulerHeartbeat(Base):
    """Single-row heartbeat persisted by run_slot_scan_job for /healthz/deep."""
    __tablename__ = "scheduler_heartbeat"
    id = Column(Integer, primary_key=True)
    last_scan_at = Column(DateTime, nullable=False, default=_utcnow)
    updated_at = Column(DateTime, nullable=False, default=_utcnow, onupdate=_utcnow)


class Payment(Base):
    """Razorpay USD checkout order / captured payment record."""
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    plan_tier = Column(String(32), nullable=False)  # solo_monthly | solo_yearly | agency_monthly | agency_yearly | monthly | yearly
    amount_usd_cents = Column(Integer, nullable=False)
    currency = Column(String(8), nullable=False, default="USD")
    razorpay_order_id = Column(String(128), unique=True, nullable=False, index=True)
    razorpay_subscription_id = Column(String(128), nullable=True, index=True)
    razorpay_invoice_id = Column(String(128), nullable=True)
    razorpay_payment_id = Column(String(128), unique=True, nullable=True, index=True)
    razorpay_signature = Column(String(256), nullable=True)
    provider = Column(String(32), nullable=False, default="razorpay", server_default="razorpay")  # razorpay | paypal
    paypal_order_id = Column(String(128), unique=True, nullable=True, index=True)
    paypal_capture_id = Column(String(128), unique=True, nullable=True, index=True)
    paypal_subscription_id = Column(String(128), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="created")  # created | captured | failed | refunded
    billing_period_start = Column(DateTime, nullable=True)
    billing_period_end = Column(DateTime, nullable=True)
    captured_at = Column(DateTime, nullable=True)
    refunded_at = Column(DateTime, nullable=True)
    refund_id = Column(String(128), nullable=True)
    failure_reason = Column(String(512), nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    user = relationship("User")
    receipt = relationship("PaymentReceipt", back_populates="payment", uselist=False, cascade="all, delete-orphan")


class PaymentReceipt(Base):
    """Anti-fraud receipt record backed by a cryptographic QR verification token."""
    __tablename__ = "payment_receipts"
    id = Column(Integer, primary_key=True, index=True)
    payment_id = Column(Integer, ForeignKey("payments.id", ondelete="CASCADE"), nullable=False, unique=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    receipt_number = Column(String(64), unique=True, nullable=False, index=True)
    verification_token = Column(String(64), unique=True, nullable=False, index=True)
    verification_token_hash = Column(String(64), unique=True, nullable=True, index=True)
    verification_token_enc = Column(EncryptedText, nullable=True)
    issued_at = Column(DateTime, default=_utcnow, nullable=False)
    pdf_url = Column(String(512), nullable=True)
    payment = relationship("Payment", back_populates="receipt")
    user = relationship("User")


class BillingWebhookEvent(Base):
    """Durable idempotency log for Razorpay webhooks keyed by x-razorpay-event-id."""
    __tablename__ = "billing_webhook_events"
    id = Column(Integer, primary_key=True, index=True)
    event_id = Column(String(128), unique=True, nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    order_id = Column(String(128), nullable=True, index=True)
    payment_id = Column(String(128), nullable=True, index=True)
    payload_hash = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False, default="processed")
    received_at = Column(DateTime, default=_utcnow, nullable=False)
    processed_at = Column(DateTime, nullable=True)


class BillingReminder(Base):
    """Idempotent audit log of pre-expiry / expiry billing drip emails sent."""
    __tablename__ = "billing_reminders"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "reminder_type",
            "plan_expires_at_snapshot",
            name="uq_billing_reminder_snapshot",
        ),
    )
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    reminder_type = Column(String(32), nullable=False)  # T_MINUS_15D | T_MINUS_7D | T_MINUS_3D | EXPIRED_DAY_0
    plan_expires_at_snapshot = Column(DateTime, nullable=False)
    sent_at = Column(DateTime, default=_utcnow, nullable=False)
    user = relationship("User")


class TrialIdentityClaim(Base):
    """Prevents free-trial reset abuse across normalized aliases or account recreation."""
    __tablename__ = "trial_identity_claim"
    id = Column(Integer, primary_key=True, index=True)
    canonical_email_hash = Column(String(64), unique=True, nullable=False, index=True)
    oauth_provider = Column(String(32), nullable=True)
    oauth_sub_hash = Column(String(64), nullable=True, index=True)
    first_user_id = Column(Integer, nullable=True)
    claimed_at = Column(DateTime, default=_utcnow, nullable=False)


class UserActivityEvent(Base):
    """Customer authentication, recovery, and administrative activity history."""
    __tablename__ = "user_activity_event"
    __table_args__ = (
        Index("ix_user_activity_user_created", "user_id", "created_at"),
        Index("ix_user_activity_event_type", "event_type"),
    )
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    auth_method = Column(String(32), nullable=False, default="password")
    ip_address = Column(String(64), nullable=False, default="")
    user_agent = Column(String(512), nullable=False, default="")
    details_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    user = relationship("User")


class AdminAuditLog(Base):
    """Immutable audit log of Super Admin customer management and compliance actions."""
    __tablename__ = "admin_audit_log"
    __table_args__ = (
        Index("ix_admin_audit_target_created", "target_user_id", "created_at"),
        Index("ix_admin_audit_admin_created", "admin_user_id", "created_at"),
    )
    id = Column(Integer, primary_key=True, index=True)
    admin_user_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True)
    target_user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=True)
    action = Column(String(64), nullable=False)
    details_json = Column(JSON, nullable=False, default=dict)
    ip_address = Column(String(64), nullable=False, default="")
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class CustomerEmailTemplate(Base):
    """Reusable branded HTML/text templates for lifecycle & marketing automation."""
    __tablename__ = "customer_email_template"
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String(64), unique=True, nullable=True, index=True)
    name = Column(String(255), nullable=False)
    category = Column(String(32), nullable=False, default="marketing")  # transactional | onboarding | marketing
    subject = Column(String(512), nullable=False)
    preheader = Column(String(512), nullable=False, default="")
    html_body = Column(Text, nullable=False)
    text_body = Column(Text, nullable=False, default="")
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class CustomerEmailCampaign(Base):
    """Admin-managed segmented email campaigns sent via transactional/marketing providers."""
    __tablename__ = "customer_email_campaign"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(255), nullable=False)
    template_id = Column(Integer, ForeignKey("customer_email_template.id", ondelete="SET NULL"), nullable=True)
    subject = Column(String(512), nullable=False)
    preheader = Column(String(512), nullable=False, default="")
    html_body = Column(Text, nullable=False)
    text_body = Column(Text, nullable=False, default="")
    category = Column(String(32), nullable=False, default="marketing")  # marketing | onboarding | product_update
    segment = Column(String(32), nullable=False, default="eligible_all")
    status = Column(String(32), nullable=False, default="draft")  # draft | scheduled | sending | sent | paused | cancelled
    scheduled_at = Column(DateTime, nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True)
    total_targeted = Column(Integer, default=0, nullable=False)
    sent_count = Column(Integer, default=0, nullable=False)
    failed_count = Column(Integer, default=0, nullable=False)
    bounce_count = Column(Integer, default=0, nullable=False)
    complaint_count = Column(Integer, default=0, nullable=False)
    unsubscribe_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class CustomerEmailDelivery(Base):
    """Queued / logged customer lifecycle or marketing email dispatch record."""
    __tablename__ = "customer_email_delivery"
    __table_args__ = (
        Index("ix_cust_email_deliv_status_retry", "status", "next_retry_at"),
        Index("ix_cust_email_deliv_campaign", "campaign_id", "status"),
    )
    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("customer_email_campaign.id", ondelete="CASCADE"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=True, index=True)
    recipient_email = Column(String(255), nullable=False, index=True)
    event_key = Column(String(128), nullable=False, default="custom")
    category = Column(String(32), nullable=False, default="marketing")  # transactional | onboarding | marketing
    dedupe_key = Column(String(191), unique=True, nullable=True, index=True)
    status = Column(String(32), nullable=False, default="queued")
    attempts = Column(Integer, default=0, nullable=False)
    max_attempts = Column(Integer, default=3, nullable=False)
    next_retry_at = Column(DateTime, nullable=True)
    provider = Column(String(32), nullable=False, default="smtp")
    provider_message_id = Column(String(255), nullable=False, default="")
    subject = Column(String(512), nullable=False, default="")
    html_body = Column(Text, nullable=False, default="")
    text_body = Column(Text, nullable=False, default="")
    last_error = Column(Text, nullable=False, default="")
    sent_at = Column(DateTime, nullable=True)
    bounced_at = Column(DateTime, nullable=True)
    complained_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class CustomerEmailSuppression(Base):
    """Marketing/non-transactional suppression list (unsubscribes, hard bounces, complaints)."""
    __tablename__ = "customer_email_suppression"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True)
    reason = Column(String(32), nullable=False, default="unsubscribe")
    source = Column(String(64), nullable=False, default="user_link")
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class ReplyRoutingToken(Base):
    """Cryptographic per-message Reply-To routing token mapped via SHA-256 hash.

    Allows prospect replies addressed to ``r+<token>@reply.sellgym.in`` to be
    correlated deterministically back to the exact tenant, inbox, lead,
    campaign, thread, and outbound message without ever needing Gmail read scopes.
    """
    __tablename__ = "reply_routing_token"
    __table_args__ = (
        Index("ix_reply_routing_token_inbox_lead", "inbox_id", "lead_id"),
        Index("ix_reply_routing_token_thread", "thread_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    token_prefix = Column(String(16), nullable=False, default="")
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="SET NULL"), nullable=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="SET NULL"), nullable=True, index=True)
    email_log_id = Column(Integer, ForeignKey("email_log.id", ondelete="SET NULL"), nullable=True, index=True)
    thread_id = Column(String(128), nullable=True)
    outbound_message_id = Column(String(512), nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)


class InboundWebhookEvent(Base):
    """Idempotency, telemetry, and dual-delivery audit log for inbound reply webhooks."""
    __tablename__ = "inbound_webhook_event"
    __table_args__ = (
        UniqueConstraint("provider", "external_event_id", name="uq_inbound_webhook_provider_event"),
    )
    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(32), nullable=False, default="cloudflare")
    external_event_id = Column(String(255), nullable=False)
    rfc_message_id_hash = Column(String(64), nullable=True, index=True)
    canonical_dedupe_key = Column(String(64), nullable=True, index=True)
    rfc_message_id = Column(String(512), nullable=True)
    payload_hash = Column(String(64), nullable=False)
    routing_token_hash = Column(String(64), nullable=True, index=True)
    reply_token_id = Column(Integer, ForeignKey("reply_routing_token.id", ondelete="SET NULL"), nullable=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="SET NULL"), nullable=True, index=True)
    from_email = Column(String(320), nullable=True)
    recipient_email = Column(String(320), nullable=True)
    subject = Column(String(512), nullable=True)
    status = Column(String(32), nullable=False, default="received")  # received | processed | duplicate | rejected | ignored | failed
    classification = Column(String(64), nullable=True)
    error_detail = Column(String(512), nullable=True)
    unibox_status = Column(String(32), nullable=False, default="pending")  # pending | delivered | failed | ignored | duplicate
    unibox_error = Column(String(512), nullable=True)
    unibox_delivered_at = Column(DateTime, nullable=True)
    gmail_forward_status = Column(String(32), nullable=False, default="pending")  # pending | delivered | failed | skipped | disabled
    gmail_forward_provider = Column(String(32), nullable=True)
    gmail_forward_attempts = Column(Integer, nullable=False, default=0)
    gmail_forward_last_error = Column(String(512), nullable=True)
    gmail_forward_message_id = Column(String(512), nullable=True)
    gmail_forwarded_at = Column(DateTime, nullable=True)
    received_at = Column(DateTime, default=_utcnow, nullable=False)
    processed_at = Column(DateTime, nullable=True)


class InboundForwardOutbox(Base):
    """Encrypted temporary storage for original inbound MIME payloads during durable dual delivery."""
    __tablename__ = "inbound_forward_outbox"
    id = Column(Integer, primary_key=True, index=True)
    inbound_event_id = Column(
        Integer,
        ForeignKey("inbound_webhook_event.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    encrypted_payload = Column(EncryptedText, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




# All supported webhook event types
WEBHOOK_EVENT_TYPES = [
    "campaign.started",    # A campaign dispatched its first scheduled email
    "campaign.completed",  # A campaign finished sending all scheduled steps
    "email.sent",          # An email was successfully sent to a lead
    "email.opened",        # A lead opened an email (tracking pixel loaded)
    "email.clicked",       # A lead clicked a link in an email
    "email.bounced",       # An email bounced (permanent delivery failure)
    "lead.replied",        # A lead replied to a campaign email
    "lead.unsubscribed",   # A lead clicked the unsubscribe link
    "lead.status_changed", # A lead's status was changed (any status transition)
    "lead.interested",     # AI classified a lead's reply as interested
    "lead.not_interested", # AI classified a lead's reply as not interested
    "lead.out_of_office",  # AI classified a lead's reply as out-of-office
    "lead.wrong_person",   # AI classified a lead's reply as wrong person
    "lead.auto_reply",     # AI classified a lead's reply as an automated reply
    "daily_limit",         # An inbox hit its daily sending limit
    "rate_limit",          # A rate limit violation was detected
    "token_expired",       # OAuth refresh or SMTP/IMAP login failed (see data.provider/error_type)
    "inbox.send_failing",  # An SMTP inbox failed to send repeatedly (see data.last_send_error)
]


# ---------------------------------------------------------------------------
# Email Design Studio models (Templates, Signatures, Assets)
# ---------------------------------------------------------------------------


class EmailTemplate(Base):
    """System-provided or tenant-owned reusable email template."""

    __tablename__ = "email_template"
    __table_args__ = (
        Index("ix_email_template_owner_cat", "owner_id", "category"),
        Index("ix_email_template_system_slug", "is_system", "slug"),
    )

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=True, index=True)
    slug = Column(String(80), nullable=True, index=True)
    name = Column(String(160), nullable=False)
    category = Column(String(64), nullable=False, default="professional")
    description = Column(Text, nullable=False, default="")
    is_system = Column(Boolean, nullable=False, default=False)
    thumbnail_key = Column(String(80), nullable=False, default="")
    subject_default = Column(String(512), nullable=False, default="")
    preview_text = Column(String(512), nullable=False, default="")
    design_json = Column(JSON, nullable=False, default=dict)
    html_template = Column(Text, nullable=False, default="")
    text_template = Column(Text, nullable=False, default="")
    has_animation = Column(Boolean, nullable=False, default=False)
    animation_gif_url = Column(String(512), nullable=True, default=None)
    is_favorite = Column(Boolean, nullable=False, default=False)
    last_used_at = Column(DateTime, nullable=True, default=None)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class EmailTemplateFavorite(Base):
    """Per-user favorites & recently-used tracking across system and custom templates."""

    __tablename__ = "email_template_favorite"
    __table_args__ = (
        UniqueConstraint("user_id", "template_id", name="uq_user_email_template_fav"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    template_id = Column(Integer, ForeignKey("email_template.id", ondelete="CASCADE"), nullable=False, index=True)
    is_favorite = Column(Boolean, nullable=False, default=False)
    last_used_at = Column(DateTime, nullable=True, default=None)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class EmailSignature(Base):
    """Tenant-owned email signature created in the Signature Studio."""

    __tablename__ = "email_signature"
    __table_args__ = (
        Index("ix_email_signature_owner_default", "owner_id", "is_default"),
    )

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    layout_key = Column(String(64), nullable=False, default="classic_corporate")
    is_default = Column(Boolean, nullable=False, default=False)
    fields_json = Column(JSON, nullable=False, default=dict)
    socials_json = Column(JSON, nullable=False, default=dict)
    style_json = Column(JSON, nullable=False, default=dict)
    rendered_html_cache = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class InboxSignatureAssignment(Base):
    """Optional default signature assignment per connected inbox."""

    __tablename__ = "inbox_signature_assignment"
    __table_args__ = (
        UniqueConstraint("inbox_id", name="uq_inbox_signature_assignment"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="CASCADE"), nullable=False, index=True)
    signature_id = Column(Integer, ForeignKey("email_signature.id", ondelete="CASCADE"), nullable=False, index=True)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class StudioAsset(Base):
    """Durable DB-stored image assets (profile photos, company logos, studio uploads)."""

    __tablename__ = "studio_asset"

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    filename = Column(String(255), nullable=False, default="image.png")
    content_type = Column(String(64), nullable=False, default="image/png")
    byte_size = Column(Integer, nullable=False, default=0)
    data = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


# ---------------------------------------------------------------------------
# Lead Finder — ICP-to-Lead Discovery Engine Models
# ---------------------------------------------------------------------------

class ICPProfile(Base):
    """Saved Ideal Customer Profile (ICP) filter + scoring definition per tenant."""

    __tablename__ = "lf_icp_profile"

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)

    industries = Column(JSON, nullable=False, default=list)
    sub_industries = Column(JSON, nullable=False, default=list)
    countries = Column(JSON, nullable=False, default=list)
    states = Column(JSON, nullable=False, default=list)
    cities = Column(JSON, nullable=False, default=list)
    company_size_min = Column(Integer, nullable=True)
    company_size_max = Column(Integer, nullable=True)
    company_types = Column(JSON, nullable=False, default=list)
    keywords = Column(JSON, nullable=False, default=list)
    excluded_keywords = Column(JSON, nullable=False, default=list)
    target_designations = Column(JSON, nullable=False, default=list)

    require_website = Column(Boolean, nullable=False, default=True)
    require_public_email = Column(Boolean, nullable=False, default=True)
    allow_inferred_email = Column(Boolean, nullable=False, default=False)
    exclude_free_emails = Column(Boolean, nullable=False, default=True)
    exclude_role_based_emails = Column(Boolean, nullable=False, default=False)
    source_mode = Column(String(32), nullable=False, default="free")
    scoring_weights = Column(JSON, nullable=False, default=dict)

    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)



    jobs = relationship("DiscoveryJob", back_populates="icp_profile")


class DiscoveryProvider(Base):
    """Per-tenant discovery provider health, enablement, and quota usage."""

    __tablename__ = "lf_discovery_provider"
    __table_args__ = (
        UniqueConstraint("owner_id", "provider_key", name="uq_lf_provider_owner_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    provider_key = Column(String(64), nullable=False, index=True)
    display_name = Column(String(120), nullable=False)
    tier = Column(String(32), nullable=False, default="free")  # free | optional
    is_enabled = Column(Boolean, nullable=False, default=True)
    status = Column(String(32), nullable=False, default="healthy")  # healthy | degraded | disabled | rate_limited
    daily_limit = Column(Integer, nullable=False, default=500)
    monthly_limit = Column(Integer, nullable=False, default=10000)
    daily_used = Column(Integer, nullable=False, default=0)
    monthly_used = Column(Integer, nullable=False, default=0)
    last_reset_date = Column(String(16), nullable=True)  # YYYY-MM-DD / YYYY-MM
    last_error = Column(Text, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class DiscoveryJob(Base):
    """Durable background discovery job with funnel counters and checkpoint state."""

    __tablename__ = "lf_discovery_job"
    __table_args__ = (
        Index("ix_lf_job_owner_status", "owner_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    icp_profile_id = Column(Integer, ForeignKey("lf_icp_profile.id", ondelete="SET NULL"), nullable=True, index=True)
    background_job_id = Column(Integer, ForeignKey("background_job.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="queued")
    source_mode = Column(String(32), nullable=False, default="free")
    target_company_limit = Column(Integer, nullable=False, default=25)

    seed_domains = Column(JSON, nullable=False, default=list)
    seed_rows = Column(JSON, nullable=False, default=list)
    queries_used = Column(JSON, nullable=False, default=list)
    providers_used = Column(JSON, nullable=False, default=list)

    companies_found = Column(Integer, nullable=False, default=0)
    websites_crawled = Column(Integer, nullable=False, default=0)
    people_extracted = Column(Integer, nullable=False, default=0)
    emails_found = Column(Integer, nullable=False, default=0)
    verified_count = Column(Integer, nullable=False, default=0)
    published_count = Column(Integer, nullable=False, default=0)
    inferred_count = Column(Integer, nullable=False, default=0)
    failed_domains = Column(Integer, nullable=False, default=0)

    ai_calls_used = Column(Integer, nullable=False, default=0)
    ai_tokens_used = Column(Integer, nullable=False, default=0)
    provider_requests_used = Column(Integer, nullable=False, default=0)

    checkpoint_state = Column(JSON, nullable=False, default=dict)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)



    icp_profile = relationship("ICPProfile", back_populates="jobs")


class DiscoveredCompany(Base):
    """Deduplicated organization record per tenant."""

    __tablename__ = "lf_discovered_company"
    __table_args__ = (
        UniqueConstraint("owner_id", "domain", name="uq_lf_company_owner_domain"),
        Index("ix_lf_company_owner_status", "owner_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    icp_profile_id = Column(Integer, ForeignKey("lf_icp_profile.id", ondelete="SET NULL"), nullable=True, index=True)
    discovery_job_id = Column(Integer, ForeignKey("lf_discovery_job.id", ondelete="SET NULL"), nullable=True, index=True)

    name = Column(String(255), nullable=False)
    domain = Column(String(255), nullable=False, index=True)
    website_url = Column(String(500), nullable=False)
    industry = Column(String(160), nullable=True)
    sub_industry = Column(String(160), nullable=True)
    company_type = Column(String(80), nullable=True)
    country = Column(String(120), nullable=True)
    country_code = Column(String(8), nullable=True)
    state = Column(String(120), nullable=True)
    city = Column(String(120), nullable=True)
    address = Column(String(500), nullable=True)
    iana_timezone = Column(String(64), nullable=True)
    timezone_confidence = Column(String(24), nullable=True)
    location_evidence_url = Column(String(1000), nullable=True)
    employee_estimate = Column(Integer, nullable=True)
    employee_range = Column(String(64), nullable=True)
    description = Column(Text, nullable=True)
    legitimacy_signals = Column(JSON, nullable=False, default=dict)

    crawl_status = Column(String(32), nullable=False, default="pending")
    crawl_error = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="new")  # new | saved | excluded | imported
    notes = Column(Text, nullable=True)

    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)



    people = relationship("DiscoveredPerson", back_populates="company", cascade="all, delete-orphan")
    emails = relationship("DiscoveredEmail", back_populates="company", cascade="all, delete-orphan")
    evidences = relationship("LeadEvidence", back_populates="company", cascade="all, delete-orphan")
    scores = relationship("LeadScore", back_populates="company", cascade="all, delete-orphan")


class DiscoveredPerson(Base):
    """Extracted decision-maker / team contact linked to a discovered company."""

    __tablename__ = "lf_discovered_person"
    __table_args__ = (
        Index("ix_lf_person_owner_company", "owner_id", "company_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("lf_discovered_company.id", ondelete="CASCADE"), nullable=False, index=True)

    full_name = Column(String(200), nullable=False)
    first_name = Column(String(100), nullable=True)
    last_name = Column(String(100), nullable=True)
    title_raw = Column(String(200), nullable=True)
    role_category = Column(String(48), nullable=False, default="other_decision_maker")
    is_decision_maker = Column(Boolean, nullable=False, default=True)
    linkedin_url = Column(String(500), nullable=True)
    source_type = Column(String(48), nullable=False, default="deterministic_html")
    confidence = Column(String(24), nullable=False, default="medium")  # high | medium | low
    status = Column(String(32), nullable=False, default="new")  # new | saved | excluded | imported
    country_code = Column(String(8), nullable=True)
    country_name = Column(String(120), nullable=True)
    city = Column(String(120), nullable=True)
    region = Column(String(120), nullable=True)
    iana_timezone = Column(String(64), nullable=True)
    timezone_confidence = Column(String(24), nullable=True)
    location_evidence_url = Column(String(1000), nullable=True)
    imported_lead_id = Column(Integer, ForeignKey("lead.id", ondelete="SET NULL"), nullable=True, index=True)

    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)



    company = relationship("DiscoveredCompany", back_populates="people")
    emails = relationship("DiscoveredEmail", back_populates="person", cascade="all, delete-orphan")


class DiscoveredEmail(Base):
    """Email candidate with explicit provenance (PUBLISHED vs INFERRED) and MX quality."""

    __tablename__ = "lf_discovered_email"
    __table_args__ = (
        UniqueConstraint("owner_id", "company_id", "email", name="uq_lf_email_owner_company_addr"),
    )

    id = Column(Integer, primary_key=True, index=True)
    public_id = Column(String(36), unique=True, nullable=False, default=_make_public_id, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("lf_discovered_company.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id = Column(Integer, ForeignKey("lf_discovered_person.id", ondelete="CASCADE"), nullable=True, index=True)

    email = Column(String(320), nullable=False, index=True)
    domain = Column(String(255), nullable=False, index=True)
    classification = Column(String(32), nullable=False, default="PUBLISHED")  # PUBLISHED | INFERRED | UNCONFIRMED
    verification_status = Column(String(32), nullable=False, default="UNKNOWN")  # VERIFIED | PUBLISHED | CATCH_ALL | UNKNOWN | INVALID | INFERRED
    is_role_based = Column(Boolean, nullable=False, default=False)
    is_free_provider = Column(Boolean, nullable=False, default=False)
    is_disposable = Column(Boolean, nullable=False, default=False)
    mx_valid = Column(Boolean, nullable=True)
    mx_records = Column(JSON, nullable=False, default=list)
    verification_note = Column(Text, nullable=True)
    pattern_used = Column(String(64), nullable=True)
    evidence_snippet = Column(Text, nullable=True)

    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)



    company = relationship("DiscoveredCompany", back_populates="emails")
    person = relationship("DiscoveredPerson", back_populates="emails")


class LeadEvidence(Base):
    """Exact source provenance linking every discovered claim back to a URL & snippet."""

    __tablename__ = "lf_lead_evidence"
    __table_args__ = (
        Index("ix_lf_evidence_owner_company", "owner_id", "company_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("lf_discovered_company.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id = Column(Integer, ForeignKey("lf_discovered_person.id", ondelete="CASCADE"), nullable=True, index=True)
    email_id = Column(Integer, ForeignKey("lf_discovered_email.id", ondelete="CASCADE"), nullable=True, index=True)

    field_name = Column(String(64), nullable=False)
    source_provider = Column(String(64), nullable=False)
    source_url = Column(String(1000), nullable=True)
    source_license = Column(String(120), nullable=True)
    snippet = Column(Text, nullable=True)
    retrieved_at = Column(DateTime, default=_utcnow, nullable=False)

    company = relationship("DiscoveredCompany", back_populates="evidences")


class LeadScore(Base):
    """Explainable deterministic 0-100 ICP fit breakdown."""

    __tablename__ = "lf_lead_score"
    __table_args__ = (
        Index("ix_lf_score_owner_total", "owner_id", "total_score"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(Integer, ForeignKey("lf_discovered_company.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id = Column(Integer, ForeignKey("lf_discovered_person.id", ondelete="CASCADE"), nullable=True, index=True)
    icp_profile_id = Column(Integer, ForeignKey("lf_icp_profile.id", ondelete="SET NULL"), nullable=True, index=True)

    total_score = Column(Integer, nullable=False, default=0)
    industry_score = Column(Integer, nullable=False, default=0)
    geography_score = Column(Integer, nullable=False, default=0)
    decision_maker_score = Column(Integer, nullable=False, default=0)
    size_score = Column(Integer, nullable=False, default=0)
    legitimacy_score = Column(Integer, nullable=False, default=0)
    email_score = Column(Integer, nullable=False, default=0)

    score_reasons = Column(JSON, nullable=False, default=list)
    weights_used = Column(JSON, nullable=False, default=dict)
    computed_at = Column(DateTime, default=_utcnow, nullable=False)

    company = relationship("DiscoveredCompany", back_populates="scores")


# ---------------------------------------------------------------------------
# Email Health Intelligence & Campaign Protection models (additive, backward-compatible)
# ---------------------------------------------------------------------------

class EmailValidationRecord(Base):
    """Tenant-scoped persistent recipient email validation record with evidence & TTL."""

    __tablename__ = "email_validation_record"
    __table_args__ = (
        UniqueConstraint("owner_id", "email_normalized", name="uq_email_val_owner_email"),
        Index("ix_email_val_owner_status", "owner_id", "status"),
        Index("ix_email_val_owner_eligibility", "owner_id", "send_eligibility"),
        Index("ix_email_val_owner_domain", "owner_id", "domain"),
        Index("ix_email_val_expires_at", "expires_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    email_normalized = Column(String(255), nullable=False, index=True)
    domain = Column(String(255), nullable=False, index=True)

    # Canonical status: VALID_SYNTAX | DOMAIN_VALID | MX_VALID | PUBLISHED |
    # VERIFIED_WITH_EVIDENCE | CATCH_ALL | ROLE_BASED | DISPOSABLE | INVALID |
    # HARD_BOUNCED | SOFT_BOUNCED | SUPPRESSED | UNSUBSCRIBED | UNKNOWN |
    # TEMPORARY_CHECK_FAILURE
    status = Column(String(40), nullable=False, default="UNKNOWN")
    send_eligibility = Column(String(24), nullable=False, default="unknown")  # eligible | risky | blocked | unknown
    confidence = Column(String(16), nullable=False, default="low")  # high | medium | low

    evidence_source = Column(String(120), nullable=True)
    failure_reason = Column(Text, nullable=True)

    syntax_valid = Column(Boolean, nullable=True)
    domain_exists = Column(Boolean, nullable=True)
    mx_valid = Column(Boolean, nullable=True)
    has_null_mx = Column(Boolean, nullable=False, default=False)
    mx_records = Column(JSON, nullable=False, default=list)

    is_disposable = Column(Boolean, nullable=False, default=False)
    is_role_based = Column(Boolean, nullable=False, default=False)
    is_catch_all = Column(Boolean, nullable=False, default=False)
    is_published_evidence = Column(Boolean, nullable=False, default=False)
    is_suppressed = Column(Boolean, nullable=False, default=False)
    is_unsubscribed = Column(Boolean, nullable=False, default=False)

    historical_hard_bounces = Column(Integer, nullable=False, default=0)
    historical_soft_bounces = Column(Integer, nullable=False, default=0)
    historical_sends = Column(Integer, nullable=False, default=0)
    last_bounce_at = Column(DateTime, nullable=True)
    last_send_at = Column(DateTime, nullable=True)

    raw_details = Column(JSON, nullable=False, default=dict)
    last_validated_at = Column(DateTime, default=_utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class EmailDomainHealthCache(Base):
    """Cached DNS health records for recipient and sender domains."""

    __tablename__ = "email_domain_health_cache"
    __table_args__ = (
        UniqueConstraint("domain", "domain_type", name="uq_domain_health_domain_type"),
        Index("ix_domain_health_expires", "expires_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    domain = Column(String(255), nullable=False, index=True)
    domain_type = Column(String(16), nullable=False, default="recipient")  # recipient | sender

    domain_exists = Column(Boolean, nullable=True)
    mx_valid = Column(Boolean, nullable=True)
    has_null_mx = Column(Boolean, nullable=False, default=False)
    mx_records = Column(JSON, nullable=False, default=list)

    spf_status = Column(String(24), nullable=False, default="UNKNOWN")  # PASS | MISSING | INVALID | WARNING | UNKNOWN
    spf_record = Column(Text, nullable=True)
    dkim_status = Column(String(24), nullable=False, default="UNKNOWN")
    dkim_selector = Column(String(64), nullable=True)
    dmarc_status = Column(String(24), nullable=False, default="UNKNOWN")
    dmarc_record = Column(Text, nullable=True)
    alignment_status = Column(String(24), nullable=False, default="UNKNOWN")
    tls_support = Column(String(24), nullable=False, default="UNKNOWN")

    warnings = Column(JSON, nullable=False, default=list)
    dns_error = Column(Text, nullable=True)
    is_temporary_error = Column(Boolean, nullable=False, default=False)

    checked_at = Column(DateTime, default=_utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=True)


class EmailHealthAuditJob(Base):
    """Resumable, checkpointed email health audit job for existing campaigns."""

    __tablename__ = "email_health_audit_job"
    __table_args__ = (
        Index("ix_eh_audit_owner_campaign", "owner_id", "campaign_id"),
        Index("ix_eh_audit_status", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="CASCADE"), nullable=False, index=True)
    background_job_id = Column(Integer, nullable=True)

    status = Column(String(24), nullable=False, default="queued")  # queued | running | completed | failed | cancelled
    total_prospects = Column(Integer, nullable=False, default=0)
    processed_prospects = Column(Integer, nullable=False, default=0)
    last_campaign_lead_id = Column(Integer, nullable=False, default=0)

    eligible_count = Column(Integer, nullable=False, default=0)
    risky_count = Column(Integer, nullable=False, default=0)
    blocked_count = Column(Integer, nullable=False, default=0)
    unknown_count = Column(Integer, nullable=False, default=0)
    hard_bounced_count = Column(Integer, nullable=False, default=0)
    soft_bounced_count = Column(Integer, nullable=False, default=0)
    suppressed_count = Column(Integer, nullable=False, default=0)
    unsubscribed_count = Column(Integer, nullable=False, default=0)
    already_contacted_count = Column(Integer, nullable=False, default=0)
    duplicate_count = Column(Integer, nullable=False, default=0)
    temporary_failure_count = Column(Integer, nullable=False, default=0)

    summary = Column(JSON, nullable=False, default=dict)
    error_message = Column(Text, nullable=True)

    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)




class EmailDeliveryEvent(Base):
    """Normalized delivery, failure, bounce, rate-limit, and auth event ledger."""

    __tablename__ = "email_delivery_event"
    __table_args__ = (
        Index("ix_ede_owner_occurred", "owner_id", "occurred_at"),
        Index("ix_ede_campaign_event", "campaign_id", "event_type"),
        Index("ix_ede_inbox_event", "inbox_id", "event_type"),
        Index("ix_ede_lead_event", "lead_id", "event_type"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="SET NULL"), nullable=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="SET NULL"), nullable=True, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="SET NULL"), nullable=True, index=True)
    email_log_id = Column(Integer, ForeignKey("email_log.id", ondelete="SET NULL"), nullable=True, index=True)

    recipient_email = Column(String(255), nullable=True, index=True)
    # sent_api_accepted | permanent_failure | temporary_failure | hard_bounce |
    # soft_bounce | auth_failure | rate_limited | quota_exceeded | mail_blocked |
    # unsubscribe | complaint | pre_send_blocked
    event_type = Column(String(40), nullable=False, index=True)
    error_code = Column(String(64), nullable=True)
    reason = Column(Text, nullable=True)
    is_permanent = Column(Boolean, nullable=False, default=False)
    source = Column(String(40), nullable=False, default="send_worker")  # send_worker | dsn_reply | pre_send_gate | webhook | audit
    dedupe_key = Column(String(255), nullable=True, unique=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    occurred_at = Column(DateTime, default=_utcnow, nullable=False, index=True)


class ClientNote(Base):
    """Chronological CRM notes & activity logs per client (tenant-isolated)."""

    __tablename__ = "client_note"
    __table_args__ = (
        Index("ix_client_note_owner_lead", "owner_id", "lead_id"),
        Index("ix_client_note_lead_created", "lead_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False, index=True)
    note_type = Column(String(24), nullable=False, default="note")  # note | call | whatsapp | meeting | renewal | document
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class ClientChecklist(Base):
    """Role-adaptive checklist per client (documents, onboarding assets, KYC, recalls)."""

    __tablename__ = "client_checklist"
    __table_args__ = (
        Index("ix_client_checklist_owner_status", "owner_id", "status"),
        Index("ix_client_checklist_owner_due", "owner_id", "due_date"),
        Index("ix_client_checklist_lead", "lead_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    category = Column(String(64), nullable=True)
    due_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    status = Column(String(24), nullable=False, default="open")  # open | completed
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)



    items = relationship(
        "ClientChecklistItem",
        back_populates="checklist",
        cascade="all, delete-orphan",
        order_by="ClientChecklistItem.sort_order.asc(), ClientChecklistItem.id.asc()",
    )


class ClientChecklistItem(Base):
    """Individual pending/received/waived item inside a ClientChecklist."""

    __tablename__ = "client_checklist_item"
    __table_args__ = (
        Index("ix_cc_item_checklist", "checklist_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    checklist_id = Column(Integer, ForeignKey("client_checklist.id", ondelete="CASCADE"), nullable=False, index=True)
    label = Column(String(255), nullable=False)
    status = Column(String(24), nullable=False, default="pending")  # pending | received | waived
    received_at = Column(DateTime, nullable=True)
    sort_order = Column(Integer, nullable=False, default=0)

    checklist = relationship("ClientChecklist", back_populates="items")


class SavedCrmTemplate(Base):
    """User-customized, logo/color-branded CRM & Festival email templates."""

    __tablename__ = "crm_saved_template"
    __table_args__ = (
        Index("ix_crm_saved_tpl_owner_cat", "owner_id", "category"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    base_template_key = Column(String(64), nullable=True)
    title = Column(String(160), nullable=False)
    category = Column(String(64), nullable=False, default="Custom")
    fields_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class DateAutomation(Base):
    """Date-triggered enrollment rule (renewals, birthdays, anniversaries, festivals).

    Strictly reuses existing Campaign/Sequence/QueueSlot/PreSendGate machinery:
    it NEVER sends directly and only enrolls eligible leads into an already
    APPROVED target campaign.
    """

    __tablename__ = "crm_date_automation"
    __table_args__ = (
        Index("ix_crm_date_auto_owner_enabled", "owner_id", "enabled"),
        Index("ix_crm_date_auto_campaign", "campaign_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(160), nullable=False)
    # renewal_date | birthday | anniversary | next_followup_date | festival
    trigger_type = Column(String(32), nullable=False)
    # Negative = days before target date (e.g. -30 = 30 days before renewal); 0 = on the day
    days_offset = Column(Integer, nullable=False, default=0)
    # Editable YYYY-MM-DD used when trigger_type == 'festival'
    festival_date = Column(String(10), nullable=True)
    festival_key = Column(String(48), nullable=True)
    repeat_annually = Column(Boolean, nullable=False, default=True)
    tag_filter = Column(String(64), nullable=True)
    stage_filter = Column(String(32), nullable=True)
    # Optional comma-separated country filter (e.g. 'IN', 'US,GB,AU,DE', 'AE,SA')
    country_filter = Column(String(120), nullable=True)
    # Explicit opt-in: defaults False so creating a rule never silently enrolls or sends
    enabled = Column(Boolean, nullable=False, default=False)
    last_run_at = Column(DateTime, nullable=True)
    last_enrolled_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)

    runs = relationship("DateAutomationRun", back_populates="automation", cascade="all, delete-orphan")


class DateAutomationRun(Base):
    """Idempotent audit log preventing duplicate annual/exact enrollments."""

    __tablename__ = "crm_date_automation_run"
    __table_args__ = (
        UniqueConstraint("automation_id", "lead_id", "occurrence_key", name="uq_crm_date_auto_occ"),
        Index("ix_crm_date_auto_run_owner", "owner_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    automation_id = Column(Integer, ForeignKey("crm_date_automation.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    # YYYY-MM-DD of the matched target event occurrence (e.g. '2027-01-31')
    occurrence_key = Column(String(32), nullable=False)
    # enrolled | skipped_unapproved | skipped_suppressed | skipped_duplicate | skipped_opted_out
    status = Column(String(32), nullable=False)
    reason = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)

    automation = relationship("DateAutomation", back_populates="runs")


class TemplateAsset(Base):
    """Persistent uploaded images (logo / hero banner) for CRM Template Studio.

    Stored in PostgreSQL so Render's ephemeral disk never wipes uploaded logos
    or hero banners used inside live sent emails.
    """

    __tablename__ = "crm_template_asset"
    __table_args__ = (
        Index("ix_crm_tpl_asset_owner", "owner_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String(48), unique=True, nullable=False, index=True)
    filename = Column(String(180), nullable=False)
    mime_type = Column(String(64), nullable=False)
    size_bytes = Column(Integer, nullable=False)
    data = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class InboxQuotaReservation(Base):
    """Durable per-inbox send-attempt & rolling 24h UTC quota reservation.

    Shared across ALL campaigns and workers sending through the same inbox.
    Never released on ambiguous network timeouts so uncertain sends stay
    counted and cannot trigger runaway retries or duplicate sends.
    """

    __tablename__ = "inbox_quota_reservation"
    __table_args__ = (
        Index("ix_inbox_quota_res_inbox_reserved", "inbox_id", "reserved_at"),
        Index("ix_inbox_quota_res_slot", "queue_slot_id"),
        Index("ix_inbox_quota_res_status", "inbox_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="SET NULL"), nullable=True, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="SET NULL"), nullable=True, index=True)
    queue_slot_id = Column(Integer, nullable=True)
    sequence_index = Column(Integer, nullable=False, default=0)
    worker_id = Column(String(64), nullable=False, default="worker")
    attempt_number = Column(Integer, nullable=False, default=1)
    # reserved | accepted | rejected | deferred | ambiguous | failed
    status = Column(String(24), nullable=False, default="reserved")
    provider_message_id = Column(String(255), nullable=True, default=None)
    http_status = Column(Integer, nullable=True, default=None)
    error_domain = Column(String(120), nullable=True, default=None)
    error_reason = Column(String(160), nullable=True, default=None)
    error_code = Column(String(80), nullable=True, default=None)
    retry_after_seconds = Column(Integer, nullable=True, default=None)
    reserved_at = Column(DateTime, default=_utcnow, nullable=False, index=True)
    completed_at = Column(DateTime, nullable=True, default=None)


# ---------------------------------------------------------------------------
# Prompt 2: One-Click Outcome Buttons (hash-only tokens, full history)
# ---------------------------------------------------------------------------

class OutcomeToken(Base):
    """Hash-only expiring token bound to (tenant, contact, campaign, message, action)."""

    __tablename__ = "outcome_token"
    __table_args__ = (
        Index("ix_outcome_tok_owner_lead", "owner_id", "lead_id"),
        Index("ix_outcome_tok_expires", "expires_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    token_hash = Column(String(64), unique=True, nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="CASCADE"), nullable=False, index=True)
    email_log_id = Column(Integer, nullable=True, index=True)
    action_set = Column(String(32), nullable=False)   # payment | proposal | sales
    action_key = Column(String(40), nullable=False)   # reported_paid | pay_next_week | ...
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class OutcomeEvent(Base):
    """Immutable outcome history (never treats reported_paid as verified revenue)."""

    __tablename__ = "outcome_event"
    __table_args__ = (
        Index("ix_outcome_ev_owner_action", "owner_id", "action_key"),
        Index("ix_outcome_ev_lead_camp", "lead_id", "campaign_id"),
        UniqueConstraint("token_hash", name="uq_outcome_event_token_hash"),
    )

    id = Column(Integer, primary_key=True, index=True)
    token_hash = Column(String(64), nullable=False)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="CASCADE"), nullable=False, index=True)
    email_log_id = Column(Integer, nullable=True)
    action_set = Column(String(32), nullable=False)
    action_key = Column(String(40), nullable=False)
    # reported | confirmed | rejected
    verification_state = Column(String(24), nullable=False, default="reported")
    note = Column(String(500), nullable=True)
    scheduled_draft_date = Column(String(10), nullable=True)  # YYYY-MM-DD for snooze/check-back
    owner_reviewed_at = Column(DateTime, nullable=True)
    owner_reviewed_by_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class OwnerFollowUpTask(Base):
    """Draft follow-up or owner action task triggered by outcomes or webhooks."""

    __tablename__ = "owner_followup_task"
    __table_args__ = (
        Index("ix_owner_task_owner_status", "owner_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="SET NULL"), nullable=True, index=True)
    task_type = Column(String(40), nullable=False)   # resend_invoice | ask_question | draft_followup | draft_enrolment
    status = Column(String(24), nullable=False, default="draft")  # draft | open | completed | dismissed
    title = Column(String(200), nullable=False)
    details = Column(Text, nullable=True)
    due_date = Column(String(10), nullable=True)  # YYYY-MM-DD
    timezone = Column(String(64), nullable=True)
    invoice_ref = Column(String(128), nullable=True, index=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# Prompt 1: Per-Inbox Circuit Breaker Audit Log
# ---------------------------------------------------------------------------

class CircuitBreakerEvent(Base):
    """Audit trail for circuit-breaker evaluations, trips, and manual resumes."""

    __tablename__ = "circuit_breaker_event"
    __table_args__ = (
        Index("ix_cb_ev_owner_inbox", "owner_id", "inbox_id", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    inbox_id = Column(Integer, ForeignKey("inbox.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(32), nullable=False)  # would_trip_log_only | tripped | manual_resume
    reason = Column(String(500), nullable=False)
    hard_bounces = Column(Integer, nullable=False, default=0)
    sample_size = Column(Integer, nullable=False, default=0)
    limit_errors_60m = Column(Integer, nullable=False, default=0)
    actor_user_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


# ---------------------------------------------------------------------------
# Prompt 4: Inbound Event Triggers (per-tenant HMAC + idempotency + log)
# ---------------------------------------------------------------------------

class TenantWebhookSecret(Base):
    """Per-tenant HMAC-SHA256 signing secret for inbound event triggers."""

    __tablename__ = "tenant_webhook_secret"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    secret_enc = Column(EncryptedText, nullable=False)
    secret_prefix = Column(String(16), nullable=False, default="whsec_")
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    rotated_at = Column(DateTime, nullable=True)


class InboundTriggerEvent(Base):
    """Idempotent delivery log for inbound webhooks (invoice.overdue / payment.succeeded)."""

    __tablename__ = "inbound_trigger_event"
    __table_args__ = (
        UniqueConstraint("owner_id", "event_id", name="uq_inbound_trig_owner_event"),
        Index("ix_inbound_trig_owner_invoice", "owner_id", "invoice_ref"),
    )

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    event_id = Column(String(128), nullable=False)
    event_type = Column(String(64), nullable=False)  # invoice.overdue | payment.succeeded
    invoice_ref = Column(String(128), nullable=False, index=True)
    contact_email = Column(String(255), nullable=False)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="SET NULL"), nullable=True)
    lead_id = Column(Integer, ForeignKey("lead.id", ondelete="SET NULL"), nullable=True)
    # processed | duplicate | ignored_already_paid | rejected_signature | rejected_stale | invalid_schema
    status = Column(String(40), nullable=False, default="processed")
    reason = Column(String(500), nullable=True)
    occurred_at = Column(DateTime, nullable=True)
    received_at = Column(DateTime, default=_utcnow, nullable=False)


# ---------------------------------------------------------------------------
# All-in-One Contact, Support & Feedback Submissions
# ---------------------------------------------------------------------------

class SupportSubmission(Base):
    """Stores contact, support, bug report, billing, and product feedback submissions."""

    __tablename__ = "support_submission"

    id = Column(Integer, primary_key=True, index=True)
    reference_code = Column(String(32), unique=True, nullable=False, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True, index=True)
    category = Column(String(32), nullable=False, index=True)  # contact | support | feedback | bug | billing | security
    name = Column(String(120), nullable=False)
    email = Column(String(255), nullable=False, index=True)
    company = Column(String(120), nullable=True)
    subject = Column(String(200), nullable=False)
    message = Column(Text, nullable=False)
    rating = Column(Integer, nullable=True)  # Optional 1-5 satisfaction score
    improve_areas = Column(JSON, nullable=True)  # List of quick-pick tags
    priority = Column(String(16), nullable=False, default="normal")  # low | normal | high
    page_url = Column(String(500), nullable=True)
    source = Column(String(24), nullable=False, default="marketing")  # marketing | app
    email_delivered = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)


# ---------------------------------------------------------------------------
# Referral, Partner & Shareable Client Report Loops (Additive)
# ---------------------------------------------------------------------------

class ReferralProfile(Base):
    """Per-user unique referral code, powered-by footer preference & partner flag."""

    __tablename__ = "referral_profile"

    id = Column(Integer, primary_key=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    code = Column(String(32), nullable=False, unique=True, index=True)
    show_powered_by = Column(Boolean, nullable=False, default=True)
    is_partner = Column(Boolean, nullable=False, default=False)
    partner_commission_pct = Column(Integer, nullable=False, default=20)
    paypal_payout_email = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class ReferralEvent(Base):
    """Tracks one referred user -> referrer relationship and verified reward grant."""

    __tablename__ = "referral_event"

    id = Column(Integer, primary_key=True, index=True)
    referrer_user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    referred_user_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    referral_code = Column(String(32), nullable=False, index=True)
    # signed_up | qualified_paid | rewarded | voided
    status = Column(String(24), nullable=False, default="signed_up", index=True)
    reward_note = Column(String(300), nullable=True)
    reward_granted_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class SharedCampaignReport(Base):
    """Read-only shareable aggregate campaign report link (ZERO lead PII exposed)."""

    __tablename__ = "shared_campaign_report"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(64), nullable=False, unique=True, index=True)
    owner_id = Column(Integer, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True)
    campaign_id = Column(Integer, ForeignKey("campaign.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)




