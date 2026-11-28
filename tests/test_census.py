import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
import respx

from app import agent, census, db, memory, playbooks
from app.census import FlagGrade
from app.census_seed import Seed
from app.config import Provider
from app.gateway import Gateway

EMBED = "https://pinecone.test/embed"
UPSERT = "https://pinecone.test/indexes/fine-print/vectors/upsert"
QUERY = "https://pinecone.test/indexes/fine-print/query"

DOC = "\n".join([  # noqa: FLY002 -- one line per heading and body reads as the document does
    "## 1. Your account", "You must keep your password safe.",
    "## 2. Fees", "Subscriptions renew automatically each month until you cancel.",
    "## 3. Disputes", "All disputes are resolved by binding arbitration and you waive any class action.",
])


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "census.db")


def test_the_census_uses_the_same_bar_as_verdict_cards():
    assert census.FOUND == agent.FOUND
    both = set(playbooks.battery("consumer_tos")) | set(playbooks.battery("privacy_and_ai"))
    assert both <= set(census.FLAG_WORDS)


def test_windows_cover_a_long_document_with_overlap():
    assert census.windows("short") == ["short"]
    parts = census.windows("x" * 200_000)
    assert [len(p) for p in parts] == [90_000, 90_000, 30_000]


def test_candidates_are_the_sections_that_use_the_flags_words():
    assert census.candidates(DOC, "arbitration")[0].startswith("## 3. Disputes")
    assert census.candidates(DOC, "auto_renews")[0].startswith("## 2. Fees")
    assert census.candidates(DOC, "content_licence") == []
    flat = "Welcome to Acme.\n\nAll disputes go to binding arbitration.\n\nThanks for reading."
    assert census.candidates(flat, "arbitration") == ["All disputes go to binding arbitration."]


def fake_jev(monkeypatch, flags, sections, severity=2.4):
    async def red_flags(gw, title, text, battery):
        return {k: flags.get(k, 0.1) for k in battery}

    async def nouls(gw, state, questions):
        return {k: sections.get(k, 0.0) for k in questions}

    async def clause_severity(gw, clauses):
        return [severity for _ in clauses]

    monkeypatch.setattr(census.judge, "red_flags", red_flags)
    monkeypatch.setattr(census.judge, "nouls", nouls)
    monkeypatch.setattr(census.judge, "clause_severity", clause_severity)


async def test_grade_locates_scores_and_notes_the_opt_out(monkeypatch):
    fake_jev(monkeypatch, {"arbitration": 0.9, "auto_renews": 0.9},
             {"arbitration__1": 0.95, "opt__arbitration__1": 0.8, "auto_renews__1": 0.4})
    grades = {g.flag: g for g in await census.grade(None, "Acme", "terms", DOC)}
    assert list(grades) == list(playbooks.battery("consumer_tos"))
    arbitration = grades["arbitration"]
    assert (arbitration.p, arbitration.severity, arbitration.has_opt_out) == (0.9, 2.4, True)
    assert arbitration.clause.startswith("## 3. Disputes")
    assert grades["auto_renews"] == census.FlagGrade(flag="auto_renews", p=0.9)   # found, but no section confirmed
    assert grades["hard_to_cancel"] == census.FlagGrade(flag="hard_to_cancel", p=0.1)


async def test_grade_keeps_the_highest_answer_across_windows(monkeypatch):
    fake_jev(monkeypatch, {}, {})
    monkeypatch.setattr(census, "windows", lambda text: ["first", "second"])

    async def red_flags(gw, title, text, battery):
        return {k: (0.9 if (k, text) == ("arbitration", "second") else 0.2) for k in battery}

    monkeypatch.setattr(census.judge, "red_flags", red_flags)
    grades = {g.flag: g.p for g in await census.grade(None, "Acme", "terms", DOC)}
    assert grades["arbitration"] == 0.9 and grades["auto_renews"] == 0.2


async def test_grade_uses_the_privacy_battery_for_a_privacy_policy(monkeypatch):
    fake_jev(monkeypatch, {}, {})
    grades = await census.grade(None, "Acme", "privacy", DOC)
    assert [g.flag for g in grades] == list(playbooks.battery("privacy_and_ai"))


async def test_grade_needs_every_window_to_agree_that_something_is_missing(monkeypatch):
    fake_jev(monkeypatch, {}, {})
    monkeypatch.setattr(census, "windows", lambda text: ["first", "second"])

    async def red_flags(gw, title, text, battery):
        return {k: (0.9 if text == "second" else 0.2) for k in battery}   # the second window holds none of the sections

    monkeypatch.setattr(census.judge, "red_flags", red_flags)
    grades = {g.flag: g.p for g in await census.grade(None, "Acme", "privacy", DOC)}
    assert grades["no_deletion_right"] == grades["indefinite_retention"] == 0.2
    assert grades["ai_model_training"] == 0.9


async def test_grade_never_quotes_a_clause_for_something_missing(monkeypatch):
    asked = []
    fake_jev(monkeypatch, {"no_deletion_right": 0.9, "ai_model_training": 0.9}, {})

    async def nouls(gw, state, questions):
        asked.extend(questions)
        return {k: 0.95 for k in questions}

    monkeypatch.setattr(census.judge, "nouls", nouls)
    doc = ("## 1. Your rights\nYou can access and correct your personal data.\n"
           "## 2. AI\nWe train machine-learning models on your content.\n## 3. Contact\nWrite to us at any time.")
    grades = {g.flag: g for g in await census.grade(None, "Acme", "privacy", doc)}
    assert grades["no_deletion_right"] == census.FlagGrade(flag="no_deletion_right", p=0.9)
    assert grades["ai_model_training"].clause.startswith("## 2. AI")
    assert asked and not any("no_deletion_right" in key for key in asked)


def test_a_long_section_is_divided_so_its_later_lines_can_be_found():
    filler = "\n".join(f"Paragraph {n} is about your account and nothing else." for n in range(60))
    doc = f"## 1. Account\n{filler}\nAll disputes go to binding arbitration.\n## 2. Fees\nFees are due monthly.\n## 3. Other\nNothing here."
    [found] = census.candidates(doc, "arbitration")
    assert found.startswith("## 1. Account\n") and found.endswith("binding arbitration.") and len(found) <= census.CLAUSE_CHARS
    assert census.candidates("Your plan is renewed each year.", "auto_renews") == ["Your plan is renewed each year."]


AT = datetime(2026, 11, 29, 6, 0, tzinfo=UTC)


def put(conn, name, arbitration=None, renews=0.1, role="terms"):
    """Save one document: `arbitration` is None (not found) or its severity (found, located and scored)."""
    grades = [FlagGrade(flag="auto_renews", p=renews)]
    grades.append(FlagGrade(flag="arbitration", p=0.1) if arbitration is None else
                  FlagGrade(flag="arbitration", p=0.9, clause=f"{name} arbitrates.", severity=arbitration))
    seed = Seed(name, f"https://www.{name.lower()}.test/terms")
    census.save(conn, seed, role, seed.terms, "s" * 64, grades, at=AT)


def test_site_is_the_registrable_domain():
    assert census.site("https://policies.google.com/terms") == "google.com"
    assert census.site("www.bbc.co.uk") == "bbc.co.uk"


def test_a_page_anyone_can_publish_is_not_the_services_own(conn):
    google = Seed("Google", "https://policies.google.com/terms")
    box = Seed("Box", "https://www.box.com/legal/termsofservice")
    for seed in (google, box):
        census.save(conn, seed, "terms", seed.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.9)], at=AT)
    assert census.own_site(conn, "https://policies.google.com/terms?hl=en") == "google.com"
    assert census.own_site(conn, "https://docs.google.com/document/d/abc/edit") is None     # anyone's Google Doc
    assert census.own_site(conn, "https://www.box.com/legal/termsofservice/") == "box.com"  # the graded page itself
    assert census.own_site(conn, "https://app.box.com/s/abc123") is None                    # anyone's shared file
    assert census.own_site(conn, "https://unknown.test/terms") is None                      # not in the census


def test_another_host_of_a_census_domain_is_not_its_own_site(conn):
    amazon = Seed("Amazon", "https://www.amazon.com/gp/help/customer/display.html?nodeId=1",
                  "https://www.amazon.com/gp/help/customer/display.html?nodeId=2")
    census.save(conn, amazon, "terms", amazon.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.9)], at=AT)
    google = Seed("Google", "https://policies.google.com/terms", "https://policies.google.com/privacy")
    census.save(conn, google, "privacy", google.privacy, "s" * 64, [FlagGrade(flag="arbitration", p=0.1)], at=AT)
    assert census.own_site(conn, "https://aws.amazon.com/agreement/") is None    # not Amazon's consumer terms
    assert census.own_site(conn, "https://cloud.google.com/terms") is None
    assert census.own_site(conn, "https://AMAZON.com/conditions") == "amazon.com"  # the host its terms are on
    assert census.own_site(conn, "https://policies.google.com/terms") == "google.com"  # its privacy policy's host


def test_saving_replaces_a_documents_rows_and_shares_add_up(conn):
    for name, severity in (("Acme", 2.8), ("Beta", 1.2), ("Gamma", 2.0), ("Delta", None)):
        put(conn, name, severity)
    put(conn, "Acme", 2.9)  # graded again: replaced, not added
    assert conn.execute("SELECT COUNT(*) FROM census").fetchone()[0] == 8
    assert census.graded_sha(conn, "acme.test", "terms") == "s" * 64 and census.graded_sha(conn, "nope.test", "terms") is None
    assert census.status(conn) == census.Status(services=4, documents=4, graded_at=AT)
    assert [(s.flag, s.found, s.of, s.pct) for s in census.shares(conn)] == [("arbitration", 3, 4, 75), ("auto_renews", 0, 4, 0)]


def test_ranked_lists_only_located_and_scored_clauses(conn):
    for name, severity in (("Acme", 2.8), ("Beta", 1.2), ("Gamma", 2.0)):
        put(conn, name, severity)
    seed = Seed("Vague", "https://vague.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.9)], at=AT)  # found, not located
    harshest, gentlest = census.ranked(conn, "arbitration", n=2)
    assert [r.name for r in harshest] == ["Acme", "Gamma"] and [r.name for r in gentlest] == ["Beta", "Gamma"]


def test_standing_line(conn):
    put(conn, "Acme", 2.8, renews=0.9)
    put(conn, "Mild")
    assert census.standing_line(conn, "acme.test") == "🔴 auto-renews · 🔴 binding arbitration (census, 29 Nov)"
    assert census.standing_line(conn, "mild.test") == "🟢 none of the red flags I check for (census, 29 Nov)"
    assert census.standing_line(conn, "unknown.test") is None


def test_drop_returns_what_it_removed(conn):
    put(conn, "Acme", 2.8)
    assert {r.flag for r in census.drop(conn, "acme.test")} == {"auto_renews", "arbitration"}
    assert census.drop(conn, "acme.test") == [] and census.status(conn).services == 0


def test_save_refuses_a_role_the_census_does_not_grade(conn):
    with pytest.raises(ValueError):
        put(conn, "Acme", 2.8, role="billing")
    assert conn.execute("SELECT COUNT(*) FROM census").fetchone()[0] == 0


def test_a_privacy_policy_is_keyed_by_the_terms_domain_and_keeps_its_opt_out(conn):
    seed = Seed("Acme", "https://www.acme.test/terms", "https://privacy.acme-cdn.test/policy")
    grade = FlagGrade(flag="ai_model_training", p=0.9, clause="We train.", severity=2.0, has_opt_out=True)
    census.save(conn, seed, "privacy", seed.privacy, "s" * 64, [grade], at=AT)
    [row] = census.standing(conn, "acme.test")
    assert (row.role, row.url, row.has_opt_out) == ("privacy", seed.privacy, True)


def test_a_url_with_no_host_is_no_census_service(conn):
    put(conn, "Acme", 2.8)
    assert census.own_site(conn, "not a url") is None
    assert census.own_site(conn, "") is None


def test_no_standing_line_without_graded_terms(conn):
    seed = Seed("Acme", "https://www.acme.test/terms", "https://www.acme.test/privacy")
    census.save(conn, seed, "privacy", seed.privacy, "s" * 64, [FlagGrade(flag="ai_model_training", p=0.1)], at=AT)
    assert census.standing_line(conn, "acme.test") is None  # its terms were never read, so never called gentle


def test_save_refuses_no_grades_and_keeps_the_rows_it_has(conn):
    put(conn, "Acme", 2.8)
    seed = Seed("Acme", "https://www.acme.test/terms")
    with pytest.raises(ValueError):
        census.save(conn, seed, "terms", seed.terms, "t" * 64, [], at=AT)
    assert census.graded_sha(conn, "acme.test", "terms") == "s" * 64
    assert conn.execute("SELECT COUNT(*) FROM census").fetchone()[0] == 2


@respx.mock
async def test_publish_upserts_only_located_scored_clauses(conn):
    respx.post(EMBED).mock(return_value=httpx.Response(200, json={"data": [{"values": [0.1] * 1024}]}))
    upsert = respx.post(UPSERT).mock(return_value=httpx.Response(200, json={"upsertedCount": 1}))
    gw = Gateway(Provider(name="pinecone", base_url="https://pinecone.test", key="k", auth_header="Api-Key", auth_prefix=""))
    grades = [FlagGrade(flag="arbitration", p=0.9, clause="All disputes go to arbitration.", severity=2.4, has_opt_out=True),
              FlagGrade(flag="auto_renews", p=0.9), FlagGrade(flag="hard_to_cancel", p=0.1)]
    assert await census.publish(gw, "Acme", "acme.test", "terms", grades) == 1
    [vector] = json.loads(upsert.calls[0].request.content)["vectors"]
    assert vector["id"] == "census-acme.test-terms-arbitration"
    assert {k: vector["metadata"][k] for k in ("service", "site", "category", "scale", "severity", "has_opt_out", "public", "domain")} == {
        "service": "Acme", "site": "acme.test", "category": "arbitration", "scale": "clause", "severity": 2.4,
        "has_opt_out": True, "public": True, "domain": "consumer_tos"}
    put(conn, "Acme", 2.8)
    assert await census.unpublish(gw, census.drop(conn, "acme.test")) == 1
    assert json.loads(upsert.calls[1].request.content)["vectors"][0]["metadata"]["public"] is False
    await gw.aclose()


def _pinecone():
    return Gateway(Provider(name="pinecone", base_url="https://pinecone.test", key="k", auth_header="Api-Key", auth_prefix=""))


def failing_second_upsert():
    """Upserts that fail (not retried) for the second vector sent; returns the ids of every attempt."""
    ids: list[str] = []

    def answer(request):
        ids.append(json.loads(request.content)["vectors"][0]["id"])
        return httpx.Response(400 if len(ids) == 2 else 200, json={})

    respx.post(EMBED).mock(return_value=httpx.Response(200, json={"data": [{"values": [0.1] * 1024}]}))
    respx.post(UPSERT).mock(side_effect=answer)
    return ids


THREE = [FlagGrade(flag=f, p=0.9, clause=f"{f} clause.", severity=2.0) for f in ("auto_renews", "arbitration", "data_sharing")]


@respx.mock
async def test_publish_keeps_going_past_a_failed_clause():
    ids = failing_second_upsert()
    gw = _pinecone()
    assert await census.publish(gw, "Acme", "acme.test", "terms", THREE) == 2
    await gw.aclose()
    assert ids == [census.vector_id("acme.test", "terms", g.flag) for g in THREE]  # the third was attempted


@respx.mock
async def test_unpublish_keeps_going_past_a_failed_clause(conn):
    seed = Seed("Acme", "https://www.acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, THREE, at=AT)
    ids = failing_second_upsert()
    gw = _pinecone()
    assert await census.unpublish(gw, census.drop(conn, "acme.test")) == 2
    await gw.aclose()
    assert len(ids) == 3


@respx.mock
async def test_a_flag_without_a_label_is_published_under_its_name(monkeypatch):
    failing_second_upsert()
    monkeypatch.setitem(census.playbooks.FLAG_CATEGORY, "made_up_flag", "fees")
    gw = _pinecone()
    grade = FlagGrade(flag="made_up_flag", p=0.9, clause="A fee.", severity=1.0)
    assert await census.publish(gw, "Acme", "acme.test", "terms", [grade]) == 1
    await gw.aclose()


@respx.mock
async def test_a_census_clause_is_never_a_precedent_the_member_accepted():
    respx.post(EMBED).mock(return_value=httpx.Response(200, json={"data": [{"values": [0.1] * 1024}]}))
    respx.post(QUERY).mock(return_value=httpx.Response(200, json={"matches": [
        {"id": "census-spotify.com-terms-arbitration", "score": 0.95, "metadata": {
            "service": "Spotify", "site": "spotify.com", "heading": "binding arbitration", "text": "Census text."}},
        {"id": "chg-7", "score": 0.9, "metadata": {"service": "Spotify", "heading": "Disputes", "text": "Watched text."}},
    ]}))
    gw = _pinecone()
    found = await memory.similar(gw, "Disputes go to arbitration.", exclude_service="Acme", services=["Acme", "Spotify"])
    await gw.aclose()
    assert [p.text for p in found] == ["Watched text."]


@respx.mock
async def test_a_dozen_census_services_clauses_never_crowd_out_a_watched_services_own():
    # a member watching a dozen census services, each with its ten clauses, all closer than their own
    census_matches = [{"id": f"census-s{s}.test-terms-f{n}", "score": 0.99 - (s * 10 + n) / 1000, "metadata": {
        "service": "Spotify", "site": f"s{s}.test", "heading": f"Flag {n}", "text": f"Census {s}.{n}."}}
        for s in range(12) for n in range(10)]
    own = {"id": "chg-7", "score": 0.8, "metadata": {"service": "Spotify", "heading": "Disputes", "text": "Watched text."}}

    def query(request):  # Pinecone returns at most topK matches, best first
        top_k = json.loads(request.content)["topK"]
        return httpx.Response(200, json={"matches": [*census_matches, own][:top_k]})

    respx.post(EMBED).mock(return_value=httpx.Response(200, json={"data": [{"values": [0.1] * 1024}]}))
    respx.post(QUERY).mock(side_effect=query)
    gw = _pinecone()
    found = await memory.similar(gw, "Disputes go to arbitration.", exclude_service="Acme", services=["Acme", "Spotify"])
    await gw.aclose()
    assert [p.text for p in found] == ["Watched text."]


# --- Running the census ------------------------------------------------------------------------------

TERMS = "## Terms\n" + "These terms are an agreement between you and us. " * 60
PRIVACY = "## Privacy\n" + "This privacy policy explains what we collect. " * 60
CL = SimpleNamespace(pinecone=object(), ai=None, exa=None, llama=None, swarm=None)


def stub_grading(monkeypatch, published=None, broken=()):
    """Grade and publish without Jev or Pinecone; no name is ever looked up on the network."""
    async def grade(gw, name, role, text):
        if name in broken:
            raise RuntimeError("jev is down")
        return [FlagGrade(flag="arbitration", p=0.9, clause="c", severity=2.0)]

    async def publish(gw, name, domain, role, grades):
        (published if published is not None else []).append((name, role))
        return 1

    async def not_found(query, cl=None, client=None):
        return None

    monkeypatch.setattr(census, "grade", grade)
    monkeypatch.setattr(census, "publish", publish)
    monkeypatch.setattr(census.discover, "find_terms_url", not_found)


def serve(monkeypatch, pages, asked=None):
    """Every page the census reads comes from `pages`: a dict by URL, or one text for any URL."""
    async def read_page(cl, url):
        if asked is not None:
            asked.append(url)
        return pages[url] if isinstance(pages, dict) else pages

    monkeypatch.setattr(census, "read_page", read_page)


def test_looks_like_refuses_walls_and_wrong_pages():
    assert census.looks_like("terms", TERMS) and census.looks_like("privacy", PRIVACY)
    assert not census.looks_like("terms", "Please accept cookies to continue.")
    assert not census.looks_like("privacy", TERMS)   # long enough, but never says privacy


def test_looks_like_refuses_a_legal_hub_a_script_shell_and_a_sign_in_wall():
    links = ["Terms of Service", "User Agreement", "Merchant Agreement", "Privacy Notice", "Cookie Policy",
             "Shopping Service Terms", "Card Agreement", "Seller Terms", "Developer Terms", "Partner Agreement"]
    hub = "# Legal\n" + "\n".join(f"* [{t} ({country})](https://example.test/legal/{n})" for country in
                                  ("US", "UK", "DE", "SE", "FR", "ES", "IT", "NL") for n, t in enumerate(links))
    assert len(hub) > 4_000 and census.looks_like("terms", hub) is False
    nav = "Home · Products · Pricing · Terms · Privacy · Careers · Contact\n"
    footer = "© 2026 Acme Inc. Terms of Use | Privacy | Cookie settings | Terms of Sale\n"
    banner = "We use cookies. By continuing you agree to our Terms and Privacy Policy. [Accept] [Reject]\n"
    shell = (nav + "Loading…\nPlease enable JavaScript to view this page.\n" + footer + banner) * 12
    assert len(shell) > 2_000 and not census.looks_like("terms", shell) and not census.looks_like("privacy", shell)
    wall = ("Sign in to continue\nEmail or phone\nPassword\nForgot password?\n"
            "By signing in you agree to our Terms of Service and acknowledge our Privacy Policy.\n"
            "New here? Create an account · Help · Terms · Privacy\n") * 12
    assert len(wall) > 2_000 and not census.looks_like("terms", wall) and not census.looks_like("privacy", wall)


async def test_read_page_never_uses_the_scout(monkeypatch):
    seen = {}

    async def page_text(cl, url, *, may_scout=None, **_):
        seen["may_scout"] = may_scout()
        return TERMS

    monkeypatch.setattr(census.agent, "page_text", page_text)
    assert await census.read_page(CL, "https://acme.test/terms") == TERMS and seen == {"may_scout": False}


async def test_run_grades_saves_and_skips_what_has_not_changed(conn, monkeypatch):
    stub_grading(monkeypatch)
    seeds = (Seed("Acme", "https://acme.test/terms", "https://acme.test/privacy"), Seed("Beta", "https://beta.test/tos"))
    pages = {"https://acme.test/terms": TERMS, "https://acme.test/privacy": PRIVACY, "https://beta.test/tos": TERMS}
    asked = []
    serve(monkeypatch, pages, asked)
    first = await census.run(conn, CL, seeds)
    assert (first.graded, first.unchanged, first.failed, first.published) == (3, 0, [], 3)
    assert sorted(asked) == sorted(pages) and census.status(conn).services == 2
    second = await census.run(conn, CL, seeds)
    assert (second.graded, second.unchanged, second.published) == (0, 3, 0)


async def test_a_page_that_is_not_the_terms_is_reported_and_never_published(conn, monkeypatch):
    published = []
    stub_grading(monkeypatch, published)
    serve(monkeypatch, "Please accept cookies to continue.")
    summary = await census.run(conn, CL, (Seed("Acme", "https://acme.test/terms"),))
    assert summary.failed == ["Acme (terms)"] and published == []
    assert conn.execute("SELECT COUNT(*) FROM census").fetchone()[0] == 0


async def test_a_page_that_cannot_be_read_is_reported_too(conn, monkeypatch):
    stub_grading(monkeypatch)

    async def unreadable(cl, url):
        raise RuntimeError("couldn't read the page")

    monkeypatch.setattr(census, "read_page", unreadable)
    summary = await census.run(conn, CL, (Seed("Acme", "https://acme.test/terms", "https://acme.test/privacy"),))
    assert (summary.graded, summary.failed) == (0, ["Acme (terms)", "Acme (privacy)"])


async def test_one_bad_service_does_not_stop_the_rest_and_progress_is_reported(conn, monkeypatch):
    stub_grading(monkeypatch, broken=("Svc3",))
    serve(monkeypatch, TERMS)
    said = []

    async def notify(text):
        said.append(text)

    seeds = tuple(Seed(f"Svc{n}", f"https://svc{n}.test/terms") for n in range(25))
    summary = await census.run(conn, CL, seeds, notify=notify)
    assert (summary.graded, summary.failed) == (24, ["Svc3 (terms)"])
    assert said == ["Census: 10 of 25 services done…", "Census: 20 of 25 services done…"]


async def test_run_stops_at_one_hundred_services(conn, monkeypatch):
    stub_grading(monkeypatch)
    asked = []
    serve(monkeypatch, TERMS, asked)
    await census.run(conn, CL, tuple(Seed(f"S{n}", f"https://s{n}.test/terms") for n in range(120)))
    assert len(asked) == 100


async def test_a_dropped_service_is_skipped_until_it_is_restored(conn, monkeypatch):
    published = []
    stub_grading(monkeypatch, published)
    asked = []
    serve(monkeypatch, TERMS, asked)
    seeds = (Seed("Acme", "https://www.acme.test/terms"), Seed("Beta", "https://beta.test/terms"))
    census.remember_drop(conn, "acme.test")
    assert census.dropped(conn) == {"acme.test"}
    summary = await census.run(conn, CL, seeds)
    assert (summary.graded, summary.failed, summary.skipped) == (1, [], 1)
    assert asked == ["https://beta.test/terms"] and published == [("Beta", "terms")]
    assert census.stored(conn, "acme.test") == []
    assert census.forget_drop(conn, "acme.test") is True and census.forget_drop(conn, "acme.test") is False
    asked.clear()
    summary = await census.run(conn, CL, seeds)
    assert (summary.graded, summary.unchanged, summary.skipped) == (1, 1, 0) and "https://www.acme.test/terms" in asked


async def test_terms_found_elsewhere_are_graded_there_but_keyed_by_the_seed(conn, monkeypatch):
    stub_grading(monkeypatch)
    looked_up = []

    async def found(query, cl=None, client=None):
        looked_up.append(query)
        return "https://www.acme.test/legal/terms"

    monkeypatch.setattr(census.discover, "find_terms_url", found)
    serve(monkeypatch, {"https://acme.test/terms": "Page not found.", "https://www.acme.test/legal/terms": TERMS,
                        "https://acme.test/privacy": "Please log in."})
    summary = await census.run(conn, CL, (Seed("Acme", "https://acme.test/terms", "https://acme.test/privacy"),))
    assert (summary.graded, summary.failed) == (1, ["Acme (privacy)"])
    assert looked_up == ["acme.test"]  # searched by the seed's own domain, and only for the terms
    rows = census.stored(conn, "acme.test")
    assert {(r.role, r.url) for r in rows} == {("terms", "https://www.acme.test/legal/terms")}


async def test_a_clause_that_is_no_longer_there_is_withdrawn(conn, monkeypatch):
    stub_grading(monkeypatch)
    withdrawn = []

    async def unpublish(gw, rows):
        withdrawn.extend((r.flag, r.clause) for r in rows)
        return len(rows)

    monkeypatch.setattr(census, "unpublish", unpublish)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)
    await census.run(conn, CL, (seed,))
    assert withdrawn == []  # nothing was there before

    async def regrade(gw, name, role, text):
        return [FlagGrade(flag="arbitration", p=0.9), FlagGrade(flag="auto_renews", p=0.9, clause="r", severity=1.0)]

    monkeypatch.setattr(census, "grade", regrade)
    serve(monkeypatch, TERMS + "Changed.")
    summary = await census.run(conn, CL, (seed,))
    assert summary.graded == 1 and withdrawn == [("arbitration", "c")]


async def test_without_pinecone_nothing_is_published_or_withdrawn(conn, monkeypatch):
    published = []
    stub_grading(monkeypatch, published)

    async def unpublish(gw, rows):
        raise AssertionError("nothing to withdraw from")

    monkeypatch.setattr(census, "unpublish", unpublish)
    serve(monkeypatch, TERMS)
    summary = await census.run(conn, SimpleNamespace(**{**vars(CL), "pinecone": None}),
                               (Seed("Acme", "https://acme.test/terms"),))
    assert (summary.graded, summary.published, published) == (1, 0, [])


async def test_a_census_graded_without_pinecone_is_published_once_pinecone_is_set_up(conn, monkeypatch):
    published = []
    stub_grading(monkeypatch, published)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)
    without = SimpleNamespace(**{**vars(CL), "pinecone": None})
    first = await census.run(conn, without, (seed,))
    assert (first.graded, first.published, published) == (1, 0, [])
    assert census.graded_sha(conn, "acme.test", "terms") == census.UNPUBLISHED + census.sha(TERMS)
    second = await census.run(conn, without, (seed,))
    assert (second.graded, second.unchanged, published) == (0, 1, [])
    third = await census.run(conn, CL, (seed,))
    assert (third.graded, third.unchanged, third.published, published) == (1, 0, 1, [("Acme", "terms")])
    assert census.graded_sha(conn, "acme.test", "terms") == census.sha(TERMS)


async def test_a_run_without_pinecone_leaves_a_published_document_alone(conn, monkeypatch):
    stub_grading(monkeypatch)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)
    await census.run(conn, CL, (seed,))
    old = census.stored(conn, "acme.test")

    async def regrade(gw, name, role, text):
        raise AssertionError("a document whose clauses are public is not graded without Pinecone")

    monkeypatch.setattr(census, "grade", regrade)
    serve(monkeypatch, TERMS + "Changed.")
    summary = await census.run(conn, SimpleNamespace(**{**vars(CL), "pinecone": None}), (seed,))
    assert (summary.graded, summary.unchanged, summary.failed) == (0, 1, [])
    assert census.stored(conn, "acme.test") == old
    assert census.graded_sha(conn, "acme.test", "terms") == census.sha(TERMS)


async def test_terms_found_on_another_site_are_never_graded(conn, monkeypatch):
    published = []
    stub_grading(monkeypatch, published)

    async def elsewhere(query, cl=None, client=None):
        return "https://acme-legal.test/terms"

    monkeypatch.setattr(census.discover, "find_terms_url", elsewhere)
    asked = []
    serve(monkeypatch, {"https://acme.test/terms": "Page not found.", "https://acme-legal.test/terms": TERMS}, asked)
    summary = await census.run(conn, CL, (Seed("Acme", "https://acme.test/terms"),))
    assert (summary.graded, summary.failed, published) == (0, ["Acme (terms)"], [])
    assert asked == ["https://acme.test/terms"]  # the other site's page is never even read
    assert conn.execute("SELECT COUNT(*) FROM census").fetchone()[0] == 0


async def test_a_gone_clause_that_cannot_be_withdrawn_keeps_the_old_rows(conn, monkeypatch):
    published = []
    stub_grading(monkeypatch, published)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)
    await census.run(conn, CL, (seed,))
    old = census.stored(conn, "acme.test")

    async def unpublish(gw, rows):
        return 0

    async def regrade(gw, name, role, text):
        return [FlagGrade(flag="arbitration", p=0.9)]

    monkeypatch.setattr(census, "unpublish", unpublish)
    monkeypatch.setattr(census, "grade", regrade)
    serve(monkeypatch, TERMS + "Changed.")
    published.clear()
    summary = await census.run(conn, CL, (seed,))
    assert (summary.graded, summary.failed, published) == (0, ["Acme (terms)"], [])
    assert census.stored(conn, "acme.test") == old


async def test_a_gone_clause_is_withdrawn_before_the_save_and_the_publish(conn, monkeypatch):
    stub_grading(monkeypatch)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)
    await census.run(conn, CL, (seed,))
    order = []

    async def unpublish(gw, rows):
        order.append(("unpublish", census.graded_sha(conn, "acme.test", "terms")))
        return len(rows)

    async def publish(gw, name, domain, role, grades):
        order.append(("publish", census.graded_sha(conn, "acme.test", "terms")))
        return 1

    async def regrade(gw, name, role, text):
        return [FlagGrade(flag="arbitration", p=0.9), FlagGrade(flag="auto_renews", p=0.9, clause="r", severity=1.0)]

    monkeypatch.setattr(census, "unpublish", unpublish)
    monkeypatch.setattr(census, "publish", publish)
    monkeypatch.setattr(census, "grade", regrade)
    serve(monkeypatch, TERMS + "Changed.")
    summary = await census.run(conn, CL, (seed,))
    old, new = census.sha(TERMS), census.sha(TERMS + "Changed.")
    assert (summary.graded, summary.published, summary.failed) == (1, 1, [])
    assert order == [("unpublish", old), ("publish", "")]  # withdrawn, then tracked unhashed and published
    assert census.graded_sha(conn, "acme.test", "terms") == new


async def test_a_document_whose_clauses_were_not_all_published_is_not_saved(conn, monkeypatch):
    stub_grading(monkeypatch)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)

    async def short(gw, name, domain, role, grades):
        return 0

    monkeypatch.setattr(census, "publish", short)
    first = await census.run(conn, CL, (seed,))
    assert (first.graded, first.published, first.failed) == (0, 0, ["Acme (terms)"])
    assert census.graded_sha(conn, "acme.test", "terms") == ""  # tracked, but not graded and current
    stub_grading(monkeypatch)  # Pinecone is back
    second = await census.run(conn, CL, (seed,))
    assert (second.graded, second.unchanged, second.published, second.failed) == (1, 0, 1, [])
    assert census.graded_sha(conn, "acme.test", "terms") == census.sha(TERMS)


async def test_a_clause_published_by_a_run_that_fell_short_is_withdrawn_when_it_is_gone(conn, monkeypatch):
    stub_grading(monkeypatch)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)
    upserted, withdrawn = [], []

    async def grade_both(gw, name, role, text):
        return [FlagGrade(flag="arbitration", p=0.9, clause="c", severity=2.0),
                FlagGrade(flag="auto_renews", p=0.9, clause="r", severity=1.0)]

    async def only_renewal(gw, name, domain, role, grades):  # auto_renews goes public, arbitration fails
        upserted.extend(g.flag for g in grades if g.flag == "auto_renews")
        return 1

    async def unpublish(gw, rows):
        withdrawn.extend(r.flag for r in rows)
        return len(rows)

    monkeypatch.setattr(census, "grade", grade_both)
    monkeypatch.setattr(census, "publish", only_renewal)
    monkeypatch.setattr(census, "unpublish", unpublish)
    first = await census.run(conn, CL, (seed,))
    assert (first.graded, first.published, first.failed, upserted) == (0, 0, ["Acme (terms)"], ["auto_renews"])

    stub_grading(monkeypatch)  # the next grading finds no clause for auto_renews
    monkeypatch.setattr(census, "unpublish", unpublish)
    second = await census.run(conn, CL, (seed,))
    assert (second.graded, second.published, second.failed) == (1, 1, [])
    assert withdrawn == ["auto_renews"]
    assert census.graded_sha(conn, "acme.test", "terms") == census.sha(TERMS)


async def test_a_run_interrupted_before_publishing_is_graded_again(conn, monkeypatch):
    stub_grading(monkeypatch)
    seed = Seed("Acme", "https://acme.test/terms")
    serve(monkeypatch, TERMS)

    async def interrupted(gw, name, domain, role, grades):
        raise asyncio.CancelledError

    monkeypatch.setattr(census, "publish", interrupted)
    with pytest.raises(asyncio.CancelledError):
        await census.run(conn, CL, (seed,))
    assert census.graded_sha(conn, "acme.test", "terms") == "" and census.stored(conn, "acme.test")
    stub_grading(monkeypatch)
    again = await census.run(conn, CL, (seed,))
    assert (again.graded, again.unchanged, again.published) == (1, 0, 1)


# --- /radar ----------------------------------------------------------------------------------------

def test_radar_lists_shares_with_a_button_each(conn):
    assert census.radar(conn).text == "The census hasn't been run yet." and census.radar(conn).buttons == []
    for name, severity in (("Acme", 2.8), ("Beta", 1.2), ("Gamma", 2.0), ("Delta", None)):
        put(conn, name, severity, renews=0.9 if name == "Acme" else 0.1)
    out = census.radar(conn)
    assert out.text.splitlines() == [
        "📡 <b>Fine Print census</b> · 4 services, graded 29 Nov 2026",
        "What their terms and privacy policies say today:",
        "• Binding arbitration: 75%",
        "• Auto-renews: 25%",
        "Tap a flag for the harshest and gentlest. /radar spotify shows one service.",
    ]
    assert out.buttons == [[("Binding arbitration", "v1:rf:arbitration"), ("Auto-renews", "v1:rf:auto_renews")]]


def test_radar_puts_two_buttons_to_a_row_and_an_odd_one_alone(conn):
    seed = Seed("Acme", "https://acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64,
                [FlagGrade(flag=f, p=0.9) for f in ("arbitration", "auto_renews", "data_sharing")], at=AT)
    assert [len(row) for row in census.radar(conn).buttons] == [2, 1]


def test_flag_card_ranks_and_escapes_names(conn):
    for name, severity in (("Acme", 2.8), ("Beta", 1.2)):
        put(conn, name, severity)
    seed = Seed("A<b>&C", "https://odd.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.9, clause="c", severity=2.0)], at=AT)
    lines = census.flag_card(conn, "arbitration").splitlines()
    assert lines[0] == "<b>Binding arbitration</b> · 3 of 3 services"
    assert lines[1] == "Harshest: Acme (Major 2.8), A&lt;b&gt;&amp;C (Worth knowing 2.0)"
    assert census.flag_card(conn, "auto_renews").splitlines()[1] == "No clause was located precisely enough to rank."


def test_flag_card_has_its_gentlest_line_and_says_it_is_not_advice(conn):
    for name, severity in (("Acme", 2.8), ("Beta", 1.2)):
        put(conn, name, severity)
    assert census.flag_card(conn, "arbitration").splitlines()[1:] == [
        "Harshest: Acme (Major 2.8)",
        "Gentlest: Beta (Minor 1.2)",
        ("<i>Ranked by how much the clause matters to the person agreeing, as Jev scored it. "
         "Information, not legal advice.</i>"),
    ]


def ranking_lines(conn, flag="arbitration"):
    return [line for line in census.flag_card(conn, flag).splitlines() if line.startswith(("Harshest", "Gentlest"))]


def test_flag_card_never_lists_a_service_as_both_harshest_and_gentlest(conn):
    put(conn, "Acme", 2.8)
    assert ranking_lines(conn) == ["Harshest: Acme (Major 2.8)"]  # one service: no gentlest line
    put(conn, "Beta", 2.8)
    assert ranking_lines(conn) == ["Harshest: Acme (Major 2.8)", "Gentlest: Beta (Major 2.8)"]  # a tie, still split
    put(conn, "Gamma", 1.0)
    assert ranking_lines(conn) == ["Harshest: Acme (Major 2.8), Beta (Major 2.8)", "Gentlest: Gamma (Minor 1.0)"]


def test_flag_card_ranks_at_most_five_each_way(conn):
    for n in range(11):
        put(conn, f"S{n:02}", round(0.1 + 0.2 * n, 1))  # S00 gentlest .. S10 harshest
    harsh, gentle = ranking_lines(conn)
    assert harsh == ("Harshest: S10 (Worth knowing 2.1), S09 (Worth knowing 1.9), S08 (Worth knowing 1.7), "
                     "S07 (Worth knowing 1.5), S06 (Minor 1.3)")
    assert gentle == ("Gentlest: S00 (Cosmetic 0.1), S01 (Cosmetic 0.3), S02 (Minor 0.5), "
                      "S03 (Minor 0.7), S04 (Minor 0.9)")  # S05, the middle one, is in neither


def test_a_severity_word_agrees_with_the_number_beside_it(conn):
    for name, severity in (("Acme", 2.46), ("Beta", 0.46)):
        put(conn, name, severity)
    assert ranking_lines(conn) == ["Harshest: Acme (Major 2.5)", "Gentlest: Beta (Minor 0.5)"]
    assert census.service_card(conn, "acme").text.splitlines()[1] == "🔴 Binding arbitration — Major (2.5/3)"


def test_service_card_names_the_service_as_most_recently_graded(conn):
    old = Seed("Acme Old", "https://acme.test/terms", "https://acme.test/privacy")
    census.save(conn, old, "privacy", old.privacy, "s" * 64, [FlagGrade(flag="ai_model_training", p=0.1)],
                at=datetime(2026, 1, 1, tzinfo=UTC))
    new = Seed("Acme", "https://acme.test/terms")
    census.save(conn, new, "terms", new.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.1)], at=AT)
    assert census.service_card(conn, "acme.test").text.startswith("<b>Acme</b> · ")


def test_service_card_by_name_or_domain(conn):
    put(conn, "Acme", 2.8)
    card = census.service_card(conn, "ACME")
    assert card.text.splitlines()[:2] == ["<b>Acme</b> · census of 29 Nov 2026", "🔴 Binding arbitration — Major (2.8/3)"]
    assert "<b>Binding arbitration</b>: “Acme arbitrates.”" in card.text and card.text.endswith("<i>Information, not legal advice.</i>")
    assert card.buttons == [[("👀 Watch Acme", "v1:w:acme.test")]]
    assert census.service_card(conn, "https://www.acme.test/terms").text == card.text
    assert census.service_card(conn, "nobody") is None


def test_service_card_with_no_flags_or_an_unscored_one(conn):
    put(conn, "Mild")
    assert census.service_card(conn, "mild.test").text.splitlines() == [
        "<b>Mild</b> · census of 29 Nov 2026", "🟢 Terms: none of the red flags I check for.",
        "⚪ Privacy policy: not graded.", "<i>Information, not legal advice.</i>",
    ]
    seed = Seed("Keeper", "https://keeper.test/terms", "https://keeper.test/privacy")
    census.save(conn, seed, "privacy", seed.privacy, "s" * 64, [FlagGrade(flag="indefinite_retention", p=0.9)], at=AT)
    lines = census.service_card(conn, "keeper").text.splitlines()
    assert lines[1] == "🔴 Keeps data indefinitely — not scored" and "<blockquote" not in "\n".join(lines)


TERMS_UNREAD = "⚪ I couldn't read its terms, so I say nothing about them."
TERMS_CLEAN = "🟢 Terms: none of the red flags I check for."
PRIVACY_CLEAN = "🟢 Privacy policy: none of the red flags I check for."
PRIVACY_UNGRADED = "⚪ Privacy policy: not graded."


def test_service_card_never_calls_unread_terms_clean(conn):
    seed = Seed("Acme", "https://acme.test/terms", "https://acme.test/privacy")
    census.save(conn, seed, "privacy", seed.privacy, "s" * 64, [FlagGrade(flag="ai_model_training", p=0.1)], at=AT)
    assert census.service_card(conn, "acme").text.splitlines() == [
        "<b>Acme</b> · census of 29 Nov 2026", TERMS_UNREAD, PRIVACY_CLEAN, "<i>Information, not legal advice.</i>",
    ]


def test_service_card_with_only_terms_says_its_privacy_policy_was_not_graded(conn):
    seed = Seed("Acme", "https://acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64,
                [FlagGrade(flag="arbitration", p=0.9, clause="Acme arbitrates.", severity=2.0)], at=AT)
    lines = census.service_card(conn, "acme").text.splitlines()
    assert lines[:3] == ["<b>Acme</b> · census of 29 Nov 2026", "🔴 Binding arbitration — Worth knowing (2.0/3)",
                         PRIVACY_UNGRADED]
    assert lines[3].startswith("<blockquote expandable>") and TERMS_CLEAN not in lines


def test_service_card_with_both_documents_graded_and_nothing_found(conn):
    seed = Seed("Acme", "https://acme.test/terms", "https://acme.test/privacy")
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.1)], at=AT)
    census.save(conn, seed, "privacy", seed.privacy, "s" * 64, [FlagGrade(flag="ai_model_training", p=0.1)], at=AT)
    assert census.service_card(conn, "acme").text.splitlines() == [
        "<b>Acme</b> · census of 29 Nov 2026", TERMS_CLEAN, PRIVACY_CLEAN, "<i>Information, not legal advice.</i>",
    ]


def test_service_card_says_each_document_after_the_flags_and_before_the_clauses(conn):
    seed = Seed("Acme", "https://acme.test/terms", "https://acme.test/privacy")
    census.save(conn, seed, "privacy", seed.privacy, "s" * 64,
                [FlagGrade(flag="ai_model_training", p=0.9, clause="We train.", severity=2.0)], at=AT)
    census.save(conn, seed, "terms", seed.terms, "s" * 64, [FlagGrade(flag="arbitration", p=0.1)], at=AT)
    lines = census.service_card(conn, "acme").text.splitlines()
    assert lines[2] == TERMS_CLEAN and lines[3].startswith("<blockquote expandable>")
    assert PRIVACY_CLEAN not in lines and PRIVACY_UNGRADED not in lines


def test_service_card_escapes_the_name_and_the_clause(conn):
    seed = Seed("A<b>&C", "https://odd.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64,
                [FlagGrade(flag="arbitration", p=0.9, clause="Disputes <b>go</b> to A&B.", severity=2.0)], at=AT)
    card = census.service_card(conn, "a<b>&c")
    assert card.text.startswith("<b>A&lt;b&gt;&amp;C</b> · census of")
    assert "<b>Binding arbitration</b>: “Disputes &lt;b&gt;go&lt;/b&gt; to A&amp;B.”" in card.text
    assert card.buttons == [[("👀 Watch A<b>&C", "v1:w:odd.test")]]  # button labels are plain text


def test_service_card_cuts_a_long_clause_at_a_word(conn):
    clause = "word " * 100
    seed = Seed("Acme", "https://acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64,
                [FlagGrade(flag="arbitration", p=0.9, clause=clause, severity=2.0)], at=AT)
    quoted = census.service_card(conn, "acme").text.split("“")[1].split("”")[0]
    assert len(quoted) <= 300 and quoted.endswith("word…")


def test_service_card_leaves_out_later_clauses_to_fit_one_message(conn):
    flags = list(playbooks.battery("consumer_tos"))
    seed = Seed("Acme", "https://acme.test/terms")
    census.save(conn, seed, "terms", seed.terms, "s" * 64,
                [FlagGrade(flag=f, p=0.9, clause="&" * 400, severity=2.0) for f in flags], at=AT)
    text = census.service_card(conn, "acme").text
    assert len(text) <= census.MESSAGE_CHARS
    assert sum(line.startswith("🔴 ") for line in text.splitlines()) == len(flags)  # the flag list is never cut
    quoted = text.count("“")
    assert 1 <= quoted < len(flags)
    assert text.count("<blockquote expandable>") == text.count("</blockquote>") == 1
