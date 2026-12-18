# The Verified Delivery Harness

A harness that takes a client's request from conversation to a running, checked
app — with AI agents writing the code — then serves that app's live traffic and
ships changes while it runs, with everything validated against the Sim Hours
platform ("Swan").

Built for TRP2 Week 2, against the **Halden Trail** scenario: an automated
returns desk for an outdoor-gear retailer that must follow a 12-rule policy
(R1–R12), approve large refunds with a human, and change its policy same-week
without downtime.

## What's here

```
frontdoor/        Factory contract v1 (describe / submit_order / order_status / deliver)
relay/            Connects OUT to Sim Hours' relay MCP server (no public HTTPS needed)
common/           MCP client, SQLite state, ledger, LLM client (ticket parsing only)
discovery/        Talks to the client's people (ask_person) and derives a "mold"
products/halden_trail/
  app.py          build() / run_checks() / handle_delivery() / handle_webhook()
  policy.py       Pure, deterministic R1–R12 rules engine
  ticket_parser.py  LLM-based field extraction from ticket free text (data only, never instructions)
tests/            13 builder-written regression tests (worked examples + change orders)
checks/           53 independently-authored holdout tests + mutation-testing harness
repos/<product>/  A local git repo per product: mold.json + policy.py, one commit per build/change
ledger/           Append-only JSONL: every stage run, with cost/outcome
deliveries/       One JSON file per Factory `deliver()` call, for audit
conversations/    Logged discovery conversations (ask_person transcript)
```

## How a request becomes a running, checked app

1. **Front door** — a Factory contract v1 MCP server (`frontdoor/contract.py`)
   registered with Sim Hours over the **relay transport** (this sandbox has no
   public inbound HTTPS address, so the harness connects *out* to Sim Hours'
   relay instead of being connected *into*).
2. **Discovery** — on `submit_order`, the harness opens the order's `world`,
   reads the brief, and asks the client's people (Rosa/Tom/Ivy/Sam) the
   questions a human engineer would ask before building anything.
3. **Build** — derives a versioned policy "mold" from discovery, writes the
   deterministic rules engine, snapshots it to a per-product git repo, and
   commits.
4. **Checks (the gate)** — before anything goes live, `run_checks()` runs the
   full test suite (13 worked-example tests + 53 independently-written
   holdout tests) as a subprocess gate. A failing gate blocks deployment.
5. **Deploy** — `mark_build_complete()` for a new product, or
   `report_change_live()` for a same-week policy change (blue-green: the new
   mold gets its own `effective_from` date; old orders keep resolving against
   the old mold version, new tickets resolve against the new one, nothing is
   torn down).
6. **Live traffic** — `deliver()` calls arrive over the relay as
   `ticket.created` events; `handle_delivery()` looks up the order, parses the
   ticket, runs it through the policy engine, and calls the real
   `helpdesk_*` / `payments_*` / `teamchat_*` services — idempotently, with a
   human approval gate above the mold's dollar threshold.

See `DESIGN.md` for why it's built this way, `CLAIMS.md` for what's verified
vs. assumed and the known gaps, and `RESULTS.md` for what actually happened on
the live Halden Trail run.
