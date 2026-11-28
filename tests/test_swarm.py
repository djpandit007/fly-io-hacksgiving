"""Worker Sprites: DNS egress lock, exec, base-checkpoint restore in `finally`, telemetry, Scout fallback."""

import base64
import json

import httpx
import pytest
import respx

from app import agent, db, metrics, swarm
from app.config import Provider, settings
from workers import scout_runner

API = "https://sprites.test"
SCOUT = f"{API}/v1/sprites/fp-scout"
LONG_HTML = "<html><body><main><h2>Terms of Service</h2>" + "<p>You agree to these terms. </p>" * 40 + "</main></body></html>"
PNG = swarm.PNG_MAGIC + b"fake-png-bytes"
URL = "https://acme.test/terms"
REAL_LANDING_URL = swarm.landing_url


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "swarm.db")


def redirecting_client(hops: dict[str, str]) -> httpx.AsyncClient:
    """A client whose transport answers each URL in `hops` with a 302 to its value, else 200."""
    def handler(request: httpx.Request) -> httpx.Response:
        target = hops.get(str(request.url))
        return httpx.Response(302, headers={"Location": target}) if target else httpx.Response(403, text="bot wall")

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True, max_redirects=5)


async def test_landing_url_follows_redirects_and_keeps_the_url_on_failure():
    hops = {"https://www.notion.so/terms": "https://www.notion.com/terms",
            "https://www.notion.com/terms": "https://app.notion.com/p/terms"}
    async with redirecting_client(hops) as client:
        assert await REAL_LANDING_URL("https://www.notion.so/terms", client) == "https://app.notion.com/p/terms"
        assert await REAL_LANDING_URL("https://plain.test/tos", client) == "https://plain.test/tos"  # 403 is fine

    def boom(request):
        raise httpx.ConnectTimeout("slow")

    async with httpx.AsyncClient(transport=httpx.MockTransport(boom)) as client:
        assert await REAL_LANDING_URL(URL, client) == URL


async def test_landing_url_lets_a_redirect_to_a_private_address_raise():
    def handler(request):
        raise swarm.BlockedURL("redirect to a private address", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(swarm.BlockedURL):
            await REAL_LANDING_URL(URL, client)


@respx.mock
async def test_scout_crawls_where_the_url_lands_with_that_sites_exact_hosts(conn, monkeypatch, public_dns):
    async def landed(url, client=None):
        return "https://app.acme.com/p/terms"

    monkeypatch.setattr(swarm, "landing_url", landed)
    routes = mock_api(httpx.Response(200, content=framed(
        {"ok": True, "final_url": "https://app.acme.com/p/terms", "html": LONG_HTML, "text": "t", "sha256": "0" * 64})))
    sw = make(conn)
    await sw.scout(URL)
    await sw.aclose()
    job = json.loads(routes["exec"].calls[0].request.content)
    assert job["url"] == "https://app.acme.com/p/terms" and job["allow_hosts"] == ["app.acme.com", "acme.com"]


def make(conn=None, checkpoints=None) -> swarm.Swarm:
    return swarm.Swarm(
        Provider(name="sprites", base_url=API, key="tok"),
        conn=conn,
        sprites={"scout": "fp-scout", "advocate": "fp-advocate"},
        checkpoints=checkpoints if checkpoints is not None else {"scout": "v1", "advocate": "v2"},
    )


def framed(result: dict) -> bytes:
    """Exec output the way non-TTY streams frame it: a stream byte, then the bytes."""
    line = scout_runner.encode_result(result).encode()
    half = len(line) // 2
    return b"\x01some log line\n\x01" + line[:half] + b"\x01" + line[half:] + b"\n\x03\x00"


def mock_api(exec_response: httpx.Response | Exception) -> dict[str, respx.Route]:
    return {
        "policy": respx.post(f"{SCOUT}/policy/network").mock(return_value=httpx.Response(200, json={"rules": []})),
        "exec": respx.post(f"{SCOUT}/exec").mock(
            side_effect=exec_response if isinstance(exec_response, Exception) else None,
            return_value=None if isinstance(exec_response, Exception) else exec_response,
        ),
        "restore": respx.post(f"{SCOUT}/checkpoints/v1/restore").mock(return_value=httpx.Response(
            200, text='{"type":"info","data":"Restoring","time":"t"}\n{"type":"complete","data":"Restored to v1","time":"t"}\n'
        )),
    }


def ok_result(**kw) -> dict:
    base = {"ok": True, "final_url": URL, "html": LONG_HTML, "text": "terms", "sha256": "0" * 64, "links": []}
    return base | kw


@pytest.fixture
def public_dns(monkeypatch):
    async def public(host):
        return ["93.184.216.34"]

    monkeypatch.setattr(swarm, "resolve_public", public)


# --- Egress policy ---------------------------------------------------------------------------------

def test_egress_hosts_are_the_target_site_plus_capped_extras():
    assert swarm.egress_hosts("https://www.notion.so/terms") == ["www.notion.so", "notion.so"]  # exact hosts only
    assert swarm.egress_hosts("https://a.b.bbc.co.uk/x", ["cdn.example.net"])[-1] == "cdn.example.net"
    with pytest.raises(ValueError):
        swarm.egress_hosts("https://notion.so/", ["a.com", "b.com", "c.com", "d.com"])
    for wildcard in ("*", "*.notion.so"):
        with pytest.raises(ValueError):
            swarm.egress_hosts("https://notion.so/", [wildcard])
    with pytest.raises(swarm.BlockedURL):
        swarm.egress_hosts("https://127.0.0.1/terms")


def test_lock_rules_end_in_deny_all_and_refuse_wildcards():
    rules = swarm.lock_rules(["notion.so", "www.notion.so"]).model_dump()["rules"]
    assert rules[-1] == {"action": "deny", "domain": "*"}
    assert [r["domain"] for r in rules if r["action"] == "allow"] == ["notion.so", "www.notion.so"]
    assert swarm.lock_rules([]).model_dump()["rules"] == [{"action": "deny", "domain": "*"}]  # never empty
    for bad in ("*", "*.notion.so", "*.com.", "evil host"):
        with pytest.raises(ValueError):
            swarm.lock_rules([bad])


def test_unconfigured_worker_is_unavailable(monkeypatch):
    assert swarm.Swarm.from_settings() is None  # tests set no FP_SPRITES_API_BASE
    assert agent.Clients().swarm is None
    sw = make(checkpoints={"scout": "", "advocate": ""})
    assert not sw.available("scout") and not sw.available("advocate")


# --- Job lifecycle ---------------------------------------------------------------------------------

@respx.mock
async def test_the_job_waits_for_a_new_egress_policy_to_settle(conn, monkeypatch):
    order = []
    routes = mock_api(httpx.Response(200, content=framed({"ok": True})))
    routes["exec"].side_effect = lambda request: order.append("exec") or httpx.Response(200, content=framed({"ok": True}))

    async def sleep(seconds):
        order.append(f"sleep {seconds}")

    monkeypatch.setattr(swarm, "POLICY_SETTLE", 5.0)
    monkeypatch.setattr(swarm.asyncio, "sleep", sleep)
    sw = make(conn)
    await sw.run_job("scout", {"url": URL}, allow_hosts=["acme.test"])
    await sw.aclose()
    assert order == ["sleep 5.0", "exec"]  # the lock settles before the worker runs


@respx.mock
async def test_job_locks_dns_runs_then_restores(conn):
    routes = mock_api(httpx.Response(200, content=framed({"ok": True, "n": 1})))
    sw = make(conn)
    result = await sw.run_job("scout", {"url": URL}, allow_hosts=["acme.test"], detail="playwright_crawl")
    await sw.aclose()
    assert result == {"ok": True, "n": 1}

    lock, close = (json.loads(c.request.content) for c in routes["policy"].calls)
    assert lock["rules"] == [{"action": "allow", "domain": "acme.test"}, {"action": "deny", "domain": "*"}]
    assert close["rules"] == [{"action": "deny", "domain": "*"}]  # Scout idles with no egress
    assert routes["restore"].call_count == 1
    exec_req = routes["exec"].calls[0].request
    assert exec_req.url.params.get_list("cmd") == [swarm.PYTHON, swarm.RUNNERS["scout"]]
    assert exec_req.url.params["stdin"] == "true" and json.loads(exec_req.content) == {"url": URL}
    assert exec_req.headers["authorization"] == "Bearer tok"

    order = [e.event for e in swarm.events_after(conn)]
    assert order == ["egress_lock", "run", "checkpoint_restore"]
    counts = {(r["name"], r["outcome"]): r["n"] for r in conn.execute("SELECT * FROM metric_counts WHERE kind = 'swarm'")}
    assert counts == {("scout_egress_lock", "ok"): 1, ("scout_restore", "ok"): 1, ("scout_job", "ok"): 1}


@respx.mock
async def test_worker_error_still_restores_the_checkpoint(conn):
    routes = mock_api(httpx.ConnectError("boom"))
    sw = make(conn)
    with pytest.raises(httpx.ConnectError):
        await sw.run_job("scout", {"url": URL}, allow_hosts=["acme.test"])
    await sw.aclose()
    assert routes["policy"].call_count == 2 and routes["restore"].call_count == 1
    events = [(e.event, e.detail) for e in swarm.events_after(conn)]
    assert ("error", "connect_error") in events and events[-1][0] == "checkpoint_restore"
    job = conn.execute("SELECT outcome FROM metric_counts WHERE name = 'scout_job'").fetchone()
    assert job["outcome"] == "error"


@respx.mock
async def test_missing_result_is_an_error_and_restores(conn):
    routes = mock_api(httpx.Response(200, content=b"\x02Traceback: crashed\n\x03\x01"))
    sw = make(conn)
    with pytest.raises(swarm.SwarmError, match="no_result"):
        await sw.run_job("scout", {"url": URL}, allow_hosts=["acme.test"])
    await sw.aclose()
    assert routes["restore"].call_count == 1


@respx.mock
async def test_failed_lock_never_runs_the_job_but_restores(conn):
    routes = mock_api(httpx.Response(200, content=framed({"ok": True})))
    routes["policy"].mock(return_value=httpx.Response(400, json={"error": "bad"}))
    sw = make(conn)
    # Closing egress fails too (same broken policy endpoint), so the worker is quarantined: fail closed.
    with pytest.raises(swarm.SwarmError, match="egress_close_failed"):
        await sw.run_job("scout", {"url": URL}, allow_hosts=["acme.test"])
    await sw.aclose()
    assert not routes["exec"].called and routes["restore"].call_count == 1
    assert sw.quarantined == {"scout"}
    assert conn.execute("SELECT n FROM metric_counts WHERE name = 'scout_egress_lock' AND outcome = 'error'").fetchone()


@respx.mock
async def test_timeout_is_reported_and_restores(conn, monkeypatch):
    async def slow(*a, **kw):
        import asyncio

        await asyncio.sleep(5)

    routes = mock_api(httpx.Response(200, content=b""))
    sw = make(conn)
    monkeypatch.setattr(sw, "exec", slow)
    with pytest.raises(swarm.SwarmError, match="timeout"):
        await sw.run_job("scout", {"url": URL}, allow_hosts=["acme.test"], timeout=0.05)
    await sw.aclose()
    assert routes["restore"].call_count == 1
    assert conn.execute("SELECT outcome FROM metric_counts WHERE name = 'scout_job'").fetchone()["outcome"] == "timeout"


@respx.mock
async def test_failed_restore_fails_closed_until_a_restore_succeeds(conn):
    routes = mock_api(httpx.Response(200, content=framed({"ok": True})))
    broken = httpx.Response(200, text='{"type":"error","error":"disk full","time":"t"}\n')
    routes["restore"].mock(return_value=broken)
    sw = make(conn)
    # The job ran, but its worker could not be cleaned: the result is discarded and the worker quarantined.
    with pytest.raises(swarm.SwarmError, match="restore_failed"):
        await sw.run_job("scout", {}, allow_hosts=["acme.test"])
    assert sw.quarantined == {"scout"} and routes["exec"].call_count == 1
    row = conn.execute("SELECT outcome FROM metric_counts WHERE name = 'scout_restore'").fetchone()
    assert row["outcome"] == "error"

    # While restores keep failing, no further job runs on the dirty worker.
    with pytest.raises(swarm.SwarmError, match="restore_failed"):
        await sw.run_job("scout", {}, allow_hosts=["acme.test"])
    assert routes["exec"].call_count == 1

    # Once a restore succeeds the quarantine lifts and jobs run again.
    routes["restore"].mock(return_value=httpx.Response(200, text='{"type":"complete"}\n'))
    assert await sw.run_job("scout", {}, allow_hosts=["acme.test"]) == {"ok": True}
    assert sw.quarantined == set() and routes["exec"].call_count == 2
    await sw.aclose()


@respx.mock
async def test_jobs_on_one_worker_never_overlap(conn):
    import asyncio

    log: list[str] = []
    mock_api(httpx.Response(200, content=framed({"ok": True})))
    sw = make(conn)

    async def one(name):
        async with sw.job("scout", ["acme.test"]):
            log.append(f"start {name}")
            await asyncio.sleep(0.01)
            log.append(f"end {name}")

    await asyncio.gather(one("a"), one("b"))
    await sw.aclose()
    assert log in (["start a", "end a", "start b", "end b"], ["start b", "end b", "start a", "end a"])


@respx.mock
async def test_job_without_hosts_leaves_policy_alone():
    adv = f"{API}/v1/sprites/fp-advocate"
    policy = respx.post(f"{adv}/policy/network").mock(return_value=httpx.Response(200))
    respx.post(f"{adv}/exec").mock(return_value=httpx.Response(200, content=framed({"ok": True})))
    restore = respx.post(f"{adv}/checkpoints/v2/restore").mock(return_value=httpx.Response(200, text='{"type":"complete"}\n'))
    sw = make()
    assert await sw.run_job("advocate", {"kind": "redline"}, allow_hosts=None) == {"ok": True}
    await sw.aclose()
    assert not policy.called and restore.call_count == 1


@respx.mock
@pytest.mark.parametrize("body", ["", "not json\n", '{"type":"info","data":"Restoring"}\n'])
async def test_a_restore_without_a_completion_event_fails_closed(conn, body):
    routes = mock_api(httpx.Response(200, content=framed({"ok": True})))
    routes["restore"].mock(return_value=httpx.Response(200, text=body))
    sw = make(conn)
    with pytest.raises(swarm.SwarmError, match="restore_failed"):
        await sw.run_job("scout", {}, allow_hosts=["acme.test"])
    await sw.aclose()
    assert sw.quarantined == {"scout"}


@respx.mock
async def test_a_restarted_gateway_remembers_a_dirty_worker(conn):
    routes = mock_api(httpx.Response(200, content=framed({"ok": True})))
    routes["restore"].mock(return_value=httpx.Response(200, text='{"type":"error","error":"x"}\n'))
    sw = make(conn)
    with pytest.raises(swarm.SwarmError):
        await sw.run_job("scout", {}, allow_hosts=["acme.test"])
    await sw.aclose()
    assert make(conn).quarantined == {"scout"}  # a new Gateway process starts with the worker blocked


@respx.mock
async def test_a_job_cut_off_before_clean_up_leaves_the_worker_marked_dirty(conn):
    mock_api(httpx.Response(200, content=framed({"ok": True})))
    sw = make(conn)
    cm = sw.job("scout", ["acme.test"])
    await cm.__aenter__()  # the Gateway dies here, mid-job: no clean-up runs
    assert make(conn).quarantined == {"scout"}
    await cm.__aexit__(None, None, None)
    await sw.aclose()
    assert make(conn).quarantined == set()


async def test_unavailable_role_raises_without_calls():
    sw = make(checkpoints={"scout": "", "advocate": ""})
    with pytest.raises(swarm.SwarmUnavailable):
        await sw.run_job("scout", {}, allow_hosts=["acme.test"])
    await sw.aclose()


def test_decode_exec_accepts_json_shape():
    resp = httpx.Response(200, json={"stdout": scout_runner.encode_result({"a": 1}), "exit_code": 0})
    out = swarm.decode_exec(resp)
    assert out.exit_code == 0 and swarm.extract_result(out.stdout) == {"a": 1}


# --- Scout ------------------------------------------------------------------------------------------

@respx.mock
async def test_scout_refuses_private_targets_before_any_call():
    routes = mock_api(httpx.Response(200, content=framed(ok_result())))
    sw = make()
    with pytest.raises(swarm.BlockedURL):
        await sw.scout("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(swarm.BlockedURL):
        await sw.scout("file:///etc/passwd")
    await sw.aclose()
    assert not any(r.called for r in routes.values())


@respx.mock
async def test_scout_result_outside_the_lock_is_rejected(public_dns):
    mock_api(httpx.Response(200, content=framed(ok_result(final_url="https://evil.example/terms"))))
    sw = make()
    with pytest.raises(swarm.SwarmError, match="outside_lock"):
        await sw.scout(URL)
    await sw.aclose()


@respx.mock
async def test_page_text_uses_scout_before_exa_and_keeps_public_evidence(conn, monkeypatch, public_dns):
    async def empty(url, client=None):
        return "text/html", "<html><body><div id=root></div></body></html>"

    monkeypatch.setattr(agent, "fetch", empty)
    routes = mock_api(httpx.Response(200, content=framed(ok_result(screenshot_png_b64=base64.b64encode(PNG).decode()))))
    exa = respx.post("https://exa.test/contents").mock(return_value=httpx.Response(500))
    cl = agent.Clients()
    cl.swarm, cl.llama = make(conn), None
    text = await agent.page_text(cl, URL, public=swarm.PublicPage(service_id=4242, doc_role="terms"))
    await cl.aclose()

    assert text.startswith("## Terms of Service") and not exa.called
    assert json.loads(routes["exec"].calls[0].request.content)["screenshot"] is True
    rel = swarm.evidence_for(4242, "terms", agent.sha(text))
    assert rel == f"4242/terms/{agent.sha(text)}.png"
    assert (settings.evidence_dir / rel).read_bytes() == PNG


@respx.mock
async def test_private_check_asks_for_no_screenshot_and_keeps_nothing(conn, monkeypatch, public_dns):
    async def refused(url, client=None):
        raise httpx.HTTPStatusError("403", request=httpx.Request("GET", url), response=httpx.Response(403))

    monkeypatch.setattr(agent, "fetch", refused)
    # Even if a worker misbehaved and sent a screenshot back, a private check must not keep it.
    routes = mock_api(httpx.Response(200, content=framed(ok_result(screenshot_png_b64=base64.b64encode(PNG).decode()))))
    before = sorted(settings.evidence_dir.rglob("*")) if settings.evidence_dir.exists() else []
    cl = agent.Clients()
    cl.swarm, cl.llama = make(conn), None
    text = await agent.page_text(cl, "https://acme.test/private-contract")
    await cl.aclose()

    assert "You agree to these terms" in text
    assert json.loads(routes["exec"].calls[0].request.content)["screenshot"] is False
    after = sorted(settings.evidence_dir.rglob("*")) if settings.evidence_dir.exists() else []
    assert after == before


@respx.mock
async def test_scout_failure_falls_back_to_exa(conn, monkeypatch, public_dns):
    async def empty(url, client=None):
        return "text/html", "<html></html>"

    monkeypatch.setattr(agent, "fetch", empty)
    routes = mock_api(httpx.Response(200, content=framed({"ok": False, "error": "timeout_error"})))
    respx.post("https://exa.test/contents").mock(return_value=httpx.Response(200, json={"results": [
        {"url": URL, "text": "## Terms\n" + "Exa says you agree. " * 40}]}))
    cl = agent.Clients()
    cl.swarm, cl.llama = make(conn), None
    text = await agent.page_text(cl, URL)
    await cl.aclose()
    assert "Exa says you agree" in text and routes["restore"].call_count == 1


# --- Evidence ---------------------------------------------------------------------------------------

def test_evidence_rejects_bad_keys_and_non_png(tmp_path):
    page = swarm.PublicPage(service_id=1)
    sha = "a" * 64
    assert swarm.save_evidence(page, sha, base64.b64encode(b"<svg/>").decode(), root=tmp_path) is None
    assert swarm.save_evidence(page, "../../etc", base64.b64encode(PNG).decode(), root=tmp_path) is None
    assert swarm.save_evidence(swarm.PublicPage(service_id=1, doc_role="../x"), sha, base64.b64encode(PNG).decode(), root=tmp_path) is None
    assert swarm.save_evidence(page, sha, "", root=tmp_path) is None
    assert swarm.save_evidence(page, sha, base64.b64encode(PNG).decode(), root=tmp_path) == f"1/terms/{sha}.png"
    assert swarm.evidence_for(1, "terms", sha, root=tmp_path) == f"1/terms/{sha}.png"
    assert swarm.evidence_for(1, "privacy", sha, root=tmp_path) is None


# --- Telemetry --------------------------------------------------------------------------------------

def test_events_after_pages_by_id(conn):
    for event in ("egress_lock", "run", "checkpoint_restore"):
        metrics.swarm_event(conn, "scout", event, "playwright_crawl", 12)
    first = swarm.events_after(conn, 0, limit=2)
    assert [e.event for e in first] == ["egress_lock", "run"]
    rest = swarm.events_after(conn, first[-1].id)
    assert [e.event for e in rest] == ["checkpoint_restore"] and rest[0].duration_ms == 12
    assert [e.event for e in swarm.recent_events(conn, 2)] == ["run", "checkpoint_restore"]


# --- Narration ------------------------------------------------------------------------------------

OK_CRAWL = {"ok": True, "final_url": URL, "html": LONG_HTML, "text": "t", "sha256": "0" * 64}
REWIND = "⏪ Rewinding the Scout to its clean checkpoint…"


@respx.mock
async def test_scout_job_narrates_its_steps(conn, public_dns):
    mock_api(httpx.Response(200, content=framed(OK_CRAWL)))
    stages = []
    sw = make(conn)
    await sw.scout(URL, on_stage=stages.append)
    await sw.aclose()
    assert stages == ["🔒 Locking the Scout's network to acme.test…", "🌐 Reading the page in a quarantined browser…", REWIND]


@respx.mock
async def test_a_stage_callback_that_raises_never_fails_the_job(conn, public_dns):
    mock_api(httpx.Response(200, content=framed(OK_CRAWL)))

    def boom(text):
        raise RuntimeError("telegram is down")

    sw = make(conn)
    assert (await sw.scout(URL, on_stage=boom)).ok
    await sw.aclose()


@respx.mock
async def test_the_rewind_is_narrated_even_when_the_job_fails(conn, public_dns):
    mock_api(httpx.ConnectError("down"))
    stages = []
    sw = make(conn)
    with pytest.raises(httpx.ConnectError):
        await sw.scout(URL, on_stage=stages.append)
    await sw.aclose()
    assert stages[-1] == REWIND


def test_stage_wording():
    assert swarm.lock_stage("advocate", ["api.sprites.dev"]) == "🔒 Locking the Advocate's network to its connectors only…"
    assert swarm.lock_stage("advocate", []) == "🔒 Closing the Advocate's network…"
    assert swarm.restore_stage("advocate") == "⏪ Rewinding the Advocate to its clean checkpoint…"
