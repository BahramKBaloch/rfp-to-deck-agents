"""The UI glossary: every engine value has an entry (so legends can't drift), lookups fall back safely, legends and
the Glossary page render."""

from __future__ import annotations

import inspect
import re
from typing import get_args

import pytest
import yaml
from streamlit.testing.v1 import AppTest

from rfp_engine import graph
from rfp_engine.agent_1_research.stage_01_intake.schema import ConstraintKind, Requirement
from rfp_engine.agent_1_research.stage_04_evidence import schema as ev
from rfp_engine.agent_1_research.stage_05_value_model.schema import CostLine, ValueLever, ValuePool
from rfp_engine.agent_1_research.stage_06_realism.schema import TargetRealism
from rfp_engine.agent_2_strategy.stage_09_ghost_deck.schema import Archetype
from rfp_engine.agent_2_strategy.stage_10_slides import schema as slides
from rfp_engine.agent_3_qa.stage_12_checks.checks import CHECKS
from rfp_engine.agent_3_qa.stage_13_critique.schema import RubricScore
from rfp_engine.agent_3_qa.stage_14_gate.schema import ROUTING, GateResult, Objection, Owner
from rfp_engine.agent_3_qa.stage_16_finalize.schema import TraceRow
from rfp_engine.core.runstore import ROOT
from rfp_engine.core.schemas.common import ObjectionCategory, Severity, Unit
from rfp_engine.core.schemas.run import AgentName, RunManifest
from rfp_engine.core.stage import KINDS
from rfp_engine.registry import AGENTS
from rfp_engine.revision import diff
from rfp_engine.ui import data, glossary, launcher, shell
from rfp_engine.ui.pages import run_page
from rfp_engine.ui.tabs import tab_1_live


def _lit(model: type, field: str) -> tuple[str, ...]:
    """Values of a Literal field on a pydantic model (unwrapping ``list[Literal[...]]``)."""
    ann = model.model_fields[field].annotation
    args = get_args(ann)
    return get_args(args[0]) if args and get_args(args[0]) else args


ENGINE_VALUES: dict[str, set[str]] = {
    "tier": set(get_args(ev.Tier)),
    "check": {c[0] for c in CHECKS},
    "severity": set(get_args(Severity)),
    "gate": set(_lit(GateResult, "decision")),
    "run_status": set(_lit(RunManifest, "status")) | set(run_page.STATUS_COLOURS) | {"starting", "stalled", "incomplete"},
    "stage_status": set(get_args(data.StageStatus)) | set(tab_1_live.STAGE_BADGES),
    "objection_status": set(_lit(Objection, "status")),
    "raised_by": set(_lit(Objection, "raised_by")),
    "owner": set(get_args(Owner)),
    "route": set(re.findall(r'"(rework_\w+|rebuttals_only)"', inspect.getsource(graph.build_graph))),
    "category": set(get_args(ObjectionCategory)),
    "agent": set(get_args(AgentName)) | set(AGENTS),
    "realism": set(_lit(TargetRealism, "verdict")),
    "source_status": set(_lit(ev.SourceCandidate, "status")),
    "reject_reason": set(get_args(ev.RejectReason)),
    "found_via": set(_lit(ev.SourceCandidate, "found_via")),
    "quote_match": set(_lit(ev.EvidenceItem, "quote_match")),
    "support": set(_lit(ev.EvidenceItem, "support")) | set(_lit(ev.SupportVerdict, "verdict")),
    "constraint_kind": set(get_args(ConstraintKind)),
    "constraint_check": {"pass", "fail", "not checked"},
    "pnl_effect": set(_lit(ValueLever, "pnl_effect")),
    "pool_kind": set(_lit(ValuePool, "kind")),
    "cost_category": set(_lit(CostLine, "category")),
    "scenario": {"low", "base", "high"},
    "coverage": set(_lit(TraceRow, "coverage")),
    "archetype": set(get_args(Archetype)),
    "callout": set(_lit(slides.Callout, "kind")),
    "column_kind": set(_lit(slides.Column, "kind")),
    "chart_type": set(_lit(slides.ChartSpec, "type")),
    "slide_change": set(re.findall(r'"status": "(\w+)"', inspect.getsource(diff))) | {"unchanged", "changed"},
    "revision_diff": {"added", "removed", "modified"},
    "rubric": set(_lit(RubricScore, "criterion")),
    "model_role": set(yaml.safe_load((ROOT / "config.yaml").read_text())["models"]),
    "model_profile": set(launcher.PROFILES),
    "evidence_mode": set(launcher.EVIDENCE_MODES),
    "stage_kind": set(KINDS),
    "unit": set(get_args(Unit)),
    "requirement_category": set(_lit(Requirement, "category")),
}


@pytest.mark.parametrize("group", sorted(ENGINE_VALUES))
def test_every_engine_value_has_an_entry(group: str) -> None:
    values = ENGINE_VALUES[group]
    assert values, f"no engine values found for {group} (test is reading the wrong field)"
    missing = values - set(glossary.GROUPS[group].entries)
    assert not missing, f"glossary group '{group}' has no entry for {sorted(missing)}"


def test_entries_are_short_and_filled() -> None:
    for gname, g in glossary.GROUPS.items():
        assert g.title and g.intro and g.entries, gname
        assert "\n" not in g.intro
        for key, e in g.entries.items():
            assert e.label and e.meaning, f"{gname}.{key}"
            assert "\n" not in e.meaning and len(e.meaning) <= 120, f"{gname}.{key} meaning too long"


def test_category_meanings_name_the_owner_from_routing() -> None:
    for cat, owner in ROUTING.items():
        assert f"Owner: {owner}." in glossary.meaning("category", cat)


def test_id_prefixes_seen_in_real_artifacts_are_explained() -> None:
    """Every id prefix that appears in a recorded run's artifacts has an entry."""
    seen: set[str] = set()
    for run_dir in (ROOT / "runs").glob("*/artifacts"):
        for f in run_dir.glob("*.json"):
            seen |= {m.group(1) for m in re.finditer(r'"((?:EV-K-)|(?:[A-Z]{1,5}-))[A-Z0-9]+(?:-\d+)?"', f.read_text())}
    if not seen:
        pytest.skip("no recorded runs")
    assert seen <= set(glossary.GROUPS["id_prefix"].entries), sorted(seen - set(glossary.GROUPS["id_prefix"].entries))


def test_lookups() -> None:
    assert glossary.label("tier", "T1") == "T1 · Industry body / academic"
    assert glossary.name("objection_status", "fixed") == "Fix planned"
    assert "not yet verified" in glossary.meaning("objection_status", "fixed")
    assert glossary.name("run_status", "completed") == "Run finished"
    assert glossary.name("gate", "force_exit") == "Sent with open issues"
    assert glossary.label("check", "D5:C-03") == "D5:C-03 · Compiled constraints"
    assert glossary.name("id_prefix", "CALC:kpi.K-01.baseline") == "Computed number"
    assert glossary.id_label("EV-K-01") == "Client baseline (T0)"
    assert glossary.id_label("EV-012") == "Evidence item"
    assert glossary.id_label("SL-05") == "Slide"
    assert glossary.id_label("C-01") == "Constraint"
    assert glossary.id_label("zzz") == ""


def test_unknown_keys_fall_back() -> None:
    assert glossary.label("tier", "T9") == "T9"
    assert glossary.name("tier", "T9") == "T9"
    assert glossary.meaning("tier", "T9") == ""
    assert glossary.label("no_such_group", "x") == "x"
    assert glossary.help_text("no_such_group") == ""


def test_help_text() -> None:
    h = glossary.help_text("severity")
    assert h.count("  \n") == 2 and h.startswith("**blocker** Would mislead the client - ")
    assert glossary.help_text("tier", ["T0", "T9"]) == "**T0** Client's own RFP - " + glossary.meaning("tier", "T0")


def _legend_app() -> None:
    from rfp_engine.ui import glossary as g

    g.legend("tier", "severity", "nope", intro="Codes on this tab.", extra=[("Cost so far", "Spend in $ so far.")])


def test_legend_renders_one_closed_expander() -> None:
    at = AppTest.from_function(_legend_app).run()
    assert not at.exception
    assert len(at.expander) == 1
    assert at.expander[0].label == ":material/info: How to read this tab"
    text = "\n".join(m.value for m in at.markdown)
    assert "Codes on this tab." in text
    assert "| `T1` | **Industry body / academic** · " in text
    assert "**Severity**" in text
    assert "| **Cost so far** | Spend in \\$ so far. |" in text


def test_glossary_page_renders_and_filters() -> None:
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    at.switch_page(shell.GLOSSARY_PAGE).run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.title[0].value == "Glossary"
    every = "\n".join(m.value for m in at.markdown)
    assert all(f"#### {g.title}" in every for g in glossary.GROUPS.values())

    at.text_input(key="glossary_filter").input("fix planned").run()
    shown = "\n".join(m.value for m in at.markdown)
    assert "#### Objection status" in shown and "#### Source tier" not in shown

    at.text_input(key="glossary_filter").input("zzzz-nothing").run()
    assert any(c.value == "No term matches that filter." for c in at.caption)
