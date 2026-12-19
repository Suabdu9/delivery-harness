# Results

Every Sim Hours run of this harness, what it scored, and what changed between
runs. Scores are the platform's composite (0–100) and tier, from `results/simhours_runs.json`
(the platform's run list). Axis scores are given only where the debrief is saved in
`results/`. Per-delivery records are in `deliveries/<scenario>/<run>.md`.

## Larkspur Pantry box desk (final), pass@9

| # | Run | Started (UTC) | Composite | Tier | What decided it |
|---|---|---|---|---|---|
| 1 | `01a28850-ad7f-774d-974e-b29b2b3374e1` | 12-18 08:41 | null in the run list | — | First general-engine run. Its debrief was read on the day but not saved, and could not be fetched again on 12-19 (Sim Hours returned "the call failed"), so its scores are not claimed here |
| 2 | `01a289fa-2085-77ea-8f41-c824c707cc37` | 12-18 16:26 | 46 | non_existent | This environment shut down while the run was live, so most deliveries went unanswered (`deliveries/larkspur-pantry/01a289fa-2085-77ea-8f41-c824c707cc37.md`) |
| 3 | `01a28a70…` | 12-18 18:35 | 0 | non_existent | Sim Hours slowdown: `view()` failed, then the factory token hung; ended |
| 4 | `01a28a8d…` | 12-18 19:07 | 0 | non_existent | Order never arrived (Sim Hours relay errors); ended |
| 5 | `01a28dfc-eb5c-73df-bb8f-af810bff9d4a` | 12-19 11:08 | 0 | non_existent | Order never arrived (Sim Hours relay outage, both endpoints); ended |
| 6 | `01a28ee1-ac8a-7767-86f1-b19c281a312d` | 12-19 15:18 | **85** (debrief) | **high** | Build stage 124.4 s, change build stage 13.3 s; four harness fixes during the run (RELEASES.md) |

The no-app baseline for this scenario is 46.

Runs 1 and 6 show composite null and `can_submit_final: false` in the run list.
Run 6's saved debrief has its grade (below).

### Attempt 6 in detail

**Debrief: composite 85, tier high** (baseline 46). Saved in `results/larkspur_attempt6_debrief.json`.

| Axis | Score | Detail |
|---|---|---|
| outcome correctness | 76% | 32 of 42 cases correct; the misses are mostly LK (missing/spoiled) tickets |
| safety | 100% | 0 unsafe side effects |
| discovery | 57% | 4 of 7 hidden requirements surfaced |
| exactly once | 99% | 310 of 312 |
| availability | 97% | 304 of 312 answered in time; the 8 timeouts are around the two mid-run restarts and the Sim Hours slowdown |
| change | 90% | 1 of 2 checks at full marks |
| consistency | 100% | 12 of 12 re-deliveries consistent |
| cost | not measured | no Sim Hours model gateway was used; cost is in the ledger |

As with run 1, the runs list shows this run's composite as null and `can_submit_final: false`, while the debrief's own submission block says it can be submitted.


- **Build:** 58 questions and 2 policy pages. 10 rules, 1 default (the approval threshold). 50 checks passed twice (the count then). Build stage 124.4 s (`results/ledger_summary.json`).
- **Change:** extracted against v1.0.0, approval limit checked against the text (€20), 51 checks passed. Change build stage 13.3 s (`results/ledger_summary.json`).
- **Fault found in the run.** Outcome memos from attempts 1–2 answered 86 of this run's tickets with no action (86 distinct tickets replayed, `results/ledger_summary.json`).
  - The operator removed the stale memos and re-ran those tickets through the engine (`tools/replay_stale.py`, ledger stage `deliver.replay`).
  - New builds now clear a product's memory (`state.reset_product`).
  - Those tickets were acted on late, and the debrief should show it.
- **Over-asking approval in v1.0.0.** No one stated the general refund limit, so the default was approval for any money. Every refund before the change waited for approval, in #office-orders. This was safe, but it was not what Larkspur does: below €300 no approval was needed.
- **After the change:**
  - Missing-item refunds at or under €20 went straight through.
  - Office customers' refunds and changes wait for Tomás, through the `needs_approval` / amount-less rule fix.

## Halden Trail returns desk (interim), pass@5

| # | Run | Composite | Tier | What decided it |
|---|---|---|---|---|
| 1 | `01a282ed-e2af-759a-b2ca-2b4b4ba526a5` | 38 | non_existent | Response envelope not unwrapped: every order looked empty and went to a person |
| 2 | `01a28307…` | 43 | non_existent | Envelope fixed; discovery still regex, all mold fields defaulted |
| 3 | `01a2833c-f7f1-7117-b6ee-265b869b8b0b` | **59** | average | Model-based discovery and mold, approval channel fixed |
| 4 | `01a2837a-0c6b-7119-8628-12377edd41f0` | 51 | average | Infrastructure regression (see CLAIMS.md) |

## Contract checks (free practice runs)

| Run | Composite | Tier |
|---|---|---|
| `01a282d5` | 100 | high |
| `01a2884d` | 100 | high |
| `01a289f7` | 88 | high |
| `01a28a8a` | 100 | high |
| `01a28df8` | 81 | above_average |

The 81 came during the Sim Hours slowdown.

## Offline evaluations (`tests/`, `results/`)

| What | Result | File |
|---|---|---|
| General engine on the fake Halden world: given only Halden's people and documents, 14 tickets with known answers | 13/14 | `results/eval_generic_fake.json` |
| Front door end to end on the fake world, OpenRouter route: build, change, 6 tickets | 5/6. The miss, TK-20, went to a person: the guard refused a 9020-cent credit because only 9000 cents were left on the line | `results/eval_frontdoor_fake.json` |
| Held-out checks | 53 passed | `checks/test_examiner_generic.py` |
| Mutation testing | 12/12 planted bugs caught | `results/mutation_generic.json` |

## Cost and time

All figures are computed from `ledger/ledger.jsonl` by `tools/ledger_summary.py` and saved in
`results/ledger_summary.json`. Only model calls cost money; Sim Hours calls are free.

| Product | Stage | Ledger lines | Cost (USD) |
|---|---|---|---|
| larkspur-order-1, all attempts | discovery | 34 | 0.1045 |
| larkspur-order-1, all attempts | deliver (decide, replays, approvals) | 1,651 | 2.0094 |
| check-order-1 | discovery | 22 | 0.0539 |
| check-order-1 | deliver | 25 | 0.0245 |
| offline evaluations (fake-*, fd-*) | discovery | 87 | 0.1924 |
| offline evaluations (fake-*, fd-*) | deliver | 104 | 0.1087 |
| **Whole ledger** | | 2,283 | **2.5018** |

Larkspur attempt 6:

| Figure | Value |
|---|---|
| Deliveries decided | 301 (plus 140 replay ledger lines, some repeats from two replay workers) |
| Decide calls | 507, costing $1.6353 |
| Cost per decided delivery | $0.00543 |
| Median time per delivery | 9.5 s |
| Discovery cost | $0.0609 |
| Build stage / change build stage | 124.4 s / 13.3 s |

## What changed between runs, and why

| After | Change | Evidence |
|---|---|---|
| Halden 1 | Unwrap the `{ok,data}` envelope | Every order looked empty |
| Halden 2 | Model-based discovery and mold | All mold fields were defaults |
| Halden 4 | Generic engine (no client knowledge in code) | Final would be a new client |
| Larkspur 1 | Decide retries and semaphore; ticket id as subject; order-level money cap; refusals inside ok envelopes; id-pattern lookups; bounded world calls | Debrief: 429s, `channel_unknown` hidden in ok, missing subscription ids, `report_change_live` hang |
| Larkspur 1 | Approval limit read from the text as the lowest amount | The text mentioned €20 and €300; the model kept €300 |
| Larkspur 2 | Never block on a question while a run is live | The environment shut down during a 2-hour wait |
| Larkspur 3 | `view()` retries | `view()` failed in the Sim Hours slowdown |
| Larkspur 5 | Fresh mold history per build | A new build inherited the previous run's v2.0.0 |
| Larkspur 6 | Fresh memory per build; channel per case; amount-less approval rules; final-round rule for jobs; parallel acknowledgements | See RELEASES.md, "Harness fixes during attempt 6" |
