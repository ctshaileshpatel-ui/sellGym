"""Modular Company Discovery Providers (Free public sources + Optional web search)."""
from __future__ import annotations

import datetime as dt
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import quote_plus

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.lead_finder.config import HTTP_TIMEOUT_SECONDS, USER_AGENT, optional_search_config
from app.lead_finder.queries import GeneratedQueryPlan
from app.lead_finder.security import normalize_domain, normalize_website_url
from app.models import DiscoveryProvider
from app.time import utcnow

log = logging.getLogger("quickly.lead_finder.providers")


@dataclass
class CompanyCandidate:
    """Normalized company discovery candidate with exact source provenance."""

    name: str
    domain: str
    website_url: str
    industry: Optional[str] = None
    sub_industry: Optional[str] = None
    company_type: Optional[str] = None
    country: Optional[str] = None
    state: Optional[str] = None
    city: Optional[str] = None
    address: Optional[str] = None
    employee_estimate: Optional[int] = None
    description: Optional[str] = None
    source_provider: str = ""
    source_url: str = ""
    source_license: str = ""
    source_snippet: str = ""
    seed_people: list[dict[str, Any]] = field(default_factory=list)


PROVIDER_CATALOG: list[dict[str, Any]] = [
    {
        "provider_key": "user_seed",
        "display_name": "Domain & CSV Seed Input",
        "tier": "free",
        "daily_limit": 5000,
        "monthly_limit": 50000,
        "license": "User-supplied data",
    },
    {
        "provider_key": "wikidata",
        "display_name": "Wikidata Public Company Graph",
        "tier": "free",
        "daily_limit": 500,
        "monthly_limit": 10000,
        "license": "CC0 1.0 Public Domain",
    },
    {
        "provider_key": "osm_overpass",
        "display_name": "OpenStreetMap Business Directory (Overpass)",
        "tier": "free",
        "daily_limit": 200,
        "monthly_limit": 4000,
        "license": "ODbL 1.0 (OpenStreetMap contributors)",
    },
    {
        "provider_key": "brave_search",
        "display_name": "Brave Web Search API (Optional)",
        "tier": "optional",
        "daily_limit": 200,
        "monthly_limit": 2000,
        "license": "Third-party search index",
    },
    {
        "provider_key": "serper_search",
        "display_name": "Serper Web Search API (Optional)",
        "tier": "optional",
        "daily_limit": 200,
        "monthly_limit": 2500,
        "license": "Third-party search index",
    },
]


class BaseDiscoveryProvider(ABC):
    provider_key: str
    display_name: str
    tier: str
    license: str

    def is_configured(self) -> bool:
        return True

    @abstractmethod
    async def discover(
        self,
        plan: GeneratedQueryPlan,
        *,
        limit: int = 25,
        seed_domains: list[str] | None = None,
        seed_rows: list[dict[str, Any]] | None = None,
        client: Optional[httpx.AsyncClient] = None,
    ) -> list[CompanyCandidate]:
        """Return candidate companies matching the query plan."""


class UserSeedCompanyProvider(BaseDiscoveryProvider):
    provider_key = "user_seed"
    display_name = "Domain & CSV Seed Input"
    tier = "free"
    license = "User-supplied data"

    async def discover(
        self,
        plan: GeneratedQueryPlan,
        *,
        limit: int = 25,
        seed_domains: list[str] | None = None,
        seed_rows: list[dict[str, Any]] | None = None,
        client: Optional[httpx.AsyncClient] = None,
    ) -> list[CompanyCandidate]:
        out: list[CompanyCandidate] = []
        seen_domains: set[str] = set()

        for row in seed_rows or []:
            raw_url = row.get("website") or row.get("website_url") or row.get("domain") or ""
            domain = normalize_domain(raw_url)
            website = normalize_website_url(raw_url or domain)
            if not domain or not website or domain in seen_domains:
                continue
            seen_domains.add(domain)
            seed_people = []
            if row.get("person_name") or row.get("contact_name"):
                seed_people.append(
                    {
                        "full_name": str(row.get("person_name") or row.get("contact_name")).strip(),
                        "title_raw": str(row.get("title") or "").strip(),
                        "email": str(row.get("email") or "").strip().lower() or None,
                    }
                )
            elif row.get("email"):
                seed_people.append(
                    {
                        "full_name": "",
                        "title_raw": str(row.get("title") or "").strip(),
                        "email": str(row.get("email")).strip().lower(),
                    }
                )
            out.append(
                CompanyCandidate(
                    name=str(row.get("company") or row.get("name") or domain).strip(),
                    domain=domain,
                    website_url=website,
                    industry=row.get("industry"),
                    country=row.get("country"),
                    state=row.get("state"),
                    city=row.get("city"),
                    source_provider=self.provider_key,
                    source_url=website,
                    source_license=self.license,
                    source_snippet=f"User seed record for {domain}",
                    seed_people=seed_people,
                )
            )
            if len(out) >= limit:
                return out

        for raw in seed_domains or []:
            domain = normalize_domain(raw)
            website = normalize_website_url(raw if "://" in str(raw) else domain)
            if not domain or not website or domain in seen_domains:
                continue
            seen_domains.add(domain)
            out.append(
                CompanyCandidate(
                    name=domain,
                    domain=domain,
                    website_url=website,
                    source_provider=self.provider_key,
                    source_url=website,
                    source_license=self.license,
                    source_snippet=f"Seed domain {domain}",
                )
            )
            if len(out) >= limit:
                break
        return out


class WikidataPublicRegistryProvider(BaseDiscoveryProvider):
    """Free CC0 public organization lookup using Wikidata MediaWiki search + entity claims."""

    provider_key = "wikidata"
    display_name = "Wikidata Public Company Graph"
    tier = "free"
    license = "CC0 1.0 Public Domain"
    API_URL = "https://www.wikidata.org/w/api.php"

    async def discover(
        self,
        plan: GeneratedQueryPlan,
        *,
        limit: int = 25,
        seed_domains: list[str] | None = None,
        seed_rows: list[dict[str, Any]] | None = None,
        client: Optional[httpx.AsyncClient] = None,
    ) -> list[CompanyCandidate]:
        queries = plan.search_queries[:3] or ["software company"]
        own_client = client is None
        if own_client:
            client = httpx.AsyncClient(
                timeout=HTTP_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            )
        results: list[CompanyCandidate] = []
        seen_domains: set[str] = set()
        entity_ids: list[str] = []
        labels_by_id: dict[str, dict[str, str]] = {}
        try:
            for q in queries:
                resp = await client.get(
                    self.API_URL,
                    params={
                        "action": "wbsearchentities",
                        "search": q,
                        "language": "en",
                        "format": "json",
                        "type": "item",
                        "limit": min(15, max(5, limit)),
                    },
                    timeout=HTTP_TIMEOUT_SECONDS,
                )
                if resp.status_code != 200:
                    continue
                payload = resp.json()
                for item in payload.get("search", []):
                    qid = item.get("id")
                    if qid and qid not in labels_by_id:
                        entity_ids.append(qid)
                        labels_by_id[qid] = {
                            "label": str(item.get("label") or "").strip(),
                            "description": str(item.get("description") or "").strip(),
                        }
                if len(entity_ids) >= limit * 2:
                    break

            if not entity_ids:
                return []

            # Fetch entity claims (P856 official website, P1128 employees) in chunks of 25
            for start in range(0, min(len(entity_ids), 50), 25):
                batch_ids = entity_ids[start : start + 25]
                resp = await client.get(
                    self.API_URL,
                    params={
                        "action": "wbgetentities",
                        "ids": "|".join(batch_ids),
                        "props": "claims|labels|descriptions",
                        "languages": "en",
                        "format": "json",
                    },
                    timeout=HTTP_TIMEOUT_SECONDS,
                )
                if resp.status_code != 200:
                    continue
                entities = (resp.json() or {}).get("entities", {})
                for qid, ent in entities.items():
                    claims = ent.get("claims") or {}
                    website_claims = claims.get("P856") or []
                    if not website_claims:
                        continue
                    raw_site = ""
                    for wc in website_claims:
                        val = ((wc.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                        if isinstance(val, str) and val.startswith(("http://", "https://")):
                            raw_site = val
                            break
                    if not raw_site:
                        continue
                    domain = normalize_domain(raw_site)
                    website = normalize_website_url(raw_site)
                    if not domain or not website or domain in seen_domains:
                        continue
                    seen_domains.add(domain)

                    label = (
                        ((ent.get("labels") or {}).get("en") or {}).get("value")
                        or labels_by_id.get(qid, {}).get("label")
                        or domain
                    )
                    desc = (
                        ((ent.get("descriptions") or {}).get("en") or {}).get("value")
                        or labels_by_id.get(qid, {}).get("description")
                        or ""
                    )
                    emp_est = None
                    emp_claims = claims.get("P1128") or []
                    if emp_claims:
                        try:
                            amt = ((emp_claims[0].get("mainsnak") or {}).get("datavalue") or {}).get("value", {}).get("amount")
                            if amt is not None:
                                emp_est = int(abs(float(str(amt))))
                        except Exception:
                            emp_est = None

                    results.append(
                        CompanyCandidate(
                            name=str(label).strip(),
                            domain=domain,
                            website_url=website,
                            description=desc or None,
                            employee_estimate=emp_est,
                            source_provider=self.provider_key,
                            source_url=f"https://www.wikidata.org/wiki/{qid}",
                            source_license=self.license,
                            source_snippet=f"Wikidata {qid}: {label} ({desc[:120]})".strip(),
                        )
                    )
                    if len(results) >= limit:
                        return results
            return results
        finally:
            if own_client:
                await client.aclose()


class OpenStreetMapProvider(BaseDiscoveryProvider):
    """Free OpenStreetMap Nominatim + Overpass business directory (respects ODbL)."""

    provider_key = "osm_overpass"
    display_name = "OpenStreetMap Business Directory (Overpass)"
    tier = "free"
    license = "ODbL 1.0 (OpenStreetMap contributors)"
    NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
    OVERPASS_URL = "https://overpass-api.de/api/interpreter"

    async def discover(
        self,
        plan: GeneratedQueryPlan,
        *,
        limit: int = 25,
        seed_domains: list[str] | None = None,
        seed_rows: list[dict[str, Any]] | None = None,
        client: Optional[httpx.AsyncClient] = None,
    ) -> list[CompanyCandidate]:
        loc = plan.location_terms[0] if plan.location_terms else ""
        if not loc:
            return []
        own_client = client is None
        if own_client:
            client = httpx.AsyncClient(
                timeout=HTTP_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            )
        results: list[CompanyCandidate] = []
        seen_domains: set[str] = set()
        try:
            # Step 1: Resolve location bounding box via Nominatim
            geo_resp = await client.get(
                self.NOMINATIM_URL,
                params={"q": loc, "format": "jsonv2", "limit": 1},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if geo_resp.status_code != 200:
                return []
            geo_items = geo_resp.json() or []
            if not geo_items:
                return []
            bbox = geo_items[0].get("boundingbox")  # [south, north, west, east]
            if not bbox or len(bbox) != 4:
                return []
            south, north, west, east = bbox

            # Step 2: Query OSM nodes/ways with website or contact:website in bbox
            overpass_ql = (
                f'[out:json][timeout:10];'
                f'(node["name"]["website"]({south},{west},{north},{east});'
                f'way["name"]["website"]({south},{west},{north},{east}););'
                f'out center {min(60, max(15, limit * 2))};'
            )
            ov_resp = await client.post(
                self.OVERPASS_URL,
                data={"data": overpass_ql},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
            if ov_resp.status_code != 200:
                return []
            elements = (ov_resp.json() or {}).get("elements") or []
            kw_lower = [k.lower() for k in plan.entity_terms]

            for el in elements:
                tags = el.get("tags") or {}
                name = str(tags.get("name") or "").strip()
                raw_site = str(tags.get("website") or tags.get("contact:website") or "").strip()
                if not name or not raw_site:
                    continue
                domain = normalize_domain(raw_site)
                website = normalize_website_url(raw_site)
                if not domain or not website or domain in seen_domains:
                    continue

                blob = " ".join(
                    str(v)
                    for k, v in tags.items()
                    if k in ("name", "office", "craft", "shop", "amenity", "description", "industry")
                ).lower()
                if kw_lower and not any(k in blob for k in kw_lower):
                    # Keep general offices if office tag matches when entity_terms are broad
                    if not tags.get("office"):
                        continue

                seen_domains.add(domain)
                city = tags.get("addr:city") or None
                country = tags.get("addr:country") or None
                state = tags.get("addr:state") or None
                street = " ".join(
                    p for p in [tags.get("addr:housenumber"), tags.get("addr:street")] if p
                ).strip()
                results.append(
                    CompanyCandidate(
                        name=name,
                        domain=domain,
                        website_url=website,
                        industry=tags.get("office") or tags.get("industry") or tags.get("craft"),
                        city=city,
                        state=state,
                        country=country,
                        address=street or None,
                        description=tags.get("description"),
                        source_provider=self.provider_key,
                        source_url=f"https://www.openstreetmap.org/{el.get('type', 'node')}/{el.get('id')}",
                        source_license=self.license,
                        source_snippet=f"OSM {el.get('type')}/{el.get('id')}: {name} ({website})",
                    )
                )
                if len(results) >= limit:
                    break
            return results
        finally:
            if own_client:
                await client.aclose()


class OptionalWebSearchProvider(BaseDiscoveryProvider):
    """Conditional API-key web search provider (Brave / Serper). Skipped if unconfigured."""

    tier = "optional"
    license = "Third-party search index"

    def __init__(self, variant: str = "brave_search"):
        self.provider_key = variant
        self.display_name = (
            "Brave Web Search API (Optional)"
            if variant == "brave_search"
            else "Serper Web Search API (Optional)"
        )

    def is_configured(self) -> bool:
        cfg = optional_search_config()
        if self.provider_key == "brave_search":
            return bool(cfg["brave_api_key"])
        if self.provider_key == "serper_search":
            return bool(cfg["serper_api_key"])
        return False

    async def discover(
        self,
        plan: GeneratedQueryPlan,
        *,
        limit: int = 25,
        seed_domains: list[str] | None = None,
        seed_rows: list[dict[str, Any]] | None = None,
        client: Optional[httpx.AsyncClient] = None,
    ) -> list[CompanyCandidate]:
        if not self.is_configured():
            return []
        cfg = optional_search_config()
        own_client = client is None
        if own_client:
            client = httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS)
        results: list[CompanyCandidate] = []
        seen_domains: set[str] = set()
        try:
            for q in plan.search_queries[:3]:
                if self.provider_key == "brave_search":
                    resp = await client.get(
                        "https://api.search.brave.com/res/v1/web/search",
                        params={"q": q, "count": min(20, limit)},
                        headers={"X-Subscription-Token": cfg["brave_api_key"], "Accept": "application/json"},
                    )
                    if resp.status_code != 200:
                        continue
                    rows = ((resp.json() or {}).get("web") or {}).get("results") or []
                    items = [
                        (r.get("title", ""), r.get("url", ""), r.get("description", ""))
                        for r in rows
                    ]
                else:
                    resp = await client.post(
                        "https://google.serper.dev/search",
                        json={"q": q, "num": min(20, limit)},
                        headers={"X-API-KEY": cfg["serper_api_key"]},
                    )
                    if resp.status_code != 200:
                        continue
                    rows = (resp.json() or {}).get("organic") or []
                    items = [
                        (r.get("title", ""), r.get("link", ""), r.get("snippet", ""))
                        for r in rows
                    ]

                for title, raw_url, snippet in items:
                    domain = normalize_domain(raw_url)
                    website = normalize_website_url(raw_url)
                    if not domain or not website or domain in seen_domains:
                        continue
                    # Skip noisy directories/social aggregators
                    if any(
                        noisy in domain
                        for noisy in (
                            "linkedin.com",
                            "facebook.com",
                            "wikipedia.org",
                            "crunchbase.com",
                            "g2.com",
                            "clutch.co",
                            "youtube.com",
                        )
                    ):
                        continue
                    seen_domains.add(domain)
                    clean_name = title.split(" - ")[0].split(" | ")[0].strip() or domain
                    results.append(
                        CompanyCandidate(
                            name=clean_name[:200],
                            domain=domain,
                            website_url=website,
                            description=snippet[:400] if snippet else None,
                            source_provider=self.provider_key,
                            source_url=raw_url,
                            source_license=self.license,
                            source_snippet=f"Query '{q}': {title[:120]}",
                        )
                    )
                    if len(results) >= limit:
                        return results
            return results
        finally:
            if own_client:
                await client.aclose()


def build_providers(source_mode: str = "free") -> list[BaseDiscoveryProvider]:
    """Return ordered list of providers respecting Free Mode vs Optional Provider Mode."""
    providers: list[BaseDiscoveryProvider] = [
        UserSeedCompanyProvider(),
        WikidataPublicRegistryProvider(),
        OpenStreetMapProvider(),
    ]
    if source_mode == "optional_provider":
        for variant in ("brave_search", "serper_search"):
            p = OptionalWebSearchProvider(variant)
            if p.is_configured():
                providers.insert(1, p)
    return providers


async def ensure_provider_rows(db: AsyncSession, owner_id: int) -> list[DiscoveryProvider]:
    """Idempotently initialize provider status & quota rows for a user."""
    existing = {
        row.provider_key: row
        for row in (
            await db.execute(
                select(DiscoveryProvider).where(DiscoveryProvider.owner_id == owner_id)
            )
        )
        .scalars()
        .all()
    }
    cfg = optional_search_config()
    today = utcnow().strftime("%Y-%m-%d")
    out: list[DiscoveryProvider] = []
    changed = False

    for meta in PROVIDER_CATALOG:
        key = meta["provider_key"]
        row = existing.get(key)
        configured = True
        if key == "brave_search":
            configured = bool(cfg["brave_api_key"])
        elif key == "serper_search":
            configured = bool(cfg["serper_api_key"])

        if row is None:
            row = DiscoveryProvider(
                owner_id=owner_id,
                provider_key=key,
                display_name=meta["display_name"],
                tier=meta["tier"],
                is_enabled=(meta["tier"] == "free" or configured),
                status="healthy" if (meta["tier"] == "free" or configured) else "disabled",
                daily_limit=meta["daily_limit"],
                monthly_limit=meta["monthly_limit"],
                daily_used=0,
                monthly_used=0,
                last_reset_date=today,
            )
            db.add(row)
            changed = True
        else:
            if row.last_reset_date != today:
                prev_month = (row.last_reset_date or "")[:7]
                cur_month = today[:7]
                row.daily_used = 0
                if prev_month != cur_month:
                    row.monthly_used = 0
                row.last_reset_date = today
                changed = True
        out.append(row)

    if changed:
        await db.flush()
    return out


async def record_provider_usage(
    db: AsyncSession,
    owner_id: int,
    provider_key: str,
    *,
    requests_delta: int = 1,
    error: str | None = None,
) -> None:
    rows = await ensure_provider_rows(db, owner_id)
    for row in rows:
        if row.provider_key == provider_key:
            row.daily_used = int(row.daily_used or 0) + requests_delta
            row.monthly_used = int(row.monthly_used or 0) + requests_delta
            row.last_used_at = utcnow()
            if error:
                row.last_error = error[:1000]
                row.status = "rate_limited" if "429" in error or "rate" in error.lower() else "degraded"
            else:
                row.last_error = None
                row.status = "healthy"
            await db.flush()
            return
