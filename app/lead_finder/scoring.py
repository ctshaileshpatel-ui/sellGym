"""Explainable deterministic 0-100 ICP lead scoring engine."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.lead_finder.config import DEFAULT_SCORING_WEIGHTS


@dataclass
class ScoreBreakdown:
    total_score: int
    industry_score: int
    geography_score: int
    decision_maker_score: int
    size_score: int
    legitimacy_score: int
    email_score: int
    score_reasons: list[str] = field(default_factory=list)
    weights_used: dict[str, int] = field(default_factory=dict)


def _norm_weights(raw: Optional[dict[str, Any]]) -> dict[str, int]:
    merged = dict(DEFAULT_SCORING_WEIGHTS)
    if isinstance(raw, dict):
        for k in merged:
            if k in raw and raw[k] is not None:
                try:
                    merged[k] = max(0, int(raw[k]))
                except (TypeError, ValueError):
                    pass
    return merged


def compute_icp_score(
    *,
    icp: Any,
    company: Any,
    person: Optional[Any] = None,
    email: Optional[Any] = None,
) -> ScoreBreakdown:
    """Compute a transparent, deterministic 0-100 ICP fit score with human-readable reasons."""
    get_icp = icp.get if isinstance(icp, dict) else lambda k, d=None: getattr(icp, k, d)
    get_co = company.get if isinstance(company, dict) else lambda k, d=None: getattr(company, k, d)

    weights = _norm_weights(get_icp("scoring_weights", {}))
    reasons: list[str] = []

    # 1. Industry / keyword match (default max 25)
    w_ind = weights["industry"]
    ind_terms = [
        str(x).strip().lower()
        for x in (get_icp("industries", []) or [])
        + (get_icp("sub_industries", []) or [])
        + (get_icp("keywords", []) or [])
        if str(x).strip()
    ]
    co_blob = " ".join(
        str(get_co(k, "") or "") for k in ("name", "industry", "sub_industry", "company_type", "description")
    ).lower()
    excluded = [str(x).strip().lower() for x in (get_icp("excluded_keywords", []) or []) if str(x).strip()]

    if excluded and any(ex in co_blob for ex in excluded):
        ind_score = 0
        reasons.append("Excluded keyword matched in company profile (0 industry pts)")
    elif not ind_terms:
        ind_score = round(w_ind * 0.6)
        reasons.append("No strict industry filter configured")
    else:
        matched = [t for t in ind_terms if t in co_blob]
        if matched:
            ratio = min(1.0, len(matched) / min(2, len(ind_terms)))
            ind_score = round(w_ind * (0.65 + 0.35 * ratio))
            reasons.append(f"Matched industry/keywords: {', '.join(matched[:3])} (+{ind_score})")
        else:
            ind_score = 0
            reasons.append("No target industry keywords matched on company profile (+0)")

    # 2. Geography match (default max 15)
    w_geo = weights["geography"]
    target_geos = [
        str(x).strip().lower()
        for x in (get_icp("countries", []) or []) + (get_icp("states", []) or []) + (get_icp("cities", []) or [])
        if str(x).strip()
    ]
    co_geo_blob = " ".join(
        str(get_co(k, "") or "") for k in ("country", "state", "city", "address", "description")
    ).lower()
    if not target_geos:
        geo_score = round(w_geo * 0.67)
        reasons.append("Global geography target (+10 default)")
    else:
        geo_matched = [g for g in target_geos if g in co_geo_blob]
        if geo_matched:
            geo_score = w_geo
            reasons.append(f"Matched geography: {', '.join(geo_matched[:2])} (+{geo_score})")
        else:
            geo_score = 0
            reasons.append("Target geography not confirmed on company record (+0)")

    # 3. Decision-maker title relevance (default max 25)
    w_dm = weights["decision_maker"]
    target_roles = {str(r).strip().lower() for r in (get_icp("target_designations", []) or []) if str(r).strip()}
    if person is None:
        dm_score = 0
        reasons.append("No named decision-maker extracted (+0)")
    else:
        p_get = person.get if isinstance(person, dict) else lambda k, d=None: getattr(person, k, d)
        role_cat = str(p_get("role_category", "") or "").lower()
        is_dm = bool(p_get("is_decision_maker", False))
        title_raw = str(p_get("title_raw", "") or "")
        if target_roles and role_cat in target_roles:
            dm_score = w_dm
            reasons.append(f"Exact target designation match: {title_raw or role_cat} (+{dm_score})")
        elif is_dm:
            dm_score = round(w_dm * 0.72)
            reasons.append(f"Leadership role extracted ({title_raw or role_cat}) (+{dm_score})")
        else:
            dm_score = round(w_dm * 0.25)
            reasons.append(f"Non-target contact role ({title_raw or role_cat}) (+{dm_score})")

    # 4. Company size match (default max 10)
    w_size = weights["size"]
    s_min = get_icp("company_size_min", None)
    s_max = get_icp("company_size_max", None)
    emp = get_co("employee_estimate", None)
    if s_min is None and s_max is None:
        size_score = round(w_size * 0.7)
    elif emp is None:
        size_score = round(w_size * 0.4)
        reasons.append("Headcount estimate unavailable (+4)")
    else:
        ok_min = s_min is None or emp >= int(s_min)
        ok_max = s_max is None or emp <= int(s_max)
        if ok_min and ok_max:
            size_score = w_size
            reasons.append(f"Company headcount ({emp}) within ICP range (+{size_score})")
        else:
            size_score = 0
            reasons.append(f"Company headcount ({emp}) outside ICP range (+0)")

    # 5. Website legitimacy & structure (default max 10)
    w_leg = weights["legitimacy"]
    signals = get_co("legitimacy_signals", {}) or {}
    leg_pts = 0
    if signals.get("has_https"):
        leg_pts += round(w_leg * 0.3)
    if int(signals.get("pages_crawled") or 0) >= 2:
        leg_pts += round(w_leg * 0.3)
    if signals.get("has_contact_page") or signals.get("has_privacy_page") or signals.get("has_linkedin_links"):
        leg_pts += round(w_leg * 0.4)
    leg_score = min(w_leg, leg_pts)
    if leg_score >= round(w_leg * 0.7):
        reasons.append(f"Strong website legitimacy signals (+{leg_score})")

    # 6. Email quality & verification (default max 15)
    w_em = weights["email"]
    if email is None:
        em_score = 0
        reasons.append("No email address associated (+0)")
    else:
        e_get = email.get if isinstance(email, dict) else lambda k, d=None: getattr(email, k, d)
        ver_status = str(e_get("verification_status", "") or "").upper()
        cls = str(e_get("classification", "") or "").upper()
        is_free = bool(e_get("is_free_provider", False))
        is_role = bool(e_get("is_role_based", False))
        is_disp = bool(e_get("is_disposable", False))

        if ver_status == "INVALID" or is_disp:
            em_score = 0
            reasons.append("Email failed validation or is disposable (+0)")
        elif cls == "PUBLISHED" and ver_status in ("VERIFIED", "PUBLISHED"):
            em_score = w_em
            if is_role:
                em_score = max(1, round(w_em * 0.65))
                reasons.append(f"Published role-based address with valid MX (+{em_score})")
            else:
                reasons.append(f"Published email with valid domain MX (+{em_score})")
        elif cls == "PUBLISHED":
            em_score = round(w_em * 0.75)
            reasons.append(f"Published email on source page (+{em_score})")
        elif cls == "INFERRED":
            em_score = round(w_em * 0.4)
            reasons.append(f"Pattern-inferred email (unverified) (+{em_score})")
        else:
            em_score = round(w_em * 0.3)

        if is_free and em_score > 2:
            em_score = max(1, em_score - 3)
            reasons.append("Free webmail provider penalty (-3)")

    raw_total = ind_score + geo_score + dm_score + size_score + leg_score + em_score
    max_possible = sum(weights.values()) or 100
    normalized_total = max(0, min(100, round((raw_total / max_possible) * 100)))

    return ScoreBreakdown(
        total_score=normalized_total,
        industry_score=ind_score,
        geography_score=geo_score,
        decision_maker_score=dm_score,
        size_score=size_score,
        legitimacy_score=leg_score,
        email_score=em_score,
        score_reasons=reasons,
        weights_used=weights,
    )
