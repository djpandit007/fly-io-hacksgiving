"""Per-member daily quotas: the heavy worker actions (redline kits, Scout crawls of a member's link), and
what each member other than the owner may spend on providers in a day on a shared bot.

One kv row per member and action, holding today's date and count, so it resets itself each UTC day and
never grows. The Gateway runs one event loop, and `take` doesn't await, so a check and its increment
can't interleave with another member's."""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime
from typing import Literal

from app.db import User, get_kv, set_kv

REDLINE_KITS_PER_DAY = 5   # each kit is two model passes and a document build on the Advocate
SCOUT_CHECKS_PER_DAY = 10  # one-off link checks that fall back to a Scout browser crawl
NEW_SERVICES_PER_DAY = 5   # watches that have to read a service no one watches yet
CHECKS_PER_DAY = 15        # documents and links sent for a check
QUESTIONS_PER_DAY = 30     # /ask questions
MESSAGES_PER_DAY = 200     # every message, tap and email: the backstop for paths with no limit of their own

# What a member is told at each limit, by Telegram and by email alike.
MESSAGES_LIMIT = "That's today's limit of {n} messages on this shared bot. It resets at midnight UTC."
NEW_SERVICES_LIMIT = (
    "That's today's limit of {n} new services on this shared bot. Services someone already watches are still "
    "instant. The limit resets at midnight UTC."
)
CHECKS_LIMIT = "That's today's limit of {n} documents and links on this shared bot. It resets at midnight UTC."


def _key(name: str, user_id: int) -> str:
    return f"quota:{name}:{user_id}"


def _used(conn: sqlite3.Connection, name: str, user_id: int, day: str) -> int:
    stored_day, _, count = (get_kv(conn, _key(name, user_id)) or "").partition("|")
    return int(count) if stored_day == day and count.isdigit() else 0


def take(conn: sqlite3.Connection, name: str, user_id: int, limit: int, today: date | None = None) -> bool:
    """Use one of the member's `limit` daily `name` actions. False (and nothing used) when none are left."""
    day = (today or datetime.now(UTC).date()).isoformat()
    used = _used(conn, name, user_id, day)
    if used >= limit:
        return False
    set_kv(conn, _key(name, user_id), f"{day}|{used + 1}")
    return True


def allowed(conn: sqlite3.Connection, user: User, name: str, limit: int) -> bool:
    """Whether `user` may do one more `name` today. The owner always may, and nothing is counted for them."""
    return user.is_owner or take(conn, name, user.id, limit)


def exhausted(conn: sqlite3.Connection, user: User, name: str, limit: int) -> bool:
    """Whether a member who is not the owner has none of today's `name` allowance left. Never writes."""
    return not user.is_owner and _used(conn, name, user.id, datetime.now(UTC).date().isoformat()) >= limit


def ceiling(conn: sqlite3.Connection, user: User, *, tell: bool = True) -> Literal["ok", "tell", "quiet"]:
    """Spend one of today's messages (a Telegram message or tap, or an email). "ok" when one was left.

    Past the ceiling, "tell" the first time today (so the member is told once, by whatever channel asked)
    and "quiet" after: replying to everything past the ceiling would let one member flood the queue.
    `tell=False` leaves the once-a-day notice for later, for a caller that can say it some other way."""
    if allowed(conn, user, "message", MESSAGES_PER_DAY):
        return "ok"
    return "tell" if tell and take(conn, "message_notice", user.id, 1) else "quiet"
