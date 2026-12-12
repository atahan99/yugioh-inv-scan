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


def test_observed_prefix_confusions_stay_same_card():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference(id,name,passcode) VALUES(1,'Safe Card',1)")
    conn.executemany("INSERT INTO printings_reference(id,card_id,set_code) VALUES(?,1,?)", [(1,'HA01-EN018'),(2,'SDDL-EN038')])
    catalog = Catalog(conn)
    for raw, printing in [('HAO1-EN018',1),('SDD1-EN038',2)]:
        result = match_card({'name':'Safe Card','passcode':'00000001','set_code':raw}, catalog)
        assert result['printing_reference_id'] == printing
        assert result['set_resolution'] == 'ocr_corrected'
        assert match_card({'set_code':raw}, catalog)['printing_reference_id'] is None
    conn.close()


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
    assert result["set_resolution"] == "conflict"
    assert result["set_resolution_reason"] == "exact_set_belongs_to_different_card"


def test_name_beats_conflicting_set_code():
    catalog = _catalog()
    result = match_card(
        {"name": "Pot of Greed", "set_code": "SDY-006", "passcode": ""},
        catalog,
    )
    assert result["card_reference_id"] == 2
    assert result["printing_reference_id"] is None
    assert result["confidence"] >= 0.95
    assert result["review_status"] == "confirmed"
    assert result["set_resolution"] == "conflict"


def test_ocr_s_for_five_in_set_prefix():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO cards_reference (id, passcode, name) VALUES (36361633, 36361633, 'Threatening Roar')"
    )
    conn.execute(
        """INSERT INTO printings_reference (id, card_id, set_code, set_name, rarity)
           VALUES (1, 36361633, 'BP02-EN184', 'Battle Pack 2', 'Common')"""
    )
    conn.execute(
        """INSERT INTO printings_reference (id, card_id, set_code, set_name, rarity)
           VALUES (2, 36361633, '5DS3-EN036', 'Starter Deck: Duelist Toolbox', 'Common')"""
    )
    result = match_card(
        {"name": "THREATENING ROAr", "set_code": "SDS3-EN036", "passcode": "36361633"},
        Catalog(conn),
    )
    assert result["card_reference_id"] == 36361633
    assert result["printing_reference_id"] == 2
    assert result["review_status"] == "confirmed"
    assert result["set_resolution"] == "ocr_corrected"
    assert result["set_resolution_reason"] == "S↔5"


def test_ocr_i_for_one_in_set_prefix():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO cards_reference (id, passcode, name) VALUES (1, 40830387, 'Ancient Gear Fist')"
    )
    conn.execute(
        """INSERT INTO printings_reference (id, card_id, set_code, set_name, rarity)
           VALUES (1, 1, 'SD10-EN020', 'Structure Deck: Machine Re-Volt', 'Common')"""
    )
    result = match_card(
        {"name": "Ancient Gear Fist", "set_code": "SDI0-EN020", "passcode": "40830387"},
        Catalog(conn),
    )
    assert result["printing_reference_id"] == 1
    assert result["set_resolution"] == "exact"


def test_ocr_en_for_fn_only_within_language_token():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference (id, passcode, name) VALUES (1, 1, 'Safe Card')")
    conn.execute(
        "INSERT INTO printings_reference (id, card_id, set_code) VALUES (1, 1, 'PTDN-EN060')"
    )
    result = match_card(
        {"name": "Safe Card", "set_code": "PTDN-FN060", "passcode": "00000001"},
        Catalog(conn),
    )
    assert result["printing_reference_id"] == 1
    assert result["set_resolution"] == "ocr_corrected"
    assert result["set_resolution_reason"] == "EN↔FN"


def test_ambiguous_same_card_set_correction_is_rejected():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference (id, passcode, name) VALUES (1, 1, 'Safe Card')")
    conn.execute("INSERT INTO printings_reference (id, card_id, set_code) VALUES (1, 1, '5DS3-EN036')")
    conn.execute("INSERT INTO printings_reference (id, card_id, set_code) VALUES (2, 1, 'SD53-EN036')")
    result = match_card(
        {"name": "Safe Card", "set_code": "SDS3-EN036", "passcode": "00000001"},
        Catalog(conn),
    )
    assert result["printing_reference_id"] is None
    assert result["set_resolution"] == "unresolved"
    assert result["set_resolution_reason"] == "ambiguous_same_card_candidates"


def test_collector_number_substitution_is_rejected():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference (id, passcode, name) VALUES (1, 1, 'Safe Card')")
    conn.execute("INSERT INTO printings_reference (id, card_id, set_code) VALUES (1, 1, 'TEST-EN073')")
    result = match_card(
        {"name": "Safe Card", "set_code": "TEST-EN023", "passcode": "00000001"},
        Catalog(conn),
    )
    assert result["printing_reference_id"] is None
    assert result["set_resolution_reason"] == "no_safe_same_card_candidate"


def test_set_correction_cannot_identify_card():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference (id, passcode, name) VALUES (1, 1, 'Safe Card')")
    conn.execute("INSERT INTO printings_reference (id, card_id, set_code) VALUES (1, 1, '5DS3-EN036')")
    result = match_card({"name": "", "set_code": "SDS3-EN036", "passcode": ""}, Catalog(conn))
    assert result["card_reference_id"] is None
    assert result["printing_reference_id"] is None
    assert result["set_resolution"] == "unresolved"
    assert result["set_resolution_reason"] == "card_identity_unresolved"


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
    for garbled in ("1ª Edition", "pr Edition", "15º Edition", "• Edition", "T% Edition", "s Edit1on"):
        assert edition_from_text(garbled) == "1st Edition", garbled
    assert edition_from_text("Lim1ted Edition") == "Limited Edition"
    assert edition_from_text("Limiled Edition") == "Limited Edition"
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
    assert result["set_resolution"] == "exact"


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


def test_exact_set_does_not_guess_rarity():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference(id,name) VALUES(1,'Safe Card')")
    conn.executemany("INSERT INTO printings_reference(id,card_id,set_code,rarity) VALUES(?,1,'TEST-EN001',?)", [(1,'Rare'),(2,'Ultimate Rare')])
    result = match_card({'name':'Safe Card','set_code':'TEST-EN001'}, Catalog(conn))
    assert result['card_reference_id'] == 1
    assert result['printing_reference_id'] is None
    assert result['verified_set_code'] == 'TEST-EN001'
    assert result['set_resolution_reason'] == 'verified_set_multiple_rarity_printings'


if __name__ == "__main__":
    test_exact_set_does_not_guess_rarity()
    test_observed_prefix_confusions_stay_same_card()
    test_ocr_errors_resolve_dark_magician()
    test_weak_name_stays_unidentified()
    test_name_beats_conflicting_passcode()
    test_passcode_beats_conflicting_set_code()
    test_name_beats_conflicting_set_code()
    test_ocr_s_for_five_in_set_prefix()
    test_ocr_i_for_one_in_set_prefix()
    test_ocr_en_for_fn_only_within_language_token()
    test_ambiguous_same_card_set_correction_is_rejected()
    test_collector_number_substitution_is_rejected()
    test_set_correction_cannot_identify_card()
    test_olmocr_covers_needs_review()
    test_set_code_only_is_confirmed()
    test_one_digit_passcode_still_matches()
    test_leading_zero_passcode_matches_integer()
    test_apply_match_keeps_stronger_identity()
    test_edition_from_garbled_ocr()
    test_condition_from_text()
    print("test_match ok")
