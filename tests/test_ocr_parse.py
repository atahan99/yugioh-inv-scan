import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import parse_ocr_fields, parse_olmocr_response, parse_vision_lines


def test_vision_lines_extract_fields():
    lines = [
        {"text": "DARK MAGICIAN", "bbox": {"x": 0.1, "y": 0.88, "w": 0.8, "h": 0.08}},
        {"text": "SDY-006", "bbox": {"x": 0.05, "y": 0.04, "w": 0.2, "h": 0.04}},
        {"text": "46986414", "bbox": {"x": 0.35, "y": 0.03, "w": 0.2, "h": 0.03}},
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


def test_parse_ocr_fields_from_blob():
    fields = parse_ocr_fields("Summoned Skull\nMRL-010\n70781052\nLimited Edition\nATK/2500 DEF/1200")
    assert fields["set_code"] == "MRL-010"
    assert fields["passcode"] == "70781052"
    assert fields["edition_text"] == "Limited Edition"


if __name__ == "__main__":
    test_vision_lines_extract_fields()
    test_olmocr_strict_json()
    test_olmocr_fenced_json()
    test_olmocr_natural_text_wrapper()
    test_olmocr_garbage()
    test_parse_ocr_fields_from_blob()
    print("test_ocr_parse ok")
