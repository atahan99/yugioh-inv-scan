import contextlib
import io
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import SCHEMA, upsert_ocr
from scripts import retry_set_crops


def test_set_retry_preserves_unsafe_fields_and_cleans_temporary_crop():
    row = {"id": 1, "image_path": "unused"}
    for error in (None, RuntimeError("offline")):
        dest = Mock()
        with patch.object(retry_set_crops, "_region_crop", return_value=object()), patch.object(retry_set_crops, "_write_temp_png", return_value=dest), patch.object(retry_set_crops, "olmocr_ocr", return_value='{"set_code":"SAFE-EN001"}', side_effect=error):
            _, raw, failed = retry_set_crops.read_set(row)
        dest.unlink.assert_called_once_with(missing_ok=True)
        assert bool(failed) == bool(error)
        assert bool(raw) != bool(error)
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO scans(id, source_pdf, source_page, status) VALUES(1, 'x.pdf', 1, 'done')")
    conn.executemany("INSERT INTO cards_reference(id, name, passcode) VALUES(?, ?, ?)", [(1, 'Safe Card', 1), (2, 'Other Card', 2)])
    conn.executemany("INSERT INTO printings_reference(id, card_id, set_code) VALUES(?, ?, ?)", [(1, 1, 'SAFE-EN001'), (2, 2, 'OTHER-EN001')])
    for inventory_id in range(1, 7):
        conn.execute("""INSERT INTO inventory
            (id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, image_path,
             card_reference_id, identification_confidence, review_status, set_resolution, created_at)
            VALUES (?, ?, 1, ?, 0, 1, 1, 'unused', 1, 0.99, 'confirmed', 'unresolved', '2026-01-01')""", (inventory_id, str(inventory_id), inventory_id))
        upsert_ocr(conn, inventory_id, {"name": "Safe Card", "set_code": "OLD", "passcode": "00000001", "engine": "olmocr", "status": "ok", "raw_response": "original"})
    conn.execute("UPDATE inventory SET printing_reference_id=1, set_resolution='exact' WHERE id=4")
    conn.execute("UPDATE inventory SET set_resolution='conflict' WHERE id=5")
    conn.commit()
    before = "\n".join(conn.iterdump())
    observed = []

    def read_set(item):
        observed.append(item["id"])
        if item["id"] == 3:
            return item, "", "offline"
        return item, {1: '{"set_code":"SAFE-EN001"}', 2: '{"set_code":"OTHER-EN001"}', 6: 'invalid JSON'}[item["id"]], None

    with tempfile.TemporaryDirectory() as directory, patch.object(retry_set_crops, "connect", return_value=conn), patch.object(retry_set_crops, "DB_PATH", Path(directory) / "collection.sqlite"), patch.object(retry_set_crops, "read_set", side_effect=read_set), contextlib.redirect_stdout(io.StringIO()):
        with patch.object(sys, "argv", ["retry_set_crops.py"]):
            retry_set_crops.main()
        assert "\n".join(conn.iterdump()) == before
        with patch.object(sys, "argv", ["retry_set_crops.py", "--apply"]):
            retry_set_crops.main()
        assert len(list((Path(directory) / "backups").glob("*.sqlite"))) == 1
    assert set(observed) == {1, 2, 3, 6}
    assert conn.execute("SELECT printing_reference_id FROM inventory WHERE id=1").fetchone()[0] == 1
    assert conn.execute("SELECT set_code FROM ocr_results WHERE inventory_id=1").fetchone()[0] == "SAFE-EN001"
    for inventory_id in (2, 3, 4, 5, 6):
        ocr = conn.execute("SELECT * FROM ocr_results WHERE inventory_id=?", (inventory_id,)).fetchone()
        assert ocr["set_code"] == "OLD" and ocr["name"] == "Safe Card" and ocr["status"] == "ok"
        if inventory_id in (2, 6):
            assert json.loads(ocr["raw_response"])["accepted"] is False
        else:
            assert ocr["raw_response"] == "original"
    conn.close()


if __name__ == "__main__":
    test_set_retry_preserves_unsafe_fields_and_cleans_temporary_crop()
    print("test_set_crop_retry ok")
