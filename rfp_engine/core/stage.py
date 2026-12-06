"""The Stage contract: who owns a stage, what it reads and writes, and which prompts it uses.

Every ``stage_NN_*/stage.py`` declares one ``STAGE = Stage(...)``; ``rfp_engine/registry.py`` lists them in order.
"""

from __future__ import annotations

from dataclasses import dataclass

# What a stage's ``kind`` means (one vocabulary for code, docs and diagrams):
KINDS = {
    "llm": "the LLM writes the output; code only validates it (schema, ids, counts) and asks once for a repair",
    "llm+code": "the LLM proposes; code also computes, verifies or corrects part of the output itself",
    "code": "no LLM",
}


@dataclass(frozen=True)
class Stage:
    """One stage's contract: its owner agent, what it reads and writes, and the prompts it uses."""

    id: str  # "05_value_model": LangGraph node name, event stage, artifact prefix
    number: int  # 5
    agent: str  # research | strategy | qa
    title: str  # "Value model"
    kind: str  # see KINDS above
    # What the stage reads: "<artifact>" or "<artifact>.<field>", plus three special names:
    # "rfp_text" (the RFP), "feedback" (the QA objections it must fix), "*" (every artifact produced so far).
    reads: tuple[str, ...]
    # Artifacts this stage creates (runs/<id>/artifacts/<name>.json, prefixed with this stage's id). A name ending in "/"
    # is a folder of the run instead (deck/, exports/).
    writes: tuple[str, ...]
    # Artifacts an earlier stage created that this stage updates (e.g. 15_respond updates 14_objections).
    rewrites: tuple[str, ...] = ()
    prompts: tuple[str, ...] = ()  # prompt ids, e.g. "04_evidence.search"
    cacheable: bool = True  # may be reused from the parent run in a revision

    @property
    def label(self) -> str:
        """Display name with the stage number, e.g. "05 Value model"."""
        return f"{self.number:02d} {self.title}"
