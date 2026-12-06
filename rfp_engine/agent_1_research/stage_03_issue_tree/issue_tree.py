"""LLM builds the KPI driver tree, issue tree, root-cause hypotheses and research questions; code checks them."""

from __future__ import annotations

from rfp_engine.agent_1_research.stage_01_intake.schema import RFPExtraction
from rfp_engine.agent_1_research.stage_02_constraints.schema import ConstraintReview
from rfp_engine.core.briefs import constraint_review_brief, extraction_brief
from rfp_engine.core.context import RunContext
from rfp_engine.core.llm.structured import structured_checked

from .schema import IssueNode, IssueTree

STAGE = "03_issue_tree"
MIN_QUESTIONS = 6
MAX_QUERIES = 3


def validate_issue_tree(tree: IssueTree, ex: RFPExtraction, max_questions: int) -> list[str]:
    """Rule violations: KPI coverage, dangling ids, question / query counts."""
    errors: list[str] = []
    kpi_ids = {k.id for k in ex.kpis}
    node_ids = [n.id for n in tree.nodes]
    if len(set(node_ids)) != len(node_ids):
        errors.append("issue node ids must be unique")
    covered = {k for n in tree.nodes for k in n.kpi_ids}
    errors += [f"KPI {k} has no issue-tree branch; add at least one node for it" for k in sorted(kpi_ids - covered)]
    for n in tree.nodes:
        if n.parent_id and n.parent_id not in node_ids:
            errors.append(f"{n.id}: parent_id {n.parent_id} does not exist")
        errors += [f"{n.id}: unknown KPI id {k}" for k in n.kpi_ids if k not in kpi_ids]
    for rc in tree.root_causes:
        if not rc.kpi_ids:
            errors.append(f"{rc.id}: root cause must map to at least one KPI")
        errors += [f"{rc.id}: unknown KPI id {k}" for k in rc.kpi_ids if k not in kpi_ids]
        if rc.issue_id not in node_ids:
            errors.append(f"{rc.id}: issue_id {rc.issue_id} does not exist")
    n_q = len(tree.research_questions)
    if not MIN_QUESTIONS <= n_q <= max_questions:
        errors.append(f"research_questions: {n_q} given, need {MIN_QUESTIONS}-{max_questions}")
    for q in tree.research_questions:
        if not 1 <= len(q.search_queries) <= MAX_QUERIES:
            errors.append(f"{q.id}: needs 1-{MAX_QUERIES} search queries, has {len(q.search_queries)}")
        errors += [f"{q.id}: unknown KPI id {k}" for k in q.kpi_ids if k not in kpi_ids]
    return errors


def _trim(tree: IssueTree, ex: RFPExtraction, max_questions: int) -> IssueTree:
    """Deterministic clean-up after the repair round: cap question and query counts, drop unknown KPI ids."""
    kpi_ids = {k.id for k in ex.kpis}

    def known(ids: list[str]) -> list[str]:
        return [k for k in ids if k in kpi_ids]

    nodes = [n.model_copy(update={"kpi_ids": known(n.kpi_ids)}) for n in tree.nodes]
    rcs = [r.model_copy(update={"kpi_ids": known(r.kpi_ids)}) for r in tree.root_causes]
    qs = [q.model_copy(update={"search_queries": q.search_queries[:MAX_QUERIES], "kpi_ids": known(q.kpi_ids)})
          for q in tree.research_questions[:max_questions]]
    return tree.model_copy(update={"nodes": nodes, "root_causes": rcs, "research_questions": qs})


def _cover_kpis(ctx: RunContext, tree: IssueTree, ex: RFPExtraction) -> IssueTree:
    """Give every KPI the model still left uncovered after repair a root node flagged as not yet decomposed."""
    covered = {k for n in tree.nodes for k in n.kpi_ids}
    taken = {n.id for n in tree.nodes}
    nodes = list(tree.nodes)
    for k in ex.kpis:
        if k.id in covered:
            continue
        nid = next(f"I-{i:02d}" for i in range(len(nodes) + 1, 1000) if f"I-{i:02d}" not in taken)
        taken.add(nid)
        nodes.append(IssueNode(id=nid, parent_id="", kpi_ids=[k.id], question=f"What drives {k.name}, and how far can it move?",
                               hypothesis="Not yet decomposed: drivers to be structured in the diagnostic phase."))
        ctx.warn("research", STAGE, f"{k.id} had no issue-tree branch after repair; added placeholder node {nid}")
    return tree.model_copy(update={"nodes": nodes})


def build_issue_tree(ctx: RunContext, ex: RFPExtraction, review: ConstraintReview | None,
                     prior_questions: list | None = None) -> IssueTree:
    """Build the KPI driver tree, root-cause hypotheses and 6-10 research questions; writes artifact '03_issue_tree'.

    ``prior_questions`` (revision runs): the parent run's research questions, to be kept verbatim where still
    relevant so the frozen evidence pack covers them."""
    max_q = max(MIN_QUESTIONS, ctx.config.max_research_questions)
    ctx.say("research", STAGE, f"Structuring the problem: driver tree for {len(ex.kpis)} KPIs")
    tree, _ = structured_checked(
        ctx, "research", "research", "03_issue_tree", IssueTree, stage=STAGE,
        variables={"extraction": extraction_brief(ex), "constraint_review": constraint_review_brief(review),
                   "max_questions": max_q, "min_questions": MIN_QUESTIONS, "prior_questions": prior_questions or []},
        validate=lambda t: validate_issue_tree(t, ex, max_q),
    )
    tree = _cover_kpis(ctx, _trim(tree, ex, max_q), ex)
    ctx.store.write_artifact("03_issue_tree", tree)
    ctx.say("research", STAGE, f"Issue tree: {len(tree.nodes)} issues, {len(tree.root_causes)} root-cause hypotheses, "
            f"{len(tree.research_questions)} research questions")
    return tree
