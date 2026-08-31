import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import SCHEMA
from reference import CONFIRMED_MIN, OLMOCR_IF_BELOW, Catalog, match_card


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


def test_name_beats_conflicting_set_code():
    catalog = _catalog()
    result = match_card(
        {"name": "Pot of Greed", "set_code": "SDY-006", "passcode": ""},
        catalog,
    )
    assert result["card_reference_id"] == 2
    assert result["confidence"] < 0.95
    assert result["review_status"] == "needs_review"


def test_set_code_only_is_confirmed():
    catalog = _catalog()
    result = match_card({"name": "", "set_code": "SDY-006", "passcode": ""}, catalog)
    assert result["card_reference_id"] == 46986414
    assert result["confidence"] >= 0.95
    assert result["review_status"] == "confirmed"


if __name__ == "__main__":
    test_ocr_errors_resolve_dark_magician()
    test_weak_name_stays_unidentified()
    test_name_beats_conflicting_passcode()
    test_name_beats_conflicting_set_code()
    test_olmocr_covers_needs_review()
    test_set_code_only_is_confirmed()
    print("test_match ok")
