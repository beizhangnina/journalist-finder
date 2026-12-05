"""LinkedIn / X lookup: real sources only, every profile passes a name check."""

from __future__ import annotations

from journofinder import contacts


def test_belongs():
    assert contacts.belongs("victoria-song-12ab", "Victoria Song")
    assert contacts.belongs("vmsong", "Victoria Song")
    assert contacts.belongs("VictoriaSong", "Victoria Song")
    assert not contacts.belongs("TheVerge", "Victoria Song")
    assert not contacts.belongs("songbird", "Victoria Song")
    assert not contacts.belongs("jsmith", "Victoria Song")


def test_social_links_skips_share_and_status_links():
    page = ('<a href="https://www.linkedin.com/in/jane-doe-1a/">in</a>'
            '<a href="https://twitter.com/intent/tweet?url=x">share</a>'
            '<a href="https://x.com/someone/status/123">post</a>'
            '<a href="https://x.com/janedoe">me</a>')
    li, tw = contacts.social_links(page)
    assert li == ["jane-doe-1a"]
    assert tw == ["janedoe"]


def test_free_socials_reads_author_page():
    article = ('<meta name="twitter:creator" content="@TheOutlet">'
               '<a href="/author/jane-doe" rel="author">Jane Doe</a>')
    author = '<a href="https://www.linkedin.com/in/janedoe">LinkedIn</a><a href="https://x.com/jdoe">X</a>'
    pages = {"https://outlet.com/story": article, "https://outlet.com/author/jane-doe": author}
    got = contacts.free_socials("Jane Doe", ["https://outlet.com/story"], fetch=lambda u: pages.get(u, ""))
    assert got == {"linkedin": "janedoe", "twitter": "jdoe", "author_page": "https://outlet.com/author/jane-doe"}


def _users(*users):
    return {"output": {"output": {"data": {"users": list(users)}}}}


def test_x_from_search_prefers_outlet_in_bio(monkeypatch):
    monkeypatch.setattr(contacts.glasser, "available", lambda: True)
    monkeypatch.setattr(contacts.glasser, "run", lambda *a, **k: _users(
        {"username": "janedoe_art", "name": "Jane Doe", "bio": "painter and writer"},
        {"username": "janedoe", "name": "Jane Doe", "bio": "Senior reporter @verge"},
        {"username": "jd_other", "name": "John Doe", "bio": "reporter at The Verge"},
    ))
    assert contacts.x_from_search("Jane Doe", "The Verge", "theverge.com") == "janedoe"


def test_x_from_search_refuses_ambiguous(monkeypatch):
    monkeypatch.setattr(contacts.glasser, "available", lambda: True)
    monkeypatch.setattr(contacts.glasser, "run", lambda *a, **k: _users(
        {"username": "janedoe1", "name": "Jane Doe", "bio": "journalist"},
        {"username": "janedoe2", "name": "Jane Doe", "bio": "freelance writer"},
    ))
    assert contacts.x_from_search("Jane Doe", "Somewhere", "somewhere.com") == ""


def test_lookup_order_and_sources(monkeypatch):
    calls = []
    monkeypatch.setattr(contacts, "free_socials", lambda n, u: {"linkedin": "", "twitter": "", "author_page": ""})
    monkeypatch.setattr(contacts, "x_from_search", lambda *a: calls.append("x") or "jdoe")
    monkeypatch.setattr(contacts, "linkedin_from_apollo", lambda *a: calls.append("apollo") or "")
    monkeypatch.setattr(contacts, "linkedin_from_web", lambda *a: calls.append("web") or "jane-doe")
    out = contacts.lookup("Jane Doe", "Outlet", "outlet.com", [])
    assert calls == ["x", "apollo", "web"]
    assert out["twitter"] == "@jdoe" and out["twitter_source"] == "x-search"
    assert out["linkedin"] == "https://www.linkedin.com/in/jane-doe" and out["linkedin_source"] == "web"


def test_lookup_free_only(monkeypatch):
    monkeypatch.setattr(contacts, "free_socials", lambda n, u: {"linkedin": "", "twitter": "", "author_page": ""})
    monkeypatch.setattr(contacts, "x_from_search", lambda *a: (_ for _ in ()).throw(AssertionError("paid call")))
    out = contacts.lookup("Jane Doe", "Outlet", "outlet.com", [], paid=False)
    assert out["linkedin"] == "" and out["twitter"] == ""
