"""LLM plans the ghost deck: one action title per slide, before any slide is written."""

from __future__ import annotations

from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_01_intake.schema import DeliverableSpec
from rfp_engine.agent_2_strategy.stage_10_slides.catalog import number_catalog, uncatalogued_numbers
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import bundle_briefs, objections_brief
from rfp_engine.core.context import ArtifactBundle, RunContext
from rfp_engine.core.format import find_numbers
from rfp_engine.core.llm.structured import structured_checked

from .schema import GhostDeck, GhostSlide

STAGE = "09_ghost_deck"
DEFAULT_MIN, DEFAULT_MAX = 10, 14
SECTION_MATCH = 85
MIN_LABEL_SHARE = 0.6  # a section label must be at least this long relative to the required section it names
MAX_TITLE_CHARS = 140  # same budget as the QA format check (D10)
REQUIRED_ARCHETYPES = ("exec_summary", "roadmap", "risks")


def slide_bounds(d: DeliverableSpec) -> tuple[int, int, bool]:
    """(min, max, defaulted): bounds from the deliverable spec; 10-14 when unspecified (flagged as defaulted)."""
    lo, hi = d.slide_min, d.slide_max
    if lo is None and hi is None:
        return DEFAULT_MIN, DEFAULT_MAX, True
    if lo is None:
        return min(DEFAULT_MIN, hi), hi, True
    if hi is None:
        return lo, max(lo, DEFAULT_MAX), True
    return min(lo, hi), max(lo, hi), False  # tolerate a swapped extraction rather than demand the impossible


def missing_sections(ghost: GhostDeck, required: list[str]) -> list[str]:
    """Required sections not matched by any slide's section label (fuzzy, case-insensitive)."""
    labels = [s.section.lower() for s in ghost.slides]

    def named_by(req: str, label: str) -> bool:
        # partial_ratio aligns the shorter string, so a short generic label ("Risks") must not satisfy a long
        # requirement ("risk register of the top 10 risks with owners"): the label must carry most of its wording
        return len(label) >= MIN_LABEL_SHARE * len(req) and fuzz.partial_ratio(req, label) >= SECTION_MATCH

    return [r for r in required if not any(named_by(r.lower(), lab) for lab in labels)]


def validate_ghost(ghost: GhostDeck, bundle: ArtifactBundle) -> list[str]:
    """Slide count within bounds, required sections and archetypes present, valid ids."""
    d = bundle.extraction.deliverable
    lo, hi, _ = slide_bounds(d)
    errors: list[str] = []
    n = len(ghost.slides)
    if not lo <= n <= hi:
        errors.append(f"{n} slides; the deliverable allows {lo}-{hi}")
    errors += [f"required section '{r}' has no slide whose section label names it" for r in missing_sections(ghost, d.required_sections)]
    present = {s.archetype for s in ghost.slides}
    errors += [f"no slide with archetype '{a}'" for a in REQUIRED_ARCHETYPES if a not in present]
    req_ids = {r.id for r in bundle.extraction.requirements}
    n_lines = len(bundle.storyline.key_lines) if bundle.storyline else 0
    catalog = number_catalog(bundle)
    client = tuple(v for _, v in find_numbers(bundle.rfp_text))
    for s in ghost.slides:
        if len(s.action_title) > MAX_TITLE_CHARS:
            errors.append(f"slide {s.order}: action title is {len(s.action_title)} chars (max {MAX_TITLE_CHARS})")
        loose = uncatalogued_numbers(s.action_title, catalog, client)
        if loose:
            errors.append(f"slide {s.order}: title numbers {loose} are not computed, client-stated or evidence figures; "
                          "use a figure from the business case / realism table or state it without a number")
        bad = [r for r in s.requirement_ids if r not in req_ids]
        if bad:
            errors.append(f"slide {s.order}: unknown requirement ids {bad}")
        if not -1 <= s.key_line_index < n_lines:
            errors.append(f"slide {s.order}: key_line_index {s.key_line_index} out of range (-1..{n_lines - 1})")
    return errors


def _normalise(ghost: GhostDeck, bundle: ArtifactBundle) -> GhostDeck:
    """Orders 1..n by the model's order, unknown ids dropped, key line index clamped."""
    req_ids = {r.id for r in bundle.extraction.requirements}
    n_lines = len(bundle.storyline.key_lines) if bundle.storyline else 0
    slides: list[GhostSlide] = []
    for i, s in enumerate(sorted(ghost.slides, key=lambda x: x.order), start=1):
        kli = s.key_line_index if -1 <= s.key_line_index < n_lines else -1
        slides.append(s.model_copy(update={"order": i, "requirement_ids": [r for r in s.requirement_ids if r in req_ids],
                                           "key_line_index": kli}))
    return GhostDeck(slides=slides)


def ghost_brief(ghost: GhostDeck | None) -> str:
    """Numbered action titles - the deck read as a story."""
    if ghost is None:
        return "No ghost deck."
    return "\n".join(f"{s.order}. [{s.archetype} | {s.section}] {s.action_title}" for s in ghost.slides)


def build_ghost_deck(ctx: RunContext, bundle: ArtifactBundle, feedback: list[Objection] | None = None,
                     previous: GhostDeck | None = None) -> GhostDeck:
    """Plan the deck as action titles (role 'strategy'); writes artifact '09_ghost_deck'.

    With ``feedback`` the previous ghost deck is revised rather than rebuilt: ``previous`` if given (a parent run's
    ghost deck in a revision run), else ``bundle.ghost_deck``.
    """
    previous = previous if previous is not None else bundle.ghost_deck
    lo, hi, defaulted = slide_bounds(bundle.extraction.deliverable)
    ctx.say("strategy", STAGE, f"Planning a {lo}-{hi} slide ghost deck" + (" (slide count assumed)" if defaulted else ""))
    variables = {**bundle_briefs(bundle), "slide_min": lo, "slide_max": hi, "bounds_defaulted": defaulted,
                 "required_sections": bundle.extraction.deliverable.required_sections,
                 "has_feedback": bool(feedback), "feedback": objections_brief(feedback or []),
                 "previous_ghost": ghost_brief(previous) if feedback else ""}
    ghost, _ = structured_checked(ctx, "strategy", "strategy", "09_ghost_deck", GhostDeck, stage=STAGE, variables=variables,
                                  validate=lambda g: validate_ghost(g, bundle))
    ghost = _normalise(ghost, bundle)
    ctx.store.write_artifact("09_ghost_deck", ghost)
    ctx.say("strategy", STAGE, f"Ghost deck: {len(ghost.slides)} slides")
    return ghost
