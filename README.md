# The Verified Delivery Harness

A harness that takes a client's order through conversation to a live, checked
app, serves that app's traffic, and ships the client's changes while it runs.
It is tested against Sim Hours ("Swan").

It has been run on two clients:

- **Halden Trail**, an outdoor-gear returns desk (the interim). It used the first, Halden-specific engine.
- **Larkspur Pantry**, a meal-box subscription desk (the final). It used the **general engine**, which knows nothing about Larkspur in advance.

The general engine learns each client's rules by talking to the client's
people. It writes those rules down as a versioned **mold** and checks every
action a model proposes against that mold and the live records before anything
touches money.

## Submission (Week 2, Final 3: the code)

| What | Link |
|---|---|
| Harness repository (this one) | https://github.com/Suabdu9/delivery-harness |
| Product repository, Friday's client (Larkspur Pantry) | https://github.com/Suabdu9/larkspur-order-1 (issues #1–#5; commits in RELEASES.md) |
| Product repository, Halden Trail | https://github.com/Suabdu9/halden-order-1 |
| Checks | No separate repository: `checks/` in this repository (see DESIGN.md and CLAIMS.md) |
| Submitted Sim Hours run (Larkspur) | `01a28ee1-ac8a-7767-86f1-b19c281a312d`, composite 85, tier high (RESULTS.md) |
| Final commit | The commit this submission's link points to (the latest commit on `main` at the deadline) |

## Where to read next

| File | What it holds |
|---|---|
| `DESIGN.md` | How the harness is built, and why |
| `RELEASES.md` | Every product version: the order, its issue, its commit, the checks, and how it went live |
| `RESULTS.md` | Every Sim Hours run, with scores, debriefs, costs and what changed between runs |
| `CLAIMS.md` | What is verified, the evidence for it, and the known gaps |
| `ledger/ledger.jsonl` | Append-only record of every stage: time, model, cost, outcome |
| `conversations/` | Every discovery conversation: each question, who was asked, why, and the answer |
| `deliveries/` | Every delivery, per run (`deliveries/<scenario>/<run>.md` and `.jsonl`) |

## Layout

```
frontdoor/contract.py   Factory contract v1: describe / submit_order / order_status / deliver
relay/relay_loop.py     Connects out to the Sim Hours relay; workers, timeouts, webhook routing
common/
  llm.py, routing.py    Model client and the routing table (which model does which job, with fallbacks)
  world.py              World MCP client (bounded calls, one-shot retry for build/change reports)
  envelope.py           Reads the {ok,data,error} envelope, including refusals inside ok envelopes
  ledger.py, state.py   Ledger and idempotency store (SQLite)
  publish.py            Creates the product repo, opens its issues, pushes its commits
discovery/general.py    Talks to the client's people and extracts the mold
products/generic/
  app.py                build / run_checks / handle_delivery / handle_webhook
  runtime.py            Per delivery: gather, derive, decide, check, act, remember
  guards.py             The checks every proposed action must pass
  molds.py              Versioned molds, chosen by effective date (blue-green)
products/halden_trail/  The interim's Halden-specific engine (kept so its runs can be reproduced)
checks/                 Held-out checks (53 for the general engine) and mutation testing (12/12 planted bugs caught)
tests/                  Fake worlds and offline evaluations
tools/                  Exports per-run delivery records; republishes product repos
repos/<product>/        Each product's own repository (also pushed to GitHub, see below)
```

## How an order becomes a running app

1. **Order.** `submit_order` arrives over the relay. The front door answers within the 10-second limit and starts the build in the background.
2. **Discovery.** The harness opens the client's practice copy and reads its documents and tool schemas. It then asks the client's people questions, with a budget of 58 of the 60 allowed:
   - the suggested questions;
   - each person's own area ("What must never happen with office accounts?");
   - a sweep of topics the documents raise;
   - follow-ups on vague answers;
   - questions written for each person's role.
3. **Mold.** One model call turns the conversation into rules. Each rule cites the person and answer it came from. Code then marks anything without a source as a default, and fills missing approval rules with the safe value: approval for any amount.
4. **Issue and commit.** The harness writes the build as an issue in the product repo and commits the mold, its readable form (`MOLD.md`), the engine code and the conversation. The commit message names the issue and the run.
5. **Checks gate.** The held-out checks (53 now; 50 at attempt 6's build) run twice. A failure blocks going live.
6. **Live.** `mark_build_complete`. Each delivery then runs through `runtime.py` under the mold version in force at that delivery's time.
7. **Change orders.** These go through the same path: re-extract the affected rules, cross-check the approval limit against the change text (the lower limit wins), open an issue, commit, run the checks, then `report_change_live`. The new mold version takes effect at the change's time, and older deliveries keep their version.

## Product repositories

The harness creates each product's repository under its own GitHub token, opens
the build and change issues, and pushes the commits. Product repositories:

- `Suabdu9/larkspur-order-1` (final)
- `Suabdu9/halden-order-1` (interim)
- `Suabdu9/check-order-1` (contract-check practice product)

This sandbox can only create private repositories, so the owner switches them to public on GitHub.

## Running it

```
set -a; source secrets/sim_hours.env; source secrets/openrouter.env; source secrets/github.env; set +a
python3 relay/relay_loop.py                   # serve the endpoint
python3 -m pytest checks/test_examiner_generic.py   # held-out checks
python3 checks/run_mutation_generic.py        # mutation testing
python3 tools/export_records.py               # per-run delivery records
```

Secrets live only in `secrets/` (gitignored, mode 600). Staged files are scanned
for key patterns before every commit.
