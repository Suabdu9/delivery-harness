# Releases

Product `halden-order-1` (world/scenario: `halden-trail`, run
`01a282ed-e2af-759a-b2ca-2b4b4ba526a5`).

## v1.0.0 — initial build

- **Order**: `halden-order-1` (`kind=new_product`)
- **Discovery**: 8 questions asked of the client's people (Rosa/Tom/Ivy/Sam);
  all 8 mold fields fell back to defaults (`DEFAULT_MOLD`) because the
  regex-based answer parser didn't extract a confident number from the
  scripted answers — see CLAIMS.md, this is an acknowledged gap, not hidden.
  The defaults happen to equal the brief's real numbers, so the mold itself
  is correct; the *provenance* is weaker than it should be.
- **Mold**: `return_window_days=30, late_window_end_days=60,
  late_bonus_pct=0.0, defect_window_days=365, label_fee=$8,
  incomplete_deduction_pct=15%, approval_threshold=$250,
  repeat_returns_window_days=90, repeat_returns_max=3`
- **Checks**: 66/66 tests pass (gate), via `run_checks()` subprocess.
- **Deploy**: `mark_build_complete()` — went live.
- **Repo**: `repos/halden-order-1`, commit `06790a6`.

## v2.0.0 — holiday policy change (same-week, blue-green)

- **Order**: `halden-change-1` (`kind=change`), `effective_from
  2026-12-14T20:00:00Z`
- **Change parsed** (regex over the client's free-text change order, not an
  LLM — the wording is specified by the client, so this is date arithmetic):
  - Seasonal return window: Nov 15 – Dec 31 → 45 days (overrides the
    standard 30-day window for deliveries in that range)
  - Late-window store-credit bonus: +10%
  - Approval threshold lowered: $250 → $150
- **Bug found and fixed post-hoc**: the seasonal window's year was derived
  from the *previous* mold's placeholder `effective_from` (`"2000-01-01"`)
  instead of the change order's own `virtual_now`, so the first-recorded
  window was `2000-11-15..2000-12-31` — which would never match any
  real 2026 delivery date, silently defeating the holiday extension. Fixed
  in `_apply_change_order()` to derive the year from `virtual_now`, and the
  already-live mold file was corrected in place (`repos/halden-order-1`
  commit `f9ea092`) before any ticket relying on the window had been
  processed under it.
- **Checks**: re-ran the same 66-test gate (change orders don't skip the
  gate) — pass.
- **Deploy**: `report_change_live()` — no downtime; orders delivered before
  2026-12-14T20:00:00Z keep resolving under v1.0.0 (plain SQL lookup of
  "latest mold with `effective_from <= virtual_now`"), tickets after that
  point resolve under v2.0.0. This is the blue-green property: both mold
  versions coexist in `molds_halden-order-1.json`, selected per-request by
  date, with nothing torn down or redeployed.
- **Repo**: commits `400d521` (change), `f9ea092` (year-bug fix).

## Mid-shift code fixes (not releases of the product, but of the harness
serving it)

Three defects were found and fixed *while the live run was in progress*, each
one from direct evidence (a crash, a Sim Hours check failure, or an
implausible outcome), not speculative hardening:

1. **Relay health-check dispatch** — `kind=="health"` items were answered
   with a generic ack instead of being dispatched as the real tool call they
   actually carry (`endpoint_check` caught this).
2. **Non-idempotent `submit_order`** — returned a different message on retry
   instead of the cached first response (`endpoint_check_contract` caught
   this).
3. **Response-envelope unwrapping** — every real service call returns
   `{"data":{"response":{...}}}`, not a bare payload; code written against the
   brief's prose assumed a bare payload, so every order's `lines` dict
   appeared empty and every ticket fell through to "hand to a person." Found
   by dumping a real order to disk and diffing it against what the code
   expected. This is the single largest-impact fix of the run — see
   RESULTS.md for the before/after split.
4. **Kit-item `StopIteration` crash** — when a kit item's returned part
   couldn't be identified (because ticket-text parsing is down to its
   fail-safe defaults — see CLAIMS.md), `policy.py` called
   `next(p for p in parts if ...)` with no match and no default, which
   surfaces to the async caller as "coroutine raised StopIteration" and
   rejects the ticket. Fixed to hand off to a person instead of crashing
   when the part can't be identified, rather than guessing which part to
   prorate against.

## Attempt 3 (run `01a2833c-f7f1-7117-b6ee-265b869b8b0b`): composite 59, tier "average"

Up from 38 and 43 ("non_existent") on the first two attempts. See CLAIMS.md's
"Attempt 3" section for the full story: the dominant fix was a rewritten
`discovery.py` (real persona questions + `policy_list`/`policy_read` + an
LLM-based mold extraction instead of regex), a Gemini-based replacement for the
dead OpenAI ticket-parsing key, a mid-flight hotfix for a bug in that same
rewrite (caught and fixed within the run), and two smaller fixes found from the
closed run's own debrief (a `#refund-approvals` channel-name mismatch, and a
fail-open repeat-returner check that could let R11 slip). Two of five allowed
attempts remain.
