"""The campaign funnel.

discover -> aggregate -> score -> tier -> enrich -> pitch -> render

Every step writes to SQLite, so single steps can be rerun (see the cli.py commands).
"""

from __future__ import annotations

import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import aggregate, db, enrich, glasser, llm, report
from .config import BrandConfig
from .sources import news_search, web_discovery

logger = logging.getLogger("journofinder.pipeline")


def _window(days: int) -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return (now - timedelta(days=days)).strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d")


# ---------- 1. discover ----------

def discover(conn: sqlite3.Connection, cfg: BrandConfig) -> int:
    since, until = _window(cfg.discovery.date_window_days)
    articles = news_search.fetch_articles(
        cfg.all_keywords(), since_iso=since, until_iso=until,
        providers=news_search.providers_from_env(cfg.discovery.providers), per_query=cfg.discovery.per_query,
    )
    if cfg.discovery.web_augment:
        articles += web_discovery.discover_web_journalists(cfg.themes, cfg.competitors)
    logger.info("discover: %d articles / candidates", len(articles))
    aggregate.ingest_articles(conn, articles)
    return len(articles)


# ---------- 2+3. score ----------

def score(conn: sqlite3.Connection, search_id: int, cfg: BrandConfig, max_workers: int = 8) -> list[dict]:
    """Relevance score per journalist (parallel); returns journalists with scores, best first."""
    journalists = aggregate.coverage_metrics(conn)
    brand_summary = cfg.brand_summary()

    def one(j: dict) -> dict:
        try:
            return llm.score_relevance(brand_summary, j)
        except Exception as exc:  # noqa: BLE001
            logger.warning("scoring failed for %s: %s", j.get("name"), exc)
            return {"score": 0, "reason": f"score error: {exc}"}

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        results = list(ex.map(one, journalists))
    for j, res in zip(journalists, results):
        j["score"], j["score_reason"] = res["score"], res["reason"]
        conn.execute(
            "INSERT OR REPLACE INTO relevance_scores (search_id, journalist_id, score, reason) VALUES (?, ?, ?, ?)",
            (search_id, j["journalist_id"], res["score"], res["reason"]))
    conn.commit()
    journalists.sort(key=lambda x: (x["score"], x["article_count"]), reverse=True)
    logger.info("score: %d journalists scored", len(journalists))
    return journalists


# ---------- 4. tier ----------

def tier(conn: sqlite3.Connection, search_id: int, cfg: BrandConfig, scored: list[dict]) -> dict[int, dict]:
    """A / B / drop for journalists above min_score. Manual overrides are kept."""
    eligible = [j for j in scored if j["score"] >= cfg.tiering.min_score][: cfg.tiering.max_journalists]
    tiers = llm.classify_tiers(cfg.brand_summary(), eligible, model=cfg.tiering.model,
                               competitors=cfg.competitors)
    manual = {r["journalist_id"]: {"tier": r["tier"], "rationale": r["rationale"]} for r in conn.execute(
        "SELECT journalist_id, tier, rationale FROM journo_tiers WHERE search_id = ? AND source = 'manual'",
        (search_id,))}
    for jid, t in tiers.items():
        if jid in manual:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO journo_tiers (search_id, journalist_id, tier, rationale, source) "
            "VALUES (?, ?, ?, ?, 'auto')", (search_id, jid, t["tier"], t["rationale"]))
    conn.commit()
    tiers.update(manual)
    logger.info("tier: %d journalists (A=%d B=%d drop=%d)", len(tiers),
                *(sum(1 for t in tiers.values() if t["tier"] == x) for x in ("A", "B", "drop")))
    return tiers


# ---------- 6. pitch ----------

def pitch(conn: sqlite3.Connection, search_id: int, cfg: BrandConfig,
          scored: list[dict], tiers: dict[int, dict], max_workers: int = 8) -> int:
    """Angles + pitch email for every Tier A and the best `pitch_b_top_n` Tier B."""
    brand_summary = cfg.brand_summary()
    a = [j for j in scored if tiers.get(j["journalist_id"], {}).get("tier") == "A"]
    b = [j for j in scored if tiers.get(j["journalist_id"], {}).get("tier") == "B"][: cfg.budget.pitch_b_top_n]
    payloads = [(j["journalist_id"], j["name"], j.get("outlet"),
                 aggregate.top_articles_for(conn, j["journalist_id"], limit=3)) for j in a + b]

    def one(p):
        jid, name, outlet, top = p
        try:
            return jid, llm.generate_pitch_package(brand_summary, name, outlet, top, do_not=cfg.do_not)
        except Exception as exc:  # noqa: BLE001
            logger.warning("pitch failed for %s: %s", name, exc)
            return jid, {"angles": [], "pitch": {}}

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for jid, pkg in ex.map(one, payloads):
            conn.execute(
                "INSERT OR REPLACE INTO pitch_angles (search_id, journalist_id, angles_json) VALUES (?, ?, ?)",
                (search_id, jid, json.dumps(pkg, ensure_ascii=False)))
    conn.commit()
    logger.info("pitch: %d journalists", len(payloads))
    return len(payloads)


# ---------- full campaign ----------

def run_campaign(cfg: BrandConfig, db_path: str | Path, out_path: str | Path, *,
                 skip_discovery: bool = False, no_paid_contacts: bool = False) -> dict:
    """Run the whole funnel and write the report; returns the delivery summary."""
    db.init_schema(db_path)
    conn = db.get_conn(db_path)
    try:
        search_id = db.create_search(conn, cfg.brand, cfg.brand_summary(), cfg.all_keywords())
        if not skip_discovery:
            discover(conn, cfg)
        scored = score(conn, search_id, cfg)
        tiers = tier(conn, search_id, cfg, scored)
        enrich.run_enrichment(conn, search_id, tiers, scored,
                              paid_lookups=cfg.enrich.paid_lookups and not no_paid_contacts,
                              quotes_top_n=cfg.enrich.quotes_top_n)
        pitch(conn, search_id, cfg, scored, tiers)
        out = report.render(conn, search_id, cfg, out_path)
        out["glasser_usd"] = str(glasser.spend())
        out["llm_usd"] = llm.cost_estimate()
        return out
    finally:
        conn.close()
