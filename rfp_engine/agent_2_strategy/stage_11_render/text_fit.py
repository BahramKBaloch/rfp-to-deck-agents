"""Text primitives for the renderer: fit paragraphs into a box (shrinking the font, then truncating with an ellipsis)
and write them into a python-pptx text frame (bullets, letter spacing, bold lead-ins)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from lxml import etree
from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.text.text import TextFrame
from pptx.util import Pt

from .layout_check import Para, Run, emu, fits
from .theme import Theme, rgb

LEAD_IN_MAX_CHARS = 60


def fit_paragraphs(build: Callable[[float], list[Para]], sizes: Sequence[float], w: float, h: float) -> tuple[list[Para], bool]:
    """Return paragraphs at the largest size in ``sizes`` that fit ``w`` x ``h`` inches.

    If even the smallest size overflows, the text is truncated with an ellipsis; the flag is then True.
    """
    for size in sizes:
        paras = build(size)
        if fits(paras, w, h):
            return paras, False
    return truncate_to_fit(build(sizes[-1]), w, h), True


def truncate_to_fit(paras: list[Para], w: float, h: float) -> list[Para]:
    """Drop trailing words (then paragraphs) until the block fits, ending the text with an ellipsis."""
    paras = list(paras)
    while paras and not fits(paras, w, h):
        shorter = _drop_last_word(paras[-1])
        if shorter is None:
            paras.pop()
            if paras:
                paras[-1] = _with_ellipsis(paras[-1])
        else:
            paras[-1] = shorter
    return paras


def _drop_last_word(para: Para) -> Para | None:
    runs = list(para.runs)
    while runs:
        text = runs[-1].text.rstrip(" …").rstrip()
        cut = text.rsplit(" ", 1)[0] if " " in text else ""
        if cut.strip():
            runs[-1] = replace(runs[-1], text=cut.rstrip(" ,;:-–") + "…")
            return replace(para, runs=tuple(runs))
        runs.pop()
        if runs and runs[-1].text.strip():
            return _with_ellipsis(replace(para, runs=tuple(runs)))
    return None


def _with_ellipsis(para: Para) -> Para:
    runs = list(para.runs)
    if runs:
        runs[-1] = replace(runs[-1], text=runs[-1].text.rstrip(" …,;:") + "…")
    return replace(para, runs=tuple(runs))


def write_paras(tf: TextFrame, paras: list[Para], theme: Theme, bullet_colour: str) -> None:
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    align = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
    for i, para in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align[para.align]
        p.line_spacing = para.line_spacing
        p.space_before = Pt(para.space_before)
        p.space_after = Pt(para.space_after)
        _set_bullet(p._p.get_or_add_pPr(), para, bullet_colour)
        for run in para.runs:
            r = p.add_run()
            r.text = run.text
            font = r.font
            font.name = theme.font
            font.size = Pt(run.size)
            font.bold = run.bold
            font.color.rgb = rgb(run.color or theme.palette.text)


def _set_bullet(ppr: etree._Element, para: Para, colour: str) -> None:
    for child in list(ppr):
        if child.tag in (qn("a:buNone"), qn("a:buChar"), qn("a:buClr"), qn("a:buFont"), qn("a:buSzPct")):
            ppr.remove(child)
    if not para.bullet:
        ppr.set("marL", str(emu(para.indent)))
        ppr.set("indent", "0")
        etree.SubElement(ppr, qn("a:buNone"))
        return
    ppr.set("marL", str(emu(para.indent)))
    ppr.set("indent", str(-emu(para.indent)))
    clr = etree.SubElement(ppr, qn("a:buClr"))
    etree.SubElement(clr, qn("a:srgbClr")).set("val", colour)
    etree.SubElement(ppr, qn("a:buSzPct")).set("val", "100000")
    etree.SubElement(ppr, qn("a:buFont")).set("typeface", "Arial")
    etree.SubElement(ppr, qn("a:buChar")).set("char", "•")


def letter_spacing(tf: TextFrame, hundredths_pt: int, *, first_only: bool = False) -> None:
    for p in tf.paragraphs[:1] if first_only else tf.paragraphs:
        for r in p.runs:
            r.font._rPr.set("spc", str(hundredths_pt))


def lead_in_runs(text: str, size: float, lead_colour: str, body_colour: str) -> tuple[Run, ...]:
    """Split 'Lead-in: rest' into a bold lead-in run and a regular run."""
    head, sep, tail = text.partition(":")
    if sep and 0 < len(head) <= LEAD_IN_MAX_CHARS and tail.strip() and "http" not in head:
        return (Run(head + ":", size, True, lead_colour), Run(tail, size, False, body_colour))
    return (Run(text, size, False, body_colour),)


def best_size(build: Callable[[float], list[Para]], sizes: Sequence[float], w: float, h: float) -> float:
    """Largest size whose paragraphs fit (the smallest size if none does)."""
    return next((z for z in sizes if fits(build(z), w, h)), sizes[-1])
