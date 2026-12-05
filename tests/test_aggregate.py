import tempfile
from pathlib import Path

from journofinder import aggregate, db


def _articles():
    return [
        {  # two by Sarah
            "url": "https://techcrunch.com/a1", "title": "AI agents go mainstream",
            "body": "...", "source_title": "TechCrunch", "source_uri": "techcrunch.com",
            "published_at": "2026-06-01T10:00:00Z", "keyword_matched": "AI agents",
            "authors": [{"name": "Sarah Perez", "uri": "", "is_agency": False}],
        },
        {
            "url": "https://techcrunch.com/a2", "title": "Memory layers for agents",
            "body": "...", "source_title": "TechCrunch", "source_uri": "techcrunch.com",
            "published_at": "2026-06-03T10:00:00Z", "keyword_matched": "agent memory",
            "authors": [{"name": "By Sarah Perez", "uri": "", "is_agency": False}],
        },
        {  # wire service: skipped
            "url": "https://prnewswire.com/x", "title": "Startup raises round",
            "body": "...", "source_title": "PR Newswire", "source_uri": "prnewswire.com",
            "published_at": "2026-06-02T10:00:00Z", "keyword_matched": "AI memory",
            "authors": [{"name": "Press Office", "uri": "", "is_agency": True}],
        },
        {  # institutional byline: no person, not stored
            "url": "https://example.com/y", "title": "Roundup",
            "body": "...", "source_title": "Example", "source_uri": "example.com",
            "published_at": "2026-06-02T10:00:00Z", "keyword_matched": "AI",
            "authors": [{"name": "Editorial Team", "uri": "", "is_agency": False}],
        },
    ]


def test_ingest_and_metrics():
    with tempfile.TemporaryDirectory() as d:
        dbp = Path(d) / "t.db"
        db.init_schema(dbp)
        conn = db.get_conn(dbp)
        try:
            aggregate.ingest_articles(conn, _articles())
            # only Sarah (the wire story and the institutional byline are dropped)
            metrics = aggregate.coverage_metrics(conn)
            assert len(metrics) == 1
            m = metrics[0]
            assert m["name"] == "Sarah Perez"
            assert m["outlet"] == "TechCrunch"
            assert m["article_count"] == 2  # "By Sarah Perez" is the same person
            assert "Memory layers" in m["signal"]
            # latest first
            tops = aggregate.top_articles_for(conn, m["journalist_id"], limit=3)
            assert tops[0]["title"] == "Memory layers for agents"
        finally:
            conn.close()
