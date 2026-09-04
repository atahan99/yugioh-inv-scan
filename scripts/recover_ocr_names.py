"""Repair junk names from saved OCR text, corroborated by the identified card."""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import DB_PATH, connect
from pipeline import _junk_name, parse_ocr_fields
from reference import normalize_name


def recovered_name(old_name, raw_text, canonical_name):
    if not _junk_name(old_name):
        return None
    name = parse_ocr_fields(raw_text)["name"]
    return name if name and normalize_name(name) == normalize_name(canonical_name) else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    conn = connect()
    changes = []
    for row in conn.execute("SELECT o.*, c.name AS canonical_name FROM ocr_results o JOIN inventory i ON i.id=o.inventory_id JOIN cards_reference c ON c.id=i.card_reference_id"):
        name = recovered_name(row["name"], row["raw_text"], row["canonical_name"])
        if name:
            changes.append((row, name))
    if args.apply and changes:
        backup = DB_PATH.parent / "backups" / f"before-ocr-name-recovery-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}.sqlite"
        backup.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(backup) as destination:
            conn.backup(destination)
        print(f"Backup: {backup}")
    with conn:
        for row, name in changes:
            print(row["inventory_id"], row["name"], "->", name)
            if args.apply:
                audit = json.dumps({"recovery": "saved_ocr_name", "previous_name": row["name"], "recovered_name": name, "previous": row["raw_response"]})
                conn.execute("UPDATE ocr_results SET name=?, raw_response=? WHERE inventory_id=?", (name, audit, row["inventory_id"]))
    print(f"{'Applied' if args.apply else 'Proposed'}: {len(changes)}")


if __name__ == "__main__":
    main()
