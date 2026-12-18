"""Append-only JSONL ledger of every stage run: product, stage, harness, model, tokens, cost, time, outcome, commit."""
import json
import time
from pathlib import Path

LEDGER_PATH = Path(__file__).resolve().parent.parent / "ledger" / "ledger.jsonl"
LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)


def record(product_id, stage, harness="claude-code-session", model="n/a", tokens=0, cost_usd=0.0,
           seconds=0.0, outcome="ok", commit=None, notes=None):
    entry = {
        "ts": time.time(),
        "product_id": product_id,
        "stage": stage,
        "harness": harness,
        "model": model,
        "tokens": tokens,
        "cost_usd": cost_usd,
        "seconds": seconds,
        "outcome": outcome,
        "commit": commit,
        "notes": notes,
    }
    with open(LEDGER_PATH, "a") as f:
        f.write(json.dumps(entry) + "\n")
    return entry


def total_cost(since_ts=None):
    """Sum of cost_usd over the ledger (optionally since a timestamp): the
    model-budget check in common/llm.py reads this."""
    total = 0.0
    if not LEDGER_PATH.exists():
        return 0.0
    with open(LEDGER_PATH) as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if since_ts and e.get("ts", 0) < since_ts:
                continue
            total += float(e.get("cost_usd") or 0)
    return total
