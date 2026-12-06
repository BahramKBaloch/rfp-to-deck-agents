"""Extract benchmark records from a stored snapshot (role 'extract', prompt_extract.md).

Only the most relevant part of the snapshot is sent: paragraphs are scored by how many of the question's
metric terms they contain (numbers earn a bonus), and the best ones are kept in document order up to a
character budget. Every record comes back with a verbatim quote that verify.py then checks in code.
"""

from __future__ import annotations

import re

from rfp_engine.agent_1_research.stage_03_issue_tree.schema import ResearchQuestion
from rfp_engine.core.context import RunContext

from .schema import BenchmarkDraft, BenchmarkDrafts

STAGE = "04_evidence"
STEP = "extract"
EXTRACT_BUDGET_CHARS = 12_000
MAX_RECORDS_PER_SOURCE = 5
CHUNK_CHARS = 900
_WORD = re.compile(r"[a-z][a-z\-]{2,}")
_DIGIT = re.compile(r"\d")
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "what", "how", "are", "is", "typical", "typically", "average", "rate", "rates",
    "level", "levels", "across", "from", "that", "this", "into", "over", "under", "than", "which", "who", "why",
    "when", "where", "does", "did", "can", "per", "year", "years", "data", "report", "study", "benchmark",
    "benchmarks", "industry", "global", "best", "practice",
})


def question_terms(question: ResearchQuestion) -> set[str]:
    """Lower-case content words from the question, metric, segment and search queries."""
    blob = " ".join([question.question, question.metric, question.segment, *question.search_queries]).lower()
    return {w for w in _WORD.findall(blob) if w not in _STOPWORDS}


def _chunks(text: str) -> list[str]:
    """Split text into ~CHUNK_CHARS chunks on paragraph/line boundaries."""
    out: list[str] = []
    buf = ""
    for para in text.split("\n"):
        if buf and len(buf) + len(para) > CHUNK_CHARS:
            out.append(buf)
            buf = ""
        buf = f"{buf}\n{para}" if buf else para
        while len(buf) > CHUNK_CHARS * 2:  # very long single line (e.g. PDF without breaks)
            out.append(buf[:CHUNK_CHARS])
            buf = buf[CHUNK_CHARS:]
    if buf:
        out.append(buf)
    return out


def _score(chunk: str, terms: set[str]) -> float:
    words = set(_WORD.findall(chunk.lower()))
    hits = len(words & terms)
    return hits + (0.5 if _DIGIT.search(chunk) and hits else 0.0)


def relevant_excerpt(text: str, terms: set[str], budget: int = EXTRACT_BUDGET_CHARS) -> str:
    """Return the whole text if it fits the budget, else the highest-scoring chunks in document order,
    joined with '[...]' markers."""
    if len(text) <= budget:
        return text
    chunks = _chunks(text)
    ranked = sorted(range(len(chunks)), key=lambda i: (-_score(chunks[i], terms), i))
    chosen: list[int] = []
    used = 0
    for i in ranked:
        if used + len(chunks[i]) > budget:
            continue
        chosen.append(i)
        used += len(chunks[i])
    return "\n[...]\n".join(chunks[i] for i in sorted(chosen))


def extract_benchmarks(ctx: RunContext, question: ResearchQuestion, url: str, title: str, text: str) -> list[BenchmarkDraft]:
    """LLM-extract benchmark records answering `question` from a snapshot's text (most relevant ~12k chars)."""
    excerpt = relevant_excerpt(text, question_terms(question))
    out = ctx.llm.structured("extract", "04_evidence.extract", BenchmarkDrafts, stage=STAGE, step=STEP,
                             call_name=f"04_evidence.extract:{question.id}",
                             variables={"question": question, "url": url, "title": title, "source_text": excerpt,
                                        "max_records": MAX_RECORDS_PER_SOURCE})
    records = [r.model_copy(update={"question_id": question.id}) for r in out.records]
    return records[:MAX_RECORDS_PER_SOURCE]
