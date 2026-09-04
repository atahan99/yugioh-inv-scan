import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db import SCHEMA
from reference import Catalog, import_reference_supplements, match_card


def test_sourced_tokens_are_unique_idempotent_and_do_not_override_catalog():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.executemany('INSERT INTO cards_reference(id,name) VALUES(?,?)', [(1,'Grinder Token'),(2,'Skyblaster Token')])
    assert import_reference_supplements(conn) == 2
    assert import_reference_supplements(conn) == 0
    match = match_card({'name':'Token','set_code':'TKN3-EN001'}, Catalog(conn))
    assert match['card_reference_id'] == 1
    assert match['printing_reference_id'] is not None
    assert match['review_status'] == 'confirmed'
    row = conn.execute("SELECT * FROM printings_reference WHERE set_code='TKN3-EN001'").fetchone()
    assert row['rarity'] == 'Common' and row['set_price'] is None
    conn.execute("UPDATE printings_reference SET rarity='Existing upstream value' WHERE set_code='TKN3-EN001'")
    assert import_reference_supplements(conn) == 0
    assert conn.execute("SELECT rarity FROM printings_reference WHERE set_code='TKN3-EN001'").fetchone()[0] == 'Existing upstream value'
    conn.close()


if __name__ == '__main__':
    test_sourced_tokens_are_unique_idempotent_and_do_not_override_catalog()
    print('test_reference_supplements ok')
