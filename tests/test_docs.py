import re
from pathlib import Path

import pytest

REPO = Path(__file__).parent.parent
# Claims the code does not back: a sub-second restore, signed tokens, forked Sprites.
FORK = r"\bfork(?:s|ed|ing)?\b"
SPRITE = r"\bsprites?\b"
NEAR = r"\W+(?:\w+\W+){0,3}"
CLAIMS = re.compile(
    r"\b300\s?(?:ms|milliseconds?)\b|\b0\.3\s?(?:s|secs?|seconds?)\b|HMAC"
    rf"|{FORK} (?:two|sibling|a )|{FORK}{NEAR}{SPRITE}|{SPRITE}{NEAR}{FORK}",
    re.IGNORECASE,
)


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


@pytest.mark.parametrize("claim", [
    "a 300 ms restore", "a 300ms restore", "restores in 300 milliseconds", "back in 0.3 s",
    "back in 0.3 seconds", "HMAC-signed tokens", "it forks a worker", "forked Sprites",
    "it forks two Sprites", "the Gateway forking a Sprite", "Sprites that are forked", "a Sprite it forks",
])
def test_the_claims_check_catches_each_forbidden_form(claim):
    assert unbacked(claim) != []


def test_the_claims_check_lets_an_innocent_sentence_through():
    assert unbacked("the kit is delivered in three files") == []
    assert unbacked("a restore takes about 15 s warm and 48 s cold on the Sprite") == []


def test_neither_post_carries_the_join_link():
    notes = (REPO / "docs" / "demo" / "submission.md").read_text(encoding="utf-8")
    posts = [part.split("\n## ")[0] for part in notes.split("## Social post")[1:]]
    assert len(posts) == 2 and all("t.me/" not in post for post in posts)
