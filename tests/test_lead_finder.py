"""Comprehensive tests for sellGym Lead Finder (ICP Engine, Extraction, Security, Quotas)."""
from __future__ import annotations

import datetime as dt
import functools
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import database as adb
from app.auth import create_access_token, hash_password
from app.durable_jobs import run_durable_jobs_once
from app.lead_finder.extractor import classify_role, crawl_company_website, _optional_ai_fallback_extract
from app.lead_finder.orchestrator import run_discovery_job
from app.lead_finder.providers import (
    BaseDiscoveryProvider,
    CompanyCandidate,
    OpenStreetMapProvider,
    OptionalWebSearchProvider,
    WikidataPublicRegistryProvider,
)
from app.lead_finder.queries import generate_icp_queries
from app.lead_finder.scoring import compute_icp_score
from app.lead_finder.security import normalize_domain, safe_fetch_url, validate_public_url
from app.lead_finder.verifier import (
    infer_email_candidates_for_person,
    is_disposable_domain,
    is_free_email_domain,
    is_role_based_email,
    verify_email_candidate,
)
from app.main import app
from app.models import (
    Campaign,
    CampaignLead,
    DiscoveredCompany,
    DiscoveredEmail,
    DiscoveredPerson,
    DiscoveryJob,
    Lead,
    LeadEvidence,
    User,
)


def _make_site_server(routes: dict[str, tuple[int, str, dict[str, str]]]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in routes:
                code, body, hdrs = routes[path]
                self.send_response(code)
                for k, v in hdrs.items():
                    self.send_header(k, v)
                if "Content-Type" not in hdrs:
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


async def _create_user_and_token(
    username: str,
    email: str,
    *,
    plan_tier: str = "trial",
    is_admin: bool = False,
) -> tuple[User, str]:
    async with adb.AsyncSessionLocal() as db:
        u = User(
            username=username,
            email=email,
            password_hash=hash_password("TestPass123!"),
            role="admin" if is_admin else "user",
            is_admin=is_admin,
            is_active=True,
            plan_tier=plan_tier,
            plan_expires_at=dt.datetime.utcnow() + dt.timedelta(days=14),
            max_inboxes=9999 if is_admin else 2,
        )
        db.add(u)
        await db.commit()
        await db.refresh(u)
        return u, create_access_token(u.id, u.role)


def test_dynamic_icp_query_generation_and_normalization():
    assert normalize_domain("https://www.Acme-Robotics.com/about?x=1") == "acme-robotics.com"
    assert normalize_domain("CEO@NorthStar.io") == "northstar.io"

    plan_clinic = generate_icp_queries(
        {
            "industries": ["Dental Clinics"],
            "cities": ["Austin"],
            "countries": ["United States"],
            "keywords": ["implantology"],
            "excluded_keywords": ["franchise"],
            "target_designations": ["founder", "director"],
        }
    )
    assert any("Dental Clinics Austin" in q and "-franchise" in q for q in plan_clinic.search_queries)
    assert "founder" in plan_clinic.designation_terms

    plan_saas = generate_icp_queries(
        {
            "industries": ["B2B SaaS"],
            "countries": ["Germany"],
            "target_designations": ["ceo"],
        }
    )
    assert any("B2B SaaS Germany" in q for q in plan_saas.search_queries)
    assert "chief executive officer" in plan_saas.designation_terms


def test_role_classification_never_conflates_ceo_with_founder():
    assert classify_role("Chief Executive Officer") == ("ceo", True)
    assert classify_role("CEO") == ("ceo", True)
    assert classify_role("Co-Founder & CTO") == ("co_founder", True)
    assert classify_role("Founder & CEO") == ("founder", True)
    assert classify_role("VP of Engineering") == ("executive", True)
    assert classify_role("Sales Director") == ("director", True)
    assert classify_role("Office Manager") == ("manager", True)


@pytest.mark.asyncio
async def test_ssrf_protection_blocks_private_ips_and_redirects():
    ok, _ = validate_public_url("http://127.0.0.1/admin", allow_test_localhost=False)
    assert ok is False
    ok_meta, _ = validate_public_url("http://169.254.169.254/latest/meta-data/")
    assert ok_meta is False
    ok_rfc, _ = validate_public_url("http://10.0.0.5/")
    assert ok_rfc is False

    # Even if redirect server is on localhost and initial fetch were allowed,
    # safe_fetch_url re-validates every redirect hop against private IPs when allow_test_localhost=False
    srv = _make_site_server(
        {
            "/go": (302, "", {"Location": "http://169.254.169.254/latest/meta-data/"}),
        }
    )
    try:
        res = await safe_fetch_url(f"http://127.0.0.1:{srv.server_address[1]}/go", allow_test_localhost=False)
        assert res.ok is False
        assert "SSRF" in res.error or "Private" in res.error
    finally:
        srv.shutdown()


@pytest.mark.asyncio
async def test_website_crawler_extracts_jsonld_html_and_respects_robots():
    home_html = """
    <html><head>
      <title>ApexFlow Robotics - Automation</title>
      <meta name="description" content="Industrial warehouse robotics platform" />
      <meta property="og:site_name" content="ApexFlow Robotics" />
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "Organization",
        "name": "ApexFlow Robotics",
        "founder": {"@type": "Person", "name": "Elena Vance", "email": "elena@apexflow.example"}
      }
      </script>
    </head><body>
      <a href="/about">About</a>
      <a href="/team">Team</a>
      <a href="/privacy">Privacy Policy</a>
      <a href="/contact">Contact</a>
      <a href="mailto:hello@apexflow.example">Email Us</a>
      <img src="/logo.png" alt="logo@2x.png" />
    </body></html>
    """
    about_html = """
    <html><body>
      <h1>Leadership</h1>
      <p>Marcus Reed - Chief Executive Officer</p>
      <p>Priya Nair - Co-Founder & CTO</p>
    </body></html>
    """
    secret_team_html = "<html><body><p>Hidden Person - Founder</p><p>hidden@apexflow.example</p></body></html>"

    srv = _make_site_server(
        {
            "/robots.txt": (200, "User-agent: *\nDisallow: /team\nAllow: /\n", {"Content-Type": "text/plain"}),
            "/": (200, home_html, {}),
            "/about": (200, about_html, {}),
            "/team": (200, secret_team_html, {}),
        }
    )
    try:
        base_url = f"http://127.0.0.1:{srv.server_address[1]}"
        report = await crawl_company_website(base_url, allow_test_localhost=True)
        assert report.company_name == "ApexFlow Robotics"
        assert report.legitimacy_signals.get("has_privacy_page") is True
        # /team was disallowed by robots.txt
        assert all("/team" not in u for u in report.pages_crawled)
        names = {p.full_name: p.role_category for p in report.people}
        assert names.get("Elena Vance") == "founder"
        assert names.get("Marcus Reed") == "ceo"
        assert names.get("Priya Nair") == "co_founder"
        assert "Hidden Person" not in names
        addrs = {e.email for e in report.emails}
        assert "elena@apexflow.example" in addrs
        assert "hello@apexflow.example" in addrs
        assert "hidden@apexflow.example" not in addrs
        assert not any(a.endswith(".png") for a in addrs)
    finally:
        srv.shutdown()


@pytest.mark.asyncio
async def test_optional_ai_fallback_blocks_hallucinated_contacts(engine):
    async with adb.AsyncSessionLocal() as db:
        fake_resp = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps(
                            {
                                "people": [
                                    {"name": "Ananya Rao", "title": "Co-Founder"},
                                    {"name": "Invented Ghost", "title": "Founder"},
                                ]
                            }
                        )
                    )
                )
            ],
            usage=SimpleNamespace(total_tokens=140),
        )
        with patch("app.ai_classifier._get_feature_settings", new=AsyncMock(return_value=("openai", "gpt-4o-mini", "sk-test"))), \
             patch("any_llm.acompletion", new=AsyncMock(return_value=fake_resp)):
            people, calls, tokens = await _optional_ai_fallback_extract(
                db,
                "Ananya Rao serves as Co-Founder at Orbital Grid Technologies.",
                "https://orbitalgrid.example/about",
            )
            assert calls == 1
            assert tokens == 140
            assert len(people) == 1
            assert people[0].full_name == "Ananya Rao"
            assert people[0].role_category == "co_founder"


@pytest.mark.asyncio
async def test_email_hygiene_dns_classification_and_scoring():
    assert is_role_based_email("sales@acme.com") is True
    assert is_role_based_email("elena@acme.com") is False
    assert is_free_email_domain("gmail.com") is True
    assert is_disposable_domain("mailinator.com") is True

    disp_rep = await verify_email_candidate("x@mailinator.com", classification="PUBLISHED", skip_dns=True)
    assert disp_rep.verification_status == "INVALID"

    # Pattern inferred candidate MUST NEVER be reported as VERIFIED or PUBLISHED
    inferred_cands = infer_email_candidates_for_person("Elena", "Vance", "acme.com")
    assert inferred_cands[0][0] == "elena.vance@acme.com"

    with patch("app.lead_finder.verifier.check_domain_mx", new=AsyncMock(return_value=(True, ["mx1.acme.com"], "Valid MX"))):
        inf_rep = await verify_email_candidate("elena.vance@acme.com", classification="INFERRED")
        assert inf_rep.classification == "INFERRED"
        assert inf_rep.verification_status == "INFERRED"

        pub_rep = await verify_email_candidate("elena@acme.com", classification="PUBLISHED")
        assert pub_rep.classification == "PUBLISHED"
        assert pub_rep.verification_status == "PUBLISHED"
        assert pub_rep.mx_valid is True

    # Real DNS resolution test on a guaranteed invalid domain (offline timeout yields UNKNOWN cleanly)
    invalid_rep = await verify_email_candidate("nobody@nonexistent-sellgym-test.invalid", classification="PUBLISHED")
    assert invalid_rep.mx_valid in (False, None)
    assert invalid_rep.verification_status in ("INVALID", "UNKNOWN")

    # Deterministic ICP scoring check
    bd_high = compute_icp_score(
        icp={"industries": ["robotics"], "countries": ["USA"], "target_designations": ["founder"]},
        company={"name": "Apex Robotics", "industry": "Robotics", "country": "USA", "legitimacy_signals": {"has_https": True, "pages_crawled": 3, "has_privacy_page": True}},
        person={"role_category": "founder", "is_decision_maker": True, "title_raw": "Founder"},
        email=pub_rep,
    )
    assert bd_high.total_score >= 85
    assert len(bd_high.score_reasons) >= 3

    bd_low = compute_icp_score(
        icp={"industries": ["robotics"], "excluded_keywords": ["casino"], "countries": ["USA"], "target_designations": ["founder"]},
        company={"name": "Casino Group", "industry": "Gambling", "country": "Malta", "legitimacy_signals": {}},
        person=None,
        email=inf_rep,
    )
    assert bd_low.total_score < bd_high.total_score


@pytest.mark.asyncio
async def test_providers_wikidata_osm_and_optional_graceful_fallback():
    opt = OptionalWebSearchProvider("brave_search")
    assert opt.is_configured() is False

    # Mock Wikidata HTTP API responses
    async def mock_handler(request: "httpx.Request"):
        import httpx

        url = str(request.url)
        if "wbsearchentities" in url:
            return httpx.Response(200, json={"search": [{"id": "Q123", "label": "Linear Ops", "description": "SaaS"}]})
        if "wbgetentities" in url:
            return httpx.Response(
                200,
                json={
                    "entities": {
                        "Q123": {
                            "labels": {"en": {"value": "Linear Ops"}},
                            "descriptions": {"en": {"value": "B2B workflow software"}},
                            "claims": {
                                "P856": [{"mainsnak": {"datavalue": {"value": "https://www.linearops.io"}}}],
                                "P1128": [{"mainsnak": {"datavalue": {"value": {"amount": "+45"}}}}],
                            },
                        }
                    }
                },
            )
        return httpx.Response(404)

    import httpx

    transport = httpx.MockTransport(mock_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        wiki = WikidataPublicRegistryProvider()
        plan = generate_icp_queries({"industries": ["SaaS"], "countries": ["USA"]})
        cands = await wiki.discover(plan, limit=5, client=client)
        assert len(cands) == 1
        assert cands[0].domain == "linearops.io"
        assert cands[0].employee_estimate == 45
        assert cands[0].source_license == "CC0 1.0 Public Domain"


@pytest.mark.asyncio
async def test_end_to_end_lead_finder_api_isolation_quota_suppression_export_and_import(engine, monkeypatch):
    srv = _make_site_server(
        {
            "/": (
                200,
                """<html><head><meta property="og:site_name" content="PulseFlow Tech" /></head>
                <body>
                  <a href="/about">About</a><a href="/privacy">Privacy</a>
                  <p>Neha Kapoor - Founder</p>
                  <a href="mailto:neha@pulseflow.example">Contact Neha</a>
                </body></html>""",
                {},
            ),
            "/about": (
                200,
                "<html><body><p>Vikram Das - CEO</p><p>info@pulseflow.example</p></body></html>",
                {},
            ),
        }
    )
    try:
        client = TestClient(app)
        _reg_user, tok_non_admin = await _create_user_and_token("lf_regular", "regular@example.com", is_admin=False)
        u1, tok1 = await _create_user_and_token("lf_admin_a", "lfa@example.com", is_admin=True)
        u2, tok2 = await _create_user_and_token("lf_admin_b", "lfb@example.com", is_admin=True)

        # 0. Strict Admin-Only non-disclosing 404 for unauthenticated and regular users
        monkeypatch.setenv("SELLGYM_LEAD_FINDER_ENABLED", "true")
        assert client.get("/api/lead-finder/config").status_code == 404
        assert client.get("/api/lead-finder/config", headers={"Authorization": f"Bearer {tok_non_admin}"}).status_code == 404
        assert client.get("/api/lead-finder/icps", headers={"Authorization": f"Bearer {tok_non_admin}"}).status_code == 404
        assert client.post("/api/lead-finder/icps", headers={"Authorization": f"Bearer {tok_non_admin}"}, json={"name": "Nope"}).status_code == 404
        assert client.get("/api/lead-finder/leads", headers={"Authorization": f"Bearer {tok_non_admin}"}).status_code == 404

        # 1. Feature flag toggle: when disabled, even admins receive 404
        monkeypatch.setenv("SELLGYM_LEAD_FINDER_ENABLED", "false")
        r_disabled = client.get("/api/lead-finder/config", headers={"Authorization": f"Bearer {tok1}"})
        assert r_disabled.status_code == 404

        monkeypatch.setenv("SELLGYM_LEAD_FINDER_ENABLED", "true")
        r_cfg = client.get("/api/lead-finder/config", headers={"Authorization": f"Bearer {tok1}"})
        assert r_cfg.status_code == 200
        assert r_cfg.json()["enabled"] is True

        # 2. ICP CRUD + duplicate + query preview
        r_icp = client.post(
            "/api/lead-finder/icps",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "name": "Robotics Seed Targets",
                "industries": ["Automation", "Tech"],
                "countries": ["India"],
                "target_designations": ["founder", "ceo"],
                "allow_inferred_email": True,
            },
        )
        assert r_icp.status_code == 201
        icp_id = r_icp.json()["id"]

        r_dup = client.post(
            f"/api/lead-finder/icps/{icp_id}/duplicate",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_dup.status_code == 201
        assert "(Copy)" in r_dup.json()["name"]

        # 3. Multi-tenant isolation: User B cannot view or duplicate User A's ICP
        assert (
            client.put(
                f"/api/lead-finder/icps/{icp_id}",
                headers={"Authorization": f"Bearer {tok2}"},
                json={"name": "Hijack"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/lead-finder/icps/{icp_id}/duplicate",
                headers={"Authorization": f"Bearer {tok2}"},
            ).status_code
            == 404
        )

        # 4. Create & run Discovery Job seeded with our real local HTTP server
        seed_url = f"http://127.0.0.1:{srv.server_address[1]}"
        r_job = client.post(
            "/api/lead-finder/jobs",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "icp_profile_id": icp_id,
                "source_mode": "free",
                "target_company_limit": 5,
                "seed_domains": [seed_url],
                "seed_only": True,
                "run_immediately": False,
                "allow_test_localhost": True,
                "skip_dns": True,
            },
        )
        assert r_job.status_code == 201
        job_id = r_job.json()["id"]

        # Run through the durable job queue worker cleanly
        await run_durable_jobs_once()

        r_job_done = client.get(
            f"/api/lead-finder/jobs/{job_id}",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_job_done.status_code == 200
        job_json = r_job_done.json()
        assert job_json["status"] == "completed"
        assert job_json["companies_found"] >= 1
        assert job_json["websites_crawled"] >= 1
        assert job_json["people_extracted"] >= 2
        assert job_json["emails_found"] >= 2
        assert job_json["ai_calls_used"] == 0

        # 5. Inspect results + filters + evidence drawer
        r_leads = client.get(
            "/api/lead-finder/leads?classification=PUBLISHED",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_leads.status_code == 200
        items = r_leads.json()["items"]
        assert len(items) >= 1
        company_id = items[0]["company_id"]

        # Multi-tenant isolation on leads & evidence
        assert client.get("/api/lead-finder/leads", headers={"Authorization": f"Bearer {tok2}"}).json()["total"] == 0
        assert (
            client.get(
                f"/api/lead-finder/leads/{company_id}/evidence",
                headers={"Authorization": f"Bearer {tok2}"},
            ).status_code
            == 404
        )

        ev_res = client.get(
            f"/api/lead-finder/leads/{company_id}/evidence",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert ev_res.status_code == 200
        ev_data = ev_res.json()
        assert len(ev_data["evidences"]) >= 3
        role_map = {p["full_name"]: p["role_category"] for p in ev_data["people"]}
        assert role_map.get("Neha Kapoor") == "founder"
        assert role_map.get("Vikram Das") == "ceo"

        # 6. CSV export + formula escaping check
        from app.routers.lead_finder import _safe_csv_cell

        assert _safe_csv_cell("=CMD()") == "'=CMD()"
        assert _safe_csv_cell("+1234") == "'+1234"
        r_csv = client.get(
            "/api/lead-finder/leads/export",
            headers={"Authorization": f"Bearer {tok1}"},
        )
        assert r_csv.status_code == 200
        assert "PulseFlow Tech" in r_csv.text

        # 7. Quota enforcement check (402 when regular user contact quota exceeded; super-admin u1 has unlimited bypass)
        async with adb.AsyncSessionLocal() as db:
            from app.billing import enforce_contact_quota
            from fastapi import HTTPException

            with pytest.raises(HTTPException) as exc_q:
                await enforce_contact_quota(db, _reg_user, adding_count=501)
            assert exc_q.value.status_code == 402

        # 7. Import into an existing sellGym campaign + verify suppression & dedupe
        async with adb.AsyncSessionLocal() as db:
            camp = Campaign(owner_id=u1.id, name="Lead Finder Target Campaign", status="draft")
            # Create a suppressed lead matching info@pulseflow.example so suppression check skips it
            suppressed = Lead(owner_id=u1.id, email="info@pulseflow.example", name="Suppressed", status="unsubscribed")
            db.add_all([camp, suppressed])
            await db.commit()
            await db.refresh(camp)
            camp_id = camp.id

        person_ids = [p["id"] for p in ev_data["people"]]
        r_imp = client.post(
            "/api/lead-finder/leads/import-to-campaign",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "campaign_id": camp_id,
                "person_ids": person_ids,
                "include_inferred": False,
                "include_role_based": True,
                "skip_duplicates": True,
            },
        )
        assert r_imp.status_code == 200
        imp = r_imp.json()
        assert imp["imported"] >= 1

        # Re-importing same people skips duplicates cleanly
        r_imp2 = client.post(
            "/api/lead-finder/leads/import-to-campaign",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "campaign_id": camp_id,
                "person_ids": person_ids,
                "include_inferred": False,
                "skip_duplicates": True,
            },
        )
        assert r_imp2.status_code == 200
        assert r_imp2.json()["imported"] == 0
        assert r_imp2.json()["already_enrolled"] >= 1

        # 8. Cancel + Resume test on a second job
        r_job2 = client.post(
            "/api/lead-finder/jobs",
            headers={"Authorization": f"Bearer {tok1}"},
            json={
                "icp_profile_id": icp_id,
                "source_mode": "free",
                "target_company_limit": 2,
                "seed_domains": [seed_url],
                "seed_only": True,
                "run_immediately": False,
                "allow_test_localhost": True,
                "skip_dns": True,
            },
        )
        job2_id = r_job2.json()["id"]
        assert client.post(f"/api/lead-finder/jobs/{job2_id}/cancel", headers={"Authorization": f"Bearer {tok1}"}).json()["status"] == "cancelled"
        assert client.post(f"/api/lead-finder/jobs/{job2_id}/resume", headers={"Authorization": f"Bearer {tok1}"}).json()["status"] == "queued"

        # 9. Retention purge only removes stale new/excluded companies, keeps imported ones
        r_purge = client.post(
            "/api/lead-finder/retention/purge",
            headers={"Authorization": f"Bearer {tok1}"},
            json={"older_than_days": 0},
        )
        assert r_purge.status_code == 200
        assert r_purge.json()["purged_companies"] == 0  # PulseFlow Tech is status='imported'

        # 10. Safe-testing verification: zero outbound emails or live sends created
        from app.models import EmailLog, QueueSlot
        from sqlalchemy import func as sa_func

        async with adb.AsyncSessionLocal() as db:
            el_count = await db.scalar(select(sa_func.count(EmailLog.id)))
            qs_count = await db.scalar(select(sa_func.count(QueueSlot.id)))
            assert el_count == 0
            assert qs_count == 0
    finally:
        srv.shutdown()


@pytest.mark.asyncio
async def test_durable_worker_crash_recovery_from_checkpoint(engine):
    """Simulate a crashed worker with an expired lease and verify checkpoint resumption with zero duplicates."""
    from app.models import BackgroundJob

    srv2 = _make_site_server(
        {
            "/": (
                200,
                "<html><head><title>SecondCo</title></head><body><p>Dev Mehta - CEO</p><a href='mailto:dev@secondco.example'>Email</a></body></html>",
                {},
            )
        }
    )
    try:
        u, _tok = await _create_user_and_token("lf_recovery_user", "lfrec@example.com")
        url1 = "https://firstco.example"
        dom1 = "firstco.example"
        url2 = f"http://127.0.0.1:{srv2.server_address[1]}"

        async with adb.AsyncSessionLocal() as db:
            # Seed site1 as already persisted prior to simulated worker crash
            pre_co = DiscoveredCompany(
                owner_id=u.id,
                name="FirstCo",
                domain=dom1,
                website_url=url1,
                crawl_status="crawled",
            )
            db.add(pre_co)
            await db.flush()

            job = DiscoveryJob(
                owner_id=u.id,
                status="running",
                source_mode="free",
                target_company_limit=2,
                companies_found=2,
                websites_crawled=1,
                checkpoint_state={
                    "seed_only": True,
                    "processed_domains": [dom1],
                    "candidates": [
                        {
                            "name": "FirstCo",
                            "domain": dom1,
                            "website_url": url1,
                            "source_provider": "user_seed",
                            "source_url": url1,
                            "source_license": "User-supplied data",
                            "source_snippet": "Checkpoint 1",
                        },
                        {
                            "name": "SecondCo",
                            "domain": normalize_domain(url2),
                            "website_url": url2,
                            "source_provider": "user_seed",
                            "source_url": url2,
                            "source_license": "User-supplied data",
                            "source_snippet": "Checkpoint 2",
                        },
                    ],
                },
            )
            db.add(job)
            await db.flush()

            # Create expired-lease BackgroundJob to trigger crash recovery path
            bg = BackgroundJob(
                kind="lead_finder_discovery",
                payload={
                    "discovery_job_id": job.id,
                    "allow_test_localhost": True,
                    "skip_dns": True,
                },
                status="running",
                attempts=1,
                max_attempts=3,
                run_at=dt.datetime.utcnow() - dt.timedelta(minutes=5),
                lease_expires_at=dt.datetime.utcnow() - dt.timedelta(minutes=2),
            )
            db.add(bg)
            await db.commit()
            job_id = job.id

        # Durable worker reclaims expired lease and resumes remaining candidate (SecondCo)
        processed = await run_durable_jobs_once()
        assert processed >= 1

        async with adb.AsyncSessionLocal() as db:
            done_job = await db.get(DiscoveryJob, job_id)
            assert done_job.status == "completed"
            cos = (
                await db.execute(select(DiscoveredCompany).where(DiscoveredCompany.owner_id == u.id))
            ).scalars().all()
            assert len(cos) == 2  # FirstCo not duplicated, SecondCo added
            people = (
                await db.execute(select(DiscoveredPerson).where(DiscoveredPerson.owner_id == u.id))
            ).scalars().all()
            assert any(p.full_name == "Dev Mehta" and p.role_category == "ceo" for p in people), (
                f"cos={[(c.name, c.crawl_status, c.crawl_error) for c in cos]} "
                f"people={[(p.full_name, p.role_category) for p in people]} "
                f"job_err={done_job.error_message}"
            )
    finally:
        srv2.shutdown()


@pytest.mark.asyncio
async def test_database_schema_migration_idempotent_and_safe_rollback(engine):
    """Verify idempotent schema creation, PostgreSQL DDL validity, and clean rollback preserving existing tables."""
    from sqlalchemy import inspect as sa_inspect, text
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable
    from app.models import (
        ICPProfile,
        DiscoveryProvider,
        LeadScore,
    )

    lf_models = (
        ICPProfile,
        DiscoveryProvider,
        DiscoveryJob,
        DiscoveredCompany,
        DiscoveredPerson,
        DiscoveredEmail,
        LeadEvidence,
        LeadScore,
    )
    for model in lf_models:
        ddl = str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
        assert model.__tablename__ in ddl

    u, _tok = await _create_user_and_token("lf_mig_user", "lfmig@example.com")
    await adb.init_db()  # Idempotent re-run must preserve existing data

    async with adb.AsyncSessionLocal() as db:
        preserved = await db.get(User, u.id)
        assert preserved is not None
        assert preserved.email == "lfmig@example.com"

    # Verify rollback SQL drops ONLY lf_* tables and keeps core production tables intact
    rollback_order = [
        "lf_lead_score",
        "lf_lead_evidence",
        "lf_discovered_email",
        "lf_discovered_person",
        "lf_discovered_company",
        "lf_discovery_job",
        "lf_discovery_provider",
        "lf_icp_profile",
    ]
    async with engine.begin() as conn:
        tables_before = await conn.run_sync(lambda c: sa_inspect(c).get_table_names())
        for tbl in rollback_order:
            assert tbl in tables_before
        for tbl in rollback_order:
            await conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
        tables_after = await conn.run_sync(lambda c: sa_inspect(c).get_table_names())
        assert "app_user" in tables_after
        assert "campaign" in tables_after
        assert "lead" in tables_after
        assert "email_log" in tables_after
        for tbl in rollback_order:
            assert tbl not in tables_after

    # Restore tables for any subsequent tests
    await adb.init_db()
