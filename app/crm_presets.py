"""Single-platform, role-adaptive industry presets for Smart Client CRM & Checklists.

One core engine (same DB, same scheduler, same inbox, same email health); only
labels, starter checklists, and editable email templates adapt by business role.
"""
from __future__ import annotations

from typing import Any

DEFAULT_INDUSTRY = "accounting"

INDUSTRY_PRESETS: dict[str, dict[str, Any]] = {
    "accounting": {
        "key": "accounting",
        "name": "CA / Accounting / Tax Firms",
        "short_name": "Accounting",
        "description": "Track GST/ITR/audit document checklists, see who is still missing files, and send email or 1-click WhatsApp reminders until received.",
        "compliance_note": "Track checklist status only (Pending / Received). Keep sensitive PAN, Aadhaar, or bank PDFs inside your own secure Gmail or Drive.",
        "labels": {
            "clients": "Clients",
            "checklists": "Document Checklists",
            "missing_items": "Missing Documents",
            "due_dates": "Filing Deadlines",
            "new_checklist": "Request Documents",
        },
        "starter_checklists": [
            {
                "key": "gst_monthly",
                "title": "GST Monthly Return",
                "category": "Tax Filing",
                "items": [
                    "Sales register / invoices",
                    "Purchase register / bills",
                    "Bank statement (PDF / Excel)",
                    "Credit / debit notes",
                ],
            },
            {
                "key": "itr_annual",
                "title": "ITR Annual Filing",
                "category": "Annual Return",
                "items": [
                    "Form 16 / salary slips",
                    "Annual bank statements",
                    "Investment proofs (80C / 80D)",
                    "AIS / Form 26AS confirmation",
                ],
            },
            {
                "key": "audit_pack",
                "title": "Quarterly Audit Pack",
                "category": "Audit",
                "items": [
                    "Trial balance export",
                    "TDS challans & returns",
                    "Fixed asset additions list",
                    "Signed management confirmation",
                ],
            },
        ],
        "templates": [
            {
                "key": "acc_doc_request",
                "category": "Checklist Reminder",
                "title": "Initial Document Request",
                "subject": "Documents needed for {{checklist_title}} (Due {{due_date}})",
                "body": "Hi {{name}},\n\nTo keep your {{checklist_title}} on schedule before {{due_date}}, please share the following items at your convenience:\n\n{{pending_items}}\n\nReply directly to this email once sent (or share your Drive link).\n\nBest regards,",
            },
            {
                "key": "acc_missing_followup",
                "category": "Checklist Reminder",
                "title": "Gentle Missing Items Reminder",
                "subject": "Reminder: {{pending_count}} item(s) still pending — {{checklist_title}}",
                "body": "Hi {{name}},\n\nJust following up — we are still waiting on these item(s) for {{checklist_title}}:\n\n{{pending_items}}\n\nTarget date: {{due_date}}.\n\nIf you already sent them, let us know and we will mark them received.\n\nBest regards,",
            },
            {
                "key": "acc_deadline_urgent",
                "category": "Deadline Alert",
                "title": "Final Deadline Reminder (3 Days Left)",
                "subject": "Action needed: {{checklist_title}} due {{due_date}}",
                "body": "Hi {{name}},\n\nYour deadline for {{checklist_title}} is approaching ({{due_date}}). To avoid late fees or delays, please share:\n\n{{pending_items}}\n\nThanks for your quick attention,",
            },
            {
                "key": "festival_diwali",
                "category": "Stay in Touch",
                "title": "Diwali Client Greeting",
                "subject": "Warm Diwali wishes to you & your team, {{name}}",
                "body": "Hi {{name}},\n\nWishing you, your family, and everyone at {{company}} a joyful and prosperous Diwali!\n\nThank you for trusting us this year. Looking forward to supporting your goals in the year ahead.\n\nWarm regards,",
            },
            {
                "key": "festival_christmas",
                "category": "Stay in Touch",
                "title": "Christmas & New Year Greeting",
                "subject": "Season's greetings & best wishes for the New Year, {{name}}",
                "body": "Hi {{name}},\n\nWishing you and the {{company}} team a wonderful holiday season and a bright, successful New Year!\n\nThank you for being a valued client.\n\nWarm regards,",
            },
        ],
    },
    "agency": {
        "key": "agency",
        "name": "Digital & Service Agencies",
        "short_name": "Agency",
        "description": "Manage client onboarding checklists, missing assets, retainer renewals, and stay-in-touch greetings in one simple workspace.",
        "compliance_note": "Send updates and greetings to existing/opt-in clients with unsubscribe protection enabled.",
        "labels": {
            "clients": "Clients",
            "checklists": "Onboarding & Assets",
            "missing_items": "Pending Assets",
            "due_dates": "Renewals & Dates",
            "new_checklist": "New Checklist",
        },
        "starter_checklists": [
            {
                "key": "agency_onboarding",
                "title": "New Client Onboarding",
                "category": "Onboarding",
                "items": [
                    "Brand logo & color guidelines",
                    "Website / CMS access invite",
                    "Analytics / ad account access",
                    "Signed scope & kickoff approval",
                ],
            },
            {
                "key": "agency_monthly_approval",
                "title": "Monthly Content / Campaign Approval",
                "category": "Delivery",
                "items": [
                    "Calendar topics approved",
                    "Creative designs approved",
                    "Offer / promo details confirmed",
                ],
            },
            {
                "key": "agency_retainer_renewal",
                "title": "Retainer Renewal Check-In",
                "category": "Renewal",
                "items": [
                    "QBR performance summary shared",
                    "Next quarter goals agreed",
                    "Renewal invoice approved",
                ],
            },
        ],
        "templates": [
            {
                "key": "ag_asset_reminder",
                "category": "Checklist Reminder",
                "title": "Pending Onboarding Assets Reminder",
                "subject": "Quick nudge: {{pending_count}} item(s) to launch {{checklist_title}}",
                "body": "Hi {{name}},\n\nWe're ready to keep things moving on {{checklist_title}} — just waiting on:\n\n{{pending_items}}\n\nReply anytime with the files or links so we can hit {{due_date}}.\n\nBest,",
            },
            {
                "key": "ag_retainer_renewal",
                "category": "Renewal",
                "title": "Retainer Renewal Check-In (30 Days)",
                "subject": "Checking in on {{company}} ahead of renewal",
                "body": "Hi {{name}},\n\nOur current term wraps up on {{due_date}}. I'd love to review results together and align priorities for the next cycle.\n\nReply with a couple of times that work this week!\n\nBest,",
            },
            {
                "key": "festival_diwali",
                "category": "Stay in Touch",
                "title": "Diwali Greeting",
                "subject": "Happy Diwali to you & the {{company}} team!",
                "body": "Hi {{name}},\n\nWishing you and everyone at {{company}} a bright, joyful, and successful Diwali!\n\nGrateful to work together — cheers to what's ahead.\n\nWarm regards,",
            },
            {
                "key": "festival_christmas",
                "category": "Stay in Touch",
                "title": "Christmas & New Year Greeting",
                "subject": "Warm holiday wishes, {{name}}!",
                "body": "Hi {{name}},\n\nThank you for an amazing year of collaboration with {{company}}. Wishing you happy holidays and a great New Year!\n\nBest,",
            },
            {
                "key": "ag_birthday",
                "category": "Stay in Touch",
                "title": "Client Birthday Note",
                "subject": "Happy Birthday, {{name}}!",
                "body": "Hi {{name}},\n\nWishing you a fantastic birthday and a great year ahead — no work talk today, just hope you get time to celebrate!\n\nWarmly,",
            },
        ],
    },
    "insurance_amc": {
        "key": "insurance_amc",
        "name": "Insurance Brokers & AMC / Service",
        "short_name": "Insurance & AMC",
        "description": "Track policy & AMC renewal checklists, pending KYC items, and timely reminders so renewals never slip.",
        "compliance_note": "Avoid sending sensitive policy PDFs or ID numbers via plain email; track completion status only.",
        "labels": {
            "clients": "Accounts",
            "checklists": "Renewal & KYC Checklists",
            "missing_items": "Pending Items",
            "due_dates": "Renewal Deadlines",
            "new_checklist": "New Renewal Checklist",
        },
        "starter_checklists": [
            {
                "key": "policy_renewal_kyc",
                "title": "Policy Renewal & KYC",
                "category": "Renewal",
                "items": [
                    "Updated contact & address confirmation",
                    "Nominee details confirmation",
                    "KYC verification completed",
                    "Renewal payment confirmation",
                ],
            },
            {
                "key": "amc_renewal",
                "title": "Annual Maintenance (AMC) Renewal",
                "category": "AMC",
                "items": [
                    "Site equipment count confirmed",
                    "Service quote shared",
                    "PO / approval received",
                    "Renewal payment received",
                ],
            },
        ],
        "templates": [
            {
                "key": "ins_renewal_30d",
                "category": "Renewal",
                "title": "Renewal Due in 30 Days",
                "subject": "Upcoming renewal: {{checklist_title}} ({{due_date}})",
                "body": "Hi {{name}},\n\nA friendly heads-up that {{checklist_title}} is coming up on {{due_date}}. Pending items to complete smoothly:\n\n{{pending_items}}\n\nReply anytime if you'd like to review options.\n\nBest regards,",
            },
            {
                "key": "ins_renewal_urgent",
                "category": "Deadline Alert",
                "title": "Final Renewal Reminder (7 Days)",
                "subject": "Reminder: {{checklist_title}} expires {{due_date}}",
                "body": "Hi {{name}},\n\nTo prevent any gap in coverage/service, please confirm these pending items before {{due_date}}:\n\n{{pending_items}}\n\nReply to this message if you need any help.\n\nRegards,",
            },
            {
                "key": "festival_diwali",
                "category": "Stay in Touch",
                "title": "Diwali Greeting",
                "subject": "Warm Diwali wishes, {{name}}",
                "body": "Hi {{name}},\n\nWishing you and your family a safe, happy, and prosperous Diwali!\n\nWarm regards,",
            },
            {
                "key": "festival_christmas",
                "category": "Stay in Touch",
                "title": "New Year Greeting",
                "subject": "Happy New Year, {{name}}!",
                "body": "Hi {{name}},\n\nWishing you peace, good health, and success in the coming year. Thank you for trusting us!\n\nWarm regards,",
            },
        ],
    },
    "clinic": {
        "key": "clinic",
        "name": "Private Clinics (Non-Clinical)",
        "short_name": "Clinic",
        "description": "Manage non-clinical intake checklists, 6-month recall reminders, missed-visit rebooking, and greeting messages.",
        "compliance_note": "Important: Never include medical records, diagnoses, lab results, or prescriptions in reminder emails.",
        "labels": {
            "clients": "Contacts",
            "checklists": "Intake & Recall Checklists",
            "missing_items": "Pending Items",
            "due_dates": "Recall Dates",
            "new_checklist": "New Recall / Intake",
        },
        "starter_checklists": [
            {
                "key": "clinic_intake",
                "title": "New Visit Intake (Non-Clinical)",
                "category": "Intake",
                "items": [
                    "Appointment slot confirmed",
                    "Contact & emergency number confirmed",
                    "Preferred reminder channel noted",
                ],
            },
            {
                "key": "clinic_recall",
                "title": "6-Month Routine Checkup Recall",
                "category": "Recall",
                "items": [
                    "Recall reminder sent",
                    "Preferred date confirmed",
                    "Visit completed",
                ],
            },
        ],
        "templates": [
            {
                "key": "cl_recall",
                "category": "Recall",
                "title": "Routine 6-Month Recall Reminder",
                "subject": "Time to schedule your routine visit, {{name}}",
                "body": "Hi {{name}},\n\nIt's almost time for your routine check-in around {{due_date}}. Reply to this email or call our front desk to pick a convenient slot.\n\nWarm regards,",
            },
            {
                "key": "cl_missed_rebook",
                "category": "Follow-Up",
                "title": "Missed Appointment Rebook",
                "subject": "We missed you — happy to reschedule, {{name}}",
                "body": "Hi {{name}},\n\nSorry we missed you recently! Whenever you're ready, reply with a day that works and we'll save a slot for you.\n\nWarm regards,",
            },
            {
                "key": "festival_diwali",
                "category": "Stay in Touch",
                "title": "Diwali Greeting",
                "subject": "Warm Diwali wishes from our team, {{name}}",
                "body": "Hi {{name}},\n\nWishing you and your loved ones good health, joy, and a bright Diwali!\n\nWarm regards,",
            },
            {
                "key": "festival_christmas",
                "category": "Stay in Touch",
                "title": "Holiday & New Year Greeting",
                "subject": "Season's greetings & good health for the New Year, {{name}}",
                "body": "Hi {{name}},\n\nWishing you a joyful holiday season and a healthy, happy New Year!\n\nWarm regards,",
            },
        ],
    },
}


def get_preset(key: str | None) -> dict[str, Any]:
    norm = (key or "").strip().lower()
    return INDUSTRY_PRESETS.get(norm, INDUSTRY_PRESETS[DEFAULT_INDUSTRY])


def list_presets_summary() -> list[dict[str, Any]]:
    return [
        {
            "key": p["key"],
            "name": p["name"],
            "short_name": p["short_name"],
            "description": p["description"],
            "labels": p["labels"],
            "compliance_note": p["compliance_note"],
        }
        for p in INDUSTRY_PRESETS.values()
    ]
