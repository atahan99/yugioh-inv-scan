import argparse
import csv
import logging
import math
import threading
from pathlib import Path

import pymupdf
from flask import Flask, abort, redirect, render_template, request, send_file, send_from_directory, url_for

import db
from db import (
    CARDS_DIR,
    EXPORTS_DIR,
    REF_IMAGES_DIR,
    THUMBS_DIR,
    WRITE_LOCK,
    apply_match,
    counts,
    get_inventory_detail,
    init_db,
    inventory_card_ids,
    latest_prices,
    list_inventory,
    newest_price_times,
    review_queue,
    search_reference,
    setup_logging,
    upsert_ocr,
)
from pipeline import _ocr_as_fields, empty_ocr, fill_gaps, list_scan_pdfs, process_pdf
from reference import (
    PRICE_SOURCE_LABELS,
    Catalog,
    convert_amount,
    display_prices,
    ensure_fx,
    ensure_live_prices,
    import_reference,
    listed_amount,
    marketplace_links,
    match_card,
    refresh_fx,
)

log = logging.getLogger(__name__)

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
JOB = {"running": False, "message": "", "result": None}
JOB_LOCK = threading.Lock()


def is_public_preview():
    return request.args.get("public") == "1" or request.cookies.get("hide_prices") == "1"


_COLLECTION_KEYS = ("q", "review", "edition", "source", "rarity", "type", "sort", "page", "view", "market")


def is_collection_grid():
    return request.args.get("view") == "grid"


def collection_link_args():
    args = {}
    for key in _COLLECTION_KEYS:
        val = (request.args.get(key) or "").strip()
        if not val:
            continue
        if key == "sort" and val == "id":
            continue
        if key == "page" and val == "1":
            continue
        if key == "view" and val != "grid":
            continue
        if key == "market" and val not in PRICE_SOURCE_LABELS:
            continue
        args[key] = val
    return args


def filters_active(args=None):
    args = collection_link_args() if args is None else args
    return bool(set(args) - {"sort", "page", "view", "market"})


@app.context_processor
def inject_public_preview():
    args = collection_link_args()
    return {
        "public_preview": is_public_preview(),
        "collection_grid": is_collection_grid(),
        "collection_args": args,
        "collection_table_args": {key: val for key, val in args.items() if key != "view"},
        "filters_active": filters_active(args),
    }


def get_conn():
    if not hasattr(get_conn, "conn"):
        get_conn.conn = db.connect()
        init_db(get_conn.conn)
    return get_conn.conn


def page_card_ids(rows):
    return [row["card_reference_id"] for row in rows if row["card_reference_id"]]


def prices_as_of(conn, card_ids):
    times = newest_price_times(conn, card_ids)
    return max(times.values(), default=None) if times else None


def attach_prices(conn, rows, fx, force=False, refresh=True, market=""):
    ids = page_card_ids(rows)
    if refresh:
        ensure_live_prices(conn, ids, force=force)
    priced = []
    for row in rows:
        item = dict(row)
        prices = {}
        if row["card_reference_id"] or row["printing_reference_id"]:
            prices = display_prices(
                latest_prices(conn, row["card_reference_id"], row["printing_reference_id"]),
                fx,
                row["printing_price"] if "printing_price" in row.keys() else None,
            )
        item["prices"] = prices
        item["listed"] = listed_amount(prices, market)
        priced.append(item)
    return priced, prices_as_of(conn, ids)


def collection_value(conn, fx, market=""):
    """TCGplayer is the collection value. Low uses that price; high uses the best quote."""
    rows = conn.execute(
        """SELECT i.card_reference_id, i.printing_reference_id, pr.set_price
           FROM inventory i
           LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id"""
    ).fetchall()
    cache = {}
    totals = {
        "average": {"usd": 0.0, "eur": 0.0, "try": 0.0},
        "low": {"usd": 0.0, "eur": 0.0, "try": 0.0},
        "high": {"usd": 0.0, "eur": 0.0, "try": 0.0},
    }
    source_totals = {"usd": 0.0, "eur": 0.0, "try": 0.0}
    priced_cards = 0
    source_priced = 0
    for row in rows:
        key = (row["card_reference_id"], row["printing_reference_id"])
        if not key[0] and not key[1]:
            continue
        if key not in cache:
            price_view = display_prices(
                latest_prices(conn, key[0], key[1]), fx, row["set_price"]
            )
            cache[key] = {
                "average": price_view.get("preferred"),
                "low": price_view.get("low"),
                "high": price_view.get("high"),
                "source": listed_amount(price_view, market) if market else None,
            }
        values = cache[key]
        if values["average"] and values["average"].get("usd") is not None:
            priced_cards += 1
            for band in totals:
                for currency in totals[band]:
                    amount = (values[band] or {}).get(currency)
                    if amount is not None:
                        totals[band][currency] += amount
        src = values["source"]
        if src and src.get("usd") is not None:
            source_priced += 1
            for currency in source_totals:
                amount = src.get(currency)
                if amount is not None:
                    source_totals[currency] += amount
    result = {**totals, "priced_cards": priced_cards, "total_cards": len(rows)}
    if market:
        result["source"] = source_totals
        result["source_priced"] = source_priced
    return result


def price_sort_key(item):
    listed = item.get("listed") or {}
    value = listed.get("usd") if listed else None
    return value is None, value if value is not None else 0.0


def collection_filter_options(conn):
    rarity_rows = conn.execute(
        """SELECT DISTINCT COALESCE(pr.rarity, '') AS value
           FROM inventory i
           LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id
           ORDER BY value COLLATE NOCASE"""
    ).fetchall()
    type_rows = conn.execute(
        """SELECT DISTINCT COALESCE(cr.type, o.type_text, '') AS value
           FROM inventory i
           LEFT JOIN ocr_results o ON o.inventory_id = i.id
           LEFT JOIN cards_reference cr ON cr.id = i.card_reference_id
           ORDER BY value COLLATE NOCASE"""
    ).fetchall()
    return {
        "rarities": [row["value"] for row in rarity_rows if row["value"]],
        "has_unknown_rarity": any(not row["value"] for row in rarity_rows),
        "types": [row["value"] for row in type_rows if row["value"]],
        "has_unknown_type": any(not row["value"] for row in type_rows),
    }


def fx_view(conn):
    fx, _ = ensure_fx(conn)
    usd_try = fx.get("USD/TRY")
    usd_eur = fx.get("USD/EUR")
    return {
        "map": fx,
        "usd_try": usd_try["rate"] if usd_try else None,
        "usd_eur": usd_eur["rate"] if usd_eur else None,
        "fetched_at": usd_try["fetched_at"] if usd_try else None,
    }


@app.route("/")
def collection():
    conn = get_conn()
    q = request.args.get("q", "").strip()
    review = request.args.get("review", "")
    edition = request.args.get("edition", "")
    source = request.args.get("source", "")
    rarity = request.args.get("rarity", "")
    card_type = request.args.get("type", "")
    sort = request.args.get("sort", "id")
    market = request.args.get("market", "").strip()
    if market not in PRICE_SOURCE_LABELS:
        market = ""
    page = max(int(request.args.get("page", 1) or 1), 1)
    fx = fx_view(conn)
    if sort in ("price_high", "price_low"):
        rows, total = list_inventory(
            conn, q=q, review=review, edition=edition, source=source,
            rarity=rarity, card_type=card_type,
            sort="id", page=1, per_page=100000,
        )
        all_items, _ = attach_prices(conn, rows, fx["map"], refresh=False, market=market)
        priced = [item for item in all_items if not price_sort_key(item)[0]]
        unpriced = [item for item in all_items if price_sort_key(item)[0]]
        priced.sort(key=lambda item: price_sort_key(item)[1], reverse=sort == "price_high")
        all_items = priced + unpriced
        start = (page - 1) * 50
        items = all_items[start:start + 50]
        prices_fetched = prices_as_of(conn, page_card_ids(items))
    else:
        rows, total = list_inventory(
            conn, q=q, review=review, edition=edition, source=source,
            rarity=rarity, card_type=card_type, sort=sort, page=page
        )
        items, prices_fetched = attach_prices(conn, rows, fx["map"], market=market)
    pages = max(math.ceil(total / 50), 1)
    if page > pages:
        args = request.args.to_dict()
        args["page"] = pages
        return redirect(url_for("collection", **args))
    inventory_counts = counts(conn)
    return render_template(
        "collection.html",
        items=items,
        total=total,
        page=page,
        pages=pages,
        q=q,
        review=review,
        edition=edition,
        source=source,
        rarity=rarity,
        card_type=card_type,
        sort=sort,
        market=market,
        pdfs=list_scan_pdfs(),
        filter_options=collection_filter_options(conn),
        fx=fx,
        counts=inventory_counts,
        collection_value=collection_value(conn, fx["map"], market=market),
        price_source_labels=PRICE_SOURCE_LABELS,
        job=JOB,
        price_ids=",".join(str(i) for i in page_card_ids(items)),
        prices_fetched=prices_fetched,
    )


@app.route("/review")
def review():
    conn = get_conn()
    items = [dict(row) for row in review_queue(conn)]
    for item in items:
        item["printing_options"] = conn.execute(
            "SELECT id,rarity FROM printings_reference WHERE card_id=? AND set_code=? ORDER BY rarity,id",
            (item["card_reference_id"], item["set_code"]),
        ).fetchall() if not item["printing_reference_id"] else []
    return render_template(
        "review.html", items=items, fx=fx_view(conn), job=JOB, counts=counts(conn)
    )


@app.route("/about")
def about():
    conn = get_conn()
    return render_template("about.html", fx=fx_view(conn), job=JOB, counts=counts(conn))


@app.route("/card/<int:inventory_id>")
def detail(inventory_id):
    conn = get_conn()
    row = get_inventory_detail(conn, inventory_id)
    if not row:
        abort(404)
    fx = fx_view(conn)
    ensure_live_prices(conn, [row["card_reference_id"]])
    prices = display_prices(
        latest_prices(conn, row["card_reference_id"], row["printing_reference_id"]),
        fx["map"],
        row["printing_price"],
    )
    item = dict(row)
    price_source_urls = marketplace_links(
        item.get("card_name") or item.get("ocr_name"),
        item.get("card_reference_id"),
        item.get("set_code") or item.get("ocr_set_code"),
    )
    return render_template(
        "detail.html",
        item=item,
        prices=prices,
        price_source_urls=price_source_urls,
        price_source_labels=PRICE_SOURCE_LABELS,
        fx=fx,
        job=JOB,
        counts=counts(conn),
    )


@app.route("/card/<int:inventory_id>/accept", methods=["POST"])
def accept_card(inventory_id):
    conn = get_conn()
    with WRITE_LOCK:
        conn.execute("UPDATE inventory SET review_status = 'confirmed' WHERE id = ?", (inventory_id,))
        conn.commit()
    return redirect(request.referrer or url_for("review"))


@app.route("/card/<int:inventory_id>/unidentified", methods=["POST"])
def mark_unidentified(inventory_id):
    conn = get_conn()
    with WRITE_LOCK:
        conn.execute(
            """UPDATE inventory SET review_status = 'unidentified',
               card_reference_id = NULL, printing_reference_id = NULL,
               identification_confidence = 0,
               set_resolution = 'unresolved',
               verified_set_code = NULL,
               set_resolution_reason = 'Manually marked unidentified'
               WHERE id = ?""",
            (inventory_id,),
        )
        conn.commit()
    return redirect(request.referrer or url_for("review"))


@app.route("/card/<int:inventory_id>/fields", methods=["POST"])
def update_fields(inventory_id):
    conn = get_conn()
    with WRITE_LOCK:
        if "edition" in request.form:
            conn.execute(
                "UPDATE inventory SET edition = ?, condition = ? WHERE id = ?",
                (
                    request.form.get("edition") or "N/A",
                    request.form.get("condition") or "Unknown",
                    inventory_id,
                ),
            )
        if "ocr_name" in request.form:
            ocr = conn.execute(
                "SELECT * FROM ocr_results WHERE inventory_id = ?", (inventory_id,)
            ).fetchone()
            fields = _ocr_as_fields(ocr) if ocr else empty_ocr()
            if (request.form.get("ocr_set") or "").strip() != (fields.get("set_code") or ""):
                conn.execute("UPDATE inventory SET verified_set_code=NULL WHERE id=?", (inventory_id,))
            fields["name"] = (request.form.get("ocr_name") or "").strip()
            fields["set_code"] = (request.form.get("ocr_set") or "").strip()
            fields["passcode"] = (request.form.get("ocr_passcode") or "").strip()
            fields["type_text"] = (request.form.get("ocr_type") or "").strip()
            upsert_ocr(conn, inventory_id, fields)
            apply_match(conn, inventory_id, match_card(fields, Catalog(conn)))
        conn.commit()
    return redirect(request.referrer or url_for("detail", inventory_id=inventory_id))


@app.route("/card/<int:inventory_id>/assign", methods=["POST"])
def assign_card(inventory_id):
    conn = get_conn()
    printing_id = int(request.form.get("printing_id") or 0)
    row = conn.execute(
        "SELECT id, card_id FROM printings_reference WHERE id = ?",
        (printing_id,),
    ).fetchone()
    if not row:
        abort(404)
    with WRITE_LOCK:
        conn.execute("UPDATE inventory SET verified_set_code=NULL WHERE id=?", (inventory_id,))
        apply_match(
            conn,
            inventory_id,
            {
                "card_reference_id": row["card_id"],
                "printing_reference_id": row["id"],
                "confidence": 1.0,
                "review_status": "confirmed",
                "edition": request.form.get("edition") or "N/A",
                "set_resolution": "exact",
                "set_resolution_reason": "Manually assigned printing",
            },
        )
        conn.commit()
    return redirect(request.referrer or url_for("review"))


@app.route("/api/search-cards")
def api_search_cards():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return {"results": []}
    rows = search_reference(get_conn(), q)
    return {
        "results": [
            {
                "printing_id": r["printing_id"],
                "name": r["name"],
                "passcode": r["passcode"],
                "set_code": r["set_code"],
                "set_name": r["set_name"],
                "rarity": r["rarity"],
            }
            for r in rows
        ]
    }


@app.route("/process", methods=["POST"])
def start_process():
    pdf = request.form.get("pdf")
    pages = request.form.get("pages") or None
    with JOB_LOCK:
        if JOB["running"]:
            return redirect(url_for("collection"))
        JOB["running"] = True
        JOB["message"] = f"Starting {pdf}"
        JOB["result"] = None
    thread = threading.Thread(target=_run_process, args=(pdf, pages), daemon=True)
    thread.start()
    return redirect(url_for("collection"))


def _run_process(pdf, pages):
    try:
        conn = db.connect()
        init_db(conn)
        result = process_pdf(conn, pdf, pages=pages, status=JOB)
        JOB["result"] = result
        JOB["message"] = f"Finished {pdf}: {result['cards']} cards"
        conn.close()
    except Exception as exc:
        log.exception("Process failed")
        JOB["message"] = f"Failed: {exc}"
    finally:
        JOB["running"] = False


@app.route("/api/status")
def api_status():
    return JOB


@app.route("/fx/refresh", methods=["POST"])
def fx_refresh():
    refresh_fx(get_conn())
    return redirect(request.referrer or url_for("collection"))


@app.route("/prices/refresh", methods=["POST"])
def prices_refresh():
    raw = request.form.get("ids") or ""
    ids = [int(x) for x in raw.split(",") if x.strip().isdigit()]
    if request.form.get("all"):
        ids = inventory_card_ids(get_conn())
    ensure_live_prices(get_conn(), ids, force=True)
    return redirect(request.referrer or url_for("collection"))


PDF_PAGE_W = 595
PDF_PAGE_H = 842
PDF_MARGIN = 28
PDF_ROW_H = 92
PDF_THUMB_W = 40
PDF_THUMB_H = 80
PDF_BAR_H = 36
PDF_CREAM = (0.98, 0.97, 0.94)
PDF_SLATE = (0.06, 0.09, 0.16)
PDF_GREEN = (0.13, 0.77, 0.37)


def load_export_items():
    conn = get_conn()
    fx = fx_view(conn)
    rows, _total = list_inventory(conn, per_page=100000, page=1)
    items, _fetched = attach_prices(conn, rows, fx["map"], refresh=False)
    return items, fx


def _pdf_columns(include_prices):
    x = PDF_MARGIN + PDF_THUMB_W + 8
    specs = [
        ("id", 30),
        ("name", 120 if include_prices else 191),
        ("set", 64),
        ("type", 76),
        ("rarity", 54),
        ("edition", 56),
    ]
    if include_prices:
        specs.append(("price", 67))
    cols = {}
    for key, width in specs:
        cols[key] = (x, x + width)
        x += width + 4
    return cols


def _pdf_textbox(page, box, text, fontsize=8, align=0, color=(0.1, 0.12, 0.16)):
    page.insert_textbox(
        pymupdf.Rect(*box),
        str(text or "—"),
        fontsize=fontsize,
        fontname="helv",
        color=color,
        align=align,
    )


def write_collection_pdf(dest, items, include_prices=True):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cols = _pdf_columns(include_prices)
    labels = [("id", "ID"), ("name", "Name"), ("set", "Set"), ("type", "Type"), ("rarity", "Rarity"), ("edition", "Edition")]
    if include_prices:
        labels.append(("price", "Price"))
    usable = PDF_PAGE_H - PDF_BAR_H - PDF_MARGIN - 28
    rows_per_page = max(int(usable // PDF_ROW_H), 1)
    total = len(items)
    page_count = max(math.ceil(total / rows_per_page), 1) if total else 1
    doc = pymupdf.open()
    ink = (0.08, 0.11, 0.16)
    muted = (0.4, 0.45, 0.5)
    for page_i in range(page_count):
        page = doc.new_page(width=PDF_PAGE_W, height=PDF_PAGE_H)
        page.draw_rect(page.rect, color=PDF_CREAM, fill=PDF_CREAM)
        page.draw_rect(pymupdf.Rect(0, 0, PDF_PAGE_W, PDF_BAR_H), color=PDF_SLATE, fill=PDF_SLATE)
        page.draw_rect(
            pymupdf.Rect(0, PDF_BAR_H, PDF_PAGE_W, PDF_BAR_H + 2),
            color=PDF_GREEN,
            fill=PDF_GREEN,
        )
        page.insert_text((PDF_MARGIN, 22), "Yu-Gi-Oh Inventory", fontsize=12, fontname="helv", color=(0.97, 0.98, 0.99))
        page.insert_text((PDF_MARGIN + 168, 22), f"{total} cards", fontsize=9, fontname="helv", color=(0.72, 0.78, 0.84))
        y = PDF_BAR_H + 12
        for key, label in labels:
            _pdf_textbox(page, (cols[key][0], y, cols[key][1], y + 12), label, fontsize=7, color=muted)
        y += 14
        start = page_i * rows_per_page
        for item in items[start:start + rows_per_page]:
            page.draw_line(
                pymupdf.Point(PDF_MARGIN, y + PDF_ROW_H - 1),
                pymupdf.Point(PDF_PAGE_W - PDF_MARGIN, y + PDF_ROW_H - 1),
                color=(0.88, 0.86, 0.82),
                width=0.4,
            )
            thumb = item.get("thumb_path") or item.get("image_path")
            if thumb and Path(thumb).exists():
                try:
                    page.insert_image(
                        pymupdf.Rect(PDF_MARGIN, y + 4, PDF_MARGIN + PDF_THUMB_W, y + 4 + PDF_THUMB_H),
                        filename=str(thumb),
                        keep_proportion=True,
                    )
                except Exception:
                    pass
            prices = item.get("prices") or {}
            estimate = prices.get("preferred") or prices.get("estimate") or {}
            values = {
                "id": item.get("card_uid") or "",
                "name": (item.get("card_name") or item.get("ocr_name") or "—").upper(),
                "set": item.get("set_code") or item.get("ocr_set_code") or "—",
                "type": item.get("card_type") or item.get("type_text") or "—",
                "rarity": item.get("rarity") or "—",
                "edition": item.get("edition") or "—",
            }
            if include_prices:
                values["price"] = money(estimate.get("usd")) or "—"
            for key, text in values.items():
                align = 2 if key == "price" else 0
                _pdf_textbox(page, (cols[key][0], y + 4, cols[key][1], y + 28), text, align=align)
            desc = item.get("card_description") or item.get("ocr_description") or ""
            extras = []
            attr = item.get("card_attribute") or item.get("ocr_attribute")
            if attr:
                extras.append(str(attr))
            atk = item.get("card_atk") if item.get("card_atk") is not None else item.get("ocr_atk")
            defense = item.get("card_def") if item.get("card_def") is not None else item.get("ocr_def")
            if atk is not None or defense is not None:
                extras.append(f"ATK {atk if atk is not None else '—'} / DEF {defense if defense is not None else '—'}")
            line2 = " · ".join(extras + ([desc] if desc else [])) or "—"
            _pdf_textbox(
                page,
                (cols["id"][0], y + 32, PDF_PAGE_W - PDF_MARGIN, y + PDF_ROW_H - 6),
                line2,
                fontsize=7,
                color=muted,
            )
            y += PDF_ROW_H
        page.insert_text(
            (PDF_PAGE_W - PDF_MARGIN - 40, PDF_PAGE_H - 16),
            f"{page_i + 1} / {page_count}",
            fontsize=8,
            fontname="helv",
            color=muted,
        )
    doc.save(dest)
    doc.close()


def write_collection_grid_pdf(dest, items, cols=7, rows=5):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    per_page = cols * rows
    page_w, page_h = 842, 595
    margin, gap, caption_h = 18, 4, 32
    total = len(items)
    page_count = max(math.ceil(total / per_page), 1) if total else 1
    usable_w = page_w - 2 * margin
    usable_h = page_h - PDF_BAR_H - margin - 16
    cell_w = (usable_w - gap * (cols - 1)) / cols
    cell_h = (usable_h - gap * (rows - 1)) / rows
    muted = (0.4, 0.45, 0.5)
    doc = pymupdf.open()
    for page_i in range(page_count):
        page = doc.new_page(width=page_w, height=page_h)
        page.draw_rect(page.rect, color=PDF_CREAM, fill=PDF_CREAM)
        page.draw_rect(pymupdf.Rect(0, 0, page_w, PDF_BAR_H), color=PDF_SLATE, fill=PDF_SLATE)
        page.draw_rect(
            pymupdf.Rect(0, PDF_BAR_H, page_w, PDF_BAR_H + 2),
            color=PDF_GREEN,
            fill=PDF_GREEN,
        )
        page.insert_text((margin, 22), "Yu-Gi-Oh Inventory", fontsize=12, fontname="helv", color=(0.97, 0.98, 0.99))
        page.insert_text((margin + 168, 22), f"{total} cards", fontsize=9, fontname="helv", color=(0.72, 0.78, 0.84))
        start = page_i * per_page
        for i, item in enumerate(items[start:start + per_page]):
            r, c = divmod(i, cols)
            x = margin + c * (cell_w + gap)
            y = PDF_BAR_H + 8 + r * (cell_h + gap)
            img_bottom = y + cell_h - caption_h
            thumb = item.get("thumb_path") or item.get("image_path")
            if thumb and Path(thumb).exists():
                try:
                    page.insert_image(
                        pymupdf.Rect(x + 2, y + 2, x + cell_w - 2, img_bottom),
                        filename=str(thumb),
                        keep_proportion=True,
                    )
                except Exception:
                    pass
            name = (item.get("card_name") or item.get("ocr_name") or "—").upper()
            uid = item.get("card_uid") or ""
            edition = item.get("edition") or "N/A"
            rarity = item.get("rarity") or "—"
            card_type = item.get("card_type") or item.get("type_text") or "—"
            _pdf_textbox(page, (x, img_bottom, x + cell_w, img_bottom + 11), name, fontsize=6, align=1)
            _pdf_textbox(
                page,
                (x, img_bottom + 10, x + cell_w, img_bottom + 21),
                f"{uid} · {edition}",
                fontsize=6,
                align=1,
                color=muted,
            )
            _pdf_textbox(
                page,
                (x, img_bottom + 20, x + cell_w, y + cell_h),
                f"{rarity} · {card_type}",
                fontsize=6,
                align=1,
                color=muted,
            )
        page.insert_text(
            (page_w - margin - 40, page_h - 12),
            f"{page_i + 1} / {page_count}",
            fontsize=8,
            fontname="helv",
            color=muted,
        )
    doc.save(dest)
    doc.close()


@app.route("/export.csv")
def export_csv():
    items, fx = load_export_items()
    dest = EXPORTS_DIR / "collection.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    price_fields = {
        "YGOPRODeck Set Price",
        "TCGplayer Price",
        "Cardmarket Price",
        "eBay Price",
        "Amazon Price",
        "Average Price USD",
        "Median Price USD",
        "Average Price EUR",
        "Median Price EUR",
        "Average Price TRY",
        "Median Price TRY",
        "Last Price Update",
        "USD/TRY Rate",
        "Rate Fetched At",
    }
    fields = [
        "Inventory ID",
        "Card Name",
        "Passcode",
        "Set Code",
        "Set Name",
        "Rarity",
        "Edition",
        "Description",
        "ATK",
        "DEF",
        "Attribute",
        "Type",
        "YGOPRODeck Set Price",
        "TCGplayer Price",
        "Cardmarket Price",
        "eBay Price",
        "Amazon Price",
        "Average Price USD",
        "Median Price USD",
        "Average Price EUR",
        "Median Price EUR",
        "Average Price TRY",
        "Median Price TRY",
        "Identification Confidence",
        "Review Status",
        "Image Filename",
        "Source PDF",
        "Source Page",
        "Last Price Update",
        "USD/TRY Rate",
        "Rate Fetched At",
    ]
    if request.args.get("prices") == "0":
        fields = [name for name in fields if name not in price_fields]
    with dest.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for item in items:
            sources = (item.get("prices") or {}).get("sources") or {}
            estimate = (item.get("prices") or {}).get("estimate") or {}
            usd = (item.get("prices") or {}).get("usd") or {}
            last_update = max((s.get("fetched_at") or "" for s in sources.values()), default="")
            writer.writerow(
                {
                    "Inventory ID": item["card_uid"],
                    "Card Name": item.get("card_name") or item.get("ocr_name") or "",
                    "Passcode": item.get("card_passcode") or item.get("ocr_passcode") or "",
                    "Set Code": item.get("set_code") or item.get("ocr_set_code") or "",
                    "Set Name": item.get("set_name") or "",
                    "Rarity": item.get("rarity") or "",
                    "Edition": item.get("edition") or "",
                    "Description": item.get("card_description") or "",
                    "ATK": item.get("card_atk") if item.get("card_atk") is not None else item.get("ocr_atk"),
                    "DEF": item.get("card_def") if item.get("card_def") is not None else item.get("ocr_def"),
                    "Attribute": item.get("card_attribute") or "",
                    "Type": item.get("card_type") or "",
                    "YGOPRODeck Set Price": (sources.get("ygoprodeck_set") or {}).get("usd"),
                    "TCGplayer Price": (sources.get("tcgplayer") or {}).get("usd"),
                    "Cardmarket Price": (sources.get("cardmarket") or {}).get("eur"),
                    "eBay Price": (sources.get("ebay") or {}).get("usd"),
                    "Amazon Price": (sources.get("amazon") or {}).get("usd"),
                    "Average Price USD": usd.get("avg"),
                    "Median Price USD": usd.get("median"),
                    "Average Price EUR": estimate.get("eur") if estimate.get("eur") and usd.get("avg") else None,
                    "Median Price EUR": estimate.get("eur"),
                    "Average Price TRY": (usd.get("avg") * fx["usd_try"]) if usd.get("avg") and fx["usd_try"] else None,
                    "Median Price TRY": estimate.get("try"),
                    "Identification Confidence": item.get("identification_confidence"),
                    "Review Status": item.get("review_status"),
                    "Image Filename": Path(item["image_path"]).name if item.get("image_path") else "",
                    "Source PDF": item.get("source_pdf") or "",
                    "Source Page": item.get("source_page") or "",
                    "Last Price Update": last_update,
                    "USD/TRY Rate": fx["usd_try"],
                    "Rate Fetched At": fx["fetched_at"],
                }
            )
    return send_file(dest, as_attachment=True, download_name="collection.csv")


@app.route("/export.pdf")
def export_pdf():
    items, _fx = load_export_items()
    include_prices = request.args.get("prices") != "0"
    dest = EXPORTS_DIR / ("collection.pdf" if include_prices else "collection-no-prices.pdf")
    write_collection_pdf(dest, items, include_prices=include_prices)
    return send_file(dest, as_attachment=True, download_name=dest.name)


@app.route("/export-grid.pdf")
def export_pdf_grid():
    items, _fx = load_export_items()
    grid = request.args.get("grid") or "7x5"
    cols, rows = (6, 4) if grid == "6x4" else (7, 5)
    dest = EXPORTS_DIR / f"collection-grid-{cols}x{rows}.pdf"
    write_collection_grid_pdf(dest, items, cols=cols, rows=rows)
    return send_file(dest, as_attachment=True, download_name=dest.name)


@app.route("/media/card/<name>")
def media_card(name):
    return send_from_directory(CARDS_DIR, name)


@app.route("/media/thumb/<name>")
def media_thumb(name):
    return send_from_directory(THUMBS_DIR, name)


@app.route("/media/ref/<name>")
def media_ref(name):
    return send_from_directory(REF_IMAGES_DIR, name)


def money(value, digits=2):
    if value is None:
        return ""
    return f"{value:,.{digits}f}"


def thumb_name(path):
    return Path(path).name if path else ""


app.jinja_env.filters["money"] = money
app.jinja_env.filters["fname"] = thumb_name


def main():
    setup_logging()
    init_db()
    parser = argparse.ArgumentParser(description="Yu-Gi-Oh local inventory scanner")
    sub = parser.add_subparsers(dest="cmd")
    proc = sub.add_parser("process")
    proc.add_argument("--pdf", required=True)
    proc.add_argument("--pages")
    sub.add_parser("refresh-reference")
    sub.add_parser("refresh-prices")
    gaps = sub.add_parser("fill-gaps")
    gaps.add_argument("--rescan", action="store_true")
    args = parser.parse_args()
    if args.cmd == "refresh-reference":
        conn = db.connect()
        init_db(conn)
        import_reference(conn)
        refresh_fx(conn)
        conn.close()
        return
    if args.cmd == "refresh-prices":
        conn = db.connect()
        init_db(conn)
        n = ensure_live_prices(conn, inventory_card_ids(conn), force=True)
        print({"updated": n})
        conn.close()
        return
    if args.cmd == "fill-gaps":
        conn = db.connect()
        init_db(conn)
        result = fill_gaps(conn, rescan=args.rescan)
        print(result)
        conn.close()
        return
    if args.cmd == "process":
        conn = db.connect()
        init_db(conn)
        if conn.execute("SELECT COUNT(*) FROM cards_reference").fetchone()[0] == 0:
            log.info("Reference cache empty; downloading")
            import_reference(conn)
        result = process_pdf(conn, args.pdf, pages=args.pages)
        print(result)
        conn.close()
        return
    app.run(host="127.0.0.1", port=5050, debug=False)


if __name__ == "__main__":
    main()
