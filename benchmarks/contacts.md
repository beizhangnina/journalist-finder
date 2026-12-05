# LinkedIn / X lookup

**Question.** Which sources find a journalist's own LinkedIn and X profiles, without
guessing, at what cost? Email is not looked up.

**Reference set.** The 80 journalists in the six earlier reports whose cards list a LinkedIn
or X profile (70 LinkedIn, 64 X), with the article URLs on their cards as input. "Same" means
the profile equals the report's (ignoring URL encoding and accents), "other" a different
profile, "none" nothing found. Some "other" results are the report's error: one reference
slug was a placeholder (`…-123456789`).

| method | endpoint | price | LinkedIn same / other / none | X same / other / none |
|---|---|---|---|---|
| free | the journalist's article pages and the outlet's author page | $0 | 14 / 1 / 55 | 16 / 0 / 48 |
| X search | `anyapi:/twitter.search_users` + name and bio check | $0.0007 | — | 34 / 2 / 28 |
| Apollo | `apollo:/api/v1/people/match` on name + outlet domain | $0.02, free on no match | 36 / 4 / 30 | — |
| web search | `anyapi:/brave.search` "<name> <outlet> linkedin" + name check | $0.001 | 54 / 10 / 6 | 3 / 0 / 61 |
| **pipeline** | free → X search (X); free → Apollo → web search (LinkedIn) | ~$0.003–0.02 | **60 / 7 / 3** | **39 / 2 / 23** |

Also tried on the first 20: `scrapecreators:/v1/linkedin/search/posts` (5 / 1 / 13), weaker
than Apollo at a similar price.

Why this order: the free author page is exact when it exists. Apollo matches on the outlet
domain, so it rarely returns a namesake. Web search finds the most but also more namesakes,
so it only runs when the two before it found nothing. For X, the user search keeps an account
only when its display name is the journalist's and its bio names the outlet; if several
same-name accounts fit, it returns nothing rather than guess.

Glasser spend for the contact rounds: about $1.45.

Rerun: `python scripts/benchmark_contacts.py <reports folder> --cases report`.
