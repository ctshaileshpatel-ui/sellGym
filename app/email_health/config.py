"""Feature flags, TTLs, thresholds, and risk policies for Email Health."""
from __future__ import annotations

import os


def _truthy(val: str | None) -> bool | None:
    if val is None or not str(val).strip():
        return None
    norm = str(val).strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    return None


def _int_env(name: str, default: int, *, minimum: int = 1, maximum: int = 100000) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(minimum, min(maximum, int(str(raw).strip())))
    except ValueError:
        return default


def is_email_health_enabled() -> bool:
    override = _truthy(os.getenv("EMAIL_HEALTH_ENABLED"))
    return True if override is None else override


def is_pre_send_enforcement_enabled() -> bool:
    """Controlled feature flag for strict pre-send enforcement.

    Read-only auditing is always active; confirmed hard-bounced, unsubscribed,
    suppressed, and invalid prospects are always blocked when enforcement is
    enabled. Defaults to False so rollout starts safely in audit mode unless
    explicitly enabled via ``EMAIL_HEALTH_PRE_SEND_ENFORCE=true``.
    """
    override = _truthy(os.getenv("EMAIL_HEALTH_PRE_SEND_ENFORCE"))
    return False if override is None else override


def catch_all_policy() -> str:
    """Policy for CATCH_ALL recipients: allow_warn | hold | block."""
    raw = (os.getenv("EMAIL_HEALTH_CATCH_ALL_POLICY") or "allow_warn").strip().lower()
    return raw if raw in ("allow_warn", "hold", "block") else "allow_warn"


def unknown_policy() -> str:
    """Policy for UNKNOWN recipients: allow_warn | hold | block."""
    raw = (os.getenv("EMAIL_HEALTH_UNKNOWN_POLICY") or "allow_warn").strip().lower()
    return raw if raw in ("allow_warn", "hold", "block") else "allow_warn"


def validation_ttl_hours() -> int:
    return _int_env("EMAIL_HEALTH_VALIDATION_TTL_HOURS", 168, minimum=1, maximum=24 * 365)


def temporary_retry_ttl_minutes() -> int:
    return _int_env("EMAIL_HEALTH_TEMP_RETRY_TTL_MINUTES", 30, minimum=5, maximum=24 * 60)


def dns_cache_ttl_hours() -> int:
    return _int_env("EMAIL_HEALTH_DNS_CACHE_TTL_HOURS", 24, minimum=1, maximum=24 * 30)


def inbox_pause_failure_threshold() -> int:
    """Repeated permanent/auth failures required before recommending/pausing an inbox."""
    return _int_env("EMAIL_HEALTH_INBOX_PAUSE_THRESHOLD", 5, minimum=2, maximum=100)


def max_dns_concurrency() -> int:
    return _int_env("EMAIL_HEALTH_DNS_CONCURRENCY", 10, minimum=1, maximum=50)
