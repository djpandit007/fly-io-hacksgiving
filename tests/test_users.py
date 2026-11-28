import pytest

from app import db, users
from app.config import settings


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "users.db")


def test_owner_claim_once(conn):
    owner = users.claim_owner(conn, 1, "owner-code", name="Dhananjay")
    assert owner and owner.is_owner and owner.chat_id == 1 and len(owner.calendar_token) == 24
    assert users.claim_owner(conn, 2, "owner-code") is None  # already owned
    assert users.owner(conn).chat_id == 1


def test_wrong_owner_code(conn):
    assert users.claim_owner(conn, 1, "nope") is None and users.owner(conn) is None


def test_configured_owner_takes_precedence(conn, monkeypatch):
    users.claim_owner(conn, 1, "owner-code")
    monkeypatch.setattr(users, "settings", settings.model_copy(update={"owner_chat_id": 9}))
    assert users.owner(conn).chat_id == 9
    assert users.by_chat(conn, 1).role == "member"


def test_join_wrong_code_and_unconfigured(conn, monkeypatch):
    assert users.join_member(conn, "wrong", chat_id=5) is None
    monkeypatch.setattr(users, "settings", settings.model_copy(update={"join_code": settings.join_code.__class__("")}))
    assert users.join_member(conn, "", chat_id=5) is None and users.join_member(conn, "anything", chat_id=5) is None


def test_join_is_idempotent_and_tokens_are_unique(conn):
    a = users.join_member(conn, "join-code", chat_id=5, name="A")
    again = users.join_member(conn, "join-code", chat_id=5)
    b = users.join_member(conn, "join-code", email="Judge@Example.com")
    assert a.id == again.id and a.calendar_token == again.calendar_token
    assert b.email == "judge@example.com" and b.chat_id is None and b.calendar_token != a.calendar_token
    assert users.by_calendar_token(conn, a.calendar_token).id == a.id


def test_removed_member_and_owner_cannot_be_removed(conn):
    owner = users.claim_owner(conn, 1, "owner-code")
    m = users.join_member(conn, "join-code", chat_id=5)
    assert users.remove(conn, m.id) and users.by_chat(conn, 5).status == "removed"
    assert users.active(users.by_chat(conn, 5)) is None
    assert users.by_calendar_token(conn, m.calendar_token) is None
    assert not users.remove(conn, owner.id)
    assert users.join_member(conn, "join-code", chat_id=5).status == "active"  # can rejoin


def test_legacy_data_is_adopted_by_owner(conn):
    conn.execute("INSERT INTO services (name, terms_url, added_at) VALUES ('Acme', 'https://acme.test', ?)", (db.now(),))
    conn.execute("INSERT INTO ledger (user_id, title, due_on, kind, created_at) VALUES (NULL, 'T', '2030-01-01', 'other', ?)", (db.now(),))
    db.set_kv(conn, "owner_chat", "77")
    owner = users.owner(conn)  # adopts the pre-v2 owner chat
    assert owner.chat_id == 77 and owner.is_owner
    assert conn.execute("SELECT user_id FROM subscriptions").fetchone()[0] == owner.id
    assert conn.execute("SELECT user_id FROM ledger").fetchone()[0] == owner.id
    assert db.get_kv(conn, "owner_chat") is None


def test_a_service_orphaned_later_is_not_adopted_by_the_owner(conn, monkeypatch):
    from app import agent

    monkeypatch.setattr(users, "settings", settings.model_copy(update={"owner_chat_id": 9}))
    early = agent.add_service(conn, "Early", "https://early.test/terms")
    owner = users.owner(conn)   # the owner row is created now: what came before is adopted once
    assert [s.id for s in agent.services_for(conn, owner.id)] == [early.id]
    member = users.join_member(conn, "join-code", chat_id=5)
    late = agent.add_service(conn, "Late", "https://late.test/terms")
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (member.id, late.id, db.now()))
    assert agent.unsubscribe(conn, member, late.id)
    assert users.claim_owner(conn, 6, "not-the-code") is None   # what /start x from anyone does
    assert users.owner(conn).id == owner.id
    assert [s.id for s in agent.services_for(conn, owner.id)] == [early.id]


def test_a_legacy_owner_record_is_still_adopted_when_the_owner_is_configured(conn, monkeypatch):
    from app import agent

    monkeypatch.setattr(users, "settings", settings.model_copy(update={"owner_chat_id": 9}))
    owner = users.owner(conn)
    old = agent.add_service(conn, "Old", "https://old.test/terms")
    db.set_kv(conn, "owner_chat", "9")   # a pre-v2 record still waiting to be adopted
    users.owner(conn)
    assert [s.id for s in agent.services_for(conn, owner.id)] == [old.id] and db.get_kv(conn, "owner_chat") is None


def test_legacy_calendar_token_maps_to_owner(conn, monkeypatch):
    owner = users.claim_owner(conn, 1, "owner-code")
    monkeypatch.setattr(users, "settings", settings.model_copy(update={"calendar_token": settings.calendar_token.__class__("legacy")}))
    assert users.by_calendar_token(conn, "legacy").id == owner.id
    assert users.by_calendar_token(conn, "unknown") is None


def test_a_full_bot_takes_no_new_members_but_keeps_the_old(conn, monkeypatch):
    monkeypatch.setattr(users, "MAX_MEMBERS", 2)
    first = users.join_member(conn, "join-code", chat_id=1, name="A")
    assert users.join_member(conn, "join-code", chat_id=2, name="B") and not users.has_room(conn)
    assert users.join_member(conn, "join-code", chat_id=3, name="C") is None
    assert users.join_member(conn, "join-code", chat_id=1, name="A").id == first.id
    assert users.start_email_only_join(conn, "join-code", "late@example.com") is None


def test_a_removed_member_rejoins_only_when_there_is_room(conn, monkeypatch):
    monkeypatch.setattr(users, "MAX_MEMBERS", 2)
    a = users.join_member(conn, "join-code", chat_id=1, name="A")
    assert users.join_member(conn, "join-code", chat_id=2, name="B")
    assert users.remove(conn, a.id)
    assert users.join_member(conn, "join-code", chat_id=3, name="C")  # C takes A's seat
    assert users.join_member(conn, "join-code", chat_id=1, name="A") is None
    assert users.by_id(conn, a.id).status == "removed" and len(users.members(conn)) == 2
    users.remove(conn, users.by_chat(conn, 3).id)  # a seat frees up: A may come back
    back = users.join_member(conn, "join-code", chat_id=1, name="A")
    assert back.id == a.id and back.status == "active"


def test_unconfirmed_email_joins_hold_no_seat(conn, monkeypatch):
    monkeypatch.setattr(users, "MAX_MEMBERS", 2)
    addresses = [f"p{i}@example.com" for i in range(5)]
    codes = {a: users.start_email_only_join(conn, "join-code", a) for a in addresses}
    assert all(codes.values()) and users.has_room(conn)
    assert users.join_member(conn, "join-code", chat_id=1, name="A")
    assert users.join_member(conn, "join-code", chat_id=2, name="B") and not users.has_room(conn)
    assert users.confirm_email_only(conn, "p0@example.com", codes["p0@example.com"]) == "full"
    pending = users.pending_by_address(conn, "p0@example.com")
    assert pending.status == "pending" and pending.email_code_attempts == 0 and len(users.members(conn)) == 2
    users.remove(conn, users.by_chat(conn, 2).id)  # a seat frees up: the same correct code still works
    assert users.confirm_email_only(conn, "p0@example.com", codes["p0@example.com"]) == "ok"
    assert users.by_email(conn, "p0@example.com").status == "active"


def test_unconfirmed_email_joins_are_bounded_per_day(conn, monkeypatch):
    from datetime import UTC, datetime, timedelta

    def ago(**delta):
        return (datetime.now(UTC) - timedelta(**delta)).isoformat(timespec="seconds")

    monkeypatch.setattr(users, "MAX_PENDING_JOINS_PER_DAY", 2)
    assert users.start_email_only_join(conn, "join-code", "old@example.com")
    conn.execute("UPDATE users SET joined_at = ? WHERE email_pending = 'old@example.com'", (ago(days=2),))
    assert users.start_email_only_join(conn, "join-code", "a@example.com")   # the old row no longer counts
    assert users.start_email_only_join(conn, "join-code", "b@example.com")
    assert users.start_email_only_join(conn, "join-code", "c@example.com") is None
    assert users.pending_by_address(conn, "c@example.com") is None
    conn.execute("UPDATE email_codes SET sent_at = ? WHERE address = 'a@example.com'", (ago(minutes=2),))
    assert users.start_email_only_join(conn, "join-code", "a@example.com")   # an existing pending row still gets a code
