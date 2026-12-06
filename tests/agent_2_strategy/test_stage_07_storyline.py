"""Stage 07 Storyline: the storyline validator (3-5 key lines, each citing a known claim id)."""

from __future__ import annotations

import bundle_factory as bf

from rfp_engine.agent_2_strategy.stage_07_storyline.schema import KeyLine
from rfp_engine.agent_2_strategy.stage_07_storyline.storyline import validate_storyline


def test_three_key_lines_citing_known_claims_pass():
    b = bf.build_bundle()
    claim_ids = {c.id for c in b.claims}
    story = b.storyline.model_copy(update={"key_lines": [KeyLine(message=f"line {i}", claim_ids=[cid])
                                                         for i, cid in enumerate(sorted(claim_ids)[:3])]})
    assert validate_storyline(story, claim_ids) == []


def test_too_few_key_lines_and_unknown_claims_are_reported():
    b = bf.build_bundle()
    claim_ids = {c.id for c in b.claims}
    assert validate_storyline(b.storyline, claim_ids) == ["key_lines: 1 given, need 3-5"]
    story = b.storyline.model_copy(update={"key_lines": [KeyLine(message="a", claim_ids=["CL-001"]),
                                                         KeyLine(message="b", claim_ids=["CL-999"]),
                                                         KeyLine(message="c", claim_ids=[])]})
    errors = validate_storyline(story, claim_ids)
    assert any("unknown claim ids ['CL-999']" in e for e in errors)
    assert sum("cite at least one claim id" in e for e in errors) == 2
