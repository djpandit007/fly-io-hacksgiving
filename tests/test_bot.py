"""Telegram conversation: claiming, joining, strangers, owner-only commands and member isolation."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
import respx

from app import agent, bot, card, census, db, inspector, ledger, quota, users
from app.config import Settings
from app.outgoing import Outgoing
from app.telegram import Incoming
from tests.test_inspector import seed


class FakeTelegram:
    """Records what the bot sends and every other Bot API call it makes."""

    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self.messages: list[dict] = []   # every sent message with its buttons, reply_to and markup
        self.calls: list[tuple] = []     # (method, *args) for everything that isn't sendMessage
        self.documents: list[dict] = []  # every sent document: chat, filename, content, caption, mime
        self.photos: list[dict] = []     # every sent photo: chat, filename, content, caption
        self.order: list[tuple[str, int]] = []  # ("message" | "document" | "photo", chat) in the order sent
        self.configured = True
        self._next_id = 100

    async def send(self, chat, text, *, buttons=None, reply_to=None, markup=None):
        self._next_id += 1
        self.sent.append((chat, text))
        self.order.append(("message", chat))
        self.messages.append({"chat": chat, "text": text, "buttons": buttons, "reply_to": reply_to,
                              "markup": markup, "id": self._next_id})
        return [self._next_id]

    async def send_document(self, chat, filename, content, *, caption="", mime="application/octet-stream"):
        self._next_id += 1
        self.documents.append({"chat": chat, "filename": filename, "content": content, "caption": caption,
                               "mime": mime})
        self.order.append(("document", chat))
        return self._next_id

    async def send_photo(self, chat, filename, content, *, caption=""):
        self._next_id += 1
        self.photos.append({"chat": chat, "filename": filename, "content": content, "caption": caption})
        self.order.append(("photo", chat))
        return self._next_id

    async def answer_callback(self, callback_id, text="", alert=False):
        self.calls.append(("answer", callback_id, text, alert))

    async def edit_buttons(self, chat, message_id, buttons):
        self.calls.append(("edit", chat, message_id, buttons))

    async def react(self, chat, message_id, emoji):
        self.calls.append(("react", chat, message_id, emoji))

    async def draft(self, chat, draft_id, text=""):
        self.calls.append(("draft", chat, text))

    async def typing(self, chat):
        self.calls.append(("typing", chat))

    async def set_commands(self, commands, scope):
        self.calls.append(("commands", commands, scope))

    async def set_description(self, description, short):
        self.calls.append(("description", description, short))

    def to(self, chat):
        return [t for c, t in self.sent if c == chat]

    def last(self, chat) -> dict:
        return [m for m in self.messages if m["chat"] == chat][-1]

    def called(self, method) -> list[tuple]:
        return [c for c in self.calls if c[0] == method]


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "bot.db")


@pytest.fixture
def tg():
    return FakeTelegram()


@pytest.fixture(autouse=True)
def _fresh_showcase_caches():
    """The showcase's per-change caches live for the process; change ids repeat across test databases."""
    bot.SHOWCASE_VECTORS.clear()
    bot.SHOWCASE_BENCHMARKS.clear()
    yield
    bot.SHOWCASE_VECTORS.clear()
    bot.SHOWCASE_BENCHMARKS.clear()


async def say(conn, tg, chat, text, name="Someone", **fields):
    await bot.handle(conn, None, tg, Incoming(chat_id=chat, name=name, text=text, **fields))


def watch(conn, user, name="Acme", url="https://acme.test/terms"):
    """Subscribe a member to a service (created if new) and return the service."""
    svc = agent.add_service(conn, name, url)
    conn.execute("INSERT OR IGNORE INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)",
                 (user.id, svc.id, db.now()))
    return svc


async def test_the_shared_fakes_record_files_and_watches(conn, tg):
    member = users.join_member(conn, "join-code", chat_id=5, name="M")
    svc = watch(conn, member)
    assert watch(conn, member).id == svc.id  # watching twice changes nothing
    assert [s.name for s in agent.services_for(conn, member.id)] == ["Acme"]
    assert await tg.send_document(5, "a.png", b"x", caption="c", mime="image/png")
    assert await tg.send_photo(5, "b.png", b"y", caption="d")
    assert tg.documents == [{"chat": 5, "filename": "a.png", "content": b"x", "caption": "c", "mime": "image/png"}]
    assert tg.photos == [{"chat": 5, "filename": "b.png", "content": b"y", "caption": "d"}]


async def test_owner_claims_then_members_join(conn, tg):
    await say(conn, tg, 1, "/start owner-code", name="Dhananjay")
    assert users.owner(conn).chat_id == 1 and "owner" in tg.to(1)[0]
    await say(conn, tg, 2, "/start join-code", name="Judge")
    assert users.by_chat(conn, 2).role == "member"
    assert any("Welcome to <b>Fine Print</b>, Judge" in t for t in tg.to(2))
    assert any("not legal advice" in t for t in tg.to(2))


def test_welcome_says_questions_go_to_ai_providers():
    assert "questions you send are read by AI providers" in " ".join(bot.WELCOME.split())


def test_pointer_mentions_ask():
    assert "/ask" in bot.POINTER


async def test_stranger_start_is_explained_and_other_messages_ignored(conn, tg):
    await say(conn, tg, 9, "/start")
    await say(conn, tg, 9, "/start wrong-code")
    assert all("private Fine Print bot" in t for t in tg.to(9)) and len(tg.to(9)) == 2
    await say(conn, tg, 9, "https://example.com/terms")
    await say(conn, tg, 9, "/list")
    assert len(tg.to(9)) == 2  # no replies, no work
    assert users.by_chat(conn, 9) is None


async def test_owner_claim_code_cannot_take_an_owned_bot(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start owner-code")
    assert users.owner(conn).chat_id == 1 and users.by_chat(conn, 2) is None


async def test_member_cannot_use_owner_commands(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/members")
    await say(conn, tg, 2, f"/remove {users.owner(conn).id}")
    assert tg.to(2)[-2:] == ["That command is owner-only.", "That command is owner-only."]
    assert users.owner(conn).status == "active"


async def test_owner_lists_and_removes_members(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code", name="Colleague")
    member = users.by_chat(conn, 2)
    await say(conn, tg, 1, "/members")
    assert "Colleague" in tg.to(1)[-1] and f"<code>{member.id}</code>" in tg.to(1)[-1]
    await say(conn, tg, 1, f"/remove {member.id}")
    assert tg.to(1)[-1] == f"Removed member {member.id}."
    before = len(tg.to(2))
    await say(conn, tg, 2, "/list")
    assert len(tg.to(2)) == before  # removed: not served


async def test_members_see_only_their_own_list_and_deadlines(conn, tg):
    from datetime import date, timedelta

    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 3, "/start join-code")
    a, b = users.by_chat(conn, 2), users.by_chat(conn, 3)
    x = agent.add_service(conn, "Xsvc", "https://x.test/terms")
    y = agent.add_service(conn, "Ysvc", "https://y.test/terms")
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (a.id, x.id, db.now()))
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (b.id, y.id, db.now()))
    ledger.add(conn, a.id, "A's deadline", date.today() + timedelta(days=5), "notice")

    await say(conn, tg, 2, "/list")
    await say(conn, tg, 3, "/list")
    assert "Xsvc" in tg.to(2)[-1] and "Ysvc" not in tg.to(2)[-1]
    assert "Ysvc" in tg.to(3)[-1] and "Xsvc" not in tg.to(3)[-1]

    await say(conn, tg, 3, "/deadlines")
    assert "A's deadline" not in tg.to(3)[-1]
    await say(conn, tg, 2, "/deadlines")
    assert "A's deadline" in tg.to(2)[-1]


async def test_deadlines_show_the_members_own_calendar_link(conn, tg, monkeypatch):
    monkeypatch.setattr(bot, "settings", bot.settings.model_copy(update={"public_url": "https://fp.test"}))
    await say(conn, tg, 2, "/start join-code")
    member = users.by_chat(conn, 2)
    await say(conn, tg, 2, "/deadlines")
    assert f"https://fp.test/calendar.ics?token={member.calendar_token}" in tg.to(2)[-1]


async def test_joining_twice_keeps_data(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    first = users.by_chat(conn, 2)
    await say(conn, tg, 2, "/start join-code")
    assert users.by_chat(conn, 2).calendar_token == first.calendar_token


async def test_owner_help_lists_owner_commands_member_help_does_not(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 1, "/help")
    await say(conn, tg, 2, "/help")
    assert "/members" in tg.to(1)[-1] and "/members" not in tg.to(2)[-1]


def test_sender_name_is_parsed():
    from app.telegram import parse_update

    msg = parse_update({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 5},
                        "from": {"id": 5, "first_name": "Ada", "last_name": "L", "username": "ada"}, "text": "hi"}})
    assert msg.name == "Ada L (@ada)"


async def test_watch_sends_one_reply(conn, tg, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    await say(conn, tg, 2, "/start join-code")
    svc = agent.add_service(conn, "Svc", "https://svc.test/terms")
    reports = [agent.ChangeReport(change_id=i, service="Svc", heading=f"Heading {i}", kind="modified",
                                  effective_at=datetime(2026, 3, i, tzinfo=UTC), verdict=None,
                                  summary="s", redline="r") for i in (1, 2, 3)]

    async def fake_subscribe(conn_, cl, user, name, url, on_stage=None):
        return svc, reports

    monkeypatch.setattr(agent, "subscribe", fake_subscribe)
    before = len(tg.to(2))
    await bot.handle(conn, SimpleNamespace(ai=None), tg, Incoming(chat_id=2, name="A", text="/watch https://svc.test/terms"))
    sent = tg.to(2)[before:]
    assert len(sent) == 1 and sent[0].startswith("Watching")
    assert all(f"Heading {i}" in sent[0] for i in (1, 2, 3))


async def test_watch_with_no_changes_says_so(conn, tg, monkeypatch):
    from types import SimpleNamespace

    await say(conn, tg, 2, "/start join-code")
    svc = agent.add_service(conn, "Svc", "https://svc.test/terms")

    async def fake_subscribe(conn_, cl, user, name, url, on_stage=None):
        return svc, []

    monkeypatch.setattr(agent, "subscribe", fake_subscribe)
    await bot.handle(conn, SimpleNamespace(ai=None), tg, Incoming(chat_id=2, name="A", text="/watch https://svc.test/terms"))
    assert "No material changes" in tg.to(2)[-1]


CHAT = "https://opencode.test/inference/openai/v1/chat/completions"


@respx.mock
async def test_watch_reply_leads_with_the_overview(conn, tg, monkeypatch):
    from datetime import UTC, datetime

    respx.post(CHAT).mock(return_value=httpx.Response(200, json={
        "choices": [{"message": {"content": "The big one: arbitration."}, "finish_reason": "stop"}]}))
    await say(conn, tg, 2, "/start join-code")
    svc = agent.add_service(conn, "Svc", "https://svc.test/terms")
    reports = [agent.ChangeReport(change_id=i, service="Svc", heading=f"Heading {i}", kind="modified",
                                  effective_at=datetime(2026, 3, i, tzinfo=UTC), verdict=None,
                                  summary="s", redline="r") for i in (1, 2)]

    async def fake_subscribe(conn_, cl, user, name, url, on_stage=None):
        return svc, reports

    monkeypatch.setattr(agent, "subscribe", fake_subscribe)
    cl = agent.Clients()
    await bot.handle(conn, cl, tg, Incoming(chat_id=2, name="A", text="/watch https://svc.test/terms"))
    await cl.aclose()
    reply = tg.to(2)[-1]
    assert reply.index("The big one: arbitration.") < reply.index("Heading 1")


@respx.mock
async def test_watch_with_no_changes_makes_no_overview_call(conn, tg, monkeypatch):
    route = respx.post(CHAT).mock(return_value=httpx.Response(200, json={"choices": []}))
    await say(conn, tg, 2, "/start join-code")
    svc = agent.add_service(conn, "Svc", "https://svc.test/terms")

    async def fake_subscribe(conn_, cl, user, name, url, on_stage=None):
        return svc, []

    monkeypatch.setattr(agent, "subscribe", fake_subscribe)
    cl = agent.Clients()
    await bot.handle(conn, cl, tg, Incoming(chat_id=2, name="A", text="/watch https://svc.test/terms"))
    await cl.aclose()
    assert not route.called
    assert "No material changes" in tg.to(2)[-1]


async def test_watch_says_what_a_census_service_says_today(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    seed = census.Seed("Acme", "https://acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)])

    async def subscribe(conn_, cl_, user, name, url, **kw):
        return watch(conn, user, name, url), []

    monkeypatch.setattr(agent, "subscribe", subscribe)
    await say(conn, tg, 1, "/watch https://acme.test/terms")
    first = next(t for t in tg.to(1) if t.startswith("<b>Acme</b>'s own terms today:"))
    assert "🔴 binding arbitration (census, " in first and first.endswith("Now reading a year of its past versions…")


async def test_watch_never_lends_a_platforms_grades_to_a_page_hosted_on_it(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    seed = census.Seed("Google", "https://policies.google.com/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)])
    seen = []

    async def subscribe(conn_, cl_, user, name, url, **kw):
        seen.append(url)
        return watch(conn, user, name, url), []

    monkeypatch.setattr(agent, "subscribe", subscribe)
    await say(conn, tg, 1, "/watch https://docs.google.com/document/d/abc/edit")
    assert seen and not any(" today: " in t for t in tg.to(1))   # watched, but never with Google's grades


def _census_watch(conn, monkeypatch, seen):
    async def subscribe(conn_, cl_, user, name, url, **kw):
        seen.append((name, url))
        return watch(conn, user, name, url), []

    monkeypatch.setattr(agent, "subscribe", subscribe)


async def test_watch_never_lends_a_services_grades_to_another_host_of_its_domain(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    seed = census.Seed("Amazon", "https://www.amazon.com/gp/help/customer/display.html?nodeId=1")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)])
    seen = []
    _census_watch(conn, monkeypatch, seen)
    await say(conn, tg, 1, "/watch https://aws.amazon.com/agreement/")
    assert seen and not any(" today: " in t for t in tg.to(1))   # AWS's agreement is not Amazon's consumer terms


async def test_watch_names_the_census_service_for_another_page_on_its_host(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    seed = census.Seed("Valve <Steam> & Co", "https://store.steampowered.com/subscriber_agreement/")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)])
    seen = []
    _census_watch(conn, monkeypatch, seen)
    await say(conn, tg, 1, "/watch https://store.steampowered.com/eula/1234_eula_0")
    [line] = [t for t in tg.to(1) if " today: " in t]
    assert line.startswith("<b>Valve &lt;Steam&gt; &amp; Co</b>'s own terms today: 🔴 binding arbitration (census, ")
    assert line.endswith("\nNow reading a year of its past versions…")
    assert seen[0][0] != "Valve <Steam> & Co"   # the watched page keeps its own name


async def test_watch_sends_the_census_line_before_subscribing_and_goes_on_when_it_fails(conn, tg, monkeypatch, caplog):
    await say(conn, tg, 1, "/start owner-code")
    seed = census.Seed("Acme", "https://acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)])
    lines_before = []

    async def subscribe(conn_, cl_, user, name, url, **kw):
        lines_before.append(sum(" today: " in t for t in tg.to(1)))
        return watch(conn, user, name, url), []

    monkeypatch.setattr(agent, "subscribe", subscribe)
    await say(conn, tg, 1, "/watch https://acme.test/terms")
    assert lines_before == [1]
    send = tg.send

    async def failing(chat, text, **kw):
        if " today: " in text:
            raise RuntimeError("secret line")
        return await send(chat, text, **kw)

    monkeypatch.setattr(tg, "send", failing)
    await say(conn, tg, 1, "/watch https://acme.test/privacy")
    assert lines_before == [1, 1] and tg.to(1)[-1].startswith("Watching <b>Acme")
    assert "RuntimeError" in caplog.text and "secret line" not in caplog.text


# --- Progress while working --------------------------------------------------------------------------

async def test_link_check_shows_progress_and_replies_to_the_link(conn, tg, monkeypatch):
    async def fake_check(cl, url, on_stage=None, **kw):
        on_stage("Fetching the page…")
        return "<b>Card</b>"

    monkeypatch.setattr(agent, "check_url", fake_check)
    await say(conn, tg, 2, "/start join-code")
    before = len(tg.to(2))
    await say(conn, tg, 2, "https://acme.test/terms", message_id=55)
    assert tg.to(2)[before:] == ["<b>Card</b>"]  # no "Checking…" placeholder
    assert tg.last(2)["reply_to"] == 55
    assert [c[3] for c in tg.called("react")] == ["👀", "👌"]
    assert any(c[2] == "Fetching the page…" for c in tg.called("draft"))


async def test_failed_check_reacts_sad_and_still_explains(conn, tg, monkeypatch):
    async def broken(cl, url, on_stage=None, **kw):
        raise RuntimeError("page gone")

    monkeypatch.setattr(agent, "check_url", broken)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "https://acme.test/terms", message_id=56)
    assert [c[3] for c in tg.called("react")] == ["👀", "😢"]
    assert tg.to(2)[-1].startswith("Something went wrong")


async def test_file_check_shows_progress_without_placeholder(conn, tg, monkeypatch):
    async def fake_intake(conn_, cl, user, filename, content, on_stage=None):
        return "<b>Lease card</b>"

    async def download(file_id):
        return "lease.pdf", b"%PDF"

    monkeypatch.setattr(agent, "intake_file", fake_intake)
    tg.download = download
    await say(conn, tg, 2, "/start join-code")
    before = len(tg.to(2))
    await say(conn, tg, 2, "", file_id="f1", file_name="lease.pdf", message_id=57)
    assert tg.to(2)[before:] == ["<b>Lease card</b>"] and tg.last(2)["reply_to"] == 57
    assert [c[3] for c in tg.called("react")] == ["👀", "👌"]


# --- Button taps ----------------------------------------------------------------------------------

async def tap(conn, tg, chat, data, message_id=900, cl=None, buttons=None):
    await bot.handle(conn, cl, tg, Incoming(kind="tap", chat_id=chat, data=data, callback_id=f"cb-{len(tg.calls)}",
                                            message_id=message_id, buttons=buttons or []))


def answers(tg):
    return [c[2] for c in tg.called("answer")]


async def test_a_watcher_opens_the_diff_and_a_stranger_gets_nothing(conn, tg):
    a, b, _svc, change = seed(conn)
    await tap(conn, tg, a.chat_id, f"v1:cd:{change.id}")
    assert tg.to(a.chat_id)[-1].startswith("<b>What changed in Acme")
    await tap(conn, tg, a.chat_id, f"v1:ch:{change.id}")
    assert tg.to(a.chat_id)[-1].startswith("<b>🔬 How I checked this</b>")
    before = len(tg.sent)
    await tap(conn, tg, b.chat_id, f"v1:cd:{change.id}")
    await tap(conn, tg, b.chat_id, f"v1:ch:{change.id}")
    assert len(tg.sent) == before and [c[2] for c in tg.called("answer")][-2:] == [bot.STALE_TAP] * 2


async def test_a_watcher_opens_a_past_change_and_its_list_and_a_stranger_gets_nothing(conn, tg):
    from types import SimpleNamespace

    a, b, svc, change = seed(conn)
    cl = SimpleNamespace(pinecone=None, ai=None, swarm=None)
    await tap(conn, tg, a.chat_id, f"v1:co:{change.id}", cl=cl)
    assert tg.to(a.chat_id)[-1].startswith("<b>Acme</b> changed") and answers(tg)[-1] == "Opening…"
    day = datetime.now(UTC) - timedelta(days=2)  # inside the list's 365-day window
    conn.execute("UPDATE changes SET effective_at = ? WHERE id = ?", (day.isoformat(), change.id))
    await tap(conn, tg, a.chat_id, f"v1:cl:{svc.id}")
    listing = tg.last(a.chat_id)
    assert listing["text"] == "<b>Acme</b>: 1 material change in the past year. Tap one to open it."
    assert listing["buttons"][0][0] == (f"{day:%d %b} · 3. Arbitration", f"v1:co:{change.id}")
    before = len(tg.sent)
    await tap(conn, tg, b.chat_id, f"v1:co:{change.id}", cl=cl)
    await tap(conn, tg, b.chat_id, f"v1:cl:{svc.id}")
    assert len(tg.sent) == before and answers(tg)[-2:] == [bot.STALE_TAP] * 2


async def test_a_failed_open_after_opening_tells_the_member_in_the_chat(conn, tg, monkeypatch):
    async def broken(conn_, cl, user, change_id):
        raise RuntimeError("secret provider detail")

    monkeypatch.setattr(inspector, "full_card", broken)
    a, _b, _svc, change = seed(conn)
    await tap(conn, tg, a.chat_id, f"v1:co:{change.id}")
    assert answers(tg) == ["Opening…"]
    assert tg.to(a.chat_id) == ["Something went wrong. Please try again."]


async def test_a_quick_tap_failing_before_it_answers_gets_only_the_callback_answer(conn, tg, monkeypatch):
    def broken(conn_, user, change_id):
        raise RuntimeError("db gone")

    monkeypatch.setattr(inspector, "watched_change", broken)
    a, _b, _svc, change = seed(conn)
    await tap(conn, tg, a.chat_id, f"v1:cd:{change.id}")
    assert answers(tg) == ["Something went wrong. Please try again."] and tg.to(a.chat_id) == []


async def test_a_failed_slow_tap_arriving_answered_keeps_its_chat_message(conn, tg, monkeypatch):
    async def broken(conn_, cl, tg_, user, arg, reply_to):
        raise RuntimeError("discovery down")

    monkeypatch.setattr(bot, "_watch", broken)
    await say(conn, tg, 2, "/start join-code")
    before = len(tg.to(2))
    # main.py answers a slow tap ("On it…") and queues it without its callback id.
    await bot.handle(conn, None, tg, Incoming(kind="tap", chat_id=2, data="v1:w:notion", callback_id=None))
    assert tg.to(2)[before:] == ["Something went wrong: discovery down"] and answers(tg) == []


def fake_benchmark_providers(monkeypatch, peers: bool) -> list[str]:
    """Fake embed, clause severity and peer query, recording each call; `peers` says whether the
    query finds enough public services for a comparison. No real provider is reached."""
    from app import benchmark, judge, memory

    calls: list[str] = []

    async def embed(gw, text, kind, **kw):
        calls.append("embed")
        return [0.1, 0.2]

    async def clause_severity(ai, texts):
        calls.append("severity")
        return [2.0]

    async def benchmark_clause(gw, text, category, severity, **kw):
        calls.append("benchmark")
        if peers:
            return benchmark.Benchmark(
                percentile=80.0, cohort_size=4, opt_out_share=0.25, gentler=["Peer A", "Peer B"]
            )
        return None  # too few peers: the card goes out without a benchmark

    monkeypatch.setattr(memory, "embed", embed)
    monkeypatch.setattr(judge, "clause_severity", clause_severity)
    monkeypatch.setattr(benchmark, "benchmark_clause", benchmark_clause)
    return calls


async def test_a_second_open_of_the_same_change_makes_no_provider_call(conn, tg, monkeypatch):
    calls = fake_benchmark_providers(monkeypatch, peers=True)
    a, _b, _svc, change = seed(conn)
    cl = SimpleNamespace(pinecone=object(), ai=object(), swarm=None)
    await tap(conn, tg, a.chat_id, f"v1:co:{change.id}", cl=cl)
    assert calls == ["embed", "severity", "benchmark"]
    await tap(conn, tg, a.chat_id, f"v1:co:{change.id}", cl=cl)
    assert calls == ["embed", "severity", "benchmark"]
    cards = tg.to(a.chat_id)
    assert [t.startswith("<b>Acme</b> changed") for t in cards] == [True, True]
    assert all("📊 More severe than 80%" in t for t in cards)


async def test_an_open_with_no_comparison_asks_again_on_the_next_open(conn, tg, monkeypatch):
    calls = fake_benchmark_providers(monkeypatch, peers=False)
    a, _b, _svc, change = seed(conn)
    cl = SimpleNamespace(pinecone=object(), ai=object(), swarm=None)
    await tap(conn, tg, a.chat_id, f"v1:co:{change.id}", cl=cl)
    assert calls == ["embed", "severity", "benchmark"] and change.id not in inspector.CARD_BENCHMARKS
    await tap(conn, tg, a.chat_id, f"v1:co:{change.id}", cl=cl)
    assert calls == ["embed", "severity", "benchmark", "severity", "benchmark"]  # the embedding stays cached


async def test_stranger_tap_gets_a_private_notice_and_nothing_else(conn, tg):
    await tap(conn, tg, 9, "v1:u:1")
    assert answers(tg) == [bot.PRIVATE_TAP] and tg.called("answer")[0][3] is True
    assert tg.sent == [] and not tg.called("edit")


async def test_removed_member_tapping_an_old_button_is_not_served(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    member = users.by_chat(conn, 2)
    svc = agent.add_service(conn, "Notion", "https://notion.test/terms")
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (member.id, svc.id, db.now()))
    users.remove(conn, member.id)
    await tap(conn, tg, 2, f"v1:u:{svc.id}")
    assert answers(tg)[-1] == bot.PRIVATE_TAP
    assert conn.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0] == 1


async def test_unknown_data_gets_a_short_notice(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    before = len(tg.sent)
    await tap(conn, tg, 2, "v9:hack:everything")
    assert answers(tg) == [bot.STALE_TAP] and len(tg.sent) == before


async def test_every_tap_is_answered_exactly_once(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await tap(conn, tg, 2, "v1:n", buttons=[[("Yes, watch it", "v1:w:notion"), ("No", "v1:n")]])
    assert len(tg.called("answer")) == 1
    assert tg.called("edit") == [("edit", 2, 900, None)]


async def test_taps_are_counted_by_action_without_member_or_data(conn, tg):
    from tests.test_metrics import counts, everything_stored

    await say(conn, tg, 4242, "/start join-code", name="Secret Name")
    await tap(conn, tg, 4242, "v1:n")
    await tap(conn, tg, 4242, "junk")
    assert counts(conn, "tap") == {("no", "ok"): 1, ("unknown", "ok"): 1}
    stored = everything_stored(conn)
    assert "4242" not in stored and "Secret Name" not in stored and "junk" not in stored


# --- Guidance -------------------------------------------------------------------------------------

async def test_setup_publishes_description_and_both_menus(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    tg.calls.clear()
    await bot.setup(conn, tg)
    (desc,) = tg.called("description")
    assert "private" in desc[1] and "join link" in desc[1] and len(desc[1]) <= 512 and len(desc[2]) <= 120
    scopes = {str(c[2]): [name for name, _ in c[1]] for c in tg.called("commands")}
    member = scopes["{'type': 'all_private_chats'}"]
    owner = scopes["{'type': 'chat', 'chat_id': 1}"]
    assert {"watch", "jurisdiction", "redline"} <= set(member) and not {"members", "stats", "remove"} & set(member)
    assert "dashboard" not in member
    assert {"members", "stats", "remove"} <= set(owner) and "watch" in owner


async def test_menus_match_the_counted_commands():
    menu = {f"/{c}" for c, _ in bot.MEMBER_MENU + bot.EMAIL_MENU + bot.OWNER_MENU}
    assert bot.COMMANDS == menu | {"/start"}
    assert bot.COMMANDS == {"/start", "/help", "/watch", "/list", "/deadlines", "/email", "/verify", "/wrapped",
                            "/members", "/remove", "/stats", "/ask", "/jurisdiction", "/redline", "/census", "/radar"}


async def test_setup_failure_does_not_raise(conn):
    class Broken(FakeTelegram):
        async def set_description(self, description, short):
            raise RuntimeError("Telegram down")

        async def set_commands(self, commands, scope):
            raise RuntimeError("Telegram down")

    await bot.setup(conn, Broken())  # no exception


async def test_claiming_ownership_sets_the_owner_menu(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    (call,) = tg.called("commands")
    assert call[2] == {"type": "chat", "chat_id": 1} and "stats" in [c for c, _ in call[1]]


async def test_member_claiming_ownership_later_gets_the_owner_menu(conn, tg):
    await say(conn, tg, 1, "/start join-code")
    await say(conn, tg, 1, "/start owner-code")
    assert users.owner(conn).chat_id == 1
    assert tg.called("commands")[-1][2] == {"type": "chat", "chat_id": 1}


async def test_help_and_welcome_carry_buttons(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    assert tg.last(2)["buttons"] == bot.help_buttons(conn)
    await say(conn, tg, 2, "/help")
    assert tg.last(2)["buttons"] == bot.help_buttons(conn)


async def test_help_buttons_do_what_the_commands_do(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    member = users.by_chat(conn, 2)
    svc = agent.add_service(conn, "Xsvc", "https://x.test/terms")
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (member.id, svc.id, db.now()))
    await say(conn, tg, 2, "/list")
    await tap(conn, tg, 2, "v1:h:list")
    assert tg.to(2)[-1] == tg.to(2)[-2]
    await say(conn, tg, 2, "/deadlines")
    await tap(conn, tg, 2, "v1:h:dl")
    assert tg.to(2)[-1] == tg.to(2)[-2]
    await tap(conn, tg, 2, "v1:h:how")
    assert all(w in tg.to(2)[-1] for w in ("link", "PDF", "screenshot", "photo", "before you agree", "redline kit"))


async def test_help_publishes_jurisdiction_and_redline(conn, tg, monkeypatch):
    showcase(monkeypatch, "")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/help")
    assert "/jurisdiction" in tg.to(2)[-1] and "/redline" in tg.to(2)[-1] and "/members" not in tg.to(2)[-1]
    assert "/dashboard" not in tg.to(2)[-1]
    labels = {label for row in bot.help_buttons(conn) for label, _ in row}
    assert labels == {"👀 Watch a service", "📋 My list", "⏰ Deadlines", "🔎 How checks work"}


async def test_watch_without_a_name_asks_which_service(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/watch")
    assert tg.to(2)[-1] == bot.WATCH_PROMPT
    assert tg.last(2)["markup"] == {"force_reply": True, "input_field_placeholder": bot.WATCH_PLACEHOLDER}
    await tap(conn, tg, 2, "v1:h:watch")
    assert tg.to(2)[-1] == bot.WATCH_PROMPT


async def test_reply_to_the_prompt_watches_but_a_plain_message_does_not(conn, tg, monkeypatch):
    watched = []

    async def fake_watch(conn_, cl, tg_, user, arg, reply_to):
        watched.append(arg)

    monkeypatch.setattr(bot, "_watch", fake_watch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "notion", reply_to_text=bot.WATCH_PROMPT)
    assert watched == ["notion"]
    await say(conn, tg, 2, "notion")
    assert watched == ["notion"] and tg.to(2)[-1] == "Watch <b>Notion</b>?"


async def test_free_text_gets_a_suggestion_or_a_pointer(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "youtube.com")
    assert tg.to(2)[-1] == "Watch <b>Youtube</b>?"
    assert tg.last(2)["buttons"] == [[("Yes, watch it", "v1:w:youtube.com"), ("No", "v1:n")]]
    await say(conn, tg, 2, "what does this bot do?")
    assert asked == ["what does this bot do?"]  # a free-text question is answered from the terms
    await say(conn, tg, 2, "x" * 59)
    assert tg.to(2)[-1] == bot.POINTER
    await say(conn, tg, 2, "thanks")
    assert tg.to(2)[-1] == bot.POINTER


async def test_yes_watches_once_and_removes_the_buttons(conn, tg, monkeypatch):
    watched = []

    async def fake_watch(conn_, cl, tg_, user, arg, reply_to):
        watched.append((arg, reply_to))

    monkeypatch.setattr(bot, "_watch", fake_watch)
    await say(conn, tg, 2, "/start join-code")
    await tap(conn, tg, 2, "v1:w:notion", message_id=321, buttons=[[("Yes, watch it", "v1:w:notion"), ("No", "v1:n")]])
    assert watched == [("notion", 321)]
    assert ("edit", 2, 321, None) in tg.calls and answers(tg) == ["On it…"]


async def test_no_removes_the_buttons(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await tap(conn, tg, 2, "v1:n", message_id=321, buttons=[[("Yes, watch it", "v1:w:notion"), ("No", "v1:n")]])
    assert ("edit", 2, 321, None) in tg.calls


async def test_stranger_typing_a_service_name_gets_no_reply(conn, tg):
    await say(conn, tg, 9, "notion")
    assert tg.sent == []


async def test_failed_watch_tap_says_so_in_the_chat(conn, tg, monkeypatch):
    async def broken(conn_, cl, tg_, user, arg, reply_to):
        raise RuntimeError("discovery down")

    monkeypatch.setattr(bot, "_watch", broken)
    await say(conn, tg, 2, "/start join-code")
    await tap(conn, tg, 2, "v1:w:notion")
    assert tg.to(2)[-1].startswith("Something went wrong")


# --- Unwatch and undo -----------------------------------------------------------------------------

def _watching(conn, chat, name="Notion"):
    member = users.by_chat(conn, chat)
    svc = agent.add_service(conn, name, f"https://{name.lower()}.test/terms")
    conn.execute("INSERT INTO subscriptions (user_id, service_id, created_at) VALUES (?, ?, ?)", (member.id, svc.id, db.now()))
    return member, svc


async def test_list_has_an_unwatch_button_per_service(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    _, a = _watching(conn, 2, "Notion")
    _, b = _watching(conn, 2, "Spotify")
    await say(conn, tg, 2, "/list")
    assert tg.last(2)["buttons"] == [[("🗑 Unwatch Notion", f"v1:u:{a.id}")], [("🗑 Unwatch Spotify", f"v1:u:{b.id}")]]


async def test_unwatch_from_list_swaps_in_undo_and_undo_restores(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    member, a = _watching(conn, 2, "Notion")
    _, b = _watching(conn, 2, "Spotify")
    shown = [[("🗑 Unwatch Notion", f"v1:u:{a.id}")], [("🗑 Unwatch Spotify", f"v1:u:{b.id}")]]
    await tap(conn, tg, 2, f"v1:u:{a.id}", message_id=50, buttons=shown)
    assert answers(tg)[-1] == "Stopped watching Notion"
    assert [s.name for s in agent.services_for(conn, member.id)] == ["Spotify"]
    edited = tg.called("edit")[-1]
    assert edited[2] == 50 and edited[3] == [[("↩ Undo: watch Notion", f"v1:r:{a.id}")], shown[1]]

    await tap(conn, tg, 2, f"v1:r:{a.id}", message_id=50, buttons=edited[3])
    assert answers(tg)[-1] == "Watching Notion again"
    assert [s.name for s in agent.services_for(conn, member.id)] == ["Notion", "Spotify"]
    assert tg.called("edit")[-1][3] == shown


async def test_unwatching_twice_says_nothing_changed(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    _, svc = _watching(conn, 2)
    await tap(conn, tg, 2, f"v1:u:{svc.id}")
    await tap(conn, tg, 2, f"v1:u:{svc.id}")
    assert answers(tg)[-1] == "You're not watching that, so nothing changed."


async def test_forged_unwatch_cannot_touch_another_members_watchlist(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 3, "/start join-code")
    b, svc = _watching(conn, 3, "OnlyB")
    await tap(conn, tg, 2, f"v1:u:{svc.id}")
    assert answers(tg)[-1] == "You're not watching that, so nothing changed."
    assert [s.name for s in agent.services_for(conn, b.id)] == ["OnlyB"]


async def test_undo_for_a_missing_service(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await tap(conn, tg, 2, "v1:r:999999")
    assert answers(tg)[-1] == "That service can't be restored."


async def test_forged_undo_tap_reveals_nothing(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 3, "/start join-code")
    _, svc = _watching(conn, 3, "Secretsvc")
    await tap(conn, tg, 2, f"v1:r:{svc.id}")
    assert answers(tg)[-1] == "That service can't be restored."
    assert agent.services_for(conn, users.by_chat(conn, 2).id) == []


async def test_undo_uses_no_ai(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    member, svc = _watching(conn, 2)
    await tap(conn, tg, 2, f"v1:u:{svc.id}")
    await tap(conn, tg, 2, f"v1:r:{svc.id}", cl=None)  # no clients at all: nothing to call
    assert [s.name for s in agent.services_for(conn, member.id)] == ["Notion"]


async def test_watch_result_has_an_unwatch_button_on_its_last_message(conn, tg, monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    await say(conn, tg, 2, "/start join-code")
    svc = agent.add_service(conn, "Svc", "https://svc.test/terms")
    reports = [agent.ChangeReport(change_id=i, service="Svc", heading="H" * 1500 + str(i), kind="modified",
                                  effective_at=datetime(2026, 3, i, tzinfo=UTC), verdict=None,
                                  summary="s", redline="r") for i in (1, 2, 3, 4)]

    async def fake_subscribe(conn_, cl, user, name, url, on_stage=None):
        return svc, reports

    monkeypatch.setattr(agent, "subscribe", fake_subscribe)
    before = len(tg.messages)
    await bot.handle(conn, SimpleNamespace(ai=None), tg, Incoming(chat_id=2, text="/watch https://svc.test/terms"))
    sent = tg.messages[before:]
    assert len(sent) > 1 and all(m["buttons"] is None for m in sent[:-1])
    assert sent[-1]["buttons"] == [[("🔎 Open a change", f"v1:cl:{svc.id}")], [("🗑 Unwatch Svc", f"v1:u:{svc.id}")]]


# --- Explaining flags -----------------------------------------------------------------------------

async def test_explain_tap_shows_the_explanation_as_a_popup_only(conn, tg):
    from app.judge import FLAG_EXPLANATIONS

    await say(conn, tg, 2, "/start join-code")
    before = len(tg.sent)
    await tap(conn, tg, 2, "v1:fx:arbitration", cl=None)  # no clients: nothing could be called
    assert tg.called("answer")[-1][2:] == (FLAG_EXPLANATIONS["arbitration"], True)
    assert len(tg.sent) == before


async def test_link_check_card_keeps_its_explain_buttons(conn, tg, monkeypatch):
    from app.outgoing import Outgoing

    async def fake_check(cl, url, on_stage=None, **kw):
        return Outgoing(text="<b>Card</b>", buttons=[[("💡 arbitration", "v1:fx:arbitration")]])

    monkeypatch.setattr(agent, "check_url", fake_check)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "https://acme.test/terms", message_id=60)
    assert tg.last(2)["buttons"] == [[("💡 arbitration", "v1:fx:arbitration")]] and tg.last(2)["reply_to"] == 60


# --- Answer feedback ------------------------------------------------------------------------------

def _verdict(**kw):
    from app.outgoing import Answer, Outgoing

    return Outgoing(text="<b>Card</b>", buttons=[[("💡 arbitration", "v1:fx:arbitration")]],
                    rate=Answer(kind="verdict", model="m", prompt_version="v2", quotes_ok=True), **kw)


async def _rated_check(conn, tg, monkeypatch):
    async def fake_check(cl, url, on_stage=None, **kw):
        return _verdict()

    monkeypatch.setattr(agent, "check_url", fake_check)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "https://private.example/lease?token=s3cret", message_id=70)
    buttons = tg.last(2)["buttons"]
    token = buttons[-1][0][1].split(":")[2]
    return buttons, token


async def test_rated_answer_gets_its_own_rating_row(conn, tg, monkeypatch):
    buttons, token = await _rated_check(conn, tg, monkeypatch)
    assert buttons == [[("💡 arbitration", "v1:fx:arbitration")],
                       [("👍", f"v1:fb:{token}:u"), ("👎", f"v1:fb:{token}:d")]]


async def test_lists_and_help_are_not_rated(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/list")
    await say(conn, tg, 2, "/help")
    for m in tg.messages:
        assert not any("v1:fb:" in d for row in (m["buttons"] or []) for _, d in row)


async def test_thumbs_up_says_thanks(conn, tg, monkeypatch):
    buttons, token = await _rated_check(conn, tg, monkeypatch)
    await tap(conn, tg, 2, f"v1:fb:{token}:u", message_id=71, buttons=buttons)
    assert answers(tg)[-1] == "Thanks!"
    assert tg.called("edit")[-1][3] == [buttons[0], [("✓ Thanks", "v1:k")]]
    assert conn.execute("SELECT vote FROM answers WHERE token = ?", (token,)).fetchone()[0] == "up"


async def test_thumbs_down_offers_reasons_then_thanks(conn, tg, monkeypatch):
    buttons, token = await _rated_check(conn, tg, monkeypatch)
    await tap(conn, tg, 2, f"v1:fb:{token}:d", message_id=71, buttons=buttons)
    reasons = tg.called("edit")[-1][3]
    assert [label for label, _ in reasons[-1]] == ["Wrong", "Unclear", "Not useful"] and reasons[0] == buttons[0]
    await tap(conn, tg, 2, f"v1:fr:{token}:c", message_id=71, buttons=reasons)
    assert answers(tg)[-1] == "Thanks, noted."
    thanked = tg.called("edit")[-1][3]
    assert thanked == [buttons[0], [("✓ Thanks", "v1:k")]]
    edits = len(tg.called("edit"))
    await tap(conn, tg, 2, "v1:k", message_id=71, buttons=thanked)  # tapping Thanks again
    assert answers(tg)[-1] == "Already noted. Thanks!" and len(tg.called("edit")) == edits
    row = conn.execute("SELECT vote, reason FROM answers WHERE token = ?", (token,)).fetchone()
    assert tuple(row) == ("down", "unclear")


async def test_changing_a_vote_keeps_one_vote(conn, tg, monkeypatch):
    buttons, token = await _rated_check(conn, tg, monkeypatch)
    await tap(conn, tg, 2, f"v1:fb:{token}:u", buttons=buttons)
    await tap(conn, tg, 2, f"v1:fb:{token}:d", buttons=buttons)
    assert conn.execute("SELECT COUNT(*), MAX(vote) FROM answers").fetchone()[:] == (1, "down")


async def test_forged_token_is_refused(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await tap(conn, tg, 2, "v1:fb:AAAAAAAAAAAA:u")
    assert answers(tg)[-1] == "This answer can't be rated any more."
    assert conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0


async def test_votes_store_no_text_url_or_member(conn, tg, monkeypatch):
    from tests.test_metrics import counts

    buttons, token = await _rated_check(conn, tg, monkeypatch)
    await tap(conn, tg, 2, f"v1:fb:{token}:u", buttons=buttons)
    stored = " ".join(str(v) for r in conn.execute("SELECT * FROM answers") for v in tuple(r))
    for private in ("Card", "private.example", "s3cret", "Someone"):
        assert private not in stored
    assert counts(conn, "tap") == {}  # votes are recorded by feedback, not counted again


async def test_alerts_are_rated_in_telegram_but_not_by_email(conn, tg):
    from app import notify
    from app.outgoing import Answer, Outgoing

    chat_member = users.join_member(conn, "join-code", chat_id=7)
    email_member = users.join_member(conn, "join-code", email="judge@example.com")
    out = Outgoing(text="<b>alert</b>", buttons=[[("🗑 Unwatch A", "v1:u:1")]],
                   rate=Answer(kind="alert", model="m", prompt_version="v1", change_id=3))

    class NoMail:
        mail = None

    await notify.deliver(conn, tg, NoMail(), {chat_member.id: [out], email_member.id: [out]}, "Subject")
    assert [label for label, _ in tg.last(7)["buttons"][-1]] == ["👍", "👎"]
    assert conn.execute("SELECT COUNT(*), MAX(change_id) FROM answers").fetchone()[:] == (1, 3)


async def test_wrapped_is_rated(conn, tg, monkeypatch):
    from app.outgoing import Answer, Outgoing

    async def fake_wrapped(conn_, cl, user):
        return Outgoing(text="<b>Wrapped</b>", rate=Answer(kind="wrapped", model="m", prompt_version="v1"))

    monkeypatch.setattr(agent, "wrapped", fake_wrapped)
    await say(conn, tg, 2, "/start join-code")
    watch(conn, users.by_chat(conn, 2))  # an empty watchlist has no year to wrap up
    await say(conn, tg, 2, "/wrapped", message_id=80)
    assert [label for label, _ in tg.last(2)["buttons"][-1]] == ["👍", "👎"]


async def dissent(conn_, cl_, user):
    return Outgoing(text="<b>Agreed Wrapped</b>\nI dissent.")


async def watch_with_text(conn, user):
    """Watch a service whose terms are stored, so the year has words to count."""
    svc = watch(conn, user)
    await agent.record_version(conn, None, svc, "word " * 500, datetime.now(UTC), "live")
    return svc


async def test_wrapped_sends_the_card_then_the_text(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    await watch_with_text(conn, users.owner(conn))
    monkeypatch.setattr(agent, "wrapped", dissent)
    tg.order.clear()
    await say(conn, tg, 1, "/wrapped")
    [photo] = tg.photos
    year = datetime.now(UTC).year
    assert photo["content"][:4] == b"\x89PNG" and photo["filename"] == f"agreed-wrapped-{year}.png"
    assert photo["caption"] == f"<b>Agreed Wrapped {year}</b>" and tg.to(1)[-1] == "<b>Agreed Wrapped</b>\nI dissent."
    # The dissent is the last thing sent, and the card went out before it.
    assert tg.messages[-1]["text"] == "<b>Agreed Wrapped</b>\nI dissent." and tg.order[-1] == ("message", 1)
    assert tg.order.index(("photo", 1)) < len(tg.order) - 1


async def test_wrapped_sends_no_card_of_zeros(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    watch(conn, users.owner(conn))  # watched, but no text of its terms was ever stored
    monkeypatch.setattr(agent, "wrapped", dissent)
    await say(conn, tg, 1, "/wrapped")
    assert tg.photos == [] and tg.to(1)[-1] == "<b>Agreed Wrapped</b>\nI dissent."


async def test_wrapped_falls_back_to_the_text_when_the_card_fails(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    await watch_with_text(conn, users.owner(conn))
    monkeypatch.setattr(agent, "wrapped", dissent)

    def broken(stats, style=card.DEFAULT_STYLE):
        raise OSError("cannot open font")

    monkeypatch.setattr(card, "render", broken)
    await say(conn, tg, 1, "/wrapped")
    assert tg.photos == [] and tg.to(1)[-1] == "<b>Agreed Wrapped</b>\nI dissent."


async def test_wrapped_with_an_empty_watchlist_says_so(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 1, "/wrapped")
    assert tg.photos == [] and tg.to(1)[-1] == "You're not watching anything yet, so there is no year to wrap up. Try /watch spotify."


# --- Asking about terms ---------------------------------------------------------------------------

def fake_ask(monkeypatch, outcome="not_found", html="I couldn't find that in the terms you watch.", raises=None,
             service=""):
    """Patch `ask.answer`; returns the questions it was asked."""
    from app import ask

    asked: list[str] = []

    async def answer(conn_, cl, user, question, on_stage=lambda _: None):
        asked.append(question)
        on_stage("Finding the clauses…")
        if raises:
            raise raises
        return ask.AskResult(html=html, outcome=outcome, service=service)

    monkeypatch.setattr(ask, "answer", answer)
    return asked


async def test_ask_command_replies_threaded(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch, outcome="answered", html="<b>Yes</b>, with notice.")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise prices?", message_id=90)
    assert asked == ["can spotify raise prices?"]
    assert tg.last(2)["text"] == "<b>Yes</b>, with notice." and tg.last(2)["reply_to"] == 90
    assert [c[3] for c in tg.called("react")] == ["👀", "👌"]
    assert any(c[2] == "Finding the clauses…" for c in tg.called("draft"))


async def test_bare_ask_explains_usage(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask")
    assert tg.to(2)[-1] == (
        "Ask me about the terms you watch, for example: /ask can Spotify raise my price?\n"
        "Your questions are read by the AI providers and not stored."
    )
    assert asked == []


async def test_statement_is_not_sent_to_ask(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "my password is hunter2")
    assert tg.to(2)[-1] == bot.POINTER and tg.last(2)["buttons"] == bot.help_buttons(conn)
    assert asked == []


async def test_ask_command_skips_the_question_check(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask spotify refunds")
    assert asked == ["spotify refunds"]


async def test_free_text_question_goes_to_ask(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "can spotify raise my price", message_id=91)
    assert asked == ["can spotify raise my price"]
    assert tg.to(2)[-1] == "I couldn't find that in the terms you watch." and tg.last(2)["reply_to"] == 91


async def test_service_name_still_suggests_watch(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "spotify")
    assert tg.to(2)[-1] == "Watch <b>Spotify</b>?"
    assert tg.last(2)["buttons"] == [[("Yes, watch it", "v1:w:spotify"), ("No", "v1:n")]]
    assert asked == []


async def test_greeting_gets_pointer_not_ask(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "thanks")
    assert tg.to(2)[-1] == bot.POINTER and tg.last(2)["buttons"] == bot.help_buttons(conn)
    assert asked == []


async def test_stranger_question_is_ignored(conn, tg, monkeypatch):
    asked = fake_ask(monkeypatch)
    await say(conn, tg, 9, "/ask can spotify raise prices?")
    await say(conn, tg, 9, "can spotify raise my price")
    assert tg.sent == [] and tg.calls == [] and asked == []


async def test_ask_metric_has_outcome_and_no_text(conn, tg, monkeypatch):
    from tests.test_metrics import counts, everything_stored

    fake_ask(monkeypatch, outcome="not_found")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise prices?")
    await say(conn, tg, 2, "does notion train models on my documents")
    fake_ask(monkeypatch, outcome="answered", html="Yes.")
    await say(conn, tg, 2, "/ask will dropbox renew automatically?")
    command = {k: n for k, n in counts(conn, "command").items() if k[0] == "/ask"}
    assert command == {("/ask", "not_found"): 2, ("/ask", "ok"): 1}
    stored = everything_stored(conn).lower()
    for word in ("spotify", "raise", "prices", "notion", "train", "models", "documents", "dropbox", "renew",
                 "automatically"):
        assert word not in stored


async def test_ask_exception_reacts_sad(conn, tg, monkeypatch, caplog):
    from tests.test_metrics import counts

    fake_ask(monkeypatch, raises=RuntimeError("failed on: can spotify raise prices?"))
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise prices?", message_id=92)
    assert [c[3] for c in tg.called("react")] == ["👀", "😢"]
    assert tg.to(2)[-1] == bot.ASK_FAILED
    assert "spotify" not in caplog.text
    assert counts(conn, "command")[("/ask", "error")] == 1


async def test_ask_error_outcome_reacts_sad(conn, tg, monkeypatch):
    # answer() reports a failure as an outcome rather than raising; the reaction must still say so.
    from app import ask

    fake_ask(monkeypatch, outcome="error", html=ask.ERROR)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise prices?", message_id=93)
    assert [c[3] for c in tg.called("react")] == ["👀", "😢"]
    assert tg.to(2)[-1] == ask.ERROR


async def test_ask_answers_are_rated_and_store_no_text_or_member(conn, tg, monkeypatch):
    fake_ask(monkeypatch, outcome="answered", html="<b>Yes</b>.")
    await say(conn, tg, 4242, "/start join-code", name="Secret Name")
    await say(conn, tg, 4242, "/ask can spotify raise prices?", message_id=93)
    assert [label for label, _ in tg.last(4242)["buttons"][-1]] == ["👍", "👎"]
    fake_ask(monkeypatch, outcome="quotes_only", html="<b>Here is what the terms say</b>")
    await say(conn, tg, 4242, "/ask can spotify raise prices?")
    assert [label for label, _ in tg.last(4242)["buttons"][-1]] == ["👍", "👎"]
    rows = conn.execute("SELECT * FROM answers").fetchall()
    assert [(r["kind"], r["quotes_ok"]) for r in rows] == [("ask", 1), ("ask", 1)]
    stored = " ".join(str(v) for r in rows for v in tuple(r))
    for private in ("spotify", "Yes", "Here is", "4242", "Secret Name"):
        assert private not in stored
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(answers)")}
    assert not columns & {"text", "question", "url", "user_id", "chat_id", "member"}


async def test_unanswered_asks_are_not_rated(conn, tg, monkeypatch):
    await say(conn, tg, 2, "/start join-code")
    from tests.test_metrics import counts

    for outcome in ("not_found", "no_services", "error", "capped"):
        fake_ask(monkeypatch, outcome=outcome, html="Nothing.")
        await say(conn, tg, 2, "/ask can spotify raise prices?")
        assert tg.last(2)["buttons"] is None
    # not_watching carries only the watch offer, never a rating row
    fake_ask(monkeypatch, outcome="not_watching", html=NOT_WATCHING_SPOTIFY, service="Spotify")
    await say(conn, tg, 2, "/ask can spotify raise prices?")
    assert [[data for _, data in row] for row in tg.last(2)["buttons"]] == [["v1:w:Spotify", "v1:n"]]
    assert conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
    assert counts(conn, "command")[("/ask", "capped")] == 1


NOT_WATCHING_SPOTIFY = "You're not watching Spotify, so I haven't read its terms. Watch it and ask again."


async def test_ask_about_unwatched_service_offers_to_watch(conn, tg, monkeypatch):
    from app import taps
    from tests.test_metrics import counts

    fake_ask(monkeypatch, outcome="not_watching", html=NOT_WATCHING_SPOTIFY, service="Spotify")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise my price mid-year?", message_id=96)
    assert tg.last(2)["text"] == NOT_WATCHING_SPOTIFY and tg.last(2)["reply_to"] == 96
    assert tg.last(2)["buttons"] == [[("Yes, watch it", taps.build("w", "Spotify")), ("No", taps.build("n"))]]
    assert conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0  # no feedback row
    assert counts(conn, "command")[("/ask", "not_watching")] == 1


async def test_not_watching_with_a_name_no_button_can_carry_has_no_buttons(conn, tg, monkeypatch):
    fake_ask(monkeypatch, outcome="not_watching", html="You're not watching it.", service="not a name")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can it raise my price?")
    assert tg.last(2)["text"] == "You're not watching it." and tg.last(2)["buttons"] is None


async def test_tapping_watch_after_not_watching_runs_the_watch_flow(conn, tg, monkeypatch):
    watched = []

    async def fake_watch(conn_, cl, tg_, user, arg, reply_to):
        watched.append((arg, reply_to))

    monkeypatch.setattr(bot, "_watch", fake_watch)
    fake_ask(monkeypatch, outcome="not_watching", html=NOT_WATCHING_SPOTIFY, service="Spotify")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise my price mid-year?")
    buttons = tg.last(2)["buttons"]
    yes = buttons[0][0][1]
    await tap(conn, tg, 2, yes, message_id=321, buttons=buttons)
    assert watched == [("Spotify", 321)]
    assert ("edit", 2, 321, None) in tg.calls and answers(tg) == ["On it…"]


async def test_long_ask_answer_never_splits_a_blockquote(conn, tg, monkeypatch):
    from app import ask
    from app.ask_tools import Clause
    from app.telegram import MAX_LEN, split

    clauses = [Clause(service=f"Svc{i}", heading=f"Heading {i}", quote="q" * 400) for i in range(ask.MAX_CLAUSES)]
    labels = [f"Svc{i} · Heading {i}" for i in range(ask.MAX_CLAUSES)]
    # Longer than any rendered answer can be, to show the send path still never splits the quotes.
    long_html = "\n\n".join(["s" * 1500, "p" * 1500, ask._quotes(clauses, labels), ask.DISCLAIMER])
    assert len(long_html) > MAX_LEN
    fake_ask(monkeypatch, outcome="answered", html=long_html)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise prices?", message_id=94)
    chunks = split(tg.last(2)["text"])
    assert len(chunks) > 1 and all(len(c) <= MAX_LEN for c in chunks)
    assert all(c.count("<blockquote") == c.count("</blockquote>") for c in chunks)


async def test_multi_paragraph_quotes_never_split_a_blockquote(conn, tg, monkeypatch):
    from app import ask
    from app.ask_tools import Clause
    from app.telegram import MAX_LEN, split

    # Quotes that cross paragraph breaks in the stored terms (verification ignores whitespace).
    quote = "\n\n".join(["p" * 60] * 6)
    clauses = [Clause(service=f"Svc{i}", heading=f"Heading {i}", quote=quote) for i in range(ask.MAX_CLAUSES)]
    labels = [f"Svc{i} · Heading {i}" for i in range(ask.MAX_CLAUSES)]
    long_html = "\n\n".join(["s" * 1500, "p" * 1500, ask._quotes(clauses, labels), ask.DISCLAIMER])
    assert len(long_html) > MAX_LEN
    fake_ask(monkeypatch, outcome="answered", html=long_html)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/ask can spotify raise prices?", message_id=95)
    chunks = split(tg.last(2)["text"])
    assert len(chunks) > 1 and all(len(c) <= MAX_LEN for c in chunks)
    assert all(c.count("<blockquote") == c.count("</blockquote>") for c in chunks)


async def test_unchanged_buttons_are_not_edited(conn, tg, monkeypatch):
    buttons, token = await _rated_check(conn, tg, monkeypatch)
    await tap(conn, tg, 2, f"v1:fb:{token}:u", buttons=buttons)
    thanked = tg.called("edit")[-1][3]
    edits = len(tg.called("edit"))
    await tap(conn, tg, 2, f"v1:fb:{token}:u", buttons=thanked)  # an old 👍 data with no rating row left
    assert len(tg.called("edit")) == edits  # Telegram would refuse a no-op edit


# --- Jurisdiction ---------------------------------------------------------------------------------

async def test_jurisdiction_is_set_per_member_and_cleared(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 3, "/start join-code")
    await say(conn, tg, 2, "/jurisdiction us-ca")
    assert users.by_chat(conn, 2).jurisdiction == "US-CA" and users.by_chat(conn, 3).jurisdiction is None
    assert "Saved <b>US-CA</b>" in tg.to(2)[-1] and "California" in tg.to(2)[-1]
    await say(conn, tg, 2, "/jurisdiction")
    assert "Your jurisdiction is <b>US-CA</b>" in tg.to(2)[-1]
    await say(conn, tg, 2, "/jurisdiction clear")
    assert users.by_chat(conn, 2).jurisdiction is None and "Cleared" in tg.to(2)[-1]


async def test_invalid_jurisdiction_is_rejected_with_the_supported_codes(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/jurisdiction EU")  # set first: a rejected code must not clear it
    await say(conn, tg, 2, "/jurisdiction MARS")
    reply = tg.to(2)[-1]
    assert "I don't know the jurisdiction MARS" in reply
    assert all(f"<code>{c}</code>" in reply for c in ("US-CA", "US-NY", "US-OTHER", "EU", "UK"))
    assert users.by_chat(conn, 2).jurisdiction == "EU"


async def test_link_check_passes_the_member_to_the_check(conn, tg, monkeypatch):
    seen = []

    async def fake_check(cl, url, on_stage=None, *, conn=None, user=None):
        seen.append(user.chat_id)
        return "<b>Card</b>"

    monkeypatch.setattr(agent, "check_url", fake_check)
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "https://acme.test/terms")
    assert seen == [2]


# --- The census ---------------------------------------------------------------------------------------

async def test_census_is_owner_only_and_reports_its_status(conn, tg, monkeypatch):
    from datetime import UTC, datetime

    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/census run")
    assert tg.to(2)[-1] == "That command is owner-only."
    monkeypatch.setattr(census, "SEEDS", tuple(census.Seed(f"S{n}", f"https://s{n}.test/t") for n in range(82)), raising=False)
    await say(conn, tg, 1, "/census")
    assert tg.to(1)[-1] == "Census: 82 services listed, none graded yet. Send /census run to start."
    at = datetime(2026, 11, 29, 9, tzinfo=UTC)
    census.save(conn, census.SEEDS[0], "terms", "https://s0.test/t", "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)], at=at)
    census.save(conn, census.SEEDS[0], "privacy", "https://s0.test/p", "s" * 64, [census.FlagGrade(flag="arbitration", p=0.9)], at=at)
    await say(conn, tg, 1, "/census")
    assert tg.to(1)[-1] == "Census: 82 services listed, 1 graded (2 documents), last graded 29 Nov 2026."


async def test_a_second_census_run_is_refused_while_one_is_going(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    release = asyncio.Event()

    async def slow_run(conn_, cl_, seeds, notify=None):
        await release.wait()
        return census.RunSummary(graded=118, unchanged=3, failed=["Acme (terms)", "Beta (privacy)"], published=412)

    monkeypatch.setattr(census, "run", slow_run)
    monkeypatch.setattr(census, "SEEDS", tuple(census.Seed(f"S{n}", f"https://s{n}.test/t") for n in range(82)))
    await say(conn, tg, 1, "/census run")
    assert tg.to(1)[-1] == "Census started: 82 services. I'll report as it goes."
    await say(conn, tg, 1, "/census run")
    assert tg.to(1)[-1] == "A census run is already going."
    release.set()
    await bot.census_task
    assert tg.to(1)[-1] == ("Census finished: 118 documents graded, 3 unchanged, 2 failed "
                            "(Acme (terms), Beta (privacy)), 412 clauses published.")


async def test_a_census_run_reports_progress_and_caps_the_failures_it_names(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")

    async def run(conn_, cl_, seeds, notify=None):
        await notify("Census: 10 of 82 services done…")
        return census.RunSummary(graded=5, failed=[f"S{n} (terms)" for n in range(13)])

    monkeypatch.setattr(census, "run", run)
    await say(conn, tg, 1, "/census run")
    await bot.census_task
    names = ", ".join(f"S{n} (terms)" for n in range(10))
    assert tg.to(1)[-2:] == ["Census: 10 of 82 services done…",
                             (f"Census finished: 5 documents graded, 0 unchanged, 13 failed ({names} and 3 more), "
                              "0 clauses published.")]

    async def clean(conn_, cl_, seeds, notify=None):
        return census.RunSummary(graded=2, published=4)

    monkeypatch.setattr(census, "run", clean)
    await say(conn, tg, 1, "/census run")
    await bot.census_task
    assert tg.to(1)[-1] == "Census finished: 2 documents graded, 0 unchanged, 0 failed, 4 clauses published."


async def test_a_census_run_that_raises_is_reported_and_the_bot_stays_up(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")

    async def broken(conn_, cl_, seeds, notify=None):
        raise RuntimeError("secret page text")

    monkeypatch.setattr(census, "run", broken)
    await say(conn, tg, 1, "/census run")
    await bot.census_task
    assert tg.to(1)[-1] == "Census stopped: RuntimeError."
    await say(conn, tg, 1, "/census")
    assert tg.to(1)[-1].startswith("Census: ")


def _graded(conn, located=1):
    seed = census.Seed("Spotify", "https://www.spotify.com/us/legal/end-user-agreement/")
    grades = [census.FlagGrade(flag="arbitration", p=0.9, clause="c", severity=2.0) for _ in range(located)]
    grades += [census.FlagGrade(flag="auto_renews", p=0.1)]
    census.save(conn, seed, "terms", seed.terms, "s" * 64, grades)


async def test_census_drop_without_pinecone_removes_the_rows(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    _graded(conn)
    await say(conn, tg, 1, "/census drop spotify.com")
    assert tg.to(1)[-1] == "Dropped spotify.com: 2 rows removed, 0 clauses withdrawn from benchmarks."
    assert census.status(conn).services == 0
    await say(conn, tg, 1, "/census drop spotify.com")
    assert tg.to(1)[-1] == "Nothing in the census for spotify.com."


async def test_census_drop_withdraws_every_clause_before_removing_the_rows(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    _graded(conn)
    withdrawn = []

    async def unpublish(gw, rows):
        withdrawn.extend(r.flag for r in rows)
        return len(rows)

    monkeypatch.setattr(census, "unpublish", unpublish)
    cl = SimpleNamespace(pinecone=object())
    await bot.handle(conn, cl, tg, Incoming(chat_id=1, name="Owner", text="/census drop spotify.com"))
    assert tg.to(1)[-1] == "Dropped spotify.com: 2 rows removed, 1 clauses withdrawn from benchmarks."
    assert withdrawn == ["arbitration"] and census.status(conn).services == 0


async def test_census_drop_keeps_the_rows_when_a_clause_could_not_be_withdrawn(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    _graded(conn)

    async def unpublish(gw, rows):
        return 0

    monkeypatch.setattr(census, "unpublish", unpublish)
    cl = SimpleNamespace(pinecone=object())
    await bot.handle(conn, cl, tg, Incoming(chat_id=1, name="Owner", text="/census drop spotify.com"))
    assert tg.to(1)[-1] == ("Couldn't withdraw every clause for spotify.com from benchmarks, so nothing was "
                            "dropped. Try again.")
    assert census.status(conn).services == 1


async def test_census_usage_is_escaped(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    for wrong in ("/census sweep", "/census drop", "/census run now", "/census restore", "/census restore a b"):
        await say(conn, tg, 1, wrong)
        assert tg.to(1)[-1] == ("Usage: /census, /census run, /census drop &lt;domain&gt;, or "
                                "/census restore &lt;domain&gt;.")


async def test_census_started_counts_only_the_services_the_run_works_through(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    release = asyncio.Event()

    async def slow_run(conn_, cl_, seeds, notify=None):
        await release.wait()
        return census.RunSummary()

    monkeypatch.setattr(census, "run", slow_run)
    monkeypatch.setattr(census, "SEEDS", tuple(census.Seed(f"S{n}", f"https://s{n}.test/t") for n in range(82)))
    census.remember_drop(conn, "s3.test")
    await say(conn, tg, 1, "/census run")
    assert tg.to(1)[-1] == "Census started: 81 services. I'll report as it goes."
    release.set()
    await bot.census_task


async def test_census_drop_is_refused_while_a_run_is_going(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    _graded(conn)
    release = asyncio.Event()

    async def slow_run(conn_, cl_, seeds, notify=None):
        await release.wait()
        return census.RunSummary()

    monkeypatch.setattr(census, "run", slow_run)
    await say(conn, tg, 1, "/census run")
    await say(conn, tg, 1, "/census drop spotify.com")
    assert tg.to(1)[-1] == "A census run is going. Drop it when the run has finished."
    assert census.status(conn).services == 1
    census.remember_drop(conn, "acme.test")
    await say(conn, tg, 1, "/census restore acme.test")
    assert tg.to(1)[-1] == "A census run is going. Restore it when the run has finished."
    assert census.dropped(conn) == {"acme.test"}
    release.set()
    await bot.census_task


async def test_a_dropped_service_is_skipped_by_later_runs_until_restored(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    _graded(conn)
    asked = []

    async def read_page(cl_, url):
        asked.append(url)
        return "## Terms\n" + "These terms are an agreement between you and us. " * 60

    async def grade(gw, name, role, text):
        return [census.FlagGrade(flag="arbitration", p=0.9)]

    monkeypatch.setattr(census, "read_page", read_page)
    monkeypatch.setattr(census, "grade", grade)
    spotify = census.Seed("Spotify", "https://www.spotify.com/us/legal/end-user-agreement/")
    monkeypatch.setattr(census, "SEEDS", (spotify, census.Seed("Acme", "https://acme.test/terms")))
    cl = SimpleNamespace(pinecone=None, ai=None)

    async def owner(text):
        await bot.handle(conn, cl, tg, Incoming(chat_id=1, name="Owner", text=text))

    await owner("/census drop spotify.com")
    assert tg.to(1)[-1].startswith("Dropped spotify.com: ")
    await owner("/census run")
    await bot.census_task
    assert asked == ["https://acme.test/terms"] and census.stored(conn, "spotify.com") == []
    assert tg.to(1)[-1] == ("Census finished: 1 documents graded, 0 unchanged, 0 failed, 0 clauses published. "
                            "1 dropped service skipped.")
    await owner("/census restore SPOTIFY.com")
    assert tg.to(1)[-1] == "Restored spotify.com. The next /census run will grade it."
    await owner("/census restore spotify.com")
    assert tg.to(1)[-1] == "spotify.com was not dropped."
    await owner("/census run")
    await bot.census_task
    assert spotify.terms in asked and census.stored(conn, "spotify.com") != []
    assert tg.to(1)[-1] == "Census finished: 1 documents graded, 1 unchanged, 0 failed, 0 clauses published."


async def test_finished_message_counts_dropped_services_skipped():
    assert bot._census_finished(census.RunSummary(skipped=2)).endswith(
        "0 clauses published. 2 dropped services skipped.")


async def test_dropping_a_listed_service_the_census_has_not_graded_skips_it_later(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    monkeypatch.setattr(census, "SEEDS", (census.Seed("Spotify", "https://www.spotify.com/us/legal/end-user-agreement/"),))
    await say(conn, tg, 1, "/census drop nope.test")
    assert tg.to(1)[-1] == "Nothing in the census for nope.test." and census.dropped(conn) == set()
    await say(conn, tg, 1, "/census drop spotify.com")
    assert tg.to(1)[-1] == ("Nothing in the census for spotify.com yet, so nothing was removed. Later runs will "
                            "skip it until /census restore spotify.com.")
    assert census.dropped(conn) == {"spotify.com"}
    await say(conn, tg, 1, "/census drop spotify.com")
    assert tg.to(1)[-1] == "Nothing in the census for spotify.com."


async def test_a_drop_that_could_not_withdraw_is_not_remembered(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    _graded(conn)

    async def unpublish(gw, rows):
        return 0

    monkeypatch.setattr(census, "unpublish", unpublish)
    await bot.handle(conn, SimpleNamespace(pinecone=object()), tg,
                     Incoming(chat_id=1, name="Owner", text="/census drop spotify.com"))
    assert tg.to(1)[-1].startswith("Couldn't withdraw") and census.dropped(conn) == set()


async def test_a_cancelled_census_run_sends_nothing(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")

    async def endless(conn_, cl_, seeds, notify=None):
        await asyncio.Event().wait()

    monkeypatch.setattr(census, "run", endless)
    await say(conn, tg, 1, "/census run")
    sent = len(tg.to(1))
    await asyncio.sleep(0)  # the run has started
    bot.census_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await bot.census_task
    assert len(tg.to(1)) == sent


# --- /radar ----------------------------------------------------------------------------------------

async def test_radar_before_any_census_says_so(conn, tg):
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 2, "/radar")
    assert tg.last(2)["text"] == "The census hasn't been run yet." and not tg.last(2)["buttons"]


async def test_a_members_flag_tap_sends_the_flag_card(conn, tg):
    from tests.test_census import put

    await say(conn, tg, 2, "/start join-code")
    for name, severity in (("Acme", 2.8), ("Beta", 1.2)):
        put(conn, name, severity)
    await say(conn, tg, 2, "/radar")
    assert ("Binding arbitration", "v1:rf:arbitration") in tg.last(2)["buttons"][0]
    await tap(conn, tg, 2, "v1:rf:arbitration")
    assert tg.to(2)[-1] == census.flag_card(conn, "arbitration")
    assert tg.to(2)[-1].startswith("<b>Binding arbitration</b> · 2 of 2 services")
    assert len(tg.called("answer")) == 1


async def test_a_tap_for_a_flag_the_census_never_graded_is_stale(conn, tg):
    from tests.test_census import put

    await say(conn, tg, 2, "/start join-code")
    put(conn, "Acme", 2.8)
    before = len(tg.sent)
    await tap(conn, tg, 2, "v1:rf:content_licence")
    assert answers(tg) == [bot.STALE_TAP] and len(tg.sent) == before


async def test_radar_for_one_service_or_one_not_in_the_census(conn, tg):
    from tests.test_census import put

    await say(conn, tg, 2, "/start join-code")
    put(conn, "Acme", 2.8)
    await say(conn, tg, 2, "/radar acme")
    assert tg.last(2)["text"] == census.service_card(conn, "acme").text
    assert tg.last(2)["buttons"] == [[("👀 Watch Acme", "v1:w:acme.test")]]
    await say(conn, tg, 2, "/radar nobody")
    assert tg.to(2)[-1] == "Nobody isn't in the census. /radar shows what is."
    await say(conn, tg, 2, "/radar a<b>&c")
    assert tg.to(2)[-1] == "A&lt;b&gt;&amp;c isn't in the census. /radar shows what is."


async def test_census_drop_after_a_short_publish_withdraws_what_was_published(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")
    text = "## Terms\n" + "These terms are an agreement between you and us. " * 60

    async def read_page(cl_, url):
        return text

    async def grade(gw, name, role, text_):
        return [census.FlagGrade(flag="arbitration", p=0.9, clause="c", severity=2.0)]

    async def short(gw, name, domain, role, grades):
        return 0

    withdrawn = []

    async def unpublish(gw, rows):
        withdrawn.extend(r.flag for r in rows)
        return len(rows)

    for name, fake in (("read_page", read_page), ("grade", grade), ("publish", short), ("unpublish", unpublish)):
        monkeypatch.setattr(census, name, fake)
    cl = SimpleNamespace(pinecone=object(), ai=None)
    summary = await census.run(conn, cl, (census.Seed("Spotify", "https://www.spotify.com/legal/terms"),))
    assert summary.failed == ["Spotify (terms)"]
    await bot.handle(conn, cl, tg, Incoming(chat_id=1, name="Owner", text="/census drop spotify.com"))
    assert withdrawn == ["arbitration"] and census.status(conn).services == 0


def test_services_on_country_code_and_shared_hosts_get_their_own_name():
    assert [bot._name_for(h) for h in ("www.amazon.co.uk", "acme.netlify.app", "www.youtube.com")] == ["Amazon", "Acme", "Youtube"]


def onboarding(monkeypatch, conn):
    """/watch <name> finds https://<name>.test/terms and 'onboards' it by storing one version."""
    async def find(query, cl=None, client=None):
        return f"https://{query}.test/terms"

    async def subscribe(conn_, cl_, user, name, url, on_stage=None):
        svc = watch(conn, user, name, url)
        conn.execute("INSERT OR IGNORE INTO snapshots (service_id, taken_at, origin, sha, text) VALUES (?, ?, 'live', ?, 't')",
                     (svc.id, db.now(), name))
        return svc, []

    monkeypatch.setattr(bot, "find_terms_url", find)
    monkeypatch.setattr(agent, "subscribe", subscribe)


async def test_new_services_are_limited_but_watched_ones_stay_instant(conn, tg, monkeypatch):
    monkeypatch.setattr(quota, "NEW_SERVICES_PER_DAY", 1)
    onboarding(monkeypatch, conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 3, "/start join-code")
    await say(conn, tg, 2, "/watch alpha")
    await say(conn, tg, 2, "/watch beta")
    assert tg.to(2)[-1] == ("That's today's limit of 1 new services on this shared bot. Services someone already watches "
                            "are still instant. The limit resets at midnight UTC.")
    await say(conn, tg, 3, "/watch alpha")      # already onboarded: not counted
    await say(conn, tg, 3, "/watch gamma")      # so this is member 3's first new one
    assert sorted(s.name for s in agent.services_for(conn, users.by_chat(conn, 3).id)) == ["Alpha", "Gamma"]
    for name in ("delta", "epsilon"):            # the owner is not limited
        await say(conn, tg, 1, f"/watch {name}")
    assert len(agent.services_for(conn, users.owner(conn).id)) == 2


async def test_checks_and_questions_are_limited_per_day(conn, tg, monkeypatch):
    monkeypatch.setattr(quota, "CHECKS_PER_DAY", 1)
    monkeypatch.setattr(quota, "QUESTIONS_PER_DAY", 1)
    checked, asked = [], []

    async def check_url(cl, url, on_stage=None, *, conn=None, user=None):
        checked.append(url)
        return Outgoing(text="card")

    async def answer(conn_, cl_, user, question, on_stage=None):
        asked.append(question)
        return SimpleNamespace(outcome="answered", html="answer", service=None)

    monkeypatch.setattr(agent, "check_url", check_url)
    monkeypatch.setattr(bot.ask, "answer", answer)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    for _ in range(2):
        await say(conn, tg, 2, "https://acme.test/terms")
    assert len(checked) == 1 and tg.to(2)[-1] == "That's today's limit of 1 documents and links on this shared bot. It resets at midnight UTC."
    for _ in range(2):
        await say(conn, tg, 2, "/ask can they raise my price?")
    assert len(asked) == 1 and tg.to(2)[-1] == "That's today's limit of 1 questions on this shared bot. It resets at midnight UTC."


async def test_a_full_bot_says_so_to_a_newcomer(conn, tg, monkeypatch):
    monkeypatch.setattr(users, "MAX_MEMBERS", 2)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    await say(conn, tg, 3, "/start join-code")
    assert tg.to(3) == ["This Fine Print bot is full. Ask the person who runs it for a spot."] and users.by_chat(conn, 3) is None


MESSAGES_NOTICE = "That's today's limit of 2 messages on this shared bot. It resets at midnight UTC."


async def test_a_member_past_the_daily_message_ceiling_is_told_once_then_ignored(conn, tg, monkeypatch):
    monkeypatch.setattr(quota, "MESSAGES_PER_DAY", 2)
    onboarding(monkeypatch, conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")   # not a member yet: not counted
    member = users.by_chat(conn, 2)
    await say(conn, tg, 2, "/help")
    await say(conn, tg, 2, "/list")
    sent, calls = len(tg.to(2)), len(tg.calls)
    await say(conn, tg, 2, "/watch alpha")       # the third message: only the notice
    assert tg.to(2)[sent:] == [MESSAGES_NOTICE] and agent.services_for(conn, member.id) == []
    await say(conn, tg, 2, "/watch beta")        # after the notice: no reply at all
    assert tg.to(2)[sent:] == [MESSAGES_NOTICE] and agent.services_for(conn, member.id) == []
    assert [c for c in tg.calls[calls:] if c[0] in ("draft", "react", "typing")] == []   # no progress bubble
    await tap(conn, tg, 2, bot.taps.build("w", "gamma"))
    assert MESSAGES_NOTICE in answers(tg) and tg.to(2)[sent:] == [MESSAGES_NOTICE]
    assert agent.services_for(conn, member.id) == []
    owner_sent = len(tg.to(1))
    for _ in range(4):                           # the owner is never counted
        await say(conn, tg, 1, "/list")
    assert len(tg.to(1)) == owner_sent + 4


CL = SimpleNamespace(pinecone=None, ai=None, swarm=None)


def showcase(monkeypatch, name="Spotify"):
    custom = Settings(_env_file=None, showcase_service=name)
    monkeypatch.setattr(bot, "settings", custom)
    monkeypatch.setattr(agent, "settings", custom)


def real_company(conn, opt_outs=(0.9, 0.1), name="Spotify", url="https://www.spotify.com/legal/end-user-agreement/"):
    """Spotify with two material changes: 'Dispute resolution' in March, then 'Pricing' in June."""
    svc = agent.add_service(conn, name, url)
    conn.execute("INSERT INTO snapshots (service_id, taken_at, origin, sha, text) VALUES (?, ?, 'ota', 'a', 't')", (svc.id, db.now()))
    snap = conn.execute("SELECT id FROM snapshots WHERE service_id = ?", (svc.id,)).fetchone()["id"]
    for heading, opt_out, at in (("Dispute resolution", opt_outs[0], "2026-03-03T00:00:00+00:00"),
                                 ("Pricing", opt_outs[1], "2026-06-01T00:00:00+00:00")):
        conn.execute(
            "INSERT INTO changes (service_id, from_snap, to_snap, detected_at, effective_at, heading, kind, before_text, after_text,"
            " material, category, opt_out, severity, favours, summary) VALUES (?, ?, ?, ?, ?, ?, 'modified', 'x', 'y', 0.9, 'arbitration', ?, 2.7, 'company', 's')",
            (svc.id, snap, snap, at, at, heading, opt_out))
    return svc


def demo_tap():
    return Incoming(chat_id=1, kind="tap", data="v1:h:demo", callback_id="cb", message_id=5)


async def test_the_showcase_button_appears_only_when_a_service_is_named(conn, tg, monkeypatch):
    real_company(conn)   # adopted by the owner when the bot is claimed
    showcase(monkeypatch, "")
    assert bot.help_buttons(conn)[0][0][0] != "🎬 See a real alert"
    showcase(monkeypatch)
    await say(conn, tg, 1, "/start owner-code")
    assert bot.help_buttons(conn)[0] == [("🎬 See a real alert", "v1:h:demo")]
    await say(conn, tg, 2, "/start join-code")
    assert "Three things to try:" in tg.to(2)[0] and tg.last(2)["buttons"][0] == [("🎬 See a real alert", "v1:h:demo")]


async def test_see_a_real_alert_opens_the_newest_change_that_offers_an_opt_out(conn, tg, monkeypatch):
    showcase(monkeypatch)
    svc = real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    await bot.handle(conn, CL, tg, demo_tap())
    intro, card = tg.messages[-2], tg.messages[-1]
    assert intro["text"].startswith("This is a real change <b>Spotify</b> made to its terms on 03 Mar 2026.")
    assert "<i>Dispute resolution</i>" in card["text"]
    assert "✉️ Review & Draft Opt-Out" in [label for row in card["buttons"] for label, _ in row]
    assert [s.id for s in agent.services_for(conn, users.owner(conn).id)] == [svc.id]


async def test_see_a_real_alert_falls_back_to_the_newest_material_change(conn, tg, monkeypatch):
    showcase(monkeypatch)
    real_company(conn, opt_outs=(0.1, 0.1))
    await say(conn, tg, 1, "/start owner-code")
    await bot.handle(conn, CL, tg, demo_tap())
    assert "on 01 Jun 2026." in tg.messages[-2]["text"] and "<i>Pricing</i>" in tg.messages[-1]["text"]


async def test_see_a_real_alert_with_nothing_to_show(conn, tg, monkeypatch):
    showcase(monkeypatch)
    await say(conn, tg, 1, "/start owner-code")
    await bot.handle(conn, CL, tg, demo_tap())
    assert tg.to(1)[-1] == "There is no alert to show on this bot yet. Try /watch spotify to start your own list."


async def test_the_welcome_offers_two_things_to_try_without_a_showcase(conn, tg, monkeypatch):
    showcase(monkeypatch, name="")
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    assert "Two things to try:" in tg.to(2)[0] and "See a real alert" not in tg.to(2)[0]
    assert "<i>/watch spotify</i>" in tg.to(2)[0]


async def test_see_a_real_alert_watches_the_service_once_and_matches_its_name_ignoring_case(conn, tg, monkeypatch):
    showcase(monkeypatch, name="sPOTIFY")
    svc = real_company(conn)
    await say(conn, tg, 1, "/start owner-code")   # the owner adopts Spotify, so a newcomer is chat 2
    await say(conn, tg, 2, "/start join-code")
    member = users.by_chat(conn, 2)
    assert agent.services_for(conn, member.id) == []
    for _ in range(2):
        await bot.handle(conn, CL, tg, Incoming(chat_id=2, kind="tap", data="v1:h:demo", callback_id="cb", message_id=5))
    first_intro, first_card, intro, card = tg.to(2)[-4:]
    assert (intro, card) == (first_intro, first_card) and "<i>Dispute resolution</i>" in card
    assert [s.id for s in agent.services_for(conn, member.id)] == [svc.id]
    assert not quota.exhausted(conn, member, "new_service", 1)   # costs none of today's new services


def member_tap(chat=2):
    return Incoming(chat_id=chat, kind="tap", data="v1:h:demo", callback_id="cb", message_id=5)


async def test_see_a_real_alert_never_shows_a_look_alike_the_owner_does_not_watch(conn, tg, monkeypatch):
    showcase(monkeypatch)
    await say(conn, tg, 1, "/start owner-code")
    for chat in (2, 3):
        await say(conn, tg, chat, "/start join-code")
    fake = real_company(conn, name="Spotify", url="https://spotify.pages.dev/terms")   # first, so it keeps the name
    for chat in (2, 3):
        watch(conn, users.by_chat(conn, chat), url=fake.terms_url)
    await bot.handle(conn, CL, tg, member_tap())
    assert tg.to(2)[-1] == bot.NO_SHOWCASE   # the owner watches no Spotify
    real = real_company(conn, name="Spotify", url="https://www.spotify.com/legal/end-user-agreement/")
    conn.execute("UPDATE services SET name = 'SPOTIFY' WHERE id = ?", (real.id,))   # same name, ignoring case
    watch(conn, users.owner(conn), url=real.terms_url)
    found = agent.showcase_change(conn)
    assert found is not None and found[0].id == real.id
    await bot.handle(conn, CL, tg, member_tap(3))
    assert "<b>SPOTIFY</b>" in tg.to(3)[-2]


async def test_the_intro_says_the_service_was_added_to_the_watchlist(conn, tg, monkeypatch):
    showcase(monkeypatch, "Tom & Jerry")
    real_company(conn, name="Tom & Jerry", url="https://tomandjerry.test/terms")   # adopted by the owner
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    await bot.handle(conn, CL, tg, member_tap())
    assert tg.to(2)[-2] == (
        "This is a real change <b>Tom &amp; Jerry</b> made to its terms on 03 Mar 2026. Every button below is real, "
        "and nothing is ever sent without your tap.\n"
        "I've added <b>Tom &amp; Jerry</b> to your watchlist so you'll hear when it changes again; "
        "tap Unwatch on the card to undo that."
    )


async def test_a_second_tap_for_the_same_change_calls_no_provider(conn, tg, monkeypatch):
    showcase(monkeypatch)
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    calls = fake_benchmark_providers(monkeypatch, peers=True)
    cl = SimpleNamespace(pinecone=object(), ai=object(), swarm=None)
    await bot.handle(conn, cl, tg, demo_tap())
    assert calls == ["embed", "severity", "benchmark"]
    await bot.handle(conn, cl, tg, demo_tap())
    assert calls == ["embed", "severity", "benchmark"]
    assert "<i>Dispute resolution</i>" in tg.to(1)[-1] and "📊 More severe than 80%" in tg.to(1)[-1]


async def test_a_showcase_tap_with_no_comparison_asks_again_on_the_next_tap(conn, tg, monkeypatch):
    showcase(monkeypatch)
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    calls = fake_benchmark_providers(monkeypatch, peers=False)
    cl = SimpleNamespace(pinecone=object(), ai=object(), swarm=None)
    await bot.handle(conn, cl, tg, demo_tap())
    assert calls == ["embed", "severity", "benchmark"] and bot.SHOWCASE_BENCHMARKS == {}
    await bot.handle(conn, cl, tg, demo_tap())
    assert calls == ["embed", "severity", "benchmark", "severity", "benchmark"]  # the embedding stays cached
    assert "<i>Dispute resolution</i>" in tg.to(1)[-1]


async def test_a_card_that_cannot_be_built_subscribes_nobody_and_counts_an_error(conn, tg, monkeypatch):
    from tests.test_metrics import counts

    showcase(monkeypatch)
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    member = users.by_chat(conn, 2)
    sent = len(tg.to(2))

    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(agent, "report_for", broken)
    await bot.handle(conn, CL, tg, member_tap())
    assert tg.to(2)[sent:] == ["I couldn't open that alert just now. Try again in a moment."]
    assert agent.services_for(conn, member.id) == []
    assert counts(conn, "tap") == {("help", "error"): 1}


async def test_the_welcome_says_what_the_bot_does_before_the_things_to_try(conn, tg, monkeypatch):
    showcase(monkeypatch)
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    welcome = tg.to(2)[0]
    assert welcome.index("Fine Print</b>, Someone!") < welcome.index("I read the terms you agree to") \
        < welcome.index("Three things to try:") < welcome.index("Documents, links and questions")


async def test_a_showcase_that_fails_after_the_tap_is_answered_says_so_plainly(conn, tg, monkeypatch, caplog):
    showcase(monkeypatch)
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")

    async def broken(*args, **kwargs):
        raise RuntimeError("secret <details>")

    monkeypatch.setattr(agent, "report_for", broken)
    await bot.handle(conn, CL, tg, demo_tap())
    assert tg.to(1)[-1] == "I couldn't open that alert just now. Try again in a moment."
    assert not any("secret" in t for t in tg.to(1))
    assert "RuntimeError" in caplog.text and "secret" not in caplog.text


async def test_the_redline_tap_runs_inside_a_working_bubble(conn, tg, monkeypatch):
    await say(conn, tg, 1, "/start owner-code")

    user_id = conn.execute("SELECT id FROM users WHERE chat_id = 1").fetchone()[0]
    ref = "A" * 22
    bot.advocate.CONTRACTS.put(user_id, object(), 1, key=ref)  # a contract is held, and
    monkeypatch.setattr(bot.advocate, "advocate_ready", lambda cl: True)  # a worker is configured

    async def fake_kit(conn_, cl_, tg_, user, ref, tone, on_stage=None, before_sending=None):
        on_stage("⚖️ The other side's counsel is reading the contract…")
        await asyncio.sleep(0)
        return "ok"

    monkeypatch.setattr(bot.advocate, "redline_kit", fake_kit)
    try:
        await bot.handle(conn, None, tg, Incoming(chat_id=1, kind="tap", data=f"v1:rt:{ref}:b", message_id=5))
    finally:
        bot.advocate.CONTRACTS.pop(user_id, ref)
    assert ("draft", 1, "⚖️ The other side's counsel is reading the contract…") in tg.calls


async def test_the_redline_tap_with_nothing_held_sends_no_draft(conn, tg):
    await say(conn, tg, 1, "/start owner-code")
    await bot.handle(conn, None, tg, Incoming(chat_id=1, kind="tap", data=f"v1:rt:{'A' * 22}:b", message_id=5))
    assert tg.called("draft") == [] and (1, bot.advocate.CONTRACT_GONE) in tg.sent


SHOWCASE_BUTTON = ("🎬 See a real alert", "v1:h:demo")


def all_buttons(message):
    return [b for row in message["buttons"] or [] for b in row]


async def test_a_showcase_with_nothing_to_show_hides_its_button_and_warns_only_the_owner(conn, tg, monkeypatch):
    showcase(monkeypatch, "Spotfy")   # a typo: no service the owner watches has that name
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    welcome, help_ = tg.messages[-2], tg.messages[-1]
    assert "Two things to try:" in welcome["text"] and "See a real alert" not in welcome["text"]
    assert SHOWCASE_BUTTON not in all_buttons(help_)
    await say(conn, tg, 2, "/help")
    assert SHOWCASE_BUTTON not in all_buttons(tg.last(2)) and "FP_SHOWCASE_SERVICE" not in tg.to(2)[-1]
    await say(conn, tg, 1, "/help")
    assert SHOWCASE_BUTTON not in all_buttons(tg.last(1))
    assert tg.to(1)[-1].endswith(
        "\n\n⚠️ FP_SHOWCASE_SERVICE is “Spotfy”, but I have no change of a service you watch by that name to show, "
        "so the “See a real alert” button is hidden.")


async def test_the_owners_warning_escapes_the_showcase_name(conn, tg, monkeypatch):
    showcase(monkeypatch, "<b>Tom & Jerry</b>")
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 1, "/help")
    assert "“&lt;b&gt;Tom &amp; Jerry&lt;/b&gt;”" in tg.to(1)[-1]


async def test_a_showcase_with_something_to_show_has_its_button_for_everyone(conn, tg, monkeypatch):
    showcase(monkeypatch)
    real_company(conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    welcome, help_ = tg.messages[-2], tg.messages[-1]
    assert "Three things to try:" in welcome["text"] and all_buttons(help_)[0] == SHOWCASE_BUTTON
    for chat in (1, 2):
        await say(conn, tg, chat, "/help")
        assert all_buttons(tg.last(chat))[0] == SHOWCASE_BUTTON and "FP_SHOWCASE_SERVICE" not in tg.to(chat)[-1]


async def test_a_pre_answered_tap_refused_at_the_ceiling_is_told_in_the_chat_once(conn, tg, monkeypatch):
    monkeypatch.setattr(quota, "MESSAGES_PER_DAY", 2)
    onboarding(monkeypatch, conn)
    await say(conn, tg, 1, "/start owner-code")
    await say(conn, tg, 2, "/start join-code")
    member = users.by_chat(conn, 2)
    await say(conn, tg, 2, "/help")
    await say(conn, tg, 2, "/list")
    sent = len(tg.to(2))
    slow = Incoming(chat_id=2, kind="tap", data=bot.taps.build("w", "gamma"), callback_id=None, message_id=5)
    await bot.handle(conn, None, tg, slow)   # main.py answered "On it…" and dropped its buttons already
    assert tg.to(2)[sent:] == [MESSAGES_NOTICE] and agent.services_for(conn, member.id) == []
    await bot.handle(conn, None, tg, slow)
    await say(conn, tg, 2, "/watch beta")
    assert tg.to(2)[sent:] == [MESSAGES_NOTICE] and tg.called("answer") == []
