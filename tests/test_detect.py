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


if __name__ == "__main__":
    test_detects_two_portrait_cards()
    print("test_detect ok")
