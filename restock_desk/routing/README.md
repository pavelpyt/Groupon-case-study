# routing

Builds each rep's morning task list from yesterday's sold-outs. Owned by Merchant Ops (Hana day to day). Runs overnight; lists are ready by about 07:00.

```
python3 -m routing.plan input/todays_soldouts.csv
python3 -m unittest discover -s tests     # or: python3 -m pytest
```

## What it does

1. Takes the sold-outs for one rep (`input/todays_soldouts.csv` is yesterday's file for one rep).
2. Creates one restock task per sold-out. It works from that file only. It has no view of anything else that may be happening to the deal.
3. Drops do-not-contact merchants and anything in `suppressed_deal_ids`. Pauses merchants after too many failed attempts.
4. Promised callbacks go first, whatever they are worth. Someone told the merchant we would ring.
5. The rest are ranked by expected GP: `(called - left_alone) x value_30d_gbp`, using the restock priors.
6. Fills the rep's day. Whatever doesn't fit carries over to tomorrow and shows as overdue.

## Config

| File | What's in it |
|---|---|
| `config/routing.json` | Minutes per day, minutes per task, pause threshold, `suppressed_deal_ids`, `suppress_soldout_tasks`, `suppression_file` |
| `priors.json` | Restock priors used for ranking; also the priors for other task types |
| `config/env_overrides.json` | Environment values. Loaded last, on top of the above, and takes precedence (`priors` over `priors.json`, `routing` over `config/routing.json`) |
| `input/suppressions.csv` | Sold-out suppression list: `deal_id`, `merchant_id`, `reason`, `source`, `added_on`. Ships empty |

Notes for anyone changing things:

- All values are read at start of run. There is no hot reload.
- `suppressed_deal_ids` is a plain list of deal ids. A suppressed deal gets no task. Ops use it for deals in dispute or under a manual arrangement.
- Value per task comes from the input file; routing does not compute it.
- The input file's column order matters to the importer, so add columns at the end.

## Sold-out suppression (review candidate)

Agreed in October so reps stop getting tasks that don't need them. This candidate wires the existing plumbing into the planner:

- `suppress_soldout_tasks` in `config/routing.json`. Default `false`. This is the one switch.
- `input/suppressions.csv`, read by `routing/suppressions.py` (`load_suppressions()`). A row needs a `deal_id`, or a `merchant_id` for the whole merchant.
- `plan.py` reads the list only when the effective switch is JSON `true`. With the switch off, it does not read the file and produces the original output.

The candidate deliberately changes only the new filtering path:

- Existing do-not-contact rules, legacy exclusions, failed-attempt pauses, callback priority, ranking, priors and capacity are unchanged. Promised callbacks are not subject to the new filter.
- Deal-only entries match that deal; merchant-only entries match the whole merchant; when both IDs are given, both must match. Prefer deal-specific entries to avoid suppressing unrelated offers.
- The full file is validated before any row is used. It must have the documented header, at least one ID per row, a nonempty reason and source, and an ISO `added_on` date. Invalid or unreadable files log an error and retain original routing; a missing file or header-only file is a no-op. No partial suppression.
- Relative suppression paths resolve against the service root. The effective environment override still takes precedence. Set the effective flag to `false` for rollback (check `env_overrides.json` first); the next run restores the legacy policy. This does not retroactively restore tasks already omitted in a previous run.
- The CLI logs excluded eligible tasks with task, deal and merchant IDs to stderr. Operational logging/alerting must be confirmed by Ops before rollout.

**Approval boundary:** this is a code review candidate, not an authorized rollout. The shipped list is empty, the flag is off and no sandbox calls are made. Audit metadata does not authenticate approval. Ops must approve the actual list, eligible reasons, time limits, holdout exclusions and activation in writing. The file format has no expiry field; the list must be reviewed/refreshed before each enabled run and the switch turned off if freshness cannot be established. The planner intentionally does not generate entries from LLM output, merchant marks, or financial recommendations.

Run the test suite as above. The full original sample plan (today and carried) is captured in `tests/fixtures/original_plan.json` and checked by regression tests.

## Ops

- Changes go to Wednesday change review, then Merchant Ops deploys. Config changes count as changes.
- Peak change freeze: nothing touches routing or its config until 7 January.
- Baseline version: 2.15.0. This patch is a review candidate, not a released version.
