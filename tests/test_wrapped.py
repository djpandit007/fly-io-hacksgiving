from datetime import UTC, datetime, timedelta

import pytest

from app import agent, db, ledger, users, wrapped


def utc_today():
    """The UTC day, the day every stored timestamp is in, whatever the machine's zone."""
    return datetime.now(UTC).date()


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "w.db")


async def seeded(conn):
    a = users.join_member(conn, "join-code", chat_id=1, name="A")
    b = users.join_member(conn, "join-code", chat_id=2, name="B")
    ids = {}
    for name, words, watcher in (("Acme", 20_000, a), ("Beta", 8_560, a), ("Gamma", 5_000, b)):
        svc = agent.add_service(conn, name, f"https://{name.lower()}.test/terms")
        await agent.record_version(conn, None, svc, "word " * words, datetime.now(UTC), "live")  # a first version: no judging
        conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (watcher.id, svc.id, db.now()))
        ids[name] = svc.id
    return a, b, ids


def add_change(conn, service_id, heading, category, severity, material=0.9, days_ago=10):
    snap = conn.execute("SELECT id FROM snapshots WHERE service_id = ?", (service_id,)).fetchone()["id"]
    at = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    conn.execute(
        "INSERT INTO changes (service_id, from_snap, to_snap, detected_at, effective_at, heading, kind, before_text,"
        " after_text, material, category, severity) VALUES (?, ?, ?, ?, ?, ?, 'modified', 'x', 'y', ?, ?, ?)",
        (service_id, snap, snap, at, at, heading, material, category, severity))


async def test_stats_count_only_the_members_own_year(conn):
    a, _b, ids = await seeded(conn)
    for heading, category, severity in (("Disputes", "arbitration", 2.8), ("Class actions", "arbitration", 2.0), ("Your data", "data", 2.4)):
        add_change(conn, ids["Acme"], heading, category, severity)
    add_change(conn, ids["Beta"], "Typos", "other", 0.2)                   # counted, but never a top category
    add_change(conn, ids["Beta"], "Old", "fees", 3.0, days_ago=400)        # more than a year ago
    add_change(conn, ids["Beta"], "Cosmetic", "fees", 3.0, material=0.2)   # not material
    add_change(conn, ids["Gamma"], "Theirs", "renewal", 3.0)               # B's service
    ledger.add(conn, a.id, "Opt out: Acme", utc_today() + timedelta(days=20), "opt_out")
    s = wrapped.stats(conn, a)
    assert (s.year, s.services, s.documents, s.words, s.hours) == (utc_today().year, 2, 2, 28_560, 2.0)
    assert (s.changes, s.top, s.deadlines) == (4, [("arbitration", 2), ("data", 1)], 1)
    assert (s.harshest, s.comparison) == ("Acme · Disputes", "")


async def test_stats_for_a_member_who_watches_nothing(conn):
    await seeded(conn)
    c = users.join_member(conn, "join-code", chat_id=3, name="C")
    assert wrapped.stats(conn, c) == wrapped.WrappedStats(year=utc_today().year)


async def test_stats_default_to_the_utc_day(conn, monkeypatch):
    a, _b, _ids = await seeded(conn)
    # 00:30 UTC on New Year's Day: still the old year in any zone west of UTC
    monkeypatch.setattr(wrapped, "_clock", lambda: datetime(2031, 1, 1, 0, 30, tzinfo=UTC))
    conn.execute(
        "INSERT INTO ledger (user_id, title, due_on, kind, created_at) VALUES (?, 'Opt out: Acme', '2031-02-01', 'opt_out', ?)",
        (a.id, "2031-01-01T00:10:00+00:00"))
    s = wrapped.stats(conn, a)
    assert (s.year, s.deadlines) == (2031, 1)
