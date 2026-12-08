"""Build the morning task list for one rep."""
import csv
import json
import logging
import sys
from pathlib import Path

from routing.suppressions import load_suppressions

LOG = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent

# Used when a key is missing from config/routing.json.
DEFAULTS = {
    "suppressed_deal_ids": [],
    "suppress_soldout_tasks": False,
    "suppression_file": "input/suppressions.csv",
}


def load_overrides():
    return json.loads((ROOT / "config" / "env_overrides.json").read_text())


def load_config():
    config = dict(DEFAULTS)
    config.update(json.loads((ROOT / "config" / "routing.json").read_text()))
    config.update(load_overrides().get("routing", {}))
    return config


def load_priors():
    priors = json.loads((ROOT / "priors.json").read_text())
    priors.update(load_overrides().get("priors", {}))
    return priors


def load_rows(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def expected_gp(row, priors):
    p = priors["restock"]
    return (p["called"] - p["left_alone"]) * float(row["value_30d_gbp"])


def is_active(row, config):
    if row["do_not_contact"] == "1":
        return False
    if row["deal_id"] in set(config.get("suppressed_deal_ids", [])):
        return False
    return True


def apply_suppressions(rows, config):
    """Apply the approved list only when the effective switch is explicitly true."""
    if config.get("suppress_soldout_tasks") is not True:
        return rows
    try:
        path = ROOT / config.get("suppression_file", DEFAULTS["suppression_file"])
        entries = load_suppressions(path)
    except (OSError, ValueError, TypeError, csv.Error) as exc:
        LOG.error("Sold-out suppression list rejected; using original routing: %s", exc)
        return rows
    if not entries:
        return rows
    keys = {(r["deal_id"], r["merchant_id"]) for r in entries}
    kept = []
    for row in rows:
        deal, merchant = row["deal_id"], row["merchant_id"]
        matched = bool(keys & {(deal, merchant), (deal, ""), ("", merchant)})
        # Never break a promised callback through the new suppression path.
        if matched and row["callback_promised"] == "0":
            LOG.info("Sold-out suppressed: task=%s deal=%s merchant=%s",
                     row["task_id"], deal, merchant)
        else:
            kept.append(row)
    return kept


def build_plan(rows, priors=None, config=None):
    """Return (today's list, carried over). Each item is a dict with task and rank details."""
    priors = priors or load_priors()
    config = config or load_config()
    active = [r for r in rows if is_active(r, config)]
    promised = [r for r in active if r["callback_promised"] == "1"]
    rest = [r for r in active
            if r["callback_promised"] != "1" and int(r["failed_attempts"]) < config["max_failed_attempts"]]
    rest = apply_suppressions(rest, config)
    rest.sort(key=lambda r: expected_gp(r, priors), reverse=True)

    today, carried, minutes = [], [], 0
    for r in promised + rest:
        item = {
            "task_id": r["task_id"], "merchant_id": r["merchant_id"], "merchant_name": r["merchant_name"],
            "deal_id": r["deal_id"], "reason": "callback" if r in promised else "restock",
            "expected_gp": round(expected_gp(r, priors), 2),
        }
        if minutes + config["minutes_per_task"] <= config["minutes_per_day"]:
            today.append(item)
            minutes += config["minutes_per_task"]
        else:
            carried.append(item)
    return today, carried


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    today, carried = build_plan(load_rows(sys.argv[1]))
    for item in today:
        print(item["task_id"], item["merchant_name"], item["reason"], item["expected_gp"])
    print(f"carried over: {len(carried)}")
