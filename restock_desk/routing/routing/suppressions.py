"""Validate the entire Ops suppression list before applying any entry."""
import csv
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COLUMNS = ["deal_id", "merchant_id", "reason", "source", "added_on"]


def load_suppressions(path=None):
    """Return validated rows; a missing file means nothing is suppressed.

    If both IDs are present, both must match. A merchant-only row is merchant-wide.
    Audit fields are mandatory under the proposed Ops contract.
    """
    path = Path(path) if path is not None else ROOT / "input" / "suppressions.csv"
    try:
        f = path.open(newline="", encoding="utf-8-sig")
    except FileNotFoundError:
        return []
    with f:
        reader = csv.DictReader(f, strict=True)
        if reader.fieldnames != COLUMNS:
            raise ValueError(f"{path.name}: expected header {','.join(COLUMNS)}")
        rows = []
        for n, row in enumerate(reader, start=2):
            if None in row or any(v is None for v in row.values()):
                raise ValueError(f"{path.name} line {n}: invalid column count")
            row = {k: v.strip() for k, v in row.items()}
            if not (row["deal_id"] or row["merchant_id"]):
                raise ValueError(f"{path.name} line {n}: needs a deal_id or a merchant_id")
            if not row["reason"] or not row["source"]:
                raise ValueError(f"{path.name} line {n}: needs reason and source")
            if date.fromisoformat(row["added_on"]).isoformat() != row["added_on"]:
                raise ValueError(f"{path.name} line {n}: invalid added_on")
            rows.append(row)
    return rows
