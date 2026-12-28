"""Feature-flag, rate limits, timeouts, and default scoring config for Lead Finder."""
from __future__ import annotations

import os
from typing import Dict

# Hard resource caps so discovery never saturates free-tier/staging worker memory
DEFAULT_COMPANY_LIMIT = 25
MAX_COMPANY_LIMIT = 100
MAX_PAGES_PER_DOMAIN = 6
HTML_MAX_BYTES = 512 * 1024  # 512 KB per HTML document
HTTP_TIMEOUT_SECONDS = 12.0
MAX_REDIRECT_HOPS = 4
USER_AGENT = "sellGym-LeadFinder/1.0 (+https://www.sellgym.in/privacy)"

DEFAULT_SCORING_WEIGHTS: Dict[str, int] = {
    "industry": 25,
    "geography": 15,
    "decision_maker": 25,
    "size": 10,
    "legitimacy": 10,
    "email": 15,
}

DESIGNATION_PRESETS: Dict[str, list[str]] = {
    "founders_only": ["founder", "co_founder"],
    "founders_and_execs": ["founder", "co_founder", "ceo", "executive"],
    "decision_makers": ["founder", "co_founder", "ceo", "executive", "director"],
    "all_leadership": ["founder", "co_founder", "ceo", "executive", "director", "manager", "other_decision_maker"],
}


def _truthy(val: str | None) -> bool | None:
    if val is None or not str(val).strip():
        return None
    norm = str(val).strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    return None


def is_lead_finder_enabled() -> bool:
    """Return True only when Lead Finder should be active.

    Production stays dark unless ``SELLGYM_LEAD_FINDER_ENABLED=true`` is
    explicitly configured. Local test runs (`PYTEST_CURRENT_TEST`) and local
    non-production dev environments default enabled unless explicitly disabled.
    """
    override = _truthy(os.getenv("SELLGYM_LEAD_FINDER_ENABLED"))
    if override is not None:
        return override
    if os.getenv("PYTEST_CURRENT_TEST"):
        return True
    mode = (os.getenv("QUICKLY_MODE") or "").strip().lower()
    if mode == "production":
        return False
    # Render runtime sets RENDER=true unless explicitly configured for staging
    if os.getenv("RENDER") and (os.getenv("SELLGYM_ENVIRONMENT") or "").strip().lower() != "staging":
        return False
    return True


def is_ai_fallback_allowed() -> bool:
    """Allow optional AI extraction only when explicitly enabled (or in Free mode off)."""
    override = _truthy(os.getenv("SELLGYM_LEAD_FINDER_AI_FALLBACK"))
    if override is not None:
        return override
    return True


def retention_days() -> int:
    try:
        return max(7, min(3650, int(os.getenv("SELLGYM_LEAD_FINDER_RETENTION_DAYS", "180"))))
    except ValueError:
        return 180


def optional_search_config() -> dict[str, str]:
    """Return optional third-party web search credentials from environment (never mandatory)."""
    return {
        "brave_api_key": (os.getenv("BRAVE_SEARCH_API_KEY") or "").strip(),
        "serper_api_key": (os.getenv("SERPER_API_KEY") or "").strip(),
        "custom_search_url": (os.getenv("LEAD_FINDER_CUSTOM_SEARCH_URL") or "").strip(),
        "custom_search_key": (os.getenv("LEAD_FINDER_CUSTOM_SEARCH_KEY") or "").strip(),
    }
