# Architecture

_Generated from the code by `uv run rfp diagram --write`. Do not edit by hand: a test fails when this is out of date._

Organising rule: **agent → numbered stage**. The stage id (for example `05_value_model`) is the same everywhere: folder name, LangGraph node, event `stage`, artifact prefix (`runs/<id>/artifacts/05_business_case.json`), prompt id and test file.

## 1. Overview

Three agents, sixteen stages. Agent 3 can send the work back (dotted arrows) until the quality gate passes or the round cap is reached.

```mermaid
flowchart LR
    IN(["RFP file<br/>.pdf · .docx · .md · .txt"]):::io
    research["<b>Agent 1 · Research & Analysis</b><br/><br/>01 Intake<br/>02 Constraints<br/>03 Issue tree<br/>04 Evidence<br/>05 Value model<br/>06 Realism"]:::research
    strategy["<b>Agent 2 · Strategy & Storyboarding</b><br/><br/>07 Storyline<br/>08 Solution<br/>09 Ghost deck<br/>10 Slides<br/>11 Render"]:::strategy
    qa["<b>Agent 3 · Engagement Lead & QA</b><br/><br/>12 Checks<br/>13 Critique<br/>14 Gate<br/>15 Respond<br/>16 Finalize"]:::qa
    OUT(["Deck .pptx + .pdf<br/>Evidence register<br/>Traceability matrix<br/>QA report"]):::io
    IN --> research --> strategy --> qa
    qa -->|gate passes, or round cap reached| OUT
    qa -.->|"revise: rework numbers → 05 Value model"| research
    qa -.->|"revise: rework slides → 10 Slides"| strategy
    classDef research fill:#E8EEF7,stroke:#1F3A5F,color:#1F3A5F
    classDef strategy fill:#FDF1E7,stroke:#B5651D,color:#5A3210
    classDef qa fill:#EAF4EC,stroke:#2E6B3A,color:#1E4626
    classDef io fill:#1F3A5F,color:#fff,stroke:#1F3A5F
```

## 2. Control flow (the LangGraph graph)

Read from the compiled graph in [`rfp_engine/graph.py`](../rfp_engine/graph.py). Rounded = `llm` stage · square = `llm+code` · double border = `code` only (kinds are defined in section 4) · dotted arrows = conditional routing (the QA loop).

```mermaid
flowchart TD
    START([RFP in]):::io
    END_([Deck + evidence register + traceability]):::io
    subgraph research["Agent 1 · Research & Analysis"]
        s01_intake["01 Intake"]
        s02_constraints["02 Constraints"]
        s03_issue_tree["03 Issue tree"]
        s04_evidence["04 Evidence"]
        s05_value_model["05 Value model"]
        s06_realism["06 Realism"]
    end
    style research fill:#E8EEF7,stroke:#1F3A5F,color:#1F3A5F
    subgraph strategy["Agent 2 · Strategy & Storyboarding"]
        s07_storyline("07 Storyline")
        s08_solution["08 Solution"]
        s09_ghost_deck("09 Ghost deck")
        s10_slides["10 Slides"]
        s11_render[["11 Render"]]
    end
    style strategy fill:#FDF1E7,stroke:#B5651D,color:#5A3210
    subgraph qa["Agent 3 · Engagement Lead & QA"]
        s12_checks[["12 Checks"]]
        s13_critique("13 Critique")
        s14_gate[["14 Gate"]]
        s15_respond["15 Respond"]
        s16_finalize[["16 Finalize"]]
    end
    style qa fill:#EAF4EC,stroke:#2E6B3A,color:#1E4626
    START --> s01_intake
    s01_intake --> s02_constraints
    s02_constraints --> s03_issue_tree
    s03_issue_tree --> s04_evidence
    s04_evidence --> s05_value_model
    s05_value_model --> s06_realism
    s06_realism --> s07_storyline
    s07_storyline --> s08_solution
    s08_solution -.->|first| s09_ghost_deck
    s08_solution -.->|loop| s10_slides
    s09_ghost_deck --> s10_slides
    s10_slides --> s11_render
    s11_render --> s12_checks
    s12_checks --> s13_critique
    s13_critique --> s14_gate
    s14_gate -.->|revise| s15_respond
    s14_gate -.->|done| s16_finalize
    s15_respond -.->|rework_numbers| s05_value_model
    s15_respond -.->|rework_slides| s10_slides
    s15_respond -.->|rebuttals_only| s12_checks
    s16_finalize --> END_
    classDef io fill:#1F3A5F,color:#fff,stroke:#1F3A5F
```

## 3. Data flow (artifacts each stage reads and writes)

Each stage declares what it reads and writes in its `STAGE = Stage(...)` contract. Revision runs use these declarations to decide which stages can be reused. Cylinders = JSON artifacts in `runs/<id>/artifacts/` · slanted boxes = folders of the run (`deck/`, `exports/`) · dashed arrows = reads of every artifact so far (`*`), QA feedback (the fixes accepted in `14_objections`) and updates to an artifact an earlier stage created.

```mermaid
flowchart LR
    ALL(("all artifacts<br/>so far")):::any
    a_01_extraction[("01_extraction")]
    a_01_intake_report[("01_intake_report")]
    a_02_constraint_review[("02_constraint_review")]
    a_03_issue_tree[("03_issue_tree")]
    a_04_evidence[("04_evidence")]
    a_04_evidence_pack[("04_evidence_pack")]
    a_04_sources[("04_sources")]
    a_05_business_case[("05_business_case")]
    a_05_value_model[("05_value_model")]
    a_06_claims[("06_claims")]
    a_06_realism[("06_realism")]
    a_07_storyline[("07_storyline")]
    a_08_solution[("08_solution")]
    a_09_ghost_deck[("09_ghost_deck")]
    a_10_deck_spec[("10_deck_spec")]
    a_10_slide_warnings[("10_slide_warnings")]
    a_11_render_report[("11_render_report")]
    a_12_checks_round_N[("12_checks_round_N")]
    a_13_critique_ceo_round_N[("13_critique_ceo_round_N")]
    a_13_critique_partner_round_N[("13_critique_partner_round_N")]
    a_14_gate_history[("14_gate_history")]
    a_14_objections[("14_objections")]
    a_16_traceability[("16_traceability")]
    a_deck_[/"deck/ folder"/]
    a_exports_[/"exports/ folder"/]
    a_rfp_text(["RFP text"])
    s_01_intake{{"01 Intake"}}:::research
    a_rfp_text --> s_01_intake
    s_01_intake --> a_01_extraction
    s_01_intake --> a_01_intake_report
    s_02_constraints{{"02 Constraints"}}:::research
    a_01_extraction --> s_02_constraints
    s_02_constraints --> a_02_constraint_review
    s_03_issue_tree{{"03 Issue tree"}}:::research
    a_01_extraction --> s_03_issue_tree
    a_02_constraint_review --> s_03_issue_tree
    s_03_issue_tree --> a_03_issue_tree
    s_04_evidence{{"04 Evidence"}}:::research
    a_03_issue_tree --> s_04_evidence
    a_01_extraction --> s_04_evidence
    s_04_evidence --> a_04_sources
    s_04_evidence --> a_04_evidence
    s_04_evidence --> a_04_evidence_pack
    s_05_value_model{{"05 Value model"}}:::research
    a_01_extraction --> s_05_value_model
    a_03_issue_tree --> s_05_value_model
    a_04_evidence --> s_05_value_model
    a_14_objections -.->|QA feedback| s_05_value_model
    s_05_value_model --> a_05_value_model
    s_05_value_model --> a_05_business_case
    s_06_realism{{"06 Realism"}}:::research
    a_01_extraction --> s_06_realism
    a_04_evidence --> s_06_realism
    a_05_business_case --> s_06_realism
    a_05_value_model --> s_06_realism
    s_06_realism --> a_06_realism
    s_06_realism --> a_06_claims
    s_07_storyline{{"07 Storyline"}}:::strategy
    a_01_extraction --> s_07_storyline
    a_06_realism --> s_07_storyline
    a_05_business_case --> s_07_storyline
    a_03_issue_tree --> s_07_storyline
    a_06_claims --> s_07_storyline
    s_07_storyline --> a_07_storyline
    s_08_solution{{"08 Solution"}}:::strategy
    a_01_extraction --> s_08_solution
    a_05_value_model --> s_08_solution
    a_07_storyline --> s_08_solution
    a_02_constraint_review --> s_08_solution
    a_14_objections -.->|QA feedback| s_08_solution
    s_08_solution --> a_08_solution
    s_09_ghost_deck{{"09 Ghost deck"}}:::strategy
    a_01_extraction --> s_09_ghost_deck
    a_07_storyline --> s_09_ghost_deck
    a_08_solution --> s_09_ghost_deck
    a_06_realism --> s_09_ghost_deck
    s_09_ghost_deck --> a_09_ghost_deck
    s_10_slides{{"10 Slides"}}:::strategy
    a_09_ghost_deck --> s_10_slides
    a_07_storyline --> s_10_slides
    a_06_claims --> s_10_slides
    a_04_evidence --> s_10_slides
    a_05_business_case --> s_10_slides
    a_06_realism --> s_10_slides
    a_08_solution --> s_10_slides
    a_14_objections -.->|QA feedback| s_10_slides
    s_10_slides --> a_10_deck_spec
    s_10_slides --> a_10_slide_warnings
    s_11_render{{"11 Render"}}:::strategy
    a_10_deck_spec --> s_11_render
    s_11_render --> a_11_render_report
    s_11_render --> a_deck_
    s_12_checks{{"12 Checks"}}:::qa
    ALL -.-> s_12_checks
    s_12_checks --> a_12_checks_round_N
    s_13_critique{{"13 Critique"}}:::qa
    a_10_deck_spec --> s_13_critique
    a_12_checks_round_N --> s_13_critique
    a_14_objections --> s_13_critique
    ALL -.-> s_13_critique
    s_13_critique --> a_13_critique_partner_round_N
    s_13_critique --> a_13_critique_ceo_round_N
    s_14_gate{{"14 Gate"}}:::qa
    a_12_checks_round_N --> s_14_gate
    a_13_critique_partner_round_N --> s_14_gate
    a_13_critique_ceo_round_N --> s_14_gate
    a_14_objections --> s_14_gate
    s_14_gate --> a_14_gate_history
    s_14_gate --> a_14_objections
    s_15_respond{{"15 Respond"}}:::qa
    a_14_objections --> s_15_respond
    a_10_deck_spec --> s_15_respond
    ALL -.-> s_15_respond
    s_15_respond -.->|updates| a_14_objections
    s_16_finalize{{"16 Finalize"}}:::qa
    ALL -.-> s_16_finalize
    s_16_finalize --> a_16_traceability
    s_16_finalize --> a_exports_
    s_16_finalize -.->|updates| a_10_deck_spec
    s_16_finalize -.->|updates| a_14_objections
    classDef research fill:#E8EEF7,stroke:#1F3A5F,color:#1F3A5F
    classDef strategy fill:#FDF1E7,stroke:#B5651D,color:#5A3210
    classDef qa fill:#EAF4EC,stroke:#2E6B3A,color:#1E4626
    classDef any fill:#F4F4F4,stroke:#888,color:#333,stroke-dasharray: 4 3
```

## 4. Stage contracts

One folder per stage: `stage.py` (header, contract, `run()`), `schema.py` (what the stage outputs) and `prompt*.md` (its prompts), plus helper modules. Each artifact name in Reads and Writes links to the schema class that defines it (a plain-dict artifact or a run folder links to the code that writes it). Kind (from `KINDS` in [`core/stage.py`](../rfp_engine/core/stage.py)): `llm` = the LLM writes the output; code only validates it (schema, ids, counts) and asks once for a repair · `llm+code` = the LLM proposes; code also computes, verifies or corrects part of the output itself · `code` = no LLM.

| Stage | Agent | What it does | Why it exists | Reads | Writes | Kind | Files |
|---|---|---|---|---|---|---|---|
| [`01_intake`](../rfp_engine/agent_1_research/stage_01_intake/) | Agent 1 | Reads the RFP and has the LLM extract the client profile, KPIs, constraints, scope areas, requirements and the deliverable spec, each with a verbatim quote. | Everything downstream is built on the client's own words: turns any RFP into KPIs, constraints, scope and deliverable, each with a verbatim quote code re-finds in the RFP (grounding, no hallucinated requirements). | RFP text | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction"), [`01_intake_report`](../rfp_engine/agent_1_research/stage_01_intake/extract.py#L160 "def build_intake_report") | llm+code | [stage.py](../rfp_engine/agent_1_research/stage_01_intake/stage.py) · [schema.py](../rfp_engine/agent_1_research/stage_01_intake/schema.py) · [prompt.md](../rfp_engine/agent_1_research/stage_01_intake/prompt.md) · [prompt_revise.md](../rfp_engine/agent_1_research/stage_01_intake/prompt_revise.md) |
| [`02_constraints`](../rfp_engine/agent_1_research/stage_02_constraints/) | Agent 1 | Reviews the client's constraints for conflicts and ambiguities and lists the assumptions we will make. | Blocks scope creep and overpromising: RFP limits (budget cap, deadline, excluded solutions, must-not-degrade metrics) become typed rules code can check, and conflicts or ambiguities are flagged instead of silently resolved. | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction") (constraints, client, kpis, scope_areas, deliverable, open_questions) | [`02_constraint_review`](../rfp_engine/agent_1_research/stage_02_constraints/schema.py#L16 "class ConstraintReview") | llm+code | [stage.py](../rfp_engine/agent_1_research/stage_02_constraints/stage.py) · [schema.py](../rfp_engine/agent_1_research/stage_02_constraints/schema.py) · [prompt.md](../rfp_engine/agent_1_research/stage_02_constraints/prompt.md) |
| [`03_issue_tree`](../rfp_engine/agent_1_research/stage_03_issue_tree/) | Agent 1 | Builds the KPI driver tree, a MECE issue tree, root-cause hypotheses and the research questions that drive the evidence search. | Frames the problem like consultants do: why each KPI is off target (root-cause hypotheses) and which research questions the evidence must answer. | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction") (client, kpis, scope_areas), [`02_constraint_review`](../rfp_engine/agent_1_research/stage_02_constraints/schema.py#L16 "class ConstraintReview") | [`03_issue_tree`](../rfp_engine/agent_1_research/stage_03_issue_tree/schema.py#L41 "class IssueTree") | llm+code | [stage.py](../rfp_engine/agent_1_research/stage_03_issue_tree/stage.py) · [schema.py](../rfp_engine/agent_1_research/stage_03_issue_tree/schema.py) · [prompt.md](../rfp_engine/agent_1_research/stage_03_issue_tree/prompt.md) |
| [`04_evidence`](../rfp_engine/agent_1_research/stage_04_evidence/) | Agent 1 | Answers each research question with sources from the web: search, snapshot, screen, extract benchmark figures and verify that each quote and number really is in the source. | Grounding: builds the Evidence Register of sources kept AND rejected (with reasons), verifies every quote in a saved snapshot, grades source quality T0-T4, and freezes the pack so runs are reproducible. | [`03_issue_tree`](../rfp_engine/agent_1_research/stage_03_issue_tree/schema.py#L41 "class IssueTree") (research_questions), [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction") (kpis) | [`04_sources`](../rfp_engine/agent_1_research/stage_04_evidence/schema.py#L73 "class SourceCandidate"), [`04_evidence`](../rfp_engine/agent_1_research/stage_04_evidence/schema.py#L92 "class EvidenceItem"), [`04_evidence_pack`](../rfp_engine/agent_1_research/stage_04_evidence/pipeline.py#L443 "def _write_outputs") | llm+code | [stage.py](../rfp_engine/agent_1_research/stage_04_evidence/stage.py) · [schema.py](../rfp_engine/agent_1_research/stage_04_evidence/schema.py) · [prompt_search.md](../rfp_engine/agent_1_research/stage_04_evidence/prompt_search.md) · [prompt_screen.md](../rfp_engine/agent_1_research/stage_04_evidence/prompt_screen.md) · [prompt_extract.md](../rfp_engine/agent_1_research/stage_04_evidence/prompt_extract.md) · [prompt_judge.md](../rfp_engine/agent_1_research/stage_04_evidence/prompt_judge.md) |
| [`05_value_model`](../rfp_engine/agent_1_research/stage_05_value_model/) | Agent 1 | The LLM proposes value pools, levers and cost lines; the pure-Python value engine (engine.py) then computes the business case (run-rate, cumulative benefit, ROI, payback) without double counting. | An evidence-backed business case with no invented numbers: the LLM proposes value levers, pure Python computes benefits, cost vs budget cap, ROI and payback. | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction"), [`03_issue_tree`](../rfp_engine/agent_1_research/stage_03_issue_tree/schema.py#L41 "class IssueTree"), [`04_evidence`](../rfp_engine/agent_1_research/stage_04_evidence/schema.py#L92 "class EvidenceItem"), QA feedback | [`05_value_model`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L58 "class ValueModelDraft"), [`05_business_case`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L75 "class BusinessCase") | llm+code | [stage.py](../rfp_engine/agent_1_research/stage_05_value_model/stage.py) · [schema.py](../rfp_engine/agent_1_research/stage_05_value_model/schema.py) · [prompt.md](../rfp_engine/agent_1_research/stage_05_value_model/prompt.md) |
| [`06_realism`](../rfp_engine/agent_1_research/stage_06_realism/) | Agent 1 | Judges whether each client KPI target is realistic given the evidence and the business case, and derives the claims the deck may make (claims.py), each linked to its evidence. | Honesty: the brief asks for "an honest view of which targets are realistic" - each KPI target is judged against what evidence supports, with a recommended re-based target, and the deck's allowed claims are fixed. | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction") (kpis), [`04_evidence`](../rfp_engine/agent_1_research/stage_04_evidence/schema.py#L92 "class EvidenceItem"), [`05_business_case`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L75 "class BusinessCase"), [`05_value_model`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L58 "class ValueModelDraft") | [`06_realism`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L14 "class RealismDrafts"), [`06_claims`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L30 "class Claim") | llm+code | [stage.py](../rfp_engine/agent_1_research/stage_06_realism/stage.py) · [schema.py](../rfp_engine/agent_1_research/stage_06_realism/schema.py) · [prompt.md](../rfp_engine/agent_1_research/stage_06_realism/prompt.md) |
| [`07_storyline`](../rfp_engine/agent_2_strategy/stage_07_storyline/) | Agent 2 | Writes the storyline: situation, complication, question, answer, the governing thought and 3-5 key lines (pyramid principle), citing claim ids. | An executive deck needs one clear message: situation, complication, answer and 3-5 key lines (pyramid principle). | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction"), [`06_realism`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L14 "class RealismDrafts"), [`05_business_case`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L75 "class BusinessCase"), [`03_issue_tree`](../rfp_engine/agent_1_research/stage_03_issue_tree/schema.py#L41 "class IssueTree"), [`06_claims`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L30 "class Claim") | [`07_storyline`](../rfp_engine/agent_2_strategy/stage_07_storyline/schema.py#L16 "class Storyline") | llm | [stage.py](../rfp_engine/agent_2_strategy/stage_07_storyline/stage.py) · [schema.py](../rfp_engine/agent_2_strategy/stage_07_storyline/schema.py) · [prompt.md](../rfp_engine/agent_2_strategy/stage_07_storyline/prompt.md) |
| [`08_solution`](../rfp_engine/agent_2_strategy/stage_08_solution/) | Agent 2 | Designs the solution: initiatives per scope area, quick wins inside the time-to-value window, what we will not do, risks and roadmap notes. | The "what we will do": initiatives per scope area, quick wins inside the time-to-value window, roadmap and risks - each mapped to a requirement (no scope creep). | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction"), [`05_value_model`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L58 "class ValueModelDraft"), [`07_storyline`](../rfp_engine/agent_2_strategy/stage_07_storyline/schema.py#L16 "class Storyline"), [`02_constraint_review`](../rfp_engine/agent_1_research/stage_02_constraints/schema.py#L16 "class ConstraintReview"), QA feedback | [`08_solution`](../rfp_engine/agent_2_strategy/stage_08_solution/schema.py#L44 "class SolutionPlan") | llm+code | [stage.py](../rfp_engine/agent_2_strategy/stage_08_solution/stage.py) · [schema.py](../rfp_engine/agent_2_strategy/stage_08_solution/schema.py) · [prompt.md](../rfp_engine/agent_2_strategy/stage_08_solution/prompt.md) |
| [`09_ghost_deck`](../rfp_engine/agent_2_strategy/stage_09_ghost_deck/) | Agent 2 | Plans the deck as action titles only (one full-sentence message per slide), with slide count and sections taken from the client's deliverable spec. | Consulting practice: agree the slide titles as a story before writing slides, and fix the slide count the RFP asked for. | [`01_extraction`](../rfp_engine/agent_1_research/stage_01_intake/schema.py#L158 "class RFPExtraction") (deliverable), [`07_storyline`](../rfp_engine/agent_2_strategy/stage_07_storyline/schema.py#L16 "class Storyline"), [`08_solution`](../rfp_engine/agent_2_strategy/stage_08_solution/schema.py#L44 "class SolutionPlan"), [`06_realism`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L14 "class RealismDrafts") | [`09_ghost_deck`](../rfp_engine/agent_2_strategy/stage_09_ghost_deck/schema.py#L35 "class GhostDeck") | llm | [stage.py](../rfp_engine/agent_2_strategy/stage_09_ghost_deck/stage.py) · [schema.py](../rfp_engine/agent_2_strategy/stage_09_ghost_deck/schema.py) · [prompt.md](../rfp_engine/agent_2_strategy/stage_09_ghost_deck/prompt.md) |
| [`10_slides`](../rfp_engine/agent_2_strategy/stage_10_slides/) | Agent 2 | Writes the full slide specs from the ghost deck, a few slides per LLM call, in parallel. | The deliverable's content, two columns per slide, where every number must point to its source (evidence, RFP figure or a CALC reference) - this is where traceability is built in. | [`09_ghost_deck`](../rfp_engine/agent_2_strategy/stage_09_ghost_deck/schema.py#L35 "class GhostDeck"), [`07_storyline`](../rfp_engine/agent_2_strategy/stage_07_storyline/schema.py#L16 "class Storyline"), [`06_claims`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L30 "class Claim"), [`04_evidence`](../rfp_engine/agent_1_research/stage_04_evidence/schema.py#L92 "class EvidenceItem"), [`05_business_case`](../rfp_engine/agent_1_research/stage_05_value_model/schema.py#L75 "class BusinessCase"), [`06_realism`](../rfp_engine/agent_1_research/stage_06_realism/schema.py#L14 "class RealismDrafts"), [`08_solution`](../rfp_engine/agent_2_strategy/stage_08_solution/schema.py#L44 "class SolutionPlan"), QA feedback | [`10_deck_spec`](../rfp_engine/agent_2_strategy/stage_10_slides/schema.py#L84 "class DeckSpec"), [`10_slide_warnings`](../rfp_engine/agent_2_strategy/stage_10_slides/slides.py#L439 "def build_slides") | llm+code | [stage.py](../rfp_engine/agent_2_strategy/stage_10_slides/stage.py) · [schema.py](../rfp_engine/agent_2_strategy/stage_10_slides/schema.py) · [prompt.md](../rfp_engine/agent_2_strategy/stage_10_slides/prompt.md) |
| [`11_render`](../rfp_engine/agent_2_strategy/stage_11_render/) | Agent 2 | Draws the deck spec as a 16:9 PowerPoint file with python-pptx, then converts it to PDF and slide thumbnails and reports any layout problems. | Produces the actual 16:9 PowerPoint (plus PDF and thumbnails) the brief asks for, deterministically from the slide specs. | [`10_deck_spec`](../rfp_engine/agent_2_strategy/stage_10_slides/schema.py#L84 "class DeckSpec") | [`11_render_report`](../rfp_engine/agent_2_strategy/stage_11_render/schema.py#L12 "class RenderResult"), [`deck/`](../rfp_engine/agent_2_strategy/stage_11_render/renderer.py#L92 "def render_deck") | code | [stage.py](../rfp_engine/agent_2_strategy/stage_11_render/stage.py) · [schema.py](../rfp_engine/agent_2_strategy/stage_11_render/schema.py) |
| [`12_checks`](../rfp_engine/agent_3_qa/stage_12_checks/) | Agent 3 | Runs the deterministic quality checks D1-D12 on everything produced so far (ids resolve, quotes match, numbers are bound to sources, constraints respected, no double counting, ...). | The hard quality gate and guardrails: 12 code checks (ids, quotes, number binding, recompute, constraints, double counting, grounding, coverage, scope, format, source quality, overpromising) that an LLM cannot talk its way past. | all artifacts | [`12_checks_round_N`](../rfp_engine/agent_3_qa/stage_12_checks/schema.py#L10 "class CheckResult") | code | [stage.py](../rfp_engine/agent_3_qa/stage_12_checks/stage.py) · [schema.py](../rfp_engine/agent_3_qa/stage_12_checks/schema.py) |
| [`13_critique`](../rfp_engine/agent_3_qa/stage_13_critique/) | Agent 3 | Two critic personas (Partner and CEO), on a different model family from the authors, review the finished deck and score it against a rubric, raising objections with the fix they require. | The brief's critique loop: a different AI family reviews as Partner (rigour) and as the client CEO (would I sign?), returning scores and typed objections - avoids a model grading its own work. | [`10_deck_spec`](../rfp_engine/agent_2_strategy/stage_10_slides/schema.py#L84 "class DeckSpec"), [`12_checks_round_N`](../rfp_engine/agent_3_qa/stage_12_checks/schema.py#L10 "class CheckResult"), [`14_objections`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L34 "class Objection"), all artifacts | [`13_critique_partner_round_N`](../rfp_engine/agent_3_qa/stage_13_critique/schema.py#L36 "class Critique"), [`13_critique_ceo_round_N`](../rfp_engine/agent_3_qa/stage_13_critique/schema.py#L36 "class Critique") | llm | [stage.py](../rfp_engine/agent_3_qa/stage_13_critique/stage.py) · [schema.py](../rfp_engine/agent_3_qa/stage_13_critique/schema.py) · [prompt_partner.md](../rfp_engine/agent_3_qa/stage_13_critique/prompt_partner.md) · [prompt_ceo.md](../rfp_engine/agent_3_qa/stage_13_critique/prompt_ceo.md) |
| [`14_gate`](../rfp_engine/agent_3_qa/stage_14_gate/) | Agent 3 | Turns failed checks and critic objections into the objection ledger (objections.py) and decides: pass, revise (and which stage must rework) or force exit when the round cap is reached. | Quality gate decision in code: pass, revise (send objections to the stage that owns them) or force_exit at the round cap - never an LLM opinion. | [`12_checks_round_N`](../rfp_engine/agent_3_qa/stage_12_checks/schema.py#L10 "class CheckResult"), [`13_critique_partner_round_N`](../rfp_engine/agent_3_qa/stage_13_critique/schema.py#L36 "class Critique"), [`13_critique_ceo_round_N`](../rfp_engine/agent_3_qa/stage_13_critique/schema.py#L36 "class Critique"), [`14_objections`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L34 "class Objection") | [`14_gate_history`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L50 "class GateResult"), [`14_objections`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L34 "class Objection") | code | [stage.py](../rfp_engine/agent_3_qa/stage_14_gate/stage.py) · [schema.py](../rfp_engine/agent_3_qa/stage_14_gate/schema.py) |
| [`15_respond`](../rfp_engine/agent_3_qa/stage_15_respond/) | Agent 3 | The authors answer each open blocker or major objection: accept it (status "fixed": the fix is made by the rework in the next round) or rebut it, citing verifiable ids. | How the agents challenge each other: the authors must fix each objection or rebut it with evidence; failed code checks cannot be rebutted. | [`14_objections`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L34 "class Objection"), [`10_deck_spec`](../rfp_engine/agent_2_strategy/stage_10_slides/schema.py#L84 "class DeckSpec"), all artifacts | updates [`14_objections`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L34 "class Objection") | llm+code | [stage.py](../rfp_engine/agent_3_qa/stage_15_respond/stage.py) · [schema.py](../rfp_engine/agent_3_qa/stage_15_respond/schema.py) · [prompt.md](../rfp_engine/agent_3_qa/stage_15_respond/prompt.md) |
| [`16_finalize`](../rfp_engine/agent_3_qa/stage_16_finalize/) | Agent 3 | Builds the traceability matrix (requirement -> lever / initiative -> claim -> evidence -> slide) and the CSV exports. | Traceability (requirement -> claim -> evidence -> slide), CSV exports, and an "Open issues" slide when the gate did not pass - problems are disclosed, never shipped silently. | all artifacts | [`16_traceability`](../rfp_engine/agent_3_qa/stage_16_finalize/schema.py#L23 "class TraceabilityMatrix"), [`exports/`](../rfp_engine/agent_3_qa/stage_16_finalize/traceability.py "module traceability"); updates [`10_deck_spec`](../rfp_engine/agent_2_strategy/stage_10_slides/schema.py#L84 "class DeckSpec"), [`14_objections`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py#L34 "class Objection") | code | [stage.py](../rfp_engine/agent_3_qa/stage_16_finalize/stage.py) · [schema.py](../rfp_engine/agent_3_qa/stage_16_finalize/schema.py) |
