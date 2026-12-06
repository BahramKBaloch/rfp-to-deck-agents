"""LLM writes the full slide specs in batches; code binds every number shown to the number catalog.

Numbers may only come from the number catalog. Code enforces it:
* NumberRefs whose source/value is not in the catalog are dropped (with a warning);
* numbers the writer showed but forgot to bind are bound deterministically when they match a client,
  computed or already-cited catalog entry (``autobind``);
* any money / % / pts / x token still unbound triggers one repair round for the batch, then a warning.

NumberRefs for numbers shown outside bullets (titles, tables, cards, callouts) live on the slide's first
drawn bullet; table / chart / cards columns end up with no bullets, so every bullet left is drawable.
"""

from __future__ import annotations

import math
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_06_realism.schema import Claim
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.ghost import ghost_brief
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck, GhostSlide
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import bundle_briefs, client_changes_section, objections_brief, slide_text
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.format import find_numbers
from rfp_engine.core.llm.structured import structured_checked
from rfp_engine.core.schemas.common import NumberRef

from .catalog import catalog_brief, number_catalog, shown_matches, strip_ids, token_unit, values_match
from .schema import Bullet, Callout, Column, DeckSpec, SlideBatch, SlideSpec

STAGE = "10_slides"
BATCH_SIZE = 4
WORKERS = 4
MAX_BULLETS = 6
MAX_BULLET_CHARS = 160
MAX_CARDS = 4
MAX_TITLE_CHARS = 140
MAX_TABLE_ROWS = 12  # renderer limit; lets a KPI table carry one row per KPI
MAX_TOKENS = 32000  # slide batches are long; avoids a wasted truncated call

DRAWN_BULLET_KINDS = ("bullets", "text", "kpi_tiles")  # column kinds whose bullets are drawn on the slide
REQUIREMENT_KINDS = {"requirement", "kpi", "constraint"}  # what a slide's requirement_ids may name (as in QA check D1)
CERTAINTY = re.compile(r"\b(guarantee[sd]?|guaranteeing|risk-free|will deliver|certainly|definitely)\b")

Catalog = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class WriterContext:
    """What every slide batch is validated and finalised against."""

    catalog: list[dict[str, Any]]
    cat: Catalog
    known_ids: set[str]
    id_kinds: dict[str, str]  # id -> kind ("claim", "evidence", "requirement", ...)
    assumed_claims: set[str]
    client_values: tuple[float, ...]  # every money / % / pts / x / days figure in the RFP text

    @classmethod
    def from_bundle(cls, bundle: ArtifactBundle) -> WriterContext:
        """Number catalog, id index and assumption claims of a bundle."""
        catalog = number_catalog(bundle)
        assumed = {c.id for c in bundle.claims if c.is_assumption or c.kind == "assumption"}
        client = tuple(v for _, v in find_numbers(bundle.rfp_text))
        kinds = bundle.ids()
        return cls(catalog=catalog, cat=index_catalog(catalog), known_ids=set(kinds), id_kinds=kinds, assumed_claims=assumed,
                   client_values=client)

    def of_kind(self, ids: list[str], kinds: set[str]) -> list[str]:
        """The ids (order kept, duplicates removed) that exist and are of one of ``kinds``."""
        return list(dict.fromkeys(i for i in ids if self.id_kinds.get(i) in kinds))


def slide_id(order: int) -> str:
    """Canonical slide id for a 1-based position."""
    return f"SL-{order:02d}"


def batches(slides: list[GhostSlide], size: int = BATCH_SIZE) -> list[list[GhostSlide]]:
    """Split into ceil(n/size) batches of near-equal size (3-4 slides for size 4)."""
    if not slides:
        return []
    k = math.ceil(len(slides) / size)
    step = len(slides) / k
    return [slides[round(i * step):round((i + 1) * step)] for i in range(k)]


def _flat(cat: Catalog) -> list[dict[str, Any]]:
    return [e for entries in cat.values() for e in entries]


def index_catalog(catalog: list[dict[str, Any]]) -> Catalog:
    """Catalog entries grouped by source."""
    out: Catalog = {}
    for c in catalog:
        out.setdefault(c["source"], []).append(c)
    return out


# --------------------------------------------------------------------------- number binding


def _bullets(s: SlideSpec) -> list[Bullet]:
    return [*s.left.bullets, *s.right.bullets]


def slide_strings(s: SlideSpec) -> list[str]:
    """Every text string shown on a slide (title, bullets, tables, cards, callouts, footnote)."""
    out = [s.action_title, s.footnote, *(c.text for c in s.callouts)]
    for col in (s.left, s.right):
        out += [col.heading, *(b.text for b in col.bullets)]
        out += [x for c in col.cards for x in (c.title, c.body, c.tag)]
        if col.table:
            out += [*col.table.headers, *(cell for row in col.table.rows for cell in row)]
        if col.chart:
            out.append(col.chart.title)
    return out


def _tokens(text: str) -> list[tuple[str, float]]:
    return find_numbers(strip_ids(text))


def _is_bound(raw: str, v: float, refs: list[NumberRef]) -> bool:
    return any(raw.strip() == r.display.strip() or shown_matches(raw, v, r.value) for r in refs)


def unbound_numbers(s: SlideSpec, client_values: tuple[float, ...] = ()) -> list[str]:
    """Number tokens (money, %, pts, x, days) on the slide that no NumberRef on it accounts for.

    ``client_values`` are numbers stated anywhere in the RFP text; like the D3 check, a token equal to one
    of them counts as client-sourced (e.g. a notice period written only in prose).
    """
    refs = [n for b in _bullets(s) for n in b.numbers]
    return [raw for text in slide_strings(s) for raw, v in _tokens(text)
            if not _is_bound(raw, v, refs) and not any(values_match(abs(v), abs(c)) for c in client_values)]


def _catalog_entry(n: NumberRef, cat: Catalog) -> dict[str, Any] | None:
    """The catalog entry a NumberRef points at: same source and same value (exact, display or display rounding)."""
    shown = _tokens(n.display)
    for c in cat.get(n.source, []):
        if values_match(abs(n.value), abs(c["value"])) or n.display.strip() == c["display"]:
            return c
        if shown and shown_matches(shown[0][0], shown[0][1], c["value"]):
            return c
    return None


def _clean_column(col: Column, cat: Catalog, sid: str, warnings: list[str]) -> Column:
    """Drop NumberRefs not in the catalog; snap kept ones to the catalog value/unit, keeping the display shown in text."""
    bullets = []
    for b in col.bullets:
        keep = []
        for n in b.numbers:
            c = _catalog_entry(n, cat)
            if c is None:
                warnings.append(f"{sid}: dropped NumberRef {n.display} <- {n.source} (not in the number catalog)")
                continue
            display = n.display if n.display in b.text or c["display"] not in b.text else c["display"]
            keep.append(n.model_copy(update={"value": c["value"], "unit": c["unit"], "display": display}))
        bullets.append(b.model_copy(update={"numbers": keep}))
    return col.model_copy(update={"bullets": bullets})


# --------------------------------------------------------------------------- deterministic auto-binding

SOURCE_PRIORITY = ("K-", "C-", "CALC:", "EV-", "ASSUMPTION:")
SAFE_SOURCES = ("K-", "C-", "CALC:")
UNIT_COMPAT = {"currency": {"currency"}, "pct": {"pct"}, "pts": {"pts", "pct"}, "ratio": {"ratio"}, "days": {"days"},
               "other": {"currency", "count", "other"}}


def _lookup(raw: str, v: float, catalog: list[dict[str, Any]], preferred: set[str]) -> dict[str, Any] | None:
    """Best catalog entry for a token the writer forgot to bind: same display (or value within 0.5%), compatible unit.

    Only sources the slide already cites, or client / computed numbers, are eligible (a common value such as
    "25%" must not silently acquire an unrelated benchmark as its source). Ranking: cited sources first,
    then client > computed > evidence > assumption.
    """
    allowed = UNIT_COMPAT[token_unit(raw)]
    cands = [c for c in catalog if c["unit"] in allowed and (raw == c["display"] or values_match(abs(v), abs(c["value"])))
             and (c["source"] in preferred or c["source"].startswith(SAFE_SOURCES))]
    if not cands:
        return None

    def rank(c: dict[str, Any]) -> tuple[int, int, int]:
        prio = next((i for i, p in enumerate(SOURCE_PRIORITY) if c["source"].startswith(p)), len(SOURCE_PRIORITY))
        return (0 if raw == c["display"] else 1, 0 if c["source"] in preferred else 1, prio)

    return min(cands, key=rank)


def _ref(raw: str, c: dict[str, Any]) -> NumberRef:
    return NumberRef(value=c["value"], unit=c["unit"], display=raw, source=c["source"])


def _bind_bullets(col: Column, catalog: list[dict[str, Any]], preferred: set[str], refs: list[NumberRef]) -> Column:
    """Attach catalog NumberRefs to bullets whose own text shows an unbound catalog number."""
    bullets = []
    for b in col.bullets:
        extra = []
        for raw, v in _tokens(b.text):
            if not _is_bound(raw, v, [*refs, *extra]) and (c := _lookup(raw, v, catalog, preferred)):
                extra.append(_ref(raw, c))
        refs.extend(extra)
        bullets.append(b.model_copy(update={"numbers": [*b.numbers, *extra]}) if extra else b)
    return col.model_copy(update={"bullets": bullets})


def _host(s: SlideSpec) -> tuple[str, int] | None:
    """(side, index) of the first drawn bullet on the slide - where binding-only NumberRefs are attached."""
    for side in ("left", "right"):
        col: Column = getattr(s, side)
        if col.kind in DRAWN_BULLET_KINDS and col.bullets:
            return side, 0
    return None


def attach_refs(s: SlideSpec, refs: list[NumberRef], claim_ids: list[str] | None = None) -> SlideSpec:
    """Attach NumberRefs (for numbers shown outside bullets) to the slide's first drawn bullet.

    Without any drawn bullet, one binding bullet is added to the left column.
    """
    if not refs and not claim_ids:
        return s
    host = _host(s)
    if host is None:
        side, col = "left", s.left
        b = Bullet(text=" · ".join(r.display for r in refs), claim_ids=list(claim_ids or []), numbers=list(refs))
        return s.model_copy(update={side: col.model_copy(update={"bullets": [*col.bullets, b]})})
    side, i = host
    col = getattr(s, side)
    hb = col.bullets[i]
    merged = hb.model_copy(update={"numbers": [*hb.numbers, *refs], "claim_ids": list(dict.fromkeys([*hb.claim_ids, *(claim_ids or [])]))})
    return s.model_copy(update={side: col.model_copy(update={"bullets": [*col.bullets[:i], merged, *col.bullets[i + 1:]]})})


def autobind(s: SlideSpec, catalog: list[dict[str, Any]]) -> SlideSpec:
    """Bind numbers the writer showed but forgot to reference, when they match a client / computed / cited value.

    Bullet numbers bind on their own bullet; numbers elsewhere (title, tables, cards, callouts, footnote)
    bind on the slide's first drawn bullet. Numbers matching no eligible catalog entry stay unbound.
    """
    preferred = {*s.evidence_ids, *(n.source for b in _bullets(s) for n in b.numbers)}
    refs = [n for b in _bullets(s) for n in b.numbers]
    s = s.model_copy(update={"left": _bind_bullets(s.left, catalog, preferred, refs),
                             "right": _bind_bullets(s.right, catalog, preferred, refs)})
    loose: list[NumberRef] = []
    for text in slide_strings(s):
        for raw, v in _tokens(text):
            if not _is_bound(raw, v, [*refs, *loose]) and (c := _lookup(raw, v, catalog, preferred)):
                loose.append(_ref(raw, c))
    return attach_refs(s, loose)


def consolidate(s: SlideSpec, warnings: list[str]) -> SlideSpec:
    """Keep only drawable bullets: binding bullets in table/chart/cards columns and bullets beyond the cap are
    removed, and their NumberRefs / claim ids move to the slide's first drawn bullet (nothing is lost)."""
    moved_refs: list[NumberRef] = []
    moved_claims: list[str] = []
    cols = {}
    for side in ("left", "right"):
        col: Column = getattr(s, side)
        keep = col.bullets[:MAX_BULLETS] if col.kind in DRAWN_BULLET_KINDS else []
        dropped = col.bullets[len(keep):]
        if col.kind in DRAWN_BULLET_KINDS and dropped:
            warnings.append(f"{slide_id(s.order)}: {side} column truncated to {MAX_BULLETS} bullets")
        moved_refs += [n for b in dropped for n in b.numbers]
        moved_claims += [c for b in dropped for c in b.claim_ids]
        cols[side] = col.model_copy(update={"bullets": keep})
    return attach_refs(s.model_copy(update=cols), moved_refs, moved_claims)


def ensure_assumption_callout(s: SlideSpec, assumed: set[str]) -> SlideSpec:
    """Add an 'assumption' callout when the slide relies on assumption claims or ASSUMPTION numbers and has none."""
    uses = [c for c in s.claim_ids if c in assumed] + [n.source for b in _bullets(s) for n in b.numbers if n.source.startswith("ASSUMPTION:")]
    if not uses or any(c.kind == "assumption" for c in s.callouts):
        return s
    note = Callout(kind="assumption", text="Some figures are modelled estimates or our recommendations resting on stated assumptions "
                   "(see Assumptions & data gaps).")
    return s.model_copy(update={"callouts": [*s.callouts, note]})


# --------------------------------------------------------------------------- validation


def _column_errors(col: Column, where: str, cat: Catalog) -> list[str]:
    errors: list[str] = []
    if not (col.bullets or col.cards or col.table is not None or col.chart is not None):
        errors.append(f"{where}: column is empty; every slide needs content in both columns")
    if col.kind in DRAWN_BULLET_KINDS and len(col.bullets) > MAX_BULLETS:
        errors.append(f"{where}: {len(col.bullets)} bullets (max {MAX_BULLETS})")
    errors += [f"{where}: bullet over {MAX_BULLET_CHARS} chars: '{b.text[:60]}...'" for b in col.bullets if len(b.text) > MAX_BULLET_CHARS]
    if len(col.cards) > MAX_CARDS:
        errors.append(f"{where}: {len(col.cards)} cards (max {MAX_CARDS})")
    if col.table and len(col.table.rows) > MAX_TABLE_ROWS:
        errors.append(f"{where}: table has {len(col.table.rows)} rows (max {MAX_TABLE_ROWS})")
    if col.kind == "chart":
        errors += [f"{where}: kind is chart but chart is null"] if col.chart is None else _chart_errors(col, where, cat)
    if col.kind == "table" and col.table is None:
        errors.append(f"{where}: kind is table but table is null")
    for b in col.bullets:
        for n in b.numbers:
            if n.source not in cat:
                errors.append(f"{where}: NumberRef source {n.source} is not in the number catalog")
            elif _catalog_entry(n, cat) is None:
                errors.append(f"{where}: NumberRef {n.source} value {n.value:g} does not match the catalog value")
    return errors


def chart_source_ok(source: str, cat: Catalog) -> bool:
    """Same rule as QA check D1 (``d01_ids._chart_source_resolves``), so a bad chart source is repaired here, in the
    writer's own re-ask, instead of surfacing later as a blocking QA failure: one catalog source exactly, or a
    non-empty prefix of CALC paths ("CALC:waterfall" covers "CALC:waterfall.LV-01", ...)."""
    src = source.strip()
    if src in cat:
        return True
    return src.startswith("CALC:") and len(src) > len("CALC:") and any(s.startswith(src) for s in cat)


def _chart_errors(col: Column, where: str, cat: Catalog) -> list[str]:
    c = col.chart
    errors = []
    if not chart_source_ok(c.data_source, cat):
        errors.append(f"{where}: chart data_source '{c.data_source}' is not a catalog source or the common prefix of "
                      "several CALC paths (e.g. 'CALC:business_case.waterfall'); a bare 'CALC' or 'CALC:' is not enough")
    values = [e["value"] for e in _flat(cat)]
    for s in c.series:
        if len(s.values) != len(c.categories):
            errors.append(f"{where}: series '{s.name}' has {len(s.values)} values for {len(c.categories)} categories")
        bad = [v for v in s.values if not any(values_match(v, x) for x in values)]
        if bad:
            errors.append(f"{where}: chart values {bad[:4]} are not catalog values (copy `value` exactly, unscaled)")
    return errors


def _slide_errors(s: SlideSpec, w: WriterContext) -> list[str]:
    where = f"slide {s.order}"
    errors = _column_errors(s.left, f"{where} left", w.cat) + _column_errors(s.right, f"{where} right", w.cat)
    if len(s.action_title) > MAX_TITLE_CHARS:
        errors.append(f"{where}: action title is {len(s.action_title)} chars (max {MAX_TITLE_CHARS})")
    text = " ".join(slide_strings(s))
    shown = [n for b in _bullets(s) for n in b.numbers if n.display not in text]
    errors += [f"{where}: NumberRef display '{n.display}' ({n.source}) does not appear verbatim on the slide" for n in shown]
    unbound = unbound_numbers(autobind(s, w.catalog), w.client_values)
    if unbound:
        errors.append(f"{where}: numbers not in the number catalog: {unbound[:8]} - use only catalog numbers (display "
                      "verbatim, bound by a NumberRef) or say it without the number")
    certainty = sorted({m.group(0) for t in slide_strings(s) for m in CERTAINTY.finditer(t.lower())})
    if certainty:
        errors.append(f"{where}: certainty language {certainty} - use ranges and conditional wording")
    for field, ids, kinds in (("claim_ids", [*s.claim_ids, *(c for b in _bullets(s) for c in b.claim_ids)], {"claim"}),
                              ("evidence_ids", s.evidence_ids, {"evidence"}),
                              ("requirement_ids", s.requirement_ids, REQUIREMENT_KINDS)):
        bad = sorted(set(ids) - set(w.of_kind(ids, kinds)))
        if bad:
            errors.append(f"{where}: {field} {bad[:8]} are unknown or not {'/'.join(sorted(kinds))} ids")
    return errors


def validate_batch(batch: SlideBatch, ghosts: list[GhostSlide], w: WriterContext) -> list[str]:
    """Slides for every ghost order; budgets; catalog-only numbers, all bound; no certainty language; valid ids."""
    want = {g.order for g in ghosts}
    got = [s.order for s in batch.slides]
    errors = [f"missing slide for order {o}" for o in sorted(want - set(got))]
    errors += [f"unexpected slide order {o} (write only orders {sorted(want)})" for o in sorted(set(got) - want)]
    for s in batch.slides:
        errors += _slide_errors(s, w)
    return errors


# --------------------------------------------------------------------------- generation


def _feedback_for(ghosts: list[GhostSlide], feedback: list[Objection]) -> list[Objection]:
    ids = {slide_id(g.order) for g in ghosts}
    return [o for o in feedback if o.target_id in ids or not o.target_id.startswith("SL-")]


def _keep_claim_ids(col: Column, w: WriterContext) -> Column:
    """Bullets keep only ids that are claims (QA check D1 rejects other kinds in claim_ids)."""
    bullets = [b.model_copy(update={"claim_ids": w.of_kind(b.claim_ids, {"claim"})}) for b in col.bullets]
    return col.model_copy(update={"bullets": bullets})


def finalise(s: SlideSpec, g: GhostSlide, w: WriterContext, warnings: list[str]) -> SlideSpec:
    """Deterministic post-processing of one written slide.

    Canonical id/order/archetype/section, catalog-only NumberRefs, auto-binding, drawable bullets only,
    known ids only, an assumption callout where assumptions are used. Remaining unbound numbers -> warning.
    """
    sid = slide_id(g.order)
    s = s.model_copy(update={"order": g.order, "left": _clean_column(s.left, w.cat, sid, warnings),
                             "right": _clean_column(s.right, w.cat, sid, warnings)})
    s = consolidate(autobind(s, w.catalog), warnings)
    s = s.model_copy(update={side: _keep_claim_ids(getattr(s, side), w) for side in ("left", "right")})
    claims = sorted(set(w.of_kind([*s.claim_ids, *(c for b in _bullets(s) for c in b.claim_ids)], {"claim"})))
    s = s.model_copy(update={
        "id": sid, "archetype": g.archetype, "section": g.section, "action_title": s.action_title or g.action_title, "claim_ids": claims,
        "evidence_ids": w.of_kind(s.evidence_ids, {"evidence"}), "requirement_ids": w.of_kind(s.requirement_ids, REQUIREMENT_KINDS),
    })
    s = ensure_assumption_callout(s, w.assumed_claims)
    unbound = unbound_numbers(s, w.client_values)
    if unbound:
        warnings.append(f"{sid}: unbound numbers remain: {unbound[:8]}")
    return s


def _call_writer(ctx: RunContext, variables: dict[str, Any], ghosts: list[GhostSlide], w: WriterContext,
                 feedback: list[Objection], previous: list[SlideSpec]) -> dict[int, SlideSpec]:
    """One validated slide-writer call (with its repair round) for a batch; returns slides by order."""
    batch_vars = {**variables, "batch": [g.model_dump(mode="json") for g in ghosts], "orders": [g.order for g in ghosts],
                  "has_feedback": bool(feedback), "feedback": objections_brief(feedback),
                  "previous_slides": "\n\n".join(slide_text(p) for p in previous)}
    out, _ = structured_checked(ctx, "strategy", "slides", "10_slides", SlideBatch, stage=STAGE, variables=batch_vars,
                                validate=lambda b: validate_batch(b, ghosts, w),
                                max_tokens=MAX_TOKENS, call_name=f"10_slides:{ghosts[0].order}-{ghosts[-1].order}")
    return {s.order: s for s in out.slides}


def _write_batch(ctx: RunContext, variables: dict[str, Any], ghosts: list[GhostSlide], w: WriterContext,
                 feedback: list[Objection], previous: list[SlideSpec], parent_span: str | None) -> tuple[list[SlideSpec], list[str]]:
    ctx.tracer.bind_parent(parent_span)
    by_order = _call_writer(ctx, variables, ghosts, w, feedback, previous)
    lost = [g for g in ghosts if g.order not in by_order]
    if lost:  # the writer dropped slides even after repair: ask once more for just those
        ctx.warn("strategy", STAGE, f"slide writer omitted orders {[g.order for g in lost]}; requesting them separately")
        lost_ids = {slide_id(g.order) for g in lost}
        extra = _call_writer(ctx, variables, lost, w, feedback, [p for p in previous if p.id in lost_ids])
        by_order |= {g.order: extra[g.order] for g in lost if g.order in extra}
    missing = [g.order for g in ghosts if g.order not in by_order]
    if missing:
        raise ValueError(f"slide writer did not return slides for orders {missing} after repair")
    warnings: list[str] = []
    return [finalise(by_order[g.order], g, w, warnings) for g in ghosts], warnings


def _layout_rules(bundle: ArtifactBundle) -> str:
    d = bundle.extraction.deliverable
    rules = [f"format: {d.format}", f"aspect: {d.aspect or '16:9 (assumed)'}", *d.layout_rules, *d.other]
    return "\n".join(f"- {r}" for r in rules)


def build_slides(ctx: RunContext, bundle: ArtifactBundle, ghost: GhostDeck, feedback: list[Objection] | None = None,
                 only_slide_ids: list[str] | None = None, previous: DeckSpec | None = None) -> DeckSpec:
    """Write SlideSpecs for the ghost deck (role 'slides'), 3-4 slides per concurrent call.

    The previous deck is ``previous`` if given (a revision run's parent slides, see ``parent_slides``), else
    ``bundle.deck``. With feedback, each slide is revised from its previous version (same id); with
    ``only_slide_ids`` only those slides are regenerated and the others are kept from the previous deck.
    Writes artifacts '10_deck_spec' and '10_slide_warnings'.
    """
    prev_deck = previous if previous is not None else bundle.deck
    if only_slide_ids is not None and prev_deck is None:
        raise ValueError("only_slide_ids requires an existing bundle.deck")
    w = WriterContext.from_bundle(bundle)
    catalog = w.catalog
    # a revision deck shows its 'What changed' slide after the executive summary, so stored orders are display positions
    # (SL-03 at #4); the writer is asked for ghost orders, so previous slides go back to their ghost order (a no-op otherwise)
    ghost_order = {slide_id(g.order): g.order for g in ghost.slides}
    previous_by_id = {s.id: s.model_copy(update={"order": ghost_order[s.id]}) if s.id in ghost_order and s.order != ghost_order[s.id] else s
                      for s in prev_deck.slides} if prev_deck else {}
    targets = [g for g in ghost.slides if only_slide_ids is None or slide_id(g.order) in only_slide_ids]
    groups = batches(targets)
    ctx.say("strategy", STAGE, f"Writing {len(targets)} slides in {len(groups)} batches ({len(catalog)} catalog numbers)")
    variables = {**bundle_briefs(bundle), "ghost": ghost_brief(ghost), "catalog": catalog_brief(catalog), "layout_rules": _layout_rules(bundle)}
    if bundle.extraction.client_changes:  # revision runs: this prompt has no extraction brief, so the change rides with the storyline
        variables["storyline"] += "\n\n" + client_changes_section(bundle.extraction)
    fb = feedback or []
    parent = ctx.tracer.current_span_id()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_write_batch, ctx, variables, grp, w, _feedback_for(grp, fb),
                               [previous_by_id[slide_id(g.order)] for g in grp if slide_id(g.order) in previous_by_id and (fb or only_slide_ids)],
                               parent) for grp in groups]
        results = [f.result() for f in futures]
    new = {s.id: s for slides, _ in results for s in slides}
    warnings = [msg for _, ws in results for msg in ws]
    for msg in warnings:
        ctx.warn("strategy", STAGE, msg)
    missing = [slide_id(g.order) for g in ghost.slides if slide_id(g.order) not in new and slide_id(g.order) not in previous_by_id]
    if missing:
        raise ValueError(f"slides {missing} are in the ghost deck but were neither regenerated nor present in bundle.deck")
    slides = [new.get(slide_id(g.order)) or previous_by_id[slide_id(g.order)] for g in ghost.slides]
    deck = _deck(bundle, slides)
    ctx.store.write_artifact("10_deck_spec", deck)
    ctx.store.write_artifact("10_slide_warnings", {"warnings": warnings})
    ctx.say("strategy", STAGE, f"Deck spec: {len(deck.slides)} slides ({len(new)} written), {len(warnings)} warning(s)")
    return deck


PARENT_MATCH = 80  # min. title similarity (rapidfuzz token_set_ratio) for a ghost slide to inherit a parent run's slide
_FIRST_NUMBER = re.compile(r"\d")


def _claim_subject(c: Claim) -> tuple[str, str] | None:
    """What a claim is about, without its figures: the kind plus the text before the first number.

    Claims are generated from templates whose figures change with the revision ('<KPI> target (+9 pts ...) is unrealistic'
    vs '(+4 pts ...) is stretch'), while the leading subject (KPI, lever or headline name) does not.
    """
    m = _FIRST_NUMBER.search(c.text)
    subject = re.sub(r"\W+$", "", (c.text[:m.start()] if m else c.text).lower())  # drop '(', '$', '+' before the figure
    return (c.kind, subject) if sum(ch.isalpha() for ch in subject) >= 3 else None


def claim_id_map(old: list[Claim], new: list[Claim]) -> dict[str, str]:
    """Parent claim id -> this run's id for the same claim. Claim ids are positional (CL-001.. in generation order), so one
    extra lever or evidence item shifts every later id: the parent's CL-031 may be an unrelated claim here.

    Same kind and text first; then same kind and subject (text before the first number) when that subject is unique on
    both sides. Anything else is left unmapped (a seeded slide drops it and the writer re-cites from the claims brief).
    """
    out: dict[str, str] = {}
    by_text: dict[tuple[str, str], list[str]] = {}
    for c in new:
        by_text.setdefault((c.kind, c.text), []).append(c.id)
    for c in old:
        if by_text.get((c.kind, c.text)):
            out[c.id] = by_text[(c.kind, c.text)].pop(0)
    taken = set(out.values())
    left_old = [c for c in old if c.id not in out]
    left_new = [c for c in new if c.id not in taken]

    def unique(claims: list[Claim]) -> dict[tuple[str, str], str]:
        seen: dict[tuple[str, str], list[str]] = {}
        for c in claims:
            if (key := _claim_subject(c)) is not None:
                seen.setdefault(key, []).append(c.id)
        return {k: ids[0] for k, ids in seen.items() if len(ids) == 1}

    new_by_subject = unique(left_new)
    out |= {old_id: new_by_subject[k] for k, old_id in unique(left_old).items() if k in new_by_subject}
    return out


def _remap_claims(s: SlideSpec, mapping: dict[str, str]) -> SlideSpec:
    """The slide with every claim id (slide-level and per bullet) translated to this run's ids; unmapped ids dropped."""
    def ids(old: list[str]) -> list[str]:
        return list(dict.fromkeys(mapping[i] for i in old if i in mapping))

    def col(c: Column) -> Column:
        return c.model_copy(update={"bullets": [b.model_copy(update={"claim_ids": ids(b.claim_ids)}) for b in c.bullets]})

    return s.model_copy(update={"claim_ids": ids(s.claim_ids), "left": col(s.left), "right": col(s.right)})


def parent_slides(parent_deck: DeckSpec | None, parent_ghost: GhostDeck | None, ghost: GhostDeck,
                  parent_claims: list[Claim] | None = None, claims: list[Claim] | None = None) -> DeckSpec | None:
    """A revision run's starting deck: the parent run's slides, re-keyed to this run's ghost deck.

    Each ghost slide inherits the parent slide whose ghost action title matches best (same or nearly the same title;
    ties go to the same position), under its own id, so a slide inserted or dropped by the change request does not
    shift every later slide onto the wrong predecessor. A ghost slide whose title the change rewrote (the slides most
    affected by it) falls back to the unused parent slide in the same section (same position preferred), so it is
    revised rather than rewritten from scratch. Code-built slides (the parent's own 'What changed' and 'Open issues'
    slides) are never inherited: they have no ghost slide and are rebuilt by code. With ``claims`` given, claim ids are
    translated from the parent's register (``parent_claims``) to this run's (``claim_id_map``); untranslatable ids are
    dropped so a stale positional id never cites an unrelated claim.
    """
    if parent_deck is None or parent_ghost is None:
        return None
    from rfp_engine.agent_3_qa.stage_12_checks.index import LEDGER_SECTION, WHAT_CHANGED_SECTION

    written = {s.id: s for s in parent_deck.slides if s.section not in (WHAT_CHANGED_SECTION, LEDGER_SECTION)}
    candidates = [g for g in parent_ghost.slides if slide_id(g.order) in written]
    used: set[int] = set()
    match: dict[int, GhostSlide] = {}
    for g in ghost.slides:  # pass 1: by ghost action title
        scored = [(fuzz.token_set_ratio(g.action_title, p.action_title), p.order == g.order, p) for p in candidates if p.order not in used]
        score, _, best = max(scored, key=lambda t: (t[0], t[1]), default=(0, False, None))
        if best is not None and score >= PARENT_MATCH:
            used.add(best.order)
            match[g.order] = best
    for g in ghost.slides:  # pass 2: a rewritten title keeps its section
        if g.order in match:
            continue
        same = [p for p in candidates if p.order not in used and p.section.strip().lower() == g.section.strip().lower()]
        if same:
            best = max(same, key=lambda p: (p.order == g.order, fuzz.token_set_ratio(g.action_title, p.action_title)))
            used.add(best.order)
            match[g.order] = best
    mapping = claim_id_map(parent_claims or [], claims) if claims is not None else None
    out: list[SlideSpec] = []
    for g in ghost.slides:
        if g.order not in match:
            continue
        s = written[slide_id(match[g.order].order)].model_copy(update={"id": slide_id(g.order), "order": g.order})
        out.append(s if mapping is None else _remap_claims(s, mapping))
    return parent_deck.model_copy(update={"slides": out})


def _deck(bundle: ArtifactBundle, slides: list[SlideSpec]) -> DeckSpec:
    client = bundle.extraction.client.name
    title = bundle.storyline.governing_thought if bundle.storyline else f"Proposal for {client}"
    return DeckSpec(title=title, subtitle=f"Proposal for {client}", client_name=client, slides=slides)
