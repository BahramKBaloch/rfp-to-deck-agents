"""Stage 16 helper: the "Open issues" slide added when the QA loop stops with objections still open.

Unresolved objections are shown to the client, never hidden.
"""

from __future__ import annotations

import re

from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, Callout, Column, SlideSpec
from rfp_engine.agent_3_qa.stage_12_checks.index import LEDGER_SECTION
from rfp_engine.agent_3_qa.stage_14_gate.schema import Objection


def _clip(text: str, limit: int) -> str:
    """First sentence if it fits, else cut at a word boundary with an ellipsis - never mid-word."""
    text = " ".join(text.split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    if m and len(m.group(1)) <= limit:
        return m.group(1)
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


_DEFECT = re.compile(r"\b(still|but|however|yet|not|no(?=\s)|missing|lacks?|without|cannot|unclear|exceeds?|remains?)\b", re.IGNORECASE)


def _remaining_defect(finding: str) -> str:
    """Critics sometimes acknowledge a partial fix before naming what is still wrong; lead with the defect."""
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z'\"(])", finding.strip())
    for i, sentence in enumerate(sentences):
        if _DEFECT.search(sentence):
            return " ".join(sentences[i:])
    return finding


def open_issues_slide(open_objs: list[Objection], order: int) -> SlideSpec:
    """Transparency slide when the QA loop hits its cap: unresolved objections are shown, never hidden."""
    def b(o: Objection) -> Bullet:
        finding = _remaining_defect(re.sub(r"^(Not resolved|Source quality|Number binding)\s*:\s*", "", o.finding.strip()))
        where = f"{o.target_id}: " if o.target_id and o.target_id != "DECK" and not finding.startswith(o.target_id) else ""
        prefix = f"[{o.severity}] {where}"
        return Bullet(text=prefix + _clip(finding, 175 - len(prefix)), claim_ids=[], numbers=[])  # D10 budget: 180 chars

    blockers = [o for o in open_objs if o.severity == "blocker"]
    majors = [o for o in open_objs if o.severity != "blocker"]
    return SlideSpec(
        id=f"SL-{order:02d}", order=order, archetype="two_text", section=LEDGER_SECTION,
        action_title="Open issues our internal review could not close, which we will resolve with you in the diagnostic",
        left=Column(kind="bullets", heading="Blocking issues", bullets=[b(o) for o in blockers[:5]] or [Bullet(text="None", claim_ids=[], numbers=[])],
                    chart=None, table=None, cards=[]),
        right=Column(kind="bullets", heading="Major issues", bullets=[b(o) for o in majors[:5]] or [Bullet(text="None", claim_ids=[], numbers=[])],
                     chart=None, table=None, cards=[]),
        callouts=[Callout(kind="data_gap", text="Raised by the Engagement Lead & QA review; carried forward rather than hidden")],
        footnote="Source: internal QA objection ledger", evidence_ids=[], claim_ids=[], requirement_ids=[],
        speaker_notes="\n".join(f"{o.id} ({o.raised_by}, {o.category}): {o.finding} | fix: {o.required_fix}" for o in open_objs),
    )
