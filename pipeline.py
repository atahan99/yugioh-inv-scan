import base64
import json
import logging
import os
import re
import tempfile
import threading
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
    condition_from_text,
    download_card_image,
    edition_from_text,
    match_card,
    normalize_passcode,
    normalize_set_code,
    snapshot_printing_price,
)

log = logging.getLogger(__name__)

RENDER_DPI = 200
CARD_ASPECT = 59 / 86
ASPECT_SLOP = 0.16
PAD = 0.04
PAGE_WORKERS = 4
# Vision deadlocked in its internal semaphore with 8 concurrent requests
OCR_WORKERS = 3
VISION_TIMEOUT = 60
OLMOCR_WORKERS = 2
IMAGE_WORKERS = 4
THUMB_WIDTH = 200
OCR_MAX_DIM = 1288

LM_STUDIO_URL = os.environ.get("LM_STUDIO_URL", "http://127.0.0.1:1234/v1")
LM_STUDIO_MODEL = os.environ.get("LM_STUDIO_MODEL", "allenai/olmocr-2-7b")

SET_CODE_RE = re.compile(r"\b[A-Z0-9]{2,5}-[A-Z]{0,3}\d{1,4}\b", re.I)
SET_PREFIX_RE = re.compile(r"^[A-Z0-9]{2,5}$", re.I)
SET_SUFFIX_RE = re.compile(r"^[A-Z]{0,3}\d{1,4}$", re.I)
PASSCODE_RE = re.compile(r"\b\d{8}\b")
# ponytail: fixed bands; contour the text box if foil/odd crops miss often.
PASSCODE_BAND = (0.00, 0.86, 0.50, 1.00)
SET_BAND = (0.55, 0.68, 1.00, 0.77)
EDITION_BAND = (0.00, 0.67, 0.42, 0.76)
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
set_code is the collector number under the artwork on the right (e.g. SDMA-EN020).
passcode is the 8-digit number at the bottom-left corner, never a set-code suffix like EN020 or EN027.
edition_text is 1st Edition, Limited Edition, Unlimited, or empty.
Never guess a set_code or passcode. Use empty string or null when unreadable."""

SET_OCR_PROMPT = ('Read the collector code printed in this cropped strip of a trading card. '
                  'Return JSON only: {"set_code":""}. Include the entire prefix, hyphen, '
                  'language letters and collector digits exactly as visible. Do not infer '
                  'or invent missing characters. Use an empty string if unreadable.')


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
    if best[2] <= 0.35 and best[0] * best[1] >= 2:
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
    """Find card-shaped regions on a scanned page and return warped crops with their page boxes."""
    gray = cv2.cvtColor(page_bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    page_area = page_bgr.shape[0] * page_bgr.shape[1]
    min_area = page_area * 0.012

    candidates = []
    edges = cv2.Canny(blur, 40, 120)
    card_area = np.prod(_card_px())
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    for thresh, iterations, mode in (
        (cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 35, 5), 2, cv2.RETR_EXTERNAL),
        (edges, 2, cv2.RETR_EXTERNAL),
        # touching cards share an outer contour; their own borders survive as inner contours
        (edges, 1, cv2.RETR_LIST),
    ):
        closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=iterations)
        contours, _ = cv2.findContours(closed, mode, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            rect = cv2.minAreaRect(contour)
            (_cx, _cy), (rw, rh), angle = rect
            if mode == cv2.RETR_LIST:
                # inner outlines are often broken, so size them by their box; whole cards only, not art boxes
                if not (0.75 * card_area < rw * rh < 1.25 * card_area and _aspect_ok(rw, rh)):
                    continue
                area = rw * rh
            elif area < min_area:
                continue
            # touching cards merge into one blob that is not card-shaped but still splits into a grid
            if not _aspect_ok(rw, rh) and _guess_grid(rw, rh) == (1, 1):
                continue
            box = cv2.boxPoints(rect)
            x, y, w, h = cv2.boundingRect(box.astype(np.int32))
            key = (x // 12, y // 12, w // 12, h // 12)
            candidates.append((key, rect, (x, y, w, h), angle, area, mode == cv2.RETR_LIST))

    unique = {}
    for key, rect, box, angle, area, inner in candidates:
        prev = unique.get(key)
        if prev is None or (not inner, area) > (not prev[5], prev[4]):  # same box: the outer-edge pass wins
            unique[key] = (key, rect, box, angle, area, inner)

    crops = []
    for _key, rect, _box, angle, _area, inner in unique.values():
        ordered = _order_box(cv2.boxPoints(rect))
        rw = float(np.linalg.norm(ordered[1] - ordered[0]))
        rh = float(np.linalg.norm(ordered[3] - ordered[0]))
        rows, cols = _guess_grid(rw, rh)
        if rows * cols > 1 and rw / cols > rh / rows:
            continue  # scanned cards are upright: a split into sideways cells is a misread blob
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
                    "inner": inner,
                }
            )

    picked = []
    # inner outlines only fill gaps: a card found by its outer edge keeps its full crop
    for crop in sorted(crops, key=lambda c: (c["inner"], c["w"] * c["h"])):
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
    if re.match(r"^\[.*\]$", line.strip()):
        return True
    if re.fullmatch(r"[\[({\s]*(spell|trap)\s*card[\[\](){}il1!\s★☆]*", low):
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


def _join_set_tokens(texts):
    cleaned = [re.sub(r"[^A-Z0-9-]", "", (t or "").upper()) for t in texts if t]
    blob = " ".join(cleaned)
    found = SET_CODE_RE.findall(blob)
    if found:
        return found[0].upper()
    for i, prefix in enumerate(cleaned):
        if not SET_PREFIX_RE.fullmatch(prefix):
            continue
        for suffix in cleaned[i + 1 :]:
            if SET_SUFFIX_RE.fullmatch(suffix):
                joined = f"{prefix}-{suffix}"
                if SET_CODE_RE.search(joined):
                    return joined
    return ""


def parse_ocr_fields(raw_text, extra=None):
    fields = empty_ocr()
    if extra:
        for key in fields:
            if extra.get(key) not in (None, ""):
                fields[key] = extra[key]
    # Some model responses put the collector suffix in the passcode field.
    # Rejoin only explicitly read language + digits, never an actual passcode.
    prefix = str(fields.get("set_code") or "").strip().upper()
    suffix = str(fields.get("passcode") or "").strip().upper()
    if SET_PREFIX_RE.fullmatch(prefix) and re.fullmatch(r"[A-Z]{2}\d{3}", suffix):
        fields["set_code"] = f"{prefix}-{suffix}"
    fields["passcode"] = normalize_passcode(fields.get("passcode"))
    if fields.get("rarity_text") and re.match(r"^\[.*\]$", str(fields["rarity_text"]).strip()):
        fields["rarity_text"] = ""
    blob = raw_text or fields.get("raw_text") or ""
    fields["raw_text"] = blob
    if not fields["set_code"]:
        found = SET_CODE_RE.findall(blob)
        if found:
            fields["set_code"] = found[0].upper()
        else:
            fields["set_code"] = _join_set_tokens(blob.split())
    if not fields["passcode"]:
        found = PASSCODE_RE.findall(blob)
        if found:
            fields["passcode"] = normalize_passcode(found[0])
    if not fields["edition_text"]:
        fields["edition_text"] = edition_from_text(blob)
        if fields["edition_text"] == "N/A":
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
        fields["name"] = ""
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
    top_lines = [t for y, _x, t in ordered if y < 0.22 and not _junk_name(t)]
    if top_lines:
        extra["name"] = max(top_lines, key=len)
    set_band = [t for y, x, t in ordered if 0.55 <= y <= 0.80 and x > 0.45 and t]
    set_code = _join_set_tokens(set_band)
    if not set_code:
        bottom_left = [t for y, x, t in ordered if y > 0.85 and x < 0.50 and t]
        set_code = _join_set_tokens(bottom_left)
    if set_code:
        extra["set_code"] = set_code
    for y, x, t in ordered:
        if y <= 0.85 or x >= 0.50 or not t:
            continue
        if re.search(r"ATK|DEF", t, re.I):
            continue
        found = PASSCODE_RE.findall(t)
        if found:
            extra["passcode"] = found[0]
            break
        padded = normalize_passcode(t)
        if padded:
            extra["passcode"] = padded
            break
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
    # olmOCR fills edition_text with "1st Edition" for unstamped cards; trust it only when its own
    # transcription shows an edition line (Gemma and a by-eye check found 100+ false 1st Editions).
    if merged.get("edition_text") and not re.search(r"ed[il1]t[il1]on", data.get("raw_text") or "", re.I):
        merged["edition_text"] = ""
    merged["status"] = "ok"
    merged["raw_response"] = raw
    return merged


def vision_ocr(image_path):
    """Apple Vision OCR with a timeout; a hung or failed read returns None."""
    box = {}
    worker = threading.Thread(target=lambda: box.update(lines=_vision_ocr_now(image_path)), daemon=True)
    worker.start()
    # shortcut: a hung Vision call leaks its daemon thread; move Vision to a killable subprocess if hangs recur.
    worker.join(VISION_TIMEOUT)
    if worker.is_alive():
        log.warning("Vision timed out on %s", image_path)
        return None
    return box.get("lines")


def _vision_ocr_now(image_path):
    """Run one VNRecognizeTextRequest on the image and return its text lines."""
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


def olmocr_ocr(image_path, prompt=OCR_PROMPT):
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
                    {"type": "text", "text": prompt},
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


def _enhance_crop(bgr):
    h, w = bgr.shape[:2]
    up = cv2.resize(bgr, (w * 3, h * 3), interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(up, cv2.COLOR_BGR2LAB)
    light, a, b = cv2.split(lab)
    light = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(light)
    return cv2.cvtColor(cv2.merge((light, a, b)), cv2.COLOR_LAB2BGR)


def _region_crop(image_path, band):
    im = cv2.imread(str(image_path))
    if im is None:
        return None
    h, w = im.shape[:2]
    x0, y0, x1, y1 = band
    crop = im[int(h * y0) : int(h * y1), int(w * x0) : int(w * x1)]
    if crop.size == 0:
        return None
    return _enhance_crop(crop)


def _write_temp_png(bgr):
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    dest = Path(path)
    cv2.imwrite(str(dest), bgr)
    return dest


def _vision_on_array(bgr):
    dest = _write_temp_png(bgr)
    try:
        return vision_ocr(dest) or []
    finally:
        dest.unlink(missing_ok=True)


def _ocr_slice(image_path, band, kind, allow_olm=True):
    crop = _region_crop(image_path, band)
    if crop is None:
        return {}
    slines = _vision_on_array(crop)
    blob = "\n".join(item.get("text") or "" for item in slines)
    extra = {}
    if kind == "passcode":
        extra["passcode"] = ""
        for item in slines:
            t = item.get("text") or ""
            if re.search(r"ATK|DEF", t, re.I):
                continue
            extra["passcode"] = normalize_passcode(t)
            if extra["passcode"]:
                break
        if not extra["passcode"]:
            found = [n for n in PASSCODE_RE.findall(blob) if n]
            extra["passcode"] = normalize_passcode(found[0] if found else "")
    else:
        extra["set_code"] = _join_set_tokens(item.get("text") or "" for item in slines)
        if not extra["set_code"]:
            found = SET_CODE_RE.findall(blob)
            extra["set_code"] = found[0].upper() if found else ""
    got = extra.get("passcode") if kind == "passcode" else extra.get("set_code")
    if got or not allow_olm:
        return extra
    dest = _write_temp_png(crop)
    try:
        fields = parse_olmocr_response(olmocr_ocr(dest, prompt=SET_OCR_PROMPT if kind == "set" else OCR_PROMPT))
    except Exception as exc:
        log.warning("slice olmocr %s failed: %s", kind, exc)
        return extra
    finally:
        dest.unlink(missing_ok=True)
    if kind == "passcode":
        extra["passcode"] = normalize_passcode(fields.get("passcode") or fields.get("raw_text"))
    else:
        extra["set_code"] = normalize_set_code(fields.get("set_code") or "") or _join_set_tokens(
            (fields.get("raw_text") or "").split()
        )
    return extra


def ocr_card_image(image_path):
    lines = vision_ocr(image_path)
    if lines is None:
        fields = empty_ocr()
        fields["engine"] = "vision"
        fields["status"] = "failed"
        fields["raw_response"] = json.dumps({"engine": "vision", "error": "unavailable"})
        return fields
    fields = parse_vision_lines(lines)
    targeted = False
    set_slice = _ocr_slice(
        image_path, SET_BAND, "set",
        allow_olm=not normalize_set_code(fields.get("set_code") or ""),
    )
    if set_slice.get("set_code"):
        fields["set_code"] = set_slice["set_code"]
        targeted = True
    if not normalize_passcode(fields.get("passcode")):
        pass_slice = _ocr_slice(image_path, PASSCODE_BAND, "passcode")
        if pass_slice.get("passcode"):
            fields["passcode"] = pass_slice["passcode"]
        targeted = True
    if edition_from_text(fields.get("edition_text"), fields.get("raw_text")) == "N/A":
        crop = _region_crop(image_path, EDITION_BAND)
        if crop is not None:
            blob = "\n".join(item.get("text") or "" for item in _vision_on_array(crop))
            ed = edition_from_text(blob)
            if ed != "N/A":
                fields["edition_text"] = ed
                targeted = True
    fields["passcode"] = normalize_passcode(fields.get("passcode"))
    fields["engine"] = "vision-targeted" if targeted else "vision"
    fields["status"] = "ok"
    fields["raw_response"] = json.dumps({"engine": fields["engine"], "lines": lines}, ensure_ascii=False)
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
        if fields.get("status") == "invalid_json":
            raise ValueError("olmOCR returned invalid JSON")
        if not any(fields.get(key) for key in ("name", "set_code", "passcode")):
            raise ValueError("olmOCR returned no identifying fields")
        for key in ("name", "set_code", "passcode", "edition_text", "rarity_text", "type_text", "attribute", "atk", "def", "description"):
            if fields.get(key) in (None, "") and previous_fields:
                fields[key] = previous_fields.get(key)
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
        fields["engine"] = "olmocr"
        fields["status"] = "failed"
        extra = {"engine": "olmocr", "error": str(exc)}
        fields["raw_response"] = json.dumps([{"previous": previous_fields.get("raw_response") if previous_fields else None}, extra])
    match = match_card(fields, catalog)
    if previous_fields:
        previous_match = match_card(previous_fields, catalog)
        if (
            previous_match["card_reference_id"]
            and (
                match["card_reference_id"] != previous_match["card_reference_id"]
                or match["confidence"] < previous_match["confidence"]
                or (previous_match["printing_reference_id"] and not match["printing_reference_id"])
            )
        ):
            attempt = {key: fields[key] for key in ("engine", "status", "raw_response")}
            fields = {**previous_fields, **attempt, "status": "no_improvement"}
            match = previous_match
    return row["id"], fields, match


def _needs_olmocr(match):
    return match["confidence"] < OLMOCR_IF_BELOW or not (match.get("printing_reference_id") or match.get("verified_set_code"))


def _persist_ocr_match(conn, inventory_id, fields, match):
    """Keep the accepted OCR and inventory match together during automatic retries."""
    current = conn.execute("SELECT * FROM inventory WHERE id = ?", (inventory_id,)).fetchone()
    old = conn.execute("SELECT * FROM ocr_results WHERE inventory_id = ?", (inventory_id,)).fetchone()
    old_conf = current["identification_confidence"] or 0
    same_card = current["card_reference_id"] == match.get("card_reference_id")
    adds_print = same_card and not current["printing_reference_id"] and match.get("printing_reference_id")
    proposed_printing = conn.execute("SELECT set_code FROM printings_reference WHERE id=?", (match.get("printing_reference_id"),)).fetchone()
    conflicts_with_verified_set = current["verified_set_code"] and proposed_printing and normalize_set_code(proposed_printing["set_code"]) != normalize_set_code(current["verified_set_code"])
    keep_old = (
        conflicts_with_verified_set
        or (old_conf > 0 and current["card_reference_id"] and not same_card)
        or (current["printing_reference_id"] and current["printing_reference_id"] != match.get("printing_reference_id"))
        or ((match.get("confidence") or 0) < old_conf and not adds_print)
    )
    if keep_old:
        previous = _ocr_as_fields(old) if old else empty_ocr()
        fields = {
            **previous,
            "engine": fields.get("engine"),
            "status": "no_improvement",
            "raw_response": json.dumps([
                {"previous": previous.get("raw_response")},
                {"engine": fields.get("engine"), "raw": fields.get("raw_response")},
            ], ensure_ascii=False),
        }
        match = {key: current[key] for key in (
            "card_reference_id", "printing_reference_id", "review_status", "edition",
            "set_resolution", "set_resolution_reason",
            "verified_set_code",
        )}
        match["confidence"] = old_conf
    upsert_ocr(conn, inventory_id, fields)
    apply_match(conn, inventory_id, match)
    return fields, match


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
            fields, match = _persist_ocr_match(conn, inventory_id, fields, match)
            if _needs_olmocr(match):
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
            if fresh["review_status"] == "confirmed" and fresh["printing_reference_id"]:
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
            _persist_ocr_match(conn, inventory_id, fields, match)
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


def _ocr_as_fields(ocr):
    if not ocr:
        return {}
    return {
        "name": ocr["name"],
        "set_code": ocr["set_code"],
        "passcode": ocr["passcode"],
        "edition_text": ocr["edition_text"],
        "rarity_text": ocr["rarity_text"],
        "type_text": ocr["type_text"],
        "attribute": ocr["attribute"],
        "atk": ocr["atk"],
        "def": ocr["def_stat"],
        "description": ocr["description"],
        "raw_text": ocr["raw_text"],
        "raw_response": ocr["raw_response"],
        "engine": ocr["engine"],
        "status": ocr["status"],
    }


def _gap_ids(conn):
    ids = [
        row["id"]
        for row in conn.execute(
            """SELECT i.id
               FROM inventory i
               LEFT JOIN ocr_results o ON o.inventory_id = i.id
               LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id
               WHERE i.printing_reference_id IS NULL
                  OR COALESCE(pr.set_code, o.set_code, '') = ''
                  OR COALESCE(pr.rarity, o.rarity_text, '') = ''"""
        )
    ]
    for row in conn.execute(
        """SELECT i.id, o.passcode
           FROM inventory i
           LEFT JOIN ocr_results o ON o.inventory_id = i.id"""
    ):
        if not normalize_passcode(row["passcode"]):
            ids.append(row["id"])
    return list(dict.fromkeys(ids))


def _gap_counts(conn):
    row = conn.execute(
        """SELECT
               SUM(i.printing_reference_id IS NULL) AS no_printing,
               SUM(COALESCE(pr.set_code, o.set_code, '') = '') AS no_set,
               SUM(COALESCE(pr.rarity, o.rarity_text, '') = '') AS no_rarity
           FROM inventory i
           LEFT JOIN ocr_results o ON o.inventory_id = i.id
           LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id"""
    ).fetchone()
    return {key: row[key] or 0 for key in row.keys()}


def _maybe_set_condition(conn, inventory_id, current, *texts):
    if current and current != "Unknown":
        return False
    cond = condition_from_text(*texts)
    if not cond:
        return False
    conn.execute("UPDATE inventory SET condition = ? WHERE id = ?", (cond, inventory_id))
    return True


def fill_gaps(conn, status=None, rescan=False):
    catalog = Catalog(conn)
    rematched = 0
    conditions = 0
    rows = conn.execute("SELECT id, condition FROM inventory").fetchall()
    with WRITE_LOCK:
        if rescan:
            log.info("fill-gaps rescan %s cards", len(rows))
        if not rescan:
            for row in rows:
                ocr = conn.execute(
                    "SELECT * FROM ocr_results WHERE inventory_id = ?", (row["id"],)
                ).fetchone()
                fields = _ocr_as_fields(ocr)
                if fields:
                    _persist_ocr_match(conn, row["id"], fields, match_card(fields, catalog))
                    rematched += 1
                if fields and _maybe_set_condition(
                    conn, row["id"], row["condition"],
                    fields.get("edition_text"), fields.get("raw_text"), fields.get("raw_response"),
                ):
                    conditions += 1
        conn.commit()
    log.info("fill-gaps rematch %s conditions %s", rematched, conditions)

    gap_ids = [row["id"] for row in conn.execute("SELECT id FROM inventory")] if rescan else _gap_ids(conn)
    need = [
        conn.execute("SELECT * FROM inventory WHERE id = ?", (inventory_id,)).fetchone()
        for inventory_id in gap_ids
    ]
    if status is not None:
        status["message"] = f"OCR/match {len(need)} gap cards"

    ocr_results = {}
    need_olm = []
    need_vision = []
    for row in need:
        ocr = conn.execute("SELECT * FROM ocr_results WHERE inventory_id = ?", (row["id"],)).fetchone()
        junk_pass = not normalize_passcode(ocr["passcode"] if ocr else "")
        if rescan:
            need_vision.append(row)
            continue
        if ocr and ocr["engine"] == "olmocr":
            continue
        if junk_pass or not ocr:
            need_vision.append(row)
        elif ocr["engine"] in ("vision", "vision-targeted"):
            need_olm.append((row, _ocr_as_fields(ocr)))
        else:
            need_vision.append(row)
    # ponytail: Vision/pyobjc deadlocks off the main thread in this runtime
    if need_vision:
        log.info("fill-gaps vision %s cards", len(need_vision))
        for i, row in enumerate(need_vision, 1):
            inventory_id, fields, match = _ocr_and_match_row(row, catalog)
            ocr_results[inventory_id] = (fields, match)
            if i % 25 == 0 or i == len(need_vision):
                log.info("fill-gaps vision %s/%s", i, len(need_vision))

    with WRITE_LOCK:
        for inventory_id, (fields, match) in ocr_results.items():
            if not normalize_set_code(fields.get("set_code") or ""):
                match["printing_reference_id"] = None
            fields, match = _persist_ocr_match(conn, inventory_id, fields, match)
            if (not rescan) or _needs_olmocr(match):
                row = conn.execute("SELECT * FROM inventory WHERE id = ?", (inventory_id,)).fetchone()
                need_olm.append((row, fields))
        conn.commit()

    if status is not None:
        status["message"] = f"olmOCR on {len(need_olm)} gap cards"

    olm_ok = 0
    if need_olm:
        log.info("fill-gaps olmocr %s cards via %s %s", len(need_olm), LM_STUDIO_URL, LM_STUDIO_MODEL)
        with ThreadPoolExecutor(max_workers=OLMOCR_WORKERS) as pool:
            futs = [pool.submit(_olmocr_and_match, row, catalog, fields) for row, fields in need_olm]
            pending = []
            done = 0
            for fut in as_completed(futs):
                pending.append(fut.result())
                done += 1
                if len(pending) < 10 and done < len(need_olm):
                    continue
                with WRITE_LOCK:
                    for inventory_id, fields, match in pending:
                        if not normalize_set_code(fields.get("set_code") or ""):
                            match["printing_reference_id"] = None
                        fields, match = _persist_ocr_match(conn, inventory_id, fields, match)
                        current = conn.execute(
                            "SELECT condition FROM inventory WHERE id = ?", (inventory_id,)
                        ).fetchone()
                        if _maybe_set_condition(
                            conn, inventory_id, current["condition"] if current else None,
                            fields.get("edition_text"), fields.get("raw_text"), fields.get("raw_response"),
                        ):
                            conditions += 1
                    conn.commit()
                olm_ok += len(pending)
                pending = []
                log.info("fill-gaps olmocr %s/%s", done, len(need_olm))

    leftover = _gap_counts(conn)
    total = conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0]
    log.info("fill-gaps leftover %s", leftover)

    return {
        "total": total,
        "rematched": rematched,
        "ocr": len(ocr_results),
        "olmocr": olm_ok,
        "conditions": conditions,
        "leftover": leftover,
    }


def list_scan_pdfs():
    if not SCANS_DIR.exists():
        return []
    return sorted(p.name for p in SCANS_DIR.glob("*.pdf"))
