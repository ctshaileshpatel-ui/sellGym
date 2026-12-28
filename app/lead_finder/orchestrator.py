"""Resumable, checkpointed ICP-to-Lead Discovery Orchestrator."""
from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.lead_finder.config import DEFAULT_COMPANY_LIMIT, MAX_COMPANY_LIMIT
from app.lead_finder.extractor import crawl_company_website
from app.lead_finder.location import resolve_country_and_timezone
from app.lead_finder.providers import (
    CompanyCandidate,
    build_providers,
    ensure_provider_rows,
    record_provider_usage,
)
from app.lead_finder.queries import generate_icp_queries
from app.lead_finder.scoring import compute_icp_score
from app.lead_finder.security import normalize_domain
from app.lead_finder.verifier import infer_email_candidates_for_person, verify_email_candidate
from app.models import (
    DiscoveredCompany,
    DiscoveredEmail,
    DiscoveredPerson,
    DiscoveryJob,
    ICPProfile,
    LeadEvidence,
    LeadScore,
)
from app.time import utcnow

log = logging.getLogger("quickly.lead_finder.orchestrator")


async def _add_evidence(
    db: AsyncSession,
    *,
    owner_id: int,
    company_id: int,
    field_name: str,
    source_provider: str,
    source_url: Optional[str],
    source_license: Optional[str],
    snippet: Optional[str],
    person_id: Optional[int] = None,
    email_id: Optional[int] = None,
) -> None:
    db.add(
        LeadEvidence(
            owner_id=owner_id,
            company_id=company_id,
            person_id=person_id,
            email_id=email_id,
            field_name=field_name,
            source_provider=source_provider,
            source_url=(source_url or "")[:1000] or None,
            source_license=(source_license or "")[:120] or None,
            snippet=(snippet or "")[:1000] or None,
        )
    )


async def run_discovery_job(
    db: AsyncSession,
    discovery_job_id: int,
    *,
    allow_test_localhost: bool = False,
    skip_dns: bool = False,
) -> DiscoveryJob:
    """Execute or resume a DiscoveryJob with durable checkpoints and partial-result safety."""
    job = (
        await db.execute(select(DiscoveryJob).where(DiscoveryJob.id == discovery_job_id))
    ).scalar_one_or_none()
    if job is None:
        raise RuntimeError(f"DiscoveryJob {discovery_job_id} not found")

    if job.status == "cancelled":
        return job

    icp = None
    if job.icp_profile_id:
        icp = (
            await db.execute(
                select(ICPProfile).where(
                    ICPProfile.id == job.icp_profile_id,
                    ICPProfile.owner_id == job.owner_id,
                )
            )
        ).scalar_one_or_none()

    icp_dict: dict[str, Any] = {
        "industries": icp.industries if icp else [],
        "sub_industries": icp.sub_industries if icp else [],
        "countries": icp.countries if icp else [],
        "states": icp.states if icp else [],
        "cities": icp.cities if icp else [],
        "company_size_min": icp.company_size_min if icp else None,
        "company_size_max": icp.company_size_max if icp else None,
        "company_types": icp.company_types if icp else [],
        "keywords": icp.keywords if icp else [],
        "excluded_keywords": icp.excluded_keywords if icp else [],
        "target_designations": icp.target_designations if icp else ["founder", "co_founder", "ceo", "executive"],
        "require_website": icp.require_website if icp else True,
        "require_public_email": icp.require_public_email if icp else True,
        "allow_inferred_email": icp.allow_inferred_email if icp else False,
        "exclude_free_emails": icp.exclude_free_emails if icp else True,
        "exclude_role_based_emails": icp.exclude_role_based_emails if icp else False,
        "scoring_weights": icp.scoring_weights if icp else {},
    }

    job.status = "running"
    if not job.started_at:
        job.started_at = utcnow()
    await ensure_provider_rows(db, job.owner_id)
    await db.commit()

    plan = generate_icp_queries(icp_dict)
    job.queries_used = plan.search_queries
    limit = min(MAX_COMPANY_LIMIT, max(1, int(job.target_company_limit or DEFAULT_COMPANY_LIMIT)))

    checkpoint = dict(job.checkpoint_state or {})
    processed_domains: set[str] = set(checkpoint.get("processed_domains") or [])

    # Stage 1: Company Discovery (reuses checkpoint candidates if resuming)
    raw_candidates: list[dict[str, Any]] = list(checkpoint.get("candidates") or [])
    if not raw_candidates:
        providers = build_providers(job.source_mode or "free")
        if job.seed_domains or job.seed_rows:
            # When explicit seed domains/CSV rows are supplied, prioritize user_seed;
            # keep external public providers unless caller requested seed-only discovery.
            only_seeds = bool(checkpoint.get("seed_only"))
            if only_seeds:
                providers = [p for p in providers if p.provider_key == "user_seed"]
        discovered_map: dict[str, CompanyCandidate] = {}
        used_providers: list[str] = []

        for prov in providers:
            try:
                cands = await prov.discover(
                    plan,
                    limit=limit,
                    seed_domains=list(job.seed_domains or []),
                    seed_rows=list(job.seed_rows or []),
                )
                job.provider_requests_used = int(job.provider_requests_used or 0) + 1
                await record_provider_usage(db, job.owner_id, prov.provider_key, requests_delta=1)
                if cands:
                    used_providers.append(prov.provider_key)
                for c in cands:
                    dom = normalize_domain(c.domain or c.website_url)
                    if not dom or dom in discovered_map:
                        continue
                    discovered_map[dom] = c
                    if len(discovered_map) >= limit:
                        break
            except Exception as exc:
                log.warning("Provider %s failed for job %s: %s", prov.provider_key, job.id, exc)
                await record_provider_usage(
                    db, job.owner_id, prov.provider_key, requests_delta=1, error=str(exc)
                )

            if len(discovered_map) >= limit:
                break

        raw_candidates = [
            {
                "name": c.name,
                "domain": c.domain,
                "website_url": c.website_url,
                "industry": c.industry,
                "sub_industry": c.sub_industry,
                "company_type": c.company_type,
                "country": c.country,
                "state": c.state,
                "city": c.city,
                "address": c.address,
                "employee_estimate": c.employee_estimate,
                "description": c.description,
                "source_provider": c.source_provider,
                "source_url": c.source_url,
                "source_license": c.source_license,
                "source_snippet": c.source_snippet,
                "seed_people": c.seed_people,
            }
            for c in discovered_map.values()
        ]
        job.providers_used = used_providers
        job.companies_found = len(raw_candidates)
        checkpoint["candidates"] = raw_candidates
        checkpoint["processed_domains"] = list(processed_domains)
        job.checkpoint_state = checkpoint
        await db.commit()

    mx_cache: dict[str, tuple[Optional[bool], list[str], str]] = {}
    allow_ai = (job.source_mode or "free") == "optional_provider"

    # Stage 2..6: Crawl, Extract, Verify, Score, Persist per domain (durable checkpoints)
    for cand in raw_candidates:
        # Refresh status so cancellation takes effect promptly between domains
        await db.refresh(job, attribute_names=["status"])
        if job.status == "cancelled":
            job.finished_at = utcnow()
            await db.commit()
            return job

        domain = normalize_domain(cand.get("domain") or cand.get("website_url"))
        if not domain or domain in processed_domains:
            continue

        try:
            website_url = (cand.get("website_url") or f"https://{domain}")[:500]
            # Crawl company pages deterministically BEFORE opening DB writes for this domain
            report = await crawl_company_website(
                website_url,
                db=db,
                allow_ai_fallback=allow_ai,
                allow_test_localhost=allow_test_localhost,
            )

            # Upsert company deduplicated per tenant + domain
            existing_co = (
                await db.execute(
                    select(DiscoveredCompany).where(
                        DiscoveredCompany.owner_id == job.owner_id,
                        DiscoveredCompany.domain == domain,
                    )
                )
            ).scalar_one_or_none()

            if existing_co is None:
                company = DiscoveredCompany(
                    owner_id=job.owner_id,
                    icp_profile_id=job.icp_profile_id,
                    discovery_job_id=job.id,
                    name=(cand.get("name") or domain)[:255],
                    domain=domain,
                    website_url=website_url,
                    industry=cand.get("industry"),
                    sub_industry=cand.get("sub_industry"),
                    company_type=cand.get("company_type"),
                    country=cand.get("country"),
                    state=cand.get("state"),
                    city=cand.get("city"),
                    address=cand.get("address"),
                    employee_estimate=cand.get("employee_estimate"),
                    description=cand.get("description"),
                    crawl_status="pending",
                )
                db.add(company)
                await db.flush()
            else:
                company = existing_co
                company.discovery_job_id = job.id
                if job.icp_profile_id:
                    company.icp_profile_id = job.icp_profile_id

            await _add_evidence(
                db,
                owner_id=job.owner_id,
                company_id=company.id,
                field_name="company",
                source_provider=cand.get("source_provider") or "discovery",
                source_url=cand.get("source_url") or company.website_url,
                source_license=cand.get("source_license"),
                snippet=cand.get("source_snippet"),
            )

            job.ai_calls_used = int(job.ai_calls_used or 0) + report.ai_calls_used
            job.ai_tokens_used = int(job.ai_tokens_used or 0) + report.ai_tokens_used

            if report.company_name and (
                not company.name
                or company.name.lower() == domain
                or company.name.lower() == domain.split(".")[0].lower()
            ):
                company.name = report.company_name[:255]
            if report.description and not company.description:
                company.description = report.description
            if report.address and not company.address:
                company.address = report.address

            # Priority country & timezone resolution (explicit provider -> JSON-LD/contact -> address)
            loc = resolve_country_and_timezone(
                explicit_country=company.country or report.address_country,
                explicit_region=company.state or report.address_region,
                explicit_city=company.city or report.address_city,
                address_text=company.address or report.address or report.description,
                evidence_url=report.location_source_url or (cand.get("source_url") if company.country else None) or (report.pages_crawled[0] if report.pages_crawled else company.website_url),
            )
            company.country = loc.country_name or company.country
            company.country_code = loc.country_code
            company.state = loc.region or company.state
            company.city = loc.city or company.city
            company.iana_timezone = loc.iana_timezone
            company.timezone_confidence = loc.timezone_confidence
            company.location_evidence_url = loc.location_evidence_url
            if loc.country_code or loc.iana_timezone:
                await _add_evidence(
                    db,
                    owner_id=job.owner_id,
                    company_id=company.id,
                    field_name="location",
                    source_provider="website_html" if report.location_source_url else (cand.get("source_provider") or "location_resolver"),
                    source_url=loc.location_evidence_url,
                    source_license="Public website",
                    snippet=loc.evidence_snippet,
                )

            company.legitimacy_signals = report.legitimacy_signals

            if report.pages_crawled:
                company.crawl_status = "crawled" if not report.failed_pages else "partial"
                job.websites_crawled = int(job.websites_crawled or 0) + 1
                await _add_evidence(
                    db,
                    owner_id=job.owner_id,
                    company_id=company.id,
                    field_name="website",
                    source_provider="website_html",
                    source_url=report.pages_crawled[0],
                    source_license="Public website",
                    snippet=f"Crawled {len(report.pages_crawled)} page(s)",
                )
            else:
                first_err = report.failed_pages[0]["error"] if report.failed_pages else "No pages fetched"
                company.crawl_status = "skipped_robots" if "robots.txt" in first_err else "failed"
                company.crawl_error = first_err[:500]
                job.failed_domains = int(job.failed_domains or 0) + 1

            # Merge seed people with website-extracted people
            created_people: list[DiscoveredPerson] = []
            for sp in cand.get("seed_people") or []:
                fname = (sp.get("full_name") or "").strip()
                if not fname:
                    continue
                first, last = (fname.split(" ", 1) + [""])[:2]
                from app.lead_finder.extractor import classify_role

                rcat, is_dm = classify_role(sp.get("title_raw") or "")
                person = DiscoveredPerson(
                    owner_id=job.owner_id,
                    company_id=company.id,
                    full_name=fname[:200],
                    first_name=first[:100],
                    last_name=last[:100],
                    title_raw=(sp.get("title_raw") or "")[:200] or None,
                    role_category=rcat,
                    is_decision_maker=is_dm,
                    source_type="user_seed",
                    confidence="high",
                    country_code=company.country_code,
                    country_name=company.country,
                    city=company.city,
                    region=company.state,
                    iana_timezone=company.iana_timezone,
                    timezone_confidence=company.timezone_confidence,
                    location_evidence_url=company.location_evidence_url,
                )
                db.add(person)
                await db.flush()
                created_people.append(person)
                job.people_extracted = int(job.people_extracted or 0) + 1
                if sp.get("email"):
                    ver = await verify_email_candidate(
                        sp["email"],
                        classification="PUBLISHED",
                        mx_cache=mx_cache,
                        skip_dns=skip_dns,
                    )
                    await _persist_email(
                        db, job, company, person, ver, cand.get("source_url") or company.website_url, "Seed email record"
                    )

            for ep in report.people:
                existing_person = (
                    await db.execute(
                        select(DiscoveredPerson).where(
                            DiscoveredPerson.owner_id == job.owner_id,
                            DiscoveredPerson.company_id == company.id,
                            DiscoveredPerson.full_name == ep.full_name[:200],
                        )
                    )
                ).scalar_one_or_none()
                if existing_person:
                    person = existing_person
                else:
                    person = DiscoveredPerson(
                        owner_id=job.owner_id,
                        company_id=company.id,
                        full_name=ep.full_name[:200],
                        first_name=ep.first_name[:100] or None,
                        last_name=ep.last_name[:100] or None,
                        title_raw=ep.title_raw[:200] or None,
                        role_category=ep.role_category,
                        is_decision_maker=ep.is_decision_maker,
                        linkedin_url=ep.linkedin_url,
                        source_type=ep.source_type,
                        confidence=ep.confidence,
                        country_code=company.country_code,
                        country_name=company.country,
                        city=company.city,
                        region=company.state,
                        iana_timezone=company.iana_timezone,
                        timezone_confidence=company.timezone_confidence,
                        location_evidence_url=company.location_evidence_url,
                    )
                    db.add(person)
                    await db.flush()
                    job.people_extracted = int(job.people_extracted or 0) + 1

                created_people.append(person)
                await _add_evidence(
                    db,
                    owner_id=job.owner_id,
                    company_id=company.id,
                    person_id=person.id,
                    field_name="decision_maker",
                    source_provider=ep.source_type,
                    source_url=ep.source_url,
                    source_license="Public website",
                    snippet=ep.snippet,
                )

                if ep.email:
                    ver = await verify_email_candidate(
                        ep.email,
                        classification="PUBLISHED",
                        mx_cache=mx_cache,
                        skip_dns=skip_dns,
                    )
                    await _persist_email(
                        db, job, company, person, ver, ep.source_url, ep.snippet
                    )

            # Persist general visible/mailto company emails
            for ee in report.emails:
                ver = await verify_email_candidate(
                    ee.email,
                    classification="PUBLISHED",
                    mx_cache=mx_cache,
                    skip_dns=skip_dns,
                )
                if icp_dict.get("exclude_free_emails") and ver.is_free_provider:
                    continue
                if icp_dict.get("exclude_role_based_emails") and ver.is_role_based:
                    continue
                matched_person = None
                for p in created_people:
                    if p.first_name and p.first_name.lower() in ee.email.split("@")[0].lower():
                        matched_person = p
                        break
                await _persist_email(
                    db, job, company, matched_person, ver, ee.source_url, ee.snippet
                )

            # Optional pattern inference ONLY when allowed by ICP and person lacks published email
            if icp_dict.get("allow_inferred_email") and created_people:
                for p in created_people:
                    has_em = (
                        await db.execute(
                            select(DiscoveredEmail.id).where(
                                DiscoveredEmail.owner_id == job.owner_id,
                                DiscoveredEmail.company_id == company.id,
                                DiscoveredEmail.person_id == p.id,
                            )
                        )
                    ).scalar_one_or_none()
                    if has_em:
                        continue
                    cands_inf = infer_email_candidates_for_person(
                        p.first_name or "", p.last_name or "", domain
                    )
                    if cands_inf:
                        addr, pat = cands_inf[0]
                        ver = await verify_email_candidate(
                            addr,
                            classification="INFERRED",
                            mx_cache=mx_cache,
                            skip_dns=skip_dns,
                        )
                        await _persist_email(
                            db,
                            job,
                            company,
                            p,
                            ver,
                            company.website_url,
                            f"Pattern inferred ({pat}) from {p.full_name} @ {domain}",
                            pattern_used=pat,
                        )

            # Compute deterministic ICP scores
            company_emails = (
                await db.execute(
                    select(DiscoveredEmail).where(
                        DiscoveredEmail.owner_id == job.owner_id,
                        DiscoveredEmail.company_id == company.id,
                    )
                )
            ).scalars().all()
            if created_people:
                for p in created_people:
                    p_email = next((e for e in company_emails if e.person_id == p.id), None) or (
                        company_emails[0] if company_emails else None
                    )
                    bd = compute_icp_score(icp=icp_dict, company=company, person=p, email=p_email)
                    db.add(
                        LeadScore(
                            owner_id=job.owner_id,
                            company_id=company.id,
                            person_id=p.id,
                            icp_profile_id=job.icp_profile_id,
                            total_score=bd.total_score,
                            industry_score=bd.industry_score,
                            geography_score=bd.geography_score,
                            decision_maker_score=bd.decision_maker_score,
                            size_score=bd.size_score,
                            legitimacy_score=bd.legitimacy_score,
                            email_score=bd.email_score,
                            score_reasons=bd.score_reasons,
                            weights_used=bd.weights_used,
                        )
                    )
            else:
                best_email = company_emails[0] if company_emails else None
                bd = compute_icp_score(icp=icp_dict, company=company, person=None, email=best_email)
                db.add(
                    LeadScore(
                        owner_id=job.owner_id,
                        company_id=company.id,
                        person_id=None,
                        icp_profile_id=job.icp_profile_id,
                        total_score=bd.total_score,
                        industry_score=bd.industry_score,
                        geography_score=bd.geography_score,
                        decision_maker_score=bd.decision_maker_score,
                        size_score=bd.size_score,
                        legitimacy_score=bd.legitimacy_score,
                        email_score=bd.email_score,
                        score_reasons=bd.score_reasons,
                        weights_used=bd.weights_used,
                    )
                )

            processed_domains.add(domain)
            checkpoint["processed_domains"] = list(processed_domains)
            job.checkpoint_state = checkpoint
            await db.commit()

        except Exception as exc:
            log.warning("Discovery crawl error for %s: %s", domain, exc)
            await db.rollback()
            job = (
                await db.execute(select(DiscoveryJob).where(DiscoveryJob.id == discovery_job_id))
            ).scalar_one()
            processed_domains.add(domain)
            checkpoint["processed_domains"] = list(processed_domains)
            job.checkpoint_state = checkpoint
            job.failed_domains = int(job.failed_domains or 0) + 1
            await db.commit()

    await db.refresh(job)
    if job.status != "cancelled":
        job.status = "completed"
        job.finished_at = utcnow()
        await db.commit()
    return job


async def _persist_email(
    db: AsyncSession,
    job: DiscoveryJob,
    company: DiscoveredCompany,
    person: Optional[DiscoveredPerson],
    ver: Any,
    source_url: str,
    snippet: str,
    pattern_used: Optional[str] = None,
) -> Optional[DiscoveredEmail]:
    existing = (
        await db.execute(
            select(DiscoveredEmail).where(
                DiscoveredEmail.owner_id == job.owner_id,
                DiscoveredEmail.company_id == company.id,
                DiscoveredEmail.email == ver.email,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    em = DiscoveredEmail(
        owner_id=job.owner_id,
        company_id=company.id,
        person_id=person.id if person else None,
        email=ver.email,
        domain=ver.domain or company.domain,
        classification=ver.classification,
        verification_status=ver.verification_status,
        is_role_based=ver.is_role_based,
        is_free_provider=ver.is_free_provider,
        is_disposable=ver.is_disposable,
        mx_valid=ver.mx_valid,
        mx_records=ver.mx_records,
        verification_note=ver.verification_note,
        pattern_used=pattern_used,
        evidence_snippet=snippet[:500] if snippet else None,
    )
    db.add(em)
    await db.flush()

    job.emails_found = int(job.emails_found or 0) + 1
    if ver.classification == "PUBLISHED":
        job.published_count = int(job.published_count or 0) + 1
    elif ver.classification == "INFERRED":
        job.inferred_count = int(job.inferred_count or 0) + 1
    if ver.mx_valid and ver.classification == "PUBLISHED":
        job.verified_count = int(job.verified_count or 0) + 1

    await _add_evidence(
        db,
        owner_id=job.owner_id,
        company_id=company.id,
        person_id=person.id if person else None,
        email_id=em.id,
        field_name="email",
        source_provider="dns_mx" if ver.classification == "INFERRED" else "website_html",
        source_url=source_url,
        source_license="Public website",
        snippet=f"{ver.classification} ({ver.verification_status}): {snippet[:220]}",
    )
    return em
