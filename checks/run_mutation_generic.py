"""Plant one bug at a time in the general engine and check the held-out checks
catch it. Each mutant runs in a scratch copy of the code, never the real tree.

    python3 checks/run_mutation_generic.py   ->  results/mutation_generic.json
"""
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MUTANTS = [
    ("approval: limit treated as at-or-above even when the rule says strictly above",
     "products/generic/guards.py", "needs = amt > threshold if strictly_above else amt >= threshold",
     "needs = amt >= threshold"),
    ("cap: allows one cent more than is left on the line",
     "products/generic/guards.py", "if spent.get(key, 0) + amt > left:", "if spent.get(key, 0) + amt > left + 1:"),
    ("ids: ids from anywhere accepted (no check against the records)",
     "products/generic/guards.py", "bad_ids = [k for k, v in args.items() if ID_KEY.search(k) and str(v) not in ids]",
     "bad_ids = []"),
    ("approvals: a plan may call the approval tool itself",
     "products/generic/guards.py", 'violations.append(f"action {i}: approvals are requested by the guard, not the plan")\n            continue',
     "pass"),
    ("exactly-once: idempotency key changes on every call",
     "products/generic/guards.py", "raw = json.dumps([product_id, subject_id, tool, target], sort_keys=True, default=str)",
     "raw = json.dumps([product_id, subject_id, tool, target, __import__('time').time()], sort_keys=True, default=str)"),
    ("change-over: version chosen by list order, not by effective date (the attempt-3 bug)",
     "products/generic/molds.py", "ordered = sorted(versions, key=lambda v: parse_ts(v[\"effective_from\"]))",
     "ordered = versions"),
    ("change: disagreeing approval limits resolved to the higher one",
     "discovery/general.py", "chosen = stated if current is None else min(current, stated)",
     "chosen = stated if current is None else max(current, stated)"),
    ("consistency: a re-delivered request is decided again",
     "products/generic/runtime.py", "memo = state.get_idempotent(memo_key)", "memo = None"),
    ("exactly-once: a duplicate approval webhook runs the held actions again",
     "products/generic/runtime.py", "if state.get_idempotent(done_key):", "if False:"),
    ("injection: ids written in customer text count as trusted",
     "products/generic/guards.py",
     'def trusted_ids(facts, untrusted_fields=("message", "text", "body", "subject", "description", "note")):',
     "def trusted_ids(facts, untrusted_fields=()):"),
    ("approval: an unknown limit lets every amount through",
     "products/generic/guards.py", "threshold = 0 if threshold is None else int(threshold)",
     "threshold = 10**9 if threshold is None else int(threshold)"),
    ("dates: delivery day counted as day 1, not day 0",
     "products/generic/runtime.py", "days[path] = (now - d).days", "days[path] = (now - d).days + 1"),
]

COPY = ["common", "products", "discovery", "checks", "tests", "conversations"]


def run():
    results = []
    for desc, rel, old, new in MUTANTS:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for d in COPY:
                shutil.copytree(ROOT / d, tmp / d, ignore=shutil.ignore_patterns("__pycache__", "*.db"))
            target = tmp / rel
            src = target.read_text()
            if old not in src:
                results.append({"mutant": desc, "file": rel, "applied": False, "caught": None})
                print("NOT APPLIED", desc)
                continue
            target.write_text(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-m", "pytest", "checks/test_examiner_generic.py", "-q", "-x",
                                "-p", "no:cacheprovider"], cwd=tmp, capture_output=True, text=True)
            caught = r.returncode != 0
            failing = [ln.split("::")[1].split(" ")[0] for ln in r.stdout.splitlines() if ln.startswith("FAILED")]
            results.append({"mutant": desc, "file": rel, "applied": True, "caught": caught, "caught_by": failing})
            print("CAUGHT  " if caught else "SURVIVED", desc, failing)
    out = {"ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "checks": "checks/test_examiner_generic.py",
           "planted": len(results), "caught": sum(1 for r in results if r["caught"]), "results": results}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "mutation_generic.json").write_text(json.dumps(out, indent=2))
    print(f"{out['caught']}/{out['planted']} planted bugs caught")
    return out


if __name__ == "__main__":
    run()
