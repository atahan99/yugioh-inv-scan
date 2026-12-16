import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import csv_cell, sell_lines
from db import SCHEMA
import reference
from reference import display_prices, refresh_tcgplayer_prices, set_key, tcgplayer_printing_price


def _conn(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.executemany(
        """INSERT INTO tcgplayer_prices (product_id, sub_type, set_key, rarity, name, url, low, mid, high, market, fetched_at)
           VALUES (?, ?, ?, ?, 'X', 'https://www.tcgplayer.com/product/1', ?, ?, ?, ?, '2026-12-11T00:00:00+00:00')""",
        rows,
    )
    return conn


def test_set_key():
    assert set_key("LOB-EN027") == set_key("LOB-027") == set_key("lob-e027") == "LOB-027"
    assert set_key("SOVR-EN000") == "SOVR-000"
    assert set_key("weird") == "WEIRD"


def test_edition_and_rarity_match():
    conn = _conn([
        (1, "Unlimited", "LOB-027", "Rare", 0.15, 0.5, 19.0, 0.54),
        (1, "1st Edition", "LOB-027", "Rare", 4.99, 9.41, 95.0, 12.79),
    ])
    first = tcgplayer_printing_price(conn, "LOB-EN027", "Rare", "1st Edition")
    assert first["market"] == 12.79 and first["match"] == "exact"
    assert tcgplayer_printing_price(conn, "LOB-EN027", "Rare", "N/A")["market"] == 0.54
    assert tcgplayer_printing_price(conn, "XXX-EN001", "Rare", "N/A") is None


def test_ambiguous_rarity_and_reprint():
    conn = _conn([
        (1, "Unlimited", "LODT-001", "Secret Rare", 1, 50, 90, 55.0),
        (1, "1st Edition", "LODT-001", "Secret Rare", 1, 90, 200, 108.0),
        (2, "Unlimited", "LODT-001", "Ghost Rare", 1, 120, 300, 139.0),
        (3, "Unlimited", "LODT-001", "Secret Rare", 1, 20, 40, 22.0),  # reprint group, Unlimited only
    ])
    # Rarity unknown: several products, don't guess.
    assert tcgplayer_printing_price(conn, "LODT-EN001", None, "1st Edition") is None
    # 1st Edition exists only in the original set, so it settles the reprint ambiguity.
    assert tcgplayer_printing_price(conn, "LODT-EN001", "Secret Rare", "1st Edition")["market"] == 108.0
    # Unlimited exists in both: ambiguous.
    assert tcgplayer_printing_price(conn, "LODT-EN001", "Secret Rare", "N/A") is None


def test_no_sales_edition_uses_sold_edition():
    conn = _conn([
        (1, "Unlimited", "SDMA-021", "Common", 49.56, 49.56, 49.56, None),  # one stray listing, never sold
        (1, "1st Edition", "SDMA-021", "Common", 0.1, 0.49, 19.59, 0.51),
    ])
    hit = tcgplayer_printing_price(conn, "SDMA-EN021", "Common", "N/A")
    assert hit["market"] == 0.51 and hit["match"] == "no-sales"
    view = display_prices({}, {"USD/TRY": {"rate": 30.0}}, None, hit)
    assert view["best"]["usd"] == 0.51  # the $49.56 Mid is ignored


def test_edition_fallback_single_row():
    conn = _conn([(1, "1st Edition", "SDK-001", "Ultra Rare", 1, 2, 3, 1.5)])
    hit = tcgplayer_printing_price(conn, "SDK-001", "Ultra Rare", "N/A")
    assert hit["match"] == "edition-fallback" and hit["market"] == 1.5


def test_best_is_max_market_mid():
    fx = {"USD/TRY": {"rate": 30.0}}
    tcg = {"low": 1, "mid": 9.41, "high": 95, "market": 12.79, "match": "exact"}
    view = display_prices({}, fx, None, tcg)
    assert view["preferred"]["usd"] == 12.79
    assert view["best"]["usd"] == 12.79
    view = display_prices({}, fx, None, {**tcg, "mid": 20.0})
    assert view["best"]["usd"] == 20.0 and view["preferred"]["usd"] == 12.79
    view = display_prices({}, fx, None, {**tcg, "market": 0.65, "mid": 39.59})
    assert view["best"]["usd"] == 0.65  # stray-listing Mid ignored
    assert view["match"] == "exact"


def test_sell_lines_group_and_sort():
    def item(uid, name, usd):
        return {"card_uid": uid, "card_name": name, "set_code": "LOB-EN001", "rarity": "Rare", "edition": "N/A",
                "prices": {"best": {"usd": usd}, "preferred": {"usd": usd}, "match": "exact", "sources": {}}}
    lines = sell_lines([item("1", "Cheap", 1.0), item("2", "Dear", 5.0), item("3", "Cheap", 1.0)], "best", {"USD/TRY": {"rate": 30.0}})
    assert [line["name"] for line in lines] == ["Dear", "Cheap"]
    assert lines[1]["qty"] == 2 and lines[1]["total"] == 2.0 and lines[1]["totals"]["try"] == 60.0
    assert lines[0]["edition"] == "Unlimited"
    thin = item("4", "Spike", 44.0)
    thin["prices"]["sources"] = {"tcgplayer": {"low": 0.35}}
    assert sell_lines([thin], "best")[0]["match"] == "thin"


def test_refresh_fetches_aliased_groups():
    """WCPS cards live in TCGplayer group 351, whose abbreviation is blank."""
    calls = []

    def fake(path):
        calls.append(path)
        if path == "/groups":
            return [{"groupId": 351, "abbreviation": ""}, {"groupId": 9, "abbreviation": "XXX"}]
        if path.endswith("/products"):
            return [{"productId": 5, "name": "Chimaera", "extendedData": [{"name": "Number", "value": "WCPS-EN701"}]}]
        return [{"productId": 5, "subTypeName": "Unlimited", "marketPrice": 12.0}]

    conn = _conn([])
    real, reference._tcgcsv = reference._tcgcsv, fake
    try:
        assert refresh_tcgplayer_prices(conn, ["WCPS-EN701"], force=True) == 1
    finally:
        reference._tcgcsv = real
    assert calls == ["/groups", "/351/products", "/351/prices"]
    assert tcgplayer_printing_price(conn, "WCPS-EN701", "Ultra Rare", "1st Edition")["market"] == 12.0



def _history(conn, rows):
    conn.executemany(
        """INSERT INTO tcgplayer_price_history (product_id, sub_type, month, set_key, rarity, name, url, low, mid, high, market)
           VALUES (?, ?, ?, ?, ?, 'X', 'https://www.tcgplayer.com/product/1', ?, ?, ?, ?)""",
        rows,
    )


def test_history_last_sold_and_peak():
    conn = _conn([(1, "1st Edition", "AAA-001", "Rare", 30.0, 40.0, 50.0, None),  # no sale today
                  (1, "Unlimited", "AAA-001", "Rare", 1.0, 2.0, 3.0, 2.0)])
    _history(conn, [(1, "1st Edition", "2024-05", "AAA-001", "Rare", None, None, None, 45.0),
                    (1, "1st Edition", "2025-03", "AAA-001", "Rare", None, None, None, 25.0)])
    hit = tcgplayer_printing_price(conn, "AAA-EN001", "Rare", "1st Edition")
    # Its own last sale beats borrowing the Unlimited price; peak is the best month.
    assert hit["market"] == 25.0 and hit["match"] == "last-sold 2025-03"
    assert hit["peak"] == 45.0 and hit["peak_month"] == "2024-05"


def test_history_only_product_is_old_listing():
    conn = _conn([])  # TCGplayer lists the card but has no price today (e.g. WCPS-EN701)
    _history(conn, [(9, "Limited", "2024-03", "WCPS-701", "Ultra Rare", 600.0, 600.0, 600.0, None)])
    hit = tcgplayer_printing_price(conn, "WCPS-EN701", "Ultra Rare", "Limited Edition")
    assert hit["mid"] == 600.0 and hit["market"] is None and hit["match"] == "old-listing 2024-03"



def test_csv_cells_cannot_run_formulas():
    assert csv_cell("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    assert csv_cell("@SUM(A1)") == "'@SUM(A1)" and csv_cell("-1+2") == "'-1+2"
    assert csv_cell("Dark Magician") == "Dark Magician" and csv_cell(-1.5) == -1.5 and csv_cell(None) is None


def test_sell_lines_drop_non_tcgplayer_links():
    item = {"card_name": "X", "set_code": "AAA-EN001", "rarity": "Rare", "edition": "N/A", "card_uid": "1",
            "prices": {"preferred": {"usd": 1.0}, "sources": {"tcgplayer": {"url": "javascript:alert(1)"}}}}
    assert sell_lines([item])[0]["url"] == ""
    item["prices"]["sources"]["tcgplayer"]["url"] = "https://www.tcgplayer.com/product/1"
    assert sell_lines([item])[0]["url"] == "https://www.tcgplayer.com/product/1"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("test_tcgplayer_prices ok")
