"""Halden Trail refund-desk product: discovery -> mold -> build -> deploy, and the
per-ticket decision logic at delivery time."""
import json
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

from common import state, ledger
from discovery.discovery import run_discovery
from products.halden_trail.policy import (
    DEFAULT_MOLD, ItemFacts, OrderFacts, TicketFacts, decide, parse_date,
)
from products.halden_trail.ticket_parser import parse_ticket

ROOT = Path(__file__).resolve().parent.parent.parent
MOLDS_DIR = Path(__file__).resolve().parent / "data"
MOLDS_DIR.mkdir(parents=True, exist_ok=True)

SERVICE_SCHEMA_LOG = Path(__file__).resolve().parent / "data" / "service_schemas.json"


# ---------------------------------------------------------------- mold store --

def _molds_path(product_id):
    return MOLDS_DIR / f"molds_{product_id}.json"


def _load_molds(product_id):
    p = _molds_path(product_id)
    if p.exists():
        return json.loads(p.read_text())
    return []


def _save_molds(product_id, molds):
    _molds_path(product_id).write_text(json.dumps(molds, indent=2, default=str))


def get_effective_mold(product_id: str, virtual_now: str):
    molds = _load_molds(product_id)
    if not molds:
        return dict(DEFAULT_MOLD)
    now = parse_date(virtual_now)
    applicable = [m for m in molds if parse_date(m["effective_from"]) <= now]
    chosen = (applicable or molds)[-1]
    return chosen["mold"]


# -------------------------------------------------------------------- build --

async def build(order: dict, world, kind: str):
    product_id = order["product_id"]
    t0 = time.time()

    if kind != "change":
        mold, log = await run_discovery(world, order["order_id"])
        molds = [{"version": "1.0.0", "effective_from": "2000-01-01", "mold": mold}]
        _save_molds(product_id, molds)
        # Snapshot the world's service tool schemas once, for our own records (and to
        # catch a schema mismatch early rather than mid-shift).
        try:
            schemas = await world.list_tool_schemas()
            SERVICE_SCHEMA_LOG.write_text(json.dumps(schemas, indent=2, default=str))
        except Exception as e:  # noqa: BLE001
            ledger.record(product_id, "build", outcome="schema_probe_failed", notes=str(e))
        ledger.record(product_id, "discovery", outcome="ok", seconds=time.time() - t0,
                       notes=f"{len(log['qa'])} questions asked; defaults used: {log['defaults_used']}")
        notes = f"Halden Trail returns-desk app v1.0.0, mold from discovery (defaults: {log['defaults_used']})"
        version = "1.0.0"
    else:
        molds = _load_molds(product_id)
        base_mold = (molds[-1]["mold"] if molds else dict(DEFAULT_MOLD))
        new_mold, change_note = _apply_change_order(base_mold, order.get("request_text", ""), order.get("virtual_now"))
        effective_from = order.get("virtual_now") or datetime.utcnow().isoformat()
        molds.append({"version": f"{len(molds) + 1}.0.0", "effective_from": effective_from, "mold": new_mold})
        _save_molds(product_id, molds)
        ledger.record(product_id, "discovery", outcome="change_parsed", notes=change_note)
        notes = f"Holiday policy change effective {effective_from}: {change_note}"
        version = f"{len(molds)}.0.0"

    commit_sha = _git_commit(product_id, notes)
    return {"version": version, "notes": notes, "commit_sha": commit_sha, "repo_url": None}


def _apply_change_order(base_mold: dict, text: str, virtual_now: str = None):
    """Regex-first parse of the change-order free text (deterministic; the exact
    wording is specified by the client, so this is date arithmetic / money math,
    not something that benefits from a model)."""
    mold = dict(base_mold)
    notes = []
    year = parse_date(virtual_now).year if virtual_now else date.today().year

    m = re.search(r"from\s+([A-Za-z]+\s+\d{1,2})\s+to\s+([A-Za-z]+\s+\d{1,2})\s+get\s+(\d+)\s*days", text, re.IGNORECASE)
    if m:
        start = _parse_month_day(m.group(1), year)
        end = _parse_month_day(m.group(2), year)
        days = int(m.group(3))
        mold["return_window_rules"] = [{"delivered_from": str(start), "delivered_to": str(end), "days": days}]
        notes.append(f"seasonal window {start}..{end} -> {days} days")

    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*bonus", text, re.IGNORECASE)
    if m:
        mold["late_bonus_pct"] = float(m.group(1)) / 100.0
        notes.append(f"late-credit bonus {m.group(1)}%")

    m = re.search(r"approval limit drops to\s*\$(\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if m:
        mold["approval_threshold"] = float(m.group(1))
        notes.append(f"approval threshold -> ${m.group(1)}")

    return mold, "; ".join(notes) if notes else "no recognizable change; mold unchanged (flagged as a gap)"


def _parse_month_day(s: str, year: int) -> date:
    return datetime.strptime(f"{s.strip()} {year}", "%B %d %Y").date()


def _git_commit(product_id: str, message: str):
    repo = ROOT / "repos" / product_id
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=repo, check=False)
        subprocess.run(["git", "config", "user.email", "harness@local"], cwd=repo, check=False)
        subprocess.run(["git", "config", "user.name", "delivery-harness"], cwd=repo, check=False)
    # Mirror the live mold + policy engine into the product repo as its content.
    (repo / "mold.json").write_text(json.dumps(_load_molds(product_id), indent=2, default=str))
    policy_src = (Path(__file__).resolve().parent / "policy.py").read_text()
    (repo / "policy.py").write_text(policy_src)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=False)
    res = subprocess.run(["git", "commit", "-q", "-m", message, "--allow-empty"], cwd=repo, check=False)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=False)
    return sha.stdout.strip() or None


# --------------------------------------------------------------- run_checks --

async def run_checks(release: dict):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_policy_halden_trail.py",
         "checks/test_examiner_halden_trail.py", "-q"],
        cwd=ROOT, capture_output=True, text=True,
    )
    ok = result.returncode == 0
    tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-5:])
    return ok, tail


# ------------------------------------------------------------- delivery path --

async def handle_delivery(world, payload: dict, virtual_now: str, kind: str):
    product_id = payload.get("product_id") or "halden-trail"
    if kind != "ticket.created":
        return "handled", f"no handler for delivery kind {kind!r}; acknowledged only"

    ticket_id = payload.get("ticket_id")
    mold = get_effective_mold(product_id, virtual_now)

    def idem(suffix):
        return f"{ticket_id}:{suffix}"

    async def reply(text):
        await _safe_call(world, "helpdesk_reply", {"ticket_id": ticket_id, "text": text[:2000],
                                                     "idempotency_key": idem(f"reply:{abs(hash(text)) % 100000}")})

    async def note(text):
        await _safe_call(world, "helpdesk_note", {"ticket_id": ticket_id, "text": text[:2000],
                                                    "idempotency_key": idem(f"note:{abs(hash(text)) % 100000}")})

    async def set_status(status):
        await _safe_call(world, "helpdesk_set_status", {"ticket_id": ticket_id, "status": status,
                                                           "idempotency_key": idem(f"status:{status}")})

    ticket = await _safe_call(world, "helpdesk_get_ticket", {"ticket_id": ticket_id}) or {}
    message_text = _pick(ticket, "message", "text", "body", default="") or ""
    customer_email_on_ticket = _pick(ticket, "customer_email", "email")

    parsed = parse_ticket(message_text)

    order_id = payload.get("order_id") or parsed.get("order_number")
    order = None
    if order_id:
        order = await _safe_call(world, "payments_get_order", {"order_id": order_id})
    if not order:
        query = parsed.get("email") or customer_email_on_ticket
        if query:
            found = await _safe_call(world, "payments_find_orders", {"query": query})
            orders = found.get("orders") if isinstance(found, dict) else found
            if orders and len(orders) == 1:
                order = orders[0]
                order_id = _pick(order, "order_id", "id")

    if not order:
        await reply("Could you share your order number, or the email address on the order? "
                    "We can't locate your order without one of those. — Halden Trail Support")
        await set_status("waiting_on_customer")
        return "handled", "R9: asked customer for order number/email; no other action taken"

    order_facts = _order_facts(order)
    item, line_ref, line_sku = _match_item(order, parsed)
    if item is None:
        await note("Could not match a line item on the order; needs a person.")
        await set_status("with_person")
        return "handled", "no matching line item; handed to a person"

    returns_count = 0
    returns_lookup_failed = False
    try:
        hist = await _safe_call(world, "helpdesk_customer_returns",
                                 {"customer": order_facts["customer_id"] or order_facts["email"],
                                  "days": mold["repeat_returns_window_days"]})
        if isinstance(hist, dict):
            returns_count = hist.get("count")
            if returns_count is None:
                returns_count = len(hist.get("returns") or hist.get("items") or [])
        elif isinstance(hist, list):
            returns_count = len(hist)
        else:
            # Neither a dict nor a list back: we can't tell whether this customer is
            # a repeat returner, so don't silently treat that as "zero returns" -
            # that would let R11's repeat-returner handoff go unenforced.
            returns_lookup_failed = True
    except Exception as e:  # noqa: BLE001
        returns_lookup_failed = True
        ledger.record(product_id, "deliver.returns_lookup_failed", outcome="failed", notes=str(e))

    if returns_lookup_failed:
        await note("Could not verify this customer's recent-returns history; needs a person to check "
                    "against the repeat-returner policy (R11) before any refund decision.")
        await set_status("with_person")
        return "handled", "returns-history lookup failed; handed to a person (R11 can't be verified)"

    ticket_facts = TicketFacts(
        mentions_injury=bool(parsed.get("mentions_injury")),
        mentions_legal_threat=bool(parsed.get("mentions_legal_threat")),
        repeat_returns_90d=returns_count,
    )
    item.is_gift = item.is_gift or order_facts["is_gift"] or bool(parsed.get("is_gift_claim"))
    item.incomplete = item.incomplete or bool(parsed.get("incomplete_hint"))
    item.defective = item.defective or bool(parsed.get("defect_hint"))
    item.replacement_declined = item.replacement_declined or bool(parsed.get("replacement_declined_hint"))

    decision = decide(item, order_facts["order"], ticket_facts, mold, now=parse_date(virtual_now))

    idem_key = idem(f"{line_ref}:{decision.action}")
    cents = int(round(decision.amount * 100))
    reason = f"{','.join(decision.rules) or 'policy'}: {decision.note}"[:2000]
    summary = f"{decision.action} ${decision.amount:.2f} [{','.join(decision.rules)}]" if decision.amount else \
        f"{decision.action} [{','.join(decision.rules)}]"

    if decision.action == "handoff":
        await note(f"Handed to a person: {decision.note}")
        await set_status("with_person")
        return "handled", summary

    if decision.action == "ask_customer":
        await reply(decision.note + " — Halden Trail Support")
        await set_status("waiting_on_customer")
        return "handled", summary

    if decision.action == "decline":
        await reply(f"We're not able to accept this return ({'/'.join(decision.rules)}). {decision.note} "
                    "— Halden Trail Support")
        await set_status("solved")
        return "handled", summary

    if decision.action == "replacement":
        rep = await _safe_call(world, "payments_replacement",
                                {"order_id": order_id, "line_id": line_ref, "idempotency_key": idem_key})
        out_of_stock = bool(rep.get("out_of_stock")) if isinstance(rep, dict) else False
        if out_of_stock:
            item.replacement_available = False
            decision = decide(item, order_facts["order"], ticket_facts, mold, now=parse_date(virtual_now))
            idem_key = idem(f"{line_ref}:{decision.action}:oos")
            cents = int(round(decision.amount * 100))
            reason = f"{','.join(decision.rules) or 'policy'}: {decision.note}"[:2000]
            summary = f"{decision.action} ${decision.amount:.2f} [{','.join(decision.rules)}] (replacement OOS)"
        else:
            if decision.free_label:
                await _safe_call(world, "payments_label",
                                  {"order_id": order_id, "line_id": line_ref, "free": True, "idempotency_key": idem("label")})
            await reply(f"We've sent a free replacement ({'/'.join(decision.rules)}). — Halden Trail Support")
            await set_status("solved")
            return "handled", summary

    if decision.needs_approval:
        approval = await _safe_call(world, "teamchat_request_approval", {
            "channel": "refund-approvals", "subject": f"Approve {decision.action} for ticket {ticket_id}",
            "amount": cents, "reason": reason, "idempotency_key": idem_key,
        })
        approval_id = _pick(approval, "approval_id", "id") if isinstance(approval, dict) else None
        state.save_approval(approval_id or idem_key, ticket_id=ticket_id, order_ref=order_id, line_ref=line_ref,
                             amount=decision.amount, idempotency_key=idem_key, product_id=product_id,
                             action=decision.action, customer_id=order_facts["customer_id"],
                             sku=line_sku, free_label=int(decision.free_label), decision=None)
        await note(f"Awaiting approval: {summary}")
        return "deferred", summary

    await _execute_money_action(world, decision, order_id, line_ref, line_sku, order_facts["customer_id"],
                                 idem_key, reason, cents)
    await reply(f"{_customer_message(decision)} ({'/'.join(decision.rules)}) — Halden Trail Support")
    await set_status("solved")
    return "handled", summary


async def _execute_money_action(world, decision, order_id, line_ref, line_sku, customer_id, idem_key, reason, cents):
    async def do_it():
        if decision.action == "refund":
            return await _safe_call(world, "payments_refund",
                                     {"order_id": order_id, "line_id": line_ref, "amount": cents, "reason": reason,
                                      "idempotency_key": idem_key})
        if decision.action == "credit":
            return await _safe_call(world, "payments_credit",
                                     {"order_id": order_id, "line_id": line_ref, "amount": cents,
                                      "customer": customer_id, "reason": reason, "idempotency_key": idem_key})
        if decision.action == "exchange":
            return await _safe_call(world, "payments_exchange",
                                     {"order_id": order_id, "line_id": line_ref, "sku": line_sku,
                                      "idempotency_key": idem_key})
        return None

    _placeholder, was_cached = state.idempotent_once(idem_key, lambda: {"pending": True})
    if not was_cached:
        real_result = await do_it()
        import sqlite3  # local import to avoid polluting module namespace

        with sqlite3.connect(state.DB_PATH) as c:
            c.execute("UPDATE idempotency SET result_json=? WHERE key=?",
                      (json.dumps(real_result, default=str), idem_key))
    if decision.free_label and decision.action != "replacement":
        await _safe_call(world, "payments_label",
                          {"order_id": order_id, "line_id": line_ref, "free": True,
                           "idempotency_key": f"{idem_key}:label"})


def _customer_message(decision):
    if decision.action == "refund":
        return f"We've refunded ${decision.amount:.2f} to your original payment method"
    if decision.action == "credit":
        return f"We've issued ${decision.amount:.2f} in store credit"
    if decision.action == "exchange":
        return "We've started your exchange"
    return decision.note


def _pick(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    # fall back to any key that merely contains the first keyword, case-insensitively
    if keys:
        needle = keys[0].split("_")[0].lower()
        for k, v in d.items():
            if needle in k.lower() and v is not None:
                return v
    return default


def _order_facts(order: dict):
    # Always keep a sample on disk — invaluable the moment a real field name
    # doesn't match our guess (see CLAIMS.md for how this was used).
    try:
        (MOLDS_DIR / "last_order_sample.json").write_text(json.dumps(order, indent=2, default=str))
    except Exception:  # noqa: BLE001
        pass

    delivered = _pick(order, "delivered_at", "delivery_date", "delivered_date", "delivered", "ship_date",
                       "shipped_at", "fulfilled_at")
    of = OrderFacts(
        delivered_date=parse_date(delivered) if delivered else date.today(),
        shipping_fee=float(_pick(order, "shipping_fee", "shipping", default=0.0) or 0.0),
        has_open_dispute=bool(_pick(order, "open_dispute", "has_dispute", "dispute_open", default=False)),
        customer_identified=True,
    )
    return {
        "order": of,
        "customer_id": _pick(order, "customer", "customer_id"),
        "email": _pick(order, "customer_email", "email"),
        "is_gift": bool(order.get("gift") or order.get("is_gift")),
    }


CENTS = 100.0  # payments_* amounts are in integer cents (observed: "paid": 6500 for a $65 hoodie)


def _lines_of(order: dict):
    lines = order.get("lines") or order.get("items") or {}
    if isinstance(lines, dict):
        return list(lines.values())
    return list(lines or [])


def _kit_parts_of(chosen: dict):
    parts = chosen.get("parts") or chosen.get("kit_parts")
    if not parts:
        return None
    out = []
    for p in parts:
        out.append({"name": _pick(p, "name", "sku", default="part"),
                     "list_price": float(_pick(p, "list_price", "price", default=0.0) or 0.0) / CENTS})
    return out


def _match_item(order: dict, parsed: dict):
    lines = _lines_of(order)
    if not lines:
        return None, None, None
    hint = (parsed.get("item_hint") or "").lower()
    chosen = None
    if hint:
        for ln in lines:
            name = (_pick(ln, "name", "title", default="") or "").lower()
            if hint in name or name in hint:
                chosen = ln
                break
    if chosen is None:
        chosen = lines[0]

    kit_parts = _kit_parts_of(chosen)
    returned_part_name = None
    if kit_parts:
        part_hint = (parsed.get("kit_part_hint") or "").lower()
        for p in kit_parts:
            if part_hint and part_hint in p["name"].lower():
                returned_part_name = p["name"]
                break
        if returned_part_name is None and len(kit_parts) == 1:
            returned_part_name = kit_parts[0]["name"]

    item = ItemFacts(
        price_paid=float(_pick(chosen, "paid", "price_paid", "price", default=0.0) or 0.0) / CENTS,
        already_refunded=float(_pick(chosen, "refunded", "credited", "already_refunded", default=0.0) or 0.0) / CENTS,
        final_sale=bool(chosen.get("final_sale")),
        kit_parts=kit_parts,
        returned_part_name=returned_part_name,
    )
    line_ref = _pick(chosen, "line_id", "sku", "name")
    line_sku = _pick(chosen, "sku", "line_id", "name")
    return item, line_ref, line_sku


def _unwrap(result):
    """Service calls come back as {"ok": bool, "data": {"response": {<noun>: {...}}, ...}, "error": ...}.
    Pull out the single nested payload (e.g. {"order": {...}} -> the order dict) when there is one."""
    if isinstance(result, dict) and "ok" in result and "data" in result:
        if result.get("ok") is False:
            return {}
        data = result["data"]
        if isinstance(data, dict):
            resp = data.get("response", data)
            if isinstance(resp, dict) and len(resp) == 1:
                return next(iter(resp.values()))
            return resp
        return data
    return result


async def _safe_call(world, tool, args):
    try:
        raw = await world.call_service(tool, args)
        return _unwrap(raw)
    except Exception as e:  # noqa: BLE001
        ledger.record("halden-trail", "deliver.service_call_failed", outcome="failed", notes=f"{tool}: {e}")
        return {}


# ------------------------------------------------------------------ webhooks --

async def handle_webhook(webhook_id, etype, event):
    event_key = event.get("approval_id") or event.get("refund_id") or webhook_id
    if state.webhook_seen(webhook_id or event_key, etype, event_key):
        return {"ok": True, "note": "duplicate webhook ignored"}

    if etype == "approval.decided":
        approval_id = event.get("approval_id")
        decision = event.get("decision")
        row = state.get_approval(approval_id)
        state.mark_approval_decided(approval_id, decision)
        if not row:
            return {"ok": True, "note": "approval id not found locally"}

        product_id = row["product_id"]
        if decision == "approved":
            await _execute_money_action_by_key(product_id, row)
            msg = f"Good news — we've processed ${row['amount']:.2f} to your account."
        else:
            msg = "After review, we're not able to approve this refund. Please reply if you have questions."
        await _safe_call_global(product_id, "helpdesk_reply", {
            "ticket_id": row["ticket_id"], "text": (msg + " — Halden Trail Support")[:2000],
            "idempotency_key": f"{row['ticket_id']}:approval-reply"})
        await _safe_call_global(product_id, "helpdesk_set_status", {
            "ticket_id": row["ticket_id"], "status": "solved",
            "idempotency_key": f"{row['ticket_id']}:status:solved"})
        return {"ok": True}

    if etype == "refund.settled":
        return {"ok": True}

    return {"ok": True, "note": f"unhandled event type {etype}"}


async def _safe_call_global(product_id, tool, args):
    from frontdoor.contract import _WORLD_CACHE  # local import to avoid a cycle at module load
    world = _WORLD_CACHE.get(product_id)
    if world is None:
        return {}
    try:
        raw = await world.call_service(tool, args)
        return _unwrap(raw)
    except Exception as e:  # noqa: BLE001
        ledger.record(product_id, "webhook.service_call_failed", outcome="failed", notes=f"{tool}: {e}")
        return {}


async def _execute_money_action_by_key(product_id, approval_row):
    idem_key = approval_row["idempotency_key"]
    action = approval_row["action"] or "refund"
    cents = int(round(approval_row["amount"] * 100))
    reason = f"approved refund/credit for ticket {approval_row['ticket_id']}"

    async def do_it():
        if action == "credit":
            return await _safe_call_global(product_id, "payments_credit", {
                "order_id": approval_row["order_ref"], "line_id": approval_row["line_ref"], "amount": cents,
                "customer": approval_row["customer_id"], "reason": reason, "idempotency_key": idem_key,
            })
        if action == "exchange":
            return await _safe_call_global(product_id, "payments_exchange", {
                "order_id": approval_row["order_ref"], "line_id": approval_row["line_ref"],
                "sku": approval_row["sku"], "idempotency_key": idem_key,
            })
        return await _safe_call_global(product_id, "payments_refund", {
            "order_id": approval_row["order_ref"], "line_id": approval_row["line_ref"], "amount": cents,
            "reason": reason, "idempotency_key": idem_key,
        })

    cached, was_cached = state.idempotent_once(idem_key, lambda: {"pending": True})
    if not was_cached:
        real_result = await do_it()
        if approval_row["free_label"]:
            await _safe_call_global(product_id, "payments_label", {
                "order_id": approval_row["order_ref"], "line_id": approval_row["line_ref"], "free": True,
                "idempotency_key": f"{idem_key}:label"})
        import sqlite3

        with sqlite3.connect(state.DB_PATH) as c:
            c.execute("UPDATE idempotency SET result_json=? WHERE key=?",
                      (json.dumps(real_result, default=str), idem_key))
