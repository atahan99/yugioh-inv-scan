import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import detect_cards


def _card_rect(img, x, y, w, h):
    cv2.rectangle(img, (x, y), (x + w, y + h), (20, 40, 80), -1)
    cv2.rectangle(img, (x, y), (x + w, y + h), (5, 5, 5), 8)


def test_detects_two_portrait_cards():
    page = np.full((1400, 1100, 3), 245, dtype=np.uint8)
    # Yu-Gi-Oh ratio ~59:86. At this scale: 280 x 408
    _card_rect(page, 80, 80, 280, 408)
    _card_rect(page, 460, 80, 280, 408)
    crops = detect_cards(page)
    assert len(crops) == 2, f"expected 2 cards, got {len(crops)}"
    for crop in crops:
        h, w = crop["image"].shape[:2]
        assert h > w, "crop should be portrait"
        assert w >= 280 and h >= 400, "padding should keep the full card"


def test_detects_touching_cards_grid():
    """Cards touching on the glass merge into one non-card-shaped blob; it must still split into cards."""
    page = np.full((2337, 1653, 3), 245, dtype=np.uint8)
    # real card size at 200 dpi, 2 rows x 3 cols with no gaps between cards
    cw, ch = 465, 677
    for r in range(2):
        for c in range(3):
            _card_rect(page, 80 + c * cw, 120 + r * ch, cw, ch)
    crops = detect_cards(page)
    assert len(crops) == 6, f"expected 6 cards, got {len(crops)}"
    for crop in crops:
        assert abs(crop["w"] - cw) < 40 and abs(crop["h"] - ch) < 40, crop


def test_card_inner_frame_does_not_replace_its_edge():
    """A card's printed inner frame is also card-shaped; the crop must still follow the outer edge."""
    page = np.full((2337, 1653, 3), 245, dtype=np.uint8)
    cw, ch = 465, 677
    _card_rect(page, 306, 406, cw, ch)  # mid-bucket, as on real scans
    cv2.rectangle(page, (328, 428), (306 + cw - 22, 406 + ch - 22), (200, 200, 200), 6)  # frame inside the border
    crops = detect_cards(page)
    assert len(crops) == 1, crops
    assert abs(crops[0]["w"] - cw) < 20 and abs(crops[0]["h"] - ch) < 20, crops[0]


if __name__ == "__main__":
    test_detects_two_portrait_cards()
    test_detects_touching_cards_grid()
    test_card_inner_frame_does_not_replace_its_edge()
    print("test_detect ok")
