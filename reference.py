import json
import logging
import re
import statistics
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlencode, urlparse, urlunparse

import requests

from db import (
    REF_IMAGES_DIR,
    REFERENCE_JSON,
    WRITE_LOCK,
    insert_fx,
    insert_price,
    latest_fx,
    newest_price_times,
    now_iso,
)

log = logging.getLogger(__name__)

YGOPRODECK_URL = "https://db.ygoprodeck.com/api/v7/cardinfo.php"
FRANKFURTER_URL = "https://api.frankfurter.app/latest?from=USD&to=TRY,EUR"
OPENER_URL = "https://open.er-api.com/v6/latest/USD"

CONFUSIONS = str.maketrans("OILSB", "01158")

CONFIRMED_MIN = 0.95
REVIEW_MIN = 0.70
OLMOCR_IF_BELOW = CONFIRMED_MIN  # Vision often lands at 0.80 needs_review; 0.70 skipped those
PRICE_TTL = 3600
PRICE_SOURCES = (
    ("tcgplayer", "tcgplayer_price", "USD"),
    ("cardmarket", "cardmarket_price", "EUR"),
    ("ebay", "ebay_price", "USD"),
    ("amazon", "amazon_price", "USD"),
    ("coolstuffinc", "coolstuffinc_price", "USD"),
)
PRICE_SOURCE_LABELS = {
    "tcgplayer": "TCGplayer",
    "cardmarket": "Cardmarket",
    "ebay": "eBay",
    "amazon": "Amazon",
    "coolstuffinc": "CoolStuffInc",
}
HTTP_HEADERS = {"User-Agent": "yugioh-cards-local"}
MARKET_HOSTS = (
    ("tcgplayer.com", "tcgplayer"),
    ("cardmarket.com", "cardmarket"),
    ("ebay.", "ebay"),
    ("amazon.", "amazon"),
    ("coolstuffinc.com", "coolstuffinc"),
)


def _unwrap_tcgplayer(url):
    if not url:
        return None
    parsed = urlparse(url)
    if "partner.tcgplayer.com" not in parsed.netloc:
        return url
    dest = parse_qs(parsed.query).get("u", [None])[0]
    return unquote(dest) if dest else url


def _strip_utm(url):
    parsed = urlparse(url)
    kept = [
        (key, value)
        for key, values in parse_qs(parsed.query, keep_blank_values=True).items()
        if not key.lower().startswith("utm_")
        for value in values
    ]
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, urlencode(kept), ""))


def _is_productish(source, url):
    path = urlparse(url).path.lower()
    if source == "tcgplayer":
        return "/product/" in path
    if source == "cardmarket":
        if "/products/singles/" in path:
            return True
        # ponytail: YGOPRODeck /Cards/{slug} 404s when the slug keeps commas/punctuation
        slug = path.rstrip("/").rsplit("/", 1)[-1]
        return "/cards/" in path and bool(re.fullmatch(r"[a-z0-9-]+", slug))
    if source == "coolstuffinc":
        return "/p/" in path
    if source == "amazon":
        return "/dp/" in path
    if source == "ebay":
        return "/itm/" in path
    return False


def _search_links(name):
    if not name:
        return {}
    q = quote_plus(name)
    return {
        "tcgplayer": f"https://www.tcgplayer.com/search/yugioh/product?productLineName=yugioh&q={q}&view=grid",
        "cardmarket": f"https://www.cardmarket.com/en/YuGiOh/Products/Search?searchString={q}",
        "ebay": f"https://www.ebay.com/sch/i.html?_nkw=Yu-Gi-Oh+{q}",
        "amazon": f"https://www.amazon.com/s?k=Yu-Gi-Oh+{q}",
        "coolstuffinc": f"https://www.coolstuffinc.com/main_search.php?pa=searchOnName&q={q}",
    }


def _tcgplayer_from_sets(card_sets, set_code):
    first = None
    for printing in card_sets or []:
        url = _unwrap_tcgplayer(printing.get("set_url"))
        if not url:
            continue
        if first is None:
            first = url
        if set_code and printing.get("set_code") == set_code:
            return url
    return first


def _buy_links_from_html(html):
    found = {}
    for href in re.findall(r'href="(https?://[^"]+)"', html or ""):
        url = _strip_utm(_unwrap_tcgplayer(href) or href)
        host = urlparse(url).netloc.lower()
        source = next((key for needle, key in MARKET_HOSTS if needle in host), None)
        if not source or source in found or not _is_productish(source, url):
            continue
        found[source] = url
    return found


def _fetch_json_card(card_id):
    if not card_id:
        return None
    try:
        response = requests.get(
            YGOPRODECK_URL,
            params={"id": card_id, "tcgplayer_data": "yes"},
            timeout=8,
            headers=HTTP_HEADERS,
        )
        response.raise_for_status()
        data = response.json().get("data") or []
        return data[0] if data else None
    except Exception as exc:
        log.warning("Marketplace card fetch failed: %s", exc)
        return None


def _fetch_text(url):
    if not url:
        return ""
    try:
        response = requests.get(url, timeout=8, headers=HTTP_HEADERS)
        response.raise_for_status()
        return response.text
    except Exception as exc:
        log.warning("Buy-link harvest failed: %s", exc)
        return ""


def _marketplace_from_card(name, card=None, set_code=None, html=""):
    links = _search_links(name)
    tcg = _tcgplayer_from_sets((card or {}).get("card_sets"), set_code)
    if tcg:
        links["tcgplayer"] = tcg
    for source, url in _buy_links_from_html(html).items():
        if source == "tcgplayer" and tcg:
            continue
        links[source] = url
    return links


def marketplace_links(name, card_id=None, set_code=None):
    card = _fetch_json_card(card_id)
    html = _fetch_text((card or {}).get("ygoprodeck_url")) if card else ""
    return _marketplace_from_card(name, card, set_code, html)


def _num(value):
    if value is None or value == "" or value == "null":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _price(value):
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return n


def normalize_set_code(text):
    if not text:
        return ""
    raw = re.sub(r"\s+", "", str(text).upper())
    raw = raw.replace("—", "-").replace("–", "-")
    parts = raw.split("-", 1)
    if len(parts) != 2:
        return raw.translate(CONFUSIONS)
    prefix, rest = parts
    # Treat the common I/1 glyph read as normalization; fuzzy correction below
    # stays limited to a known card.
    prefix = prefix.replace("I", "1")
    return f"{prefix}-{rest.translate(CONFUSIONS)}"


def _lookup_set(set_code, catalog):
    return catalog.by_set_code.get(normalize_set_code(set_code))


def _same_card_set_candidates(set_code, card_id, catalog):
    key = normalize_set_code(set_code)
    prefix_end = key.find("-")
    hits = []
    for printing_id, candidate in catalog.printings_by_card.get(card_id, ()):
        if len(key) != len(candidate):
            continue
        diff = [i for i, pair in enumerate(zip(key, candidate)) if pair[0] != pair[1]]
        if len(diff) != 1:
            continue
        i = diff[0]
        pair = {key[i], candidate[i]}
        if pair == {"S", "5"}:
            rule = "S↔5"
        elif (
            pair == {"E", "F"}
            and i == prefix_end + 1
            and i + 1 < len(key)
            and key[i + 1] == candidate[i + 1] == "N"
        ):
            rule = "EN↔FN"
        elif pair == {"1", "T"} and 0 <= i < prefix_end:
            rule = "prefix 1↔T"
        elif pair == {"O", "0"} and 0 <= i < prefix_end:
            rule = "prefix O↔0"
        elif pair == {"L", "1"} and 0 <= i < prefix_end:
            rule = "prefix L↔1"
        else:
            continue
        hits.append((printing_id, rule))
    return hits


def normalize_name(text):
    if not text:
        return ""
    return re.sub(r"[^A-Z0-9]+", "", str(text).upper())


def normalize_passcode(text):
    if text is None:
        return ""
    digits = re.sub(r"\D", "", str(text))
    if len(digits) in (7, 8):
        return digits.zfill(8)
    return ""


def _nearby_passcode(passcode, catalog):
    if not passcode:
        return ""
    if passcode in catalog.by_passcode:
        return passcode
    hits = []
    for i, ch in enumerate(passcode):
        for d in "0123456789":
            if d == ch:
                continue
            cand = passcode[:i] + d + passcode[i + 1:]
            if cand in catalog.by_passcode:
                hits.append(cand)
                if len(hits) > 1:
                    return ""
    return hits[0] if len(hits) == 1 else ""


_FIRST_EDITION = re.compile(
    r"(?:1st|first|1\s*st|[il1]st|[il1]s|[il1]t|st|[il1]|\*|1[\"'°])\s*edition",
    re.I,
)


def edition_from_text(*parts):
    blob = " ".join(p for p in parts if p).lower()
    if "limited edition" in blob:
        return "Limited Edition"
    if "unlimited" in blob:
        return "Unlimited"
    if _FIRST_EDITION.search(blob) or re.search(r"(?:^|\n)\s*[\"'*]?\s*edition\b", blob):
        return "1st Edition"
    return "N/A"


def condition_from_text(*parts):
    blob = " ".join(p for p in parts if p).lower()
    if not blob:
        return None
    if "near mint" in blob or re.search(r"\bnm\b", blob):
        return "NM"
    if "lightly played" in blob or re.search(r"\blp\b", blob):
        return "LP"
    if "moderately played" in blob or re.search(r"\bmp\b", blob):
        return "MP"
    if "heavily played" in blob or re.search(r"\bhp\b", blob):
        return "HP"
    if "damaged" in blob or re.search(r"\bdmg\b", blob):
        return "DMG"
    return None


def review_status_for(confidence):
    if confidence is None or confidence < REVIEW_MIN:
        return "unidentified"
    if confidence < CONFIRMED_MIN:
        return "needs_review"
    return "confirmed"


class Catalog:
    def __init__(self, conn):
        self.by_set_code = {}
        self.printings_by_card = {}
        self.printing_codes = {}
        self.by_passcode = {}
        self.by_name = {}
        self.names = []
        self.cards = {}
        seen_names = set()
        for row in conn.execute("SELECT * FROM cards_reference"):
            self.cards[row["id"]] = row
            if row["passcode"]:
                self.by_passcode.setdefault(str(row["passcode"]).zfill(8), row["id"])
        for row in conn.execute("SELECT * FROM printings_reference"):
            self.printing_codes[row["id"]] = row["set_code"]
            key = normalize_set_code(row["set_code"])
            if key:
                self.by_set_code.setdefault(key, (row["id"], row["card_id"]))
                self.printings_by_card.setdefault(row["card_id"], []).append((row["id"], key))
            name = self.cards.get(row["card_id"])
            if not name or row["card_id"] in seen_names:
                continue
            seen_names.add(row["card_id"])
            self.names.append((name["name"], row["card_id"], row["id"]))
            self.by_name.setdefault(normalize_name(name["name"]), (row["card_id"], row["id"], name["name"]))


def match_card(ocr, catalog):
    set_code = normalize_set_code(ocr.get("set_code") or "")
    passcode = _nearby_passcode(normalize_passcode(ocr.get("passcode") or ""), catalog)
    name = ocr.get("name") or ""
    if re.match(r"^\[.*\]$", name.strip()):
        name = ""
    name_key = normalize_name(name)

    printing_from_set = _lookup_set(set_code, catalog) if set_code else None
    card_from_pass = catalog.by_passcode.get(passcode) if passcode else None

    name_hit = None
    name_score = 0.0
    if name_key and len(name_key) >= 3:
        exact = catalog.by_name.get(name_key)
        if exact:
            name_hit = exact
            name_score = 1.0
        else:
            best = 0.0
            best_row = None
            for ref_name, card_id, printing_id in catalog.names:
                score = SequenceMatcher(None, name_key, normalize_name(ref_name)).ratio()
                if score > best:
                    best = score
                    best_row = (card_id, printing_id, ref_name)
                    if best == 1.0:
                        break
            if best >= 0.86:
                name_hit = best_row
                name_score = best

    trusted_card_id = None
    if card_from_pass and (not name_hit or name_hit[0] == card_from_pass):
        trusted_card_id = card_from_pass
    elif name_hit and not card_from_pass:
        trusted_card_id = name_hit[0]

    card_id = None
    printing_id = None
    confidence = 0.0

    if printing_from_set and card_from_pass and printing_from_set[1] == card_from_pass:
        printing_id, card_id = printing_from_set
        confidence = 0.99
    elif printing_from_set and name_hit and printing_from_set[1] == name_hit[0]:
        printing_id, card_id = printing_from_set
        confidence = 0.95
    elif printing_from_set and name_hit and printing_from_set[1] != name_hit[0]:
        card_id, printing_id, _ = name_hit
        confidence = 0.95
    elif printing_from_set and card_from_pass and printing_from_set[1] != card_from_pass:
        card_id = card_from_pass
        printing_id = None
        confidence = 0.96
    elif printing_from_set:
        printing_id, card_id = printing_from_set
        confidence = 0.97
    elif card_from_pass and name_hit and card_from_pass == name_hit[0]:
        card_id = card_from_pass
        printing_id = name_hit[1]
        confidence = 0.95
    elif card_from_pass and name_hit and card_from_pass != name_hit[0]:
        card_id, printing_id, _ = name_hit
        confidence = 0.80
    elif card_from_pass:
        card_id = card_from_pass
        confidence = 0.96
        if printing_from_set and printing_from_set[1] == card_id:
            printing_id = printing_from_set[0]
    elif name_hit:
        card_id, printing_id, _ = name_hit
        confidence = 0.95 if name_score >= 0.86 else min(0.69, name_score)

    set_resolution = "unresolved"
    set_resolution_reason = "no_set_code" if not set_code else "card_identity_unresolved"
    if card_id and set_code:
        if printing_from_set and printing_from_set[1] == card_id:
            printing_id = printing_from_set[0]
            set_resolution = "exact"
            set_resolution_reason = "exact_catalog_set"
        elif printing_from_set:
            printing_id = None
            set_resolution = "conflict"
            set_resolution_reason = "exact_set_belongs_to_different_card"
        elif trusted_card_id == card_id:
            candidates = _same_card_set_candidates(set_code, card_id, catalog)
            if len(candidates) == 1:
                printing_id, rule = candidates[0]
                set_resolution = "ocr_corrected"
                set_resolution_reason = rule
            else:
                printing_id = None
                set_resolution_reason = (
                    "ambiguous_same_card_candidates" if candidates else "no_safe_same_card_candidate"
                )
        else:
            printing_id = None
            set_resolution_reason = "card_identity_not_independently_trusted"

    verified_set_code = None
    if set_resolution == "exact":
        same_code = [pid for pid, code in catalog.printings_by_card.get(card_id, []) if code == set_code]
        if len(same_code) > 1:
            verified_set_code = catalog.printing_codes[same_code[0]]
            printing_id = None
            set_resolution_reason = "verified_set_multiple_rarity_printings"
    if not set_code:
        printing_id = None
    edition = edition_from_text(ocr.get("edition_text"), ocr.get("raw_text"))
    return {
        "card_reference_id": card_id,
        "printing_reference_id": printing_id,
        "confidence": round(confidence, 3) if card_id else 0.0,
        "review_status": review_status_for(confidence if card_id else 0.0),
        "edition": edition,
        "set_resolution": set_resolution,
        "set_resolution_reason": set_resolution_reason,
        "verified_set_code": verified_set_code,
    }


def download_reference(dest=None):
    dest = Path(dest or REFERENCE_JSON)
    dest.parent.mkdir(parents=True, exist_ok=True)
    log.info("Downloading YGOPRODeck cardinfo")
    r = requests.get(YGOPRODECK_URL, timeout=120)
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest


def import_reference_supplements(conn):
    """Add sourced missing printings, never replace an upstream catalog entry."""
    path = Path(__file__).resolve().parent / "reference" / "supplemental_printings.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    added = 0
    for printing in data["printings"]:
        cards = conn.execute("SELECT id FROM cards_reference WHERE name=?", (printing["card_name"],)).fetchall()
        if len(cards) != 1:
            continue
        cursor = conn.execute(
            """INSERT INTO printings_reference(card_id,set_code,set_name,rarity)
               SELECT ?,?,?,? WHERE NOT EXISTS
               (SELECT 1 FROM printings_reference WHERE set_code=?)""",
            (cards[0]["id"], printing["set_code"], printing["set_name"], printing["rarity"], printing["set_code"]),
        )
        added += cursor.rowcount
    return added


def import_reference(conn, json_path=None):
    path = Path(json_path or REFERENCE_JSON)
    if not path.exists():
        download_reference(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    cards = data.get("data") or []
    conn.execute("DELETE FROM printings_reference")
    conn.execute("DELETE FROM cards_reference")
    fetched = now_iso()
    for card in cards:
        images = card.get("card_images") or []
        image_url = images[0].get("image_url") if images else None
        conn.execute(
            """INSERT INTO cards_reference (
                   id, passcode, name, description, type, race, attribute,
                   atk, def_stat, level, linkval, scale, image_url
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                card.get("id"),
                card.get("id"),
                card.get("name"),
                card.get("desc"),
                card.get("type"),
                card.get("race"),
                card.get("attribute"),
                _num(card.get("atk")),
                _num(card.get("def")),
                _num(card.get("level")),
                _num(card.get("linkval")),
                _num(card.get("scale")),
                image_url,
            ),
        )
        for printing in card.get("card_sets") or []:
            conn.execute(
                """INSERT INTO printings_reference (card_id, set_code, set_name, rarity, set_price)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    card.get("id"),
                    printing.get("set_code"),
                    printing.get("set_name"),
                    printing.get("set_rarity"),
                    _price(printing.get("set_price")),
                ),
            )
        store_marketplace_prices(conn, card.get("id"), (card.get("card_prices") or [{}])[0], fetched)
    import_reference_supplements(conn)
    conn.commit()
    log.info("Imported %s reference cards", len(cards))
    return len(cards)


def store_marketplace_prices(conn, card_id, prices_obj, fetched=None):
    if not card_id or not prices_obj:
        return 0
    fetched = fetched or now_iso()
    n = 0
    for source, key, currency in PRICE_SOURCES:
        price = _price(prices_obj.get(key))
        if price is None:
            continue
        insert_price(
            conn,
            card_id,
            None,
            source,
            price,
            currency,
            price if currency == "USD" else None,
            fetched,
        )
        n += 1
    return n


def fetch_cardinfo_by_ids(ids):
    ids = [str(i) for i in ids if i]
    if not ids:
        return []
    out = []
    for i in range(0, len(ids), 50):
        chunk = ids[i : i + 50]
        r = requests.get(
            YGOPRODECK_URL,
            params={"id": ",".join(chunk)},
            timeout=60,
            headers=HTTP_HEADERS,
        )
        r.raise_for_status()
        out.extend(r.json().get("data") or [])
    return out


def stale_price_ids(conn, card_ids, max_age=PRICE_TTL):
    times = newest_price_times(conn, card_ids)
    now = datetime.fromisoformat(now_iso())
    stale = []
    for cid in card_ids:
        raw = times.get(cid)
        if not raw:
            stale.append(cid)
            continue
        try:
            if (now - datetime.fromisoformat(raw)).total_seconds() >= max_age:
                stale.append(cid)
        except Exception:
            stale.append(cid)
    return stale


def update_printing_set_prices(conn, card):
    card_id = (card or {}).get("id")
    if not card_id:
        return 0
    n = 0
    for printing in card.get("card_sets") or []:
        price = _price(printing.get("set_price"))
        if price is None or not printing.get("set_code"):
            continue
        cur = conn.execute(
            """UPDATE printings_reference
               SET set_price = ?
               WHERE card_id = ? AND set_code = ? AND COALESCE(rarity, '') = COALESCE(?, '')""",
            (price, card_id, printing.get("set_code"), printing.get("set_rarity")),
        )
        n += cur.rowcount
    return n


def ensure_live_prices(conn, card_ids, max_age=PRICE_TTL, force=False):
    ids = list(dict.fromkeys(i for i in card_ids if i))
    if not ids:
        return 0
    todo = ids if force else stale_price_ids(conn, ids, max_age)
    if not todo:
        return 0
    try:
        cards = fetch_cardinfo_by_ids(todo)
    except Exception as exc:
        log.warning("Live prices failed: %s", exc)
        return 0
    fetched = now_iso()
    n = 0
    with WRITE_LOCK:
        for card in cards:
            n += store_marketplace_prices(conn, card.get("id"), (card.get("card_prices") or [{}])[0], fetched)
            update_printing_set_prices(conn, card)
        conn.commit()
    return n


def snapshot_printing_price(conn, printing_id, card_id):
    row = conn.execute(
        "SELECT set_price FROM printings_reference WHERE id = ?",
        (printing_id,),
    ).fetchone()
    if not row or row["set_price"] is None:
        return
    exists = conn.execute(
        """SELECT 1 FROM prices
           WHERE printing_reference_id = ? AND source = 'ygoprodeck_set'
           ORDER BY fetched_at DESC LIMIT 1""",
        (printing_id,),
    ).fetchone()
    if exists:
        return
    insert_price(conn, card_id, printing_id, "ygoprodeck_set", row["set_price"], "USD", row["set_price"])


def download_card_image(conn, card_id):
    row = conn.execute(
        "SELECT image_url, local_image_path, passcode FROM cards_reference WHERE id = ?",
        (card_id,),
    ).fetchone()
    if not row or not row["image_url"]:
        return None
    dest = Path(row["local_image_path"]) if row["local_image_path"] else REF_IMAGES_DIR / f"{row['passcode'] or card_id}.jpg"
    if dest.exists() and dest.stat().st_size > 0:
        if not row["local_image_path"]:
            conn.execute(
                "UPDATE cards_reference SET local_image_path = ? WHERE id = ?",
                (str(dest), card_id),
            )
        return dest
    try:
        r = requests.get(row["image_url"], timeout=30)
        r.raise_for_status()
        dest.write_bytes(r.content)
        conn.execute(
            "UPDATE cards_reference SET local_image_path = ? WHERE id = ?",
            (str(dest), card_id),
        )
        return dest
    except Exception as exc:
        log.warning("Official art download failed for %s: %s", card_id, exc)
        return None


def refresh_fx(conn):
    rates = {}
    try:
        r = requests.get(FRANKFURTER_URL, timeout=15)
        r.raise_for_status()
        rates = (r.json().get("rates") or {})
    except Exception as exc:
        log.warning("Frankfurter FX failed: %s", exc)
        try:
            r = requests.get(OPENER_URL, timeout=15)
            r.raise_for_status()
            rates = (r.json().get("rates") or {})
        except Exception as exc2:
            log.warning("Fallback FX failed: %s", exc2)
            return latest_fx(conn)
    fetched = now_iso()
    for quote in ("TRY", "EUR"):
        if quote in rates:
            insert_fx(conn, "USD", quote, float(rates[quote]), fetched)
    conn.commit()
    return latest_fx(conn)


def ensure_fx(conn, max_age_seconds=3600):
    current = latest_fx(conn)
    usd_try = current.get("USD/TRY")
    if usd_try:
        try:
            fetched = datetime.fromisoformat(usd_try["fetched_at"])
            now = datetime.fromisoformat(now_iso())
            if (now - fetched).total_seconds() < max_age_seconds and "USD/EUR" in current:
                return current, False
        except Exception:
            pass
    try:
        return refresh_fx(conn), True
    except Exception as exc:
        log.warning("FX refresh failed: %s", exc)
        return current, False


def convert_amount(amount_usd, amount_eur, fx):
    usd_eur = fx.get("USD/EUR")
    usd_try = fx.get("USD/TRY")
    usd_eur_rate = usd_eur["rate"] if usd_eur else None
    usd_try_rate = usd_try["rate"] if usd_try else None
    usd = amount_usd
    eur = amount_eur
    if usd is None and eur is not None and usd_eur_rate:
        usd = eur / usd_eur_rate
    if eur is None and usd is not None and usd_eur_rate:
        eur = usd * usd_eur_rate
    try_value = usd * usd_try_rate if usd is not None and usd_try_rate else None
    return {"usd": usd, "eur": eur, "try": try_value}


def price_stats(values):
    clean = [v for v in values if v is not None and v > 0]
    if not clean:
        return {"min": None, "max": None, "avg": None, "median": None}
    return {
        "min": min(clean),
        "max": max(clean),
        "avg": sum(clean) / len(clean),
        "median": statistics.median(clean),
    }


def _positive(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def display_prices(price_rows, fx, printing_price=None):
    sources = {}
    for source, row in (price_rows or {}).items():
        price = row["price"]
        currency = row["currency"]
        usd = row["price_usd"] or (price if currency == "USD" else None)
        eur = price if currency == "EUR" else None
        converted = convert_amount(usd, eur, fx)
        sources[source] = {
            "price": price,
            "currency": currency,
            "usd": converted["usd"],
            "eur": converted["eur"],
            "try": converted["try"],
            "fetched_at": row["fetched_at"],
        }
    # Owned printing's TCGplayer price beats the generic card quote when it is higher.
    printing = _positive(printing_price)
    tcg_usd = _positive((sources.get("tcgplayer") or {}).get("usd"))
    if printing is not None and (tcg_usd is None or printing > tcg_usd):
        converted = convert_amount(printing, None, fx)
        sources["tcgplayer"] = {
            "price": printing,
            "currency": "USD",
            "usd": converted["usd"],
            "eur": converted["eur"],
            "try": converted["try"],
            "fetched_at": (sources.get("tcgplayer") or {}).get("fetched_at"),
        }
        tcg_usd = printing
    others = [
        _positive(row.get("usd"))
        for source, row in sources.items()
        if source not in ("tcgplayer", "ygoprodeck_set")
    ]
    others = [value for value in others if value is not None]
    # Low end is TCGplayer. With no TCGplayer quote, use the highest other source.
    preferred_usd = tcg_usd if tcg_usd is not None else (max(others) if others else None)
    highs = [value for value in [preferred_usd, *others] if value is not None]
    high_usd = max(highs) if highs else None
    usd_stats = price_stats(([tcg_usd] if tcg_usd is not None else []) + others)
    return {
        "sources": sources,
        "usd": usd_stats,
        "estimate": convert_amount(usd_stats["median"], None, fx),
        "preferred": convert_amount(preferred_usd, None, fx),
        "low": convert_amount(preferred_usd, None, fx),
        "high": convert_amount(high_usd, None, fx),
        "fx": fx,
    }


def listed_amount(prices, market=""):
    if not prices:
        return None
    if not market:
        return prices.get("preferred") or prices.get("estimate")
    return (prices.get("sources") or {}).get(market)
