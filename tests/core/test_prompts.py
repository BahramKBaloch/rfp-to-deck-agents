"""Prompts: every stage prompt renders with realistic variables and stays free of client-specific content."""

from __future__ import annotations

import re

import handmade_bundle as hb
import pytest

from rfp_engine.agent_1_research.stage_05_value_model.value_model import binding_constraints
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.ghost import ghost_brief
from rfp_engine.agent_2_strategy.stage_10_slides.catalog import number_catalog
from rfp_engine.agent_3_qa.stage_12_checks.schema import CheckResult
from rfp_engine.agent_3_qa.stage_13_critique.critics import checks_brief
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.core.briefs import bundle_briefs, deck_brief
from rfp_engine.core.llm.prompts import prompt_files, render_prompt


def _objection() -> Objection:
    return Objection(id="OBJ-01-01", round=1, raised_by="partner", target_id="SL-01", category="logic", severity="major",
                     finding="Title not proved", check_used="SL-01", required_fix="Add evidence", owner="strategy", status="open",
                     response="", response_evidence_ids=[])


def _checks() -> list[CheckResult]:
    return [CheckResult(check_id="D3", name="number binding", passed=False, severity="major", target_ids=["SL-02"], detail="40% unbound"),
            CheckResult(check_id="D1", name="ids resolve", passed=True, severity="blocker", target_ids=[], detail="")]


def _variables(name: str, bundle) -> list[dict]:
    """Variable sets for each prompt, mirroring what the stage modules pass (with and without feedback/repair)."""
    from rfp_engine.agent_2_strategy.stage_10_slides.catalog import catalog_brief
    from rfp_engine.core.briefs import constraint_review_brief, extraction_brief, issue_tree_brief

    briefs = bundle_briefs(bundle)
    cur = bundle.extraction.client.currency
    fb = {"has_feedback": True, "feedback": "- OBJ-01-01 ..."}
    nofb = {"has_feedback": False, "feedback": "None."}
    repair = [{"repair_errors": [], "previous_output": ""}, {"repair_errors": ["x is wrong"], "previous_output": "{}"}]
    base: dict[str, list[dict]] = {
        "01_intake.revise": [{"kpis": bundle.extraction.kpis, "constraints": bundle.extraction.constraints,
                              "requirements": bundle.extraction.requirements, "deliverable": bundle.extraction.deliverable,
                              "change_request": "Please lower the first KPI target."}],
        "03_issue_tree": [{"extraction": extraction_brief(bundle.extraction), "constraint_review": constraint_review_brief(bundle.constraint_review),
                           "max_questions": 10, "min_questions": 6, "prior_questions": prior}
                          for prior in ([], [q.model_dump() for q in (bundle.issue_tree.research_questions if bundle.issue_tree else [])])],
        "05_value_model": [{"extraction": briefs["extraction"], "issue_tree": issue_tree_brief(bundle.issue_tree), "evidence": briefs["evidence"],
                         "constraints": binding_constraints(bundle.extraction), "currency": cur, "previous_model": prev, **f}
                        for f, prev in ((nofb, ""), (fb, briefs["value_model"]))],
        "06_realism": [{"extraction": briefs["extraction"], "evidence": briefs["evidence"], "business_case": briefs["business_case"],
                        "value_model": briefs["value_model"], "previous_verdicts": prev}
                       for prev in ([], [r.model_dump(mode="json") for r in bundle.realism])],
        "07_storyline": [briefs],
        "08_solution": [{**briefs, "ttv_window": 6, "ttv_stated": s, "previous_solution": "", **f} for s, f in ((True, nofb), (False, fb))],
        "09_ghost_deck": [{**briefs, "slide_min": 10, "slide_max": 14, "bounds_defaulted": d, "required_sections": rs, "previous_ghost": "", **f}
                       for d, rs, f in ((False, [], nofb), (True, ["Benefits case and roadmap"], fb))],
        "10_slides": [{**briefs, "ghost": ghost_brief(hb.horizon_ghost()), "catalog": catalog_brief(number_catalog(bundle)),
                         "layout_rules": "- two columns", "batch": [g.model_dump(mode="json") for g in hb.horizon_ghost().slides],
                         "orders": [1, 2, 3], "previous_slides": prev, **f}
                        for prev, f in (("", nofb), (deck_brief(bundle.deck), fb))],
        "13_critique.partner": [{**briefs, "deck": deck_brief(bundle.deck), "checks": checks_brief(_checks()), "round": r, "prior": p,
                            "has_prior": bool(r - 1), "deck_target": "DECK"} for r, p in ((1, "None."), (2, "- OBJ-01-01 ..."))],
        "15_respond": [{**briefs, "deck": deck_brief(bundle.deck), "objections": "- OBJ-01-01 ..."}],
    }
    base["13_critique.ceo"] = base["13_critique.partner"]
    no_repair = {"01_intake.revise"}  # single-shot prompts without a repair section
    return [{**v, **r} for v in base[name] for r in (repair[:1] if name in no_repair else repair)]


PROMPTS = ["01_intake.revise", "03_issue_tree", "05_value_model", "06_realism", "07_storyline", "08_solution", "09_ghost_deck", "10_slides",
           "13_critique.partner", "13_critique.ceo", "15_respond"]


@pytest.mark.parametrize("name", PROMPTS)
@pytest.mark.parametrize("fixture", ["horizon", "northbridge"])
def test_every_prompt_renders(name: str, fixture: str):
    bundle = hb.horizon_bundle(with_deck=True) if fixture == "horizon" else hb.northbridge_bundle()
    for variables in _variables(name, bundle):
        system, user, h = render_prompt(name, variables)
        assert system and user and len(h) == 12
        assert len(system) + len(user) < 100_000  # ~25k tokens
        if variables["repair_errors"]:
            assert "x is wrong" in user
        else:
            assert "previous answer failed" not in user


def test_prompts_are_generic():
    """No fixture-specific client, industry or currency content in any prompt template."""
    files = prompt_files()
    banned = ["horizon retail", "northbridge", "grocery", "retail", "bank", "£", "$", "usd", "gbp", "stockout"]
    for name in PROMPTS:
        text = files[name].read_text().lower()
        hits = [w for w in banned if (re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) if w.isalpha() else w in text)]
        assert not hits, f"{name}.md contains {hits}"
