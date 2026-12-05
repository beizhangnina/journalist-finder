"""Brand / campaign config.

A campaign is one small YAML file (see examples/brands/). `journofinder campaign` reads
it and runs the whole funnel. Every field has a default, so brand + positioning +
themes is enough to start.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class DiscoveryCfg:
    # Glasser news search providers (benchmarks/discovery.md); "exa", "firecrawl", "brave", "tinyfish"
    providers: list[str] = field(default_factory=lambda: ["exa", "firecrawl"])
    date_window_days: int = 30          # only coverage from the last N days
    per_query: int = 100                # results per keyword per provider
    web_augment: bool = True            # Glasser web search + LLM byline extraction as a top-up


@dataclass
class TieringCfg:
    model: str | None = None            # None = the benchmarked default for the classify stage
    min_score: int = 60                 # journalists below this relevance score are not tiered
    max_journalists: int = 60           # cap on journalists sent to tiering (best coverage first)


@dataclass
class EnrichCfg:
    paid_lookups: bool = True           # X user search + Apollo match after the free page lookup
    quotes_top_n: int = 10              # Tier A journalists who get verbatim recent quotes (0 = off)


@dataclass
class BudgetCfg:
    pitch_b_top_n: int = 60             # pitches: every Tier A, plus the best N Tier B


@dataclass
class BrandConfig:
    brand: str
    one_liner: str = ""
    positioning: str = ""
    launch: str = ""                    # what is launching now: the material for pitch angles
    themes: list[str] = field(default_factory=list)
    competitors: list[str] = field(default_factory=list)
    do_not: list[str] = field(default_factory=list)
    discovery: DiscoveryCfg = field(default_factory=DiscoveryCfg)
    tiering: TieringCfg = field(default_factory=TieringCfg)
    enrich: EnrichCfg = field(default_factory=EnrichCfg)
    budget: BudgetCfg = field(default_factory=BudgetCfg)

    def all_keywords(self) -> list[str]:
        """Brand name + themes + competitors, deduplicated in order.

        Competitors are keywords too: whoever covers a competitor is likely to cover you."""
        seen: set[str] = set()
        out: list[str] = []
        for kw in [self.brand, *self.themes, *self.competitors]:
            k = (kw or "").strip()
            if k and k.lower() not in seen:
                seen.add(k.lower())
                out.append(k)
        return out

    def brand_summary(self) -> str:
        """Brand context for scoring, tiering and pitching."""
        parts = [self.one_liner, self.positioning]
        if self.launch:
            parts.append("Launch: " + self.launch)
        if self.themes:
            parts.append("Themes: " + ", ".join(self.themes) + ".")
        if self.competitors:
            parts.append("Competitors: " + ", ".join(self.competitors) + ".")
        return " ".join(p.strip() for p in parts if p).strip()


def _sub(cls, data: Any):
    """Nested dataclass from a dict, ignoring unknown keys."""
    if not isinstance(data, dict):
        return cls()
    known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
    return cls(**{k: v for k, v in data.items() if k in known})


def load_brand_config(path: str | Path) -> BrandConfig:
    raw = yaml.safe_load(Path(path).read_text()) or {}
    if "brand" not in raw:
        raise ValueError(f"{path}: a brand config needs a 'brand' field")
    return BrandConfig(
        brand=raw["brand"],
        one_liner=raw.get("one_liner", "") or "",
        positioning=raw.get("positioning", "") or "",
        launch=raw.get("launch", "") or "",
        themes=list(raw.get("themes") or []),
        competitors=list(raw.get("competitors") or []),
        do_not=list(raw.get("do_not") or []),
        discovery=_sub(DiscoveryCfg, raw.get("discovery")),
        tiering=_sub(TieringCfg, raw.get("tiering")),
        enrich=_sub(EnrichCfg, raw.get("enrich")),
        budget=_sub(BudgetCfg, raw.get("budget")),
    )
