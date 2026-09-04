import csv
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from db import SCHEMA
from scripts.audit_set_corrections import audit, main


def test_read_only_audit_and_csv():
    with tempfile.TemporaryDirectory() as temp_dir:
        db_path = Path(temp_dir) / "collection.sqlite"
        conn = sqlite3.connect(db_path)
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO scans VALUES (1, 'scan.pdf', 1, 'done', NULL, 4)")
        conn.executemany(
            "INSERT INTO cards_reference (id, passcode, name) VALUES (?, ?, ?)",
            ((1, 1, "Safe Card"), (2, 2, "Exact Card"), (3, 3, "Conflict Card")),
        )
        conn.executemany(
            "INSERT INTO printings_reference (id, card_id, set_code) VALUES (?, ?, ?)",
            ((10, 1, "PTDN-EN060"), (20, 2, "TEST-EN001"), (30, 3, "SAFE-EN001")),
        )
        for inventory_id in range(1, 5):
            conn.execute(
                """INSERT INTO inventory
                   (id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, image_path,
                    card_reference_id, review_status, created_at)
                   VALUES (?, ?, 1, ?, 0, 1, 1, 'card.png', ?, 'confirmed', '2026-01-01')""",
                (inventory_id, str(inventory_id), inventory_id, min(inventory_id, 3)),
            )
        conn.executemany(
            """INSERT INTO ocr_results (inventory_id, name, set_code, passcode)
               VALUES (?, ?, ?, ?)""",
            (
                (1, "Safe Card", "PTDN-FN060", "00000001"),
                (2, "Exact Card", "TEST-EN001", "00000002"),
                (3, "Conflict Card", "TEST-EN001", "00000003"),
                (4, "Conflict Card", "", "00000003"),
            ),
        )
        conn.commit()
        conn.close()

        before = db_path.read_bytes()
        counts, corrected = audit(db_path)
        assert counts == {"ocr_corrected": 1, "exact": 1, "conflict": 1, "unresolved": 1}
        assert corrected == [
            {
                "inventory_id": 1,
                "card_uid": "1",
                "card_reference_id": 1,
                "card_name": "Safe Card",
                "raw_set_code": "PTDN-FN060",
                "resolved_set_code": "PTDN-EN060",
                "set_resolution_reason": "EN↔FN",
                "printing_reference_id": 10,
            }
        ]
        assert db_path.read_bytes() == before

        csv_path = Path(temp_dir) / "audit.csv"
        assert main(["--db", str(db_path), "--csv", str(csv_path)]) == 0
        with csv_path.open(newline="", encoding="utf-8") as handle:
            assert list(csv.DictReader(handle))[0]["resolved_set_code"] == "PTDN-EN060"


if __name__ == "__main__":
    test_read_only_audit_and_csv()
    print("test_set_correction_audit ok")
