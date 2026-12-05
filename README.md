<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/hero.svg" alt="Journalist Finder" width="100%" />
</p>

<p align="center">
  <strong>Media List Intelligence</strong>
</p>

<p align="center">
  <img alt="verification" src="https://img.shields.io/badge/verification-21_tests_passing-20c997?style=flat-square" />
  <img alt="runtime" src="https://img.shields.io/badge/runtime-Python_3.11-111827?style=flat-square" />
  <img alt="data" src="https://img.shields.io/badge/data-Glasser-2563eb?style=flat-square" />
  <img alt="license" src="https://img.shields.io/badge/license-MIT-6b7280?style=flat-square" />
</p>

> All data (news search, bylines, LinkedIn / X, article text) comes from [Glasser](https://glasser.ai), one key for many data providers. The LLM runs on [Token360](https://www.token360.ai), with a benchmarked inexpensive model for each step. Contacts are LinkedIn and X only. See [Core stack](#core-stack).

# Journalist Finder

> Find the journalists who are already covering your category, and pitch them with a reason they will care about.

| Input | Intelligence engine | Output |
|---|---|---|
| Brand positioning, launch, themes and competitors | News search by byline, relevance scoring, A / B tiering, LinkedIn / X lookup, verbatim quotes | Tier A/B media list, recent articles, pitch angles, LinkedIn / X |

For a product launch, Journalist Finder works backward from coverage. It searches the last 30 days of news for your category, your themes and your competitors, and reads the byline on every article. The reporters who keep writing about your space are your media list. Each one is scored, tiered, looked up on LinkedIn and X, and given pitch angles tied to their own recent articles.

> **Verification scope:** 21 automated tests pass locally. Glasser and LLM calls are mocked, so default CI makes no network calls. Every step's endpoint and model was benchmarked live against six earlier reports ([benchmarks/](benchmarks/)), and two full campaigns were run live with the defaults. Check the brand file and keyword count before running a live campaign: cost grows with the number of keywords.

---

## What it solves

Building a media list by hand is slow and goes stale fast:

- Media databases list a reporter's beat from months ago, not what they are writing about this month.
- A list of outlets is not a list of people: the same publication has reporters who would never cover you.
- Even the right reporter is not actionable without a contact path and an angle that connects to their own work.

Journalist Finder automates the funnel: **search coverage → read bylines → score → tier → find contacts → pitch → report**. One command produces an outreach-ready report in HTML, CSV and Markdown.

## Who it is for

Founder-led launches, PR and communications teams, and agencies preparing launch outreach. Each brand uses a reusable configuration file.

---

## Input

The only required input is a brand file. Copy [examples/brands/evermind.yaml](examples/brands/evermind.yaml) to `brands/<brand>.yaml` (ignored by Git, since it may hold unannounced launch details).

| Field | Purpose |
|---|---|
| `brand` | Brand name and report title |
| `one_liner` / `positioning` | Product definition used for scoring, tiering and pitches |
| `launch` | What is launching now: the material for pitch angles |
| `themes` | Category phrases; each one is a news search keyword |
| `competitors` | Competitors; also searched, since whoever covers them may cover you |
| `do_not` | Claims or angles the system must not invent |

### Writing a good brand file

The brand file is the whole brief, so its quality decides the result. Each field feeds a different step:

| Field | Used by | Write it like this |
|---|---|---|
| `one_liner` | scoring, tiering, pitches | One factual sentence: what it is and what it does. No slogans. |
| `positioning` | scoring, tiering, pitches | 3–6 sentences: the problem, who it is for, what is different. This is what the LLM reads to judge whether a reporter fits. |
| `launch` | pitches | What is launching now, with the concrete facts a reporter can use. |
| `themes` | news search | 5–10 phrases reporters put in headlines. **Every theme is one search**, so each adds cost. |
| `competitors` | news search, tiering | Reporters who covered a competitor are the likeliest to cover you. List them all. |
| `do_not` | pitches | Claims you cannot back: numbers, customers, dates. The model will not use them. |

**Example: EverMind** (full file: [examples/brands/evermind.yaml](examples/brands/evermind.yaml))

```yaml
brand: EverMind
one_liner: "Memory is the defining line between a tool and an agent."
positioning: >
  EverMind builds long-term memory for AI agents (EverOS and EverMe): memory that
  evolves across sessions instead of a one-off context window.
launch: >
  EverOS v1: an open-source agent memory layer with self-evolving memory across sessions.
themes: [AI memory, long term memory for AI, AI agents, agent memory, self-evolving AI]
competitors: [Letta, mem0, Zep, MemGPT]
do_not: [invented benchmark numbers, customer names or logos you have no permission to use]
```

Why it works: the themes are phrases that appear in real headlines, and the competitors pull in the reporters who already cover the category.

Common mistakes:

- **Themes that are slogans** ("the future of trustworthy AI"): no headline says that, so search finds nothing. Use reporters' words.
- **Only one broad theme** ("AI"): the list fills with general tech reporters. Pair one broad theme with several specific ones.
- **No competitors**: you lose the reporters most likely to care.
- **A thin positioning**: scoring and tiering have nothing to compare against and become noisy.
- **A vague launch**: pitches end up generic. Give the facts.

Fields under `discovery`, `tiering`, `enrich` and `budget` have defaults; see the comments in the example file.

## Run a campaign

```bash
uv pip install -e .            # or: pip install -e .
cp .env.example .env           # add GLASSER_API_KEY and TOKEN360_API_KEY
journofinder campaign brands/<brand>.yaml
```

Use `--no-paid-contacts` to limit LinkedIn / X to the journalists' own pages, or `--skip-discovery` to reuse the articles already in the database. The run ends with its Glasser and LLM spend.

## How the funnel works

```text
1. Discover   For every keyword (brand, themes, competitors): news from the last 30 days via
              Exa and Firecrawl, 100 results each. Bylines come with Exa results; for the rest,
              a free fetch of the article's author tags, then exa:/contents. Wire services,
              institutional bylines and spam sites are dropped. A small web search top-up adds
              newsletter writers the news index misses.
2. Aggregate  Bylines become journalists (name + outlet), each with their articles in the window.
3. Score      0-100 relevance per journalist from their recent headlines.
4. Tier       A (pitch first), B (worth a pitch) or drop, in batches, with a one-line reason.
5. Contacts   LinkedIn and X for every A and B: the journalist's author page first (free), then
              X user search, an Apollo person match and one web search. Every profile passes a
              name check; nothing is guessed.
6. Pitch      Angles tied to each journalist's own articles for every Tier A and the best Tier B.
              For top Tier A: 2-3 verbatim quotes from their latest articles, dropped unless
              found word for word.
```

## Core stack

Each step's endpoint and model was chosen by benchmarking against six earlier reports (details in [benchmarks/discovery.md](benchmarks/discovery.md), [benchmarks/contacts.md](benchmarks/contacts.md) and [benchmarks/llm-models.md](benchmarks/llm-models.md)). All data comes from Glasser and every LLM call goes to Token360. Sonnet is only the reference in the benchmark, never a default.

| Step | Default | Cost | Benchmark result |
|---|---|---|---|
| News search | Exa + Firecrawl | ~$0.15 / keyword | Tier-A recall 61% (best single API 57%) |
| Bylines | Exa, then page, then exa:/contents | $0–0.001 / article | 62% of Exa articles carry one |
| Web top-up | Glasser web search + `deepseek-v4.1-flash` | $0.30 / $1.20 | Newsletter writers the news index misses |
| Relevance | `glm-5.3-flash` | $0.15 / $0.50 | Spearman 0.33 (Sonnet 0.36) |
| Tiering | `glm-5.3-flash` | $0.15 / $0.50 | 68% match (Sonnet 55%) |
| Pitch angles | `glm-5.3-flashx` | $0.37 / $1.25 | Blind score 5.6 / 10 (Sonnet 6.4) |
| Quotes | `glm-5.3-flash` | $0.15 / $0.50 | 15 kept, 0 invented |
| LinkedIn | Page → Apollo → web search | $0–0.02 / person | 60 / 70 match |
| X | Page → X user search | $0–0.0007 / person | 39 / 64 match |

LLM costs are USD per 1M tokens, input / output. Thinking is off for every model.

Exact endpoints and options:

- **News search:** `exa:/search` (category news) + `firecrawl:/v2/search` (news source, custom date range). Also supported, off by default: `dataforseo:/v3/content_analysis/search/live` (news pages), `brave:/news/search`, `tinyfish:/search`.
- **Bylines:** in the Exa result; otherwise the article page's JSON-LD / author meta tags (free), then `exa:/contents` ($0.001 per page, batched).
- **Web top-up:** `anyapi:/brave.search`, then the LLM reads journalist names from the results; only URLs the search returned are kept.
- **LinkedIn / X:** the journalist's author page first (free); then `anyapi:/twitter.search_users` for X, `apollo:/api/v1/people/match` and one `anyapi:/brave.search` for LinkedIn.
- **Quotes:** `exa:/contents` for the article text.

## Output

Each campaign generates `reports/<brand>.html`, `.csv` and `.md` with the same core information:

- A Tier A/B list, with Tier A first and dropped journalists excluded, grouped by outlet type (Tier-1 national, tech, crypto, AI trade, health / science, newsletter / blog)
- A card for each journalist with the fit reason, relevance score, recent articles, LinkedIn / X and pitch angles
- **Verbatim quotes** from the latest articles of the top Tier A journalists
- A flat CSV that can be moved directly into a spreadsheet or outreach workflow

## Example reports

Two reports from live runs with the defaults, viewable online:

| brand | what it is | journalists (Tier A / B) | report |
|---|---|---|---|
| EverMind | Long-term memory for AI agents | 52 (18 / 34) | [view report](https://beizhangnina.github.io/journalist-finder/examples/reports/evermind/report.html) · [source](examples/reports/evermind/report.html) |
| Apodex | Self-evolving solver for hard research problems | 52 (33 / 19) | [view report](https://beizhangnina.github.io/journalist-finder/examples/reports/apodex/report.html) · [source](examples/reports/apodex/report.html) |

They are masked for publication: emails and phone numbers are removed, LinkedIn and X handles are shortened to their first letter (for example `linkedin.com/in/j•••`, `@a•••`) and are not links, and each journalist shows only the first pitch angle. Names, outlets, tiers, scores, recent articles and quotes are as generated. A real run shows the full contacts and every angle.

---

## Individual commands

| Command | Purpose |
|---|---|
| `campaign <brand.yaml> [--no-paid-contacts] [--skip-discovery]` | The whole funnel and the report |
| `tier <search_id> <journalist_id> <A\|B\|drop>` | Apply a persistent manual override, kept on reruns |
| `enrich <search_id> <brand.yaml>` | Rerun the LinkedIn / X lookup and quotes |
| `show <search_id> <brand.yaml> [--out x.html]` | Re-render the report from stored data |

## Configuration and keys

```bash
cp .env.example .env

GLASSER_API_KEY=     # Data: news search, bylines, LinkedIn / X, article text. https://app.glasser.ai/keys
TOKEN360_API_KEY=    # LLM: scoring, tiering, pitch angles, quotes. https://www.token360.ai
```

Optional settings (all have defaults; see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `JOURNO_NEWS_PROVIDERS` | `exa,firecrawl` | News search providers; also `dataforseo`, `brave`, `tinyfish` |
| `JOURNO_RELEVANCE_MODEL` / `_CLASSIFY_` / `_PITCH_` / `_DEEPDIVE_` / `_DISCOVERY_MODEL` | see Core stack | Model per step |
| `OPENROUTER_API_KEY` / `LLM_API_KEY` + `LLM_BASE_URL` | empty | Use OpenRouter or any OpenAI-compatible gateway instead of Token360 |

In the brand file, `discovery.per_query` sets results per keyword (default 100), `enrich.paid_lookups` turns the paid LinkedIn / X lookups on or off, and `enrich.quotes_top_n` sets how many Tier A journalists get quotes (default 10).

Store keys locally and never paste them into chat. `.env` is ignored by Git.

## Benchmark summary

Details in [benchmarks/discovery.md](benchmarks/discovery.md): we tested every Glasser news endpoint that accepts a date range (Exa, Firecrawl, Brave, Tinyfish, DataForSEO), replaying each of six earlier reports' 30-day windows with their keywords. Exa alone found 57% of the reports' Tier-A journalists at 100 results per keyword; adding Firecrawl raised it to 61%, and adding DataForSEO on top only to 64%. NewsAPI.ai is not on Glasser; tested live with its own key, it added 3 Tier-A journalists across two campaigns and found fewer paywalled-outlet bylines than Exa + Firecrawl, so it is not included. For contacts, the free author page plus Apollo plus one web search matched 60 of 70 LinkedIn profiles in the reports, and X user search raised X matches from 16 to 39 of 64. Re-run the benchmarks on your own reports with the scripts in [scripts/](scripts/); outputs are aggregate numbers only and caches stay in `.bench-cache/` (ignored by Git).

## Cost

Two live campaigns with the defaults (30-day window):

| campaign | keywords | journalists (A / B) | LinkedIn / X | Glasser | Token360 | time |
|---|---:|---|---|---:|---:|---|
| EverMind | 10 | 52 (18 / 34) | 43 / 24 | $2.46 | $0.10 | ~7 min |
| Apodex | 17 | 52 (33 / 19) | 49 / 23 | $4.01 | $0.15 | ~11 min |

Most of the Glasser spend is news search (100 results per keyword per provider), so cost grows with the number of themes and competitors. Lower `discovery.per_query` or drop `firecrawl` from `discovery.providers` to cut it, at some cost in recall. `--no-paid-contacts` removes the Apollo, X search and web lookups. The LLM cost is computed from token usage at Token360 list prices and printed at the end of every campaign.

## Test

```bash
uv pip install -e ".[dev]"
pytest
```

## License

MIT; see [LICENSE](LICENSE).
