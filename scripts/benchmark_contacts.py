"""Benchmark the LinkedIn / X lookup against earlier Journalist Finder reports.

Reference set: the journalists of earlier reports whose cards list a LinkedIn or X
profile AND who come back in the discovery benchmark (so their article URLs and outlet
domain are the same inputs the real pipeline would have). Run benchmark_discovery.py
first: this script reads its cache and makes no news searches.

Each lookup method runs separately, then the pipeline order (journofinder.contacts.lookup):

  free       article pages + the outlet's author page (no spend)
  x-search   anyapi:/twitter.search_users + name and bio check
  apollo     apollo:/api/v1/people/match on name + outlet domain
  web        Glasser web search "<name> <outlet> linkedin|twitter" + name check
  posts      scrapecreators:/v1/linkedin/search/posts (LinkedIn authors by name)

A result is "same" when it equals the report's profile, "other" when it differs, and
"none" when nothing was found. "other" is not always wrong: some earlier reports had
picked a different account, so the "other" rows are listed for a manual check with
--show-other (prints names and handles; do not commit that output).

Output: aggregate markdown on stdout. Lookups are cached in --cache.

Usage:
  GLASSER_API_KEY=... python scripts/benchmark_contacts.py sample-reports \
      [--methods free,x-search,apollo,web,posts] [--max-spend 2] [--limit 0]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_discovery import Runner, name_key, parse_report, pick_keywords, window  # noqa: E402

from journofinder import contacts, glasser  # noqa: E402
from journofinder.textutil import host_of  # noqa: E402


def _web(name: str, outlet: str) -> tuple[str, str]:
    rows = glasser.search(f'"{name}" {outlet} linkedin', 10) + glasser.search(f'"{name}" {outlet} twitter OR x.com', 10)
    li = tw = ""
    for r in rows:
        lis, tws = contacts.social_links(r.get("url", ""))
        li = li or next((s for s in lis if contacts.belongs(s, name)), "")
        tw = tw or next((h for h in tws if contacts.belongs(h, name)), "")
    return li, tw


def _posts(name: str, outlet: str) -> str:
    try:
        out = glasser.run("scrapecreators", "/v1/linkedin/search/posts", {"query": name}, timeout=60)["output"] or {}
    except Exception:
        return ""
    counts: dict[str, int] = defaultdict(int)
    import re
    from urllib.parse import unquote
    for it in out.get("posts") or []:
        a = it.get("author") if isinstance(it.get("author"), dict) else {}
        m = re.search(r"linkedin\.com/in/([^/?#]+)", a.get("url") or "")
        if m and contacts._same_person(a.get("name") or "", name):
            counts[unquote(m.group(1))] += 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    if ranked and ranked[0][1] >= 2 and not any(n >= 2 for _, n in ranked[1:]):
        return ranked[0][0]
    return ""


_CARD = re.compile(r'<div class="card [AB]">(.*?)(?=<div class="card [AB]">|<div class="sec">|</body>)', re.S)
_HREF = re.compile(r'href="(https?://[^"]+)"')


def report_cases(paths, reports):
    """Every report journalist with a reference LinkedIn / X, with the article URLs on their card."""
    out = []
    for path, r in zip(paths, reports):
        page = path.read_text(encoding="utf-8", errors="ignore")
        urls_by_name = {}
        for body in _CARD.findall(page):
            nm = re.search(r'<div class="nm">(.*?)<span', body, re.S)
            if nm:
                urls = [u for u in _HREF.findall(body)
                        if not re.search(r"linkedin\.com|twitter\.com|x\.com|mailto:", u)]
                urls_by_name[name_key(re.sub(r"<[^>]+>", "", nm.group(1)).strip())] = list(dict.fromkeys(urls))
        for j in r.journalists:
            urls = urls_by_name.get(name_key(j.name)) or []
            if (j.linkedin or j.twitter) and urls:
                out.append((j, urls[:3], host_of(urls[0])))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("reports")
    ap.add_argument("--methods", default="free,x-search,apollo,web,posts")
    ap.add_argument("--providers", default="exa,brave,firecrawl,tinyfish",
                    help="discovery providers whose cached results supply article URLs")
    ap.add_argument("--keywords", type=int, default=8)
    ap.add_argument("--per-query", type=int, default=25)
    ap.add_argument("--brand-dir", default="examples/brands")
    ap.add_argument("--cache", default=".bench-cache")
    ap.add_argument("--max-spend", default="2")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--show-other", action="store_true")
    ap.add_argument("--cases", choices=["discovered", "report"], default="discovered",
                    help="discovered: journalists the news search found again (its article URLs); "
                         "report: every journalist with a reference profile (the report's article URLs)")
    a = ap.parse_args()

    cache = Path(a.cache)
    run = Runner(cache, Decimal("0"), dry=True)       # cache only, no new searches
    pairs = [(p, parse_report(p, Path(a.brand_dir))) for p in sorted(Path(a.reports).glob("*.html"))]
    pairs = [(p, r) for p, r in pairs if r]
    reports = [r for _, r in pairs]
    providers = [p for p in a.providers.split(",") if p]

    # journalists with a reference profile who were recovered by discovery
    cases = []
    for r in reports if a.cases == "discovered" else []:
        since, until = window(r.until)
        rows = []
        for p in providers:
            for k in pick_keywords(r, a.keywords):
                rows += run.search(p, k, since, until, a.per_query) or []
        run.bylines(list({x["url"]: x for x in rows}.values()))
        by_url = {}
        for x in rows:
            p_ = run._path("byline", x["url"])
            if not x.get("authors") and p_.exists():
                x["authors"] = json.loads(p_.read_text())[0]
            by_url[x["url"]] = x
        for j in r.journalists:
            if not (j.linkedin or j.twitter):
                continue
            key = name_key(j.name)
            urls = [u for u, x in by_url.items() if any(name_key(n) == key for n in x.get("authors") or [])]
            if urls:
                cases.append((j, urls, host_of(urls[0])))
    if a.cases == "report":
        cases = report_cases([p for p, _ in pairs], reports)
    if a.limit:
        cases = cases[: a.limit]
    print(f"# Contact benchmark: {len(cases)} journalists "
          f"({sum(bool(j.linkedin) for j, _, _ in cases)} with a reference LinkedIn, "
          f"{sum(bool(j.twitter) for j, _, _ in cases)} with a reference X)\n")

    methods = [m for m in a.methods.split(",") if m]
    cap = Decimal(a.max_spend)

    def cached(tag: str, j, fn):
        p = cache / (hashlib.sha1(f"contact|{tag}|{j.name}|{j.outlet}".encode()).hexdigest() + ".json")
        if p.exists():
            return json.loads(p.read_text())
        if glasser.spend() >= cap:
            return None
        v = fn()
        p.write_text(json.dumps(v))
        return v

    def one(case):
        j, urls, host = case
        res = {}
        if "free" in methods:
            res["free"] = cached("free", j, lambda: contacts.free_socials(j.name, urls))
        if "x-search" in methods and j.twitter:
            res["x-search"] = cached("x", j, lambda: {"twitter": contacts.x_from_search(j.name, j.outlet, host)})
        if "apollo" in methods and j.linkedin:
            res["apollo"] = cached("apollo", j, lambda: {"linkedin": contacts.linkedin_from_apollo(j.name, host)})
        if "web" in methods:
            res["web"] = cached("web", j, lambda: dict(zip(("linkedin", "twitter"), _web(j.name, j.outlet))))
        if "posts" in methods and j.linkedin:
            res["posts"] = cached("posts", j, lambda: {"linkedin": _posts(j.name, j.outlet)})
        return res

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(one, cases))

    def verdict(got: str, want: str) -> str:
        if not got:
            return "none"
        def norm(x: str) -> str:  # url-encoding and accents differ between sources
            t = unicodedata.normalize("NFKD", unquote(x)).encode("ascii", "ignore").decode().lower()
            return re.sub(r"[^a-z0-9]", "", t)
        return "same" if norm(got) == norm(want) else "other"

    table: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    others = []
    for (j, _, _), res in zip(cases, results):
        for m, v in res.items():
            if v is None:
                continue
            for field, want in (("linkedin", j.linkedin), ("twitter", j.twitter)):
                if want and field in v:
                    vd = verdict(v[field], want)
                    table[(m, field)][vd] += 1
                    if vd == "other":
                        others.append((m, field, j.name, j.outlet, want, v[field]))
        # pipeline order (contacts.lookup): free, then x-search (X) / apollo (LinkedIn)
        free = res.get("free") or {}
        li = free.get("linkedin") or (res.get("apollo") or {}).get("linkedin", "")
        tw = free.get("twitter") or (res.get("x-search") or {}).get("twitter", "")
        if j.linkedin:
            table[("pipeline", "linkedin")][verdict(li, j.linkedin)] += 1
        if j.twitter:
            table[("pipeline", "twitter")][verdict(tw, j.twitter)] += 1
        # pipeline + web search as the last step
        web = res.get("web") or {}
        if j.linkedin:
            table[("pipeline + web", "linkedin")][verdict(li or web.get("linkedin", ""), j.linkedin)] += 1
        if j.twitter:
            table[("pipeline + web", "twitter")][verdict(tw or web.get("twitter", ""), j.twitter)] += 1

    print("| method | LinkedIn same / other / none | X same / other / none |\n|---|---|---|")
    for m in [*methods, "pipeline", "pipeline + web"]:
        cells = []
        for field in ("linkedin", "twitter"):
            t = table.get((m, field))
            cells.append(f"{t['same']} / {t['other']} / {t['none']}" if t else "—")
        print(f"| {m} | {cells[0]} | {cells[1]} |")
    print(f"\nGlasser spend this run: ${glasser.spend()}")
    if a.show_other:
        print("\n## Different from the report (check by hand; do not commit)\n")
        for o in others:
            print("- " + " | ".join(o))
    return 0


if __name__ == "__main__":
    sys.exit(main())
