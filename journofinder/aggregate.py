"""Aggregation: turn articles into journalists.

News search returns articles with bylines. One article can have several authors, and
one journalist shows up in several articles. Here bylines are normalised and
deduplicated into journalists / articles, and each journalist gets coverage metrics:
articles in the window, latest date and their recent headlines ("signal").

Dropped: institutional bylines (Editorial Team, Staff), agencies, and wire services,
since there is no individual reporter to pitch.
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from . import db
from .textutil import clean_byline, is_outlet_name, is_wire_source, looks_like_person, normalize_author_name

logger = logging.getLogger("journofinder.aggregate")


def ingest_articles(conn: sqlite3.Connection, articles: list[dict[str, Any]]) -> int:
    """Write journalists + articles; return the number of journalists stored.

    A multi-author article is stored once, under its first valid author (the URL is
    UNIQUE). That is deliberate: one story counts for its lead writer, instead of
    padding every co-author's coverage.
    """
    for art in articles:
        outlet_uri = art.get("source_uri")
        if is_wire_source(outlet_uri, art.get("url")) or "webvpn" in (outlet_uri or ""):
            continue
        wrote_for_url = False
        for a in art.get("authors") or []:
            name = clean_byline(a.get("name") or "", art.get("source_title") or outlet_uri)
            if a.get("is_agency") or not looks_like_person(name) or is_outlet_name(name, outlet_uri):
                continue
            jid = db.upsert_journalist(
                conn, name=name, name_normalized=normalize_author_name(name),
                outlet=art.get("source_title"), outlet_uri=outlet_uri,
                source=art.get("source", "news"),
            )
            if not wrote_for_url:
                db.insert_article(
                    conn, journalist_id=jid, url=art.get("url") or "", title=art.get("title") or "",
                    body=art.get("body") or "", source_title=art.get("source_title"),
                    published_at=art.get("published_at"), keyword_matched=art.get("keyword_matched"),
                )
                wrote_for_url = True
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM journalists").fetchone()[0]
    logger.info("aggregate: %d journalists in the database", total)
    return int(total)


def coverage_metrics(conn: sqlite3.Connection, signal_titles: int = 5) -> list[dict[str, Any]]:
    """Coverage per journalist, most articles (then most recent) first.

    Returns {journalist_id, name, outlet, outlet_uri, article_count, latest_date, signal};
    signal = their latest headlines joined, the input for scoring, tiering and pitching.
    """
    rows = conn.execute(
        """
        SELECT j.id AS journalist_id, j.name, j.outlet, j.outlet_uri,
               COUNT(a.id) AS article_count, MAX(a.published_at) AS latest_date
        FROM journalists j
        JOIN articles a ON a.journalist_id = j.id
        GROUP BY j.id
        ORDER BY article_count DESC, latest_date DESC
        """
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        titles = conn.execute(
            "SELECT title FROM articles WHERE journalist_id = ? ORDER BY published_at DESC LIMIT ?",
            (r["journalist_id"], signal_titles),
        ).fetchall()
        out.append({**dict(r), "signal": " | ".join(t["title"] for t in titles if t["title"])})
    return out


def top_articles_for(conn: sqlite3.Connection, journalist_id: int, limit: int = 3) -> list[dict]:
    """A journalist's latest articles (pitch and quote input)."""
    rows = conn.execute(
        "SELECT title, url, body, published_at FROM articles WHERE journalist_id = ? "
        "ORDER BY published_at DESC LIMIT ?",
        (journalist_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]
