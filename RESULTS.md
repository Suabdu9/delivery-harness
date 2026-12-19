# Results

Every Sim Hours run of this harness, what it scored, and what changed between
runs. Scores are the platform's composite (0–100) and tier. The axes come from
each run's debrief. Per-delivery records are in `deliveries/<scenario>/<run>.md`.

## Larkspur Pantry box desk (final), pass@9

| # | Run | Started (UTC) | Composite | Tier | What decided it |
|---|---|---|---|---|---|
| 1 | `01a28850-ad7f-774d-974e-b29b2b3374e1` | 12-18 08:41 | **66** (debrief) | average | First general-engine run. Safety full, exactly-once 306/306; availability 195/306 (429s and stuck world calls); discovery 3/7 |
| 2 | `01a289fa-2085-77ea-8f41-c824c707cc37` | 12-18 16:26 | 46 | non_existent | Discovery 5/7, but this environment shut down while the run was live: 47 of 304 answered |
| 3 | `01a28a70…` | 12-18 18:35 | 0 | non_existent | Sim Hours slowdown: `view()` failed, then the factory token hung; ended |
| 4 | `01a28a8d…` | 12-18 19:07 | 0 | non_existent | Order never arrived (Sim Hours relay errors); ended |
| 5 | `01a28dfc-eb5c-73df-bb8f-af810bff9d4a` | 12-19 11:08 | 0 | non_existent | Order never arrived (Sim Hours relay outage, both endpoints); ended |
| 6 | `01a28ee1-ac8a-7767-86f1-b19c281a312d` | 12-19 15:18 | **85** (debrief) | **high** | Build in 126 s, change live in 13 s; four harness fixes during the run (RELEASES.md) |

The no-app baseline for this scenario is 46.

Run 1's debrief reads 66, but the runs list shows its composite as null and
`can_submit_final: false`. This has been raised with staff.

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


- **Build:** 58 questions and 2 policy pages. 10 rules, 1 default (the approval threshold). 50 checks passed twice. Live 126 s after the order.
- **Change:** extracted against v1.0.0, approval limit checked against the text (€20), 51 checks passed. Live 13 s after the order.
- **Fault found in the run.** Outcome memos from attempts 1–2 answered 86 of this run's tickets with no action.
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

| What | Result |
|---|---|
| General engine on the fake Halden world (`eval_generic_fake.py`): the general engine, given only Halden's people and documents, against 14 tickets with known answers | 13/14 |
| Front door end to end on the fake world (`eval_frontdoor_fake.py`), Gemini | 6/6 |
| Same, OpenRouter route | 5/6. The miss is TK-20's holiday window; it went to a person, which is safe |
| Held-out checks (`checks/test_examiner_generic.py`) | 53 passed |
| Mutation testing (`checks/run_mutation_generic.py`) | 12/12 planted bugs caught |

## Cost

From `ledger/ledger.jsonl` (model calls only; Sim Hours calls are free).

| Product | Stage | Calls logged | Cost (USD) |
|---|---|---|---|
| larkspur-order-1, all attempts | discovery | 33 | 0.097 |
| larkspur-order-1, all attempts | deliver | 808 | 0.606 |
| check-order-1 | discovery + deliver | 47 | 0.078 |
| offline evaluations (fake-*, fd-*) | all | ~240 | 0.31 |
| **Everything** | | 1,433 ledger lines | **≈ 1.09** |

A Larkspur delivery costs about $0.001–0.002 on the decide route
(gemini-3-flash-preview on OpenRouter). Discovery for one build costs about
$0.03.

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
