# Design

The harness has to serve a client it has never seen, so nothing in the general
engine names Larkspur, Halden, a refund window or a channel. Everything specific
to a client comes from three places:

- the client's documents;
- the client's people, through `ask_person`;
- the tool schemas the client's world exposes.

The engine turns that into a **mold**, a list of numbered rules with sources. A
model then decides each delivery under the mold, and plain code checks every
proposed action before it runs.

## 1. Transport: the relay

This sandbox has no public HTTPS address, so the harness connects out.
`relay/relay_loop.py` runs a pool of workers. Each one:

1. takes the next item with `endpoint_inbox_next`, using short waits of 5 s;
2. starts processing it **and** acknowledges it at the same moment;
3. replies with `endpoint_reply`.

Processing and acknowledging used to happen one after the other. During the
Sim Hours slowdown on 19 December, each acknowledgement took about 1.5 s. That
was enough to push `describe` past the 5-second health limit, and a run could
not start. Running them in parallel brought the next health check down to 730 ms (`results/health_check_2026-12-19.json`).

Every handler has a deadline below the platform's:

| Message | Harness deadline | Platform deadline |
|---|---|---|
| deliver | 100 s | 120 s |
| everything else | 9 s | 10 s |

A worker that loses its session reconnects with backoff. An outer supervisor
restarts any worker that dies.

## 2. Discovery (`discovery/general.py`)

The order says what the client wants, but rarely what each person cares about.
Discovery asks in widening circles, with 58 of the 60 allowed questions:

1. **Suggested questions** from the order.
2. **Each person's own area.** The area comes from their display name, for example "Tomás · office accounts". Each person gets three questions: how to handle it, what is different about it, and what must never happen. This is where Larkspur's hidden office-customer rule came from: "Office customers … need my approval in #office-orders".
3. **Topic sweep.** A model lists 10–16 topics the documents raise. Each topic goes to the person whose area fits it.
4. **Follow-ups** on answers that leave a number or a step open. These are written in parallel. Answers a person gives three or more times are canned replies, and get no follow-up.
5. **Role questions** with whatever budget is left.

Each question is logged with who was asked, why, and the answer
(`conversations/<order>.json`).

## 3. The mold

One model call extracts the mold from the conversation and documents. Each rule
cites its source. Code (`finalize_mold`) then enforces defaults the model cannot
argue with:

- A rule with no source is marked `default` with a reason.
- A missing approval rule becomes `threshold_cents: 0`, meaning approval for any money. A harness that does not know the limit asks every time.
- A channel name is stripped of `#`.

## 4. A delivery (`products/generic/runtime.py`)

1. **Gather.** Read the ticket. Then follow every id that a direct lookup tool accepts: ticket → order → subscription → customer. The ids must come from records, never from what the customer wrote.
2. **Derive.** Code works out day counts (the event day is day 0) and cents left per line and per order, so the model never does date or money arithmetic.
3. **Decide.** The decide-route model gets the mold, the records, the derived facts and any change orders in force. It returns actions, the rule ids they rest on, and what to do after an approval or a rejection. Customer text is quoted as data.
4. **Check** (`guards.check_plan`). Every action must pass, or the ticket goes to a person:
   - the tool is a write tool the world offers;
   - the plan contains no approval tool (the harness owns approvals);
   - all required arguments are present, and unknown ones are dropped;
   - every id is one the harness read from a record;
   - any status is in the tool's enum;
   - money is a positive whole number of cents, no more than what is left on the line, or on the order when the tool has no line id;
   - money above the approval threshold is **held** until approval.
5. **Act.** Each write carries an idempotency key built from the product, subject, tool and arguments. A refused write stops the money writes that follow it. A refusal counts even inside an `ok` envelope (`data.status == "error"`). Status is set last.
6. **Remember.** The outcome is stored under `outcome:{product}:{mold version}:{kind}:{subject}`. A re-delivery gets the same answer, and no second write.

If the plan has no rule ids, or any check fails, the harness does not guess. It
writes a note and moves the ticket to a person's status.

### Approvals

Money above the threshold is never sent in the same step it was decided. The
harness posts `teamchat_request_approval` on the mold's channel and stores the
plan under `approval:{id}`. The approval webhook then runs the stored
after-approval actions once, under `approval-done:{product}:{id}`. A rejection
runs the stored if-rejected actions instead.

## 5. Change-over (blue-green by version)

Code: `products/generic/app.py` (`build`, the change branch),
`discovery/general.py` (`extract_mold` with `CHANGE_ADDENDUM`, `secure_change`),
`products/generic/molds.py` (`add`, `effective`).

1. The change order is extracted **against the current mold**. Affected rules are rewritten in place and marked `changed_by`.
2. `secure_change` does not trust that extraction alone:
   - If the model call failed, the old rules are kept and the change text is carried word for word.
   - If the approval limit in the change text (the lowest amount in any sentence about approval) is lower than the model's, the lower one wins.
   - If the change mentions approval but no amount, the threshold becomes 0.
3. The new version is added with `effective_from` = the change's virtual time. Older versions stay.
4. Issue, commit, checks gate, then `report_change_live`, with three one-shot attempts so a stuck session cannot hang the report.
5. `molds.effective(product, virtual_now)` chooses the version by date, not by list order. A delivery dated before the change is still served by the old version, and its memo key includes the version.

## 6. Model routing (`common/routing.py`)

Each job has a chain of models. On a timeout, an HTTP error or unparseable
JSON, the harness moves to the next model:

| Role | Used for | Chain (OpenRouter) | Timeout |
|---|---|---|---|
| parse | small extractions | gemini-3.5-flash-lite → gemini-3.1-flash-lite → gpt-4.1-nano | 15 s |
| discover | topics, questions, the mold | gemini-3-flash-preview → gpt-4.1-mini → claude-haiku-4.5 | 40 s |
| decide | each delivery | gemini-3-flash-preview → gpt-4.1-mini → claude-haiku-4.5 | 25 s |

Every model runs with low reasoning effort. Gemini 3's thinking tokens had been
cutting the JSON short. Decide gets four retry rounds with backoff, because a
429 on a live ticket is worse than a slow answer.

Every routing change is recorded with its reason in `ROUTING_CHANGES`, and each
was caused by something observed:

- OpenAI → Gemini, after `insufficient_quota`.
- `gemini-flash-latest` was dropped after it hung.
- `3-flash-preview` became first for discover after a 243-second build.
- Decide got retry rounds after 429s in Larkspur attempt 1.
- The provider moved to OpenRouter after the Gemini free tier's limit of 20 requests a day.

Provider order is: Sim Hours gateway if offered, then OpenRouter, then Gemini.

## 7. What the harness does not trust

- **Customer text.** It is quoted as data. Ids in it are not used, and amounts in it are not used.
- **The model.** Every action passes the checks above. The model can only choose among actions the world offers, on records the harness read, within the money left.
- **The envelope.** `ok: true` is not success: `common/envelope.py` also looks for `data.status == "error"` and an `error` inside the response.
- **The platform.** World calls are bounded at 30 s and retried once on a fresh session.

## 8. The interim engine

`products/halden_trail/` is the first, hand-written engine for Halden Trail:
deterministic R1–R12 code, with a model used only to parse tickets. It reached
59. It is kept so those runs can be reproduced, and so the general engine can
be compared with it on the Halden fake world (`tests/eval_generic_fake.py`).
