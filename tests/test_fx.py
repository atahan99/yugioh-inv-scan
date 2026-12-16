import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import cash
from reference import convert_amount, price_stats


def test_currency_conversion():
    fx = {
        "USD/EUR": {"rate": 0.92, "fetched_at": "2026-01-01T00:00:00+00:00"},
        "USD/TRY": {"rate": 34.5, "fetched_at": "2026-01-01T00:00:00+00:00"},
    }
    fx["USD/GBP"] = {"rate": 0.78}
    out = convert_amount(10.0, None, fx)
    assert abs(out["gbp"] - 7.8) < 1e-9 and out["cad"] is None  # no CAD rate yet
    assert cash(out, "gbp") == "£7.80" and cash(out, "cad") == "—" and cash(None, "usd") == "—"
    assert abs(out["eur"] - 9.2) < 1e-9
    assert abs(out["try"] - 345.0) < 1e-9
    from_eur = convert_amount(None, 9.2, fx)
    assert abs(from_eur["usd"] - 10.0) < 1e-9 and from_eur["eur"] == 9.2


def test_median_ignores_zeros():
    stats = price_stats([0, None, 2, 4, 6])
    assert stats["min"] == 2
    assert stats["max"] == 6
    assert stats["median"] == 4
    assert stats["avg"] == 4
    empty = price_stats([0, None, 0])
    assert empty["median"] is None


if __name__ == "__main__":
    test_currency_conversion()
    test_median_ignores_zeros()
    print("test_fx ok")
