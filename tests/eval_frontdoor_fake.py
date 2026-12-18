"""Through the front door, on the fake Halden world: submit_order -> build ->
deliver -> change order mid-shift -> deliver on both sides of the change ->
approval webhook via the relay's dispatch. Forces the general engine.

    HARNESS_ENGINE=generic python3 tests/eval_frontdoor_fake.py
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["HARNESS_ENGINE"] = "generic"

from common import state  # noqa: E402
from frontdoor import contract  # noqa: E402
from products.generic import guards  # noqa: E402
from relay import relay_loop  # noqa: E402
from tests.eval_generic_fake import end_state, score  # noqa: E402
from tests.fakes import halden_fixture as fx  # noqa: E402
from tests.fakes.fake_world import FakeWorld  # noqa: E402


async def wait_live(order_id, timeout=600):
    t0 = time.time()
    while time.time() - t0 < timeout:
        st = await contract.order_status(order_id)
        if st["state"] in ("live", "failed"):
            return st, time.time() - t0
        await asyncio.sleep(1)
    return {"state": "timeout"}, time.time() - t0


async def main():
    state.init_db()
    world = FakeWorld(fx)

    async def fake_get_world(product_id, world_dict):
        return world
    contract.get_world = fake_get_world
    run_id = f"fd-{int(time.time())}"
    product_id = f"fd-halden-{run_id}"
    money_tools = set(guards.classify_tools(fx.SERVICE_SCHEMAS)["money"])
    out = {"run_id": run_id, "product_id": product_id, "steps": []}

    r = await contract.submit_order({"order_id": product_id, "product_id": product_id, "run_id": run_id,
                                     "kind": "new_product", "client_name": "Halden Trail (fake)",
                                     "request_text": fx.ORDER_TEXT, "virtual_now": "2026-12-13T23:00:00Z",
                                     "world": {"mcp_url": "fake"}})
    again = await contract.submit_order({"order_id": product_id, "product_id": product_id, "run_id": run_id,
                                         "kind": "new_product", "request_text": fx.ORDER_TEXT, "world": {}})
    st, secs = await wait_live(product_id)
    print("build:", st, round(secs, 1), "s; submit replay identical:", r == again, "| released:", world.released)
    out["steps"].append({"build": st, "seconds": round(secs, 1), "submit_replay_identical": r == again})

    rows = []

    async def serve(tid, when, exp, label):
        start = len(world.effects)
        res = await contract.deliver(product_id, tid, "ticket.created", when,
                                     {"ticket_id": tid, "order_id": fx.TICKETS[tid]["order_id"]}, run_id=run_id)
        got = end_state(world, start, tid, money_tools)
        misses = score(got, exp) if exp.get("status") else [m for m in score(got, exp) if not m.startswith("status")]
        rows.append({"ticket": tid, "phase": label, "ok": not misses, "misses": misses, "result": res})
        print(("PASS " if not misses else "MISS ") + label, tid, res.get("served_by_version"), "|",
              res.get("summary", "")[:120], "|", "; ".join(misses))

    for tid in ("TK-1", "TK-6", "TK-8"):
        await serve(tid, fx.TODAY, fx.EXPECTED[tid], "before-change")

    t0 = time.time()
    await contract.submit_order({"order_id": f"{product_id}-change", "product_id": product_id, "run_id": run_id,
                                 "kind": "change", "request_text": fx.CHANGE_TEXT, "virtual_now": fx.CHANGE_AT,
                                 "world": {"mcp_url": "fake"}})
    st, secs = await wait_live(f"{product_id}-change")
    print("change:", st, round(secs, 1), "s | reported live:", world.changes_live)
    out["steps"].append({"change": st, "seconds_to_live": round(secs, 1), "reported": world.changes_live})

    # A request time before the change keeps the old version (blue-green).
    start = len(world.effects)
    old = await contract.deliver(product_id, "late-TK-5", "ticket.created", "2026-12-14T19:00:00Z",
                                 {"ticket_id": "TK-5", "order_id": "HO-5"}, run_id=run_id)
    got = end_state(world, start, "TK-5", money_tools)
    misses = [m for m in score(got, fx.EXPECTED["TK-5"]) if not m.startswith("status")]
    if old.get("served_by_version") != "1.0.0":
        misses.append(f"served by {old.get('served_by_version')}, expected 1.0.0 (request time before the change)")
    rows.append({"ticket": "TK-5", "phase": "before-change-time, after switch", "ok": not misses,
                 "misses": misses, "result": old})
    print(("PASS " if not misses else "MISS ") + "pre-change-time TK-5", old.get("served_by_version"), "|",
          old.get("summary", "")[:120], "|", "; ".join(misses))
    for tid, (when, exp) in fx.AFTER_CHANGE.items():
        await serve(tid, when, exp, "after-change")

    for aid in list(world.approvals):
        world.decide_approval(aid, True)
        start = len(world.effects)
        item = {"kind": "webhook", "type": "approval.decided", "webhook_id": f"msg_{run_id}_evt_{aid}",
                "body": {"type": "approval.decided", "data": {"approval_id": aid, "decision": "approved"}}}
        res = await relay_loop.dispatch_webhook(item["body"], item)
        dup = await relay_loop.dispatch_webhook(item["body"], item)
        print("webhook", aid, "->", [t for t, _ in world.effects[start:]], "| duplicate:", dup.get("note"))
        out["steps"].append({"approval": aid, "effects": world.effects[start:], "duplicate": dup})

    out["rows"] = rows
    out["passed"] = sum(r["ok"] for r in rows)
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "eval_frontdoor_fake.json").write_text(json.dumps(out, indent=2, default=str))
    print(f"\n{out['passed']}/{len(rows)} deliveries at the expected end state")


if __name__ == "__main__":
    asyncio.run(main())
