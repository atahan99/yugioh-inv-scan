import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import collection_value
from db import SCHEMA, insert_price, newest_price_times
from reference import listed_amount, stale_price_ids, store_marketplace_prices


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


def test_collection_value_keeps_estimate_when_source_filtered():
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
    assert estimate["average"]["usd"] == 15.0
    assert "source" not in estimate
    tcg = collection_value(conn, {}, market="tcgplayer")
    assert tcg["average"]["usd"] == 15.0
    assert tcg["low"]["usd"] == 10.0
    assert tcg["high"]["usd"] == 20.0
    assert tcg["source"]["usd"] == 10.0
    assert tcg["source_priced"] == 1


if __name__ == "__main__":
    test_store_and_stale()
    test_listed_amount_uses_one_source()
    test_collection_value_keeps_estimate_when_source_filtered()
    print("test_prices ok")
