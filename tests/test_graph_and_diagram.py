"""The LangGraph, the stage contracts and the docs generated from them: diagrams and stage tables stay in sync with the code,
and every stage header says what its STAGE contract says."""

import re
from pathlib import Path

import yaml

from rfp_engine import diagram
from rfp_engine.core.llm.prompts import prompt_files
from rfp_engine.core.runstore import ROOT
from rfp_engine.core.stage import KINDS
from rfp_engine.registry import AGENTS, STAGE_MODULES, STAGES


def test_generated_docs_are_fresh():
    stale = [str(p.relative_to(ROOT)) for p in diagram.stale_files()]
    assert not stale, f"Generated docs are stale: {stale} - run `uv run rfp diagram --write`"


def test_every_generated_file_is_checked():
    targets = {p.relative_to(ROOT).as_posix() for p in diagram._targets()}
    assert targets == {
        "docs/1_architecture.md",
        "README.md",
        "rfp_engine/agent_1_research/README.md",
        "rfp_engine/agent_2_strategy/README.md",
        "rfp_engine/agent_3_qa/README.md",
    }


def test_every_stage_appears_in_all_diagrams():
    ov, cf, df = diagram.overview_mermaid(), diagram.control_flow_mermaid(), diagram.data_flow_mermaid()
    for s in STAGES:
        assert s.label in ov, f"{s.id} missing from overview diagram"
        assert s.id in cf, f"{s.id} missing from control-flow diagram"
        assert f"s_{s.id}" in df, f"{s.id} missing from data-flow diagram"
    for label in AGENTS.values():
        assert label in ov


def test_quality_gate_loop_is_conditional():
    cf = diagram.control_flow_mermaid()
    assert "-.->" in cf and "revise" in cf and "done" in cf


def test_overview_shows_the_qa_loop_back_to_value_model_and_slides():
    ov = diagram.overview_mermaid()
    assert "qa -.->" in ov and "05 Value model" in ov.split("qa -.->", 1)[1] and "10 Slides" in ov.split("qa -.->", 1)[1]


def test_readme_overview_comes_before_quick_start():
    readme = (ROOT / "README.md").read_text()
    assert readme.index(diagram.OVERVIEW_MARKERS[0]) < readme.index("## Quick start")


# A markdown link: [text](target#L12 "title"); the anchor and the title are optional.
_LINK = re.compile(r'\[([^\]]*)\]\(([^)\s#]*)(?:#L(\d+))?(?:\s+"([^"]*)")?\)')


def _broken_links(markdown: str, base: Path) -> list[str]:
    """Links in ``markdown`` (relative to ``base``) whose file is missing, or whose #L anchor is not on the line that
    starts with the link title ("class RFPExtraction", "def build_slides")."""
    broken = []
    for text, target, line, title in _LINK.findall(markdown):
        if "://" in target or not target:
            continue
        path = base / target
        if not path.exists():
            broken.append(f"[{text}]({target}): no such file")
            continue
        if line:
            source = path.read_text().splitlines()
            got = source[int(line) - 1].lstrip() if int(line) <= len(source) else ""
            if not (re.fullmatch(r"(class|def) \w+", title) and re.match(rf"{title}\b", got)):
                broken.append(f"[{text}]({target}#L{line} \"{title}\"): line {line} is {got!r}")
    return broken


def test_stage_contracts_have_one_row_per_stage_and_links_resolve():
    for base, agent, n in [(ROOT / "docs", None, len(STAGES))] + [
        (diagram.PACKAGE_DIR / folder, agent, sum(s.agent == agent for s in STAGES))
        for agent, folder in diagram.AGENT_FOLDER.items()
    ]:
        table = diagram.stage_contracts_markdown(base, agent=agent)
        assert len(table.splitlines()) == n + 2
        assert "Why it exists" in table.splitlines()[0]
        assert not _broken_links(table, base), f"broken links (relative to {base}): {_broken_links(table, base)}"


def test_every_contract_artifact_links_to_its_definition():
    """Every artifact a STAGE contract reads or writes has a definition to link to, and runner.ARTIFACTS types are
    linked to their own schema class (list[X] -> X)."""
    from typing import get_args, get_origin

    from rfp_engine.runner import ARTIFACTS

    names = {item.split(".")[0] for s in STAGES for item in (*s.reads, *s.writes, *s.rewrites)}
    for name in sorted(names - set(diagram.SPECIAL_NAMES)):
        path, line, title = diagram.definition_of(name)
        assert path.exists(), name
        if line is not None:
            assert path.read_text().splitlines()[line - 1].lstrip().startswith(title), f"{name}: line {line} is not {title}"
    for name, (_attr, tp) in ARTIFACTS.items():
        cls = get_args(tp)[0] if get_origin(tp) is list else tp
        assert diagram.definition_of(name)[2] == f"class {cls.__name__}", name


def test_what_it_does_comes_from_the_stage_header():
    for s in STAGES:
        text = diagram.what_it_does(s)
        assert text and not text.startswith("Stage "), f"{s.id}: no 'What it does:' line in its header"


def test_why_it_exists_comes_from_the_stage_header():
    for s in STAGES:
        assert diagram.why_it_exists(s), f"{s.id}: no 'Why:' line in its header"


def test_model_roles_match_config():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    assert set(diagram.ROLE_STAGES) == set(cfg["models"])
    stage_ids = {s.id for s in STAGES}
    assert all(set(ids) <= stage_ids for ids in diagram.ROLE_STAGES.values())


def test_docs_links_resolve():
    """Relative links in the docs (hand-written and generated) point at files that exist, and every #L anchor points at
    the line that starts with the link title ("class X" / "def f")."""
    docs = [ROOT / "README.md", *(ROOT / "docs").glob("*.md"), *(ROOT / "rfp_engine").glob("agent_*/README.md")]
    for doc in docs:
        broken = _broken_links(doc.read_text(), doc.parent)
        assert not broken, f"{doc.relative_to(ROOT)}: {broken}"


# --------------------------------------------------------------------------- stage headers

# Plain words a header may use for the special entries of a contract.
_SPECIAL = {"RFP text": "rfp_text", "QA feedback": "feedback", "all artifacts": "*"}


def _header_field(doc: str, key: str) -> str:
    """The value of a "Key:" line in a stage header, joined with its indented continuation lines."""
    m = re.search(rf"^{key}:[ \t]*(.*(?:\n[ \t]+\S.*)*)", doc, flags=re.MULTILINE)
    assert m, f"no '{key}:' line"
    return " ".join(m.group(1).split())


def _header_list(text: str) -> tuple[str, ...]:
    """'01_extraction (kpis, client), 04_evidence, QA feedback; note' -> ('01_extraction.kpis', '01_extraction.client', ...).

    Everything after the first ';' is a free-text note and is ignored.
    """
    text = text.split(";", 1)[0]
    if text.strip() == "none":
        return ()
    items, depth, current = [], 0, ""
    for ch in text + ",":
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            items.append(current.strip())
            current = ""
        else:
            current += ch
    out: list[str] = []
    for item in items:
        m = re.fullmatch(r"(.+?)\s*(?:\((.*)\))?", item)
        name = _SPECIAL.get(m.group(1), m.group(1))
        fields = [f.strip() for f in m.group(2).split(",")] if m.group(2) else []
        out += [f"{name}.{f}" for f in fields] or [name]
    return tuple(out)


def test_stage_headers_match_contracts():
    """Each stage.py header names the stage, its agent, and exactly the reads, writes and prompts of its STAGE contract."""
    prompts = prompt_files()
    for module in STAGE_MODULES:
        s, doc = module.STAGE, module.__doc__ or ""
        assert doc.splitlines()[0] == f"Stage {s.number:02d} · {s.title} — {AGENTS[s.agent]}", s.id
        assert _header_field(doc, "Why"), f"{s.id}: empty 'Why:' line"
        assert doc.index("\nWhy:") < doc.index("\nReads:"), f"{s.id}: 'Why:' must come after 'What it does:', before 'Reads:'"
        assert _header_list(_header_field(doc, "Reads")) == s.reads, f"{s.id}: Reads line does not match STAGE.reads"
        assert _header_list(_header_field(doc, "Writes")) == s.writes, f"{s.id}: Writes line does not match STAGE.writes"
        for name in s.rewrites:
            assert name in _header_field(doc, "Writes").split(";", 1)[-1], f"{s.id}: Writes line does not mention rewrite {name}"
        expected_prompts = ", ".join(prompts[p].name for p in s.prompts) or "none"
        assert _header_field(doc, "Prompt") == expected_prompts, f"{s.id}: Prompt line does not match STAGE.prompts"
        assert s.kind in KINDS, f"{s.id}: unknown kind {s.kind}"
        assert _header_field(doc, "Kind").startswith(f"{s.kind} — "), f"{s.id}: Kind line does not start with '{s.kind} — '"


def test_every_stage_has_a_test_file():
    """tests/ mirrors the code: one tests/<agent folder>/test_stage_NN_name.py per stage folder."""
    for module in STAGE_MODULES:
        folder = Path(module.__file__).parent
        test_file = ROOT / "tests" / folder.parent.name / f"test_{folder.name}.py"
        assert test_file.exists(), f"missing {test_file.relative_to(ROOT)}"
