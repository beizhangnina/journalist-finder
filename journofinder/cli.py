"""journofinder CLI: one command runs a campaign; single steps can be rerun.

  journofinder campaign examples/brands/<brand>.yaml    # full funnel -> A/B report
  journofinder tier <search_id> <journalist_id> A|B|drop  # manual tier override
  journofinder enrich <search_id> <brand.yaml>            # rerun the LinkedIn / X lookup
  journofinder show <search_id> <brand.yaml>              # re-render from stored data
"""

from __future__ import annotations

import logging
from pathlib import Path

import typer

from . import db
from .config import load_brand_config

app = typer.Typer(add_completion=False, help="Find the journalists who should cover your launch.")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for _noisy in ("httpx", "openai", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


def _default_out(brand: str) -> Path:
    return Path("reports") / f"{brand}.html"


@app.command()
def campaign(
    brand_yaml: str = typer.Argument(..., help="brand config YAML"),
    db_path: str = typer.Option("journofinder.db", "--db", help="SQLite path"),
    out: str = typer.Option("", "--out", help="HTML output (default reports/<brand>.html)"),
    skip_discovery: bool = typer.Option(False, "--skip-discovery", help="reuse the articles already in the database"),
    no_paid_contacts: bool = typer.Option(False, "--no-paid-contacts",
                                          help="LinkedIn / X from the journalists' own pages only"),
):
    """Full funnel: discover -> aggregate -> score -> tier -> enrich -> pitch -> render."""
    from . import pipeline  # lazy import: no key needed for the other commands

    cfg = load_brand_config(brand_yaml)
    out_path = Path(out) if out else _default_out(cfg.brand)
    s = pipeline.run_campaign(cfg, db_path, out_path, skip_discovery=skip_discovery,
                              no_paid_contacts=no_paid_contacts)
    llm_usd = f"${s['llm_usd']:.2f}" if s.get("llm_usd") is not None else "unknown"
    typer.echo("")
    typer.echo(f"Done, search #{s['search_id']}: Tier A {s['tier_a']} · Tier B {s['tier_b']} · dropped {s['dropped']}")
    typer.echo(f"  HTML: {s['html']}\n  CSV : {s['csv']}\n  MD  : {s['md']}")
    typer.echo(f"  Spend: Glasser ${s['glasser_usd']} · LLM {llm_usd} (list price)")


@app.command()
def tier(
    search_id: int = typer.Argument(...),
    journalist_id: int = typer.Argument(...),
    value: str = typer.Argument(..., help="A | B | drop"),
    db_path: str = typer.Option("journofinder.db", "--db"),
):
    """Set a journalist's tier by hand (kept when the campaign reruns)."""
    v = value.strip()
    if v not in ("A", "B", "drop"):
        raise typer.BadParameter("value must be A, B or drop")
    db.init_schema(db_path)
    conn = db.get_conn(db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO journo_tiers (search_id, journalist_id, tier, rationale, source) "
            "VALUES (?, ?, ?, '(manual override)', 'manual')", (search_id, journalist_id, v))
        conn.commit()
        typer.echo(f"Journalist #{journalist_id} set to {v} in search #{search_id}")
    finally:
        conn.close()


@app.command()
def enrich(
    search_id: int = typer.Argument(...),
    brand_yaml: str = typer.Argument(..., help="brand config YAML (enrich settings)"),
    db_path: str = typer.Option("journofinder.db", "--db"),
):
    """Rerun the LinkedIn / X lookup (and quotes) for a search's A / B journalists."""
    from . import aggregate
    from . import enrich as enrich_mod

    cfg = load_brand_config(brand_yaml)
    db.init_schema(db_path)
    conn = db.get_conn(db_path)
    try:
        tiers = {r["journalist_id"]: {"tier": r["tier"], "rationale": r["rationale"]} for r in conn.execute(
            "SELECT journalist_id, tier, rationale FROM journo_tiers WHERE search_id = ?", (search_id,))}
        s = enrich_mod.run_enrichment(conn, search_id, tiers, aggregate.coverage_metrics(conn),
                                      paid_lookups=cfg.enrich.paid_lookups, quotes_top_n=cfg.enrich.quotes_top_n)
        typer.echo(f"Contacts: LinkedIn {s['linkedin']}/{s['targets']} · X {s['twitter']}/{s['targets']} · "
                   f"quotes {s['quotes']}. Run `journofinder show {search_id} {brand_yaml}` to re-render.")
    finally:
        conn.close()


@app.command()
def show(
    search_id: int = typer.Argument(...),
    brand_yaml: str = typer.Argument(..., help="brand config YAML (report title and context)"),
    db_path: str = typer.Option("journofinder.db", "--db"),
    out: str = typer.Option("", "--out"),
):
    """Re-render the report from stored data (no new searches or scoring)."""
    from . import report

    cfg = load_brand_config(brand_yaml)
    out_path = Path(out) if out else _default_out(cfg.brand)
    db.init_schema(db_path)
    conn = db.get_conn(db_path)
    try:
        s = report.render(conn, search_id, cfg, out_path)
        typer.echo(f"Re-rendered search #{search_id}: A={s['tier_a']} B={s['tier_b']} -> {s['html']}")
    finally:
        conn.close()


if __name__ == "__main__":
    app()
