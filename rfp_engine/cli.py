"""Command line: `rfp run`, `rfp revise`, `rfp runs`, `rfp show`, `rfp diagram`.

Examples
    uv run rfp run examples/rfps/horizon_retail/rfp.md --label horizon
    uv run rfp run path/to/any_rfp.pdf --profile dev --rounds 2
    uv run rfp revise <run_id> "Investment cap is now $6M; add a private-label workstream"
    uv run rfp revise <run_id> --file examples/rfps/horizon_retail/revision.md
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import threading
import time
from pathlib import Path

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from rfp_engine.core.runstore import RunStore, list_runs

console = Console()
AGENT_COLOURS = {"research": "blue", "strategy": "dark_orange", "qa": "green", "value": "magenta", "render": "cyan", "system": "white"}


def _follow(run_id: str, done: threading.Event) -> None:
    from .registry import stage_label

    store = RunStore(run_id, create=False)
    seq = 0
    while True:
        for ev in store.events(after_seq=seq):
            seq = ev.seq
            if ev.type == "llm_call":
                continue
            colour = AGENT_COLOURS.get(ev.agent, "white")
            style = "bold red" if ev.type == "error" else "yellow" if ev.type in ("warning", "objection_raised") else ""
            where = stage_label(ev.stage, str(ev.data.get("step", "")))  # "05 Value model · levers"
            console.print(f"[dim]{ev.ts[11:19]}[/] [{colour}]{ev.agent:>8}[/] [dim]{escape(where):<26}[/] [{style or 'none'}]{escape(ev.message)}[/]")
        if done.is_set():
            break
        time.sleep(0.5)


def _run_and_follow(config) -> str:
    from .runner import _execute, _prepare

    run_id, _ = _prepare(config)
    console.print(f"[bold]Run[/] {run_id}  →  runs/{run_id}/")
    done = threading.Event()
    t = threading.Thread(target=_follow, args=(run_id, done), daemon=True)
    t.start()
    try:
        _execute(run_id)
    finally:
        time.sleep(0.6)
        done.set()
        t.join(timeout=3)
    _summary(run_id)
    return run_id


def _summary(run_id: str) -> None:
    m = RunStore(run_id, create=False).manifest()
    if not m:
        return
    t = Table(title=f"Run {run_id}", show_header=False)
    t.add_row("status", m.status)
    t.add_row("cost", f"${m.total_cost_usd:.2f} ({m.llm_calls} LLM calls)")
    t.add_row("gate", " → ".join(m.gate_decisions) or "-")
    if m.reused_stages:
        t.add_row("reused stages", ", ".join(m.reused_stages))
    t.add_row("deck", f"runs/{run_id}/deck/deck.pptx")
    console.print(t)


def cmd_run(a: argparse.Namespace) -> None:
    from rfp_engine.core.llm.client import load_config
    from rfp_engine.core.schemas.run import RunConfig

    from .runner import resolve_models

    lim = load_config().get("limits", {})
    pick = lambda v, key, fallback: v if v is not None else lim.get(key, fallback)
    cfg = RunConfig(rfp_path=str(Path(a.rfp).resolve()), run_label=a.label or Path(a.rfp).parent.name, models=resolve_models(a.profile),
                    max_qa_rounds=pick(a.rounds, "max_qa_rounds", 3), max_cost_usd=pick(a.max_cost, "max_cost_usd_per_run", 8.0),
                    evidence_mode="frozen" if a.pack else "live", evidence_pack_id=a.pack,
                    max_research_questions=pick(a.questions, "max_research_questions", 10),
                    max_sources_per_question=pick(a.sources, "max_sources_per_question", 4))
    _run_and_follow(cfg)


def cmd_revise(a: argparse.Namespace) -> None:
    from .runner import revision_config

    text = a.change or ""
    if a.file:
        raw = Path(a.file).read_text()
        text = re.split(r"\n#+\s*Expected impact", raw, flags=re.IGNORECASE)[0]  # never leak evaluation notes into the request
    if not text.strip():
        sys.exit("Provide a change request (text or --file)")
    opts = {k: v for k, v in (("max_qa_rounds", a.rounds), ("max_cost_usd", a.max_cost)) if v is not None}
    _run_and_follow(revision_config(a.run_id, text, opts or None))


def cmd_runs(_: argparse.Namespace) -> None:
    t = Table("run id", "label", "status", "cost", "gate", "parent")
    for m in list_runs()[:30]:
        t.add_row(m.run_id, m.label, m.status, f"${m.total_cost_usd:.2f}", "→".join(m.gate_decisions), m.parent_run_id or "")
    console.print(t)


def cmd_diagram(a: argparse.Namespace) -> None:
    from .diagram import architecture_markdown, write_all

    if a.write:
        for p in write_all():
            console.print(f"wrote {p}")
    else:
        console.print(architecture_markdown(), markup=False)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="rfp", description="Multi-agent RFP → evidence-backed proposal deck")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run the full pipeline on an RFP file (.pdf/.docx/.md/.txt)")
    r.add_argument("rfp")
    r.add_argument("--label", default="")
    r.add_argument("--profile", default=None, help="model profile from config.yaml (e.g. dev)")
    r.add_argument("--rounds", type=int, default=None, help="max QA rounds (default: config.yaml limits)")
    r.add_argument("--max-cost", type=float, default=None, help="hard USD stop for this run (default: config.yaml limits)")
    r.add_argument("--questions", type=int, default=None, help="max research questions (default: config.yaml limits)")
    r.add_argument("--sources", type=int, default=None, help="max candidate sources per research question")
    r.add_argument("--pack", default=None, help="reuse a frozen evidence pack id")
    r.set_defaults(fn=cmd_run)
    v = sub.add_parser("revise", help="re-run a previous run against a change request")
    v.add_argument("run_id")
    v.add_argument("change", nargs="?", default="")
    v.add_argument("--file", default=None)
    v.add_argument("--rounds", type=int, default=None, help="max QA rounds (default: the parent run's)")
    v.add_argument("--max-cost", type=float, default=None, help="hard USD stop for this run (default: the parent run's)")
    v.set_defaults(fn=cmd_revise)
    sub.add_parser("runs", help="list runs").set_defaults(fn=cmd_runs)
    d = sub.add_parser("diagram", help="print / write the generated architecture diagrams")
    d.add_argument("--write", action="store_true")
    d.set_defaults(fn=cmd_diagram)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
