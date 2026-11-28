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


def test_the_readme_licence_and_submission_notes_are_in_place():
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert "## For judges" in readme and "The join link is in our submission notes." in readme
    assert "```mermaid" in readme and "t.me/" not in readme.split("## For judges")[1].split("\n## ")[0]
    licence = (REPO / "LICENSE").read_text(encoding="utf-8")
    assert licence.startswith("MIT License") and "Dhananjay Pandit" in licence
    notes = (REPO / "docs" / "demo" / "submission.md").read_text(encoding="utf-8")
    assert "@flydotio" in notes and "<join link>" in notes
    assert unbacked(readme) == [] and unbacked(notes) == []
