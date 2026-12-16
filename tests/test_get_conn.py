import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app


def test_each_request_gets_its_own_connection_and_closes_it():
    barrier = Barrier(4)

    def grab(_):
        with app.app.app_context():
            barrier.wait()
            conn = app.get_conn()
            assert app.get_conn() is conn
            conn.close.assert_not_called()
        conn.close.assert_called_once()
        return conn

    with patch("app.db.connect", side_effect=lambda: Mock()), patch("app.init_db") as init, patch("app._db_ready", False):
        with ThreadPoolExecutor(4) as pool:
            conns = list(pool.map(grab, range(4)))
    assert len({id(conn) for conn in conns}) == 4
    assert init.call_count == 1


if __name__ == "__main__":
    test_each_request_gets_its_own_connection_and_closes_it()
    print("test_get_conn ok")
