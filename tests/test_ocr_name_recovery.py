import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.recover_ocr_names import recovered_name

assert recovered_name("[SPELL CARDI", "WORM BAIT\n[SPELL CARDI", "Worm Bait") == "WORM BAIT"
assert recovered_name("[SPELL CARDI", "OTHER CARD\n[SPELL CARDI", "Worm Bait") is None
assert recovered_name("[SPELL CARDI", "[SPELL CARDI", "Worm Bait") is None
assert recovered_name("User correction", "WORM BAIT", "Worm Bait") is None
print("test_ocr_name_recovery ok")
