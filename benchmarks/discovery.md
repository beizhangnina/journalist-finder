# News search: which Glasser endpoint finds the journalists

**Question.** Glasser has no NewsAPI.ai / Event Registry provider (checked against
`GET /public/catalog`: 104 providers, 2,631 endpoints). Which of its news-search endpoints
finds the journalists a good media list should contain, at what cost?

**Reference set.** Six earlier Journalist Finder reports (AI, health, crypto and research
brands): 102 Tier-A and 293 Tier-A+B journalists. Each report's own 30-day window and its
themes / competitors as keywords were replayed through every endpoint. A journalist counts
as found when a byline in the results matches their name (first + last). Recall here is
before LLM scoring, so it is the ceiling for the rest of the pipeline.

**Candidates** (only endpoints that take a date range can replay a past window):

| endpoint | date filter | price | bylines |
|---|---|---|---|
| `exa:/search`, category `news` | start / end published date | $0.007 per 10 results, +$0.001 per extra result | in the result (`author`) |
| `firecrawl:/v2/search`, source `news` | custom date range | $0.0005 per result | no |
| `brave:/news/search` | freshness `YYYY-MM-DDtoYYYY-MM-DD` | $0.005 per call | no |
| `tinyfish:/search`, domain `news` | after / before date | $0.005 per call | no |

Dropped after probes: `serper:/news` and `anyapi:/google.news` (no date range), DataForSEO
Google News (redirect URLs). DataForSEO content analysis was first dropped as mostly newswires;
with its `page_type: news` filter it is a real article index with bylines, so Round 4 tests it.

**Bylines** for endpoints that do not return them: a free plain fetch of the article page
(JSON-LD / author meta tags), then `exa:/contents` ($0.001 per page, batched) for pages that
block plain fetches.

## Round 1: every endpoint, 8 keywords, 25 results per keyword

| provider | articles | byline in result | free page fetch | exa:/contents | no byline |
|---|---:|---:|---:|---:|---:|
| exa | 1048 | 651 | 42 | 5 | 33% |
| brave | 716 | 0 | 355 | 76 | 39% |
| firecrawl | 726 | 0 | 402 | 148 | 24% |
| tinyfish | 463 | 0 | 171 | 55 | 51% |

| provider(s) | Tier A | Tier A+B |
|---|---:|---:|
| exa | 30/102 (29%) | 43/293 (14%) |
| brave | 9/102 (8%) | 16/293 (5%) |
| firecrawl | 17/102 (16%) | 31/293 (10%) |
| tinyfish | 12/102 (11%) | 15/293 (5%) |
| exa + firecrawl (best pair) | 33/102 (32%) | 56/293 (19%) |
| all four | 37/102 (36%) | 65/293 (22%) |

## Round 2: depth (100 results per keyword)

| provider(s) | Tier A | Tier A+B |
|---|---:|---:|
| exa | 46/102 (45%) | 79/293 (26%) |
| firecrawl | 22/102 (21%) | 42/293 (14%) |
| exa + firecrawl | 51/102 (50%) | 91/293 (31%) |

## Round 3: every keyword (brand + themes + competitors), 100 results per keyword

| provider | Tier A | Tier A+B |
|---|---:|---:|
| exa | 59/102 (57%) | 106/293 (36%) |

## Round 4: DataForSEO content analysis (news pages), every keyword, 100 results per keyword

`dataforseo:/v3/content_analysis/search/live` searches an index of crawled article text.
With `page_type: ["news"]` and a `date_published` filter it behaves like a news database:
each row carries the byline and publish date.

| provider | articles | byline in result | free page fetch | exa:/contents | no byline |
|---|---:|---:|---:|---:|---:|
| exa | 8476 | 4878 | 308 | 26 | 38% |
| firecrawl | 4020 | 0 | 2158 | 729 | 28% |
| dataforseo | 8395 | 3292 | 911 | 516 | 43% |

| provider(s) | Tier A | Tier A+B |
|---|---:|---:|
| exa | 59/102 (57%) | 106/293 (36%) |
| dataforseo | 27/102 (26%) | 47/293 (16%) |
| exa + firecrawl | 63/102 (61%) | 121/293 (41%) |
| exa + dataforseo | 63/102 (61%) | 119/293 (40%) |
| exa + firecrawl + dataforseo | 66/102 (64%) | 131/293 (44%) |

DataForSEO alone finds half as many of the reports' journalists as Exa, and adds three
Tier-A journalists on top of Exa + Firecrawl. Glasser spend for this round: about $8.3.

## Round 5: NewsAPI.ai, tested outside Glasser and not adopted

NewsAPI.ai's free plan only searches the last 30 days, so it cannot replay the six
reports' windows. It was tested live instead: the two example campaigns (EverMind,
Apodex; window 2026-11-05 to 2026-12-05) were searched again through NewsAPI.ai with the
same keywords, its journalists were added to each campaign's database, and every
journalist was scored and tiered again.

| campaign | NewsAPI.ai articles | with a byline | journalists not found by Exa + Firecrawl | of those in Tier A / B |
|---|---:|---:|---:|---:|
| EverMind (10 keywords) | 538 | 194 (36%) | 144 | 0 / 0 |
| Apodex (17 keywords) | 509 | 187 (37%) | 103 | 3 / 0 |

NewsAPI.ai adds new names, but few of them rank high enough for the A / B list: the
reporters who matter most are already in the Exa + Firecrawl results. Its results lean to
long-tail sites, and on these keywords Exa + Firecrawl found more bylined articles from
paywalled outlets (NYT, Forbes, Bloomberg, WSJ, The Information, Wired) than NewsAPI.ai
did: a media list needs the headline, byline and outlet, which are public even behind a
paywall. NewsAPI.ai is therefore not part of Journalist Finder.

## Decision

- Default providers `exa` + `firecrawl`, 100 results per keyword, every keyword.
  Exa does most of the work and brings its own bylines; Firecrawl adds about 5 points of
  Tier-A recall for ~$0.05 per keyword plus bylines.
- DataForSEO stays available (`dataforseo`), off by default: +3 points of Tier-A recall for
  about $0.03 per keyword plus bylines.
- NewsAPI.ai (not on Glasser) was tested with its own key and left out (Round 5).
- Brave and Tinyfish stay available (`discovery.providers` or `JOURNO_NEWS_PROVIDERS`) but
  are off by default: lower recall, and every byline has to be fetched.
- The remaining gap is mostly outlets whose articles Exa does not index in the window and
  bylines no source exposes. The earlier reports came from a different news index, so 100%
  is not reachable by any provider.

Cost: about $0.10 per keyword for Exa at 100 results and $0.05 for Firecrawl, plus up to
$0.001 per article whose byline needs `exa:/contents`. Glasser spend for these three rounds:
about $16.7.

Rerun: `python scripts/benchmark_discovery.py <reports folder> --providers exa,firecrawl --per-query 100 --keywords 20`.
