"""Enrichment writes LinkedIn / X with their source; the report shows only those."""

from __future__ import annotations

from journofinder import aggregate, contacts, db, enrich, llm, report
from journofinder.config import BrandConfig


def _seed(tmp_path):
    dbp = tmp_path / "t.db"
    db.init_schema(dbp)
    conn = db.get_conn(dbp)
    aggregate.ingest_articles(conn, [
        {"url": "https://outlet.com/a1", "title": "Agents that remember", "body": "", "source_title": "Outlet",
         "source_uri": "outlet.com", "published_at": "2026-06-01", "keyword_matched": "agent memory",
         "authors": [{"name": "Jane Doe"}]},
        {"url": "https://other.com/b1", "title": "Weather today", "body": "", "source_title": "Other",
         "source_uri": "other.com", "published_at": "2026-06-02", "keyword_matched": "x",
         "authors": [{"name": "John Roe"}]},
    ])
    sid = db.create_search(conn, "Acme", "summary", ["agent memory"])
    return conn, sid


def test_enrichment_and_report(tmp_path, monkeypatch):
    conn, sid = _seed(tmp_path)
    js = aggregate.coverage_metrics(conn)
    jane = next(j for j in js if j["name"] == "Jane Doe")
    john = next(j for j in js if j["name"] == "John Roe")
    tiers = {jane["journalist_id"]: {"tier": "A", "rationale": "covers agent memory"},
             john["journalist_id"]: {"tier": "drop", "rationale": "off topic"}}
    for jid, t in tiers.items():
        conn.execute("INSERT INTO journo_tiers (search_id, journalist_id, tier, rationale) VALUES (?, ?, ?, ?)",
                     (sid, jid, t["tier"], t["rationale"]))
    seen = []
    monkeypatch.setattr(contacts, "lookup", lambda name, *a, **k: seen.append(name) or {
        "linkedin": "https://www.linkedin.com/in/janedoe", "twitter": "@janedoe", "author_page": "",
        "linkedin_source": "apollo", "twitter_source": "site"})
    monkeypatch.setattr(enrich, "fetch_texts", lambda urls: [{"url": urls[0], "text": "Memory is the moat."}])
    monkeypatch.setattr(llm, "extract_quotes", lambda name, arts, model=None: [
        {"quote": "Memory is the moat.", "date": "2026-06-01", "source": arts[0]["url"]}])

    stats = enrich.run_enrichment(conn, sid, tiers, js)
    assert seen == ["Jane Doe"]                         # dropped journalists are not looked up
    assert stats == {"targets": 1, "linkedin": 1, "twitter": 1, "quotes": 1}

    cfg = BrandConfig(brand="Acme", one_liner="Memory for agents", themes=["agent memory"])
    out = report.render(conn, sid, cfg, tmp_path / "r.html")
    page = (tmp_path / "r.html").read_text()
    assert out["tier_a"] == 1 and out["dropped"] == 1
    assert "linkedin.com/in/janedoe" in page and "x.com/janedoe" in page and "Apollo match" in page
    assert "Memory is the moat." in page
    assert "John Roe" not in page
    assert "@" not in (tmp_path / "r.csv").read_text().split("\n")[0]   # header has no email column
    assert "email" not in (tmp_path / "r.csv").read_text().split("\n")[0]
