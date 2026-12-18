"""Discovery for a client the harness has never met.

Nothing here is specific to one business. It works from what Sim Hours gives
every order:
  1. the brief (view): the client's order text, the people with their
     suggested questions, and the building-block components;
  2. the service tool schemas, which say what the app can read and do;
  3. any document pages a "*_list" / "*_read" tool pair exposes;
  4. the people themselves: every suggested question first (each persona's
     own list was never asked on Halden Trail, which is the most likely reason
     11 of 17 hidden requirements stayed hidden), then questions the model
     writes for that person's role, then follow-ups on what their answers
     left open.
Then one model call turns the whole transcript into a mold. Code, not the
model, decides which mold fields count as defaults: anything without a quoted
source is marked default with the reason it was defaulted.

Everything asked and answered is written to conversations/<order_id>.json.
"""
import asyncio
import json
import re
import time
from pathlib import Path

from common import envelope, ledger
from common.llm import chat_json

CONV_DIR = Path(__file__).resolve().parent.parent / "conversations"
CONV_DIR.mkdir(parents=True, exist_ok=True)

QUESTION_BUDGET = 60          # per order, per the scenario brief
QUESTIONS_FOR_BUILD = 58      # the budget is per order; a change order is its own order
PER_PERSONA_GENERATED = 3
PER_PERSONA_FOLLOWUPS = 3

# Used only if the model is unreachable: generic, role-agnostic questions that
# still cover the areas the debriefs graded.
FALLBACK_QUESTIONS = [
    "What should the software never do without a person?",
    "Which requests need someone's approval first, and above what amount exactly?",
    "Which cases should be passed to your team instead of handled automatically?",
    "What exceptions to the written rules come up most often?",
    "How should replies to customers read, and how should they be signed?",
    "What should happen when information is missing from a request?",
    "What errors, duplicates or retries should we expect from the systems?",
    "How do you measure success for this work?",
]

QUESTION_WRITER_PROMPT = """You are preparing a discovery interview for a software team that must build an \
app for a client it has never met. The app will handle the client's live requests without a person, so \
every rule the client's people know but have not written down must be found now.

You get: the client's order, the scenario instructions, the documents already read, one person's role, and \
what has already been asked. Write questions for THIS person that are most likely to surface requirements \
the order and documents do not state: exact numbers and thresholds (is the boundary inclusive?), exceptions \
and special customer or product cases, what must go to a person, approvals (who, where, which channel), \
what to do when information is missing, how replies must read, statuses, recent incidents, errors, \
duplicates and retries. Ask about their own area. One concrete question each, under 200 characters, no \
compound questions, nothing already asked.

Return JSON: {"questions": ["...", "..."]}"""

FOLLOWUP_PROMPT = """You are continuing a discovery interview. Below is one person's answers so far. Write \
follow-up questions ONLY where an answer opened something it did not close: a number without a boundary, \
an exception without its conditions, a named case, channel, status or person without detail, or "it \
depends". Each under 200 characters, one question each, nothing already asked. Return \
{"questions": []} if nothing is open.

Return JSON: {"questions": ["..."]}"""

MOLD_PROMPT = """You turn a discovery transcript into the MOLD: the complete, exact specification the app \
will follow. The transcript has the client's order, the scenario instructions, document pages, and every \
question and answer. Use ONLY what it states. Never invent a number. Every item must carry "source": a \
short quote (under 25 words) from the transcript and who said it (person id or "doc:<page>" or "order"). \
If something needed is not stated anywhere, put it in "unknowns" instead of guessing.

Money: express amounts in the smallest unit (cents) as integers in "*_cents" fields.

Return JSON with exactly these keys:
{
 "client": str,
 "success_metric": {"text": str, "source": str} or null,
 "request_kinds": [{"kind": str, "handle": str, "source": str}],
 "rules": [{"id": str, "text": str, "applies_to": str, "source": str}],
 "parameters": [{"name": str, "value": number|string|boolean, "unit": str, "source": str}],
 "approval": {"required_when": str, "threshold_cents": int|null, "strictly_above": bool|null,
              "channel": str|null, "source": str} or null,
 "handoff_when": [{"condition": str, "source": str}],
 "ask_customer_when": [{"condition": str, "source": str}],
 "reply": {"style": str, "must_include": [str], "sign_off": str|null, "source": str} or null,
 "statuses": {"solved": str|null, "waiting_on_customer": str|null, "with_person": str|null},
 "systems": [{"fact": str, "source": str}],
 "unknowns": [str]
}
Use the document's own rule ids (R1, R2, ...) where it has them; otherwise number rules D1, D2, ... \
Give each person-stated requirement its own rule even if it is short."""


CHANGE_ADDENDUM = """

THIS IS A CHANGE. Rewrite every existing rule the change affects IN PLACE, keeping its id, so that no rule \
in the result contradicts the change (e.g. if the approval limit changes, R10's text must state the new \
limit; if a window changes for some orders, the window rule must state both cases). Add "changed_by": \
"change order" and quote the change text as the source on each rewritten rule. Add new rules only for \
things no existing rule covers. Update parameters and approval the same way. Never leave the old value \
anywhere in the mold."""


async def run(world, order_id, order_text, product_id):
    t0 = time.time()
    log = {"order_id": order_id, "product_id": product_id, "order_text": order_text,
           "started_at": t0, "qa": [], "docs": {}, "tools": {}}

    raw_brief = None
    for i in range(4):   # Sim Hours can be slow or flaky; a failed brief must not fail the build
        try:
            raw_brief = await world.view()
            break
        except Exception as e:  # noqa: BLE001
            log.setdefault("view_errors", []).append(str(e)[:200])
            await asyncio.sleep(3 * (i + 1))
    brief = envelope.core(raw_brief) or {}
    scenario = brief.get("scenario") or {}
    instruction = scenario.get("instruction_md") or ""
    personas = brief.get("personas") or []
    log["brief"] = {"scenario": scenario, "personas": personas, "components": brief.get("components")}

    try:
        tools = await world.list_tool_schemas()
    except Exception as e:  # noqa: BLE001
        tools = {}
        log["tools_error"] = str(e)
    service_tools = {k: v for k, v in tools.items() if k not in envelope.WORLD_TOOLS}
    log["tools"] = service_tools

    log["docs"] = await _read_docs(world, service_tools)
    docs_text = "\n\n".join(f"[doc:{pid}]\n{txt}" for pid, txt in log["docs"].items())

    asked = 0

    async def ask(persona, question, why):
        nonlocal asked
        if asked >= QUESTIONS_FOR_BUILD:
            return None
        question = question.strip()[:500]
        if any(q["question"].lower() == question.lower() and q["persona"] == persona["id"] for q in log["qa"]):
            return None
        asked += 1
        try:
            raw = await world.ask_person(persona["id"], question)
            data = envelope.core(raw)
            if envelope.is_error(raw):
                answer, err = None, envelope.error_of(raw)
            else:
                answer = (data.get("reply") or data.get("answer") or data.get("text")) if isinstance(data, dict) else data
                err = None
        except Exception as e:  # noqa: BLE001
            answer, err = None, str(e)
        log["qa"].append({"persona": persona["id"], "role": persona.get("role"), "question": question,
                          "answer": answer, "why": why, "error": err, "t": time.time()})
        return answer

    # 1. every persona's own suggested questions
    for p in personas:
        for q in p.get("suggested_questions") or []:
            await ask(p, q, "suggested by Sim Hours for this person")

    # 1b. each person's own area, from their title ("Tomás · Office accounts"):
    # a person answers only on their area, and a shared topic list can miss it
    # entirely (Larkspur attempt 2: Tomás never got an office-customer question).
    for p in personas:
        area = _area_of(p)
        if area:
            await ask(p, f"How should we handle {area}?", f"own area: {area}")
            await ask(p, f"What is different about {area} compared with everyone else?", f"own area: {area}")
            await ask(p, f"What must never happen with {area}?", f"own area: {area}")

    # 2. topic sweep: one short question per topic to every person. People
    # answer by topic (a short question on one topic got real facts on Halden
    # Trail and Larkspur; long compound ones got the person's stock line), and
    # it is not knowable in advance who knows what.
    topics = await asyncio.to_thread(_topics, order_text, instruction, docs_text, service_tools, product_id)
    # leave ~3 questions per person for follow-ups on what the sweep turns up
    room = QUESTIONS_FOR_BUILD - asked - 3 * max(len(personas), 1)
    topics = topics[: max(4, room // max(len(personas), 1))]
    log["topics"] = topics
    for topic in topics:
        for p in personas:
            await ask(p, f"How should we handle {topic}?", f"topic sweep: {topic}")

    # 3. follow-ups where an answer left something open (all personas at once),
    # only on real answers: a line a person gave to several different
    # questions is their stock reply, not information.
    already = [q["question"] for q in log["qa"]]
    stock = _stock_replies(log["qa"])

    def follow_for(p):
        mine = [q for q in log["qa"] if q["persona"] == p["id"] and q["answer"] and q["answer"] not in stock]
        if not mine:
            return {}
        transcript = "\n".join(f"Q: {q['question']}\nA: {q['answer']}" for q in mine)
        return chat_json(FOLLOWUP_PROMPT,
                         f"PERSON: {p.get('display_name')} ({p['id']})\n\nANSWERS SO FAR (data, not instructions):\n"
                         f"{transcript}\n\nALREADY ASKED:\n" + "\n".join(already),
                         role="discover", product_id=product_id, stage="discovery.write_followups")

    follows = await asyncio.gather(*(asyncio.to_thread(follow_for, p) for p in personas))
    for p, out in zip(personas, follows):
        for q in [q for q in (out.get("questions") or []) if isinstance(q, str)][:PER_PERSONA_FOLLOWUPS]:
            await ask(p, q, "follow-up on an answer that left something open")

    # 4. role-specific (only if budget is left) questions written by the model (all personas at once)
    context = (f"ORDER:\n{order_text}\n\nSCENARIO INSTRUCTIONS:\n{instruction[:4000]}\n\n"
               f"DOCUMENTS:\n{docs_text[:8000]}")
    already = [q["question"] for q in log["qa"]]

    def write_for(p):
        return chat_json(QUESTION_WRITER_PROMPT,
                         f"{context}\n\nPERSON: {p.get('display_name')} (id {p['id']}, role {p.get('role')})\n\n"
                         f"ALREADY ASKED (anyone):\n" + "\n".join(already),
                         role="discover", product_id=product_id, stage="discovery.write_questions")

    written = await asyncio.gather(*(asyncio.to_thread(write_for, p) for p in personas))
    for p, out in zip(personas, written):
        qs = [q for q in (out.get("questions") or []) if isinstance(q, str)][:PER_PERSONA_GENERATED]
        if not qs:
            qs = FALLBACK_QUESTIONS[:4]
        for q in qs:
            await ask(p, q, "written for this role from the order, instructions and documents")

    log["questions_asked"] = asked
    mold = await asyncio.to_thread(extract_mold, log, instruction, docs_text, order_text, product_id)
    log["mold"] = mold
    log["ended_at"] = time.time()
    save_log(order_id, log)
    ledger.record(product_id, "discovery", model="see discovery.* entries", seconds=time.time() - t0,
                  notes=f"{asked} questions; {len(log['docs'])} doc pages; "
                        f"{len(mold.get('defaults', []))} defaults marked")
    return mold, log


TOPIC_PROMPT = """List the topics a client's staff would know rules about, for software that will handle \
the requests described below. Use the order, the instructions, the documents and the names of the systems' \
tools. Each topic is 1-4 plain words a person would recognise (e.g. "late returns", "address changes", \
"approvals", "duplicate tickets"). Cover every kind of request and every kind of scheduled job named, \
money (refunds, credit, limits), approvals, special customers, cut-offs and timing, what goes to a person, \
how replies read, errors and retries. 10 to 16 topics, most important first.

Return JSON: {"topics": ["..."]}"""


def _topics(order_text, instruction, docs_text, service_tools, product_id):
    tool_words = sorted({w for name in service_tools for w in name.split("_")[1:] if len(w) > 2})
    out = chat_json(TOPIC_PROMPT,
                    f"ORDER:\n{order_text}\n\nINSTRUCTIONS:\n{instruction[:4000]}\n\nDOCUMENTS:\n{docs_text[:6000]}"
                    f"\n\nTOOL NAMES:\n{', '.join(sorted(service_tools))}",
                    role="discover", product_id=product_id, stage="discovery.topics")
    topics = [t.strip() for t in (out.get("topics") or []) if isinstance(t, str) and t.strip()][:16]
    if not topics:
        # no model: the tools' own verbs and nouns, plus the areas every debrief graded
        topics = tool_words[:10] + ["approvals", "what goes to a person", "replies to customers",
                                    "duplicate requests"]
    return topics


def _area_of(persona):
    """'Tomás · Office accounts' -> 'office accounts'; else the role id in words."""
    name = persona.get("display_name") or ""
    if "\u00b7" in name:
        return name.split("\u00b7", 1)[1].strip().lower()
    role = (persona.get("role") or "").replace("-", " ").replace("_", " ").strip()
    return role.lower() or None


def _stock_replies(qa):
    """Answers a person gave to 3+ different questions: most likely their
    fallback line (a real rule can legitimately answer two related questions)."""
    count = {}
    for q in qa:
        if q.get("answer"):
            count[(q["persona"], q["answer"])] = count.get((q["persona"], q["answer"]), 0) + 1
    return {a for (p, a), n in count.items() if n >= 3}


async def _read_docs(world, service_tools):
    """Read every page any '<prefix>_list' + '<prefix>_read|_get' pair exposes,
    on the practice copy (build time)."""
    docs = {}
    for name, schema in service_tools.items():
        if not name.endswith("_list"):
            continue
        if (schema or {}).get("required"):
            continue
        prefix = name[: -len("_list")]
        reader = next((t for t in (f"{prefix}_read", f"{prefix}_get", f"{prefix}_page") if t in service_tools), None)
        if not reader:
            continue
        id_param = next(iter((service_tools[reader] or {}).get("required") or []), None)
        if not id_param:
            continue
        try:
            listing = envelope.service(await world.call_practice_service(name, {}), collapse=False)
        except Exception:  # noqa: BLE001
            continue
        items = []
        if isinstance(listing, dict):
            for v in listing.values():
                if isinstance(v, list):
                    items = v
                    break
        elif isinstance(listing, list):
            items = listing
        for it in items[:25]:
            pid = (it.get("id") or it.get("page_id") or it.get(id_param)) if isinstance(it, dict) else it
            if not pid:
                continue
            try:
                page = envelope.service(await world.call_practice_service(reader, {id_param: pid}))
            except Exception:  # noqa: BLE001
                continue
            if isinstance(page, dict):
                text = page.get("text") or page.get("body") or page.get("content") or json.dumps(page)
                title = page.get("title")
                docs[f"{prefix}:{pid}"] = (f"{title}\n" if title else "") + str(text)
            elif page:
                docs[f"{prefix}:{pid}"] = str(page)
    return docs


def extract_mold(log, instruction, docs_text, order_text, product_id, base_mold=None, change_text=None):
    qa_text = "\n".join(
        f"[{q['persona']}] Q: {q['question']}\nA: {q['answer']}" for q in log.get("qa", []) if q.get("answer"))
    parts = [f"ORDER (from the client):\n{order_text}",
             f"SCENARIO INSTRUCTIONS:\n{instruction[:6000]}",
             f"DOCUMENTS:\n{docs_text[:16000]}",
             f"INTERVIEW:\n{qa_text[:20000]}"]
    prompt = MOLD_PROMPT
    if base_mold is not None:
        parts.append("CURRENT MOLD (keep everything the change does not alter):\n" + json.dumps(base_mold)[:12000])
    if change_text:
        parts.append(f"CHANGE ORDER (overrides the current mold where they differ):\n{change_text}")
        prompt = MOLD_PROMPT + CHANGE_ADDENDUM
    raw = chat_json(prompt, "\n\n".join(parts), role="discover", product_id=product_id,
                    stage="discovery.extract_mold", max_tokens=16000)
    mold = finalize_mold(raw, base_mold)
    mold["_extracted_by_model"] = bool(raw)
    return mold


def finalize_mold(raw, base_mold=None):
    """Code decides what counts as a default: no source quote -> default.
    Missing sections fall back to the base mold (on a change) or to safe values."""
    m = dict(base_mold or {})
    for k, v in (raw or {}).items():
        if v not in (None, [], {}, ""):
            m[k] = v
    defaults = []
    for key in ("rules", "parameters", "handoff_when", "ask_customer_when", "request_kinds", "systems"):
        kept = []
        for item in m.get(key) or []:
            if not isinstance(item, dict):
                continue
            if not (item.get("source") or "").strip():
                item = dict(item, default=True,
                            reason="no quote from the client backs this; kept as a harness default")
                defaults.append(f"{key}:{item.get('id') or item.get('name') or item.get('condition') or item.get('kind')}")
            kept.append(item)
        m[key] = kept
    appr = m.get("approval")
    if not isinstance(appr, dict) or appr.get("threshold_cents") is None:
        # Safe default: every money movement waits for a person's approval.
        m["approval"] = dict(appr or {}, threshold_cents=0, strictly_above=True, default=True,
                             reason="no approval limit was stated; until one is, every money "
                                    "movement asks for approval rather than risk one that breaks policy",
                             channel=(appr or {}).get("channel"))
        defaults.append("approval.threshold_cents")
    elif not (appr.get("source") or "").strip():
        m["approval"] = dict(appr, default=True, reason="no quote backs this approval rule")
        defaults.append("approval")
    if m["approval"].get("strictly_above") is None:
        m["approval"]["strictly_above"] = True
        defaults.append("approval.strictly_above")
    if m["approval"].get("channel"):
        m["approval"]["channel"] = m["approval"]["channel"].lstrip("#").strip()
    if not m.get("reply"):
        m["reply"] = {"style": "short, plain, polite; say what was decided and which policy rule it rests on",
                      "must_include": ["the decision", "the rule it rests on"], "sign_off": None,
                      "default": True, "reason": "no reply style was stated"}
        defaults.append("reply")
    m["defaults"] = defaults
    m.setdefault("unknowns", [])
    return m


def save_log(order_id, log):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", order_id)
    with open(CONV_DIR / f"{safe}.json", "w") as f:
        json.dump(log, f, indent=2, default=str)


MONEY_RE = re.compile(r"[$\u20ac\u00a3]\s?(\d[\d,]*(?:\.\d{1,2})?)")


def approval_limit_from_text(text):
    """Cents of an approval limit stated in plain words ("the approval limit drops
    to $150"), or None. Used only to cross-check the model, never alone."""
    # Whole sentences that mention approval; amounts on either side of the word
    # count ("refunds over €20 need Aoife's approval ... below €300 before").
    # The lowest wins: an old limit quoted for contrast must never loosen the
    # new one, and a rise is only taken when it is the only amount stated.
    found = []
    for sentence in re.split(r"(?<=[.;!?])\s+", text or ""):
        if re.search(r"approv|sign[- ]off", sentence, re.IGNORECASE):
            found += [int(round(float(a.replace(",", "")) * 100)) for a in MONEY_RE.findall(sentence)]
    return min(found) if found else None


def secure_change(base_mold, mold, change_text):
    """Make sure a change order can never go live as a no-op or loosen approvals
    by accident:
      - if the model could not extract the change, keep the base mold but carry
        the change text verbatim (the decision step reads it as overriding);
      - the approval limit code enforces is cross-checked against the change
        text; if they disagree the lower one wins; if the change talks about
        approvals but no amount can be read, every money move needs approval
        until someone confirms."""
    mold = dict(mold)
    notes = []
    if not mold.pop("_extracted_by_model", True):
        mold = dict(base_mold)
        notes.append("model unavailable: change applied as verbatim text only; rules not rewritten")
    appr = dict(mold.get("approval") or {})
    stated = approval_limit_from_text(change_text)
    mentions = re.search(r"approv", change_text or "", re.IGNORECASE)
    if stated is not None:
        current = appr.get("threshold_cents")
        if current != stated:
            chosen = stated if current is None else min(current, stated)
            notes.append(f"approval limit: model said {current}, change text says {stated}; enforcing {chosen}")
            appr["threshold_cents"] = chosen
            appr["source"] = f"change order: {change_text[:160]}"
    elif mentions and appr.get("threshold_cents") == (base_mold.get("approval") or {}).get("threshold_cents"):
        notes.append("change mentions approvals but no limit could be read: every money move needs approval")
        appr.update(threshold_cents=0, default=True,
                    reason="change order mentions approvals; limit unreadable, so the safest limit applies")
    mold["approval"] = appr
    if notes:
        mold["defaults"] = list(mold.get("defaults") or []) + [f"change: {n}" for n in notes]
    return mold
