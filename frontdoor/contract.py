"""Factory contract v1 front door: describe, submit_order, order_status, deliver.

This module holds the state machine and dispatch; the actual per-product decision
logic lives in harness.products.<product_id>.app (a "product handler").
"""
import asyncio
import time
import traceback

from common import state, ledger
from common.world import World

HARNESS_NAME = "delivery-harness"
HARNESS_VERSION = "0.2.0"

# product_id -> module exposing: async def handle_delivery(world, payload, virtual_now, kind) -> (status, summary)
#              and: async def build(order, world) -> release dict (version, notes, ...)
PRODUCT_HANDLERS = {}

# product_id -> World: one persistent MCP connection pair (factory/app token) per
# product, reused across the whole build + shift instead of reconnecting per call.
_WORLD_CACHE = {}


def register_product(product_id, handler_module):
    PRODUCT_HANDLERS[product_id] = handler_module


# product_id -> engine name, persisted so a restart re-attaches the same engine
# (previously every unknown product fell back to Halden Trail's).
import json as _json  # noqa: E402
import os as _os  # noqa: E402
from pathlib import Path as _Path  # noqa: E402

_ENGINES_FILE = _Path(__file__).resolve().parents[1] / "data" / "product_engines.json"


def _engines():
    try:
        return _json.loads(_ENGINES_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _load_engine(name):
    if name == "halden_trail":
        from products.halden_trail import app as mod  # noqa: PLC0415
    else:
        from products.generic import app as mod  # noqa: PLC0415
    return mod


def set_engine(product_id, name):
    e = _engines()
    e[product_id] = name
    _ENGINES_FILE.parent.mkdir(parents=True, exist_ok=True)
    _ENGINES_FILE.write_text(_json.dumps(e, indent=2))
    register_product(product_id, _load_engine(name))


def handler_for(product_id):
    if product_id in PRODUCT_HANDLERS:
        return PRODUCT_HANDLERS[product_id]
    name = _engines().get(product_id)
    if name:
        register_product(product_id, _load_engine(name))
        return PRODUCT_HANDLERS[product_id]
    return None


async def choose_engine(product_id, world):
    """Halden Trail keeps its tested deterministic engine; every other client
    gets the general one. HARNESS_ENGINE=generic forces the general engine."""
    forced = _os.environ.get("HARNESS_ENGINE")
    name = forced if forced in ("generic", "halden_trail") else None
    if not name:
        try:
            brief = await world.view()
            sid = ((brief.get("data") or brief).get("scenario") or {}).get("id", "")
        except Exception:  # noqa: BLE001
            sid = ""
        name = "halden_trail" if sid.startswith("halden-trail") else "generic"
    set_engine(product_id, name)
    ledger.record(product_id, "route", outcome=name, notes=f"engine chosen for {product_id}")
    return PRODUCT_HANDLERS[product_id]


async def get_world(product_id: str, world_dict: dict) -> World:
    old = _WORLD_CACHE.get(product_id)
    if old is not None and old.mcp_url == world_dict.get("mcp_url") and old.factory_token == world_dict.get("factory_token"):
        return old
    # Tokens differ (a fresh run reusing the same product_id, e.g. a new agent
    # attempt) - swap in a brand-new World immediately rather than awaiting the
    # old one's close() on this request's critical path. The old session's MCP
    # task group was opened by a different asyncio Task than the one handling
    # *this* delivery, so awaiting its close here can hang (anyio cancel-scope
    # cross-task exit) instead of raising promptly. Close it in the background
    # and don't let that block serving the live ticket.
    if old is not None:
        asyncio.create_task(_close_quietly(old))
    w = World(world_dict)
    _WORLD_CACHE[product_id] = w
    return w


async def _close_quietly(world: World):
    try:
        await asyncio.wait_for(world.close(), timeout=5)
    except Exception:  # noqa: BLE001
        pass


def describe():
    return {
        "contract_version": "1",
        "name": HARNESS_NAME,
        "version": HARNESS_VERSION,
        "harnesses": ["claude-code-session"],
        "models": sorted({m for r in __import__("common.routing", fromlist=["ROUTES"]).ROUTES.values()
                          for chain in r.values() for m in chain}),
    }


async def submit_order(order: dict):
    import json

    order_id = order["order_id"]
    existing = state.get_order(order_id)
    # Idempotent only *within* the same run: Sim Hours' idempotency check retries
    # submit_order for the same run and expects the exact same answer back. But
    # the same order_id can also be resubmitted under a brand-new run_id (a fresh
    # agent attempt on the same assignment) - that must NOT be treated as a cached
    # retry, because it carries fresh world tokens (factory_token/app_token) scoped
    # to the new run; replaying the old cached response would leave deliver() using
    # a different run's (expired/foreign) tokens for every subsequent service call.
    if existing and existing.get("run_id") == order.get("run_id"):
        if existing.get("submit_response_json"):
            return json.loads(existing["submit_response_json"])
        return {"accepted": True, "product_id": existing.get("product_id")}

    product_id = order.get("product_id") or order_id
    response = {"accepted": True, "product_id": product_id}
    state.upsert_order(
        order_id=order_id,
        run_id=order.get("run_id"),
        kind=order.get("kind", "new_product"),
        product_id=product_id,
        client_name=order.get("client_name"),
        request_text=order.get("request_text"),
        world_json=json.dumps(order.get("world", {})),
        virtual_now=order.get("virtual_now"),
        state="queued",
        stage="queued",
        note=None,
        release_version=None,
        submit_response_json=json.dumps(response),
    )
    ledger.record(product_id, "submit_order", outcome="accepted", notes=f"order {order_id} kind={order.get('kind')}")

    # Kick off the build pipeline in the background; submit_order must answer fast.
    asyncio.create_task(_run_pipeline(order_id))

    return response


async def order_status(order_id: str):
    row = state.get_order(order_id)
    if not row:
        return {"state": "failed", "note": "unknown order_id"}
    out = {"state": row["state"]}
    if row.get("stage"):
        out["stage"] = row["stage"]
    if row.get("note"):
        out["note"] = row["note"]
    if row.get("release_version"):
        out["release"] = row["release_version"]
    return out


async def deliver(product_id: str, request_id: str, kind: str, virtual_now: str, payload: dict, run_id: str = None):
    # The *request_id* Sim Hours sends (e.g. "TK-121") is only guaranteed unique
    # within one run - a fresh agent attempt can and does reuse the same ticket
    # ids. Dedupe on (run_id, request_id) so a new run's ticket never silently
    # replays a *different* run's cached (possibly pre-fix, wrong) result; the
    # bare request_id is still what's echoed back in the result payload.
    dedupe_key = f"{run_id}:{request_id}" if run_id else request_id
    existing = state.get_delivery(dedupe_key)
    if existing:
        import json

        return json.loads(existing["result_json"])

    handler_for(product_id)   # re-attach the persisted engine after a restart

    release = state.get_live_release(product_id)
    if not release:
        result = {"request_id": request_id, "status": "rejected", "summary": "no live release for this product"}
        state.record_delivery(dedupe_key, product_id, kind, None, result["status"], result["summary"], payload, result)
        return result

    order = state.get_order(product_id) or state.get_live_order_for_product(product_id)
    handler = PRODUCT_HANDLERS.get(product_id)
    if not handler:
        result = {"request_id": request_id, "status": "rejected", "summary": "no handler registered for product"}
        state.record_delivery(dedupe_key, product_id, kind, release["version"], result["status"], result["summary"], payload, result)
        return result

    world = await get_world(product_id, __import__("json").loads(order["world_json"])) if order else None
    served_by = release["version"]
    try:
        if getattr(handler, "ACCEPTS_CONTEXT", False):
            out = await handler.handle_delivery(world, payload, virtual_now, kind,
                                                product_id=product_id, request_id=request_id)
            status, summary = out[0], out[1]
            if len(out) > 2 and out[2]:
                served_by = out[2]   # the version whose rules decided it, by the request's own time
        else:
            status, summary = await handler.handle_delivery(world, payload, virtual_now, kind)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        status, summary = "rejected", f"handler error: {e}"

    result = {"request_id": request_id, "status": status, "served_by_version": served_by}
    if summary:
        result["summary"] = summary[:2000]
    state.record_delivery(dedupe_key, product_id, kind, served_by, status, summary, payload, result)
    return result


async def _run_pipeline(order_id: str):
    row = state.get_order(order_id)
    product_id = row["product_id"]
    world = await get_world(product_id, __import__("json").loads(row["world_json"]))
    kind = row["kind"]

    try:
        state.upsert_order(order_id=order_id, state="discovering", stage="discovery")
        t0 = time.time()

        handler = handler_for(product_id)
        if handler is None or kind != "change":
            handler = await choose_engine(product_id, world)
        row = dict(row, order_id=order_id)

        state.upsert_order(order_id=order_id, state="building", stage="build")
        release = await handler.build(row, world, kind)
        ledger.record(product_id, "build", outcome="ok", seconds=time.time() - t0, commit=release.get("commit_sha"))

        state.upsert_order(order_id=order_id, state="testing", stage="test")
        ok, note = await handler.run_checks(release)
        ledger.record(product_id, "evaluate", outcome="ok" if ok else "failed", notes=note)
        if not ok:
            state.upsert_order(order_id=order_id, state="failed", stage="test", note=note)
            return

        state.upsert_order(order_id=order_id, state="deploying", stage="deploy")
        state.add_release(product_id, release["version"], order_id, release.get("repo_url"), release.get("commit_sha"),
                           release.get("notes"), live=True)

        if kind == "change":
            # before reporting: requests timed after the change already use the new
            # mold by effective date; this tells Sim Hours the switch is live
            await world.report_change_live(order_id, release["version"], release.get("commit_sha"))
            ledger.record(product_id, "deploy", outcome="live", notes="change reported live")
        else:
            await world.mark_build_complete(order_id, {
                "version": release["version"],
                "product_id": product_id,
                "repo_url": release.get("repo_url"),
                "commit_sha": release.get("commit_sha"),
                "notes": release.get("notes"),
            })
            ledger.record(product_id, "deploy", outcome="live", notes="build marked complete")

        state.upsert_order(order_id=order_id, state="live", stage="live", release_version=release["version"])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        state.upsert_order(order_id=order_id, state="failed", stage=row.get("stage", "unknown"), note=str(e))
        ledger.record(product_id, "pipeline", outcome="failed", notes=str(e))
