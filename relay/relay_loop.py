"""Main loop: connect to Sim Hours' relay MCP server as a client and serve the
Factory contract front door (describe/submit_order/order_status/deliver) plus
webhooks and health/probe items, over the relay transport.
"""
import asyncio
import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.mcpclient import mcp_session  # noqa: E402
from common import state  # noqa: E402
from frontdoor import contract  # noqa: E402

RAW_LOG = Path(__file__).resolve().parent / "raw_items.jsonl"


def log_raw(obj):
    with open(RAW_LOG, "a") as f:
        f.write(json.dumps(obj, default=str) + "\n")


async def handle_item(item: dict):
    """Dispatch one relay inbox item to the right Factory-contract handler."""
    kind = item.get("kind")
    message_id = item.get("message_id") or item.get("id")
    run_id = item.get("run_id")
    body = item.get("body") or item.get("payload") or item
    try:
        if kind in ("health", "call", "probe"):
            tool = body.get("tool") or item.get("tool")
            args = body.get("arguments") or body.get("args") or item.get("args") or {}
            output = await dispatch_tool(tool, args, run_id)
        elif kind == "webhook":
            output = await dispatch_webhook(body, item)
        else:
            output = {"ok": True, "note": f"unhandled kind {kind}"}
        return message_id, output, None
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        return message_id, None, {"code": "handler_error", "message": str(e)[:500]}


async def dispatch_tool(tool: str, args: dict, run_id: str = None):
    if tool == "describe":
        return contract.describe()
    if tool == "submit_order":
        return await contract.submit_order(args)
    if tool == "order_status":
        return await contract.order_status(args.get("order_id"))
    if tool == "deliver":
        return await contract.deliver(
            args.get("product_id"), args.get("request_id"), args.get("kind"),
            args.get("virtual_now"), args.get("payload", {}), run_id=run_id,
        )
    raise ValueError(f"unknown tool {tool}")


async def dispatch_webhook(body: dict, item: dict = None):
    """App webhooks (approval.decided, refund.settled, ...). An approval the
    general engine requested is routed to it, with its product's world; anything
    else goes to the Halden Trail engine, which keeps its own approval table."""
    import json as _json  # noqa: PLC0415
    from products.halden_trail import app as hal  # noqa: PLC0415

    item = item or {}
    webhook_id = body.get("webhook_id") or item.get("webhook_id") or body.get("id") or item.get("message_id")
    event = body.get("data", body)
    etype = body.get("type") or item.get("type") or event.get("type")
    pending = state.get_idempotent(f"approval:{event.get('approval_id')}") if event.get("approval_id") else None
    if pending:
        product_id = pending["product_id"]
        handler = contract.handler_for(product_id)
        order = state.get_order(product_id) or state.get_live_order_for_product(product_id)
        world = await contract.get_world(product_id, _json.loads(order["world_json"])) if order else None
        return await handler.handle_webhook(webhook_id, etype, event, world=world, product_id=product_id)
    return await hal.handle_webhook(webhook_id, etype, event)


async def poller_loop(session, worker_id: int):
    while True:
        try:
            res = await asyncio.wait_for(session.call_tool("endpoint_inbox_next", {"wait_s": int(os.environ.get("RELAY_WAIT_S", "5"))}), timeout=30)
        except asyncio.TimeoutError:
            print(f"[{time.strftime('%X')}] worker {worker_id} TIMEOUT on inbox_next", flush=True)
            continue
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            await asyncio.sleep(2)
            continue
        text = _first_text(res)
        try:
            data = json.loads(text) if text else {"item": None}
        except ValueError:
            data = {"item": None, "error": text[:300]}
        item = data.get("item") if isinstance(data, dict) else None
        if not item:
            if getattr(res, "isError", False) or (isinstance(data, dict) and data.get("error")):
                # never swallow an inbox error silently (Larkspur attempt 4: no order arrived and the log was empty)
                print(f"[{time.strftime('%X')}] worker {worker_id} inbox error: {str(data)[:300]}", flush=True)
                await asyncio.sleep(2)
            continue
        log_raw({"worker": worker_id, "item": item})
        message_id = item.get("message_id") or item.get("id")
        # Process first, acknowledge alongside: the ack is a full round trip
        # through the relay (~1.5s when it is slow), and a health check must be
        # answered within 5s.
        asyncio.create_task(process_and_reply(session, item))
        asyncio.create_task(_ack(session, worker_id, message_id))


async def _ack(session, worker_id, message_id):
    try:
        await asyncio.wait_for(session.call_tool("endpoint_inbox_ack", {"message_id": message_id}), timeout=15)
    except asyncio.TimeoutError:
        print(f"[{time.strftime('%X')}] worker {worker_id} TIMEOUT on inbox_ack {message_id}", flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


async def process_and_reply(session, item: dict):
    mid_dbg = item.get("message_id") or item.get("id")
    print(f"[{time.strftime('%X')}] start processing {mid_dbg} tool={item.get('tool')}", flush=True)
    try:
        # Sim Hours deadlines (relay log): deliver 120s, submit_order/webhook 10s, health 5s.
        limit = 100 if (item.get("tool") == "deliver" or (item.get("body") or {}).get("tool") == "deliver") else 9
        message_id, output, error = await asyncio.wait_for(handle_item(item), timeout=limit)
    except asyncio.TimeoutError:
        print(f"[{time.strftime('%X')}] TIMEOUT handling {mid_dbg}", flush=True)
        return
    print(f"[{time.strftime('%X')}] done processing {mid_dbg} error={error}", flush=True)
    reply_args = {"message_id": message_id}
    if error:
        reply_args["error"] = error
    else:
        reply_args["output"] = output if isinstance(output, dict) else {"result": output}
    try:
        await asyncio.wait_for(session.call_tool("endpoint_reply", reply_args), timeout=15)
        print(f"[{time.strftime('%X')}] replied {mid_dbg}", flush=True)
    except asyncio.TimeoutError:
        print(f"[{time.strftime('%X')}] TIMEOUT sending reply for {mid_dbg}", flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def _first_text(call_tool_result):
    for c in call_tool_result.content:
        t = getattr(c, "text", None)
        if t is not None:
            return t
    return None


async def worker_supervisor(url, key, worker_id):
    """Each worker gets its OWN mcp_session connection rather than sharing one
    across all pollers. A shared session, called concurrently from several
    worker tasks (poller + its spawned process_and_reply tasks), is what
    produced a real, observed crash: a timeout-driven cancellation in one
    task's call_tool() tore down the shared session's anyio task group from a
    task other than the one that opened it ("cancel scope in a different
    task"), killing every worker at once. One session per worker means a
    hiccup in one worker's connection can no longer take down the others, and
    this loop also reconnects on its own instead of propagating the error up
    and killing the process.
    """
    backoff = 2
    while True:
        try:
            async with mcp_session(url, key) as session:
                print(f"[{time.strftime('%X')}] worker {worker_id} connected", flush=True)
                backoff = 2
                await poller_loop(session, worker_id)
        except Exception as e:  # noqa: BLE001
            print(f"[{time.strftime('%X')}] worker {worker_id} crashed: {e!r}; reconnecting in {backoff}s",
                  flush=True)
            traceback.print_exc()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


async def main():
    state.init_db()
    # Eagerly register the Halden Trail product handler for product_id "halden-trail"
    # (the order's product_id may also default to the order_id; both get registered on submit).
    from products.halden_trail import app as hal  # noqa: PLC0415

    contract.register_product("halden-trail", hal)

    url = os.environ["SIMHOURS_MCP_URL"]
    key = os.environ["SIMHOURS_RELAY_KEY"]

    n_workers = int(os.environ.get("RELAY_POLLERS", "2"))
    print(f"[{time.strftime('%X')}] starting {n_workers} independently-connected poller(s)", flush=True)
    await asyncio.gather(*(worker_supervisor(url, key, i) for i in range(n_workers)))


async def run_forever():
    """Supervisor: a transient relay-connection error (seen in practice as either
    a bare network disconnect, or an anyio 'cancel scope in a different task'
    error when the single shared session hiccups under two concurrent pollers)
    should not take the whole process down and silently stop answering live
    deliveries - reconnect instead of exiting."""
    backoff = 2
    while True:
        try:
            await main()
            return  # main() only returns normally if the gather itself ever finishes
        except Exception as e:  # noqa: BLE001
            print(f"[{time.strftime('%X')}] relay_loop crashed: {e!r}; reconnecting in {backoff}s", flush=True)
            traceback.print_exc()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    asyncio.run(run_forever())
