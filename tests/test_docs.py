import re
from pathlib import Path

REPO = Path(__file__).parent.parent
CLAIMS = re.compile(r"300\s?ms|HMAC|fork(s|ed|ing)? (two|sibling|a )", re.IGNORECASE)


def unbacked(text: str) -> list[str]:
    return [m.group(0) for m in CLAIMS.finditer(text)]


def test_the_script_has_every_shot_and_claims_nothing_the_code_does_not_do():
    script = (REPO / "docs" / "demo" / "script.md").read_text(encoding="utf-8")
    for mark in ("0:00", "0:15", "0:40", "0:55", "1:10", "1:30", "1:55", "2:15"):
        assert mark in script
    assert "safe take" in script.lower() and "Open a change" in script and unbacked(script) == []
