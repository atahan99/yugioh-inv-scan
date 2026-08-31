import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reference import (
    _buy_links_from_html,
    _marketplace_from_card,
    _unwrap_tcgplayer,
    marketplace_links,
)


def run():
    assert marketplace_links(None) == {}
    searches = marketplace_links("Dark Magician")
    assert searches["tcgplayer"].startswith("https://www.tcgplayer.com/search/")
    assert "Dark+Magician" in searches["cardmarket"]
    assert "cardinfo.php" not in "".join(searches.values())

    affiliate = (
        "https://partner.tcgplayer.com/c/5616751/1830156/21018"
        "?u=https%3A%2F%2Fwww.tcgplayer.com%2Fproduct%2F26598%2Fchimaera"
    )
    assert _unwrap_tcgplayer(affiliate) == "https://www.tcgplayer.com/product/26598/chimaera"

    card = {
        "card_sets": [
            {
                "set_code": "WCPS-EN701",
                "set_url": affiliate,
            }
        ]
    }
    html = (
        '<a href="https://www.cardmarket.com/en/YuGiOh/Cards/Chimaera%2C-the-Master-of-Beasts'
        '?utm_source=ygoprodeck">Cardmarket</a>'
        '<a href="https://www.cardmarket.com/en/YuGiOh/Cards/Dark-Magician?utm_source=ygoprodeck">Keep</a>'
        '<a href="https://www.cardmarket.com/en/YuGiOh">Home</a>'
        '<a href="https://www.ebay.com/itm/123">eBay</a>'
    )
    links = _marketplace_from_card("Chimaera, the Master of Beasts", card, "WCPS-EN701", html)
    assert links["tcgplayer"] == "https://www.tcgplayer.com/product/26598/chimaera"
    assert links["cardmarket"].endswith("/Cards/Dark-Magician")
    assert "utm_" not in links["cardmarket"]
    assert links["ebay"] == "https://www.ebay.com/itm/123"
    assert "amazon.com/s" in links["amazon"]
    comma_only = _marketplace_from_card(
        "Chimaera, the Master of Beasts",
        card,
        "WCPS-EN701",
        '<a href="https://www.cardmarket.com/en/YuGiOh/Cards/Chimaera%2C-the-Master-of-Beasts">x</a>',
    )
    assert "Products/Search" in comma_only["cardmarket"]
    assert _buy_links_from_html('<a href="https://www.tcgplayer.com/search/yugioh/product?q=x">x</a>') == {}
    print("test_marketplace_links ok")


if __name__ == "__main__":
    run()
