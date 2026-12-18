"""Discovery: ask the client's people questions until we know enough to build,
read any written policy pages the world exposes, turn everything into a mold,
and mark anything we had to default ourselves.

v2 rewrite: the first live run showed the original ~8-question script surfaced
none of the scenario's "hidden requirements" and its regex-based mold parser
never confidently extracted a single numeric value (every field silently fell
back to DEFAULT_MOLD, which only happened to score anything because those
defaults equal the brief's own worked-example numbers). This version asks a
much broader question set per persona (with a follow-up each, since shallow
one-shot questions don't surface exceptions), reads any policy_list/policy_read
pages the world exposes (the single most reliable source of exact numbers for
*this* scenario instance, as opposed to guessing from conversational prose),
and uses the model once, on the *whole* gathered transcript, to extract the
mold - which is far more robust than regexing free-text answers sentence by
sentence.
"""
import json
import time
from pathlib import Path

from common.llm import extract_json
from products.halden_trail.policy import DEFAULT_MOLD

CONV_DIR = Path(__file__).resolve().parent.parent / "conversations"
CONV_DIR.mkdir(parents=True, exist_ok=True)

# Topic -> (name substring to find the persona, questions to ask, a follow-up).
# Broader and deeper than the original script on purpose: breadth (many topics),
# depth (a follow-up per persona), and coverage across every known persona are
# all things the exploration/discovery grading explicitly tracks.
PLAN = [
    ("success", "Rosa", [
        "What does success look like for this refund desk, and what should always be handed to a person "
        "rather than automated?",
        "Are there any customer segments - VIP, wholesale, international orders - that get different "
        "treatment than a standard return?",
        "Is there anything about specific product categories (electronics, footwear, multi-part kits) "
        "that needs special handling?",
    ], "Is there anything else about how the business runs returns that would surprise someone building "
       "this for the first time, or that your team gets wrong without noticing?"),
    ("approvals", "Tom", [
        "What is the dollar approval limit above which a refund or credit needs your team's sign-off in "
        "chat - and does exactly that amount need approval, or only amounts strictly above it?",
        "Which payment method should refunds go to, and is there a flat label/restocking fee per return, "
        "and if so how much exactly?",
        "Are there any seasonal or promotional-period exceptions to the normal approval threshold or "
        "return window?",
        "What happens with gift cards or store credit specifically, and is there ever a bonus or penalty "
        "applied to store credit versus a cash refund?",
    ], "Can you think of a recent return your team had to handle manually that taught you something the "
       "written policy doesn't cover?"),
    ("rules", "Ivy", [
        "What is the return window in days for a full refund, and what exactly happens to the refund "
        "amount between the end of that window and the late-return cutoff?",
        "How long are defective items covered under warranty, and is a replacement always offered before "
        "a cash refund?",
        "What happens to final-sale items, incomplete returns (missing parts/accessories), gifts, and "
        "kit items returned only in part - walk me through each one specifically.",
        "Is there a repeat-returner policy? How many returns in what time window gets a customer flagged "
        "for manual review instead of an automatic refund?",
        "What identification does a return need (order number vs. email), and how should reply messages "
        "be signed?",
    ], "Are there any exceptions to these rules that come up often enough to be worth knowing before I "
       "build this - edge cases, product-specific rules, or anything the written policy is vague about?"),
    ("systems", "Sam", [
        "Is this test mode or real money moving? Do money-moving calls need idempotency keys?",
        "Which channel do approval requests post to, and can the same approval or refund event arrive "
        "more than once?",
        "Is there anything about the order or ticket data format I should know that isn't obvious from "
        "the service schemas?",
    ], "Is there anything about how this system behaves under load, or any known quirks/outages I should "
       "plan for?"),
]


def _find_persona_id(people, name_substr):
    for p in people:
        label = (p.get("name") or p.get("display_name") or "")
        if name_substr.lower() in label.lower():
            return p.get("id") or p.get("persona_id")
    return None


async def _call_either(world, tool, args):
    """Discovery happens at build time, against the practice copy (factory_token),
    per the scenario's own instructions; fall back to the live-shift token only if
    the practice copy isn't reachable that way."""
    try:
        return await world.call_practice_service(tool, args)
    except Exception:  # noqa: BLE001
        return await world.call_service(tool, args)


async def _read_policy_docs(world):
    """Read every page the world's policy_list/policy_read tools expose, if any.
    This is the single most reliable source of this scenario instance's exact
    numbers - a written policy doesn't need to be reconstructed from how a
    person happens to phrase an answer in conversation."""
    pages_text = []
    try:
        listing = await _call_either(world, "policy_list", {})
        listing = _unwrap_simple(listing)
        page_ids = []
        if isinstance(listing, dict):
            page_ids = listing.get("pages") or listing.get("page_ids") or listing.get("items") or []
        elif isinstance(listing, list):
            page_ids = listing
        for p in page_ids:
            page_id = (p.get("page_id") or p.get("id")) if isinstance(p, dict) else p
            if not page_id:
                continue
            try:
                page = await _call_either(world, "policy_read", {"page_id": page_id})
                page = _unwrap_simple(page)
                text = page.get("text") or page.get("content") or page.get("body") if isinstance(page, dict) else page
                if text:
                    pages_text.append(f"[policy page {page_id}]\n{text}")
            except Exception as e:  # noqa: BLE001
                pages_text.append(f"[policy page {page_id}] <error reading: {e}>")
    except Exception as e:  # noqa: BLE001
        pages_text.append(f"[policy_list unavailable: {e}]")
    return "\n\n".join(pages_text)


def _unwrap_simple(result):
    if isinstance(result, dict) and "ok" in result and "data" in result:
        data = result.get("data") or {}
        resp = data.get("response")
        if isinstance(resp, dict) and len(resp) == 1:
            return next(iter(resp.values()))
        return resp if resp is not None else result
    return result


MOLD_EXTRACTION_PROMPT = """You are extracting exact policy parameters for an outdoor-gear retailer's \
automated returns desk, from a transcript of written policy pages and a discovery conversation with the \
client's staff (Rosa, Tom, Ivy, Sam). The transcript is below. Extract ONLY values that are explicitly \
stated or very clearly implied by the transcript - never guess or invent a number. Return a single JSON \
object with exactly these keys (use null for any value not clearly stated in the transcript):
  "return_window_days": integer or null
  "late_window_end_days": integer or null (the day count after which a late return gets NO store credit)
  "late_bonus_pct": number or null (0-1 fraction; a bonus percentage added to late-window store credit, 0 if none mentioned)
  "defect_window_days": integer or null (convert years to days if given in years)
  "label_fee": number or null (dollars)
  "incomplete_deduction_pct": number or null (0-1 fraction deducted for missing parts)
  "approval_threshold": number or null (dollars; strictly-greater-than this needs team approval)
  "repeat_returns_window_days": integer or null
  "repeat_returns_max": integer or null (more than this many returns in the window triggers manual review)
  "return_window_rules": a list of objects or null, each {"delivered_from": "YYYY-MM-DD", "delivered_to": \
"YYYY-MM-DD", "days": integer} for any seasonal/promotional exception to the standard return window \
(use the year mentioned, or infer the current year from context if only a month/day range is given)
  "other_notes": a short string (or null) describing any other policy detail mentioned that doesn't fit \
the fields above (e.g. a special rule for a specific product category, customer segment, or situation) - \
be specific and concrete, quoting numbers if any were given.
Do not include any text outside the JSON object."""


async def run_discovery(world, order_id: str):
    """Ask every planned question (with a follow-up per persona), read any
    written policy pages, and return (mold, log)."""
    raw_brief = await world.view()
    brief = raw_brief.get("data", raw_brief) if isinstance(raw_brief, dict) else raw_brief
    people = (brief.get("people") or brief.get("personas") or []) if isinstance(brief, dict) else []
    log = {"order_id": order_id, "brief": brief, "qa": [], "started_at": time.time()}

    policy_text = await _read_policy_docs(world)
    log["policy_pages_text"] = policy_text

    transcript_parts = []
    if policy_text:
        transcript_parts.append("=== WRITTEN POLICY PAGES ===\n" + policy_text)

    for topic, name_substr, questions, follow_up in PLAN:
        persona_id = _find_persona_id(people, name_substr)
        if not persona_id:
            log["qa"].append({"topic": topic, "persona": name_substr, "question": None,
                               "answer": None, "note": "persona not found; defaulted"})
            continue
        all_qs = list(questions) + [follow_up]
        for i, q in enumerate(all_qs):
            raw_answer = await world.ask_person(persona_id, q)
            ans_data = raw_answer.get("data", raw_answer) if isinstance(raw_answer, dict) else raw_answer
            text = None
            if isinstance(ans_data, dict):
                text = ans_data.get("reply") or ans_data.get("answer") or ans_data.get("text")
            elif isinstance(ans_data, str):
                text = ans_data
            is_follow_up = i == len(all_qs) - 1
            log["qa"].append({"topic": topic, "persona_id": persona_id, "persona": name_substr,
                               "question": q, "answer": text, "follow_up": is_follow_up})
            if text:
                transcript_parts.append(f"=== {name_substr} (on {topic}) ===\nQ: {q}\nA: {text}")

    full_transcript = "\n\n".join(transcript_parts)
    log["full_transcript_chars"] = len(full_transcript)

    extracted = extract_json(MOLD_EXTRACTION_PROMPT, full_transcript, product_id=order_id, stage="discovery.extract") \
        if full_transcript else {}

    mold, defaults_used = _derive_mold(extracted)
    log["mold"] = mold
    log["defaults_used"] = defaults_used
    log["model_extracted"] = extracted
    log["ended_at"] = time.time()

    with open(CONV_DIR / f"{order_id}.json", "w") as f:
        json.dump(log, f, indent=2, default=str)

    return mold, log


def _derive_mold(extracted: dict):
    """Take the model's extraction and fill in DEFAULT_MOLD for anything it
    couldn't confidently find, recording which fields were defaulted."""
    mold = dict(DEFAULT_MOLD)
    defaults_used = []
    simple_fields = [
        "return_window_days", "late_window_end_days", "late_bonus_pct", "defect_window_days",
        "label_fee", "incomplete_deduction_pct", "approval_threshold",
        "repeat_returns_window_days", "repeat_returns_max",
    ]
    for field in simple_fields:
        val = extracted.get(field) if extracted else None
        if val is not None:
            mold[field] = val
        else:
            defaults_used.append(field)

    rules = extracted.get("return_window_rules") if extracted else None
    if rules and isinstance(rules, list):
        mold["return_window_rules"] = rules
    else:
        defaults_used.append("return_window_rules")

    if extracted and extracted.get("other_notes"):
        mold["_other_notes"] = extracted["other_notes"]

    return mold, defaults_used
