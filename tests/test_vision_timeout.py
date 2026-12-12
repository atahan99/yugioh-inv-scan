import sys
import time
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import ocr_card_image


def test_hung_vision_call_fails_fast():
    """A Vision call that never returns must time out into the failed-Vision path instead of stalling the scan."""
    started = time.monotonic()
    with patch("pipeline.VISION_TIMEOUT", 0.2), patch("pipeline._vision_ocr_now", side_effect=lambda _p: time.sleep(30)):
        fields = ocr_card_image("unused.png")
    assert time.monotonic() - started < 2, "timeout should return quickly"
    assert fields["status"] == "failed" and fields["engine"] == "vision"


if __name__ == "__main__":
    test_hung_vision_call_fails_fast()
    print("test_vision_timeout ok")
