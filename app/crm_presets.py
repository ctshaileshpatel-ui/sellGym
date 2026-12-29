"""Universal CRM Workspace configuration (single clean mode — no vertical silos).

Keeps the exact same function signatures (``DEFAULT_INDUSTRY``, ``INDUSTRY_PRESETS``,
``get_preset``, ``list_presets_summary``) so existing checklist routes and stored
user records remain 100% backward-compatible with zero data loss.
"""
from __future__ import annotations

from typing import Any

DEFAULT_INDUSTRY = "general"

INDUSTRY_PRESETS: dict[str, dict[str, Any]] = {
    "general": {
        "key": "general",
        "name": "sellGym CRM & Email Workspace",
        "short_name": "Workspace",
        "description": "Manage contacts, branded animated campaigns, country-wise festival greetings, payment follow-ups, and client checklists in one clean workspace.",
        "compliance_note": "All outbound campaigns include a visible unsubscribe/opt-out link and require explicit approval before sending.",
        "labels": {
            "clients": "Clients & Leads",
            "checklists": "Checklists",
            "missing_items": "Pending Items",
            "due_dates": "Due Dates",
            "new_checklist": "New Checklist",
        },
        "starter_checklists": [
            {
                "key": "client_onboarding",
                "title": "New Client Onboarding",
                "category": "Onboarding",
                "items": [
                    "Signed agreement / proposal",
                    "Brand logo & website URL",
                    "Primary contact details confirmed",
                    "Initial invoice settled",
                ],
            },
            {
                "key": "payment_followup",
                "title": "Invoice & Payment Follow-Up",
                "category": "Payments",
                "items": [
                    "Invoice sent with due date",
                    "Due-date reminder scheduled",
                    "Payment confirmation received",
                ],
            },
            {
                "key": "renewal_pack",
                "title": "Renewal Check-In",
                "category": "Renewals",
                "items": [
                    "Updated scope or quote shared",
                    "Renewal date confirmed",
                    "Updated agreement signed",
                ],
            },
        ],
        "templates": [
            {
                "key": "gen_payment_due",
                "category": "Payments",
                "title": "Payment Due Reminder",
                "subject": "Reminder: Invoice due {{due_date}}",
                "body": "Hi {{name}},\n\nJust a polite reminder regarding your upcoming invoice due {{due_date}}.\n\nPlease reply once settled or let us know if you need another copy.\n\nBest regards,",
            },
            {
                "key": "gen_checklist_followup",
                "category": "Checklist Reminder",
                "title": "Pending Items Reminder",
                "subject": "Quick reminder: {{pending_count}} item(s) pending — {{checklist_title}}",
                "body": "Hi {{name}},\n\nWe're still waiting on the following item(s) for {{checklist_title}} (target date: {{due_date}}):\n\n{{pending_items}}\n\nReply anytime once sent!\n\nBest regards,",
            },
            {
                "key": "gen_festival_global",
                "category": "Stay in Touch",
                "title": "Seasonal & Festival Greeting",
                "subject": "Warm wishes to you & your team, {{name}}",
                "body": "Hi {{name}},\n\nWishing you and everyone at {{company}} a wonderful, bright, and successful season ahead!\n\nThank you for working with us.\n\nWarm regards,",
            },
        ],
    },
}


def get_preset(key: str | None) -> dict[str, Any]:
    """Always return the unified general CRM workspace preset."""
    return INDUSTRY_PRESETS[DEFAULT_INDUSTRY]


def list_presets_summary() -> list[dict[str, str]]:
    p = INDUSTRY_PRESETS[DEFAULT_INDUSTRY]
    return [
        {
            "key": p["key"],
            "name": p["name"],
            "short_name": p["short_name"],
            "description": p["description"],
        }
    ]
