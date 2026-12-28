"""Deterministic website intelligence, JSON-LD, decision-maker & email extractor."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.lead_finder.config import MAX_PAGES_PER_DOMAIN
from app.lead_finder.security import SafeFetchResult, normalize_domain, safe_fetch_url

# High-value leadership / contact page paths
PRIORITY_PATHS = (
    "/about",
    "/about-us",
    "/team",
    "/our-team",
    "/leadership",
    "/management",
    "/founder",
    "/founders",
    "/company",
    "/contact",
    "/contact-us",
    "/press",
    "/news",
)

EMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")
LINKEDIN_PERSON_REGEX = re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+", re.I)

_IGNORED_EMAIL_DOMAINS = {
    "sentry.io",
    "sentry-next.wixpress.com",
    "wixpress.com",
    "w3.org",
    "schema.org",
    "example.org",
}
_ASSET_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js", ".woff", ".woff2")


@dataclass
class ExtractedPerson:
    full_name: str
    first_name: str
    last_name: str
    title_raw: str
    role_category: str
    is_decision_maker: bool
    linkedin_url: Optional[str] = None
    email: Optional[str] = None
    source_type: str = "deterministic_html"
    confidence: str = "medium"
    source_url: str = ""
    snippet: str = ""


@dataclass
class ExtractedEmail:
    email: str
    source_url: str
    snippet: str
    person_hint: Optional[str] = None


@dataclass
class CompanyExtractionReport:
    company_name: Optional[str] = None
    description: Optional[str] = None
    address: Optional[str] = None
    address_country: Optional[str] = None
    address_region: Optional[str] = None
    address_city: Optional[str] = None
    location_source_url: Optional[str] = None
    industry_hints: list[str] = field(default_factory=list)
    pages_crawled: list[str] = field(default_factory=list)
    failed_pages: list[dict[str, str]] = field(default_factory=list)
    people: list[ExtractedPerson] = field(default_factory=list)
    emails: list[ExtractedEmail] = field(default_factory=list)
    legitimacy_signals: dict[str, Any] = field(default_factory=dict)
    ai_calls_used: int = 0
    ai_tokens_used: int = 0


def split_full_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in re.split(r"\s+", full_name.strip()) if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], " ".join(parts[1:])


def classify_role(title_raw: str) -> tuple[str, bool]:
    """Classify job title without ever conflating CEO with Founder."""
    t = re.sub(r"\s+", " ", (title_raw or "").strip().lower())
    if not t:
        return "other_decision_maker", False

    if re.search(r"\bco[-\s]?founder\b", t):
        return "co_founder", True
    if re.search(r"\bfounder\b", t):
        return "founder", True
    if re.search(r"\b(ceo|chief\s+executive\s+officer)\b", t):
        return "ceo", True
    if re.search(
        r"\b(cto|cfo|coo|cmo|cro|cio|cpo|chief\s+[a-z]+\s+officer|president|vp|vice\s+president|managing\s+director|managing\s+partner|head\s+of)\b",
        t,
    ):
        return "executive", True
    if re.search(r"\bdirector\b", t):
        return "director", True
    if re.search(r"\bmanager\b", t):
        return "manager", True
    if re.search(r"\b(owner|partner|principal|chairperson|chairman)\b", t):
        return "other_decision_maker", True
    return "other_decision_maker", False


class _PageParser(HTMLParser):
    """Lightweight deterministic HTML parser for links, metadata, JSON-LD, and text blocks."""

    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.title = ""
        self.meta_description = ""
        self.og_site_name = ""
        self.json_ld_blocks: list[str] = []
        self.mailto_links: list[tuple[str, str]] = []
        self.internal_links: list[str] = []
        self.linkedin_links: list[str] = []
        self.text_segments: list[str] = []

        self._in_title = False
        self._in_script_ld = False
        self._in_ignored = False
        self._in_a = False
        self._current_href = ""
        self._current_a_text: list[str] = []
        self._ld_buf: list[str] = []
        self._text_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "title":
            self._in_title = True
        elif t in ("script", "style", "noscript", "svg"):
            if t == "script" and "ld+json" in attr_map.get("type", "").lower():
                self._in_script_ld = True
                self._ld_buf = []
            else:
                self._in_ignored = True
        elif t == "meta":
            name = attr_map.get("name", "").lower()
            prop = attr_map.get("property", "").lower()
            content = attr_map.get("content", "").strip()
            if name == "description" and content and not self.meta_description:
                self.meta_description = content
            elif prop == "og:site_name" and content and not self.og_site_name:
                self.og_site_name = content
        elif t == "a":
            self._in_a = True
            self._current_href = attr_map.get("href", "").strip()
            self._current_a_text = []
            if self._current_href.lower().startswith("mailto:"):
                addr = self._current_href[7:].split("?", 1)[0].strip().lower()
                if addr:
                    self.mailto_links.append((addr, ""))
            elif "linkedin.com/in/" in self._current_href.lower():
                self.linkedin_links.append(self._current_href)
            elif self._current_href and not self._current_href.startswith(("#", "javascript:", "tel:")):
                abs_url = urljoin(self.base_url, self._current_href)
                self.internal_links.append(abs_url)

        elif t in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "section", "article", "tr", "span", "td", "th", "br"):
            seg = re.sub(r"\s+", " ", "".join(self._text_buf)).strip()
            if seg:
                self.text_segments.append(seg)
            self._text_buf = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "script" and self._in_script_ld:
            self._in_script_ld = False
            raw = "".join(self._ld_buf).strip()
            if raw:
                self.json_ld_blocks.append(raw)
        elif t in ("script", "style", "noscript", "svg"):
            self._in_ignored = False
        elif t == "a":
            if self._current_href.lower().startswith("mailto:") and self.mailto_links:
                addr, _ = self.mailto_links[-1]
                self.mailto_links[-1] = (addr, " ".join(self._current_a_text).strip())
            self._in_a = False
            self._current_href = ""
            self._text_buf.append(" ")
        elif t in ("p", "div", "li", "h1", "h2", "h3", "h4", "h5", "section", "article", "tr", "span", "td", "th"):
            seg = re.sub(r"\s+", " ", "".join(self._text_buf)).strip()
            if seg:
                self.text_segments.append(seg)
            self._text_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_script_ld:
            self._ld_buf.append(data)
            return
        if self._in_ignored:
            return
        if self._in_title:
            self.title += data
            return
        if self._in_a:
            self._current_a_text.append(data)
        self._text_buf.append(data)

    def finalize_text(self) -> list[str]:
        tail = re.sub(r"\s+", " ", "".join(self._text_buf)).strip()
        if tail:
            self.text_segments.append(tail)
            self._text_buf = []
        return self.text_segments


def _extract_from_json_ld(raw_blocks: list[str], source_url: str) -> tuple[dict[str, Any], list[ExtractedPerson], list[ExtractedEmail]]:
    org_info: dict[str, Any] = {}
    people: list[ExtractedPerson] = []
    emails: list[ExtractedEmail] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
            return
        if not isinstance(node, dict):
            return

        typ = node.get("@type")
        types = [typ] if isinstance(typ, str) else (typ if isinstance(typ, list) else [])
        types_l = [str(x).lower() for x in types]

        if any(t in ("organization", "corporation", "localbusiness", "company") for t in types_l):
            if node.get("name") and not org_info.get("name"):
                org_info["name"] = str(node["name"]).strip()
            if node.get("description") and not org_info.get("description"):
                org_info["description"] = str(node["description"]).strip()
            if isinstance(node.get("address"), dict):
                parts = [
                    node["address"].get("streetAddress"),
                    node["address"].get("addressLocality"),
                    node["address"].get("addressRegion"),
                    node["address"].get("postalCode"),
                    node["address"].get("addressCountry"),
                ]
                addr = ", ".join(str(p).strip() for p in parts if p)
                if addr:
                    org_info["address"] = addr
                if node["address"].get("addressCountry"):
                    org_info["address_country"] = str(node["address"]["addressCountry"]).strip()
                if node["address"].get("addressRegion"):
                    org_info["address_region"] = str(node["address"]["addressRegion"]).strip()
                if node["address"].get("addressLocality"):
                    org_info["address_city"] = str(node["address"]["addressLocality"]).strip()
            if node.get("email"):
                em = str(node["email"]).replace("mailto:", "").strip().lower()
                if EMAIL_REGEX.fullmatch(em):
                    emails.append(
                        ExtractedEmail(
                            email=em,
                            source_url=source_url,
                            snippet=f"JSON-LD Organization.email: {em}",
                        )
                    )
            for rel_key in ("founder", "founders", "employee", "employees", "member", "members"):
                if rel_key in node:
                    rel_val = node[rel_key]
                    rel_items = rel_val if isinstance(rel_val, list) else [rel_val]
                    for p in rel_items:
                        if isinstance(p, dict):
                            p = dict(p)
                            if rel_key in ("founder", "founders") and not p.get("jobTitle"):
                                p["jobTitle"] = "Founder"
                            walk(p)

        elif "person" in types_l:
            full_name = str(node.get("name") or "").strip()
            title_raw = str(node.get("jobTitle") or node.get("roleName") or "").strip()
            if full_name and len(full_name.split()) >= 2:
                first, last = split_full_name(full_name)
                role_cat, is_dm = classify_role(title_raw)
                same_as = node.get("sameAs") or []
                if isinstance(same_as, str):
                    same_as = [same_as]
                li = next((s for s in same_as if "linkedin.com/in/" in str(s).lower()), None)
                em = None
                if node.get("email"):
                    cand = str(node["email"]).replace("mailto:", "").strip().lower()
                    if EMAIL_REGEX.fullmatch(cand):
                        em = cand
                        emails.append(
                            ExtractedEmail(
                                email=em,
                                source_url=source_url,
                                snippet=f"JSON-LD Person ({full_name}): {em}",
                                person_hint=full_name,
                            )
                        )
                people.append(
                    ExtractedPerson(
                        full_name=full_name,
                        first_name=first,
                        last_name=last,
                        title_raw=title_raw,
                        role_category=role_cat,
                        is_decision_maker=is_dm or role_cat in ("founder", "co_founder", "ceo", "executive", "director", "manager"),
                        linkedin_url=li,
                        email=em,
                        source_type="json_ld",
                        confidence="high",
                        source_url=source_url,
                        snippet=f"JSON-LD Person: {full_name} — {title_raw}"[:300],
                    )
                )

        if "@graph" in node:
            walk(node["@graph"])
        if "contactPoint" in node:
            cp = node["contactPoint"]
            cp_list = cp if isinstance(cp, list) else [cp]
            for c in cp_list:
                if isinstance(c, dict) and c.get("email"):
                    em = str(c["email"]).replace("mailto:", "").strip().lower()
                    if EMAIL_REGEX.fullmatch(em):
                        emails.append(
                            ExtractedEmail(
                                email=em,
                                source_url=source_url,
                                snippet=f"JSON-LD ContactPoint: {em}",
                            )
                        )

    for raw in raw_blocks:
        try:
            data = json.loads(raw)
        except Exception:
            continue
        walk(data)
    return org_info, people, emails


# Pattern like "Jane Doe — Co-Founder & CTO" or "John Smith, Chief Executive Officer"
_PERSON_TITLE_PATTERNS = [
    re.compile(
        r"\b([A-Z][a-z]{1,20}(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-z'\-]{1,24}){1,2})\s*(?:[-–—|,:]|\bis\b)\s*"
        r"((?:Co[-\s]?Founder|Founder|Chief\s+[A-Za-z]+\s+Officer|CEO|CTO|CFO|COO|CMO|CRO|"
        r"Managing\s+Director|Managing\s+Partner|President|Vice\s+President|VP|Head\s+of|Director|Manager|Owner|Partner)"
        r"(?:\s*(?:&|and|/|of|,)\s*[A-Za-z\s]{1,35})?)",
        re.M,
    ),
]


def _extract_people_from_text(segments: list[str], source_url: str) -> list[ExtractedPerson]:
    found: list[ExtractedPerson] = []
    seen_names: set[str] = set()
    for seg in segments:
        if len(seg) > 600:
            continue
        for pat in _PERSON_TITLE_PATTERNS:
            for match in pat.finditer(seg):
                name = match.group(1).strip()
                title = match.group(2).strip(" ,.;:-")
                # Reject obvious non-person header phrases
                if any(
                    bad in name.lower()
                    for bad in ("about us", "our team", "contact us", "privacy policy", "terms of", "copyright")
                ):
                    continue
                if name.lower() in seen_names:
                    continue
                role_cat, is_dm = classify_role(title)
                if not is_dm:
                    continue
                seen_names.add(name.lower())
                first, last = split_full_name(name)
                found.append(
                    ExtractedPerson(
                        full_name=name,
                        first_name=first,
                        last_name=last,
                        title_raw=title[:180],
                        role_category=role_cat,
                        is_decision_maker=is_dm,
                        source_type="deterministic_html",
                        confidence="medium",
                        source_url=source_url,
                        snippet=seg[:300],
                    )
                )
    return found


def _filter_visible_emails(
    raw_text: str,
    mailto_links: list[tuple[str, str]],
    target_domain: str,
    source_url: str,
) -> list[ExtractedEmail]:
    out: list[ExtractedEmail] = []
    seen: set[str] = set()

    def accept(addr: str, snippet: str) -> None:
        addr = addr.strip().lower()
        if not addr or addr in seen:
            return
        if any(addr.endswith(ext) for ext in _ASSET_EXTENSIONS):
            return
        dom = addr.split("@", 1)[-1]
        if dom in _IGNORED_EMAIL_DOMAINS and target_domain != dom:
            return
        seen.add(addr)
        out.append(ExtractedEmail(email=addr, source_url=source_url, snippet=snippet[:300]))

    for addr, label in mailto_links:
        accept(addr, f"mailto:{addr}" + (f" ({label})" if label else ""))

    for match in EMAIL_REGEX.finditer(raw_text):
        addr = match.group(0).lower()
        start = max(0, match.start() - 60)
        end = min(len(raw_text), match.end() + 60)
        snippet = re.sub(r"\s+", " ", raw_text[start:end]).strip()
        accept(addr, snippet)
    return out


async def _optional_ai_fallback_extract(
    db: Optional[AsyncSession],
    page_text: str,
    source_url: str,
) -> tuple[list[ExtractedPerson], int, int]:
    """Extract decision-makers ONLY when text verbatim-validates returned strings (no hallucination)."""
    if db is None or not page_text.strip():
        return [], 0, 0
    try:
        from any_llm import acompletion
        from app.ai_classifier import _get_feature_settings
    except Exception:
        return [], 0, 0

    provider, model, api_key = await _get_feature_settings(db, "lead_finder_extractor")
    if not api_key:
        return [], 0, 0

    clipped = page_text[:5000]
    prompt = (
        "Extract ONLY explicitly named leadership or decision-maker people and exact job titles "
        "from the website text below. Never guess, infer, or invent names or emails. "
        "Return strict JSON: {\"people\": [{\"name\": \"...\", \"title\": \"...\"}]}.\n\n"
        f"TEXT:\n{clipped}"
    )
    try:
        resp = await acompletion(
            model=f"{provider}:{model}",
            messages=[{"role": "user", "content": prompt}],
            api_key=api_key,
            temperature=0.0,
            max_tokens=400,
        )
        content = ((resp.choices[0].message.content) if resp and resp.choices else "") or ""
        usage = getattr(resp, "usage", None)
        tokens = int(getattr(usage, "total_tokens", 0) or 0)
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            return [], 1, tokens
        parsed = json.loads(m.group(0))
        haystack = clipped.lower()
        out: list[ExtractedPerson] = []
        for p in parsed.get("people") or []:
            if not isinstance(p, dict):
                continue
            name = str(p.get("name") or "").strip()
            title = str(p.get("title") or "").strip()
            # CRITICAL anti-hallucination guard: both name & title MUST appear in source text
            if not name or not title:
                continue
            if name.lower() not in haystack or title.lower() not in haystack:
                continue
            role_cat, is_dm = classify_role(title)
            if not is_dm:
                continue
            first, last = split_full_name(name)
            out.append(
                ExtractedPerson(
                    full_name=name,
                    first_name=first,
                    last_name=last,
                    title_raw=title[:180],
                    role_category=role_cat,
                    is_decision_maker=True,
                    source_type="ai_verified",
                    confidence="medium",
                    source_url=source_url,
                    snippet=f"AI-verified in source text: {name} — {title}"[:300],
                )
            )
        return out, 1, tokens
    except Exception:
        return [], 1, 0


async def crawl_company_website(
    website_url: str,
    *,
    db: Optional[AsyncSession] = None,
    allow_ai_fallback: bool = False,
    allow_test_localhost: bool = False,
    client: Optional[httpx.AsyncClient] = None,
) -> CompanyExtractionReport:
    """Crawl homepage + prioritized leadership/contact pages deterministically and safely."""
    report = CompanyExtractionReport()
    domain = normalize_domain(website_url)
    parsed_base = urlparse(website_url)
    base_origin = f"{parsed_base.scheme}://{parsed_base.netloc}"

    urls_to_visit: list[str] = [website_url]
    for slug in PRIORITY_PATHS:
        urls_to_visit.append(urljoin(base_origin + "/", slug.lstrip("/")))

    visited: set[str] = set()
    all_segments: list[str] = []
    best_about_url = website_url
    seen_people_keys: set[str] = set()
    seen_emails: set[str] = set()

    own_client = client is None
    if own_client:
        client = httpx.AsyncClient()

    try:
        idx = 0
        while idx < len(urls_to_visit) and len(report.pages_crawled) < MAX_PAGES_PER_DOMAIN:
            target = urls_to_visit[idx]
            idx += 1
            canon = target.rstrip("/").lower()
            if canon in visited:
                continue
            visited.add(canon)

            res: SafeFetchResult = await safe_fetch_url(
                target,
                client=client,
                respect_robots=True,
                allow_test_localhost=allow_test_localhost,
            )
            if not res.ok:
                # Only record homepage failure or explicit non-404 errors
                if len(report.pages_crawled) == 0 or res.status_code != 404:
                    report.failed_pages.append({"url": target, "error": res.error})
                continue

            report.pages_crawled.append(res.final_url)
            parser = _PageParser(res.final_url)
            parser.feed(res.text)
            segments = parser.finalize_text()
            page_plain = "\n".join(segments)
            all_segments.extend(segments)

            if parser.og_site_name and not report.company_name:
                report.company_name = parser.og_site_name
            elif parser.title and not report.company_name and len(report.pages_crawled) == 1:
                report.company_name = parser.title.split(" - ")[0].split(" | ")[0].strip()[:180]
            if parser.meta_description and not report.description:
                report.description = parser.meta_description[:500]

            lower_url = res.final_url.lower()
            if any(k in lower_url for k in ("about", "team", "leadership", "founder")):
                best_about_url = res.final_url

            # Legitimacy signals from discovered footer/nav links
            all_links_lower = " ".join(parser.internal_links).lower()
            if "privacy" in all_links_lower:
                report.legitimacy_signals["has_privacy_page"] = True
            if "terms" in all_links_lower:
                report.legitimacy_signals["has_terms_page"] = True
            if "contact" in all_links_lower or "/contact" in lower_url:
                report.legitimacy_signals["has_contact_page"] = True
            if parser.linkedin_links:
                report.legitimacy_signals["has_linkedin_links"] = True

            # Queue discovered same-domain leadership/contact links not yet scheduled
            for link in parser.internal_links:
                l_dom = normalize_domain(link)
                if l_dom == domain and any(
                    kw in link.lower() for kw in ("about", "team", "leader", "founder", "contact", "company")
                ):
                    if link.rstrip("/").lower() not in visited and link not in urls_to_visit:
                        urls_to_visit.append(link)

            # 1) JSON-LD
            org_ld, ld_people, ld_emails = _extract_from_json_ld(parser.json_ld_blocks, res.final_url)
            if org_ld.get("name"):
                report.company_name = org_ld["name"]
            if org_ld.get("description") and not report.description:
                report.description = org_ld["description"][:500]
            if org_ld.get("address"):
                report.address = org_ld["address"]
                report.location_source_url = res.final_url
            if org_ld.get("address_country") and not report.address_country:
                report.address_country = org_ld["address_country"]
            if org_ld.get("address_region") and not report.address_region:
                report.address_region = org_ld["address_region"]
            if org_ld.get("address_city") and not report.address_city:
                report.address_city = org_ld["address_city"]

            # Extract textual address hints from contact/about/footer text if structured LD missing
            if not report.address and any(k in lower_url for k in ("contact", "about", "company")) or (not report.address and len(report.pages_crawled) == 1):
                for seg in segments:
                    if re.search(r"\b(?:India|United States|USA|United Arab Emirates|UAE|Dubai|Bengaluru|Mumbai|Delhi|Austin|New York|San Francisco|Chicago|Boston)\b", seg, re.I) and len(seg) < 220:
                        if any(clue in seg.lower() for clue in ("address", "hq", "headquarter", "office", "located", "street", "road", "ave", "blvd", "india", "usa", "uae", "dubai")):
                            report.address = seg
                            report.location_source_url = res.final_url
                            break

            for p in ld_people:
                pk = p.full_name.lower()
                if pk not in seen_people_keys:
                    seen_people_keys.add(pk)
                    report.people.append(p)
            for em in ld_emails:
                if em.email not in seen_emails:
                    seen_emails.add(em.email)
                    report.emails.append(em)

            # 2) Deterministic HTML pattern extraction
            for p in _extract_people_from_text(segments, res.final_url):
                pk = p.full_name.lower()
                if pk not in seen_people_keys:
                    seen_people_keys.add(pk)
                    report.people.append(p)

            # 3) Visible & mailto emails
            for em in _filter_visible_emails(res.text, parser.mailto_links, domain, res.final_url):
                if em.email not in seen_emails:
                    seen_emails.add(em.email)
                    report.emails.append(em)

        # Optional AI fallback ONLY if deterministic + JSON-LD found zero decision-makers
        if allow_ai_fallback and not report.people and all_segments:
            ai_people, calls, tokens = await _optional_ai_fallback_extract(
                db, "\n".join(all_segments), best_about_url
            )
            report.ai_calls_used += calls
            report.ai_tokens_used += tokens
            for p in ai_people:
                if p.full_name.lower() not in seen_people_keys:
                    seen_people_keys.add(p.full_name.lower())
                    report.people.append(p)

        report.legitimacy_signals["pages_crawled"] = len(report.pages_crawled)
        report.legitimacy_signals["has_https"] = website_url.lower().startswith("https://")
        return report
    finally:
        if own_client and client is not None:
            await client.aclose()
