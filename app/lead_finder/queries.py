"""Dynamic ICP search query generator (location, industry, keywords, titles)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


DESIGNATION_LABELS: dict[str, list[str]] = {
    "founder": ["founder"],
    "co_founder": ["co-founder", "cofounder"],
    "ceo": ["ceo", "chief executive officer"],
    "executive": ["cto", "coo", "cfo", "cmo", "vp", "head of", "managing director"],
    "director": ["director"],
    "manager": ["manager"],
    "other_decision_maker": ["owner", "partner", "principal"],
}


@dataclass
class GeneratedQueryPlan:
    search_queries: list[str]
    entity_terms: list[str]
    location_terms: list[str]
    designation_terms: list[str]
    excluded_terms: list[str]


def _clean_list(items: Any) -> list[str]:
    if not items:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = str(raw or "").strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def generate_icp_queries(icp: Any) -> GeneratedQueryPlan:
    """Build search queries, entity lookup phrases, and geographic filters from an ICP object or dict."""
    if isinstance(icp, dict):
        get = icp.get
    else:
        get = lambda k, d=None: getattr(icp, k, d)

    industries = _clean_list(get("industries", []))
    sub_industries = _clean_list(get("sub_industries", []))
    countries = _clean_list(get("countries", []))
    states = _clean_list(get("states", []))
    cities = _clean_list(get("cities", []))
    company_types = _clean_list(get("company_types", []))
    keywords = _clean_list(get("keywords", []))
    excluded = _clean_list(get("excluded_keywords", []))
    designations = _clean_list(get("target_designations", []))

    entity_terms = _clean_list(industries + sub_industries + keywords + company_types)
    location_terms = _clean_list(cities + states + countries)

    designation_terms: list[str] = []
    for d in designations:
        key = d.lower().replace("-", "_").replace(" ", "_")
        if key in DESIGNATION_LABELS:
            designation_terms.extend(DESIGNATION_LABELS[key])
        else:
            designation_terms.append(d)
    designation_terms = _clean_list(designation_terms)

    queries: list[str] = []
    primary_topics = _clean_list(industries + sub_industries + keywords)[:4]
    primary_locs = _clean_list(cities + countries)[:3]

    if not primary_topics:
        primary_topics = ["company"]

    neg_suffix = " ".join(f"-{w}" for w in excluded[:4] if " " not in w)

    for topic in primary_topics:
        if primary_locs:
            for loc in primary_locs:
                q = f"{topic} {loc}".strip()
                if company_types:
                    q = f"{q} {company_types[0]}"
                if neg_suffix:
                    q = f"{q} {neg_suffix}"
                queries.append(q.strip())
        else:
            q = topic
            if company_types:
                q = f"{q} {company_types[0]}"
            if neg_suffix:
                q = f"{q} {neg_suffix}"
            queries.append(q.strip())

    # Add leadership-focused query variant for web search providers
    if primary_topics and designation_terms:
        loc_part = primary_locs[0] if primary_locs else ""
        queries.append(f"{primary_topics[0]} {loc_part} {designation_terms[0]}".strip())

    deduped_queries = _clean_list(queries)[:10]
    return GeneratedQueryPlan(
        search_queries=deduped_queries,
        entity_terms=entity_terms,
        location_terms=location_terms,
        designation_terms=designation_terms,
        excluded_terms=excluded,
    )
