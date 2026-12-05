"""LLM client (any OpenAI-compatible gateway) + the journalist prompts.

Provider, first one configured wins:
  LLM_API_KEY (+ LLM_BASE_URL)   any OpenAI-compatible endpoint
  TOKEN360_API_KEY               Token360 (default; https://api.token360.ai/v1)
  OPENROUTER_API_KEY             OpenRouter (optional alternative)

Each stage has its own model, overridable by env var (JOURNO_<STAGE>_MODEL) or, for
tiering, by `tiering.model` in the brand file. Model ids are the provider's own
(Token360: "glm-5.3-flash"; OpenRouter: "deepseek/deepseek-chat-v3.1"). Defaults were
chosen per stage in benchmarks/llm-models.md; Sonnet is only the reference there.
Live web evidence comes from Glasser (journofinder/glasser.py), never from the model.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import threading
import time
from collections import defaultdict
from typing import Any

from openai import OpenAI

from . import env

logger = logging.getLogger("journofinder.llm")

# provider -> (key env, base-url env, default base url)
PROVIDERS: dict[str, tuple[str, str, str]] = {
    "custom": ("LLM_API_KEY", "LLM_BASE_URL", "https://api.token360.ai/v1"),
    "token360": ("TOKEN360_API_KEY", "TOKEN360_BASE_URL", "https://api.token360.ai/v1"),
    "openrouter": ("OPENROUTER_API_KEY", "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
}

# stage -> env override
STAGE_ENV = {
    "relevance": "JOURNO_RELEVANCE_MODEL",   # 0-100 fit per journalist (high volume)
    "classify": "JOURNO_CLASSIFY_MODEL",     # A / B / drop tiering (judgment)
    "pitch": "JOURNO_PITCH_MODEL",           # angles + ready-to-send pitch per A/B journalist
    "discovery": "JOURNO_DISCOVERY_MODEL",   # bylines out of web search results (top-up discovery)
    "deepdive": "JOURNO_DEEPDIVE_MODEL",     # recent sharp claims from fetched articles
}

# Defaults per provider. Token360 picks come from benchmarks/llm-models.md.
DEFAULT_MODELS: dict[str, dict[str, str]] = {
    "token360": {
        # benchmarks/llm-models.md
        "relevance": "glm-5.3-flash",
        "classify": "glm-5.3-flash",
        "pitch": "glm-5.3-flashx",
        "discovery": "deepseek-v4.1-flash",
        "deepdive": "glm-5.3-flash",
    },
    # OpenRouter route: one inexpensive model for every stage.
    "openrouter": {s: "deepseek/deepseek-chat-v3.1" for s in STAGE_ENV},
}
DEFAULT_MODELS["custom"] = DEFAULT_MODELS["token360"]

# Token360 list prices, USD per 1M tokens (input, output), from
# https://api.token360.ai/public/models. Where a model lists more than one rule, the
# higher one is used so cost estimates are conservative.
LIST_PRICES: dict[str, tuple[float, float]] = {
    "deepseek-v4.1-flash": (0.30, 1.20),
    "glm-5.3-flash": (0.15, 0.50),
    "minimax-m3.1-flash": (0.15, 0.60),
    "minimax-m3": (0.60, 2.40),
    "qwen3.8-flash": (0.15, 0.47),
    "glm-5.3-flashx": (0.37, 1.25),
    "minimax-m4": (0.80, 3.10),
    "glm-5.4": (1.40, 4.40),
    "glm-5.3": (1.40, 4.40),
    "claude-sonnet-5-5": (2.00, 10.00),
}

LLM_TIMEOUT_SECONDS = 240

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```\s*$", re.MULTILINE)
_BAD_ESCAPE_RE = re.compile(r'\\(?!["\\/bfnrtu])')


def provider() -> str:
    """The configured provider name, or "" when no LLM key is set."""
    env.load()
    for name, (key_env, _, _) in PROVIDERS.items():
        if os.getenv(key_env):
            return name
    return ""


def available() -> bool:
    return bool(provider())


def require() -> None:
    if not available():
        raise RuntimeError("No LLM key set. Put TOKEN360_API_KEY (or OPENROUTER_API_KEY / "
                           "LLM_API_KEY + LLM_BASE_URL) in .env or export it.")


def model_for(stage: str, override: str | None = None) -> str:
    """Model for a stage: explicit override > env var > provider default.

    An id from another provider's namespace (OpenRouter's "vendor/model" while the
    provider is Token360, or a retired apodex-* id) is ignored with a log line, so an
    old brand file never sends an unknown model."""
    prov = provider() or "token360"
    default = DEFAULT_MODELS[prov][stage]
    for cand in (override, env.get(STAGE_ENV[stage])):
        if not cand:
            continue
        if cand.startswith("apodex") or (prov != "openrouter" and "/" in cand):
            logger.info("model %r does not fit provider %s; using %s for %s", cand, prov, default, stage)
            continue
        return cand
    return default


def relevance_model() -> str:
    return model_for("relevance")


def pitch_model() -> str:
    return model_for("pitch")


def _client() -> OpenAI:
    prov = provider()
    if not prov:
        require()
    key_env, url_env, default_url = PROVIDERS[prov]
    headers = {}
    if prov == "openrouter" and env.get("OPENROUTER_APP_NAME"):
        headers["X-Title"] = env.get("OPENROUTER_APP_NAME")
    return OpenAI(api_key=os.environ[key_env], base_url=env.get(url_env) or default_url,
                  default_headers=headers or None)


# ---------- usage accounting ----------

_usage: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])   # model -> [calls, in, out]
_usage_lock = threading.Lock()


def usage() -> dict[str, dict[str, int]]:
    """Token usage per model since start (or reset_usage()), from the API's `usage`."""
    with _usage_lock:
        return {m: {"calls": c, "input_tokens": i, "output_tokens": o} for m, (c, i, o) in _usage.items()}


def reset_usage() -> None:
    with _usage_lock:
        _usage.clear()


def cost_estimate() -> float | None:
    """List-price cost of this process's LLM calls, or None if a model's price is unknown."""
    total = 0.0
    for m, u in usage().items():
        if m not in LIST_PRICES:
            return None
        pin, pout = LIST_PRICES[m]
        total += u["input_tokens"] * pin / 1e6 + u["output_tokens"] * pout / 1e6
    return total


# ---------- JSON parsing (lenient) ----------

def _strip_fences(text: str) -> str:
    return _FENCE_RE.sub("", text).strip()


def _loads_lenient(s: str) -> Any:
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        # common model slips: stray backslashes, trailing commas before } or ]
        fixed = re.sub(r",\s*([}\]])", r"\1", _BAD_ESCAPE_RE.sub(r"\\\\", s))
        return json.loads(fixed)


def _parse_json(text: str) -> Any:
    cleaned = _strip_fences(text)
    if not cleaned:
        raise ValueError("empty response")
    try:
        return _loads_lenient(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", cleaned, re.DOTALL)
        if m:
            return _loads_lenient(m.group(1))
        raise


# Every stage asks for short JSON, so model "thinking" only burns output tokens (and can
# eat the whole max_tokens, leaving an empty answer). Ask for it off; models that refuse
# get the lowest effort plus headroom. The working setting is remembered per model.
_REASONING_TRIES: list[dict | None] = [{"enabled": False}, {"effort": "low"}, None]
REASONING_HEADROOM = 2048
_reasoning: dict[str, int] = {}


def _reasoning_rejected(exc: Exception) -> bool:
    s = str(exc).lower()
    return "400" in s and any(w in s for w in ("think", "reason", "effort", "invalid request params"))


def _call_once(model: str, prompt: str, max_tokens: int) -> str:
    client = _client()
    i = _reasoning.get(model, 0)
    while True:
        r = _REASONING_TRIES[i]
        try:
            resp = client.chat.completions.create(
                model=model,
                max_tokens=max_tokens + (REASONING_HEADROOM if r and "effort" in r else 0),
                messages=[{"role": "user", "content": prompt}],
                timeout=LLM_TIMEOUT_SECONDS,
                extra_body={"reasoning": r} if r is not None else None,
            )
            _reasoning[model] = i
            break
        except Exception as exc:  # noqa: BLE001
            if i + 1 < len(_REASONING_TRIES) and _reasoning_rejected(exc):
                i += 1
                continue
            raise
    u = getattr(resp, "usage", None)
    with _usage_lock:
        rec = _usage[model]
        rec[0] += 1
        rec[1] += int(getattr(u, "prompt_tokens", 0) or 0)
        rec[2] += int(getattr(u, "completion_tokens", 0) or 0)
    text = resp.choices[0].message.content or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def _is_timeout(exc: Exception) -> bool:
    s = f"{type(exc).__name__} {exc}".lower()
    return "timeout" in s or "timed out" in s


def call_json(model: str, prompt: str, max_tokens: int = 1024, max_retries: int = 2) -> Any:
    """LLM call that expects JSON. Retries empty / unparseable answers and transient
    errors with backoff; never retries a timeout (a stalled server would just eat another
    full window). The final failure raises so the caller can degrade gracefully."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            text = _call_once(model, prompt, max_tokens)
            if not text.strip():
                raise ValueError("empty response from model")
            return _parse_json(text)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if _is_timeout(exc):
                logger.warning("LLM call timed out, not retrying (model=%s): %s", model, exc)
                break
            if attempt < max_retries:
                delay = (2 ** attempt) + random.uniform(0, 0.5)
                logger.warning("LLM call %d/%d failed (model=%s): %s; retrying in %.1fs",
                               attempt + 1, max_retries + 1, model, exc, delay)
                time.sleep(delay)
            else:
                logger.warning("LLM call failed after %d attempts (model=%s): %s", attempt + 1, model, exc)
    assert last_exc is not None
    raise last_exc


# ---------- 1. relevance (does this journalist cover our space?) ----------

def score_relevance(brand_summary: str, journalist: dict, model: str | None = None) -> dict:
    """Score 0-100 how well a journalist's recent coverage fits the brand's space.

    journalist: {name, outlet, signal (recent headlines joined), article_count}
    """
    signal = (journalist.get("signal") or "")[:1500]
    prompt = f"""Score how relevant this JOURNALIST is for a PR outreach list, based on their recent coverage.

Brand / launch context:
{brand_summary}

Journalist: {journalist.get('name')} ({journalist.get('outlet') or 'unknown outlet'})
Recent article headlines by this journalist ({journalist.get('article_count', 0)} in window):
{signal}

Score 0-100 on TOPICAL fit AND source quality together:
- 90+: an individual reporter at an established outlet who covers THIS exact space
  (the sector, the category, the competitors) deeply and specifically.
- 70-89: a credible reporter on an adjacent beat; they would plausibly cover this.
- 50-69: tangential — covers the broad area but not this specific space.
- <50: not relevant.

Penalise hard (cap at 40) if this looks like a CONTENT FARM / SEO aggregator / wire
re-poster rather than a real reporter worth pitching: keyword-stuffed roundups,
churned daily briefs with no individual point of view, or generic rewrites.

Return JSON only: {{"score": <int>, "reason": "<one sentence; note if farm/wire>"}}"""
    result = call_json(model or relevance_model(), prompt, max_tokens=256)
    if not isinstance(result, dict):
        return {"score": 0, "reason": "non-dict response"}
    try:
        score = int(result.get("score", 0))
    except (TypeError, ValueError):
        score = 0
    return {"score": max(0, min(100, score)), "reason": str(result.get("reason", ""))[:500]}


# ---------- 2. tiering (A / B / drop) ----------

def _build_tier_prompt(brand_summary: str, competitors: list[str] | None, batch: list[dict]) -> str:
    rows = "\n".join(
        f'{c["journalist_id"]}\t{c["name"]} — {c.get("outlet") or "unknown"} '
        f'[{c.get("outlet_uri") or "no-domain"}] · {c.get("article_count", 0)} articles · '
        f'recent: {c.get("signal", "")[:200]}'
        for c in batch
    )
    comp_line = (
        "Brand competitors (DROP these companies' OWNED media / staff bylines): "
        + ", ".join(competitors) + "\n\n" if competitors else ""
    )
    return f"""You are triaging JOURNALISTS for a founder's press outreach list.

GOAL: find NEUTRAL, INDEPENDENT third-party reporters and editors — at real
editorial outlets or credible independent newsletters — who recently covered this
space and could write about this launch.

Brand / launch context:
{brand_summary}

{comp_line}For EACH journalist below, assign an outreach tier:
- "A": high relevance AND high confidence — a reporter at an established editorial
  outlet whose beat maps directly to this launch. Strongly recommend pitching.
- "B": moderate / narrower relevance, or lower confidence, but still a genuine,
  on-topic, independent reporter worth a pitch. Recall-first: unsure between B and
  drop on an INDEPENDENT reporter → pick B.
- "drop": see the hard rules below.

ALWAYS "drop" (on-topic wording is NOT enough to save these):
1. NOT NEUTRAL — the byline belongs to a company/vendor's OWNED blog or marketing
   site that exists to promote its own product, OR a commercial lead-gen / affiliate
   "best X" directory that monetises this exact category. We can't partner with
   commercially self-interested sources to promote us.
2. COMPETITOR — a listed competitor, any direct competitor, or their owned media/staff.
3. content farm / SEO aggregator / wire re-poster / generic keyword rewrite / off-topic.

KEEP (A/B) independent reporters, editors, columnists and newsletter authors at real
editorial outlets EVEN IF the outlet runs ads. The test is "neutral independent
journalist" vs "company marketing its own product/category". Use the [domain] as a
signal: a vendor/product/comparison domain → likely drop; an editorial outlet
(techcrunch, theverge, a personal newsletter) → likely keep.

Journalists (id<TAB>name — outlet [domain] · count · recent):
{rows}

Return JSON only, one object per journalist:
[{{"journalist_id": <int>, "tier": "A"|"B"|"drop", "rationale": "<one short sentence; if drop, say why: vendor/competitor/farm>"}}]"""


def classify_tiers(
    brand_summary: str,
    journalists: list[dict],
    model: str | None = None,
    batch_size: int = 10,
    competitors: list[str] | None = None,
) -> dict[int, dict]:
    """Tier every journalist A / B / drop, in batches. A journalist the model leaves out
    defaults to B (recall first)."""
    out: dict[int, dict] = {}
    chosen = model_for("classify", model)
    for start in range(0, len(journalists), batch_size):
        batch = journalists[start:start + batch_size]
        prompt = _build_tier_prompt(brand_summary, competitors, batch)
        try:
            result = call_json(chosen, prompt, max_tokens=1400)
        except Exception as exc:  # noqa: BLE001
            logger.warning("classify_tiers batch failed (%s): %s", chosen, exc)
            result = []
        if isinstance(result, list):
            for e in result:
                if not isinstance(e, dict):
                    continue
                try:
                    jid = int(e.get("journalist_id"))
                except (TypeError, ValueError):
                    continue
                tier = str(e.get("tier", "B")).strip().upper()
                tier = {"A": "A", "B": "B", "DROP": "drop"}.get(tier, "B")
                out[jid] = {"tier": tier, "rationale": str(e.get("rationale", ""))[:300]}
        for c in batch:
            out.setdefault(c["journalist_id"], {"tier": "B", "rationale": "(defaulted)"})
    return out


# ---------- 3. pitch angles + pitch email (founder -> journalist) ----------

def generate_pitch_package(
    brand_summary: str, journalist_name: str, outlet: str | None,
    top_articles: list[dict], do_not: list[str] | None = None, model: str | None = None,
) -> dict:
    """One call: 2-3 pitch angles tied to the journalist's recent work, plus a ready-to-send
    pitch email. Returns {"angles": [{angle, references_article}], "pitch": {subject, body}}."""
    lines: list[str] = []
    for i, it in enumerate(top_articles[:3], 1):
        date_s = (it.get("published_at") or "")[:10]
        title = it.get("title", "")
        summary = (it.get("body") or "")[:300]
        lines.append(f'{i}. "{title}" ({date_s}) — {summary}')
    block = "\n".join(lines) if lines else "(no recent relevant articles)"
    guard = ("\nHard guardrails (do NOT violate):\n- " + "\n- ".join(do_not)) if do_not else ""

    prompt = f"""You are a world-class PR strategist and storyteller pitching a product launch
to a specific JOURNALIST. Produce both sharp angles AND a ready-to-send pitch email.

Brand / launch context:
{brand_summary}

Journalist: {journalist_name} ({outlet or 'unknown outlet'})
Their recent relevant articles:
{block}
{guard}

PART 1 — angles: 2-3 specific story hooks. Each must reference a SPECIFIC argument/story/theme
from THIS journalist's recent work and show how our launch extends, challenges, complicates, or
gives a fresh data point to it. Concrete and specific; no generic "this aligns with your interests".

PART 2 — pitch: a compelling, ready-to-send cold pitch email to this journalist. It must make the
case for WHY THEY, SPECIFICALLY, MUST COVER THIS NOW. Requirements:
- subject: punchy, specific, newsworthy (<= 12 words). Not clickbait.
- body: 110-170 words. Open with a hook tied to their recent piece (show you read it). State the
  single most newsworthy claim (the launch + the one number/fact that matters). Explain why it
  matters to THEIR beat and audience, and why it's timely. One clear, low-friction CTA (offer
  exclusive/early access/data/interview). Confident, concrete, no hype, no fabricated numbers or
  customers. First person ("we"), addressed to the journalist by first name.

Return JSON only:
{{
  "angles": [{{"angle": "...", "references_article": "<article title>"}}],
  "pitch": {{"subject": "...", "body": "..."}}
}}"""
    try:
        result = call_json(model or pitch_model(), prompt, max_tokens=1600)
    except Exception as exc:  # noqa: BLE001
        logger.warning("generate_pitch_package failed: %s", exc)
        return {"angles": [], "pitch": {}}
    if not isinstance(result, dict):
        return {"angles": [], "pitch": {}}
    angles = []
    for e in (result.get("angles") or []):
        if isinstance(e, dict) and e.get("angle"):
            angles.append({"angle": str(e["angle"]), "references_article": str(e.get("references_article", ""))})
    pitch = result.get("pitch") or {}
    pitch = {"subject": str(pitch.get("subject", "")), "body": str(pitch.get("body", ""))} if isinstance(pitch, dict) else {}
    return {"angles": angles, "pitch": pitch}


# ---------- 4. top-up discovery: bylines out of web search results ----------

def extract_journalists(rows: list[dict], topics: str, model: str | None = None) -> list[dict]:
    """Web search results (title / url / snippet) -> journalists with a clear individual
    byline at an editorial outlet. Returns [{name, outlet, outlet_uri, article_title,
    article_url}]; failures -> []."""
    if not rows:
        return []
    listing = "\n".join(
        f'{i}. {r.get("title", "")} | {r.get("url", "")} | {r.get("snippet", "")[:160]}'
        for i, r in enumerate(rows[:25], 1)
    )
    prompt = f"""These are web search results about: {topics}

For each result that is a NEWS/EDITORIAL ARTICLE or an independent newsletter post with an
identifiable individual author, extract the author. Skip company blogs, directories, wire
services, and results with no clear individual author. Only use names shown in the results.

Results:
{listing}

Return JSON only:
[{{"name": "<journalist>", "outlet": "<publication>", "outlet_uri": "<domain>", "article_title": "<title>", "article_url": "<url>"}}]"""
    try:
        result = call_json(model_for("discovery", model), prompt, max_tokens=1500)
    except Exception as exc:  # noqa: BLE001
        logger.warning("extract_journalists failed: %s", exc)
        return []
    if not isinstance(result, list):
        return []
    return [e for e in result if isinstance(e, dict) and (e.get("name") or "").strip()]


# ---------- 5. recent sharp claims from the journalist's own articles ----------

def quotes_prompt(journalist_name: str, usable: list[dict]) -> str:
    blocks = "\n\n".join(
        f"[{i}] {a.get('title', '')} ({(a.get('published_at') or '')[:10]}) {a.get('url', '')}\n{a['text'][:3500]}"
        for i, a in enumerate(usable, 1))
    prompt = f"""Below are recent articles by the journalist {journalist_name}.

Pick 2-3 SHARP, specific claims or arguments the journalist makes (their own words, not a
quoted source's), the kind a founder could reference in a pitch. Copy each one VERBATIM
from the text (one sentence, at most 40 words). Do not paraphrase. Do not invent.

{blocks}

Return JSON only:
[{{"quote": "<verbatim sentence>", "article": <article number>}}]"""
    return prompt


def extract_quotes(journalist_name: str, articles: list[dict], model: str | None = None) -> list[dict]:
    """2-3 sharp, specific claims from the journalist's recent articles, quoted verbatim.

    articles: [{url, title, published_at, text}] (text fetched through Glasser). Each quote
    is checked against the article text; one that is not found there is dropped, so the
    report never shows an invented quote. Returns [{quote, date, source}]."""
    usable = [a for a in articles if (a.get("text") or "").strip()][:3]
    if not usable:
        return []
    prompt = quotes_prompt(journalist_name, usable)
    try:
        result = call_json(model_for("deepdive", model), prompt, max_tokens=600)
    except Exception as exc:  # noqa: BLE001
        logger.warning("extract_quotes failed (%s): %s", journalist_name, exc)
        return []
    out = []
    for e in result if isinstance(result, list) else []:
        if not isinstance(e, dict):
            continue
        q = str(e.get("quote") or "").strip().strip('"“”')
        try:
            a = usable[int(e.get("article", 1)) - 1]
        except (TypeError, ValueError, IndexError):
            continue
        if q and _grounded(q, a["text"]):
            out.append({"quote": q, "date": (a.get("published_at") or "")[:10], "source": a.get("url", "")})
    return out[:3]


def _squash(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def _grounded(quote: str, text: str) -> bool:
    """The quote (punctuation and case ignored) appears in the text."""
    q = _squash(quote)
    return len(q) >= 20 and q in _squash(text)
