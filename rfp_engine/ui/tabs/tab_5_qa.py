"""Run tab 5 · QA: gate history (stage 14), deterministic checks (stage 12), critic rubric scores and verdicts (stage 13)
and the objection ledger.

Codes (D1-D12, severities, gate decisions, objection statuses, ...) are labelled from ``rfp_engine.ui.glossary`` so they
read the same as on every other tab. Display only: stored values are never changed.
"""

from __future__ import annotations

from collections import Counter
from functools import partial

import pandas as pd
import streamlit as st

from rfp_engine.ui import glossary
from rfp_engine.ui.data import RunData
from rfp_engine.ui.glossary import MIN_RUBRIC
from rfp_engine.ui.helpers import GATE_COLOURS, VERDICT_TINTS, md, not_yet, table

_BLOCKING = ("blocker", "major")
# light cell tints per gate colour; the decision text itself carries the meaning (never colour alone)
_TINTS = {"green": VERDICT_TINTS["realistic"], "orange": VERDICT_TINTS["stretch"], "red": VERDICT_TINTS["unrealistic"]}
_BELOW = "✗"  # marks a rubric score under the gate's bar

_GATE_HELP = {
    "round": "QA round, counted from 1. One round = 12 Checks → 13 Critique → 14 Gate.",
    "checks passed": "Passed / all check results this round. D5 has one row per client constraint, so the total "
                     "can be more than 12 (e.g. 17). Minor checks count here but never block.",
    "rubric min": f"Lowest score from both critics (1-5). The gate needs ≥ {MIN_RUBRIC}. "
                  "'not assessed' = no critic ran (stored as 0.0, not a real score).",
    "open blockers": "Blocker objections raised THIS round. Includes one per target of each failed blocker check "
                     "(up to 6 per check), so one failed check can add several. Any > 0 blocks a pass.",
    "open majors": "Major objections raised THIS round, incl. one per target of each failed major check (up to 6 "
                   "per check). Any > 0 blocks a pass.",
    "reason": "Each pass rule that was missed. 'Blocking' = blocker or major. 'iteration cap N reached' = force_exit.",
}


def render(run: RunData) -> None:
    """Gate history, deterministic checks per round, rubric scores, objection ledger and critic verdicts."""
    cap = run.config.max_qa_rounds if run.config else None
    glossary.legend(
        "gate", "gate_rule", "check", "severity", "objection_status", "raised_by", "owner", "category", "rubric",
        intro="Each QA round: code checks (D1-D12) → two LLM critics score and object → the gate decides. "
              + (f"This run allows **{cap}** rounds." if cap else "Round cap not recorded for this run."),
        extra=[(glossary.name("term", k), glossary.meaning("term", k)) for k in ("would_sign", "not_resolved", "rebuttal")]
        + [("Routed to", "Owners who must answer this round's blocking issues. Not the rework route (Live/Revise tabs)."),
           ("Partner R1, CEO R2 …", "Critic and QA round of a rubric score column."),
           (_BELOW, f"Rubric score below {MIN_RUBRIC}: blocks a pass.")],
    )
    rounds = run.qa_rounds
    if not rounds and not run.objections:
        not_yet("QA results", "12_checks")
        return
    _gate_box(cap)
    st.subheader("Gate history")
    if run.gate_history:
        df = pd.DataFrame([{
            "round": g.round,
            "decision": glossary.label("gate", g.decision),
            "checks passed": f"{sum(c.passed for c in g.checks)}/{len(g.checks)}",
            "rubric min": f"{g.rubric_min:.1f}" if (g.partner_scores or g.ceo_scores or g.rubric_min) else "not assessed",
            "open blockers": g.open_blockers, "open majors": g.open_majors,
            "routed to": ", ".join(glossary.name("owner", o) for o in g.route_to),
            "reason": g.reason} for g in run.gate_history])
        decisions = [g.decision for g in run.gate_history]
        styled = df.style.apply(lambda col: [_tint(d) for d in decisions], subset=["decision"])
        cfg = {k: st.column_config.Column(k, help=md(v)) for k, v in _GATE_HELP.items()}
        cfg["decision"] = st.column_config.Column("decision", help=glossary.help_text("gate"))
        cfg["routed to"] = st.column_config.Column("routed to", help=glossary.help_text("owner")
                                                   + "  \nSorted owners of open blocking objections and failed checks.")
        table(styled, hide_index=True, width="stretch", column_config=cfg)
    else:
        st.caption("No gate decision yet.")
    if rounds:
        rnd = st.segmented_control("QA round", rounds, default=rounds[-1], format_func=lambda r: f"Round {r}", required=True,
                                   key=f"qa_round_{run.run_id}", help="Switches the checks table and the critics' comments. "
                                   "The rubric table and the ledger show every round.")
        cols = st.columns([3, 2], gap="large")
        with cols[0]:
            st.markdown("**Deterministic checks**")
            _checks_table(run, rnd)
        with cols[1]:
            st.markdown("**Rubric scores (1-5)**")
            rubric = _rubric_frame(run)
            if rubric.empty:
                st.caption("No critiques yet.")
            else:
                cfg = {"_index": st.column_config.Column("criterion", help=glossary.help_text("rubric"))}
                cfg |= {c: st.column_config.Column(c, help=f"{_persona_help(c)} 1 poor · 3 acceptable · 5 exemplary. "
                                                            f"{_BELOW} = below {MIN_RUBRIC}.") for c in rubric.columns}
                table(rubric.style.map(lambda v: f"background-color: {VERDICT_TINTS['unrealistic']}" if _BELOW in str(v) else ""),
                      width="stretch", column_config=cfg)
                st.caption(md(f"{_BELOW} = below {MIN_RUBRIC}, the lowest score the gate accepts."))
        _critics_said(run, rnd)
    _objection_ledger(run)


def _tint(decision: str) -> str:
    colour = GATE_COLOURS.get(decision)
    return f"background-color: {_TINTS[colour]}" if colour in _TINTS else ""


def _gate_box(cap: int | None) -> None:
    """Three lines: the pass rules, revise, force_exit at this run's round cap."""
    rule = partial(glossary.name, "gate_rule")
    at_cap = f"round {cap} of {cap}" if cap else "the round cap"
    with st.container(border=True):
        st.markdown(md(
            "**How the gate decides** (end of each round)\n\n"
            f"1. **pass** ({glossary.name('gate', 'pass')}) needs all three: {rule('checks')} · {rule('objections')} · "
            f"{rule('rubric')}.\n"
            f"2. Miss any one → **revise** ({glossary.name('gate', 'revise')}): fixes go back, another round runs.\n"
            f"3. Still failing at {at_cap} → **force_exit** ({glossary.name('gate', 'force_exit')}): "
            "blocker/major objections still open go on an Open issues slide."))


def _checks_table(run: RunData, rnd: int) -> None:
    checks = run.checks(rnd)
    if not checks:
        st.caption("Checks not written for this round.")
        return
    rows = []
    for c in checks:
        plain = glossary.name("check", c.check_id)
        # result columns first, so they are visible without scrolling sideways; "checked" (long text) last
        rows.append({"check": glossary.label("check", c.check_id), "passed": c.passed,
                     "blocks pass": _blocks(c.passed, c.severity), "severity": glossary.label("severity", c.severity),
                     "targets": ", ".join(c.target_ids), "detail": c.detail,
                     "checked": "" if c.name == plain else c.name})
    table(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
        "check": st.column_config.Column("check", help="Code-only check (no LLM). D5 has one row per client constraint "
                                                        "(D5:C-xx). Full list in 'How to read this tab'."),
        "checked": st.column_config.Column("checked", help="What this row tested, when it adds to the check name "
                                                            "(e.g. the client constraint for D5)."),
        "passed": st.column_config.CheckboxColumn("passed", help="Ticked = passed."),
        "blocks pass": st.column_config.Column("blocks pass", help="Yes = failed and blocker/major, so the gate can't pass. "
                                                                    "A failed minor check never blocks."),
        "severity": st.column_config.Column("severity", help=glossary.help_text("severity")),
        "targets": st.column_config.Column("targets", help="Ids at fault. The prefix says the kind: SL- slide, LV- lever, "
                                                            "CL- claim, EV- evidence (see Glossary)."),
        "detail": st.column_config.Column("detail", help="What the check found."),
    })


def _blocks(passed: bool, severity: str) -> str:
    if passed:
        return ""
    return "yes" if severity in _BLOCKING else "no (minor)"


def _persona_help(column: str) -> str:
    persona, _, rnd = column.rpartition(" R")
    key = "ceo" if persona == "CEO" else "partner"
    return f"{glossary.name('raised_by', key)}, QA round {rnd}."


def _rubric_frame(run: RunData) -> pd.DataFrame:
    """Criteria (rubric order, plain names) × critic-round columns; scores below the bar get a text marker."""
    rows = []
    for rnd in run.qa_rounds:
        for persona in ("partner", "ceo"):
            crit = run.critique(persona, rnd)
            for s in crit.rubric if crit else []:
                rows.append({"criterion": s.criterion, "column": f"{persona.title() if persona == 'partner' else 'CEO'} R{rnd}",
                             "score": s.score})
    if not rows:
        return pd.DataFrame()
    order = list(dict.fromkeys(r["column"] for r in rows))
    wide = pd.DataFrame(rows).pivot_table(index="criterion", columns="column", values="score", aggfunc="first")[order]
    known = list(glossary.GROUPS["rubric"].entries)
    wide = wide.reindex([c for c in known if c in wide.index] + [c for c in wide.index if c not in known])
    wide.index = [glossary.name("rubric", c).replace("_", " ") for c in wide.index]
    wide.index.name = "criterion"
    return wide.map(_score_cell)


def _score_cell(score: float) -> str:
    if pd.isna(score):
        return ""
    s = f"{score:g}"
    return f"{s} {_BELOW}" if score < MIN_RUBRIC else s


def _critics_said(run: RunData, rnd: int) -> None:
    st.markdown("**What the critics said**")
    cols = st.columns(2, gap="large")
    for col, persona, title in ((cols[0], "partner", "Partner"), (cols[1], "ceo", "CEO")):
        crit = run.critique(persona, rnd)
        with col.container(border=True):
            if crit is None:
                st.caption(f"{title}: no critique for round {rnd}.")
                continue
            st.badge("would sign" if crit.would_sign else "would not sign", color="green" if crit.would_sign else "orange",
                     help=glossary.meaning("term", "would_sign"))
            st.markdown(f"**{title}:** {md(crit.persona_summary)}")
            for o in crit.objections:
                kind = glossary.id_label(o.target_id)
                st.markdown(f"- `{o.severity}` {glossary.name('category', o.category)} on `{o.target_id}`"
                            f"{f' ({kind})' if kind else ''}: {md(o.finding)} *Fix:* {md(o.required_fix)}")
            with st.expander("Rubric rationale"):
                for s in crit.rubric:
                    st.caption(f"{glossary.name('rubric', s.criterion).replace('_', ' ')} {s.score}/5: {md(s.rationale)}")


_LEDGER_HELP = {
    "id": "OBJ-<round>-<number>, e.g. OBJ-02-05 = round 2, objection 5. Failed checks first, then Partner, then CEO.",
    "round": "QA round the objection was raised in.",
    "target": "Id at fault: SL- slide, LV- lever, CL- claim, EV- evidence, C- constraint; DECK = the whole deck.",
    "finding": "What is wrong. 'Not resolved: …' = a critic says an earlier planned fix didn't hold. "
               "Failed-check rows start with the check name.",
    "required fix": "What the critic or check asks for.",
    "response": "The authors' answer (stage 15 Respond): the planned fix, or the rebuttal.",
    "response evidence": "Ids the authors cite in their answer.",
}


def _objection_ledger(run: RunData) -> None:
    st.subheader("Objection ledger")
    objs = run.objections
    if not objs:
        st.caption("No objections raised.")
        return
    counts = Counter(o.status for o in objs)
    status_name = partial(glossary.name, "objection_status")
    st.caption(" · ".join(f"{status_name(k)}: {v}" for k, v in counts.most_common()))
    reraised = sum(1 for o in objs if o.finding.lstrip().lower().startswith("not resolved"))
    st.caption(md(f"'{status_name('fixed')}' is not verified: an issue that wasn't fixed comes back next round as a new "
                  "row. Critics prefix it 'Not resolved: …'"
                  + (f" ({reraised} of {len(objs)} rows here)" if reraised else "")
                  + "; a failed check just fails again."))
    status_f = st.multiselect("Status", sorted(counts), default=sorted(counts), format_func=status_name,
                              key=f"obj_status_{run.run_id}", help=glossary.help_text("objection_status", sorted(counts)))
    df = pd.DataFrame([{"id": o.id, "round": o.round, "raised by": glossary.name("raised_by", o.raised_by),
                        "severity": o.severity, "category": glossary.name("category", o.category), "target": o.target_id,
                        "status": status_name(o.status), "owner": glossary.name("owner", o.owner), "finding": o.finding,
                        "required fix": o.required_fix, "response": o.response,
                        "response evidence": ", ".join(o.response_evidence_ids)}
                       for o in objs if o.status in status_f])
    cfg = {k: st.column_config.Column(k, help=md(v)) for k, v in _LEDGER_HELP.items()}
    for col, group in (("raised by", "raised_by"), ("severity", "severity"), ("category", "category"),
                       ("status", "objection_status"), ("owner", "owner")):
        cfg[col] = st.column_config.Column(col, help=glossary.help_text(group))
    table(df, hide_index=True, width="stretch", column_config=cfg)
