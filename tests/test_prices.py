import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import SCHEMA, insert_price, newest_price_times
from reference import stale_price_ids, store_marketplace_prices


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


if __name__ == "__main__":
    test_store_and_stale()
    print("test_prices ok")
