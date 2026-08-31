import base64
import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import cv2
import pymupdf
import numpy as np
import requests

from db import (
    CARDS_DIR,
    FAILED_PAGES_DIR,
    SCANS_DIR,
    THUMBS_DIR,
    WRITE_LOCK,
    existing_crop,
    get_or_create_scan,
    insert_inventory,
    upsert_ocr,
    apply_match,
)
from reference import (
    OLMOCR_IF_BELOW,
    Catalog,
    download_card_image,
    edition_from_text,
    match_card,
    snapshot_printing_price,
)

log = logging.getLogger(__name__)

RENDER_DPI = 200
CARD_ASPECT = 59 / 86
ASPECT_SLOP = 0.16
PAD = 0.04
PAGE_WORKERS = 4
OCR_WORKERS = 8
OLMOCR_WORKERS = 2
IMAGE_WORKERS = 4
THUMB_WIDTH = 200
OCR_MAX_DIM = 1288

LM_STUDIO_URL = os.environ.get("LM_STUDIO_URL", "http://127.0.0.1:1234/v1")
LM_STUDIO_MODEL = os.environ.get("LM_STUDIO_MODEL", "allenai/olmocr-2-7b")

SET_CODE_RE = re.compile(r"\b[A-Z]{2,5}-[A-Z]{0,3}\d{1,4}\b", re.I)
PASSCODE_RE = re.compile(r"\b\d{8}\b")
ATKDEF_RE = re.compile(r"ATK\s*/?\s*(\d{1,5}).{0,12}DEF\s*/?\s*(\d{1,5})", re.I)
RARITIES = (
    "secret rare",
    "ultimate rare",
    "ghost rare",
    "starfoil rare",
    "ultra rare",
    "super rare",
    "short print",
    "common",
    "rare",
)
ATTRIBUTES = ("DARK", "LIGHT", "EARTH", "WATER", "FIRE", "WIND", "DIVINE")

OCR_PROMPT = """This is one Yu-Gi-Oh trading card. Extract printed fields as JSON only, no markdown.
{
  "name": "",
  "set_code": "",
  "passcode": "",
  "edition_text": "",
  "rarity_text": "",
  "type_text": "",
  "attribute": "",
  "atk": null,
  "def": null,
  "description": "",
  "raw_text": ""
}
set_code is the printed collector number (prefix-number). passcode is exactly 8 digits. edition_text is 1st Edition, Limited Edition, Unlimited, or empty.
Never guess a set_code or passcode. Use empty string or null when unreadable."""


def render_pdf_page(pdf_path, page_num, dpi=RENDER_DPI):
    doc = pymupdf.open(pdf_path)
    try:
        page = doc[page_num - 1]
        zoom = dpi / 72
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        arr = np.frombuffer(pix.samples, dtype=np.uint8)
        arr = arr.reshape(pix.height, pix.width, pix.n)
        if pix.n == 4:
            arr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
        elif pix.n == 3:
            arr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
        return arr
    finally:
        doc.close()


def pdf_page_count(pdf_path):
    doc = pymupdf.open(pdf_path)
    try:
        return doc.page_count
    finally:
        doc.close()


def _aspect_ok(w, h):
    if w < 40 or h < 40:
        return False
    ratio = min(w, h) / max(w, h)
    return abs(ratio - CARD_ASPECT) <= ASPECT_SLOP


def _iou(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    if inter == 0:
        return 0.0
    return inter / (aw * ah + bw * bh - inter)


def _order_box(box):
    pts = box.astype("float32")
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).reshape(-1)
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]
    bl = pts[np.argmax(d)]
    return np.array([tl, tr, br, bl], dtype="float32")


def _card_px(dpi=RENDER_DPI):
    return 59 / 25.4 * dpi, 86 / 25.4 * dpi


def _guess_grid(width, height, dpi=RENDER_DPI):
    cw, ch = _card_px(dpi)
    best = (1, 1, 9.0)
    for tw, th in ((cw, ch), (ch, cw)):
        cols = width / tw
        rows = height / th
        err = abs(cols - round(cols)) + abs(rows - round(rows))
        rc, cc = max(1, int(round(rows))), max(1, int(round(cols)))
        if 1 <= rc * cc <= 16 and err < best[2]:
            best = (rc, cc, err)
    if best[2] <= 0.45 and best[0] * best[1] >= 2:
        return best[0], best[1]
    return 1, 1


def _lerp(a, b, t):
    return a + (b - a) * t


def _grid_quads(ordered, rows, cols):
    tl, tr, br, bl = ordered
    quads = []
    for r in range(rows):
        for c in range(cols):
            u0, u1 = c / cols, (c + 1) / cols
            v0, v1 = r / rows, (r + 1) / rows
            p0 = _lerp(_lerp(tl, tr, u0), _lerp(bl, br, u0), v0)
            p1 = _lerp(_lerp(tl, tr, u1), _lerp(bl, br, u1), v0)
            p2 = _lerp(_lerp(tl, tr, u1), _lerp(bl, br, u1), v1)
            p3 = _lerp(_lerp(tl, tr, u0), _lerp(bl, br, u0), v1)
            quads.append(np.array([p0, p1, p2, p3], dtype="float32"))
    return quads


def _warp_quad(page_bgr, quad, pad=PAD):
    ordered = _order_box(quad)
    w = int(np.linalg.norm(ordered[1] - ordered[0]))
    h = int(np.linalg.norm(ordered[3] - ordered[0]))
    if w < 1 or h < 1:
        return None
    if w > h:
        ordered = np.array([ordered[1], ordered[2], ordered[3], ordered[0]], dtype="float32")
        w, h = h, w
    pad_x = w * pad
    pad_y = h * pad
    src = ordered
    center = src.mean(axis=0)
    src = center + (src - center) * (1 + pad)
    dst = np.array(
        [[pad_x, pad_y], [w - pad_x, pad_y], [w - pad_x, h - pad_y], [pad_x, h - pad_y]],
        dtype="float32",
    )
    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(page_bgr, M, (w, h))
    if warped.shape[1] > warped.shape[0]:
        warped = cv2.rotate(warped, cv2.ROTATE_90_CLOCKWISE)
    return warped


def detect_cards(page_bgr):
    gray = cv2.cvtColor(page_bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    page_area = page_bgr.shape[0] * page_bgr.shape[1]
    min_area = page_area * 0.012

    candidates = []
    for thresh in (
        cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 35, 5),
        cv2.Canny(blur, 40, 120),
    ):
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
        closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=2)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < min_area:
                continue
            rect = cv2.minAreaRect(contour)
            (_cx, _cy), (rw, rh), angle = rect
            if not _aspect_ok(rw, rh):
                continue
            box = cv2.boxPoints(rect)
            x, y, w, h = cv2.boundingRect(box.astype(np.int32))
            key = (x // 12, y // 12, w // 12, h // 12)
            candidates.append((key, rect, (x, y, w, h), angle, area))

    unique = {}
    for key, rect, box, angle, area in candidates:
        prev = unique.get(key)
        if prev is None or area > prev[4]:
            unique[key] = (key, rect, box, angle, area)

    crops = []
    for _key, rect, _box, angle, _area in unique.values():
        ordered = _order_box(cv2.boxPoints(rect))
        rw = float(np.linalg.norm(ordered[1] - ordered[0]))
        rh = float(np.linalg.norm(ordered[3] - ordered[0]))
        rows, cols = _guess_grid(rw, rh)
        quads = _grid_quads(ordered, rows, cols)
        for quad in quads:
            image = _warp_quad(page_bgr, quad)
            if image is None or image.size == 0:
                continue
            if image.shape[0] * image.shape[1] > page_area * 0.35:
                continue
            x, y, w, h = cv2.boundingRect(quad.astype(np.int32))
            crops.append(
                {
                    "x": int(x),
                    "y": int(y),
                    "w": int(w),
                    "h": int(h),
                    "angle": float(angle),
                    "image": image,
                }
            )

    picked = []
    for crop in sorted(crops, key=lambda c: c["w"] * c["h"]):
        box = (crop["x"], crop["y"], crop["w"], crop["h"])
        if any(_iou(box, (p["x"], p["y"], p["w"], p["h"])) > 0.35 for p in picked):
            continue
        picked.append(crop)
    picked.sort(key=lambda c: (c["y"] // 80, c["x"]))
    return picked


def make_thumb(image_bgr, dest):
    h, w = image_bgr.shape[:2]
    scale = THUMB_WIDTH / max(w, 1)
    small = cv2.resize(image_bgr, (THUMB_WIDTH, max(1, int(h * scale))))
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dest), small, [int(cv2.IMWRITE_JPEG_QUALITY), 82])


def save_failed_page(page_bgr, pdf_name, page_num):
    dest = FAILED_PAGES_DIR / f"{Path(pdf_name).stem}_p{page_num}.jpg"
    dest.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dest), page_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
    return dest


def _junk_name(line):
    if not line or len(line.strip()) < 3:
        return True
    low = line.lower()
    if "kazuki" in low or "takahashi" in low or "©" in line:
        return True
    if re.fullmatch(r"[\d©®\s]+", line):
        return True
    return False


def empty_ocr():
    return {
        "name": "",
        "set_code": "",
        "passcode": "",
        "edition_text": "",
        "rarity_text": "",
        "type_text": "",
        "attribute": "",
        "atk": None,
        "def": None,
        "description": "",
        "raw_text": "",
    }


def _clean_json_text(text):
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        return None
    return text[start : end + 1]


def parse_ocr_fields(raw_text, extra=None):
    fields = empty_ocr()
    if extra:
        for key in fields:
            if extra.get(key) not in (None, ""):
                fields[key] = extra[key]
    blob = raw_text or fields.get("raw_text") or ""
    fields["raw_text"] = blob
    if not fields["set_code"]:
        found = SET_CODE_RE.findall(blob)
        if found:
            fields["set_code"] = found[0].upper()
    if not fields["passcode"]:
        found = PASSCODE_RE.findall(blob)
        if found:
            fields["passcode"] = found[0]
    if not fields["edition_text"]:
        fields["edition_text"] = edition_from_text(blob)
        if fields["edition_text"] == "unknown":
            fields["edition_text"] = ""
    if not fields["rarity_text"]:
        low = blob.lower()
        for rarity in RARITIES:
            if rarity in low:
                fields["rarity_text"] = rarity.title()
                break
    if fields["atk"] is None or fields["def"] is None:
        m = ATKDEF_RE.search(blob)
        if m:
            fields["atk"] = int(m.group(1))
            fields["def"] = int(m.group(2))
    if not fields["attribute"]:
        for attr in ATTRIBUTES:
            if re.search(rf"\b{attr}\b", blob, re.I):
                fields["attribute"] = attr
                break
    if not fields["name"] or _junk_name(fields["name"]):
        for line in blob.splitlines():
            line = line.strip()
            if _junk_name(line):
                continue
            if SET_CODE_RE.search(line) or PASSCODE_RE.search(line):
                continue
            if line.lower() in RARITIES or line.upper() in ATTRIBUTES:
                continue
            if re.match(r"^(ATK|DEF|\[)", line, re.I):
                continue
            fields["name"] = line
            break
    return fields


def parse_vision_lines(lines):
    ordered = []
    for item in lines:
        text = item.get("text") or ""
        bbox = item.get("bbox") or {}
        y = bbox.get("y", 0)
        x = bbox.get("x", 0)
        ordered.append((1 - y if y <= 1 else y, x, text))
    ordered.sort()
    raw = "\n".join(t for _y, _x, t in ordered if t)
    extra = {}
    top_lines = [t for y, _x, t in ordered if y < 0.22 and t]
    if top_lines:
        extra["name"] = max(top_lines, key=len)
    return parse_ocr_fields(raw, extra)


def parse_olmocr_response(text):
    fields = empty_ocr()
    raw = text or ""
    payload = _clean_json_text(raw)
    if not payload:
        fields["raw_text"] = raw
        fields["status"] = "invalid_json"
        return fields
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        fields["raw_text"] = raw
        fields["status"] = "invalid_json"
        return fields
    if "natural_text" in data and not any(data.get(k) for k in ("name", "set_code", "passcode")):
        return parse_ocr_fields(data.get("natural_text") or "", {"raw_text": raw})
    merged = parse_ocr_fields(data.get("raw_text") or raw, data)
    merged["status"] = "ok"
    merged["raw_response"] = raw
    return merged


def vision_ocr(image_path):
    try:
        import Vision
        from Foundation import NSURL
    except Exception as exc:
        log.warning("Apple Vision unavailable: %s", exc)
        return None
    url = NSURL.fileURLWithPath_(str(Path(image_path).resolve()))
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        log.warning("Vision failed on %s: %s", image_path, error)
        return None
    lines = []
    for obs in request.results() or []:
        candidates = obs.topCandidates_(1)
        if not candidates:
            continue
        box = obs.boundingBox()
        lines.append(
            {
                "text": str(candidates[0].string()),
                "confidence": float(candidates[0].confidence()),
                "bbox": {"x": float(box.origin.x), "y": float(box.origin.y), "w": float(box.size.width), "h": float(box.size.height)},
            }
        )
    return lines


def _resize_for_olmocr(image_path):
    im = cv2.imread(str(image_path))
    h, w = im.shape[:2]
    longest = max(h, w)
    if longest > OCR_MAX_DIM:
        scale = OCR_MAX_DIM / longest
        im = cv2.resize(im, (int(w * scale), int(h * scale)))
    ok, buf = cv2.imencode(".png", im)
    if not ok:
        raise RuntimeError(f"png encode failed: {image_path}")
    return buf.tobytes()


def olmocr_ocr(image_path):
    png = _resize_for_olmocr(image_path)
    b64 = base64.b64encode(png).decode("ascii")
    body = {
        "model": LM_STUDIO_MODEL,
        "temperature": 0.1,
        "max_tokens": 1200,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": OCR_PROMPT},
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
    }
    r = requests.post(
        f"{LM_STUDIO_URL.rstrip('/')}/chat/completions",
        json=body,
        timeout=180,
        headers={"Authorization": "Bearer lm-studio"},
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def ocr_card_image(image_path):
    lines = vision_ocr(image_path)
    if lines is None:
        fields = empty_ocr()
        fields["engine"] = "vision"
        fields["status"] = "failed"
        fields["raw_response"] = json.dumps({"engine": "vision", "error": "unavailable"})
        return fields
    fields = parse_vision_lines(lines)
    fields["engine"] = "vision"
    fields["status"] = "ok"
    fields["raw_response"] = json.dumps({"engine": "vision", "lines": lines}, ensure_ascii=False)
    return fields


def resolve_pdf(name):
    path = Path(name)
    if path.is_file():
        return path
    candidate = SCANS_DIR / name
    if candidate.is_file():
        return candidate
    raise FileNotFoundError(f"PDF not found: {name}")


def parse_page_range(spec, page_count):
    if not spec:
        return list(range(1, page_count + 1))
    pages = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.update(range(int(a), int(b) + 1))
        else:
            pages.add(int(part))
    return [p for p in sorted(pages) if 1 <= p <= page_count]


def _detect_one_page(pdf_path, pdf_name, page_num):
    try:
        page_bgr = render_pdf_page(pdf_path, page_num)
        crops = detect_cards(page_bgr)
        odd = len(crops) < 4 or len(crops) > 16
        failed_path = None
        if not crops or odd:
            failed_path = str(save_failed_page(page_bgr, pdf_name, page_num))
        return {
            "page": page_num,
            "crops": crops,
            "odd": odd or not crops,
            "failed_path": failed_path,
            "error": None,
        }
    except Exception as exc:
        log.exception("Detect failed %s p%s", pdf_name, page_num)
        return {"page": page_num, "crops": [], "odd": True, "failed_path": None, "error": str(exc)}


def persist_page_crops(conn, pdf_name, page_num, result):
    scan = get_or_create_scan(conn, pdf_name, page_num)
    if scan["status"] == "done":
        rows = conn.execute("SELECT * FROM inventory WHERE scan_id = ?", (scan["id"],)).fetchall()
        return scan, list(rows)
    inserted = []
    for crop in result["crops"]:
        found = existing_crop(conn, scan["id"], crop["x"], crop["y"], crop["w"], crop["h"])
        if found:
            inserted.append(found)
            continue
        tmp = CARDS_DIR / f"tmp_{scan['id']}_{crop['x']}_{crop['y']}_{crop['w']}_{crop['h']}.png"
        cv2.imwrite(str(tmp), crop["image"])
        thumb = THUMBS_DIR / f"{tmp.stem}.jpg"
        make_thumb(crop["image"], thumb)
        row = insert_inventory(conn, scan["id"], crop, tmp, thumb)
        uid = row["card_uid"]
        final = CARDS_DIR / f"{uid}.png"
        final_thumb = THUMBS_DIR / f"{uid}.jpg"
        tmp.rename(final)
        if Path(thumb).exists():
            Path(thumb).rename(final_thumb)
        conn.execute(
            "UPDATE inventory SET image_path = ?, thumb_path = ? WHERE id = ?",
            (str(final), str(final_thumb), row["id"]),
        )
        inserted.append(conn.execute("SELECT * FROM inventory WHERE id = ?", (row["id"],)).fetchone())
    status = "needs_review" if result["error"] or result["odd"] else "done"
    if result["error"]:
        status = "failed"
    conn.execute(
        "UPDATE scans SET status = ?, error = ?, card_count = ? WHERE id = ?",
        (status, result["error"], len(inserted), scan["id"]),
    )
    return scan, inserted


def _ocr_and_match_row(row, catalog):
    existing = row
    image_path = existing["image_path"]
    try:
        fields = ocr_card_image(image_path)
    except Exception as exc:
        log.exception("OCR failed %s", existing["card_uid"])
        fields = empty_ocr()
        fields["engine"] = "vision"
        fields["status"] = "failed"
        fields["raw_response"] = str(exc)
    match = match_card(fields, catalog)
    return existing["id"], fields, match


def _olmocr_and_match(row, catalog, previous_fields):
    try:
        raw = olmocr_ocr(row["image_path"])
        fields = parse_olmocr_response(raw)
        fields["engine"] = "olmocr"
        attempts = []
        if previous_fields:
            attempts.append({"engine": previous_fields.get("engine"), "raw": previous_fields.get("raw_response")})
        attempts.append({"engine": "olmocr", "raw": raw})
        fields["raw_response"] = json.dumps(attempts, ensure_ascii=False)
        if fields.get("status") != "invalid_json":
            fields["status"] = "ok"
    except Exception as exc:
        log.warning("olmOCR failed %s: %s", row["card_uid"], exc)
        fields = dict(previous_fields or empty_ocr())
        fields["engine"] = previous_fields.get("engine") if previous_fields else "olmocr"
        fields["status"] = fields.get("status") or "failed"
        extra = {"engine": "olmocr", "error": str(exc)}
        fields["raw_response"] = json.dumps([{"previous": previous_fields.get("raw_response") if previous_fields else None}, extra])
    match = match_card(fields, catalog)
    return row["id"], fields, match


def process_pdf(conn, pdf_name, pages=None, status=None):
    pdf_path = resolve_pdf(pdf_name)
    pdf_name = pdf_path.name
    page_count = pdf_page_count(pdf_path)
    page_nums = parse_page_range(pages, page_count)
    if status is not None:
        status["message"] = f"Detecting {pdf_name} ({len(page_nums)} pages)"

    todo_pages = []
    for page_num in page_nums:
        scan = get_or_create_scan(conn, pdf_name, page_num)
        if scan["status"] == "done":
            log.info("Skip done page %s p%s", pdf_name, page_num)
            continue
        todo_pages.append(page_num)
    conn.commit()

    detect_results = {}
    if todo_pages:
        with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as pool:
            futs = {pool.submit(_detect_one_page, pdf_path, pdf_name, p): p for p in todo_pages}
            for fut in as_completed(futs):
                result = fut.result()
                detect_results[result["page"]] = result
                log.info("Detected %s p%s -> %s cards", pdf_name, result["page"], len(result["crops"]))

    inventory_rows = []
    with WRITE_LOCK:
        for page_num in page_nums:
            if page_num in detect_results:
                _scan, rows = persist_page_crops(conn, pdf_name, page_num, detect_results[page_num])
                inventory_rows.extend(rows)
            else:
                scan = get_or_create_scan(conn, pdf_name, page_num)
                rows = conn.execute("SELECT * FROM inventory WHERE scan_id = ?", (scan["id"],)).fetchall()
                inventory_rows.extend(rows)
        conn.commit()

    catalog = Catalog(conn)
    need_ocr = []
    for row in inventory_rows:
        ocr = conn.execute("SELECT * FROM ocr_results WHERE inventory_id = ?", (row["id"],)).fetchone()
        if ocr:
            continue
        need_ocr.append(row)

    if status is not None:
        status["message"] = f"OCR/match {len(need_ocr)} cards"

    ocr_results = {}
    if need_ocr:
        with ThreadPoolExecutor(max_workers=OCR_WORKERS) as pool:
            futs = [pool.submit(_ocr_and_match_row, row, catalog) for row in need_ocr]
            for fut in as_completed(futs):
                inventory_id, fields, match = fut.result()
                ocr_results[inventory_id] = (fields, match)

    need_olm = []
    queued = set()
    with WRITE_LOCK:
        for inventory_id, (fields, match) in ocr_results.items():
            upsert_ocr(conn, inventory_id, fields)
            apply_match(conn, inventory_id, match)
            if match["confidence"] < OLMOCR_IF_BELOW:
                row = conn.execute("SELECT * FROM inventory WHERE id = ?", (inventory_id,)).fetchone()
                need_olm.append((row, fields))
                queued.add(inventory_id)
        # rematch Vision-only rows that never crossed the old 0.70 gate
        for row in inventory_rows:
            if row["id"] in queued:
                continue
            fresh = conn.execute("SELECT * FROM inventory WHERE id = ?", (row["id"],)).fetchone()
            ocr = conn.execute("SELECT * FROM ocr_results WHERE inventory_id = ?", (row["id"],)).fetchone()
            if not ocr or ocr["engine"] == "olmocr":
                continue
            if fresh["review_status"] == "confirmed":
                continue
            need_olm.append((fresh, dict(ocr)))
            queued.add(row["id"])
        conn.commit()

    if status is not None:
        status["message"] = f"olmOCR on {len(need_olm)} weak matches"

    olm_results = {}
    if need_olm:
        with ThreadPoolExecutor(max_workers=OLMOCR_WORKERS) as pool:
            futs = [pool.submit(_olmocr_and_match, row, catalog, fields) for row, fields in need_olm]
            for fut in as_completed(futs):
                inventory_id, fields, match = fut.result()
                olm_results[inventory_id] = (fields, match)

    image_ids = set()
    with WRITE_LOCK:
        for inventory_id, (fields, match) in olm_results.items():
            upsert_ocr(conn, inventory_id, fields)
            apply_match(conn, inventory_id, match)
        for row in conn.execute(
            """SELECT id, card_reference_id, printing_reference_id FROM inventory
               WHERE card_uid IN (SELECT card_uid FROM inventory i JOIN scans s ON s.id = i.scan_id WHERE s.source_pdf = ?)""",
            (pdf_name,),
        ):
            if row["card_reference_id"]:
                image_ids.add(row["card_reference_id"])
            if row["printing_reference_id"] and row["card_reference_id"]:
                snapshot_printing_price(conn, row["printing_reference_id"], row["card_reference_id"])
        conn.commit()

    if image_ids:
        if status is not None:
            status["message"] = f"Downloading {len(image_ids)} official images"
        with ThreadPoolExecutor(max_workers=IMAGE_WORKERS) as pool:
            futs = [pool.submit(_download_image_locked, conn, card_id) for card_id in image_ids]
            for fut in as_completed(futs):
                fut.result()

    if status is not None:
        status["message"] = f"Finished {pdf_name}"
    return {
        "pdf": pdf_name,
        "pages": page_nums,
        "cards": len(inventory_rows),
        "ocr": len(ocr_results),
        "olmocr": len(olm_results),
    }


def _download_image_locked(conn, card_id):
    with WRITE_LOCK:
        download_card_image(conn, card_id)
        conn.commit()


def list_scan_pdfs():
    if not SCANS_DIR.exists():
        return []
    return sorted(p.name for p in SCANS_DIR.glob("*.pdf"))
