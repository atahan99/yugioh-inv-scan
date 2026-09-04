# Yu-Gi-Oh Inventory Scanner

Local Flask + SQLite inventory from scanned Yu-Gi-Oh! card PDFs. Detects cards (OpenCV + PyMuPDF), reads them with Apple Vision (optional LM Studio olmOCR retry), matches YGOPRODeck catalog and prices, and reviews uncertain hits in the browser.

![Value-hidden inventory preview](docs/inventory-preview.png)

> This is an independent fan project. It is not affiliated with or endorsed by Konami, Yu-Gi-Oh!, YGOPRODeck, or any marketplace referenced by the app.

## Highlights

- Detect and deskew cards from multi-page scan PDFs (originals untouched).
- Apple Vision OCR; optional [olmOCR 2 7B](https://lmstudio.ai/models/allenai/olmocr-2-7b) via LM Studio on weak reads.
- Match catalog and artwork, review uncertain hits, then search and filter the collection.
- Estimate value in USD, EUR, and TRY.
- Export CSV or PDF, with or without prices.

## Requirements

- macOS (Apple Vision is the primary OCR)
- Python 3.11+
- Network for the first YGOPRODeck catalog, artwork, prices, and FX rates
- Optional: [LM Studio](https://lmstudio.ai/) with [olmOCR 2 7B](https://lmstudio.ai/models/allenai/olmocr-2-7b)

```bash
export LM_STUDIO_URL="http://127.0.0.1:1234/v1"
export LM_STUDIO_MODEL="allenai/olmocr-2-7b"
```

If LM Studio is down, Vision results stay and weak matches go to review.

## Libraries

- **PyMuPDF** — render scan PDF pages to images
- **OpenCV** (`opencv-python-headless`, `cv2`) plus **NumPy** — find, deskew, and crop cards on a page (no Pillow)
- **Apple Vision** (`pyobjc-framework-Vision` / `Quartz`) — OCR on each crop
- Optional **olmOCR** via local LM Studio when Vision is weak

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
python scripts/recover_split_sets.py
python scripts/retry_set_crops.py
```

The set-correction audit opens the collection database read-only. It always reports resolution counts and proposed OCR corrections; it creates a file only when `--csv` is supplied.

`recover_split_sets.py` replays saved model observations; `retry_set_crops.py` rereads only unresolved, confidently identified cards using focused local olmOCR crops. Both preview changes by default. Add `--apply` to back up the database and save same-card matches; existing printings and cross-card conflicts are left untouched. Raw observations remain available for audit. Full rescans preserve stronger accepted OCR/matches and manual printing selections.

A verified set code is stored separately when the catalog has multiple rarity printings or lacks the printing. It remains searchable and exportable without inventing a rarity. Review includes these cards and offers explicit rarity choices where catalog options exist. Exact set matches never select an arbitrary rarity; raw OCR rarity remains in the OCR detail, not the canonical collection/export fields.

`reference/supplemental_printings.json` records sourced omissions from the upstream catalog (currently Token Pack printings). Reference imports add these only when the card identity is unique and the set code is absent; existing upstream entries and prices are never overwritten.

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

Catalog and marketplace snapshots come from the [YGOPRODeck API](https://ygoprodeck.com/api-guide/) (TCGplayer, Cardmarket, eBay, Amazon, CoolStuffInc). FX uses [Frankfurter](https://frankfurter.app/) with [ExchangeRate-API](https://www.exchangerate-api.com/) as fallback. Prices are estimates, not sale values.
