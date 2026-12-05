"""Recent coverage search through Glasser: the primary discovery source.

For every keyword (brand, themes, competitors) a news search returns the articles
published in the campaign window. Each article's byline gives the journalist, and the
article's domain gives the outlet. Whoever keeps writing about the space is a target.

Providers (all on one GLASSER_API_KEY; chosen in benchmarks/discovery.md):

  exa        exa:/search, category "news"; returns the byline itself
  brave      brave:/news/search with a date-range freshness filter
  firecrawl  firecrawl:/v2/search, news source, custom date range
  tinyfish   tinyfish:/search, news domain type, after/before dates
  dataforseo dataforseo:/v3/content_analysis/search/live: an index of crawled article
             text, news pages only, with the byline and publish date on each row

Exa and DataForSEO return bylines. For the others, `fill_bylines` reads them from the article
pages: a free direct fetch of the page's author metadata first, then Exa's page-content
endpoint (exa:/contents, one batched call) for the pages that block plain fetches.

Output matches the old article dict, so aggregation does not change:
  {url, title, body, source_title, source_uri, published_at, sentiment,
   keyword_matched, authors: [{name, uri, is_agency}]}
"""

from __future__ import annotations

import html as htmllib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Iterable

import httpx

from .. import env, glasser
from ..textutil import clean_byline, host_of, is_low_quality_source, is_wire_source, looks_like_person

logger = logging.getLogger("journofinder.news_search")

DEFAULT_PROVIDERS = ["exa", "firecrawl"]
BYLINE_BATCH = 100          # exa:/contents accepts up to 100 URLs per call
FREE_FETCH_TIMEOUT = 8.0
FREE_FETCH_WORKERS = 8
_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


# ---------- dates ----------

def _day(iso: str | None) -> str:
    return (iso or "")[:10]


def _mdy(iso: str) -> str:
    d = datetime.strptime(_day(iso), "%Y-%m-%d")
    return f"{d.month}/{d.day}/{d.year}"


def _norm_date(raw: Any) -> str | None:
    """Provider dates ('2026-06-10T11:36:00', 'Jun 15, 2026', '2026-05-27 00:00:00 +00:00')
    -> ISO 8601, or None."""
    if not raw:
        return None
    s = str(raw).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}:\d{2}))?", s)
    if m:
        return f"{m.group(1)}T{m.group(2) or '00:00:00'}Z"
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%dT00:00:00Z")
        except ValueError:
            continue
    return None


# ---------- bylines ----------

_SPLIT_RE = re.compile(r"\s*(?:;|\band\b|&|\|)\s*", re.I)
_BY_RE = re.compile(r"^\s*(?:by|written by)\s+", re.I)


def split_authors(raw: Any) -> list[str]:
    """A provider byline -> individual names.

    "Sarah Crespi, Kevin McLean"      -> ["Sarah Crespi", "Kevin McLean"]
    "Noble, Alison"                   -> ["Alison Noble"]           (Last, First)
    "Burtsev, Mikhail, He, Yang-Hui"  -> ["Mikhail Burtsev", "Yang-Hui He"]
    "Annalisa Pawlosky, Google"       -> ["Annalisa Pawlosky"]      (org part dropped)
    """
    if not raw:
        return []
    if isinstance(raw, list):
        out: list[str] = []
        for x in raw:
            out += split_authors(x.get("name") if isinstance(x, dict) else x)
        return out
    s = _BY_RE.sub("", htmllib.unescape(str(raw))).strip()
    names: list[str] = []
    for chunk in _SPLIT_RE.split(s):
        parts = [p.strip() for p in chunk.split(",") if p.strip()]
        if not parts:
            continue
        if len(parts) >= 2 and len(parts) % 2 == 0 and all(len(p.split()) == 1 for p in parts):
            names += [f"{parts[i + 1]} {parts[i]}" for i in range(0, len(parts), 2)]
        elif len(parts) == 1:
            names.append(parts[0])
        else:
            names += [p for p in parts if len(p.split()) >= 2]
    seen: set[str] = set()
    out = []
    for n in names:
        n = clean_byline(re.sub(r"\s+", " ", n).strip(" ."))
        if n and n.lower() not in seen and looks_like_person(n):
            seen.add(n.lower())
            out.append(n)
    return out


_META_AUTHOR_RE = re.compile(
    r'<meta[^>]+(?:name|property)=["\'](?:author|article:author|parsely-author|sailthru\.author|dc\.creator)["\'][^>]*>',
    re.I)
_CONTENT_RE = re.compile(r'content=["\']([^"\']+)["\']', re.I)
_LDJSON_RE = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.I | re.S)


def _ld_authors(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, list):
        for x in obj:
            out += _ld_authors(x)
    elif isinstance(obj, dict):
        if "@graph" in obj:
            out += _ld_authors(obj["@graph"])
        a = obj.get("author")
        for x in (a if isinstance(a, list) else [a] if a else []):
            if isinstance(x, dict) and x.get("name") and str(x.get("@type", "Person")) in ("Person", "['Person']"):
                out.append(str(x["name"]))
            elif isinstance(x, str):
                out.append(x)
    return out


def bylines_from_html(page: str) -> list[str]:
    """Author names from a page's JSON-LD or author meta tags (no URLs)."""
    names: list[str] = []
    for block in _LDJSON_RE.findall(page or ""):
        try:
            names += _ld_authors(json.loads(block.strip()))
        except (ValueError, TypeError):
            continue
    if not names:
        for tag in _META_AUTHOR_RE.findall(page or ""):
            m = _CONTENT_RE.search(tag)
            if m and not m.group(1).startswith("http"):
                names.append(m.group(1))
    return split_authors(names)


def _free_byline(url: str) -> list[str]:
    try:
        r = httpx.get(url, headers={"User-Agent": _UA, "Accept": "text/html"},
                      timeout=FREE_FETCH_TIMEOUT, follow_redirects=True)
        if r.status_code != 200 or "html" not in r.headers.get("content-type", ""):
            return []
        return bylines_from_html(r.text[:400_000])
    except Exception:
        return []


def fill_bylines(rows: list[dict], *, free: bool = True, paid: bool = True,
                 fetch: Callable[[str], list[str]] | None = None) -> dict[str, int]:
    """Fill rows[i]["authors"] (list of names) where it is still empty. In place.

    1. free: GET the page and read JSON-LD / meta author tags.
    2. paid: exa:/contents for the rest, batched (~$0.001 per page).
    Returns {"free": n, "paid": n, "missing": n} counts of rows.
    """
    fetch = fetch or _free_byline
    todo = [r for r in rows if not r.get("authors") and r.get("url")]
    stats = {"free": 0, "paid": 0, "missing": 0}
    if free and todo:
        with ThreadPoolExecutor(max_workers=FREE_FETCH_WORKERS) as ex:
            for r, names in zip(todo, ex.map(lambda x: fetch(x["url"]), todo)):
                if names:
                    r["authors"] = names
                    stats["free"] += 1
        todo = [r for r in todo if not r.get("authors")]
    if paid and todo and glasser.available():
        by_url = {r["url"]: r for r in todo}
        urls = list(by_url)
        for i in range(0, len(urls), BYLINE_BATCH):
            chunk = urls[i:i + BYLINE_BATCH]
            try:
                res = glasser.run("exa", "/contents", {"urls": chunk, "maxCharacters": 1})
            except Exception as exc:  # noqa: BLE001
                logger.warning("byline lookup failed for %d pages: %s", len(chunk), exc)
                continue
            for x in (res["output"] or {}).get("results") or []:
                r = by_url.get(x.get("url") or x.get("id") or "")
                names = split_authors(x.get("author"))
                if r is not None and names:
                    r["authors"] = names
                    if not r.get("published_at"):
                        r["published_at"] = _norm_date(x.get("publishedDate"))
                    stats["paid"] += 1
    stats["missing"] = sum(1 for r in rows if not r.get("authors"))
    return stats


# ---------- providers ----------

def _row(url: str, title: str = "", snippet: str = "", date: Any = None,
         outlet: str = "", authors: Any = None) -> dict:
    return {"url": url, "title": title or "", "snippet": snippet or "",
            "published_at": _norm_date(date), "outlet": outlet or "",
            "authors": split_authors(authors)}


def _exa(query: str, since: str, until: str, n: int) -> list[dict]:
    res = glasser.run("exa", "/search", {
        "query": query, "category": "news", "numResults": min(max(n, 1), 100),
        "startPublishedDate": f"{_day(since)}T00:00:00Z", "endPublishedDate": f"{_day(until)}T23:59:59Z"})
    return [_row(x.get("url", ""), x.get("title"), x.get("text") or x.get("summary"),
                 x.get("publishedDate"), "", x.get("author"))
            for x in (res["output"] or {}).get("results") or [] if x.get("url")]


def _brave(query: str, since: str, until: str, n: int) -> list[dict]:
    res = glasser.run("brave", "/news/search", {
        "q": query, "count": min(max(n, 1), 50), "freshness": f"{_day(since)}to{_day(until)}"})
    out = []
    for x in (res["output"] or {}).get("results") or []:
        if x.get("url"):
            out.append(_row(x["url"], x.get("title"), x.get("description"), x.get("page_age"),
                            ((x.get("meta_url") or {}).get("hostname") or "")))
    return out


def _firecrawl(query: str, since: str, until: str, n: int) -> list[dict]:
    res = glasser.run("firecrawl", "/v2/search", {
        "query": query, "limit": min(max(n, 1), 100), "sources": ["news"],
        "tbs": f"cdr:1,cd_min:{_mdy(since)},cd_max:{_mdy(until)}"})
    news = ((res["output"] or {}).get("data") or {}).get("news") or []
    return [_row(x["url"], x.get("title"), x.get("snippet"), x.get("date")) for x in news if x.get("url")]


def _tinyfish(query: str, since: str, until: str, n: int) -> list[dict]:
    res = glasser.run("tinyfish", "/search", {
        "query": query, "domain_type": "news", "after_date": _day(since), "before_date": _day(until)})
    return [_row(x["url"], x.get("title"), x.get("snippet"), x.get("date"), x.get("publisher"))
            for x in (res["output"] or {}).get("results") or [] if x.get("url")][:n]


def _dataforseo(query: str, since: str, until: str, n: int) -> list[dict]:
    res = glasser.run("dataforseo", "/v3/content_analysis/search/live", {
        "keyword": query, "search_mode": "as_is", "page_type": ["news"], "limit": min(max(n, 1), 1000),
        "filters": [["content_info.date_published", ">=", f"{_day(since)} 00:00:00 +00:00"], "and",
                    ["content_info.date_published", "<=", f"{_day(until)} 23:59:59 +00:00"]]})
    out = []
    for task in (res["output"] or {}).get("tasks") or []:
        for result in task.get("result") or []:
            for x in result.get("items") or []:
                c = x.get("content_info") or {}
                author = c.get("author")
                if not x.get("url") or author in (None, "None", ""):
                    author = None
                day = _day(c.get("date_published"))
                if day and not (_day(since) <= day <= _day(until)):
                    continue  # the index occasionally returns an older page
                out.append(_row(x["url"], c.get("main_title") or c.get("title"), c.get("snippet"),
                                c.get("date_published"), "", author))
    return out


# name -> (search fn, list price per call at the default size, USD)
PROVIDERS: dict[str, tuple[Callable[[str, str, str, int], list[dict]], str]] = {
    "exa": (_exa, "0.007 + 0.001/result over 10"),
    "brave": (_brave, "0.005"),
    "firecrawl": (_firecrawl, "0.0005/result"),
    "tinyfish": (_tinyfish, "0.005"),
    "dataforseo": (_dataforseo, "0.024 + 0.000036/row"),
}


def search_news(provider: str, query: str, since: str, until: str, n: int = 25) -> list[dict]:
    """One news search -> rows {url, title, snippet, published_at, outlet, authors}. Never raises."""
    fn = PROVIDERS.get(provider, (None, ""))[0]
    if fn is None:
        logger.warning("unknown news provider %r; known: %s", provider, sorted(PROVIDERS))
        return []
    if not glasser.available():
        return []
    try:
        return fn(query, since, until, n)
    except Exception as exc:  # noqa: BLE001
        logger.warning("news search %s failed (%r): %s", provider, query, exc)
        return []


def _outlet_title(row: dict) -> str | None:
    if row.get("outlet") and "." not in row["outlet"]:
        return row["outlet"]
    return None


def to_articles(rows: Iterable[dict], keyword: str, keywords: list[str] | None = None) -> list[dict[str, Any]]:
    """Search rows with bylines -> article dicts for aggregate.ingest_articles."""
    kw_lower = [(k, k.lower()) for k in (keywords or []) if k]
    out = []
    for r in rows:
        url = r.get("url") or ""
        if not url or is_low_quality_source(url, r.get("title", "")):
            continue
        host = host_of(url)
        if is_wire_source(host, url):
            continue
        hay = (r.get("title", "") + "\n" + r.get("snippet", "")).lower()
        matched = next((k for k, kl in kw_lower if kl in hay), keyword)
        out.append({
            "url": url,
            "title": r.get("title", ""),
            "body": r.get("snippet", ""),
            "source_title": _outlet_title(r),
            "source_uri": host or None,
            "published_at": r.get("published_at"),
            "sentiment": None,
            "keyword_matched": matched,
            "authors": [{"name": a, "uri": "", "is_agency": False} for a in r.get("authors") or []],
            "source": "news",
        })
    return out


def providers_from_env(default: list[str] | None = None) -> list[str]:
    """JOURNO_NEWS_PROVIDERS, else the default list."""
    raw = env.get("JOURNO_NEWS_PROVIDERS")
    if raw:
        return [p.strip() for p in raw.split(",") if p.strip()]
    return list(default or DEFAULT_PROVIDERS)


def fetch_articles(
    keywords: list[str],
    *,
    since_iso: str,
    until_iso: str,
    providers: list[str] | None = None,
    per_query: int = 25,
    bylines: bool = True,
) -> list[dict[str, Any]]:
    """Search every keyword with every provider, fill missing bylines, return article dicts.

    One query per keyword (no OR-merging): separate queries keep author diversity high,
    which a merged OR query would collapse onto a few prolific outlets.
    """
    providers = providers or providers_from_env()
    if not glasser.available():
        logger.info("GLASSER_API_KEY is not set; skipping news search")
        return []
    rows_by_url: dict[str, tuple[dict, str]] = {}
    jobs = [(p, k) for k in keywords if k for p in providers]
    with ThreadPoolExecutor(max_workers=6) as ex:
        for (p, k), rows in zip(jobs, ex.map(lambda pk: search_news(pk[0], pk[1], since_iso, until_iso, per_query), jobs)):
            for r in rows:
                cur = rows_by_url.get(r["url"])
                if cur is None or (not cur[0].get("authors") and r.get("authors")):
                    rows_by_url[r["url"]] = (r, k)
    rows = [r for r, _ in rows_by_url.values()]
    if bylines:
        stats = fill_bylines(rows)
        logger.info("bylines: %d from search, %d free, %d paid, %d missing", len(rows) - sum(stats.values()),
                    stats["free"], stats["paid"], stats["missing"])
    out: list[dict] = []
    for r, k in rows_by_url.values():
        out += to_articles([r], k, keywords)
    logger.info("news search (%s): %d articles, %d with a byline", ",".join(providers), len(out),
                sum(1 for a in out if a["authors"]))
    return out
