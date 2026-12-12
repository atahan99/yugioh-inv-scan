"""Second opinion on every card from a general vision model in LM Studio (default google/gemma-4-31b).

Reads each crop's name, set code and edition stamp, then lists where the model disagrees with the
collection database. Read-only: the database is never changed. Reads are cached in
work/vision_model_reads.jsonl, so an interrupted run resumes where it stopped.
"""
import argparse
import base64
import csv
import json
import os
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import DB_PATH, EXPORTS_DIR, WORK_DIR
from reference import normalize_name, set_key

LM_STUDIO_URL = os.environ.get("LM_STUDIO_URL", "http://127.0.0.1:1234/v1")
MODEL = os.environ.get("VERIFY_MODEL", "google/gemma-4-31b")
CACHE = WORK_DIR / "vision_model_reads.jsonl"
PROMPT = (
    "This is a scanned English Yu-Gi-Oh! trading card. Read it carefully and answer with JSON only:\n"
    '{"name": card name exactly as printed, '
    '"set_code": the code printed at the right just below the artwork, e.g. "LOB-EN027" or "SDMA-EN015", '
    '"edition": "1st Edition" if a "1st Edition" stamp is printed at the left just below the artwork, '
    '"Limited Edition" if "Limited Edition" is printed there, or "none" if nothing is printed there}\n'
    'Use "" for anything you cannot read. Do not guess.'
)
EDITIONS = {"1st edition": "1st Edition", "limited edition": "Limited Edition", "none": "N/A"}


def read_card(uid, image_path):
    """Ask the vision model for name, set code and edition stamp on one crop; cached per card."""
    image = base64.b64encode(Path(image_path).read_bytes()).decode()
    body = {
        "model": MODEL,
        "temperature": 0,
        "max_tokens": 1000,  # the model may reason first; 200 cut answers off
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
        ]}],
    }
    try:
        r = requests.post(f"{LM_STUDIO_URL.rstrip('/')}/chat/completions", json=body, timeout=300)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        found = re.search(r"\{.*\}", text, re.S)
        data = json.loads(found.group()) if found else {"raw": text}
    except Exception as exc:
        data = {"error": str(exc)}
    data["uid"] = uid
    return data


def disagreements(row, read, printings):
    """What the model saw that differs from the database row. printings: set codes this card exists in."""
    out = []
    edition = EDITIONS.get((read.get("edition") or "").strip().lower())
    if edition and edition != row["edition"]:
        out.append(("edition", row["edition"], edition))
    seen_set = read.get("set_code") or ""
    # A misread that is not a printing of this card is noise; only a real alternative printing counts.
    if seen_set and row["set_code"] and set_key(seen_set) != set_key(row["set_code"]):
        if any(set_key(code) == set_key(seen_set) for code in printings):
            out.append(("set_code", row["set_code"], seen_set))
    seen_name = normalize_name(read.get("name") or "")
    known = normalize_name(row["name"] or "")
    if seen_name and known and seen_name not in known and known not in seen_name:
        out.append(("name", row["name"], read.get("name")))  # often an official rename; check by eye
    return out


def main():
    """Read every card (resuming from the cache) and write the disagreements CSV; never writes the DB."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--csv", default=str(EXPORTS_DIR / "vision-model-check.csv"))
    args = parser.parse_args()
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT i.card_uid, i.image_path, i.edition, i.card_reference_id, cr.name,
                  COALESCE(pr.set_code, i.verified_set_code) AS set_code
           FROM inventory i
           LEFT JOIN cards_reference cr ON cr.id = i.card_reference_id
           LEFT JOIN printings_reference pr ON pr.id = i.printing_reference_id
           ORDER BY i.id"""
    ).fetchall()
    reads = {}
    if CACHE.exists():
        for line in CACHE.read_text().splitlines():
            data = json.loads(line)
            if not data.get("error"):
                reads[data["uid"]] = data
    todo = [(row["card_uid"], row["image_path"]) for row in rows if row["card_uid"] not in reads]
    print(f"{MODEL}: {len(reads)} cached, {len(todo)} to read")
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=args.workers) as pool, CACHE.open("a") as cache:
        for n, data in enumerate(pool.map(lambda job: read_card(*job), todo), 1):
            cache.write(json.dumps(data, ensure_ascii=False) + "\n")
            cache.flush()
            reads[data["uid"]] = data
            if n % 50 == 0:
                print(f"  read {n}/{len(todo)}", flush=True)
    found = []
    for row in rows:
        printings = [r[0] for r in conn.execute(
            "SELECT set_code FROM printings_reference WHERE card_id = ?", (row["card_reference_id"],))]
        for field, stored, seen in disagreements(row, reads.get(row["card_uid"], {}), printings):
            found.append((row["card_uid"], row["name"], field, stored, seen))
    Path(args.csv).parent.mkdir(parents=True, exist_ok=True)
    with open(args.csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Inventory ID", "Card", "Field", "Database", f"{MODEL}"])
        writer.writerows(found)
    counts = {}
    for item in found:
        counts[item[2]] = counts.get(item[2], 0) + 1
    print(f"Disagreements: {counts or 'none'} -> {args.csv}")


if __name__ == "__main__":
    main()
