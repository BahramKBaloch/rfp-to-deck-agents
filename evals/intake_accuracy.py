"""Score intake extraction against each fixture's answer_key.yaml.

Usage:
    RFP_PROFILE=dev uv run python -I evals/intake_accuracy.py                 # all fixtures + Sonnet comparison on horizon_retail
    RFP_PROFILE=dev uv run python -I evals/intake_accuracy.py --no-compare --fixtures horizon_retail northbridge_bank

Metrics per run: KPI recall / precision (matched by name or quote similarity) and value accuracy (baseline and
target, relative targets converted to levels), constraint recall / precision and kind accuracy, deliverable
slide bounds, scope-area recall, and the share of source quotes verified in the RFP.
Writes evals/results/intake_accuracy.json.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from rapidfuzz import fuzz

from rfp_engine.agent_1_research.stage_01_intake.extract import run_intake
from rfp_engine.agent_1_research.stage_01_intake.schema import KPITarget, RFPExtraction
from rfp_engine.agent_1_research.stage_01_intake.verify import normalise_for_match
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.client import LLMClient
from rfp_engine.core.runstore import ROOT, RunStore, new_run_id
from rfp_engine.core.schemas.run import RunConfig
from rfp_engine.core.tracing import Tracer

FIXTURES_DIR = ROOT / "examples" / "rfps"
RESULTS = ROOT / "evals" / "results" / "intake_accuracy.json"
COMPARE_FIXTURE = "horizon_retail"
MATCH_THRESHOLD = 70.0


# --------------------------------------------------------------------------- matching


def _sim(a: str, b: str) -> float:
    return fuzz.token_set_ratio(normalise_for_match(a), normalise_for_match(b))


def greedy_match(truth: list[Any], pred: list[Any], score: Callable[[Any, Any], float], threshold: float) -> list[tuple[int, int]]:
    """Best-first one-to-one matching of truth items to predicted items above a similarity threshold."""
    pairs = sorted(((score(t, p), i, j) for i, t in enumerate(truth) for j, p in enumerate(pred)), reverse=True)
    used_t: set[int] = set()
    used_p: set[int] = set()
    out = []
    for s, i, j in pairs:
        if s < threshold or i in used_t or j in used_p:
            continue
        used_t.add(i)
        used_p.add(j)
        out.append((i, j))
    return out


def _kpi_score(t: dict[str, Any], p: KPITarget) -> float:
    return max(_sim(t["name"], p.name), fuzz.ratio(normalise_for_match(t["source_quote"]), normalise_for_match(p.source_quote)))


def _close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(a, b, rel_tol=0.01, abs_tol=1e-6)


def _target_ok(t: dict[str, Any], p: KPITarget) -> bool:
    truth = t.get("target")
    if not p.target_is_relative_pct or p.target is None:
        return _close(truth, p.target)
    if truth is None:
        return p.baseline is None  # relative change on an unknown baseline cannot be a level
    if p.baseline is not None and _close(truth, p.baseline * (1 + p.target / 100)):
        return True
    return _close(abs(truth), abs(p.target))  # answer key states the % itself (no baseline)


def _ratio(n: int, d: int) -> float | None:
    return round(n / d, 3) if d else None


def score_kpis(truth: list[dict[str, Any]], pred: list[KPITarget]) -> dict[str, Any]:
    pairs = greedy_match(truth, pred, _kpi_score, MATCH_THRESHOLD)
    values_ok = [(_close(truth[i].get("baseline"), pred[j].baseline) and _target_ok(truth[i], pred[j])) for i, j in pairs]
    direction_ok = [truth[i]["direction"] == pred[j].direction for i, j in pairs]
    misses = [truth[i]["name"] for i in range(len(truth)) if i not in {a for a, _ in pairs}]
    wrong_values = [f"{truth[i]['name']}: truth {truth[i].get('baseline')}->{truth[i].get('target')}, got "
                    f"{pred[j].baseline}->{pred[j].target}{' (rel%)' if pred[j].target_is_relative_pct else ''}"
                    for (i, j), ok in zip(pairs, values_ok) if not ok]
    return {"recall": _ratio(len(pairs), len(truth)), "precision": _ratio(len(pairs), len(pred)),
            "value_accuracy": _ratio(sum(values_ok), len(pairs)), "direction_accuracy": _ratio(sum(direction_ok), len(pairs)),
            "missed": misses, "wrong_values": wrong_values}


def score_constraints(truth: list[dict[str, Any]], ex: RFPExtraction) -> dict[str, Any]:
    pred = ex.constraints

    def score(t: dict[str, Any], p: Any) -> float:
        return max(_sim(t["text"], p.text), fuzz.partial_ratio(normalise_for_match(t["source_quote"]), normalise_for_match(p.source_quote)))

    pairs = greedy_match(truth, pred, score, 65.0)
    kind_ok = [truth[i]["kind"] == pred[j].kind for i, j in pairs]
    return {"recall": _ratio(len(pairs), len(truth)), "precision": _ratio(len(pairs), len(pred)),
            "kind_accuracy": _ratio(sum(kind_ok), len(pairs)),
            "missed": [truth[i]["text"][:80] for i in range(len(truth)) if i not in {a for a, _ in pairs}],
            "kind_errors": [f"{truth[i]['id']}: {truth[i]['kind']} -> {pred[j].kind}" for (i, j), ok in zip(pairs, kind_ok) if not ok]}


def score_scope(truth: list[dict[str, Any]], ex: RFPExtraction) -> dict[str, Any]:
    pairs = greedy_match(truth, ex.scope_areas,
                         lambda t, p: max(_sim(t["name"], p.name), _sim(" ".join(t["items"]), " ".join(p.items))), MATCH_THRESHOLD)
    return {"recall": _ratio(len(pairs), len(truth)), "predicted": len(ex.scope_areas)}


def score_fixture(key: dict[str, Any], ex: RFPExtraction, report: dict[str, Any]) -> dict[str, Any]:
    d = key["deliverable"]
    return {
        "kpis": score_kpis(key["kpis"], ex.kpis),
        "constraints": score_constraints(key["constraints"], ex),
        "scope": score_scope(key["scope_areas"], ex),
        "deliverable_slides_ok": (d.get("slide_min"), d.get("slide_max")) == (ex.deliverable.slide_min, ex.deliverable.slide_max),
        "deliverable_slides": [ex.deliverable.slide_min, ex.deliverable.slide_max],
        "currency": ex.client.currency,
        "quote_verification_rate": report["quote_verification_rate"],
        "arithmetic_findings": len(report["arithmetic_findings"]),
        "open_questions": len(report["open_questions"]),
    }


# --------------------------------------------------------------------------- running


def run_one(slug: str, models: dict[str, str] | None, label: str) -> tuple[dict[str, Any], float]:
    """Run intake on one fixture and score it. Returns (scores, live cost in USD)."""
    rfp = FIXTURES_DIR / slug / "rfp.md"
    store = RunStore(new_run_id(f"eval-intake-{slug}-{label}"))
    llm = LLMClient(store=store, tracer=None, max_cost_usd=1.0, models=models)
    ctx = RunContext(store=store, llm=llm, tracer=Tracer(store.run_id, "eval"), config=RunConfig(rfp_path=str(rfp)))
    ex = run_intake(ctx)
    key = yaml.safe_load((FIXTURES_DIR / slug / "answer_key.yaml").read_text())
    scores = score_fixture(key, ex, store.read_artifact("01_intake_report"))
    scores.update({"fixture": slug, "label": label, "model": llm.model_for("intake"), "run_id": store.run_id,
                   "cost_usd": round(llm.cost, 4)})
    return scores, llm.cost


def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "NO"
    return f"{v:.2f}" if isinstance(v, float) else str(v)


def print_table(rows: list[dict[str, Any]]) -> None:
    cols = [("fixture", lambda r: r["fixture"]), ("model", lambda r: r["model"].split("/")[-1]),
            ("kpiR", lambda r: r["kpis"]["recall"]), ("kpiP", lambda r: r["kpis"]["precision"]),
            ("kpiVal", lambda r: r["kpis"]["value_accuracy"]), ("conR", lambda r: r["constraints"]["recall"]),
            ("conP", lambda r: r["constraints"]["precision"]), ("kind", lambda r: r["constraints"]["kind_accuracy"]),
            ("slides", lambda r: r["deliverable_slides_ok"]), ("scopeR", lambda r: r["scope"]["recall"]),
            ("quotes", lambda r: r["quote_verification_rate"]), ("$", lambda r: f"{r['cost_usd']:.4f}")]
    widths = [max(len(name), *(len(_fmt(get(r))) for r in rows)) for name, get in cols]
    print("  ".join(name.ljust(w) for (name, _), w in zip(cols, widths)))
    for r in rows:
        print("  ".join(_fmt(get(r)).ljust(w) for (_, get), w in zip(cols, widths)))


def main() -> None:
    """Run the intake eval and write evals/results/intake_accuracy.json."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--fixtures", nargs="*", default=sorted(p.name for p in FIXTURES_DIR.iterdir() if (p / "answer_key.yaml").exists()))
    ap.add_argument("--compare-model", default="anthropic/claude-sonnet-5.5", help="intake model for the comparison run")
    ap.add_argument("--no-compare", action="store_true")
    args = ap.parse_args()
    os.environ.setdefault("RFP_TRACING", "0")
    profile = os.environ.get("RFP_PROFILE", "default")
    rows, total = [], 0.0
    for slug in args.fixtures:
        scores, cost = run_one(slug, None, profile)
        rows.append(scores)
        total += cost
    if not args.no_compare:
        scores, cost = run_one(COMPARE_FIXTURE, {"intake": args.compare_model}, "compare")
        rows.append(scores)
        total += cost
    print_table(rows)
    for r in rows:
        details = {k: r[k][f] for k, f in (("kpis", "missed"), ("kpis", "wrong_values"), ("constraints", "missed"),
                                           ("constraints", "kind_errors")) if r[k][f]}
        if details:
            print(f"\n{r['fixture']} ({r['model']}):", json.dumps(details, indent=1, ensure_ascii=False))
    print(f"\nlive LLM spend: ${total:.4f}")
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps({"profile": profile, "total_cost_usd": round(total, 4), "runs": rows}, indent=1, ensure_ascii=False))
    print(f"wrote {RESULTS.relative_to(Path(ROOT))}")


if __name__ == "__main__":
    main()
