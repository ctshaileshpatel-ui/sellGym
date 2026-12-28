"""Tests for Admin-Only Animated Marketing Templates Studio & strict non-admin isolation."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import database as adb
from app.admin_marketing_templates import (
    BRAND_LOGO_URL,
    DEFAULT_CTA_URL,
    render_admin_marketing_html,
)
from app.auth import create_access_token, hash_password
from app.main import app
from app.models import User


@pytest.mark.asyncio
async def test_admin_marketing_templates_auth_and_non_disclosing_isolation(engine):
    client = TestClient(app)

    async with adb.AsyncSessionLocal() as db:
        founder = User(
            username="founder_mkt",
            email="ct.shaileshpatel@gmail.com",
            password_hash=hash_password("AdminPass123!"),
            role="admin",
            is_admin=True,
            is_active=True,
        )
        normal = User(
            username="regular_cust",
            email="normal.customer@example.com",
            password_hash=hash_password("UserPass123!"),
            role="user",
            is_admin=False,
            is_active=True,
        )
        # Normal user trying to spoof is_admin=False / standard role
        db.add_all([founder, normal])
        await db.commit()
        adm_tok = create_access_token(founder.id, founder.role)
        user_tok = create_access_token(normal.id, normal.role)

    # 1. Unauthenticated requests get non-disclosing 404 (no template data or 403 disclosure)
    unauth_get = client.get("/api/admin/marketing-templates")
    assert unauth_get.status_code == 404
    assert unauth_get.json() == {"detail": "Not found"}

    unauth_post = client.post(
        "/api/admin/marketing-templates/render",
        json={"template_id": "cut-outbound-bill"},
    )
    assert unauth_post.status_code == 404

    # 2. Normal authenticated customer gets non-disclosing 404 even if passing spoofed headers/fields
    user_get = client.get(
        "/api/admin/marketing-templates",
        headers={"Authorization": f"Bearer {user_tok}", "X-Is-Admin": "true"},
    )
    assert user_get.status_code == 404
    assert "cut-outbound-bill" not in user_get.text
    assert "Cut Your Outbound Bill" not in user_get.text

    user_post = client.post(
        "/api/admin/marketing-templates/render",
        json={"template_id": "live-autopilot-proof", "isAdmin": True},
        headers={"Authorization": f"Bearer {user_tok}"},
    )
    assert user_post.status_code == 404
    assert "<!doctype" not in user_post.text.lower()

    # 3. Customer-facing /api/studio/templates must never expose admin marketing templates
    studio_res = client.get(
        "/api/studio/templates",
        headers={"Authorization": f"Bearer {user_tok}"},
    )
    assert studio_res.status_code == 200
    studio_text = studio_res.text.lower()
    assert "cut-outbound-bill" not in studio_text
    assert "live-autopilot-proof" not in studio_text
    assert "trial-nudge-14d" not in studio_text
    assert "cut your outbound bill" not in studio_text

    # 4. Super-admin retrieves all 3 templates cleanly
    adm_get = client.get(
        "/api/admin/marketing-templates",
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert adm_get.status_code == 200
    payload = adm_get.json()
    ids = [t["id"] for t in payload["templates"]]
    assert ids == ["cut-outbound-bill", "live-autopilot-proof", "trial-nudge-14d"]
    assert payload["logo_url"] == BRAND_LOGO_URL


@pytest.mark.asyncio
async def test_three_marketing_templates_html_merge_tags_and_sample_isolation(engine):
    client = TestClient(app)

    async with adb.AsyncSessionLocal() as db:
        founder = User(
            username="founder_mkt2",
            email="ct.shaileshpatel@gmail.com",
            password_hash=hash_password("AdminPass123!"),
            role="admin",
            is_admin=True,
            is_active=True,
        )
        db.add(founder)
        await db.commit()
        adm_tok = create_access_token(founder.id, founder.role)

    expected_checks = {
        "cut-outbound-bill": ("$20.99/month", "$49/month", "Start 14-Day Free Trial"),
        "live-autopilot-proof": ("1. Gmail Connected", "3. Reply Detected", "See How sellGym Works"),
        "trial-nudge-14d": ("500 Total Emails", "14-Day Free Trial", "Claim 14-Day Free Trial"),
    }

    for tid, snippets in expected_checks.items():
        # Sample preview mode enabled -> preview shows Alex / Apex Digital, copy preserves raw merge tags
        res = client.post(
            "/api/admin/marketing-templates/render",
            json={
                "template_id": tid,
                "sample_mode": True,
                "sample_name": "Alex",
                "sample_company": "Apex Digital",
            },
            headers={"Authorization": f"Bearer {adm_tok}"},
        )
        assert res.status_code == 200
        data = res.json()

        assert "Apex Digital" in data["preview_subject"]
        assert "Alex" in data["preview_html"]
        assert "Apex Digital" in data["preview_html"]

        # Copy outputs MUST keep raw merge tags and NEVER bake in sample values
        assert "{{companyname}}" in data["copy_subject"]
        assert "{{name}}" in data["copy_html"]
        assert "{{companyname}}" in data["copy_html"]
        assert "Apex Digital" not in data["copy_html"]

        # Standalone HTML email engineering checks
        copy_html = data["copy_html"]
        assert copy_html.lower().startswith("<!doctype html>")
        assert "<script" not in copy_html.lower()
        assert "javascript:" not in copy_html.lower()
        assert 'role="presentation"' in copy_html
        assert "max-width:600px" in copy_html
        assert BRAND_LOGO_URL in copy_html
        assert DEFAULT_CTA_URL in copy_html
        assert "Shailesh Patel" in copy_html
        assert "Founder, sellGym" in copy_html
        assert data["validation"]["valid"] is True

        for snippet in snippets:
            assert snippet in copy_html, f"Missing '{snippet}' in template {tid}"


@pytest.mark.asyncio
async def test_apply_marketing_sequence_to_campaign_is_admin_only_and_aliases_companyname(engine):
    from types import SimpleNamespace
    from sqlalchemy import select
    from app.models import Campaign, Sequence
    from app.sender import _build_email_message, get_lead_data, render_body

    client = TestClient(app)

    async with adb.AsyncSessionLocal() as db:
        founder = User(
            username="founder_apply",
            email="ct.shaileshpatel@gmail.com",
            password_hash=hash_password("AdminPass123!"),
            role="admin",
            is_admin=True,
            is_active=True,
        )
        customer = User(
            username="customer_apply",
            email="regular@example.com",
            password_hash=hash_password("UserPass123!"),
            role="user",
            is_admin=False,
            is_active=True,
        )
        db.add_all([founder, customer])
        await db.flush()

        adm_camp = Campaign(name="sellGym Marketing 1", owner_id=founder.id)
        cust_camp = Campaign(name="Customer Camp", owner_id=customer.id)
        db.add_all([adm_camp, cust_camp])
        await db.commit()
        adm_camp_id = adm_camp.id
        cust_camp_id = cust_camp.id
        adm_tok = create_access_token(founder.id, founder.role)
        cust_tok = create_access_token(customer.id, customer.role)

    payload = {
        "campaign_id": adm_camp_id,
        "replace_existing": True,
        "steps": [
            {"template_id": "live-autopilot-proof", "wait_days_after_previous": 0},
            {"template_id": "cut-outbound-bill", "wait_days_after_previous": 2},
            {"template_id": "trial-nudge-14d", "wait_days_after_previous": 4},
        ],
    }

    # Unauthenticated & regular users get non-disclosing 404
    assert client.post("/api/admin/marketing-templates/apply-sequence", json=payload).status_code == 404
    assert (
        client.post(
            "/api/admin/marketing-templates/apply-sequence",
            json={**payload, "campaign_id": cust_camp_id},
            headers={"Authorization": f"Bearer {cust_tok}"},
        ).status_code
        == 404
    )

    # Admin successfully creates all 3 ordered HTML sequence steps
    res = client.post(
        "/api/admin/marketing-templates/apply-sequence",
        json=payload,
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["campaign_name"] == "sellGym Marketing 1"
    assert [s["template_id"] for s in body["created_steps"]] == [
        "live-autopilot-proof",
        "cut-outbound-bill",
        "trial-nudge-14d",
    ]
    assert [s["wait_days_after_previous"] for s in body["created_steps"]] == [0, 2, 4]

    async with adb.AsyncSessionLocal() as db:
        seqs = (
            await db.execute(
                select(Sequence).where(Sequence.campaign_id == adm_camp_id).order_by(Sequence.position)
            )
        ).scalars().all()
        assert len(seqs) == 3
        assert all(s.is_html is True and s.signature_mode == "none" for s in seqs)

    # Verify {{companyname}} resolves cleanly from CSV 'company' or 'company_name' and builds valid MIME
    lead = SimpleNamespace(name="Priya Shah", email="priya@acme.io", custom_data={"company": "Acme SaaS"})
    lead_data = get_lead_data(lead)
    assert lead_data["companyname"] == "Acme SaaS"
    rendered_subj = render_body(seqs[0].subject, lead_data)
    rendered_html = render_body(seqs[0].body, lead_data)
    assert "Acme SaaS" in rendered_subj
    assert "Priya Shah" in rendered_html
    assert "Acme SaaS" in rendered_html
    assert "{{" not in rendered_html

    mime = _build_email_message(
        to_email="priya@acme.io",
        subject=rendered_subj,
        body=rendered_html,
        from_email="ct.shaileshpatel@gmail.com",
        is_html=True,
    )
    assert mime.is_multipart()



def test_merge_tag_validation_rejects_scripts_and_malformed_tags():
    res = render_admin_marketing_html(
        "cut-outbound-bill",
        subject="Hello {{name}",
        fields={"intro": "<script>alert(1)</script>"},
        sample_mode=False,
    )
    assert res["validation"]["valid"] is False
    assert len(res["validation"]["errors"]) >= 2
    assert "<script>alert(1)</script>" not in res["html"]
