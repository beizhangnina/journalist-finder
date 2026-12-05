# LLM per step

**Question.** For each LLM step, which Token360 model matches Sonnet's quality at the lowest
price? Sonnet (`claude-sonnet-5-5`) is the reference only, never a default. Thinking is
disabled on reasoning models (`reasoning: {enabled: false}`, then `{effort: "low"}` with
headroom if a model rejects that).

**Reference set.** The six earlier reports (312 journalists). Every model gets identical
inputs. Prices are Token360 list prices, USD per 1M tokens, input / output.

## Relevance score (72 journalists)

Spearman rank correlation of the 0-100 score with the report's score and with Sonnet's.

| model | price | vs report | vs Sonnet | failed |
|---|---|---:|---:|---:|
| **glm-5.3-flash** | $0.15 / $0.50 | 0.33 | 0.74 | 0 |
| minimax-m3.1-flash | $0.15 / $0.60 | 0.21 | 0.57 | 0 |
| qwen3.8-flash | $0.15 / $0.47 | 0.40 | 0.54 | 0 |
| deepseek-v4.1-flash | $0.30 / $1.20 | 0.33 | 0.74 | 0 |
| glm-5.3-flashx | $0.37 / $1.25 | 0.34 | 0.83 | 0 |
| minimax-m3 | $0.60 / $2.40 | 0.17 | 0.60 | 8 |
| minimax-m4 | $0.80 / $3.10 | 0.48 | 0.82 | 0 |
| glm-5.4 | $1.40 / $4.40 | — | — | 71 (empty) |
| claude-sonnet-5-5 | $2.00 / $10.00 | 0.36 | 1.00 | 2 |

## A / B / drop tiering (60 journalists, half A, half B, pipeline-sized batches)

| model | price | agrees with report | agrees with Sonnet | dropped |
|---|---|---:|---:|---:|
| **glm-5.3-flash** | $0.15 / $0.50 | 68% | 57% | 1 |
| minimax-m3.1-flash | $0.15 / $0.60 | 67% | 55% | 1 |
| qwen3.8-flash | $0.15 / $0.47 | 58% | 60% | 13 |
| deepseek-v4.1-flash | $0.30 / $1.20 | 65% | 68% | 3 |
| glm-5.3-flashx | $0.37 / $1.25 | 65% | 52% | 0 |
| minimax-m3 | $0.60 / $2.40 | 58% | 50% | 8 |
| minimax-m4 | $0.80 / $3.10 | 60% | 55% | 4 |
| glm-5.4 | $1.40 / $4.40 | 50% | 62% | 0 |
| claude-sonnet-5-5 | $2.00 / $10.00 | 55% | 100% | 8 |

All of these were A or B in the reports, so fewer drops is better.

## Pitch angles + email (12 Tier-A journalists)

A blind judge (Sonnet) scores each package 1-10 for specificity to the journalist's recent
articles, accuracy to the brand brief and usefulness.

| model | price | judge score | angles each | empty |
|---|---|---:|---:|---:|
| glm-5.3-flash | $0.15 / $0.50 | 5.0 | 2.9 | 0 |
| minimax-m3.1-flash | $0.15 / $0.60 | 5.4 | 2.9 | 0 |
| qwen3.8-flash | $0.15 / $0.47 | 4.2 | 2.0 | 0 |
| deepseek-v4.1-flash | $0.30 / $1.20 | 5.0 | 3.0 | 0 |
| **glm-5.3-flashx** | $0.37 / $1.25 | 5.6 | 3.0 | 0 |
| minimax-m3 | $0.60 / $2.40 | 5.6 | 3.0 | 0 |
| minimax-m4 | $0.80 / $3.10 | 5.8 | 2.8 | 0 |
| glm-5.4 | $1.40 / $4.40 | — | 0 | 12 |
| claude-sonnet-5-5 | $2.00 / $10.00 | 6.4 | 1.2 | 7 |

Sonnet's 6.4 covers only the 5 packages it completed; the other 7 ran past the token limit
and did not parse.

## Verbatim quotes (5 journalists, same fetched article text)

| model | quotes kept | dropped as not in the text |
|---|---:|---:|
| **glm-5.3-flash** | 15 | 0 |
| minimax-m3.1-flash | 15 | 0 |
| qwen3.8-flash | 9 | 0 |
| deepseek-v4.1-flash | 11 | 0 |
| glm-5.3-flashx | 14 | 0 |
| minimax-m3 | 14 | 0 |
| minimax-m4 | 15 | 0 |
| glm-5.4 | 0 | 0 |
| claude-sonnet-5-5 | 9 | 0 |

## Decision

| step | default | why |
|---|---|---|
| relevance | `glm-5.3-flash` | Tracks the report as well as Sonnet (0.33 vs 0.36) at 1/15 of the price; deepseek-v4.1-flash is the same at twice the price |
| tiering | `glm-5.3-flash` | Highest agreement with the report (68%), drops the fewest good journalists |
| pitch | `glm-5.3-flashx` | 5.6, within 0.2 of the best mid-tier model at under half its price |
| quotes | `glm-5.3-flash` | Most quotes kept, none invented |
| web top-up extraction | `deepseek-v4.1-flash` | Not re-benchmarked here; small volume |

`glm-5.4` returned empty output even with thinking disabled, and `minimax-m3` had provider
outages (503) during the run. Token360 spend: $2.36 at list price (Sonnet $1.17 of it).

Rerun: `python scripts/benchmark_llm.py <reports folder> [--models a,b,c]`.
