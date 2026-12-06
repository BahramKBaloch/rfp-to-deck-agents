"""Executable constraint rules for check D5, plus text helpers shared by the other stage 12 checks.

Every typed ``Constraint`` extracted from the RFP becomes one ``CheckResult`` with id ``D5:<C-id>``.
Nothing here is domain-specific: excluded solutions, guarded metrics and caps all come from the
constraint parameters themselves.

Shared helpers (also used by the other ``d*.py`` checks in this folder and by 16_finalize):
  * ``slide_text_items`` - every reader-visible text fragment of a slide, with its location
  * ``tokens`` / ``stem`` - light, generic tokenisation for phrase matching
  * ``double_counting_issues`` - the D6 double-counting rules (also run for accounting-rule constraints)
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_01_intake.schema import Constraint
from rfp_engine.agent_1_research.stage_05_value_model.engine import (
    DEFAULT_MARGIN_RATE,
    WORKING_CAPITAL,
    cap_compared_costs,
    cap_scope,
    cumulative_benefit_at,
)
from rfp_engine.agent_1_research.stage_05_value_model.schema import CostLine, ValueModelDraft
from rfp_engine.agent_2_strategy.stage_10_slides.schema import SlideSpec
from rfp_engine.core.context import ArtifactBundle
from rfp_engine.core.format import SYMBOLS, money

from .schema import CheckResult

LOW_HEADROOM = 0.10
MAX_DETAIL_ITEMS = 12

# --------------------------------------------------------------------------- text helpers


@dataclass(frozen=True)
class TextItem:
    """One reader-visible piece of slide text."""

    location: str  # e.g. "left.bullet[2]", "action_title", "right.table[1][3]"
    text: str
    heading: str  # heading of the column it sits in ("" outside columns)


def slide_text_items(slide: SlideSpec) -> list[TextItem]:
    """Action title, column headings, bullets, cards, table cells, chart title and callouts of a slide."""
    items = [TextItem("action_title", slide.action_title, "")]
    for side in ("left", "right"):
        col = getattr(slide, side)
        if col.heading:
            items.append(TextItem(f"{side}.heading", col.heading, col.heading))
        for i, b in enumerate(col.bullets):
            items.append(TextItem(f"{side}.bullet[{i}]", b.text, col.heading))
        for i, c in enumerate(col.cards):
            items.append(TextItem(f"{side}.card[{i}]", f"{c.title}. {c.body}. {c.tag}", col.heading))
        if col.table is not None:
            for j, h in enumerate(col.table.headers):
                items.append(TextItem(f"{side}.table.header[{j}]", h, col.heading))
            for i, row in enumerate(col.table.rows):
                for j, cell in enumerate(row):
                    items.append(TextItem(f"{side}.table[{i}][{j}]", cell, col.heading))
        if col.chart is not None and col.chart.title:
            items.append(TextItem(f"{side}.chart.title", col.chart.title, col.heading))
    for i, c in enumerate(slide.callouts):
        items.append(TextItem(f"callout[{i}]", c.text, ""))
    return items


def normalise(text: str) -> str:
    """Unicode-normalise, unify dashes/quotes, drop markdown markup, collapse whitespace, lowercase."""
    t = unicodedata.normalize("NFKC", text)
    t = re.sub(r"[‐-―−]", "-", t)
    t = re.sub(r"[‘’′]", "'", t)
    t = re.sub(r"[“”″]", '"', t)
    t = re.sub(r"[*_`#|>]", " ", t)
    return re.sub(r"\s+", " ", t).strip().lower()


def tokens(text: str) -> list[str]:
    """Lowercase word tokens; hyphens split words, dotted acronyms collapse ("E.R.P." -> "erp")."""
    t = normalise(text).replace("n't", " not")
    t = re.sub(r"\b((?:[a-z]\.){2,})", lambda m: m.group(1).replace(".", ""), t)
    return re.findall(r"[a-z0-9]+", t)


def stem(tok: str) -> str:
    """Very light stemmer so plurals / verb forms compare equal (closures~closure, outsourcing~outsource)."""
    t = tok
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    for suf, keep in (("ings", 5), ("ing", 5), ("ed", 5), ("es", 4), ("s", 4)):
        if t.endswith(suf) and len(t) - len(suf) >= keep and not t.endswith("ss"):
            t = t[: -len(suf)]
            break
    if len(t) > 4 and t.endswith("e"):
        t = t[:-1]
    return t


def _clip(items: list[str]) -> str:
    extra = len(items) - MAX_DETAIL_ITEMS
    return "; ".join(items[:MAX_DETAIL_ITEMS]) + (f"; (+{extra} more)" if extra > 0 else "")


def _snippet(toks: list[str], start: int, end: int) -> str:
    return " ".join(toks[max(0, start - 4) : end + 4])


# --------------------------------------------------------------------------- excluded solutions

STOPWORDS = {"a", "an", "the", "of", "or", "and", "no", "not", "any", "our", "their", "its", "to", "for", "with", "existing",
             "current", "is", "are", "be", "will", "we", "must", "should", "out", "scope", "in"}
REPLACEMENT_WORDS = {"replace", "replacement", "replacing", "replaced", "re", "platform", "replatform", "replatforming",
                     "migration", "migrate", "new", "rip", "swap", "buy", "buying", "purchase", "implementation", "implement"}
GENERIC_NOUNS = {"system", "platform", "solution", "software", "tool", "model", "programme", "program", "application", "suite"}
_ACRONYM_SKIP = {"of", "and", "the", "for"}

NEGATIONS = {"no", "not", "without", "never", "avoid", "avoids", "avoiding", "nor", "zero", "rather", "instead", "retain",
             "retaining", "keep", "keeping", "preserve", "preserving"}
POST_NEGATIONS = {"excluded", "exclude", "excludes", "scope", "unnecessary", "avoided", "ruled", "prohibited"}
SAFE_ADJ = {"existing", "current", "today", "present", "incumbent"}
SAFE_LINK = {"with", "on", "onto", "into", "use", "using", "leverage", "leveraging", "reuse", "reusing", "within", "alongside",
             "around", "over", "via", "atop", "keep", "keeping", "retain", "retaining", "extend", "extending", "integrate", "integrating"}

_VERB_BEFORE = [
    r"replace", r"replacing", r"replaced", r"re platform(?:ing)?", r"replatform(?:ing)?", r"rip(?:ping)? out",
    r"rip and replace", r"swap(?:ping)? out", r"decommission(?:ing)?",
    (r"(?:implement|implementing|deploy|deploying|install|installing|introduce|introducing|procure|procuring|buy|buying|"
     r"purchase|purchasing|adopt|adopting|build|building|select|selecting|roll out|rolling out) (?:a |an )?new"),
    r"(?:migrate|migrating|migration|move|moving|switch|switching|transition|transitioning) to (?:a |an )?new",
]
_VERB_AFTER = [r"replacement", r"re platform(?:ing)?", r"replatform(?:ing)?", r"rip out", r"swap out", r"rip and replace"]
_VERB_BEFORE_RE = re.compile(r"\b(?:" + "|".join(_VERB_BEFORE) + r")\b")
_VERB_AFTER_RE = re.compile(r"^(?:" + "|".join(_VERB_AFTER) + r")\b")


@dataclass(frozen=True)
class ExcludedTerm:
    """One alternative of an excluded solution, e.g. 'ERP' from 'ERP or POS replacement'."""

    stems: tuple[str, ...]  # content-word stems that must co-occur
    acronym: str  # initials of the full phrase (e.g. "wms"), "" if not useful
    replacement_mode: bool  # True: only flag when combined with a replacement verb


_SPLIT = r",|/|;|\bor\b|\band\b|\bnor\b|&"


def _parenthetical_items(text: str) -> tuple[list[str], list[str]]:
    """(acronyms, list items) from parentheses: '(WMS)' -> acronym; '(nursing, surgical)' -> two items."""
    acronyms: list[str] = []
    items: list[str] = []
    for m in re.finditer(r"\(([^)]*)\)", text):
        inner = m.group(1).strip()
        if re.fullmatch(r"[a-z0-9]{2,6}", inner):
            acronyms.append(inner)
            continue
        parts = [p.strip() for p in re.split(_SPLIT, inner) if p.strip()]
        if len(parts) >= 2 and all(len(p.split()) <= 3 for p in parts):
            items += parts
    return acronyms, items


def _alternatives(solution: str) -> list[str]:
    """'X of A or B (ABC)' -> ['X of A', 'X of B', 'abc']: split on or/and/commas, distribute a leading head,
    keep a parenthesised acronym as its own alternative. A parenthesised list names instances of the leading
    modifier: 'clinical headcount reduction (nursing, surgical)' adds 'nursing headcount reduction', ... and
    'EHR or ERP replacement (Epic, Lawson)' adds 'epic replacement', 'lawson replacement'."""
    text = normalise(solution)
    acronyms, listed = _parenthetical_items(text)
    text = re.sub(r"\([^)]*\)", " ", text)
    parts = [p.strip() for p in re.split(_SPLIT, text) if p.strip()]
    head = re.match(r"^((?:\S+\s+){0,2}?\S+)\s+(?:of|in|to)\s+\S", parts[0]) if parts else None
    if head:
        parts = parts[:1] + [p if re.search(r"\b(of|in|to)\b", p) else f"{head.group(1)} of {p}" for p in parts[1:]]
    tail = parts[-1].split()[1:] if parts else []
    if len(parts) > 1 and tail:  # "outsourcing or offshoring the desk" -> "outsourcing the desk"
        parts = [f"{p} {' '.join(tail)}" if len(p.split()) == 1 else p for p in parts[:-1]] + parts[-1:]
    instances = [f"{item} {' '.join(tail)}".strip() for item in listed]
    return parts + instances + acronyms


def excluded_terms(solution: str, context: str = "") -> list[ExcludedTerm]:
    """Split an excluded-solution phrase into matchable alternatives (generic, no hard-coded vocabulary).

    ``context`` (the constraint's full text) only decides the mode: if either mentions replacing /
    buying new / re-platforming, a term is flagged only when combined with such a verb; otherwise the
    excluded thing is an action in itself (e.g. "outsourcing") and any affirmative mention is flagged.
    """
    replacement_stems = {stem(w) for w in REPLACEMENT_WORDS}
    replacement_mode = any(stem(t) in replacement_stems for t in tokens(f"{solution} {context}"))
    out: list[ExcludedTerm] = []
    for part in _alternatives(solution):
        toks = [t for t in tokens(part) if t not in STOPWORDS and stem(t) not in replacement_stems]
        if not toks:
            continue
        content = [t for t in toks if t not in GENERIC_NOUNS] or toks
        acronym = "".join(t[0] for t in toks if t not in _ACRONYM_SKIP) if len(toks) >= 2 else ""
        out.append(ExcludedTerm(tuple(stem(t) for t in content), acronym if len(acronym) >= 3 else "", replacement_mode))
    return list(dict.fromkeys(out))


_NOUN_SUFFIXES = ("ur", "ure", "ion", "ation", "ment")


def _same_stem(a: str, b: str) -> bool:
    """Stems agree, or one extends the other by a suffix (reduc~reduction, manage~management, clos~closure)."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    if not long_.startswith(short):
        return False
    return len(short) >= 5 or (len(short) >= 4 and long_[len(short):] in _NOUN_SUFFIXES)


def _term_spans(toks: list[str], term: ExcludedTerm) -> list[tuple[int, int]]:
    """Token spans [start, end) where the term occurs (order-insensitive, small window, acronyms both ways)."""
    stems = [stem(t) for t in toks]
    spans: list[tuple[int, int]] = []
    width = len(term.stems) + 2
    for i, s in enumerate(stems):
        if any(_same_stem(s, x) for x in term.stems):
            window = stems[i : i + width]
            hits = [next((j for j, w in enumerate(window) if _same_stem(w, x)), None) for x in term.stems]
            if all(h is not None for h in hits):
                spans.append((i, i + max(h for h in hits if h is not None) + 1))
        if term.acronym and toks[i] == term.acronym:
            spans.append((i, i + 1))
    if len(term.stems) == 1 and 2 <= len(term.stems[0]) <= 5:
        spans.extend(_expanded_acronym_spans(toks, term.stems[0]))
    return sorted(set(spans))


def _expanded_acronym_spans(toks: list[str], acronym: str) -> list[tuple[int, int]]:
    """Spans whose word initials spell ``acronym``, with or without small words ('point of sale' -> 'pos')."""
    spans: list[tuple[int, int]] = []
    n = len(acronym)
    for i in range(len(toks)):
        if toks[i] in _ACRONYM_SKIP:
            continue
        for length in range(n, n + 3):
            window = toks[i : i + length]
            if len(window) < length or window[-1] in _ACRONYM_SKIP:
                continue
            every = "".join(t[0] for t in window)
            content = "".join(t[0] for t in window if t not in _ACRONYM_SKIP)
            if acronym in (every, content):
                spans.append((i, i + length))
                break
    return spans


_PRE_EXCLUSION_RE = re.compile(r"\b(out of scope|not in scope|outside (the )?scope|exclud(e|es|ed|ing)|excl)\b")


def _negated(toks: list[str], start: int, end: int) -> bool:
    """True when the mention is negated: 'no X', 'X is out of scope', or a leading 'Out of scope: X, Y'."""
    before_toks = toks[max(0, start - 5) : start]
    after = toks[end : end + 5]
    return (bool(set(before_toks) & NEGATIONS) or bool(set(after) & POST_NEGATIONS) or ("not" in after[:3])
            or bool(_PRE_EXCLUSION_RE.search(" ".join(before_toks))))


def _safe_occurrence(toks: list[str], start: int) -> bool:
    """'integrate with the existing X' / 'on top of current X' -> X is kept, not replaced."""
    before = toks[max(0, start - 4) : start]
    return bool(set(before[-3:]) & SAFE_ADJ) and bool(set(before) & SAFE_LINK)


def _replacement_hit(toks: list[str], span: tuple[int, int]) -> tuple[int, int] | None:
    """Return the combined span if a replacement verb governs the term occurrence."""
    start, end = span
    after = " ".join(toks[end : end + 3])
    if _VERB_AFTER_RE.match(after):
        return start, end + 2
    window_start = max(0, start - 7)
    before = " ".join(toks[window_start:start])
    for m in _VERB_BEFORE_RE.finditer(before):
        gap = len(before[m.end() :].split())
        if gap <= 4:
            verb_start = window_start + len(before[: m.start()].split())
            return verb_start, end
    return None


def excluded_solution_mentions(text: str, solution: str, context: str = "") -> list[str]:
    """Snippets of ``text`` that propose the excluded ``solution`` (negated / integration mentions ignored)."""
    toks = tokens(text)
    hits: list[str] = []
    for term in excluded_terms(solution, context):
        for span in _term_spans(toks, term):
            if _safe_occurrence(toks, span[0]):
                continue
            hit = _replacement_hit(toks, span) if term.replacement_mode else span
            if hit is None or _negated(toks, *hit):
                continue
            hits.append(_snippet(toks, *hit))
    return list(dict.fromkeys(hits))


_OUT_OF_SCOPE_HEADING = re.compile(r"\b(not do|won't do|will not|out of scope|not in scope|exclu|not doing|non-goals?)", re.IGNORECASE)


def _proposal_texts(bundle: ArtifactBundle) -> list[tuple[str, str]]:
    """(target_id, text) for every place a solution could be *proposed*; out-of-scope columns are skipped."""
    out: list[tuple[str, str]] = []
    if bundle.solution:
        for area in bundle.solution.areas:
            for ini in area.initiatives:
                out.append((ini.id, f"{ini.name}. {ini.description}"))
    if bundle.value_model:
        for lv in bundle.value_model.levers:
            out.append((lv.id, f"{lv.name}. {lv.mechanism}"))
    if bundle.deck:
        for slide in bundle.deck.slides:
            if _OUT_OF_SCOPE_HEADING.search(slide.section):
                continue
            for item in slide_text_items(slide):
                if item.heading and _OUT_OF_SCOPE_HEADING.search(item.heading):
                    continue
                out.append((slide.id, item.text))
    return out


# --------------------------------------------------------------------------- double counting (D6)


def _fuzzy_same(a: str, b: str, threshold: float = 90, scorer: Callable[[str, str], float] = fuzz.token_set_ratio) -> bool:
    return bool(a.strip()) and bool(b.strip()) and scorer(normalise(a), normalise(b)) >= threshold


def _close(a: float, b: float, rel: float = 0.01) -> bool:
    return abs(a - b) <= rel * max(abs(a), abs(b), 1e-9)


def _pool_issues(vm: ValueModelDraft) -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    pools = vm.pools
    for i, a in enumerate(pools):
        for b in pools[i + 1 :]:
            if a.kind != b.kind or not _close(a.baseline_annual, b.baseline_annual):
                continue
            same_source = a.source == b.source and not a.source.upper().startswith("ASSUMPTION")
            if same_source or _fuzzy_same(a.name, b.name):
                why = f"same source {a.source}" if same_source else "near-identical names"
                issues.append((b.id, (f"{a.id} and {b.id} look like the same money counted twice "
                                     f"(same kind, baseline {a.baseline_annual:,.0f}, {why})")))
    return issues


def _lever_issues(vm: ValueModelDraft) -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    pools = {p.id: p for p in vm.pools}
    seen: dict[str, int] = {}
    for lv in vm.levers:
        seen[lv.id] = seen.get(lv.id, 0) + 1
        if lv.pnl_effect == "non_financial":
            continue
        pool = pools.get(lv.pool_id)
        if pool is None:
            issues.append((lv.id, f"{lv.id} is not assigned to exactly one known pool (pool_id={lv.pool_id!r})"))
            continue
        if lv.pnl_effect == WORKING_CAPITAL and pool.kind != WORKING_CAPITAL:
            msg = f"{lv.id} is a one-off working-capital lever but sits in {pool.kind} pool {pool.id}"
            issues.append((lv.id, f"{msg}: working capital is being counted as recurring P&L benefit / ROI"))
        if pool.kind == WORKING_CAPITAL and lv.pnl_effect != WORKING_CAPITAL:
            issues.append((lv.id, f"{lv.id} claims {lv.pnl_effect} from working-capital pool {pool.id}: one-off cash relabelled as P&L"))
    issues += [(lid, f"lever id {lid} appears {n} times") for lid, n in seen.items() if n > 1]
    financial = [lv for lv in vm.levers if lv.pnl_effect != "non_financial"]
    for i, a in enumerate(financial):
        for b in financial[i + 1 :]:
            same = _fuzzy_same(a.name, b.name, 90, fuzz.token_sort_ratio) or _fuzzy_same(a.mechanism, b.mechanism, 92, fuzz.token_sort_ratio)
            if a.pool_id == b.pool_id and same:
                issues.append((b.id, f"{a.id} and {b.id} in pool {a.pool_id} are near-duplicates (same benefit claimed twice)"))
    return issues


def _waterfall_issues(bundle: ArtifactBundle) -> list[tuple[str, str]]:
    bc, vm = bundle.business_case, bundle.value_model
    if bc is None or vm is None:
        return []
    pools = {p.id: p for p in vm.pools}
    issues: list[tuple[str, str]] = []
    counts: dict[str, int] = {}
    gross_by_pool: dict[str, float] = {}
    for step in bc.waterfall:
        counts[step.lever_id] = counts.get(step.lever_id, 0) + 1
        pool = pools.get(step.pool_id)
        if pool is None:
            issues.append((step.lever_id, f"waterfall step {step.lever_id} uses unknown pool {step.pool_id}"))
            continue
        if pool.kind == WORKING_CAPITAL:
            issues.append((step.lever_id, f"waterfall step {step.lever_id} books working-capital pool {pool.id} as P&L benefit"))
        rate = (pool.margin_rate or DEFAULT_MARGIN_RATE) if pool.kind == "revenue_margin" else 1.0
        gross_by_pool[pool.id] = gross_by_pool.get(pool.id, 0.0) + step.annual_run_rate.high / rate
    issues += [(lid, f"waterfall counts lever {lid} {n} times") for lid, n in counts.items() if n > 1]
    for pid, gross in gross_by_pool.items():
        base = pools[pid].baseline_annual
        if gross > base * 1.0001 + 1e-6:
            issues.append((pid, f"pool {pid}: captured run-rate {gross:,.0f} (high case) exceeds pool baseline {base:,.0f}"))
    return issues


def double_counting_issues(bundle: ArtifactBundle) -> list[tuple[str, str]]:
    """All double-counting findings as (target_id, message): pools, levers, waterfall, working capital."""
    if bundle.value_model is None:
        return []
    return _pool_issues(bundle.value_model) + _lever_issues(bundle.value_model) + _waterfall_issues(bundle)


# --------------------------------------------------------------------------- per-kind constraint checks


def _result(c: Constraint, passed: bool, severity: str, detail: str, targets: list[str] | None = None) -> CheckResult:
    return CheckResult(check_id=f"D5:{c.id}", name=f"Constraint {c.kind}: {c.text[:80]}", passed=passed,
                       severity=severity, target_ids=[c.id, *(targets or [])], detail=detail)


def _iso(code: str) -> str:
    """ISO code for a currency code or symbol ("$" -> "USD", "gbp" -> "GBP", "US$" -> "USD")."""
    c = code.strip().upper().replace("US$", "$")
    return next((iso for iso, sym in SYMBOLS.items() if c == sym.upper()), c)


def _check_budget(c: Constraint, bundle: ArtifactBundle) -> CheckResult:
    if c.amount is None:
        return _result(c, True, "minor", "No numeric cap stated (ambiguous constraint) - LLM-judged; cost build must state its own assumption")
    vm, bc = bundle.value_model, bundle.business_case
    if vm is None:
        return _result(c, False, "blocker", "No value model / cost build to compare against the cap")
    bc_cur = _iso(bc.currency if bc else bundle.extraction.client.currency)
    if c.currency.strip() and bc_cur and _iso(c.currency) != bc_cur:
        return _result(c, False, "blocker", f"Cap is in {c.currency} but the business case is in {bc_cur}; amounts are not comparable")
    cur = bc_cur or c.currency or "USD"
    costs = cap_compared_costs(vm.costs, c)
    period = f" within {c.period_months} months" if c.period_months else ""
    cost_ids = [x.id for x in vm.costs]
    scope = cap_scope(c)
    if scope is not None and costs > c.amount * 1.000001:
        return _check_sub_cap(c, scope, vm.costs, cur)
    if costs > c.amount * 1.000001:
        return _result(c, False, "blocker", f"Costs{period} {money(costs, cur)} exceed the cap {money(c.amount, cur)} by "
                                            f"{money(costs - c.amount, cur)}", cost_ids)
    headroom = (c.amount - costs) / c.amount if c.amount else 0.0
    msg = f"Costs{period} {money(costs, cur)} within cap {money(c.amount, cur)} (headroom {headroom:.0%})"
    if headroom < LOW_HEADROOM:
        return _result(c, True, "minor", f"WARNING: thin headroom. {msg}")
    return _result(c, True, "blocker", msg)


def _check_sub_cap(c: Constraint, scope: str, costs: list[CostLine], cur: str) -> CheckResult:
    """A capex-/opex-only cap that total costs exceed: compare only cost lines tagged with that spend type."""
    tagged = [x for x in costs if re.search(rf"\b{scope}\b", normalise(f"{x.item} {x.basis}"))]
    if not tagged:
        return _result(c, True, "minor", f"{scope} sub-cap {money(c.amount or 0, cur)}: total costs exceed it but no cost line is "
                                         f"tagged '{scope}' in its item/basis, so the split cannot be code-checked - LLM-judged")
    spent = cap_compared_costs(tagged, c)
    ids = [x.id for x in tagged]
    if spent > (c.amount or 0) * 1.000001:
        return _result(c, False, "blocker", f"{scope} cost lines {ids} total {money(spent, cur)}, above the {scope} cap "
                                            f"{money(c.amount or 0, cur)}", ids)
    return _result(c, True, "blocker", f"{scope} cost lines {ids} total {money(spent, cur)}, within the {scope} cap {money(c.amount or 0, cur)}")


def _check_ttv(c: Constraint, bundle: ArtifactBundle) -> CheckResult:
    if c.months is None:
        return _result(c, True, "minor", "No numeric time-to-value window stated - LLM-judged")
    vm = bundle.value_model
    if vm is None:
        return _result(c, False, "major", "No value model to evaluate time to value")
    benefit = cumulative_benefit_at(vm, c.months)
    early_levers = [lv.id for lv in vm.levers if lv.pnl_effect != "non_financial" and max(1, lv.start_month) <= c.months]
    early_inits = [i.id for a in (bundle.solution.areas if bundle.solution else []) for i in a.initiatives if max(1, i.start_month) <= c.months]
    cur = bundle.extraction.client.currency or "USD"
    msg = (f"Benefit realised by month {c.months}: {money(benefit.base, cur)} (base); "
           f"levers starting in window: {early_levers or 'none'}; initiatives starting in window: {early_inits or 'none'}")
    ok = benefit.base > 0 and bool(early_levers or early_inits)
    if _is_payback_rule(c):
        payback = bundle.business_case.payback_month_base if bundle.business_case else None
        msg += f"; constraint requires payback by month {c.months}, base-case payback month: {payback or 'not within horizon'}"
        ok = ok and payback is not None and payback <= c.months
    return _result(c, ok, "major", msg, early_levers + early_inits if ok else [lv.id for lv in vm.levers])


def _is_payback_rule(c: Constraint) -> bool:
    """True when the time-to-value constraint is phrased as payback / break-even rather than first benefits."""
    t = " ".join(tokens(f"{c.text} {c.rule}"))
    return bool(re.search(r"\b(payback|pay back|pays back|breakeven|break even)\b", t))


def _check_excluded(c: Constraint, bundle: ArtifactBundle) -> CheckResult:
    if not c.solution.strip():
        return _result(c, True, "minor", "Excluded solution not specified in the constraint - LLM-judged")
    findings: list[str] = []
    targets: list[str] = []
    for target, text in _proposal_texts(bundle):
        for snippet in excluded_solution_mentions(text, c.solution, c.text):
            findings.append(f"{target}: '...{snippet}...'")
            targets.append(target)
    if findings:
        return _result(c, False, "blocker", f"Excluded solution '{c.solution}' proposed: " + _clip(findings), sorted(set(targets)))
    return _result(c, True, "blocker", f"No initiative, lever or slide proposes '{c.solution}'")


_DEGRADE_DOWN = {stem(w) for w in ("reduce", "lower", "cut", "decrease", "less", "fewer", "worsen", "sacrifice", "drop", "erode")}
_DEGRADE_UP = {stem(w) for w in ("increase", "raise", "higher", "more", "grow", "boost", "lengthen", "inflate")}


def _metric_direction(metric: str, bundle: ArtifactBundle) -> str | None:
    """Direction ('up'/'down') in which the guarded metric is *good*, if a matching KPI tells us."""
    mstems = {stem(t) for t in tokens(metric) if t not in STOPWORDS}
    if not mstems:
        return None
    for k in bundle.extraction.kpis:
        name = k.name.split("(")[0]
        kstems = {stem(t) for t in tokens(name)}
        if mstems <= kstems or fuzz.token_set_ratio(normalise(metric), normalise(name)) >= 90:
            return k.direction
    return None


# Words that may follow a metric name without turning it into a different noun ("service" vs "service desk cost").
_METRIC_FOLLOWERS = STOPWORDS | NEGATIONS | {
    "score", "scores", "rate", "rates", "level", "levels", "index", "ratio", "kpi", "metric", "metrics", "outcome", "outcomes",
    "by", "as", "at", "from", "but", "so", "that", "which", "while", "when", "if", "then", "this", "these", "across", "through",
    "per", "on", "over", "under", "below", "above", "beyond", "due", "because", "further", "materially", "significantly",
}


def _harms_metric(text: str, metric: str, good_direction: str) -> bool:
    """True if ``text`` says to move the metric in its bad direction ('lower customer satisfaction').

    A metric word followed by another content word is a different noun ('reduce service desk cost') and is skipped.
    """
    mstems = [stem(t) for t in tokens(metric) if t not in STOPWORDS]
    bad = _DEGRADE_DOWN if good_direction == "up" else _DEGRADE_UP
    negations = {stem(n) for n in NEGATIONS}
    for clause in re.split(r"[.;:,!?()]\s", f"{text} "):
        raw = tokens(clause)
        toks = [stem(t) for t in raw]
        for i, s in enumerate(toks):
            if s != mstems[0] or toks[i : i + len(mstems)] != mstems:
                continue
            nxt = raw[i + len(mstems)] if i + len(mstems) < len(raw) else ""
            if nxt and not nxt.isdigit() and nxt not in _METRIC_FOLLOWERS:
                continue
            before = set(toks[max(0, i - 3) : i])
            if before & bad and not before & negations:
                return True
    return False


def _check_must_not_degrade(c: Constraint, bundle: ArtifactBundle) -> CheckResult:
    levers = bundle.value_model.levers if bundle.value_model else []
    inits = [i for a in (bundle.solution.areas if bundle.solution else []) for i in a.initiatives]
    if not levers and not inits:
        return _result(c, False, "major", "No levers or initiatives to verify guardrails against")
    missing = [lv.id for lv in levers if not lv.guardrail_metric.strip()] + [i.id for i in inits if not i.no_harm_guardrail.strip()]
    findings = [f"{x}: no guardrail metric" for x in missing]
    metrics = [m for m in re.split(r",|/|;|\bor\b|\band\b", c.metric or c.text) if m.strip()]
    for metric in metrics:
        direction = _metric_direction(metric, bundle)
        if direction is None:
            continue
        for lv in levers:
            if _harms_metric(f"{lv.name}. {lv.mechanism}. {lv.rationale}", metric, direction):
                findings.append(f"{lv.id}: mechanism would move '{metric.strip()}' the wrong way")
                missing.append(lv.id)
        for ini in inits:
            if _harms_metric(f"{ini.name}. {ini.description}", metric, direction):
                findings.append(f"{ini.id}: description would move '{metric.strip()}' the wrong way")
                missing.append(ini.id)
    if findings:
        return _result(c, False, "major", _clip(findings), sorted(set(missing)))
    return _result(c, True, "major", f"All {len(levers)} levers and {len(inits)} initiatives carry a guardrail metric; "
                                     f"no mechanism moves '{c.metric or c.text}' the wrong way (where determinable)")


def _check_accounting(c: Constraint, bundle: ArtifactBundle) -> CheckResult:
    if bundle.value_model is None:
        return _result(c, False, "blocker", "No value model to verify accounting rules against")
    issues = double_counting_issues(bundle)
    if issues:
        return _result(c, False, "blocker", _clip([m for _, m in issues]), sorted({t for t, _ in issues}))
    return _result(c, True, "blocker", "No double counting and working capital kept out of ROI (code-verified); "
                                       f"rule semantics ('{c.rule or c.text}') LLM-judged")


def check_constraints(bundle: ArtifactBundle) -> list[CheckResult]:
    """D5: one CheckResult per extracted constraint (``check_id = 'D5:<C-id>'``)."""
    out: list[CheckResult] = []
    for c in bundle.extraction.constraints:
        if c.kind == "budget_cap":
            out.append(_check_budget(c, bundle))
        elif c.kind == "time_to_value":
            out.append(_check_ttv(c, bundle))
        elif c.kind == "excluded_solution":
            out.append(_check_excluded(c, bundle))
        elif c.kind == "must_not_degrade":
            out.append(_check_must_not_degrade(c, bundle))
        elif c.kind == "accounting_rule":
            out.append(_check_accounting(c, bundle))
        else:
            out.append(_result(c, True, "minor", f"{c.kind}: LLM-judged (no deterministic rule)"))
    return out
