"""Web top-up: journalists and newsletter writers the news search missed.

Glasser web search on "<theme> reporter" style queries, then a cheap model reads the
titles / snippets / URLs and keeps only results with an individual byline at an
editorial outlet or an independent newsletter. Output has the same shape as
news_search.fetch_articles, so it joins the same aggregation:

  {url, title, body, source_title, source_uri, published_at, keyword_matched,
   authors: [{name, uri, is_agency}], source: 'web'}
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .. import glasser, llm
from ..textutil import host_of, is_low_quality_source

logger = logging.getLogger("journofinder.web_discovery")


def _candidate_to_article(c: dict, keyword: str) -> dict[str, Any] | None:
    name = (c.get("name") or "").strip()
    url = (c.get("article_url") or c.get("url") or "").strip()
    title = (c.get("article_title") or c.get("title") or "").strip()
    if not name or not url or is_low_quality_source(url, title):
        return None
    return {
        "url": url,
        "title": title or f"(coverage by {name})",
        "body": (c.get("snippet") or "").strip(),
        "source_title": (c.get("outlet") or "").strip() or None,
        "source_uri": (c.get("outlet_uri") or "").strip() or host_of(url),
        "published_at": None,
        "keyword_matched": keyword,
        "authors": [{"name": name, "uri": "", "is_agency": False}],
        "source": "web",
    }


def discover_web_journalists(themes: list[str], competitors: list[str], *, queries: int = 6,
                             per_query: int = 10, model: str | None = None) -> list[dict[str, Any]]:
    """Top-up candidates as article dicts. No Glasser key -> []."""
    if not glasser.available():
        return []
    terms = [*themes, *competitors][:queries]
    if not terms:
        return []
    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(lambda t: glasser.search(f"{t} reporter OR journalist OR newsletter", per_query), terms))
    rows = [r for rs in results for r in rs]
    topics = ", ".join([*themes, *competitors][:10])
    candidates = llm.extract_journalists(rows, topics, model=model)

    by_url = {r.get("url"): r for r in rows}
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for c in candidates:
        # keep only URLs the search actually returned (no invented articles)
        if (c.get("article_url") or "") not in by_url:
            continue
        art = _candidate_to_article({**c, "snippet": by_url[c["article_url"]].get("snippet", "")},
                                    terms[0])
        if not art:
            continue
        sig = (art["authors"][0]["name"].lower(), (art["source_uri"] or "").lower())
        if sig not in seen:
            seen.add(sig)
            out.append(art)
    logger.info("web top-up: %d journalist candidates from %d results", len(out), len(rows))
    return out
