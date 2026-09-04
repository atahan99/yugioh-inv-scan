#!/usr/bin/env python3
"""Read-only audit of set-code resolutions against an inventory database."""

import argparse
import csv
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reference import Catalog, match_card  # noqa: E402

CSV_FIELDS = (
    "inventory_id", "card_uid", "card_reference_id", "card_name", "raw_set_code",
    "resolved_set_code", "set_resolution_reason", "printing_reference_id",
)


def audit(db_path):
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        catalog = Catalog(conn)
        printings = {
            row["id"]: row["set_code"]
            for row in conn.execute("SELECT id, set_code FROM printings_reference")
        }
        rows = conn.execute(
            """SELECT i.id AS inventory_id, i.card_uid, o.*
               FROM inventory i
               JOIN ocr_results o ON o.inventory_id = i.id
               ORDER BY i.id"""
        )
        counts = Counter()
        corrected = []
        for row in rows:
            result = match_card(dict(row), catalog)
            resolution = result.get("set_resolution", "unresolved")
            counts[resolution] += 1
            if resolution != "ocr_corrected":
                continue
            printing_id = result.get("printing_reference_id")
            card_id = result.get("card_reference_id")
            card = catalog.cards.get(card_id)
            corrected.append(
                {
                    "inventory_id": row["inventory_id"],
                    "card_uid": row["card_uid"],
                    "card_reference_id": card_id or "",
                    "card_name": card["name"] if card else row["name"] or "",
                    "raw_set_code": row["set_code"] or "",
                    "resolved_set_code": printings.get(printing_id, ""),
                    "set_resolution_reason": result.get("set_resolution_reason", ""),
                    "printing_reference_id": printing_id or "",
                }
            )
        return counts, corrected
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=ROOT / "data" / "collection.sqlite", type=Path)
    parser.add_argument("--csv", type=Path, help="write ocr_corrected proposals to CSV")
    args = parser.parse_args(argv)
    counts, corrected = audit(args.db)

    print("set_resolution,count")
    for resolution, count in sorted(counts.items()):
        print(f"{resolution},{count}")
    print("\nocr_corrected proposals")
    for row in corrected:
        print(
            f"{row['inventory_id']}\t{row['card_name']}\t{row['raw_set_code']}"
            f"\t{row['resolved_set_code']}\t{row['set_resolution_reason']}"
        )

    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(corrected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
