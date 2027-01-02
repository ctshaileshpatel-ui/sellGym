"""Prompt 3: Deterministic Reply-to-Action Cards for HUMAN_REPLY messages.

Zero AI API calls, zero third-party services.
Feature flag: ``REPLY_ACTION_CARDS_ENABLED`` (defaults to ``False``).

Guarantees:
- Strips quoted thread replies and signatures BEFORE matching.
- Referral requires BOTH a new email address AND explicit referral wording.
- Negations (e.g., "not paid yet", "haven't paid") NEVER match reported_paid.
- Ambiguous dates ask the owner to pick — never guesses.
- Conflicting or weak matches return ``unclear``.
- Pure suggestion only: nothing executes until the owner clicks.
"""
from __future__ import annotations

import os
import re
from typing import Any, Optional

INTENTS = (
    "timing",
    "referral",
    "pricing_objection",
    "reported_paid",
    "not_interested",
    "unclear",
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_EXPLICIT_DATE_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*(?:\s+\d{4})?|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{1,2}(?:,?\s+\d{4})?)\b",
    re.I,
)
_QUOTE_SPLIT_RE = re.compile(
    r"(?:^\s*on\s+.{5,120}\s+wrote:\s*$|^\s*-{2,}\s*original\s+message\s*-{2,}\s*$|^\s*from:\s+.+$)",
    re.I | re.M,
)
_SIG_SPLIT_RE = re.compile(
    r"(?:^\s*--\s*$|^\s*(?:best(?:\s+regards)?|kind\s+regards|warm\s+regards|regards|thanks(?:\s+and\s+regards)?|cheers|sincerely|dhanyawad),?\s*$)",
    re.I | re.M,
)

# Negations that MUST prevent false positives
_PAID_NEGATION_RE = re.compile(
    r"\b(?:not\s+paid|haven'?t\s+paid|havent\s+paid|didn'?t\s+pay|didnt\s+pay|"
    r"yet\s+to\s+pay|abhi\s+pay\s+nahi|payment\s+nahi|payment\s+pending|unpaid|"
    r"will\s+pay\s+(?:next|later|tomorrow|monday|soon)|unable\s+to\s+pay|can'?t\s+pay)\b",
    re.I,
)
_NOT_INTERESTED_NEGATION_RE = re.compile(r"\b(?:not\s+interested\s+yet|actually\s+interested)\b", re.I)

_REFERRAL_RE = re.compile(
    r"\b(?:reach\s+out\s+to|talk\s+to|speak\s+(?:to|with)|contact|cc'?d|ccing|connect\s+with|"
    r"forward(?:ed|ing)?\s+(?:this\s+|it\s+)?to|better\s+person|right\s+person|handles\s+this|instead\s+of\s+me|"
    r"ask\s+[A-Za-z]+|baat\s+kar(?:o|lo|iye)|sampark)\b",
    re.I,
)
_REPORTED_PAID_RE = re.compile(
    r"\b(?:paid\s+(?:today|already|the\s+invoice|now|it|via|by|through)?|payment\s+(?:done|sent|made|completed|transferred|cleared)|"
    r"transferred\s+(?:the\s+)?(?:amount|payment|funds)|sent\s+the\s+(?:wire|neft|upi|payment)|"
    r"cleared\s+(?:the\s+)?(?:invoice|wire|dues)|utr\s*(?:#|:|\s)*\w+|pay\s+kar\s+diya|bhej\s+diya|ho\s+gaya\s+payment)\b",
    re.I,
)
_PRICING_RE = re.compile(
    r"\b(?:too\s+expensive|expensive|pricey|high\s+price|costly|budget|discount|"
    r"pricing|cost|quote|rate\s+card|cheaper|afford|mehenga|mehnga|zyada\s+price|kam\s+karo|"
    r"send\s+(?:me\s+)?(?:your\s+)?(?:pricing|rates|proposal|details))\b",
    re.I,
)
_NOT_INTERESTED_RE = re.compile(
    r"\b(?:not\s+interested|no\s+thanks|no\s+thank\s+you|pass\s+for\s+now|don'?t\s+need|"
    r"do\s+not\s+need|not\s+a\s+fit|already\s+have\s+a\s+tool|not\s+looking|"
    r"please\s+remove|stop\s+emailing|zaroorat\s+nahi|nahi\s+chahiye|koi\s+interest\s+nahi)\b",
    re.I,
)
_TIMING_RE = re.compile(
    r"\b(?:next\s+(?:week|month|quarter|year|monday|tuesday|wednesday|thursday|friday)|"
    r"after\s+\d{1,2}|in\s+(?:a\s+)?(?:week|month|couple\s+of\s+weeks|q[1-4])|"
    r"reach\s+out\s+(?:later|in|after|next)|circle\s+back|follow\s+up\s+(?:later|in|after|next)|"
    r"check\s+back|ping\s+me\s+(?:later|in|after|next|on)|busy\s+(?:this\s+week|right\s+now)|"
    r"call\s+me\s+(?:next|later|tomorrow|after)|baad\s+mein|agle\s+hafte|agle\s+mahine|kal\s+baat)\b",
    re.I,
)
_AMBIGUOUS_DATE_RE = re.compile(
    r"\b(?:later|soon|sometime|next\s+quarter|q[1-4]|few\s+weeks|couple\s+of\s+weeks|baad\s+mein|agle\s+mahine)\b",
    re.I,
)


def is_reply_action_cards_enabled() -> bool:
    raw = (os.getenv("REPLY_ACTION_CARDS_ENABLED") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def strip_quoted_and_signature(text: str) -> str:
    """Strip quoted thread history and email signatures before deterministic matching."""
    if not text:
        return ""
    body = text.replace("\r\n", "\n")
    m_q = _QUOTE_SPLIT_RE.search(body)
    if m_q:
        body = body[: m_q.start()]
    # Drop lines starting with ">" (inline quotes)
    lines = [ln for ln in body.split("\n") if not ln.lstrip().startswith(">")]
    cleaned = "\n".join(lines).strip()
    m_s = _SIG_SPLIT_RE.search(cleaned)
    if m_s and m_s.start() > 0:
        cleaned = cleaned[: m_s.start()].strip()
    return cleaned


def suggest_reply_action_card(
    reply_text: str,
    *,
    sender_email: str = "",
) -> dict[str, Any]:
    """Classify a HUMAN_REPLY into one deterministic Action Card (never auto-executes)."""
    try:
        cleaned = strip_quoted_and_signature(reply_text or "")
        if not cleaned or len(cleaned) < 2:
            return _card("unclear", "Review reply manually", "Empty reply body after removing quotes/signature.")

        sender_low = (sender_email or "").strip().lower()
        found_emails = [e.lower() for e in _EMAIL_RE.findall(cleaned)]
        referral_emails = [e for e in found_emails if e != sender_low]

        matches: list[str] = []
        meta: dict[str, Any] = {}

        # Referral requires BOTH a new email address AND referral wording
        if referral_emails and _REFERRAL_RE.search(cleaned):
            matches.append("referral")
            meta["referral_email"] = referral_emails[0]

        # Negation-aware reported_paid check
        if _REPORTED_PAID_RE.search(cleaned) and not _PAID_NEGATION_RE.search(cleaned):
            matches.append("reported_paid")

        # Not interested (respect negation)
        if _NOT_INTERESTED_RE.search(cleaned) and not _NOT_INTERESTED_NEGATION_RE.search(cleaned):
            matches.append("not_interested")

        # Pricing / objection
        if _PRICING_RE.search(cleaned):
            matches.append("pricing_objection")

        # Timing / snooze (check explicit vs ambiguous date — NEVER guess!)
        if _TIMING_RE.search(cleaned) or _EXPLICIT_DATE_RE.search(cleaned):
            # Avoid turning "paid today" into timing
            if "reported_paid" not in matches or _TIMING_RE.search(cleaned):
                matches.append("timing")
                m_date = _EXPLICIT_DATE_RE.search(cleaned)
                if m_date and not _AMBIGUOUS_DATE_RE.search(cleaned):
                    meta["mentioned_date"] = m_date.group(1)
                    meta["needs_owner_date_pick"] = False
                else:
                    meta["needs_owner_date_pick"] = True

        # Handle conflicting or weak matches strictly as unclear
        unique_matches = list(dict.fromkeys(matches))
        if not unique_matches:
            return _card("unclear", "Review manually", "No clear deterministic action detected.")

        # Priority check when timing merely accompanies "not interested" ("busy, not interested")
        if set(unique_matches) == {"not_interested", "timing"} and "not interested" in cleaned.lower():
            unique_matches = ["not_interested"]

        # Conflicting intents (e.g., paid + not_interested, or pricing + referral) -> unclear
        if len(unique_matches) > 1:
            return _card(
                "unclear",
                "Review manually (multiple signals)",
                f"Conflicting signals detected ({', '.join(unique_matches)}). Choose an action manually.",
                meta=meta,
            )

        intent = unique_matches[0]
        if intent == "referral":
            return _card(
                "referral",
                f"Draft intro to {meta['referral_email']}",
                "Pause this contact and create a DRAFT email for the referred person (nothing sends automatically).",
                meta=meta,
            )
        if intent == "reported_paid":
            return _card(
                "reported_paid",
                "Mark as Reported Paid (verify before closing)",
                "Recipient claims payment was made. Confirm against your bank/payment gateway before closing.",
                meta=meta,
            )
        if intent == "not_interested":
            return _card(
                "not_interested",
                "Stop follow-ups & mark Not Interested",
                "Cancel remaining queued follow-ups for this contact.",
                meta=meta,
            )
        if intent == "pricing_objection":
            return _card(
                "pricing_objection",
                "Draft pricing / details reply",
                "Create a draft response addressing pricing or sending requested details.",
                meta=meta,
            )
        # timing
        title = (
            f"Snooze until {meta['mentioned_date']}?"
            if not meta.get("needs_owner_date_pick") and meta.get("mentioned_date")
            else "Pick a follow-up date (date unclear)"
        )
        return _card(
            "timing",
            title,
            "Creates a DRAFT follow-up for owner approval — never guesses ambiguous dates or auto-sends.",
            meta=meta,
        )
    except Exception:
        # Failure safety: reply MUST still render normally even if matcher throws
        return _card("unclear", "Review manually", "Action matcher unavailable.")


def _card(intent: str, title: str, description: str, *, meta: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {
        "intent": intent,
        "title": title,
        "description": description,
        "draft_only": True,
        "meta": meta or {},
    }
