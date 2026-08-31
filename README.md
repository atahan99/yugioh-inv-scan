# Yu-Gi-Oh Inventory Scanner

A local-first tool for turning scanned Yu-Gi-Oh! card pages into a searchable collection inventory. It detects individual cards in PDFs, runs OCR, matches cards against reference data, keeps the physical scan beside the official artwork, and provides a reviewable Flask web interface.

![Value-hidden inventory preview](docs/inventory-preview.png)

> This is an independent fan project. It is not affiliated with or endorsed by Konami, Yu-Gi-Oh!, YGOPRODeck, or any marketplace referenced by the app.

## Highlights

- Process multi-page card-scan PDFs without modifying the originals.
- Detect and deskew individual cards into local scan crops and thumbnails.
- Read names, collector numbers, passcodes, edition text, and card details with Apple Vision OCR.
- Optionally retry weak OCR results through Allen AI's [olmOCR 2 7B](https://lmstudio.ai/models/allenai/olmocr-2-7b) model served locally by LM Studio.
- Match scans against YGOPRODeck reference data and official card artwork.
- Review uncertain matches before accepting them into the collection.
- Search, filter, paginate, and sort by name, set, type, rarity, confidence, status, or price.
- Estimate collection value across USD, EUR, and TRY with a synchronized currency switch.
- Export the collection to CSV.
- Keep PDFs, databases, crops, logs, cached reference data, and exports out of Git by default.

## Requirements

- macOS (Apple Vision OCR is currently the primary OCR engine)
- Python 3.11 or newer
- Network access for initial YGOPRODeck reference data, official artwork, prices, and exchange rates
- Optional: [LM Studio](https://lmstudio.ai/) with [Allen AI olmOCR 2 7B](https://lmstudio.ai/models/allenai/olmocr-2-7b) for weak-match retries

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

Open [http://127.0.0.1:5050/](http://127.0.0.1:5050/), place your PDFs in `yugioh scans/`, expand **Process a scan**, and select a PDF. The first processing run downloads and imports the card reference catalog when the local database is empty.

## Processing workflow

```text
PDF pages
  -> rendered page images
  -> detected and deskewed card crops
  -> Apple Vision OCR
  -> optional local olmOCR retry
  -> reference and artwork matching
  -> review queue
  -> searchable SQLite inventory
```

The physical scan remains the source of truth for the copy you own. Official art and catalog metadata are used to help identify it; uncertain results should still be reviewed by a person.

## Optional local olmOCR

This project used [Allen AI's olmOCR 2 7B model](https://lmstudio.ai/models/allenai/olmocr-2-7b), a vision-language model available through LM Studio, as a second OCR pass for weak Apple Vision matches. It is served through LM Studio's local OpenAI-compatible endpoint. The defaults are:

```bash
export LM_STUDIO_URL="http://127.0.0.1:1234/v1"
export LM_STUDIO_MODEL="allenai/olmocr-2-7b"
```

If LM Studio is unavailable, the pipeline keeps the Apple Vision result and places weak matches into the review workflow.

## Useful commands

```bash
# Run the local web interface
python app.py

# Process one PDF, optionally restricting the page range
python app.py process --pdf "example.pdf"
python app.py process --pdf "example.pdf" --pages "1-3,7"

# Refresh cached reference data or live card prices
python app.py refresh-reference
python app.py refresh-prices
```

## Privacy and generated data

Collection scans and derived inventory data stay local. The repository ignores:

- `yugioh scans/` and all PDFs
- `data/` SQLite databases and backups
- `work/` crops, thumbnails, official-art caches, failed-page renders, and logs
- `exports/` CSV and verification reports
- `reference/yugioh_cards.json` downloaded catalog data

Before publishing, run `git status --short --ignored` and confirm that no collection files are staged.

For a shareable interface preview with monetary values hidden, open:

```text
http://127.0.0.1:5050/?public=1
```

## Tests

```bash
python -m compileall -q app.py db.py pipeline.py reference.py

for test_file in tests/test_*.py; do
  python "$test_file"
done
```

## Project layout

```text
app.py                 Flask routes and collection UI behavior
db.py                  SQLite schema and inventory queries
pipeline.py            PDF rendering, card detection, OCR, and matching pipeline
reference.py           Reference catalog, price, image, and exchange-rate integrations
templates/             Server-rendered UI
static/                CSS and JavaScript
tests/                 Lightweight regression tests
yugioh scans/          Private input PDFs (ignored)
data/, work/, exports/ Private generated output (ignored)
```

## Data sources and pricing

Card metadata and marketplace price fields are obtained through the [YGOPRODeck API](https://ygoprodeck.com/api-guide/). The API labels fields for:

- [TCGplayer](https://www.tcgplayer.com/search/yugioh/product)
- [Cardmarket](https://www.cardmarket.com/en/YuGiOh/Products/Search)
- [eBay](https://www.ebay.com/)
- [Amazon](https://www.amazon.com/)
- [CoolStuffInc](https://www.coolstuffinc.com/)

Price snapshots still come from the YGOPRODeck API. Each source name on a card detail page opens that marketplace in a new tab: TCGplayer uses the exact product URL when YGOPRODeck provides one, Cardmarket uses its card page when that URL is a real hub (not a guessed slug that 404s), and the rest fall back to a name-only search. Currency conversion uses [Frankfurter](https://frankfurter.app/) with [ExchangeRate-API](https://www.exchangerate-api.com/) as a fallback.

Prices are estimates, not guaranteed sale values. Card condition, exact printing, edition, language, fees, shipping, market liquidity, and stale listings can materially change what a collection is worth.
