"""SQLite schema, connection and a few shared upsert helpers.

A journalist is the unit of aggregation: one journalist comes from one or more article
bylines, and articles hang off their journalist. The other tables record, per search
(one campaign run), the relevance score, the tier, the contact lookup and the pitch.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS journalists (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  name_normalized TEXT NOT NULL,
  outlet TEXT,                              -- display name, e.g. "TechCrunch"
  outlet_uri TEXT,                          -- domain, e.g. "techcrunch.com"
  twitter TEXT,                             -- "@handle"
  linkedin TEXT,                            -- profile URL
  author_page TEXT,                         -- the outlet's author page
  source TEXT DEFAULT 'news',               -- 'news' | 'web'
  added_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(name_normalized, outlet_uri)
);

CREATE TABLE IF NOT EXISTS articles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  journalist_id INTEGER NOT NULL,
  url TEXT UNIQUE,
  title TEXT,
  body TEXT,
  source_title TEXT,
  published_at DATETIME,
  keyword_matched TEXT,
  fetched_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (journalist_id) REFERENCES journalists(id)
);

CREATE TABLE IF NOT EXISTS searches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  brand TEXT,
  description TEXT NOT NULL,
  extracted_keywords TEXT,
  ran_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS relevance_scores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL,
  journalist_id INTEGER NOT NULL,
  score INTEGER NOT NULL,
  reason TEXT,
  UNIQUE(search_id, journalist_id),
  FOREIGN KEY (search_id) REFERENCES searches(id),
  FOREIGN KEY (journalist_id) REFERENCES journalists(id)
);

CREATE TABLE IF NOT EXISTS journo_tiers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL,
  journalist_id INTEGER NOT NULL,
  tier TEXT NOT NULL,                       -- 'A' | 'B' | 'drop'
  rationale TEXT,
  source TEXT DEFAULT 'auto',               -- 'auto' (LLM) | 'manual' (hand override)
  set_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(search_id, journalist_id),
  FOREIGN KEY (search_id) REFERENCES searches(id),
  FOREIGN KEY (journalist_id) REFERENCES journalists(id)
);

CREATE TABLE IF NOT EXISTS enrichment (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL,
  journalist_id INTEGER NOT NULL,
  linkedin_source TEXT,                     -- 'site' | 'apollo' | null
  twitter_source TEXT,                      -- 'site' | 'x-search' | null
  recent_quotes_json TEXT,
  ran_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(search_id, journalist_id),
  FOREIGN KEY (search_id) REFERENCES searches(id),
  FOREIGN KEY (journalist_id) REFERENCES journalists(id)
);

CREATE TABLE IF NOT EXISTS pitch_angles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  search_id INTEGER NOT NULL,
  journalist_id INTEGER NOT NULL,
  angles_json TEXT,
  UNIQUE(search_id, journalist_id),
  FOREIGN KEY (search_id) REFERENCES searches(id),
  FOREIGN KEY (journalist_id) REFERENCES journalists(id)
);

CREATE INDEX IF NOT EXISTS idx_articles_journalist ON articles(journalist_id);
CREATE INDEX IF NOT EXISTS idx_articles_published ON articles(published_at);
CREATE INDEX IF NOT EXISTS idx_relevance_search ON relevance_scores(search_id);
CREATE INDEX IF NOT EXISTS idx_tiers_search ON journo_tiers(search_id);
"""


def get_conn(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(db_path: str | Path) -> None:
    conn = get_conn(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def upsert_journalist(
    conn: sqlite3.Connection,
    *,
    name: str,
    name_normalized: str,
    outlet: str | None,
    outlet_uri: str | None,
    source: str = "news",
) -> int:
    """Insert a journalist, deduplicated on (name_normalized, outlet_uri); return its id.
    An existing row only gets a missing outlet name filled in."""
    row = conn.execute(
        "SELECT id, outlet FROM journalists "
        "WHERE name_normalized = ? AND IFNULL(outlet_uri,'') = IFNULL(?, '')",
        (name_normalized, outlet_uri),
    ).fetchone()
    if row:
        if outlet and not row["outlet"]:
            conn.execute("UPDATE journalists SET outlet = ? WHERE id = ?", (outlet, row["id"]))
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO journalists (name, name_normalized, outlet, outlet_uri, source) VALUES (?, ?, ?, ?, ?)",
        (name, name_normalized, outlet, outlet_uri, source),
    )
    return int(cur.lastrowid)


def insert_article(
    conn: sqlite3.Connection,
    *,
    journalist_id: int,
    url: str,
    title: str,
    body: str,
    source_title: str | None,
    published_at: str | None,
    keyword_matched: str | None,
) -> None:
    """Insert an article; a URL already stored (hit by another keyword) is ignored."""
    conn.execute(
        "INSERT OR IGNORE INTO articles "
        "(journalist_id, url, title, body, source_title, published_at, keyword_matched) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (journalist_id, url, title, body, source_title, published_at, keyword_matched),
    )


def create_search(conn: sqlite3.Connection, brand: str, description: str, keywords: list[str]) -> int:
    cur = conn.execute(
        "INSERT INTO searches (brand, description, extracted_keywords) VALUES (?, ?, ?)",
        (brand, description, json.dumps(keywords, ensure_ascii=False)),
    )
    conn.commit()
    return int(cur.lastrowid)
