import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import type_family


def run():
    assert type_family("Spell Card") == "Spell"
    assert type_family("Ritual Spell Card") == "Spell"
    assert type_family("Trap Card") == "Trap"
    assert type_family("Effect Monster") == "Monster"
    assert type_family("Synchro Monster") == "Monster"
    assert type_family("Token") == "Token"
    assert type_family("") == "Unknown"
    assert type_family(None) == "Unknown"
    print("test_counts ok")


if __name__ == "__main__":
    run()
