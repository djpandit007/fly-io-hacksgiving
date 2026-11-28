from datetime import UTC, datetime

import httpx
import pytest
import respx

from app import history

PGA = "https://api.github.com/repos/OpenTermsArchive/pga-versions"
CONTRIB = "https://api.github.com/repos/OpenTermsArchive/contrib-versions"
SINCE = datetime(2025, 11, 28, tzinfo=UTC)
COMMIT = [{"sha": "abc", "commit": {"committer": {"date": "2026-03-01T00:00:00Z"}}}]


@pytest.fixture(autouse=True)
def fresh_cache():
    history._FOLDERS.clear()
    yield
    history._FOLDERS.clear()


@respx.mock
async def test_the_archive_folder_is_matched_without_regard_to_case():
    tree = respx.get(f"{PGA}/git/trees/HEAD").mock(return_value=httpx.Response(200, json={"tree": [
        {"path": "YouTube", "type": "tree"}, {"path": "README.md", "type": "blob"}]}))
    commits = respx.get(f"{PGA}/commits").mock(return_value=httpx.Response(200, json=COMMIT))
    raw = respx.get("https://raw.githubusercontent.com/OpenTermsArchive/pga-versions/abc/YouTube/Terms%20of%20Service.md").mock(
        return_value=httpx.Response(200, text="## Terms\nBe nice."))
    async with httpx.AsyncClient() as client:
        versions = await history.ota_versions(client, "Youtube", SINCE)
        await history.ota_versions(client, "youtube", SINCE)
    assert [v.origin for v in versions] == ["ota"] and raw.called
    assert commits.calls[0].request.url.params["path"] == "YouTube/Terms of Service.md"
    assert tree.call_count == 1  # listed once, then remembered


@respx.mock
async def test_a_refused_listing_uses_the_name_as_given_and_is_soon_retried(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(history, "_clock", lambda: clock["now"])
    tree = respx.get(f"{PGA}/git/trees/HEAD").mock(return_value=httpx.Response(403, json={"message": "rate limit exceeded"}))
    respx.get(f"{CONTRIB}/git/trees/HEAD").mock(return_value=httpx.Response(403, json={}))
    commits = respx.get(f"{PGA}/commits").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{CONTRIB}/commits").mock(return_value=httpx.Response(200, json=[]))
    async with httpx.AsyncClient() as client:
        assert await history.ota_versions(client, "Youtube", SINCE) == []
        assert commits.calls[0].request.url.params["path"] == "Youtube/Terms of Service.md"
        await history.ota_versions(client, "Youtube", SINCE)
        assert tree.call_count == 1                      # not asked again straight away
        clock["now"] += history.FAILED_TTL_S + 1
        await history.ota_versions(client, "Youtube", SINCE)
        assert tree.call_count == 2                      # but not forgotten for a day either
