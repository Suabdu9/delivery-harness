"""Operator recovery: re-decide deliveries a run answered from an earlier run's memo.

Usage: python3 tools/replay_stale.py <run_id> <run_start_epoch> [--dry]

The general engine remembered outcomes under outcome:{product}:{version}:{kind}:{subject}.
A new run of the same product reuses ticket ids and starts again at version 1.0.0,
so a ticket first seen in this run could be answered "same request seen before"
from an earlier run's memo, with no action taken in this run's world. This finds
those deliveries and runs them through the engine again, after the stale memos
have been removed. Each replay is written to the ledger as stage deliver.replay.
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common import ledger, state  # noqa: E402
from frontdoor.contract import get_world, handler_for, PRODUCT_HANDLERS  # noqa: E402


def stale_items(run_id, start):
    items = [json.loads(l)["item"] for l in open("relay/raw_items.jsonl")]
    items = [i for i in items if i.get("run_id") == run_id and i.get("tool") == "deliver"]
    acted = set()
    for l in open("ledger/ledger.jsonl"):
        e = json.loads(l)
        if e["stage"] in ("deliver", "deliver.replay") and e["ts"] >= start:
            acted.add((e.get("notes") or "").split(":")[0])
    out, seen = [], set()
    for i in items:
        a = i["args"]
        rec = state.get_delivery(f"{run_id}:{a['request_id']}")
        if not rec or "seen before" not in (rec["summary"] or ""):
            continue
        subject = a["payload"].get("ticket_id") or a["request_id"]
        if subject in acted or subject in seen:
            continue
        seen.add(subject)
        out.append(a)
    return out


async def main(run_id, start, dry):
    todo = stale_items(run_id, start)
    if "--reverse" in sys.argv:
        todo = todo[::-1]   # a second worker from the other end; memos stop overlap
    print(f"{len(todo)} deliveries to re-decide:", [a["request_id"] for a in todo])
    if dry or not todo:
        return
    product_id = todo[0]["product_id"]
    handler_for(product_id)
    handler = PRODUCT_HANDLERS[product_id]
    order = state.get_order(product_id) or state.get_live_order_for_product(product_id)
    world = await get_world(product_id, json.loads(order["world_json"]))
    # Sequential, in this one task: an MCP session is bound to the asyncio task
    # that opened it, so sharing one across gathered tasks cancels it.
    for a in todo:
        try:
            out = await asyncio.wait_for(handler.handle_delivery(
                world, a["payload"], a["virtual_now"], a["kind"],
                product_id=product_id, request_id=a["request_id"]), timeout=150)
            ledger.record(product_id, "deliver.replay", outcome=out[0],
                          notes=f"{a['request_id']}: operator replay (stale memo from an earlier run): {out[1][:300]}")
            print(a["request_id"], out[0], out[1][:140], flush=True)
        except Exception as e:  # noqa: BLE001
            print(a["request_id"], "FAILED", repr(e)[:200], flush=True)



if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], float(sys.argv[2]), "--dry" in sys.argv))
