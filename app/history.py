"""Backfill past versions of a terms page, so changes from the last year show up on day one.

1. Open Terms Archive publishes versions as git repos (``Service/Document.md``, one commit per
   change). Used when the service is in a collection.
2. Otherwise the Wayback Machine: the CDX API lists distinct captures, and ``id_`` URLs return the
   original HTML without the archive toolbar.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from app.watch import USER_AGENT, html_to_markdown, markdown_to_canonical, normalise

log = logging.getLogger(__name__)

OTA_REPOS = ("OpenTermsArchive/pga-versions", "OpenTermsArchive/contrib-versions")
OTA_DOCS = ("Terms of Service", "Privacy Policy")
FOLDER_TTL_S = 24 * 3600    # how long a repo's folder listing is trusted
FAILED_TTL_S = 600          # a refused listing is retried sooner

# repo -> (expiry on _clock, case-folded folder name -> real folder name)
_FOLDERS: dict[str, tuple[float, dict[str, str]]] = {}
_clock = time.monotonic     # a seam, so tests can move time without touching the event loop's clock


class Version(BaseModel):
    taken_at: datetime          # when this text was in force
    text: str                   # normalised
    origin: Literal["ota", "wayback"]


async def ota_folder(client: httpx.AsyncClient, repo: str, service: str) -> str:
    """The repo's top-level folder named `service` ignoring case ("Youtube" -> "YouTube"), else `service`.

    One listing per repo, cached; a failed listing never blocks the lookup, it just uses the name as given.
    """
    cached = _FOLDERS.get(repo)
    if cached is None or cached[0] <= _clock():
        folders: dict[str, str] = {}
        ttl = FAILED_TTL_S
        try:
            resp = await client.get(f"https://api.github.com/repos/{repo}/git/trees/HEAD", headers={"Accept": "application/vnd.github+json"})
            if resp.status_code == 200:
                folders = {e["path"].casefold(): e["path"] for e in resp.json().get("tree", []) if e.get("type") == "tree"}
                ttl = FOLDER_TTL_S
        except (httpx.HTTPError, ValueError) as exc:
            log.info("OTA folder listing failed for %s: %s", repo, exc)
        cached = (_clock() + ttl, folders)
        _FOLDERS[repo] = cached
    return cached[1].get(service.casefold(), service)


async def ota_versions(client: httpx.AsyncClient, service: str, since: datetime, document: str = "Terms of Service") -> list[Version]:
    for repo in OTA_REPOS:
        path = f"{await ota_folder(client, repo, service)}/{document}.md"
        resp = await client.get(
            f"https://api.github.com/repos/{repo}/commits",
            params={"path": path, "since": since.isoformat(), "per_page": 30},
            headers={"Accept": "application/vnd.github+json"},
        )
        if resp.status_code != 200 or not resp.json():
            continue
        versions = []
        for commit in reversed(resp.json()):  # oldest first
            raw = await client.get(f"https://raw.githubusercontent.com/{repo}/{commit['sha']}/{quote(path)}")
            if raw.status_code == 200:
                versions.append(Version(taken_at=commit["commit"]["committer"]["date"], text=normalise(markdown_to_canonical(raw.text)), origin="ota"))
        if versions:
            return versions
    return []


async def wayback_versions(client: httpx.AsyncClient, url: str, since: datetime, limit: int = 8) -> list[Version]:
    resp = await client.get(
        "https://web.archive.org/cdx/search/cdx",
        params={
            "url": url,
            "output": "json",
            "fl": "timestamp,digest",
            "filter": "statuscode:200",
            "collapse": "digest",
            "from": since.strftime("%Y%m%d"),
        },
    )
    if resp.status_code != 200 or not resp.text.strip():
        return []
    rows = resp.json()[1:]  # first row is the header
    if len(rows) > limit:  # keep first, last and an even spread between
        step = (len(rows) - 1) / (limit - 1)
        rows = [rows[round(i * step)] for i in range(limit)]
    versions: list[Version] = []
    for ts, _digest in rows:
        page = await client.get(f"https://web.archive.org/web/{ts}id_/{url}")
        if page.status_code != 200:
            continue
        text = normalise(html_to_markdown(page.text))
        if versions and versions[-1].text == text:
            continue
        taken = datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=UTC)
        versions.append(Version(taken_at=taken, text=text, origin="wayback"))
    return versions


async def backfill(service: str, url: str, days: int = 365, document: str | None = "Terms of Service") -> list[Version]:
    """A year of past versions: Open Terms Archive's `document` for the service, else the Wayback Machine.

    `document=None` skips the archive (it tracks no such document type) and goes straight to Wayback.
    """
    since = datetime.now(UTC) - timedelta(days=days)
    async with httpx.AsyncClient(follow_redirects=True, timeout=45, headers={"User-Agent": USER_AGENT}) as client:
        versions: list[Version] = []
        if document is not None:
            try:
                versions = await ota_versions(client, service, since, document)
            except httpx.HTTPError as exc:
                log.info("OTA lookup failed for %s: %s", service, exc)
        if not versions:
            try:
                versions = await wayback_versions(client, url, since)
            except httpx.HTTPError as exc:
                log.info("Wayback lookup failed for %s: %s", url, exc)
    return versions
