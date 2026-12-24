"""Generate a professional PDF manual for nebula3d."""

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, mm
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    PageBreak,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus import Paragraph as _RLParagraph

# ---------------------------------------------------------------------------
# Glyphs the PDF core fonts lack
# ---------------------------------------------------------------------------
# Helvetica and Courier have no Δ, superscript minus, ᵀ, ⟨ ⟩, ⚠ or ⌘: they
# print as blanks or boxes.  DejaVu Sans, which matplotlib ships (a nebula3d
# dependency), has them, so those characters alone are set in it.  Without
# matplotlib the manual still builds, with the gaps.
import re as _re

_FALLBACK = {}


def _register_fallback_fonts():
    try:
        import os

        import matplotlib
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        ttf = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
        for key, name in (("sans", "DejaVuSans"), ("bold", "DejaVuSans-Bold"),
                          ("mono", "DejaVuSansMono")):
            pdfmetrics.registerFont(TTFont(name, os.path.join(ttf, name + ".ttf")))
            _FALLBACK[key] = name
    except Exception:   # no matplotlib, or no font file: build without them
        _FALLBACK.clear()


_register_fallback_fonts()
_MISSING = _re.compile("(?:\u207b[\u00b9\u00b2\u00b3]*|[\u0394\u1d40\u27e8\u27e9\u26a0\u2318])+")


class Paragraph(_RLParagraph):
    """A Paragraph whose characters missing from the core fonts are set in
    DejaVu Sans (bold in a bold style, mono in a Courier one)."""

    def __init__(self, text, style=None, **kw):
        if _FALLBACK and style is not None and isinstance(text, str):
            base = getattr(style, "fontName", "")
            key = "mono" if "Courier" in base else ("bold" if "Bold" in base else "sans")
            font = _FALLBACK[key]
            text = _MISSING.sub(lambda mo: f'<font name="{font}">{mo.group(0)}</font>', text)
        super().__init__(text, style, **kw)

# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------
NAVY = colors.HexColor("#1a2d4f")
BLUE = colors.HexColor("#2c5282")
LIGHT_BLUE = colors.HexColor("#ebf4ff")
STEEL = colors.HexColor("#4a6fa5")
GOLD = colors.HexColor("#d4a017")
LIGHT_GREY = colors.HexColor("#f5f5f5")
MID_GREY = colors.HexColor("#cccccc")
DARK_GREY = colors.HexColor("#555555")
CODE_BG = colors.HexColor("#f0f4f8")
CODE_BORDER = colors.HexColor("#c3d5e8")

PAGE_W, PAGE_H = A4

# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------
_base = getSampleStyleSheet()


def _ps(**kw):
    """Shorthand ParagraphStyle factory."""
    return ParagraphStyle(**kw)


styles = {
    "title": _ps(
        name="ManTitle",
        fontName="Helvetica-Bold",
        fontSize=28,
        leading=34,
        textColor=NAVY,
        alignment=TA_CENTER,
        spaceAfter=6,
    ),
    "subtitle": _ps(
        name="ManSubtitle",
        fontName="Helvetica",
        fontSize=14,
        leading=18,
        textColor=STEEL,
        alignment=TA_CENTER,
        spaceAfter=4,
    ),
    "version": _ps(
        name="ManVersion",
        fontName="Helvetica",
        fontSize=11,
        leading=14,
        textColor=DARK_GREY,
        alignment=TA_CENTER,
        spaceAfter=2,
    ),
    "h1": _ps(
        name="ManH1",
        fontName="Helvetica-Bold",
        fontSize=16,
        leading=20,
        textColor=NAVY,
        spaceBefore=18,
        spaceAfter=6,
        keepWithNext=1,
    ),
    "h2": _ps(
        name="ManH2",
        fontName="Helvetica-Bold",
        fontSize=13,
        leading=16,
        textColor=BLUE,
        spaceBefore=14,
        spaceAfter=4,
        keepWithNext=1,
    ),
    "h3": _ps(
        name="ManH3",
        fontName="Helvetica-BoldOblique",
        fontSize=11,
        leading=14,
        textColor=STEEL,
        spaceBefore=10,
        spaceAfter=3,
        keepWithNext=1,
    ),
    "body": _ps(
        name="ManBody",
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.black,
        spaceAfter=6,
        alignment=TA_JUSTIFY,
    ),
    "body_left": _ps(
        name="ManBodyLeft",
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.black,
        spaceAfter=6,
        alignment=TA_LEFT,
    ),
    "bullet": _ps(
        name="ManBullet",
        fontName="Helvetica",
        fontSize=10,
        leading=14,
        textColor=colors.black,
        spaceAfter=3,
        leftIndent=16,
        bulletIndent=0,
        alignment=TA_LEFT,
    ),
    "code": _ps(
        name="ManCode",
        fontName="Courier",
        fontSize=8.5,
        leading=12,
        textColor=colors.HexColor("#1a1a2e"),
        spaceAfter=3,
        leftIndent=6,
        rightIndent=6,
    ),
    "math": _ps(
        name="ManMath",
        fontName="Courier-Bold",
        fontSize=9.5,
        leading=14,
        textColor=NAVY,
        alignment=TA_CENTER,
        spaceBefore=4,
        spaceAfter=4,
    ),
    "caption": _ps(
        name="ManCaption",
        fontName="Helvetica-Oblique",
        fontSize=9,
        leading=12,
        textColor=DARK_GREY,
        alignment=TA_CENTER,
        spaceBefore=2,
        spaceAfter=8,
    ),
    "note": _ps(
        name="ManNote",
        fontName="Helvetica-Oblique",
        fontSize=9,
        leading=13,
        textColor=DARK_GREY,
        spaceAfter=4,
        leftIndent=12,
    ),
    "th": _ps(
        name="ManTH",
        fontName="Helvetica-Bold",
        fontSize=9,
        leading=12,
        textColor=colors.white,
        alignment=TA_LEFT,
    ),
    "toc_h1": _ps(
        name="TOCH1",
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        leftIndent=0,
        spaceAfter=2,
    ),
    "toc_h2": _ps(
        name="TOCH2",
        fontName="Helvetica",
        fontSize=10,
        leading=13,
        leftIndent=12,
        spaceAfter=1,
    ),
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def H1(text, toc=True):
    p = Paragraph(text, styles["h1"])
    p._bookmarkName = text.replace(" ", "_")
    return p


def H2(text):
    return Paragraph(text, styles["h2"])


def H3(text):
    return Paragraph(text, styles["h3"])


def P(text):
    return Paragraph(text, styles["body"])


def PL(text):
    return Paragraph(text, styles["body_left"])


def B(text):
    return Paragraph(f"•  {text}", styles["bullet"])


def SP(n=6):
    return Spacer(1, n)


def HR():
    return HRFlowable(width="100%", thickness=0.5, color=MID_GREY, spaceAfter=4, spaceBefore=4)


def code_block(text):
    """Return a table-wrapped code block."""
    def _esc(line):
        # keep the indentation: a Paragraph drops leading spaces
        body = line.lstrip(" ")
        indent = "&nbsp;" * (len(line) - len(body))
        return indent + body.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    lines = [Paragraph(_esc(line), styles["code"]) for line in text.split("\n")]
    tbl = Table([[lines]], colWidths=[PAGE_W - 5.5 * cm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
        ("BOX", (0, 0), (-1, -1), 0.6, CODE_BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]))
    return tbl


def math_block(text):
    return Paragraph(text, styles["math"])


def param_table(rows, col_widths=None):
    """Render a parameter table.  rows = list of (name, type, default, description)."""
    if col_widths is None:
        col_widths = [3.5 * cm, 2.2 * cm, 2.8 * cm, 8.5 * cm]
    header = ["Parameter", "Type", "Default", "Description"]
    data = [header] + rows
    tbl = Table(data, colWidths=col_widths)
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 8.5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
        ("GRID", (0, 0), (-1, -1), 0.4, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return tbl


def two_col_table(rows, header=None, col_widths=None):
    """Render a simple two-column table."""
    if col_widths is None:
        col_widths = [5 * cm, 12 * cm]
    data = ([header] if header else []) + rows
    tbl = Table(data, colWidths=col_widths)
    style = [
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 9),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
        ("GRID", (0, 0), (-1, -1), 0.4, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
    if header:
        style += [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
        ]
    tbl.setStyle(TableStyle(style))
    return tbl


def info_box(title, body_text):
    """Blue info box."""
    content = [
        Paragraph(f"<b>{title}</b>", _ps(name="_ib_t", fontName="Helvetica-Bold",
                                          fontSize=9, leading=12, textColor=NAVY, spaceAfter=2)),
        Paragraph(body_text, _ps(name="_ib_b", fontName="Helvetica", fontSize=9,
                                  leading=13, textColor=colors.black)),
    ]
    tbl = Table([[content]], colWidths=[PAGE_W - 5.5 * cm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BLUE),
        ("BOX", (0, 0), (-1, -1), 0.8, BLUE),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
    ]))
    return tbl


def figure(name, caption_text, width_cm=16.0):
    """A screenshot from docs/media with its caption, kept on one page."""
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media", name)
    img = Image(path)
    w = width_cm * cm
    img.drawHeight = w * img.imageHeight / img.imageWidth
    img.drawWidth = w
    return KeepTogether([img, Paragraph(caption_text, styles["caption"])])


# ---------------------------------------------------------------------------
# Page template callbacks
# ---------------------------------------------------------------------------
class _CollectorDoc(SimpleDocTemplate):
    """Pass-1 document: writes to BytesIO and collects TOC entries."""

    def __init__(self, **kw):
        import io
        super().__init__(io.BytesIO(), **kw)
        self.toc_entries: list = []  # [(level, text, page)]

    def afterFlowable(self, flowable):
        if isinstance(flowable, Paragraph):
            style_name = flowable.style.name
            text = flowable.getPlainText()
            if text == "Table of Contents":
                return
            if style_name == "ManH1":
                self.toc_entries.append((0, text, self.page))
            elif style_name == "ManH2":
                self.toc_entries.append((1, text, self.page))


def _build_static_toc(entries, page_offset: int) -> Table:
    """Build a plain Table TOC from (level, text, page) entries."""
    rows = []
    for level, text, page in entries:
        adj_page = str(page + page_offset)
        dot_fill = "." * max(2, 80 - len(text) - len(adj_page) - level * 2)
        indent = "    " * level  # non-breaking spaces for indent
        label = Paragraph(f"{indent}{text}", styles["toc_h1" if level == 0 else "toc_h2"])
        dots = Paragraph(dot_fill, styles["toc_h2" if level == 1 else "toc_h1"])
        num = Paragraph(adj_page, _ps(name="_toc_num", fontName="Helvetica",
                                       fontSize=10 if level == 1 else 11,
                                       leading=14, alignment=TA_RIGHT))
        rows.append([label, num])
    if not rows:
        return Spacer(1, 0)
    tbl = Table(rows, colWidths=[PAGE_W - 5.5 * cm - 1.5 * cm, 1.5 * cm])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    return tbl


def _header_footer(canvas, doc):
    canvas.saveState()
    w, h = A4

    # Header bar
    if doc.page > 1:
        canvas.setFillColor(NAVY)
        canvas.rect(doc.leftMargin, h - 1.5 * cm,
                    w - doc.leftMargin - doc.rightMargin, 0.35 * cm, fill=1, stroke=0)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.white)
        canvas.drawString(doc.leftMargin + 3, h - 1.35 * cm,
                          "nebula3d  |  Manual  v0.5")
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(w - doc.rightMargin - 3, h - 1.35 * cm,
                               f"Page {doc.page}")

    # Footer line
    if doc.page > 1:
        canvas.setStrokeColor(MID_GREY)
        canvas.setLineWidth(0.5)
        canvas.line(doc.leftMargin, 1.8 * cm,
                    w - doc.rightMargin, 1.8 * cm)
        canvas.setFont("Helvetica-Oblique", 7.5)
        canvas.setFillColor(DARK_GREY)
        canvas.drawCentredString(w / 2, 1.4 * cm,
                                 "3D Diffuse Scattering Analysis Toolkit")

    canvas.restoreState()


# ---------------------------------------------------------------------------
# Build document
# ---------------------------------------------------------------------------
_DOC_KW = dict(
    pagesize=A4,
    leftMargin=2.5 * cm,
    rightMargin=2.5 * cm,
    topMargin=2.2 * cm,
    bottomMargin=2.5 * cm,
    title="nebula3d Manual",
    author="nebula3d Development Team",
    subject="3D Diffuse-Scattering Analysis",
)


def build_manual(output_path: str) -> None:
    # ---- Pass 1: build with a zero-height TOC placeholder to collect pages ----
    _toc_ph = Spacer(1, 0)   # replaced in pass 2
    story = []

    # -----------------------------------------------------------------------
    # COVER PAGE
    # -----------------------------------------------------------------------
    story.append(SP(80))
    story.append(Paragraph("nebula3d", styles["title"]))
    story.append(SP(4))
    story.append(Paragraph("Manual", styles["subtitle"]))
    story.append(SP(8))

    # Gold separator
    story.append(HRFlowable(width="60%", thickness=2, color=GOLD, hAlign="CENTER",
                              spaceAfter=16, spaceBefore=8))
    story.append(Paragraph(
        "3D Reciprocal-Space Diffuse Scattering Analysis<br/>"
        "Symmetry Average · Powder Ring Removal · Bragg Punch &amp; Fill<br/>"
        "Background Correction · 3D-ΔPDF Transform · NEBULA Pilot",
        styles["subtitle"],
    ))
    story.append(SP(24))
    story.append(Paragraph("Version 0.5.0", styles["version"]))
    story.append(SP(80))

    # Bottom metadata box
    _meta_cell = _ps(name="_mc", fontName="Helvetica", fontSize=9, leading=12)
    meta_rows = [
        ["Language",         Paragraph("Python ≥ 3.10", _meta_cell)],
        ["License",          Paragraph("AGPL-3.0-or-later", _meta_cell)],
        ["Dependencies",     Paragraph("numpy, scipy, h5py, matplotlib", _meta_cell)],
        ["Input",            Paragraph(
            "HKL volume: Mantid NeXus (MDHistoWorkspace) or a NeXus Viewer export",
            _meta_cell)],
        ["Console",          Paragraph(
            "In the browser (no install) or locally with nebula3d-web", _meta_cell)],
    ]
    meta_tbl = Table(meta_rows, colWidths=[4.5 * cm, 10 * cm])
    meta_tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (0, -1), 9),
        ("TEXTCOLOR", (0, 0), (0, -1), NAVY),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [colors.white, LIGHT_GREY]),
        ("BOX", (0, 0), (-1, -1), 0.5, STEEL),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("ALIGN", (0, 0), (0, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story.append(meta_tbl)
    story.append(Spacer(1, 0))   # flexible gap fills remaining cover space
    story.append(HRFlowable(width="100%", thickness=0.4, color=MID_GREY,
                             spaceBefore=14, spaceAfter=6))
    story.append(Paragraph(
        "Tsung-Han Yang",
        _ps(name="_cov_name", fontName="Helvetica-Bold", fontSize=10,
            leading=14, textColor=NAVY, alignment=TA_CENTER),
    ))
    story.append(Paragraph(
        "© 2026 Tsung-Han Yang · Licensed under AGPL-3.0",
        _ps(name="_cov_copy", fontName="Helvetica", fontSize=8.5,
            leading=12, textColor=DARK_GREY, alignment=TA_CENTER, spaceAfter=6),
    ))
    story.append(PageBreak())

    # -----------------------------------------------------------------------
    # TABLE OF CONTENTS
    # -----------------------------------------------------------------------
    story.append(H1("Table of Contents"))
    _toc_story_idx = len(story)   # remember position for pass-2 replacement
    story.append(_toc_ph)
    story.append(PageBreak())

    # -----------------------------------------------------------------------
    # 1  INTRODUCTION
    # -----------------------------------------------------------------------
    story.append(H1("1.  Introduction"))
    story.append(P(
        "<b>nebula3d</b> is a Python 3.10+ toolkit for the analysis of "
        "three-dimensional (3D) diffuse scattering volumes from single crystals. "
        "It takes an HKL volume through cleanup to a real-space 3D difference "
        "pair distribution function (3D-ΔPDF), in these stages:"
    ))
    stages = [
        ("Stage 0", "Symmetry average (optional)",
         "Averages an unsymmetrized volume over the sample's Laue class, so the "
         "gaps in its coverage fill from their symmetry equivalents. Off by default."),
        ("Stage 1", "Powder-ring removal",
         "Subtracts the shells its 3D check confirms as powder rings from the "
         "cryostat, sample holder, and sample environment, without masking real "
         "diffuse signal. A volume without rings passes through unchanged."),
        ("Stage 2", "Bragg punch",
         "Identifies and masks sharp Bragg and satellite peaks using lattice-aware "
         "integer-node detection, data-driven shaping, and an hkl-agnostic search mode "
         "for off-integer satellites."),
        ("Stage 3", "Backfill",
         "Replaces the punched voxels with estimates taken from the diffuse "
         "intensity around each hole."),
        ("Stage 4", "Background correction",
         "Subtracts the isotropic radial background (the <i>flatten</i>): a constant, "
         "and optionally a magnetic form-factor term, fitted to the floor of each "
         "|<b>Q</b>| shell."),
        ("Stage 5", "3D-ΔPDF transform",
         "Converts the cleaned reciprocal-space volume to a real-space pair-correlation "
         "map via a correctly centred 3D discrete Fourier transform with apodization."),
        ("Stage 6", "Consistency check",
         "Transforms the 3D-ΔPDF back to reciprocal space and compares it with the "
         "data it was made from."),
    ]
    for s_id, s_name, s_desc in stages:
        story.append(KeepTogether([
            P(f"<b>{s_id} — {s_name}.</b>  {s_desc}"),
        ]))

    story.append(SP(6))
    story.append(P(
        "The package is designed around a single core data structure "
        "(<tt>HKLVolume</tt>) that carries the 3D intensity array, per-voxel "
        "standard deviations, a validity mask, HKL coordinate axes, and the "
        "crystal orientation (UB) matrix. All pipeline stages operate on this "
        "type, making it straightforward to inspect intermediate results, apply "
        "individual stages, or extend the pipeline with custom algorithms."
    ))
    story.append(P(
        "The same pipeline runs three ways: from Python "
        "(<tt>nebula3d.pipeline.run_pipeline</tt>), from the command-line scripts "
        "in <tt>examples/</tt>, and from the browser console (Section 9), which "
        "shows every stage in linked views, makes figures for a paper, and hosts "
        "<b>NEBULA Pilot</b> (Section 10), an AI agent that reads, judges, runs and "
        "tunes the reduction with you. A thin, scriptable layer of Matplotlib "
        "primitives covers plotting from scripts and notebooks."
    ))

    story.append(H2("1.1  Scope of This Manual"))
    story.append(P(
        "This manual covers the background physics and mathematics of 3D diffuse "
        "scattering analysis, the algorithms of each stage, a step-by-step "
        "workflow guide, the Python API, configuration parameters, the browser "
        "console and NEBULA Pilot, worked examples, known limitations, and a "
        "reference list."
    ))
    story.append(P(
        "<b>Where the rest is documented.</b> The repository's docs go further on "
        "each part: <tt>docs/pipeline.md</tt> (every stage and its checks), "
        "<tt>docs/web.md</tt> (the console), <tt>docs/pilot.md</tt> and "
        "<tt>docs/pilot-setup.md</tt> (the agent and connecting a model), and "
        "<tt>docs/algorithms/</tt> (the methods), at "
        "<link href=\"https://github.com/drthyang/nebula3d/tree/main/docs\">"
        "github.com/drthyang/nebula3d/tree/main/docs</link>."
    ))

    story.append(H2("1.2  What nebula3d Does Not Do"))
    story.append(P(
        "The package does not perform raw detector reduction, normalization to an "
        "absolute cross-section, or Reverse Monte Carlo (RMC) structural refinement. "
        "It assumes the input is an HKL volume binned on the crystal's own H, K, L "
        "axes: a Mantid MDHistoWorkspace (<tt>*_cc_sub_bkg.nxs</tt> or "
        "<tt>*_cc_data.nxs</tt>) or a NeXus Viewer export, neutron or X-ray. For "
        "the reduction steps that precede this, use Mantid directly."
    ))

    # -----------------------------------------------------------------------
    # 2  BACKGROUND THEORY
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("2.  Background Theory"))

    story.append(H2("2.1  Neutron Scattering Fundamentals"))
    story.append(P(
        "In a neutron scattering experiment a monochromatic beam of neutrons with "
        "wavevector <b>k</b><sub>i</sub> is scattered by the sample. Neutrons with "
        "final wavevector <b>k</b><sub>f</sub> are detected as a function of the "
        "momentum transfer"
    ))
    story.append(math_block("Q = k_f − k_i   ( |Q| = Q = 4π sinθ / λ )"))
    story.append(P(
        "For an elastic measurement (|<b>k</b><sub>i</sub>| = |<b>k</b><sub>f</sub>|) "
        "on a single crystal, the scattered intensity <i>I</i>(<b>Q</b>) is recorded "
        "over a 3D grid in reciprocal space indexed by the fractional Miller indices "
        "(<i>h</i>, <i>k</i>, <i>l</i>)."
    ))
    story.append(P(
        "The total measured intensity separates into two components:"
    ))
    story.append(math_block("I_total(Q) = I_Bragg(Q) + I_diffuse(Q)"))
    story.append(P(
        "The <b>Bragg contribution</b> <i>I</i><sub>Bragg</sub> consists of sharp "
        "peaks at integer lattice nodes (and satellite peaks for modulated structures). "
        "It encodes the average periodic structure. The <b>diffuse contribution</b> "
        "<i>I</i><sub>diffuse</sub> is the remaining broad, continuous signal that "
        "encodes deviations from the average: atomic displacements, occupancy "
        "disorder, short-range magnetic correlations, and phonon/magnon scattering."
    ))

    story.append(H2("2.2  The 3D Difference Pair Distribution Function"))
    story.append(P(
        "The three-dimensional difference pair distribution function (3D-ΔPDF) is "
        "defined as the Fourier transform of the diffuse scattering intensity:"
    ))
    story.append(math_block("Δρ(r) = FT[ I_diffuse(Q) ] = FT[ I_total(Q) − I_Bragg(Q) ]"))
    story.append(P(
        "In real space, Δρ(<b>r</b>) is a three-dimensional map of interatomic "
        "correlation deviations. A positive value at vector <b>r</b> means there are "
        "<i>more</i> interatomic pairs separated by <b>r</b> than the average structure "
        "predicts; a negative value means <i>fewer</i>. That is the reading of an "
        "atomic map. On a map of magnetic diffuse scattering (a 3D-mΔPDF) a positive "
        "feature means the moments separated by <b>r</b> are parallel on average, a "
        "negative one antiparallel; this reading is exact only without long-range "
        "magnetic order. Peaks in Δρ(<b>r</b>) "
        "at specific real-space positions directly identify the geometry of correlated "
        "displacements or ordered nano-domains."
    ))
    story.append(P(
        "The key practical relation connecting measurement to analysis is:"
    ))
    story.append(math_block(
        "Δρ(r) ≈ FT[ I_total(Q) − I_Bragg(Q) ]"
        "  =  FT[ I_cleaned(Q) ]"
    ))
    story.append(P(
        "where <i>I</i><sub>cleaned</sub>(<b>Q</b>) is the diffuse volume after "
        "ring removal, Bragg punching, backfill and background correction. "
        "The accuracy of Δρ "
        "therefore depends directly on the quality of each preprocessing stage."
    ))
    story.append(info_box(
        "Key Reference",
        "Weber & Simonov, Z. Kristallogr. 227, 238–247 (2012), establish the "
        "3D-ΔPDF formalism; Kobas, Weber & Steurer, Phys. Rev. B 71, 224205 "
        "(2005), introduced the punch-and-fill reduction; Simonov, Weber & "
        "Steurer, J. Appl. Cryst. 47, 2011–2018 (2014), quantify its "
        "experimental uncertainties."
    ))

    story.append(H2("2.3  Coordinate Systems and Conventions"))
    story.append(P(
        "Two coordinate systems are used throughout the package:"
    ))
    story.append(B(
        "<b>Fractional HKL.</b>  Reciprocal-lattice coordinates (<i>h</i>, <i>k</i>, "
        "<i>l</i>) measured in units of the reciprocal basis vectors "
        "<b>a</b>*, <b>b</b>*, <b>c</b>*. Integer values correspond to Bragg "
        "positions; fractional values index the continuous diffuse volume. The "
        "lines of integer h, k, l drawn on a reciprocal-space view are its "
        "<b>HKL grid</b>."
    ))
    story.append(B(
        "<b>Cartesian Q.</b>  Physical momentum transfer in units of Å⁻¹, "
        "related to HKL by the UB matrix: <b>Q</b> = UB · [<i>h</i>, <i>k</i>, "
        "<i>l</i>]ᵀ. The magnitude |<b>Q</b>| = 2π/<i>d</i> (physics convention, "
        "as opposed to the crystallographic 1/<i>d</i> used in Mantid)."
    ))
    story.append(P(
        "The <b>UB matrix</b> combines the orientation matrix U (aligning the crystal "
        "axes to the laboratory frame) and the reciprocal-metric matrix B "
        "(encoding the lattice parameters). Mantid files store the crystallographic "
        "UB (no 2π factor); nebula3d reads this and multiplies by 2π "
        "to convert to the physics convention."
    ))
    story.append(math_block("Q = 2π · UB_cryst · [h, k, l]ᵀ   ( Å⁻¹ )"))

    story.append(H2("2.4  Powder Rings: Physical Origin"))
    story.append(P(
        "Polycrystalline material in the beam path — the sample cryostat, aluminium "
        "heat shields, sample holder, and sample capsule walls — produces "
        "<i>powder diffraction rings</i>: bands of elevated intensity at fixed "
        "|<b>Q</b>| values corresponding to the <i>d</i>-spacings of the polycrystalline "
        "material. For aluminium (FCC, <i>a</i> = 4.046 Å), the strongest ring "
        "is Al(111) at |<b>Q</b>| = 2.69 Å⁻¹."
    ))
    story.append(P(
        "Rings are not isotropic. Detector solid-angle coverage, absorption path "
        "length, and normalization artifacts modulate the ring intensity with azimuthal "
        "direction φ. A useful physical model for the ring contribution at a voxel "
        "with scattering vector magnitude |<b>Q</b>| and azimuthal angle φ is:"
    ))
    story.append(math_block(
        "I_ring(Q, φ) = T(φ) × Σ_i  A_i · G( |Q| − q_i, σ_i )"
    ))
    story.append(P(
        "where <i>G</i>(|<b>Q</b>|−<i>q</i><sub>i</sub>, σ<sub>i</sub>) is "
        "a Gaussian radial profile for ring <i>i</i>, <i>A</i><sub>i</sub> is the "
        "per-ring amplitude, and <i>T</i>(φ) is the shared azimuthal texture "
        "function. The measured signal is:"
    ))
    story.append(math_block(
        "I_measured(Q, φ) = I_diffuse(Q) + I_ring(Q, φ)"
    ))
    story.append(P(
        "Since the diffuse signal of interest does <i>not</i> share the ring's radial "
        "peak structure or azimuthal texture, it is in principle separable from the "
        "ring contribution."
    ))

    # -----------------------------------------------------------------------
    # 3  PACKAGE ARCHITECTURE
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("3.  Package Architecture"))

    story.append(H2("3.1  Overview"))
    story.append(P(
        "The package is installed from source under <tt>src/nebula3d/</tt> and "
        "separates the core data structure, I/O, the algorithmic stages, the "
        "pipeline that runs them, the console's backend, and visualization:"
    ))
    arch_rows = [
        ["<tt>nebula3d/core.py</tt>", "HKLVolume dataclass — the universal data carrier"],
        ["<tt>nebula3d/io/</tt>", "Mantid NeXus reader and writer, HDF5 load/save"],
        ["<tt>nebula3d/symmetry.py</tt>",
         "Laue classes, the grid's symmetry operations, the symmetry average"],
        ["<tt>nebula3d/preprocessing/</tt>",
         "Powder-ring models and their 3D ring test, the ring survey, "
         "the radial-background flatten"],
        ["<tt>nebula3d/analysis/</tt>",
         "Bragg punch and backfill, 3D-ΔPDF transform and its inverse, "
         "Laue-class comparison, Bragg sensing, UB refinement"],
        ["<tt>nebula3d/modulation.py</tt>",
         "The sample's declared modulation: satellites the punch's search leaves alone"],
        ["<tt>nebula3d/pipeline.py</tt>",
         "<tt>PipelineParams</tt> and <tt>run_pipeline</tt>: the stages in order, with resume"],
        ["<tt>nebula3d/demo.py</tt>", "The synthetic demo volume"],
        ["<tt>nebula3d/server/</tt>", "The <tt>nebula3d-web</tt> backend of the browser console"],
        ["<tt>nebula3d/visualization/</tt>", "Slice plots, radial profiles, interactive viewers"],
        ["<tt>nebula3d/utils/</tt>", "UB matrix, d-spacing, Q↔HKL conversion utilities"],
        ["<tt>examples/</tt>", "Pipeline scripts and interactive viewer entry points"],
    ]
    story.append(two_col_table(
        [[Paragraph(r, styles["body_left"]), Paragraph(d, styles["body_left"])]
         for r, d in arch_rows],
        header=[Paragraph("Module", styles["th"]),
                Paragraph("Responsibility", styles["th"])],
        col_widths=[5 * cm, 12 * cm],
    ))

    story.append(H2("3.2  The HKLVolume Data Structure"))
    story.append(P(
        "Every stage of the pipeline operates on an <tt>HKLVolume</tt> dataclass "
        "defined in <tt>src/nebula3d/core.py</tt>:"
    ))
    story.append(code_block(
        "@dataclass\n"
        "class HKLVolume:\n"
        "    data   : NDArray[np.float64]   # shape (nh, nk, nl) intensity\n"
        "    sigma  : NDArray[np.float64]   # shape (nh, nk, nl) standard deviation\n"
        "    mask   : NDArray[np.bool_]     # True = valid (not masked)\n"
        "    h_axis : NDArray               # 1D fractional-HKL H coordinates\n"
        "    k_axis : NDArray               # 1D fractional-HKL K coordinates\n"
        "    l_axis : NDArray               # 1D fractional-HKL L coordinates\n"
        "    ub_matrix : NDArray[np.float64]# (3, 3) physics-convention UB (Angstrom^-1)\n"
        "    instrument: str                # provenance label\n"
        "    sigma_estimated: bool          # True when sigma is sqrt(|I|), not measured"
    ))
    story.append(P("Key methods provided by HKLVolume:"))
    hkl_methods = [
        ["<tt>hkl_grid()</tt>", "Returns (H, K, L) meshgrids of shape (nh, nk, nl)"],
        ["<tt>q_magnitude()</tt>", "Returns |Q| in Å⁻¹ for every voxel"],
        ["<tt>masked_data()</tt>", "Returns data with masked voxels set to NaN"],
        ["<tt>apply_mask(m)</tt>", "Updates the mask in place"],
    ]
    story.append(two_col_table(
        [[Paragraph(m, styles["code"]), Paragraph(d, styles["body_left"])]
         for m, d in hkl_methods],
        header=[Paragraph("Method", styles["th"]),
                Paragraph("Description", styles["th"])],
        col_widths=[5 * cm, 12 * cm],
    ))

    story.append(H2("3.3  File Formats"))
    story.append(H3("Input"))
    story.append(P(
        "The input is an HKL volume, neutron or X-ray: a Mantid "
        "<tt>MDHistoWorkspace</tt> saved as a NeXus file (<tt>*_cc_sub_bkg.nxs</tt>, "
        "correlation chopper with the empty-can background subtracted, or "
        "<tt>*_cc_data.nxs</tt>), or a NeXus Viewer export. The reader "
        "(<tt>nebula3d/io/mantid_nxs.py</tt>) extracts the signal, variance, mask, "
        "axes, and the UB matrix; the Mantid crystallographic UB is rescaled by "
        "2π on read. The symmetry operations a NeXus Viewer export declares are "
        "honoured by every stage."
    ))
    story.append(P(
        "Bin the volume on the crystal's own H, K, L axes (Mantid projections "
        "<tt>u=[1,0,0]</tt>, <tt>v=[0,1,0]</tt>, <tt>w=[0,0,1]</tt>, in any order); "
        "a projected grid is rejected on load. Non-orthogonal cells such as "
        "hexagonal or monoclinic are fine: the UB matrix carries the metric, and "
        "every |<b>Q</b>|-based stage uses it. The 3D-ΔPDF also needs a bin "
        "centred at 0 on each axis."
    ))
    story.append(H3("Output"))
    story.append(P(
        "Every <tt>.h5</tt> the package writes, the stage volumes and the 3D-ΔPDF, "
        "is a Mantid MDHistoWorkspace NeXus file (the <tt>SaveMD</tt> layout), so "
        "Mantid Workbench's <tt>LoadMD</tt> opens it. "
        "Load with <tt>vol = nebula3d.load(path)</tt>; save with <tt>nebula3d.save(vol, path)</tt>. "
        "Each stage output declares the symmetry its data carry, and the ΔPDF "
        "output records the transform configuration and the volume it was made from."
    ))

    # -----------------------------------------------------------------------
    # 4  ALGORITHMS
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("4.  Algorithms"))

    # 4.1 Ring removal
    story.append(H2("4.1  Stage 0: Symmetry Average (Optional)"))
    story.append(H3("4.1.1  What It Does"))
    story.append(P(
        "A single-crystal volume measured on a few detector settings has gaps in "
        "its coverage, and an unsymmetrized volume keeps them. The crystal's Laue "
        "symmetry fills most of them: every voxel of a symmetry orbit holds the "
        "same intensity, so a voxel measured at one equivalent position is "
        "measured at all of them. Switched on with the sample's Laue class, the "
        "stage averages the raw volume over the class before the ring removal: "
        "every voxel takes the equal-weight mean of the measured voxels among its "
        "symmetry equivalents. It follows the NeXus Viewer's rules, and a volume "
        "averaged here equals the one the viewer exports, voxel for voxel."
    ))
    story.append(P(
        "The stage is off by default. Its output, <tt>&lt;stem&gt;_symmetrized.h5</tt>, "
        "declares the operations, and the stages after it read them there: the "
        "punch decides once per orbit, and the ring removal, the backfill and the "
        "background correction average their output over each orbit. An input "
        "that declares a symmetry already (a NeXus Viewer export) passes through "
        "unless <tt>reaverage=True</tt>. The raw coverage edge is always trimmed "
        "before the average (<tt>PipelineParams.edge_trim</tt>, 0 to 3 voxel "
        "layers), so the barely normalised voxels beside unmeasured space are "
        "pooled into no orbit."
    ))
    story.append(P(
        "The uncertainty of an averaged voxel is that of a mean of independent "
        "voxels, √(Σσ²)/n over the n measured members of its orbit. An orbit "
        "with no measured member stays unmeasured."
    ))

    story.append(H3("4.1.2  The Laue Class"))
    story.append(P(
        "<tt>laue</tt> names a preset or gives generators. The presets are "
        "1, −1, 2/m (b unique), 2/m (c unique), mmm, 4/m, 4/mmm, −3, −3m1, −31m, "
        "6/m, 6/mmm, m−3 and m−3m, the trigonal and hexagonal classes on hexagonal "
        "axes. Generators are written like coordinate triplets acting on "
        "reflections and separated by semicolons, for example "
        "<tt>h+k,-h,l; -k,-h,-l; -h,-k,-l</tt>. Which class a sample has is yours "
        "to declare; NEBULA Pilot may suggest one with evidence but does not set it."
    ))
    story.append(P("The run refuses a class it cannot apply:"))
    story.append(B(
        "<b>Grid.</b>  Every operation must send voxel centres onto voxel centres, "
        "so the average needs no interpolation. The axes an operation mixes need "
        "equal steps (H and K for the hexagonal, trigonal and tetragonal classes, "
        "all three for the cubic ones), and every axis a bin centred at 0."
    ))
    story.append(B(
        "<b>Metric.</b>  The operations must be symmetries of the lattice. The "
        "largest change of the reciprocal metric G* = UBᵀ·UB under them is 0 for "
        "a true symmetry of the cell; above 2 % the stage refuses, because "
        "averaging would pool voxels at different |<b>Q</b>|. "
        "<tt>allow_metric_change=True</tt> averages anyway, for a cell you know "
        "better than its UB, and records a warning."
    ))

    story.append(H3("4.1.3  Comparing Laue Classes"))
    story.append(P(
        "Choosing the class wrongly is costly either way: too low a class leaves "
        "coverage gaps unfilled, too high a class imposes operations the sample "
        "lacks. <tt>nebula3d.analysis.laue_compare.compare_laue_classes</tt> gives "
        "the evidence for the choice. For every Laue class the cell allows, it "
        "measures how well the equivalent voxels of the raw volume agree,"
    ))
    story.append(math_block("R_int = Σ |I − ⟨I⟩| / Σ |I|"))
    story.append(P(
        "over the measured voxels of the orbits measured at least twice, in units "
        "of the counting noise, with χ²/dof beside it. It reads the volume twice, "
        "on every measured voxel and on the diffuse alone (the Bragg nodes "
        "masked), with standard errors from a spatial block bootstrap that honour "
        "the correlation of neighbouring voxels. R_int is near the noise level for "
        "the sample's own class and larger for a class with operations the sample "
        "lacks."
    ))
    story.append(P(
        "The comparison suggests the supported class with the most operations: a "
        "class is supported when its R_int rises by no more than 10 % over that of "
        "each of its subgroups, beyond two standard errors. When the diffuse "
        "supports a lower class than the full volume, the suggestion is the "
        "diffuse's, flagged: the Bragg peaks dominate the full reading, and the "
        "higher class would impose their symmetry on the diffuse. Data whose "
        "equivalents agree exactly (symmetrized already but declaring none, or "
        "noise-free) get the class they hold exactly, flagged. When even pooling "
        "whole |<b>Q</b>| shells stays within the noise, it reports no meaningful "
        "preference."
    ))
    story.append(info_box(
        "A suggestion only",
        "The class is yours to declare. Twinning, or domains related by an "
        "operation the sample lacks, make a lower symmetry look higher, and "
        "R_int cannot tell them apart. The rule's two constants (10 %, two "
        "standard errors) are provisional: they are not yet calibrated on "
        "measured volumes. A volume that already declares its symmetry is "
        "refused, since its equivalent voxels agree by construction."
    ))

    story.append(H2("4.2  Stage 1: Powder Ring Removal"))
    story.append(H3("4.2.1  Design Principle"))
    story.append(P(
        "Ring removal is strictly <i>subtractive</i>. The algorithm estimates only "
        "the azimuthally smooth ring intensity and subtracts it. It never masks or "
        "replaces voxels solely because they exhibit radial excess, because radial "
        "excess can be genuine anisotropic diffuse scattering."
    ))

    story.append(H3("4.2.2  Pooled Sector Model (Default)"))
    story.append(P(
        "The default model (<tt>ring_model=\"pooled\"</tt>, "
        "<tt>nebula3d.preprocessing.fit_pooled_rings</tt>) assumes no radial line "
        "shape. On measured volumes a ring's radial position and width wander "
        "with direction, so a model that ties each ring to one line shape "
        "subtracts it at the wrong |<b>Q</b>| over part of the sphere. The pooled "
        "model lets the volume's own stack of planes supply the statistics one "
        "plane lacks:"
    ))
    for name, desc in [
        ("Sector profiles",
         "On each plane, the median radial profile of every azimuthal sector "
         "(72 sectors of 5°) on |Q| bins of 0.02 Å⁻¹, never finer than half a voxel."),
        ("Shells",
         "Ring candidates are narrow peaks of the pooled profile that rise 6 times "
         "its noise above a SNIP baseline. A weaker one is added only if it sits "
         "on an FCC aluminium line, the lattice parameter fitted from the strong rings."),
        ("Pooling",
         "Each sector profile becomes the weighted median over a small solid angle "
         "of the ring sphere: the neighbouring sectors and the planes within ±5° "
         "at that |Q|."),
        ("Ring excess",
         "A SNIP baseline under each pooled profile, one window per ring cluster. "
         "The excess is kept inside the confirmed shells and capped."),
        ("Subtraction",
         "The excess is subtracted, interpolated over azimuth and |Q| at every voxel."),
    ]:
        story.append(B(f"<b>{name}.</b>  {desc}"))
    story.append(P(
        "<b>Only confirmed rings are subtracted.</b> A shell is a powder ring only "
        "if it rises at its |<b>Q</b>| in nearly every direction over the sphere; "
        "the crystal's own scattering rises there in some directions only. A grid "
        "too coarse for that test (less than one voxel across 0.16 Å⁻¹) cannot "
        "tell the two apart: the stage then subtracts no shell, and its log line "
        "ends on a notice, marked ⚠, that names the candidates it did not "
        "confirm. Use a finer grid."
    ))

    story.append(H3("4.2.3  Per-Plane Patch Model"))
    story.append(P(
        "<tt>ring_model=\"patched\"</tt> selects the earlier default, implemented in "
        "<tt>nebula3d/preprocessing/radial_background.py</tt> as "
        "<tt>PatchedRadialRingModel</tt>. It processes the volume one H-slice "
        "(0kl plane) at a time and builds a non-parametric radial ring model in "
        "azimuthal patches:"
    ))
    steps = [
        ("1. Azimuthal patches",
         "The reference plane (default hk0) defines the azimuthal angle "
         "φ = atan2(k_Q, h_Q). The full range φ ∈ [0, 2π) is divided "
         "into N overlapping patches, each weighted by a Hann window to ensure smooth "
         "blending across patch boundaries."),
        ("2. Robust radial profile",
         "Within each azimuthal patch, voxels are binned by |Q| and a trimmed-mean "
         "profile is computed. The trimmed mean rejects high-tail outliers (Bragg peaks) "
         "and low-tail outliers (detector gaps), yielding a clean estimate of the combined "
         "diffuse + ring signal in each bin."),
        ("3. SNIP baseline estimation",
         "A smooth diffuse baseline is estimated from the robust profile using a "
         "morphological opening: successive minimum and maximum filters with a kernel "
         "wider than the expected ring width. Light polynomial smoothing is applied. "
         "This is equivalent to the Sensitive Nonlinear Iterative Peak (SNIP) "
         "clipping algorithm common in nuclear spectroscopy."),
        ("4. Ring component",
         "The ring component for each patch is: ring(|Q|) = max(0, prof − base). "
         "Taking the positive part ensures no diffuse signal is subtracted when "
         "the profile lies below the baseline (noise fluctuations)."),
        ("5. Subtraction",
         "Each voxel receives a Hann-weighted blend of the ring estimates from its two "
         "nearest azimuthal patches, interpolated to the voxel’s exact |Q|. "
         "Cross-H confirmed ring shells and amplitude ceilings from adjacent H planes "
         "are propagated to prevent integer-H Bragg artifacts from masquerading as "
         "powder rings in nearby planes."),
    ]
    for step_name, step_desc in steps:
        story.append(KeepTogether([
            P(f"<b>{step_name}.</b>  {step_desc}"),
        ]))

    story.append(H3("4.2.4  Factored Gaussian/SVD Model (Legacy)"))
    story.append(P(
        "The older algorithm (<tt>PatchedRingModel</tt>) remains in the package and "
        "is useful background. It fits a rank-1 factored model to the amplitude matrix:"
    ))
    story.append(math_block("A[i, P] ≈ A_i × T[P]"))
    story.append(P(
        "where index <i>i</i> runs over rings and <i>P</i> over azimuthal patches. "
        "A rank-1 SVD extracts per-ring amplitudes A<sub>i</sub> and patch textures T[P]. "
        "A Fourier series <i>T</i>(φ) is then fitted to give a smooth, periodic "
        "texture function. The quality of the rank-1 approximation is monitored via "
        "<tt>rank1_variance</tt>; values ≥ 0.90 confirm the shared-texture assumption."
    ))

    story.append(H3("4.2.5  Diagnostic Metrics"))
    story.append(two_col_table(
        [
            [Paragraph("<tt>rank1_variance</tt>", styles["code"]),
             Paragraph("Fraction of amplitude-matrix variance explained by rank-1 SVD. "
                        "≥ 0.90 confirms shared T(φ). Lower values suggest per-ring "
                        "texture fitting is needed.", styles["body_left"])],
            [Paragraph("Per-patch counts", styles["body_left"]),
             Paragraph("Sparse patches receive lower weight; uniform coverage is ideal.",
                        styles["body_left"])],
            [Paragraph("Raw vs baseline profiles", styles["body_left"]),
             Paragraph("Plot with plot_radial_profile() to visually verify ring isolation.",
                        styles["body_left"])],
        ],
        header=[Paragraph("Diagnostic", styles["th"]),
                Paragraph("Interpretation", styles["th"])],
        col_widths=[4.5 * cm, 12.5 * cm],
    ))

    # 4.2 Bragg punch
    story.append(H2("4.3  Stage 2: Bragg Peak Punching"))
    story.append(P(
        "Bragg punching is implemented in <tt>nebula3d/analysis/bragg.py</tt> by the "
        "<tt>BraggRemover</tt> class. The recommended production mode is "
        "<tt>mode=\"both\"</tt>, which combines a lattice-aware integer-node pass "
        "followed by an hkl-agnostic search pass."
    ))

    story.append(H3("4.3.1  Integer-Node Path"))
    story.append(P(
        "The integer-node path exploits the known lattice geometry:"
    ))
    int_steps = [
        ("Enumerate", "All integer (h, k, l) nodes within the HKL volume extent are listed."),
        ("Detect",
         "A local HKL window of half-width <tt>detect_window_hkl</tt> is inspected around "
         "each node. By default (<tt>integer_detect=\"significance\"</tt>) the node is "
         "retained when the excess at the window's brightest voxel over its own "
         "background, the median of a shell between 1× and 2× the resolution "
         "ellipsoid, reaches <tt>min_significance</tt> standard errors, corrected for "
         "picking the brightest of the window's voxels. Nothing in this test depends on "
         "the intensity units, so X-ray rates and neutron counts are judged alike, and "
         "a broad diffuse maximum at a node, no higher than its own surroundings, is "
         "left alone. With <tt>integer_max_shell_fraction</tt> (pipeline 0.15) a node "
         "is also rejected when it is resolvably broader than a Bragg peak: its 1×–2× "
         "shell still holds more than that fraction of its core's excess over a 3×–4× "
         "shell. A punch sized for a peak would take the core of such a maximum and "
         "leave its skirt. <tt>integer_detect=\"floors\"</tt> keeps the earlier test: the "
         "peak exceeds <tt>min_intensity</tt> and the local median by "
         "<tt>min_prominence</tt>, in data units."),
        ("Recentre",
         "The punch centre is moved to the measured local maximum within the detection window."),
        ("Fit shape (optional)",
         "If <tt>integer_optimize_shape=True</tt>, the covariance of the peak core (the "
         "connected voxels above a threshold fraction of the peak height) is computed in "
         "Q and corrected for the cut, giving a tilted ellipsoid along the peak's own "
         "principal axes. It always contains the resolution ellipsoid of the punch frame "
         "and is capped at <tt>max_radius_scale</tt> times it; peaks too weak to measure "
         "get the resolution ellipsoid."),
        ("Guard (H-slab)",
         "The parameter <tt>integer_h_guard_hkl</tt> clips each integer-node punch to a "
         "slab of half-width H<sub>guard</sub> centred on the integer-H plane. This "
         "prevents strong Bragg holes at H=0 from extending into the diffuse planes at "
         "H=±1/3 or H=±2/3."),
    ]
    for s_name, s_desc in int_steps:
        story.append(B(f"<b>{s_name}.</b>  {s_desc}"))

    story.append(H3("4.3.2  Weak Bragg at Integer Nodes"))
    story.append(P(
        "With the floors test (<tt>integer_detect=\"floors\"</tt>), weak peaks at "
        "integer nodes can fall below the absolute "
        "<tt>min_intensity</tt> and <tt>min_prominence</tt> floors but still be "
        "sharp local outliers. The parameter <tt>integer_local_prominence_n_mad</tt> "
        "catches these by requiring the prominence to exceed a multiple of the local "
        "Median Absolute Deviation (MAD) within the detection window. Because this "
        "criterion is <i>locked to integer lattice nodes</i> (never applied at fractional "
        "positions), it cannot punch the q=1/3 diffuse planes. An additional small "
        "absolute floor <tt>integer_local_min_prominence</tt> avoids false positives "
        "in very flat regions."
    ))

    story.append(H3("4.3.3  Search Path (HKL-Agnostic)"))
    story.append(P(
        "The search path detects off-integer satellites and any sharp feature "
        "missed by the integer pass. At each |<b>Q</b>| shell, a robust background "
        "level is estimated as:"
    ))
    story.append(math_block("bg_threshold = median(I_shell) + n_mad × MAD(I_shell)"))
    story.append(P(
        "Local maxima above this threshold and the floors "
        "<tt>search_min_intensity</tt> and <tt>search_min_prominence</tt> are "
        "retained as punch centres. The pipeline gives the floors in units of the "
        "diffuse scatter (<tt>search_floor_unit=\"scatter\"</tt>: the median over "
        "|<b>Q</b>| shells of each shell's 1.4826·MAD), so they follow the data's "
        "intensity scale."
    ))
    story.append(P(
        "The search punches sharp peaks off the lattice, satellites included. A "
        "sample's satellites are a fact about it, declared like its symmetry. In "
        "the pipeline that is its <b>modulation</b> "
        "(<tt>PipelineParams.modulation</tt>): the wave vector k, the order, and "
        "the form, either the points G ± m·k or the planes through them. The "
        "search then leaves those positions alone, at every position equivalent "
        "under the symmetry. Nothing is protected by default. When a run's sharp "
        "off-lattice peaks bunch at one commensurate fraction, as an undeclared "
        "modulation would leave them, the punch says so. "
        "<tt>BraggRemover</tt> itself takes H-plane exclusions:"
    ))
    story.append(B(
        "<b>Explicit exclusion.</b>  A list of H-plane centres "
        "(<tt>search_exclude_h_centers</tt>) defines fixed exclusion slabs of "
        "half-width <tt>search_exclude_h_half_width</tt>."
    ))
    story.append(B(
        "<b>Periodic exclusion (preferred).</b>  "
        "<tt>search_exclude_h_fractions</tt> defines fractional parts modulo 1. "
        "For example, fractions [0.3333, 0.6667] protect every H = n ± 1/3 and "
        "n ± 2/3 plane across the full H range, covering higher-order satellites "
        "at H = ±4/3, ±5/3, … that a fixed-centre list would miss."
    ))

    story.append(H3("4.3.4  Punch Shape"))
    story.append(P(
        "The punch is sized in <b>Q</b> (Å⁻¹): the physical peak profile is a "
        "function of Q and does not depend on the lattice constants. Each peak is "
        "punched as an ellipsoid about its fitted centre,"
    ))
    story.append(math_block("δhklᵀ · A · δhkl ≤ 1"))
    story.append(P(
        "where A is built from the radii and the UB matrix. Two frames give the radii:"
    ))
    story.append(B(
        "<b>Spherical frame (default).</b>  <tt>punch_frame=\"spherical\"</tt> with "
        "<tt>punch_spherical_radii=(0.097, 0.072, 0.115)</tt> Å⁻¹ along each "
        "peak's radial, polar and azimuthal axes."
    ))
    story.append(B(
        "<b>Reciprocal-axis frame.</b>  <tt>punch_frame=\"q\"</tt> takes one "
        "Q-sphere (<tt>punch_q_radius</tt>) or radii along a*, b*, c* "
        "(<tt>punch_q_radii</tt>). Each radius is how far the punch reaches along "
        "its axis, and equal radii are the sphere |δ<b>Q</b>| ≤ r, on any cell, "
        "hexagonal and monoclinic included. With unequal radii on an oblique "
        "cell the reciprocal axes are not the ellipsoid's principal axes, and "
        "its longest reach can pass the largest radius by a few percent."
    ))
    story.append(P(
        "These radii are the resolution floor: the per-peak fit always contains "
        "this ellipsoid and grows it along the peak's own principal axes where "
        "the peak is wider. The <tt>margin</tt> guard band is in Å⁻¹ too. On top "
        "of the floor, the footprint decides how far each punch goes:"
    ))
    story.append(B(
        "<b>Own width (pipeline default).</b>  <tt>punch_footprint=\"own\"</tt> "
        "punches each peak to its own measured width: the line-cut FWHM along H, "
        "K and L defines a Gaussian, and the radius is where it falls to "
        "<tt>profile_n_sigma</tt> times the local noise. A sharp spike on a broad "
        "diffuse maximum then takes a narrow punch and leaves the maximum."
    ))
    story.append(B(
        "<b>Profile-matched.</b>  <tt>punch_footprint=\"profile\"</tt> gives every "
        "peak the shape of the dataset's shared Bragg profile, scaled to its "
        "height. A peak whose own width cannot be measured falls back to it."
    ))
    story.append(B(
        "<b>Tail-following.</b>  <tt>punch_footprint=\"tail\"</tt> is the "
        "profile-matched hole with the H guard off unless a modulation is "
        "declared, for peaks with a skirt in every direction. With a modulation "
        "declared the guard holds as it is set. It is a choice made per run: "
        "nothing switches to it."
    ))
    story.append(B(
        "<b>Ellipsoid.</b>  <tt>punch_footprint=\"ellipsoid\"</tt> punches the "
        "frame's ellipsoid itself."
    ))

    story.append(H3("4.3.5  Direct Beam"))
    story.append(P(
        "The direct beam at <b>Q</b> = 0 is much broader than ordinary Bragg peaks "
        "and is treated separately. It is punched after all other peaks, using "
        "independent radii specified by <tt>incident_beam_ellipsoid_radii_hkl</tt> "
        "(its radii along a*, b*, c* in Å⁻¹, <tt>incident_beam_q_radii</tt>, are "
        "the punch's reach along each axis, as above). "
        "The backfill of the direct-beam hole uses a specially shifted radial shell "
        "just outside the punch boundary, preventing the over-subtraction halo from "
        "contaminating the fill."
    ))

    # 4.3 Backfill
    story.append(H2("4.4  Stage 3: Bragg-Hole Backfill"))
    story.append(P(
        "After punching, masked voxels must be replaced with physically reasonable "
        "estimates before the Fourier transform. The dedicated wrapper is "
        "<tt>backfill_bragg()</tt> in <tt>nebula3d/analysis/bragg_fill.py</tt>."
    ))

    story.append(P(
        "Each hole is filled from the diffuse intensity <i>around</i> it (the "
        "3D-ΔPDF punch-and-fill convention). Every punch sits on a "
        "reciprocal-lattice node, so any bias of the fill at the nodes repeats on "
        "the lattice and Fourier-transforms into spurious ΔPDF features at the "
        "lattice vectors, where the real correlations are."
    ))

    story.append(H3("4.4.1  Laplace Fill (Default)"))
    story.append(P(
        "<tt>method=\"laplace\"</tt> solves the discrete Laplace equation "
        "(6-neighbour stencil) in every hole, so the fill continues the "
        "surrounding diffuse smoothly with no edge step. All holes form one "
        "sparse block-diagonal system solved by Jacobi-preconditioned conjugate "
        "gradients. The Dirichlet boundary sits <tt>laplace_gap</tt> (default 1) "
        "voxels outside the punch so leaked Bragg tails do not pull the fill up; "
        "the band is filled too, so the fill meets the kept data at its "
        "boundary with no step."
    ))

    story.append(H3("4.4.2  Local Fill"))
    story.append(P(
        "<tt>method=\"local\"</tt> fills each connected punched component from a "
        "dilated-shell median of nearby valid voxels, falling back to the global "
        "median if too few neighbours are available. It is robust to Bragg tails "
        "leaking past the punch edge; the fill is flat, leaving a small step at "
        "the hole edge."
    ))

    story.append(H3("4.4.3  Q-Shell Fill (Comparison Only)"))
    story.append(P(
        "<tt>method=\"q_shell\"</tt> fills each hole with the median of all valid "
        "voxels in its |<b>Q</b>| bin (step <tt>q_shell_step</tt>). It ignores "
        "the diffuse structure at the lattice nodes (correlations at "
        "lattice-vector separations peak or dip exactly there), so it is biased "
        "at every node and leaves lattice-vector artefacts in the ΔPDF. Kept for "
        "comparison only."
    ))

    story.append(H3("4.4.4  Removed: Generic Image Inpainting"))
    story.append(P(
        "Total-variation (Chambolle–Pock), Laue-symmetry copying, RBF and "
        "biharmonic inpainting were removed. They carry no model of diffuse "
        "scattering: TV assumes a piecewise-constant image and leaves staircase "
        "artefacts, and every symmetry copy of a punched Bragg node is itself "
        "punched. Coverage gaps are best filled by symmetrising the data: before "
        "it reaches the pipeline, or with the symmetry average (Section 4.1)."
    ))

    # 4.5 Background correction
    story.append(H2("4.5  Stage 4: Background Correction"))
    story.append(P(
        "The console calls this stage <i>Background correction</i> and its output "
        "<i>background-corrected</i>; the code, the settings and the files keep the "
        "name <tt>flatten</tt> (<tt>flatten_enabled</tt>, <tt>FlattenParams</tt>, "
        "<tt>*_flattened.h5</tt>). It is the pipeline's explicit background-removal "
        "step, on by default."
    ))
    story.append(P(
        "The stage sweeps spherical |<b>Q</b>| shells, fits an isotropic pedestal "
        "to each shell's floor, and subtracts it:"
    ))
    story.append(math_block("I_bg(Q) = const + c · F(Q)²   [ + b · Q² ]"))
    story.append(P(
        "The constant is nuclear incoherent scattering and <i>F</i> is the form "
        "factor of the sample's magnetic ion (<tt>ion</tt>; the default is none, a "
        "constant only). Both terms are self scattering, so the 3D-ΔPDF changes "
        "only at r ≈ 0, while the anisotropic diffuse, the Bragg residuals and "
        "isotropic pair correlations are kept. A background that rises with "
        "|<b>Q</b>| (thermal diffuse scattering, and Compton scattering with "
        "X-rays; leading term ∝ Q²) is not F²-shaped: <tt>q2_term=True</tt> adds "
        "the b·Q² term, held at its value past the end of the fit range."
    ))
    story.append(P(
        "The <b>floor</b> of a shell is the 25th percentile of its measured voxels, "
        "in shells 0.05 Å⁻¹ wide; a shell with fewer than 20 measured voxels has "
        "none. The model is fitted to the floors inside the fit range (0.8 to "
        "10 Å⁻¹ by default). After a good correction the floors sit near zero and "
        "level at every |<b>Q</b>|. Floors that still rise with |<b>Q</b>| are a "
        "pedestal the model left, most often the inelastic background that the "
        "Q² term takes."
    ))
    story.append(info_box(
        "One background remover, not two",
        "The transform's own Gaussian subtraction (SUBTRACT_BG, Section 4.6.3) is "
        "the legacy alternative and is off by default. Use the background "
        "correction or SUBTRACT_BG, never both: running both removes the "
        "background twice, and the per-H-plane blur destroys the on-axis "
        "H-direction signal that this stage preserves."
    ))

    # 4.6 3D-DPDF
    story.append(H2("4.6  Stage 5: 3D-ΔPDF Transform"))

    story.append(H3("4.6.1  Correct FFT Recipe"))
    story.append(P(
        "The cleaned volume stores <b>Q</b>=0 at the <i>array centre</i> (index "
        "n//2), but NumPy’s <tt>fftn</tt> expects the origin at index [0,0,0]. "
        "A correct, centred Fourier transform of the real, centrosymmetric "
        "I(<b>Q</b>) must therefore be:"
    ))
    story.append(math_block(
        "Δρ = fftshift( fftn( ifftshift( I_windowed ) ) ).real"
    ))
    story.append(P(
        "Applied step by step in <tt>nebula3d/analysis/delta_pdf.py</tt>:"
    ))
    fft_steps = [
        ("Check the origin",
         "The centre voxel must hold Q=0: each axis needs a bin centred at 0. "
         "A grid that is off is refused, naming the axis; nothing is phase-corrected."),
        ("Fill masked voxels",
         "Replace masked voxels with 0. The backfilled volume should already be "
         "NaN-free; this is a safety guard."),
        ("Optional Q-space crop",
         "Symmetrically crop to |H| ≤ h_max, |K| ≤ k_max, |L| ≤ l_max, "
         "keeping the array centred on Q=0. By default the full range is kept, "
         "which gives the finest real-space grid."),
        ("Remove DC",
         "Subtract the window-weighted mean c = Σ w·I / Σ w, so the windowed "
         "input w·(I − c) sums to zero exactly. This zeroes the r=0 "
         "self-correlation spike and leaves no step at the box faces. The mean is "
         "taken over the voxels kept (Section 4.6.6)."),
        ("Apodize",
         "Multiply by a window to suppress termination ripples from the finite "
         "|Q| range: Gaussian of width gaussian_sigma × Q_max (the pipeline's "
         "default, σ = 0.4), Hann, or none. Both tapers reach zero at the box "
         "edge. The window is a product of tapers along H, K and L, or, where a "
         "lattice symmetry mixes the axes (a hexagonal cell), a taper in an "
         "ellipsoidal radius, so equivalent directions get the same resolution "
         "(window_shape, default auto)."),
        ("Zero-pad symmetrically",
         "Pad to the next fast FFT length in each dimension, keeping Q=0 on the new centre. "
         "One-sided padding shifts the origin and breaks the ifftshift below. "
         "Zero-padding provides sinc-interpolation of the real-space grid; it does not "
         "increase intrinsic resolution, which is set by the Q_max and apodization window."),
        ("Transform",
         "ifftshift → fftn → fftshift: move Q=0 to the corner, transform, "
         "then recentre r=0."),
        ("Take real part",
         "The transform of centrosymmetric data I(Q)=I(−Q) is real; "
         "the imaginary part is numerical noise and a useful diagnostic."),
    ]
    for i, (s, d) in enumerate(fft_steps, 1):
        story.append(B(f"<b>Step {i}: {s}.</b>  {d}"))

    story.append(H3("4.6.2  Real-Space Axes"))
    story.append(P(
        "The real-space coordinate along axis <i>a</i> is computed from the FFT "
        "frequency grid and the UB matrix:"
    ))
    story.append(math_block(
        "Δh = (h_max − h_min) / (n_h − 1)"
    ))
    story.append(math_block(
        "freq_h = fftshift( fftfreq(n_h_padded, d=Δh) )   [cycles per HKL unit]"
    ))
    story.append(math_block(
        "x_a = freq_h × |a|   [Å],   (a, b, c) = rows of 2π · inv(UB)ᵀ"
    ))
    story.append(P(
        "The direct-lattice vectors come from the UB matrix, and their lengths "
        "convert cycles per HKL unit to Å. The 3D-ΔPDF keeps the cell angles of a "
        "non-orthogonal cell, and the viewers draw each section at its real angle."
    ))

    story.append(H3("4.6.3  The Axis-Cross Artifact and Its Removal"))
    story.append(P(
        "A common artifact in 3D-ΔPDF maps is a bright cross along the "
        "<i>y</i><sub>K</sub>=0 and <i>z</i><sub>L</sub>=0 axes in the "
        "<i>y</i><sub>K</sub>–<i>z</i><sub>L</sub> plane. Diagnosis showed:"
    ))
    for d in [
        "The cross is present on planes with <i>no</i> Bragg peaks (e.g. H=1/3).",
        "The input has 0% masked voxels along the axis lines.",
        "Replacing the exact K=0 or L=0 input lines with neighbour averages has no effect.",
    ]:
        story.append(B(d))
    story.append(P(
        "The root cause is a broad, slowly-varying <i>diffuse envelope</i> centred "
        "near K=L=0. This envelope is approximately separable "
        "(I ≈ f(K) + g(L)), and the Fourier transform of a separable function "
        "concentrates on the two principal axes. The Hann window, itself a centred "
        "separable hump, multiplies this effect. Subtraction of the scalar mean "
        "only removes the DC term; it leaves the envelope shape untouched."
    ))
    story.append(P(
        "The pipeline removes this background before the transform, at stage 4 "
        "(Section 4.5). The transform's own smooth-background subtraction is the "
        "legacy alternative: a Gaussian blur with σ ≈ 1.5 r.l.u. (per-axis "
        "control available), subtracted before windowing:"
    ))
    story.append(math_block(
        "I_new = I − GaussianBlur(I, σ)"
    ))
    story.append(P(
        "This removes the separable envelope while preserving the oscillatory "
        "modulation (the genuine diffuse structure). As with all ΔPDF background "
        "subtractions, genuine very-long-period / low-<i>r</i> correlations at the "
        "same length scale as the background cannot be cleanly separated and are "
        "also attenuated."
    ))
    story.append(info_box(
        "Legacy alternative",
        "SUBTRACT_BG=\"0,1.5,1.5\" applies a per-axis Gaussian blur with "
        "σ_H=0 (slice-wise background), σ_K=1.5, σ_L=1.5 r.l.u. It is off by "
        "default. Use it only with the background correction off (FLATTEN=0), "
        "never together with it."
    ))

    story.append(H3("4.6.4  Near-Origin Spike"))
    story.append(P(
        "A strong feature at r &lt; ~3 Å remains in all 3D-ΔPDF maps. It "
        "originates from residual high-|Q| Bragg leakage, discontinuities at the "
        "punch-hole boundaries, and the direct-beam punch. Colour scales are "
        "therefore set from the p99 of |Δρ| at r &gt; 3 Å so this "
        "near-origin spike does not dominate the display."
    ))

    story.append(H3("4.6.5  Centring Bug (Fixed)"))
    story.append(P(
        "Earlier code computed <tt>fftshift(fftn(data))</tt> without "
        "<tt>ifftshift</tt> and used one-sided zero-padding. With Q=0 at the array "
        "centre, the missing <tt>ifftshift</tt> introduces a linear phase ramp "
        "e<sup>−iπk</sup> = (−1)<sup>k</sup> across the output. "
        "Taking the real part then <i>flips the sign of real-space features by pixel "
        "parity</i>, so each correlation peak splits into mixed positive/negative lobes. "
        "This has been fixed in all current code; the regression test "
        "<tt>test_delta_pdf_centring_positive_peak</tt> guards against reintroduction."
    ))

    story.append(H3("4.6.6  |Q| Band and Measured Coverage"))
    story.append(P(
        "<b>|Q| band.</b>  <tt>q_band=(q_min, q_max)</tt> transforms only the "
        "voxels inside a band of |<b>Q</b>| (the console's ΔPDF |Q| min and max). "
        "The band is a hard cut. The mean is taken over the data inside the band, "
        "and the voxels outside it enter as ΔI = 0, zeroed after the mean is "
        "subtracted, as unmeasured space does. The band's edge therefore adds no "
        "step to the input and no ripple to the map; a constant I(<b>Q</b>) gives "
        "an empty map with any band. The band does not move the window."
    ))
    story.append(P(
        "<b>Measured coverage.</b>  With <tt>window_support</tt> on (the "
        "default), the transform takes the input volume's mask as its support. "
        "The mean is weighted over the support only, and where unmeasured space "
        "reaches the box faces the window is shrunk to the coverage, until at most "
        "10⁻³ of its weight lies on unmeasured space. Holes enclosed by data do "
        "not count."
    ))

    story.append(H2("4.7  Stage 6: Consistency Check"))
    story.append(P(
        "The check inverse-transforms the 3D-ΔPDF back to reciprocal space "
        "(<tt>invert_delta_pdf</tt>) and compares <b>data | back-FFT | residual</b>. "
        "It transforms what the run transformed, as the run did: the volume the "
        "ΔPDF was made from, with the same window, padding and subtractions, "
        "which the ΔPDF file records. A faithful transform gives a Pearson r "
        "close to 1 against the data's even part under Q → −Q "
        "(<tt>pearson_r_even</tt>), the part the real transform keeps; against "
        "unsymmetrised data r is lower by their odd part, mostly counting noise. "
        "The console's Q–R Band Transform page runs the same check interactively, "
        "with adjustable |<b>Q</b>| and real-space |<b>R</b>| bands (Section 9.5)."
    ))

    # -----------------------------------------------------------------------
    # 5  INSTALLATION
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("5.  Installation and Setup"))

    story.append(H2("5.1  Requirements"))
    req_rows = [
        ["Python", "≥ 3.10", "Core language"],
        ["numpy", "≥ 1.24", "Array operations, FFT"],
        ["scipy", "≥ 1.10", "Interpolation, Gaussian filters"],
        ["h5py", "≥ 3.8", "HDF5 file I/O"],
        ["matplotlib", "≥ 3.7", "Visualization"],
    ]
    tbl = Table([["Package", "Version", "Purpose"]] + req_rows,
                colWidths=[3.5 * cm, 3 * cm, 10.5 * cm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 9),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
        ("GRID", (0, 0), (-1, -1), 0.4, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl)

    story.append(H2("5.2  Install from Source"))
    story.append(P(
        "nebula3d is not on PyPI; install it from a clone:"
    ))
    story.append(code_block(
        "git clone https://github.com/drthyang/nebula3d\n"
        "cd nebula3d\n"
        "pip install -e \".[web]\"      # the package and the console's backend\n"
        "pip install -e \".[dev]\"      # adds pytest, ruff and mypy"
    ))

    story.append(H2("5.3  Running the Console"))
    story.append(P(
        "The browser console has two run modes that share one UI and the same "
        "reduction code. <b>In the browser</b>, with no install: open "
        "<link href=\"https://drthyang.com/nebula3d/\">drthyang.com/nebula3d</link>. "
        "The complete pipeline runs in your browser; you load your own file, or "
        "the built-in demo volume, and nothing is uploaded. It holds up to about "
        "80 M voxels in a desktop browser and about 5 M on a phone or tablet. "
        "<b>Natively</b>, with no size limit:"
    ))
    story.append(code_block(
        "nebula3d-web                              # serves http://127.0.0.1:8000\n"
        "nebula3d-web --data-root /path/to/data    # raw/ and processed/ live elsewhere\n"
        "nebula3d-web --no-browser                 # headless or remote"
    ))
    story.append(P(
        "By default it reads <tt>./data</tt> (the <tt>raw/</tt> and "
        "<tt>processed/</tt> layout). From a source checkout, build the UI once "
        "first with <tt>make web-install</tt> and <tt>make ui</tt>; otherwise "
        "only the API is served."
    ))

    story.append(H2("5.4  Running the Scripts"))
    story.append(P(
        "Run the scripts in <tt>examples/</tt> from the repository root, with "
        "the package on the path:"
    ))
    story.append(code_block(
        "export PYTHONPATH=src\n"
        "export MPLCONFIGDIR=/tmp/mpl"
    ))
    story.append(P(
        "<tt>MPLCONFIGDIR</tt> keeps Matplotlib cache files outside the repository. "
        "Place the input volume in <tt>data/raw/</tt>; outputs go to "
        "<tt>data/processed/</tt>."
    ))

    story.append(H2("5.5  Verifying the Installation"))
    story.append(code_block(
        "PYTHONPATH=src python3 -c \"import nebula3d; print(nebula3d.__version__)\"\n"
        "PYTHONPATH=src python3 -m pytest"
    ))

    # -----------------------------------------------------------------------
    # 6  WORKFLOW
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("6.  End-to-End Workflow"))

    story.append(H2("6.1  One-Command Pipeline"))
    story.append(P(
        "The script <tt>examples/run_pipeline.py</tt> runs the compute stages in "
        "order: ring removal, Bragg punch, backfill, background correction, the "
        "3D-ΔPDF transform and the consistency check. It skips the stages whose "
        "outputs already exist, then opens the cleanup and ΔPDF viewers:"
    ))
    story.append(code_block(
        "DATA_FILE=data/raw/your_volume_cc_sub_bkg.nxs \\\n"
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  python3 examples/run_pipeline.py"
    ))
    story.append(P("Key environment overrides:"))
    pipe_rows = [
        [Paragraph("<tt>DATA_FILE</tt>", styles["code"]),
         Paragraph("Path to the input file", styles["body_left"])],
        [Paragraph("<tt>NO_VIEWER=1</tt>", styles["code"]),
         Paragraph("Stop after the outputs and the consistency check; open no GUI viewer",
                   styles["body_left"])],
        [Paragraph("<tt>FORCE=1</tt>", styles["code"]),
         Paragraph("Recompute every stage even if its output exists", styles["body_left"])],
        [Paragraph("<tt>FORCE_FROM=rings|punch|backfill|flatten|pdf|check</tt>", styles["code"]),
         Paragraph("Recompute from the named stage onward", styles["body_left"])],
        [Paragraph("<tt>FLATTEN=0</tt>", styles["code"]),
         Paragraph("Skip the background correction (stage 4)", styles["body_left"])],
        [Paragraph("<tt>CONSISTENCY=0</tt>", styles["code"]),
         Paragraph("Skip the final back-FFT consistency check", styles["body_left"])],
    ]
    story.append(two_col_table(pipe_rows,
                               header=[Paragraph("Variable", styles["th"]),
                                       Paragraph("Effect", styles["th"])],
                               col_widths=[5.5 * cm, 11.5 * cm]))
    story.append(P(
        "The symmetry average (stage 0) runs from the Python API and the "
        "console (Sections 6.4 and 9.2). For a 3D-PDF that keeps the Bragg peaks "
        "(total scattering, a Patterson-like map), "
        "<tt>examples/run_pipeline_pdf.py</tt> skips the punch and the backfill."
    ))

    story.append(H2("6.2  Stage-by-Stage Commands"))

    story.append(H3("Stage 1: Ring Removal"))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl RING_PRESET=cc_on \\\n"
        "  python3 examples/remove_rings_3d.py"
    ))
    story.append(PL("Output: <tt>data/processed/*_ringremoved.h5</tt>"))

    story.append(H3("Stage 2: Bragg Punch"))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  PUNCH_PRESET=cc_on MODE=both MIN_I=0.8 MIN_PROM=0.8 \\\n"
        "  INTEGER_FIT_POSITION=1 INTEGER_FIT_SHAPE=1 \\\n"
        "  INTEGER_H_GUARD=0.12 \\\n"
        "  SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667 \\\n"
        "  SEARCH_EXCLUDE_H_WIDTH=0.08 PREVIEW=0 \\\n"
        "  python3 examples/punch_bragg_3d.py"
    ))
    story.append(PL("Output: <tt>data/processed/*_braggpunched.h5</tt>"))
    story.append(PL(
        "The <tt>SEARCH_EXCLUDE_H_*</tt> settings protect the planes H = n ± 1/3; "
        "leave them out for a sample without that modulation."
    ))

    story.append(H3("Stage 3: Backfill"))
    story.append(code_block(
        "PYTHONPATH=src METHOD=laplace \\\n"
        "  python3 examples/backfill_bragg_3d.py"
    ))
    story.append(PL("Output: <tt>data/processed/*_braggpunched_backfilled.h5</tt>"))

    story.append(H3("Stage 4: Background Correction"))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  python3 examples/flatten_background_3d.py"
    ))
    story.append(PL("Output: <tt>data/processed/*_backfilled_flattened.h5</tt>"))
    story.append(PL(
        "Set <tt>ION</tt> to the sample's magnetic ion and <tt>Q2=1</tt> for a "
        "background that rises with |Q|. <tt>examples/validate_flatten.py</tt> "
        "checks isotropy, feature retention and over-subtraction on your own volume."
    ))

    story.append(H3("Stage 5: 3D-ΔPDF"))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  APODIZE=gaussian GAUSSIAN_SIGMA=0.4 \\\n"
        "  python3 examples/delta_pdf.py"
    ))
    story.append(PL("Outputs: <tt>examples/_delta_pdf.h5</tt> and PNG central-cut images."))
    story.append(PL(
        "The transform uses the full |Q| range by default. "
        "<tt>CROP_H=4 CROP_K=8 CROP_L=15</tt> is an optional band-limit: a smaller "
        "transform that trims the noisier outer shells, at the cost of a coarser "
        "real-space grid."
    ))

    story.append(H3("Stage 6: Consistency Check"))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  DATA_FILE=data/processed/your_volume_ringremoved_braggpunched_backfilled_flattened.h5 \\\n"
        "  python3 examples/delta_pdf_consistency.py"
    ))

    story.append(H2("6.3  Multi-Volume Workflow"))
    story.append(P(
        "Run the pipeline once per input volume by overriding <tt>DATA_FILE</tt>:"
    ))
    story.append(code_block(
        "# condition A\n"
        "NO_VIEWER=1 \\\n"
        "DATA_FILE=\"data/raw/condition_a_cc_sub_bkg.nxs\" \\\n"
        "python3 examples/run_pipeline.py\n"
        "\n"
        "# condition B\n"
        "NO_VIEWER=1 \\\n"
        "DATA_FILE=\"data/raw/condition_b_cc_sub_bkg.nxs\" \\\n"
        "python3 examples/run_pipeline.py\n"
        "\n"
        "# condition C\n"
        "NO_VIEWER=1 \\\n"
        "DATA_FILE=\"data/raw/condition_c_cc_sub_bkg.nxs\" \\\n"
        "python3 examples/run_pipeline.py"
    ))
    story.append(P(
        "To write a ΔPDF file under a name of your choice, use "
        "<tt>PROC_FILE</tt> and <tt>OUT_FILE</tt>:"
    ))
    story.append(code_block(
        "PROC_FILE=\"data/processed/condition_a_flattened.h5\" \\\n"
        "OUT_FILE=\"data/processed/condition_a_delta_pdf.h5\" \\\n"
        "APODIZE=gaussian GAUSSIAN_SIGMA=0.4 \\\n"
        "python3 examples/delta_pdf.py"
    ))

    story.append(H2("6.4  Python API"))
    story.append(P(
        "<tt>run_pipeline</tt> runs the whole pipeline, the one the console runs. "
        "Each cleanup stage has a switch (<tt>rings_enabled</tt>, "
        "<tt>punch_enabled</tt>, <tt>backfill_enabled</tt>, "
        "<tt>flatten_enabled</tt>); a stage switched off passes its input through. "
        "A run keeps the outputs that exist and still match its settings; "
        "<tt>force=True</tt> or <tt>force_from</tt> recomputes."
    ))
    story.append(code_block(
        "from nebula3d.pipeline import (\n"
        "    PipelineParams, SymmetryAverageParams, run_pipeline,\n"
        ")\n"
        "\n"
        "p = PipelineParams(\n"
        "    symmetry_average_enabled=True,          # stage 0, off by default\n"
        "    symmetry_average=SymmetryAverageParams(laue=\"6/mmm\"),\n"
        "    modulation={\"k\": \"1/3, 0, 0\", \"form\": \"planes\"},  # if the sample has one\n"
        ")\n"
        "p.flatten.ion = None             # or the sample's magnetic ion\n"
        "p.delta_pdf.q_band = (0.5, 5.0)  # optional |Q| band, in 1/Angstrom\n"
        "\n"
        "paths = run_pipeline(\"data/raw/your_volume.nxs\", p,\n"
        "                     proc_dir=\"data/processed\")\n"
        "print(paths.delta_pdf)"
    ))
    story.append(P(
        "Which Laue class to declare for stage 0: compare the candidates on the "
        "raw volume, its coverage edge trimmed as the run trims it."
    ))
    story.append(code_block(
        "from nebula3d.pipeline import PipelineParams, load_input\n"
        "from nebula3d.analysis.laue_compare import compare_laue_classes\n"
        "\n"
        "vol = load_input(\"data/raw/your_volume.nxs\", PipelineParams())\n"
        "result = compare_laue_classes(vol)\n"
        "print(result.suggestion, \"-\", result.reason)"
    ))
    story.append(P(
        "The stages can also be called one at a time:"
    ))
    story.append(code_block(
        "import nebula3d\n"
        "from nebula3d.analysis import BraggRemover, backfill_bragg, compute_delta_pdf\n"
        "\n"
        "# Load ring-removed volume\n"
        "vol = nebula3d.load(\"data/processed/sample_ringremoved.h5\")\n"
        "\n"
        "# Bragg punch\n"
        "remover = BraggRemover(\n"
        "    mode=\"both\",\n"
        "    punch_spherical_radii=(0.097, 0.072, 0.115),  # 1/Angstrom\n"
        "    integer_detect=\"significance\",  # no intensity floor at the nodes\n"
        "    min_significance=5.0,\n"
        "    integer_max_shell_fraction=0.15,  # no broader than a Bragg peak\n"
        "    integer_optimize_position=True,\n"
        "    integer_optimize_shape=True,\n"
        "    integer_h_guard_hkl=0.12,\n"
        "    search_n_mad=4.0,\n"
        "    search_floor_unit=\"scatter\",  # floors x the diffuse scatter\n"
        "    search_min_intensity=27.0,\n"
        "    search_min_prominence=27.0,\n"
        "    search_exclude_h_fractions=(1/3, 2/3),\n"
        "    search_exclude_h_half_width=0.08,\n"
        "    incident_beam_ellipsoid_radii_hkl=(0.15, 0.50, 1.00),\n"
        ")\n"
        "punched = remover.apply(vol)\n"
        "\n"
        "# Backfill\n"
        "filled = backfill_bragg(punched)  # method=\"laplace\"\n"
        "\n"
        "# 3D-DeltaPDF\n"
        "dpdf = compute_delta_pdf(\n"
        "    filled,\n"
        "    apodization=\"gaussian\",\n"
        "    gaussian_sigma=0.4,\n"
        ")\n"
        "print(f\"DeltaPDF shape: {dpdf.data.shape}\")\n"
        "print(f\"Real-space range: x +/-{dpdf.x_axis.max():.1f} A\")"
    ))

    # -----------------------------------------------------------------------
    # 7  CONFIGURATION REFERENCE
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("7.  Configuration Reference"))

    def _ptable(rows):
        return param_table(
            [[Paragraph(p_, styles["code"]),
              Paragraph(t, styles["body_left"]),
              Paragraph(d, styles["code"]),
              Paragraph(desc, styles["body_left"])]
             for p_, t, d, desc in rows]
        )

    story.append(P(
        "Sections 7.1 to 7.5 list the environment variables of the scripts in "
        "<tt>examples/</tt>, with the defaults <tt>examples/run_pipeline.py</tt> "
        "runs them with. Section 7.6 lists the settings of the Python pipeline, "
        "which the console's Configure page sets too, and Section 7.7 the "
        "environment's settings of memory and threads."
    ))

    story.append(H2("7.1  Ring Removal Parameters"))
    story.append(_ptable([
        ["RING_PRESET", "str", "cc_on", "Preset: cc_on (conservative) or cc_off (more freedom in the ring texture)"],
        ["RING_MODEL", "str", "pooled", "Ring model: pooled, patched or parametric"],
        ["Q_STEP", "float", "0.02", "Radial bin width for profile computation (Å⁻¹)"],
        ["N_SECTORS", "int", "72", "Azimuthal sectors of the pooled model"],
        ["POOL_DEG", "float", "5.0", "Half-width of the pooled model's window over the planes (degrees)"],
        ["MIN_SNR", "float", "6.0", "Signal-to-noise a ring candidate needs (pooled model)"],
        ["CONFIRM_RINGS", "0/1", "1", "Subtract only the shells the 3D ring test confirms"],
        ["PROFILE_METHOD", "str", "median", "Bin statistic of the per-plane models: median or trimmed_mean"],
        ["N_FOURIER", "int", "6", "Fourier terms for the texture fit (per-plane models)"],
        ["SLICE_AXIS", "str", "H", "Axis along which the per-plane models iterate slices: H, K, or L"],
    ]))

    story.append(H2("7.2  Bragg Punch Parameters"))
    story.append(_ptable([
        ["MODE", "str", "both", "Detection: integer, search (auto), or both"],
        ["PUNCH_PRESET", "str", "cc_on", "Preset for punch radii and thresholds: cc_on or cc_off"],
        ["SPHERICAL_R", "str", "0.097,0.072,0.115", "Base punch radii along each peak's radial, polar and azimuthal axes (Å⁻¹)"],
        ["PUNCH_FOOTPRINT", "str", "profile", "Footprint of the cc_on preset; the Python pipeline's default is own (Section 4.3.4)"],
        ["MIN_SIGNIFICANCE", "float", "5", "Standard errors a detection's integrated excess must clear"],
        ["MIN_I", "float", "0.8", "Integer-mode intensity threshold (floors test)"],
        ["MIN_PROM", "float", "0.8", "Minimum local-median prominence (floors test)"],
        ["INTEGER_FIT_POSITION", "0/1", "1", "Optimize punch centre to measured maximum"],
        ["INTEGER_FIT_SHAPE", "0/1", "1", "Fit anisotropic punch radii from data"],
        ["INTEGER_H_GUARD", "float", "0.12", "H-slab half-width for integer-node punches"],
        ["INTEGER_LOCAL_NMAD", "float", "8", "Keep a small but sharp node peak at this many local MADs"],
        ["SEARCH_EXCLUDE_H_FRACTIONS", "str", "0.3333,0.6667", "Periodic H exclusions (fractional parts mod 1)"],
        ["SEARCH_EXCLUDE_H_WIDTH", "float", "0.08", "Half-width of search-exclusion slabs"],
        ["INCIDENT_ELLIPSOID_R_HKL", "str", "0.15,0.50,1.00", "Direct-beam punch ellipsoid semi-axes (HKL)"],
    ]))

    story.append(H2("7.3  Backfill Parameters"))
    story.append(_ptable([
        ["METHOD", "str", "laplace", "Fill method: laplace, local, q_shell (comparison)"],
        ["LAPLACE_GAP", "int", "1", "Voxels outside the punch where the laplace fill takes its boundary"],
        ["LOCAL_RADIUS", "int", "2", "Shell dilation of the local fill (voxels)"],
        ["Q_SHELL_STEP", "float", "0.05", "Bin width for q-shell fill (Å⁻¹)"],
        ["Q_SHELL_MIN_COUNT", "int", "20", "Min valid voxels per bin; fall back to local if fewer"],
    ]))

    story.append(H2("7.4  Background Correction Parameters"))
    story.append(_ptable([
        ["FLATTEN", "0/1", "1", "Run the background correction in run_pipeline.py"],
        ["ION", "str", "none", "The sample's magnetic ion, for the form-factor term; none fits a constant only"],
        ["FIT_Q_MIN / FIT_Q_MAX", "float", "0.8 / 10", "Fit range of the model (Å⁻¹)"],
        ["Q2", "0/1", "0", "Also fit b·Q², for a background that rises with |Q|"],
        ["FLOOR_PCT", "float", "25", "Percentile of a shell taken as its floor"],
        ["Q_STEP", "float", "0.05", "Width of the |Q| shells (Å⁻¹)"],
        ["MIN_COUNT", "int", "20", "Measured voxels a shell needs to have a floor"],
    ]))

    story.append(H2("7.5  3D-ΔPDF Transform Parameters"))
    story.append(_ptable([
        ["APODIZE", "str", "gaussian", "Window function: hann, gaussian, or none"],
        ["GAUSSIAN_SIGMA", "float", "0.4", "Gaussian window width as fraction of Q_max"],
        ["CROP_H / CROP_K / CROP_L", "float", "none", "Optional symmetric Q-crop limits in HKL; the default keeps the full range"],
        ["SUBTRACT_BG", "str", "0", "Legacy per-axis Gaussian blur σ (H,K,L r.l.u.); off. Never with the background correction"],
        ["OUT_FILE", "str", "examples/_delta_pdf.h5", "Output path of examples/delta_pdf.py"],
    ]))

    story.append(H2("7.6  Python Pipeline Settings"))
    story.append(P(
        "Fields of <tt>nebula3d.pipeline.PipelineParams</tt> and of its per-stage "
        "parameter classes:"
    ))
    story.append(_ptable([
        ["symmetry_average_enabled", "bool", "False", "Run the symmetry average (stage 0)"],
        ["symmetry_average.laue", "str", "None", "The Laue class: a preset or generators"],
        ["symmetry_average.reaverage", "bool", "False", "Average an input that declares a symmetry already"],
        ["edge_trim", "int", "1", "Voxel layers trimmed off the raw coverage edge (0 to 3)"],
        ["symmetry", "str", "auto", "Honour the symmetry the input declares"],
        ["modulation", "dict/str", "none", "The sample's modulation: k, order, form (points or planes)"],
        ["rings_enabled, punch_enabled, backfill_enabled, flatten_enabled", "bool", "True", "Stage switches; a stage switched off passes its input through"],
        ["rings.ring_model", "str", "pooled", "pooled, patched or parametric"],
        ["punch.punch_frame", "str", "spherical", "spherical, or q for radii along a*, b*, c*"],
        ["punch.punch_footprint", "str", "own", "own, profile, tail or ellipsoid"],
        ["punch.supercell", "tuple", "(1, 1, 1)", "The punch's indexing cell, for a supercell"],
        ["backfill.method", "str", "laplace", "laplace, local or q_shell"],
        ["flatten.ion", "str", "None", "The sample's magnetic ion"],
        ["flatten.q2_term", "bool", "False", "Add the b·Q² term"],
        ["delta_pdf.apodization", "str", "gaussian", "gaussian, hann or none"],
        ["delta_pdf.q_band", "tuple", "None", "(q_min, q_max) in Å⁻¹: transform this |Q| band only"],
        ["delta_pdf.window_support", "bool", "True", "Taper the window to the measured coverage"],
        ["pdf_check_enabled", "bool", "True", "Run the back-FFT consistency check"],
    ]))

    story.append(H2("7.7  Run Settings: Memory and Threads"))
    story.append(P(
        "How a run of the command line, the server or a script uses memory and cores "
        "(<tt>nebula3d.run_policy.RunPolicy</tt>) is set in the environment; the console "
        "has no control for it. The browser build sets its own: lean memory, the thinner "
        "sample, float32, one thread."
    ))
    story.append(_ptable([
        ["NEBULA3D_THREADS", "int", "min(8, cores)", "The threads of the ring test (its slabs and its sort) and of the ring survey (its planes), and a cap on the ring stage's worker processes; 1 runs these serially. The 3D FFTs and BLAS are not covered: they use every core. The results are the same at any count. A value that is not a whole number of at least 1 stops the run"],
        ["NEBULA3D_RING_THREADS, NEBULA3D_RING_WORKERS", "int", "unset", "Old names of NEBULA3D_THREADS, read when it is unset (the smaller one when both are). Each now means NEBULA3D_THREADS for every routine it covers, so it can raise a routine above its old count and caps an explicit max_workers. NEBULA3D_RING_WORKERS at 0 or below is the serial run; a value that is no count is ignored, with a warning. NEBULA3D_RING_WORKERS no longer starts worker processes where the ring stage would not (macOS, Windows, small volumes)"],
        ["NEBULA3D_LOW_MEMORY", "0/1", "0", "The browser's path: lean memory (the same values with a smaller peak, on one thread) and the ring test's thinner sample (at most an eighth of the voxels, so a ring near the test's threshold can be judged otherwise)"],
    ]))

    # -----------------------------------------------------------------------
    # 8  VISUALIZATION
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("8.  Visualization and Interactive Exploration"))

    story.append(H2("8.1  Visualization API Overview"))
    story.append(P(
        "All visualization functions live in <tt>nebula3d.visualization</tt> and follow "
        "a primitive-first design: each function accepts an <tt>HKLVolume</tt>, "
        "draws into a caller-supplied Matplotlib Axes or Figure, and returns it. "
        "This makes the same calls work in one-shot scripts, IPython sessions, "
        "Jupyter notebooks, and the interactive viewer scripts."
    ))
    story.append(code_block(
        "from nebula3d.visualization import (\n"
        "    extract_slice, plot_slice,\n"
        "    plot_radial_profile, plot_azimuthal_map,\n"
        "    plot_overview, SliceData,\n"
        ")"
    ))

    story.append(H2("8.2  plot_slice()"))
    story.append(P(
        "Two-dimensional intensity slice through an HKLVolume. The <tt>plane</tt> "
        "argument is read as <tt>(horizontal, vertical)</tt> and selects the two "
        "displayed axes; the remaining axis is cut at <tt>value</tt>:"
    ))
    plane_rows = [
        [Paragraph("'kl' or '0kl'", styles["code"]), "K", "L", "H"],
        [Paragraph("'hl' or 'h0l'", styles["code"]), "H", "L", "K"],
        [Paragraph("'hk' or 'hk0'", styles["code"]), "H", "K", "L"],
    ]
    tbl = Table(
        [["Plane", "x-axis", "y-axis", "Fixed (cut by value)"]] + plane_rows,
        colWidths=[4.5 * cm, 3 * cm, 3 * cm, 6.5 * cm],
    )
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 1), (-1, -1), 9),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
        ("GRID", (0, 0), (-1, -1), 0.4, MID_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(tbl)
    story.append(SP(4))
    story.append(code_block(
        "# Log-scale background ring view\n"
        "plot_slice(bkg, \"kl\", value=0.0, log_scale=True)\n"
        "\n"
        "# Exact fractional plane with manual colour limits\n"
        "plot_slice(data, \"hk\", value=0.3333, interp=True, vmin=0.0, vmax=0.4)"
    ))
    story.append(P(
        "<b>Off-grid interpolation.</b>  Pass <tt>interp=True</tt> to linearly "
        "interpolate between the two bracketing planes so the exact value is "
        "honoured. The interpolation is NaN-aware: where only one bracketing plane "
        "is valid, that value is used."
    ))

    story.append(H2("8.3  plot_radial_profile() and plot_azimuthal_map()"))
    story.append(code_block(
        "# Radial profile with Al(111) ring marker\n"
        "plot_radial_profile(data, mark_q=[2.69])\n"
        "\n"
        "# Azimuthal texture of the Al(111) ring\n"
        "plot_azimuthal_map(data, q_center=2.69)"
    ))
    story.append(P(
        "<tt>plot_radial_profile</tt> bins voxels by |<b>Q</b>| and plots the mean "
        "or median intensity. <tt>plot_azimuthal_map</tt> bins by azimuthal angle "
        "φ within a thin |<b>Q</b>| shell, showing the ring texture T(φ)."
    ))

    story.append(H2("8.4  plot_overview()"))
    story.append(code_block(
        "fig = plot_overview(data, log_scale=True)"
    ))
    story.append(P(
        "A 2×2 diagnostic figure: KL (H=0), HL (K=0), HK (L=0) slices and a "
        "radial profile. The first look at any new volume."
    ))

    story.append(H2("8.5  Interactive Viewers"))
    story.append(P(
        "These Matplotlib viewers run from the command line. The browser console "
        "(Section 9) shows the same stages in linked views."
    ))

    story.append(H3("Cleanup QA Viewer"))
    story.append(P(
        "Four-panel view (raw → ring-removed → Bragg-punched → backfilled) "
        "with H/K/L plane selector and cut-position slider. Use to verify that integer-H "
        "Bragg peaks are cleanly removed and fractional-H diffuse planes are preserved:"
    ))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  PUNCH_PRESET=cc_on MODE=both MIN_I=0.8 MIN_PROM=0.8 \\\n"
        "  INTEGER_FIT_POSITION=1 INTEGER_FIT_SHAPE=1 INTEGER_H_GUARD=0.12 \\\n"
        "  SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667 SEARCH_EXCLUDE_H_WIDTH=0.08 \\\n"
        "  H_VALUE=0.3333 \\\n"
        "  python examples/explore_slice.py"
    ))

    story.append(H3("3D-ΔPDF Orthoslice Viewer (Recommended)"))
    story.append(P(
        "All three orthogonal real-space planes simultaneously "
        "(x<sub>H</sub>–y<sub>K</sub>, x<sub>H</sub>–z<sub>L</sub>, "
        "y<sub>K</sub>–z<sub>L</sub>) with independent cut sliders, a contrast "
        "multiplier, and a unit-cell gridline toggle:"
    ))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  PDF_FILE=data/processed/condition_a_delta_pdf.h5 RMAX=50 \\\n"
        "  python examples/explore_delta_pdf_ortho.py"
    ))

    story.append(H3("Multi-Volume Comparison Grid"))
    story.append(P(
        "A 3×3 grid (rows = three related volumes, columns = three orthogonal "
        "cuts) with shared cut sliders and a single global colour scale so "
        "intensities are directly comparable:"
    ))
    story.append(code_block(
        "PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\\n"
        "  PDF_FILES=data/processed/condition_a_delta_pdf.h5,data/processed/condition_b_delta_pdf.h5,data/processed/condition_c_delta_pdf.h5 \\\n"
        "  PDF_LABELS=\"condition A,condition B,condition C\" \\\n"
        "  python examples/explore_delta_pdf_multi.py"
    ))

    # -----------------------------------------------------------------------
    # 9  THE BROWSER CONSOLE
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("9.  The Browser Console"))

    story.append(H2("9.1  Overview"))
    story.append(P(
        "The console is one browser application that drives the whole pipeline "
        "and shows every stage. It runs in the browser with no install, or "
        "locally behind <tt>nebula3d-web</tt> (Section 5.3); both modes run the "
        "same reduction code and offer the same pages. The dataset is picked once, "
        "at the top of the sidebar, and every page reads it from there. "
        "<b>Use demo</b> on the Configure page loads a synthetic rock-salt-type "
        "volume (<tt>synthetic_rocksalt</tt>), on which every stage has something "
        "to act on; the screenshots in this manual show it."
    ))
    page_rows = [
        ["Configure", "Pick a dataset, check the input in the preview, set each "
                      "stage's parameters, and run the pipeline."],
        ["Execution", "The run, live: a stepper over the stages and the log."],
        ["Reciprocal cleanup", "One view per stage on one plane and cut, with a "
                               "shared colour range, zoom and crosshair."],
        ["Bragg profile", "Width diagnostics of the punch's fitted Bragg peaks: "
                          "widths against |Q|, a peak table, and the selected "
                          "peak in three slices."],
        ["3D-ΔPDF", "Three real-space orthoslices with a unit-cell overlay and an "
                    "optional structure overlay of interatomic vectors."],
        ["Q–R Band Transform", "The consistency check, with |Q| and |R| bands."],
        ["Figure production", "One slice of one volume as a figure for a paper."],
        ["NEBULA Pilot", "The AI agent, docked beside every page (Section 10)."],
    ]
    story.append(two_col_table(
        [[Paragraph(f"<b>{a}</b>", styles["body_left"]), Paragraph(b, styles["body_left"])]
         for a, b in page_rows],
        header=[Paragraph("Page", styles["th"]),
                Paragraph("What it is for", styles["th"])],
        col_widths=[4 * cm, 13 * cm],
    ))

    story.append(H2("9.2  Configure and Run"))
    story.append(P(
        "The Configure page has three cards: <i>Data</i> (the folder, the "
        "dataset, the outputs on disk and <b>Run pipeline</b>), the <i>Preview</i> "
        "of the raw volume on its three planes with the punch drawn over it, and "
        "the <i>3D-ΔPDF Workflow</i>, one block per stage. Each cleanup stage has "
        "an <i>Enable stage</i> switch; a stage switched off passes its input "
        "through. A run skips the outputs that exist unless <i>Force</i> is on, "
        "and the stage track marks an output stale as soon as a setting it "
        "depends on changes. <b>Close volume</b> unloads the dataset."
    ))
    story.append(B(
        "<b>Symmetry average.</b>  Off by default. Choose the <i>Laue class</i> "
        "from the presets or type <i>Custom generators</i>; the line under it "
        "says what the run will do (\"24 operations, pooled with equal weight. "
        "Metric (UB) kept to 0.00%\") or why it will refuse. <b>Compare Laue "
        "classes</b> runs the comparison of Section 4.1.3 and shows every "
        "candidate with its suggestion. <i>Average again</i> and <i>Proceed "
        "despite the metric change</i> are under <i>Advanced</i>. <i>Edge trim</i> "
        "sets the voxel layers trimmed off the raw coverage edge (0 to 3)."
    ))
    story.append(B(
        "<b>Ring removal.</b>  The <i>Model</i>: pooled 3D sectors by default."
    ))
    story.append(B(
        "<b>Bragg punch.</b>  The <i>Footprint</i>: own width by default, "
        "tail-following, profile-matched, or an ellipsoid in the spherical "
        "ρ/θ/φ frame or the "
        "reciprocal a*/b*/c* frame, whose radii are the punch's reach along each "
        "axis (Section 4.3.4). The preview draws the same footprint."
    ))
    story.append(B(
        "<b>Background correction.</b>  The console's name for the flatten stage "
        "(Section 4.5); its output is labelled <i>background-corrected</i>."
    ))
    story.append(B(
        "<b>3D-ΔPDF.</b>  The window, its shape and <i>Taper to the measured "
        "coverage</i>, and the ΔPDF |Q| min and max (Section 4.6.6)."
    ))

    story.append(H2("9.3  Reciprocal Cleanup"))
    story.append(P(
        "One view per stage (raw, symmetrized when the symmetry average made one, "
        "ring-removed, Bragg-punched, backfilled, background-corrected) on one "
        "H, K or L plane and cut. All views share one colour range, set from a "
        "reference stage, and one linked zoom and crosshair; hovering reads every "
        "stage's value at the same point. The cut readout is an editable box: "
        "type 0.3333 and it snaps to the nearest plane. <b>HKL grid</b> draws the "
        "lines of integer h, k, l."
    ))
    story.append(figure(
        "reciprocal-cleanup.jpg",
        "Reciprocal cleanup on the demo volume: raw, ring-removed, Bragg-punched, "
        "backfilled and background-corrected views of one H plane."))

    story.append(H2("9.4  3D-ΔPDF"))
    story.append(P(
        "Three real-space orthoslices (x<sub>H</sub>–y<sub>K</sub>, "
        "x<sub>H</sub>–z<sub>L</sub>, y<sub>K</sub>–z<sub>L</sub>), each with its "
        "own cut slider, one shared ± colour range, and a dashed unit-cell "
        "overlay. Views open at ±40 Å. On a non-orthogonal cell each section is "
        "drawn at its real angle."
    ))
    story.append(P(
        "With a structure added, the <b>structure overlay</b> marks the "
        "interatomic vectors. Each marker reads the ΔPDF at its own vector, in "
        "units of the robust σ of the map: at or above <i>Fill above</i> (2 to "
        "6σ, default 3σ) it is filled, in the colour map's positive or negative "
        "colour; below it the marker stays hollow. <i>ΔPDF type</i> says what the "
        "signs mean: <i>Atomic</i> (the default) words them as pairs more common "
        "or rarer than in the average structure, <i>Magnetic</i> as moments "
        "parallel or antiparallel at that separation."
    ))
    story.append(figure(
        "delta-pdf.jpg",
        "The 3D-ΔPDF page on the demo volume: three orthogonal real-space sections."))

    story.append(H2("9.5  Q–R Band Transform"))
    story.append(P(
        "The consistency check of Section 4.7 as a page: data, 3D-ΔPDF, back-FFT "
        "and residual as four views, with the agreement metrics (Pearson r, "
        "normalised RMS) in the header. A <b>|Q|</b> band and a real-space "
        "<b>|R|</b> band, each with its own <i>Apply</i>, isolate which ranges "
        "support a signal. The |Q| band is drawn as its true contour on the "
        "r.l.u. axes: a circle for an orthogonal cell, a tilted ellipse for any "
        "other. The page opens at the |Q| band the run's ΔPDF was made with."
    ))
    story.append(P(
        "Applying a band here recomputes this page's round trip only. A row "
        "under the header shows the |Q| band the pipeline's ΔPDF is made with; "
        "<b>Use in pipeline</b> sets Configure's ΔPDF |Q| band to the band "
        "applied on the page, and <b>Run from ΔPDF</b> then makes the one ΔPDF "
        "that the 3D-ΔPDF page, this page and NEBULA Pilot all read. <i>Undo</i> "
        "puts the earlier band back. The |R| band stays on this page: the "
        "pipeline has no step that masks the ΔPDF after the transform."
    ))
    story.append(figure(
        "qr-use-in-pipeline.jpg",
        "Q–R Band Transform on the demo volume with a |Q| band of 0.50 to "
        "5.00 Å⁻¹ applied, and the row offering Use in pipeline for it."))

    story.append(H2("9.6  Figure Production"))
    story.append(P(
        "Figure production makes one slice of one volume, any stage on disk or "
        "the 3D-ΔPDF, into a figure for a paper. The figure and its rulers are on "
        "the left, the controls in four tabs on the right:"
    ))
    story.append(B(
        "<b>Slice.</b>  The volume, the plane, the position (a slider, a typed "
        "value, or the plane before, after and through the origin; a reciprocal "
        "volume can also be cut between two planes, interpolated), <i>Swap "
        "axes</i>, and the region shown."
    ))
    story.append(B(
        "<b>Visual.</b>  The colormap, its saturation and <i>Reverse</i>; the "
        "colour range, with the viewer pages' Auto, scales and Brightness; the "
        "colour bar; the grid (the HKL grid or the unit cell's edges, or through "
        "the ticks); the frame, the ticks and the axes' names; and the lettering: "
        "font, and for each kind (axis names, tick numbers, colour bar, title, "
        "panel letter) its size in pt, bold and italic. In a name, <tt>*H*</tt> is "
        "italic, <tt>x_{H}</tt> a subscript and <tt>Å^{-1}</tt> a superscript."
    ))
    story.append(B(
        "<b>Layout.</b>  Saved settings (by name in this browser, or as a file), "
        "the canvas (a journal's template, or a size in cm or in), the panel's "
        "letter, title and margins."
    ))
    story.append(B(
        "<b>Info.</b>  What is drawn, in words."
    ))
    story.append(P(
        "Drag on the figure moves the slice, Ctrl/⌘ + scroll or a pinch zooms, "
        "<i>Box</i> and a drag zooms to a rectangle, a double-click fits, and "
        "<tt>[</tt> and <tt>]</tt> step the cut. A section's axes are drawn at the "
        "angle they really make and to one scale, so a shell of constant "
        "|<b>Q</b>| is a circle in any cell; <i>Axes at their true angle</i> off "
        "draws them at right angles, as the reciprocal viewer pages do."
    ))
    story.append(P(
        "<b>Save</b> writes SVG, PDF or PNG. In the SVG and the PDF the frame, "
        "ticks, grid and colour bar are vector and the lettering stays text; the "
        "slice is one image whose samples are placed in the slice's own grid. The "
        "PDF is set in the PDF core fonts (Helvetica, Times or Courier, whichever "
        "is nearest the font chosen) and embeds none; a character they lack is "
        "written \"?\", and the page says so. The PNG is drawn from the SVG at "
        "the dpi asked for."
    ))

    # -----------------------------------------------------------------------
    # 10  NEBULA PILOT
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("10.  NEBULA Pilot"))

    story.append(H2("10.1  What It Is"))
    story.append(P(
        "NEBULA Pilot is the console's AI agent: a panel docked beside every page "
        "that reads, judges, runs and tunes the reduction with you. Connect a "
        "local model (Ollama, LM Studio) or a cloud one (OpenAI, Gemini, "
        "Anthropic), with one API key per provider, sent to that provider only; a "
        "cloud provider shows a warning that your run data leaves your device. "
        "<tt>docs/pilot-setup.md</tt> connects a model step by step."
    ))
    story.append(info_box(
        "The model explains; the app measures",
        "Every number the Pilot quotes comes from the app's deterministic, "
        "unit-tested metrics and checks. The model reads and explains them; it "
        "does not compute them. Each stage's verdict, and the verdict on the "
        "whole run, are computed by the checks' rules, not graded by the model."
    ))
    story.append(P(
        "The panel is one chat: free questions, one-click stage reviews, and two "
        "one-click requests, <i>Assess the run</i> and <i>Tune for the best "
        "result</i>. Four switches sit by the chat box: <i>Tools</i>, "
        "<i>Follow</i> (the figure it works on stays in view), <i>Highlights</i> "
        "and <i>Vision</i>."
    ))

    story.append(H2("10.2  Tools"))
    story.append(P(
        "With <i>Tools</i> on, a reply is an agent loop of up to twelve rounds in "
        "which the model calls 30 tools (29 with the skills off), which run "
        "against the same data the viewer pages use:"
    ))
    tool_rows = [
        ["Skills", "<tt>read_skill</tt>: reads one of the written methods a stage "
                   "is judged and tuned by."],
        ["Reading", "<tt>describe_dataset</tt>, <tt>current_view</tt>, "
                    "<tt>measure_reciprocal_cut</tt>, <tt>measure_dpdf_cut</tt>, "
                    "<tt>line_profile</tt>, <tt>bragg_peaks</tt>, "
                    "<tt>consistency_details</tt>, <tt>compare_datasets</tt>, "
                    "<tt>configure_settings</tt>, <tt>run_log</tt>, <tt>run_verdict</tt>."],
        ["Before a run", "<tt>ring_survey</tt>, <tt>bragg_sense</tt> (Section 10.3)."],
        ["Assessing", "<tt>assess_stage</tt>, <tt>radial_profile</tt>, "
                      "<tt>texture_check</tt>, <tt>qmax_coverage</tt>, "
                      "<tt>symmetry_check</tt>, <tt>grain_check</tt>, "
                      "<tt>ub_check</tt>, <tt>dpdf_peaks</tt>, "
                      "<tt>compare_laue_classes</tt>."],
        ["Display", "<tt>dpdf_contrast</tt>, and <tt>mark_region</tt>, which marks "
                    "a region in the slice views for you to look at."],
        ["Acting", "<tt>update_settings</tt>, <tt>run_pipeline</tt>, "
                   "<tt>tune_pipeline</tt>, <tt>show_in_viewer</tt>, "
                   "<tt>regrid_refined_ub</tt>."],
    ]
    story.append(two_col_table(
        [[Paragraph(f"<b>{a}</b>", styles["body_left"]), Paragraph(b, styles["body_left"])]
         for a, b in tool_rows],
        header=[Paragraph("Group", styles["th"]),
                Paragraph("Tools", styles["th"])],
        col_widths=[3 * cm, 14 * cm],
    ))

    story.append(H2("10.3  Before a Run: Ring Survey and Bragg Sensing"))
    story.append(P(
        "Two tools are offered only on a dataset before its run, and auto mode's "
        "preflight runs both:"
    ))
    story.append(B(
        "<b><tt>ring_survey</tt></b> reads the raw volume's powder rings as the "
        "ring stage would find them, with nothing removed: the stage's own "
        "detection, 3D ring test, aluminium lattice fit and phase match, as a dry "
        "run. It returns the Al lattice and its lines, the phase the match names "
        "for the other rings (as a possibility, with its evidence), the rings no "
        "line explains, the shells the 3D test could not judge, and what the "
        "stage would remove and keep. The raw view draws them."
    ))
    story.append(B(
        "<b><tt>bragg_sense</tt></b> reads the raw volume's Bragg peaks, with "
        "nothing punched. On six raw sections it measures the strong peaks' "
        "shapes as the punch's fit would (tilt, elongation, lobes) and the share "
        "of each peak every footprint would leave with the run's punch settings. "
        "Its rule names the punch settings the peaks ask for, which the model "
        "sets citing the numbers. On a grid too coarse for a peak's shape it "
        "judges nothing, and says why."
    ))

    story.append(H2("10.4  Apply Cards and the Changes List"))
    story.append(P(
        "A change a reply proposes shows as a card under the answer, with "
        "<i>Apply</i>, <i>Edit</i> and <i>Dismiss</i>: a setting the answer names "
        "with a value, a run its changes call for, each tuning trial. <i>Apply</i> "
        "goes through the same checks as the Pilot's own calls. Every change, "
        "yours, the Pilot's or auto mode's, is listed in <b>Changes</b> above the "
        "chat with <i>Undo</i>, and in the report's Decisions."
    ))
    story.append(P(
        "<b>Sample facts apply on your click only.</b> A card for a sample fact "
        "(the punch's supercell, the modulation), the edge trim, the Laue class "
        "and the symmetry average's switches, the |Q| band or the magnetic ion "
        "shows the value and its evidence. Your click counts as you stating the "
        "value; nothing the Pilot writes can apply such a fact."
    ))
    story.append(figure(
        "pilot-apply-cards.jpg",
        "Apply cards beside the Reciprocal cleanup page on the demo volume, with "
        "the Bragg punch's highlights on the views."))

    story.append(H2("10.5  Highlights"))
    story.append(P(
        "Each check draws what it measured where it measured it: leftover peaks "
        "and punch holes, ring shells, unmeasured space, the background's judged "
        "|<b>Q</b>| band, the Bragg peaks' footprints, the UB check's shift "
        "arrows, the ΔPDF features (+ red, − blue). A \"Now examining\" bar above "
        "the views names the step, links to it in the chat and holds the legend. "
        "The <i>Highlights</i> switch hides them. They clear when a run "
        "recomputes their stage, and cost no tokens."
    ))

    story.append(H2("10.6  Auto Mode"))
    story.append(P(
        "<b>Run auto analysis</b> follows a fixed plan: a preflight of the raw "
        "volume, a run of what is missing or stale, each stage's checks, then a "
        "report. The app runs the checks and moves on by their verdicts. The "
        "model is asked only to fix a stage that needs attention (two tries at "
        "most) and to write the report; a fix that made its check worse is put "
        "back. Before the run, auto mode sets the punch settings the Bragg "
        "sensing recommends, and puts them back if the punch's check is worse "
        "with them than with the defaults. A sample fact pauses the run, before "
        "the stage it affects, for your click or <i>Skip</i>."
    ))
    story.append(P(
        "The Auto panel shows the <b>Now line</b> (what the run is doing), the "
        "activity log (one row a step, details on a click), the plan, the time "
        "worked and the tokens. Its limits are 30 minutes of working time (time "
        "waiting for you not counted), 12 model replies, $2 on Claude, and "
        "16,000 output tokens a reply where the server sets no cap. <i>Pause</i>, "
        "<i>Resume</i> and <i>Stop</i> are always there; <i>Stop</i> ends the run "
        "with a report the app writes from what was checked, at no model cost. "
        "<i>Undo auto changes</i> puts the run's changes back."
    ))
    story.append(figure(
        "pilot-auto-done.jpg",
        "The Auto panel after a run on the demo volume: the plan with each "
        "stage's state, and the activity log."))

    story.append(H2("10.7  Context Meter"))
    story.append(P(
        "\"Context 62%\" by the chat box says how much of the model's window the "
        "next question takes, with room for the reply: neutral below 70 %, amber "
        "to 90 %, red above. From amber it offers <i>Summarize and continue</i> "
        "(the app's own summary of the earlier turns, with no model call and no "
        "measured numbers) or <i>Start fresh</i>. The chat says when earlier "
        "turns are no longer sent. The meter is hidden during an auto run, whose "
        "panel counts its tokens."
    ))

    story.append(H2("10.8  What the Pilot Will Not Do"))
    for g in [
        "<b>Decide facts about your sample.</b>  The modulation, the punch cell "
        "and the edge trim change only when your latest message names them or "
        "you click Apply on their card. The magnetic ion, the |Q| band and the "
        "symmetry average's settings, the Laue class above all, the model cannot "
        "change at all: it may suggest a class, with "
        "<tt>compare_laue_classes</tt> as its evidence.",
        "<b>Answer without evidence.</b>  Each verdict in an answer needs the "
        "tool that measures it, run in the same reply, and every number must "
        "come from a tool result. An answer that fails goes back to the model "
        "once; what still fails is noted under the reply.",
        "<b>Change the ring removal on one cut.</b>  A ring setting changes only "
        "on the 3D ring verdict: a bump on a single cut can be the crystal's own "
        "scattering.",
        "<b>Touch your results while tuning.</b>  Each tuning trial runs in its "
        "own folder, and the model proposes settings only from a checked catalog.",
        "<b>Run two things at once.</b>  Neither a run nor a tuning run starts "
        "while another is going, and <i>Stop</i> cancels the one the model started.",
    ]:
        story.append(B(g))
    story.append(P(
        "How the agent is tested, on scenarios with known answers and on "
        "synthetic volumes with a planted truth, and its results per model, are "
        "in <tt>docs/evals.md</tt>."
    ))

    # -----------------------------------------------------------------------
    # 9  EXAMPLES
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("11.  Worked Examples"))

    story.append(H2("11.1  Quick Inspection of a New Dataset"))
    story.append(P(
        "Load a raw volume and display the 2×2 diagnostic overview:"
    ))
    story.append(code_block(
        "import nebula3d\n"
        "from nebula3d.visualization import plot_overview\n"
        "\n"
        "vol = nebula3d.load(\"path/to/sample.nxs\")   # or .h5\n"
        "fig = plot_overview(vol, log_scale=True)\n"
        "fig.savefig(\"overview.png\", dpi=120)"
    ))

    story.append(H2("11.2  Locating and Profiling a Powder Ring"))
    story.append(code_block(
        "from nebula3d.visualization import plot_radial_profile, plot_azimuthal_map\n"
        "import matplotlib.pyplot as plt\n"
        "\n"
        "# Step 1: identify ring positions from radial profile\n"
        "fig, ax = plt.subplots()\n"
        "plot_radial_profile(vol, ax=ax, mark_q=[2.69, 4.39, 5.07])\n"
        "plt.title(\"Radial profile: Al ring positions\")\n"
        "\n"
        "# Step 2: check azimuthal texture T(phi) at Al(111)\n"
        "plot_azimuthal_map(vol, q_center=2.69, q_width=0.05)\n"
        "plt.title(\"Al(111) ring texture\")"
    ))

    story.append(H2("11.3  Checking Bragg Punch Quality"))
    story.append(P(
        "Compare an integer-H plane (Bragg present) to a fractional-H diffuse plane:"
    ))
    story.append(code_block(
        "import nebula3d\n"
        "from nebula3d.visualization import plot_slice\n"
        "import matplotlib.pyplot as plt\n"
        "\n"
        "punched = nebula3d.load(\"data/processed/..._braggpunched.h5\")\n"
        "\n"
        "fig, axes = plt.subplots(1, 2, figsize=(12, 5))\n"
        "\n"
        "# Integer-H: check all Bragg holes are punched\n"
        "plot_slice(punched, \"kl\", value=0.0, ax=axes[0],\n"
        "           log_scale=True, title=\"H=0 (integer): Bragg punched\")\n"
        "\n"
        "# Fractional-H: check diffuse is preserved\n"
        "plot_slice(punched, \"kl\", value=0.3333, interp=True, ax=axes[1],\n"
        "           log_scale=True, title=\"H=1/3 (fractional): diffuse intact\")\n"
        "\n"
        "fig.tight_layout()\n"
        "fig.savefig(\"bragg_check.png\", dpi=110)"
    ))

    story.append(H2("11.4  Computing and Displaying the 3D-ΔPDF"))
    story.append(code_block(
        "import nebula3d\n"
        "from nebula3d.analysis import compute_delta_pdf\n"
        "from nebula3d.io import save_delta_pdf\n"
        "import matplotlib.pyplot as plt\n"
        "\n"
        "vol = nebula3d.load(\"data/processed/..._backfilled_flattened.h5\")\n"
        "\n"
        "dpdf = compute_delta_pdf(vol, apodization=\"gaussian\", gaussian_sigma=0.4)\n"
        "save_delta_pdf(\"output_delta_pdf.h5\", dpdf.data,\n"
        "               dpdf.x_axis, dpdf.y_axis, dpdf.z_axis,\n"
        "               ub_matrix=vol.ub_matrix)\n"
        "\n"
        "# Plot the central x-y section (z = 0); for an orthogonal cell\n"
        "hk0 = dpdf.slice_hk0()\n"
        "vmax = abs(hk0).max()\n"
        "\n"
        "fig, ax = plt.subplots(figsize=(7, 6))\n"
        "im = ax.imshow(hk0.T, origin=\"lower\",\n"
        "               extent=[dpdf.x_axis[0], dpdf.x_axis[-1],\n"
        "                       dpdf.y_axis[0], dpdf.y_axis[-1]],\n"
        "               cmap=\"RdBu_r\", vmin=-vmax, vmax=vmax)\n"
        "ax.set_xlabel(r\"$x_H$ (Å)\")\n"
        "ax.set_ylabel(r\"$y_K$ (Å)\")\n"
        "fig.colorbar(im, ax=ax, label=\"Δρ (arb.)\")\n"
        "fig.savefig(\"delta_pdf_hk0.png\", dpi=150)"
    ))

    story.append(H2("11.5  Symmetrizing a Volume and Running the Pipeline"))
    story.append(P(
        "For an unsymmetrized volume: compare the Laue classes, declare the one "
        "you decide on, and run the whole pipeline with the symmetry average on."
    ))
    story.append(code_block(
        "from nebula3d.pipeline import (\n"
        "    PipelineParams, SymmetryAverageParams, load_input, run_pipeline,\n"
        ")\n"
        "from nebula3d.analysis.laue_compare import compare_laue_classes\n"
        "\n"
        "raw = \"data/raw/your_volume.nxs\"\n"
        "\n"
        "# 1. The evidence: every class the cell allows, compared by R_int\n"
        "result = compare_laue_classes(load_input(raw, PipelineParams()))\n"
        "print(result.suggestion, \"-\", result.reason)\n"
        "\n"
        "# 2. Declare the class (yours to decide) and run\n"
        "p = PipelineParams(\n"
        "    symmetry_average_enabled=True,\n"
        "    symmetry_average=SymmetryAverageParams(laue=\"mmm\"),\n"
        ")\n"
        "paths = run_pipeline(raw, p, proc_dir=\"data/processed\")\n"
        "print(paths.symmetrized, paths.delta_pdf)"
    ))

    # -----------------------------------------------------------------------
    # 10  TESTING
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("12.  Testing"))

    story.append(H2("12.1  Running the Test Suite"))
    story.append(code_block(
        "# Full suite\n"
        "PYTHONPATH=src python3 -m pytest\n"
        "\n"
        "# Lint (ruff)\n"
        "python3 -m ruff check src/ tests/\n"
        "\n"
        "# Type check (mypy)\n"
        "python3 -m mypy src/nebula3d --ignore-missing-imports --python-version 3.12"
    ))
    story.append(P(
        "<tt>make check</tt> runs the three together; <tt>make check-web</tt> "
        "runs the console's lint, unit tests and builds."
    ))

    story.append(H2("12.2  Key Regression Tests"))
    test_rows = [
        [Paragraph("<tt>test_delta_pdf_centring_positive_peak</tt>", styles["code"]),
         Paragraph("Guards the FFT centring fix: verifies a positive cosine input "
                    "produces a positive real-space peak (not a sign-flipped lobe).",
                    styles["body_left"])],
        [Paragraph("<tt>tests/test_symmetry_average.py</tt>", styles["code"]),
         Paragraph("The symmetry average, bit for bit (values and mask) against "
                    "the NeXus Viewer's own code on the same inputs; invariance "
                    "under every operation; the refusals.", styles["body_left"])],
        [Paragraph("<tt>tests/test_demo.py</tt>", styles["code"]),
         Paragraph("The demo volume through the whole pipeline: the signs of the "
                    "3D-ΔPDF at the neighbour vectors.", styles["body_left"])],
        [Paragraph("Ring subtraction (synthetic)", styles["body_left"]),
         Paragraph("Verifies that a known Gaussian ring on a flat background is "
                    "cleanly subtracted without affecting the flat region.", styles["body_left"])],
        [Paragraph("Bragg punch / search modes", styles["body_left"]),
         Paragraph("Checks that integer-node and search-mode masks are consistent "
                    "with expected punch radii and guard conditions.", styles["body_left"])],
    ]
    story.append(two_col_table(
        test_rows,
        header=[Paragraph("Test", styles["th"]),
                Paragraph("What it verifies", styles["th"])],
        col_widths=[5.5 * cm, 11.5 * cm],
    ))

    # -----------------------------------------------------------------------
    # 11  TROUBLESHOOTING
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("13.  Known Limitations and Troubleshooting"))

    story.append(H2("13.1  Near-Origin Spike"))
    story.append(P(
        "<b>Symptom.</b>  A very strong feature at r &lt; ~3 Å in all "
        "ΔPDF maps that dominates the colour scale."
    ))
    story.append(P(
        "<b>Cause.</b>  Residual high-|Q| Bragg leakage, discontinuities at "
        "punch-hole boundaries, and the direct-beam punch."
    ))
    story.append(P(
        "<b>Mitigation.</b>  Set colour scales from the p99 of |Δρ| at "
        "r &gt; 3 Å (this is the default in all viewer scripts)."
    ))

    story.append(H2("13.2  Axis Cross in ΔPDF"))
    story.append(P(
        "<b>Symptom.</b>  A bright cross along y<sub>K</sub>=0 and z<sub>L</sub>=0 "
        "axes in the real-space map."
    ))
    story.append(P(
        "<b>Cause.</b>  Residual separable diffuse envelope (see Section 4.6.3)."
    ))
    story.append(P(
        "<b>Fix.</b>  Keep the background correction on (stage 4, the default). "
        "If floors still rise with |Q|, add its Q² term (<tt>Q2=1</tt>, "
        "<tt>flatten.q2_term</tt>) and set the sample's magnetic ion if it has one."
    ))

    story.append(H2("13.3  Rings Left, or Not Removed"))
    story.append(P(
        "<b>Symptom.</b>  A ring pattern still visible after ring removal."
    ))
    story.append(P(
        "<b>Causes and mitigations.</b>"
    ))
    story.append(B("The stage subtracts only the shells its 3D test confirms. A "
                   "weak ring under the detection's 6σ floor goes undetected."))
    story.append(B("Grid too coarse: the log line ends on a ⚠ notice naming the "
                   "candidates it could not confirm. The test needs one voxel or "
                   "more across 0.16 Å⁻¹; use a finer grid."))
    story.append(B("Known limit: a weak ring beside a strong one can be "
                   "subtracted at more than its amplitude."))

    story.append(H2("13.4  Search Mode Punching Diffuse Structure"))
    story.append(P(
        "<b>Symptom.</b>  Satellites or structured diffuse off the lattice are "
        "partially masked."
    ))
    story.append(P(
        "<b>Fix.</b>  Declare the sample's modulation "
        "(<tt>PipelineParams.modulation</tt>, or the Configure page): the search "
        "then leaves those positions alone. With the scripts, add the fractional "
        "H values to the periodic exclusion list: "
        "<tt>SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667</tt>."
    ))

    story.append(H2("13.5  Grid Too Coarse for the Punch"))
    story.append(P(
        "<b>Symptom.</b>  The punch's done line ends on a ⚠ notice: \"grid too "
        "coarse for the Bragg punch's node test\"."
    ))
    story.append(P(
        "<b>Meaning.</b>  The node test reads each node's background in a shell "
        "that needs 8 measured voxels: a voxel of about 0.143 Å⁻¹ or less at the "
        "default radii. Nodes it cannot judge are left to the search pass, and "
        "Bragg peaks the search cannot see may remain. Use a finer grid."
    ))

    story.append(H2("13.6  The 3D-ΔPDF Stage Refuses the Volume"))
    story.append(B(
        "<b>Origin.</b>  The transform needs Q=0 on each axis's centre voxel. "
        "Re-bin the volume with a bin centred at 0 on each axis (an odd number "
        "of bins), or crop an axis that runs further on one side symmetric about "
        "0 (<tt>crop_hkl</tt>)."
    ))
    story.append(B(
        "<b>Coverage.</b>  Where a gap in the coverage runs through Q=0 and out "
        "to the box edge, the window, shrunk to the measured coverage, has no "
        "room left and the transform stops with a <tt>WindowSupportError</tt>. "
        "The symmetry average (stage 0) fills most such gaps."
    ))

    story.append(H2("13.7  Rank-1 SVD Failure in the Legacy Ring Model"))
    story.append(P(
        "<b>Symptom.</b>  <tt>rank1_variance</tt> &lt; 0.90 after fitting the "
        "legacy factored model (<tt>PatchedRingModel</tt>)."
    ))
    story.append(P(
        "<b>Meaning.</b>  Different rings have significantly different azimuthal "
        "textures; the shared T(φ) model is insufficient. Use the default pooled "
        "model, which assumes no shared texture."
    ))

    story.append(H2("13.8  Data Size"))
    story.append(P(
        "The in-browser console stores volumes in float32 and holds up to about "
        "80 M voxels in a desktop browser and about 5 M on a phone or tablet; "
        "when a volume or a run is too large it says so and gives the commands "
        "for the native mode, which has no size limit. The demo volume (161³, "
        "4.2 M voxels) runs the full chain in about 5 s in the browser on an "
        "Apple-silicon Mac."
    ))

    story.append(H2("13.9  Known Gaps"))
    story.append(B(
        "The reciprocal-space viewer pages draw a*, b*, c* at 90° on "
        "non-orthogonal cells; Figure production and the real-space views draw "
        "sections at their true angle."
    ))
    story.append(B(
        "The Laue comparison's rule constants are provisional (Section 4.1.3), "
        "and twinning can make a lower symmetry look higher."
    ))

    # -----------------------------------------------------------------------
    # 12  GLOSSARY
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("14.  Glossary"))

    glossary = [
        ("Apodization", "A window function applied to I(Q) before FFT to suppress "
         "termination ripples from the finite Q range. Common choices: Hann, Gaussian."),
        ("Backfill", "Replacement of masked (punched) voxels with estimated background "
         "intensities derived from surrounding valid voxels."),
        ("Background correction", "The flatten stage: the isotropic radial "
         "background subtracted."),
        ("Bragg peaks", "Sharp peaks at integer (and satellite) reciprocal-lattice nodes; "
         "encode the average periodic structure."),
        ("Centrosymmetric", "Having inversion symmetry I(Q)=I(−Q); ensures the "
         "Fourier transform is real-valued."),
        ("Diffuse scattering", "Broad, continuous intensity encoding structural disorder, "
         "short-range order, and dynamic correlations."),
        ("Fractional HKL", "Reciprocal-lattice coordinates (h,k,l) in units of "
         "a*, b*, c*; integers are Bragg positions."),
        ("Hann window", "A cosine-squared taper w(x)=cos²(πx/2x_max); "
         "smoothly suppresses the signal to zero at the Q boundary."),
        ("HKL grid", "The lines of integer h, k, l drawn on a reciprocal-space view."),
        ("HKLVolume", "The central data structure: a 3D array plus axes, mask, σ, "
         "UB matrix, and instrument label."),
        ("Laue class", "Crystal point-group symmetry class (e.g. mmm, m−3m, 4/mmm) "
         "determining equivalent Q positions."),
        ("Modulation", "A sample's declared satellites, which the punch's "
         "search leaves alone."),
        ("NEBULA Pilot", "The console's AI agent."),
        ("MAD", "Median Absolute Deviation; a robust measure of spread: "
         "MAD = median(|x − median(x)|)."),
        ("Powder ring", "Azimuthally smooth band of intensity at fixed |Q| from "
         "polycrystalline material in the beam."),
        ("Punch", "Mask and remove a Bragg peak by setting a region of voxels invalid."),
        ("Q", "Cartesian momentum transfer vector in Å⁻¹; "
         "Q = UB·[h,k,l]ᵀ; |Q| = 2π/d (physics convention)."),
        ("R_int", "Agreement factor of symmetry-equivalent voxels, "
         "Σ|I − ⟨I⟩| / Σ|I|."),
        ("SNIP", "Sensitive Nonlinear Iterative Peak clipping; a morphological method "
         "for baseline estimation in 1D profiles."),
        ("Symmetry average", "Stage 0: each voxel takes the mean of its "
         "measured symmetry equivalents."),
        ("UB matrix", "Orientation (U) × metric (B) matrix; Q = UB·[h,k,l]ᵀ."),
        ("3D-ΔPDF", "Three-dimensional difference pair distribution function; "
         "the Fourier transform of diffuse scattering, mapping to real-space pair correlations."),
    ]
    for term, definition in glossary:
        story.append(KeepTogether([
            P(f"<b>{term}.</b>  {definition}"),
        ]))

    # -----------------------------------------------------------------------
    # 13  REFERENCES
    # -----------------------------------------------------------------------
    story.append(PageBreak())
    story.append(H1("15.  References"))
    story.append(SP(4))

    refs = [
        ("[1]",
         "T. Weber and A. Simonov, "
         "&ldquo;The three-dimensional pair distribution function analysis of "
         "disordered single crystals: basic concepts,&rdquo; "
         "<i>Z. Kristallogr.</i> <b>227</b>, 238–247 (2012). "
         "DOI: 10.1524/zkri.2012.1504. "
         "<b>Establishes the 3D-ΔPDF formalism.</b>"),
        ("[2]",
         "A. Simonov, T. Weber, and W. Steurer, "
         "&ldquo;Experimental uncertainties of three-dimensional pair distribution "
         "function investigations exemplified on the diffuse scattering from a "
         "tris-<i>tert</i>-butyl-1,3,5-benzene tricarboxamide single crystal,&rdquo; "
         "<i>J. Appl. Cryst.</i> <b>47</b>, 2011–2018 (2014). "
         "DOI: 10.1107/S1600576714023668. "
         "<b>Uncertainties of the 3D-ΔPDF reduction.</b>"),
        ("[3]",
         "A. Chambolle and T. Pock, "
         "&ldquo;A First-Order Primal-Dual Algorithm for Convex Problems with "
         "Applications to Imaging,&rdquo; "
         "<i>J. Math. Imaging Vision</i> <b>40</b>, 120–145 (2011). "
         "DOI: 10.1007/s10851-010-0251-1. "
         "<b>Primal-dual TV inpainting (formerly an option; removed).</b>"),
        ("[4]",
         "M. Bertalmio, G. Sapiro, V. Caselles, and C. Ballester, "
         "&ldquo;Image inpainting,&rdquo; "
         "<i>Proc. ACM SIGGRAPH</i>, 417–424 (2000). "
         "DOI: 10.1145/344779.344972. "
         "<b>Origin of PDE-based diffusion inpainting.</b>"),
        ("[5]",
         "M. Bertero and P. Boccacci, "
         "<i>Introduction to Inverse Problems in Imaging</i>, "
         "IOP Publishing, Bristol, UK (1998). ISBN: 978-0750304351. "
         "<b>General theory of regularised inverse problems.</b>"),
        ("[6]",
         "Mantid Project, "
         "&ldquo;Mantid — Manipulation and Analysis Toolkit for Instrument Data,&rdquo; "
         "<i>Mantid</i> (2013–present). "
         "www.mantidproject.org. "
         "<b>Data reduction and MDHistoWorkspace I/O.</b>"),
        ("[7]",
         "C. G. Ryan, E. Clayton, W. L. Griffin, S. H. Sie, and D. R. Cousens, "
         "&ldquo;SNIP, a statistics-sensitive background treatment for the "
         "quantitative analysis of PIXE spectra in geoscience applications,&rdquo; "
         "<i>Nucl. Instrum. Methods Phys. Res. B</i> <b>34</b>, 396–402 (1988). "
         "DOI: 10.1016/0168-583X(88)90063-8. "
         "<b>SNIP baseline algorithm used in radial profile processing.</b>"),
        ("[8]",
         "M. Kobas, T. Weber, and W. Steurer, "
         "&ldquo;Structural disorder in the decagonal Al–Co–Ni. I. Patterson "
         "analysis of diffuse x-ray scattering data,&rdquo; "
         "<i>Phys. Rev. B</i> <b>71</b>, 224205 (2005). "
         "DOI: 10.1103/PhysRevB.71.224205. "
         "<b>Origin of the punch-and-fill reduction.</b>"),
        ("[9]",
         "A. Simonov, T. Weber, and W. Steurer, "
         "&ldquo;<i>Yell</i>: a computer program for diffuse scattering analysis via "
         "three-dimensional delta pair distribution function refinement,&rdquo; "
         "<i>J. Appl. Cryst.</i> <b>47</b>, 1146–1152 (2014). "
         "DOI: 10.1107/S1600576714008668. "
         "<b>3D-ΔPDF model refinement.</b>"),
    ]

    for ref_id, ref_text in refs:
        data = [[Paragraph(ref_id, styles["body_left"]),
                 Paragraph(ref_text, styles["body"])]]
        ref_tbl = Table(data, colWidths=[1.2 * cm, PAGE_W - 5.5 * cm - 1.2 * cm])
        ref_tbl.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        story.append(ref_tbl)
        story.append(SP(2))

    # -----------------------------------------------------------------------
    # BUILD
    # -----------------------------------------------------------------------
    import copy

    # ---- Stash a deep copy of the fresh story BEFORE pass 1 mutates it ----
    story_pass2 = copy.deepcopy(story)   # fresh objects for pass 2

    # ---- Pass 1: collect heading page numbers ----
    col_doc = _CollectorDoc(**_DOC_KW)
    col_doc.build(story, onFirstPage=_header_footer, onLaterPages=_header_footer)

    # ---- Find how many pages the TOC itself adds ----
    # Pass 1 gave the TOC no height.  Try each offset: build with the TOC
    # table numbered for it, and keep the one the headings really land on.
    first_page = col_doc.toc_entries[0][2]
    for n_toc_pages in range(0, 8):
        toc_table = _build_static_toc(col_doc.toc_entries, page_offset=n_toc_pages)
        trial = copy.deepcopy(story_pass2)
        trial[_toc_story_idx] = toc_table
        trial_doc = _CollectorDoc(**_DOC_KW)
        trial_doc.build(trial, onFirstPage=_header_footer, onLaterPages=_header_footer)
        if trial_doc.toc_entries[0][2] == first_page + n_toc_pages:
            break

    # ---- Build static TOC table with adjusted page numbers ----
    toc_table = _build_static_toc(col_doc.toc_entries, page_offset=n_toc_pages)
    story_pass2[_toc_story_idx] = toc_table

    # ---- Pass 2: final build using fresh story copy ----
    real_doc = SimpleDocTemplate(output_path, **_DOC_KW)
    real_doc.build(story_pass2, onFirstPage=_header_footer, onLaterPages=_header_footer)
    print(f"Manual written to: {output_path}")


if __name__ == "__main__":
    import os
    out = os.path.join(os.path.dirname(__file__), "nebula3d_manual.pdf")
    build_manual(out)
