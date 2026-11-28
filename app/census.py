"""The census: popular services' standing terms, graded once, so the bot can say how common a clause is.

A census is graded, not watched: it never creates snapshots or history. Grading one document asks only
Jev: which red flags it has, which section of the text states each one, and how much that clause
matters. The clause is always a section of the given text, never model output.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from urllib.parse import urlparse

from pydantic import BaseModel

from app import (
    agent,
    benchmark,
    census_seed,
    db,
    discover,
    judge,
    memory,
    playbooks,
    taps,
)
from app.agent import Clients
from app.census_seed import Seed
from app.db import DOC_ROLE_LABELS, CensusRow
from app.gateway import Gateway
from app.outgoing import Outgoing
from app.telegram import MAX_LEN, Buttons, esc
from app.watch import sections, sha

log = logging.getLogger(__name__)

FOUND = 0.7  # the bar verdict cards use to call a red flag found
ROLE_DOMAIN = {"terms": "consumer_tos", "privacy": "privacy_and_ai"}
WINDOW_CHARS = judge.MAX_DOCUMENT_CHARS
WINDOW_OVERLAP = 5_000
MAX_CANDIDATES = 3
CLAUSE_CHARS = 2_000
STATE_BUDGET_CHARS = 60_000
SEEDS = census_seed.SEEDS  # the services /census runs over
MAX_SERVICES = 100
CONCURRENCY = 4
PROGRESS_EVERY = 10
MIN_PAGE_CHARS = 2_000
MIN_PROSE_CHARS = 2_000   # of a page's text, at least this much must sit in lines of prose...
PROSE_LINE_CHARS = 120    # ...lines this long or longer: a link hub, a sign-in wall or a script shell has none
DROPPED_KEY = "census_dropped"  # kv: the domains /census drop removed, which later runs skip
PENDING_SHA = ""  # a document saved before its clauses were all published: graded again next run
UNPUBLISHED = "unpublished:"  # prefixes the hash of a document graded without Pinecone: none of it is public

# Flags that ask whether something is missing. A window without the relevant section looks as if the
# right were missing, so every window must agree; and an absence has no clause to quote.
ABSENCE_FLAGS = frozenset({"indefinite_retention", "no_deletion_right"})

# Stems that a section stating each flag is likely to use; a word of the text matches a stem it starts
# with. They pick the sections Jev is asked about, so words found in most sections of any terms are left out.
FLAG_WORDS: dict[str, frozenset[str]] = {
    # consumer_tos
    "auto_renews": frozenset({"renew", "automatic", "recurr", "subscript", "trial"}),
    "arbitration": frozenset({"arbitrat", "waive", "dispute", "class", "jury"}),
    "data_sharing": frozenset({"share", "sharing", "sell", "sold", "sale", "advertis", "partner", "affiliat"}),
    "unilateral_changes": frozenset({"modif", "amend", "revis", "discretion", "sole", "unilateral"}),
    "content_licence": frozenset({"licen", "sublicen", "royalt", "worldwide", "perpetual", "irrevocab", "upload"}),
    "hard_to_cancel": frozenset({"cancel", "terminat", "phone", "telephon", "letter", "advance"}),
    # privacy_and_ai
    "ai_model_training": frozenset({"train", "machine", "model", "artificial", "neural", "learn"}),
    "data_broker_sale": frozenset({"sell", "sold", "sale", "broker", "rent", "monetiz"}),
    "biometric_or_location": frozenset({"biometric", "facial", "voice", "fingerprint", "geolocat", "location",
                                        "gps"}),
    "indefinite_retention": frozenset({"retain", "retent", "indefinite", "store", "storing", "storage", "archiv"}),
    "cross_context_ads": frozenset({"track", "cookie", "pixel", "beacon", "advertis", "target", "cross"}),
    "no_deletion_right": frozenset({"delet", "erase", "erasure", "forgotten", "purg"}),
}

FLAG_LABELS: dict[str, str] = {
    "auto_renews": "auto-renews",
    "arbitration": "binding arbitration",
    "data_sharing": "shares or sells your data",
    "unilateral_changes": "can change the terms without asking",
    "content_licence": "broad licence to your content",
    "hard_to_cancel": "hard to cancel",
    "ai_model_training": "can train AI on your data",
    "data_broker_sale": "sells data to brokers",
    "biometric_or_location": "collects biometrics or location",
    "indefinite_retention": "keeps data indefinitely",
    "cross_context_ads": "tracks you across sites",
    "no_deletion_right": "no right to deletion",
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


def _shared(text: str, stems: frozenset[str]) -> int:
    """How many of the stems start at least one word of the text."""
    words = set(re.findall(r"\w+", text.lower()))
    return sum(any(w.startswith(s) for w in words) for s in stems)


def _pieces(unit: str, heading: str) -> list[str]:
    """The unit divided at line breaks into pieces of at most CLAUSE_CHARS; each later piece starts
    with the unit's heading line (if any); a single line too long for a piece is cut."""
    if len(unit) <= CLAUSE_CHARS:
        return [unit]
    lines = unit.split("\n")[1:] if heading else unit.split("\n")
    pieces: list[str] = []
    current = heading
    for line in lines:
        joined = f"{current}\n{line}" if current else line
        if len(joined) <= CLAUSE_CHARS:
            current = joined
            continue
        if current != heading:
            pieces.append(current)
        current = (f"{heading}\n{line}" if heading else line)[:CLAUSE_CHARS]
    if current != heading:
        pieces.append(current)
    return pieces


def candidates(text: str, flag: str) -> list[str]:
    """Up to MAX_CANDIDATES pieces of sections (or paragraphs) that use the flag's words, most shared
    words first. Each is at most CLAUSE_CHARS and ranked on exactly the text Jev will read."""
    secs = sections(text)
    if len(secs) >= 3:
        units = [(s.text, f"## {s.heading}" if s.heading else "") for s in secs]
    else:
        units = [(p.strip(), "") for p in re.split(r"\n\s*\n", text) if p.strip()]
    stems = FLAG_WORDS[flag]
    scored = [(_shared(p, stems), p) for unit, heading in units for p in _pieces(unit, heading)]
    ranked = sorted((s for s in scored if s[0]), key=lambda s: -s[0])  # stable: document order on a tie
    return [p for _, p in ranked[:MAX_CANDIDATES]]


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
            keep = min if flag in ABSENCE_FLAGS else max  # something is missing only if every window agrees
            best[flag] = keep(best[flag], p) if flag in best else p
    grades = {flag: FlagGrade(flag=flag, p=best.get(flag, 0.0)) for flag in battery}

    items = [(flag, n, c) for flag in battery if grades[flag].p >= FOUND and flag not in ABSENCE_FLAGS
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


# --- Storing and reading ---------------------------------------------------------------------------

def _host(url: str) -> str | None:
    """The URL's host, lower-cased without a trailing dot, or None when it has none or is malformed."""
    try:
        host = urlparse(url).hostname
    except ValueError:
        return None
    return (host or "").rstrip(".") or None


def site(url_or_host: str) -> str:
    """The registrable domain of a URL or a bare host. A leading `www.` is dropped first, as elsewhere in
    the bot, so a host under no known public suffix (acme.test) still names the service."""
    host = (_host(url_or_host) or "") if "://" in url_or_host else url_or_host
    return discover.registrable_domain(host.lower().removeprefix("www."))


def _page(url: str) -> tuple[str, str] | None:
    """A page's host without a leading `www.` and its path without a trailing slash."""
    host = _host(url)
    if host is None:
        return None
    return host.removeprefix("www."), urlparse(url).path.rstrip("/")


def own_site(conn: sqlite3.Connection, url: str) -> str | None:
    """The census domain this page belongs to, or None. A page anyone can publish on a census service's
    platform (a Google Doc, a file in a GitHub repository) is not that service's own, unless it is a page
    the census graded itself."""
    page = _page(url)
    if page is None:
        return None
    domain = site(url)
    urls = [r["url"] for r in conn.execute("SELECT DISTINCT url FROM census WHERE domain = ?", (domain,))]
    pages = [p for p in map(_page, urls) if p is not None]
    # Only a host its own documents were read on: aws.amazon.com is not Amazon's consumer terms.
    if not any(p[0] == page[0] for p in pages):
        return None
    if not discover.is_user_content(url) or page in pages:
        return domain
    return None


def save(conn: sqlite3.Connection, seed: Seed, role: str, url: str, sha: str, grades: list[FlagGrade],
         at: datetime | None = None) -> None:
    """Replace every row of one document, keyed by the domain of the seed's terms URL."""
    if role not in ROLE_DOMAIN:
        raise ValueError(f"the census grades only {sorted(ROLE_DOMAIN)}, not {role!r}")
    if not grades:
        raise ValueError("no grades to save: a document's stored grades are kept")
    domain, graded_at = site(seed.terms), (at or datetime.now(UTC)).isoformat()
    with db.transaction(conn):
        conn.execute("DELETE FROM census WHERE domain = ? AND role = ?", (domain, role))
        conn.executemany(
            "INSERT INTO census (domain, role, flag, name, url, p, clause, severity, has_opt_out, sha, graded_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [(domain, role, g.flag, seed.name, url, g.p, g.clause, g.severity, int(g.has_opt_out), sha, graded_at)
             for g in grades],
        )


def stored(conn: sqlite3.Connection, domain: str, role: str | None = None) -> list[CensusRow]:
    """A domain's rows, or one document's when a role is given."""
    if role is None:
        return db.rows(CensusRow, conn.execute("SELECT * FROM census WHERE domain = ?", (domain,)))
    return db.rows(CensusRow, conn.execute("SELECT * FROM census WHERE domain = ? AND role = ?", (domain, role)))


def graded_sha(conn: sqlite3.Connection, domain: str, role: str) -> str | None:
    row = conn.execute("SELECT sha FROM census WHERE domain = ? AND role = ? LIMIT 1", (domain, role)).fetchone()
    return row["sha"] if row else None


def graded_name(conn: sqlite3.Connection, domain: str) -> str | None:
    """The name the census graded a domain under (the newest grading's, should a seed be renamed)."""
    row = conn.execute("SELECT name FROM census WHERE domain = ? ORDER BY graded_at DESC, rowid DESC LIMIT 1",
                       (domain,)).fetchone()
    return row["name"] if row else None


def dropped(conn: sqlite3.Connection) -> set[str]:
    """The domains /census drop removed: every later run skips them until they are restored."""
    return set(json.loads(db.get_kv(conn, DROPPED_KEY) or "[]"))


def remember_drop(conn: sqlite3.Connection, domain: str) -> None:
    db.set_kv(conn, DROPPED_KEY, json.dumps(sorted(dropped(conn) | {domain})))


def forget_drop(conn: sqlite3.Connection, domain: str) -> bool:
    """Forget that a domain was dropped; False when it was not."""
    now = dropped(conn)
    if domain not in now:
        return False
    db.set_kv(conn, DROPPED_KEY, json.dumps(sorted(now - {domain})))
    return True


def drop(conn: sqlite3.Connection, domain: str) -> list[CensusRow]:
    """Delete a domain's rows and return them."""
    with db.transaction(conn):
        removed = db.rows(CensusRow, conn.execute("SELECT * FROM census WHERE domain = ?", (domain,)))
        conn.execute("DELETE FROM census WHERE domain = ?", (domain,))
    return removed


class Status(BaseModel):
    services: int
    documents: int
    graded_at: datetime | None


def status(conn: sqlite3.Connection) -> Status:
    row = conn.execute(
        "SELECT COUNT(DISTINCT domain) AS services, COUNT(DISTINCT domain || ' ' || role) AS documents,"
        " MAX(graded_at) AS graded_at FROM census"
    ).fetchone()
    newest = datetime.fromisoformat(row["graded_at"]) if row["graded_at"] else None
    return Status(services=row["services"], documents=row["documents"], graded_at=newest)


class Share(BaseModel):
    flag: str
    found: int
    of: int

    @property
    def pct(self) -> int:
        return round(100 * self.found / self.of)


def shares(conn: sqlite3.Connection) -> list[Share]:
    """How many graded documents have each flag, highest percentage first, then flag name."""
    found = [Share(flag=r["flag"], found=r["found"], of=r["of"]) for r in conn.execute(
        "SELECT flag, SUM(p >= ?) AS found, COUNT(*) AS of FROM census GROUP BY flag", (FOUND,))]
    return sorted(found, key=lambda s: (-s.pct, s.flag))


def ranked(conn: sqlite3.Connection, flag: str, n: int = 5) -> tuple[list[CensusRow], list[CensusRow]]:
    """The n most severe and the n least severe located, scored clauses of a flag. A flag found but not
    located (an unread page, an absence) is never ranked, so it is never called gentle."""
    query = ("SELECT * FROM census WHERE flag = ? AND p >= ? AND clause IS NOT NULL AND severity IS NOT NULL"
             " ORDER BY severity {}, name LIMIT ?")
    harshest = db.rows(CensusRow, conn.execute(query.format("DESC"), (flag, FOUND, n)))
    gentlest = db.rows(CensusRow, conn.execute(query.format("ASC"), (flag, FOUND, n)))
    return harshest, gentlest


def standing(conn: sqlite3.Connection, domain: str) -> list[CensusRow]:
    """A domain's found flags: terms before privacy, each in battery order."""
    found = db.rows(CensusRow, conn.execute("SELECT * FROM census WHERE domain = ? AND p >= ?", (domain, FOUND)))
    order = {(role, flag): i for i, (role, flag) in enumerate(
        (role, flag) for role, d in ROLE_DOMAIN.items() for flag in playbooks.battery(d))}
    return sorted(found, key=lambda r: order.get((r.role, r.flag), len(order)))


def standing_line(conn: sqlite3.Connection, domain: str) -> str | None:
    """One line on where a service stands: its found terms flags, or none, and when they were graded.
    None unless its terms were graded, so terms that were never read are never called clean."""
    row = conn.execute("SELECT MAX(graded_at) AS graded_at FROM census WHERE domain = ? AND role = 'terms'",
                       (domain,)).fetchone()
    if row["graded_at"] is None:
        return None
    flags = [FLAG_LABELS.get(r.flag, r.flag) for r in standing(conn, domain) if r.role == "terms"]
    said = " · ".join(f"🔴 {label}" for label in flags) if flags else "🟢 none of the red flags I check for"
    return f"{said} (census, {datetime.fromisoformat(row['graded_at']):%d %b})"


# --- What members see: /radar ----------------------------------------------------------------------

QUOTE_CHARS = 300  # a clause quoted on a service card
QUOTE_WORD_SLACK = 60  # a cut moves back to a space at most this far
MESSAGE_CHARS = MAX_LEN  # one message: Telegram.send splits anything longer
NOT_RUN = "The census hasn't been run yet."
NOT_ADVICE = "<i>Information, not legal advice.</i>"


def label(flag: str) -> str:
    """A flag's label with its first letter capitalised (the rest kept: "AI" stays "AI")."""
    text = FLAG_LABELS.get(flag, flag)
    return text[:1].upper() + text[1:]


def radar(conn: sqlite3.Connection) -> Outgoing:
    """What share of the census has each flag, with a button per flag for its ranking."""
    st = status(conn)
    if st.graded_at is None:
        return Outgoing(text=NOT_RUN)
    found = [s for s in shares(conn) if s.pct > 0]
    lines = [f"📡 <b>Fine Print census</b> · {st.services} services, graded {st.graded_at:%d %b %Y}",
             "What their terms and privacy policies say today:",
             *(f"• {esc(label(s.flag))}: {s.pct}%" for s in found),
             "Tap a flag for the harshest and gentlest. /radar spotify shows one service."]
    flat = [(label(s.flag), taps.build("rf", s.flag)) for s in found]
    return Outgoing(text="\n".join(lines), buttons=[flat[i:i + 2] for i in range(0, len(flat), 2)])


RANK_EACH_WAY = 5  # services named as the harshest, and as the gentlest, on a flag card


def _severity(score: float) -> tuple[str, float]:
    """The severity as shown: rounded to one decimal first, so its word agrees with the number."""
    shown = round(score, 1)
    return judge.severity_label(shown), shown


def _ranking(rows: list[CensusRow]) -> str:
    return ", ".join("{} ({} {:.1f})".format(esc(r.name), *_severity(r.severity)) for r in rows)


def flag_card(conn: sqlite3.Connection, flag: str) -> str:
    """How many services have a flag, and the harshest and gentlest located, scored clauses of it."""
    share = next((s for s in shares(conn) if s.flag == flag), Share(flag=flag, found=0, of=0))
    # Every located, scored clause, most severe first; the two ends are split so none is on both lists.
    ordered, _ = ranked(conn, flag, n=share.found)
    k = len(ordered)
    harsh, gentle = min(RANK_EACH_WAY, (k + 1) // 2), min(RANK_EACH_WAY, k // 2)
    harshest = ordered[:harsh]
    gentlest = sorted(ordered[k - gentle:], key=lambda r: (r.severity, r.name)) if gentle else []
    lines = [f"<b>{esc(label(flag))}</b> · {share.found} of {share.of} services"]
    if harshest:
        lines.append(f"Harshest: {_ranking(harshest)}")
    if gentlest:
        lines.append(f"Gentlest: {_ranking(gentlest)}")
    if not harshest:
        lines.append("No clause was located precisely enough to rank.")
    lines.append("<i>Ranked by how much the clause matters to the person agreeing, as Jev scored it. "
                 "Information, not legal advice.</i>")
    return "\n".join(lines)


def _quote(clause: str) -> str:
    """A clause on one line, cut to QUOTE_CHARS (at a nearby space when there is one), then escaped."""
    text = " ".join(clause.split())
    if len(text) > QUOTE_CHARS:
        cut = text[:QUOTE_CHARS - 1]
        space = cut.rfind(" ")
        text = (cut[:space] if space >= len(cut) - QUOTE_WORD_SLACK else cut).rstrip() + "…"
    return esc(text)


def _matching_domain(conn: sqlite3.Connection, query: str) -> str | None:
    """The census domain whose name equals the query ignoring case (the first by domain), or whose domain
    is the query's site."""
    query = query.strip()
    named = conn.execute("SELECT DISTINCT domain, name FROM census ORDER BY domain").fetchall()
    for row in named:
        if row["name"].casefold() == query.casefold():
            return row["domain"]
    domain = site(query) if query else ""
    return domain if any(row["domain"] == domain for row in named) else None


def service_card(conn: sqlite3.Connection, query: str) -> Outgoing | None:
    """One service's standing flags with the clauses behind them, or None when it is not in the census."""
    domain = _matching_domain(conn, query)
    if domain is None:
        return None
    rows = stored(conn, domain)
    name = max(rows, key=lambda r: r.graded_at).name  # the newest grading's name, should a seed be renamed
    graded = max(r.graded_at for r in rows)
    found = standing(conn, domain)
    head = [f"<b>{esc(name)}</b> · census of {graded:%d %b %Y}"]
    for r in found:
        scored = "{} ({:.1f}/3)".format(*_severity(r.severity)) if r.severity is not None else "not scored"
        head.append(f"🔴 {esc(label(r.flag))} — {scored}")
    # Every clean line is about a document that was read; one that was not is said to be unread.
    read, flagged = {r.role for r in rows}, {r.role for r in found}
    if "terms" not in read:
        head.append("⚪ I couldn't read its terms, so I say nothing about them.")
    elif "terms" not in flagged:
        head.append("🟢 Terms: none of the red flags I check for.")
    if "privacy" not in read:
        head.append("⚪ Privacy policy: not graded.")
    elif "privacy" not in flagged:
        head.append("🟢 Privacy policy: none of the red flags I check for.")
    quotes = [f"<b>{esc(label(r.flag))}</b>: “{_quote(r.clause)}”" for r in found if r.clause]

    def card(quoted: list[str]) -> str:
        block = (["<blockquote expandable><b>What the documents say</b>\n" + "\n".join(quoted) + "</blockquote>"]
                 if quoted else [])
        return "\n".join([*head, *block, NOT_ADVICE])

    while quotes and len(card(quotes)) > MESSAGE_CHARS:
        quotes.pop()
    buttons: Buttons = []
    try:
        buttons = [[(f"👀 Watch {name}", taps.build("w", domain))]]
    except ValueError:  # a domain the watch tap can't carry gets no button
        pass
    return Outgoing(text=card(quotes), buttons=buttons)


# --- Publishing to the clause memory ---------------------------------------------------------------

def vector_id(domain: str, role: str, flag: str) -> str:
    return f"census-{domain}-{role}-{flag}"


async def _upsert(gw: Gateway, name: str, domain: str, role: str, flag: str, clause: str | None,
                  severity: float | None, has_opt_out: bool, *, public: bool) -> bool:
    """One located, scored clause of a benchmarked category upserted. False when there was nothing to
    send, or when its embed or upsert failed (logged by exception type only)."""
    category = playbooks.FLAG_CATEGORY.get(flag)
    if category is None or clause is None or severity is None:
        return False
    try:
        await memory.remember(
            gw, vector_id(domain, role, flag), name, FLAG_LABELS.get(flag, flag), clause, category,
            domain=ROLE_DOMAIN[role], severity=severity, scale=benchmark.SCALE, has_opt_out=has_opt_out,
            site=domain, public=public,
        )
    except Exception as exc:  # noqa: BLE001 — skipped and not counted; the rest are still tried
        log.warning("census upsert of a %s clause failed: %s", flag, type(exc).__name__)
        return False
    return True


async def publish(gw: Gateway, name: str, domain: str, role: str, grades: list[FlagGrade]) -> int:
    """Upsert each located, scored clause so benchmarks have a cohort. Every clause is tried; returns how
    many were upserted."""
    return sum([await _upsert(gw, name, domain, role, g.flag, g.clause, g.severity, g.has_opt_out, public=True)
                for g in grades])


async def unpublish(gw: Gateway, rows: list[CensusRow]) -> int:
    """Upsert dropped rows' clauses again as not public, so benchmarks stop counting them. Every clause is
    tried; returns how many were withdrawn."""
    return sum([await _upsert(gw, r.name, r.domain, r.role, r.flag, r.clause, r.severity, r.has_opt_out,
                              public=False) for r in rows])


# --- Running the census ----------------------------------------------------------------------------

ROLE_WORDS = {"terms": ("terms", "agreement"), "privacy": ("privacy",)}


def _prose_chars(text: str) -> int:
    """How much of the text sits in lines of at least PROSE_LINE_CHARS characters."""
    return sum(len(line) for line in (raw.strip() for raw in text.splitlines()) if len(line) >= PROSE_LINE_CHARS)


def looks_like(role: str, text: str) -> bool:
    """Whether a page is plausibly the document: long enough, saying what it is at least three times, and
    with a body of prose. A cookie wall, a login page, an error page served as a success, a legal hub that
    only lists documents, or a script shell whose nav and footer say "Terms" fails this and is never graded."""
    lowered = text.lower()
    return (len(text) >= MIN_PAGE_CHARS and sum(lowered.count(w) for w in ROLE_WORDS[role]) >= 3
            and _prose_chars(text) >= MIN_PROSE_CHARS)


async def read_page(cl: Clients, url: str) -> str:
    """A census page as text. The census never uses the Scout."""
    return await agent.page_text(cl, url, may_scout=lambda: False)


class RunSummary(BaseModel):
    graded: int = 0
    unchanged: int = 0
    failed: list[str] = []
    published: int = 0
    skipped: int = 0  # dropped services not read, graded or published


async def _readable(cl: Clients, role: str, url: str) -> str | None:
    """The page's text when it can be read and looks like the document; otherwise None."""
    try:
        text = await read_page(cl, url)
    except Exception as exc:  # noqa: BLE001 — an unreadable page is a failed document, not a stopped run
        log.info("census read of a %s page failed: %s", role, type(exc).__name__)
        return None
    return text if looks_like(role, text) else None


async def _locate(cl: Clients, seed: Seed, role: str, url: str) -> tuple[str, str] | None:
    """The URL and text to grade: the seed's own page, or for the terms, the page a search of the seed's
    own domain finds instead. A page on any other site is never read, so it is never graded under the
    seed's name."""
    text = await _readable(cl, role, url)
    if text is not None:
        return url, text
    if role != "terms":
        return None
    domain = site(seed.terms)
    found = await discover.find_terms_url(domain, cl)
    if not found or found == url or site(found) != domain:
        return None
    text = await _readable(cl, role, found)
    return (found, text) if text is not None else None


def _located(rows: list[CensusRow]) -> list[CensusRow]:
    return [r for r in rows if r.clause is not None and r.severity is not None]


async def _document(conn: sqlite3.Connection, cl: Clients, seed: Seed, role: str, url: str,
                    summary: RunSummary) -> None:
    """Read, check, grade, store and publish one document. Its rows stay under the seed's own key even
    when its text came from another page of the seed's site.

    With Pinecone, a clause that is gone is withdrawn first; then the new grades are saved with an empty
    hash (PENDING_SHA), so every clause about to go public has a row to withdraw it by, while the
    document still counts as not graded; then they are published, and only when every one was is the
    real hash saved. Anything that falls short fails the document, and the next run grades it again.

    Without Pinecone, the hash is saved prefixed with UNPUBLISHED, so a later run with Pinecone grades
    the document again and publishes it. A run without Pinecone cannot withdraw a clause, so it leaves a
    document whose clauses are public (a plain, non-empty hash) exactly as it is, and counts it unchanged."""
    found = await _locate(cl, seed, role, url)
    if found is None:
        summary.failed.append(f"{seed.name} ({role})")
        return
    url, text = found
    domain, digest = site(seed.terms), sha(text)
    held = graded_sha(conn, domain, role)
    public = held is not None and held != PENDING_SHA and not held.startswith(UNPUBLISHED)
    if cl.pinecone is None:
        digest = UNPUBLISHED + digest
    if held == digest or (public and cl.pinecone is None):
        summary.unchanged += 1
        return
    grades = await grade(cl.ai, seed.name, role, text)
    published = 0
    if cl.pinecone is not None:
        now = {g.flag for g in grades if g.clause is not None and g.severity is not None}
        gone = [r for r in _located(stored(conn, domain, role)) if r.flag not in now]
        if gone and await unpublish(cl.pinecone, gone) < len(gone):
            log.warning("census could not withdraw every %s clause that is gone", role)
            summary.failed.append(f"{seed.name} ({role})")
            return
        save(conn, seed, role, url, PENDING_SHA, grades)
        publishable = sum(g.clause is not None and g.severity is not None and g.flag in playbooks.FLAG_CATEGORY
                          for g in grades)
        published = await publish(cl.pinecone, seed.name, domain, role, grades)
        if published < publishable:
            log.warning("census could not publish every %s clause", role)
            summary.failed.append(f"{seed.name} ({role})")
            return
    save(conn, seed, role, url, digest, grades)
    summary.graded += 1
    summary.published += published


async def run(conn: sqlite3.Connection, cl: Clients, seeds: Sequence[Seed], *,
              notify: Callable[[str], Awaitable[None]] | None = None) -> RunSummary:
    """Grade the first MAX_SERVICES seeds, CONCURRENCY services at a time: terms first, then privacy. A
    dropped seed is skipped: not read, graded, failed or published. A document that fails is listed and never stops the run; progress is reported every PROGRESS_EVERY."""
    listed, skip = tuple(seeds)[:MAX_SERVICES], dropped(conn)
    chosen = tuple(seed for seed in listed if site(seed.terms) not in skip)
    summary, gate, done = RunSummary(skipped=len(listed) - len(chosen)), asyncio.Semaphore(CONCURRENCY), 0

    async def one(seed: Seed) -> None:
        nonlocal done
        async with gate:
            for role, url in (("terms", seed.terms), ("privacy", seed.privacy)):
                if not url:
                    continue
                try:
                    await _document(conn, cl, seed, role, url, summary)
                except Exception as exc:  # noqa: BLE001 — one document never stops the run
                    log.warning("census of %s (%s) failed: %s", seed.name, role, type(exc).__name__)
                    summary.failed.append(f"{seed.name} ({role})")
        done += 1
        if notify is not None and done % PROGRESS_EVERY == 0:
            try:
                await notify(f"Census: {done} of {len(chosen)} services done…")
            except Exception as exc:  # noqa: BLE001 — a lost progress line never stops the run
                log.warning("census progress report failed: %s", type(exc).__name__)

    await asyncio.gather(*(one(seed) for seed in chosen))
    return summary
