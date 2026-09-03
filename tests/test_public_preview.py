import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app, is_public_preview


def test_is_public_preview():
    with app.test_request_context("/"):
        assert is_public_preview() is False
    with app.test_request_context("/?public=1"):
        assert is_public_preview() is True
    with app.test_request_context("/", headers={"Cookie": "hide_prices=1"}):
        assert is_public_preview() is True
    with app.test_request_context("/?public=0", headers={"Cookie": "hide_prices=0"}):
        assert is_public_preview() is False


if __name__ == "__main__":
    test_is_public_preview()
    print("test_public_preview ok")
