"""Discover candidate source URLs for a research question via OpenRouter web search.

Mechanism (verified against the live API): the `openrouter:web_search` server tool works on the chat
completions endpoint; results come back as `message.annotations` of type `url_citation`
({url, title, content}). If the server tool fails or yields nothing, we fall back to the deprecated `web`
plugin (`extra_body={"plugins": [{"id": "web", ...}]}`), and as a last resort to URLs in the reply text.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from rfp_engine.agent_1_research.stage_03_issue_tree.schema import ResearchQuestion
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.client import LLMError
from rfp_engine.core.llm.prompts import render_prompt

STAGE = "04_evidence"
STEP = "search"
PROMPT = "04_evidence.search"
SNIPPET_CHARS = 600
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\")\]]+")
_TRACKING_PREFIXES = ("utm_", "mc_")
_TRACKING_NAMES = {"fbclid", "gclid", "msclkid", "ref", "source"}


def _is_tracking(param: str) -> bool:
    p = param.lower()
    return p in _TRACKING_NAMES or p.startswith(_TRACKING_PREFIXES)


def normalise_url(url: str) -> str:
    """Canonical form used for dedupe: lower-case host, no fragment, no tracking params, no trailing slash."""
    parts = urlsplit(url.strip().rstrip(".,;"))
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not _is_tracking(k)])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def _annotation_results(raw: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for ann in raw.get("annotations") or []:
        if not isinstance(ann, dict) or ann.get("type") != "url_citation":
            continue
        cit = ann.get("url_citation") or ann  # nested (OpenAI style) or flattened
        url = cit.get("url") or ""
        if url.startswith("http"):
            out.append({"url": url, "title": cit.get("title") or "", "snippet": (cit.get("content") or "")[:SNIPPET_CHARS]})
    return out


def _text_results(text: str) -> list[dict[str, str]]:
    return [{"url": u, "title": "", "snippet": ""} for u in _URL_IN_TEXT.findall(text or "")]


def _unique(results: list[dict[str, str]], limit: int) -> list[dict[str, str]]:
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for r in results:
        key = normalise_url(r["url"])
        if key in seen:
            continue
        seen.add(key)
        out.append({**r, "url": key})
        if len(out) >= limit:
            break
    return out


def search_web(ctx: RunContext, question: ResearchQuestion, max_results: int) -> list[dict[str, str]]:
    """Return up to `max_results` unique {url, title, snippet} candidates for the question (role 'search')."""
    system, user, phash = render_prompt(PROMPT, {"question": question, "max_results": max_results})
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    tool = {"type": "openrouter:web_search",
            "parameters": {"engine": "exa", "max_results": max_results, "max_total_results": max_results * 3}}
    results: list[dict[str, str]] = []
    text = ""
    try:
        text, raw = ctx.llm.raw("search", messages, stage=STAGE, step=STEP, tools=[tool], max_tokens=2000,
                                call_name=f"{PROMPT}:{question.id}", prompt=PROMPT, prompt_hash=phash)
        results = _annotation_results(raw)
    except LLMError as e:
        ctx.warn("research", STAGE, f"{question.id}: web_search server tool failed ({str(e)[:120]}); using web plugin", step=STEP)
    if not results:
        plugin = {"plugins": [{"id": "web", "engine": "exa", "max_results": max_results}]}
        text, raw = ctx.llm.raw("search", messages, stage=STAGE, step=STEP, extra_body=plugin, max_tokens=2000,
                                call_name=f"{PROMPT}.plugin:{question.id}", prompt=PROMPT, prompt_hash=phash)
        results = _annotation_results(raw) or _text_results(text)
    return _unique(results, max_results)
