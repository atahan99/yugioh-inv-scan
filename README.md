# Yu-Gi-Oh Inventory Scanner

Local Flask + SQLite inventory from scanned Yu-Gi-Oh! card PDFs. Detects cards (OpenCV + PyMuPDF), reads them with Apple Vision (optional LM Studio olmOCR retry), matches the YGOPRODeck catalog, prices each printing from TCGplayer, and reviews uncertain hits in the browser.

![Searching the collection, switching to the grid, opening a card and picking export currencies](docs/demo.gif)

| Collection | Grid view |
|---|---|
| ![Collection totals by card type, filters and card table](docs/collection.png) | ![Grid of scanned Synchro Monsters](docs/grid.jpg) |
| **Review: your scan beside the catalog card** | **Export menu** |
| ![Review page comparing a scan with the catalog card](docs/review.jpg) | ![Export menu with the currency picker](docs/export.png) |

Prices are hidden in these images with the app's hide-prices button.

> This is an independent fan project. It is not affiliated with or endorsed by Konami, Yu-Gi-Oh!, YGOPRODeck, or any marketplace referenced by the app.

## Highlights

- Detect and deskew cards from multi-page scan PDFs (originals untouched).
- Apple Vision OCR; optional [olmOCR 2 7B](https://lmstudio.ai/models/allenai/olmocr-2-7b) via LM Studio on weak reads.
- Optional second opinion on every card from a vision model in LM Studio ([Gemma 4 31B](https://lmstudio.ai/models/google/gemma-4-31b) by default).
- Match catalog and artwork, review uncertain hits, then search and filter the collection.
- Estimate value in USD, EUR, GBP, CAD, and TRY.
- Price each card from TCGplayer by exact printing and edition.
- Export CSV or PDF, with or without prices, a simple CSV or compact PDF (name, rarity, edition, type, price), plus a sell sheet for a card shop. Priced exports use up to two currencies, picked in the Export menu.

## Requirements

- macOS (Apple Vision is the primary OCR)
- Python 3.11+
- Network for the first YGOPRODeck catalog, artwork, prices, and FX rates
- Optional: [LM Studio](https://lmstudio.ai/) with [olmOCR 2 7B](https://lmstudio.ai/models/allenai/olmocr-2-7b) for weak reads, and [Gemma 4 31B](https://lmstudio.ai/models/google/gemma-4-31b) (`google/gemma-4-31b`, about 18 GB) for the accuracy check

```bash
export LM_STUDIO_URL="http://127.0.0.1:1234/v1"
export LM_STUDIO_MODEL="allenai/olmocr-2-7b"
export VERIFY_MODEL="google/gemma-4-31b"   # only used by scripts/verify_with_vision_model.py
```

If LM Studio is down, Vision results stay and weak matches go to review.

## Libraries

- PyMuPDF renders scan PDF pages to images.
- OpenCV (`opencv-python-headless`, `cv2`) and NumPy find, deskew and crop the cards on a page. Pillow is not used.
- Apple Vision (`pyobjc-framework-Vision` / `Quartz`) reads each crop.
- olmOCR in a local LM Studio rereads crops that Vision read poorly (optional).
- A general vision model in LM Studio ([Gemma 4 31B](https://lmstudio.ai/models/google/gemma-4-31b)) cross-checks name, set code and edition stamp (optional).

## Quick start

```bash
git clone https://github.com/atahan99/yugioh-inv-scan.git
cd yugioh-inv-scan

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

mkdir -p "yugioh scans"
python app.py
```

Open [http://127.0.0.1:5050/](http://127.0.0.1:5050/), put PDFs in `yugioh scans/`, expand **Process a scan**, and pick a PDF. The first run downloads the catalog if the database is empty.

## Useful commands

```bash
python app.py process --pdf "example.pdf"
python app.py process --pdf "example.pdf" --pages "1-3,7"
python app.py refresh-reference
python app.py refresh-prices
python scripts/audit_set_corrections.py
python scripts/audit_set_corrections.py --csv exports/set-correction-audit.csv
python scripts/retry_set_crops.py
python scripts/verify_with_vision_model.py
python scripts/tcgplayer_price_history.py
```

The set-correction audit opens the collection database read-only. It always reports resolution counts and proposed OCR corrections; it creates a file only when `--csv` is supplied.

`retry_set_crops.py` rereads only unresolved, confidently identified cards using focused local olmOCR crops. It previews changes by default. Add `--apply` to back up the database and save same-card matches; existing printings and cross-card conflicts are left untouched. Raw observations remain available for audit. Full rescans preserve stronger accepted OCR/matches and manual printing selections.

A verified set code is stored separately when the catalog has multiple rarity printings or lacks the printing. It remains searchable and exportable without inventing a rarity. Review includes these cards and offers explicit rarity choices where catalog options exist. Exact set matches never select an arbitrary rarity; raw OCR rarity remains in the OCR detail, not the canonical collection/export fields.

`reference/supplemental_printings.json` records sourced omissions from the upstream catalog (currently Token Pack printings). Reference imports add these only when the card identity is unique and the set code is absent; existing upstream entries and prices are never overwritten.

## Checking accuracy

`scripts/verify_with_vision_model.py` sends every card crop to a second model in LM Studio (`VERIFY_MODEL`, default `google/gemma-4-31b`). It asks for the name, the set code and whether a 1st Edition or Limited Edition stamp is printed under the artwork. It then writes the disagreements with the database to `exports/vision-model-check.csv`. The script never changes the database. Reads are cached in `work/vision_model_reads.jsonl`, so a stopped run picks up where it left off.

The edition is where this check earns its keep. OCR reads a faint stamp as nothing, and olmOCR would report "1st Edition" for cards that have no stamp at all (the parser now ignores that unless olmOCR's own transcription contains an edition line). On this collection about 300 editions were wrong, mostly 1st Edition recorded on unstamped cards. Gemma flagged every one, and every crop checked by eye (all 108 that only Gemma caught, plus a sample of the rest) agreed with it. Gemma's set codes are less reliable: about 100 were misreads, which the script drops when the code isn't a printing of that card. A name flag is usually an official rename, such as Cipher Soldier printed as "Kinetic Soldier".

Fix a flagged edition on the card's page in the app, or check the crop in `work/cards/` first. Expect 10 to 60 seconds per card on Apple silicon. Don't run it while a scan is processing: Apple Vision can lock up when Gemma, olmOCR and Vision all compete for the GPU.

## Privacy and generated data

Scans and inventory stay local. Git ignores `yugioh scans/`, `data/`, `work/`, `exports/`, and `reference/yugioh_cards.json`. Value-hidden preview: `http://127.0.0.1:5050/?public=1`.

## Tests

```bash
python -m compileall -q app.py db.py pipeline.py reference.py

for test_file in tests/test_*.py; do
  python "$test_file"
done
```

## Project layout

```text
app.py                 Flask routes and collection UI
db.py                  SQLite schema and queries
pipeline.py            PDF render, detect, OCR, match
reference.py           Catalog, prices, images, FX
templates/             Server-rendered UI
static/                CSS and JavaScript
scripts/               Maintenance and audit commands (writes require --apply)
tests/                 Regression tests
```

## Data sources and pricing

Card prices come from TCGplayer through [tcgcsv.com](https://tcgcsv.com/), a daily copy of TCGplayer's catalog. It lists every printing with Low, Mid, High and Market prices for each edition (1st Edition, Unlimited, Limited). `python app.py refresh-prices` (or the refresh button in the app) downloads the sets you own, which takes about a minute.

Each card is matched on set code, rarity and edition. LOB-EN027 and LOB-027 count as the same printing. When the match is unclear, for example an unknown rarity or a set that TCGplayer lists twice (original and reprint) with the same edition, the app falls back to the card-level price from the [YGOPRODeck API](https://ygoprodeck.com/api-guide/) and marks the card as Generic. YGOPRODeck also supplies the catalog and the Cardmarket, eBay, Amazon and CoolStuffInc quotes shown on the detail page. FX uses [Frankfurter](https://frankfurter.app/) with [ExchangeRate-API](https://www.exchangerate-api.com/) as fallback.

Edition N/A means no stamp under the artwork, so the card is priced as Unlimited. OCR can miss a faint 1st Edition stamp; run the check under "Checking accuracy" after scanning to catch those.

## Sell sheet

Export menu → Sell sheet (PDF or CSV). Identical cards share one line with a quantity, and lines are sorted by value, highest first. Each line shows TCGplayer Low, Market, Mid and High, the unit price, the line total in the currencies picked in the Export menu, and a link to the TCGplayer product.

Two price bases:

- Market: TCGplayer Market Price, based on recent sales. Most shops quote from this.
- Best: the higher of Market and Mid. Mid is ignored when it is more than twice Market, since that usually means a few stray listings.

The Match column tells you which lines to check before quoting:

| Match | Meaning |
|---|---|
| Exact | Printing, rarity and edition all matched. |
| Edition? | TCGplayer lists one edition only, and it is not the stored one. |
| Thin mkt | Price is $2 or more and over 5× the lowest listing. Few sales; check the TCGplayer page. |
| No sales | This edition has never sold on TCGplayer. Priced at the other edition's Market; its listings are often one stray ask. |
| Last sold | No sale today; priced at this edition's last monthly Market (month shown in the CSV). |
| Old ask | TCGplayer lists the card but no sale was ever recorded since 2024; priced at its last asking price. Check by hand. |
| Generic | No printing match; YGOPRODeck card-level price. |

Peak is the highest monthly Market since February 2024 (Peak Month in the CSV). It is there to argue a price with the shop; totals always use today's prices.

`scripts/tcgplayer_price_history.py` fills that history from tcgcsv.com's daily archives, one snapshot per month (about 3 MB each, unpacked with the macOS `tar`). Run it once, then again whenever you want new months; months already imported are skipped.
