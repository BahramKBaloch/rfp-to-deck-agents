"""Revision runs: every later stage sees the client's change request, and the first pass revises the parent's outputs.

Normal runs must not change at all (their LLM requests are replayed from cache), so each revision behaviour is
paired with a check that the normal-run path renders and calls exactly as before. No LLM calls: the builders are
replaced by recorders.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import bundle_factory as bf
import handmade_bundle as hb
import pytest

from rfp_engine.agent_1_research.stage_01_intake import extract as extract_mod
from rfp_engine.agent_1_research.stage_01_intake import stage as stage01
from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_05_value_model import stage as stage05
from rfp_engine.agent_1_research.stage_05_value_model import value_model as value_model_mod
from rfp_engine.agent_1_research.stage_06_realism.schema import Claim
from rfp_engine.agent_2_strategy.stage_08_solution import solution as solution_mod
from rfp_engine.agent_2_strategy.stage_08_solution import stage as stage08
from rfp_engine.agent_2_strategy.stage_09_ghost_deck import ghost as ghost_mod
from rfp_engine.agent_2_strategy.stage_09_ghost_deck import stage as stage09
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import GhostDeck, GhostSlide
from rfp_engine.agent_2_strategy.stage_10_slides import slides as slides_mod
from rfp_engine.agent_2_strategy.stage_10_slides import stage as stage10
from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, DeckSpec, SlideSpec
from rfp_engine.agent_2_strategy.stage_10_slides.slides import build_slides, claim_id_map, parent_slides, slide_id
from rfp_engine.agent_3_qa.stage_12_checks.index import LEDGER_SECTION
from rfp_engine.agent_3_qa.stage_13_critique.critics import checks_brief
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core import runstore
from rfp_engine.core.briefs import (
    bundle_briefs,
    client_change_lines,
    client_changes_section,
    deck_brief,
    extraction_brief,
    revision_diff_lines,
    slide_text,
)
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.prompts import render_prompt
from rfp_engine.core.schemas.run import RunConfig
from rfp_engine.core.tracing import Tracer
from rfp_engine.revision import diff as diff_mod
from rfp_engine.revision.diff import WHAT_CHANGED_SECTION, WHAT_CHANGED_TITLE, extraction_diff, place_what_changed
from rfp_engine.runner import REVISION_FIX, Run

CHANGE = "We are lowering the on-shelf availability target\nfrom 97% to 92%.\n\nAll other targets are unchanged."
SECTION = "## Client change request (supersedes the original RFP where they conflict)"


def _revised() -> tuple[RFPExtraction, RFPExtraction, dict]:
    """(parent extraction, revised extraction with client_changes, requirement diff): one KPI target lowered."""
    parent = hb.horizon_extraction()
    ex = parent.model_copy(deep=True)
    ex.kpis[6] = ex.kpis[6].model_copy(update={"target": 92.0})
    diff = extraction_diff(parent, ex)
    return parent, ex.model_copy(update={"client_changes": client_change_lines(diff, ex, CHANGE)}), diff


# --------------------------------------------------------------------------- part 1: the change reaches every prompt


def test_normal_extraction_has_no_change_section_and_old_runs_load():
    ex = hb.horizon_extraction()
    assert ex.client_changes == []
    assert SECTION not in extraction_brief(ex)
    stored = ex.model_dump(mode="json")
    stored.pop("client_changes")  # an artifact written before the field existed
    assert RFPExtraction.model_validate(stored).client_changes == []


def test_revision_brief_is_the_normal_brief_plus_the_change_section():
    _, ex, _ = _revised()
    normal = extraction_brief(ex.model_copy(update={"client_changes": []}))
    rev = extraction_brief(ex)
    assert rev.startswith(normal + "\n\n" + SECTION + "\n")
    assert "- K-07 On-shelf availability: target 97% -> 92%" in rev
    assert "- Client's words: We are lowering the on-shelf availability target from 97% to 92%. All other targets are unchanged." in rev


def test_revision_diff_lines_name_each_change_in_its_unit():
    ex = hb.horizon_extraction()
    diff = {"added": [{"kind": "requirement", "new_id": "R-20", "name": "Weekly progress report"}],
            "removed": [{"kind": "scope_area", "old_id": "S-03", "name": "Supplier collaboration"}],
            "modified": [{"kind": "constraint", "old_id": "C-01", "new_id": "C-01", "name": "budget_cap",
                          "changes": {"amount": [8_000_000.0, 6_000_000.0], "months": [None, 6]}},
                         {"kind": "kpi", "old_id": "K-03", "new_id": "K-03", "name": "Product wastage",
                          "changes": {"target": [7_500_000.0, 9_000_000.0], "horizon_months": [36, 24]}},
                         {"kind": "deliverable", "old_id": "", "new_id": "", "name": "deliverable",
                          "changes": {"slide_max": [15, 12], "required_sections": [["Roadmap"], ["Roadmap", "Risks"]]}}]}
    lines = revision_diff_lines(diff, ex)
    assert lines[0] == "Added requirement R-20: Weekly progress report"
    assert lines[1] == "Removed scope area S-03: Supplier collaboration"
    assert lines[2].startswith("C-01 budget_cap: amount $8") and "-> $6" in lines[2] and "months not stated -> 6" in lines[2]
    assert lines[3].startswith("K-03 Product wastage: target $7.5M -> $9") and "horizon_months 36 -> 24" in lines[3]
    assert lines[4] == "deliverable: slide_max 15 -> 12; required_sections 'Roadmap' -> 'Roadmap; Risks'"


def test_long_change_request_is_clipped_on_a_word():
    _, ex, diff = _revised()
    lines = client_change_lines(diff, ex, "word " * 1000)
    assert lines[-1].startswith("Client's words: word word") and lines[-1].endswith(" ...") and len(lines[-1]) < 1600


def _prompt_variables(name: str, bundle: Any) -> dict[str, Any]:
    briefs = bundle_briefs(bundle)
    repair = {"repair_errors": [], "previous_output": ""}
    if name == "07_storyline":
        return {**briefs, **repair}
    if name == "15_respond":
        return {**briefs, **repair, "deck": deck_brief(bundle.deck), "objections": "- OBJ-01-01 ..."}
    return {**briefs, **repair, "deck": deck_brief(bundle.deck), "checks": checks_brief([]), "round": 1, "prior": "None.",
            "has_prior": False, "deck_target": "DECK"}


@pytest.mark.parametrize("name", ["07_storyline", "13_critique.partner", "13_critique.ceo", "15_respond"])
def test_storyline_critics_and_responder_see_the_change(name: str):
    """The critics called the 'What changed' slide a hallucination because they never saw the change request."""
    bundle = hb.horizon_bundle(with_deck=True)
    _, user_normal, _ = render_prompt(name, _prompt_variables(name, bundle))
    assert SECTION not in user_normal
    bundle.extraction = _revised()[1]
    _, user, _ = render_prompt(name, _prompt_variables(name, bundle))
    assert SECTION in user and "K-07 On-shelf availability: target 97% -> 92%" in user


# --------------------------------------------------------------------------- part 2: the synthetic change objection


def _store(name: str) -> runstore.RunStore:
    return runstore.RunStore(name)


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, revision: bool) -> Run:
    """A Run with the Horizon research pack; a revision run also gets a parent run with artifacts on disk."""
    monkeypatch.setattr(runstore, "RUNS_DIR", tmp_path)
    bundle = hb.horizon_bundle(with_deck=False)
    bundle.ghost_deck = hb.horizon_ghost()
    parent = None
    if revision:
        p = _store("parent")
        p.write_artifact("05_value_model", hb.horizon_value_model())
        p.write_artifact("08_solution", bf.solution())
        p.write_artifact("09_ghost_deck", hb.horizon_ghost())
        p.write_artifact("10_deck_spec", _parent_deck())
        parent = runstore.RunStore("parent", create=False)
        _, bundle.extraction, diff = _revised()
    store = _store("child")
    if revision:
        store.write_artifact("01_revision_diff", diff)
    cfg = RunConfig(rfp_path="x.md", parent_run_id="parent" if revision else None, change_request=CHANGE if revision else "")
    ctx = RunContext(store=store, llm=None, tracer=Tracer("t", "t"), config=cfg, rfp_text=bundle.rfp_text)  # type: ignore[arg-type]
    return Run(ctx=ctx, bundle=bundle, parent=parent)


def _qa_objection(owner: str, target: str = "SL-02") -> Objection:
    return Objection(id="OBJ-01-01", round=1, raised_by="partner", target_id=target, category="logic", severity="major",
                     finding="Title not proved", check_used="", required_fix="Add evidence", owner=owner, status="fixed",
                     response="", response_evidence_ids=[])


def test_revision_feedback_is_one_accepted_change_objection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run = _run(tmp_path, monkeypatch, revision=True)
    [o] = run.revision_feedback("value", 0)
    assert (o.raised_by, o.owner, o.status, o.round, o.required_fix) == ("deterministic", "value", "fixed", 0, REVISION_FIX)
    assert not o.target_id.startswith("SL-")  # slide-batch filter: a non-slide target reaches every batch
    assert "K-07 On-shelf availability: target 97% -> 92%" in o.finding and "Client's words:" in o.finding
    assert run.revision_feedback("value", 1) == []  # QA rounds use the ledger, never the change objection
    assert run.ledger == []  # never recorded as a QA objection
    run.bundle.extraction = run.bundle.extraction.model_copy(update={"client_changes": []})
    assert run.revision_feedback("value", 0) == []  # a revision without a change request regenerates as before


def test_normal_run_has_no_revision_feedback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run = _run(tmp_path, monkeypatch, revision=False)
    assert run.revision_feedback("strategy", 0) == [] and run.parent_artifact("05_value_model") is None


# --------------------------------------------------------------------------- part 2: stages revise the parent's artifact


class Recorder:
    """Stands in for a builder: records each call's arguments and returns a fixed result."""

    def __init__(self, result: Any) -> None:
        self.result, self.calls = result, []

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        return self.result() if callable(self.result) else self.result


def _is_change(fb: Any, owner: str) -> bool:
    return isinstance(fb, list) and len(fb) == 1 and fb[0].id == "OBJ-CHANGE" and fb[0].owner == owner


def test_stage05_revision_revises_the_parent_value_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(hb.horizon_value_model())
    monkeypatch.setattr(value_model_mod, "propose_value_model", rec)
    run = _run(tmp_path, monkeypatch, revision=True)
    stage05.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert _is_change(args[4], "value") and kwargs["previous"] == hb.horizon_value_model()
    # a QA rework round in the same revision run: ledger feedback, the stored model (no explicit previous)
    run.ledger = [_qa_objection("value")]
    stage05.run(run, {"round": 1})
    args, kwargs = rec.calls[1]
    assert args[4] == run.ledger and kwargs == {}


def test_stage05_normal_run_calls_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(hb.horizon_value_model())
    monkeypatch.setattr(value_model_mod, "propose_value_model", rec)
    run = _run(tmp_path, monkeypatch, revision=False)
    stage05.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert args[4] is None and kwargs == {}


def test_stage08_revision_revises_the_parent_solution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(bf.solution())
    monkeypatch.setattr(solution_mod, "build_solution", rec)
    run = _run(tmp_path, monkeypatch, revision=True)
    stage08.run(run, {"round": 0})
    stage08.run(run, {"round": 1})  # rework round with no strategy objections: unchanged behaviour
    (a0, k0), (a1, k1) = rec.calls
    assert _is_change(a0[2], "strategy") and k0["previous"] == bf.solution()
    assert a1[2] is None and k1 == {}


def test_stage08_normal_run_calls_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(bf.solution())
    monkeypatch.setattr(solution_mod, "build_solution", rec)
    run = _run(tmp_path, monkeypatch, revision=False)
    stage08.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert args[2] is None and kwargs == {}


def test_stage09_revision_revises_the_parent_ghost_deck(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(hb.horizon_ghost())
    monkeypatch.setattr(ghost_mod, "build_ghost_deck", rec)
    run = _run(tmp_path, monkeypatch, revision=True)
    stage09.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert _is_change(args[2], "strategy") and kwargs["previous"] == hb.horizon_ghost()


def test_stage09_normal_run_calls_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(hb.horizon_ghost())
    monkeypatch.setattr(ghost_mod, "build_ghost_deck", rec)
    run = _run(tmp_path, monkeypatch, revision=False)
    stage09.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert args[2] is None and kwargs == {}


def test_solution_and_ghost_builders_show_the_given_previous(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """An explicit previous wins over the bundle's; without one the bundle's is used (QA rounds, unchanged)."""
    seen: list[dict] = []

    def fake_structured(ctx, role, name, prompt, schema, *, variables, **_):
        seen.append(variables)
        raise StopIteration  # only the variables matter here

    monkeypatch.setattr(solution_mod, "structured_checked", fake_structured)
    monkeypatch.setattr(ghost_mod, "structured_checked", fake_structured)
    run = _run(tmp_path, monkeypatch, revision=True)
    b, fb = run.bundle, [_qa_objection("strategy")]
    plan, ghost = bf.solution(), GhostDeck(slides=hb.horizon_ghost().slides[:1])
    for call in (lambda: solution_mod.build_solution(run.ctx, b, fb, previous=plan),
                 lambda: ghost_mod.build_ghost_deck(run.ctx, b, fb, previous=ghost)):
        with pytest.raises(StopIteration):
            call()
    assert seen[0]["previous_solution"] == solution_mod.solution_brief(plan)
    assert seen[1]["previous_ghost"] == ghost_mod.ghost_brief(ghost)
    b.ghost_deck = hb.horizon_ghost()
    with pytest.raises(StopIteration):
        ghost_mod.build_ghost_deck(run.ctx, b, fb)
    assert seen[2]["previous_ghost"] == ghost_mod.ghost_brief(hb.horizon_ghost())


# --------------------------------------------------------------------------- part 2/3: slides


def _deck_for(ghost: GhostDeck, prefix: str = "") -> DeckSpec:
    """One written slide per ghost slide (id = ghost order), titled after the ghost."""
    base = hb.horizon_deck().slides[0]
    slides = [base.model_copy(update={"id": slide_id(g.order), "order": g.order, "archetype": g.archetype, "section": g.section,
                                      "action_title": prefix + g.action_title}) for g in ghost.slides]
    return DeckSpec(title="t", subtitle="s", client_name="c", slides=slides)


def _auto(sid: str, order: int, section: str) -> SlideSpec:
    return hb.horizon_deck().slides[1].model_copy(update={"id": sid, "order": order, "section": section, "action_title": f"{section} slide"})


def _parent_deck() -> DeckSpec:
    """The parent's final deck: written slides, its own 'What changed' slide and the open-issues slide stage 16 appends."""
    deck = _deck_for(hb.horizon_ghost(), prefix="Parent: ")
    slides = deck.slides[:1] + [_auto("SL-04", 2, WHAT_CHANGED_SECTION)] + deck.slides[1:] + [_auto("SL-05", 5, LEDGER_SECTION)]
    return deck.model_copy(update={"slides": [s.model_copy(update={"order": i}) for i, s in enumerate(slides, start=1)]})


def test_parent_slides_drop_code_built_slides_and_follow_titles():
    old = hb.horizon_ghost()
    new_slide = GhostSlide(order=2, archetype="two_text", section="Targets", action_title="The client lowered one target",
                           purpose="", requirement_ids=[], key_line_index=-1)
    shifted = [g.model_copy(update={"order": g.order + 1}) for g in old.slides[1:]]
    ghost = GhostDeck(slides=[old.slides[0], new_slide, *shifted])
    seed = parent_slides(_parent_deck(), old, ghost)
    assert [(s.id, s.order, s.action_title) for s in seed.slides] == [
        ("SL-01", 1, "Parent: " + old.slides[0].action_title),
        ("SL-03", 3, "Parent: " + old.slides[1].action_title),  # the inserted slide does not shift the rest onto the wrong one
        ("SL-04", 4, "Parent: " + old.slides[2].action_title),
    ]
    assert parent_slides(None, old, ghost) is None and parent_slides(_parent_deck(), None, ghost) is None


def test_stage10_revision_revises_parent_slides_and_places_what_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(lambda: _deck_for(hb.horizon_ghost()))
    placed: list[SlideSpec] = []
    real_place = diff_mod.place_what_changed

    def spy(deck: DeckSpec, slide: SlideSpec) -> DeckSpec:
        placed.append(slide)
        return real_place(deck, slide)

    monkeypatch.setattr(slides_mod, "build_slides", rec)
    monkeypatch.setattr(diff_mod, "place_what_changed", spy)
    run = _run(tmp_path, monkeypatch, revision=True)
    stage10.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert _is_change(args[3], "strategy") and args[4] is None
    seed = kwargs["previous"]
    assert [s.id for s in seed.slides] == ["SL-01", "SL-02", "SL-03"]
    assert all(s.section not in (WHAT_CHANGED_SECTION, LEDGER_SECTION) for s in seed.slides)
    assert len(placed) == 1
    deck = run.bundle.deck
    wc = [s for s in deck.slides if s.section == WHAT_CHANGED_SECTION]
    assert len(wc) == 1 and wc[0].order == 2  # right after the executive summary (ghost slide 1), not at the end
    assert [s.order for s in deck.slides] == [1, 2, 3, 4]
    assert run.ctx.store.read_artifact("10_deck_spec", DeckSpec) == deck


def test_stage10_revision_slide_rework_keeps_the_what_changed_slide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(lambda: _deck_for(hb.horizon_ghost()))
    monkeypatch.setattr(slides_mod, "build_slides", rec)
    run = _run(tmp_path, monkeypatch, revision=True)
    stage10.run(run, {"round": 0})
    run.ledger = [_qa_objection("strategy")]
    stage10.run(run, {"round": 1, "only_slides": ["SL-02"]})
    args, kwargs = rec.calls[1]
    assert args[3] == run.ledger and args[4] == ["SL-02"] and kwargs == {}
    assert sum(s.section == WHAT_CHANGED_SECTION for s in run.bundle.deck.slides) == 1


def test_stage10_normal_run_calls_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rec = Recorder(lambda: _deck_for(hb.horizon_ghost()))
    monkeypatch.setattr(slides_mod, "build_slides", rec)
    run = _run(tmp_path, monkeypatch, revision=False)
    stage10.run(run, {"round": 0})
    (args, kwargs), = rec.calls
    assert args[2:] == (run.bundle.ghost_deck, None, None) and kwargs == {}
    assert all(s.section != WHAT_CHANGED_SECTION for s in run.bundle.deck.slides)


def _capture_batches(monkeypatch: pytest.MonkeyPatch) -> list[tuple[dict, list, list]]:
    seen: list[tuple[dict, list, list]] = []

    def fake_write(ctx, variables, ghosts, w, feedback, previous, parent_span):
        seen.append((variables, feedback, previous))
        return _deck_for(GhostDeck(slides=ghosts)).slides, []

    monkeypatch.setattr(slides_mod, "_write_batch", fake_write)
    return seen


def test_build_slides_revises_the_given_previous_and_shows_the_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seen = _capture_batches(monkeypatch)
    run = _run(tmp_path, monkeypatch, revision=True)
    change = run.revision_feedback("strategy", 0)
    seed = _deck_for(hb.horizon_ghost(), prefix="Parent: ")
    build_slides(run.ctx, run.bundle, run.bundle.ghost_deck, change, None, previous=seed)
    variables, feedback, previous = seen[0]
    assert feedback == change and [p.action_title for p in previous] == [s.action_title for s in seed.slides]
    assert variables["storyline"] == bundle_briefs(run.bundle)["storyline"] + "\n\n" + client_changes_section(run.bundle.extraction)
    batch = {**variables, "batch": [], "orders": [1, 2, 3], "has_feedback": True, "feedback": "x", "previous_slides": "y",
             "repair_errors": [], "previous_output": ""}
    assert SECTION in render_prompt("10_slides", batch)[1]


def test_build_slides_normal_variables_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seen = _capture_batches(monkeypatch)
    run = _run(tmp_path, monkeypatch, revision=False)
    build_slides(run.ctx, run.bundle, run.bundle.ghost_deck)
    variables, feedback, previous = seen[0]
    assert variables["storyline"] == bundle_briefs(run.bundle)["storyline"] and feedback == [] and previous == []
    run.bundle.deck = _deck_for(hb.horizon_ghost(), prefix="Before: ")  # QA round: previous comes from bundle.deck as before
    build_slides(run.ctx, run.bundle, run.bundle.ghost_deck, [_qa_objection("strategy")])
    assert [p.action_title for p in seen[1][2]] == [s.action_title for s in run.bundle.deck.slides]


def test_qa_round_previous_slides_carry_their_ghost_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """After the 'What changed' slide is placed, stored orders are display positions (SL-02 at #3); the writer is asked for
    ghost orders, so a previous slide shown as '#3' for order 2 would be copied back and fail batch validation."""
    seen = _capture_batches(monkeypatch)
    run = _run(tmp_path, monkeypatch, revision=True)
    ghost = run.bundle.ghost_deck
    run.bundle.deck = place_what_changed(_deck_for(ghost), _auto("SL-09", 9, WHAT_CHANGED_SECTION).model_copy(
        update={"action_title": WHAT_CHANGED_TITLE}))
    assert [(s.id, s.order) for s in run.bundle.deck.slides] == [("SL-01", 1), ("SL-04", 2), ("SL-02", 3), ("SL-03", 4)]
    build_slides(run.ctx, run.bundle, ghost, [_qa_objection("strategy")])
    previous = seen[0][2]
    assert [(p.id, p.order) for p in previous] == [("SL-01", 1), ("SL-02", 2), ("SL-03", 3)]
    assert slide_text(previous[1]).startswith("SL-02 (#2)")
    deck = build_slides(run.ctx, run.bundle, ghost, [_qa_objection("strategy")], ["SL-02"])  # kept slides too
    assert [(s.id, s.order) for s in deck.slides] == [("SL-01", 1), ("SL-02", 2), ("SL-03", 3)]


def _claims(texts: list[tuple[str, str]]) -> list[Claim]:
    return [Claim(id=f"CL-{i:03d}", text=t, kind=k, evidence_ids=[], is_assumption=False, confidence="medium")  # type: ignore[arg-type]
            for i, (k, t) in enumerate(texts, start=1)]


def test_claim_id_map_follows_claims_whose_positional_ids_shifted():
    """One extra lever shifts every later CL- id; the revised realism claim's figures and verdict changed."""
    old_claims = hb.horizon_bundle(with_deck=False).claims
    texts = [(c.kind, c.text) for c in old_claims]
    k = next(i for i, c in enumerate(old_claims) if c.text.startswith("On-shelf availability target"))
    texts[k] = ("estimate", "On-shelf availability target (+4 pts in 36 months) is stretch; evidence-backed range 2-5 pts.")
    lever = next(i for i, c in enumerate(old_claims) if c.text.startswith("Annual run-rate benefit"))
    texts.insert(lever, ("estimate", "Extra lever: captures 1-2% (base 1.5%) of some pool."))
    new_claims = _claims(texts)
    m = claim_id_map(old_claims, new_claims)
    new_text = {c.id: c.text for c in new_claims}
    for c in old_claims:
        assert new_text[m[c.id]].split(":")[0].split(" target")[0] == c.text.split(":")[0].split(" target")[0]
    assert m["CL-001"] == "CL-001" and m["CL-019"] == "CL-020" and m["CL-031"] == "CL-032"
    extra = next(c.id for c in new_claims if c.text.startswith("Extra lever"))
    assert extra not in m.values()  # a claim new in this run is never the target of a parent id
    # an ambiguous subject (two claims about the same thing, figures changed) is left unmapped, never guessed
    dup_old = _claims([("estimate", "Cost $1M."), ("estimate", "Cost $2M.")])
    dup_new = _claims([("estimate", "Cost $3M."), ("estimate", "Cost $4M.")])
    assert claim_id_map(dup_old, dup_new) == {}


def test_parent_slides_translate_claim_ids_and_drop_stale_ones():
    old_claims = _claims([("estimate", "Run-rate benefit: $5M."), ("estimate", "Lever A: captures 10%."), ("fact", "Client-stated cost 9")])
    new_claims = _claims([("estimate", "Lever B: captures 3%."), ("estimate", "Run-rate benefit: $6M."), ("fact", "Client-stated cost 9")])
    deck = _parent_deck()
    first = deck.slides[0]
    bullet = Bullet(text="Run-rate benefit", claim_ids=["CL-001", "CL-002", "CL-003"], numbers=[])
    deck.slides[0] = first.model_copy(update={"claim_ids": ["CL-002", "CL-001"], "left": first.left.model_copy(update={"bullets": [bullet]})})
    ghost = hb.horizon_ghost()
    seed = parent_slides(deck, ghost, ghost, old_claims, new_claims)
    s = seed.slides[0]
    assert s.claim_ids == ["CL-002"]  # the run-rate claim moved to CL-002; the parent's CL-002 (Lever A) has no counterpart
    assert s.left.bullets[0].claim_ids == ["CL-002", "CL-003"]
    assert parent_slides(deck, ghost, ghost, None, new_claims).slides[0].claim_ids == []  # parent register missing: drop all
    assert parent_slides(deck, ghost, ghost).slides[0].claim_ids == ["CL-002", "CL-001"]  # no registers given: untouched


def test_parent_slides_keep_a_rewritten_title_in_the_same_section():
    """The change rewrites exactly the titles of the slides it affects; those must still be revised, not regenerated."""
    old = hb.horizon_ghost()
    rewritten = old.slides[1].model_copy(update={"action_title": "Cost now sits within the reduced cap after the client change"})
    inserted = GhostSlide(order=4, archetype="two_text", section="Targets", action_title="The client lowered one target",
                          purpose="", requirement_ids=[], key_line_index=-1)
    ghost = GhostDeck(slides=[old.slides[0], rewritten, old.slides[2], inserted])
    seed = parent_slides(_parent_deck(), old, ghost)
    assert [(s.id, s.action_title) for s in seed.slides] == [
        ("SL-01", "Parent: " + old.slides[0].action_title),
        ("SL-02", "Parent: " + old.slides[1].action_title),  # same section 'Business case', title no longer matches
        ("SL-03", "Parent: " + old.slides[2].action_title),
    ]  # the inserted slide's section has no parent slide: written from scratch


def _stage01_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str) -> tuple[Run, list[Any]]:
    """A revision Run whose parent stored 01_extraction; run_intake replaced by a stub returning the patched brief."""
    monkeypatch.setattr(runstore, "RUNS_DIR", tmp_path)
    parent_ex, revised, _ = _revised()
    p = _store("parent")
    p.write_artifact("01_extraction", parent_ex)
    calls: list[Any] = []

    def fake_intake(ctx: RunContext, parent: RFPExtraction | None = None) -> RFPExtraction:
        calls.append(parent)
        out = revised if parent is not None else parent_ex
        return out.model_copy(update={"client_changes": []})

    monkeypatch.setattr(extract_mod, "run_intake", fake_intake)
    cfg = RunConfig(rfp_path="x.md", parent_run_id="parent", change_request=change)
    ctx = RunContext(store=_store("child"), llm=None, tracer=Tracer("t", "t"), config=cfg, rfp_text="rfp")  # type: ignore[arg-type]
    return Run(ctx=ctx, parent=runstore.RunStore("parent", create=False)), calls


def test_stage01_revision_records_the_client_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The one line that switches on every downstream revision behaviour: 01_extraction.client_changes."""
    run, calls = _stage01_run(tmp_path, monkeypatch, CHANGE)
    stage01.run(run, {})
    assert calls[0] is not None  # patched from the parent, not re-extracted
    changes = run.bundle.extraction.client_changes
    assert "K-07 On-shelf availability: target 97% -> 92%" in changes and changes[-1].startswith("Client's words: We are lowering")
    stored = run.ctx.store.read_artifact("01_extraction", RFPExtraction)
    assert stored.client_changes == changes
    assert [m["new_id"] for m in run.ctx.store.read_artifact("01_revision_diff")["modified"]] == ["K-07"]
    [o] = run.revision_feedback("value", 0)
    assert o.id == "OBJ-CHANGE"


def test_stage01_revision_without_a_change_request_leaves_client_changes_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    run, calls = _stage01_run(tmp_path, monkeypatch, "")
    stage01.run(run, {})
    assert calls == [None] and run.bundle.extraction.client_changes == []
    assert run.ctx.store.read_artifact("01_revision_diff") is not None and run.revision_feedback("value", 0) == []


def test_revising_message_names_the_reason() -> None:
    from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
    from rfp_engine.core.briefs import CLIENT_CHANGE_OBJECTION_ID, revising_message

    def obj(oid: str) -> Objection:
        return Objection(id=oid, round=0, raised_by="deterministic", target_id="x", category="scope", severity="major",
                         finding="f", check_used="c", required_fix="r", owner="value", status="fixed", response="",
                         response_evidence_ids=[])

    assert revising_message("value model", [obj(CLIENT_CHANGE_OBJECTION_ID)]) == "Revising value model for the client's change request"
    assert revising_message("value model", [obj("OBJ-01-02")]) == "Revising value model for QA objections"


def test_realism_prompt_unchanged_without_previous_verdicts_and_anchored_with_them() -> None:
    """Normal runs render the realism prompt byte-identically; revision runs add the parent's verdicts."""
    import subprocess

    from rfp_engine.core.llm import prompts as P

    old_raw = subprocess.run(["git", "show", ":rfp_engine/agent_1_research/stage_06_realism/prompt.md"],
                             capture_output=True, text=True, check=False).stdout
    v = {"extraction": "E", "evidence": "V", "business_case": "B", "value_model": "M", "repair_errors": [], "previous_output": ""}
    new_sys, new_user, _ = P.render_prompt("06_realism", {**v, "previous_verdicts": []})
    if "---user---" in old_raw and "previous_verdicts" not in old_raw:  # index still holds the pre-anchoring prompt
        sys_t, user_t = old_raw.split("---user---", 1)
        assert P._env.from_string(user_t.strip()).render(**v) == new_user
        assert P._env.from_string(sys_t.replace("---system---", "", 1).strip()).render(**v) == new_sys
    _, anchored, _ = P.render_prompt("06_realism", {**v, "previous_verdicts": [{"kpi_id": "K-01", "verdict": "stretch"}]})
    assert "Verdicts from the previous proposal" in anchored and '"K-01"' in anchored
