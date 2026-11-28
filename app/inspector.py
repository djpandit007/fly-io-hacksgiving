"""The inspector: what a change alert's two buttons show — the word diff, and how the change was checked —
and a watcher's way back to any past material change, opened as the full card a live alert would be.

The diff and how-checked messages are built only from what is stored (no provider call). Everything
here is for a member who watches the change's service.
"""

from __future__ import annotations

import html
import sqlite3
from datetime import UTC, datetime

from app import agent, judge, taps
from app.agent import Clients
from app.benchmark import Benchmark
from app.config import settings
from app.db import Change, Service, Snapshot, User, one
from app.outgoing import Outgoing
from app.telegram import MAX_LEN, esc
from app.watch import redline_html

DIFF_LIMIT = 3200      # characters of redline in a diff message, at most
NAME_CHARS = 200       # a service name or heading longer than this is cut before escaping
DIFF_LEGEND = "<i><s>Struck through</s> was removed; <b>bold</b> was added.</i>"
FAVOURS = {"company": "the company", "consumer": "you", "neutral": "neither side"}
LIST_CHANGES = 10      # past changes offered as buttons, newest first
LABEL_CHARS = 40       # a change button's label, at most
# A reopened change's embedding and peer benchmark, by change id: both come from the change alone (never
# the member), so a second tap on the same change makes no embedding, clause-severity or benchmark call.
CARD_VECTORS: dict[int, list[float]] = {}
CARD_BENCHMARKS: dict[int, Benchmark | None] = {}


def watched_change(conn: sqlite3.Connection, user: User, change_id: int) -> tuple[Change, Service] | None:
    """The change and its service, or None unless `user` watches that service."""
    change = one(Change, conn.execute(
        """SELECT c.* FROM changes c
           JOIN services s ON s.id = c.service_id
           JOIN subscriptions x ON x.service_id = s.id AND x.user_id = ?
           WHERE c.id = ?""",
        (user.id, change_id),
    ))
    if change is None:
        return None
    svc = one(Service, conn.execute("SELECT * FROM services WHERE id = ?", (change.service_id,)))
    assert svc
    return change, svc


def diff_message(conn: sqlite3.Connection, change: Change, svc: Service) -> str:
    """The change's word diff (Telegram HTML), within one message."""
    source = agent.doc_name(svc.name, agent.role_of(conn, change.document_id))
    heading = change.heading or "the terms"
    head = f"<b>What changed in {esc(source[:NAME_CHARS])} · {esc(heading[:NAME_CHARS])}</b>\n<blockquote expandable>"
    tail = f"</blockquote>\n{DIFF_LEGEND}"
    limit = min(DIFF_LIMIT, MAX_LEN - len(head) - len(tail))
    return head + redline_html(change.before_text, change.after_text, limit) + tail


def _utc(at: datetime) -> datetime:
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def _snapshot(conn: sqlite3.Connection, snap_id: int) -> Snapshot | None:
    return one(Snapshot, conn.execute("SELECT * FROM snapshots WHERE id = ?", (snap_id,)))


def _page_url(conn: sqlite3.Connection, change: Change, svc: Service) -> str:
    """The changed document's address: its bundle row, else the service's terms page."""
    if change.document_id is not None:
        row = conn.execute("SELECT url FROM service_documents WHERE id = ?", (change.document_id,)).fetchone()
        if row:
            return row["url"]
    return svc.terms_url


def _source_line(conn: sqlite3.Connection, change: Change, svc: Service, snap: Snapshot) -> str:
    at = _utc(snap.taken_at)
    if snap.origin == "ota":
        return f"From the Open Terms Archive: the version of {at:%d %b %Y}."
    if snap.origin == "wayback":
        capture = f"https://web.archive.org/web/{at:%Y%m%d%H%M%S}/{_page_url(conn, change, svc)}"
        return f'From the Wayback Machine: <a href="{html.escape(capture, quote=True)}">the capture of {at:%d %b %Y}</a>.'
    return f"Read from the live page on {at:%d %b %Y} at {at:%H:%M} UTC."


def _sure(p: float) -> str:
    return f"yes, {p:.0%} sure" if p >= 0.5 else f"no, {1 - p:.0%} sure"


def how_checked(conn: sqlite3.Connection, change: Change, svc: Service) -> str:
    """How the change was read and judged (Telegram HTML), from its stored fields and snapshots."""
    lines = ["<b>🔬 How I checked this</b>"]
    if snap := _snapshot(conn, change.to_snap):
        lines.append(_source_line(conn, change, svc, snap))
    if change.from_snap is not None and (prev := _snapshot(conn, change.from_snap)):
        lines.append(f"Compared with the version of {_utc(prev.taken_at):%d %b %Y}.")
    # Only what Jev was asked and answered: each line needs its own stored value, never a default.
    if change.material is None:
        lines.append("This change was not judged: Jev gave no answer for it.")  # none configured, or it failed
        return "\n".join(lines)
    lines += ["Jev's answers (TypeSafe's decision model):", f"• Would you want to know? {_sure(change.material)}"]
    if change.category is not None:
        lines.append(f"• About: {esc(change.category)}")
    if change.favours in FAVOURS:
        lines.append(f"• Favours: {FAVOURS[change.favours]}")
    if change.severity is not None:
        lines.append(f"• How much it matters: {judge.severity_label(change.severity)} ({change.severity:.1f} of 3)")
    if change.opt_out is not None:
        lines.append(f"• A way to opt out? {_sure(change.opt_out)}")
    if change.partial:
        lines.append("• Large change: only part of it was judged.")
    lines.append(f"I alert when Jev is at least {settings.material_threshold:.0%} sure a change matters.")
    return "\n".join(lines)


def _watched_service(conn: sqlite3.Connection, user: User, service_id: int) -> Service | None:
    return one(Service, conn.execute(
        """SELECT s.* FROM services s
           JOIN subscriptions x ON x.service_id = s.id AND x.user_id = ?
           WHERE s.id = ?""",
        (user.id, service_id),
    ))


async def full_card(conn: sqlite3.Connection, cl: Clients, user: User, change_id: int) -> Outgoing | None:
    """A past change as the card a live alert would be, with all its buttons; None for a non-watcher."""
    found = watched_change(conn, user, change_id)
    if found is None:
        return None
    change, svc = found
    try:
        report = await agent.report_for(conn, cl, change, svc, user, CARD_VECTORS, CARD_BENCHMARKS)
    finally:
        # No comparison yet (a failure, or too few peers before the census): ask again on the next open.
        if change.id in CARD_BENCHMARKS and CARD_BENCHMARKS[change.id] is None:
            del CARD_BENCHMARKS[change.id]
    return agent.alert(report, svc)


def _label(change: Change) -> str:
    label = f"{change.effective_at:%d %b} · {change.heading or 'Terms'}"
    return label if len(label) <= LABEL_CHARS else label[: LABEL_CHARS - 1] + "…"


def change_list(conn: sqlite3.Connection, user: User, service_id: int) -> Outgoing | None:
    """The service's material changes of the past year, newest first, one button each; None for a non-watcher."""
    svc = _watched_service(conn, user, service_id)
    if svc is None:
        return None
    changes = agent.past_material_changes(conn, svc.id)
    name = esc(svc.name[:NAME_CHARS])
    if not changes:
        return Outgoing(text=f"No material changes to {name} in the past year.")
    n = len(changes)
    newest = changes[::-1][:LIST_CHANGES]
    return Outgoing(
        text=f"<b>{name}</b>: {n} material change{'s' if n != 1 else ''} in the past year. Tap one to open it.",
        buttons=[[(_label(c), taps.build("co", str(c.id)))] for c in newest],
    )
