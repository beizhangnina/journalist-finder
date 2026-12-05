"""Shared text helpers: author-name normalisation and source filters."""

from __future__ import annotations

import re
from urllib.parse import urlparse

# Obvious gambling / SEO-farm tokens: a hit in the domain or title drops the result.
_SPAM_TOKENS = (
    "togel", "sbobet", "nusabet", "slot88", "judi", "casino", "gacor",
    "pkv", "bandar", "situs", "prediksi", "toto", "bet365",
)

# Wire services and press-release sites: no individual reporter to pitch.
_WIRE_DOMAINS = (
    "prnewswire.com", "businesswire.com", "globenewswire.com", "newswire.com",
    "einpresswire.com", "accesswire.com", "prweb.com",
)

_BY_PREFIX_RE = re.compile(r"^\s*(by|written by|por|von)\s+", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")


def normalize_author_name(name: str) -> str:
    """Key for deduplicating bylines: no "By " prefix, single spaces, lower case.

    "By Sarah Perez" / "sarah perez" / "Sarah  Perez" -> "sarah perez"
    """
    if not name:
        return ""
    return _WS_RE.sub(" ", _BY_PREFIX_RE.sub("", name.strip())).strip().lower()


_JUNK = ("staff", "team", "editor", "editors", "editorial", "newsroom", "admin", "desk", "reporter",
         "correspondent", "guest", "press", "release", "contributor", "news", "wire", "bot",
         "post", "author", "by", "equipo", "redação", "redacao", "redacción", "redaccion",
         "redaktion", "rédaction", "finance", "media", "magazine", "insights", "agent")
# Latin script only (accents, hyphens, apostrophes and initials allowed): the outreach is to
# English-language media, and non-Latin bylines were mostly channel or desk names.
_PERSON_TOKEN_RE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿĀ-ž][A-Za-zÀ-ÖØ-öø-ÿĀ-ž'’.\-]*$")
_PLACE_SUFFIX_RE = re.compile(r"\s+(?:in|at|for|from|reporting from)\s+.*$", re.IGNORECASE)


def looks_like_person(name: str) -> bool:
    """Rough check that a byline is a person, not "Editorial Team", "Staff" or a channel."""
    words = (name or "").split()
    if not 2 <= len(words) <= 4:
        return False
    if any(w.lower().strip(".") in _JUNK or any(k in w.lower() for k in ("editorial", "redakt", "redac"))
           for w in words):
        return False
    # "DeepLearning.AI" is a brand; "J." or "J.R." are initials
    if any(re.search(r"[a-z]\.[A-Za-z]", w) for w in words):
        return False
    return all(_PERSON_TOKEN_RE.match(w) for w in words)


def is_outlet_name(name: str, outlet_uri: str | None) -> bool:
    """A byline that is the site's own name ("Context Window" on contextwindow.today)."""
    flat = re.sub(r"[^a-z]", "", (name or "").lower())
    host = re.sub(r"[^a-z]", "", (outlet_uri or "").lower())
    return len(flat) >= 5 and flat in host


def clean_byline(name: str, outlet: str | None = None) -> str:
    """"Cristina Criddle in San Francisco" -> "Cristina Criddle";
    "Parmy Olson Bloomberg View" (outlet Bloomberg) -> "Parmy Olson"."""
    n = _PLACE_SUFFIX_RE.sub("", _BY_PREFIX_RE.sub("", (name or "").strip()))
    words = n.split()
    outlet_words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", outlet or "")}
    for i in range(2, len(words)):
        if words[i].lower() in outlet_words:
            words = words[:i]
            break
    return " ".join(words)


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def is_wire_source(outlet_uri: str | None, url: str | None = None) -> bool:
    hay = " ".join(x for x in [(outlet_uri or "").lower(), (url or "").lower()] if x)
    return any(d in hay for d in _WIRE_DOMAINS)


def is_low_quality_source(url: str, title: str = "") -> bool:
    hay = (url + " " + title).lower()
    return any(tok in hay for tok in _SPAM_TOKENS)
