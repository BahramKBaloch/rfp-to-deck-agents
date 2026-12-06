"""Chart helpers for the renderer: chart data (waterfall steps, rescaling large values, category wrapping, number
formats, axis scale) and small python-pptx helpers that style series, labels and legends."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from lxml import etree
from pptx.chart.chart import Chart
from pptx.enum.chart import XL_LABEL_POSITION
from pptx.oxml.ns import qn
from pptx.util import Pt

from rfp_engine.agent_2_strategy.stage_10_slides.schema import ChartSpec
from rfp_engine.core.format import SYMBOLS

from .layout_check import text_width_in
from .theme import Theme, rgb


@dataclass
class WaterfallSteps:
    """Series for a waterfall drawn as a stacked column (None = no bar / no label at that category)."""

    categories: list[str]
    base: list[float | None]
    up: list[float | None]
    down: list[float | None]
    total: list[float | None]
    deltas: list[float]  # signed value per category (the total for total bars)

    @property
    def carrier(self) -> list[float | None]:
        """Zero-height series stacked on top of each bar; it carries the value labels."""
        return [0.0] * len(self.categories)

    def labels(self, fmt_number: Callable[[float], str]) -> list[str]:
        """Label text per category: signed for deltas, plain for totals."""
        out: list[str] = []
        for d, t in zip(self.deltas, self.total):
            if t is not None:
                out.append(fmt_number(d))
            else:
                out.append(("+" if d >= 0 else "−") + fmt_number(abs(d)))
        return out


def waterfall_steps(categories: Sequence[str], values: Sequence[float]) -> WaterfallSteps:
    """Turn signed deltas into invisible-base / increase / decrease / total series."""
    cats, vals = list(categories), list(values)
    has_total = len(vals) > 2 and math.isclose(vals[-1], sum(vals[:-1]), rel_tol=0.005, abs_tol=1e-9)
    deltas = vals[:-1] if has_total else vals
    cats = cats if has_total else cats + ["Total"]
    base: list[float | None] = []
    up: list[float | None] = []
    down: list[float | None] = []
    running = 0.0
    for d in deltas:
        if d >= 0:
            base.append(running)
            up.append(d)
            down.append(None)
        else:
            base.append(running + d)
            up.append(None)
            down.append(-d)
        running += d
    n = len(deltas)
    return WaterfallSteps(
        categories=cats,
        base=base + [None],
        up=up + [None],
        down=down + [None],
        total=[None] * n + [running],
        deltas=deltas + [running],
    )


_MAGNITUDES = ((1e9, "B", "billions"), (1e6, "M", "millions"), (1e3, "k", "thousands"))


def chart_peak(spec: ChartSpec) -> float:
    """Largest absolute height the chart has to show (stack totals and running waterfall totals included)."""
    values = [abs(v) for s in spec.series for v in s.values]
    if spec.type == "stacked_column" and spec.series:
        values += [abs(sum(col)) for col in zip(*(s.values for s in spec.series))]
    if spec.type == "waterfall" and spec.series:
        running = 0.0
        for v in spec.series[0].values:
            running += v
            values.append(abs(running))
    return max(values, default=0.0)


def scale_chart(spec: ChartSpec, currency: str) -> ChartSpec:
    """Rescale large values so labels read '12.4' under a '$M' unit instead of '12,400,000'.

    Specs carry unscaled absolute values. Money charts (unit is an ISO code, a currency symbol or 'currency')
    are scaled from thousands upwards and get a symbol unit such as '£M'; other units only from millions
    upwards (unit becomes e.g. 'members (millions)'). Values below the threshold are returned unchanged.
    """
    unit, peak = spec.unit.strip(), chart_peak(spec)
    code = unit.upper()
    symbols = set(SYMBOLS.values())
    money = code in SYMBOLS or code == (currency or "").upper() or unit.lower() == "currency" or unit in symbols
    threshold = 1e3 if money else 1e6
    scale = next(((div, short, word) for div, short, word in _MAGNITUDES if peak >= div), None)
    if scale is None or peak < threshold:
        return spec
    div, short, word = scale
    if money:
        cur = code if code in SYMBOLS else (currency or "").upper()
        symbol = unit if unit in symbols else SYMBOLS.get(cur, f"{cur} " if cur else "")
        label = f"{symbol}{short}"
    else:
        label = f"{unit} ({word})" if unit else word
    series = [s.model_copy(update={"values": [v / div for v in s.values]}) for s in spec.series]
    return spec.model_copy(update={"series": series, "unit": label})


def wrap_categories(categories: Sequence[str], plot_w: float, size: float) -> list[str]:
    """Break long category labels onto two lines (at the most balanced space) when they would collide."""
    slot = plot_w * 0.9 / max(len(categories), 1)
    out = []
    for cat in categories:
        words = cat.split()
        if len(words) < 2 or text_width_in(cat, size) <= slot * 0.9:
            out.append(cat)
            continue
        splits = [(" ".join(words[:k]), " ".join(words[k:])) for k in range(1, len(words))]
        top, bottom = min(splits, key=lambda ab: max(text_width_in(ab[0], size), text_width_in(ab[1], size)))
        out.append(f"{top}\n{bottom}")
    return out


def excel_number_format(values: Sequence[float]) -> str:
    """Excel number format with as few decimals as keep the values distinguishable (0, 1 or 2)."""
    finite = [abs(v) for v in values if v is not None]
    if all(float(v).is_integer() for v in finite) or (finite and min(finite) >= 100):
        return "#,##0"
    nonzero = [v for v in finite if v]
    if nonzero and max(nonzero) < 10 and min(nonzero) < 0.1:
        return "#,##0.00"  # e.g. 0.04 would otherwise show as 0.0
    return "#,##0.0"


def format_number(v: float, fmt: str) -> str:
    decimals = len(fmt.partition(".")[2])
    return f"{v:,.{decimals}f}"


def solid_fill(series, colour: str) -> None:
    series.format.fill.solid()
    series.format.fill.fore_color.rgb = rgb(colour)
    series.format.line.fill.background()


def value_labels(series, fmt: str, position: XL_LABEL_POSITION, colour: str, theme: Theme) -> None:
    dl = series.data_labels
    dl.show_value = True
    dl.number_format = fmt
    dl.number_format_is_linked = False
    dl.position = position
    dl.font.size = Pt(theme.sizes.chart)
    dl.font.bold = True
    dl.font.name = theme.font
    dl.font.color.rgb = rgb(colour)


def no_fill(series) -> None:
    series.format.fill.background()
    series.format.line.fill.background()


def point_text(point, text: str, colour: str, theme: Theme, position: XL_LABEL_POSITION = XL_LABEL_POSITION.INSIDE_BASE) -> None:
    """Give one data point a custom text label (used for zero-height label carriers and line end labels)."""
    label = point.data_label
    label.position = position
    tf = label.text_frame
    tf.text = text
    font = tf.paragraphs[0].runs[0].font
    font.size, font.bold, font.name = Pt(theme.sizes.chart), True, theme.font
    font.color.rgb = rgb(colour)


def hide_point_label(series, idx: int) -> None:
    """Suppress the data label of one point while keeping the series-level labels."""
    dlbl = series._element.get_or_add_dLbls().get_or_add_dLbl_for_point(idx)
    for child in list(dlbl):
        if child.tag != qn("c:idx"):
            dlbl.remove(child)
    etree.SubElement(dlbl, qn("c:delete")).set("val", "1")


def chart_area_fill(chart: Chart, colour: str) -> None:
    """Fill the whole chart area (c:chartSpace/c:spPr) with a solid colour and no outline."""
    space = chart._chartSpace
    for old in space.findall(qn("c:spPr")):
        space.remove(old)
    sppr = etree.Element(qn("c:spPr"))
    etree.SubElement(etree.SubElement(sppr, qn("a:solidFill")), qn("a:srgbClr")).set("val", colour)
    etree.SubElement(etree.SubElement(sppr, qn("a:ln")), qn("a:noFill"))
    space.find(qn("c:chart")).addnext(sppr)


def hide_legend_entry(chart: Chart, idx: int) -> None:
    legend = chart.legend._element
    entry = etree.Element(qn("c:legendEntry"))
    etree.SubElement(entry, qn("c:idx")).set("val", str(idx))
    etree.SubElement(entry, qn("c:delete")).set("val", "1")
    pos = legend.find(qn("c:legendPos"))
    if pos is not None:
        pos.addnext(entry)
    else:
        legend.insert(0, entry)


def nice_scale(lo: float, hi: float) -> tuple[float, float, float]:
    """Axis min / max / major unit that frame the data without starting at zero when that would flatten it."""
    span = (hi - lo) or abs(hi) or 1.0
    raw = span / 4
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    bottom = math.floor((lo - span * 0.15) / step) * step
    if lo >= 0 and (bottom < 0 or lo < 0.25 * hi):
        bottom = 0.0
    top = math.ceil((hi + span * 0.12) / step) * step
    return bottom, top, step
