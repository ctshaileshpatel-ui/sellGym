"""Lead Finder REST API: ICP profiles, durable discovery jobs, evidence, export & campaign import."""
from __future__ import annotations

import csv
import io
import logging
from datetime import timedelta
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import ensure_owner, owner_clause
from app.routers.admin_marketing_templates import require_admin_silent
from app.billing import enforce_contact_quota
from app.campaign_lead_status import campaign_lead_may_receive_sends
from app.database import get_db
from app.durable_jobs import enqueue_job, kick_durable_worker
from app.lead_finder.config import (
    DEFAULT_SCORING_WEIGHTS,
    DESIGNATION_PRESETS,
    MAX_COMPANY_LIMIT,
    is_ai_fallback_allowed,
    is_lead_finder_enabled,
    optional_search_config,
    retention_days,
)
from app.lead_finder.extractor import classify_role, split_full_name
from app.lead_finder.providers import ensure_provider_rows
from app.lead_finder.queries import generate_icp_queries
from app.lead_finder.scoring import compute_icp_score
from app.lead_finder.security import normalize_domain, normalize_website_url, validate_public_url
from app.models import (
    Campaign,
    CampaignLead,
    DiscoveredCompany,
    DiscoveredEmail,
    DiscoveredPerson,
    DiscoveryJob,
    DiscoveryProvider,
    ICPProfile,
    Lead,
    LeadEvidence,
    LeadScore,
    User,
)
from app.queue_ops import reserve_new_leads
from app.time import utcnow

log = logging.getLogger("quickly.routers.lead_finder")


def _require_enabled() -> None:
    if not is_lead_finder_enabled():
        raise HTTPException(status_code=404, detail="Not found")


router = APIRouter(
    prefix="/api/lead-finder",
    tags=["lead-finder"],
    dependencies=[Depends(_require_enabled), Depends(require_admin_silent)],
)


def _safe_csv_cell(val: Any) -> str:
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------

class ICPPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=160)
    description: Optional[str] = Field(default=None, max_length=1000)
    industries: list[str] = Field(default_factory=list)
    sub_industries: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    states: list[str] = Field(default_factory=list)
    cities: list[str] = Field(default_factory=list)
    company_size_min: Optional[int] = Field(default=None, ge=1)
    company_size_max: Optional[int] = Field(default=None, ge=1)
    company_types: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    excluded_keywords: list[str] = Field(default_factory=list)
    target_designations: list[str] = Field(
        default_factory=lambda: ["founder", "co_founder", "ceo", "executive"]
    )
    require_website: bool = True
    require_public_email: bool = True
    allow_inferred_email: bool = False
    exclude_free_emails: bool = True
    exclude_role_based_emails: bool = False
    source_mode: str = Field(default="free", pattern="^(free|optional_provider)$")
    scoring_weights: dict[str, int] = Field(default_factory=dict)


class ProviderTogglePayload(BaseModel):
    is_enabled: bool


class DiscoveryJobCreate(BaseModel):
    icp_profile_id: Optional[int] = None
    source_mode: str = Field(default="free", pattern="^(free|optional_provider)$")
    target_company_limit: int = Field(default=25, ge=1, le=MAX_COMPANY_LIMIT)
    seed_domains: list[str] = Field(default_factory=list)
    seed_rows: list[dict[str, Any]] = Field(default_factory=list)
    seed_only: bool = False
    run_immediately: bool = True
    # Testing convenience flag honored ONLY when pytest is running
    allow_test_localhost: bool = False
    skip_dns: bool = False


class CompanyPatchPayload(BaseModel):
    status: Optional[str] = Field(default=None, pattern="^(new|saved|excluded|imported)$")
    notes: Optional[str] = None


class PersonPatchPayload(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    title_raw: Optional[str] = Field(default=None, max_length=200)
    status: Optional[str] = Field(default=None, pattern="^(new|saved|excluded|imported)$")


class ImportToCampaignPayload(BaseModel):
    campaign_id: int
    person_ids: list[int] = Field(default_factory=list)
    company_ids: list[int] = Field(default_factory=list)
    include_inferred: bool = False
    include_role_based: bool = True
    skip_duplicates: bool = True
    field_mapping: dict[str, str] = Field(
        default_factory=lambda: {
            "name": "full_name",
            "company": "company_name",
            "companyname": "company_name",
            "title": "title_raw",
        }
    )


class RetentionPurgePayload(BaseModel):
    older_than_days: int = Field(default=180, ge=0, le=3650)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _serialize_icp(icp: ICPProfile) -> dict[str, Any]:
    plan = generate_icp_queries(icp)
    return {
        "id": icp.id,
        "public_id": icp.public_id,
        "name": icp.name,
        "description": icp.description,
        "industries": icp.industries or [],
        "sub_industries": icp.sub_industries or [],
        "countries": icp.countries or [],
        "states": icp.states or [],
        "cities": icp.cities or [],
        "company_size_min": icp.company_size_min,
        "company_size_max": icp.company_size_max,
        "company_types": icp.company_types or [],
        "keywords": icp.keywords or [],
        "excluded_keywords": icp.excluded_keywords or [],
        "target_designations": icp.target_designations or [],
        "require_website": bool(icp.require_website),
        "require_public_email": bool(icp.require_public_email),
        "allow_inferred_email": bool(icp.allow_inferred_email),
        "exclude_free_emails": bool(icp.exclude_free_emails),
        "exclude_role_based_emails": bool(icp.exclude_role_based_emails),
        "source_mode": icp.source_mode or "free",
        "scoring_weights": icp.scoring_weights or DEFAULT_SCORING_WEIGHTS,
        "generated_queries": plan.search_queries,
        "created_at": icp.created_at.isoformat() if icp.created_at else None,
        "updated_at": icp.updated_at.isoformat() if icp.updated_at else None,
    }


def _serialize_job(job: DiscoveryJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "public_id": job.public_id,
        "icp_profile_id": job.icp_profile_id,
        "background_job_id": job.background_job_id,
        "status": job.status,
        "source_mode": job.source_mode,
        "target_company_limit": job.target_company_limit,
        "queries_used": job.queries_used or [],
        "providers_used": job.providers_used or [],
        "companies_found": int(job.companies_found or 0),
        "websites_crawled": int(job.websites_crawled or 0),
        "people_extracted": int(job.people_extracted or 0),
        "emails_found": int(job.emails_found or 0),
        "verified_count": int(job.verified_count or 0),
        "published_count": int(job.published_count or 0),
        "inferred_count": int(job.inferred_count or 0),
        "failed_domains": int(job.failed_domains or 0),
        "ai_calls_used": int(job.ai_calls_used or 0),
        "ai_tokens_used": int(job.ai_tokens_used or 0),
        "provider_requests_used": int(job.provider_requests_used or 0),
        "error_message": job.error_message,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
    }


# ---------------------------------------------------------------------------
# Config & Providers
# ---------------------------------------------------------------------------

@router.get("/config")
async def get_lead_finder_config(user: User = Depends(require_admin_silent)):
    opt = optional_search_config()
    return {
        "enabled": True,
        "ai_fallback_allowed": is_ai_fallback_allowed(),
        "designation_presets": DESIGNATION_PRESETS,
        "default_scoring_weights": DEFAULT_SCORING_WEIGHTS,
        "retention_days": retention_days(),
        "optional_providers_configured": {
            "brave_search": bool(opt["brave_api_key"]),
            "serper_search": bool(opt["serper_api_key"]),
        },
        "user_id": user.id,
    }


@router.get("/providers")
async def list_providers(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    rows = await ensure_provider_rows(db, user.id)
    await db.commit()
    return [
        {
            "provider_key": r.provider_key,
            "display_name": r.display_name,
            "tier": r.tier,
            "is_enabled": bool(r.is_enabled),
            "status": r.status,
            "daily_limit": int(r.daily_limit or 0),
            "monthly_limit": int(r.monthly_limit or 0),
            "daily_used": int(r.daily_used or 0),
            "monthly_used": int(r.monthly_used or 0),
            "last_error": r.last_error,
            "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
        }
        for r in rows
    ]


@router.patch("/providers/{provider_key}")
async def toggle_provider(
    provider_key: str,
    payload: ProviderTogglePayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    rows = await ensure_provider_rows(db, user.id)
    target = next((r for r in rows if r.provider_key == provider_key), None)
    if target is None:
        raise HTTPException(404, "Provider not found")
    target.is_enabled = bool(payload.is_enabled)
    target.status = "healthy" if payload.is_enabled else "disabled"
    await db.commit()
    return {"provider_key": target.provider_key, "is_enabled": target.is_enabled, "status": target.status}


# ---------------------------------------------------------------------------
# ICP Profiles CRUD
# ---------------------------------------------------------------------------

@router.post("/icps/preview-queries")
async def preview_icp_queries(
    payload: ICPPayload,
    user: User = Depends(require_admin_silent),
):
    plan = generate_icp_queries(payload.model_dump())
    return {
        "search_queries": plan.search_queries,
        "entity_terms": plan.entity_terms,
        "location_terms": plan.location_terms,
        "designation_terms": plan.designation_terms,
        "excluded_terms": plan.excluded_terms,
    }


@router.get("/icps")
async def list_icps(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    rows = (
        await db.execute(
            select(ICPProfile)
            .where(ICPProfile.owner_id == user.id)
            .order_by(ICPProfile.updated_at.desc(), ICPProfile.id.desc())
        )
    ).scalars().all()
    return [_serialize_icp(r) for r in rows]


@router.post("/icps", status_code=201)
async def create_icp(
    payload: ICPPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    icp = ICPProfile(
        owner_id=user.id,
        name=payload.name.strip(),
        description=payload.description,
        industries=payload.industries,
        sub_industries=payload.sub_industries,
        countries=payload.countries,
        states=payload.states,
        cities=payload.cities,
        company_size_min=payload.company_size_min,
        company_size_max=payload.company_size_max,
        company_types=payload.company_types,
        keywords=payload.keywords,
        excluded_keywords=payload.excluded_keywords,
        target_designations=payload.target_designations,
        require_website=payload.require_website,
        require_public_email=payload.require_public_email,
        allow_inferred_email=payload.allow_inferred_email,
        exclude_free_emails=payload.exclude_free_emails,
        exclude_role_based_emails=payload.exclude_role_based_emails,
        source_mode=payload.source_mode,
        scoring_weights=payload.scoring_weights or dict(DEFAULT_SCORING_WEIGHTS),
    )
    db.add(icp)
    await db.commit()
    await db.refresh(icp)
    return _serialize_icp(icp)


@router.put("/icps/{icp_id}")
async def update_icp(
    icp_id: int,
    payload: ICPPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    icp = (
        await db.execute(select(ICPProfile).where(ICPProfile.id == icp_id, ICPProfile.owner_id == user.id))
    ).scalar_one_or_none()
    if icp is None:
        raise HTTPException(404, "ICP profile not found")

    for field_name, val in payload.model_dump().items():
        setattr(icp, field_name, val)
    icp.name = payload.name.strip()
    await db.commit()
    await db.refresh(icp)
    return _serialize_icp(icp)


@router.post("/icps/{icp_id}/duplicate", status_code=201)
async def duplicate_icp(
    icp_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    src = (
        await db.execute(select(ICPProfile).where(ICPProfile.id == icp_id, ICPProfile.owner_id == user.id))
    ).scalar_one_or_none()
    if src is None:
        raise HTTPException(404, "ICP profile not found")

    dup = ICPProfile(
        owner_id=user.id,
        name=f"{src.name} (Copy)"[:160],
        description=src.description,
        industries=list(src.industries or []),
        sub_industries=list(src.sub_industries or []),
        countries=list(src.countries or []),
        states=list(src.states or []),
        cities=list(src.cities or []),
        company_size_min=src.company_size_min,
        company_size_max=src.company_size_max,
        company_types=list(src.company_types or []),
        keywords=list(src.keywords or []),
        excluded_keywords=list(src.excluded_keywords or []),
        target_designations=list(src.target_designations or []),
        require_website=src.require_website,
        require_public_email=src.require_public_email,
        allow_inferred_email=src.allow_inferred_email,
        exclude_free_emails=src.exclude_free_emails,
        exclude_role_based_emails=src.exclude_role_based_emails,
        source_mode=src.source_mode,
        scoring_weights=dict(src.scoring_weights or DEFAULT_SCORING_WEIGHTS),
    )
    db.add(dup)
    await db.commit()
    await db.refresh(dup)
    return _serialize_icp(dup)


@router.delete("/icps/{icp_id}")
async def delete_icp(
    icp_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    icp = (
        await db.execute(select(ICPProfile).where(ICPProfile.id == icp_id, ICPProfile.owner_id == user.id))
    ).scalar_one_or_none()
    if icp is None:
        raise HTTPException(404, "ICP profile not found")
    await db.delete(icp)
    await db.commit()
    return {"deleted": True, "id": icp_id}


# ---------------------------------------------------------------------------
# Discovery Jobs (Start, Monitor, Cancel, Resume)
# ---------------------------------------------------------------------------

@router.get("/jobs")
async def list_discovery_jobs(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    rows = (
        await db.execute(
            select(DiscoveryJob)
            .where(DiscoveryJob.owner_id == user.id)
            .order_by(DiscoveryJob.created_at.desc(), DiscoveryJob.id.desc())
            .limit(50)
        )
    ).scalars().all()
    return [_serialize_job(r) for r in rows]


@router.get("/jobs/{job_id}")
async def get_discovery_job(
    job_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    job = (
        await db.execute(
            select(DiscoveryJob).where(DiscoveryJob.id == job_id, DiscoveryJob.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(404, "Discovery job not found")
    return _serialize_job(job)


@router.post("/jobs", status_code=201)
async def create_discovery_job(
    payload: DiscoveryJobCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    import os

    allow_test_localhost = bool(payload.allow_test_localhost and os.getenv("PYTEST_CURRENT_TEST"))
    skip_dns = bool(payload.skip_dns and os.getenv("PYTEST_CURRENT_TEST"))

    if payload.icp_profile_id is not None:
        icp = (
            await db.execute(
                select(ICPProfile).where(
                    ICPProfile.id == payload.icp_profile_id,
                    ICPProfile.owner_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if icp is None:
            raise HTTPException(404, "ICP profile not found")

    # Pre-validate any seed domains against SSRF rules immediately
    validated_seeds: list[str] = []
    for raw in payload.seed_domains:
        url = normalize_website_url(raw if "://" in raw else normalize_domain(raw))
        if not url:
            raise HTTPException(400, f"Invalid seed domain/URL: {raw}")
        safe, reason = validate_public_url(
            url, strict_dns=False, allow_test_localhost=allow_test_localhost
        )
        if not safe:
            raise HTTPException(400, f"Seed domain blocked ({reason}): {raw}")
        validated_seeds.append(url)

    job = DiscoveryJob(
        owner_id=user.id,
        icp_profile_id=payload.icp_profile_id,
        status="queued",
        source_mode=payload.source_mode,
        target_company_limit=payload.target_company_limit,
        seed_domains=validated_seeds,
        seed_rows=payload.seed_rows,
        checkpoint_state={"seed_only": bool(payload.seed_only)},
    )
    db.add(job)
    await db.flush()

    bg = await enqueue_job(
        db,
        "lead_finder_discovery",
        {
            "discovery_job_id": job.id,
            "allow_test_localhost": allow_test_localhost,
            "skip_dns": skip_dns,
        },
        dedupe_key=f"lead_finder_discovery:{job.id}",
    )
    if bg is not None:
        job.background_job_id = bg.id
    await db.commit()
    await db.refresh(job)

    if payload.run_immediately:
        kick_durable_worker(background_tasks)

    return _serialize_job(job)


@router.post("/jobs/{job_id}/cancel")
async def cancel_discovery_job(
    job_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    job = (
        await db.execute(
            select(DiscoveryJob).where(DiscoveryJob.id == job_id, DiscoveryJob.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(404, "Discovery job not found")
    if job.status in ("completed", "failed"):
        return _serialize_job(job)
    job.status = "cancelled"
    job.finished_at = utcnow()
    await db.commit()
    return _serialize_job(job)


@router.post("/jobs/{job_id}/resume")
async def resume_discovery_job(
    job_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    job = (
        await db.execute(
            select(DiscoveryJob).where(DiscoveryJob.id == job_id, DiscoveryJob.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if job is None:
        raise HTTPException(404, "Discovery job not found")
    if job.status == "completed":
        return _serialize_job(job)

    job.status = "queued"
    job.finished_at = None
    bg = await enqueue_job(
        db,
        "lead_finder_discovery",
        {"discovery_job_id": job.id},
        dedupe_key=f"lead_finder_discovery:{job.id}",
    )
    if bg is not None:
        job.background_job_id = bg.id
    await db.commit()
    kick_durable_worker(background_tasks)
    return _serialize_job(job)


# ---------------------------------------------------------------------------
# Leads Results, Evidence, Editing, Export & Campaign Import
# ---------------------------------------------------------------------------

async def _build_lead_items(
    db: AsyncSession,
    owner_id: int,
    *,
    q: Optional[str] = None,
    icp_profile_id: Optional[int] = None,
    job_id: Optional[int] = None,
    status: Optional[str] = None,
    min_score: int = 0,
    classification: Optional[str] = None,
    verification_status: Optional[str] = None,
    role_category: Optional[str] = None,
    exclude_role_based: bool = False,
    exclude_free_providers: bool = False,
    include_unemailed: bool = True,
    sort: str = "score_desc",
) -> list[dict[str, Any]]:
    co_stmt = select(DiscoveredCompany).where(DiscoveredCompany.owner_id == owner_id)
    if icp_profile_id is not None:
        co_stmt = co_stmt.where(DiscoveredCompany.icp_profile_id == icp_profile_id)
    if job_id is not None:
        co_stmt = co_stmt.where(DiscoveredCompany.discovery_job_id == job_id)
    if status:
        co_stmt = co_stmt.where(DiscoveredCompany.status == status)
    companies = (await db.execute(co_stmt.order_by(DiscoveredCompany.id.desc()))).scalars().all()
    if not companies:
        return []

    co_ids = [c.id for c in companies]
    people = (
        await db.execute(
            select(DiscoveredPerson).where(
                DiscoveredPerson.owner_id == owner_id,
                DiscoveredPerson.company_id.in_(co_ids),
            )
        )
    ).scalars().all()
    emails = (
        await db.execute(
            select(DiscoveredEmail).where(
                DiscoveredEmail.owner_id == owner_id,
                DiscoveredEmail.company_id.in_(co_ids),
            )
        )
    ).scalars().all()
    scores = (
        await db.execute(
            select(LeadScore).where(
                LeadScore.owner_id == owner_id,
                LeadScore.company_id.in_(co_ids),
            )
        )
    ).scalars().all()
    ev_counts = dict(
        (
            await db.execute(
                select(LeadEvidence.company_id, func.count(LeadEvidence.id))
                .where(LeadEvidence.owner_id == owner_id, LeadEvidence.company_id.in_(co_ids))
                .group_by(LeadEvidence.company_id)
            )
        ).all()
    )

    people_by_co: dict[int, list[DiscoveredPerson]] = {}
    for p in people:
        people_by_co.setdefault(p.company_id, []).append(p)
    emails_by_co: dict[int, list[DiscoveredEmail]] = {}
    for e in emails:
        emails_by_co.setdefault(e.company_id, []).append(e)
    score_by_person: dict[int, LeadScore] = {}
    score_by_co: dict[int, LeadScore] = {}
    for s in scores:
        if s.person_id is not None:
            score_by_person[s.person_id] = s
        else:
            score_by_co[s.company_id] = s

    rows: list[dict[str, Any]] = []
    q_norm = (q or "").strip().lower()

    for co in companies:
        co_people = people_by_co.get(co.id, [])
        co_emails = emails_by_co.get(co.id, [])

        entries: list[tuple[Optional[DiscoveredPerson], Optional[DiscoveredEmail], Optional[LeadScore]]] = []
        if co_people:
            for p in co_people:
                p_email = next((e for e in co_emails if e.person_id == p.id), None) or (
                    co_emails[0] if co_emails else None
                )
                sc = score_by_person.get(p.id) or score_by_co.get(co.id)
                entries.append((p, p_email, sc))
        else:
            best_email = co_emails[0] if co_emails else None
            sc = score_by_co.get(co.id)
            entries.append((None, best_email, sc))

        for p, em, sc in entries:
            if not include_unemailed and em is None:
                continue
            if role_category and (not p or p.role_category != role_category):
                continue
            if classification and (not em or em.classification != classification.upper()):
                continue
            if verification_status and (not em or em.verification_status != verification_status.upper()):
                continue
            if exclude_role_based and em and em.is_role_based:
                continue
            if exclude_free_providers and em and em.is_free_provider:
                continue
            total_sc = int(sc.total_score if sc else 0)
            if total_sc < min_score:
                continue
            if q_norm:
                blob = " ".join(
                    [
                        co.name or "",
                        co.domain or "",
                        co.industry or "",
                        co.city or "",
                        co.country or "",
                        p.full_name if p else "",
                        p.title_raw or "" if p else "",
                        em.email if em else "",
                    ]
                ).lower()
                if q_norm not in blob:
                    continue

            rows.append(
                {
                    "row_key": f"c{co.id}-p{p.id if p else 0}-e{em.id if em else 0}",
                    "company_id": co.id,
                    "company_public_id": co.public_id,
                    "company_name": co.name,
                    "domain": co.domain,
                    "website_url": co.website_url,
                    "industry": co.industry,
                    "country": co.country,
                    "country_code": co.country_code,
                    "state": co.state,
                    "city": co.city,
                    "iana_timezone": (p.iana_timezone if p and p.iana_timezone else co.iana_timezone),
                    "timezone_confidence": (p.timezone_confidence if p and p.timezone_confidence else co.timezone_confidence) or "unknown",
                    "location_evidence_url": co.location_evidence_url,
                    "company_status": co.status,
                    "crawl_status": co.crawl_status,
                    "person_id": p.id if p else None,
                    "full_name": p.full_name if p else None,
                    "first_name": p.first_name if p else None,
                    "last_name": p.last_name if p else None,
                    "title_raw": p.title_raw if p else None,
                    "role_category": p.role_category if p else None,
                    "person_status": p.status if p else None,
                    "imported_lead_id": p.imported_lead_id if p else None,
                    "email_id": em.id if em else None,
                    "email": em.email if em else None,
                    "classification": em.classification if em else None,
                    "verification_status": em.verification_status if em else None,
                    "is_role_based": bool(em.is_role_based) if em else False,
                    "is_free_provider": bool(em.is_free_provider) if em else False,
                    "mx_valid": em.mx_valid if em else None,
                    "total_score": total_sc,
                    "score_reasons": (sc.score_reasons if sc else []) or [],
                    "evidence_count": int(ev_counts.get(co.id, 0)),
                    "created_at": co.created_at.isoformat() if co.created_at else None,
                }
            )

    if sort == "newest":
        rows.sort(key=lambda r: (r["company_id"], r["person_id"] or 0), reverse=True)
    else:
        rows.sort(key=lambda r: (r["total_score"], 1 if r["classification"] == "PUBLISHED" else 0), reverse=True)
    return rows


@router.get("/leads")
async def list_discovered_leads(
    q: Optional[str] = None,
    icp_profile_id: Optional[int] = None,
    job_id: Optional[int] = None,
    status: Optional[str] = None,
    min_score: int = Query(default=0, ge=0, le=100),
    classification: Optional[str] = None,
    verification_status: Optional[str] = None,
    role_category: Optional[str] = None,
    exclude_role_based: bool = False,
    exclude_free_providers: bool = False,
    include_unemailed: bool = True,
    sort: str = Query(default="score_desc", pattern="^(score_desc|newest)$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    all_rows = await _build_lead_items(
        db,
        user.id,
        q=q,
        icp_profile_id=icp_profile_id,
        job_id=job_id,
        status=status,
        min_score=min_score,
        classification=classification,
        verification_status=verification_status,
        role_category=role_category,
        exclude_role_based=exclude_role_based,
        exclude_free_providers=exclude_free_providers,
        include_unemailed=include_unemailed,
        sort=sort,
    )
    from collections import Counter

    country_dist = dict(
        Counter((r.get("country") or "Unknown") for r in all_rows)
    )
    ver_dist = dict(
        Counter((r.get("verification_status") or "NO_EMAIL") for r in all_rows)
    )
    cls_dist = dict(
        Counter((r.get("classification") or "NONE") for r in all_rows)
    )
    return {
        "total": len(all_rows),
        "items": all_rows[offset : offset + limit],
        "summary": {
            "country_distribution": country_dist,
            "verification_breakdown": ver_dist,
            "classification_breakdown": cls_dist,
        },
    }


@router.get("/leads/{company_id}/evidence")
async def get_company_evidence(
    company_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    co = (
        await db.execute(
            select(DiscoveredCompany).where(
                DiscoveredCompany.id == company_id,
                DiscoveredCompany.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if co is None:
        raise HTTPException(404, "Discovered company not found")

    people = (
        await db.execute(
            select(DiscoveredPerson).where(
                DiscoveredPerson.owner_id == user.id,
                DiscoveredPerson.company_id == co.id,
            )
        )
    ).scalars().all()
    emails = (
        await db.execute(
            select(DiscoveredEmail).where(
                DiscoveredEmail.owner_id == user.id,
                DiscoveredEmail.company_id == co.id,
            )
        )
    ).scalars().all()
    evidences = (
        await db.execute(
            select(LeadEvidence).where(
                LeadEvidence.owner_id == user.id,
                LeadEvidence.company_id == co.id,
            ).order_by(LeadEvidence.id.asc())
        )
    ).scalars().all()
    scores = (
        await db.execute(
            select(LeadScore).where(
                LeadScore.owner_id == user.id,
                LeadScore.company_id == co.id,
            )
        )
    ).scalars().all()

    return {
        "company": {
            "id": co.id,
            "name": co.name,
            "domain": co.domain,
            "website_url": co.website_url,
            "industry": co.industry,
            "country": co.country,
            "country_code": co.country_code,
            "state": co.state,
            "city": co.city,
            "address": co.address,
            "iana_timezone": co.iana_timezone,
            "timezone_confidence": co.timezone_confidence or "unknown",
            "location_evidence_url": co.location_evidence_url,
            "description": co.description,
            "legitimacy_signals": co.legitimacy_signals or {},
            "crawl_status": co.crawl_status,
            "crawl_error": co.crawl_error,
            "status": co.status,
            "notes": co.notes,
        },
        "people": [
            {
                "id": p.id,
                "full_name": p.full_name,
                "title_raw": p.title_raw,
                "role_category": p.role_category,
                "source_type": p.source_type,
                "confidence": p.confidence,
                "linkedin_url": p.linkedin_url,
                "status": p.status,
            }
            for p in people
        ],
        "emails": [
            {
                "id": e.id,
                "person_id": e.person_id,
                "email": e.email,
                "classification": e.classification,
                "verification_status": e.verification_status,
                "is_role_based": e.is_role_based,
                "is_free_provider": e.is_free_provider,
                "is_disposable": e.is_disposable,
                "mx_valid": e.mx_valid,
                "mx_records": e.mx_records or [],
                "verification_note": e.verification_note,
                "evidence_snippet": e.evidence_snippet,
            }
            for e in emails
        ],
        "scores": [
            {
                "person_id": s.person_id,
                "total_score": s.total_score,
                "industry_score": s.industry_score,
                "geography_score": s.geography_score,
                "decision_maker_score": s.decision_maker_score,
                "size_score": s.size_score,
                "legitimacy_score": s.legitimacy_score,
                "email_score": s.email_score,
                "score_reasons": s.score_reasons or [],
                "weights_used": s.weights_used or {},
            }
            for s in scores
        ],
        "evidences": [
            {
                "id": ev.id,
                "field_name": ev.field_name,
                "source_provider": ev.source_provider,
                "source_url": ev.source_url,
                "source_license": ev.source_license,
                "snippet": ev.snippet,
                "retrieved_at": ev.retrieved_at.isoformat() if ev.retrieved_at else None,
            }
            for ev in evidences
        ],
    }


@router.patch("/companies/{company_id}")
async def update_discovered_company(
    company_id: int,
    payload: CompanyPatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    co = (
        await db.execute(
            select(DiscoveredCompany).where(
                DiscoveredCompany.id == company_id,
                DiscoveredCompany.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if co is None:
        raise HTTPException(404, "Company not found")
    if payload.status is not None:
        co.status = payload.status
    if payload.notes is not None:
        co.notes = payload.notes
    await db.commit()
    return {"id": co.id, "status": co.status, "notes": co.notes}


@router.patch("/people/{person_id}")
async def update_discovered_person(
    person_id: int,
    payload: PersonPatchPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    person = (
        await db.execute(
            select(DiscoveredPerson).where(
                DiscoveredPerson.id == person_id,
                DiscoveredPerson.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if person is None:
        raise HTTPException(404, "Person not found")
    if payload.full_name is not None:
        person.full_name = payload.full_name.strip()
        first, last = split_full_name(person.full_name)
        person.first_name = first
        person.last_name = last
    if payload.title_raw is not None:
        person.title_raw = payload.title_raw.strip()
        rcat, is_dm = classify_role(person.title_raw)
        person.role_category = rcat
        person.is_decision_maker = is_dm
    if payload.status is not None:
        person.status = payload.status
    await db.commit()
    return {
        "id": person.id,
        "full_name": person.full_name,
        "title_raw": person.title_raw,
        "role_category": person.role_category,
        "status": person.status,
    }


@router.get("/leads/export")
async def export_discovered_leads_csv(
    icp_profile_id: Optional[int] = None,
    job_id: Optional[int] = None,
    status: Optional[str] = None,
    min_score: int = Query(default=0, ge=0, le=100),
    classification: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    rows = await _build_lead_items(
        db,
        user.id,
        icp_profile_id=icp_profile_id,
        job_id=job_id,
        status=status,
        min_score=min_score,
        classification=classification,
        include_unemailed=True,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "company_name",
            "domain",
            "website_url",
            "full_name",
            "title",
            "role_category",
            "email",
            "classification",
            "verification_status",
            "icp_score",
            "status",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                _safe_csv_cell(r["company_name"]),
                _safe_csv_cell(r["domain"]),
                _safe_csv_cell(r["website_url"]),
                _safe_csv_cell(r["full_name"] or ""),
                _safe_csv_cell(r["title_raw"] or ""),
                _safe_csv_cell(r["role_category"] or ""),
                _safe_csv_cell(r["email"] or ""),
                _safe_csv_cell(r["classification"] or ""),
                _safe_csv_cell(r["verification_status"] or ""),
                _safe_csv_cell(r["total_score"]),
                _safe_csv_cell(r["person_status"] or r["company_status"]),
            ]
        )

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sellgym-lead-finder-export.csv"'},
    )


@router.post("/leads/import-to-campaign")
async def import_discovered_leads_to_campaign(
    payload: ImportToCampaignPayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    campaign = (
        await db.execute(select(Campaign).where(Campaign.id == payload.campaign_id))
    ).scalar_one_or_none()
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    ensure_owner(campaign, user)

    if not payload.person_ids and not payload.company_ids:
        raise HTTPException(400, "Select at least one lead or company to import")

    # Gather candidate email + person + company pairs owned strictly by this user
    candidates: list[tuple[DiscoveredCompany, Optional[DiscoveredPerson], DiscoveredEmail]] = []
    if payload.person_ids:
        people = (
            await db.execute(
                select(DiscoveredPerson).where(
                    DiscoveredPerson.owner_id == user.id,
                    DiscoveredPerson.id.in_(payload.person_ids),
                    DiscoveredPerson.status != "excluded",
                )
            )
        ).scalars().all()
        co_ids = list({p.company_id for p in people})
        companies = {
            c.id: c
            for c in (
                await db.execute(
                    select(DiscoveredCompany).where(
                        DiscoveredCompany.owner_id == user.id,
                        DiscoveredCompany.id.in_(co_ids),
                        DiscoveredCompany.status != "excluded",
                    )
                )
            )
            .scalars()
            .all()
        }
        emails = (
            await db.execute(
                select(DiscoveredEmail).where(
                    DiscoveredEmail.owner_id == user.id,
                    DiscoveredEmail.company_id.in_(co_ids),
                )
            )
        ).scalars().all()
        for p in people:
            co = companies.get(p.company_id)
            if co is None:
                continue
            em = next((e for e in emails if e.person_id == p.id), None) or next(
                (e for e in emails if e.company_id == co.id), None
            )
            if em is not None:
                candidates.append((co, p, em))
    else:
        companies = (
            await db.execute(
                select(DiscoveredCompany).where(
                    DiscoveredCompany.owner_id == user.id,
                    DiscoveredCompany.id.in_(payload.company_ids),
                    DiscoveredCompany.status != "excluded",
                )
            )
        ).scalars().all()
        co_ids = [c.id for c in companies]
        emails = (
            await db.execute(
                select(DiscoveredEmail).where(
                    DiscoveredEmail.owner_id == user.id,
                    DiscoveredEmail.company_id.in_(co_ids),
                )
            )
        ).scalars().all()
        people = (
            await db.execute(
                select(DiscoveredPerson).where(
                    DiscoveredPerson.owner_id == user.id,
                    DiscoveredPerson.company_id.in_(co_ids),
                )
            )
        ).scalars().all()
        co_map = {c.id: c for c in companies}
        for co_id, co in co_map.items():
            em = next((e for e in emails if e.company_id == co_id), None)
            if em is None:
                continue
            p = next((pr for pr in people if pr.id == em.person_id), None)
            candidates.append((co, p, em))

    # Filter quality & suppression rules
    eligible: list[tuple[DiscoveredCompany, Optional[DiscoveredPerson], DiscoveredEmail]] = []
    skipped_inferred = 0
    skipped_invalid = 0
    skipped_suppressed = 0
    seen_addrs: set[str] = set()

    for co, p, em in candidates:
        addr = em.email.strip().lower()
        if addr in seen_addrs:
            continue
        if em.verification_status == "INVALID" or em.is_disposable:
            skipped_invalid += 1
            continue
        if em.classification == "INFERRED" and not payload.include_inferred:
            skipped_inferred += 1
            continue
        if not payload.include_role_based and em.is_role_based:
            skipped_invalid += 1
            continue
        seen_addrs.add(addr)
        eligible.append((co, p, em))

    if not eligible:
        return {
            "imported": 0,
            "already_enrolled": 0,
            "skipped_inferred": skipped_inferred,
            "skipped_invalid": skipped_invalid,
            "skipped_suppressed": skipped_suppressed,
            "campaign_id": campaign.id,
        }

    # Check existing Lead records & enforce contact quota upfront
    cand_emails = [em.email.strip().lower() for _, _, em in eligible]
    existing_leads_list = (
        await db.execute(
            select(Lead).where(Lead.owner_id == user.id, Lead.email.in_(cand_emails))
        )
    ).scalars().all()
    lead_by_email = {l.email.lower(): l for l in existing_leads_list}

    new_emails_needed = len([addr for addr in cand_emails if addr not in lead_by_email])
    if new_emails_needed > 0:
        await enforce_contact_quota(db, user, adding_count=new_emails_needed)

    imported = 0
    already_enrolled = 0
    new_schedule_cl_ids: list[int] = []

    for co, p, em in eligible:
        addr = em.email.strip().lower()
        lead = lead_by_email.get(addr)
        if lead is not None:
            # Global suppression guard: never re-enroll unsubscribed/bounced/invalid contacts
            if (lead.status or "").lower() in ("unsubscribed", "bounced", "invalid"):
                skipped_suppressed += 1
                continue
        else:
            lead = Lead(
                owner_id=user.id,
                email=addr,
                name=(p.full_name if p else "") or "",
                country_code=(p.country_code if p and p.country_code else co.country_code),
                country_name=(p.country_name if p and p.country_name else co.country),
                city=(p.city if p and p.city else co.city),
                region=(p.region if p and p.region else co.state),
                timezone=(p.iana_timezone if p and p.iana_timezone else co.iana_timezone),
                timezone_confidence=(p.timezone_confidence if p and p.timezone_confidence else co.timezone_confidence) or "unknown",
                location_evidence_url=co.location_evidence_url,
                custom_data={
                    "company": co.name,
                    "companyname": co.name,
                    "website": co.website_url,
                    "title": (p.title_raw if p else "") or "",
                    "role_category": (p.role_category if p else "") or "",
                    "country": co.country or "",
                    "city": co.city or "",
                    "timezone": (p.iana_timezone if p and p.iana_timezone else co.iana_timezone) or "",
                    "email_classification": em.classification,
                    "source": "lead_finder",
                },
            )
            db.add(lead)
            await db.flush()
            lead_by_email[addr] = lead

        if payload.skip_duplicates:
            any_cl = (
                await db.execute(select(CampaignLead).where(CampaignLead.lead_id == lead.id))
            ).scalars().first()
            if any_cl is not None:
                already_enrolled += 1
                continue
        else:
            same_cl = (
                await db.execute(
                    select(CampaignLead).where(
                        CampaignLead.campaign_id == campaign.id,
                        CampaignLead.lead_id == lead.id,
                    )
                )
            ).scalars().first()
            if same_cl is not None:
                already_enrolled += 1
                continue

        cl = CampaignLead(campaign_id=campaign.id, lead_id=lead.id)
        db.add(cl)
        await db.flush()
        if campaign_lead_may_receive_sends(cl, lead):
            new_schedule_cl_ids.append(cl.id)
        if p is not None:
            p.status = "imported"
            p.imported_lead_id = lead.id
        co.status = "imported"
        imported += 1

    if new_schedule_cl_ids:
        await reserve_new_leads(db, new_schedule_cl_ids, campaign.id)

    await db.commit()
    return {
        "imported": imported,
        "already_enrolled": already_enrolled,
        "skipped_inferred": skipped_inferred,
        "skipped_invalid": skipped_invalid,
        "skipped_suppressed": skipped_suppressed,
        "campaign_id": campaign.id,
    }


@router.post("/retention/purge")
async def purge_expired_discovery_data(
    payload: RetentionPurgePayload,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin_silent),
):
    """Purge unsaved/excluded discovered companies & evidence older than retention window."""
    cutoff = utcnow() - timedelta(days=int(payload.older_than_days))
    stale_companies = (
        await db.execute(
            select(DiscoveredCompany).where(
                DiscoveredCompany.owner_id == user.id,
                DiscoveredCompany.status.in_(("new", "excluded")),
                DiscoveredCompany.created_at <= cutoff,
            )
        )
    ).scalars().all()
    deleted_count = 0
    for co in stale_companies:
        await db.delete(co)
        deleted_count += 1
    await db.commit()
    return {"purged_companies": deleted_count, "cutoff": cutoff.isoformat()}
