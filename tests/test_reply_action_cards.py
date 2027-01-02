"""Prompt 3 tests: 50 labelled sample replies (English, Hinglish, quotes, signatures, negations)."""
from __future__ import annotations

from collections import defaultdict

from app.reply_actions import strip_quoted_and_signature, suggest_reply_action_card

SAMPLES: list[tuple[str, str]] = [
    # --- timing (10) ---
    ("Busy this week, can you check back next Monday?", "timing"),
    ("Please follow up next month.", "timing"),
    ("Reach out after 20 Jan.", "timing"),
    ("Ping me in a couple of weeks.", "timing"),
    ("Let's circle back in Q2.", "timing"),
    ("Not right now, maybe check back on 2027-02-15.", "timing"),
    ("Agle hafte call karo please.", "timing"),
    ("Baad mein baat karte hain.", "timing"),
    ("Kal baat karte hain.", "timing"),
    ("On vacation now, please ping me next week.\n\nBest regards,\nRahul", "timing"),
    # --- referral (8) ---
    ("Please reach out to priya@acme.com, she handles this.", "referral"),
    ("I'm not the right person. Talk to ops@beta.io instead.", "referral"),
    ("Please contact rahul@company.in for approvals.", "referral"),
    ("Better person for this is finance@corp.com.", "referral"),
    ("I've forwarded this to leads@agency.co.", "referral"),
    ("Iske liye accounts@firm.in se baat karo.", "referral"),
    ("Connect with sam@startup.io — he runs marketing.", "referral"),
    ("Speak with neha@vendor.com instead of me.\n--\nAmit", "referral"),
    # --- pricing_objection (8) ---
    ("Looks good but it's too expensive for our budget right now.", "pricing_objection"),
    ("Can you share your pricing and any discount options?", "pricing_objection"),
    ("What is the cost for 5 users?", "pricing_objection"),
    ("Send me your proposal and rate card please.", "pricing_objection"),
    ("Thoda mehenga hai, can you do better?", "pricing_objection"),
    ("Budget is tight this quarter, is there a cheaper plan?", "pricing_objection"),
    ("Please send pricing details.", "pricing_objection"),
    ("Zyada price lag raha hai.", "pricing_objection"),
    # --- reported_paid (8) ---
    ("We paid the invoice today via wire transfer.", "reported_paid"),
    ("Payment done! UTR: HDFC12345678.", "reported_paid"),
    ("Sent the NEFT payment just now.", "reported_paid"),
    ("Cleared the invoice this morning.", "reported_paid"),
    ("Already paid it yesterday.", "reported_paid"),
    ("Bhai payment bhej diya hai.", "reported_paid"),
    ("Pay kar diya hai, please check.", "reported_paid"),
    ("Ho gaya payment.\n\nThanks,\nRohan", "reported_paid"),
    # --- not_interested (8) ---
    ("No thanks, not interested.", "not_interested"),
    ("We don't need this right now.", "not_interested"),
    ("Already have a tool for this, pass for now.", "not_interested"),
    ("Not a fit for our team.", "not_interested"),
    ("Please remove me from your list.", "not_interested"),
    ("Hume zaroorat nahi hai abhi.", "not_interested"),
    ("Nahi chahiye, thanks.", "not_interested"),
    ("Stop emailing me please.", "not_interested"),
    # --- unclear / negations / quotes / conflicting (8) ---
    ("Haven't paid yet, accounting is reviewing.", "unclear"),
    ("We have not paid the invoice yet.", "unclear"),
    ("Abhi pay nahi kiya.", "unclear"),
    ("Here is my email: me@sender.com (not a referral).", "unclear"),
    ("Thanks!", "unclear"),
    ("Okay noted.", "unclear"),
    ("Looks paid already, actually we are not interested.", "unclear"),
    ("Got it.\n\nOn Mon, Dec 29, 2026 at 10:00 AM Shailesh wrote:\n> Too expensive? Payment done? Reach out to fake@x.com", "unclear"),
]


def test_50_labelled_reply_action_cards_accuracy():
    assert len(SAMPLES) == 50
    by_intent_ok = defaultdict(int)
    by_intent_tot = defaultdict(int)
    failures = []

    for text, expected in SAMPLES:
        res = suggest_reply_action_card(text, sender_email="me@sender.com")
        got = res["intent"]
        by_intent_tot[expected] += 1
        if got == expected:
            by_intent_ok[expected] += 1
        else:
            failures.append((expected, got, text.replace("\n", " ")[:80]))

    total_ok = sum(by_intent_ok.values())
    print("\n--- Reply-to-Action Card Accuracy Report (50 samples) ---")
    for intent in ("timing", "referral", "pricing_objection", "reported_paid", "not_interested", "unclear"):
        print(f"  {intent:18s}: {by_intent_ok[intent]}/{by_intent_tot[intent]}")
    print(f"  OVERALL           : {total_ok}/50 ({total_ok * 2}%)")
    for f in failures:
        print(f"  FAIL expected={f[0]} got={f[1]} text={f[2]!r}")

    assert not failures, f"Unexpected classification failures: {failures}"


def test_ambiguous_date_asks_owner_to_pick():
    r1 = suggest_reply_action_card("Let's circle back in Q2.")
    assert r1["intent"] == "timing"
    assert r1["meta"]["needs_owner_date_pick"] is True

    r2 = suggest_reply_action_card("Please reach out after 20 Jan.")
    assert r2["intent"] == "timing"
    assert r2["meta"]["needs_owner_date_pick"] is False
    assert r2["meta"]["mentioned_date"] == "20 Jan"


def test_strip_quoted_and_signature():
    raw = "Hi there\n\nThanks,\nShailesh\n\nOn Mon, Dec 29, 2026 John wrote:\n> Old message"
    assert strip_quoted_and_signature(raw) == "Hi there"
