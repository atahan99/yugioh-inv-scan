import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from verify_with_vision_model import disagreements


def _row(**kw):
    row = {"edition": "1st Edition", "set_code": "5DS3-EN035", "name": "Sakuretsu Armor"}
    row.update(kw)
    return row


def test_edition_disagreement():
    assert disagreements(_row(), {"edition": "none"}, []) == [("edition", "1st Edition", "N/A")]
    assert disagreements(_row(), {"edition": "1st Edition"}, []) == []
    assert disagreements(_row(), {"edition": ""}, []) == []  # unread is not a disagreement


def test_set_code_only_when_real_printing():
    printings = ["5DS3-EN035", "SD10-EN033"]
    assert disagreements(_row(), {"set_code": "SD10-EN033"}, printings) == [("set_code", "5DS3-EN035", "SD10-EN033")]
    assert disagreements(_row(), {"set_code": "SD1O-EN083"}, printings) == []  # misread, not a printing
    assert disagreements(_row(), {"set_code": "5DS3-035"}, printings) == []  # same printing, no region


def test_name_rename_is_flagged_but_case_is_not():
    assert disagreements(_row(), {"name": "SAKURETSU ARMOR"}, []) == []
    assert disagreements(_row(name="Cipher Soldier"), {"name": "Kinetic Soldier"}, [])[0][0] == "name"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("test_vision_model_check ok")
