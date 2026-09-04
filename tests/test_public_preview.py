import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app, collection_link_args, filters_active, is_collection_grid, is_public_preview


def test_is_public_preview():
    with app.test_request_context("/"):
        assert is_public_preview() is False
    with app.test_request_context("/?public=1"):
        assert is_public_preview() is True
    with app.test_request_context("/", headers={"Cookie": "hide_prices=1"}):
        assert is_public_preview() is True
    with app.test_request_context("/?public=0", headers={"Cookie": "hide_prices=0"}):
        assert is_public_preview() is False


def test_collection_link_args_keeps_filters():
    with app.test_request_context("/?q=typhoon&review=confirmed&sort=id&page=1"):
        args = collection_link_args()
        assert args == {"q": "typhoon", "review": "confirmed"}
        assert filters_active(args) is True
    with app.test_request_context("/?sort=name"):
        assert collection_link_args() == {"sort": "name"}
        assert filters_active() is False
    with app.test_request_context("/"):
        assert collection_link_args() == {}
        assert filters_active() is False


def test_collection_grid_view():
    with app.test_request_context("/"):
        assert is_collection_grid() is False
    with app.test_request_context("/?view=grid"):
        assert is_collection_grid() is True
        assert collection_link_args()["view"] == "grid"
        assert filters_active() is False
    with app.test_request_context("/?market=tcgplayer"):
        assert collection_link_args() == {"market": "tcgplayer"}
        assert filters_active() is False
    with app.test_request_context("/?market=not-a-shop"):
        assert collection_link_args() == {}


if __name__ == "__main__":
    test_is_public_preview()
    test_collection_link_args_keeps_filters()
    test_collection_grid_view()
    print("test_public_preview ok")
