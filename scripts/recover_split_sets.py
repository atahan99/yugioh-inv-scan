"""Recover split collector codes from saved model responses; dry-run by default."""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import DB_PATH, apply_match, connect, upsert_ocr
from pipeline import _ocr_as_fields, parse_olmocr_response
from reference import Catalog, match_card


def proposals(conn):
    catalog = Catalog(conn)
    for row in conn.execute("SELECT * FROM inventory WHERE printing_reference_id IS NULL AND card_reference_id IS NOT NULL AND set_resolution = 'unresolved'"):
        ocr = conn.execute("SELECT * FROM ocr_results WHERE inventory_id = ?", (row["id"],)).fetchone()
        if not ocr:
            continue
        fields = _ocr_as_fields(ocr)
        try:
            attempts = json.loads(fields.get("raw_response") or "[]")
        except (ValueError, TypeError):
            continue
        if not isinstance(attempts, list) or not attempts:
            continue
        attempt = attempts[-1]
        if not isinstance(attempt, dict) or attempt.get("engine") != "olmocr" or not isinstance(attempt.get("raw"), str):
            continue
        recovered = parse_olmocr_response(attempt["raw"])
        candidate = {**fields, "set_code": recovered.get("set_code") or ""}
        match = match_card(candidate, catalog)
        if match.get("printing_reference_id") and match.get("card_reference_id") == row["card_reference_id"]:
            yield row["id"], fields, candidate, match


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    conn = connect()
    changes = list(proposals(conn))
    if args.apply and changes:
        backup = DB_PATH.parent / "backups" / f"before-split-set-recovery-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}.sqlite"
        backup.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(backup) as destination:
            conn.backup(destination)
        print(f"Backup: {backup}")
    with conn:
        for inventory_id, previous, fields, match in changes:
            print(inventory_id, previous.get("set_code"), "->", fields["set_code"], match["set_resolution"])
            if args.apply:
                fields["raw_response"] = json.dumps({"recovery": "saved_model_set_code", "previous_set_code": previous.get("set_code"), "previous": previous.get("raw_response")})
                fields["status"] = "recovered_set"
                upsert_ocr(conn, inventory_id, fields)
                apply_match(conn, inventory_id, match)
    print(f"{'Applied' if args.apply else 'Proposed'}: {len(changes)}")


if __name__ == "__main__":
    main()
