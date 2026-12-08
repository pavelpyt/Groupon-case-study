# Restock Desk

Mobile-first advisory tool for the Groupon UK Local sold-out exercise. Private case material: keep the repo, screenshots and links private. No cap changes, no routing switch writes.

## Run

Python 3.11+; install once:

```sh
python -m pip install -r requirements.txt
```

Then one command for the historical demo (36 tasks from routing.zip, not today's queue):

```sh
python app.py --demo
```

Open http://127.0.0.1:8000. Demo feedback is held in memory and never sent to the sandbox. Fixture data comes from the supplied data pack and routing sample. The demo date is 2026-10-27 (latest sample sold-out date). All recommendations are illustrative.

Live: the only required credential is your full `GROUPON_API_KEY`. The supplied base URL is the default; override it with `GROUPON_BASE_URL` or `--base-url`. Export the key locally or enter it at the hidden terminal prompt. Never commit it, paste it into AI chats or expose it in the browser. The masked key shown in the Desk is not usable. Then:

```sh
python smoke_api.py
python app.py --live
```

Open http://127.0.0.1:8000; no browser password is needed for local access. A separate optional `DESK_PASSWORD` protects the UI (username `rep`), and is required when binding to a non-loopback interface. It is not a Groupon credential. The smoke check is read-only and prints field names, dates and counts, not private text or credentials. Optional `python smoke_api.py --llm` makes one paid detector request if merchant evidence exists. Live queue displays the last successful fetch time in UTC; refresh clears data caches and invalidates LLM results when eligible evidence changes. Terminal logs show endpoint and HTTP status, and safe error classifications, never request bodies or raw upstream error messages. If `/me` does not expose a recognized ISO team date and the queue cannot establish one, set `GROUPON_TEAM_DATE` to the actual Desk date. Re-check it when the team date changes. Do not use the wall-clock date.

Optional: `REP_HOURLY_GBP=30`, `TASK_MINUTES=12`, `EXTRA_REFUND_GBP=0`. These are unconfirmed planning assumptions, not facts. The model uses observational GP differences; the additional refund adjustment must not double-count refunds already included in 30-day GP.

Docker option (with environment supplied securely by the host): `docker build -t restock-desk .` then `docker run --rm -p 127.0.0.1:8000:8000 --env GROUPON_BASE_URL --env GROUPON_API_KEY --env DESK_PASSWORD restock-desk`. For remote access, require HTTPS and set a strong password; do not expose an unauthenticated demo to the public. Shared Basic Auth is prototype-level, not individual rep authentication. The selected rep ID records attribution but is not identity-verified.

## What works

- Globally prioritised current queue (before pagination), rep and advice filters, full-queue counts, action and reasons, financial breakdown, automation context and source quotes. Known promised callbacks first, then contact candidates, review, wait and no call; descending historical net value within each group, unknown values last. Conditional CALL / NO CALL / WAIT are labelled CHECK FIRST and retain the underlying REVIEW decision. No permission to skip an existing task. The first live load/refresh may be slow: all matching merchants are evaluated with rate-limited reads and offline evidence before ranking; subsequent pages reuse existing source caches. No paid LLM calls during ranking.
- Server-side API credentials; bounded read/LLM retries and rate limiting; no routing write method.
- Merchant marks via sandbox PUT and DELETE; demo writes are local only. Marks apply to a merchant, and only `no_call` affects the decision directly; other marks are information for reps.
- Offline detection on evidence; explicit LLM request for one merchant, cached by team date and unchanged evidence in memory, up to 50 attempts per process. Gateway's $20 cap remains authoritative. No automatic LLM calls on page loads.
- Live sold-outs use sold_out_at; this is normalized to the engine date. Missing callback/attempt fields keep the underlying decision REVIEW, with prominently labelled conditional advice shown where possible; unknown next top-up date or missing required data also yield REVIEW. No routing state is inferred. The live queue is not assumed to be the routing input schema. Existing routing exclusions are from the supplied config snapshot, not verified live.
- Existing routing patch is included, off by default. It remains separate; no automatic suppression generation or activation. A separate offline holdout assignment/readout is provided. See routing/README.md and routing_review.diff.

## Verification

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -v
(cd routing && python -m unittest discover -s tests -v)
```

Tests run offline with installed dependencies. Application tests use a fake sandbox and fake LLM. Candidate-run live smoke test verified authentication, 55 current sold-outs and a successful LLM response on 10 records (zero flags). Candidate-provided live app output also verified that 55 current sold-outs and numerical financial estimates render after the date compatibility fix. Live marks and accuracy on flagged merchants remain unverified. The final queue prioritisation was verified against demo and mocked live data only. Browser preview was rendered from real demo response HTML at 390px (network access to localhost blocked in the build environment); form round-trip was verified by TestClient, not browser navigation. Raw historical ZIP not bundled; use original data-pack.zip for full reproducible analytics and detector CLI. `ENGINE.md` documents the earlier engine components.

## Limits and cuts

No public deployment, complex frontend, DB, background jobs, per-rep authentication, production automation or cap raising. LLM evidence is cached per process/date and input version; refresh reloads source data and invalidates findings when eligible evidence changes. Review before relying on them. No precise top-up schedule inferred from cadence alone. Data error messages are intentionally conservative. Offline holdout/readout and a planning scenario are provided; actual experiment enrollment, outcome collection, final financial parameter confirmation and change approval remain outstanding. No agreement or activation is claimed. Git commits import completed components from earlier local artifacts; original routing history is retained through a subtree import.

## Pilot and stakeholder review

See `docs/change_request_greg.md` (draft), `docs/impact.md` (scenario and experiment instructions), and `docs/weighted_comparison.csv` (proposed common-weight comparisons). Run `python -m unittest test_holdout -v` offline. No stakeholder approval or live result is claimed.

### Gateway compatibility
The live gateway returned HTTP 400 rejecting `thinking`. Requests now omit that optional field and allow 6000 output tokens, retaining JSON schema and exact quote validation. Candidate-run live retest succeeded; provider-default thinking may increase cost.

### Live date compatibility and partial data

`/soldouts/today` is documented as the current team-day queue. If a live record has only a display clock (or no date-bearing timestamp), we derive its calendar date from `/me` and label that provenance in the UI. Invalid or conflicting explicit calendar dates are not overwritten. The actual live display-clock format has not yet been verified; `smoke_api.py` now prints the first row's clock fields and date provenance, without credentials or merchant text. Text-source errors no longer discard valid financial estimates. Missing automation data remains unknown, never equivalent to confirmed absence. Missing callback/attempt state still requires verification; none of these changes authorizes routing suppression.
