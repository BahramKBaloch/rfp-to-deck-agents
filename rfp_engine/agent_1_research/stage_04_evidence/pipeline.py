"""The evidence pipeline: search, snapshot, screen, extract and verify benchmark figures, then freeze an evidence pack.

  T0 client evidence (one item per KPI baseline)
  DISCOVER  web search per question (concurrent)            -> every URL logged as a SourceCandidate
  DEDUPE    same URL merged; same domain+title rejected     -> 'duplicate'
  FETCH     snapshot each URL (concurrent, URL-cached)       -> 'paywalled_or_unfetchable'
  DEDUPE    identical snapshot text rejected                 -> 'duplicate'
  INJECT    prompt-injection patterns in the text            -> 'prompt_injection_detected'
  SCREEN    LLM verdict + hard rules (stale, relevance)      -> screen reason codes
  EXTRACT   benchmark records per relevant question
  VERIFY    quote in snapshot, value in quote, LLM judge     -> 'quote_not_found' / 'number_not_in_quote' / 'unsupported_by_source'
  TIER      tier from screening, T3 = vendor-reported
  FREEZE    pack manifest EVIDENCE_DIR/packs/<pack_id>.json; frozen mode reuses a pack and only searches new questions
            (the manifest keeps each failed URL's fetch error, echoed on reuse, and 'reused_from' = the reused pack)
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_03_issue_tree.schema import IssueTree, ResearchQuestion
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.client import LLMError
from rfp_engine.core.runstore import EVIDENCE_DIR, RunStore, now_iso

from .extract import extract_benchmarks
from .fetch import HEADERS, TIMEOUT_S, Snapshot, fetch_snapshot, load_snapshot
from .register import register_summary, write_register_csv
from .schema import BenchmarkDraft, EvidenceItem, ScreenDraft, SourceCandidate
from .screen import detect_injection, domain_of, guess_tier, screen_candidate, title_key
from .search import search_web
from .verify import RecordCheck, verify_record

STAGE = "04_evidence"
AGENT = "research"
MAX_WORKERS = 4
CLIENT_SOURCE_ID = "SRC-000"
CLIENT_URL = "client://rfp"
SAME_METRIC_SIMILARITY = 80


@dataclass
class Candidate:
    """Working state for one source while it moves through the pipeline (becomes a SourceCandidate)."""

    id: str
    url: str
    title: str
    question_ids: list[str]
    found_via: str
    snapshot_hash: str = ""  # known up front in frozen mode
    pack_fetch_error: str = ""  # frozen mode: why this URL could not be fetched when the pack was built ('' = unknown)
    snapshot: Snapshot | None = None
    screen: ScreenDraft | None = None
    checks: list[RecordCheck] = field(default_factory=list)
    status: str = "pending"
    reasons: list[str] = field(default_factory=list)
    rationale: str = ""

    def reject(self, reasons: list[str], rationale: str) -> None:
        self.status, self.reasons, self.rationale = "rejected", list(dict.fromkeys(reasons)), rationale


# --------------------------------------------------------------------------- helpers


def question_key(q: ResearchQuestion) -> str:
    """Stable identity of a research question across runs (ids may be renumbered)."""
    blob = "|".join(s.strip().lower() for s in (q.question, q.metric, q.segment, q.geography))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def make_pack_id(questions: list[ResearchQuestion], run_id: str) -> str:
    """pack id = hash of the question set + run id."""
    blob = json.dumps(sorted(question_key(q) for q in questions)) + run_id
    return "pack-" + hashlib.sha256(blob.encode()).hexdigest()[:12]


def _pack_path(pack_id: str) -> Path:
    d = EVIDENCE_DIR / "packs"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{pack_id}.json"


def _pmap[T, R](ctx: RunContext, fn: Callable[[T], R], items: list[T]) -> list[R]:
    """Thread-pool map that keeps tracing spans nested under the calling stage."""
    parent = ctx.tracer.current_span_id()

    def run(item: T) -> R:
        ctx.tracer.bind_parent(parent)
        return fn(item)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return list(pool.map(run, items))


def client_evidence(ex: RFPExtraction) -> list[EvidenceItem]:
    """T0 evidence: one item per KPI with a client-stated baseline (id EV-K-01 style)."""
    out = []
    for k in ex.kpis:
        if k.baseline is None:
            continue
        target = "not stated" if k.target is None else (f"{k.target:+g}% change" if k.target_is_relative_pct else f"{k.target:g}")
        out.append(EvidenceItem(
            id=f"EV-{k.id}", source_id=CLIENT_SOURCE_ID, url=CLIENT_URL, title="Client RFP", publisher=ex.client.name,
            tier="T0", question_id="", metric=k.name, definition=f"Client-stated baseline (target: {target})",
            value=k.baseline, unit=k.unit, range_low=None, range_high=None, geography="", year=None,
            segment=ex.client.industry, quote=k.source_quote, quote_match="client_rfp", support="supported",
            caveats="Client-reported; not independently verified", vendor_reported=False))
    return out


def _client_source(ex: RFPExtraction, n_items: int) -> SourceCandidate:
    return SourceCandidate(
        id=CLIENT_SOURCE_ID, url=CLIENT_URL, title="Client RFP", publisher=ex.client.name, found_by_question_ids=[],
        found_via="client", fetched=True, snapshot_hash="", retrieved_at=now_iso(), published_year=None, tier="T0",
        status="accepted", reject_reasons=[], rationale=f"Client-stated KPI baselines ({n_items} items)")


# --------------------------------------------------------------------------- discovery


def _discover(ctx: RunContext, questions: list[ResearchQuestion], max_results: int) -> dict[str, list[dict[str, str]]]:
    def one(q: ResearchQuestion) -> list[dict[str, str]]:
        try:
            return search_web(ctx, q, max_results)
        except LLMError as e:
            ctx.warn(AGENT, STAGE, f"{q.id}: web search failed - {str(e)[:160]}")
            return []

    return dict(zip([q.id for q in questions], _pmap(ctx, one, questions)))


_WORD = re.compile(r"[a-z0-9]+")
_QUESTION_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "do", "does", "for", "from", "has", "have", "how",
    "in", "is", "it", "its", "of", "on", "or", "over", "per", "than", "that", "the", "their", "them", "to", "typical",
    "what", "when", "where", "which", "who", "with", "within", "achieved", "level", "levels", "rate", "rates",
})
REWORDED_MATCH_MIN = 0.3  # word overlap (Jaccard) needed to treat a reworded question as one already in the pack
REWORDED_MATCH_MARGIN = 0.1  # ...and it must beat the runner-up by this much (a clear winner, never a coin toss)


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in _WORD.findall(text.lower()) if w not in _QUESTION_STOPWORDS and len(w) > 2}


def _similarity(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _frozen_hits(pack: dict[str, Any], questions: list[ResearchQuestion]) -> tuple[dict[str, list[dict[str, str]]], list[ResearchQuestion]]:
    """Split questions into those covered by the pack (with their pack candidates) and those still to search.

    A question matches its pack question by exact identity first; a question the issue tree reworded is matched to
    the most similar unused pack question when it is a clear winner (word overlap of question + metric)."""
    by_key = {q["key"]: q for q in pack["questions"]}
    used: set[str] = set()
    matched: dict[str, str] = {}  # question id -> pack question key
    for q in questions:
        key = question_key(q)
        if key in by_key:
            matched[q.id] = key
            used.add(key)
    for q in questions:
        if q.id in matched:
            continue
        mine = _words(f"{q.question} {q.metric}")
        scored = sorted(((_similarity(mine, _words(f"{p['question']} {p.get('metric', '')}")), p["key"])
                         for p in pack["questions"] if p["key"] not in used), reverse=True)
        runner_up = scored[1][0] if len(scored) > 1 else 0.0
        if scored and scored[0][0] >= REWORDED_MATCH_MIN and scored[0][0] - runner_up >= REWORDED_MATCH_MARGIN:
            matched[q.id] = scored[0][1]
            used.add(scored[0][1])
    hits: dict[str, list[dict[str, str]]] = {}
    uncovered = []
    for q in questions:
        key = matched.get(q.id)
        if key is None:
            uncovered.append(q)
            continue
        hits[q.id] = [{"url": c["url"], "title": c["title"], "snapshot_hash": c["snapshot_hash"],
                       "fetch_error": c.get("fetch_error", "")}  # packs frozen before the field existed have none
                      for c in pack["candidates"] if key in c["question_keys"]]
    return hits, uncovered


def _merge(found: dict[str, list[dict[str, str]]], via: dict[str, str]) -> list[Candidate]:
    """One Candidate per unique URL (question ids merged); same domain+title under another URL -> duplicate."""
    by_url: dict[str, Candidate] = {}
    seen_titles: dict[str, str] = {}
    for qid, results in found.items():
        for r in results:
            if r["url"] in by_url:
                if qid not in by_url[r["url"]].question_ids:
                    by_url[r["url"]].question_ids.append(qid)
                continue
            c = Candidate(id=f"SRC-{len(by_url) + 1:03d}", url=r["url"], title=r.get("title", ""), question_ids=[qid],
                          found_via=via[qid], snapshot_hash=r.get("snapshot_hash", ""), pack_fetch_error=r.get("fetch_error", ""))
            key = title_key(c.url, c.title)
            if key and key in seen_titles:
                c.reject(["duplicate"], f"same page as {seen_titles[key]} (same site and title)")
            elif key:
                seen_titles[key] = c.id
            by_url[c.url] = c
    return list(by_url.values())


# --------------------------------------------------------------------------- per-candidate processing


def _fetch_all(ctx: RunContext, cands: list[Candidate]) -> None:
    todo = [c for c in cands if c.status == "pending"]
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT_S, follow_redirects=True) as client:
        def one(c: Candidate) -> Snapshot:
            if c.snapshot_hash:
                return load_snapshot(c.snapshot_hash) or Snapshot(url=c.url, ok=False, error="snapshot missing from evidence store")
            if c.found_via == "cache":  # frozen pack: this URL could not be fetched when the pack was built; never retry
                if c.pack_fetch_error:
                    return Snapshot(url=c.url, ok=False, error=f"{c.pack_fetch_error} (when the evidence pack was frozen; not retried)")
                return Snapshot(url=c.url, ok=False, error="not fetchable when the evidence pack was frozen (not retried)")
            return fetch_snapshot(c.url, client)

        for c, snap in zip(todo, _pmap(ctx, one, todo)):
            c.snapshot = snap
            if not snap.ok:
                c.reject(["paywalled_or_unfetchable"], f"could not fetch usable text: {snap.error}")
    seen: dict[str, str] = {}
    for c in todo:
        if c.status != "pending":
            continue
        sha = c.snapshot.sha256
        if sha in seen:
            c.reject(["duplicate"], f"identical text to {seen[sha]}")
        else:
            seen[sha] = c.id
            c.title = c.title or c.snapshot.title


def _analyse(ctx: RunContext, c: Candidate, questions: dict[str, ResearchQuestion]) -> None:
    """Injection check, screen, extract and verify one fetched candidate (mutates it)."""
    snap = c.snapshot
    phrase = detect_injection(snap.text)
    if phrase:
        c.reject(["prompt_injection_detected"], f"text contains instructions aimed at AI systems: '{phrase}'")
        return
    qs = [questions[q] for q in c.question_ids]
    c.screen = screen_candidate(ctx, qs, c.url, c.title, snap.text, snap.published_year)
    if not c.screen.accept:
        c.reject(list(c.screen.reject_reasons), c.screen.rationale)
        return
    for qid in c.screen.relevant_question_ids:
        for rec in extract_benchmarks(ctx, questions[qid], c.url, c.title, snap.text):
            c.checks.append(verify_record(ctx, rec, snap.text))
    _settle(c)


def _settle(c: Candidate) -> None:
    """Decide final status from record checks."""
    ok = [k for k in c.checks if k.ok]
    if ok:
        c.status, c.reasons = "accepted", []
        c.rationale = f"{c.screen.rationale} ({len(ok)} of {len(c.checks)} extracted figures verified)"
        return
    if not c.checks:
        c.reject(["off_topic"], f"screened relevant but no benchmark figure for the questions could be extracted. {c.screen.rationale}")
        return
    counts = Counter(k.reason for k in c.checks)
    detail = ", ".join(f"{n} {r}" for r, n in counts.items())
    c.reject(list(counts), f"all {len(c.checks)} extracted figures failed verification ({detail})")


def _analyse_safe(ctx: RunContext, c: Candidate, questions: dict[str, ResearchQuestion]) -> None:
    try:
        _analyse(ctx, c, questions)
    except LLMError as e:  # one bad model response must not sink the whole register; it is recorded, not hidden
        c.reject([], f"pipeline error during screening/extraction: {str(e)[:200]}")
        ctx.warn(AGENT, STAGE, f"{c.id} ({domain_of(c.url)}): {str(e)[:160]}")


# --------------------------------------------------------------------------- assembly


def _to_source(c: Candidate) -> SourceCandidate:
    snap, scr = c.snapshot, c.screen
    fetched = bool(snap and snap.ok)
    publisher = (scr.publisher if scr and scr.publisher else "") or (snap.sitename if snap else "") or domain_of(c.url)
    return SourceCandidate(
        id=c.id, url=c.url, title=c.title or (snap.title if snap else ""), publisher=publisher,
        found_by_question_ids=c.question_ids, found_via=c.found_via, fetched=fetched,
        snapshot_hash=snap.sha256 if fetched else "", retrieved_at=(snap.retrieved_at if snap else "") or now_iso(),
        published_year=scr.published_year if scr else (snap.published_year if snap else None),
        tier=scr.tier if scr else guess_tier(c.url), status=c.status, reject_reasons=c.reasons,
        rationale=c.rationale if scr else (c.rationale + " (tier guessed from domain; not screened)").strip())


def _same_figure(a: BenchmarkDraft, b: BenchmarkDraft) -> bool:
    """Same question, value and unit, and near-identical metric wording."""
    return (a.question_id == b.question_id and a.unit == b.unit and math.isclose(a.value, b.value, abs_tol=1e-9)
            and fuzz.token_set_ratio(a.metric.lower(), b.metric.lower()) >= SAME_METRIC_SIMILARITY)


def _to_evidence(c: Candidate, source: SourceCandidate, start: int) -> list[EvidenceItem]:
    """EvidenceItems for a candidate's verified records; the same figure quoted twice from one source is kept once."""
    out = []
    kept: list[BenchmarkDraft] = []
    for k in (k for k in c.checks if k.ok):
        r, v = k.record, k.verdict
        if any(_same_figure(r, other) for other in kept):
            continue
        kept.append(r)
        caveats = r.caveats
        if v.verdict == "partial":
            caveats = f"{caveats} Judge: partial support - {v.rationale}".strip()
        out.append(EvidenceItem(
            id=f"EV-{start + len(out):03d}", source_id=c.id, url=c.url, title=source.title, publisher=source.publisher,
            tier=source.tier, question_id=r.question_id, metric=r.metric, definition=r.definition, value=r.value,
            unit=r.unit, range_low=r.value_is_range_low, range_high=r.value_is_range_high, geography=r.geography,
            year=r.year, segment=r.segment, quote=" ".join(r.quote.split()), quote_match=k.quote_match, support=v.verdict,
            caveats=caveats, vendor_reported=source.tier == "T3"))
    return out


def _fetch_errors(cands: list[Candidate]) -> dict[str, str]:
    """Source id -> the original fetch error, for every candidate that could not be fetched.

    A reused URL keeps the error recorded when its pack was built (not the 'not retried' wrapper), so the
    reason survives any number of reuses; a URL from an older pack without the field stays unknown ('')."""
    out = {}
    for c in cands:
        if c.pack_fetch_error:
            out[c.id] = c.pack_fetch_error
        elif c.snapshot is not None and not c.snapshot.ok and (c.found_via != "cache" or c.snapshot_hash):
            out[c.id] = c.snapshot.error  # a live fetch failure, or a frozen snapshot missing from the store
    return out


def _pack_manifest(pack_id: str, run_id: str, questions: list[ResearchQuestion], sources: list[SourceCandidate],
                   fetch_errors: dict[str, str] | None = None, reused_from: str | None = None) -> dict[str, Any]:
    """The frozen pack: questions, every candidate URL with its snapshot (or why it had none) and the pack it reused.

    ``reused_from`` explains why a pure reuse still gets a new pack id (the id hashes the run id too)."""
    qkeys = {q.id: question_key(q) for q in questions}
    errors = fetch_errors or {}
    return {
        "pack_id": pack_id, "run_id": run_id, "created_at": now_iso(), "reused_from": reused_from,
        "questions": [{"id": q.id, "key": qkeys[q.id], "question": q.question, "metric": q.metric} for q in questions],
        "candidates": [{"id": s.id, "url": s.url, "title": s.title, "snapshot_hash": s.snapshot_hash, "status": s.status,
                        "reject_reasons": s.reject_reasons, "rationale": s.rationale, "fetch_error": errors.get(s.id, ""),
                        "question_ids": s.found_by_question_ids,
                        "question_keys": [qkeys[q] for q in s.found_by_question_ids if q in qkeys]}
                       for s in sources if s.found_via != "client"],
    }


def _parent_pack_id(ctx: RunContext) -> str | None:
    """Pack id from the nearest ancestor run whose evidence stage wrote an '04_evidence_pack' artifact.

    Walks up the revision chain because a run that reused its parent's evidence stage may not carry the artifact."""
    run_id, seen = ctx.config.parent_run_id, set()
    while run_id and run_id not in seen:
        seen.add(run_id)
        store = RunStore(run_id, create=False)
        art = store.read_artifact("04_evidence_pack")
        if isinstance(art, dict) and art.get("pack_id"):
            return art["pack_id"]
        run_id = store.config().parent_run_id if (store.dir / "config.json").exists() else None
    return None


def _load_pack(ctx: RunContext) -> dict[str, Any] | None:
    """The frozen pack to reuse: config.evidence_pack_id, else the parent run's pack (revision runs).
    None in live mode; frozen mode with no resolvable pack searches everything (with a warning)."""
    if ctx.config.evidence_mode != "frozen":
        return None
    pack_id = ctx.config.evidence_pack_id or _parent_pack_id(ctx)
    if not pack_id:
        ctx.warn(AGENT, STAGE, "Frozen evidence mode but no evidence pack id (config or parent run); searching live")
        return None
    path = _pack_path(pack_id)
    if not path.exists():
        raise FileNotFoundError(f"evidence pack {pack_id} not found at {path}")
    return json.loads(path.read_text())


# --------------------------------------------------------------------------- stage entry point


def build_evidence(ctx: RunContext, ex: RFPExtraction, tree: IssueTree) -> tuple[list[SourceCandidate], list[EvidenceItem]]:
    """Run the full evidence pipeline; writes artifacts '04_sources', '04_evidence', '04_evidence_pack' and
    exports/evidence_register.csv, and freezes a pack manifest under EVIDENCE_DIR/packs/."""
    t0 = client_evidence(ex)
    questions = tree.research_questions[: ctx.config.max_research_questions]
    qmap = {q.id: q for q in questions}
    ctx.say(AGENT, STAGE, f"{len(t0)} client baselines logged as T0 evidence; researching {len(questions)} questions")

    pack = _load_pack(ctx)
    found, via = {}, {}
    to_search = questions
    if pack is not None:
        found, to_search = _frozen_hits(pack, questions)
        via = {qid: "cache" for qid in found}
        ctx.say(AGENT, STAGE, f"Reusing frozen pack {pack['pack_id']} for {len(found)} questions; searching {len(to_search)} new")
    live = _discover(ctx, to_search, ctx.config.max_sources_per_question)
    found.update(live)
    via.update({qid: "web_search" for qid in live})
    cands = _merge({q.id: found.get(q.id, []) for q in questions}, via)
    ctx.say(AGENT, STAGE, f"Discovered {len(cands)} candidate sources; fetching and snapshotting")

    _fetch_all(ctx, cands)
    live_cands = [c for c in cands if c.status == "pending"]
    ctx.say(AGENT, STAGE, f"{len(live_cands)} sources fetched; screening, extracting and verifying figures")
    _pmap(ctx, lambda c: _analyse_safe(ctx, c, qmap), live_cands)

    sources = [_client_source(ex, len(t0))]
    evidence = list(t0)
    n = 1
    for c in cands:
        src = _to_source(c)
        items = _to_evidence(c, src, n) if c.status == "accepted" else []
        n += len(items)
        sources.append(src)
        evidence.extend(items)

    _write_outputs(ctx, questions, sources, evidence, fetch_errors=_fetch_errors(cands),
                   reused_from=pack["pack_id"] if pack is not None else None)
    return sources, evidence


def _write_outputs(ctx: RunContext, questions: list[ResearchQuestion], sources: list[SourceCandidate],
                   evidence: list[EvidenceItem], fetch_errors: dict[str, str] | None = None,
                   reused_from: str | None = None) -> None:
    pack_id = make_pack_id(questions, ctx.store.run_id)
    manifest = _pack_manifest(pack_id, ctx.store.run_id, questions, sources, fetch_errors, reused_from)
    _pack_path(pack_id).write_text(json.dumps(manifest, indent=1))
    summary = register_summary(sources)
    ctx.store.write_artifact("04_sources", sources)
    ctx.store.write_artifact("04_evidence", evidence)
    ctx.store.write_artifact("04_evidence_pack", {"pack_id": pack_id, "summary": summary, **manifest})
    write_register_csv(sources, evidence, ctx.store.exports / "evidence_register.csv")
    web_items = sum(1 for e in evidence if e.tier != "T0")
    ctx.say(AGENT, STAGE,
            f"Evidence Register: {summary['by_status'].get('accepted', 0)} sources accepted, "
            f"{summary['by_status'].get('rejected', 0)} rejected; {web_items} verified benchmark figures; pack {pack_id}"
            + (f" (built on frozen pack {reused_from})" if reused_from else ""),
            summary=summary, pack_id=pack_id)
