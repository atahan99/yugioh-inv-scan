import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf

from app import write_collection_grid_pdf, write_collection_pdf, write_simple_pdf


def _item(tmp, **overrides):
    thumb = tmp / "0047.png"
    if not thumb.exists():
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 16, 22), 0)
        pix.clear_with(80)
        pix.save(str(thumb))
    row = {
        "card_uid": "0047",
        "card_name": "Lightning Blade",
        "set_code": "LOD-EN000",
        "card_type": "Spell Card",
        "rarity": "Ultra Rare",
        "edition": "1st Edition",
        "card_description": "Equip only to a Warrior monster.",
        "card_attribute": "SPELL",
        "thumb_path": str(thumb),
        "source_pdf": "YugiohPart1.pdf",
        "source_page": 7,
        "condition": "Unknown",
        "prices": {"estimate": {"usd": 9999.0}},
    }
    row.update(overrides)
    return row


def test_pdf_includes_image_and_omits_source():
    tmp = Path(tempfile.mkdtemp())
    dest = tmp / "out.pdf"
    write_collection_pdf(dest, [_item(tmp)], include_prices=True)
    doc = pymupdf.open(dest)
    text = doc[0].get_text()
    assert "LIGHTNING BLADE" in text
    assert "0047" in text
    assert "LOD-EN000" in text
    assert "YugiohPart1.pdf" not in text
    assert "Condition" not in text
    assert "Equip only to a Warrior monster." in text
    assert "9,999.00" in text
    assert doc[0].get_images()
    doc.close()


def test_pdf_without_prices():
    tmp = Path(tempfile.mkdtemp())
    dest = tmp / "out.pdf"
    write_collection_pdf(dest, [_item(tmp)], include_prices=False)
    text = pymupdf.open(dest)[0].get_text()
    assert "LIGHTNING BLADE" in text
    assert "Price" not in text
    assert "9,999.00" not in text
    assert "YugiohPart1.pdf" not in text
    assert "Condition" not in text
    assert "Equip only to a Warrior monster." in text


def test_pdf_grid_is_7x5_without_prices():
    tmp = Path(tempfile.mkdtemp())
    dest = tmp / "grid.pdf"
    items = [_item(tmp, card_uid=f"{i:04d}", card_name=f"Card {i}") for i in range(1, 37)]
    write_collection_grid_pdf(dest, items)
    doc = pymupdf.open(dest)
    assert len(doc) == 2
    assert abs(doc[0].rect.width - 842) < 1
    assert abs(doc[0].rect.height - 595) < 1
    text = doc[0].get_text()
    assert "CARD 1" in text
    assert "0001" in text
    assert "1st Edition" in text
    assert "Ultra Rare" in text
    assert "Spell Card" in text
    assert "Equip only to a Warrior monster." not in text
    assert "9,999.00" not in text
    assert "Price" not in text
    assert "YugiohPart1.pdf" not in text
    assert doc[0].get_images()
    assert "CARD 36" in doc[1].get_text()
    doc.close()


def test_pdf_grid_6x4():
    tmp = Path(tempfile.mkdtemp())
    dest = tmp / "grid.pdf"
    items = [_item(tmp, card_uid=f"{i:04d}", card_name=f"Card {i}") for i in range(1, 26)]
    write_collection_grid_pdf(dest, items, cols=6, rows=4)
    doc = pymupdf.open(dest)
    assert len(doc) == 2
    assert "CARD 1" in doc[0].get_text()
    assert "CARD 25" in doc[1].get_text()
    assert "9,999.00" not in doc[0].get_text()
    doc.close()


def test_simple_pdf_is_dense_and_merges_duplicates():
    dest = Path(tempfile.mkdtemp()) / "simple.pdf"
    price = {"preferred": {"usd": 1.234, "try": 63.189}}
    items = [{"card_name": f"Card {i}", "edition": "1st Edition", "card_type": "Effect Monster", "prices": price} for i in range(181)]
    items += [{"card_name": "Twin", "rarity": "Ultra Rare", "edition": "N/A", "card_type": "Spell Card", "prices": {}}] * 2
    write_simple_pdf(dest, items)
    with pymupdf.open(dest) as doc:
        assert len(doc) == 2
        text = "".join(page.get_text() for page in doc)
    assert text.count("Twin") == 1 and "2x" in text and "Unl\n" in text and "Spell\n" in text
    assert "183 cards" in text and "182 lines" in text and "1.23" in text and "63.19" in text
    assert all(f"Card {i}\n" in text for i in range(181))


if __name__ == "__main__":
    test_simple_pdf_is_dense_and_merges_duplicates()
    test_pdf_includes_image_and_omits_source()
    test_pdf_without_prices()
    test_pdf_grid_is_7x5_without_prices()
    test_pdf_grid_6x4()
    print("test_export_pdf ok")
