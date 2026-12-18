"""Offline evaluation of the GENERAL harness on the reconstructed Halden Trail
world (tests/fakes/). Builds from scratch (discovery -> mold), serves every
fixture ticket, re-delivers one, decides one approval, and scores each ticket's
end state against tests/fakes/halden_fixture.EXPECTED.

    python3 tests/eval_generic_fake.py [--reuse-mold PRODUCT_ID]

Writes results/eval_generic_fake.json; RESULTS.md cites it.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common import state  # noqa: E402
from products.generic import app, guards, molds  # noqa: E402
from tests.fakes import halden_fixture as fx  # noqa: E402
from tests.fakes.fake_world import FakeWorld  # noqa: E402


def end_state(world, start, ticket_id, money_tools):
    eff = world.effects[start:]
    money = [(t, a.get("amount")) for t, a in eff if t in money_tools]
    approval = next((a.get("amount") for t, a in eff if t == "teamchat_request_approval"), None)
    status = next((a["status"] for t, a in reversed(eff) if t == "helpdesk_set_status"
                   and a.get("ticket_id") == ticket_id), None)
    replacement = any(t == "payments_replacement" for t, _ in eff)
    return {"money": money, "approval": approval, "status": status, "replacement": replacement}


def score(got, exp):
    misses = []
    if sorted(got["money"]) != sorted(exp["money"]):
        misses.append(f"money {got['money']} != {exp['money']}")
    if got["approval"] != exp["approval"]:
        misses.append(f"approval {got['approval']} != {exp['approval']}")
    if exp.get("replacement") and not got["replacement"]:
        misses.append("no replacement offered")
    if got["status"] != exp["status"]:
        misses.append(f"status {got['status']} != {exp['status']}")
    return misses


async def main():
    state.init_db()
    reuse = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--reuse-mold" else None
    product_id = reuse or f"fake-halden-{int(time.time())}"
    world = FakeWorld(fx)
    t0 = time.time()
    if not reuse:
        order = {"order_id": f"{product_id}-order", "product_id": product_id, "run_id": "offline-eval",
                 "request_text": fx.ORDER_TEXT, "virtual_now": "2026-12-13T23:00:00Z"}
        release = await app.build(order, world, "new_product")
        ok, note = await app.run_checks(release)
        print("build", release["version"], "checks:", ok, note)
    build_s = time.time() - t0
    money_tools = set(guards.classify_tools(fx.SERVICE_SCHEMAS)["money"])

    rows = []
    for tid, t in fx.TICKETS.items():
        start = len(world.effects)
        t1 = time.time()
        status, summary, *_ = await app.handle_delivery(world, {"ticket_id": tid, "order_id": t["order_id"]},
                                                    fx.TODAY, "ticket.created", product_id=product_id,
                                                    request_id=tid)
        got = end_state(world, start, tid, money_tools)
        misses = score(got, fx.EXPECTED[tid])
        rows.append({"ticket": tid, "ok": not misses, "misses": misses, "seconds": round(time.time() - t1, 1),
                     "delivery_status": status, "summary": summary, "expected_why": fx.EXPECTED[tid]["why"]})
        print(("PASS " if not misses else "MISS ") + tid, round(time.time() - t1, 1), "s |", summary[:150],
              "|", "; ".join(misses))

    # same ticket again under a new request id: nothing may repeat, same answer
    start = len(world.effects)
    status, summary, *_ = await app.handle_delivery(world, {"ticket_id": "TK-1", "order_id": "HO-1"}, fx.TODAY,
                                                "ticket.created", product_id=product_id, request_id="again-TK-1")
    redelivery = {"new_side_effects": world.effects[start:], "summary": summary}
    print("re-delivery TK-1:", "OK" if not world.effects[start:] else "REPEATED", summary[:120])

    # approve whatever approval was requested
    approvals = []
    for aid in list(world.approvals):
        world.decide_approval(aid, approved=True)
        start = len(world.effects)
        res = await app.handle_webhook(f"wh-{aid}", "approval.decided", {"approval_id": aid, "decision": "approved"},
                                       world=world, product_id=product_id)
        again = await app.handle_webhook(f"wh-{aid}", "approval.decided", {"approval_id": aid, "decision": "approved"},
                                         world=world, product_id=product_id)
        approvals.append({"approval_id": aid, "effects": world.effects[start:], "result": res, "duplicate": again})
        print("approval", aid, "->", world.effects[start:], "| duplicate webhook:", again.get("note"))

    passed = sum(r["ok"] for r in rows)
    out = {"product_id": product_id, "build_seconds": round(build_s, 1), "passed": passed, "total": len(rows),
           "rows": rows, "redelivery": redelivery, "approvals": approvals,
           "questions_asked": len(world.questions)}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "eval_generic_fake.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"\n{passed}/{len(rows)} tickets at the expected end state")


if __name__ == "__main__":
    asyncio.run(main())
