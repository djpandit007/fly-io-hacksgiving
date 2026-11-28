"""The inspector: what a change alert's buttons show, built only from what is stored."""

import random
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import agent, db, inspector, users
from app.telegram import MAX_LEN

BEFORE = "Disputes are resolved in the courts of California."
AFTER = "Disputes are resolved by binding individual arbitration."


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "inspector.db")


def seed(conn, origin="live", url="https://acme.test/terms"):
    """An owner, member A watching Acme, member B who doesn't, and one judged change between two snapshots."""
    users.claim_owner(conn, 1, "owner-code")
    a = users.join_member(conn, "join-code", chat_id=2, name="A")
    b = users.join_member(conn, "join-code", chat_id=3, name="B")
    svc = agent.add_service(conn, "Acme", url)
    # add_service keeps only https, host and path; store the address exactly as given.
    conn.execute("UPDATE services SET terms_url = ? WHERE id = ?", (url, svc.id))
    conn.execute("UPDATE service_documents SET url = ? WHERE service_id = ?", (url, svc.id))
    svc = db.one(db.Service, conn.execute("SELECT * FROM services WHERE id = ?", (svc.id,)))
    [doc] = agent.documents_for(conn, svc)
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (a.id, svc.id, db.now()))
    snaps = []
    for taken_at, text in (("2026-10-12T09:00:00+00:00", BEFORE), ("2026-11-28T08:14:00+00:00", AFTER)):
        snaps.append(conn.execute(
            "INSERT INTO snapshots (service_id, taken_at, origin, sha, text, document_id) VALUES (?, ?, ?, ?, ?, ?)",
            (svc.id, taken_at, origin, taken_at, f"## 3. Arbitration\n{text}", doc.id),
        ).lastrowid)
    change_id = conn.execute(
        """INSERT INTO changes (service_id, from_snap, to_snap, detected_at, effective_at, heading, kind, before_text,
                                after_text, material, category, opt_out, severity, favours, document_id)
           VALUES (?, ?, ?, ?, ?, '3. Arbitration', 'modified', ?, ?, 0.91, 'arbitration', 0.88, 2.6, 'company', ?)""",
        (svc.id, snaps[0], snaps[1], db.now(), "2026-11-28T08:14:00+00:00", BEFORE, AFTER, doc.id),
    ).lastrowid
    change = db.one(db.Change, conn.execute("SELECT * FROM changes WHERE id = ?", (change_id,)))
    return a, b, svc, change


def test_only_a_watcher_can_open_a_change(conn):
    a, b, svc, change = seed(conn)
    assert inspector.watched_change(conn, a, change.id)[1].id == svc.id
    assert inspector.watched_change(conn, b, change.id) is None
    assert inspector.watched_change(conn, a, 999) is None


def test_how_checked_for_a_change_from_the_wayback_machine(conn):
    _a, _b, svc, change = seed(conn, origin="wayback")
    assert inspector.how_checked(conn, change, svc).splitlines() == [
        "<b>🔬 How I checked this</b>",
        'From the Wayback Machine: <a href="https://web.archive.org/web/20261128081400/https://acme.test/terms">the capture of 28 Nov 2026</a>.',
        "Compared with the version of 12 Oct 2026.",
        "Jev's answers (TypeSafe's decision model):",
        "• Would you want to know? yes, 91% sure",
        "• About: arbitration",
        "• Favours: the company",
        "• How much it matters: Major (2.6 of 3)",
        "• A way to opt out? yes, 88% sure",
        "I alert when Jev is at least 70% sure a change matters.",
    ]


def test_how_checked_names_the_live_page_and_the_open_terms_archive(conn):
    _a, _b, svc, change = seed(conn)
    assert inspector.how_checked(conn, change, svc).splitlines()[1] == "Read from the live page on 28 Nov 2026 at 08:14 UTC."
    conn.execute("UPDATE snapshots SET origin = 'ota' WHERE id = ?", (change.to_snap,))
    assert inspector.how_checked(conn, change, svc).splitlines()[1] == "From the Open Terms Archive: the version of 28 Nov 2026."


def test_how_checked_escapes_the_archived_address(conn):
    _a, _b, svc, change = seed(conn, origin="wayback", url='https://acme.test/terms?a=1&b="x"')
    line = inspector.how_checked(conn, change, svc).splitlines()[1]
    assert 'href="https://web.archive.org/web/20261128081400/https://acme.test/terms?a=1&amp;b=&quot;x&quot;"' in line


def test_how_checked_leaves_out_what_does_not_apply(conn):
    _a, _b, svc, change = seed(conn)
    conn.execute("UPDATE changes SET from_snap = NULL, partial = 1 WHERE id = ?", (change.id,))
    [first] = db.rows(db.Change, conn.execute("SELECT * FROM changes"))
    lines = inspector.how_checked(conn, first, svc).splitlines()
    assert not any(line.startswith("Compared with") for line in lines) and "• Large change: only part of it was judged." in lines
    conn.execute("UPDATE changes SET material = NULL, category = NULL WHERE id = ?", (change.id,))
    [unjudged] = db.rows(db.Change, conn.execute("SELECT * FROM changes"))
    assert inspector.how_checked(conn, unjudged, svc).splitlines()[-1] == "This change was not judged: Jev gave no answer for it."


def test_diff_message_escapes_the_heading(conn):
    _a, _b, svc, change = seed(conn)
    conn.execute("UPDATE changes SET heading = 'Fees & <Charges>' WHERE id = ?", (change.id,))
    [fresh] = db.rows(db.Change, conn.execute("SELECT * FROM changes"))
    out = inspector.diff_message(conn, fresh, svc)
    assert out.startswith("<b>What changed in Acme · Fees &amp; &lt;Charges&gt;</b>\n<blockquote expandable>")
    assert out.endswith("<i><s>Struck through</s> was removed; <b>bold</b> was added.</i>")


def test_diff_message_of_a_huge_change_fits_one_message(conn):
    _a, _b, svc, change = seed(conn)
    conn.execute("UPDATE changes SET heading = ?, after_text = ? WHERE id = ?", ("<&>" * 2000, "a<b " * 20_000, change.id))
    [huge] = db.rows(db.Change, conn.execute("SELECT * FROM changes"))
    out = inspector.diff_message(conn, huge, svc)
    assert len(out) <= MAX_LEN and out.count("<b>") == out.count("</b>") and out.count("<s>") == out.count("</s>")


def test_diff_message_with_a_long_escaped_name_and_heading_fits_one_message(conn):
    _a, _b, svc, change = seed(conn)
    rng = random.Random(7)
    words = ["<", "&&", "a", "bb", "ccc", "dddd"]
    for _ in range(80):
        name = ("&<" * 100)[:rng.randint(1, 200)]
        before = " ".join(rng.choice(words) for _ in range(rng.randint(400, 900)))
        after = " ".join(rng.choice(words) for _ in range(rng.randint(400, 900)))
        long = svc.model_copy(update={"name": name})
        cut = change.model_copy(update={"heading": "<&" * 100, "before_text": before, "after_text": after})
        out = inspector.diff_message(conn, cut, long)
        assert len(out) <= MAX_LEN and out.endswith(inspector.DIFF_LEGEND), len(out)
        assert out.count("<b>") == out.count("</b>") and out.count("<s>") == out.count("</s>")


def test_how_checked_shows_only_answers_that_were_stored(conn):
    _a, _b, svc, change = seed(conn)
    conn.execute("UPDATE changes SET favours = NULL, opt_out = NULL WHERE id = ?", (change.id,))
    [judged] = db.rows(db.Change, conn.execute("SELECT * FROM changes"))
    assert inspector.how_checked(conn, judged, svc).splitlines()[3:] == [
        "Jev's answers (TypeSafe's decision model):",
        "• Would you want to know? yes, 91% sure",
        "• About: arbitration",
        "• How much it matters: Major (2.6 of 3)",
        "I alert when Jev is at least 70% sure a change matters.",
    ]


def test_change_list_shows_the_newest_ten_to_a_watcher_only(conn):
    a, b, svc, change = seed(conn)
    now = datetime.now(UTC)
    conn.execute("UPDATE changes SET effective_at = ? WHERE id = ?", ((now - timedelta(days=1)).isoformat(), change.id))
    for n in range(11):
        conn.execute(
            "INSERT INTO changes (service_id, from_snap, to_snap, detected_at, effective_at, heading, kind, before_text,"
            " after_text, material) VALUES (?, ?, ?, ?, ?, ?, 'modified', 'x', 'y', 0.9)",
            (svc.id, change.from_snap, change.to_snap, db.now(), (now - timedelta(days=30 + n)).isoformat(),
             f"Section {n} with a very long heading indeed"))
    out = inspector.change_list(conn, a, svc.id)
    assert out.text == "<b>Acme</b>: 12 material changes in the past year. Tap one to open it."
    assert len(out.buttons) == 10 and out.buttons[0][0][0] == f"{now - timedelta(days=1):%d %b} · 3. Arbitration"
    assert all(len(row[0][0]) <= 40 and row[0][1].startswith("v1:co:") for row in out.buttons)
    assert inspector.change_list(conn, b, svc.id) is None


async def test_full_card_carries_the_inspector_and_opt_out_buttons(conn):
    a, b, _svc, change = seed(conn)
    cl = SimpleNamespace(pinecone=None, ai=None, swarm=None)
    card = await inspector.full_card(conn, cl, a, change.id)
    labels = [label for row in card.buttons for label, _ in row]
    assert labels == ["🔍 What changed", "🔬 How I checked", "✉️ Review & Draft Opt-Out", "🗑 Unwatch Acme"]
    assert await inspector.full_card(conn, cl, b, change.id) is None
