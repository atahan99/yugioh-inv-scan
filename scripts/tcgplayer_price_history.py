"""Import monthly TCGplayer prices since Feb 2024 from tcgcsv.com's daily archives.

Fills tcgplayer_price_history with one snapshot per month for every product in the sets you own.
The price lookup uses it for the last real sale when today's Market is empty, and for each card's
peak Market. Months already imported are skipped, so re-running only fetches new months.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from db import connect, init_db  # noqa: E402
from reference import (  # noqa: E402
    HTTP_HEADERS, WRITE_LOCK, _price, _tcgcsv, owned_tcgplayer_groups, tcgplayer_product_info,
)

ARCHIVE_URL = "https://tcgcsv.com/archive/tcgplayer/prices-{day}.ppmd.7z"
FIRST_DAY = date(2024, 2, 8)  # first archive tcgcsv publishes


def snapshot_days(today):
    """The archive date for each month: Feb 2024 starts on the 8th, later months on the 1st."""
    days, d = [FIRST_DAY], date(2024, 3, 1)
    while d <= today:
        days.append(d)
        d = date(d.year + d.month // 12, d.month % 12 + 1, 1)
    return days


def month_prices(day, group_ids, tmp):
    """Yu-Gi-Oh prices rows for the owned groups on one archive day."""
    archive = Path(tmp) / f"{day}.7z"
    r = requests.get(ARCHIVE_URL.format(day=day), timeout=120, headers=HTTP_HEADERS)
    r.raise_for_status()
    archive.write_bytes(r.content)
    # macOS bsdtar reads 7z/PPMd, so no extra dependency; category 2 is Yu-Gi-Oh.
    subprocess.run(["tar", "-xf", archive, "-C", tmp, "--include", f"{day}/2/*"], check=True)
    rows = []
    for gid in group_ids:
        path = Path(tmp) / str(day) / "2" / str(gid) / "prices"
        if path.exists():
            rows += json.loads(path.read_text()).get("results") or []
    archive.unlink()
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--months", type=int, help="only the newest N months (for a quick test)")
    args = parser.parse_args()

    conn = connect()
    init_db(conn)
    codes = [r[0] for r in conn.execute(
        """SELECT DISTINCT COALESCE(p.set_code, i.verified_set_code) FROM inventory i
           LEFT JOIN printings_reference p ON p.id = i.printing_reference_id"""
    )]
    groups = owned_tcgplayer_groups(codes)
    products = {}
    for g in groups:
        for p in _tcgcsv(f"/{g['groupId']}/products"):
            info = tcgplayer_product_info(p)
            if info:
                products[p["productId"]] = info
    done = {r[0] for r in conn.execute("SELECT DISTINCT month FROM tcgplayer_price_history")}
    days = [d for d in snapshot_days(date.today()) if f"{d:%Y-%m}" not in done]
    if args.months:
        days = days[-args.months:]
    print(f"{len(groups)} sets, {len(products)} products, {len(days)} months to import")

    for day in days:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                prices = month_prices(day, [g["groupId"] for g in groups], tmp)
            except Exception as exc:  # a missing day shouldn't stop the others
                print(f"{day}: skipped ({exc})")
                continue
        rows = [
            (p["productId"], p["subTypeName"], f"{day:%Y-%m}", *products[p["productId"]],
             _price(p.get("lowPrice")), _price(p.get("midPrice")),
             _price(p.get("highPrice")), _price(p.get("marketPrice")))
            for p in prices if p.get("productId") in products and p.get("subTypeName")
        ]
        with WRITE_LOCK, conn:
            conn.executemany(
                """INSERT OR REPLACE INTO tcgplayer_price_history
                   (product_id, sub_type, month, set_key, rarity, name, url, low, mid, high, market)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
        print(f"{day}: {len(rows)} prices")


if __name__ == "__main__":
    main()
