# RFP Engine — Design

A multi-agent system that turns **any** client RFP into an evidence-backed executive proposal deck.
Three agents — **Research & Analysis**, **Strategy & Storyboarding**, **Engagement Lead & QA** — collaborate,
challenge each other through typed objections, and pass deterministic quality gates.

> Design principle: **LLMs propose, code computes and checks.** No dollar figure, constraint verdict or
> citation is trusted because a model said it — every one is recomputed or re-verified by code.

The diagrams and the stage-by-stage contract table are generated from the code: see
[1_architecture.md](1_architecture.md). Words in *italics* on first use are explained in the [glossary](glossary.md).

---

## 1. Inputs and outputs

| | |
|---|---|
| **Input** | An RFP file (`.pdf`, `.docx`, `.md`, `.txt`) · optional run options (model profile, QA round cap, cost cap, frozen *evidence pack*) · later: a revised RFP or a free-text change request |
| **Output** (per run, in `runs/<run_id>/`) | `deck/deck.pptx` + `deck/deck.pdf` + thumbnails · `exports/evidence_register.csv` (sources **kept and rejected**, with reasons) · `exports/traceability.csv` (requirement → claim → evidence → slide) · `artifacts/<NN>_<name>.json` (every hand-off, e.g. `05_business_case.json`, `12_checks_round_1.json`, `14_objections.json`, `14_gate_history.json`) · `manifest.json` (models, prompt hashes, costs, timings, gate decisions, Langfuse trace id) · `events.jsonl` (the live event stream) · `llm_calls.jsonl` |

Nothing about the domain is hard-coded. KPIs, constraints, scope areas, deck length and format are
**extracted from the RFP**; anything the RFP leaves unspecified gets a default that is **flagged as an assumption**.

---

## 2. Pipeline

```
            ┌──────────────── Agent 1 · RESEARCH & ANALYSIS (Claude) ────────────────────────────┐
 RFP ─▶ 01 Intake ─▶ 02 Constraints ─▶ 03 Issue tree ─▶ 04 Evidence ─▶ 05 Value model ─▶ 06 Realism │
 file   (parse,      (conflicts,        (KPI driver     (§4)           (LLM levers +     (LLM +    │
        extract)     assumptions)       tree, MECE)                    CODE engine)      code)     │
            └──────────────────────────────────────────────────────────────────┬─────────────────┘
                                                                               ▼ facts, business case, claims
            ┌──────────────── Agent 2 · STRATEGY & STORYBOARDING (Claude) ─────────────────────────┐
            │ 07 Storyline (SCQA) ─▶ 08 Solution ─▶ 09 Ghost deck ─▶ 10 Slides ─▶ 11 Render (code)  │
            └──────────────────────────────────────────────────────────────────┬─────────────────┘
                                                                               ▼ 10_deck_spec + deck.pptx
            ┌──────────────── Agent 3 · ENGAGEMENT LEAD & QA (OpenAI critics + code) ─────────────┐
            │ 12 Checks (code) ─▶ 13 Critique (Partner + CEO) ─▶ 14 Gate (code) ── pass ──▶ 16 Finalize │
            │                                                     └─ revise ─▶ 15 Respond ─▶ back to  │
            │                                       05 Value model | 10 Slides | 12 Checks          │
            └─────────────────────────────────── (max N rounds, then force_exit) ──────────────────┘
```

Orchestrated as a **LangGraph `StateGraph`** ([`rfp_engine/graph.py`](../rfp_engine/graph.py)): one node per stage,
a fixed pipeline, and one review-and-fix loop (evaluator-optimizer). Stages that make many independent LLM calls
(intake, evidence, slides, critique) run them in parallel threads inside the stage. We deliberately avoid a
free-roaming supervisor or open multi-agent debate (research shows debate converges on wrong answers and costs
2–3× tokens); agents "challenge each other" through **typed objections that must be resolved**.

### Stages

The stage id (`05_value_model`) is the folder name (`agent_1_research/stage_05_value_model/`), the LangGraph node,
the event `stage`, the prompt id and the prefix of every artifact the stage writes.

Kind is one of the three values defined in [`core/stage.py`](../rfp_engine/core/stage.py) (`KINDS`) and shown in the
generated table of [1_architecture.md](1_architecture.md): `llm` = the LLM writes the output and code only validates it
(schema, ids, counts) and asks once for a repair · `llm+code` = code also computes, verifies or corrects part of the
output itself · `code` = no LLM.

| Stage | Kind | What it does | Checked or done by code |
|---|---|---|---|
| `01_intake` | llm+code | Parse file → text with char offsets. Extract `Requirement`, `KPITarget`, `Constraint`, `ScopeArea`, `DeliverableSpec`, each with a verbatim `source_quote`. Each constraint is **typed here** (`budget_cap`, `time_to_value`, `excluded_solution`, `must_not_degrade`, `accounting_rule`, `data_condition`, `other`) with its parameters. | Every quote is a substring of the RFP; KPI arithmetic (deltas, % changes) recomputed; missing baselines/targets flagged as data gaps. |
| `02_constraints` | llm+code | Reviews the typed constraints for conflicts and ambiguities and lists the assumptions we will make. Conflicts are flagged, not silently resolved. (The constraints become **executable checks** in `12_checks`: D5, [`constraint_rules.py`](../rfp_engine/agent_3_qa/stage_12_checks/constraint_rules.py).) | Unknown ids dropped; every constraint intake flagged as ambiguous is listed. |
| `03_issue_tree` | llm+code | KPI driver tree + MECE issue tree + root-cause hypotheses, each with a diagnostic test. Produces **research questions**. | Ids unique, parents exist, every root cause maps to a KPI, research-question count within limits (one repair round); a placeholder branch is added for any KPI still uncovered. |
| `04_evidence` | llm+code | §4. Produces the **Evidence Register** (accepted + rejected). | Every accepted item verified in its snapshot; tier rules applied. |
| `05_value_model` | llm+code | LLM: value *pools* and *levers* per scope area (mechanism, impact range low/base/high, evidence ids, start month) and cost lines. Then the pure-Python *value engine* (`engine.py`): pool-based benefits waterfall (overlap haircuts), cost build vs. budget cap, value by month N, ROI, payback, working capital kept out of P&L. | The whole business case is computed by code; one corrective re-ask if the engine rejects the model. |
| `06_realism` | llm+code | Per KPI the LLM gives a verdict (`realistic / stretch / unrealistic / undeterminable`), comparing the required change with the evidence-backed achievable range, plus a recommended re-based target. Also derives the *claims* the deck may make (`claims.py`). | Every KPI has a verdict; code computes the required change and sets `undeterminable` when a baseline or target is missing; claims are derived by code. |
| `07_storyline` | llm | *SCQA*, governing thought, 3–5 key lines. | 3–5 key lines, each citing known claim ids (one repair round). |
| `08_solution` | llm+code | Initiatives per scope area, quick wins inside time-to-value, what we will not do, roadmap, risks. | Every initiative maps to a requirement (one repair round); unknown ids dropped; any excluded solution the LLM left out is added to "out of scope". |
| `09_ghost_deck` | llm | Action titles only (they read as a story on their own); slide count from `DeliverableSpec`. | Count within deliverable bounds, required sections present (one repair round). |
| `10_slides` | llm+code | `SlideSpec` per slide, a few slides per call; numbers only via `NumberRef` (evidence id or `CALC:` ref) from the number catalog (`catalog.py`). | Schema + character budgets; every number bound to the catalog, unbound numbers dropped (`10_slide_warnings`). |
| `11_render` | code | python-pptx with a layout library; `.pdf` + PNG thumbnails via LibreOffice/poppler. | Shapes within bounds, column rule, fonts (`11_render_report`). |
| `12_checks` | code | D1–D12 (§5). | — |
| `13_critique` | llm | Partner and CEO critics (§5). | Scores clamped to 1–5; objections on unknown ids re-targeted to the deck. |
| `14_gate` | code | Builds the objection ledger and decides pass / revise / force_exit (§5). | — |
| `15_respond` | llm+code | The authors fix or rebut each open blocker/major objection and pick the rework route. Hosted in Agent 3's loop but speaks for the authors (Agents 1–2), on their model family. | A rebuttal must cite at least one evidence, artifact or check id, otherwise it becomes an accepted fix; an objection from a failed check cannot be rebutted. |
| `16_finalize` | code | Traceability matrix, CSV exports, "Open issues" slide when the run force-exited. | — |

---

## 3. Agents and models

All model calls go through one `LLMClient` ([`rfp_engine/core/llm/client.py`](../rfp_engine/core/llm/client.py),
OpenRouter's OpenAI-compatible API). Roles → models live in [`config.yaml`](../config.yaml), so any model can be
swapped without code changes. Each agent's README lists which role each stage uses.

| Agent / role | Default model | Why |
|---|---|---|
| Agent 1 — intake, research, search, extraction | `anthropic/claude-sonnet-5.5` | Strong extraction + reasoning, cheap ($2/$10 per MTok) |
| Agent 1 — evidence support judge | `anthropic/claude-haiku-5.5` | High-volume support checks ($0.10/$0.50) |
| Agent 2 — storyline, solution, ghost deck | `anthropic/claude-opus-5.5` (medium effort) | #1 on GDPval-AA (blind-judged professional documents/slides) |
| Agent 2 — slide specs | `anthropic/claude-sonnet-5.5` | Many parallel batches; numbers are bound by code anyway |
| Agent 3 — authors' responses to objections | `anthropic/claude-sonnet-5.5` | Same family as the authors (it speaks for them) |
| Agent 3 — Partner & CEO critics | `openai/gpt-6.2-sol` | **Different model family** → avoids self-preference bias in LLM-as-judge |

`--profile dev` swaps everything to Haiku 5.5 with GPT-6 Luna as critic (runs for under $1). The models used are
pinned into each run's manifest.

**Structured output contract:** every LLM call requests `response_format: json_schema (strict)` from a
Pydantic model; the response is validated by Pydantic; on failure we re-ask once with the validation error
(repair loop), then fail loudly. Schemas are kept flat and fully-required (provider limits on optional/union
fields); numeric/length limits are enforced client-side by Pydantic validators. Each schema lives in the
`schema.py` of the stage that produces it.

---

## 4. Evidence pipeline (stage `04_evidence`, frozen once built)

1. **Plan** — research questions from the issue tree (e.g. "typical on-shelf availability, grocery, 2020+").
2. **Discover** (`search.py`) — live web search (OpenRouter `web_search` server tool). Every candidate URL is logged.
3. **Snapshot** (`fetch.py`) — our own fetch (httpx + trafilatura; PDFs via pypdf) → `evidence_store/` by sha256 + metadata (url, retrieved_at, publisher, hash). URL-level cache shared across runs.
4. **Screen** (`screen.py`) — each candidate gets `accepted` or `rejected` with **reason codes** and a one-line rationale:
   `off_topic · wrong_metric_definition · wrong_geography_or_segment · stale · vendor_only_no_baseline · quote_not_found · number_not_in_quote · unsupported_by_source · paywalled_or_unfetchable · duplicate · low_tier_only · prompt_injection_detected`
5. **Extract** (`extract.py`) — LLM extracts benchmark figures (metric, definition, value, unit, geography, year, segment) **with a verbatim quote**.
6. **Verify** (`verify.py`) — code: the quote must be found in the snapshot (exact, then fuzzy ≥ 92) and the number must appear in the quote; LLM judge: `supported / partial / unsupported`.
7. **Tier** — *T0* client RFP · T1 industry body / academic / statistics agency · T2 consultancy / analyst · T3 vendor (labelled "vendor-reported", haircut) · T4 press (context only). A number can drive the business case only with ≥1 T1/T2 source or ≥2 independent sources.
8. **Freeze** (`register.py`) — the *evidence pack* gets an id (`--pack pack-…`); re-runs and revisions reuse it.

The **Evidence Register** is a first-class output (CSV + JSON + UI tab): it justifies every source kept and every
source rejected. Fetched web text is treated as data: instructions inside it are ignored and flagged
(`prompt_injection_detected`).

---

## 5. QA: how the agents challenge each other (Agent 3)

**Deterministic checks** (`12_checks`, [`checks.py`](../rfp_engine/agent_3_qa/stage_12_checks/checks.py)). A failed
check of severity blocker or major is *blocking* (it stops the gate from passing); a minor one never is. Severities are
listed in the README and at the top of `checks.py`.

| id | Check |
|---|---|
| D1 | Every referenced id (requirement, claim, evidence, calc) resolves |
| D2 | Every quote verified (RFP substrings; evidence quotes in snapshots) |
| D3 | Number binding — every `$ / % / pts / x` token on a slide matches a `NumberRef` (±0.5%) |
| D4 | Recompute — waterfall, totals, ROI, payback match what slides say |
| D5 | **Compiled constraints** — each typed constraint from the RFP (budget cap, time-to-value, excluded solutions, must-not-degrade metrics, accounting rules) |
| D6 | Double counting — pool sums ≤ pool baselines; one pool per lever; working capital not in P&L ROI |
| D7 | Grounding — every non-assumption claim has accepted evidence; assumptions visibly flagged |
| D8 | Coverage — every must-have requirement and every KPI addressed (realism verdict per KPI) |
| D9 | Scope — every initiative maps to a requirement; no excluded solution proposed |
| D10 | Format — slide count within `DeliverableSpec`, layout rules (e.g. two columns), text within budgets |
| D11 | Source quality — benchmark tier rules (§4.7) |
| D12 | Overpromise words — "guarantee", "will deliver", certainty language on ranges |

**LLM critics** (`13_critique`, OpenAI, fresh context; they see the artifacts, not the authors' reasoning):
- **Partner** — rigour, evidence, logic (MECE / pyramid), realism, double counting, constraint fit.
- **CEO** — "would I sign this?", clarity, risk to service/safety, what's being asked of me.

Each returns a rubric score (anchored 1–5 per criterion) and typed *objections*
(`category, severity: blocker|major|minor, target_id, finding, check_used, required_fix`).

**Gate** (`14_gate`, [`gate.py`](../rfp_engine/agent_3_qa/stage_14_gate/gate.py), code): pass iff all blocking
D-checks pass, no open blocker/major objection, and the lowest rubric score ≥ 3.5. Otherwise the work goes back.
Each objection has an *owner* set from its category (`ROUTING` in
[`stage_14_gate/schema.py`](../rfp_engine/agent_3_qa/stage_14_gate/schema.py): hallucination/evidence → `research`,
double count/constraint → `value` (the numbers), logic/clarity/format/scope/overpromise → `strategy`). In
`15_respond` the authors must **fix or rebut with evidence ids**; a *rebuttal* stands unless a critic raises the same
objection again next round. The owners of the accepted fixes then pick one rework *route*: any `research` or `value`
owner → `rework_numbers` (back to `05_value_model`; evidence is not fetched again), otherwise any `strategy` owner →
`rework_slides` (back to `10_slides`), otherwise `rebuttals_only` (straight back to `12_checks`). The *round* cap defaults to 3 (`config.yaml` → `limits`); at the
cap the run ends with *force_exit* and `16_finalize` puts unresolved objections on an **"Open issues & data gaps"**
slide — never silently ship.

---

## 6. Revision (re-run on a revised requirement)

1. Input: a revised RFP **or** a free-text change request ("budget is now £6M; add private label").
2. `01_intake` does **not** re-read the whole RFP. It asks the LLM for the change request as a small patch
   ([`revise.py`](../rfp_engine/agent_1_research/stage_01_intake/revise.py), `prompt_revise.md`): only the
   changed / added / removed KPIs, constraints, requirements or deliverable. Code applies the patch to the parent
   run's brief by id, so every untouched item stays identical. Then the normal quote check runs (the change
   request is appended to the RFP text, so new quotes are verified against it).
   [`revision/diff.py`](../rfp_engine/revision/diff.py) compares parent and patched briefs → `01_revision_diff`.
   *Why a patch:* a fresh extraction rewords and renumbers items at random, so a one-line change looked like
   "4 added · 3 removed" and every later stage saw new input.
3. *Stage reuse* ([`runner.py`](../rfp_engine/runner.py)): before a stage runs, the runner hashes everything the
   stage declares it reads, plus its prompt hashes and the models. If the parent run has the same hash for that
   stage, its outputs are copied instead of recomputed. QA stages (12–16) always re-run.
4. The frozen evidence pack is reused, with no new web search for questions it already covers:
   `03_issue_tree` is given the parent's research questions and told to keep them word-for-word where still
   relevant; `04_evidence` matches each question to the pack by exact identity, or (if reworded) to the clearly
   most similar pack question (word overlap ≥ 0.3 and ≥ 0.1 ahead of the runner-up). Only genuinely new
   questions are searched. URLs that failed to fetch when the pack was frozen are not retried.
5. Output: a new run linked by `parent_run_id`, per-slide diff, numeric deltas, and a **"What changed"** slide.

---

## 7. Data contracts (summary — full models in each stage's `schema.py`)

`Requirement · KPITarget · Constraint(kind, params) · ScopeArea · DeliverableSpec` (01) ·
`ConstraintReview` (02) · `IssueNode · RootCause · ResearchQuestion` (03) ·
`SourceCandidate(status, reject_reasons) · EvidenceItem(tier, quote, snapshot_hash)` (04) ·
`ValueLever(pool_id, impact Range3) · ValuePool · CostLine · BusinessCase` (05, the business case is code-built) ·
`TargetRealism · Claim(evidence_ids | is_assumption)` (06) · `Storyline` (07) · `SolutionPlan` (08) ·
`GhostDeck` (09) · `SlideSpec(left, right, action_title, NumberRefs, requirement_ids, evidence_ids) · DeckSpec` (10) ·
`CheckResult` (12) · `Critique` (13) · `Objection · GateResult` (14) · `ResponseBatch` (15) · `TraceRow` (16).
Shared types (`NumberRef`, `Range3`) are in [`core/schemas/common.py`](../rfp_engine/core/schemas/common.py);
run records (`RunManifest`, `RunEvent`, `LLMCallRecord`) in [`core/schemas/run.py`](../rfp_engine/core/schemas/run.py).

**UI contract:** the engine emits `RunEvent`s (`run_started, stage_started, stage_finished, stage_cached,
agent_message, llm_call, artifact_written, check_result, objection_raised, objection_resolved, gate_decision,
warning, error, run_finished`) to `events.jsonl`. Each event's `stage` is a stage id; sub-steps (e.g. the evidence
`search` / `screen` steps or the `partner` / `ceo` critic) go in `data["step"]`. The UI only reads `runs/<id>/`, so
it can replay any past run with no API key.

---

## 8. Observability

- **Langfuse** (Cloud, SDK v5, [`core/tracing.py`](../rfp_engine/core/tracing.py)): one trace per run; the
  LangGraph `CallbackHandler` for the node tree; the `LLMClient` records each call as a generation (model, tokens,
  cost, prompt version); gate results and D-checks posted as **scores**. No-op when keys are absent.
- Business traceability lives in our own artifacts (`16_traceability`, the Evidence Register), not in Langfuse;
  the run manifest stores the Langfuse trace id to link the two.
- A hard USD cost cap per run (`--max-cost`, default from `config.yaml`) stops the run cleanly; what was produced
  so far is kept.

---

## 9. Demo UI and hosting

**Streamlit app** (`app.py`, code in [`rfp_engine/ui/`](../rfp_engine/ui/)): pages **Runs · New run · Architecture**.
A run page has tabs: Live (stage timeline, agent messages, objections raised → resolved, gate decisions),
Requirements, Evidence, Value model, QA, Traceability, Deck (thumbnails, `.pptx` / `.pdf` download),
Revise (change request → re-run → diff view) and Cost.

**Hosting:** Google Cloud Run (container with LibreOffice), run data in a GCS bucket, password gate +
OpenRouter key spend limit (a public URL can otherwise spend credits). Long runs execute in a background
thread; the UI polls `events.jsonl`. Steps: [4_deploy.md](4_deploy.md).

---

## 10. Evaluation

See [3_evaluation.md](3_evaluation.md): fixtures with answer keys, intake accuracy, the seeded-fault suite,
the golden replay (reproducibility) and cost / latency.

---

## 11. Repo layout

```
rfp_engine/
  graph.py            LangGraph wiring: one node per stage + the QA loop routing
  registry.py         ordered list of the 16 stages (agent → numbered stage)
  runner.py           run lifecycle: stage wrapper (events, tracing, cost cap, revision reuse, manifest)
  cli.py              rfp run | revise | runs | diagram
  diagram.py          diagrams + stage tables generated from graph + registry
  agent_1_research/   README.md + stage_01_intake/ … stage_06_realism/
  agent_2_strategy/   README.md + stage_07_storyline/ … stage_11_render/
  agent_3_qa/         README.md + stage_12_checks/ … stage_16_finalize/
                      each stage folder: stage.py · schema.py · prompt*.md · helpers
  revision/           requirement diff, "What changed" slide, slide diff
  core/               LLM client + prompt loader, tracing, run store, shared schemas, briefs (artifact → prompt text)
  ui/                 Streamlit pages and tabs
evals/                intake accuracy, seeded faults, results/
examples/rfps/        sample + synthetic RFPs with answer keys
scripts/              make_demo_runs.py (invented demo runs for the UI, no model calls), deploy_cloud_run.sh
tests/                mirrors rfp_engine/: agent_1_research/test_stage_01_intake.py … agent_3_qa/test_stage_16_finalize.py,
                      core/, ui/, evals/, test_graph_and_diagram.py; fixtures/ holds the test bundles and sample decks
docs/                 architecture (generated), design, evaluation, deploy, glossary
app.py  Dockerfile  config.yaml
runs/ evidence_store/ cache/   ← gitignored
```

---

## 12. Known limitations

- Benchmarks are only as good as what is publicly fetchable; paywalled reports are rejected, not guessed.
- Cost estimates for implementation have no public price lists → always labelled assumptions with ranges.
- LLM critics can over- or under-flag; the deterministic checks are the backstop and the seeded-fault suite measures them.
- Temperature can't be fixed on current models → reproducibility comes from the frozen evidence pack and the LLM response cache, not sampling.
