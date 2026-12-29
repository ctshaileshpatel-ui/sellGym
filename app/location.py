"""Deterministic prospect country, region, city & IANA timezone resolution."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from zoneinfo import ZoneInfo

@dataclass
class ResolvedLocation:
    country_code: Optional[str] = None
    country_name: Optional[str] = None
    region: Optional[str] = None
    city: Optional[str] = None
    iana_timezone: Optional[str] = None
    timezone_confidence: str = "unknown"  # high | medium | low | unknown
    location_evidence_url: Optional[str] = None
    evidence_snippet: Optional[str] = None


# Single-timezone sovereign country defaults (verified IANA zones)
COUNTRY_TZ_DEFAULTS: dict[str, tuple[str, str, str]] = {
    # code -> (Country Name, IANA Zone, default_confidence)
    "IN": ("India", "Asia/Kolkata", "high"),
    "AE": ("United Arab Emirates", "Asia/Dubai", "high"),
    "GB": ("United Kingdom", "Europe/London", "high"),
    "UK": ("United Kingdom", "Europe/London", "high"),
    "DE": ("Germany", "Europe/Berlin", "high"),
    "FR": ("France", "Europe/Paris", "high"),
    "NL": ("Netherlands", "Europe/Amsterdam", "high"),
    "SG": ("Singapore", "Asia/Singapore", "high"),
    "JP": ("Japan", "Asia/Tokyo", "high"),
    "IL": ("Israel", "Asia/Jerusalem", "high"),
    "SA": ("Saudi Arabia", "Asia/Riyadh", "high"),
    "QA": ("Qatar", "Asia/Qatar", "high"),
    "IE": ("Ireland", "Europe/Dublin", "high"),
    "CH": ("Switzerland", "Europe/Zurich", "high"),
    "AT": ("Austria", "Europe/Vienna", "high"),
    "SE": ("Sweden", "Europe/Stockholm", "high"),
    "NZ": ("New Zealand", "Pacific/Auckland", "high"),
}

COUNTRY_ALIASES: dict[str, str] = {
    "india": "IN",
    "bharat": "IN",
    "in": "IN",
    "ind": "IN",
    "united states": "US",
    "united states of america": "US",
    "usa": "US",
    "u.s.a.": "US",
    "u.s.": "US",
    "us": "US",
    "united arab emirates": "AE",
    "uae": "AE",
    "u.a.e.": "AE",
    "ae": "AE",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "england": "GB",
    "gb": "GB",
    "germany": "DE",
    "deutschland": "DE",
    "de": "DE",
    "canada": "CA",
    "ca": "CA",
    "australia": "AU",
    "au": "AU",
    "singapore": "SG",
    "sg": "SG",
    "france": "FR",
    "fr": "FR",
    "netherlands": "NL",
    "nl": "NL",
    "switzerland": "CH",
    "ch": "CH",
    "saudi arabia": "SA",
    "sa": "SA",
}

US_STATE_TIMEZONE: dict[str, str] = {
    # Eastern
    "NY": "America/New_York", "NEW YORK": "America/New_York",
    "NJ": "America/New_York", "NEW JERSEY": "America/New_York",
    "MA": "America/New_York", "MASSACHUSETTS": "America/New_York",
    "PA": "America/New_York", "PENNSYLVANIA": "America/New_York",
    "VA": "America/New_York", "VIRGINIA": "America/New_York",
    "NC": "America/New_York", "NORTH CAROLINA": "America/New_York",
    "SC": "America/New_York", "SOUTH CAROLINA": "America/New_York",
    "GA": "America/New_York", "GEORGIA": "America/New_York",
    "FL": "America/New_York", "FLORIDA": "America/New_York",
    "OH": "America/New_York", "OHIO": "America/New_York",
    "MI": "America/New_York", "MICHIGAN": "America/New_York",
    "CT": "America/New_York", "CONNECTICUT": "America/New_York",
    "MD": "America/New_York", "MARYLAND": "America/New_York",
    "DE": "America/New_York", "DELAWARE": "America/New_York",
    "DC": "America/New_York", "WASHINGTON DC": "America/New_York",
    # Central
    "IL": "America/Chicago", "ILLINOIS": "America/Chicago",
    "TX": "America/Chicago", "TEXAS": "America/Chicago",
    "MN": "America/Chicago", "MINNESOTA": "America/Chicago",
    "WI": "America/Chicago", "WISCONSIN": "America/Chicago",
    "MO": "America/Chicago", "MISSOURI": "America/Chicago",
    "TN": "America/Chicago", "TENNESSEE": "America/Chicago",
    "LA": "America/Chicago", "LOUISIANA": "America/Chicago",
    "AL": "America/Chicago", "ALABAMA": "America/Chicago",
    "IA": "America/Chicago", "IOWA": "America/Chicago",
    "OK": "America/Chicago", "OKLAHOMA": "America/Chicago",
    "KS": "America/Chicago", "KANSAS": "America/Chicago",
    # Mountain
    "CO": "America/Denver", "COLORADO": "America/Denver",
    "UT": "America/Denver", "UTAH": "America/Denver",
    "NM": "America/Denver", "NEW MEXICO": "America/Denver",
    "WY": "America/Denver", "WYOMING": "America/Denver",
    "MT": "America/Denver", "MONTANA": "America/Denver",
    "ID": "America/Denver", "IDAHO": "America/Denver",
    "AZ": "America/Phoenix", "ARIZONA": "America/Phoenix",  # No DST
    # Pacific
    "CA": "America/Los_Angeles", "CALIFORNIA": "America/Los_Angeles",
    "WA": "America/Los_Angeles", "WASHINGTON": "America/Los_Angeles",
    "OR": "America/Los_Angeles", "OREGON": "America/Los_Angeles",
    "NV": "America/Los_Angeles", "NEVADA": "America/Los_Angeles",
    # Alaska / Hawaii
    "AK": "America/Anchorage", "ALASKA": "America/Anchorage",
    "HI": "Pacific/Honolulu", "HAWAII": "Pacific/Honolulu",
}

US_CITY_TIMEZONE: dict[str, tuple[str, str]] = {
    "new york": ("NY", "America/New_York"),
    "manhattan": ("NY", "America/New_York"),
    "brooklyn": ("NY", "America/New_York"),
    "boston": ("MA", "America/New_York"),
    "atlanta": ("GA", "America/New_York"),
    "miami": ("FL", "America/New_York"),
    "chicago": ("IL", "America/Chicago"),
    "austin": ("TX", "America/Chicago"),
    "dallas": ("TX", "America/Chicago"),
    "houston": ("TX", "America/Chicago"),
    "denver": ("CO", "America/Denver"),
    "phoenix": ("AZ", "America/Phoenix"),
    "salt lake city": ("UT", "America/Denver"),
    "san francisco": ("CA", "America/Los_Angeles"),
    "los angeles": ("CA", "America/Los_Angeles"),
    "san diego": ("CA", "America/Los_Angeles"),
    "san jose": ("CA", "America/Los_Angeles"),
    "seattle": ("WA", "America/Los_Angeles"),
}

INDIA_CITIES = {
    "bengaluru", "bangalore", "mumbai", "delhi", "new delhi", "gurugram", "gurgaon",
    "noida", "hyderabad", "pune", "chennai", "ahmedabad", "kolkata", "jaipur", "surat",
}
UAE_CITIES = {"dubai", "abu dhabi", "sharjah", "ajman", "ras al khaimah"}

CA_PROVINCE_TZ: dict[str, str] = {
    "ON": "America/Toronto", "ONTARIO": "America/Toronto",
    "QC": "America/Toronto", "QUEBEC": "America/Toronto",
    "BC": "America/Vancouver", "BRITISH COLUMBIA": "America/Vancouver",
    "AB": "America/Edmonton", "ALBERTA": "America/Edmonton",
}

AU_STATE_TZ: dict[str, str] = {
    "NSW": "Australia/Sydney", "VIC": "Australia/Melbourne",
    "QLD": "Australia/Brisbane", "WA": "Australia/Perth", "SA": "Australia/Adelaide",
}


def is_valid_iana_timezone(tz_name: Optional[str]) -> bool:
    if not tz_name or not str(tz_name).strip():
        return False
    try:
        ZoneInfo(str(tz_name).strip())
        return True
    except Exception:
        return False


def _normalize_country_code(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = re.sub(r"\s+", " ", str(raw).strip().lower())
    if s in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[s]
    up = str(raw).strip().upper()
    if len(up) == 2 and up in COUNTRY_TZ_DEFAULTS:
        return "GB" if up == "UK" else up
    if up in ("US", "CA", "AU"):
        return up
    return None


def resolve_country_and_timezone(
    *,
    explicit_country: Optional[str] = None,
    explicit_region: Optional[str] = None,
    explicit_city: Optional[str] = None,
    address_text: Optional[str] = None,
    evidence_url: Optional[str] = None,
) -> ResolvedLocation:
    """Resolve country, region, city & IANA timezone strictly from location evidence (never TLD)."""
    country_code = _normalize_country_code(explicit_country)
    region = explicit_region.strip() if explicit_region else None
    city = explicit_city.strip() if explicit_city else None
    snippet_parts: list[str] = []

    blob = " ".join(p for p in [explicit_city, explicit_region, explicit_country, address_text] if p).strip()
    blob_low = blob.lower()

    # Parse structured address text when explicit fields are incomplete
    if address_text and not country_code:
        # Check US "City, ST 12345" or explicit country words
        m_us = re.search(r"\b([A-Za-z\s]{2,25}),\s*([A-Z]{2})\s+\d{5}(?:-\d{4})?\b", address_text)
        if m_us and m_us.group(2) in US_STATE_TIMEZONE:
            country_code = "US"
            city = city or m_us.group(1).strip()
            region = region or m_us.group(2)
            snippet_parts.append(f"Address US ZIP match: {m_us.group(0)}")

    if not country_code and blob:
        # India PIN code (6 digits e.g. 560001 / 400001) or known India city + explicit keyword
        for alias, code in COUNTRY_ALIASES.items():
            if len(alias) >= 3 and re.search(rf"\b{re.escape(alias)}\b", blob_low):
                country_code = code
                snippet_parts.append(f"Matched location term '{alias}'")
                break

    if not country_code and city and city.lower() in INDIA_CITIES:
        country_code = "IN"
        snippet_parts.append(f"Matched city '{city}' (India)")
    if not country_code and city and city.lower() in UAE_CITIES:
        country_code = "AE"
        snippet_parts.append(f"Matched city '{city}' (UAE)")
    if not country_code and city and city.lower() in US_CITY_TIMEZONE:
        st, _ = US_CITY_TIMEZONE[city.lower()]
        country_code = "US"
        region = region or st
        snippet_parts.append(f"Matched city '{city}, {st}' (US)")

    if not country_code and blob_low:
        for ic in INDIA_CITIES:
            if re.search(rf"\b{re.escape(ic)}\b", blob_low):
                country_code = "IN"
                city = city or ic.title()
                snippet_parts.append(f"Matched India city '{ic}'")
                break
        if not country_code:
            for uc in UAE_CITIES:
                if re.search(rf"\b{re.escape(uc)}\b", blob_low):
                    country_code = "AE"
                    city = city or uc.title()
                    snippet_parts.append(f"Matched UAE city '{uc}'")
                    break
        if not country_code:
            for usc, (st, _) in US_CITY_TIMEZONE.items():
                if re.search(rf"\b{re.escape(usc)}\b", blob_low):
                    country_code = "US"
                    city = city or usc.title()
                    region = region or st
                    snippet_parts.append(f"Matched US city '{usc}'")
                    break

    if not country_code:
        return ResolvedLocation(
            country_code=None,
            country_name=explicit_country.strip() if explicit_country else None,
            region=region,
            city=city,
            iana_timezone=None,
            timezone_confidence="unknown",
            location_evidence_url=evidence_url,
            evidence_snippet="Location uncertain — marked unknown rather than guessing from domain TLD",
        )

    # Resolve IANA timezone for normalized country_code
    if country_code in COUNTRY_TZ_DEFAULTS:
        cname, tz, conf = COUNTRY_TZ_DEFAULTS[country_code]
        return ResolvedLocation(
            country_code=country_code,
            country_name=cname,
            region=region,
            city=city,
            iana_timezone=tz,
            timezone_confidence=conf,
            location_evidence_url=evidence_url,
            evidence_snippet="; ".join(snippet_parts) or f"Country {cname} ({country_code})",
        )

    if country_code == "US":
        tz = None
        conf = "low"
        if region and region.strip().upper() in US_STATE_TIMEZONE:
            tz = US_STATE_TIMEZONE[region.strip().upper()]
            conf = "high"
        elif city and city.strip().lower() in US_CITY_TIMEZONE:
            st, tz = US_CITY_TIMEZONE[city.strip().lower()]
            region = region or st
            conf = "high"
        else:
            # Check address_text for ", ST " state abbreviation
            if address_text:
                st_m = re.search(r",\s*([A-Z]{2})\b", address_text)
                if st_m and st_m.group(1) in US_STATE_TIMEZONE:
                    region = region or st_m.group(1)
                    tz = US_STATE_TIMEZONE[st_m.group(1)]
                    conf = "high"
        return ResolvedLocation(
            country_code="US",
            country_name="United States",
            region=region,
            city=city,
            iana_timezone=tz,
            timezone_confidence=conf if tz else "unknown",
            location_evidence_url=evidence_url,
            evidence_snippet="; ".join(snippet_parts) or ("United States (state/city timezone resolved)" if tz else "United States (state/city unknown for multi-TZ country)"),
        )

    if country_code == "CA":
        tz = CA_PROVINCE_TZ.get((region or "").strip().upper())
        return ResolvedLocation(
            country_code="CA",
            country_name="Canada",
            region=region,
            city=city,
            iana_timezone=tz,
            timezone_confidence="high" if tz else "unknown",
            location_evidence_url=evidence_url,
            evidence_snippet="; ".join(snippet_parts) or "Canada",
        )

    if country_code == "AU":
        tz = AU_STATE_TZ.get((region or "").strip().upper())
        return ResolvedLocation(
            country_code="AU",
            country_name="Australia",
            region=region,
            city=city,
            iana_timezone=tz,
            timezone_confidence="high" if tz else "unknown",
            location_evidence_url=evidence_url,
            evidence_snippet="; ".join(snippet_parts) or "Australia",
        )

    return ResolvedLocation(
        country_code=country_code,
        country_name=explicit_country,
        region=region,
        city=city,
        iana_timezone=None,
        timezone_confidence="unknown",
        location_evidence_url=evidence_url,
    )


def resolve_effective_lead_timezone(campaign, lead=None) -> Optional[str]:
    """Return the effective IANA timezone string for scheduling/sending a lead.

    - Default/legacy campaigns (``schedule_mode != "prospect_local_timezone"``):
      always returns ``campaign.timezone`` (unchanged behavior).
    - Prospect-local campaigns (``schedule_mode == "prospect_local_timezone"``):
      uses ``lead.timezone`` if valid, else deterministically resolves from
      ``lead`` country/region/city/custom_data metadata (never guessing from
      email TLD), and falls back to ``campaign.fallback_timezone`` -> ``campaign.timezone`` -> ``"UTC"``.
    """
    camp_tz = getattr(campaign, "timezone", None) if campaign is not None else None
    mode = (getattr(campaign, "schedule_mode", None) or "sender_timezone").strip().lower()
    if mode != "prospect_local_timezone":
        return camp_tz

    if lead is not None:
        lead_tz = getattr(lead, "timezone", None)
        if lead_tz and is_valid_iana_timezone(lead_tz):
            return lead_tz
        custom = getattr(lead, "custom_data", None) or {}
        if isinstance(custom, dict):
            custom_tz = custom.get("timezone") or custom.get("iana_timezone")
            if custom_tz and is_valid_iana_timezone(custom_tz):
                return custom_tz
        resolved = resolve_country_and_timezone(
            explicit_country=getattr(lead, "country_name", None)
            or getattr(lead, "country_code", None)
            or (custom.get("country") if isinstance(custom, dict) else None),
            explicit_region=getattr(lead, "region", None)
            or (custom.get("state") or custom.get("region") if isinstance(custom, dict) else None),
            explicit_city=getattr(lead, "city", None)
            or (custom.get("city") if isinstance(custom, dict) else None),
            address_text=(custom.get("location") or custom.get("address") if isinstance(custom, dict) else None),
        )
        if resolved.iana_timezone and is_valid_iana_timezone(resolved.iana_timezone):
            return resolved.iana_timezone

    fallback_tz = getattr(campaign, "fallback_timezone", None) if campaign is not None else None
    if fallback_tz and is_valid_iana_timezone(fallback_tz):
        return fallback_tz
    if camp_tz and is_valid_iana_timezone(camp_tz):
        return camp_tz
    return "UTC"
