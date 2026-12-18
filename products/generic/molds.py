"""Versioned molds for a product: data/molds/<product_id>.json, a list of
{"version", "effective_from", "mold", "order_id", "commit"}.

Which version serves a request is decided by effective date, never by list
order: on Halden Trail, a mold appended later but dated earlier shadowed the
live change order for every later ticket (CLAIMS.md, attempt 3).
"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

DIR = Path(__file__).resolve().parents[2] / "data" / "molds"
DIR.mkdir(parents=True, exist_ok=True)


def _path(product_id):
    return DIR / (re.sub(r"[^A-Za-z0-9._-]", "_", product_id) + ".json")


def parse_ts(s):
    if not s:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    s = str(s).replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        dt = datetime.fromisoformat(s[:10])
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load(product_id):
    p = _path(product_id)
    return json.loads(p.read_text()) if p.exists() else []


def save(product_id, versions):
    _path(product_id).write_text(json.dumps(versions, indent=2, default=str))


def archive(product_id, run_id=None):
    """Keep the previous run's versions for the record before a fresh build."""
    p = _path(product_id)
    if p.exists():
        stamp = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        p.rename(p.with_name(p.stem + f".before-{stamp}.json"))


def add(product_id, mold, effective_from, order_id, version=None):
    versions = load(product_id)
    version = version or f"{len(versions) + 1}.0.0"
    versions = [v for v in versions if v["version"] != version]
    versions.append({"version": version, "effective_from": effective_from, "mold": mold, "order_id": order_id})
    save(product_id, versions)
    return version


def set_commit(product_id, version, commit):
    versions = load(product_id)
    for v in versions:
        if v["version"] == version:
            v["commit"] = commit
    save(product_id, versions)


def effective(product_id, virtual_now):
    """The version in force at virtual_now: latest effective_from <= now; before
    the first version takes effect, the first version."""
    versions = load(product_id)
    if not versions:
        return None
    now = parse_ts(virtual_now)
    ordered = sorted(versions, key=lambda v: parse_ts(v["effective_from"]))
    live = [v for v in ordered if parse_ts(v["effective_from"]) <= now]
    return live[-1] if live else ordered[0]
