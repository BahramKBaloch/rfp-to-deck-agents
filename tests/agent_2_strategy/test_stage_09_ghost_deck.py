"""Stage 09 Ghost deck: slide-count bounds, required sections and numbers allowed in slide titles."""

from __future__ import annotations

import handmade_bundle as hb

from rfp_engine.agent_2_strategy.stage_09_ghost_deck.ghost import missing_sections, slide_bounds


def test_slide_bounds_and_sections():
    ex = hb.horizon_extraction()
    assert slide_bounds(ex.deliverable) == (10, 15, False)
    assert slide_bounds(ex.deliverable.model_copy(update={"slide_min": None, "slide_max": None})) == (10, 14, True)
    nb = hb.northbridge_extraction()
    ghost = hb.horizon_ghost()
    assert missing_sections(ghost, nb.deliverable.required_sections) == ["Benefits case and roadmap"]
    renamed = ghost.model_copy(update={"slides": [ghost.slides[0].model_copy(update={"section": "Benefits case and roadmap"})]})
    assert missing_sections(renamed, nb.deliverable.required_sections) == []


def test_ghost_titles_may_only_use_catalogued_numbers():
    from rfp_engine.agent_2_strategy.stage_09_ghost_deck.ghost import validate_ghost

    b = hb.horizon_bundle(with_deck=True)
    ghost = hb.horizon_ghost()
    titles = ["Levers return $7.1M a year inside the $8M cap", "Closing the gap needs $12.3M more than modelled"]
    g = ghost.model_copy(update={"slides": [s.model_copy(update={"action_title": t}) for s, t in zip(ghost.slides, titles)]})
    errors = [e for e in validate_ghost(g, b) if "title numbers" in e]
    assert errors == [e for e in errors if e.startswith("slide 2")] and len(errors) == 1 and "$12.3M" in errors[0]


def test_slide_bounds_tolerate_swapped_extraction():
    d = hb.horizon_extraction().deliverable.model_copy(update={"slide_min": 14, "slide_max": 10})
    assert slide_bounds(d) == (10, 14, False)


def test_short_generic_section_label_does_not_satisfy_a_long_required_section():
    ghost = hb.horizon_ghost()
    req = ["risk register of the top 10 risks with likelihood, impact, owner and mitigation"]
    short = ghost.model_copy(update={"slides": [ghost.slides[0].model_copy(update={"section": "Risks"})]})
    assert missing_sections(short, req) == req
    full = ghost.model_copy(update={"slides": [ghost.slides[0].model_copy(update={"section": "Risk register of the top 10 risks "
                                                                                   "with likelihood, impact, owner and mitigation"})]})
    assert missing_sections(full, req) == []
