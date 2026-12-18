"""Hard rules every plan passes before any side effect. Pure functions, no I/O.

The model proposes; these decide. A plan the model gets wrong can at worst be
handed to a person - it cannot move money it shouldn't:
  - only write tools the world actually offers, with only their own arguments;
  - every id in a write must come from records the app read, never from
    customer text alone;
  - money never exceeds what is left on the line it is taken from (R6-style
    cap, read from the order record, not from the model's arithmetic);
  - any single money movement above the approval limit becomes an approval
    request instead, and its action waits for the decision;
  - idempotency keys are made here, from the request's subject and the action,
    so a retry, a duplicate event or a re-delivered request repeats nothing;
  - the ticket status must be one the status tool accepts.
"""
import hashlib
import json
import re

ID_KEY = re.compile(r"(^|_)id$")
AMOUNT_KEYS = ("amount", "amount_cents")
PAID_KEYS = ("paid", "price_paid", "amount_paid", "paid_cents", "price", "total", "amount")
REFUNDED_KEYS = ("refunded", "already_refunded", "credited", "refunded_cents")


# --------------------------------------------------------------- tool classes --

def classify_tools(schemas):
    """Split service tools by what they do, from their schemas alone:
    a tool that takes an idempotency_key changes something (Sim Hours marks
    every write repeat-safe); one that also takes an amount moves money; one
    named *request_approval asks a person."""
    reads, writes, money, approval = {}, {}, {}, None
    for name, schema in (schemas or {}).items():
        props = (schema or {}).get("properties") or {}
        if "idempotency_key" in props:
            if "request_approval" in name:
                approval = name
                writes[name] = schema
            elif any(k in props for k in AMOUNT_KEYS):
                money[name] = schema
                writes[name] = schema
            else:
                writes[name] = schema
        else:
            reads[name] = schema
    return {"reads": reads, "writes": writes, "money": money, "approval": approval}


def status_enum(schemas):
    for name, schema in (schemas or {}).items():
        props = (schema or {}).get("properties") or {}
        st = props.get("status")
        if isinstance(st, dict) and st.get("enum") and "set_status" in name:
            return name, list(st["enum"])
    return None, []


# ------------------------------------------------------------------ facts ------

def trusted_ids(facts, untrusted_fields=("message", "text", "body", "subject", "description", "note")):
    """Every id-like string in the records the app read, except inside free-text
    fields a customer wrote."""
    found = set()

    def walk(x, key=None):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in untrusted_fields:
                    continue
                if isinstance(v, (str, int)) and (ID_KEY.search(k) or k in ("customer", "sku")):
                    found.add(str(v))
                walk(v, k)
                if isinstance(x, dict) and isinstance(k, str) and isinstance(v, dict) and key in ("lines", "items"):
                    found.add(k)
        elif isinstance(x, list):
            for v in x:
                walk(v, key)

    walk(facts)
    # dict-of-lines keyed by line id ({"lines": {"L1": {...}}})
    for obj in _iter_dicts(facts):
        for k in ("lines", "items", "line_items"):
            v = obj.get(k)
            if isinstance(v, dict):
                found.update(str(lk) for lk in v.keys())
    return found


def _iter_dicts(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _iter_dicts(v)
    elif isinstance(x, list):
        for v in x:
            yield from _iter_dicts(v)


ORDER_PAID_KEYS = ("amount_paid", "paid", "total_paid", "charged", "total", "amount", "price_paid")
ORDER_DONE_KEYS = ("refunded", "credited", "refunded_total", "credited_total", "refunded_amount",
                   "already_refunded", "amount_refunded")


def order_remaining(facts, order_id):
    """Cents still refundable on a whole order, for money tools that take no
    line: what the payment/order records say was paid, less refunds and credit
    already given (fields or lists of refunds/credits). None if unreadable."""
    best = None
    for obj in _iter_dicts(facts):
        if str(obj.get("order_id") or obj.get("id")) != str(order_id):
            continue
        rem = obj.get("remaining")
        if isinstance(rem, (int, float)) and not isinstance(rem, bool):
            best = int(rem) if best is None else min(best, int(rem))
            continue
        paid = next((obj[k] for k in ORDER_PAID_KEYS if isinstance(obj.get(k), (int, float))
                     and not isinstance(obj.get(k), bool)), None)
        if paid is None:
            lines = obj.get("lines") or obj.get("items") or obj.get("line_items") or obj.get("meals")
            vals = lines.values() if isinstance(lines, dict) else (lines or [])
            prices = [next((ln[p] for p in PAID_KEYS if isinstance(ln.get(p), (int, float))), None)
                      for ln in vals if isinstance(ln, dict)]
            if prices and all(x is not None for x in prices):
                paid = sum(prices)
        if paid is None:
            continue
        done = sum(obj[k] for k in ORDER_DONE_KEYS if isinstance(obj.get(k), (int, float))
                   and not isinstance(obj.get(k), bool))
        for lk in ("refunds", "credits"):
            for r in obj.get(lk) or []:
                if isinstance(r, dict) and isinstance(r.get("amount"), (int, float)):
                    done += r["amount"]
        left = int(paid) - int(done)
        best = left if best is None else min(best, left)
    return best


def line_remaining(facts, order_id, line_id):
    """Cents still refundable on one order line, from the order record:
    paid - already refunded. None if the line can't be found or has no price.
    With no line (order-level money tools), the whole order's remainder."""
    if line_id is None:
        return order_remaining(facts, order_id)
    for obj in _iter_dicts(facts):
        if str(obj.get("order_id") or obj.get("id")) != str(order_id):
            continue
        for k in ("lines", "items", "line_items"):
            lines = obj.get(k)
            if isinstance(lines, dict):
                line = lines.get(line_id)
                if line is None:
                    line = next((v for v in lines.values() if isinstance(v, dict)
                                 and str(v.get("line_id") or v.get("id")) == str(line_id)), None)
            elif isinstance(lines, list):
                line = next((v for v in lines if isinstance(v, dict)
                             and str(v.get("line_id") or v.get("id") or v.get("sku")) == str(line_id)), None)
            else:
                line = None
            if isinstance(line, dict):
                paid = next((line[p] for p in PAID_KEYS if isinstance(line.get(p), (int, float))), None)
                if paid is None:
                    return None
                done = sum(line[r] for r in REFUNDED_KEYS if isinstance(line.get(r), (int, float)))
                return int(paid) - int(done)
        # shipping fee line
        if str(line_id).upper() == "SHIP":
            fee = obj.get("shipping_fee")
            if isinstance(fee, (int, float)):
                return int(fee)
    return None


# ------------------------------------------------------------------ keys -------

def idempotency_key(product_id, subject_id, tool, args):
    """Same subject + same action + same target -> same key, whatever the
    request_id or retry. Amount is part of the key so a corrected amount is a
    different action, not a silent replay of the old one."""
    target = {k: v for k, v in sorted(args.items()) if k != "idempotency_key"
              and (ID_KEY.search(k) or k in AMOUNT_KEYS or k in ("status", "sku", "free"))}
    raw = json.dumps([product_id, subject_id, tool, target], sort_keys=True, default=str)
    return f"{subject_id}:{tool}:" + hashlib.sha256(raw.encode()).hexdigest()[:16]


# ------------------------------------------------------------------ the check --

def check_plan(plan, facts, schemas, mold, product_id, subject_id):
    """Return (approved_actions, approval_requests, violations).

    approved_actions: writes that may run now, args cleaned, keys set.
    approval_requests: money writes held for a person, each with its action.
    violations: reasons any proposed write was dropped. A non-empty list
    means the caller should hand the request to a person."""
    tools = classify_tools(schemas)
    status_tool, statuses = status_enum(schemas)
    ids = trusted_ids(facts)
    appr = (mold or {}).get("approval") or {}
    threshold = appr.get("threshold_cents")
    threshold = 0 if threshold is None else int(threshold)
    strictly_above = appr.get("strictly_above", True) is not False

    approved, held, violations = [], [], []
    spent = {}  # (order_id, line_id) -> cents planned in this plan
    for i, act in enumerate((plan or {}).get("actions") or []):
        if not isinstance(act, dict):
            violations.append(f"action {i}: not an object")
            continue
        tool = act.get("tool")
        args = dict(act.get("args") or {})
        if tool not in tools["writes"]:
            violations.append(f"action {i}: {tool!r} is not a write tool this world offers")
            continue
        if tool == tools["approval"]:
            violations.append(f"action {i}: approvals are requested by the guard, not the plan")
            continue
        schema = tools["writes"][tool]
        allowed = set((schema.get("properties") or {}).keys())
        args = {k: v for k, v in args.items() if k in allowed and k != "idempotency_key"}
        missing = [r for r in schema.get("required", []) if r not in args and r != "idempotency_key"]
        if missing:
            violations.append(f"action {i}: {tool} missing {missing}")
            continue
        bad_ids = [k for k, v in args.items() if ID_KEY.search(k) and str(v) not in ids]
        if bad_ids:
            violations.append(f"action {i}: {tool} uses ids not found in the records read: "
                              + ", ".join(f"{k}={args[k]}" for k in bad_ids))
            continue
        if tool == status_tool and statuses and args.get("status") not in statuses:
            violations.append(f"action {i}: status {args.get('status')!r} not in {statuses}")
            continue
        if tool in tools["money"]:
            amt_key = next((k for k in AMOUNT_KEYS if k in args), None)
            amt = args.get(amt_key) if amt_key else None
            if amt_key and (not isinstance(amt, int) or isinstance(amt, bool) or amt <= 0):
                violations.append(f"action {i}: {tool} amount {amt!r} is not a positive integer of cents")
                continue
            if amt_key:
                order_id, line_id = args.get("order_id"), args.get("line_id")
                takes_line = "line_id" in allowed
                left = (line_remaining(facts, order_id, line_id if takes_line else None)
                        if order_id and (line_id or not takes_line) else None)
                if left is None:
                    violations.append(f"action {i}: {tool} - can't read what is left to refund on "
                                      f"{order_id}/{line_id}, so the cap can't be checked")
                    continue
                key = (order_id, line_id)
                if spent.get(key, 0) + amt > left:
                    violations.append(f"action {i}: {tool} {amt} exceeds the {left - spent.get(key, 0)} "
                                      f"cents left on {order_id}/{line_id}")
                    continue
                spent[key] = spent.get(key, 0) + amt
                needs = amt > threshold if strictly_above else amt >= threshold
                if needs:
                    args["idempotency_key"] = idempotency_key(product_id, subject_id, tool, args)
                    held.append({"tool": tool, "args": args, "amount": amt})
                    continue
        args["idempotency_key"] = idempotency_key(product_id, subject_id, tool, args)
        approved.append({"tool": tool, "args": args})
    return approved, held, violations
