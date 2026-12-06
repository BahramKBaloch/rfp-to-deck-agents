"""Revision support: what changed in the client's requirements, and what changed in the proposal.

All deterministic code. Items are matched by kind + normalised name/text (ids are re-assigned per run,
so they are not stable across runs); field-level differences are reported for matched items. The code-built
'What changed' slide must pass the same QA checks (D1-D12) as any LLM-written slide, and goes right after the
executive summary (``place_what_changed``).
"""

from __future__ import annotations

import re
from typing import Any, get_args

from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_01_intake.schema import ConstraintKind, RFPExtraction
from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, Callout, Column, DeckSpec, SlideSpec
from rfp_engine.agent_3_qa.stage_12_checks.index import WHAT_CHANGED_SECTION, WHAT_CHANGED_TITLE, number_matches
from rfp_engine.core.format import find_numbers, money
from rfp_engine.core.format import value as fmt_value
from rfp_engine.core.schemas.common import NumberRef

MATCH = 80


def _match(a_items: list[Any], b_items: list[Any], key) -> tuple[list[tuple[Any, Any]], list[Any], list[Any]]:
    pairs, used = [], set()
    for a in a_items:
        best, best_s = None, 0
        for j, b in enumerate(b_items):
            if j in used:
                continue
            s = fuzz.token_set_ratio(key(a), key(b))
            if s > best_s:
                best, best_s = j, s
        if best is not None and best_s >= MATCH:
            used.add(best)
            pairs.append((a, b_items[best]))
    removed = [a for a in a_items if all(a is not p[0] for p in pairs)]
    added = [b for j, b in enumerate(b_items) if j not in used]
    return pairs, removed, added


def _fields_changed(a: Any, b: Any, fields: list[str]) -> dict[str, list[Any]]:
    out = {}
    for f in fields:
        va, vb = getattr(a, f), getattr(b, f)
        if va != vb:
            out[f] = [va, vb]
    return out


def extraction_diff(old: RFPExtraction, new: RFPExtraction) -> dict[str, Any]:
    """Added / removed / modified KPIs, constraints, scope areas, requirements and deliverable."""
    added: list[dict] = []
    removed: list[dict] = []
    modified: list[dict] = []
    specs = [
        ("kpi", old.kpis, new.kpis, lambda k: k.name, ["baseline", "target", "horizon_months", "unit", "currency", "direction"]),
        ("constraint", old.constraints, new.constraints, lambda c: f"{c.kind} {c.solution or c.metric or c.rule or c.text}",
         ["amount", "currency", "period_months", "months", "threshold", "text"]),
        ("scope_area", old.scope_areas, new.scope_areas, lambda s: s.name, ["items"]),
        ("requirement", old.requirements, new.requirements, lambda r: r.text, ["must_have", "category"]),
    ]
    for kind, a, b, key, fields in specs:
        pairs, rem, add = _match(a, b, key)
        for x in rem:
            removed.append({"kind": kind, "old_id": x.id, "name": key(x)})
        for x in add:
            added.append({"kind": kind, "new_id": x.id, "name": key(x)})
        for x, y in pairs:
            ch = _fields_changed(x, y, fields)
            if kind == "constraint" and set(ch) == {"text"} and fuzz.ratio(x.text, y.text) > 90:
                continue
            if ch:
                modified.append({"kind": kind, "old_id": x.id, "new_id": y.id, "name": key(y), "changes": ch})
    dch = _fields_changed(old.deliverable, new.deliverable, ["slide_min", "slide_max", "aspect", "layout_rules", "required_sections"])
    if dch:
        modified.append({"kind": "deliverable", "old_id": "", "new_id": "", "name": "deliverable", "changes": dch})
    return {"added": added, "removed": removed, "modified": modified, "impacted_stages": [], "reused_stages": [], "slide_changes": []}


# --------------------------------------------------------------------------- the 'What changed' slide

MAX_BULLET_CHARS, MAX_BULLETS = 180, 6  # QA check D10 budgets
_KIND_LABEL = {"kpi": "KPI", "constraint": "constraint", "scope_area": "scope area", "requirement": "requirement", "deliverable": "deliverable"}
_FIELD_LABEL = {"horizon_months": "horizon (months)", "period_months": "period (months)", "months": "months", "must_have": "must-have",
                "slide_min": "minimum slides", "slide_max": "maximum slides", "required_sections": "required sections",
                "layout_rules": "layout rules", "text": "wording", "items": "items"}
_NUMERIC_FIELDS = {"amount", "baseline", "target", "threshold"}  # shown with units and bound for QA check D3
_LINKABLE = {"requirement", "kpi", "constraint"}  # kinds a slide's requirement_ids may name (QA check D1)


def _clip(text: str, n: int) -> str:
    """Cut at a word boundary so a clipped name never ends in half a number."""
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _client_stated(display: str, rfp_text: str) -> bool:
    """True if every number in ``display`` is a number the client wrote (RFP or change request).

    QA check D3 binds client-stated numbers, so an old value found there needs no NumberRef. A value the parent run
    derived but the client never wrote is not, and must be cited as an assumption instead.
    """
    shown = find_numbers(display)
    stated = [v for _, v in find_numbers(rfp_text)]
    return bool(shown) and all(any(number_matches(v, raw, c) for c in stated) for raw, v in shown)


def _unit_of(item: dict, field: str, ex: RFPExtraction) -> tuple[str, str]:
    """(unit, currency) for a numeric field of a changed item, read from the revised extraction."""
    cur = ex.client.currency or "USD"
    if item["kind"] == "kpi":
        k = next((k for k in ex.kpis if k.id == item.get("new_id")), None)
        return (k.unit, k.currency or cur) if k else ("other", cur)
    if item["kind"] == "constraint":
        c = next((c for c in ex.constraints if c.id == item.get("new_id")), None)
        return ("currency" if field == "amount" else "other"), (c.currency if c and c.currency else cur)
    return "other", cur


def _plain(v: Any) -> str | None:
    """Short display for a non-numeric field value; None when it cannot be shown safely (long text, lists, numbers)."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if v is None or v == "":
        return "none"
    if isinstance(v, int):
        return str(v)  # integers without a unit (months, slide counts) are not number tokens for D3
    if isinstance(v, str) and len(v) <= 24 and not find_numbers(v):
        return v
    return None


def _change_parts(item: dict, ex: RFPExtraction, rfp_text: str) -> list[tuple[str, list[NumberRef], bool]]:
    """(text, number refs, needs an assumption callout) per changed field, old -> new.

    The new value cites the revised item (it resolves for D1 and matches for D3). The old value needs no ref when the
    client wrote it; otherwise it is cited as ``ASSUMPTION:previous-<id>`` and the slide must carry an assumption callout.
    """
    out: list[tuple[str, list[NumberRef], bool]] = []
    src = item.get("new_id") or ""
    changes = item["changes"]
    if len(changes) > 1:  # the new wording is already the bullet's name; 'wording updated' next to real changes is noise
        changes = {f: v for f, v in changes.items() if f != "text"}
    for f, (a, b) in changes.items():
        label = _FIELD_LABEL.get(f, f.replace("_", " "))
        if f in _NUMERIC_FIELDS and isinstance(a, (int, float, type(None))) and isinstance(b, (int, float, type(None))) and (a, b) != (None, None):
            unit, cur = _unit_of(item, f, ex)
            refs: list[NumberRef] = []
            assumed = False
            da = db = "not stated"
            if b is not None:
                db = fmt_value(float(b), unit, cur)
                refs.append(NumberRef(value=float(b), unit=unit, display=db, source=src))
            if a is not None:
                da = fmt_value(float(a), unit, cur)
                if find_numbers(da) and not _client_stated(da, rfp_text):
                    refs.append(NumberRef(value=float(a), unit=unit, display=da, source=f"ASSUMPTION:previous-{src or item['kind']}"))
                    assumed = True
            out.append((f"{label} {da} → {db}", refs, assumed))
            continue
        pa, pb = _plain(a), _plain(b)
        out.append((f"{label} {pa} → {pb}" if pa is not None and pb is not None else f"{label} updated", [], False))
    return out


def _display_name(item: dict, ex: RFPExtraction) -> str:
    """Readable name: a constraint's own wording (its diff key is '<kind> <text>', which is for matching only)."""
    if item["kind"] == "constraint":
        c = next((c for c in ex.constraints if c.id == item.get("new_id")), None)
        if c is not None:
            return c.text
        head, _, rest = item["name"].partition(" ")
        return rest if rest and head in get_args(ConstraintKind) else item["name"]
    return item["name"]


def _change_bullet(tag: str, item: dict, ex: RFPExtraction, rfp_text: str) -> tuple[Bullet, bool]:
    """One left-column bullet, phrased as what the client asked for, within the D10 character budget."""
    kind = _KIND_LABEL.get(item["kind"], item["kind"].replace("_", " "))
    if "changes" not in item:
        head = f"Client {tag} {kind}: "
        return Bullet(text=head + _clip(_display_name(item, ex), MAX_BULLET_CHARS - len(head)), claim_ids=[], numbers=[]), False
    name = _display_name(item, ex)
    head = f"Client revised {kind}: " if item["kind"] == "deliverable" else f"Client revised {kind} '{_clip(name, 60)}': "
    text, refs, assumed, dropped = head, [], False, 0
    parts = _change_parts(item, ex, rfp_text)
    for i, (part, prefs, pas) in enumerate(parts):
        sep = "" if text == head else "; "
        reserve = 0 if i == len(parts) - 1 else len(" (+9 more)")
        if len(text) + len(sep) + len(part) + reserve > MAX_BULLET_CHARS:
            dropped = len(parts) - i
            break
        text, refs, assumed = text + sep + part, refs + prefs, assumed or pas
    if dropped:
        text += f" (+{dropped} more)"
    return Bullet(text=text, claim_ids=[], numbers=refs), assumed


def _impact_bullets(items: list[dict], bundle: Any) -> list[Bullet]:
    """Right column: how the proposal responds - re-run target-realism verdicts and the recomputed business case.

    Only figures this run computed (CALC refs, which D4 re-verifies) are shown; the parent's business case is not in
    this run's catalog, so its old totals could not be bound and are not shown.
    """
    ex: RFPExtraction = bundle.extraction
    out: list[Bullet] = []
    verdicts = {r.kpi_id: r.verdict for r in bundle.realism}
    for d in items:
        if d["kind"] == "kpi" and d.get("new_id") in verdicts and len(out) < 3:
            out.append(Bullet(text=f"Target realism of '{_clip(d['name'], 60)}' reassessed against the revised figure: "
                                   f"{verdicts[d['new_id']]}", claim_ids=[], numbers=[]))
    bc = bundle.business_case
    if bc is not None:
        cur = ex.client.currency or "USD"
        cost = NumberRef(value=bc.costs_total, unit="currency", display=money(bc.costs_total, cur), source="CALC:business_case.costs_total")
        cap = NumberRef(value=bc.budget_cap, unit="currency", display=money(bc.budget_cap, cur),
                        source="CALC:business_case.budget_cap") if bc.budget_cap else None
        out.append(Bullet(text=f"Recomputed investment: {cost.display}" + (f" against the {cap.display} cap" if cap else ""),
                          claim_ids=[], numbers=[cost, *([cap] if cap else [])]))
        rr = bc.annual_run_rate_total.base
        out.append(Bullet(text=f"Recomputed base-case annual run-rate benefit: {money(rr, cur)}", claim_ids=[],
                          numbers=[NumberRef(value=rr, unit="currency", display=money(rr, cur), source="CALC:business_case.annual_run_rate_total.base")]))
    out.append(Bullet(text="Business-case figures are recomputed by the value engine on the revised requirements", claim_ids=[], numbers=[]))
    return out[:MAX_BULLETS]


def what_changed_slide(diff: dict, bundle: Any, order: int) -> SlideSpec | None:
    """Code-built 'What changed' slide for revision runs (left: the client's changes, right: how the proposal responds).

    Built to pass QA checks D1-D12 on its own: new values cite the revised item, old values are bound to the client's
    own text (or flagged as assumptions), CALC figures are recomputed values, and text stays within D10 budgets.
    ``order``/``id`` are provisional; ``place_what_changed`` positions the slide in the deck.
    """
    ex: RFPExtraction = bundle.extraction
    items = [("revised", d) for d in diff.get("modified", [])] + [("added", d) for d in diff.get("added", [])] + \
            [("dropped", d) for d in diff.get("removed", [])]
    if not items:
        return None
    shown = items if len(items) <= MAX_BULLETS else items[:MAX_BULLETS - 1]
    left: list[Bullet] = []
    assumed = False
    for tag, d in shown:
        bullet, pas = _change_bullet(tag, d, ex, bundle.rfp_text)
        left.append(bullet)
        assumed = assumed or pas
    if len(shown) < len(items):
        left.append(Bullet(text=f"Plus {len(items) - len(shown)} further changes in the change request", claim_ids=[], numbers=[]))
    callouts = [Callout(kind="client_ask", text="Per the client's change request received after the first proposal; it supersedes conflicting RFP statements")]
    if assumed:
        callouts.append(Callout(kind="assumption", text="Previous values the RFP does not state are taken from our first proposal's reading of it"))
    known = bundle.ids()
    req_ids = list(dict.fromkeys(d["new_id"] for _, d in items if known.get(d.get("new_id") or "") in _LINKABLE))
    return SlideSpec(
        id=f"SL-{order:02d}", order=order, archetype="two_text", section=WHAT_CHANGED_SECTION, action_title=WHAT_CHANGED_TITLE,
        left=Column(kind="bullets", heading="Client change request", bullets=left, chart=None, table=None, cards=[]),
        right=Column(kind="bullets", heading="Impact on the proposal", bullets=_impact_bullets([d for _, d in items], bundle),
                     chart=None, table=None, cards=[]),
        callouts=callouts, footnote="Source: client change request and original RFP; figures recomputed by the value engine",
        evidence_ids=[], claim_ids=[], requirement_ids=req_ids,
        speaker_notes="Auto-generated from the requirement diff between this run and its parent run.",
    )


def _is_what_changed(s: SlideSpec) -> bool:
    return s.section == WHAT_CHANGED_SECTION and s.action_title == WHAT_CHANGED_TITLE


def _anchor(slides: list[SlideSpec]) -> int:
    """List index after which the slide goes: the executive summary, else the cover (first slide)."""
    for i, s in enumerate(slides):
        if s.archetype == "exec_summary":
            return i
    for i, s in enumerate(slides):
        if "executive summary" in f"{s.section} {s.action_title}".lower():
            return i
    return 0


def place_what_changed(deck: DeckSpec, slide: SlideSpec) -> DeckSpec:
    """A new deck with ``slide`` right after the executive summary (else after the cover); ``order`` renumbered 1..N.

    Existing slide ids are kept on purpose: an id is ``SL-<ghost order>`` and QA objections, ``only_slides`` rework and
    ``10_slide_warnings`` all address slides by that id, so renumbering ids would send a rework to the wrong ghost
    slide. The renderer sorts by ``order``, which is what changes. The inserted slide takes the next free id
    (max existing + 1), so it never collides with a ghost id or the open-issues slide stage 16 appends. Idempotent:
    a 'What changed' slide already in the deck is replaced, not duplicated.
    """
    slides = [s for s in deck.slides if not _is_what_changed(s)]
    nums = [int(m.group(1)) for s in slides if (m := re.fullmatch(r"SL-(\d+)", s.id))]
    sid = f"SL-{(max(nums) if nums else len(slides)) + 1:02d}"
    at = _anchor(slides) + 1 if slides else 0
    slides.insert(at, slide.model_copy(update={"id": sid}))
    return deck.model_copy(update={"slides": [s.model_copy(update={"order": i}) for i, s in enumerate(slides, start=1)]})


def slide_changes(old: DeckSpec | None, new: DeckSpec | None) -> list[dict]:
    """Per-slide change list between parent and revision decks (matched by action-title similarity)."""
    if not old or not new:
        return []
    pairs, removed, added = _match(old.slides, new.slides, lambda s: s.action_title)
    out = []
    for a, b in pairs:
        same = a.model_dump(exclude={"id", "order"}) == b.model_dump(exclude={"id", "order"})
        out.append({"slide": b.id, "status": "unchanged" if same else "changed", "old_title": a.action_title, "new_title": b.action_title})
    out += [{"slide": s.id, "status": "added", "old_title": "", "new_title": s.action_title} for s in added]
    out += [{"slide": s.id, "status": "removed", "old_title": s.action_title, "new_title": ""} for s in removed]
    return sorted(out, key=lambda d: d["slide"])
