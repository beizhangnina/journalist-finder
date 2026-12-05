"""News search through Glasser: bylines, provider parsing, filters."""

from __future__ import annotations

from journofinder.sources import news_search


def test_split_authors():
    assert news_search.split_authors("Sarah Crespi, Kevin McLean") == ["Sarah Crespi", "Kevin McLean"]
    assert news_search.split_authors("Noble, Alison") == ["Alison Noble"]
    assert news_search.split_authors("By Jane Doe and John Roe") == ["Jane Doe", "John Roe"]
    assert news_search.split_authors([{"name": "Jane Doe"}, "Editorial Team"]) == ["Jane Doe"]
    assert news_search.split_authors(None) == []


def test_bylines_from_html():
    ld = '<script type="application/ld+json">{"@type":"NewsArticle","author":[{"@type":"Person","name":"Jane Doe"}]}</script>'
    assert news_search.bylines_from_html(ld) == ["Jane Doe"]
    meta = '<meta name="author" content="John Roe">'
    assert news_search.bylines_from_html(meta) == ["John Roe"]
    assert news_search.bylines_from_html('<meta name="author" content="https://x.com/a">') == []


def test_exa_rows_and_articles(monkeypatch):
    monkeypatch.setattr(news_search.glasser, "available", lambda: True)
    monkeypatch.setattr(news_search.glasser, "run", lambda *a, **k: {"output": {"results": [
        {"url": "https://www.wired.com/story/agents", "title": "Agents remember now", "author": "Jane Doe",
         "publishedDate": "2026-06-01T10:00:00.000Z", "text": "agent memory ..."},
        {"url": "https://www.prnewswire.com/x", "title": "Startup raises", "author": "Press Office"},
    ]}})
    rows = news_search.search_news("exa", "agent memory", "2026-05-01", "2026-06-04", 10)
    assert rows[0]["authors"] == ["Jane Doe"] and rows[0]["published_at"].startswith("2026-06-01")
    arts = news_search.to_articles(rows, "agent memory", ["agent memory"])
    assert len(arts) == 1                      # wire story dropped
    assert arts[0]["source_uri"] == "wired.com"
    assert arts[0]["authors"][0]["name"] == "Jane Doe"


def test_search_news_never_raises(monkeypatch):
    monkeypatch.setattr(news_search.glasser, "available", lambda: True)

    def boom(*a, **k):
        raise RuntimeError("provider down")
    monkeypatch.setattr(news_search.glasser, "run", boom)
    assert news_search.search_news("exa", "q", "2026-05-01", "2026-06-01") == []
    assert news_search.search_news("nope", "q", "2026-05-01", "2026-06-01") == []


def test_dataforseo_rows(monkeypatch):
    monkeypatch.setattr(news_search.glasser, "available", lambda: True)
    item = lambda url, author, day: {"url": url, "content_info": {
        "main_title": "Robots remember", "author": author, "snippet": "...",
        "date_published": f"{day} 10:15:00 +00:00"}}
    monkeypatch.setattr(news_search.glasser, "run", lambda *a, **k: {"output": {"tasks": [{"result": [{"items": [
        item("https://itbrief.news/a", "Jane Doe", "2026-11-20"),
        item("https://example.com/b", "None", "2026-11-21"),
        item("https://example.com/old", "John Roe", "2026-03-23"),   # outside the window
    ]}]}]}})
    rows = news_search.search_news("dataforseo", "AI memory", "2026-11-05", "2026-12-05", 100)
    assert [r["url"] for r in rows] == ["https://itbrief.news/a", "https://example.com/b"]
    assert rows[0]["authors"] == ["Jane Doe"] and rows[1]["authors"] == []

