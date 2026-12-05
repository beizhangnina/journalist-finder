"""LinkedIn / X lookup for one journalist. Real sources only, never guessed.

Order (cheapest first; benchmarked in benchmarks/contacts.md):

  1. free   The journalist's own article pages and the outlet's author page: the
            `twitter:creator` tag, rel=author links, and LinkedIn / X links on the author
            page. Plain HTTP, no spend.
  2. X      anyapi:/twitter.search_users on the name (~$0.0005): an account whose display
            name is the journalist's and whose bio mentions the outlet or reporting.
  3. LinkedIn
            apollo:/api/v1/people/match on name + outlet domain (~$0.02, free when no match),
            then one Glasser web search "<name> <outlet> linkedin" (~$0.001).

Each step runs only for what the earlier steps did not find. Every candidate passes a
name check, so a colleague's or the outlet's own account is not taken for the reporter's.
"""

from __future__ import annotations

import html as htmllib
import logging
import random
import re
import time
import unicodedata
from typing import Callable
from urllib.parse import unquote, urljoin, urlparse

import httpx

from . import glasser

logger = logging.getLogger("journofinder.contacts")

_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

X_USER_SEARCH = "anyapi:/twitter.search_users"
LINKEDIN_MATCH = "apollo:/api/v1/people/match"

_TW_SKIP = {"share", "intent", "home", "search", "hashtag", "i", "login", "signup", "explore",
            "settings", "privacy", "tos", "about", "x", "twitter", "messages", "notifications"}
_JOURNO_WORDS = ("reporter", "journalist", "writer", "editor", "correspondent", "columnist",
                 "author", "covering", "covers", "contributor", "producer", "host", "newsletter")
_AUTHOR_PATH_RE = re.compile(r"/(?:author|authors|people|person|staff|profile|profiles|contributor|"
                             r"contributors|writer|writers|journalist|journalists|by|team|bio)/", re.I)
_SOCIAL_URL_RE = re.compile(r"https?://(?:[a-z]{2,3}\.)?(?:www\.)?(linkedin\.com|twitter\.com|x\.com)/([^\s\"'<>)]+)", re.I)
_TW_META_RE = re.compile(r'<meta[^>]+(?:name|property)=["\']twitter:creator["\'][^>]*>', re.I)
_CONTENT_RE = re.compile(r'content=["\']@?([A-Za-z0-9_]{1,15})["\']', re.I)
_HREF_RE = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)


# ---------- names ----------

def norm_name(text: str) -> str:
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z]+", t))


def _tokens(name: str) -> list[str]:
    return [t for t in norm_name(name).split() if len(t) >= 2]


def belongs(handle: str, name: str) -> bool:
    """Does a LinkedIn slug / X handle belong to `name`? It must contain the last name
    (>= 3 letters), and either the first name or its initial next to the last name.
    "vmsong", "victoriasong", "victoria-song-12ab" all match "Victoria Song";
    "TheVerge" and "songbird" do not."""
    toks = _tokens(name)
    h = re.sub(r"[^a-z]", "", unquote(handle or "").lower())
    if len(toks) < 2 or len(h) < 4:
        return False
    first, last = toks[0], toks[-1]
    if len(last) < 3 or last not in h:
        return False
    if first in h:
        return True
    i = h.find(last)
    return (i > 0 and h[i - 1] == first[0]) or h.startswith(first[0]) or h.endswith(last + first[0])


def _same_person(display: str, name: str) -> bool:
    """Display name equals the journalist's name, ignoring accents, case and middle names."""
    a, b = norm_name(display).split(), norm_name(name).split()
    return bool(a and b) and a[0] == b[0] and a[-1] == b[-1]


# ---------- link extraction ----------

def social_links(text: str) -> tuple[list[str], list[str]]:
    """LinkedIn /in/ slugs and X handles linked in a page. Share / intent links and
    embedded posts (x.com/<someone>/status/...) are skipped."""
    li: list[str] = []
    tw: list[str] = []
    for host, path in _SOCIAL_URL_RE.findall(unquote(htmllib.unescape(text or ""))):
        segs = [p for p in re.split(r"[?#&]", path)[0].split("/") if p]
        if not segs:
            continue
        if host.lower() == "linkedin.com":
            if segs[0].lower() == "in" and len(segs) > 1:
                li.append(segs[1])
        elif (re.fullmatch(r"[A-Za-z0-9_]{1,15}", segs[0]) and segs[0].lower() not in _TW_SKIP
              and not (len(segs) > 1 and segs[1].lower() in ("status", "statuses"))):
            tw.append(segs[0])
    return list(dict.fromkeys(li)), list(dict.fromkeys(tw))


def twitter_creator(page: str) -> list[str]:
    out = []
    for tag in _TW_META_RE.findall(page or ""):
        m = _CONTENT_RE.search(tag)
        if m:
            out.append(m.group(1))
    return out


def author_pages(page: str, base_url: str, name: str) -> list[str]:
    """Links on an article page that look like this journalist's author page: same site,
    an author-ish path, and a name token in the path or the link text."""
    host = (urlparse(base_url).hostname or "").lower().removeprefix("www.")
    toks = [t for t in _tokens(name) if len(t) >= 3]
    out: list[str] = []
    for href, label in _HREF_RE.findall(page or ""):
        url = urljoin(base_url, htmllib.unescape(href))
        h = (urlparse(url).hostname or "").lower().removeprefix("www.")
        if not h or not (h == host or h.endswith("." + host) or host.endswith("." + h)):
            continue
        path = urlparse(url).path.lower()
        text = norm_name(re.sub(r"<[^>]+>", " ", label))
        if (_AUTHOR_PATH_RE.search(path) or 'rel="author"' in label) and any(t in path or t in text for t in toks):
            out.append(url.split("#")[0])
    return list(dict.fromkeys(out))[:2]


def _fetch(url: str) -> str:
    try:
        r = httpx.get(url, headers={"User-Agent": _UA, "Accept": "text/html"}, timeout=10, follow_redirects=True)
        if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
            return r.text[:600_000]
    except Exception:
        pass
    return ""


def free_socials(name: str, article_urls: list[str], fetch: Callable[[str], str] | None = None,
                 max_articles: int = 2) -> dict[str, str]:
    """LinkedIn slug / X handle from the journalist's article pages and author page.
    Returns {"linkedin", "twitter", "author_page"} (empty strings when not found)."""
    fetch = fetch or _fetch
    li = tw = page_url = ""
    for url in article_urls[:max_articles]:
        page = fetch(url)
        if not page:
            continue
        for h in twitter_creator(page):
            if not tw and belongs(h, name):
                tw = h
        pages = author_pages(page, url, name)
        for ap in pages:
            page_url = page_url or ap
            text = fetch(ap)
            lis, tws = social_links(text)
            li = li or next((s for s in lis if belongs(s, name)), "")
            tw = tw or next((h for h in tws if belongs(h, name)), "")
            if li and tw:
                break
        if not (li and tw):
            # some outlets put the author's links in the article byline itself
            lis, tws = social_links(page)
            li = li or next((s for s in lis if belongs(s, name)), "")
            tw = tw or next((h for h in tws if belongs(h, name)), "")
        if li and tw:
            break
    return {"linkedin": li, "twitter": tw, "author_page": page_url}


# ---------- paid lookups ----------

def _outlet_words(outlet: str | None, outlet_uri: str | None) -> list[str]:
    """Words that identify the outlet in a bio: its name words (4+ letters) and the first
    label of its domain (3+ letters, so "vox.com" gives "vox")."""
    generic = ("news", "daily", "times", "media", "magazine", "the", "www")
    host = (outlet_uri or "").lower().removeprefix("www.")
    words = [w for w in norm_name(outlet or "").split() if len(w) >= 4]
    words += [host.split(".")[0]] if len(host.split(".")[0]) >= 3 else []
    return [w for w in dict.fromkeys(words) if w not in generic]


def x_from_search(name: str, outlet: str | None = None, outlet_uri: str | None = None) -> str:
    """X handle via X user search (~$0.0005). Among accounts with the journalist's name,
    take the one whose bio names the outlet; failing that, the only one whose bio says
    they report or write. Anything ambiguous returns ""."""
    if not glasser.available() or not name:
        return ""
    prov, ep = glasser.parse_spec(X_USER_SEARCH)
    out: dict = {}
    for attempt in range(4):
        try:
            out = glasser.run(prov, ep, {"query": name}, timeout=60, max_wait=90)["output"] or {}
            break
        except Exception as exc:  # noqa: BLE001
            if "429" in str(exc) and attempt < 3:   # the X source rate-limits bursts
                time.sleep(2 ** attempt + random.random())
                continue
            logger.warning("X user search failed for %s: %s", name, exc)
            return ""
    data = (out.get("output") or {}).get("data") or out.get("data") or {}
    items = data.get("users") or data.get("items") or []
    outlet_keys = _outlet_words(outlet, outlet_uri)
    by_outlet: list[str] = []
    by_role: list[str] = []
    for u in items if isinstance(items, list) else []:
        if not isinstance(u, dict):
            continue
        handle = u.get("username") or u.get("screen_name") or u.get("handle") or ""
        display = u.get("name") or u.get("displayName") or ""
        bio = (u.get("bio") or u.get("description") or "").lower()
        if not handle or not _same_person(display, name):
            continue
        if any(k in re.sub(r"[^a-z0-9]", "", bio) for k in outlet_keys):
            by_outlet.append(handle)
        elif any(k in bio for k in _JOURNO_WORDS):
            by_role.append(handle)
    for hits in (by_outlet, by_role):
        if len({h.lower() for h in hits}) == 1:
            return hits[0]
        if hits:
            return ""   # several same-name accounts: do not guess
    return ""


def linkedin_from_apollo(name: str, outlet_uri: str | None) -> str:
    """LinkedIn slug via Apollo person match on name + outlet domain (~$0.02; no match is
    free). The returned person must have the same name."""
    if not glasser.available() or not name or not outlet_uri:
        return ""
    prov, ep = glasser.parse_spec(LINKEDIN_MATCH)
    try:
        out = glasser.run(prov, ep, {"name": name, "domain": outlet_uri}, timeout=60, max_wait=90)["output"] or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Apollo match failed for %s: %s", name, exc)
        return ""
    person = out.get("person") or {}
    full = person.get("name") or " ".join(filter(None, (person.get("first_name"), person.get("last_name"))))
    m = re.search(r"linkedin\.com/in/([^/?#]+)", person.get("linkedin_url") or "")
    if m and _same_person(full, name):
        return unquote(m.group(1))
    return ""


def linkedin_from_web(name: str, outlet: str | None) -> str:
    """LinkedIn slug from one Glasser web search ("<name>" <outlet> linkedin, ~$0.001):
    the first linkedin.com/in/ result whose slug passes the name check."""
    if not glasser.available() or not name:
        return ""
    for r in glasser.search(f'"{name}" {outlet or ""} linkedin'.strip(), 10):
        lis, _ = social_links(r.get("url", ""))
        hit = next((s for s in lis if belongs(s, name)), "")
        if hit:
            return hit
    return ""


def lookup(name: str, outlet: str | None, outlet_uri: str | None, article_urls: list[str], *,
           paid: bool = True) -> dict[str, str]:
    """LinkedIn / X for one journalist -> {"linkedin": url, "twitter": "@handle",
    "author_page": url, "linkedin_source", "twitter_source"}; missing values are ""."""
    res = free_socials(name, article_urls)
    out = {"linkedin": "", "twitter": "", "author_page": res["author_page"],
           "linkedin_source": "", "twitter_source": ""}
    li, tw = res["linkedin"], res["twitter"]
    if li:
        out["linkedin_source"] = "site"
    if tw:
        out["twitter_source"] = "site"
    if paid and not tw:
        tw = x_from_search(name, outlet, outlet_uri)
        out["twitter_source"] = "x-search" if tw else ""
    if paid and not li:
        li = linkedin_from_apollo(name, outlet_uri)
        out["linkedin_source"] = "apollo" if li else ""
    if paid and not li:
        li = linkedin_from_web(name, outlet)
        out["linkedin_source"] = "web" if li else ""
    if li:
        out["linkedin"] = f"https://www.linkedin.com/in/{li}"
    if tw:
        out["twitter"] = "@" + tw
    return out
