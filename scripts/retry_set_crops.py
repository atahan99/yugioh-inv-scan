"""Retry unresolved set strips locally; require a same-card match before applying."""
import argparse
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import DB_PATH, connect
from pipeline import (OLMOCR_WORKERS, SET_BAND, SET_OCR_PROMPT, _ocr_as_fields,
                      _persist_ocr_match, _region_crop, _write_temp_png,
                      olmocr_ocr, parse_olmocr_response)
from reference import Catalog, match_card


def read_set(row):
    dest = None
    try:
        crop = _region_crop(row["image_path"], SET_BAND)
        if crop is None:
            return row, "", "No crop"
        dest = _write_temp_png(crop)
        raw = olmocr_ocr(dest, prompt=SET_OCR_PROMPT)
        return row, raw, None
    except Exception as exc:
        return row, "", str(exc)
    finally:
        if dest:
            dest.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    conn = connect()
    catalog = Catalog(conn)
    rows = conn.execute("SELECT * FROM inventory WHERE printing_reference_id IS NULL AND card_reference_id IS NOT NULL AND set_resolution = 'unresolved' AND identification_confidence >= 0.9").fetchall()
    if args.apply and rows:
        backup = DB_PATH.parent / "backups" / f"before-set-crop-retry-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}.sqlite"
        backup.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(backup) as destination:
            conn.backup(destination)
        print(f"Backup: {backup}", flush=True)
    accepted = 0
    with ThreadPoolExecutor(max_workers=OLMOCR_WORKERS) as pool:
        for index, (row, raw, error) in enumerate(pool.map(read_set, rows), 1):
            if error:
                print(index, row["id"], "failed", error, flush=True)
                continue
            fields = _ocr_as_fields(conn.execute("SELECT * FROM ocr_results WHERE inventory_id=?", (row["id"],)).fetchone())
            if not fields:
                continue
            code = parse_olmocr_response(raw).get("set_code") or ""
            candidate = {**fields, "set_code": code}
            match = match_card(candidate, catalog)
            safe = bool(match.get("printing_reference_id") and match.get("card_reference_id") == row["card_reference_id"])
            print(index, row["id"], code, "matched" if safe else "unresolved", flush=True)
            if safe:
                accepted += 1
            if args.apply:
                selected = candidate if safe else fields
                selected["raw_response"] = json.dumps({"previous": fields.get("raw_response"), "set_crop_attempt": raw, "accepted": safe})
                if safe:
                    selected["status"] = "recovered_set"
                    with conn:
                        _persist_ocr_match(conn, row["id"], selected, match)
                else:
                    with conn:
                        conn.execute("UPDATE ocr_results SET raw_response=? WHERE inventory_id=?", (selected["raw_response"], row["id"]))
    print(f"{'Applied' if args.apply else 'Proposed'} {accepted}/{len(rows)}", flush=True)


if __name__ == "__main__":
    main()
