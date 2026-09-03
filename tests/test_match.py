import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import SCHEMA, apply_match
from reference import CONFIRMED_MIN, OLMOCR_IF_BELOW, Catalog, condition_from_text, match_card


def _catalog():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        """INSERT INTO cards_reference (id, passcode, name, description, type, race, attribute, atk, def_stat)
           VALUES (46986414, 46986414, 'Dark Magician', 'The ultimate wizard', 'Normal Monster', 'Spellcaster', 'DARK', 2500, 2100)"""
    )
    conn.execute(
        """INSERT INTO printings_reference (id, card_id, set_code, set_name, rarity, set_price)
           VALUES (1, 46986414, 'SDY-006', 'Starter Deck: Yugi', 'Ultra Rare', 12.5)"""
    )
    conn.execute(
        """INSERT INTO cards_reference (id, passcode, name, description)
           VALUES (2, 2, 'Pot of Greed', 'Draw 2 cards.')"""
    )
    conn.execute(
        """INSERT INTO printings_reference (id, card_id, set_code, set_name, rarity)
           VALUES (2, 2, 'LOB-119', 'Legend of Blue Eyes', 'Rare')"""
    )
    return Catalog(conn)


def test_ocr_errors_resolve_dark_magician():
    catalog = _catalog()
    result = match_card(
        {"name": "DARK MAGlCIAN", "set_code": "SDY-O06", "passcode": "46986414"},
        catalog,
    )
    assert result["card_reference_id"] == 46986414
    assert result["printing_reference_id"] == 1
    assert result["confidence"] >= 0.95
    assert result["review_status"] == "confirmed"


def test_weak_name_stays_unidentified():
    catalog = _catalog()
    result = match_card({"name": "MAGIC", "set_code": "", "passcode": ""}, catalog)
    assert result["review_status"] in ("needs_review", "unidentified")
    assert result["confidence"] < 0.95


def test_name_beats_conflicting_passcode():
    catalog = _catalog()
    result = match_card(
        {"name": "Pot of Greed", "set_code": "", "passcode": "46986414"},
        catalog,
    )
    assert result["card_reference_id"] == 2
    assert result["confidence"] < 0.95
    assert result["review_status"] == "needs_review"


def test_olmocr_covers_needs_review():
    assert OLMOCR_IF_BELOW >= CONFIRMED_MIN


def test_passcode_beats_conflicting_set_code():
    catalog = _catalog()
    result = match_card(
        {"name": "[TRAP CARD]", "set_code": "SDY-006", "passcode": "00000002"},
        catalog,
    )
    assert result["card_reference_id"] == 2
    assert result["printing_reference_id"] is None
    assert result["review_status"] == "confirmed"


def test_name_beats_conflicting_set_code():
    catalog = _catalog()
    result = match_card(
        {"name": "Pot of Greed", "set_code": "SDY-006", "passcode": ""},
        catalog,
    )
    assert result["card_reference_id"] == 2
    assert result["confidence"] >= 0.95
    assert result["review_status"] == "confirmed"


def test_edition_from_garbled_ocr():
    from reference import edition_from_text
    assert edition_from_text("I Edition") == "1st Edition"
    assert edition_from_text("1s Edition") == "1st Edition"
    assert edition_from_text("1t Edition") == "1st Edition"
    assert edition_from_text("st Edition") == "1st Edition"
    assert edition_from_text("Ist Edition") == "1st Edition"
    assert edition_from_text('1" Edition') == "1st Edition"
    assert edition_from_text("* Edition") == "1st Edition"
    assert edition_from_text("SUPERVISE\nEdition\nEquip only") == "1st Edition"
    assert edition_from_text("Limited Edition") == "Limited Edition"
    assert edition_from_text("Unlimited") == "Unlimited"
    assert edition_from_text("no stamp here") == "N/A"


def test_condition_from_text():
    assert condition_from_text("Lightly Played") == "LP"
    assert condition_from_text("near mint foil") == "NM"
    assert condition_from_text("Unknown") is None
    assert condition_from_text("") is None


def test_apply_match_keeps_stronger_identity():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO scans (id, source_pdf, source_page, status) VALUES (1, 'x.pdf', 1, 'done')"
    )
    conn.execute(
        """INSERT INTO inventory (
               id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, image_path,
               card_reference_id, printing_reference_id, identification_confidence,
               review_status, created_at
           ) VALUES (1, '0001', 1, 0, 0, 10, 10, 'x.png', 10, NULL, 0.99, 'confirmed', '2026-01-01')"""
    )
    apply_match(
        conn,
        1,
        {
            "card_reference_id": None,
            "printing_reference_id": None,
            "confidence": 0,
            "review_status": "unidentified",
        },
    )
    row = conn.execute("SELECT * FROM inventory WHERE id = 1").fetchone()
    assert row["card_reference_id"] == 10
    assert row["review_status"] == "confirmed"
    assert row["identification_confidence"] == 0.99
    apply_match(
        conn,
        1,
        {
            "card_reference_id": 10,
            "printing_reference_id": 99,
            "confidence": 0.97,
            "review_status": "confirmed",
        },
    )
    row = conn.execute("SELECT * FROM inventory WHERE id = 1").fetchone()
    assert row["printing_reference_id"] == 99


def test_set_code_only_is_confirmed():
    catalog = _catalog()
    result = match_card({"name": "", "set_code": "SDY-006", "passcode": ""}, catalog)
    assert result["card_reference_id"] == 46986414
    assert result["confidence"] >= 0.95
    assert result["review_status"] == "confirmed"


def test_one_digit_passcode_still_matches():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO cards_reference (id, passcode, name) VALUES (22610082, 22610082, 'The Mask of Remnants')"
    )
    result = match_card({"name": "", "set_code": "", "passcode": "02610082"}, Catalog(conn))
    assert result["card_reference_id"] == 22610082
    assert result["review_status"] == "confirmed"


def test_leading_zero_passcode_matches_integer():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO cards_reference (id, passcode, name) VALUES (5318639, 5318639, 'Mystical Space Typhoon')"
    )
    result = match_card({"name": "", "set_code": "", "passcode": "05318639"}, Catalog(conn))
    assert result["card_reference_id"] == 5318639


if __name__ == "__main__":
    test_ocr_errors_resolve_dark_magician()
    test_weak_name_stays_unidentified()
    test_name_beats_conflicting_passcode()
    test_passcode_beats_conflicting_set_code()
    test_name_beats_conflicting_set_code()
    test_olmocr_covers_needs_review()
    test_set_code_only_is_confirmed()
    test_one_digit_passcode_still_matches()
    test_leading_zero_passcode_matches_integer()
    test_apply_match_keeps_stronger_identity()
    test_edition_from_garbled_ocr()
    test_condition_from_text()
    print("test_match ok")
