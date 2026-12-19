"""Cost, time and call counts per product and stage, computed from ledger/ledger.jsonl.

Writes results/ledger_summary.json. RESULTS.md's cost figures are copied from it.
Usage: python3 tools/ledger_summary.py
"""
import collections
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ATTEMPT6 = ("01a28ee1-ac8a-7767-86f1-b19c281a312d", 1797693480, 1797696218)  # run, start, close (epoch)


def main():
    rows = [json.loads(l) for l in open(ROOT / "ledger/ledger.jsonl")]
    by = collections.defaultdict(lambda: {"lines": 0, "cost_usd": 0.0, "seconds": 0.0})
    for e in rows:
        group = e["product_id"]
        if group.startswith(("fake-", "fd-")):
            group = "offline evaluations (fake-*, fd-*)"
        k = f"{group} | {e['stage'].split('.')[0]}"
        by[k]["lines"] += 1
        by[k]["cost_usd"] += e.get("cost_usd") or 0
        by[k]["seconds"] += e.get("seconds") or 0
    _, t0, t1 = ATTEMPT6
    a6 = [e for e in rows if e["product_id"] == "larkspur-order-1" and t0 <= e["ts"] <= t1]
    decide = [e for e in a6 if e["stage"] == "deliver.decide"]
    delivers = [e for e in a6 if e["stage"] == "deliver"]
    disc = [e for e in a6 if e["stage"].startswith("discovery")]
    out = {
        "ledger_lines": len(rows),
        "total_cost_usd": round(sum(e.get("cost_usd") or 0 for e in rows), 4),
        "by_product_stage": {k: {**v, "cost_usd": round(v["cost_usd"], 4), "seconds": round(v["seconds"], 1)}
                             for k, v in sorted(by.items())},
        "larkspur_attempt6": {
            "deliveries_decided": len(delivers),
            "replays": sum(1 for e in a6 if e["stage"] == "deliver.replay"),
            "distinct_tickets_replayed": len({(e.get("notes") or "").split(":")[0] for e in rows
                                              if e["stage"] == "deliver.replay" and t0 <= e["ts"]}),
            "decide_calls": len(decide),
            "decide_cost_usd": round(sum(e.get("cost_usd") or 0 for e in decide), 4),
            "cost_per_decided_delivery_usd": round(sum(e.get("cost_usd") or 0 for e in decide) / max(1, len(delivers)), 5),
            "median_delivery_seconds": sorted(e["seconds"] for e in delivers)[len(delivers) // 2] if delivers else None,
            "discovery_cost_usd": round(sum(e.get("cost_usd") or 0 for e in disc), 4),
            "build_seconds": next((round(e["seconds"], 1) for e in a6 if e["stage"] == "build" and (e.get("notes") or "").startswith("version 1.0.0")), None),
            "change_build_seconds": next((round(e["seconds"], 1) for e in a6 if e["stage"] == "build" and (e.get("notes") or "").startswith("version 2.0.0")), None),
        },
    }
    (ROOT / "results/ledger_summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out["larkspur_attempt6"], indent=1), out["ledger_lines"], out["total_cost_usd"])


if __name__ == "__main__":
    main()
