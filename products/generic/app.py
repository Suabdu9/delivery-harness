"""The general product: what the front door calls for any client that is not
Halden Trail.

  build(order, world, kind)  - new_product: discovery -> mold 1.0.0;
                               change: the change text applied to the live
                               mold -> next version, effective at the change
                               order's time (blue-green: earlier requests keep
                               the old version, later ones get the new one).
                               Each build writes an issue, the mold and the app
                               code into the product repository and commits,
                               naming the issue and the Sim Hours run.
  run_checks(release)        - the gate: held-out checks in checks/, which the
                               build never reads.
  handle_delivery(...)       - products/generic/runtime.py
  handle_webhook(...)        - approval decisions and settlements.
"""
import asyncio
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from common import ledger, publish, state
from discovery import general
from products.generic import molds, runtime

ROOT = Path(__file__).resolve().parents[2]
ACCEPTS_CONTEXT = True     # front door passes product_id and request_id


async def build(order, world, kind):
    product_id = order["product_id"]
    order_id = order["order_id"]
    run_id = order.get("run_id")
    t0 = time.time()
    if kind != "change":
        mold, log = await general.run(world, order_id, order.get("request_text") or "", product_id)
        mold["documents"] = log.get("docs") or {}
        mold["interview"] = _interview_lines(log)
        # A new product order starts a fresh version history. Sim Hours reuses the
        # product id across attempts, and a previous run's change-order version
        # (dated at that run's change time) would otherwise switch this run onto
        # old rules mid-shift before its own change arrives.
        old_versions = molds.load(product_id)
        if old_versions:
            molds.archive(product_id, run_id)
        molds.save(product_id, [])
        # ...and fresh memory. Outcome memos, "approval already acted on" marks
        # and webhook dedupe are keyed by product and ticket id, and a new run
        # reuses both: in Larkspur attempt 6, 86 tickets were answered "same
        # request seen before" from attempts 1-2 and nothing was done in the new
        # world until the operator cleared them and replayed the tickets.
        cleared = state.reset_product(product_id)
        ledger.record(product_id, "build.reset", outcome="ok", notes=f"cleared {cleared} remembered outcomes from earlier runs")
        version = molds.add(product_id, mold, "1970-01-01T00:00:00Z", order_id, version="1.0.0")
        title = f"Build {mold.get('client') or product_id} app from order {order_id}"
        body = _issue_body_new(order, mold, log)
    else:
        live = molds.effective(product_id, "9999-12-31T00:00:00Z")
        base = dict((live or {}).get("mold") or {})
        stub = {"qa": [], "order_id": order_id}
        base_docs = base.get("documents") or {}
        docs_text = "\n\n".join(f"[doc:{k}]\n{v}" for k, v in base_docs.items())
        change_text = order.get("request_text") or ""
        base_core = {k: v for k, v in base.items() if k not in ("documents", "interview", "defaults")}
        # Off the event loop: live deliveries keep being served during the switch.
        mold = await asyncio.to_thread(general.extract_mold, stub, "", docs_text, change_text, product_id,
                                       base_core, change_text)
        mold = general.secure_change(base_core, mold, change_text)
        mold["documents"] = base_docs
        mold["interview"] = base.get("interview") or []
        mold["change_orders"] = (base.get("change_orders") or []) + [
            {"order_id": order_id, "text": order.get("request_text"), "effective_from": order.get("virtual_now")}]
        effective_from = order.get("virtual_now") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        version = molds.add(product_id, mold, effective_from, order_id)
        general.save_log(order_id, {"order_id": order_id, "product_id": product_id, "kind": "change",
                                    "change_text": order.get("request_text"), "base_version": (live or {}).get("version"),
                                    "mold": mold, "effective_from": effective_from})
        title = f"Change order {order_id}: ship as version {version}"
        body = _issue_body_change(order, live, mold)
    issue = _write_issue(product_id, title, body)
    notes = f"{title} (issue {issue}, run {run_id})"
    commit = _commit(product_id, version, notes)
    molds.set_commit(product_id, version, commit)
    ledger.record(product_id, "build", seconds=time.time() - t0, commit=commit,
                  notes=f"version {version}; {len(mold.get('rules') or [])} rules; "
                        f"{len(mold.get('defaults') or [])} defaults; issue {issue}")
    return {"version": version, "notes": notes, "commit_sha": commit, "repo_url": _repo_url(product_id)}


def _interview_lines(log):
    seen, out = set(), []
    for q in log.get("qa") or []:
        a = q.get("answer")
        if not a or a in seen:
            continue
        seen.add(a)
        out.append(f"[{q['persona']}] Q: {q['question']} A: {a}")
    return out


def _issue_body_new(order, mold, log):
    lines = [f"Order {order['order_id']} (run {order.get('run_id')}), received {order.get('virtual_now')}.", "",
             "## Client's words", order.get("request_text") or "", "",
             f"## Discovery: {log.get('questions_asked')} questions, {len(log.get('docs') or {})} document pages",
             "## Rules", *[f"- {r.get('id')}: {r.get('text')} — {r.get('source')}" for r in mold.get("rules") or []],
             "", "## Defaults (no quote behind them)", *([f"- {d}" for d in mold.get("defaults") or []] or ["- none"]),
             "", "## Unknowns", *([f"- {u}" for u in mold.get("unknowns") or []] or ["- none"])]
    return "\n".join(lines)


def _issue_body_change(order, live, mold):
    return "\n".join([f"Change order {order['order_id']} (run {order.get('run_id')}) at {order.get('virtual_now')}.",
                      f"Replaces version {(live or {}).get('version')} from that time on; earlier requests keep it.",
                      "", "## Change text", order.get("request_text") or "", "",
                      "## Approval after the change", json.dumps(mold.get("approval"), indent=1)])


def _repo(product_id):
    repo = ROOT / "repos" / product_id
    repo.mkdir(parents=True, exist_ok=True)
    if not (repo / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=False)
        subprocess.run(["git", "config", "user.email", "harness@delivery-harness.local"], cwd=repo, check=False)
        subprocess.run(["git", "config", "user.name", "delivery-harness"], cwd=repo, check=False)
        remote = _remote_for(product_id)
        if remote:
            subprocess.run(["git", "remote", "add", "origin", remote], cwd=repo, check=False)
    return repo


def _remote_for(product_id):
    import os
    base = os.environ.get("SIMHOURS_GIT_REMOTE") or os.environ.get("HARNESS_GIT_REMOTE")
    if not base:
        return None
    return base if "{product}" not in base else base.replace("{product}", product_id)


def _repo_url(product_id):
    return _remote_for(product_id) or (publish.repo_url(product_id) if publish.enabled() else None)


def _write_issue(product_id, title, body):
    repo = _repo(product_id)
    d = repo / "issues"
    d.mkdir(exist_ok=True)
    n = len(list(d.glob("*.md"))) + 1
    slug = "".join(c if c.isalnum() else "-" for c in title.lower())[:50].strip("-")
    (d / f"{n:04d}-{slug}.md").write_text(f"# {title}\n\n{body}\n")
    return f"#{n}"


def _commit(product_id, version, message):
    repo = _repo(product_id)
    (repo / "mold.json").write_text(json.dumps(molds.load(product_id), indent=2, default=str))
    _write_mold_md(repo, product_id)
    app_dir = repo / "app"
    app_dir.mkdir(exist_ok=True)
    for f in ("runtime.py", "guards.py", "molds.py"):
        shutil.copy2(Path(__file__).parent / f, app_dir / f)
    conv = repo / "conversations"
    conv.mkdir(exist_ok=True)
    for v in molds.load(product_id):
        src = ROOT / "conversations" / (v["order_id"].replace("/", "_") + ".json")
        if src.exists():
            shutil.copy2(src, conv / src.name)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=False)
    subprocess.run(["git", "commit", "-q", "-m", f"v{version}: {message}"], cwd=repo, check=False)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=False)
    commit = sha.stdout.strip() or None
    if _remote_for(product_id):
        push = subprocess.run(["git", "push", "-q", "origin", "HEAD:main"], cwd=repo, capture_output=True,
                              text=True, check=False)
        ledger.record(product_id, "publish", commit=commit, outcome="ok" if push.returncode == 0 else "failed",
                      notes=(push.stderr or "")[-300:])
    elif publish.enabled():
        # GitHub under the harness's own token: repo, issues and commits made by the harness
        try:
            publish.publish(repo, product_id, f"Built by delivery-harness from Sim Hours order {product_id}")
        except Exception as e:  # noqa: BLE001  (publishing must never block a release)
            ledger.record(product_id, "publish", commit=commit, outcome="failed", notes=str(e)[:300])
    return commit


def _write_mold_md(repo, product_id):
    out = [f"# Mold for {product_id}", ""]
    for v in sorted(molds.load(product_id), key=lambda v: molds.parse_ts(v["effective_from"])):
        m = v["mold"]
        out += [f"## Version {v['version']} — effective from {v['effective_from']} (order {v['order_id']})", ""]
        for r in m.get("rules") or []:
            flag = " **[default]**" if r.get("default") else ""
            out.append(f"- **{r.get('id')}** {r.get('text')}{flag}  \n  _source: {r.get('source') or r.get('reason')}_")
        a = m.get("approval") or {}
        out += ["", f"- **Approval**: above {a.get('threshold_cents')} cents"
                    f"{' (strictly above)' if a.get('strictly_above') else ' (at or above)'} in "
                    f"`{a.get('channel')}`{' **[default]** ' + a.get('reason', '') if a.get('default') else ''}  \n"
                    f"  _source: {a.get('source') or a.get('reason')}_"]
        for p in m.get("parameters") or []:
            out.append(f"- **{p.get('name')}** = {p.get('value')} {p.get('unit') or ''}"
                       f"{' **[default]**' if p.get('default') else ''} — _{p.get('source') or p.get('reason')}_")
        if m.get("defaults"):
            out += ["", "Defaults (no quote behind them): " + ", ".join(m["defaults"])]
        if m.get("unknowns"):
            out += ["", "Unknowns:"] + [f"- {u}" for u in m["unknowns"]]
        out.append("")
    (repo / "MOLD.md").write_text("\n".join(out))


async def run_checks(release):
    """The release gate: held-out checks, run by a separate process. Money
    checks run twice; a release ships only if every run passes."""
    results = []
    for _ in range(2):
        r = subprocess.run([sys.executable, "-m", "pytest", "checks/test_examiner_generic.py", "-q", "-p",
                            "no:cacheprovider"], cwd=ROOT, capture_output=True, text=True)
        results.append(r)
    ok = all(r.returncode == 0 for r in results)
    tail = " | ".join((r.stdout.strip().splitlines() or ["(no output)"])[-1] for r in results)
    return ok, f"held-out checks, 2 runs: {tail}"


async def handle_delivery(world, payload, virtual_now, kind, product_id=None, request_id=None):
    return await runtime.handle(world, payload, virtual_now, kind, product_id, request_id)


async def handle_webhook(webhook_id, etype, event, world=None, product_id=None):
    from common import state
    key = event.get("approval_id") or event.get("refund_id") or webhook_id
    # scoped to the product: ids like AP-9 or a webhook id can recur in a new run
    if state.webhook_seen(f"{product_id}:{webhook_id or etype + ':' + str(key)}", etype, key):
        return {"ok": True, "note": "duplicate webhook ignored"}
    if etype and "approval" in etype and event.get("approval_id"):
        decision = event.get("decision") or event.get("status") or event.get("outcome")
        return await runtime.on_approval(world, event["approval_id"], decision)
    return {"ok": True, "note": f"{etype} acknowledged"}
