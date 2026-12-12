import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import parse_ocr_fields, parse_olmocr_response, parse_vision_lines


def test_vision_lines_extract_fields():
    # Vision origin is bottom-left: card top has HIGH y. Set sits mid-right under art.
    lines = [
        {"text": "DARK MAGICIAN", "bbox": {"x": 0.1, "y": 0.88, "w": 0.8, "h": 0.08}},
        {"text": "SDY-006", "bbox": {"x": 0.55, "y": 0.42, "w": 0.2, "h": 0.04}},
        {"text": "46986414", "bbox": {"x": 0.05, "y": 0.04, "w": 0.2, "h": 0.03}},
        {"text": "1st Edition", "bbox": {"x": 0.05, "y": 0.12, "w": 0.3, "h": 0.04}},
        {"text": "Ultra Rare", "bbox": {"x": 0.6, "y": 0.12, "w": 0.3, "h": 0.04}},
        {"text": "ATK/2500 DEF/2100", "bbox": {"x": 0.4, "y": 0.08, "w": 0.5, "h": 0.04}},
    ]
    fields = parse_vision_lines(lines)
    assert fields["name"] == "DARK MAGICIAN"
    assert fields["set_code"] == "SDY-006"
    assert fields["passcode"] == "46986414"
    assert fields["edition_text"] == "1st Edition"
    assert fields["atk"] == 2500
    assert fields["def"] == 2100


def test_vision_lines_realistic_mst():
    lines = [
        {"text": "MYSTICAL SPACE TYPHOON", "bbox": {"x": 0.08, "y": 0.88, "w": 0.84, "h": 0.08}},
        {"text": "SDMA-EN020", "bbox": {"x": 0.55, "y": 0.44, "w": 0.28, "h": 0.04}},
        {"text": "05318639", "bbox": {"x": 0.05, "y": 0.05, "w": 0.18, "h": 0.03}},
    ]
    fields = parse_vision_lines(lines)
    assert "mystical space typhoon" in (fields["name"] or "").lower()
    assert fields["set_code"] == "SDMA-EN020"
    assert fields["passcode"] == "05318639"


def test_suffix_not_passcode():
    from_en = parse_ocr_fields("Some Card", {"passcode": "EN027"})
    assert from_en["passcode"] == ""
    from_fn = parse_ocr_fields("Some Card", {"passcode": "FN020"})
    assert from_fn["passcode"] == ""
    lines = [
        {"text": "SOME CARD", "bbox": {"x": 0.1, "y": 0.88, "w": 0.7, "h": 0.08}},
        {"text": "EN027", "bbox": {"x": 0.62, "y": 0.42, "w": 0.15, "h": 0.04}},
        {"text": "FN020", "bbox": {"x": 0.08, "y": 0.20, "w": 0.14, "h": 0.04}},
    ]
    fields = parse_vision_lines(lines)
    assert fields["passcode"] == ""
    assert fields["passcode"] not in ("EN027", "FN020")


def test_split_set_tokens_join():
    # image-top y 0.48–0.72, x>0.40 → Vision y = 1 - image-top ≈ 0.28–0.52
    lines = [
        {"text": "THE WARRIOR RETURNING ALIVE", "bbox": {"x": 0.08, "y": 0.88, "w": 0.84, "h": 0.08}},
        {"text": "YS11", "bbox": {"x": 0.55, "y": 0.42, "w": 0.12, "h": 0.04}},
        {"text": "EN027", "bbox": {"x": 0.70, "y": 0.41, "w": 0.14, "h": 0.04}},
        {"text": "95281259", "bbox": {"x": 0.05, "y": 0.04, "w": 0.18, "h": 0.03}},
    ]
    fields = parse_vision_lines(lines)
    assert fields["set_code"] == "YS11-EN027"
    assert fields["passcode"] != "EN027"


def test_olmocr_junk_passcode_dropped():
    raw = '{"name":"The Warrior Returning Alive","set_code":"YS11-EN027","passcode":"EN027","raw_text":"Warrior"}'
    fields = parse_olmocr_response(raw)
    assert fields["passcode"] == ""
    via_fields = parse_ocr_fields("", {"name": "X", "passcode": "EN027"})
    assert via_fields["passcode"] == ""


def test_spell_card_not_rarity():
    fields = parse_ocr_fields(
        "Mystical Space Typhoon\n[SPELL CARD]",
        {"rarity_text": "[SPELL CARD]"},
    )
    assert fields["rarity_text"] != "[SPELL CARD]"
    assert "[" not in (fields["rarity_text"] or "")


def test_model_split_collector_suffix():
    fields = parse_olmocr_response('{"name":"Nightmare\'s Steelcage","set_code":"SDMA","passcode":"EN021"}')
    assert fields["set_code"] == "SDMA-EN021"
    assert fields["passcode"] == ""
    for value in ("46986414", "021", "EN02", "EN021 extra"):
        fields = parse_ocr_fields("", {"set_code": "SDMA", "passcode": value})
        assert fields["set_code"] == "SDMA"


def test_olmocr_edition_needs_evidence():
    invented = '{"name":"Short Circuit","set_code":"ABPF-EN065","edition_text":"1st Edition","raw_text":"Activate only if you control 3 or more Batteryman monsters."}'
    assert parse_olmocr_response(invented)["edition_text"] == ""
    seen = '{"name":"Short Circuit","set_code":"ABPF-EN065","edition_text":"1st Edition","raw_text":"SHORT CIRCUIT\\n1st Edition ABPF-EN065"}'
    assert parse_olmocr_response(seen)["edition_text"] == "1st Edition"


def test_olmocr_strict_json():
    raw = '{"name":"Blue-Eyes White Dragon","set_code":"LOB-001","passcode":"89631139","edition_text":"","rarity_text":"Ultra Rare","type_text":"Dragon","attribute":"LIGHT","atk":3000,"def":2500,"description":"This legendary dragon","raw_text":"Blue-Eyes"}'
    fields = parse_olmocr_response(raw)
    assert fields["status"] == "ok"
    assert fields["name"] == "Blue-Eyes White Dragon"
    assert fields["set_code"] == "LOB-001"
    assert fields["passcode"] == "89631139"


def test_olmocr_fenced_json():
    raw = "```json\n{\"name\":\"Time Wizard\",\"set_code\":\"MRD-065\",\"passcode\":\"71625222\",\"raw_text\":\"Time Wizard\"}\n```"
    fields = parse_olmocr_response(raw)
    assert fields["name"] == "Time Wizard"
    assert fields["set_code"] == "MRD-065"


def test_olmocr_natural_text_wrapper():
    raw = '{"primary_language":"en","natural_text":"Dark Magician\\nSDY-006\\n46986414\\n1st Edition"}'
    fields = parse_olmocr_response(raw)
    assert fields["set_code"] == "SDY-006"
    assert fields["passcode"] == "46986414"
    assert "Dark Magician" in fields["name"]


def test_olmocr_garbage():
    fields = parse_olmocr_response("not json at all")
    assert fields["status"] == "invalid_json"


def test_bracket_type_is_not_name():
    fields = parse_ocr_fields(
        "Roll Out!\n[TRAP CARD]\nSD10-EN037\n91597389",
        {"name": "[TRAP CARD]"},
    )
    assert fields["name"] == "Roll Out!"
    assert fields["set_code"] == "SD10-EN037"
    assert fields["passcode"] == "91597389"


def test_malformed_heading_is_not_name():
    for heading in ("[SPELL CARDI", "[TRAP CARD1", "[SPELL CARD] (★)", "SPELL CARD"):
        lines = [
            {"text": "Worm Bait", "bbox": {"x": 0.1, "y": 0.90}},
            {"text": heading, "bbox": {"x": 0.5, "y": 0.82}},
        ]
        assert parse_vision_lines(lines)["name"] == "Worm Bait"
        assert parse_ocr_fields("Worm Bait\n" + heading, {"name": heading})["name"] == "Worm Bait"
        assert parse_ocr_fields(heading, {"name": heading})["name"] == ""
    assert parse_ocr_fields("Spell Card Exchange")["name"] == "Spell Card Exchange"


def test_parse_ocr_fields_from_blob():
    fields = parse_ocr_fields("Summoned Skull\nMRL-010\n70781052\nLimited Edition\nATK/2500 DEF/1200")
    assert fields["set_code"] == "MRL-010"
    assert fields["passcode"] == "70781052"
    assert fields["edition_text"] == "Limited Edition"


if __name__ == "__main__":
    test_vision_lines_extract_fields()
    test_vision_lines_realistic_mst()
    test_suffix_not_passcode()
    test_split_set_tokens_join()
    test_olmocr_junk_passcode_dropped()
    test_spell_card_not_rarity()
    test_model_split_collector_suffix()
    test_olmocr_strict_json()
    test_olmocr_fenced_json()
    test_olmocr_natural_text_wrapper()
    test_olmocr_garbage()
    test_parse_ocr_fields_from_blob()
    test_bracket_type_is_not_name()
    test_malformed_heading_is_not_name()
    print("test_ocr_parse ok")
