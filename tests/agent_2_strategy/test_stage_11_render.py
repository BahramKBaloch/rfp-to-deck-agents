"""Stage 11 Render: the deck renderer; sample decks render cleanly, layout checks catch real problems."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches, Pt

from rfp_engine.agent_2_strategy.stage_10_slides.schema import Bullet, ChartSpec, DeckSpec, Series
from rfp_engine.agent_2_strategy.stage_11_render.charts import scale_chart, waterfall_steps, wrap_categories
from rfp_engine.agent_2_strategy.stage_11_render.convert import find_soffice, to_pdf_and_thumbs
from rfp_engine.agent_2_strategy.stage_11_render.layout_check import Para, Run, block_height_in, count_lines, layout_issues
from rfp_engine.agent_2_strategy.stage_11_render.renderer import clip_property, kpi_parts, render_deck, xml_safe_deck
from rfp_engine.agent_2_strategy.stage_11_render.theme import DEFAULT_THEME, rag_status
from rfp_engine.core.schemas.common import NumberRef

os.environ.setdefault("RFP_TRACING", "0")

DECKS = Path(__file__).resolve().parents[1] / "fixtures"
SAMPLES = {"sample_deck": ("USD", 12), "sample_deck_2": ("GBP", 8)}


def _load(name: str) -> DeckSpec:
    return DeckSpec.model_validate_json((DECKS / f"{name}.json").read_text())


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """Render both sample decks once (no PDF conversion, to keep the suite fast)."""
    out = {}
    for name, (currency, _) in SAMPLES.items():
        out[name] = render_deck(_load(name), tmp_path_factory.mktemp(name), currency=currency, thumbnails=False)
    return out


# ---------------------------------------------------------------------------------------------------------
# Sample decks
# ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", SAMPLES)
def test_sample_renders_clean(rendered: dict, name: str) -> None:
    result = rendered[name]
    assert result.pptx_path.exists()
    assert result.issues == []
    assert layout_issues(result.pptx_path) == []


@pytest.mark.parametrize("name", SAMPLES)
def test_slide_count_and_16x9(rendered: dict, name: str) -> None:
    prs = Presentation(str(rendered[name].pptx_path))
    assert len(prs.slides) == SAMPLES[name][1]
    assert prs.slide_width == Inches(13.333) or abs(prs.slide_width / prs.slide_height - 16 / 9) < 0.01
    assert abs(prs.slide_width / 914400 - 13.333) < 0.01 and abs(prs.slide_height / 914400 - 7.5) < 0.01


@pytest.mark.parametrize("name", SAMPLES)
def test_every_slide_has_two_columns(rendered: dict, name: str) -> None:
    prs = Presentation(str(rendered[name].pptx_path))
    for idx, slide in enumerate(prs.slides, start=1):
        sides = {s.name.split(":")[0] for s in slide.shapes if not s.name.startswith("frame:")}
        assert {"L", "R"} <= sides, f"slide {idx} columns: {sides}"
        left = [s for s in slide.shapes if s.name.startswith("L:")]
        right = [s for s in slide.shapes if s.name.startswith("R:")]
        assert max(s.left + s.width for s in left) < min(s.left for s in right), f"slide {idx}: columns overlap"


def test_waterfall_renders_as_stacked_column(rendered: dict) -> None:
    prs = Presentation(str(rendered["sample_deck"].pptx_path))
    charts = [s.chart for s in prs.slides[4].shapes if s.has_chart]
    assert len(charts) == 1
    plot = charts[0].plots[0]
    assert [s.name for s in plot.series] == ["base", "increase", "decrease", "total", "labels"]
    categories = list(plot.categories)
    assert categories[-1] == "Total"
    total = plot.series[3].values
    assert total[-1] == pytest.approx(32.0)
    assert plot.series[0].format.fill.type is not None  # invisible base has an explicit (background) fill


def test_rag_table_cells_are_filled(rendered: dict) -> None:
    prs = Presentation(str(rendered["sample_deck"].pptx_path))
    tables = [s.table for s in prs.slides[10].shapes if s.has_table]
    assert len(tables) == 1
    table, pal = tables[0], DEFAULT_THEME.palette
    assert str(table.cell(0, 0).fill.fore_color.rgb) == pal.navy
    rating = {table.cell(i, 3).text: str(table.cell(i, 3).fill.fore_color.rgb) for i in range(1, len(table.rows))}
    assert rating == {"Red": pal.rag_red, "Amber": pal.rag_amber, "Green": pal.rag_green}


def test_notes_carry_trace_ids(rendered: dict) -> None:
    prs = Presentation(str(rendered["sample_deck"].pptx_path))
    notes = prs.slides[1].notes_slide.notes_text_frame.text
    assert "EV-003" in notes and "CL-01" in notes and "R-03" in notes
    slide_text = " ".join(s.text_frame.text for s in prs.slides[1].shapes if s.has_text_frame)
    assert "EV-003" not in slide_text.replace("EV-003, EV-007", "")  # ids only in the footnote source line, not body


def test_pdf_and_thumbnails(tmp_path: Path) -> None:
    if find_soffice() is None:
        pytest.skip("LibreOffice not installed")
    result = render_deck(_load("sample_deck_2"), tmp_path, currency="GBP", thumbnails=True)
    assert result.pdf_path is not None and result.pdf_path.exists()
    assert len(result.thumb_paths) == 8
    assert result.issues == []


# ---------------------------------------------------------------------------------------------------------
# Robustness: hostile specs never spill, and every compromise is reported
# ---------------------------------------------------------------------------------------------------------


def _stress_deck() -> DeckSpec:
    data = json.loads((DECKS / "sample_deck.json").read_text())
    s = data["slides"]
    s[1]["action_title"] = "A very long action title " * 12
    s[1]["left"]["bullets"] = [{"text": "Lead-in: " + "lots of words " * 40, "claim_ids": [], "numbers": []}] * 8
    s[6]["left"]["table"]["rows"] = [["Metric with a long descriptive name " * 3, "1", "2", "3", "EV-001"]] * 20
    s[2]["left"]["chart"]["series"][0]["values"] = [1, 2]  # fewer values than categories
    s[3]["callouts"] = [
        {"kind": k, "text": "Callout " * 30} for k in ("assumption", "data_gap", "risk", "vendor_reported", "client_ask")
    ] * 2
    s[4]["right"]["bullets"] = s[4]["right"]["bullets"] * 3  # 12 KPI tiles
    return DeckSpec.model_validate(data)


def test_stress_deck_truncates_and_reports(tmp_path: Path) -> None:
    result = render_deck(_stress_deck(), tmp_path, thumbnails=False)
    text = "\n".join(result.issues)
    assert "action title" in text and "truncated" in text
    assert "row(s) dropped" in text
    assert "padded/trimmed" in text
    assert "callout(s) dropped" in text
    assert "tile(s) dropped" in text
    assert layout_issues(result.pptx_path) == []  # compromises reported, but nothing spills or overlaps


def test_currency_mismatch_is_flagged(tmp_path: Path) -> None:
    result = render_deck(_load("sample_deck"), tmp_path, currency="GBP", thumbnails=False)
    assert any("currency symbol" in i and "$" in i for i in result.issues)


def test_empty_column_is_reported(tmp_path: Path) -> None:
    data = json.loads((DECKS / "sample_deck_2.json").read_text())
    data["slides"][2]["right"]["bullets"] = []
    result = render_deck(DeckSpec.model_validate(data), tmp_path, currency="GBP", thumbnails=False)
    assert any("R column (bullets) has no text" in i for i in result.issues)
    assert any("fewer than 2 content columns" in i for i in result.issues)


# ---------------------------------------------------------------------------------------------------------
# layout_issues on hand-made broken decks
# ---------------------------------------------------------------------------------------------------------


def test_layout_issues_detects_problems(tmp_path: Path) -> None:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(0.5))
    box.name = "crowded"
    box.text_frame.word_wrap = True
    run = box.text_frame.paragraphs[0].add_run()
    run.text, run.font.size = "word " * 80, Pt(14)
    other = slide.shapes.add_textbox(Inches(2), Inches(1.2), Inches(3), Inches(1))
    other.name = "overlapper"
    off = slide.shapes.add_textbox(Inches(12), Inches(6), Inches(3), Inches(1))
    off.name = "offslide"
    single = prs.slides.add_slide(prs.slide_layouts[6])
    single.shapes.add_textbox(Inches(1), Inches(2), Inches(11), Inches(3)).name = "wide"
    path = tmp_path / "bad.pptx"
    prs.save(str(path))
    issues = layout_issues(path)
    first = "\n".join(i for i in issues if i.startswith("slide 1:"))
    assert "'crowded' text overflows" in first
    assert "'crowded' overlaps 'overlapper'" in first
    assert "'offslide' extends outside the slide" in first
    assert "slide 2: fewer than 2 content columns" in issues


# ---------------------------------------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------------------------------------


def test_waterfall_steps_adds_total_and_handles_negatives() -> None:
    steps = waterfall_steps(["A", "B", "C"], [10.0, -3.0, 5.0])
    assert steps.categories == ["A", "B", "C", "Total"]
    assert steps.base == [0.0, 7.0, 7.0, None]
    assert steps.up == [10.0, None, 5.0, None]
    assert steps.down == [None, 3.0, None, None]
    assert steps.total == [None, None, None, 12.0]
    assert steps.labels(lambda v: f"{v:.0f}") == ["+10", "−3", "+5", "12"]


def test_waterfall_steps_uses_given_total() -> None:
    steps = waterfall_steps(["A", "B", "Net"], [4.0, 6.0, 10.0])
    assert steps.categories == ["A", "B", "Net"]
    assert steps.total == [None, None, 10.0]


@pytest.mark.parametrize(
    ("cell", "status"),
    [("R", "R"), ("Amber", "A"), ("green", "G"), ("Stretch", "A"), ("Unrealistic", "R"), ("On track", "G"), ("n/a", None), ("", None)],
)
def test_rag_status(cell: str, status: str | None) -> None:
    assert rag_status(cell) == status


def test_kpi_parts() -> None:
    ref = NumberRef(value=7.4e6, unit="currency", display="£7.4M", source="CALC:x")
    assert kpi_parts(Bullet(text="£7.4M total investment", claim_ids=[], numbers=[ref]), "GBP") == ("£7.4M", "total investment")
    assert kpi_parts(Bullet(text="4.3x three-year ROI", claim_ids=[], numbers=[]), "USD") == ("4.3x", "three-year ROI")
    blank = NumberRef(value=2.5e6, unit="currency", display="", source="CALC:y")
    assert kpi_parts(Bullet(text="Savings", claim_ids=[], numbers=[blank]), "EUR") == ("€2.5M", "Savings")


def test_measurement_wraps_and_breaks_long_words() -> None:
    assert count_lines((Run("short", 12),), 3.0) == 1
    assert count_lines((Run("word " * 50, 12),), 3.0) > 3
    assert count_lines((Run("x" * 200, 12),), 1.0) >= 10  # unbreakable token still wraps
    one = block_height_in([Para((Run("a", 12),))], 3.0)
    two = block_height_in([Para((Run("a", 12),), space_after=6), Para((Run("b", 12),))], 3.0)
    assert two == pytest.approx(2 * one + 6 / 72)


def test_wrap_categories_only_long_labels() -> None:
    cats = wrap_categories(["North", "Acoustic logger programme", "Overlap haircut"], plot_w=3.0, size=11)
    assert cats[0] == "North"
    assert "\n" in cats[1]


def test_to_pdf_and_thumbs_without_libreoffice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("rfp_engine.agent_2_strategy.stage_11_render.convert.find_soffice", lambda: None)
    assert to_pdf_and_thumbs(tmp_path / "missing.pptx", tmp_path) == (None, [])


# ---------------------------------------------------------------------------------------------------------
# Pipeline-shaped inputs (reviewer additions)
# ---------------------------------------------------------------------------------------------------------


def test_control_characters_are_stripped_not_fatal(tmp_path: Path) -> None:
    data = json.loads((DECKS / "sample_deck_2.json").read_text())
    data["title"] += "\x0c"
    data["slides"][2]["right"]["bullets"][0]["text"] += " page\x0cbreak\x00 and\nnewline"
    data["slides"][2]["speaker_notes"] = "first\nsecond\x07"
    deck = DeckSpec.model_validate(data)
    clean = xml_safe_deck(deck)
    assert "\x0c" not in clean.title and "\n" not in clean.slides[2].right.bullets[0].text
    assert clean.slides[2].speaker_notes == "first\nsecond "
    result = render_deck(deck, tmp_path, currency="GBP", thumbnails=False)
    assert layout_issues(result.pptx_path) == []


def test_long_deck_title_is_clipped_in_file_metadata_only(tmp_path: Path) -> None:
    """A governing-thought title over 255 chars must not crash the render (PPTX metadata limit)."""
    data = json.loads((DECKS / "sample_deck_2.json").read_text())
    data["title"] = "Long governing thought " * 20
    deck = DeckSpec.model_validate(data)
    result = render_deck(deck, tmp_path, currency="GBP", thumbnails=False)
    props = Presentation(str(result.pptx_path)).core_properties
    assert len(props.title) <= 255 and props.title.endswith("…")
    assert clip_property("short") == "short"


def _chart(kind: str, values: list[float], unit: str) -> ChartSpec:
    cats = [f"C{i}" for i in range(len(values))]
    return ChartSpec(type=kind, title="t", categories=cats, series=[Series(name="s", values=values)], unit=unit, data_source="CALC:x")


def test_large_money_charts_are_scaled_for_labels() -> None:
    wf = scale_chart(_chart("waterfall", [12_400_000, 8_300_000, -1_800_000], "GBP"), "GBP")
    assert wf.unit == "£M" and wf.series[0].values == pytest.approx([12.4, 8.3, -1.8])
    assert scale_chart(_chart("column", [2_500, 900], "USD"), "USD").unit == "$k"
    assert scale_chart(_chart("column", [2_500_000_000], "currency"), "EUR").unit == "€B"
    assert scale_chart(_chart("column", [3.5, 12.0], "$M"), "USD").unit == "$M"  # already scaled: untouched
    assert scale_chart(_chart("line", [40_000, 52_000], "members"), "USD").unit == "members"  # counts stay exact
    assert scale_chart(_chart("line", [1_200_000, 1_500_000], "members"), "USD").unit == "members (millions)"


def test_chart_caption_shows_scaled_unit(tmp_path: Path) -> None:
    data = json.loads((DECKS / "sample_deck.json").read_text())
    slide = next(s for s in data["slides"] if s["left"]["kind"] == "chart" and s["left"]["chart"]["type"] == "waterfall")
    chart = slide["left"]["chart"]
    chart["unit"] = "USD"
    chart["series"][0]["values"] = [v * 1_000_000 for v in chart["series"][0]["values"]]
    data["slides"] = [slide]
    result = render_deck(DeckSpec.model_validate(data), tmp_path, thumbnails=False)
    shapes = Presentation(str(result.pptx_path)).slides[0].shapes
    caption = next(s for s in shapes if s.name == "L:caption").text_frame.text
    assert caption.endswith("$M")
    labels = [p.data_label.text_frame.text for p in next(s for s in shapes if s.has_chart).chart.plots[0].series[4].points]
    assert all("," not in t for t in labels)  # '+12.4', not '+12,400,000'


def test_cover_does_not_repeat_title_lines(tmp_path: Path) -> None:
    data = json.loads((DECKS / "sample_deck.json").read_text())
    cover = data["slides"][0]
    cover["left"]["kind"] = "text"
    cover["left"]["bullets"] = [
        {"text": t, "claim_ids": [], "numbers": []} for t in (data["client_name"], data["title"] + ".", "Response to RFP 42")
    ]
    data["slides"] = [cover]
    result = render_deck(DeckSpec.model_validate(data), tmp_path, thumbnails=False)
    text = next(s for s in Presentation(str(result.pptx_path)).slides[0].shapes if s.name == "L:cover").text_frame.text
    assert text.count(data["title"]) == 1 and "Response to RFP 42" in text


def test_long_callouts_reflow_instead_of_truncating(tmp_path: Path) -> None:
    data = json.loads((DECKS / "sample_deck_2.json").read_text())
    slide = data["slides"][2]
    text = "Baseline for this metric is not defined in the RFP; we assume the FY24 audited figure and confirm it in week two"
    slide["callouts"] = [{"kind": k, "text": text} for k in ("assumption", "data_gap", "client_ask")]
    data["slides"] = [slide]
    result = render_deck(DeckSpec.model_validate(data), tmp_path, currency="GBP", thumbnails=False)
    assert result.issues == []


def test_kpi_tile_from_bare_number_ref(tmp_path: Path) -> None:
    data = json.loads((DECKS / "sample_deck.json").read_text())
    slide = next(s for s in data["slides"] if "kpi_tiles" in (s["left"]["kind"], s["right"]["kind"]))
    side = "left" if slide["left"]["kind"] == "kpi_tiles" else "right"
    slide[side]["bullets"] = [{"text": "", "claim_ids": [], "numbers": [{"value": 12, "unit": "pct", "display": "12%", "source": "K-01"}]}]
    data["slides"] = [slide]
    result = render_deck(DeckSpec.model_validate(data), tmp_path, thumbnails=False)
    assert not any("kpi_tiles column has no bullets" in i for i in result.issues)


def test_kpi_parts_finds_figure_without_number_ref() -> None:
    assert kpi_parts(Bullet(text="Churn down 5 pts by M12", claim_ids=[], numbers=[]), "USD") == ("5 pts", "Churn down by M12")
