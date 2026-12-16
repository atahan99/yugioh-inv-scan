import logging
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCANS_DIR = ROOT / "yugioh scans"
DATA_DIR = ROOT / "data"
WORK_DIR = ROOT / "work"
CARDS_DIR = WORK_DIR / "cards"
THUMBS_DIR = WORK_DIR / "thumbs"
REF_IMAGES_DIR = WORK_DIR / "ref_images"
FAILED_PAGES_DIR = WORK_DIR / "failed_pages"
REFERENCE_DIR = ROOT / "reference"
EXPORTS_DIR = ROOT / "exports"
DB_PATH = DATA_DIR / "collection.sqlite"
LOG_PATH = WORK_DIR / "process.log"
REFERENCE_JSON = REFERENCE_DIR / "yugioh_cards.json"

WRITE_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY,
    source_pdf TEXT NOT NULL,
    source_page INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    card_count INTEGER,
    UNIQUE(source_pdf, source_page)
);

CREATE TABLE IF NOT EXISTS cards_reference (
    id INTEGER PRIMARY KEY,
    passcode INTEGER,
    name TEXT NOT NULL,
    description TEXT,
    type TEXT,
    race TEXT,
    attribute TEXT,
    atk INTEGER,
    def_stat INTEGER,
    level INTEGER,
    linkval INTEGER,
    scale INTEGER,
    image_url TEXT,
    local_image_path TEXT
);

CREATE TABLE IF NOT EXISTS printings_reference (
    id INTEGER PRIMARY KEY,
    card_id INTEGER NOT NULL REFERENCES cards_reference(id),
    set_code TEXT NOT NULL,
    set_name TEXT,
    rarity TEXT,
    set_price REAL
);

CREATE TABLE IF NOT EXISTS inventory (
    id INTEGER PRIMARY KEY,
    card_uid TEXT NOT NULL UNIQUE,
    scan_id INTEGER NOT NULL REFERENCES scans(id),
    crop_x INTEGER NOT NULL,
    crop_y INTEGER NOT NULL,
    crop_w INTEGER NOT NULL,
    crop_h INTEGER NOT NULL,
    angle REAL,
    image_path TEXT NOT NULL,
    thumb_path TEXT,
    card_reference_id INTEGER REFERENCES cards_reference(id),
    printing_reference_id INTEGER REFERENCES printings_reference(id),
    edition TEXT NOT NULL DEFAULT 'unknown',
    condition TEXT NOT NULL DEFAULT 'Unknown',
    identification_confidence REAL,
    review_status TEXT NOT NULL DEFAULT 'unidentified',
    set_resolution TEXT,
    set_resolution_reason TEXT,
    verified_set_code TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(scan_id, crop_x, crop_y, crop_w, crop_h)
);

CREATE TABLE IF NOT EXISTS ocr_results (
    inventory_id INTEGER PRIMARY KEY REFERENCES inventory(id),
    name TEXT,
    set_code TEXT,
    passcode TEXT,
    edition_text TEXT,
    rarity_text TEXT,
    type_text TEXT,
    attribute TEXT,
    atk INTEGER,
    def_stat INTEGER,
    description TEXT,
    raw_text TEXT,
    engine TEXT,
    raw_response TEXT,
    status TEXT
);

CREATE TABLE IF NOT EXISTS prices (
    id INTEGER PRIMARY KEY,
    card_reference_id INTEGER,
    printing_reference_id INTEGER,
    source TEXT NOT NULL,
    price REAL,
    currency TEXT,
    price_usd REAL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fx_rates (
    id INTEGER PRIMARY KEY,
    base TEXT NOT NULL,
    quote TEXT NOT NULL,
    rate REAL NOT NULL,
    fetched_at TEXT NOT NULL
);

-- TCGplayer prices per printing and edition, from the tcgcsv.com daily mirror.
CREATE TABLE IF NOT EXISTS tcgplayer_prices (
    product_id INTEGER NOT NULL,
    sub_type TEXT NOT NULL,
    set_key TEXT NOT NULL,
    rarity TEXT,
    name TEXT,
    url TEXT,
    low REAL,
    mid REAL,
    high REAL,
    market REAL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (product_id, sub_type)
);
CREATE INDEX IF NOT EXISTS idx_tcgplayer_set_key ON tcgplayer_prices(set_key);
CREATE TABLE IF NOT EXISTS tcgplayer_price_history (
    product_id INTEGER NOT NULL,
    sub_type TEXT NOT NULL,
    month TEXT NOT NULL,
    set_key TEXT NOT NULL,
    rarity TEXT,
    name TEXT,
    url TEXT,
    low REAL,
    mid REAL,
    high REAL,
    market REAL,
    PRIMARY KEY (product_id, sub_type, month)
);
CREATE INDEX IF NOT EXISTS idx_tcgplayer_history_set_key ON tcgplayer_price_history(set_key);
CREATE INDEX IF NOT EXISTS idx_printings_set_code ON printings_reference(set_code);
CREATE INDEX IF NOT EXISTS idx_cards_passcode ON cards_reference(passcode);
CREATE INDEX IF NOT EXISTS idx_cards_name ON cards_reference(name);
CREATE INDEX IF NOT EXISTS idx_inventory_review ON inventory(review_status);
CREATE INDEX IF NOT EXISTS idx_prices_card ON prices(card_reference_id, fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_prices_printing ON prices(printing_reference_id, fetched_at DESC);
"""


def ensure_dirs():
    for path in (
        DATA_DIR,
        WORK_DIR,
        CARDS_DIR,
        THUMBS_DIR,
        REF_IMAGES_DIR,
        FAILED_PAGES_DIR,
        REFERENCE_DIR,
        EXPORTS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)


def setup_logging():
    ensure_dirs()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
        ],
    )


def connect(path=None):
    ensure_dirs()
    conn = sqlite3.connect(path or DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db(conn=None):
    own = conn is None
    if own:
        conn = connect()
    conn.executescript(SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(inventory)")}
    for name in ("set_resolution", "set_resolution_reason", "verified_set_code"):
        if name not in columns:
            conn.execute(f"ALTER TABLE inventory ADD COLUMN {name} TEXT")
    sync_card_uids(conn)
    conn.commit()
    if own:
        conn.close()


def card_id_width(total):
    return max(len(str(total or 1)), 1)


def format_card_uid(inventory_id, total):
    return f"{int(inventory_id):0{card_id_width(total)}d}"


def _rename_if_stem_matches(path, old_uid, new_uid):
    if not path or not old_uid or old_uid == new_uid:
        return path
    src = Path(path)
    if src.stem != old_uid:
        return path
    dest = src.with_name(f"{new_uid}{src.suffix}")
    if src.exists():
        src.rename(dest)
    return str(dest)


def sync_card_uids(conn):
    rows = conn.execute(
        "SELECT id, card_uid, image_path, thumb_path FROM inventory"
    ).fetchall()
    if not rows:
        return
    total = len(rows)
    targets = {row["id"]: format_card_uid(row["id"], total) for row in rows}
    already_current = all(
        row["card_uid"] == targets[row["id"]]
        and Path(row["image_path"]).stem == targets[row["id"]]
        and (not row["thumb_path"] or Path(row["thumb_path"]).stem == targets[row["id"]])
        for row in rows
    )
    if already_current:
        return
    pending = []
    for row in rows:
        mid = f"_id_{row['id']}"
        image = _rename_if_stem_matches(row["image_path"], row["card_uid"], mid)
        thumb = (
            _rename_if_stem_matches(row["thumb_path"], row["card_uid"], mid)
            if row["thumb_path"]
            else None
        )
        conn.execute(
            "UPDATE inventory SET card_uid = ?, image_path = ?, thumb_path = ? WHERE id = ?",
            (mid, image, thumb, row["id"]),
        )
        pending.append((row["id"], mid, image, thumb, targets[row["id"]]))
    for inventory_id, mid, image, thumb, uid in pending:
        image = _rename_if_stem_matches(image, mid, uid)
        thumb = _rename_if_stem_matches(thumb, mid, uid) if thumb else None
        conn.execute(
            "UPDATE inventory SET card_uid = ?, image_path = ?, thumb_path = ? WHERE id = ?",
            (uid, image, thumb, inventory_id),
        )


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_or_create_scan(conn, source_pdf, source_page):
    row = conn.execute(
        "SELECT * FROM scans WHERE source_pdf = ? AND source_page = ?",
        (source_pdf, source_page),
    ).fetchone()
    if row:
        return row
    cur = conn.execute(
        "INSERT INTO scans (source_pdf, source_page, status) VALUES (?, ?, 'pending')",
        (source_pdf, source_page),
    )
    return conn.execute("SELECT * FROM scans WHERE id = ?", (cur.lastrowid,)).fetchone()


def existing_crop(conn, scan_id, x, y, w, h):
    return conn.execute(
        """SELECT * FROM inventory
           WHERE scan_id = ? AND crop_x = ? AND crop_y = ? AND crop_w = ? AND crop_h = ?""",
        (scan_id, x, y, w, h),
    ).fetchone()


def insert_inventory(conn, scan_id, crop, image_path, thumb_path, edition="N/A"):
    created = now_iso()
    cur = conn.execute(
        """INSERT INTO inventory (
               card_uid, scan_id, crop_x, crop_y, crop_w, crop_h, angle,
               image_path, thumb_path, edition, condition, review_status, created_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Unknown', 'unidentified', ?)""",
        (
            f"tmp-{scan_id}-{crop['x']}-{crop['y']}",
            scan_id,
            crop["x"],
            crop["y"],
            crop["w"],
            crop["h"],
            crop.get("angle"),
            str(image_path),
            str(thumb_path) if thumb_path else None,
            edition,
            created,
        ),
    )
    total = conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
    uid = format_card_uid(cur.lastrowid, total)
    conn.execute(
        "UPDATE inventory SET card_uid = ? WHERE id = ?",
        (uid, cur.lastrowid),
    )
    # ponytail: full rewrite only when digit width changes; gate here if scans get huge
    if card_id_width(total) != card_id_width(total - 1):
        sync_card_uids(conn)
    return conn.execute("SELECT * FROM inventory WHERE id = ?", (cur.lastrowid,)).fetchone()


def upsert_ocr(conn, inventory_id, fields):
    conn.execute(
        """INSERT INTO ocr_results (
               inventory_id, name, set_code, passcode, edition_text, rarity_text,
               type_text, attribute, atk, def_stat, description, raw_text, engine,
               raw_response, status
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(inventory_id) DO UPDATE SET
               name = excluded.name,
               set_code = excluded.set_code,
               passcode = excluded.passcode,
               edition_text = excluded.edition_text,
               rarity_text = excluded.rarity_text,
               type_text = excluded.type_text,
               attribute = excluded.attribute,
               atk = excluded.atk,
               def_stat = excluded.def_stat,
               description = excluded.description,
               raw_text = excluded.raw_text,
               engine = excluded.engine,
               raw_response = excluded.raw_response,
               status = excluded.status""",
        (
            inventory_id,
            fields.get("name"),
            fields.get("set_code"),
            fields.get("passcode"),
            fields.get("edition_text"),
            fields.get("rarity_text"),
            fields.get("type_text"),
            fields.get("attribute"),
            fields.get("atk"),
            fields.get("def") if fields.get("def") is not None else fields.get("def_stat"),
            fields.get("description"),
            fields.get("raw_text"),
            fields.get("engine"),
            fields.get("raw_response"),
            fields.get("status"),
        ),
    )


def apply_match(conn, inventory_id, match):
    current = conn.execute(
        """SELECT card_reference_id, printing_reference_id, identification_confidence, review_status,
                  set_resolution, set_resolution_reason, verified_set_code
           FROM inventory WHERE id = ?""",
        (inventory_id,),
    ).fetchone()
    new_conf = match.get("confidence") or 0
    old_conf = (current["identification_confidence"] or 0) if current else 0
    old_print = current["printing_reference_id"] if current else None
    new_print = match.get("printing_reference_id")
    adds_print = bool(new_print and not old_print)
    keep_old = bool(
        current
        and current["card_reference_id"]
        and new_conf < old_conf
        and not adds_print
    )
    if keep_old:
        card_id = current["card_reference_id"]
        printing_id = old_print
        confidence = old_conf
        review_status = current["review_status"]
        set_resolution = current["set_resolution"]
        set_resolution_reason = current["set_resolution_reason"]
    else:
        card_id = match.get("card_reference_id") or (current["card_reference_id"] if current else None)
        printing_id = new_print
        confidence = new_conf
        review_status = match.get("review_status")
        set_resolution = match.get("set_resolution")
        set_resolution_reason = match.get("set_resolution_reason")
    verified_set_code = current["verified_set_code"] if current and card_id == current["card_reference_id"] else None
    if not keep_old and match.get("verified_set_code"):
        verified_set_code = match["verified_set_code"]
    conn.execute(
        """UPDATE inventory SET
               verified_set_code = ?,
               card_reference_id = ?,
               printing_reference_id = ?,
               identification_confidence = ?,
               review_status = ?,
               set_resolution = ?,
               set_resolution_reason = ?,
               edition = COALESCE(NULLIF(NULLIF(edition, 'unknown'), 'N/A'), ?)
           WHERE id = ?""",
        (
            verified_set_code,
            card_id,
            printing_id,
            confidence,
            review_status,
            set_resolution,
            set_resolution_reason,
            match.get("edition") or "N/A",
            inventory_id,
        ),
    )


INV_SQL = """SELECT i.*, o.name AS ocr_name, o.set_code AS ocr_set_code,
                  o.passcode AS ocr_passcode, o.rarity_text, o.rarity_text AS ocr_rarity,
                  o.edition_text, o.type_text, o.attribute AS ocr_attribute,
                  o.atk AS ocr_atk, o.def_stat AS ocr_def, o.description AS ocr_description,
                  o.raw_text, o.engine AS ocr_engine, o.raw_response, o.status AS ocr_status,
                  cr.name AS card_name, cr.passcode AS card_passcode, cr.description AS card_description,
                  cr.type AS card_type, cr.race AS card_race, cr.attribute AS card_attribute,
                  cr.atk AS card_atk, cr.def_stat AS card_def, cr.level AS card_level,
                  cr.local_image_path, cr.image_url,
                  COALESCE(pr.set_code, i.verified_set_code) AS set_code, pr.set_name AS set_name, pr.rarity AS rarity,
                  pr.set_price AS printing_price,
                  CASE WHEN i.printing_reference_id IS NULL THEN
                    (SELECT group_concat(rarity, ' / ') FROM
                      (SELECT DISTINCT candidate.rarity FROM printings_reference candidate
                       WHERE candidate.card_id = i.card_reference_id
                         AND candidate.set_code = i.verified_set_code
                         AND COALESCE(candidate.rarity, '') != '' ORDER BY candidate.rarity))
                  END AS rarity_candidates,
                  s.source_pdf, s.source_page
           FROM inventory i
           JOIN scans s ON s.id = i.scan_id
           LEFT JOIN ocr_results o ON o.inventory_id = i.id
           LEFT JOIN cards_reference cr ON cr.id = i.card_reference_id
           LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id"""


def list_inventory(
    conn, q="", review="", edition="", source="", rarity="", card_type="",
    sort="id", page=1, per_page=50,
):
    where = ["1=1"]
    args = []
    if q:
        where.append(
            """(
                i.card_uid LIKE ? OR o.name LIKE ? OR cr.name LIKE ?
                OR o.set_code LIKE ? OR pr.set_code LIKE ? OR i.verified_set_code LIKE ?
                OR o.passcode LIKE ? OR CAST(cr.passcode AS TEXT) LIKE ?
            )"""
        )
        like = f"%{q}%"
        args.extend([like] * 8)
    if review:
        where.append("i.review_status = ?")
        args.append(review)
    if edition:
        where.append("i.edition = ?")
        args.append(edition)
    if source:
        where.append("s.source_pdf = ?")
        args.append(source)
    if rarity:
        if rarity == "__unknown__":
            where.append("COALESCE(pr.rarity, '') = ''")
        else:
            where.append("pr.rarity = ?")
            args.append(rarity)
    if card_type:
        if card_type == "__unknown__":
            where.append("COALESCE(cr.type, o.type_text, '') = ''")
        else:
            where.append("COALESCE(cr.type, o.type_text, '') = ?")
            args.append(card_type)
    sorts = {
        "id": "i.id ASC",
        "name": "COALESCE(cr.name, o.name, '') COLLATE NOCASE ASC",
        "name_desc": "COALESCE(cr.name, o.name, '') COLLATE NOCASE DESC",
        "set": "COALESCE(pr.set_code, i.verified_set_code, o.set_code, '') ASC",
        "set_desc": "COALESCE(pr.set_code, i.verified_set_code, o.set_code, '') DESC",
        "confidence": "i.identification_confidence DESC NULLS LAST",
        "confidence_low": "i.identification_confidence ASC NULLS LAST",
        "status": "i.review_status ASC",
    }
    order = sorts.get(sort, sorts["id"])
    where_sql = " AND ".join(where)
    total = conn.execute(
        f"""SELECT COUNT(*) FROM inventory i
            JOIN scans s ON s.id = i.scan_id
            LEFT JOIN ocr_results o ON o.inventory_id = i.id
            LEFT JOIN cards_reference cr ON cr.id = i.card_reference_id
            LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id
            WHERE {where_sql}""",
        args,
    ).fetchone()[0]
    offset = max(page - 1, 0) * per_page
    rows = conn.execute(
        f"{INV_SQL} WHERE {where_sql} ORDER BY {order} LIMIT ? OFFSET ?",
        [*args, per_page, offset],
    ).fetchall()
    return rows, total


def get_inventory_detail(conn, inventory_id):
    return conn.execute(f"{INV_SQL} WHERE i.id = ?", (inventory_id,)).fetchone()


def review_queue(conn):
    return conn.execute(
        f"{INV_SQL} WHERE i.review_status IN ('needs_review', 'unidentified') OR i.printing_reference_id IS NULL ORDER BY i.id"
    ).fetchall()


def search_reference(conn, q, limit=20):
    like = f"%{q}%"
    return conn.execute(
        """SELECT pr.id AS printing_id, cr.id AS card_id, cr.name, cr.passcode,
                  pr.set_code, pr.set_name, pr.rarity, cr.local_image_path
           FROM printings_reference pr
           JOIN cards_reference cr ON cr.id = pr.card_id
           WHERE cr.name LIKE ? OR pr.set_code LIKE ? OR CAST(cr.passcode AS TEXT) LIKE ?
           ORDER BY cr.name
           LIMIT ?""",
        (like, like, like, limit),
    ).fetchall()


def newest_price_times(conn, card_ids):
    ids = [i for i in card_ids if i]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"""SELECT card_reference_id, MAX(fetched_at) AS fetched_at
            FROM prices WHERE card_reference_id IN ({marks})
            GROUP BY card_reference_id""",
        ids,
    ).fetchall()
    return {row["card_reference_id"]: row["fetched_at"] for row in rows}


def inventory_card_ids(conn):
    return [
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT card_reference_id FROM inventory WHERE card_reference_id IS NOT NULL"
        )
    ]


def latest_prices(conn, card_id, printing_id):
    rows = conn.execute(
        """SELECT source, price, currency, price_usd, fetched_at
           FROM prices
           WHERE (card_reference_id = ? OR printing_reference_id = ?)
           ORDER BY fetched_at DESC""",
        (card_id, printing_id),
    ).fetchall()
    newest = {}
    for row in rows:
        if row["source"] not in newest:
            newest[row["source"]] = row
    return newest


def latest_fx(conn):
    rows = conn.execute(
        """SELECT base, quote, rate, fetched_at
           FROM fx_rates
           ORDER BY fetched_at DESC"""
    ).fetchall()
    out = {}
    for row in rows:
        key = f"{row['base']}/{row['quote']}"
        if key not in out:
            out[key] = row
    return out


def insert_fx(conn, base, quote, rate, fetched_at=None):
    conn.execute(
        "INSERT INTO fx_rates (base, quote, rate, fetched_at) VALUES (?, ?, ?, ?)",
        (base, quote, rate, fetched_at or now_iso()),
    )


def insert_price(conn, card_id, printing_id, source, price, currency, price_usd, fetched_at=None):
    conn.execute(
        """INSERT INTO prices (
               card_reference_id, printing_reference_id, source, price, currency, price_usd, fetched_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (card_id, printing_id, source, price, currency, price_usd, fetched_at or now_iso()),
    )


def prune_price_history(conn):
    """Keep only the newest price per card, printing and source so refreshes don't grow the table."""
    return conn.execute(
        """DELETE FROM prices WHERE id NOT IN (
               SELECT id FROM (
                   SELECT id, ROW_NUMBER() OVER (
                       PARTITION BY card_reference_id, printing_reference_id, source
                       ORDER BY fetched_at DESC, id DESC) AS rn
                   FROM prices)
               WHERE rn = 1)"""
    ).rowcount


TYPE_FAMILIES = ("Monster", "Spell", "Trap", "Token", "Unknown")


def type_family(card_type):
    text = (card_type or "").lower()
    if "spell" in text:
        return "Spell"
    if "trap" in text:
        return "Trap"
    if "token" in text:
        return "Token"
    if text:
        return "Monster"
    return "Unknown"


def counts(conn):
    row = conn.execute(
        """SELECT
               COUNT(*) AS total,
               SUM(review_status = 'confirmed') AS confirmed,
               SUM(review_status = 'needs_review') AS needs_review,
               SUM(review_status = 'unidentified') AS unidentified,
               SUM(review_status IN ('needs_review', 'unidentified') OR printing_reference_id IS NULL) AS review_total
           FROM inventory"""
    ).fetchone()
    type_rows = conn.execute(
        """SELECT COALESCE(cr.type, o.type_text, '') AS card_type, COUNT(*) AS n
           FROM inventory i
           LEFT JOIN ocr_results o ON o.inventory_id = i.id
           LEFT JOIN cards_reference cr ON cr.id = i.card_reference_id
           GROUP BY 1
           ORDER BY n DESC, card_type COLLATE NOCASE"""
    ).fetchall()
    monster_types = []
    families = {name: 0 for name in TYPE_FAMILIES}
    for type_row in type_rows:
        raw = type_row["card_type"] or ""
        n = type_row["n"]
        family = type_family(raw)
        families[family] += n
        if family == "Monster":
            monster_types.append((raw.removesuffix(" Monster"), n))
    out = dict(row)
    out["monster_types"] = monster_types
    out["type_families"] = [(name, families[name]) for name in TYPE_FAMILIES if families[name]]
    return out
