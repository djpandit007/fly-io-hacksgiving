"""The census: popular services' standing terms, graded once, so the bot can say how common a clause is.

A census is graded, not watched: it never creates snapshots or history. Grading one document asks only
Jev: which red flags it has, which section of the text states each one, and how much that clause
matters. The clause is always a section of the given text, never model output.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from app import judge, playbooks
from app.db import DOC_ROLE_LABELS
from app.gateway import Gateway
from app.watch import sections

FOUND = 0.7  # the bar verdict cards use to call a red flag found
ROLE_DOMAIN = {"terms": "consumer_tos", "privacy": "privacy_and_ai"}
WINDOW_CHARS = judge.MAX_DOCUMENT_CHARS
WINDOW_OVERLAP = 5_000
MAX_CANDIDATES = 3
CLAUSE_CHARS = 2_000
STATE_BUDGET_CHARS = 60_000

# Words that a section stating each flag is likely to use; they pick the sections Jev is asked about.
FLAG_WORDS: dict[str, frozenset[str]] = {
    # consumer_tos
    "auto_renews": frozenset({"renew", "renews", "renewal", "automatically", "subscription", "subscriptions",
                              "trial", "recurring"}),
    "arbitration": frozenset({"arbitration", "arbitrate", "arbitrator", "class", "waive", "waiver", "dispute",
                              "disputes"}),
    "data_sharing": frozenset({"share", "sharing", "sell", "sale", "third", "parties", "partners",
                               "advertising"}),
    "unilateral_changes": frozenset({"change", "changes", "modify", "amend", "update", "revise", "discretion",
                                     "continued"}),
    "content_licence": frozenset({"licence", "license", "content", "upload", "sublicense", "royalty",
                                  "worldwide", "perpetual"}),
    "hard_to_cancel": frozenset({"cancel", "cancellation", "cancelling", "canceling", "terminate", "notice",
                                 "writing", "phone"}),
    # privacy_and_ai
    "ai_model_training": frozenset({"train", "training", "ai", "artificial", "intelligence", "machine",
                                    "learning", "models"}),
    "data_broker_sale": frozenset({"sell", "sale", "rent", "brokers", "broker", "third", "parties", "trade"}),
    "biometric_or_location": frozenset({"biometric", "face", "facial", "voice", "fingerprint", "fingerprints",
                                        "location", "geolocation"}),
    "indefinite_retention": frozenset({"retain", "retention", "keep", "store", "stored", "period", "long",
                                       "indefinitely"}),
    "cross_context_ads": frozenset({"track", "tracking", "cookies", "advertising", "ads", "targeted", "devices",
                                    "websites"}),
    "no_deletion_right": frozenset({"delete", "deletion", "erase", "erasure", "remove", "rights", "request",
                                    "access"}),
}


class FlagGrade(BaseModel):
    flag: str
    p: float
    clause: str | None = None
    severity: float | None = None
    has_opt_out: bool = False


def windows(text: str) -> list[str]:
    """The whole text when Jev can read it at once; otherwise overlapping slices that cover it."""
    if len(text) <= WINDOW_CHARS:
        return [text]
    parts, start = [], 0
    while True:
        parts.append(text[start:start + WINDOW_CHARS])
        if start + WINDOW_CHARS >= len(text):
            return parts
        start += WINDOW_CHARS - WINDOW_OVERLAP


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def candidates(text: str, flag: str) -> list[str]:
    """Up to MAX_CANDIDATES sections (or paragraphs) that use the flag's words, most shared words first."""
    units = [s.text for s in sections(text)]
    if len(units) < 3:
        units = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    words = FLAG_WORDS[flag]
    scored = [(len(_words(u) & words), u) for u in units]
    ranked = sorted((s for s in scored if s[0]), key=lambda s: -s[0])  # stable: document order on a tie
    return [u[:CLAUSE_CHARS] for _, u in ranked[:MAX_CANDIDATES]]


def _within_budget(items: list[tuple[str, int, str]]) -> list[tuple[str, int, str]]:
    """Drop every third candidate, then every second, while their texts exceed STATE_BUDGET_CHARS."""
    for every in (3, 2):
        if sum(len(t) for _, _, t in items) <= STATE_BUDGET_CHARS:
            break
        items = [it for i, it in enumerate(items, start=1) if i % every]
    return items


async def grade(gw: Gateway | None, name: str, role: str, text: str) -> list[FlagGrade]:
    """One grade per flag of the role's battery, in battery order. Asks only Jev."""
    battery = playbooks.battery(ROLE_DOMAIN[role])
    title = f"{name} ({DOC_ROLE_LABELS[role]})"
    best: dict[str, float] = {}
    for window in windows(text):
        answers = await judge.red_flags(gw, title, window, battery)
        for flag, p in answers.items():
            best[flag] = max(best.get(flag, 0.0), p)
    grades = {flag: FlagGrade(flag=flag, p=best.get(flag, 0.0)) for flag in battery}

    items = [(flag, n, c) for flag in battery if grades[flag].p >= FOUND
             for n, c in enumerate(candidates(text, flag), start=1)]
    items = _within_budget(items)
    state = {f"{flag}__{n}": c for flag, n, c in items}
    questions: dict[str, str] = {}
    for flag, n, _ in items:
        key = f"{flag}__{n}"
        questions[key] = f"Does `{key}` state this? {battery[flag]}"
        questions[f"opt__{key}"] = f"Does `{key}` give the reader a way to opt out of it, reject it or object to it?"
    answers = await judge.nouls(gw, state, questions) if questions else {}

    located: list[str] = []
    for flag in battery:
        keys = [f"{f}__{n}" for f, n, _ in items if f == flag]
        if not keys:
            continue
        key = max(keys, key=lambda k: answers.get(k, 0.0))
        if answers.get(key, 0.0) >= FOUND:
            grades[flag].clause = state[key]
            grades[flag].has_opt_out = answers.get(f"opt__{key}", 0.0) >= FOUND
            located.append(flag)

    severities = await judge.clause_severity(gw, [grades[f].clause for f in located]) if located else []
    for flag, severity in zip(located, severities, strict=True):
        grades[flag].severity = severity
    return [grades[flag] for flag in battery]
