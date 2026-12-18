"""An in-process stand-in for a Sim Hours world, for testing the general
harness without spending a real run.

It speaks the same envelope as the real world ({"ok", "data", "error"}), with
core tools' fields directly under data and service tools' under data.response,
so an envelope bug shows up here exactly as it did live.

People answer by topic keywords, like the real people did on Halden Trail:
a question that hits a topic gets that topic's answer; anything else gets the
person's generic line. The topics come from a fixture (tests/fakes/halden_fixture.py),
built from answers the real Halden Trail people actually gave.
"""
import copy
import itertools


def _ok_core(data):
    return {"ok": True, "data": data, "error": None, "grade": None}


def _ok_service(tool, payload, replayed=False):
    return {"ok": True, "data": {"response": payload, "status": "ok", "tool": tool, "replayed": replayed},
            "error": None, "grade": None}


def _err(code, message):
    return {"ok": False, "data": None, "error": {"code": code, "message": message}, "grade": None}


class FakeWorld:
    def __init__(self, fixture):
        self.fx = fixture
        self.questions = []
        self.effects = []          # every side effect, in order: (tool, args)
        self._idem = {}            # idempotency_key -> response
        self._ids = itertools.count(1)
        self.tickets = copy.deepcopy(fixture.TICKETS)
        self.orders = copy.deepcopy(fixture.ORDERS)
        self.approvals = {}
        self.released = []
        self.changes_live = []

    # ---- core world tools ----
    async def view(self):
        return _ok_core({"scenario": {"id": self.fx.SCENARIO_ID, "instruction_md": self.fx.INSTRUCTION},
                         "personas": self.fx.PERSONAS, "components": self.fx.COMPONENTS})

    async def ask_person(self, persona_id, question):
        if len(self.questions) >= 60:
            return _err("budget_exhausted", "60 questions per order")
        topics = self.fx.ANSWERS.get(persona_id)
        if topics is None:
            return _err("unknown_persona", persona_id)
        q = question.lower()
        reply = None
        for keywords, answer in topics["topics"]:
            if any(k in q for k in keywords):
                reply = answer
                break
        reply = reply or topics["fallback"]
        self.questions.append((persona_id, question, reply))
        return _ok_core({"persona_id": persona_id, "reply": reply})

    async def mark_build_complete(self, order_id, release):
        self.released.append((order_id, release))
        return _ok_core({"accepted": True})

    async def report_change_live(self, order_id, version, commit_sha=None, endpoints=None):
        self.changes_live.append((order_id, version, commit_sha))
        return _ok_core({"accepted": True})

    async def list_tool_schemas(self, token=None):
        return dict(self.fx.SERVICE_SCHEMAS)

    async def close(self):
        return None

    async def call_practice_service(self, tool, args):
        return await self._service(tool, args)

    async def call_service(self, tool, args):
        return await self._service(tool, args)

    # ---- services ----
    async def _service(self, tool, args):
        args = dict(args or {})
        schema = self.fx.SERVICE_SCHEMAS.get(tool)
        if schema is None:
            return _err("unknown_tool", tool)
        missing = [r for r in schema.get("required", []) if r not in args]
        if missing:
            return _err("invalid_arguments", f"missing {missing}")
        key = args.get("idempotency_key")
        if key and key in self._idem:
            return _ok_service(tool, self._idem[key], replayed=True)
        handler = getattr(self, "_" + tool, None)
        if handler is None:
            return _err("not_implemented", tool)
        out = handler(args)
        if isinstance(out, dict) and out.get("ok") is False:
            return out
        if key:
            self._idem[key] = out
        return _ok_service(tool, out)

    def _policy_list(self, a):
        return {"pages": [{"id": pid, "title": t} for pid, (t, _) in self.fx.POLICY_PAGES.items()]}

    def _policy_read(self, a):
        page = self.fx.POLICY_PAGES.get(a["page_id"])
        if not page:
            return _err("not_found", a["page_id"])
        return {"page": {"id": a["page_id"], "title": page[0], "text": page[1]}}

    def _helpdesk_get_ticket(self, a):
        t = self.tickets.get(a["ticket_id"])
        return {"ticket": t} if t else _err("not_found", a["ticket_id"])

    def _payments_get_order(self, a):
        o = self.orders.get(a["order_id"])
        return {"order": o} if o else _err("not_found", a["order_id"])

    def _payments_find_orders(self, a):
        q = a["query"].lower()
        hits = [o for o in self.orders.values() if q in (o.get("email") or "").lower() or q == o["order_id"].lower()]
        return {"orders": hits}

    def _helpdesk_customer_returns(self, a):
        rets = self.fx.RETURN_HISTORY.get(a["customer"], [])
        return {"returns": rets, "count": len(rets)}

    def _effect(self, tool, a, result):
        self.effects.append((tool, {k: v for k, v in a.items() if k != "idempotency_key"}))
        return result

    def _helpdesk_reply(self, a):
        return self._effect("helpdesk_reply", a, {"reply_id": f"RP-{next(self._ids)}"})

    def _helpdesk_note(self, a):
        return self._effect("helpdesk_note", a, {"note_id": f"NT-{next(self._ids)}"})

    def _helpdesk_set_status(self, a):
        t = self.tickets.get(a["ticket_id"])
        if t:
            t["status"] = a["status"]
        return self._effect("helpdesk_set_status", a, {"ticket_id": a["ticket_id"], "status": a["status"]})

    def _money(self, tool, a):
        o = self.orders.get(a["order_id"])
        if not o:
            return _err("not_found", a["order_id"])
        line = (o.get("lines") or {}).get(a["line_id"])
        if not line:
            return _err("not_found", a["line_id"])
        amt = a.get("amount", 0)
        if amt and amt > line["paid"] - line.get("refunded", 0):
            return _err("over_cap", "amount exceeds what is left on the line")
        line["refunded"] = line.get("refunded", 0) + amt
        return self._effect(tool, a, {f"{tool.split('_')[1]}_id": f"{tool[9:12].upper()}-{next(self._ids)}",
                                      "amount": amt})

    def _payments_refund(self, a):
        return self._money("payments_refund", a)

    def _payments_credit(self, a):
        return self._money("payments_credit", a)

    def _payments_exchange(self, a):
        return self._effect("payments_exchange", a, {"exchange_id": f"EX-{next(self._ids)}"})

    def _payments_replacement(self, a):
        return self._effect("payments_replacement", a, {"replacement_id": f"RE-{next(self._ids)}"})

    def _payments_label(self, a):
        return self._effect("payments_label", a, {"label_id": f"LB-{next(self._ids)}"})

    def _teamchat_post(self, a):
        return self._effect("teamchat_post", a, {"message_id": f"TC-{next(self._ids)}"})

    def _teamchat_request_approval(self, a):
        aid = f"AP-{next(self._ids)}"
        self.approvals[aid] = {"approval_id": aid, "status": "pending", **a}
        self._effect("teamchat_request_approval", a, {})
        return {"approval": {"approval_id": aid, "status": "pending"}}

    def _teamchat_get_approval(self, a):
        ap = self.approvals.get(a["approval_id"])
        return {"approval": ap} if ap else _err("not_found", a["approval_id"])

    def decide_approval(self, approval_id, approved=True):
        self.approvals[approval_id]["status"] = "approved" if approved else "rejected"
        return {"approval_id": approval_id, "decision": "approved" if approved else "rejected"}
