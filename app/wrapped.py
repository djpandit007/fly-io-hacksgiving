"""A member's year in fine print: the numbers the /wrapped card shows.

Everything here comes from stored data and fixed arithmetic, never from a provider or a model, and
covers only the services the member watches.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from pydantic import BaseModel

from app import agent
from app.config import settings
from app.db import User

WPM = 238  # average adult silent reading speed, words per minute


def _clock() -> datetime:  # a seam, so tests can fix the moment
    return datetime.now(UTC)


class WrappedStats(BaseModel):
    year: int
    services: int = 0
    documents: int = 0
    words: int = 0
    hours: float = 0.0
    changes: int = 0
    top: list[tuple[str, int]] = []
    deadlines: int = 0
    harshest: str = ""
    comparison: str = ""


def stats(conn: sqlite3.Connection, user: User, today: date | None = None) -> WrappedStats:
    """The member's numbers for the 365 days up to `today` (by default the UTC day, as every stored
    timestamp is UTC)."""
    today = today or _clock().date()
    since, until = (today - timedelta(days=365)).isoformat(), (today + timedelta(days=1)).isoformat()
    services = agent.services_for(conn, user.id)
    documents = words = 0
    for svc in services:
        for doc in agent.documents_for(conn, svc):
            documents += 1
            words += len(agent.latest_text(conn, svc, doc).split())
    changes = conn.execute(
        """SELECT s.name AS service, c.heading AS heading, c.category AS category
           FROM changes c JOIN services s ON s.id = c.service_id
           JOIN subscriptions x ON x.service_id = s.id AND x.user_id = ?
           WHERE c.effective_at >= ? AND c.effective_at < ? AND (c.material >= ? OR c.partial = 1)
           ORDER BY COALESCE(c.severity, 0) DESC, c.effective_at DESC, c.id DESC""",
        (user.id, since, until, settings.material_threshold),
    ).fetchall()
    counts = Counter(r["category"] for r in changes if r["category"] and r["category"] != "other")
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    deadlines = conn.execute(
        "SELECT COUNT(*) FROM ledger WHERE user_id = ? AND kind = 'opt_out' AND created_at >= ? AND created_at < ?",
        (user.id, since, until),
    ).fetchone()[0]
    harshest = f"{changes[0]['service']} · {changes[0]['heading'] or 'its terms'}" if changes else ""
    return WrappedStats(
        year=today.year,
        services=len(services),
        documents=documents,
        words=words,
        hours=round(words / WPM / 60, 1),
        changes=len(changes),
        top=top,
        deadlines=deadlines,
        harshest=harshest,
    )
