# Core stack

Each step's endpoint and model was chosen by benchmarking against six earlier reports ([discovery.md](discovery.md), [contacts.md](contacts.md), [llm-models.md](llm-models.md)). Sonnet is only the reference in the benchmark, never a default.

| Step | Default | Cost | Benchmark result |
|---|---|---|---|
| News search | Exa + Firecrawl | ~$0.15 / keyword | Tier-A recall 61% (Exa alone 57%) |
| Bylines | Exa, then page, then exa:/contents | $0–0.001 / article | 62% have a byline |
| Relevance | `glm-5.3-flash` | $0.15 / $0.50 | Spearman 0.33 (Sonnet 0.36) |
| Tiering | `glm-5.3-flash` | $0.15 / $0.50 | 68% match (Sonnet 55%) |
| Pitch | `glm-5.3-flashx` | $0.37 / $1.25 | Judge 5.6 / 10 (Sonnet 6.4) |
| Quotes | `glm-5.3-flash` | $0.15 / $0.50 | 15 kept, 0 invented |
| LinkedIn | Page → Apollo → web search | $0–0.02 / person | 60 / 70 match |
| X | Page → X user search | $0–0.0007 / person | 39 / 64 match |

LLM costs are USD per 1M tokens, input / output.

Endpoints: `exa:/search` (category news), `firecrawl:/v2/search` (news), `exa:/contents`, `anyapi:/twitter.search_users`, `apollo:/api/v1/people/match`, `anyapi:/brave.search`. `dataforseo:/v3/content_analysis/search/live`, `brave:/news/search` and `tinyfish:/search` are supported but off by default (lower recall). NewsAPI.ai is not on Glasser and was tested with its own key, then left out (see [discovery.md](discovery.md)).

Benchmark spend: Glasser about $27 (news search rounds $25, contact rounds $1.45,
probes and quote fetches the rest); Token360 $2.36 at list price.
