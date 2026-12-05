"""Pick the cheapest LLM per stage that stays close to a strong reference.

Earlier Journalist Finder reports (HTML) are the ground truth:

  relevance  re-score report journalists from their name, outlet and the headlines the
             report cites; Spearman rank correlation with the report's scores and with
             the reference model's scores
  classify   re-tier report journalists (A / B / drop) in pipeline-sized batches;
             agreement with the report's tier and with the reference model; how many
             of the report's journalists get dropped
  pitch      angles + pitch email for report journalists; a blind judge (the reference
             model) scores each package 1-10 for specificity, accuracy and usefulness
  quotes     verbatim claims from the same fetched articles (Glasser exa:/contents);
             quotes kept after the grounding check vs quotes dropped as not found

Every model sees identical inputs. Output is aggregate numbers only (markdown on
stdout): no journalist names, report contents or keys.

Usage:
  python scripts/benchmark_llm.py sample-reports [--models a,b,c] [--reference m]
      [--stages relevance,classify,pitch,quotes] [--seed 7]
Needs TOKEN360_API_KEY (or another LLM key); the quotes stage also GLASSER_API_KEY.
"""

from __future__ import annotations

import argparse
import html as htmllib
import random
import re
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from journofinder import glasser, llm

DEFAULT_MODELS = ["glm-5.3-flash", "minimax-m3.1-flash", "qwen3.8-flash", "deepseek-v4.1-flash",
                  "glm-5.3-flashx", "minimax-m3", "minimax-m4", "glm-5.4"]
REFERENCE = "claude-sonnet-5-5"
PRICES = llm.LIST_PRICES


@dataclass
class J:
    name: str
    outlet: str
    tier: str
    score: int
    titles: list[str] = field(default_factory=list)


@dataclass
class Report:
    brand_summary: str
    competitors: list[str]
    journalists: list[J]


def _text(s: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", s)).strip()


def parse_report(path: Path) -> Report:
    page = path.read_text(encoding="utf-8", errors="ignore")
    brief = re.search(r'<div class="brief[^"]*">(.*?)</div>', page, re.S)
    sub = re.search(r'<div class="(?:sub|tagline)[^"]*">(.*?)</div>', page, re.S)
    title = _text(re.search(r"<title>(.*?)</title>", page, re.S).group(1))
    summary = " ".join(x for x in [title.split("·")[0].split("—")[0].strip(),
                                   _text(sub.group(1)) if sub else "",
                                   _text(brief.group(1))[:1200] if brief else ""] if x)
    comps = re.search(r'<div class="chips-label">Competitors</div><div class="chips">(.*?)</div>', page, re.S)
    competitors = [_text(c) for c in re.findall(r'<span class="chip[^"]*">(.*?)</span>', comps.group(1))] if comps else []
    out = []
    for tier, body in re.findall(r'<div class="card (A|B)">(.*?)(?=<div class="card [AB]">|<div class="sec">|</body>)', page, re.S):
        nm = re.search(r'<div class="nm">(.*?)<span', body, re.S)
        meta = re.search(r'<div class="meta">(.*?)</div>', body, re.S)
        if not nm or not meta:
            continue
        m = _text(meta.group(1))
        sc = re.search(r"score (\d+)", m)
        # earlier reports label references in English or Chinese
        refs = [re.sub(r"^↳\s*(ref:|\u5f15\u7528\uff1a)\s*", "", _text(x)).strip()
                for x in re.findall(r'<span class="ref">(.*?)</span>', body, re.S)]
        out.append(J(_text(nm.group(1)), m.split("·")[0].strip(), tier, int(sc.group(1)) if sc else 0,
                     list(dict.fromkeys(t for t in refs if t))))
    if len(summary) < 120:  # thin report header: use the brand file the report was made from
        import yaml
        for cand in Path("examples/brands").glob("*.yaml"):
            if cand.stem.lower() in path.stem.lower():
                cfg = yaml.safe_load(cand.read_text()) or {}
                summary = " ".join(str(cfg.get(k) or "") for k in ("brand", "one_liner", "positioning", "launch")).strip()
                competitors = competitors or list(cfg.get("competitors") or [])
                break
    return Report(summary, competitors, out)


def _pmap(fn, jobs, workers=8):
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(fn, jobs))


def spearman(a: list[float], b: list[float]) -> float:
    def ranks(x):
        order = sorted(range(len(x)), key=lambda i: x[i])
        r = [0.0] * len(x)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and x[order[j + 1]] == x[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    if len(a) < 3:
        return float("nan")
    ra, rb = ranks(a), ranks(b)
    try:
        return statistics.correlation(ra, rb)
    except statistics.StatisticsError:
        return float("nan")


def _signal(j: J) -> str:
    return " | ".join(j.titles[:5])


# ---------- stages ----------

def stage_relevance(reports, models, ref, rng, n=12):
    jobs = []
    for r in reports:
        pool = [j for j in r.journalists if j.titles]
        for j in rng.sample(pool, min(n, len(pool))):
            jobs.append((r, j))
    out = {}
    for m in [*models, ref]:
        def one(rj, m=m):
            r, j = rj
            try:
                return llm.score_relevance(r.brand_summary, {"name": j.name, "outlet": j.outlet, "signal": _signal(j),
                                                             "article_count": len(j.titles)}, model=m)["score"]
            except Exception:
                return None
        out[m] = _pmap(one, jobs)
    report_scores = [j.score for _, j in jobs]
    res = {}
    for m, sc in out.items():
        ok = [i for i, s in enumerate(sc) if s is not None]
        res[m] = {"vs_report": spearman([sc[i] for i in ok], [report_scores[i] for i in ok]),
                  "vs_ref": spearman([sc[i] for i in ok], [out[ref][i] or 0 for i in ok]),
                  "mad": statistics.mean(abs(sc[i] - (out[ref][i] or 0)) for i in ok) if ok else float("nan"),
                  "failed": len(sc) - len(ok)}
    return res, len(jobs)


def stage_classify(reports, models, ref, rng, per_tier=5):
    batches = []
    truth = {}
    jid = 0
    for r in reports:
        pick = []
        for t in ("A", "B"):
            pool = [j for j in r.journalists if j.tier == t and j.titles]
            pick += rng.sample(pool, min(per_tier, len(pool)))
        rng.shuffle(pick)
        rows = []
        for j in pick:
            jid += 1
            truth[jid] = j.tier
            rows.append({"journalist_id": jid, "name": j.name, "outlet": j.outlet, "outlet_uri": "",
                         "article_count": len(j.titles), "signal": _signal(j)})
        batches.append((r, rows))
    got = {}
    for m in [*models, ref]:
        def one(b, m=m):
            r, rows = b
            return llm.classify_tiers(r.brand_summary, rows, model=m, competitors=r.competitors)
        merged = {}
        for d in _pmap(one, batches, workers=6):
            merged.update(d)
        got[m] = {k: v["tier"] for k, v in merged.items()}
    res = {}
    for m, t in got.items():
        ids = list(truth)
        res[m] = {"vs_report": sum(t.get(i) == truth[i] for i in ids) / len(ids),
                  "vs_ref": sum(t.get(i) == got[ref].get(i) for i in ids) / len(ids),
                  "dropped": sum(t.get(i) == "drop" for i in ids)}
    return res, len(truth)


JUDGE = """You are judging a PR pitch package written for a specific journalist.

Brand / launch context:
{brand}

Journalist: {name} ({outlet})
Their recent articles: {titles}

Package:
{package}

Score 1-10: are the angles SPECIFIC to this journalist's recent work, ACCURATE to the brand
context (no invented numbers, customers or claims), and USEFUL (would a busy reporter care)?
Is the email concise, concrete and ready to send? Return JSON only: {{"score": <int>}}"""


def stage_pitch(reports, models, ref, rng, per_report=2):
    jobs = []
    for r in reports:
        pool = [j for j in r.journalists if j.tier == "A" and j.titles]
        for j in rng.sample(pool, min(per_report, len(pool))):
            jobs.append((r, j))
    res = {}
    for m in [*models, ref]:
        def gen(rj, m=m):
            r, j = rj
            arts = [{"title": t, "published_at": "", "body": ""} for t in j.titles[:3]]
            return llm.generate_pitch_package(r.brand_summary, j.name, j.outlet, arts, model=m)
        pkgs = _pmap(gen, jobs)

        def judge(pair):
            (r, j), pkg = pair
            if not pkg.get("angles"):
                return None
            text = "\n".join(f"- {a['angle']}" for a in pkg["angles"])
            text += f"\n\nSubject: {pkg['pitch'].get('subject', '')}\n{pkg['pitch'].get('body', '')}"
            try:
                out = llm.call_json(ref, JUDGE.format(brand=r.brand_summary[:1500], name=j.name, outlet=j.outlet,
                                                      titles="; ".join(j.titles[:3]), package=text), max_tokens=100)
                return int(out.get("score"))
            except Exception:
                return None
        scores = _pmap(judge, list(zip(jobs, pkgs)))
        ok = [s for s in scores if s is not None]
        res[m] = {"judge": statistics.mean(ok) if ok else float("nan"),
                  "angles": statistics.mean(len(p.get("angles") or []) for p in pkgs),
                  "empty": sum(1 for p in pkgs if not p.get("angles"))}
    return res, len(jobs)


def stage_quotes(reports, models, ref, rng, n=6):
    """Quotes from the same fetched article text for every model."""
    from journofinder.sources import news_search
    jobs = []
    for r in reports:
        pool = [j for j in r.journalists if j.titles]
        for j in rng.sample(pool, min(1, len(pool))):
            q = f'"{j.name}" {j.titles[0]}'
            hits = glasser.search(q, 3)
            urls = [h["url"] for h in hits][:2]
            if not urls:
                continue
            try:
                out = glasser.run("exa", "/contents", {"urls": urls, "maxCharacters": 4000})["output"] or {}
            except Exception:
                continue
            arts = [{"url": x.get("url"), "title": x.get("title"), "published_at": x.get("publishedDate"),
                     "text": x.get("text") or ""} for x in out.get("results") or []]
            if any(news_search.split_authors(x.get("author")) for x in out.get("results") or []):
                jobs.append((j, arts))
        if len(jobs) >= n:
            break
    res = {}
    for m in [*models, ref]:
        kept = dropped = 0
        for j, arts in jobs:
            usable = [a for a in arts if a["text"]]
            try:
                raw = llm.call_json(llm.model_for("deepdive", m), llm.quotes_prompt(j.name, usable), max_tokens=600)
            except Exception:
                continue
            for e in raw if isinstance(raw, list) else []:
                if not isinstance(e, dict):
                    continue
                try:
                    a = usable[int(e.get("article", 1)) - 1]
                except (TypeError, ValueError, IndexError):
                    dropped += 1
                    continue
                if llm._grounded(str(e.get("quote") or "").strip().strip('"“”'), a["text"]):
                    kept += 1
                else:
                    dropped += 1
        res[m] = {"kept": kept, "dropped": dropped}
    return res, len(jobs)


def _f(x, fmt="{:.2f}"):
    return "—" if x != x else fmt.format(x)


def price(m):
    p = PRICES.get(m)
    return f"${p[0]:.2f} / ${p[1]:.2f}" if p else "?"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("reports")
    ap.add_argument("--models", default=",".join(DEFAULT_MODELS))
    ap.add_argument("--reference", default=REFERENCE)
    ap.add_argument("--stages", default="relevance,classify,pitch,quotes")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    models = [m for m in a.models.split(",") if m]
    reports = [parse_report(p) for p in sorted(Path(a.reports).glob("*.html"))]
    rng = random.Random(a.seed)
    stages = a.stages.split(",")
    print(f"# LLM benchmark: {len(reports)} reports, {sum(len(r.journalists) for r in reports)} journalists; "
          f"reference {a.reference}\n")
    lab = lambda m: f"{m} (reference)" if m == a.reference else m  # noqa: E731
    if "relevance" in stages:
        r, n = stage_relevance(reports, models, a.reference, rng)
        print(f"### Relevance scoring ({n} report journalists)\n")
        print("| model | $/1M in / out | Spearman vs report | Spearman vs reference | mean abs diff vs ref | failed |\n|---|---|---|---|---|---|")
        for m in [*models, a.reference]:
            d = r[m]
            print(f"| {lab(m)} | {price(m)} | {_f(d['vs_report'])} | {_f(d['vs_ref'])} | {_f(d['mad'], '{:.1f}')} | {d['failed']} |")
    if "classify" in stages:
        r, n = stage_classify(reports, models, a.reference, rng)
        print(f"\n### A / B / drop tiering ({n} report journalists, half A, half B)\n")
        print("| model | $/1M in / out | agrees with report | agrees with reference | dropped |\n|---|---|---|---|---|")
        for m in [*models, a.reference]:
            d = r[m]
            print(f"| {lab(m)} | {price(m)} | {d['vs_report']:.0%} | {d['vs_ref']:.0%} | {d['dropped']} |")
    if "pitch" in stages:
        r, n = stage_pitch(reports, models, a.reference, rng)
        print(f"\n### Pitch angles + email ({n} Tier-A journalists, blind judge = {a.reference})\n")
        print("| model | $/1M in / out | judge score (1-10) | angles per journalist | empty |\n|---|---|---|---|---|")
        for m in [*models, a.reference]:
            d = r[m]
            print(f"| {lab(m)} | {price(m)} | {_f(d['judge'], '{:.1f}')} | {d['angles']:.1f} | {d['empty']} |")
    if "quotes" in stages:
        r, n = stage_quotes(reports, models, a.reference, rng)
        print(f"\n### Verbatim quotes from fetched articles ({n} journalists)\n")
        print("| model | $/1M in / out | quotes kept | dropped as not in the text |\n|---|---|---|---|")
        for m in [*models, a.reference]:
            d = r[m]
            print(f"| {lab(m)} | {price(m)} | {d['kept']} | {d['dropped']} |")
    print("\n### Spend\n")
    print("| model | calls | input tokens | output tokens | list cost |\n|---|---|---|---|---|")
    total = 0.0
    for m, u in sorted(llm.usage().items()):
        p = PRICES.get(m, (0, 0))
        c = u["input_tokens"] * p[0] / 1e6 + u["output_tokens"] * p[1] / 1e6
        total += c
        print(f"| {m} | {u['calls']} | {u['input_tokens']} | {u['output_tokens']} | ${c:.3f} |")
    print(f"\nLLM list cost: ${total:.2f}. Glasser: ${glasser.spend()}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
