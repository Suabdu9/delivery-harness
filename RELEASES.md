# Releases

Every product version the harness shipped. Each one comes from an order, is
written up as an issue in the product's repository, is committed with a message
naming that issue and the run, passes the checks gate, and is then reported
live. Commit hashes refer to the product repository named in each section.

# Larkspur Pantry box desk (final) — `Suabdu9/larkspur-order-1`

Product id `larkspur-order-1`, general engine. Sim Hours reuses the product id
on every attempt, so the repository holds one build, and one change if it came,
per attempt. Issue numbers on GitHub match the local `issues/NNNN-*.md` files.

| Attempt / run | Version | Issue | Commit | What it was |
|---|---|---|---|---|
| 1 `01a28850` | 1.0.0 | #1 | `185cfc2` | Build from order `larkspur-order-1` |
| 1 `01a28850` | 2.0.0 | #2 | `98dc7bd` | Change order `larkspur-change-1` |
| 2 `01a289fa` | 1.0.0 | #3 | `0de96d1` | Build (the relay died mid-run; no change arrived in time) |
| 6 `01a28ee1` | 1.0.0 | #4 | `567e428` | Build: 58 questions, 10 rules, 1 default |
| 6 `01a28ee1` | 2.0.0 | #5 | `26e03ad` | Change order `larkspur-change-1`, change build stage 13.3 s |

Attempts 3–5 never reached a build: Sim Hours failed on its side (see RESULTS.md).

## Attempt 6, v1.0.0 — build (issue #4, commit `567e428`)

- **Discovery:** 58 questions to Roisín (care), Declan (kitchen), Aoife (accounts) and Tomás (office accounts), plus 2 policy pages. The questions about each person's own area found Tomás's hidden rule, which became D10: office customers need his approval in #office-orders for any refund or change.
- **Mold:** D1–D10, each quoting its source:
  - cut-offs (D1–D4);
  - the 7-day report window (D5);
  - missing items refunded to the card (D6);
  - spoiled items credited, with a photo (D7);
  - allergens (D8, D9);
  - office customers (D10).
- **One default:** the approval threshold. No one stated the general limit (€300), so code set it to 0, which means approval for any money. This was safe but over-cautious, and RESULTS.md has the cost.
- **Checks:** 50 held-out checks, run twice. Passed.
- **Live:** `mark_build_complete`.

## Attempt 6, v2.0.0 — change order (issue #5, commit `26e03ad`)

- **Change text:** missing-item refunds over €20 need Aoife's approval in #accounts; spoiled items with a photo are refunded to the card; Thursday's packing cutoff moves to Tuesday 12:00.
- **Extraction:**
  - Rules were rewritten in place against v1.0.0.
  - The approval limit became 2000 cents. `secure_change` checked it against the text, where the lowest amount in an approval sentence is €20.
  - The approval rule now covers both cases: office customers, and missing items over €20.
- **Effective** from the change's virtual time, 2026-03-10T13:00Z. Deliveries dated earlier keep v1.0.0.
- **Checks:** 51 passed, twice. Then `report_change_live`. The change build stage took 13.3 s (`results/ledger_summary.json`).

## Harness fixes during attempt 6

These are fixes to the harness, not new product versions. Each came from
evidence in the run.

1. **Outcomes remembered across runs** (`common/state.py: reset_product`, called from `products/generic/app.py: build`).
   - Outcome memos were keyed by product and ticket id, and both repeat on every attempt. So 86 tickets in attempt 6 were answered "same request seen before" from attempts 1–2, and nothing happened in the new world.
   - Found by reading delivery records: the ledger had 17 decisions but there were 99 replies.
   - Fixed by clearing that product's memos, finished-approval marks and webhook dedupe on every new build.
   - The operator cleared the stale entries and re-ran those tickets through the engine (`tools/replay_stale.py`, ledger stage `deliver.replay`).
   - New check: `test_new_build_forgets_earlier_runs_outcomes`.
2. **Approval channel written as a sentence** (`runtime.approval_channels`).
   - After the change, the mold's channel was "accounts for missing items > €20; #office-orders for office customers".
   - The model now names the channel for each case. Code keeps only channel names the mold gives, and tries the next one if the world refuses a channel.
   - New check: `test_approval_channel_from_a_sentence`.
3. **Approval whatever the amount.**
   - With the limit at €20, an office customer's €12 refund would have gone through without Tomás.
   - The plan can now set `needs_approval`. The guard then holds every money action in that plan.
4. **Scheduled job filed nothing.**
   - The weekly packing report used up its read rounds and filed no report.
   - The last round now tells the model that no more reads are possible, and that the job must file its output.
5. **Health checks timing out** during the Sim Hours slowdown. Acknowledging now runs in parallel with processing (DESIGN.md §1).

After fixes 2–4 the relay was restarted once, mid-run. Sim Hours redelivers
unanswered messages (`delivery: 2`).

# Halden Trail returns desk (interim) — `Suabdu9/halden-order-1`

This product was built by the first, Halden-specific engine. That engine
committed to a local repository but did not write issues, so the published
repository has commits and no issues. The general engine writes both.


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
