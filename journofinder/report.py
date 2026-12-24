"""Report rendering: A / B tiered HTML + CSV + Markdown.

Tier A: highly relevant, high confidence; pitch first.
Tier B: relevant; worth a pitch.
Dropped journalists stay in the database (bring one back with `journofinder tier`, then `show`).

Contacts are LinkedIn and X only, each from a real source (the journalist's own pages,
X user search or an Apollo person match). Nothing is guessed; missing stays empty.
"""

from __future__ import annotations

import csv
import html
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import BrandConfig

# Outlet groups for the outlet list, matched on outlet name / domain substrings.
_OUTLET_TIERS = [
    ("Tier-1 national", ["wall street journal", "wsj", "new york times", "nytimes", "washington post",
                         "bloomberg", "reuters", "financial times", "ft.com", "economist", "forbes",
                         "cnbc", "guardian", "associated press", "ap news", "axios", "fortune",
                         "business insider", "the atlantic", "npr", "time.com", "time magazine", "cnn",
                         "vox", "politico", "the information"]),
    ("Tech", ["techcrunch", "the verge", "ars technica", "venturebeat", "engadget", "gizmodo",
              "mashable", "zdnet", "cnet", "digital trends", "tom's guide", "the register",
              "techradar", "xda", "android police", "makeuseof", "9to5", "semafor", "rest of world",
              "protocol", "lifehacker", "pcmag", "wired", "fast company", "mit technology review"]),
    ("Crypto", ["coindesk", "the block", "theblock", "decrypt", "blockworks", "cointelegraph",
                "dl news", "dlnews", "unchained", "bankless", "crypto briefing", "protos",
                "beincrypto", "the defiant", "cryptoslate"]),
    ("AI trade", ["marktechpost", "towards ai", "the decoder", "analytics india", "infoq", "synced",
                  "unite.ai", "the batch", "import ai", "deeplearning", "kdnuggets", "hugging face",
                  "the rundown", "ben's bites", "hackernoon"]),
    ("Health / science", ["stat news", "statnews", "fierce", "endpoints", "medscape", "healthcare dive",
                          "medcity", "nature.com", "science.org", "scientific american", "new scientist"]),
]
_NEWSLETTER = "Newsletter / blog"
_OTHER = "Other"
_TIER_ORDER = {label: i for i, (label, _) in enumerate(_OUTLET_TIERS)} | {_NEWSLETTER: 8, _OTHER: 9}
_TIER_WHY = {
    "Tier-1 national": "national outlet: the widest reach and the strongest third-party credibility",
    "Tech": "tech press: the core venue for product and startup news",
    "Crypto": "crypto press: readers who already know the space",
    "AI trade": "AI trade press: a technical audience that reads benchmarks and architecture",
    "Health / science": "health and science press: a specialist, decision-making audience",
    _NEWSLETTER: "independent newsletter or blog: niche influence and depth",
    _OTHER: "regional or trade outlet: long-tail coverage",
}


def _classify_outlet(outlet: str | None, outlet_uri: str | None) -> str:
    hay = " ".join(x for x in [(outlet or "").lower(), (outlet_uri or "").lower()] if x)
    for label, toks in _OUTLET_TIERS:
        if any(t in hay for t in toks):
            return label
    if any(t in hay for t in ("substack.com", "medium.com", "beehiiv", "blogspot", ".blog")):
        return _NEWSLETTER
    return _OTHER


def _collect(conn: sqlite3.Connection, search_id: int) -> list[dict[str, Any]]:
    """Tier A / B journalists of one search with their scores, contacts, quotes and pitch;
    A before B, then by score."""
    rows = conn.execute(
        """
        SELECT j.id AS jid, j.name, j.outlet, j.outlet_uri, j.twitter, j.linkedin, j.author_page,
               t.tier, t.rationale, rs.score, rs.reason AS score_reason,
               e.linkedin_source, e.twitter_source, e.recent_quotes_json, pa.angles_json,
               (SELECT COUNT(*) FROM articles a WHERE a.journalist_id = j.id) AS article_count,
               (SELECT MAX(published_at) FROM articles a WHERE a.journalist_id = j.id) AS latest_date
        FROM journo_tiers t
        JOIN journalists j ON j.id = t.journalist_id
        LEFT JOIN relevance_scores rs ON rs.journalist_id = j.id AND rs.search_id = t.search_id
        LEFT JOIN enrichment e ON e.journalist_id = j.id AND e.search_id = t.search_id
        LEFT JOIN pitch_angles pa ON pa.journalist_id = j.id AND pa.search_id = t.search_id
        WHERE t.search_id = ? AND t.tier IN ('A', 'B')
        ORDER BY CASE t.tier WHEN 'A' THEN 0 ELSE 1 END, rs.score DESC, article_count DESC
        """,
        (search_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        pkg = json.loads(r["angles_json"]) if r["angles_json"] else {}
        d["angles"] = pkg.get("angles", []) if isinstance(pkg, dict) else []
        d["pitch"] = (pkg.get("pitch") or {}) if isinstance(pkg, dict) else {}
        d["quotes"] = json.loads(r["recent_quotes_json"]) if r["recent_quotes_json"] else []
        arts = [dict(a) for a in conn.execute(
            "SELECT title, url, published_at FROM articles WHERE journalist_id = ? AND url LIKE 'http%' "
            "ORDER BY published_at DESC", (r["jid"],))]
        d["recent_articles"] = arts[:3]
        cited, seen = [], set()
        for ang in d["angles"]:
            ref = (ang.get("references_article") or "").strip().lower()
            for a in arts if ref else []:
                t = (a["title"] or "").strip()
                if t and t not in seen and (ref in t.lower() or t.lower() in ref):
                    cited.append({"title": t, "url": a["url"]})
                    seen.add(t)
                    break
        d["cited"] = cited
        out.append(d)
    return out


# ---------- HTML ----------

_FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">'
          '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
          '<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,600;9..144,900&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&family=IBM+Plex+Mono:wght@400;500;600&display=swap" rel="stylesheet">')

_CSS = """
:root{
  --paper:#faf8f3;--panel:#fffdf8;--ink:#23262b;--muted:#73706a;--rule:#e4ddcf;
  --accent:#1e3a5f;--accent-soft:#eef2f7;
  --tier-a:#2f6b46;--tier-a-bg:#eaf3ed;--tier-b:#9a6a1a;--tier-b-bg:#f6efe1;
  --serif:"Source Serif 4",Georgia,serif;
  --display:"Fraunces",Georgia,serif;
  --sans:system-ui,-apple-system,"Segoe UI",sans-serif;
  --mono:"IBM Plex Mono",ui-monospace,"SF Mono",Menlo,monospace;
}
*{box-sizing:border-box}
body{font-family:var(--serif);max-width:780px;margin:0 auto;padding:0 22px 80px;
  line-height:1.7;color:var(--ink);background:var(--paper);-webkit-font-smoothing:antialiased;font-size:16px}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline;text-underline-offset:2px}

/* Letterhead */
.letterhead{padding:50px 0 30px;border-bottom:1px solid var(--rule);animation:rise .6s ease both}
.eyebrow{font-family:var(--mono);font-size:11px;letter-spacing:.22em;text-transform:uppercase;
  color:var(--accent);margin-bottom:18px;display:flex;align-items:center;gap:11px}
.eyebrow::before{content:"";width:26px;height:2px;background:var(--accent);display:inline-block}
h1{font-family:var(--display);font-weight:600;font-size:46px;line-height:1.05;letter-spacing:-.015em;margin:0 0 8px}
.sub{font-family:var(--display);font-weight:400;font-style:italic;font-size:21px;color:var(--muted);margin:0 0 16px;line-height:1.4}
.report-meta{font-family:var(--mono);font-size:12px;color:var(--muted);letter-spacing:.04em}

/* Stats */
.statbar{display:grid;grid-template-columns:repeat(5,1fr);gap:1px;background:var(--rule);
  border:1px solid var(--rule);margin:36px 0 14px;animation:rise .6s .1s ease both}
.stat{background:var(--panel);padding:16px 14px}
.stat-num{font-family:var(--display);font-weight:600;font-size:30px;line-height:1;color:var(--accent)}
.stat-num.a{color:var(--tier-a)}.stat-num.b{color:var(--tier-b)}
.stat-label{font-family:var(--sans);font-size:11px;color:var(--muted);margin-top:7px}

/* Section heads */
.sec{font-family:var(--mono);font-size:12px;letter-spacing:.18em;text-transform:uppercase;
  color:var(--accent);margin:46px 0 16px;padding-bottom:9px;border-bottom:1px solid var(--rule);font-weight:600}

/* The Brief */
.brief-lead{font-family:var(--display);font-size:23px;font-weight:400;line-height:1.4;margin:6px 0 14px;letter-spacing:-.01em}
.brief-body{font-size:15.5px;color:#41454c;margin:0 0 18px}
.chips-label{font-family:var(--mono);font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted);margin:16px 0 6px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{font-family:var(--mono);font-size:12px;padding:5px 11px;background:var(--accent-soft);color:var(--accent);border-radius:2px}
.chip.comp{background:#f3eee6;color:#7a5a2a}
.legend{font-family:var(--sans);font-size:13px;color:var(--muted);margin:18px 0 0;line-height:1.7}
.legend b{color:var(--ink)}

/* Tables */
.tw{overflow-x:auto;-webkit-overflow-scrolling:touch;margin-bottom:10px;border:1px solid var(--rule)}
table.media{width:100%;border-collapse:collapse;font-size:14px}
table.media th{text-align:left;background:var(--panel);padding:11px 12px;color:var(--muted);font-weight:600;white-space:nowrap;
  border-bottom:1px solid var(--rule);font-family:var(--mono);font-size:11px;letter-spacing:.08em;text-transform:uppercase}
table.media td.n{white-space:nowrap;width:1%;text-align:center}
table.media td.who{min-width:180px}
table.media td{padding:10px 12px;border-bottom:1px solid #efe9dc;vertical-align:top}
table.media tr:last-child td{border-bottom:none}
table.media .rp{color:var(--muted);font-size:12.5px}
.mt{font-family:var(--mono);font-size:10.5px;font-weight:600;padding:2px 8px;border-radius:2px;white-space:nowrap}
.mt-0{background:var(--accent-soft);color:var(--accent)}.mt-1{background:var(--tier-a-bg);color:var(--tier-a)}
.mt-2{background:#f3eee6;color:#7a5a2a}.mt-3{background:#efeaf3;color:#5a4a7a}.mt-4{background:var(--tier-b-bg);color:var(--tier-b)}
.mt-9,.mt-5{background:#f0ece3;color:#73706a}

/* Cards */
.card{background:var(--panel);border:1px solid var(--rule);border-left:3px solid var(--rule);
  padding:22px 24px;margin-bottom:14px;break-inside:avoid}
.card.A{border-left-color:var(--tier-a)}.card.B{border-left-color:var(--tier-b)}
.nm{font-family:var(--display);font-size:24px;font-weight:600;letter-spacing:-.01em}
.tag{font-family:var(--mono);font-size:10.5px;font-weight:600;letter-spacing:.05em;padding:2px 8px;border-radius:2px;vertical-align:middle;margin-left:9px}
.tag.A{background:var(--tier-a-bg);color:var(--tier-a)}
.tag.B{background:var(--tier-b-bg);color:var(--tier-b)}
.meta{color:var(--muted);font-family:var(--mono);font-size:12.5px;margin:6px 0 12px;letter-spacing:.02em}
.contact{font-size:13.5px;margin:10px 0;padding:10px 13px;background:var(--accent-soft);border:1px solid #dbe3ec;border-radius:2px}
.contact .lbl{color:var(--muted);font-family:var(--mono);font-size:11px}
.quotes .lbl{white-space:nowrap}
.src{color:var(--muted);font-family:var(--mono);font-size:10.5px;white-space:nowrap}
.rationale{font-size:14px;color:#555;font-style:italic;margin:8px 0}
.angles{margin:12px 0 0;padding-left:0;list-style:none}
.angles li{background:var(--accent-soft);border-left:2px solid var(--accent);padding:9px 13px;margin:6px 0;font-size:14.5px}
.angles .ref{display:block;color:var(--muted);font-family:var(--mono);font-size:11.5px;margin-top:4px}
.arts{font-size:12.5px;color:var(--muted);margin-top:10px}
.arts a{color:var(--accent)}
.quotes{font-size:14px;margin:10px 0 0;padding-left:18px;color:#41454c;font-style:italic}
.pitch{margin:12px 0 0;padding:14px 16px;background:#fbf6ec;border:1px solid #ecdfc4;border-left:2px solid var(--tier-b);border-radius:2px}
.pitch-h{font-family:var(--mono);font-size:11px;font-weight:600;letter-spacing:.1em;text-transform:uppercase;color:var(--tier-b);margin-bottom:8px}
.pitch-sub{font-size:14px;margin-bottom:7px}
.pitch-body{font-size:13.5px;color:#41454c;line-height:1.7;white-space:normal}

footer{margin-top:56px;padding-top:20px;border-top:1px solid var(--rule);
  font-family:var(--mono);font-size:11.5px;color:var(--muted);letter-spacing:.03em;line-height:1.9}

@keyframes rise{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}
@media(max-width:640px){.statbar{grid-template-columns:repeat(2,1fr)}.stat:first-child{grid-column:1/-1}h1{font-size:32px}
  .card{padding:18px 16px}.nm{font-size:21px}
  /* tables become one compact card per row on phones */
  .tw{overflow:visible;border:none}
  table.media thead{display:none}
  table.media,table.media tbody{display:block}
  table.media tr{display:grid;grid-template-columns:1fr auto auto;column-gap:10px;row-gap:5px;align-items:baseline;
    padding:12px 13px;background:var(--panel);border:1px solid var(--rule);border-top:none}
  table.media tr:first-child{border-top:1px solid var(--rule)}
  table.media td,table.media tr:last-child td{padding:0;border:none;min-width:0;width:auto;text-align:left}
  table.media:not(.jt) td:nth-child(3){display:none}
  table.media:not(.jt) td:nth-child(5){grid-column:1/-1}
  table.media:not(.jt) td:nth-child(4):not(:empty){font-size:0}
  table.media:not(.jt) td:nth-child(4):not(:empty)::after{content:"A";font-family:var(--mono);font-size:10.5px;font-weight:600;
    padding:2px 8px;border-radius:2px;background:var(--tier-a-bg);color:var(--tier-a)}
  table.media.jt td:nth-child(1){grid-row:1;grid-column:1}
  table.media.jt td:nth-child(4){grid-row:1;grid-column:2}
  table.media.jt td:nth-child(5){grid-row:1;grid-column:3}
  table.media.jt td:nth-child(2){grid-row:2;grid-column:1;color:var(--muted);font-size:12.5px}
  table.media.jt td:nth-child(3){grid-row:2;grid-column:2/-1}
  table.media.jt td:nth-child(6){grid-row:3;grid-column:1/-1}
  table.media.jt .tag{margin-left:0}}
@media print{
  body{background:#fff;font-size:11pt;max-width:none}
  .letterhead,.statbar{animation:none}
  .card,.pitch,.angles li,.contact{box-shadow:none}
  .card{break-inside:avoid;border-left-width:3px}
  a{color:var(--ink)}
}
"""


_SRC = {"site": "from their author page", "x-search": "X user search", "apollo": "Apollo match", "web": "web search"}


def _x_url(handle: str) -> str:
    return "https://x.com/" + handle.lstrip("@")


def _has_contact(d: dict) -> bool:
    return bool(d.get("linkedin") or d.get("twitter"))


def _contact_cell_html(d: dict) -> str:
    bits = []
    if d.get("linkedin"):
        u = html.escape(d["linkedin"])
        bits.append(f'<a href="{u}">LinkedIn</a>')
    if d.get("twitter"):
        h = html.escape(d["twitter"])
        bits.append(f'<a href="{html.escape(_x_url(d["twitter"]))}">{h}</a>')
    return " · ".join(bits) or '<span class="lbl">not found</span>'


def _contact_html(d: dict) -> str:
    bits = []
    if d.get("linkedin"):
        u = html.escape(d["linkedin"])
        src = _SRC.get(d.get("linkedin_source") or "", "")
        bits.append(f'<span class="lbl">LinkedIn:</span> <a href="{u}">{u}</a>'
                    + (f' <span class="src">({src})</span>' if src else ""))
    if d.get("twitter"):
        h = html.escape(d["twitter"])
        src = _SRC.get(d.get("twitter_source") or "", "")
        bits.append(f'<span class="lbl">X:</span> <a href="{html.escape(_x_url(d["twitter"]))}">{h}</a>'
                    + (f' <span class="src">({src})</span>' if src else ""))
    if d.get("author_page"):
        u = html.escape(d["author_page"])
        bits.append(f'<span class="lbl">author page:</span> <a href="{u}">{u}</a>')
    if not bits:
        bits.append('<span class="lbl">No LinkedIn or X found. Try the byline on their latest article.</span>')
    return '<div class="contact">' + " · ".join(bits) + "</div>"


def _card_html(d: dict) -> str:
    tier = d["tier"]
    parts = [f'<div class="card {tier}">',
             f'<div class="nm">{html.escape(d["name"] or "")}<span class="tag {tier}">[{tier}]</span></div>']
    meta = " · ".join(x for x in [
        html.escape(d.get("outlet") or d.get("outlet_uri") or "unknown outlet"),
        f'score {d.get("score", "?")}',
        f'{d.get("article_count", 0)} recent articles',
        (d.get("latest_date") or "")[:10],
    ] if x)
    parts.append(f'<div class="meta">{meta}</div>')
    parts.append(_contact_html(d))
    if d.get("rationale"):
        parts.append(f'<div class="rationale">Why this tier: {html.escape(d["rationale"])}</div>')
    if d.get("angles"):
        parts.append('<ul class="angles">')
        for a in d["angles"]:
            ref = a.get("references_article") or ""
            parts.append(f'<li>{html.escape(a.get("angle", ""))}'
                         + (f'<span class="ref">↳ ref: {html.escape(ref)}</span>' if ref else "") + "</li>")
        parts.append("</ul>")
    pitch = d.get("pitch") or {}
    if pitch.get("subject") or pitch.get("body"):
        parts.append('<div class="pitch"><div class="pitch-h">Ready-to-send pitch</div>')
        if pitch.get("subject"):
            parts.append(f'<div class="pitch-sub"><b>Subject:</b> {html.escape(pitch["subject"])}</div>')
        if pitch.get("body"):
            parts.append(f'<div class="pitch-body">{html.escape(pitch["body"]).replace(chr(10), "<br>")}</div>')
        parts.append("</div>")
    if d.get("quotes"):
        parts.append('<ul class="quotes">')
        for q in d["quotes"][:3]:
            qt, dt = html.escape(str(q.get("quote", ""))), html.escape(str(q.get("date", "")))
            src = html.escape(str(q.get("source", "")))
            parts.append(f'<li>“{qt}” <span class="lbl">(' + (f'<a href="{src}">{dt or "source"}</a>' if src else dt)
                         + ")</span></li>")
        parts.append("</ul>")
    cited = " · ".join(f'<a href="{html.escape(c["url"])}">{html.escape(c["title"][:80])}</a>'
                       for c in d.get("cited") or [] if c.get("url"))
    if cited:
        parts.append(f'<div class="arts">Articles the angles reference: {cited}</div>')
    links = " · ".join(f'<a href="{html.escape(a["url"])}">{html.escape((a["title"] or "")[:60])}</a>'
                       for a in d.get("recent_articles") or [] if a.get("url"))
    if links:
        parts.append(f'<div class="arts">Recent articles: {links}</div>')
    parts.append("</div>")
    return "\n".join(parts)


def _media_list(records: list[dict]) -> list[dict]:
    """Journalists grouped by outlet: [{outlet, media_tier, n, has_A, reporters, why}],
    national outlets first, then by number of journalists."""
    by_outlet: dict[str, dict] = {}
    for r in records:
        key = r.get("outlet") or r.get("outlet_uri") or "unknown outlet"
        g = by_outlet.setdefault(key, {
            "outlet": key, "outlet_uri": r.get("outlet_uri"),
            "media_tier": _classify_outlet(r.get("outlet"), r.get("outlet_uri")),
            "n": 0, "has_A": False, "reporters": [], "evidence": []})
        g["n"] += 1
        g["has_A"] = g["has_A"] or r["tier"] == "A"
        g["reporters"].append(r.get("name") or "")
        for a in (r.get("recent_articles") or [])[:1]:
            t = (a.get("title") or "").strip()
            if t and t not in g["evidence"]:
                g["evidence"].append(t)
    for g in by_outlet.values():
        ev = "; ".join(g["evidence"][:2])
        g["why"] = _TIER_WHY.get(g["media_tier"], "") + (f". Recent: {ev}" if ev else "")
    return sorted(by_outlet.values(), key=lambda g: (_TIER_ORDER.get(g["media_tier"], 9), -g["n"]))


def _media_list_html(records: list[dict]) -> str:
    parts = ['<div class="tw"><table class="media"><thead><tr><th>Outlet</th><th>Type</th><th>Journalists</th>'
             '<th>Tier A</th><th>Who</th></tr></thead><tbody>']
    for g in _media_list(records):
        reporters = ", ".join(html.escape(n) for n in g["reporters"] if n)
        parts.append(
            f'<tr><td><b>{html.escape(g["outlet"])}</b></td>'
            f'<td><span class="mt mt-{_TIER_ORDER.get(g["media_tier"], 9)}">{html.escape(g["media_tier"])}</span></td>'
            f'<td class="n">{g["n"]}</td><td class="n">{"●" if g["has_A"] else ""}</td><td class="rp who">{reporters}</td></tr>')
    parts.append("</tbody></table></div>")
    return "\n".join(parts)


def _journalist_table_html(records: list[dict]) -> str:
    parts = ['<div class="tw"><table class="media jt"><thead><tr><th>Journalist</th><th>Outlet</th><th>Type</th>'
             '<th>Tier</th><th>Score</th><th>LinkedIn / X</th></tr></thead><tbody>']
    for d in records:
        mt = _classify_outlet(d.get("outlet"), d.get("outlet_uri"))
        parts.append(
            f'<tr><td><b>{html.escape(d.get("name") or "")}</b></td>'
            f'<td>{html.escape(d.get("outlet") or d.get("outlet_uri") or "unknown")}</td>'
            f'<td><span class="mt mt-{_TIER_ORDER.get(mt, 9)}">{html.escape(mt)}</span></td>'
            f'<td><span class="tag {d["tier"]}">{d["tier"]}</span></td>'
            f'<td class="n">{d.get("score", "")}</td><td class="rp">{_contact_cell_html(d)}</td></tr>')
    parts.append("</tbody></table></div>")
    return "\n".join(parts)


def _render_html(cfg: BrandConfig, records: list[dict]) -> str:
    a = [r for r in records if r["tier"] == "A"]
    b = [r for r in records if r["tier"] == "B"]
    n_outlets = len(_media_list(records))
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    body = [
        '<div class="letterhead">',
        '<div class="eyebrow">Journalist Finder · Media outreach brief</div>',
        f"<h1>{html.escape(cfg.brand)}</h1>",
        f'<div class="sub">{html.escape(cfg.one_liner)}</div>' if cfg.one_liner else "",
        f'<div class="report-meta">Prepared {generated} · {len(records)} journalists · {n_outlets} outlets</div>',
        "</div>",
        '<div class="statbar">',
    ]
    for n, lbl, cls in [(len(records), "journalists", ""), (len(a), "Tier A · pitch first", "a"),
                        (len(b), "Tier B · worth a pitch", "b"),
                        (sum(1 for r in records if _has_contact(r)), "with LinkedIn or X", ""),
                        (n_outlets, "outlets", "")]:
        body.append(f'<div class="stat"><div class="stat-num {cls}">{n}</div><div class="stat-label">{lbl}</div></div>')
    body.append("</div>")
    body.append('<div class="sec">The Brief</div>')
    if cfg.one_liner:
        body.append(f'<div class="brief-lead">{html.escape(cfg.one_liner)}</div>')
    if cfg.positioning:
        body.append(f'<div class="brief-body">{html.escape(cfg.positioning)}</div>')
    for label, items, cls in (("Themes", cfg.themes, ""), ("Competitors", cfg.competitors, " comp")):
        if items:
            body.append(f'<div class="chips-label">{label}</div><div class="chips">'
                        + "".join(f'<span class="chip{cls}">{html.escape(t)}</span>' for t in items) + "</div>")
    body.append('<div class="legend"><b>Tier A</b>: highly relevant, pitch first. <b>Tier B</b>: relevant, '
                'worth a pitch. Contacts are LinkedIn and X from real sources only; when none was found '
                'the field stays empty.</div>')
    body += [
        '<div class="sec">Outlets</div>', _media_list_html(records),
        f'<div class="sec">Journalists · {len(records)}</div>', _journalist_table_html(records),
        f'<div class="sec">Tier A · pitch first · {len(a)}</div>',
        *([_card_html(r) for r in a] or ['<p class="sub">(none)</p>']),
        f'<div class="sec">Tier B · worth a pitch · {len(b)}</div>',
        *([_card_html(r) for r in b] or ['<p class="sub">(none)</p>']),
        '<footer>Journalist Finder · media outreach brief<br>'
        'Pipeline: news search by byline (last 30 days) → relevance score → A / B tiers → '
        'LinkedIn / X lookup → recent quotes + pitch for each journalist.</footer>',
    ]
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(cfg.brand)} · Journalist Finder</title>'
            f'{_FONTS}<style>{_CSS}</style></head><body>' + "\n".join(p for p in body if p) + "</body></html>")


# ---------- CSV ----------

_CSV_COLS = ["tier", "name", "outlet", "media_tier", "outlet_uri", "score", "article_count", "latest_date",
             "linkedin", "twitter", "author_page", "pitch_subject", "pitch_body",
             "angle_1", "angle_2", "angle_3", "tier_rationale"]


def _render_csv(records: list[dict], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # BOM: Excel reads UTF-8
        w = csv.writer(f)
        w.writerow(_CSV_COLS)
        for d in records:
            angles = ([a.get("angle", "") for a in d.get("angles", [])] + ["", "", ""])[:3]
            pitch = d.get("pitch") or {}
            w.writerow([
                d["tier"], d.get("name", ""), d.get("outlet", ""),
                _classify_outlet(d.get("outlet"), d.get("outlet_uri")), d.get("outlet_uri", ""),
                d.get("score", ""), d.get("article_count", 0), (d.get("latest_date") or "")[:10],
                d.get("linkedin") or "", d.get("twitter") or "", d.get("author_page") or "",
                pitch.get("subject", ""), pitch.get("body", ""), *angles, d.get("rationale", ""),
            ])


# ---------- Markdown ----------

def _render_md(cfg: BrandConfig, records: list[dict]) -> str:
    lines = [f"# {cfg.brand} · journalists to pitch", "", f"_{cfg.one_liner}_", "",
             "## Outlets", "", "| Outlet | Type | Journalists | Tier A | Who |", "|---|---|---|---|---|"]
    for g in _media_list(records):
        lines.append(f"| {g['outlet']} | {g['media_tier']} | {g['n']} | {'●' if g['has_A'] else ''} | "
                     f"{', '.join(n for n in g['reporters'] if n)} |")
    lines += ["", f"## Journalists ({len(records)})", "",
              "| Journalist | Outlet | Tier | Score | LinkedIn | X |", "|---|---|---|---|---|---|"]
    for d in records:
        lines.append(f"| {d.get('name', '')} | {d.get('outlet') or d.get('outlet_uri') or ''} | {d['tier']} | "
                     f"{d.get('score', '')} | {d.get('linkedin') or ''} | {d.get('twitter') or ''} |")
    for tier, label in (("A", "Tier A · pitch first"), ("B", "Tier B · worth a pitch")):
        recs = [r for r in records if r["tier"] == tier]
        lines += ["", f"## {label} ({len(recs)})", ""]
        for i, d in enumerate(recs, 1):
            lines.append(f"### {i}. {d.get('name', '')} · {d.get('outlet') or 'unknown outlet'}")
            lines.append(f"- score {d.get('score', '?')} · {d.get('article_count', 0)} recent articles · "
                         f"{(d.get('latest_date') or '')[:10]}")
            if d.get("linkedin"):
                lines.append(f"- LinkedIn: {d['linkedin']}")
            if d.get("twitter"):
                lines.append(f"- X: {d['twitter']}")
            if d.get("rationale"):
                lines.append(f"- Why this tier: {d['rationale']}")
            for a in d.get("angles", []):
                ref = a.get("references_article")
                lines.append(f"- **Angle:** {a.get('angle', '')}" + (f" _(ref: {ref})_" if ref else ""))
            for q in d.get("quotes", [])[:3]:
                lines.append(f"- **They wrote:** “{q.get('quote', '')}” ({q.get('date', '')})")
            pitch = d.get("pitch") or {}
            if pitch.get("subject") or pitch.get("body"):
                lines += ["", f"  **Pitch, subject:** {pitch.get('subject', '')}", ""]
                lines += [f"  > {p}" for p in (pitch.get("body", "") or "").split("\n")]
            lines.append("")
    return "\n".join(lines)


def render(conn: sqlite3.Connection, search_id: int, cfg: BrandConfig, out_path: str | Path) -> dict:
    """Write the HTML (out_path) plus .csv and .md next to it; return the delivery summary."""
    records = _collect(conn, search_id)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_render_html(cfg, records), encoding="utf-8")
    csv_path, md_path = out_path.with_suffix(".csv"), out_path.with_suffix(".md")
    _render_csv(records, csv_path)
    md_path.write_text(_render_md(cfg, records), encoding="utf-8")
    dropped = conn.execute("SELECT COUNT(*) FROM journo_tiers WHERE search_id = ? AND tier = 'drop'",
                           (search_id,)).fetchone()[0]
    return {"search_id": search_id, "tier_a": sum(r["tier"] == "A" for r in records),
            "tier_b": sum(r["tier"] == "B" for r in records), "dropped": dropped,
            "html": str(out_path), "csv": str(csv_path), "md": str(md_path)}
