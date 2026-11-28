"""Telegram conversation: the owner, members who joined with the join code, and nobody else.

Each member sees only their own watchlist, deadlines, calendar feed and Wrapped. Anything else
forwarded (a link, a PDF, a screenshot) gets a "before you agree" check.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
from collections.abc import Callable
from urllib.parse import urlparse

from app import (
    advocate,
    agent,
    ask,
    card,
    census,
    feedback,
    inspector,
    judge,
    ledger,
    mail,
    metrics,
    notify,
    playbooks,
    progress,
    quota,
    sprite,
    taps,
    users,
    wrapped,
)
from app.agent import Clients
from app.benchmark import Benchmark
from app.config import settings
from app.db import User
from app.discover import display_name, find_terms_url
from app.outgoing import Answer, Outgoing, as_outgoing
from app.telegram import Buttons, Incoming, Telegram, esc, redact

log = logging.getLogger(__name__)

URL = re.compile(r"https?://\S+")

# The / menu. One table for the menu and for the commands counted by name in the owner's metrics
# (anything else a member types is counted as "other", never stored).
MEMBER_MENU = [
    ("watch", "Watch a service's terms"),
    ("list", "What you're watching"),
    ("ask", "Ask about your terms"),
    ("deadlines", "Your opt-out windows, renewals and calendar link"),
    ("wrapped", "Your year in accepted terms"),
    ("jurisdiction", "Where you live, for local consumer-law notes"),
    ("redline", "Redline kit for the next contract you send"),
    ("radar", "What popular services' terms say today"),
    ("help", "What I can do"),
]
EMAIL_MENU = [("email", "Link your email"), ("verify", "Confirm your email code")]
OWNER_MENU = [
    ("members", "Who has joined"),
    ("stats", "How the bot is running"),
    ("remove", "Remove a member"),
    ("census", "Grade popular services' terms"),
]
COMMANDS = frozenset({"/start", *(f"/{c}" for c, _ in MEMBER_MENU + EMAIL_MENU + OWNER_MENU)})

DESCRIPTION = (
    "Fine Print reads the terms of service you agree to and tells you when something that matters "
    "changes: arbitration, AI training on your data, auto-renewals. Send it a link or a contract to check "
    "before you agree.\n\nThis is a private bot. Ask the person who runs it for a join link."
)
SHORT_DESCRIPTION = "Watches the fine print you agree to. Private: ask the operator for a join link."

HELP_ROWS: Buttons = [
    [("👀 Watch a service", taps.build("h", "watch")), ("📋 My list", taps.build("h", "list"))],
    [("⏰ Deadlines", taps.build("h", "dl")), ("🔎 How checks work", taps.build("h", "how"))],
]
SHOWCASE_BUTTON = ("🎬 See a real alert", taps.build("h", "demo"))
HOW_CHECKS_WORK = (
    "<b>How checks work</b>\n\nSend me a link to terms, a PDF, a screenshot or a photo of a contract. I'll "
    "check it <b>before you agree</b>, with checks that fit the kind of document (a lease, a job offer, an app's "
    "terms): red flags like auto-renewal, arbitration or data sharing, the clauses behind them, and any deadlines "
    "in it (added to your calendar). Where it helps, you can ask for a redline kit with suggested edits."
)
WATCH_PROMPT = "Which service should I watch? Reply with a name, a domain or a link to its terms."
WATCH_PLACEHOLDER = "e.g. notion or youtube.com"
POINTER = (
    "Not sure what you mean. Try one of these, or send me a link or a document to check. "
    "To ask about the terms you watch, use /ask."
)
# Single words that are conversation, not service names.
NOT_SERVICES = frozenset({"hi", "hello", "hey", "thanks", "thank", "thx", "ok", "okay", "yes", "no", "help", "start"})

HELP = """<b>Fine Print</b> watches the fine print you've agreed to.

/watch <i>url, domain or name</i> — watch a service's terms (shows the past year's changes)
/list — what you're watching, with community grades
/ask <i>question</i> — ask about the terms you watch, answered with quotes from them
/deadlines — your opt-out windows, renewals and notice periods, plus your calendar link
/wrapped — your year in accepted terms
/jurisdiction <i>region</i> — where you live (US-CA, US-NY, US-OTHER, EU, UK, IN or an Indian state such as IN-MH), for local consumer-law notes
/redline — then send a lease, job offer or client contract for a tracked-changes redline kit
/radar — what popular services' terms say today; /radar <i>service</i> for one of them
{email}
Send a link or a file (PDF, screenshot, photo) to check it <b>before you agree</b>.
<i>Information, not legal advice.</i>"""

OWNER_HELP = """

<b>Owner</b>
/members — who has joined
/stats — how the bot is running: daily runs, providers, cost and usage
/remove <i>id</i> — remove a member
/census — popular services graded for benchmarks: /census run, /census drop <i>domain</i>, /census restore <i>domain</i>"""

WELCOME = """Welcome to <b>Fine Print</b>, {name}! 👋

I read the terms you agree to and tell you when something that matters changes.

{tries}
{forward}
Documents, links and questions you send are read by AI providers on the operator's accounts; I keep
only the deadlines I extract and your watchlist. I give information, not legal advice."""

TRIES = """{count} things to try:
{showcase}• Tell me what you use, for example <i>/watch spotify</i>.
• Send me a contract, a link or a screenshot before you agree to it."""
TRY_SHOWCASE = "• Tap <b>See a real alert</b> to see a change a real company made, and what I can do about it.\n"
SHOWCASE_INTRO = (
    "This is a real change <b>{name}</b> made to its terms on {effective_at:%d %b %Y}. "
    "Every button below is real, and nothing is ever sent without your tap.\n"
    "I've added <b>{name}</b> to your watchlist so you'll hear when it changes again; "
    "tap Unwatch on the card to undo that."
)
# The showcase card's model and benchmark calls are paid for once per change, not once per tap:
# report_for's per-change caches (embedding vector and benchmark, keyed by change id), shared by every
# tap. A member who watches other services still makes one precedents query on each tap.
SHOWCASE_VECTORS: dict[int, list[float]] = {}
SHOWCASE_BENCHMARKS: dict[int, Benchmark | None] = {}
NO_SHOWCASE = "There is no alert to show on this bot yet. Try /watch spotify to start your own list."
SHOWCASE_HIDDEN = (
    "⚠️ FP_SHOWCASE_SERVICE is “{name}”, but I have no change of a service you watch by that name to show, "
    "so the “See a real alert” button is hidden."
)
# Fixed copy: the tap is already answered, and the exception's text is never shown.
SHOWCASE_FAILED = "I couldn't open that alert just now. Try again in a moment."

PRIVATE = "This is a private Fine Print bot: {hint}."
MESSAGES_LIMIT = quota.MESSAGES_LIMIT
NEW_SERVICES_LIMIT = quota.NEW_SERVICES_LIMIT
CHECKS_LIMIT = quota.CHECKS_LIMIT
QUESTIONS_LIMIT = "That's today's limit of {n} questions on this shared bot. It resets at midnight UTC."

ASK_USAGE = (
    "Ask me about the terms you watch, for example: /ask can Spotify raise my price?\n"
    "Your questions are read by the AI providers and not stored."
)
# Never the exception's text: it could carry the member's question.
ASK_FAILED = "Something went wrong answering that. Please try again."
ASK_RATED = frozenset({"answered", "quotes_only"})


def _email_help() -> str:
    if not settings.agentmail_address:
        return ""
    return f"/email <i>address</i> — link your email, then forward terms emails to {esc(settings.agentmail_address)}\n"


def help_text(user: User) -> str:
    return HELP.format(email=_email_help()) + (OWNER_HELP if user.is_owner else "")


def help_buttons(conn: sqlite3.Connection) -> Buttons:
    """The help buttons, led by "See a real alert" when there is a showcase change to open."""
    return ([[SHOWCASE_BUTTON]] if agent.showcase_change(conn) else []) + HELP_ROWS


def _tries(conn: sqlite3.Connection) -> str:
    if agent.showcase_change(conn):
        return TRIES.format(count="Three", showcase=TRY_SHOWCASE)
    return TRIES.format(count="Two", showcase="")


def _showcase_warning(conn: sqlite3.Connection, user: User) -> str:
    """For the owner's /help: a showcase is named but there is nothing to show, so its button is hidden."""
    name = settings.showcase_service.strip()
    if not user.is_owner or not name or agent.showcase_change(conn):
        return ""
    return "\n\n" + SHOWCASE_HIDDEN.format(name=esc(name))


def _name_for(host: str) -> str:
    return display_name(host)


def member_menu() -> list[tuple[str, str]]:
    return MEMBER_MENU + (EMAIL_MENU if settings.agentmail_address else [])


async def set_owner_menu(tg: Telegram, chat_id: int) -> None:
    """The owner's chat gets its own menu with the owner-only commands. Best-effort."""
    try:
        await tg.set_commands(member_menu() + OWNER_MENU, {"type": "chat", "chat_id": chat_id})
    except Exception as exc:  # noqa: BLE001 — a menu is a convenience; never fail a claim over it
        log.warning("setting the owner's command menu failed: %s", redact(str(exc)))


async def setup(conn: sqlite3.Connection, tg: Telegram) -> None:
    """Publish the description strangers see and the command menus. Best-effort, at startup."""
    steps = [
        ("description", tg.set_description(DESCRIPTION, SHORT_DESCRIPTION)),
        ("member menu", tg.set_commands(member_menu(), {"type": "all_private_chats"})),
    ]
    for what, call in steps:
        try:
            await call
        except Exception as exc:  # noqa: BLE001
            log.warning("bot setup (%s) failed: %s", what, redact(str(exc)))
    owner = users.owner(conn)
    if owner and owner.chat_id:
        await set_owner_menu(tg, owner.chat_id)


async def _send_help(conn: sqlite3.Connection, tg: Telegram, user: User, prefix: str = "") -> None:
    text = prefix + help_text(user) + _showcase_warning(conn, user)
    await tg.send(user.chat_id, text, buttons=help_buttons(conn))


async def _ask_which_service(tg: Telegram, chat: int) -> None:
    await tg.send(chat, WATCH_PROMPT, markup={"force_reply": True, "input_field_placeholder": WATCH_PLACEHOLDER})


def _suggested(text: str) -> str | None:
    """A service name worth offering to watch, if the text is one (greetings are not)."""
    name = taps.suggestion(text)
    return name if name and name.lower() not in NOT_SERVICES else None


async def _suggest_or_point(conn: sqlite3.Connection, tg: Telegram, chat: int, text: str) -> None:
    if name := _suggested(text):
        label = _name_for(name) if "." in name else name.capitalize()
        await tg.send(chat, f"Watch <b>{esc(label)}</b>?",
                      buttons=[[("Yes, watch it", taps.build("w", name)), ("No", taps.build("n"))]])
    else:
        await tg.send(chat, POINTER, buttons=help_buttons(conn))


async def _start(conn: sqlite3.Connection, tg: Telegram, msg: Incoming, arg: str) -> User | None:
    """`/start <code>`: claim ownership or join. Returns the member it produced, if any."""
    owner = users.claim_owner(conn, msg.chat_id, arg, msg.name)
    if owner:
        await set_owner_menu(tg, msg.chat_id)
        await _send_help(conn, tg, owner, "You're the owner of this Fine Print bot.\n\n")
        return owner
    member = users.join_member(conn, arg, chat_id=msg.chat_id, name=msg.name)
    if member:
        forward = (
            f"\nForward terms emails, receipts and contracts to <b>{esc(settings.agentmail_address)}</b> after /email.\n"
            if settings.agentmail_address else ""
        )
        await tg.send(msg.chat_id, WELCOME.format(name=esc(msg.name or "there"), tries=_tries(conn), forward=forward))
        await _send_help(conn, tg, member)
        return member
    if users.is_join_code(arg) and not users.has_room(conn):
        await tg.send(msg.chat_id, users.FULL)
        return None
    hint = "ask the operator for a join link, or for a join code to send after /start"
    await tg.send(msg.chat_id, PRIVATE.format(hint=hint))
    return None


async def _watch(conn: sqlite3.Connection, cl: Clients, tg: Telegram, user: User, arg: str, reply_to: int | None) -> None:
    chat = user.chat_id
    if not arg:
        await _ask_which_service(tg, chat)
        return
    given = arg if arg.startswith("http") else None
    if given and not _may_add(conn, user, given):  # refused before anything is read
        await tg.send(chat, NEW_SERVICES_LIMIT.format(n=quota.NEW_SERVICES_PER_DAY), reply_to=reply_to)
        return
    async with progress.working(tg, chat, reply_to) as w:
        w.stage("Finding the terms page…")
        url = given or await find_terms_url(arg.strip("/ "), cl)
        buttons = None
        if not url:
            messages = [f"I couldn't find a terms page for {esc(arg)}. Send the full URL instead."]
        elif not given and not _may_add(conn, user, url):  # a name: known only once its page is found
            messages = [NEW_SERVICES_LIMIT.format(n=quota.NEW_SERVICES_PER_DAY)]
        else:
            name = _name_for(urlparse(url).hostname or arg)
            if line := _census_line(conn, url):
                try:
                    await tg.send(chat, line)
                except Exception as exc:  # noqa: BLE001 — a lost census line never stops the watch
                    log.warning("census line failed to send: %s", type(exc).__name__)
            svc, reports = await agent.subscribe(conn, cl, user, name, url, on_stage=w.stage)
            buttons = [[agent.unwatch_button(svc)]]
            if reports:
                buttons.insert(0, [("🔎 Open a change", taps.build("cl", str(svc.id)))])
            watching = f"Watching <b>{esc(svc.name)}</b> — {esc(url)}\n{agent.documents_line(conn, svc)}"
            messages: list[str | Outgoing]
            if not reports:
                messages = [f"{watching}\nNo material changes to {esc(svc.name)}'s terms in the past year. I'll check daily."]
            else:
                w.stage("Writing the overview…")
                messages = list(await agent.watch_messages(cl, svc, reports))
                first = as_outgoing(messages[0])
                messages[0] = first.model_copy(update={"text": f"{watching}\n\n{first.text}"})
    await _reply(conn, tg, chat, messages, reply_to, buttons)


def _census_line(conn: sqlite3.Connection, url: str) -> str | None:
    """What the census says of this page's service's own terms today, or None. Only a page on a host the
    service's own documents were read on gets a line (a Google Doc is not Google's terms), and the service
    is named as the census graded it, so the line stays true when the page is another of its documents."""
    domain = census.own_site(conn, url)
    line = census.standing_line(conn, domain) if domain else None
    name = census.graded_name(conn, domain) if line and domain else None
    if not line or name is None:
        return None
    return f"<b>{esc(name)}</b>'s own terms today: {line}\nNow reading a year of its past versions…"


def _may_add(conn: sqlite3.Connection, user: User, url: str) -> bool:
    """Whether `user` may watch `url`: free when someone already watches it, else one of today's new services."""
    return agent.is_onboarded(conn, url) or quota.allowed(conn, user, "new_service", quota.NEW_SERVICES_PER_DAY)


async def _reply(
    conn: sqlite3.Connection, tg: Telegram, chat: int, messages: list[str | Outgoing], reply_to: int | None,
    buttons: Buttons | None = None,
) -> None:
    """A finished answer: new messages (so the member is notified), the first threaded under theirs.

    Each message keeps its own buttons; `buttons` are added to the last one, and a rated message gets
    its 👍/👎 row below them.
    """
    outgoing = [as_outgoing(m) for m in messages]
    for i, out in enumerate(outgoing):
        rows = out.buttons + (buttons or []) if i == len(outgoing) - 1 else out.buttons
        rows = feedback.with_rating(conn, rows, out.rate)
        await tg.send(chat, out.text, reply_to=reply_to if i == 0 else None, buttons=rows or None)


def _watch_offer(name: str) -> Buttons | None:
    """The "Watch X?" suggestion's buttons for a service an answer named, or none if they can't carry it."""
    try:
        return [[("Yes, watch it", taps.build("w", name)), ("No", taps.build("n"))]]
    except ValueError:
        return None


async def _ask(conn: sqlite3.Connection, cl: Clients, tg: Telegram, user: User, question: str, reply_to: int | None) -> str:
    """Answer a question about the member's watched terms; returns the metric outcome."""
    chat = user.chat_id
    if not question:
        await tg.send(chat, ASK_USAGE)
        return "ok"
    if not quota.allowed(conn, user, "question", quota.QUESTIONS_PER_DAY):
        await tg.send(chat, QUESTIONS_LIMIT.format(n=quota.QUESTIONS_PER_DAY), reply_to=reply_to)
        return "ok"
    async with progress.working(tg, chat, reply_to) as w:
        result = await ask.answer(conn, cl, user, question, on_stage=w.stage)
        w.failed = result.outcome == "error"  # answer() reports failures instead of raising
    rate = (
        Answer(kind="ask", model=settings.agent_model, prompt_version=ask.PROMPT_VERSION, quotes_ok=True)
        if result.outcome in ASK_RATED else None
    )
    buttons = _watch_offer(result.service) if result.outcome == "not_watching" else None
    await _reply(conn, tg, chat, [Outgoing(text=result.html, rate=rate)], reply_to, buttons)
    return "ok" if result.outcome == "answered" else result.outcome


async def _list(conn: sqlite3.Connection, tg: Telegram, user: User) -> None:
    services = agent.services_for(conn, user.id)
    lines = [
        f"• <b>{esc(s.name)}</b> {f'[{s.tosdr_grade}]' if s.tosdr_grade else ''} — {esc(s.terms_url)}"
        for s in services
    ]
    await tg.send(
        user.chat_id, "\n".join(lines) or "Not watching anything yet. Try /watch youtube.com",
        buttons=[[agent.unwatch_button(s)] for s in services],
    )


async def _deadlines(conn: sqlite3.Connection, tg: Telegram, user: User) -> None:
    entries = ledger.upcoming(conn, user.id)
    lines = [f"⏰ <b>{e.due_on:%d %b %Y}</b>: {esc(e.title)}" for e in entries]
    feed = (
        f"\n\nYour private calendar feed (subscribe in any calendar app):\n"
        f"{esc(settings.public_url)}/calendar.ics?token={user.calendar_token}"
        if settings.public_url else ""
    )
    await tg.send(user.chat_id, ("\n".join(lines) or "No upcoming deadlines.") + feed)


async def _members(conn: sqlite3.Connection, tg: Telegram, user: User) -> None:
    lines = [
        f"{'👑' if m.is_owner else '•'} <code>{m.id}</code> {esc(m.label)}"
        f"{' · ' + esc(m.email) if m.email and m.chat_id else ''} · joined {m.joined_at:%d %b}"
        for m in users.members(conn)
    ]
    await tg.send(user.chat_id, "<b>Members</b>\n" + "\n".join(lines))


async def _remove(conn: sqlite3.Connection, tg: Telegram, user: User, arg: str) -> None:
    if not arg.isdigit():
        await tg.send(user.chat_id, "Usage: /remove <i>id</i> (see /members)")
        return
    ok = users.remove(conn, int(arg))
    await tg.send(user.chat_id, f"Removed member {arg}." if ok else f"No member {esc(arg)} to remove.")


CENSUS_USAGE = "Usage: /census, /census run, /census drop <domain>, or /census restore <domain>."
CENSUS_BUSY = "A census run is going. {} it when the run has finished."
CENSUS_NAMED = 10  # failed documents named in the finished message; the rest are counted

# The census run going in the background, kept so it is not collected and so only one runs at a time.
census_task: asyncio.Task[None] | None = None


def _census_finished(summary: census.RunSummary) -> str:
    failed = f"{len(summary.failed)} failed"
    if summary.failed:
        named = ", ".join(esc(f) for f in summary.failed[:CENSUS_NAMED])
        more = len(summary.failed) - CENSUS_NAMED
        failed += f" ({named}{f' and {more} more' if more > 0 else ''})"
    text = (f"Census finished: {summary.graded} documents graded, {summary.unchanged} unchanged, {failed}, "
            f"{summary.published} clauses published.")
    if summary.skipped:
        text += f" {summary.skipped} dropped service{'s' if summary.skipped != 1 else ''} skipped."
    return text


async def _run_census(conn: sqlite3.Connection, cl: Clients, tg: Telegram, chat: int) -> None:
    """The whole run, holding the Sprite awake (the hold is refreshed until the run ends) and reporting to
    the owner's chat. Never raises: a run that stops is reported by its exception type only."""
    async def notify(text: str) -> None:
        await tg.send(chat, text)

    try:
        async with sprite.stay_awake("census", expire="10m"):
            summary = await census.run(conn, cl, census.SEEDS, notify=notify)
        text = _census_finished(summary)
    except Exception as exc:  # noqa: BLE001 — the bot stays up; the owner is told which kind of failure
        log.error("census run stopped: %s", type(exc).__name__)
        text = f"Census stopped: {type(exc).__name__}."
    try:
        await tg.send(chat, text)
    except Exception as exc:  # noqa: BLE001
        log.error("census report failed: %s", type(exc).__name__)


async def _census_drop(conn: sqlite3.Connection, cl: Clients | None, tg: Telegram, chat: int, typed: str) -> None:
    """Withdraw a domain's clauses from benchmarks, then delete its rows and remember the drop, so later
    runs skip it; nothing is deleted or remembered unless every published clause was withdrawn. A listed
    service with nothing graded yet is remembered too, so the next run does not grade what the owner dropped."""
    domain = census.site(typed.lower())
    rows = census.stored(conn, domain)
    if not rows:
        listed = any(census.site(seed.terms) == domain for seed in census.SEEDS)
        if listed and domain not in census.dropped(conn):
            census.remember_drop(conn, domain)
            await tg.send(chat, f"Nothing in the census for {esc(domain)} yet, so nothing was removed. Later runs "
                                f"will skip it until /census restore {esc(domain)}.")
        else:
            await tg.send(chat, f"Nothing in the census for {esc(domain)}.")
        return
    withdrawn = 0
    pinecone = cl.pinecone if cl is not None else None
    if pinecone is not None:
        located = [r for r in rows if r.clause is not None and r.severity is not None]
        withdrawn = await census.unpublish(pinecone, located) if located else 0
        if withdrawn < len(located):
            await tg.send(chat, f"Couldn't withdraw every clause for {esc(domain)} from benchmarks, so nothing "
                                "was dropped. Try again.")
            return
    removed = census.drop(conn, domain)
    census.remember_drop(conn, domain)
    await tg.send(chat, f"Dropped {esc(domain)}: {len(removed)} rows removed, {withdrawn} clauses withdrawn "
                        "from benchmarks.")


async def _census(conn: sqlite3.Connection, cl: Clients, tg: Telegram, user: User, arg: str) -> None:
    global census_task
    chat = user.chat_id
    sub, _, rest = arg.partition(" ")
    sub, rest = sub.lower(), rest.strip()
    if not arg:
        st, listed = census.status(conn), len(census.SEEDS)
        if st.graded_at is None:
            await tg.send(chat, f"Census: {listed} services listed, none graded yet. Send /census run to start.")
        else:
            await tg.send(chat, f"Census: {listed} services listed, {st.services} graded ({st.documents} documents),"
                                f" last graded {st.graded_at:%d %b %Y}.")
    elif sub == "run" and not rest:
        if census_task is not None and not census_task.done():
            await tg.send(chat, "A census run is already going.")
            return
        census_task = asyncio.create_task(_run_census(conn, cl, tg, chat))
        skip = census.dropped(conn)
        listed = sum(census.site(seed.terms) not in skip for seed in census.SEEDS[:census.MAX_SERVICES])
        await tg.send(chat, f"Census started: {listed} services. I'll report as it goes.")
    elif sub in ("drop", "restore") and rest and " " not in rest:
        if census_task is not None and not census_task.done():
            await tg.send(chat, CENSUS_BUSY.format(sub.capitalize()))
            return
        if sub == "drop":
            await _census_drop(conn, cl, tg, chat, rest)
            return
        domain = census.site(rest.lower())
        if census.forget_drop(conn, domain):
            await tg.send(chat, f"Restored {esc(domain)}. The next /census run will grade it.")
        else:
            await tg.send(chat, f"{esc(domain)} was not dropped.")
    else:
        await tg.send(chat, esc(CENSUS_USAGE))


RADAR_ECHO_CHARS = 60  # how much of a typed service name is named back


async def _radar(conn: sqlite3.Connection, tg: Telegram, chat: int, arg: str) -> None:
    """`/radar`: the census's shares; `/radar <service>`: one service's standing flags."""
    if not arg:
        out = census.radar(conn)
    elif (card := census.service_card(conn, arg)) is not None:
        out = card
    else:
        typed = arg[:RADAR_ECHO_CHARS]
        out = Outgoing(text=f"{esc(typed[:1].upper() + typed[1:])} isn't in the census. /radar shows what is.")
    await tg.send(chat, out.text, buttons=out.buttons or None)


VERIFY_REPLIES = {
    "ok": "✅ Linked {email}. Forward terms emails, receipts and contracts to {inbox} and I'll reply here and by email.",
    "wrong": "That code isn't right. Check the email and try /verify again.",
    "expired": "That code has expired. Send /email again for a new one.",
    "none": "There's no email waiting to be verified. Start with /email you@example.com",
    "too_many": "Too many wrong codes. Send /email again for a new one.",
    "in_use": "That address was just linked to another member, so I can't link it to you.",
    "locked": "Too many wrong codes. Email linking is paused for 24 hours.",
    "full": users.FULL,
}


async def _email(conn: sqlite3.Connection, cl: Clients | None, tg: Telegram, user: User, arg: str) -> None:
    if cl is None or cl.mail is None or not settings.agentmail_address:
        await tg.send(user.chat_id, "Email isn't set up on this bot yet.")
        return
    try:
        code = users.start_email_link(conn, user, arg)
    except users.RateLimited as exc:
        await tg.send(user.chat_id, f"Not now: {esc(str(exc))}.")
        return
    except users.EmailInUse:
        await tg.send(user.chat_id, "That address is already linked to another member.")
        return
    except ValueError:
        await tg.send(user.chat_id, "Usage: /email you@example.com")
        return
    address = arg.strip().lower()
    await mail.send(
        cl.mail, address, "Your Fine Print code",
        f"Your Fine Print code is {code}.\n\nSend /verify {code} to the bot within 15 minutes to link this address. "
        "If you didn't ask for this, ignore this email.",
    )
    await tg.send(user.chat_id, f"I've emailed a 6-digit code to {esc(address)}. Send /verify <i>code</i> here.")


async def _verify(conn: sqlite3.Connection, tg: Telegram, user: User, arg: str) -> None:
    pending = users.by_id(conn, user.id)
    result = users.verify_email(conn, user, arg)
    text = VERIFY_REPLIES[result].format(
        email=esc(pending.email_pending or "") if pending else "", inbox=esc(settings.agentmail_address)
    )
    await tg.send(user.chat_id, text)


def _jurisdiction_codes() -> str:
    main = "\n".join(
        f"<code>{code}</code> — {esc(where)}"
        for code, where in playbooks.JURISDICTIONS.items() if code not in playbooks.INDIA_STATES
    )
    states = ", ".join(f"<code>{code}</code> {esc(name)}" for code, name in playbooks.INDIA_STATES.items())
    return f"{main}\n\nIndian states and union territories (India-wide rules apply): {states}"


async def _jurisdiction(conn: sqlite3.Connection, tg: Telegram, user: User, arg: str) -> None:
    """`/jurisdiction [code|clear]`: where the member lives, for statutory notes on their checks."""
    usage = f"Send /jurisdiction <i>code</i>, or /jurisdiction clear. Supported codes:\n{_jurisdiction_codes()}"
    if not arg:
        now_set = (
            f"Your jurisdiction is <b>{esc(user.jurisdiction)}</b> ({esc(playbooks.JURISDICTIONS[user.jurisdiction])})."
            if user.jurisdiction in playbooks.JURISDICTIONS else "You haven't set a jurisdiction."
        )
        await tg.send(user.chat_id, f"{now_set}\n\n{usage}")
        return
    try:
        code = users.set_jurisdiction(conn, user, arg)
    except ValueError:
        await tg.send(user.chat_id, f"I don't know the jurisdiction {esc(arg[:40])}. {usage}")
        return
    if code is None:
        await tg.send(user.chat_id, "Cleared your jurisdiction. Checks will skip statutory notes.")
        return
    await tg.send(
        user.chat_id,
        f"Saved <b>{esc(code)}</b>. Future checks will include statutory notes for "
        f"{esc(playbooks.JURISDICTIONS[code])} where a known rule applies.\n<i>Information, not legal advice.</i>",
    )


# --- Button taps ---------------------------------------------------------------------------------

PRIVATE_TAP = "This is a private Fine Print bot. Ask the operator for a join link."
STALE_TAP = "That button no longer works."
TAP_FAILED = "Something went wrong. Please try again."


class _Tap:
    """One tap being handled: answers the callback exactly once (Telegram shows a spinner until then)."""

    def __init__(self, tg: Telegram, msg: Incoming) -> None:
        self.tg, self.msg = tg, msg
        self.answered = msg.callback_id is None  # a slow tap is answered before it queues
        self.answered_here = False  # this handler answered it (a slow tap's early answer is not counted)

    async def answer(self, text: str = "", alert: bool = False) -> None:
        if self.answered:
            return
        self.answered = True
        self.answered_here = True
        try:
            await self.tg.answer_callback(self.msg.callback_id or "", text, alert)
        except Exception as exc:  # noqa: BLE001 — an expired callback must not fail the tap's work
            log.info("answering a tap failed: %s", type(exc).__name__)

    async def swap(self, new: tuple[str, str] | None) -> None:
        """Replace the tapped button (found by its data) with `new`, or remove it, keeping the other buttons.

        Telegram sends the message's current buttons with each tap; an old message may arrive without
        them, and then there is nothing to update.
        """
        await self.replace(lambda button: button[1] == self.msg.data, [new] if new else [])

    async def replace(self, match: Callable[[tuple[str, str]], bool], new: list[tuple[str, str]]) -> None:
        """Replace the matching buttons with `new` (placed where the first match was), keeping the rest."""
        rows: Buttons = []
        placed = False
        for row in self.msg.buttons:
            out: list[tuple[str, str]] = []
            for button in row:
                if not match(button):
                    out.append(button)
                elif not placed:
                    out.extend(new)
                    placed = True
            if out:
                rows.append(out)
        if self.msg.message_id and placed and rows != self.msg.buttons:  # Telegram refuses no-op edits
            try:
                await self.tg.edit_buttons(self.msg.chat_id, self.msg.message_id, rows)
            except Exception as exc:  # noqa: BLE001
                log.info("updating buttons failed: %s", type(exc).__name__)

    async def drop_buttons(self) -> None:
        """Remove the tapped message's buttons, unless it has none (already removed, or too old to tell)."""
        if self.msg.message_id and self.msg.buttons:
            try:
                await self.tg.edit_buttons(self.msg.chat_id, self.msg.message_id, None)
            except Exception as exc:  # noqa: BLE001
                log.info("removing buttons failed: %s", type(exc).__name__)


def _rating_of(token: str) -> Callable[[tuple[str, str]], bool]:
    """Matches an answer's rating buttons (👍/👎 or reasons) by its token."""
    return lambda button: button[1].startswith((f"v1:fb:{token}:", f"v1:fr:{token}:"))


async def handle_tap(conn: sqlite3.Connection, cl: Clients, tg: Telegram, msg: Incoming) -> None:
    t = _Tap(tg, msg)
    tap = taps.parse(msg.data)
    outcome = "ok"
    user = users.active(users.by_chat(conn, msg.chat_id))
    # A slow tap was answered ("On it…") before it queued, so its refusal goes to the chat, once a day.
    if user is not None and (gate := quota.ceiling(conn, user, tell=t.answered)) != "ok":
        if not t.answered:
            await t.answer(MESSAGES_LIMIT.format(n=quota.MESSAGES_PER_DAY))
        elif gate == "tell":
            await tg.send(msg.chat_id, MESSAGES_LIMIT.format(n=quota.MESSAGES_PER_DAY))
        return
    try:
        if user is None:
            await t.answer(PRIVATE_TAP, alert=True)
            return
        if tap is None:
            await t.answer(STALE_TAP)
            return
        outcome = await _dispatch(conn, cl, tg, t, user, tap) or "ok"
    except Exception as exc:  # noqa: BLE001
        outcome = "error"
        log.error("handling tap failed: %s", redact(f"{type(exc).__name__}: {exc}"))
        answered_before = t.answered_here  # its toast ("Opening…") is gone, and promised more
        await t.answer(TAP_FAILED)
        if tap and tap.action in taps.SLOW:  # its "On it…" toast is gone; say so in the chat
            await tg.send(msg.chat_id, f"Something went wrong: {esc(redact(str(exc))[:300])}")
        elif answered_before:
            try:
                await tg.send(msg.chat_id, TAP_FAILED)
            except Exception as send_exc:  # noqa: BLE001 — the failure is logged above either way
                log.info("telling the member a tap failed failed: %s", type(send_exc).__name__)
    finally:
        await t.answer()
        if user is not None:
            name = taps.METRIC.get(tap.action) if tap else "unknown"
            if name:
                metrics.count(conn, "tap", name, outcome)


async def _dispatch(
    conn: sqlite3.Connection, cl: Clients, tg: Telegram, t: _Tap, user: User, tap: taps.Tap
) -> str | None:
    """Do what a tap asks. Returns the tap's metric outcome when it is not simply "ok"."""
    match tap:
        case taps.Tap("h", "list"):
            await t.answer()
            await _list(conn, tg, user)
        case taps.Tap("h", "dl"):
            await t.answer()
            await _deadlines(conn, tg, user)
        case taps.Tap("h", "how"):
            await t.answer()
            await tg.send(user.chat_id, HOW_CHECKS_WORK)
        case taps.Tap("h", "watch"):
            await t.answer()
            await _ask_which_service(tg, user.chat_id)
        case taps.Tap("h", "demo"):
            await t.answer()
            return await _showcase(conn, cl, tg, user)
        case taps.Tap("w", name):
            await t.answer("On it…")
            await t.drop_buttons()  # one tap, one /watch
            await _watch(conn, cl, tg, user, name, t.msg.message_id)
        case taps.Tap("n"):
            await t.drop_buttons()
            await t.answer("OK")
        case taps.Tap("fb", token, choice):
            vote: feedback.Vote = "up" if choice == "u" else "down"
            if not feedback.vote(conn, token, vote):
                await t.answer("This answer can't be rated any more.")
                return
            if vote == "up":
                await t.answer("Thanks!")
                await t.replace(_rating_of(token), feedback.thanks_row())
            else:
                await t.answer("Thanks. What was wrong? (optional)")
                await t.replace(_rating_of(token), feedback.reason_row(token))
        case taps.Tap("fr", token, code):
            if not feedback.reason(conn, token, taps.REASONS[code]):
                await t.answer("This answer can't be rated any more.")
                return
            await t.answer("Thanks, noted.")
            await t.replace(_rating_of(token), feedback.thanks_row())
        case taps.Tap("k"):
            await t.answer("Already noted. Thanks!")
        case taps.Tap("fx", flag):
            await t.answer(judge.FLAG_EXPLANATIONS[flag], alert=True)
        case taps.Tap("u", service_id):
            svc = agent.unsubscribe(conn, user, int(service_id))
            if svc is None:
                await t.answer("You're not watching that, so nothing changed.")
                return
            await t.answer(f"Stopped watching {svc.name}")
            await t.swap(agent.undo_button(svc))
        case taps.Tap("r", service_id):
            svc = agent.resubscribe(conn, user, int(service_id))
            if svc is None:
                await t.answer("That service can't be restored.")
                return
            await t.answer(f"Watching {svc.name} again")
            await t.swap(agent.unwatch_button(svc))
        case taps.Tap("oc", change_id):
            await t.answer("On it…")
            await _send_reply(tg, user.chat_id, await advocate.draft_change(conn, cl, user, int(change_id)))
        case taps.Tap("od", ref):
            await t.answer()
            await _send_reply(tg, user.chat_id, advocate.draft_offer(conn, user, ref))
        case taps.Tap("oa", secret):
            await t.answer("Sending…")
            await t.drop_buttons()  # one approval, one dispatch (the token is single-use anyway)
            await advocate.approve(conn, cl, tg, user, secret)
        case taps.Tap("ox", secret):
            await t.drop_buttons()
            await t.answer("Cancelled. Nothing was sent." if advocate.cancel(conn, user, secret) else "Nothing to cancel.")
        case taps.Tap("rk", ref):
            await t.answer()
            if advocate.CONTRACTS.get(user.id, ref) is None:
                await tg.send(user.chat_id, advocate.CONTRACT_GONE)
                return
            await t.swap(None)
            await tg.send(user.chat_id, "Which tone should the redline and the negotiation email take?",
                          buttons=advocate.tone_buttons(ref))
        case taps.Tap("rf", flag):
            if not any(s.flag == flag for s in census.shares(conn)):
                await t.answer(STALE_TAP)
                return
            await t.answer()
            await tg.send(user.chat_id, census.flag_card(conn, flag))
        case taps.Tap("rt", ref, tone):
            await t.answer("On it…")
            await t.drop_buttons()
            if advocate.CONTRACTS.get(user.id, ref) is None or not advocate.advocate_ready(cl):
                await advocate.redline_kit(conn, cl, tg, user, ref, tone)  # sends the refusal; no bubble
                return
            await tg.send(user.chat_id, f"Building your {advocate.TONE_LABELS[tone]} redline kit on the Advocate. "
                                        "This can take a minute or two.")
            async with progress.working(tg, user.chat_id, None) as w:
                outcome = await advocate.redline_kit(conn, cl, tg, user, ref, tone, on_stage=w.stage, before_sending=w.quiet)
                w.failed = outcome != "ok"
        case taps.Tap("cd" | "ch" as action, change_id):
            found = inspector.watched_change(conn, user, int(change_id))
            if found is None:
                await t.answer(STALE_TAP)
                return
            await t.answer()
            show = inspector.diff_message if action == "cd" else inspector.how_checked
            await tg.send(user.chat_id, show(conn, *found))
        case taps.Tap("co", change_id):
            if inspector.watched_change(conn, user, int(change_id)) is None:
                await t.answer(STALE_TAP)
                return
            await t.answer("Opening…")
            card = await inspector.full_card(conn, cl, user, int(change_id))
            if card is not None:  # None only if the member unwatched in the meantime
                await notify.send_outgoing(conn, tg, user.chat_id, card)
        case taps.Tap("cl", service_id):
            listing = inspector.change_list(conn, user, int(service_id))
            if listing is None:
                await t.answer(STALE_TAP)
                return
            await t.answer()
            await notify.send_outgoing(conn, tg, user.chat_id, listing)
        case _:
            await t.answer(STALE_TAP)


async def _showcase(conn: sqlite3.Connection, cl: Clients, tg: Telegram, user: User) -> str:
    """The "See a real alert" tap: one of the owner's showcase service's stored changes, rendered by the
    same code as a live alert, and that service on the member's watchlist. No page is fetched and the
    change is not re-judged. Returns the tap's metric outcome.

    The card is built before anything happens, so a failure leaves the member's watchlist alone. The tap
    is already answered, so a failure is said in the chat with fixed copy."""
    try:
        found = agent.showcase_change(conn)
        if found is None:
            await tg.send(user.chat_id, NO_SHOWCASE)
            return "ok"
        svc, change = found
        try:
            report = await agent.report_for(conn, cl, change, svc, user, SHOWCASE_VECTORS, SHOWCASE_BENCHMARKS)
        finally:
            # No comparison yet (a failure, or too few peers before the census): ask again on the next tap.
            if change.id in SHOWCASE_BENCHMARKS and SHOWCASE_BENCHMARKS[change.id] is None:
                del SHOWCASE_BENCHMARKS[change.id]
        card = agent.alert(report, svc)
        agent.watch_existing(conn, user, svc)
        await tg.send(user.chat_id, SHOWCASE_INTRO.format(name=esc(svc.name), effective_at=change.effective_at))
        await notify.send_outgoing(conn, tg, user.chat_id, card)
    except Exception as exc:  # noqa: BLE001
        log.error("showing the showcase alert failed: %s", type(exc).__name__)
        await tg.send(user.chat_id, SHOWCASE_FAILED)
        return "error"
    return "ok"


async def _send_reply(tg: Telegram, chat: int, reply: advocate.Reply) -> None:
    """A counter-measure reply: text with its buttons, or a force-reply prompt for missing details."""
    if reply.ask:
        await tg.send(chat, esc(reply.text), markup={"force_reply": True, "input_field_placeholder": "Field: value"})
    else:
        await tg.send(chat, reply.text, buttons=reply.buttons)


NOTHING_TO_WRAP = "You're not watching anything yet, so there is no year to wrap up. Try /watch spotify."


async def _wrapped(
    conn: sqlite3.Connection, cl: Clients, tg: Telegram, user: User, chat: int, reply_to: int | None
) -> None:
    """The year in review: the Agreed Wrapped card, then the written dissent.

    A card that cannot be drawn or sent is logged by type and skipped; the text still goes out. So is
    a card of zeros, when none of the member's services has any stored text."""
    if not agent.services_for(conn, user.id):
        await tg.send(chat, NOTHING_TO_WRAP)
        return
    year, picture = 0, None
    async with progress.working(tg, chat, reply_to) as w:
        w.stage("Looking back over your year…")
        try:
            numbers = wrapped.stats(conn, user)
            if numbers.words:
                year, picture = numbers.year, await asyncio.to_thread(card.render, numbers)
        except Exception as exc:  # noqa: BLE001
            log.warning("drawing the Wrapped card failed: %s", type(exc).__name__)
        text = await agent.wrapped(conn, cl, user)
    if picture is not None:
        try:
            await tg.send_photo(chat, f"agreed-wrapped-{year}.png", picture, caption=f"<b>Agreed Wrapped {year}</b>")
        except Exception as exc:  # noqa: BLE001
            log.warning("sending the Wrapped card failed: %s", type(exc).__name__)
    await _reply(conn, tg, chat, [text], reply_to)


async def handle(conn: sqlite3.Connection, cl: Clients, tg: Telegram, msg: Incoming) -> None:
    if msg.kind == "tap":
        await handle_tap(conn, cl, tg, msg)
        return
    cmd, _, arg = msg.text.strip().partition(" ")
    cmd, arg = cmd.lower().split("@")[0], arg.strip()

    user = users.active(users.by_chat(conn, msg.chat_id))
    if user is not None and (gate := quota.ceiling(conn, user)) != "ok":
        if gate == "tell":
            await tg.send(msg.chat_id, MESSAGES_LIMIT.format(n=quota.MESSAGES_PER_DAY))
        return
    if cmd == "/start" and (user is None or arg):
        if user is None:
            metrics.count(conn, "command", "/start")
            await _start(conn, tg, msg, arg)
            return
        # An existing member re-sending a code: maybe the owner claim; otherwise just show help.
        if arg and users.claim_owner(conn, msg.chat_id, arg, msg.name):
            user = users.by_chat(conn, msg.chat_id)
            await set_owner_menu(tg, msg.chat_id)
    if user is None:
        log.info("ignoring chat %s (not a member)", msg.chat_id)
        return
    users.set_name(conn, user, msg.name)
    chat = msg.chat_id
    if msg.reply_to_text == WATCH_PROMPT and msg.text.strip() and not msg.text.startswith("/") and not msg.file_id:
        cmd, arg = "/watch", msg.text.strip()
    if (msg.reply_to_text or "").startswith(advocate.FIELDS_HEAD) and msg.text.strip() and not msg.text.startswith("/") and not msg.file_id:
        # Details for a drafted opt-out notice: held in RAM with the draft, never logged or counted by value.
        reply = advocate.answer_fields(conn, user, msg.text)
        metrics.count(conn, "command", "opt_out_fields", "ok" if reply else "error")
        await _send_reply(tg, chat, reply or advocate.Reply("That opt-out draft has expired. Tap Review & Draft Opt-Out again."))
        return
    question = ""
    if msg.file_id:
        used = "check:file"
    elif cmd in COMMANDS:
        used = cmd
        question = arg if cmd == "/ask" else ""
    elif URL.search(msg.text):
        used = "check:url"
    elif _suggested(msg.text) is None and ask.is_question(msg.text):
        used, question = "/ask", msg.text.strip()
    else:
        used = "other"
    outcome = "ok"

    try:
        if used in ("check:file", "check:url") and not quota.allowed(conn, user, "check", quota.CHECKS_PER_DAY):
            await tg.send(chat, CHECKS_LIMIT.format(n=quota.CHECKS_PER_DAY), reply_to=msg.message_id)
            return
        if msg.file_id:
            async with progress.working(tg, chat, msg.message_id) as w:
                w.stage("Downloading…")
                name, content = await tg.download(msg.file_id)
                card = await agent.intake_file(conn, cl, user, msg.file_name or name, content, on_stage=w.stage)
            await _reply(conn, tg, chat, [card], msg.message_id)
            return

        if cmd in ("/start", "/help"):
            await _send_help(conn, tg, user)
        elif cmd == "/watch":
            await _watch(conn, cl, tg, user, arg, msg.message_id)
        elif used == "/ask":
            outcome = await _ask(conn, cl, tg, user, question, msg.message_id)
        elif cmd == "/list":
            await _list(conn, tg, user)
        elif cmd == "/deadlines":
            await _deadlines(conn, tg, user)
        elif cmd == "/email":
            await _email(conn, cl, tg, user, arg)
        elif cmd == "/verify":
            await _verify(conn, tg, user, arg)
        elif cmd == "/jurisdiction":
            await _jurisdiction(conn, tg, user, arg)
        elif cmd == "/radar":
            await _radar(conn, tg, chat, arg)
        elif cmd == "/redline":
            advocate.arm_redline(user)
            await tg.send(chat, advocate.REDLINE_ARMED)
        elif cmd == "/wrapped":
            await _wrapped(conn, cl, tg, user, chat, msg.message_id)
        elif cmd in ("/members", "/remove", "/stats", "/census"):
            if not user.is_owner:
                await tg.send(chat, "That command is owner-only.")
            elif cmd == "/members":
                await _members(conn, tg, user)
            elif cmd == "/stats":
                await tg.send(chat, metrics.report(conn))
            elif cmd == "/census":
                await _census(conn, cl, tg, user, arg)
            else:
                await _remove(conn, tg, user, arg)
        elif m := URL.search(msg.text):
            async with progress.working(tg, chat, msg.message_id) as w:
                card = await agent.check_url(cl, m.group(0), on_stage=w.stage, conn=conn, user=user)
            await _reply(conn, tg, chat, [card], msg.message_id)
        else:
            await _suggest_or_point(conn, tg, chat, msg.text)
    except Exception as exc:  # noqa: BLE001
        outcome = "error"
        if used == "/ask":  # the exception's text could carry the question: log and show neither
            log.error("answering a question failed: %s", type(exc).__name__)
            await tg.send(chat, ASK_FAILED)
        else:
            log.error("handling message failed: %s", redact(f"{type(exc).__name__}: {exc}"))
            await tg.send(chat, f"Something went wrong: {esc(redact(str(exc))[:300])}")
    finally:
        metrics.count(conn, "command", used, outcome)
