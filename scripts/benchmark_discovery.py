"""Benchmark Glasser news-search providers against earlier Journalist Finder reports.

Earlier campaign reports (HTML from `journofinder campaign/show`) are the reference set.
For each report the script rebuilds that campaign's 30-day window (ending on the report's
latest article date), re-runs the keyword searches through every candidate provider, reads
the bylines, and measures how many of the report's Tier-A and Tier-A+B journalists come
back, before any LLM scoring. It also counts bylines per source (in the search result,
free page fetch, paid exa:/contents) and the Glasser spend.

Keywords come from the report's Themes / Competitors chips when present; otherwise from
--brand-dir/<slug>.yaml (brand, themes, competitors).

Output is aggregate numbers only (markdown on stdout): no journalist names, contacts or
report text, so it is safe to commit. Raw Runs are cached in --cache (gitignored) so a
rerun or a second pass does not pay twice.

Usage:
  GLASSER_API_KEY=... python scripts/benchmark_discovery.py "sample-reports" \
      [--providers exa,brave,firecrawl,tinyfish] [--keywords 8] [--per-query 25] \
      [--brand-dir examples/brands] [--max-spend 5] [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import html as htmllib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from journofinder import glasser
from journofinder.sources import news_search

# ---------- report parsing ----------


@dataclass
class Journalist:
    name: str
    outlet: str
    tier: str
    linkedin: str = ""   # slug, lowercase
    twitter: str = ""    # handle, lowercase


@dataclass
class Report:
    label: str
    brand: str
    until: str
    keywords: list[str]
    journalists: list[Journalist] = field(default_factory=list)


_CARD_RE = re.compile(r'<div class="card (A|B)">(.*?)(?=<div class="card [AB]">|<div class="sec">|</body>)', re.S)
_NM_RE = re.compile(r'<div class="nm">(.*?)<span', re.S)
_META_RE = re.compile(r'<div class="meta">(.*?)·', re.S)
_LI_RE = re.compile(r"linkedin\.com/in/([A-Za-z0-9\-_%]+)", re.I)
_X_RE = re.compile(r"(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})\b", re.I)
_DATE_RE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
_PREP_RE = re.compile(r"Prepared (20\d\d-\d\d-\d\d)")


def _text(s: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def _chips(page: str, label: str) -> list[str]:
    m = re.search(rf'<div class="chips-label">{label}</div><div class="chips">(.*?)</div>', page, re.S)
    return [_text(c) for c in re.findall(r'<span class="chip[^"]*">(.*?)</span>', m.group(1))] if m else []


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def parse_report(path: Path, brand_dir: Path | None) -> Report | None:
    page = path.read_text(encoding="utf-8", errors="ignore")
    title = _text(re.search(r"<title>(.*?)</title>", page, re.S).group(1)) if "<title>" in page else path.stem
    brand = re.split(r"\s+[·—-]\s+", title)[0].strip()
    prep = _PREP_RE.search(page)
    dates = sorted(_DATE_RE.findall(page))
    until = prep.group(1) if prep else (dates[-1] if dates else "")
    themes, comps = _chips(page, "Themes"), _chips(page, "Competitors")
    if not themes and brand_dir:
        for cand in brand_dir.glob("*.yaml"):
            if _slug(cand.stem) in _slug(brand) or _slug(brand) in _slug(cand.stem):
                cfg = yaml.safe_load(cand.read_text()) or {}
                themes, comps = list(cfg.get("themes") or []), list(cfg.get("competitors") or [])
                break
    if not themes or not until:
        return None
    journalists = []
    for tier, body in _CARD_RE.findall(page):
        nm = _NM_RE.search(body)
        if not nm:
            continue
        meta = _META_RE.search(body)
        li, tw = _LI_RE.search(body), _X_RE.search(body)
        journalists.append(Journalist(_text(nm.group(1)), _text(meta.group(1)) if meta else "", tier,
                                      li.group(1).lower() if li else "", tw.group(1).lower() if tw else ""))
    return Report(path.stem, brand, until, [brand, *themes, *comps], journalists)


def pick_keywords(r: Report, n: int) -> list[str]:
    """Brand first, then alternate from the front (themes) and the back (competitors) of
    the keyword list, so a small n still covers both."""
    brand, rest = r.keywords[0], r.keywords[1:]
    out = [brand]
    i, j = 0, len(rest) - 1
    while len(out) < n and i <= j:
        out.append(rest[i]); i += 1
        if len(out) < n and i <= j:
            out.append(rest[j]); j -= 1
    return out


# ---------- name matching ----------

def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z ]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def name_key(s: str) -> str:
    """First + last token: 'Panashe Matemba-Mutasa' and 'Panashe Matemba Mutasa' agree,
    and so do 'Richard L. Wells' and 'Richard Wells'."""
    t = norm_name(s).split()
    return f"{t[0]} {t[-1]}" if len(t) >= 2 else " ".join(t)


# ---------- cached searches ----------

class Runner:
    def __init__(self, cache: Path, max_spend: Decimal, dry: bool):
        self.cache, self.max_spend, self.dry = cache, max_spend, dry
        cache.mkdir(parents=True, exist_ok=True)
        self.calls = 0
        self.cached = 0

    def _path(self, *parts: str) -> Path:
        return self.cache / (hashlib.sha1("|".join(parts).encode()).hexdigest() + ".json")

    def search(self, provider: str, q: str, since: str, until: str, n: int) -> list[dict] | None:
        p = self._path("news", provider, q, since, until, str(n))
        if p.exists():
            self.cached += 1
            return json.loads(p.read_text())
        if self.dry:
            return None
        if glasser.spend() >= self.max_spend:
            raise SystemExit(f"spend cap ${self.max_spend} reached")
        self.calls += 1
        rows = news_search.search_news(provider, q, since, until, n)
        p.write_text(json.dumps(rows))
        return rows

    def bylines(self, rows: list[dict]) -> dict[str, int]:
        """Fill bylines, caching per URL: (names, source)."""
        stats = defaultdict(int)
        todo = []
        for r in rows:
            if r.get("authors"):
                r["_src"] = "search"
                continue
            p = self._path("byline", r["url"])
            if p.exists():
                names, src = json.loads(p.read_text())
                r["authors"], r["_src"] = names, src
            else:
                todo.append(r)
        if todo and not self.dry:
            if glasser.spend() >= self.max_spend:
                raise SystemExit(f"spend cap ${self.max_spend} reached")
            news_search.fill_bylines(todo, free=True, paid=False)
            for r in todo:
                if r.get("authors"):
                    r["_src"] = "free"
            rest = [r for r in todo if not r.get("authors")]
            news_search.fill_bylines(rest, free=False, paid=True)
            for r in rest:
                r["_src"] = "paid" if r.get("authors") else "none"
            for r in todo:
                self._path("byline", r["url"]).write_text(json.dumps([r.get("authors") or [], r["_src"]]))
        for r in rows:
            stats[r.get("_src", "none")] += 1
        return stats


# ---------- main ----------

def window(until: str, days: int = 30) -> tuple[str, str]:
    end = datetime.strptime(until, "%Y-%m-%d")
    return (end - timedelta(days=days)).strftime("%Y-%m-%d"), until


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("reports")
    ap.add_argument("--providers", default="exa,brave,firecrawl,tinyfish")
    ap.add_argument("--keywords", type=int, default=8)
    ap.add_argument("--per-query", type=int, default=25)
    ap.add_argument("--brand-dir", default="examples/brands")
    ap.add_argument("--cache", default=".bench-cache")
    ap.add_argument("--max-spend", default="5")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    providers = [p.strip() for p in a.providers.split(",") if p.strip()]
    reports = [r for r in (parse_report(p, Path(a.brand_dir)) for p in sorted(Path(a.reports).glob("*.html"))) if r]
    run = Runner(Path(a.cache), Decimal(a.max_spend), a.dry_run)

    print(f"# Discovery benchmark ({len(reports)} reports, {a.keywords} keywords each, "
          f"{a.per_query} results per query)\n")
    print("| report | window end | keywords | Tier A | Tier A+B |\n|---|---|---:|---:|---:|")
    for i, r in enumerate(reports):
        print(f"| R{i + 1} | {r.until} | {min(a.keywords, len(r.keywords))} | "
              f"{sum(j.tier == 'A' for j in r.journalists)} | {len(r.journalists)} |")
    if a.dry_run:
        n = len(reports) * a.keywords * len(providers)
        print(f"\nDry run: {n} searches planned.")

    # rows per (report, provider)
    found: dict[tuple[int, str], list[dict]] = defaultdict(list)
    jobs = [(i, p, k, *window(r.until)) for i, r in enumerate(reports)
            for p in providers for k in pick_keywords(r, a.keywords)]
    with ThreadPoolExecutor(max_workers=8) as ex:
        for (i, p, *_), got in zip(jobs, ex.map(lambda j: run.search(j[1], j[2], j[3], j[4], a.per_query), jobs)):
            found[(i, p)] += got or []

    if a.dry_run:
        return 0

    src_stats: dict[str, dict[str, int]] = {}
    for p in providers:
        all_rows = [x for i in range(len(reports)) for x in found[(i, p)]]
        uniq = {x["url"]: x for x in all_rows}
        src_stats[p] = run.bylines(list(uniq.values()))
        for x in all_rows:
            u = uniq[x["url"]]
            x["authors"], x["_src"] = u.get("authors"), u.get("_src")

    def score(members: list[str]) -> dict:
        hit_a = tot_a = hit_ab = tot_ab = 0
        people = 0
        articles = 0
        for i, r in enumerate(reports):
            names = set()
            urls = set()
            for p in members:
                for x in found[(i, p)]:
                    urls.add(x["url"])
                    for n in x.get("authors") or []:
                        names.add(name_key(n))
            articles += len(urls)
            people += len(names)
            a_set = {name_key(j.name) for j in r.journalists if j.tier == "A"}
            ab_set = {name_key(j.name) for j in r.journalists}
            hit_a += len(a_set & names); tot_a += len(a_set)
            hit_ab += len(ab_set & names); tot_ab += len(ab_set)
        return {"a": (hit_a, tot_a), "ab": (hit_ab, tot_ab), "people": people, "articles": articles}

    print("\n## Byline coverage per provider (unique articles)\n")
    print("| provider | articles | byline in result | free page fetch | exa:/contents | none |\n|---|---:|---:|---:|---:|---:|")
    for p in providers:
        s = src_stats[p]
        tot = sum(s.values()) or 1
        print(f"| {p} | {tot} | {s['search']} | {s['free']} | {s['paid']} | {s['none']} ({100 * s['none'] // tot}%) |")

    print("\n## Recall of the reports' journalists (before LLM scoring)\n")
    print("| provider(s) | Tier A | Tier A+B | distinct bylines | articles |\n|---|---:|---:|---:|---:|")
    combos = [[p] for p in providers]
    for k in range(2, len(providers) + 1):
        if k == 2:
            combos += [[x, y] for xi, x in enumerate(providers) for y in providers[xi + 1:]]
        elif k == len(providers):
            combos.append(list(providers))
    for c in combos:
        s = score(c)
        (ha, ta), (hab, tab) = s["a"], s["ab"]
        print(f"| {' + '.join(c)} | {ha}/{ta} ({100 * ha // max(ta, 1)}%) | {hab}/{tab} ({100 * hab // max(tab, 1)}%) | "
              f"{s['people']} | {s['articles']} |")

    print(f"\nGlasser spend this run: ${glasser.spend()} over {run.calls} new searches "
          f"({run.cached} served from cache).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
