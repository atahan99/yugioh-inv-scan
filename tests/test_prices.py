import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collection_value
from db import SCHEMA, insert_price, latest_prices, newest_price_times, prune_price_history
from reference import (
    display_prices,
    listed_amount,
    stale_price_ids,
    store_marketplace_prices,
    update_printing_set_prices,
)


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO cards_reference (id, name) VALUES (1, 'Dark Magician')")
    return conn


def test_store_and_stale():
    conn = _conn()
    n = store_marketplace_prices(
        conn,
        1,
        {
            "tcgplayer_price": "1.50",
            "cardmarket_price": "0.90",
            "ebay_price": "2",
            "amazon_price": "0",
            "coolstuffinc_price": "1.25",
        },
        "2020-01-01T00:00:00+00:00",
    )
    assert n == 4
    times = newest_price_times(conn, [1])
    assert times[1] == "2020-01-01T00:00:00+00:00"
    assert stale_price_ids(conn, [1], max_age=60) == [1]
    assert stale_price_ids(conn, [2], max_age=60) == [2]
    insert_price(conn, 1, None, "tcgplayer", 9, "USD", 9, "2099-01-01T00:00:00+00:00")
    assert stale_price_ids(conn, [1], max_age=60) == []


def test_listed_amount_uses_one_source():
    prices = {
        "estimate": {"usd": 2.0, "eur": 1.8, "try": 90.0},
        "sources": {"tcgplayer": {"usd": 1.5, "eur": 1.3, "try": 70.0}},
    }
    assert listed_amount(prices, "")["usd"] == 2.0
    assert listed_amount(prices, "tcgplayer")["usd"] == 1.5
    assert listed_amount(prices, "ebay") is None
    assert listed_amount({}, "tcgplayer") is None


def test_collection_value_prefers_tcgplayer_and_keeps_the_high_quote():
    conn = _conn()
    conn.execute("INSERT INTO scans (source_pdf, source_page, status) VALUES ('t.pdf', 1, 'done')")
    conn.execute(
        """INSERT INTO inventory (
               id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h,
               image_path, card_reference_id, edition, condition, review_status, created_at
           ) VALUES (1, '01', 1, 0, 0, 1, 1, 'x.png', 1, 'unknown', 'Unknown', 'confirmed', '2026-01-01')"""
    )
    insert_price(conn, 1, None, "tcgplayer", 10, "USD", 10, "2026-01-01T00:00:00+00:00")
    insert_price(conn, 1, None, "cardmarket", 20, "USD", 20, "2026-01-01T00:00:00+00:00")
    estimate = collection_value(conn, {})
    assert estimate["average"]["usd"] == 10.0
    assert estimate["low"]["usd"] == 10.0
    assert estimate["high"]["usd"] == 20.0
    assert "source" not in estimate
    tcg = collection_value(conn, {}, market="tcgplayer")
    assert tcg["average"]["usd"] == 10.0
    assert tcg["low"]["usd"] == 10.0
    assert tcg["high"]["usd"] == 20.0
    assert tcg["source"]["usd"] == 10.0
    assert tcg["source_priced"] == 1


def test_printing_price_raises_tcgplayer_and_fallback_uses_the_highest_quote():
    shown = display_prices(
        {
            "tcgplayer": {"price": 10, "currency": "USD", "price_usd": 10, "fetched_at": "2026-01-01"},
            "ebay": {"price": 15, "currency": "USD", "price_usd": 15, "fetched_at": "2026-01-01"},
        },
        {},
        printing_price=40,
    )
    assert shown["sources"]["tcgplayer"]["usd"] == 40
    assert shown["preferred"]["usd"] == 40
    assert shown["low"]["usd"] == 40
    assert shown["high"]["usd"] == 40

    fallback = display_prices(
        {
            "ebay": {"price": 4, "currency": "USD", "price_usd": 4, "fetched_at": "2026-01-01"},
            "amazon": {"price": 9, "currency": "USD", "price_usd": 9, "fetched_at": "2026-01-01"},
        },
        {},
    )
    assert fallback["preferred"]["usd"] == 9
    assert fallback["low"]["usd"] == 9
    assert fallback["high"]["usd"] == 9


def test_update_printing_set_prices_writes_the_matching_rarity():
    conn = _conn()
    conn.execute(
        """INSERT INTO printings_reference (id, card_id, set_code, set_name, rarity, set_price)
           VALUES (1, 1, 'LOB-EN005', 'Legend of Blue Eyes', 'Ultra Rare', 1)"""
    )
    n = update_printing_set_prices(
        conn,
        {
            "id": 1,
            "card_sets": [
                {"set_code": "LOB-EN005", "set_rarity": "Ultra Rare", "set_price": "74.49"},
                {"set_code": "LOB-EN005", "set_rarity": "Common", "set_price": "0.16"},
            ],
        },
    )
    assert n == 1
    assert conn.execute("SELECT set_price FROM printings_reference WHERE id = 1").fetchone()[0] == 74.49


def test_prune_keeps_newest_per_card_printing_and_source():
    """Old refreshes go; the newest row per source and the printing snapshot stay."""
    conn = _conn()
    insert_price(conn, 1, None, "tcgplayer", 1, "USD", 1, "2020-01-01T00:00:00+00:00")
    insert_price(conn, 1, None, "tcgplayer", 2, "USD", 2, "2021-01-01T00:00:00+00:00")
    insert_price(conn, 1, None, "ebay", 3, "USD", 3, "2020-01-01T00:00:00+00:00")
    insert_price(conn, 1, 7, "ygoprodeck_set", 4, "USD", 4, "2019-01-01T00:00:00+00:00")
    assert prune_price_history(conn) == 1
    newest = latest_prices(conn, 1, 7)
    assert {k: r["price"] for k, r in newest.items()} == {"tcgplayer": 2, "ebay": 3, "ygoprodeck_set": 4}
    assert prune_price_history(conn) == 0


if __name__ == "__main__":
    test_store_and_stale()
    test_listed_amount_uses_one_source()
    test_collection_value_prefers_tcgplayer_and_keeps_the_high_quote()
    test_printing_price_raises_tcgplayer_and_fallback_uses_the_highest_quote()
    test_update_printing_set_prices_writes_the_matching_rarity()
    test_prune_keeps_newest_per_card_printing_and_source()
    print("test_prices ok")
