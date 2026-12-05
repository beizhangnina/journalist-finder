"""Contact lookup and recent quotes for the Tier A / B journalists.

Contacts are LinkedIn and X only (no email): see contacts.lookup for the order
(the journalist's own pages first, then X user search and an Apollo person match).
Nothing is guessed: every profile passes a name check, and anything uncertain stays empty.

Quotes (Tier A, optional): the journalist's latest articles are fetched through
Glasser (exa:/contents, ~$0.001 per page) and a model picks 2-3 sharp claims, kept
only when they appear verbatim in the text.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import contacts, glasser, llm

logger = logging.getLogger("journofinder.enrich")

WORKERS = 6


def fetch_texts(urls: list[str], max_chars: int = 4000) -> list[dict]:
    """Article text for up to a few URLs via exa:/contents (one batched call)."""
    urls = [u for u in urls if u and u.startswith("http")]
    if not urls or not glasser.available():
        return []
    try:
        out = glasser.run("exa", "/contents", {"urls": urls, "maxCharacters": max_chars}, timeout=60)["output"] or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("article fetch failed: %s", exc)
        return []
    return [{"url": x.get("url"), "title": x.get("title"), "published_at": x.get("publishedDate"),
             "text": x.get("text") or ""} for x in out.get("results") or []]


def run_enrichment(
    conn: sqlite3.Connection,
    search_id: int,
    tiers: dict[int, dict],
    journalists: list[dict[str, Any]],
    *,
    paid_lookups: bool = True,
    quotes_top_n: int = 10,
    quotes_model: str | None = None,
) -> dict[str, int]:
    """LinkedIn / X for every A and B journalist; quotes for the first `quotes_top_n`
    Tier A journalists. Returns {targets, linkedin, twitter, quotes}."""
    order = [j for j in journalists if tiers.get(j["journalist_id"], {}).get("tier") in ("A", "B")]
    # SQLite connections do not cross threads: read inputs here, write results here.
    jobs = []
    for j in order:
        urls = [r["url"] for r in conn.execute(
            "SELECT url FROM articles WHERE journalist_id = ? ORDER BY published_at DESC LIMIT 3",
            (j["journalist_id"],)) if (r["url"] or "").startswith("http")]
        jobs.append((j, urls))
    a_ids = [j["journalist_id"] for j, _ in jobs if tiers[j["journalist_id"]]["tier"] == "A"][:quotes_top_n]

    def one(job):
        j, urls = job
        found = contacts.lookup(j["name"], j.get("outlet"), j.get("outlet_uri"), urls, paid=paid_lookups)
        quotes = []
        if j["journalist_id"] in a_ids and urls:
            quotes = llm.extract_quotes(j["name"], fetch_texts(urls[:2]), model=quotes_model)
        return j["journalist_id"], found, quotes

    stats = {"targets": len(jobs), "linkedin": 0, "twitter": 0, "quotes": 0}
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for jid, found, quotes in ex.map(one, jobs):
            conn.execute(
                "UPDATE journalists SET linkedin = COALESCE(NULLIF(?, ''), linkedin), "
                "twitter = COALESCE(NULLIF(?, ''), twitter), author_page = COALESCE(NULLIF(?, ''), author_page) "
                "WHERE id = ?",
                (found["linkedin"], found["twitter"], found["author_page"], jid))
            conn.execute(
                "INSERT OR REPLACE INTO enrichment (search_id, journalist_id, linkedin_source, twitter_source, "
                "recent_quotes_json) VALUES (?, ?, ?, ?, ?)",
                (search_id, jid, found["linkedin_source"] or None, found["twitter_source"] or None,
                 json.dumps(quotes, ensure_ascii=False)))
            stats["linkedin"] += bool(found["linkedin"])
            stats["twitter"] += bool(found["twitter"])
            stats["quotes"] += bool(quotes)
    conn.commit()
    logger.info("enrich: %d journalists, LinkedIn %d, X %d, quotes %d",
                stats["targets"], stats["linkedin"], stats["twitter"], stats["quotes"])
    return stats
