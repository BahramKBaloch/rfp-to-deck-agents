# Glossary

Plain-English meanings of the terms used in the code and docs, in alphabetical order. The stage that owns each
idea is given as its stage id (for example `05_value_model`).

**Agent** — one of three roles that own the stages: Agent 1 Research & Analysis (stages 01–06), Agent 2 Strategy &
Storyboarding (07–11), Agent 3 Engagement Lead & QA (12–16). An agent is a group of stages with its own prompts and
models, not a free-running chatbot.

**Artifact** — a typed JSON hand-off written by a stage to `runs/<run_id>/artifacts/<NN>_<name>.json`. The
prefix is the id of the stage that creates it, e.g. `05_business_case.json`. A later stage may update it: its contract
lists it under `rewrites` (`15_respond` and `16_finalize` update `14_objections`; `16_finalize` can update
`10_deck_spec`). `deck/` and `exports/` are folders of the run, not artifacts.

**Blocking** — a check or objection that stops the gate from passing: severity `blocker` or `major`. A `minor` one
never blocks. So a "blocking check" is any D-check of severity blocker or major that failed (D12, for example, is
only major for hard guarantees and minor otherwise).

**Business case** — the numbers the deck rests on: benefit per year, cumulative benefit, costs, ROI and payback,
each as low / base / high. Computed by the value engine in `05_value_model`, never written by an LLM.

**CALC ref** — a reference to a number the value engine computed, written `CALC:<path>`, e.g.
`CALC:business_case.roi_horizon.base`. It is the only way a computed number may reach a slide; the checks
(D3, D4) look it up again and compare. See `stage_05_value_model/calc_refs.py`.

**Check (D1–D12)** — a deterministic test written in code, run in `12_checks` (ids resolve, quotes found, numbers
bound, constraints respected, no double counting, …). Each result has a severity; a failed *blocking* check (blocker or
major) stops the gate from passing and cannot be argued away. The constraint rules behind D5 are in
`stage_12_checks/constraint_rules.py`.

**Claim** — a statement the deck may make (e.g. "on-shelf availability can rise 2–4 pts"), with the evidence
ids that support it or an explicit "assumption" flag. Derived in `06_realism`; slides and the storyline cite
claim ids (`CL-001`).

**Constraint** — a client rule from the RFP, typed so code can enforce it: `budget_cap`, `time_to_value`,
`excluded_solution`, `must_not_degrade`, `accounting_rule`, `data_condition` or `other`. Checked as D5.

**Critique / critic** — stage `13_critique`: two LLM personas (Partner and client CEO) on a different model family
from the authors. Each scores the deck on a 1–5 rubric and raises objections.

**Event agent** — the `agent` field of a run event (`events.jsonl`) is who speaks: the agent that owns the event's
stage in `registry.py` (`research`, `strategy` or `qa`), or `system` for run-level events. On `objection_resolved` it is
the agent that answers the objection (the owner's agent, see *Owner → route*). Runs recorded before this rule may
also show `value` or `render`.

**Evidence item** — one benchmark figure from a public source, with a verbatim quote that code has found in the
stored snapshot of the page, a tier and a support verdict. Ids look like `EV-001`. Built in `04_evidence`.

**Evidence pack** — the frozen result of `04_evidence` for one run (all sources considered, accepted and rejected,
plus snapshots), saved with an id like `pack-26b68a17fbd0`. Pass `--pack <id>` to reuse it; revisions reuse it
automatically. It makes runs repeatable.

**Evidence register** — the list of every source considered, kept or rejected, with the reason. Exported as
`exports/evidence_register.csv`.

**force_exit** — the gate's third decision: the deck still fails but the round cap is reached, so the run stops
reworking and finishes. Unresolved items go onto the open issues slide.

**Gate** — stage `14_gate`, code only. Decides `pass` (all blocking checks pass, no open blocker or major objection,
lowest rubric score ≥ 3.5), `revise` (send the work back) or `force_exit`.

**Ghost deck** — the deck planned as action titles only, one full-sentence message per slide, before any slide is
written. Read top to bottom it should tell the whole story. Built in `09_ghost_deck`.

**Issue tree** — the problem broken into non-overlapping branches (KPI drivers, root-cause hypotheses), ending in
the research questions the evidence search answers. Built in `03_issue_tree`.

**Kind (of a stage)** — `llm`: the LLM writes the output and code only validates it and asks once for a repair ·
`llm+code`: code also computes, verifies or corrects part of the output itself (the value engine, quote checks,
number binding, …) · `code`: no LLM. Defined in `core/stage.py` (`KINDS`).

**Lever** — one way to create value, e.g. "better demand forecasting cuts waste". It acts on one value pool, with
an impact range (low / base / high), a start month and the evidence behind it. Proposed by the LLM in
`05_value_model`, sized by code. Ids look like `LV-01`.

**NumberRef** — every number on a slide is stored as a NumberRef: the value, its unit, how it is displayed and its
source (an evidence id `EV-…`, a client KPI or constraint `K-…` / `C-…`, a `CALC:` ref or an `ASSUMPTION:`).
Check D3 fails when a number on a slide has no NumberRef. Defined in `core/schemas/common.py`.

**Objection** — a typed complaint about the deck: category, severity (`blocker`, `major`, `minor`), the id it
targets, the finding and the fix required. Raised by the critics or created from a failed check, kept in the
objection ledger (`14_objections`), given an *owner* from its category and a *status* (see the next two entries).

**Objection status** — where an objection stands in `14_objections`:
`open` (raised, not yet answered) · `fixed` (the authors **accepted** it and a fix is **planned**: the rework happens
in the next round, and the next round's checks and critics verify it; an objection the responder skipped, or a rebuttal
without a verifiable citation, also becomes `fixed`) · `rebutted` (the authors argued it is wrong, citing ids) ·
`rebuttal_rejected` (a critic raised the same objection again, so the rebuttal no longer stands and it counts as open) ·
`waived` (allowed by the schema; no stage sets it today) · `carried_to_open_issues` (still open when the round cap was reached; listed on the
"Open issues" slide by `16_finalize`).

**Owner → route** — each objection's `owner` comes from its category (`ROUTING` in `stage_14_gate/schema.py`):
`research` (hallucination, evidence), `value` (double count, constraint: the numbers; it is not a fourth agent) or
`strategy` (logic, clarity, format, scope, overpromise). After `15_respond`, the owners of this round's accepted fixes
decide one *route* for the rework:

| Owners of accepted fixes | Route | Rework starts at |
|---|---|---|
| any `research` or `value` | `rework_numbers` | `05_value_model` (evidence is not fetched again), then 06–08 and 10–11 (the ghost deck is kept) |
| otherwise any `strategy` | `rework_slides` | `10_slides` (only the targeted slides when every target is a slide) |
| none (all rebutted) | `rebuttals_only` | `12_checks` |

The answering agent shown in events is `research` for `research` and `value` owners and `strategy` for `strategy`
owners (`OWNER_AGENT`).

**Open issues slide** — "Open issues & data gaps": added by `16_finalize` when the run force-exits, listing the
unresolved objections (failed checks become objections too), so a failing deck never ships silently.

**Pool (value pool)** — a pot of money that levers can act on, e.g. "annual wastage $15M". Pools cap the total of
their levers, so the same benefit cannot be counted twice (check D6). Ids look like `POOL-WASTE`.

**Prompt id** — the name of a prompt file: `05_value_model` for `stage_05_value_model/prompt.md`,
`04_evidence.search` for `stage_04_evidence/prompt_search.md`. Its hash is recorded with each LLM call.

**Realism verdict** — for each client KPI target: `realistic`, `stretch`, `unrealistic` or `undeterminable`,
comparing the change the client wants with what the evidence supports. Built in `06_realism`.

**Rebuttal** — instead of fixing an objection, the authors (`15_respond`) can argue it is wrong, citing evidence,
artifact or check ids. The rebuttal stands unless a critic raises the same objection again next round. Objections
from failed checks cannot be rebutted.

**Revision run** — `rfp revise <run_id>`: re-run a finished run against a changed requirement (a revised RFP or a
change request). Intake is redone, requirements are diffed, unchanged stages are reused and a "What changed" slide
is added. The new run records its `parent_run_id`.

**Round** — one pass through QA: `12_checks` → `13_critique` → `14_gate` (→ `15_respond` and rework if the gate says
`revise`). The number of rounds is capped (`--rounds`, default 3 in `config.yaml`).

**Route** — where rework goes after `15_respond`: `rework_numbers` (back to `05_value_model`), `rework_slides`
(back to `10_slides`) or `rebuttals_only` (straight back to `12_checks`). See *Owner → route*.

**Stage** — one numbered step of the pipeline, one folder in the code (`agent_*/stage_NN_name/`) and one node in the
LangGraph. Its contract (`STAGE = Stage(...)` in `stage.py`) says what it reads and writes.

**Stage reuse** — in a revision run, a stage is copied from the parent run instead of recomputed when the hash of
everything it reads (plus its prompts and models) is unchanged. QA stages always re-run.

**Storyline / SCQA** — the deck's argument: Situation, Complication, Question, Answer, a governing thought and 3–5
key lines that support it (the "pyramid principle"). Built in `07_storyline`.

**Tier (T0–T4)** — how much a source is trusted: T0 the client's own RFP · T1 industry body, academic or statistics
agency · T2 consultancy or analyst · T3 vendor (labelled "vendor-reported" and discounted) · T4 press or blog
(context only). A number can drive the business case only with at least one T1/T2 source or two independent
sources (check D11).

**Traceability matrix** — requirement → lever / initiative → claim → evidence → slide, built in `16_finalize` and
exported as `exports/traceability.csv`. Check D8 fails when a must-have requirement or KPI is not covered.

**Value engine** — pure-Python code in `stage_05_value_model/engine.py` that turns the LLM's pools, levers and cost
lines into the business case: benefit waterfall with overlap haircuts, costs against the budget cap, ROI and
payback, working capital kept out of P&L.
