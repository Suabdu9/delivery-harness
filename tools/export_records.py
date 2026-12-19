"""Write the per-run delivery records the brief asks for: for each Sim Hours run,
each delivery with its request id, the version that served it, its status and
its time. Output: deliveries/<scenario>/<run_id>.md and .jsonl

    python3 tools/export_records.py runs.json

runs.json is the endpoint_runs list from Sim Hours (run ids, scenarios, start and
close times). Deliveries recorded with a "<run_id>:" prefix are matched by it;
older ones (Halden Trail attempt 1, before the prefix existed) by time window.
"""
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_PREFIX = {"halden-trail": "halden", "larkspur-pantry": "larkspur", "factory-contract-check": "check"}


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def main(runs_path):
    runs = json.load(open(runs_path))["runs"]
    db = sqlite3.connect(ROOT / "data" / "harness.db")
    rows = db.execute("select request_id, product_id, kind, served_by_version, status, summary, created_at "
                      "from deliveries order by created_at").fetchall()
    out_dir = ROOT / "deliveries"
    index = []
    for run in runs:
        rid, scen = run["run_id"], run["scenario_id"]
        start, end = ts(run["started_at"]), ts(run.get("closed_at")) or 1e12
        prefix = PRODUCT_PREFIX.get(scen, "")
        mine = []
        for request_id, product_id, kind, version, status, summary, created in rows:
            if ":" in request_id:
                if request_id.split(":", 1)[0] != rid:
                    continue
                req = request_id.split(":", 1)[1]
            else:
                if not (product_id.startswith(prefix) and start <= created <= end + 120):
                    continue
                req = request_id
            mine.append({"request_id": req, "kind": kind, "served_by_version": version, "status": status,
                         "time_utc": datetime.utcfromtimestamp(created).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "summary": summary})
        d = out_dir / scen
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{rid}.jsonl", "w") as f:
            for m in mine:
                f.write(json.dumps(m) + "\n")
        lines = [f"# {scen} run {rid}", "",
                 f"Started {run['started_at']}, closed {run.get('closed_at')}, composite {run.get('composite')}, "
                 f"tier {run.get('tier')}. {len(mine)} deliveries answered by the harness.", "",
                 "| time (UTC) | request | kind | served by | status | what happened |", "|---|---|---|---|---|---|"]
        for m in mine:
            what = (m["summary"] or "").replace("|", "/").replace("\n", " ")[:160]
            lines.append(f"| {m['time_utc']} | {m['request_id']} | {m['kind']} | {m['served_by_version']} | "
                         f"{m['status']} | {what} |")
        (d / f"{rid}.md").write_text("\n".join(lines) + "\n")
        index.append((scen, rid, run.get("composite"), run.get("tier"), len(mine)))
    idx = ["# Deliveries by run", "", "| scenario | run | composite | tier | deliveries |", "|---|---|---|---|---|"]
    idx += [f"| {s} | [{r}]({s}/{r}.md) | {c} | {t} | {n} |" for s, r, c, t, n in index]
    (out_dir / "README.md").write_text("\n".join(idx) + "\n")
    print("\n".join(idx))


if __name__ == "__main__":
    main(sys.argv[1])
