import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import connect, format_card_uid, init_db, sync_card_uids


def test_format_card_uid():
    assert format_card_uid(9, 9) == "9"
    assert format_card_uid(9, 10) == "09"
    assert format_card_uid(47, 1259) == "0047"
    assert format_card_uid(47, 10000) == "00047"


def test_sync_rewrites_uid_and_file():
    tmp = Path(tempfile.mkdtemp())
    card = tmp / "CARD-000007.png"
    thumb = tmp / "CARD-000007.jpg"
    card.write_bytes(b"x")
    thumb.write_bytes(b"y")
    conn = connect(tmp / "t.sqlite")
    init_db(conn)
    conn.execute(
        "INSERT INTO scans (source_pdf, source_page, status) VALUES ('t.pdf', 1, 'done')"
    )
    for i in range(1, 11):
        uid = f"CARD-{i:06d}"
        image = str(card if i == 7 else tmp / f"{uid}.png")
        thumb_path = str(thumb if i == 7 else tmp / f"{uid}.jpg")
        conn.execute(
            """INSERT INTO inventory (
                   id, card_uid, scan_id, crop_x, crop_y, crop_w, crop_h,
                   image_path, thumb_path, edition, condition, review_status, created_at
               ) VALUES (?, ?, 1, ?, 0, 1, 1, ?, ?, 'unknown', 'Unknown', 'confirmed', '2026-01-01')""",
            (i, uid, i, image, thumb_path),
        )
    sync_card_uids(conn)
    row = conn.execute("SELECT * FROM inventory WHERE id = 7").fetchone()
    assert row["card_uid"] == "07"
    assert Path(row["image_path"]).name == "07.png"
    assert Path(row["thumb_path"]).name == "07.jpg"
    assert (tmp / "07.png").read_bytes() == b"x"
    assert (tmp / "07.jpg").read_bytes() == b"y"
    assert not card.exists()
    conn.close()


if __name__ == "__main__":
    test_format_card_uid()
    test_sync_rewrites_uid_and_file()
    print("test_display_id ok")
