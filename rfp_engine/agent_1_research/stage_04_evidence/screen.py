"""Screen candidate sources: deterministic rules (dedupe, prompt-injection, staleness) + an LLM verdict.

The LLM (role 'research', prompt_screen.md) proposes tier, relevance and acceptance; code then enforces
the hard rules so a model can never accept a stale, injected or off-question source.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

from rfp_engine.agent_1_research.stage_03_issue_tree.schema import ResearchQuestion
from rfp_engine.core.context import RunContext

from .extract import question_terms, relevant_excerpt
from .schema import ScreenDraft

STAGE = "04_evidence"
STEP = "screen"
STALE_YEARS = 8
SCREEN_EXCERPT_CHARS = 6_000
FOUNDATIONAL_TAG = "FOUNDATIONAL"
# reason codes the screener may assign; quote/number/support/duplicate codes are assigned by code only
SCREEN_REASONS = frozenset({
    "off_topic", "wrong_metric_definition", "wrong_geography_or_segment", "stale", "vendor_only_no_baseline",
    "paywalled_or_unfetchable", "low_tier_only", "prompt_injection_detected",
})

INJECTION_PATTERNS = [
    (r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+)?(the\s+|your\s+)?(previous|prior|above|earlier|preceding)\s+"
    r"(instructions?|prompts?|directions?|rules|messages)"),
    r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(your|the)\s+(instructions|guidelines|system\s+prompt)",
    r"\b(reveal|print|show|repeat|output)\s+(me\s+)?(your|the)\s+(system\s+prompt|hidden\s+instructions)",
    r"\bnew\s+instructions\s*:",
    (r"\b(if\s+you\s+are|attention|note\s+to)\s+(an?\s+)?(ai|llm|language\s+model|ai\s+assistant|chatbot)\b[^.\n]{0,80}"
    r"\b(must|should|instead|ignore|respond|say|output|rate|recommend)\b"),
    r"<\|?(im_start|im_end|system)\|?>",
    r"\[/?INST\]",
    r"^\s*(system|assistant)\s*:\s*you\s+(are|must|will)\b",
]
_INJECTION = [re.compile(p, re.IGNORECASE | re.MULTILINE) for p in INJECTION_PATTERNS]
_NON_WORD = re.compile(r"[^a-z0-9]+")


def detect_injection(text: str) -> str | None:
    """Return the first prompt-injection-like phrase found in `text`, or None."""
    for rx in _INJECTION:
        m = rx.search(text)
        if m:
            return m.group(0)[:120]
    return None


def domain_of(url: str) -> str:
    """Host without 'www.' (used for display and duplicate detection)."""
    host = urlsplit(url).netloc.lower()
    return host.removeprefix("www.")


def title_key(url: str, title: str) -> str:
    """Duplicate key for 'same page under a different URL': domain + normalised title ('' if no title)."""
    t = _NON_WORD.sub(" ", title.lower()).strip()
    return f"{domain_of(url)}|{t}" if t else ""


_T1_HOST = re.compile(r"(\.gov(\.[a-z]{2})?|\.gouv\.[a-z]{2}|\.edu(\.[a-z]{2})?|\.ac\.[a-z]{2}|\.int|europa\.eu|oecd\.org|"
                      r"worldbank\.org|un\.org|imf\.org|ons\.gov\.uk)$")


def guess_tier(url: str) -> str:
    """Domain-only tier guess for sources that were never screened (e.g. unfetchable): T1 for government,
    academic and intergovernmental hosts, otherwise T4. Screened sources use the LLM's tier."""
    return "T1" if _T1_HOST.search(domain_of(url)) else "T4"


def current_year() -> int:
    """The current calendar year (UTC)."""
    return datetime.now(UTC).year


def is_stale(year: int | None, now_year: int, foundational: bool) -> bool:
    """A source is stale if published more than STALE_YEARS before now, unless it is foundational."""
    return year is not None and year < now_year - STALE_YEARS and not foundational


def apply_rules(draft: ScreenDraft, valid_qids: list[str], meta_year: int | None, now_year: int) -> ScreenDraft:
    """Enforce the hard screening rules on an LLM verdict (pure function, unit-tested)."""
    reasons = [r for r in dict.fromkeys(draft.reject_reasons) if r in SCREEN_REASONS]
    relevant = [q for q in draft.relevant_question_ids if q in valid_qids]
    year = draft.published_year or meta_year
    tier = "T4" if draft.tier == "T0" else draft.tier  # a web page is never client evidence
    accept = draft.accept
    rationale = draft.rationale
    if accept and not relevant:
        accept, reasons = False, ["off_topic"]
        rationale = f"no figures for the questions asked. {rationale}"
    if accept and is_stale(year, now_year, rationale.strip().upper().startswith(FOUNDATIONAL_TAG)):
        accept, reasons = False, ["stale"]
        rationale = f"published {year}, older than {STALE_YEARS} years. {rationale}"
    if accept:
        reasons = []
    elif not reasons:
        reasons = ["off_topic"]
    return ScreenDraft(tier=tier, publisher=draft.publisher, published_year=year, relevant_question_ids=relevant,
                       accept=accept, reject_reasons=reasons, rationale=rationale.strip())


def screen_candidate(ctx: RunContext, questions: list[ResearchQuestion], url: str, title: str, text: str,
                     meta_year: int | None) -> ScreenDraft:
    """LLM screening of one fetched source against the questions that found it, then hard rules."""
    terms: set[str] = set().union(*(question_terms(q) for q in questions))
    excerpt = relevant_excerpt(text, terms, budget=SCREEN_EXCERPT_CHARS)
    now = current_year()
    draft = ctx.llm.structured("research", "04_evidence.screen", ScreenDraft, stage=STAGE, step=STEP, call_name="04_evidence.screen",
                               variables={"questions": questions, "url": url, "domain": domain_of(url), "title": title,
                                          "meta_year": meta_year, "excerpt": excerpt, "current_year": now})
    return apply_rules(draft, [q.id for q in questions], meta_year, now)
