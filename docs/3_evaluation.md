# Evaluation

How we know the system works, and what it costs. Everything here can be re-run; results are saved in
[`evals/results/`](../evals/results/).

| What | Command | Result |
|---|---|---|
| Unit and offline tests | `uv run pytest -q` | all green, no API key needed |
| Intake accuracy (5 fixtures) | `RFP_PROFILE=dev uv run python -m evals.intake_accuracy` | KPI recall and precision 1.0 on all five |
| Seeded faults | `uv run python -m evals.seeded_faults <run_id>` | **10/10** caught by the deterministic checks |
| Golden replay (reproducibility) | see §4 | 100% LLM-cache hits, $0.00, same artifacts |
| Cost and latency | every run's `manifest.json`, UI *Cost* tab | dev profile ≈ $0.20–0.40 and 11–13 min per full run |

---

## 1. Fixtures

[`examples/rfps/`](../examples/rfps/) holds five RFPs. Only Horizon Retail is the official sample; the other four
are synthetic and exist to prove nothing is hard-coded to one client.

| Fixture | Industry | Why it is there |
|---|---|---|
| `horizon_retail` | grocery retail (USD) | the official sample brief |
| `northbridge_bank` | UK retail banking (GBP) | another currency and a regulatory constraint (FCA Consumer Duty) |
| `meridian_health` | US hospital system | fragmented source systems and a KPI with no baseline |
| `pulse_telecom` | telecom operator | a KPI with no baseline or definition (customer lifetime value) |
| `atlas_logistics_messy` | 3PL logistics | deliberately messy and under-specified (gaps are intentional) |

Each fixture has:
- `rfp.md`: the brief;
- `answer_key.yaml`: the KPIs, typed constraints, scope areas, deliverable and planted **traps** (unrealistic
  targets, inconsistencies, double-counting risk, undefined metrics);
- `revision.md`: a change request for testing `rfp revise`.

---

## 2. Intake accuracy

[`evals/intake_accuracy.py`](../evals/intake_accuracy.py) runs stage `01_intake` on each fixture and compares the
result with the answer key. KPIs and constraints are matched by name or quote similarity. Last run: dev profile
(`anthropic/claude-haiku-5.5`), total cost $0.0095.

| Fixture | KPI recall | KPI precision | KPI values | Constraint recall | Constraint precision | Constraint kind | Scope recall | Quotes verified |
|---|---|---|---|---|---|---|---|---|
| atlas_logistics_messy | 1.00 | 1.00 | 1.00 | 1.00 | 0.77 | 0.80 | 1.00 | 1.00 |
| horizon_retail | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| meridian_health | 1.00 | 1.00 | 1.00 | 1.00 | 0.69 | 0.78 | 1.00 | 1.00 |
| northbridge_bank | 1.00 | 1.00 | 1.00 | 1.00 | 0.90 | 1.00 | 1.00 | 1.00 |
| pulse_telecom | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |

Reading it:
- Nothing the client asked for was missed (recall 1.0 everywhere).
- Lower constraint precision means the model split one constraint into two, or listed a soft preference as a
  constraint. That is the safe direction: an extra constraint is reviewed in `02_constraints`, a missed one is not.
- Constraint "kind" errors (e.g. `other` instead of `must_not_degrade`) mean a constraint would not become an
  executable check. This is the main thing to improve with a stronger intake model.

---

## 3. Seeded faults

[`evals/seeded_faults.py`](../evals/seeded_faults.py) takes a finished run, injects one realistic defect at a time
into a copy of its artifacts, re-runs the deterministic checks (stage `12_checks`) and counts a fault as caught when
a blocking check fails that did not fail before. Faults only use what the run itself contains (its constraints,
ids and slides), so the suite works on any RFP. A fault the run cannot express (e.g. no budget cap) is reported
as not applicable.

Result on the dev-profile Horizon run `20261206-124936-horizon-dev-e2e` (recorded on the author's machine; `runs/` is
not in git, so to repeat it use any finished run of your own, e.g. `uv run python -m evals.seeded_faults <run_id>`):
**10 of 10 caught.**

| Fault injected | Caught by |
|---|---|
| a year-1 cost line that breaks the budget cap | D4, D5 |
| a slide claim cites an evidence id that does not exist | D1, D7 |
| a P&L lever duplicated in the same pool (benefit claimed twice) | D4, D5, D6 |
| an initiative that proposes the RFP's excluded solution | D5 |
| a money figure on a slide that nothing supports | D3, D7 |
| a must-have requirement that nothing addresses | D8 |
| the working-capital pool relabelled as recurring savings (one-off cash in ROI) | D4, D5, D6 |
| a slide uses an assumption but its "assumption" callout is removed | D7 |
| certainty language on a modelled range ("guaranteed") | D12 |
| a benchmark on a slide rests on one vendor source, with no vendor callout | D11 |

This measures the code backstop only. The LLM critics are not needed to catch any of these.

---

## 4. Golden replay (reproducibility test)

LLM sampling cannot be fixed, so reproducibility comes from two things:
- the **frozen evidence pack** (`--pack`): the same sources and snapshots every time;
- the **LLM response cache**: the cache key is the full request (model, messages, JSON schema, tools, settings),
  so an identical request returns the stored response at no cost.

A baseline run was recorded once. Like every run, it lives in the gitignored `runs/`, `evidence_store/` and `cache/`
folders, so the commands below work only on the machine that holds them (the author's). On a fresh clone, do one live run to get
an evidence pack id, record a baseline with `--pack <that id>`, then replay the baseline command.

```bash
uv run rfp run examples/rfps/horizon_retail/rfp.md --label golden-baseline --profile dev --rounds 2 --pack pack-26b68a17fbd0
```

Re-running the same command with a tight cost cap is the behaviour test for any refactor:

```bash
uv run rfp run examples/rfps/horizon_retail/rfp.md --label golden-replay --profile dev --rounds 2 \
    --pack pack-26b68a17fbd0 --max-cost 0.01
```

Pass criteria:
- the manifest shows `status: completed` and `total_cost_usd: 0`, so every LLM request was byte-identical to the
  baseline (any changed prompt, schema or prompt variable would be a cache miss and cost money);
- every artifact is JSON-identical to the baseline, apart from run ids, timestamps, absolute file paths and a
  source whose web fetch failed in one run and succeeded in the other.

The baseline cost $0.19 (71 LLM calls, about 11 minutes). Replays complete in under a minute for $0.00.

---

## 5. Cost and latency

Every run's `manifest.json` records the models, cost, tokens and per-stage timings, and `llm_calls.jsonl` has one
line per call. The UI's *Cost* tab shows them per stage and per agent. Horizon runs recorded on the author's machine
(not in git):

| Run | Models | QA rounds | Cost | Wall time |
|---|---|---|---|---|
| `20261206-124936-horizon-dev-e2e` | dev profile | revise → force_exit | $0.36 | 12.6 min |
| `20261206-135031-golden-baseline` | dev profile, 2 rounds | revise → force_exit | $0.19 | 10.9 min |
| `20261206-130558-horizon-full` | default (Opus / Sonnet / GPT-6.2 Sol) | revise, then failed in round 2 (OpenRouter credits ran out) | $5.82 | 16.3 min |

The cost cap (`--max-cost`, default `limits.max_cost_usd_per_run` in `config.yaml`) is a hard stop enforced by the
LLM client. Most of the time is in `04_evidence` (web search and fetching) and the QA rounds.
