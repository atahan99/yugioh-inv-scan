import contextlib
import io
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import SCHEMA, upsert_ocr
from pipeline import _persist_ocr_match
from scripts import recover_split_sets


def test_recovery_is_same_card_only_and_idempotent():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO scans(id, source_pdf, source_page, status) VALUES(1, 'x.pdf', 1, 'done')")
    conn.executemany("INSERT INTO cards_reference(id, name, passcode) VALUES(?, ?, ?)", [(1, 'Safe Card', 1), (2, 'Other Card', 2)])
    conn.executemany("INSERT INTO printings_reference(id, card_id, set_code) VALUES(?, ?, ?)", [(1, 1, 'SAFE-EN001'), (2, 2, 'OTHER-EN001')])
    for inventory_id in range(1, 11):
        conn.execute("""INSERT INTO inventory
            (id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, image_path,
             card_reference_id, identification_confidence, review_status, set_resolution, created_at)
            VALUES (?, ?, 1, ?, 0, 1, 1, 'unused', 1, 0.99, 'confirmed', 'unresolved', '2026-01-01')""", (inventory_id, str(inventory_id), inventory_id))
        raw = json.dumps({"name": "Safe Card", "set_code": "OTHER" if inventory_id == 2 else "SAFE", "passcode": "EN001"})
        response = json.dumps([{"engine": "olmocr", "raw": raw}])
        if inventory_id == 6:
            response = "invalid JSON"
        elif inventory_id == 7:
            response = json.dumps({"raw": raw})
        elif inventory_id == 8:
            response = json.dumps([{"engine": "vision", "raw": raw}])
        elif inventory_id in (9, 10):
            response = json.dumps([{"engine": "olmocr", "raw": json.dumps({"set_code": "SAFE", "passcode": "00000001" if inventory_id == 10 else ""})}])
        upsert_ocr(conn, inventory_id, {"name": "Safe Card", "passcode": "00000001", "set_code": "SAFE", "engine": "olmocr", "raw_response": response})
    conn.execute("UPDATE inventory SET set_resolution='conflict' WHERE id=3")
    conn.execute("UPDATE inventory SET printing_reference_id=1, set_resolution='exact' WHERE id=4")
    conn.execute("UPDATE inventory SET card_reference_id=NULL WHERE id=5")
    before = "\n".join(conn.iterdump())
    assert [row[0] for row in recover_split_sets.proposals(conn)] == [1]
    assert "\n".join(conn.iterdump()) == before
    untouched = [tuple(row) for row in conn.execute("SELECT * FROM inventory WHERE id<>1")]
    untouched_ocr = [tuple(row) for row in conn.execute("SELECT * FROM ocr_results WHERE inventory_id<>1")]
    conn.commit()
    with tempfile.TemporaryDirectory() as directory, patch.object(recover_split_sets, "connect", return_value=conn), patch.object(recover_split_sets, "DB_PATH", Path(directory) / "collection.sqlite"), contextlib.redirect_stdout(io.StringIO()):
        with patch.object(sys, "argv", ["recover_split_sets.py"]):
            recover_split_sets.main()
        assert "\n".join(conn.iterdump()) == before
        with patch.object(sys, "argv", ["recover_split_sets.py", "--apply"]):
            recover_split_sets.main()
            assert len(list((Path(directory) / "backups").glob("*.sqlite"))) == 1
            after = "\n".join(conn.iterdump())
            recover_split_sets.main()
            assert "\n".join(conn.iterdump()) == after
            assert len(list((Path(directory) / "backups").glob("*.sqlite"))) == 1
    assert conn.execute("SELECT printing_reference_id FROM inventory WHERE id=1").fetchone()[0] == 1
    assert conn.execute("SELECT set_code FROM ocr_results WHERE inventory_id=1").fetchone()[0] == 'SAFE-EN001'
    assert [tuple(row) for row in conn.execute("SELECT * FROM inventory WHERE id<>1")] == untouched
    assert [tuple(row) for row in conn.execute("SELECT * FROM ocr_results WHERE inventory_id<>1")] == untouched_ocr
    # No old OCR: retain manual inventory, but never attach rejected identifying fields.
    conn.execute("DELETE FROM ocr_results WHERE inventory_id=4")
    fields, match = _persist_ocr_match(conn, 4, {"name": "Other Card", "set_code": "OTHER-EN001", "engine": "olmocr", "raw_response": "rejected evidence"}, {"card_reference_id": 2, "printing_reference_id": 2, "confidence": 1.0})
    assert match["card_reference_id"] == 1 and match["printing_reference_id"] == 1
    assert not fields["name"] and not fields["set_code"] and "rejected evidence" in fields["raw_response"]
    conn.close()


if __name__ == "__main__":
    test_recovery_is_same_card_only_and_idempotent()
    print("test_split_set_recovery ok")
