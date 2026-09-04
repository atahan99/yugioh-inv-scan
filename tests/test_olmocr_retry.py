import sys
import sqlite3
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import _needs_olmocr, _olmocr_and_match, _persist_ocr_match, fill_gaps
from db import SCHEMA, upsert_ocr
from reference import Catalog, match_card


def test_olmocr_retries_missing_printing_even_with_confident_card():
    assert _needs_olmocr({"confidence": 0.95, "printing_reference_id": None})
    assert not _needs_olmocr({"confidence": 0.95, "printing_reference_id": 1})


def test_failed_model_preserves_ocr():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference(id, name, passcode) VALUES (1, 'Safe Card', 1)")
    conn.execute("INSERT INTO printings_reference(id, card_id, set_code) VALUES (1, 1, 'SAFE-EN001')")
    catalog = Catalog(conn)
    previous = {"name": "Safe Card", "set_code": "SAFE-EN001", "passcode": "00000001", "engine": "vision", "status": "ok"}
    row = {"id": 1, "card_uid": "1", "image_path": "unused"}
    for response in ("not JSON", "[]"):
        with patch("pipeline.olmocr_ocr", return_value=response):
            _, fields, match = _olmocr_and_match(row, catalog, previous)
        assert fields["name"] == previous["name"]
        assert fields["set_code"] == previous["set_code"]
        assert fields["engine"] == "olmocr" and fields["status"] == "failed"
        assert match["printing_reference_id"] == 1
    missing = match_card({**previous, "set_code": ""}, catalog)
    with patch("pipeline.olmocr_ocr", return_value="{}"):
        _, fields, match = _olmocr_and_match(row, catalog, previous)
    assert fields["set_code"] == previous["set_code"]
    assert fields["status"] == "failed"
    assert match["printing_reference_id"] == 1
    with patch("pipeline.olmocr_ocr", return_value='{"name":"Safe Card","set_code":"","passcode":"00000001"}'):
        _, fields, match = _olmocr_and_match(row, catalog, previous)
    assert fields['set_code'] == 'SAFE-EN001'
    assert match['printing_reference_id'] == 1
    assert missing["printing_reference_id"] is None
    assert _needs_olmocr(missing)


def test_rescan_preserves_accepted_ocr_and_manual_printing():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO scans (id, source_pdf, source_page, status) VALUES (1, 'x.pdf', 1, 'done')")
    conn.execute("INSERT INTO cards_reference(id, name, passcode) VALUES (1, 'Safe Card', 1)")
    conn.execute("INSERT INTO printings_reference(id, card_id, set_code) VALUES (1, 1, 'SAFE-EN001')")
    conn.execute("""INSERT INTO inventory
        (id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, image_path,
         card_reference_id, printing_reference_id, identification_confidence,
         review_status, set_resolution, set_resolution_reason, created_at)
        VALUES (1, '1', 1, 0, 0, 1, 1, 'unused', 1, 1, 1.0,
                'confirmed', 'exact', 'Manually assigned printing', '2026-01-01')""")
    previous = {"name": "Safe Card", "set_code": "SAFE-EN001", "passcode": "00000001", "engine": "vision", "status": "ok"}
    upsert_ocr(conn, 1, previous)
    bad = {"name": "Unreadable", "set_code": "", "engine": "vision", "status": "failed", "raw_response": "failed attempt"}
    bad_match = match_card(bad, Catalog(conn))
    with patch("pipeline._ocr_and_match_row", return_value=(1, bad, bad_match)), patch("pipeline.olmocr_ocr") as model:
        result = fill_gaps(conn, rescan=True)
    assert result["ocr"] == 1 and result["olmocr"] == 0
    model.assert_not_called()
    row = conn.execute("SELECT * FROM inventory WHERE id=1").fetchone()
    ocr = conn.execute("SELECT * FROM ocr_results WHERE inventory_id=1").fetchone()
    assert row["printing_reference_id"] == 1 and row["identification_confidence"] == 1.0
    assert row["set_resolution_reason"] == "Manually assigned printing"
    assert ocr["set_code"] == "SAFE-EN001" and "failed attempt" in ocr["raw_response"]
    # An equally confident alternative must not replace a manual printing.
    conn.execute("INSERT INTO printings_reference(id,card_id,set_code) VALUES(2,1,'OTHER-EN001')")
    alternative = {**match_card(previous, Catalog(conn)), "printing_reference_id": 2, "confidence": 1.0}
    fields, selected = _persist_ocr_match(conn, 1, {**previous, "set_code": "OTHER-EN001"}, alternative)
    assert selected["printing_reference_id"] == 1 and fields["set_code"] == "SAFE-EN001"
    # A safe same-card printing addition is still permitted at a lower confidence.
    conn.execute("UPDATE inventory SET printing_reference_id=NULL WHERE id=1")
    _, selected = _persist_ocr_match(conn, 1, previous, {**alternative, "printing_reference_id": 1, "confidence": 0.97})
    assert selected["printing_reference_id"] == 1
    conn.execute("UPDATE inventory SET printing_reference_id=NULL,verified_set_code='SAFE-EN001' WHERE id=1")
    _, selected = _persist_ocr_match(conn, 1, previous, alternative)
    assert selected["printing_reference_id"] is None
    assert selected["verified_set_code"] == 'SAFE-EN001'
    conn.close()


if __name__ == "__main__":
    test_olmocr_retries_missing_printing_even_with_confident_card()
    test_failed_model_preserves_ocr()
    test_rescan_preserves_accepted_ocr_and_manual_printing()
    print("test_olmocr_retry ok")
