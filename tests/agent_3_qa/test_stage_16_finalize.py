"""Stage 16 Finalize: the traceability matrix, the evidence register and the code-built Open issues slide."""

from __future__ import annotations

import csv

from bundle_factory import slide

from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection
from rfp_engine.agent_3_qa.stage_16_finalize.open_issues import _clip, _remaining_defect, open_issues_slide
from rfp_engine.agent_3_qa.stage_16_finalize.traceability import build_traceability, evidence_register_csv, to_csv

# --------------------------------------------------------------------------- traceability


def test_traceability_rows_and_csv(b, tmp_path):
    m = build_traceability(b)
    rows = {r.requirement_id: r for r in m.rows}
    assert rows["R-01"].coverage == "covered"
    assert {"LV-01", "LV-02"} <= set(rows["R-01"].lever_ids) and "IN-01" in rows["R-01"].initiative_ids
    assert "EV-001" in rows["R-01"].evidence_ids and "SL-03" in rows["R-01"].slide_ids
    assert m.unbound_numbers == [] and m.uncovered_requirements == []
    to_csv(m, tmp_path / "t.csv")
    lines = list(csv.DictReader((tmp_path / "t.csv").open()))
    assert len(lines) == 4 and lines[0]["requirement_id"] == "R-01"


def test_traceability_reports_gaps_orphans_and_unbound(b):
    b.extraction.requirements[0].must_have = True
    b.extraction.requirements.append(b.extraction.requirements[1].model_copy(update={"id": "R-09", "text": "Something unaddressed"}))
    slide(b, "SL-07").right.bullets.append(Bullet(text="Upside of $77.7M", claim_ids=[], numbers=[]))
    slide(b, "SL-01").claim_ids = ["CL-004"]
    slide(b, "SL-01").requirement_ids = []
    m = build_traceability(b)
    assert {r.requirement_id: r.coverage for r in m.rows}["R-09"] == "gap"
    assert m.uncovered_requirements == ["R-09"]
    assert any("$77.7M" in u for u in m.unbound_numbers)
    assert "CL-004" not in m.orphan_claims  # also shown on SL-03, which traces to R-01


def test_evidence_register_includes_rejected_sources(b, tmp_path):
    path = tmp_path / "reg.csv"
    evidence_register_csv(b.sources, b.evidence, path)
    rows = list(csv.DictReader(path.open()))
    assert {r["evidence_id"] for r in rows} == {"EV-001", "EV-002", "EV-003", ""}
    rejected = next(r for r in rows if r["source_id"] == "SRC-004")
    assert rejected["status"] == "rejected" and rejected["reject_reasons"] == "off_topic"


def _obj(finding: str, severity: str = "major", target: str = "SL-10") -> Objection:
    fields = Objection.model_fields
    base = {k: None for k in fields}
    base.update(id="OBJ-02-01", round=2, raised_by="partner", category="logic", severity=severity, target_id=target,
                finding=finding, check_used="x", required_fix="y", owner="strategy", status="open",
                response="", response_evidence_ids=[])
    return Objection.model_validate({k: v for k, v in base.items() if v is not None or fields[k].is_required() is False})


def test_acknowledgement_is_dropped_and_defect_kept():
    f = "SL-10 now defines net ROI correctly and discloses staff time. But the headline ROI still includes assumed pools."
    assert _remaining_defect(f) == "But the headline ROI still includes assumed pools."


def test_clip_never_cuts_mid_word():
    out = _clip("word " * 80, 60)
    assert out.endswith("…") and len(out) <= 61 and not out[:-1].endswith(" ")


def test_open_issue_bullets_fit_the_text_budget():
    s = open_issues_slide([_obj("Not resolved: " + "the model still double counts the promo pool " * 10, "blocker")], order=15)
    assert all(len(b.text) <= 180 for b in s.left.bullets)
    assert s.left.bullets[0].text.startswith("[blocker] SL-10: the model still")
