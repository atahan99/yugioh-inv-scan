import sqlite3
import csv
import io
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flask import render_template

from app import app, export_csv, export_currencies, export_simple
from db import SCHEMA, apply_match, connect, init_db, review_queue, get_inventory_detail, list_inventory, upsert_ocr


def test_review_includes_unidentified_and_explains_conflict():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO scans(id,source_pdf,source_page,status) VALUES(1,'scan.pdf',1,'done')")
    for inventory_id, status in enumerate(('needs_review', 'unidentified', 'confirmed'), 1):
        conn.execute("""INSERT INTO inventory(id,card_uid,scan_id,crop_x,crop_y,crop_w,crop_h,image_path,created_at,review_status,set_resolution)
                        VALUES(?,?,1,?,0,1,1,'scan.png','now',?,'conflict')""",
                     (inventory_id, str(inventory_id), inventory_id, status))
    rows = review_queue(conn)
    assert [row['id'] for row in rows] == [1, 2, 3]
    with app.test_request_context('/review'):
        html = render_template('review.html', items=rows, fx={}, job={'running':False}, counts={'needs_review':1,'unidentified':1})
    assert 'Set conflict' in html
    assert '/card/2/accept' not in html
    conn.close()


def test_init_db_adds_set_audit_columns_to_existing_inventory():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE inventory (
               id INTEGER PRIMARY KEY, card_uid TEXT NOT NULL UNIQUE,
               scan_id INTEGER NOT NULL, crop_x INTEGER NOT NULL, crop_y INTEGER NOT NULL,
               crop_w INTEGER NOT NULL, crop_h INTEGER NOT NULL, angle REAL,
               image_path TEXT NOT NULL, thumb_path TEXT, card_reference_id INTEGER,
               printing_reference_id INTEGER, edition TEXT NOT NULL DEFAULT 'unknown',
               condition TEXT NOT NULL DEFAULT 'Unknown', identification_confidence REAL,
               review_status TEXT NOT NULL DEFAULT 'unidentified', created_at TEXT NOT NULL,
               UNIQUE(scan_id, crop_x, crop_y, crop_w, crop_h)
           )"""
    )

    init_db(conn)
    init_db(conn)

    columns = {row[1] for row in conn.execute("PRAGMA table_info(inventory)")}
    assert {"set_resolution", "set_resolution_reason", "verified_set_code"} <= columns


def test_apply_match_persists_audit_and_keeps_stronger_match_metadata():
    tmp = Path(tempfile.mkdtemp())
    conn = connect(tmp / "audit.sqlite")
    init_db(conn)
    conn.execute("INSERT INTO scans VALUES (1, 'scan.pdf', 1, 'done', NULL, 1)")
    conn.execute("INSERT INTO cards_reference (id, name) VALUES (10, 'Card')")
    conn.execute(
        "INSERT INTO printings_reference (id, card_id, set_code) VALUES (20, 10, 'SD5-EN025')"
    )
    conn.execute(
        """INSERT INTO inventory (
               id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, image_path,
               edition, condition, identification_confidence, review_status, created_at
           ) VALUES (1, '1', 1, 0, 0, 1, 1, '1.png', 'N/A', 'Unknown', 0, 'unidentified', '2026-01-01')"""
    )
    apply_match(
        conn,
        1,
        {
            "card_reference_id": 10,
            "printing_reference_id": 20,
            "confidence": 0.96,
            "review_status": "confirmed",
            "edition": "N/A",
            "set_resolution": "ocr_corrected",
            "set_resolution_reason": "unique same-card S↔5 candidate",
        },
    )
    apply_match(
        conn,
        1,
        {
            "card_reference_id": 11,
            "confidence": 0.80,
            "review_status": "needs_review",
            "set_resolution": "unresolved",
            "set_resolution_reason": "no safe candidate",
        },
    )

    row = conn.execute("SELECT * FROM inventory WHERE id = 1").fetchone()
    assert row["card_reference_id"] == 10
    assert row["printing_reference_id"] == 20
    assert row["set_resolution"] == "ocr_corrected"
    assert row["set_resolution_reason"] == "unique same-card S↔5 candidate"


def test_review_marks_corrected_set_and_preserves_raw_value():
    item = {
        "id": 1,
        "card_uid": "1",
        "source_pdf": "scan.pdf",
        "source_page": 1,
        "image_path": "1.png",
        "ocr_set_code": "SDS-EN025",
        "set_code": "SD5-EN025",
        "set_resolution": "ocr_corrected",
        "set_resolution_reason": "unique same-card candidate",
    }
    with app.test_request_context("/review"):
        html = render_template(
            "review.html",
            items=[item],
            fx={},
            job={"running": False, "message": ""},
            counts={"needs_review": 1},
        )

    assert "OCR corrected" in html
    assert "SDS-EN025 → SD5-EN025" in html
    assert "unique same-card candidate" in html


def test_verified_scan_code_is_not_an_invented_printing():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO scans(id,source_pdf,source_page,status) VALUES(1,'scan.pdf',1,'done')")
    conn.executemany("INSERT INTO cards_reference(id,name) VALUES(?,?)", [(1, 'Safe Card'), (2, 'Other Card')])
    conn.execute("""INSERT INTO inventory(id,card_uid,scan_id,crop_x,crop_y,crop_w,crop_h,image_path,
        created_at,card_reference_id,review_status,set_resolution,verified_set_code)
        VALUES(1,'1',1,0,0,1,1,'scan.png','now',1,'needs_review','unresolved','TF04-EN001')""")
    upsert_ocr(conn, 1, {"name": "Safe Card", "set_code": "TF04", "raw_response": "original observation"})
    same_card = {"card_reference_id": 1, "printing_reference_id": None, "confidence": 0.99, "review_status": "needs_review", "set_resolution": "unresolved"}
    apply_match(conn, 1, same_card)
    item = dict(get_inventory_detail(conn, 1))
    assert item['set_code'] == 'TF04-EN001' and item['ocr_set_code'] == 'TF04'
    assert item['printing_reference_id'] is None and item['rarity'] is None
    assert item['raw_response'] == 'original observation'
    rows, total = list_inventory(conn, q='TF04-EN001')
    assert total == 1 and rows[0]['id'] == 1
    with app.test_request_context('/review'):
        html = render_template('review.html', items=[item], fx={}, job={'running': False}, counts={'needs_review': 1})
    assert 'TF04-EN001' in html and 'Set unresolved' not in html
    assert 'Set not in catalog' in html and 'Verification needed' in html
    with tempfile.TemporaryDirectory() as directory, app.test_request_context('/export.csv?prices=0'), patch('app.EXPORTS_DIR', Path(directory)), patch('app.load_export_items', return_value=([item], {'map': {}, 'fetched_at': None})):
        response = export_csv()
        response.direct_passthrough = False
        exported = next(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        assert exported['Set Code'] == 'TF04-EN001' and exported['Rarity'] == ''
        response.close()
    simple = [
        {'card_name': '=Card', 'rarity': 'Rare', 'edition': 'N/A', 'card_type': 'Spell Card', 'prices': {'preferred': {'usd': 1.234, 'try': 63.189}}},
        {'ocr_name': 'Unpriced', 'edition': '1st Edition', 'prices': {}},
    ]
    with tempfile.TemporaryDirectory() as directory, app.test_request_context('/export-simple.csv'), patch('app.EXPORTS_DIR', Path(directory)), patch('app.load_export_items', return_value=(simple, {})):
        response = export_simple('csv')
        response.direct_passthrough = False
        assert list(csv.reader(io.StringIO(response.get_data(as_text=True)))) == [
            ['Card Name', 'Rarity', 'Edition', 'Type', 'USD Price', 'TRY Price'],
            ["'=Card", 'Rare', 'Unlimited', 'Spell Card', '1.23', '63.19'],
            ['Unpriced', '', '1st Edition', '', '', ''],
        ]
        response.close()
    for query, expected in [('', ['usd', 'try']), ('gbp', ['gbp']), ('cad,eur', ['eur', 'cad']), ('usd,eur,gbp', ['usd', 'eur']), ('nope', ['usd', 'try'])]:
        with app.test_request_context(f'/export-simple.csv?cur={query}'):
            assert export_currencies() == expected
    conn.executemany("INSERT INTO printings_reference(card_id,set_code,rarity) VALUES(?,?,?)", [
        (1, 'TF04-EN001', 'Ultra Rare'), (1, 'TF04-EN001', 'Super Rare'),
        (1, 'TF04-EN001', 'Super Rare'), (2, 'TF04-EN001', 'Common'),
        (1, 'OTHER-EN001', 'Secret Rare'),
    ])
    item = dict(get_inventory_detail(conn, 1))
    assert item['rarity_candidates'] == 'Super Rare / Ultra Rare'
    assert item['rarity'] is None and item['printing_reference_id'] is None
    with app.test_request_context('/review'):
        html = render_template('review.html', items=[item], fx={}, job={'running': False}, counts={'needs_review': 1})
    assert 'Set not in catalog' not in html
    assert 'Printing / rarity needs review' not in html
    rarity_section = html.split('<dt>Rarity</dt>')[-1].split('</dd>')[0]
    assert 'Super Rare / Ultra Rare' in rarity_section and 'Verification needed' in rarity_section
    printing_id = conn.execute("SELECT id FROM printings_reference WHERE rarity='Ultra Rare'").fetchone()[0]
    conn.execute('UPDATE inventory SET printing_reference_id=? WHERE id=1', (printing_id,))
    resolved = dict(get_inventory_detail(conn, 1))
    assert resolved['rarity_candidates'] is None and resolved['rarity'] == 'Ultra Rare'
    with app.test_request_context('/'):
        assert 'Verification needed' not in render_template('_rarity.html', item=resolved)
    conn.execute('UPDATE inventory SET printing_reference_id=NULL WHERE id=1')
    # A rejected weak identity does not erase verification; an accepted change does.
    apply_match(conn, 1, {**same_card, 'card_reference_id': 2, 'confidence': 0.1})
    assert get_inventory_detail(conn, 1)['verified_set_code'] == 'TF04-EN001'
    apply_match(conn, 1, {**same_card, 'card_reference_id': 2, 'confidence': 1.0})
    assert get_inventory_detail(conn, 1)['verified_set_code'] is None
    assert get_inventory_detail(conn, 1)['ocr_set_code'] == 'TF04'
    conn.close()


if __name__ == "__main__":
    test_review_includes_unidentified_and_explains_conflict()
    test_init_db_adds_set_audit_columns_to_existing_inventory()
    test_apply_match_persists_audit_and_keeps_stronger_match_metadata()
    test_review_marks_corrected_set_and_preserves_raw_value()
    test_verified_scan_code_is_not_an_invented_printing()
    print("test_set_audit ok")
