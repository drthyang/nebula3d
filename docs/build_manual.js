// build_manual.js — generates the nebula3d manual as a styled .docx
// Optimized for import into Google Docs (File ▸ Import / drag-drop), then
// Download ▸ PDF for distribution.
//
//   node docs/build_manual.js
//
// Design system lives at the top; content sections (sec1..sec15) below.

const GLOBAL_NODE_MODULES = "/Users/thyang/.nvm/versions/node/v24.16.0/lib/node_modules";
let docx;
try {
  docx = require("docx");
} catch {
  docx = require(`${GLOBAL_NODE_MODULES}/docx`);
}
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
  Header, Footer, AlignmentType, HeadingLevel, BorderStyle, WidthType,
  ShadingType, VerticalAlign, PageNumber, PageBreak, TableOfContents,
  LevelFormat, TabStopType, ImageRun,
} = docx;
const fs = require("fs");
const path = require("path");

// ═══════════════════════════════════════════════════════════════════════════
//  DESIGN TOKENS
// ═══════════════════════════════════════════════════════════════════════════

// Page (A4, narrow side margins for a manual feel)
const PAGE_W = 11906, PAGE_H = 16838;
const MX = 1418, MT = 1500, MB = 1320;
const CONTENT_W = PAGE_W - 2 * MX;          // 9070 DXA ≈ 16.0 cm

// Palette
const INK   = "1C1F26";   // body text
const NAVY  = "112A4E";   // primary
const BLUE  = "1E4E8C";   // secondary
const STEEL = "5A739B";   // tertiary / muted headings
const GOLD  = "BC8A1E";   // accent
const TEAL  = "0E7C6B";
const GREEN = "1C7A4E";
const AMBER = "B07415";
const PLUM  = "6A4A93";
const MUTED = "5C6470";

const WHITE = "FFFFFF";
const RULE  = "DCE2EC";   // hairline borders
const ZEBRA = "F4F7FB";   // alt row
const CODE_BG = "F4F6FA";
const BAND  = "EAF1FB";   // soft blue band (equations)
const NOTE_BG = "EAF2FB", TIP_BG = "E9F6EF", WARN_BG = "FBF2E2", KEY_BG = "F2EDFA";

// Type
const SANS = "Arial", MONO = "Courier New", SERIF = "Georgia";

// ═══════════════════════════════════════════════════════════════════════════
//  LOW-LEVEL HELPERS
// ═══════════════════════════════════════════════════════════════════════════

function run(text, o = {}) {
  return new TextRun({
    text, font: o.font || SANS, size: o.size || 21,
    bold: o.bold, italic: o.italic, color: o.color || INK,
    allCaps: o.caps, smallCaps: o.smallCaps,
    superScript: o.sup, subScript: o.sub, characterSpacing: o.tracking,
    underline: o.underline,
  });
}

function toRuns(content, base = {}) {
  if (typeof content === "string") return [run(content, base)];
  if (Array.isArray(content))
    return content.map(c => (c instanceof TextRun ? c : run(c.text, { ...base, ...c })));
  return [content];
}

/** Body / generic paragraph */
function p(content, o = {}) {
  return new Paragraph({
    children: toRuns(content, { size: o.size, color: o.color, italic: o.italic, bold: o.bold }),
    alignment: o.align,
    indent: o.indent,
    spacing: { before: o.before ?? 0, after: o.after ?? 150, line: o.line ?? 278, lineRule: "auto" },
    pageBreakBefore: o.pageBreak,
    keepNext: o.keepNext,
    border: o.border,
  });
}

/** Section-opening lead sentence (larger, muted) */
function lead(text) {
  return p(text, { size: 24, color: STEEL, italic: true, after: 200, line: 300 });
}

/** Small italic caption */
function caption(text) {
  return p(text, { size: 17, color: MUTED, italic: true, after: 140 });
}

/** Near-empty vertical spacer */
function gap(after = 90) {
  return new Paragraph({ spacing: { before: 0, after }, children: [new TextRun({ text: "", size: 2 })] });
}

function pageBreak() {
  return new Paragraph({ children: [new PageBreak()] });
}

// Borders
const NB = { style: BorderStyle.NONE, size: 0, color: WHITE };
function bAll(color, size = 2) { const b = { style: BorderStyle.SINGLE, size, color }; return { top: b, bottom: b, left: b, right: b }; }

// ═══════════════════════════════════════════════════════════════════════════
//  HEADINGS  (real Heading styles → TOC works after refresh in Google Docs)
// ═══════════════════════════════════════════════════════════════════════════

function h1(num, title) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_1,
    pageBreakBefore: true,
    children: [
      run(String(num), { size: 38, bold: true, color: GOLD }),
      run("  ", { size: 38 }),
      run(title, { size: 38, bold: true, color: NAVY }),
    ],
  });
}
function h2(num, title) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_2,
    children: [
      run(num + " ", { size: 28, bold: true, color: STEEL }),
      run(title, { size: 28, bold: true, color: BLUE }),
    ],
  });
}
function h3(title) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_3,
    children: [run(title, { size: 23, bold: true, italic: true, color: STEEL })],
  });
}

// ═══════════════════════════════════════════════════════════════════════════
//  LISTS
// ═══════════════════════════════════════════════════════════════════════════

function li(content, o = {}) {
  return new Paragraph({
    numbering: { reference: o.ref || "bul", level: o.level || 0 },
    spacing: { before: 24, after: 70, line: 268, lineRule: "auto" },
    children: toRuns(content),
  });
}

// ═══════════════════════════════════════════════════════════════════════════
//  CODE CARD  (single-cell table, accent left bar, continuous background)
// ═══════════════════════════════════════════════════════════════════════════

function code(text, label) {
  const inner = text.split("\n").map(line =>
    new Paragraph({
      spacing: { before: 0, after: 0, line: 248, lineRule: "auto" },
      children: [run(line.length ? line : " ", { font: MONO, size: 18, color: "16213A" })],
    }));
  const cell = new TableCell({
    width: { size: CONTENT_W, type: WidthType.DXA },
    shading: { fill: CODE_BG, type: ShadingType.CLEAR },
    margins: { top: 150, bottom: 150, left: 220, right: 170 },
    borders: {
      left:   { style: BorderStyle.SINGLE, size: 26, color: BLUE },
      top:    { style: BorderStyle.SINGLE, size: 3, color: RULE },
      bottom: { style: BorderStyle.SINGLE, size: 3, color: RULE },
      right:  { style: BorderStyle.SINGLE, size: 3, color: RULE },
    },
    children: inner,
  });
  const out = [];
  if (label)
    out.push(p([{ text: label, caps: true, bold: true, size: 15, color: STEEL, tracking: 36 }],
               { before: 40, after: 46 }));
  out.push(new Table({
    width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: [CONTENT_W],
    rows: [new TableRow({ children: [cell] })],
  }));
  out.push(gap(110));
  return out;
}

// ═══════════════════════════════════════════════════════════════════════════
//  CALLOUT  (single cell, thick colored left bar, tinted background)
// ═══════════════════════════════════════════════════════════════════════════

function callout(kind, title, body) {
  const M = {
    note: { bg: NOTE_BG, bar: BLUE,  label: "NOTE" },
    tip:  { bg: TIP_BG,  bar: GREEN, label: "TIP" },
    warn: { bg: WARN_BG, bar: AMBER, label: "IMPORTANT" },
    key:  { bg: KEY_BG,  bar: PLUM,  label: "KEY IDEA" },
  };
  const c = M[kind] || M.note;
  const kids = [];
  const head = [run(c.label, { caps: true, bold: true, size: 17, color: c.bar, tracking: 34 })];
  if (title) head.push(run(" — " + title, { bold: true, size: 20, color: NAVY }));
  kids.push(new Paragraph({ spacing: { before: 0, after: body ? 70 : 0 }, children: head }));
  if (body) {
    const paras = Array.isArray(body) && typeof body[0] !== "object"
      ? [body] : (Array.isArray(body) ? body : [body]);
    // normalize: allow string | runs[] | array-of-(string|runs[])
    const items = Array.isArray(body) && (typeof body[0] === "string" || body[0] instanceof TextRun || (body[0] && body[0].text))
      ? [body] : (Array.isArray(body) ? body : [body]);
    items.forEach((t, i) =>
      kids.push(new Paragraph({
        spacing: { before: 0, after: i === items.length - 1 ? 0 : 60, line: 272, lineRule: "auto" },
        children: toRuns(t, { size: 20 }),
      })));
  }
  const cell = new TableCell({
    width: { size: CONTENT_W, type: WidthType.DXA },
    shading: { fill: c.bg, type: ShadingType.CLEAR },
    margins: { top: 160, bottom: 160, left: 230, right: 210 },
    borders: {
      left:   { style: BorderStyle.SINGLE, size: 30, color: c.bar },
      top:    { style: BorderStyle.SINGLE, size: 2, color: c.bg },
      bottom: { style: BorderStyle.SINGLE, size: 2, color: c.bg },
      right:  { style: BorderStyle.SINGLE, size: 2, color: c.bg },
    },
    children: kids,
  });
  return [new Table({
    width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: [CONTENT_W],
    rows: [new TableRow({ children: [cell] })],
  }), gap(120)];
}

// ═══════════════════════════════════════════════════════════════════════════
//  DISPLAY EQUATION  (centered, soft blue band)
// ═══════════════════════════════════════════════════════════════════════════

function math(lines) {
  const arr = Array.isArray(lines) ? lines : [lines];
  const kids = arr.map((l, i) =>
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { before: i ? 50 : 0, after: 0, line: 268, lineRule: "auto" },
      children: [run(l, { font: SERIF, italic: true, size: 25, color: NAVY })],
    }));
  const cell = new TableCell({
    width: { size: CONTENT_W, type: WidthType.DXA },
    shading: { fill: BAND, type: ShadingType.CLEAR },
    margins: { top: 170, bottom: 170, left: 220, right: 220 },
    borders: bAll(BAND, 2),
    children: kids,
  });
  return [new Table({
    width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: [CONTENT_W],
    rows: [new TableRow({ children: [cell] })],
  }), gap(110)];
}

// ═══════════════════════════════════════════════════════════════════════════
//  DATA TABLE  (navy header, zebra rows, optional mono columns)
// ═══════════════════════════════════════════════════════════════════════════

function dataTable({ head, rows, widths, mono = [], align = [], after = 150 }) {
  const total = widths.reduce((a, b) => a + b, 0);
  const headRow = new TableRow({
    tableHeader: true,
    children: head.map((t, i) => new TableCell({
      width: { size: widths[i], type: WidthType.DXA },
      shading: { fill: NAVY, type: ShadingType.CLEAR },
      margins: { top: 95, bottom: 95, left: 140, right: 140 },
      verticalAlign: VerticalAlign.CENTER,
      borders: bAll(NAVY, 2),
      children: [new Paragraph({ alignment: align[i], spacing: { after: 0 },
        children: [run(t, { bold: true, color: WHITE, size: 19 })] })],
    })),
  });
  const bodyRows = rows.map((r, ri) => new TableRow({
    children: r.map((c, ci) => {
      const fill = ri % 2 === 0 ? WHITE : ZEBRA;
      const isMono = mono.includes(ci);
      let kids;
      if (c instanceof Paragraph) kids = [c];
      else if (Array.isArray(c))
        kids = [new Paragraph({ spacing: { after: 0, line: 256, lineRule: "auto" }, alignment: align[ci],
          children: c.map(x => (x instanceof TextRun ? x : run(x.text, x))) })];
      else
        kids = [new Paragraph({ spacing: { after: 0, line: 256, lineRule: "auto" }, alignment: align[ci],
          children: [run(String(c), { size: 18, font: isMono ? MONO : SANS, color: isMono ? "16213A" : INK })] })];
      return new TableCell({
        width: { size: widths[ci], type: WidthType.DXA },
        shading: { fill, type: ShadingType.CLEAR },
        margins: { top: 82, bottom: 82, left: 140, right: 140 },
        verticalAlign: VerticalAlign.TOP, borders: bAll(RULE, 2), children: kids,
      });
    }),
  }));
  return [new Table({ width: { size: total, type: WidthType.DXA }, columnWidths: widths,
    rows: [headRow, ...bodyRows] }), gap(after)];
}

// ═══════════════════════════════════════════════════════════════════════════
//  STAGE CARD  (numbered process flow)
// ═══════════════════════════════════════════════════════════════════════════

function stageCard(num, title, desc, accent) {
  const numCell = new TableCell({
    width: { size: 920, type: WidthType.DXA },
    shading: { fill: accent, type: ShadingType.CLEAR },
    verticalAlign: VerticalAlign.CENTER,
    margins: { top: 130, bottom: 130, left: 60, right: 60 },
    borders: bAll(accent, 2),
    children: [new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 },
      children: [run(String(num), { bold: true, color: WHITE, size: 44 })] })],
  });
  const txtCell = new TableCell({
    width: { size: CONTENT_W - 920, type: WidthType.DXA },
    shading: { fill: ZEBRA, type: ShadingType.CLEAR },
    verticalAlign: VerticalAlign.CENTER,
    margins: { top: 120, bottom: 120, left: 220, right: 190 },
    borders: { top: { style: BorderStyle.SINGLE, size: 2, color: RULE },
               bottom: { style: BorderStyle.SINGLE, size: 2, color: RULE },
               right: { style: BorderStyle.SINGLE, size: 2, color: RULE }, left: NB },
    children: [
      new Paragraph({ spacing: { after: 46 }, children: [run(title, { bold: true, size: 23, color: NAVY })] }),
      new Paragraph({ spacing: { after: 0, line: 262, lineRule: "auto" }, children: [run(desc, { size: 19, color: INK })] }),
    ],
  });
  return new Table({ width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: [920, CONTENT_W - 920],
    rows: [new TableRow({ children: [numCell, txtCell] })] });
}
function stageFlow(stages) {
  const out = [];
  stages.forEach(s => { out.push(stageCard(s[0], s[1], s[2], s[3])); out.push(gap(70)); });
  out.push(gap(60));
  return out;
}

// ═══════════════════════════════════════════════════════════════════════════
//  FIGURE  (a screenshot from docs/media, with its caption)
// ═══════════════════════════════════════════════════════════════════════════

function figure(name, text, pxW = 1440, pxH = 900) {
  const w = 600, h = Math.round(w * pxH / pxW);
  return [
    new Paragraph({
      alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: 80, after: 60 },
      children: [new ImageRun({
        type: "jpg",
        data: fs.readFileSync(path.join(__dirname, "media", name)),
        transformation: { width: w, height: h },
      })],
    }),
    p(text, { size: 17, color: MUTED, italic: true, after: 160, align: AlignmentType.CENTER }),
  ];
}

// ═══════════════════════════════════════════════════════════════════════════
//  COVER
// ═══════════════════════════════════════════════════════════════════════════

function hero() {
  const cell = new TableCell({
    width: { size: CONTENT_W, type: WidthType.DXA },
    shading: { fill: NAVY, type: ShadingType.CLEAR },
    verticalAlign: VerticalAlign.CENTER,
    margins: { top: 820, bottom: 820, left: 520, right: 520 },
    borders: bAll(NAVY, 2),
    children: [
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 150 },
        children: [run("DIFFUSE SCATTERING ANALYSIS TOOLKIT", { color: "9DB7DD", size: 18, bold: true, tracking: 48 })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 40 },
        children: [run("nebula3d", { color: WHITE, size: 100, bold: true })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 80, after: 190 },
        indent: { left: 2700, right: 2700 },
        border: { bottom: { style: BorderStyle.SINGLE, size: 20, color: GOLD, space: 1 } },
        children: [run(" ", { size: 6 })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 },
        children: [run("User & Reference Manual", { color: "DCE7F6", size: 32, tracking: 24 })] }),
    ],
  });
  return new Table({ width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: [CONTENT_W],
    rows: [new TableRow({ children: [cell] })] });
}

function metaRow(label, valueRuns, L, R) {
  return new TableRow({ children: [
    new TableCell({ width: { size: L, type: WidthType.DXA }, shading: { fill: ZEBRA, type: ShadingType.CLEAR },
      margins: { top: 78, bottom: 78, left: 150, right: 150 }, borders: bAll(RULE, 2),
      children: [new Paragraph({ alignment: AlignmentType.RIGHT, spacing: { after: 0 },
        children: [run(label, { bold: true, color: NAVY, size: 18 })] })] }),
    new TableCell({ width: { size: R, type: WidthType.DXA }, shading: { fill: WHITE, type: ShadingType.CLEAR },
      margins: { top: 78, bottom: 78, left: 170, right: 150 }, borders: bAll(RULE, 2),
      children: [new Paragraph({ spacing: { after: 0 }, children: valueRuns })] }),
  ] });
}

function coverMeta() {
  const W = 6600, L = 2500, R = W - L;
  const rows = [
    metaRow("Language", [run("Python ≥ 3.10", { size: 19 })], L, R),
    metaRow("License", [run("AGPL-3.0-or-later", { size: 19 })], L, R),
    metaRow("Core stack", [run("numpy · scipy · h5py · matplotlib", { size: 19 })], L, R),
    metaRow("Input", [run("HKL volume: Mantid NeXus or a NeXus Viewer export", { size: 19 })], L, R),
    metaRow("Console", [run("In the browser, or locally with nebula3d-web", { size: 19 })], L, R),
  ];
  return new Table({ alignment: AlignmentType.CENTER, width: { size: W, type: WidthType.DXA },
    columnWidths: [L, R], rows });
}

function cover() {
  return [
    gap(620),
    hero(),
    gap(300),
    new Paragraph({ alignment: AlignmentType.CENTER, indent: { left: 520, right: 520 },
      spacing: { after: 170, line: 300, lineRule: "auto" },
      children: [run(
        "Three-dimensional reciprocal-space diffuse scattering analysis — symmetry average, powder ring removal, Bragg punch-and-fill, background correction and the 3D-ΔPDF transform, in one reproducible pipeline with a browser console and NEBULA Pilot.",
        { size: 23, color: STEEL, italic: true })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 40 },
      children: [run("Version 0.5.0", { bold: true, color: NAVY, size: 21 })] }),
    gap(260),
    coverMeta(),
    gap(470),
    new Paragraph({ alignment: AlignmentType.CENTER, indent: { left: 2000, right: 2000 },
      spacing: { after: 80 }, border: { top: { style: BorderStyle.SINGLE, size: 4, color: RULE, space: 8 } },
      children: [run(" ", { size: 4 })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 36 },
      children: [run("Tsung-Han Yang", { bold: true, color: NAVY, size: 25 })] }),
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 0 },
      children: [run("© 2026 Tsung-Han Yang · Licensed under AGPL-3.0", { color: MUTED, size: 18 })] }),
    pageBreak(),
  ];
}

function toc() {
  return [
    new Paragraph({ heading: HeadingLevel.HEADING_1, children: [run("Contents", { size: 38, bold: true, color: NAVY })] }),
    gap(40),
    caption("If the list below is blank after importing into Google Docs, click it and choose “Update table of contents”, or use Insert ▸ Table of contents."),
    gap(40),
    new TableOfContents("Contents", { hyperlink: true, headingStyleRange: "1-3" }),
  ];
}

// ═══════════════════════════════════════════════════════════════════════════
//  HEADER / FOOTER
// ═══════════════════════════════════════════════════════════════════════════

function pageHeader() {
  return new Header({ children: [new Paragraph({
    spacing: { after: 0 },
    border: { bottom: { style: BorderStyle.SINGLE, size: 8, color: NAVY, space: 5 } },
    tabStops: [{ type: TabStopType.RIGHT, position: CONTENT_W }],
    children: [
      run("nebula3d", { bold: true, color: NAVY, size: 16 }),
      run("  ·  User & Reference Manual", { color: STEEL, size: 16 }),
      new TextRun({ text: "\t" }),
      run("v0.5.0", { color: STEEL, size: 16 }),
    ],
  })] });
}

function pageFooter() {
  return new Footer({ children: [new Paragraph({
    spacing: { before: 0 },
    border: { top: { style: BorderStyle.SINGLE, size: 6, color: RULE, space: 6 } },
    tabStops: [{ type: TabStopType.CENTER, position: Math.floor(CONTENT_W / 2) },
               { type: TabStopType.RIGHT, position: CONTENT_W }],
    children: [
      run("© 2026 Tsung-Han Yang", { color: MUTED, size: 15 }),
      new TextRun({ text: "\t" }),
      run("Page ", { color: MUTED, size: 15 }),
      new TextRun({ children: [PageNumber.CURRENT], color: MUTED, size: 15, font: SANS }),
      run(" of ", { color: MUTED, size: 15 }),
      new TextRun({ children: [PageNumber.TOTAL_PAGES], color: MUTED, size: 15, font: SANS }),
      new TextRun({ text: "\t" }),
      run("nebula3d", { bold: true, color: STEEL, size: 15 }),
    ],
  })] });
}
const emptyHeader = new Header({ children: [new Paragraph({ children: [] })] });
const emptyFooter = new Footer({ children: [new Paragraph({ children: [] })] });

// ═══════════════════════════════════════════════════════════════════════════
//  CONTENT — SECTION 1  Introduction
// ═══════════════════════════════════════════════════════════════════════════

function sec1() {
  return [
    h1(1, "Introduction"),
    lead("From a single-crystal HKL volume to a real-space map of correlations — one structure, one pipeline, fully reproducible."),
    p([{ text: "nebula3d", bold: true }, { text: " is a Python 3.10+ toolkit for the analysis of three-dimensional (3D) diffuse scattering volumes from single crystals. It takes an HKL volume through cleanup to a real-space 3D difference pair distribution function (3D-ΔPDF)." }]),

    h2("1.1", "The Pipeline at a Glance"),
    ...stageFlow([
      [0, "Symmetry average (optional)", "Averages an unsymmetrized volume over the sample's Laue class, so the gaps in its coverage fill from their symmetry equivalents. Off by default.", "3F5878"],
      [1, "Powder ring removal", "Subtracts the shells its 3D check confirms as powder rings from the cryostat and sample environment, without masking genuine diffuse signal.", "153A66"],
      [2, "Bragg punch", "Masks sharp Bragg and satellite peaks using lattice-aware integer-node detection plus an hkl-agnostic search pass for off-integer satellites.", "1E4E8C"],
      [3, "Backfill", "Replaces the punched voxels with estimates taken from the diffuse intensity around each hole.", "2C6E8F"],
      [4, "Background correction", "Subtracts the isotropic radial background (the flatten): a constant, and optionally a magnetic form-factor term, fitted to the floor of each |Q| shell.", "2A7F86"],
      [5, "3D-ΔPDF transform", "Converts the cleaned reciprocal-space volume to a real-space pair-correlation map via a correctly centred 3D DFT with apodization.", "0E7C6B"],
      [6, "Consistency check", "Transforms the 3D-ΔPDF back to reciprocal space and compares it with the data it was made from.", "1C7A4E"],
    ]),
    ...callout("key", "One structure carries everything",
      [[{ text: "Every stage reads and writes a single " }, { text: "HKLVolume", font: MONO, size: 19 },
        { text: " — the 3D intensity array, per-voxel σ, a validity mask, the HKL axes, and the crystal orientation (UB) matrix travel together from raw input to ΔPDF output." }]]),
    p("The same pipeline runs three ways: from Python (nebula3d.pipeline.run_pipeline), from the command-line scripts in examples/, and from the browser console (Section 9), which shows every stage in linked views, makes figures for a paper, and hosts NEBULA Pilot (Section 10), an AI agent that reads, judges, runs and tunes the reduction with you."),

    h2("1.2", "Scope of This Manual"),
    p("This manual covers the background physics and mathematics of 3D diffuse scattering analysis, the algorithms of each stage, a step-by-step workflow, the Python API, configuration parameters, the browser console and NEBULA Pilot, worked examples, known limitations, and a reference list."),
    p("The repository's docs go further on each part: docs/pipeline.md (every stage and its checks), docs/web.md (the console), docs/pilot.md and docs/pilot-setup.md (the agent and connecting a model), and docs/algorithms/ (the methods), at github.com/drthyang/nebula3d/tree/main/docs."),

    h2("1.3", "What nebula3d Does Not Do"),
    p("The package does not perform raw detector reduction, normalization to an absolute cross-section, or Reverse Monte Carlo (RMC) structural refinement. It assumes the input is an HKL volume binned on the crystal's own H, K, L axes."),
    ...callout("note", null,
      [[{ text: "Input is a Mantid MDHistoWorkspace (" }, { text: "*_cc_sub_bkg.nxs", font: MONO, size: 19 },
        { text: " or " }, { text: "*_cc_data.nxs", font: MONO, size: 19 },
        { text: ") or a NeXus Viewer export, neutron or X-ray. For the reduction steps that precede it, use Mantid directly." }]]),
  ];
}

// ───────────────────────────── SECTION 2  Background Theory ─────────────────

function sec2() {
  return [
    h1(2, "Background Theory"),
    lead("What the measurement contains, and why a Fourier transform of the diffuse part maps disorder into real space."),

    h2("2.1", "Neutron Scattering Fundamentals"),
    p("In a neutron scattering experiment a monochromatic beam with wavevector kᵢ is scattered by the sample. The momentum transfer is:"),
    ...math(["Q = k_f − k_i        |Q| = 4π · sin θ / λ"]),
    p("For an elastic single-crystal measurement, the scattered intensity I(Q) is recorded over a 3D grid in reciprocal space indexed by fractional Miller indices (h, k, l). The total intensity separates into two parts:"),
    ...math(["I_total(Q)  =  I_Bragg(Q)  +  I_diffuse(Q)"]),
    p("The Bragg contribution is sharp peaks at integer lattice nodes, encoding the average periodic structure. The diffuse contribution is the broad, continuous signal encoding atomic displacements, occupancy disorder, short-range magnetic correlations, and phonon / magnon scattering."),

    h2("2.2", "The 3D Difference Pair Distribution Function"),
    p("The 3D-ΔPDF is the Fourier transform of the diffuse scattering intensity:"),
    ...math(["Δρ(r) = FT[ I_diffuse(Q) ] = FT[ I_total(Q) − I_Bragg(Q) ]"]),
    p("In real space, Δρ(r) is a 3D map of interatomic-correlation deviations. A positive value at vector r means more interatomic pairs are separated by r than the average structure predicts; a negative value means fewer. That is the reading of an atomic map. On a map of magnetic diffuse scattering (a 3D-mΔPDF) a positive feature means the moments separated by r are parallel on average, a negative one antiparallel; this reading is exact only without long-range magnetic order. The practical relation linking measurement to analysis is:"),
    ...math(["Δρ(r)  ≈  FT[ I_cleaned(Q) ]"]),
    p("where I_cleaned(Q) is the diffuse volume after ring removal, Bragg punching, backfill and background correction."),
    ...callout("note", "Foundational references",
      "Weber & Simonov, Z. Kristallogr. 227, 238–247 (2012), establish the 3D-ΔPDF formalism; Kobas, Weber & Steurer, Phys. Rev. B 71, 224205 (2005), introduced the punch-and-fill reduction; Simonov, Weber & Steurer, J. Appl. Cryst. 47, 2011–2018 (2014), quantify its experimental uncertainties."),

    h2("2.3", "Coordinate Systems and Conventions"),
    li([{ text: "Fractional HKL.  ", bold: true }, { text: "Reciprocal-lattice coordinates (h, k, l) in units of a*, b*, c*. Integer values are Bragg positions; the lines of integer h, k, l drawn on a reciprocal-space view are its HKL grid." }]),
    li([{ text: "Cartesian Q.  ", bold: true }, { text: "Physical momentum transfer in Å⁻¹, related to HKL by the UB matrix. Magnitude |Q| = 2π/d (physics convention)." }]),
    li([{ text: "UB matrix.  ", bold: true }, { text: "Combines orientation U and reciprocal metric B. Mantid stores the crystallographic UB (no 2π); nebula3d multiplies by 2π on read." }]),
    ...math(["Q = 2π · UB_cryst · [h, k, l]ᵀ      ( Å⁻¹ )"]),

    h2("2.4", "Powder Rings: Physical Origin"),
    p("Polycrystalline material in the beam path — cryostat, aluminium heat shields, sample holder, capsule walls — produces powder diffraction rings: bands of elevated intensity at fixed |Q|. For aluminium (FCC, a = 4.046 Å), the strongest is Al(111) at |Q| = 2.69 Å⁻¹."),
    p("Rings are not isotropic. Detector solid-angle coverage, absorption path length, and normalization artifacts modulate ring intensity with azimuthal direction φ. A useful physical model is:"),
    ...math(["I_ring(Q, φ) = T(φ) · Σᵢ Aᵢ · G( |Q| − qᵢ , σᵢ )",
             "I_measured(Q, φ) = I_diffuse(Q) + I_ring(Q, φ)"]),
    p("where G is a Gaussian radial profile for ring i, Aᵢ is the per-ring amplitude, and T(φ) is the shared azimuthal texture."),
  ];
}

// ───────────────────────────── SECTION 3  Architecture ──────────────────────

function sec3() {
  return [
    h1(3, "Package Architecture"),
    lead("A thin, composable layer over NumPy — one data class, modules per pipeline concern, one pipeline that runs them, scripts and a console as entry points."),

    h2("3.1", "Module Map"),
    ...dataTable({
      head: ["Module", "Responsibility"],
      widths: [3200, CONTENT_W - 3200], mono: [0],
      rows: [
        ["nebula3d/core.py", "HKLVolume dataclass — the universal data carrier"],
        ["nebula3d/io/", "Mantid NeXus reader and writer, HDF5 load/save"],
        ["nebula3d/symmetry.py", "Laue classes, the grid's symmetry operations, the symmetry average"],
        ["nebula3d/preprocessing/", "Powder-ring models and their 3D ring test, the ring survey, the radial-background flatten"],
        ["nebula3d/analysis/", "Bragg punch and backfill, 3D-ΔPDF transform and its inverse, Laue-class comparison, Bragg sensing, UB refinement"],
        ["nebula3d/modulation.py", "The sample's declared modulation: satellites the punch's search leaves alone"],
        ["nebula3d/pipeline.py", "PipelineParams and run_pipeline: the stages in order, with resume"],
        ["nebula3d/demo.py", "The synthetic demo volume"],
        ["nebula3d/server/", "The nebula3d-web backend of the browser console"],
        ["nebula3d/visualization/", "Slice plots, radial profiles, interactive viewers"],
        ["nebula3d/utils/", "UB matrix, d-spacing, Q↔HKL conversion utilities"],
        ["examples/", "Pipeline scripts and interactive viewer entry points"],
      ],
    }),

    h2("3.2", "The HKLVolume Data Structure"),
    p("Every stage operates on an HKLVolume dataclass defined in src/nebula3d/core.py:"),
    ...code(
`@dataclass
class HKLVolume:
    data   : NDArray[np.float64]   # (nh, nk, nl) intensity
    sigma  : NDArray[np.float64]   # (nh, nk, nl) standard deviation
    mask   : NDArray[np.bool_]     # True = valid (not masked)
    h_axis : NDArray               # 1D fractional-HKL H coordinates
    k_axis : NDArray               # 1D fractional-HKL K coordinates
    l_axis : NDArray               # 1D fractional-HKL L coordinates
    ub_matrix : NDArray[np.float64]  # (3, 3) physics-convention UB (Å⁻¹)
    instrument: str                # provenance label
    sigma_estimated: bool          # True when sigma is sqrt(|I|), not measured`, "core.py"),
    ...dataTable({
      head: ["Method", "Description"],
      widths: [2900, CONTENT_W - 2900], mono: [0],
      rows: [
        ["hkl_grid()", "Returns (H, K, L) meshgrids of shape (nh, nk, nl)"],
        ["q_magnitude()", "Returns |Q| in Å⁻¹ for every voxel"],
        ["masked_data()", "Returns data with masked voxels set to NaN"],
        ["apply_mask(m)", "Updates the validity mask in place"],
      ],
    }),

    h2("3.3", "File Formats"),
    h3("Input"),
    p("The input is an HKL volume, neutron or X-ray: a Mantid MDHistoWorkspace saved as NeXus (*_cc_sub_bkg.nxs or *_cc_data.nxs), or a NeXus Viewer export. The reader (nebula3d/io/mantid_nxs.py) extracts the signal, variance, mask, axes, and the UB matrix; the crystallographic UB is rescaled by 2π on read. The symmetry operations a NeXus Viewer export declares are honoured by every stage."),
    p("Bin the volume on the crystal's own H, K, L axes; a projected grid is rejected on load. Non-orthogonal cells such as hexagonal or monoclinic are fine: the UB matrix carries the metric, and every |Q|-based stage uses it. The 3D-ΔPDF also needs a bin centred at 0 on each axis."),
    h3("Output"),
    p("Every .h5 the package writes, the stage volumes and the 3D-ΔPDF, is a Mantid MDHistoWorkspace NeXus file (the SaveMD layout), so Mantid Workbench's LoadMD opens it. Load with vol = nebula3d.load(path); save with nebula3d.save(vol, path). Each stage output declares the symmetry its data carry, and the ΔPDF output records the transform configuration and the volume it was made from."),
  ];
}

// ───────────────────────────── SECTION 4  Algorithms ────────────────────────

function sec4() {
  const mono = (t) => ({ text: t, font: MONO, size: 20 });
  return [
    h1(4, "Algorithms"),
    lead("The mathematics and design decisions behind each stage."),

    // 4.1
    h2("4.1", "Stage 0 — Symmetry Average (Optional)"),
    h3("4.1.1  What It Does"),
    p("A single-crystal volume measured on a few detector settings has gaps in its coverage, and an unsymmetrized volume keeps them. The crystal's Laue symmetry fills most of them: every voxel of a symmetry orbit holds the same intensity, so a voxel measured at one equivalent position is measured at all of them. Switched on with the sample's Laue class, the stage averages the raw volume over the class before the ring removal: every voxel takes the equal-weight mean of the measured voxels among its symmetry equivalents. It follows the NeXus Viewer's rules, and a volume averaged here equals the one the viewer exports, voxel for voxel."),
    p("The stage is off by default. Its output, <stem>_symmetrized.h5, declares the operations, and the stages after it read them there. An input that declares a symmetry already (a NeXus Viewer export) passes through unless reaverage=True. The raw coverage edge is always trimmed before the average (PipelineParams.edge_trim, 0 to 3 voxel layers). The uncertainty of an averaged voxel is √(Σσ²)/n over the n measured members of its orbit."),
    h3("4.1.2  The Laue Class"),
    p("laue names a preset or gives generators. The presets are 1, −1, 2/m (b unique), 2/m (c unique), mmm, 4/m, 4/mmm, −3, −3m1, −31m, 6/m, 6/mmm, m−3 and m−3m, the trigonal and hexagonal classes on hexagonal axes. Generators are written like coordinate triplets acting on reflections, for example h+k,-h,l; -k,-h,-l; -h,-k,-l. Which class a sample has is yours to declare. The run refuses a class it cannot apply:"),
    li([{ text: "Grid.  ", bold: true }, { text: "Every operation must send voxel centres onto voxel centres. The axes an operation mixes need equal steps, and every axis a bin centred at 0." }]),
    li([{ text: "Metric.  ", bold: true }, { text: "The operations must be symmetries of the lattice. Above a 2 % change of the reciprocal metric G* = UBᵀ·UB the stage refuses; allow_metric_change=True averages anyway and records a warning." }]),
    h3("4.1.3  Comparing Laue Classes"),
    p("Too low a class leaves coverage gaps unfilled; too high a class imposes operations the sample lacks. nebula3d.analysis.laue_compare.compare_laue_classes gives the evidence for the choice. For every Laue class the cell allows, it measures how well the equivalent voxels of the raw volume agree:"),
    ...math(["R_int = Σ |I − ⟨I⟩| / Σ |I|"]),
    p("in units of the counting noise, with χ²/dof beside it, on every measured voxel and on the diffuse alone (the Bragg nodes masked), with standard errors from a spatial block bootstrap. It suggests the supported class with the most operations: a class is supported when its R_int rises by no more than 10 % over that of each of its subgroups, beyond two standard errors. When the diffuse supports a lower class than the full volume, the suggestion is the diffuse's, flagged. Data whose equivalents agree exactly get the class they hold exactly, flagged. When even pooling whole |Q| shells stays within the noise, it reports no meaningful preference."),
    ...callout("warn", "A suggestion only",
      "The class is yours to declare. Twinning, or domains related by an operation the sample lacks, make a lower symmetry look higher, and R_int cannot tell them apart. The rule's two constants (10 %, two standard errors) are provisional: they are not yet calibrated on measured volumes. A volume that already declares its symmetry is refused."),

    // 4.2
    h2("4.2", "Stage 1 — Powder Ring Removal"),
    h3("4.2.1  Design Principle"),
    p("Ring removal is strictly subtractive. The algorithm estimates only the azimuthally smooth ring intensity and subtracts it. It never masks or replaces a voxel merely for showing radial excess — that excess can be genuine anisotropic diffuse scattering."),
    h3("4.2.2  Pooled Sector Model (default)"),
    p("The default model (ring_model=\"pooled\", fit_pooled_rings) assumes no radial line shape. On measured volumes a ring's radial position and width wander with direction, so the volume's own stack of planes supplies the statistics one plane lacks:"),
    li([{ text: "Sector profiles.  ", bold: true }, { text: "On each plane, the median radial profile of every azimuthal sector (72 sectors of 5°) on |Q| bins of 0.02 Å⁻¹, never finer than half a voxel." }]),
    li([{ text: "Shells.  ", bold: true }, { text: "Ring candidates are narrow peaks of the pooled profile that rise 6 times its noise above a SNIP baseline. A weaker one is added only if it sits on an FCC aluminium line." }]),
    li([{ text: "Pooling.  ", bold: true }, { text: "Each sector profile becomes the weighted median over a small solid angle of the ring sphere: the neighbouring sectors and the planes within ±5° at that |Q|." }]),
    li([{ text: "Ring excess.  ", bold: true }, { text: "A SNIP baseline under each pooled profile, one window per ring cluster; the excess is kept inside the confirmed shells and capped." }]),
    li([{ text: "Subtraction.  ", bold: true }, { text: "The excess is subtracted, interpolated over azimuth and |Q| at every voxel." }]),
    ...callout("warn", "Only confirmed rings are subtracted",
      "A shell is a powder ring only if it rises at its |Q| in nearly every direction over the sphere; the crystal's own scattering rises there in some directions only. A grid too coarse for that test (less than one voxel across 0.16 Å⁻¹) cannot tell the two apart: the stage then subtracts no shell, and its log line ends on a notice, marked ⚠, naming the candidates it did not confirm. Use a finer grid."),
    h3("4.2.3  Per-Plane Patch Model"),
    p("ring_model=\"patched\" selects the earlier default (PatchedRadialRingModel). It processes one H-slice (0kl plane) at a time, building a non-parametric radial ring model in azimuthal patches:"),
    li([{ text: "Azimuthal patches.  ", bold: true }, { text: "φ = atan2(k_Q, h_Q) ∈ [0, 2π) is divided into N overlapping Hann-weighted patches." }]),
    li([{ text: "Robust radial profile.  ", bold: true }, { text: "Within each patch, voxels are binned by |Q| and a trimmed-mean profile rejects Bragg peaks and detector gaps." }]),
    li([{ text: "SNIP baseline.  ", bold: true }, { text: "A smooth diffuse baseline is estimated via morphological opening (min then max filters wider than the ring), equivalent to SNIP clipping." }]),
    li([{ text: "Ring component.  ", bold: true }, { text: "ring(|Q|) = max(0, profile − baseline); the positive part prevents over-subtraction." }]),
    li([{ text: "Subtraction.  ", bold: true }, { text: "Each voxel gets a Hann-weighted blend of ring estimates from the two nearest patches, interpolated to its exact |Q|." }]),
    h3("4.2.4  Factored Gaussian / SVD Model (legacy)"),
    p("The older PatchedRingModel fits a rank-1 factored model to the amplitude matrix:"),
    ...math(["A[i, P]  ≈  Aᵢ · T[P]"]),
    p("A rank-1 SVD extracts per-ring amplitudes Aᵢ and patch textures T[P]; a Fourier series gives a smooth periodic T(φ). The rank1_variance diagnostic monitors the approximation — values ≥ 0.90 confirm the shared-texture assumption."),

    // 4.3
    h2("4.3", "Stage 2 — Bragg Peak Punching"),
    p([{ text: "Implemented in nebula3d/analysis/bragg.py by " }, mono("BraggRemover"),
       { text: ". The recommended production mode is " }, mono("mode=\"both\""),
       { text: ": a lattice-aware integer-node pass followed by an hkl-agnostic search pass." }]),
    h3("4.3.1  Integer-Node Path"),
    li([{ text: "Enumerate.  ", bold: true }, { text: "All integer (h, k, l) nodes within the volume are listed." }]),
    li([{ text: "Detect.  ", bold: true }, { text: "By default (integer_detect=\"significance\") a node is kept when the excess at its window's brightest voxel over its own background, the median of a shell between 1× and 2× the resolution ellipsoid, reaches min_significance standard errors. Nothing in the test depends on the intensity units, and a broad diffuse maximum at a node, no higher than its surroundings, is left alone. integer_detect=\"floors\" keeps the earlier test against min_intensity and min_prominence." }]),
    li([{ text: "Recentre.  ", bold: true }, { text: "The punch centre moves to the measured local maximum." }]),
    li([{ text: "Fit shape (optional).  ", bold: true }, { text: "With integer_optimize_shape, the covariance of the peak core gives a tilted ellipsoid along the peak's own principal axes. It always contains the resolution ellipsoid and is capped at max_radius_scale times it." }]),
    li([{ text: "H-slab guard.  ", bold: true }, { text: "integer_h_guard_hkl clips each punch to a slab around the integer-H plane, keeping holes out of diffuse planes at H = ±1/3, ±2/3." }]),
    h3("4.3.2  Weak Bragg at Integer Nodes"),
    p("With the floors test (integer_detect=\"floors\"), weak peaks at integer nodes can fall below the absolute floors but still be sharp local outliers. integer_local_prominence_n_mad catches them by requiring the prominence to exceed a multiple of the local Median Absolute Deviation within the detection window. The criterion is locked to integer lattice nodes, never applied at fractional positions."),
    h3("4.3.3  Search Path (hkl-agnostic)"),
    p("The search path detects off-integer satellites. At each |Q| shell the background threshold is:"),
    ...math(["bg_threshold = median(I_shell) + n_mad · MAD(I_shell)"]),
    p("Local maxima above this threshold and the search floors become punch centres. A sample's satellites are a fact about it, declared like its symmetry: in the pipeline that is its modulation (PipelineParams.modulation: the wave vector k, the order, and the form, points or planes), and the search leaves those positions alone at every symmetry-equivalent position. Nothing is protected by default. BraggRemover itself takes H-plane exclusions: search_exclude_h_fractions (periodic, preferred) or search_exclude_h_centers (explicit). For example, fractions [0.3333, 0.6667] protect every H = n ± 1/3 and n ± 2/3 plane across the full H range."),
    h3("4.3.4  Punch Shape"),
    p("The punch is sized in Q (Å⁻¹): the physical peak profile is a function of Q and does not depend on the lattice constants. Each peak is punched as an ellipsoid about its fitted centre:"),
    ...math(["δhklᵀ · A · δhkl  ≤  1"]),
    li([{ text: "Spherical frame (default).  ", bold: true }, { text: "punch_frame=\"spherical\" with punch_spherical_radii=(0.097, 0.072, 0.115) Å⁻¹ along each peak's radial, polar and azimuthal axes." }]),
    li([{ text: "Reciprocal-axis frame.  ", bold: true }, { text: "punch_frame=\"q\" takes one Q-sphere (punch_q_radius) or radii along a*, b*, c* (punch_q_radii). Each radius is how far the punch reaches along its axis, and equal radii are the sphere |δQ| ≤ r, on any cell, hexagonal and monoclinic included." }]),
    p("These radii are the resolution floor; the footprint decides how far each punch goes on top of it:"),
    li([{ text: "Own width (pipeline default).  ", bold: true }, { text: "punch_footprint=\"own\" punches each peak to its own measured width, so a sharp spike on a broad diffuse maximum takes a narrow punch and leaves the maximum." }]),
    li([{ text: "Profile-matched.  ", bold: true }, { text: "punch_footprint=\"profile\" gives every peak the shape of the dataset's shared Bragg profile, scaled to its height." }]),
    li([{ text: "Tail-following.  ", bold: true }, { text: "punch_footprint=\"tail\" is the profile-matched hole with the H guard off unless a modulation is declared, for peaks with a skirt in every direction. With a modulation declared the guard holds as it is set. It is a choice made per run: nothing switches to it." }]),
    li([{ text: "Ellipsoid.  ", bold: true }, { text: "punch_footprint=\"ellipsoid\" punches the frame's ellipsoid itself." }]),
    h3("4.3.5  Direct Beam"),
    p("The direct beam at Q = 0 is much broader than ordinary Bragg peaks and is punched after all other peaks, with radii of its own (incident_beam_ellipsoid_radii_hkl; its radii along a*, b*, c*, incident_beam_q_radii, are the punch's reach along each axis)."),

    // 4.4
    h2("4.4", "Stage 3 — Bragg-Hole Backfill"),
    p("Each hole is filled from the diffuse intensity around it (the 3D-ΔPDF punch-and-fill convention). Every punch sits on a reciprocal-lattice node, so any bias of the fill at the nodes repeats on the lattice and Fourier-transforms into spurious ΔPDF features at the lattice vectors."),
    h3("4.4.1  Laplace Fill (default)"),
    p("method=\"laplace\" solves the discrete Laplace equation in every hole (one sparse system, Jacobi-preconditioned CG), continuing the surrounding diffuse smoothly with no edge step. The boundary sits laplace_gap (default 1) voxels outside the punch so leaked Bragg tails do not bias it."),
    h3("4.4.2  Local Fill"),
    p("method=\"local\" fills each connected punched component with the median of a dilated shell of nearby valid voxels. Robust to leaked Bragg tails; the flat fill leaves a small step at the hole edge."),
    h3("4.4.3  Q-Shell Fill (comparison only)"),
    p("method=\"q_shell\" uses the median of all valid voxels at the same |Q|. It is biased at the lattice nodes and leaves lattice-vector artefacts in the ΔPDF."),
    h3("4.4.4  Removed: Generic Image Inpainting"),
    p("Total-variation, Laue-symmetry copying, RBF and biharmonic inpainting were removed: they carry no model of diffuse scattering, and every symmetry copy of a punched Bragg node is itself punched. Coverage gaps are best filled by symmetrising the data: before it reaches the pipeline, or with the symmetry average (Section 4.1)."),

    // 4.5
    h2("4.5", "Stage 4 — Background Correction"),
    p("The console calls this stage Background correction and its output background-corrected; the code, the settings and the files keep the name flatten (flatten_enabled, FlattenParams, *_flattened.h5). It is the pipeline's explicit background-removal step, on by default. It sweeps spherical |Q| shells, fits an isotropic pedestal to each shell's floor, and subtracts it:"),
    ...math(["I_bg(Q) = const + c · F(Q)²   [ + b · Q² ]"]),
    p("The constant is nuclear incoherent scattering and F is the form factor of the sample's magnetic ion (ion; the default is none, a constant only). Both terms are self scattering, so the 3D-ΔPDF changes only at r ≈ 0. A background that rises with |Q| (thermal diffuse scattering, and Compton scattering with X-rays) is not F²-shaped: q2_term=True adds the b·Q² term."),
    p("The floor of a shell is the 25th percentile of its measured voxels, in shells 0.05 Å⁻¹ wide; a shell with fewer than 20 measured voxels has none. The model is fitted to the floors inside the fit range (0.8 to 10 Å⁻¹ by default). Floors that still rise with |Q| after the correction are a pedestal the model left, most often the inelastic background that the Q² term takes."),
    ...callout("warn", "One background remover, not two",
      "The transform's own Gaussian subtraction (SUBTRACT_BG, Section 4.6.3) is the legacy alternative and is off by default. Use the background correction or SUBTRACT_BG, never both: running both removes the background twice, and the per-H-plane blur destroys the on-axis H-direction signal that this stage preserves."),

    // 4.6
    h2("4.6", "Stage 5 — 3D-ΔPDF Transform"),
    h3("4.6.1  The Correct FFT Recipe"),
    p("The cleaned volume stores Q = 0 at the array centre (index n//2), but NumPy's fftn expects the origin at [0,0,0]. The correct centred transform of real, centrosymmetric I(Q) is:"),
    ...math(["Δρ = fftshift( fftn( ifftshift( I_windowed ) ) ).real"]),
    p("Applied step by step:"),
    li([{ text: "Check the origin:", bold: true }, { text: " each axis needs a bin centred at 0; a grid that is off is refused." }]),
    li([{ text: "Fill masked voxels", bold: true }, { text: " with 0." }]),
    li([{ text: "Optional Q-crop:", bold: true }, { text: " symmetrically crop to |H| ≤ h_max, |K| ≤ k_max, |L| ≤ l_max; by default the full range is kept." }]),
    li([{ text: "Remove DC:", bold: true }, { text: " subtract the window-weighted mean c = Σ w·I / Σ w, so the windowed input sums to zero exactly." }]),
    li([{ text: "Apodize:", bold: true }, { text: " multiply by a Gaussian (the pipeline's default, σ = 0.4) or Hann window to suppress termination ripples. Where a lattice symmetry mixes the axes (a hexagonal cell) the window is a taper in an ellipsoidal radius (window_shape, default auto)." }]),
    li([{ text: "Zero-pad", bold: true }, { text: " symmetrically to the next fast FFT length, keeping Q = 0 centred." }]),
    li([{ text: "Transform:", bold: true }, { text: " ifftshift → fftn → fftshift." }]),
    li([{ text: "Take the real part", bold: true }, { text: " — valid because I(Q) = I(−Q) for centrosymmetric data." }]),
    h3("4.6.2  Real-Space Axes"),
    ...math(["Δh = (h_max − h_min) / (nₕ − 1)",
             "freq_h = fftshift( fftfreq(nₕ_padded, d=Δh) )",
             "x_a = freq_h · |a|   ( Å ),   (a, b, c) = rows of 2π · inv(UB)ᵀ"]),
    p("The 3D-ΔPDF keeps the cell angles of a non-orthogonal cell, and the viewers draw each section at its real angle."),
    h3("4.6.3  Axis-Cross Artifact"),
    p("A bright cross along the y_K = 0 and z_L = 0 axes can appear in ΔPDF maps. Root cause: a broad separable diffuse envelope whose Fourier transform concentrates energy on the principal axes. The pipeline removes this background before the transform, at stage 4 (Section 4.5). The transform's own smooth-background subtraction is the legacy alternative:"),
    ...math(["I_new = I − GaussianBlur(I, σ ≈ 1.5 r.l.u.)"]),
    ...callout("note", "Legacy alternative",
      [[{ text: "SUBTRACT_BG=\"0,1.5,1.5\"", font: MONO, size: 19 },
        { text: " applies a per-axis Gaussian blur with σH = 0 (slice-wise) and σK = σL = 1.5 r.l.u. It is off by default. Use it only with the background correction off (FLATTEN=0), never together with it." }]]),
    h3("4.6.4  Near-Origin Spike"),
    p("A strong feature at r < ~3 Å remains in all 3D-ΔPDF maps. It originates from residual high-|Q| Bragg leakage, discontinuities at the punch-hole boundaries, and the direct-beam punch. Colour scales are therefore set from the p99 of |Δρ| at r > 3 Å."),
    h3("4.6.5  Centring Bug (fixed)"),
    p("Earlier code computed fftshift(fftn(data)) without ifftshift and used one-sided zero-padding. The missing ifftshift introduces a linear phase ramp e^(−iπk) = (−1)ᵏ, flipping the sign of real-space features by pixel parity. Fixed throughout; regression test: test_delta_pdf_centring_positive_peak."),
    h3("4.6.6  |Q| Band and Measured Coverage"),
    p("q_band=(q_min, q_max) transforms only the voxels inside a band of |Q| (the console's ΔPDF |Q| min and max). The band is a hard cut. The mean is taken over the data inside the band, and the voxels outside it enter as ΔI = 0, zeroed after the mean is subtracted, as unmeasured space does. The band's edge therefore adds no step to the input and no ripple to the map. The band does not move the window."),
    p("With window_support on (the default), the transform takes the input volume's mask as its support: the mean is weighted over the support only, and where unmeasured space reaches the box faces the window is shrunk to the coverage, until at most 10⁻³ of its weight lies on unmeasured space."),

    // 4.7
    h2("4.7", "Stage 6 — Consistency Check"),
    p("The check inverse-transforms the 3D-ΔPDF back to reciprocal space (invert_delta_pdf) and compares data | back-FFT | residual. It transforms what the run transformed, as the run did: the volume the ΔPDF was made from, with the same window, padding and subtractions, which the ΔPDF file records. A faithful transform gives a Pearson r close to 1 against the data's even part under Q → −Q (pearson_r_even); against unsymmetrised data r is lower by their odd part, mostly counting noise. The console's Q–R Band Transform page runs the same check interactively (Section 9.5)."),
  ];
}

// ───────────────────────────── SECTION 5  Installation ──────────────────────

function sec5() {
  return [
    h1(5, "Installation and Setup"),
    h2("5.1", "Requirements"),
    ...dataTable({
      head: ["Package", "Version", "Purpose"],
      widths: [2200, 1900, CONTENT_W - 4100], mono: [0, 1],
      rows: [
        ["Python", "≥ 3.10", "Core language"],
        ["numpy", "≥ 1.24", "Array operations, FFT"],
        ["scipy", "≥ 1.10", "Interpolation, Gaussian filters"],
        ["h5py", "≥ 3.8", "HDF5 file I/O"],
        ["matplotlib", "≥ 3.7", "Visualization"],
      ],
    }),
    h2("5.2", "Install from Source"),
    p("nebula3d is not on PyPI; install it from a clone:"),
    ...code(`git clone https://github.com/drthyang/nebula3d
cd nebula3d
pip install -e ".[web]"      # the package and the console's backend
pip install -e ".[dev]"      # adds pytest, ruff and mypy`, "bash"),
    h2("5.3", "Running the Console"),
    p("The browser console has two run modes that share one UI and the same reduction code. In the browser, with no install: open drthyang.github.io/nebula3d. The complete pipeline runs in your browser; you load your own file, or the built-in demo volume, and nothing is uploaded. It holds up to about 80 M voxels in a desktop browser and about 5 M on a phone or tablet. Natively, with no size limit:"),
    ...code(`nebula3d-web                              # serves http://127.0.0.1:8000
nebula3d-web --data-root /path/to/data    # raw/ and processed/ live elsewhere
nebula3d-web --no-browser                 # headless or remote`, "bash"),
    p("By default it reads ./data (the raw/ and processed/ layout). From a source checkout, build the UI once first with make web-install and make ui; otherwise only the API is served."),
    h2("5.4", "Running the Scripts"),
    p("Run the scripts in examples/ from the repository root, with the package on the path:"),
    ...code(`export PYTHONPATH=src
export MPLCONFIGDIR=/tmp/mpl`, "bash"),
    p("MPLCONFIGDIR keeps the Matplotlib cache outside the repository. Place the input volume in data/raw/; outputs go to data/processed/."),
    h2("5.5", "Verifying the Installation"),
    ...code(`PYTHONPATH=src python3 -c "import nebula3d; print(nebula3d.__version__)"
PYTHONPATH=src python3 -m pytest`, "bash"),
  ];
}

// ───────────────────────────── SECTION 6  Workflow ──────────────────────────

function sec6() {
  return [
    h1(6, "End-to-End Workflow"),
    lead("One command for the whole pipeline, or run each stage on its own — outputs are kept and skipped when present."),

    h2("6.1", "One-Command Pipeline"),
    p("examples/run_pipeline.py runs the compute stages in order: ring removal, Bragg punch, backfill, background correction, the 3D-ΔPDF transform and the consistency check. It skips the stages whose outputs already exist, then opens the cleanup and ΔPDF viewers:"),
    ...code(`DATA_FILE=data/raw/your_volume_cc_sub_bkg.nxs \\
PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  python3 examples/run_pipeline.py`, "bash"),
    ...dataTable({
      head: ["Environment variable", "Effect"],
      widths: [3700, CONTENT_W - 3700], mono: [0],
      rows: [
        ["DATA_FILE=/path/to/file.nxs", "Path to the input file"],
        ["NO_VIEWER=1", "Stop after the outputs and the consistency check; open no GUI viewer"],
        ["FORCE=1", "Recompute every stage even if its output exists"],
        ["FORCE_FROM=rings|punch|backfill|flatten|pdf|check", "Recompute from the named stage onward"],
        ["FLATTEN=0", "Skip the background correction (stage 4)"],
        ["CONSISTENCY=0", "Skip the final back-FFT consistency check"],
      ],
    }),
    p("The symmetry average (stage 0) runs from the Python API and the console (Sections 6.4 and 9.2). For a 3D-PDF that keeps the Bragg peaks (total scattering, a Patterson-like map), examples/run_pipeline_pdf.py skips the punch and the backfill."),

    h2("6.2", "Stage-by-Stage Commands"),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl RING_PRESET=cc_on \\
  python3 examples/remove_rings_3d.py`, "Stage 1 · Ring removal"),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  PUNCH_PRESET=cc_on MODE=both MIN_I=0.8 MIN_PROM=0.8 \\
  INTEGER_FIT_POSITION=1 INTEGER_FIT_SHAPE=1 INTEGER_H_GUARD=0.12 \\
  SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667 SEARCH_EXCLUDE_H_WIDTH=0.08 \\
  PREVIEW=0 \\
  python3 examples/punch_bragg_3d.py`, "Stage 2 · Bragg punch"),
    p("The SEARCH_EXCLUDE_H_* settings protect the planes H = n ± 1/3; leave them out for a sample without that modulation."),
    ...code(`PYTHONPATH=src METHOD=laplace \\
  python3 examples/backfill_bragg_3d.py`, "Stage 3 · Backfill"),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  python3 examples/flatten_background_3d.py`, "Stage 4 · Background correction"),
    p("Set ION to the sample's magnetic ion and Q2=1 for a background that rises with |Q|. examples/validate_flatten.py checks isotropy, feature retention and over-subtraction on your own volume."),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  APODIZE=gaussian GAUSSIAN_SIGMA=0.4 \\
  python3 examples/delta_pdf.py`, "Stage 5 · 3D-ΔPDF"),
    p("The transform uses the full |Q| range by default. CROP_H=4 CROP_K=8 CROP_L=15 is an optional band-limit: a smaller transform that trims the noisier outer shells, at the cost of a coarser real-space grid."),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  DATA_FILE=data/processed/your_volume_ringremoved_braggpunched_backfilled_flattened.h5 \\
  python3 examples/delta_pdf_consistency.py`, "Stage 6 · Consistency check"),
    p("Outputs, in data/processed/: *_ringremoved.h5, *_braggpunched.h5, *_braggpunched_backfilled.h5, *_backfilled_flattened.h5; examples/delta_pdf.py writes examples/_delta_pdf.h5 and PNG central cuts."),

    h2("6.3", "Multi-Volume Workflow"),
    p("Run the pipeline once per input volume by pointing DATA_FILE at each raw volume:"),
    ...code(`# condition A
NO_VIEWER=1 DATA_FILE="data/raw/condition_a_cc_sub_bkg.nxs" \\
  python3 examples/run_pipeline.py

# condition B
NO_VIEWER=1 DATA_FILE="data/raw/condition_b_cc_sub_bkg.nxs" \\
  python3 examples/run_pipeline.py

# condition C
NO_VIEWER=1 DATA_FILE="data/raw/condition_c_cc_sub_bkg.nxs" \\
  python3 examples/run_pipeline.py`, "bash"),
    p("To write a ΔPDF file under a name of your choice, use PROC_FILE and OUT_FILE:"),
    ...code(`PROC_FILE="data/processed/condition_a_flattened.h5" \\
OUT_FILE="data/processed/condition_a_delta_pdf.h5" \\
APODIZE=gaussian GAUSSIAN_SIGMA=0.4 \\
python3 examples/delta_pdf.py`, "bash"),

    h2("6.4", "Python API"),
    p("run_pipeline runs the whole pipeline, the one the console runs. Each cleanup stage has a switch (rings_enabled, punch_enabled, backfill_enabled, flatten_enabled); a stage switched off passes its input through. A run keeps the outputs that exist and still match its settings; force=True or force_from recomputes."),
    ...code(`from nebula3d.pipeline import (
    PipelineParams, SymmetryAverageParams, run_pipeline,
)

p = PipelineParams(
    symmetry_average_enabled=True,          # stage 0, off by default
    symmetry_average=SymmetryAverageParams(laue="6/mmm"),
    modulation={"k": "1/3, 0, 0", "form": "planes"},  # if the sample has one
)
p.flatten.ion = None             # or the sample's magnetic ion
p.delta_pdf.q_band = (0.5, 5.0)  # optional |Q| band, in 1/Angstrom

paths = run_pipeline("data/raw/your_volume.nxs", p,
                     proc_dir="data/processed")
print(paths.delta_pdf)`, "python · the whole pipeline"),
    p("Which Laue class to declare for stage 0: compare the candidates on the raw volume, its coverage edge trimmed as the run trims it."),
    ...code(`from nebula3d.pipeline import PipelineParams, load_input
from nebula3d.analysis.laue_compare import compare_laue_classes

vol = load_input("data/raw/your_volume.nxs", PipelineParams())
result = compare_laue_classes(vol)
print(result.suggestion, "-", result.reason)`, "python · comparing Laue classes"),
    p("The stages can also be called one at a time:"),
    ...code(`import nebula3d
from nebula3d.analysis import BraggRemover, backfill_bragg, compute_delta_pdf

vol = nebula3d.load("data/processed/sample_ringremoved.h5")

remover = BraggRemover(
    mode="both",
    punch_spherical_radii=(0.097, 0.072, 0.115),  # 1/Angstrom
    integer_detect="significance",  # no intensity floor at the nodes
    min_significance=5.0,
    integer_max_shell_fraction=0.15,  # no broader than a Bragg peak
    integer_optimize_position=True, integer_optimize_shape=True,
    integer_h_guard_hkl=0.12,
    search_n_mad=4.0,
    search_floor_unit="scatter",  # floors x the diffuse scatter
    search_min_intensity=27.0, search_min_prominence=27.0,
    search_exclude_h_fractions=(1/3, 2/3),
    search_exclude_h_half_width=0.08,
    incident_beam_ellipsoid_radii_hkl=(0.15, 0.50, 1.00),
)
punched = remover.apply(vol)
filled  = backfill_bragg(punched)  # method="laplace"

dpdf = compute_delta_pdf(filled, apodization="gaussian", gaussian_sigma=0.4)
print(dpdf.data.shape, dpdf.x_axis.max())`, "python · stage by stage"),
  ];
}

// ───────────────────────────── SECTION 7  Configuration ─────────────────────

function sec7() {
  const W = [2350, 1000, 1500, CONTENT_W - 4850];
  const cfg = (rows) => dataTable({
    head: ["Parameter", "Type", "Default", "Description"],
    widths: W, mono: [0, 2], rows,
  });
  return [
    h1(7, "Configuration Reference"),
    lead("The scripts' environment variables with the defaults examples/run_pipeline.py runs them with, then the settings of the Python pipeline."),
    h2("7.1", "Ring Removal Parameters"),
    ...cfg([
      ["RING_PRESET", "str", "cc_on", "Preset: cc_on (conservative) or cc_off (more freedom in the ring texture)"],
      ["RING_MODEL", "str", "pooled", "Ring model: pooled, patched or parametric"],
      ["Q_STEP", "float", "0.02", "Radial bin width for the profile (Å⁻¹)"],
      ["N_SECTORS", "int", "72", "Azimuthal sectors of the pooled model"],
      ["POOL_DEG", "float", "5.0", "Half-width of the pooled model's window over the planes (degrees)"],
      ["MIN_SNR", "float", "6.0", "Signal-to-noise a ring candidate needs (pooled model)"],
      ["CONFIRM_RINGS", "0/1", "1", "Subtract only the shells the 3D ring test confirms"],
      ["PROFILE_METHOD", "str", "median", "Bin statistic of the per-plane models: median or trimmed_mean"],
      ["N_FOURIER", "int", "6", "Fourier terms for the texture fit (per-plane models)"],
      ["SLICE_AXIS", "str", "H", "Axis along which the per-plane models iterate slices: H, K, or L"],
    ]),
    h2("7.2", "Bragg Punch Parameters"),
    ...cfg([
      ["MODE", "str", "both", "Detection: integer, search (auto), or both"],
      ["PUNCH_PRESET", "str", "cc_on", "Preset for radii and thresholds: cc_on or cc_off"],
      ["SPHERICAL_R", "str", "0.097,0.072,0.115", "Base punch radii along each peak's radial, polar and azimuthal axes (Å⁻¹)"],
      ["PUNCH_FOOTPRINT", "str", "profile", "Footprint of the cc_on preset; the Python pipeline's default is own (Section 4.3.4)"],
      ["MIN_SIGNIFICANCE", "float", "5", "Standard errors a detection's integrated excess must clear"],
      ["MIN_I", "float", "0.8", "Integer-mode intensity threshold (floors test)"],
      ["MIN_PROM", "float", "0.8", "Minimum local-median prominence (floors test)"],
      ["INTEGER_FIT_POSITION", "0/1", "1", "Optimize punch centre to the measured max"],
      ["INTEGER_FIT_SHAPE", "0/1", "1", "Fit anisotropic punch radii from data"],
      ["INTEGER_H_GUARD", "float", "0.12", "H-slab half-width for integer-node punches"],
      ["INTEGER_LOCAL_NMAD", "float", "8", "Keep a small but sharp node peak at this many local MADs"],
      ["SEARCH_EXCLUDE_H_FRACTIONS", "str", "0.3333,0.6667", "Periodic H exclusions (fractional parts mod 1)"],
      ["SEARCH_EXCLUDE_H_WIDTH", "float", "0.08", "Half-width of search-exclusion slabs"],
      ["INCIDENT_ELLIPSOID_R_HKL", "str", "0.15,0.50,1.00", "Direct-beam punch ellipsoid semi-axes (HKL)"],
    ]),
    h2("7.3", "Backfill Parameters"),
    ...cfg([
      ["METHOD", "str", "laplace", "Fill method: laplace, local, q_shell (comparison)"],
      ["LAPLACE_GAP", "int", "1", "Voxels outside the punch where the laplace fill takes its boundary"],
      ["LOCAL_RADIUS", "int", "2", "Shell dilation of the local fill (voxels)"],
      ["Q_SHELL_STEP", "float", "0.05", "Bin width for q-shell fill (Å⁻¹)"],
      ["Q_SHELL_MIN_COUNT", "int", "20", "Min valid voxels per bin; fall back to local if fewer"],
    ]),
    h2("7.4", "Background Correction Parameters"),
    ...cfg([
      ["FLATTEN", "0/1", "1", "Run the background correction in run_pipeline.py"],
      ["ION", "str", "none", "The sample's magnetic ion, for the form-factor term; none fits a constant only"],
      ["FIT_Q_MIN / FIT_Q_MAX", "float", "0.8 / 10", "Fit range of the model (Å⁻¹)"],
      ["Q2", "0/1", "0", "Also fit b·Q², for a background that rises with |Q|"],
      ["FLOOR_PCT", "float", "25", "Percentile of a shell taken as its floor"],
      ["Q_STEP", "float", "0.05", "Width of the |Q| shells (Å⁻¹)"],
      ["MIN_COUNT", "int", "20", "Measured voxels a shell needs to have a floor"],
    ]),
    h2("7.5", "3D-ΔPDF Transform Parameters"),
    ...cfg([
      ["APODIZE", "str", "gaussian", "Window: hann, gaussian, or none"],
      ["GAUSSIAN_SIGMA", "float", "0.4", "Gaussian window width as fraction of Q_max"],
      ["CROP_H / CROP_K / CROP_L", "float", "none", "Optional symmetric Q-crop limits in HKL; the default keeps the full range"],
      ["SUBTRACT_BG", "str", "0", "Legacy per-axis Gaussian blur σ (H,K,L r.l.u.); off. Never with the background correction"],
      ["OUT_FILE", "str", "examples/_delta_pdf.h5", "Output path of examples/delta_pdf.py"],
    ]),
    h2("7.6", "Python Pipeline Settings"),
    p("Fields of nebula3d.pipeline.PipelineParams and of its per-stage parameter classes:"),
    ...cfg([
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
    ]),
    h2("7.7", "Run Settings: Memory and Threads"),
    p("How a run of the command line, the server or a script uses memory and cores (nebula3d.run_policy.RunPolicy) is set in the environment; the console has no control for it. The browser build sets its own: lean memory, the thinner sample, float32, one thread."),
    ...cfg([
      ["NEBULA3D_THREADS", "int", "min(8, cores)", "The threads of the ring test (its slabs and its sort) and of the ring survey (its planes), and a cap on the ring stage's worker processes; 1 runs these serially. The 3D FFTs and BLAS are not covered: they use every core. The results are the same at any count. A value that is not a whole number of at least 1 stops the run"],
      ["NEBULA3D_RING_THREADS, NEBULA3D_RING_WORKERS", "int", "unset", "Old names of NEBULA3D_THREADS, read when it is unset (the smaller one when both are). Each now means NEBULA3D_THREADS for every routine it covers, so it can raise a routine above its old count and caps an explicit max_workers. NEBULA3D_RING_WORKERS at 0 or below is the serial run; a value that is no count is ignored, with a warning. NEBULA3D_RING_WORKERS no longer starts worker processes where the ring stage would not (macOS, Windows, small volumes)"],
      ["NEBULA3D_LOW_MEMORY", "0/1", "0", "The browser's path: lean memory (the same values with a smaller peak, on one thread) and the ring test's thinner sample (at most an eighth of the voxels, so a ring near the test's threshold can be judged otherwise)"],
    ]),
  ];
}

// ───────────────────────────── SECTION 8  Visualization ─────────────────────

function sec8() {
  return [
    h1(8, "Visualization and Interactive Exploration"),
    lead("Primitive-first plotting: every function takes an HKLVolume, draws into a Matplotlib Axes, and returns it."),
    h2("8.1", "Visualization API"),
    p("All functions live in nebula3d.visualization and work identically in scripts, IPython, and Jupyter:"),
    ...code(`from nebula3d.visualization import (
    extract_slice, plot_slice,
    plot_radial_profile, plot_azimuthal_map,
    plot_overview, SliceData,
)`, "python"),

    h2("8.2", "plot_slice()"),
    p("A 2D intensity slice. The plane argument is read as (horizontal, vertical); the remaining axis is cut at value:"),
    ...dataTable({
      head: ["plane", "x-axis", "y-axis", "Fixed axis (cut by value)"],
      widths: [2500, 1900, 1900, CONTENT_W - 6300], mono: [0],
      align: [undefined, AlignmentType.CENTER, AlignmentType.CENTER, AlignmentType.CENTER],
      rows: [
        ["'kl' / '0kl'", "K", "L", "H"],
        ["'hl' / 'h0l'", "H", "L", "K"],
        ["'hk' / 'hk0'", "H", "K", "L"],
      ],
    }),
    ...code(`# Log-scale view including the Al(111) ring
plot_slice(bkg, "kl", value=0.0, log_scale=True)

# Exact fractional plane with manual colour limits
plot_slice(data, "hk", value=0.3333, interp=True, vmin=0.0, vmax=0.4)`, "python"),

    h2("8.3", "plot_radial_profile() and plot_azimuthal_map()"),
    ...code(`# Radial profile with an Al(111) ring marker
plot_radial_profile(data, mark_q=[2.69])

# Azimuthal texture T(phi) of the Al(111) ring
plot_azimuthal_map(data, q_center=2.69)`, "python"),

    h2("8.4", "plot_overview()"),
    ...code(`fig = plot_overview(data, log_scale=True)`, "python"),
    p("A 2×2 diagnostic figure: KL (H=0), HL (K=0), HK (L=0) slices and a radial profile. The first look at any new volume."),

    h2("8.5", "Interactive Viewers"),
    p("These Matplotlib viewers run from the command line. The browser console (Section 9) shows the same stages in linked views."),
    h3("Cleanup QA viewer"),
    p("Four panels — raw → ring-removed → Bragg-punched → backfilled — with an H/K/L plane selector and a cut slider. Use it to confirm integer-H Bragg peaks are removed and fractional-H diffuse planes are preserved."),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  PUNCH_PRESET=cc_on MODE=both MIN_I=0.8 MIN_PROM=0.8 \\
  INTEGER_FIT_POSITION=1 INTEGER_FIT_SHAPE=1 INTEGER_H_GUARD=0.12 \\
  SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667 SEARCH_EXCLUDE_H_WIDTH=0.08 \\
  H_VALUE=0.3333 \\
  python examples/explore_slice.py`, "bash"),
    h3("3D-ΔPDF orthoslice viewer (recommended)"),
    p("All three orthogonal real-space planes (x_H–y_K, x_H–z_L, y_K–z_L) with independent cut sliders, a contrast multiplier, and a unit-cell gridline toggle:"),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  PDF_FILE=data/processed/condition_a_delta_pdf.h5 RMAX=50 \\
  python examples/explore_delta_pdf_ortho.py`, "bash"),
    h3("Multi-volume comparison grid"),
    p("A 3×3 grid — rows are three related volumes, columns are the three orthogonal cuts — with shared cut sliders and one global colour scale:"),
    ...code(`PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
  PDF_FILES=data/processed/condition_a_delta_pdf.h5,data/processed/condition_b_delta_pdf.h5,data/processed/condition_c_delta_pdf.h5 \\
  PDF_LABELS="condition A,condition B,condition C" \\
  python examples/explore_delta_pdf_multi.py`, "bash"),
  ];
}

// ───────────────────────────── SECTION 9  The Browser Console ───────────────

function sec9() {
  return [
    h1(9, "The Browser Console"),
    lead("One browser application that drives the whole pipeline and shows every stage — in the browser with no install, or locally with no size limit."),

    h2("9.1", "Overview"),
    p("The console runs in the browser with no install, or locally behind nebula3d-web (Section 5.3); both modes run the same reduction code and offer the same pages. The dataset is picked once, at the top of the sidebar, and every page reads it from there. Use demo on the Configure page loads a synthetic rock-salt-type volume (synthetic_rocksalt), on which every stage has something to act on; the screenshots in this manual show it."),
    ...dataTable({
      head: ["Page", "What it is for"],
      widths: [2500, CONTENT_W - 2500],
      rows: [
        [[run("Configure", { bold: true, size: 18, color: NAVY })], "Pick a dataset, check the input in the preview, set each stage's parameters, and run the pipeline."],
        [[run("Execution", { bold: true, size: 18, color: NAVY })], "The run, live: a stepper over the stages and the log."],
        [[run("Reciprocal cleanup", { bold: true, size: 18, color: NAVY })], "One view per stage on one plane and cut, with a shared colour range, zoom and crosshair."],
        [[run("Bragg profile", { bold: true, size: 18, color: NAVY })], "Width diagnostics of the punch's fitted Bragg peaks: widths against |Q|, a peak table, and the selected peak in three slices."],
        [[run("3D-ΔPDF", { bold: true, size: 18, color: NAVY })], "Three real-space orthoslices with a unit-cell overlay and an optional structure overlay of interatomic vectors."],
        [[run("Q–R Band Transform", { bold: true, size: 18, color: NAVY })], "The consistency check, with |Q| and |R| bands."],
        [[run("Figure production", { bold: true, size: 18, color: NAVY })], "One slice of one volume as a figure for a paper."],
        [[run("NEBULA Pilot", { bold: true, size: 18, color: NAVY })], "The AI agent, docked beside every page (Section 10)."],
      ],
    }),

    h2("9.2", "Configure and Run"),
    p("The Configure page has three cards: Data (the folder, the dataset, the outputs on disk and Run pipeline), the Preview of the raw volume on its three planes with the punch drawn over it, and the 3D-ΔPDF Workflow, one block per stage. Each cleanup stage has an Enable stage switch; a stage switched off passes its input through. A run skips the outputs that exist unless Force is on, and the stage track marks an output stale as soon as a setting it depends on changes. Close volume unloads the dataset."),
    li([{ text: "Symmetry average.  ", bold: true }, { text: "Off by default. Choose the Laue class from the presets or type Custom generators; the line under it says what the run will do (\"24 operations, pooled with equal weight. Metric (UB) kept to 0.00%\") or why it will refuse. Compare Laue classes runs the comparison of Section 4.1.3 and shows every candidate with its suggestion. Average again and Proceed despite the metric change are under Advanced. Edge trim sets the voxel layers trimmed off the raw coverage edge (0 to 3)." }]),
    li([{ text: "Ring removal.  ", bold: true }, { text: "The Model: pooled 3D sectors by default." }]),
    li([{ text: "Bragg punch.  ", bold: true }, { text: "The Footprint: own width by default, tail-following, profile-matched, or an ellipsoid in the spherical ρ/θ/φ frame or the reciprocal a*/b*/c* frame, whose radii are the punch's reach along each axis (Section 4.3.4). The preview draws the same footprint." }]),
    li([{ text: "Background correction.  ", bold: true }, { text: "The console's name for the flatten stage (Section 4.5); its output is labelled background-corrected." }]),
    li([{ text: "3D-ΔPDF.  ", bold: true }, { text: "The window, its shape and Taper to the measured coverage, and the ΔPDF |Q| min and max (Section 4.6.6)." }]),

    h2("9.3", "Reciprocal Cleanup"),
    p("One view per stage (raw, symmetrized when the symmetry average made one, ring-removed, Bragg-punched, backfilled, background-corrected) on one H, K or L plane and cut. All views share one colour range, set from a reference stage, and one linked zoom and crosshair; hovering reads every stage's value at the same point. The cut readout is an editable box: type 0.3333 and it snaps to the nearest plane. HKL grid draws the lines of integer h, k, l."),
    ...figure("reciprocal-cleanup.jpg", "Reciprocal cleanup on the demo volume: raw, ring-removed, Bragg-punched, backfilled and background-corrected views of one H plane."),

    h2("9.4", "3D-ΔPDF"),
    p("Three real-space orthoslices (x_H–y_K, x_H–z_L, y_K–z_L), each with its own cut slider, one shared ± colour range, and a dashed unit-cell overlay. Views open at ±40 Å. On a non-orthogonal cell each section is drawn at its real angle."),
    p("With a structure added, the structure overlay marks the interatomic vectors. Each marker reads the ΔPDF at its own vector, in units of the robust σ of the map: at or above Fill above (2 to 6σ, default 3σ) it is filled, in the colour map's positive or negative colour; below it the marker stays hollow. ΔPDF type says what the signs mean: Atomic (the default) words them as pairs more common or rarer than in the average structure, Magnetic as moments parallel or antiparallel at that separation."),
    ...figure("delta-pdf.jpg", "The 3D-ΔPDF page on the demo volume: three orthogonal real-space sections."),

    h2("9.5", "Q–R Band Transform"),
    p("The consistency check of Section 4.7 as a page: data, 3D-ΔPDF, back-FFT and residual as four views, with the agreement metrics (Pearson r, normalised RMS) in the header. A |Q| band and a real-space |R| band, each with its own Apply, isolate which ranges support a signal. The |Q| band is drawn as its true contour on the r.l.u. axes: a circle for an orthogonal cell, a tilted ellipse for any other. The page opens at the |Q| band the run's ΔPDF was made with."),
    p("Applying a band here recomputes this page's round trip only. A row under the header shows the |Q| band the pipeline's ΔPDF is made with; Use in pipeline sets Configure's ΔPDF |Q| band to the band applied on the page, and Run from ΔPDF then makes the one ΔPDF that the 3D-ΔPDF page, this page and NEBULA Pilot all read. Undo puts the earlier band back. The |R| band stays on this page: the pipeline has no step that masks the ΔPDF after the transform."),
    ...figure("qr-use-in-pipeline.jpg", "Q–R Band Transform on the demo volume with a |Q| band of 0.50 to 5.00 Å⁻¹ applied, and the row offering Use in pipeline for it."),

    h2("9.6", "Figure Production"),
    p("Figure production makes one slice of one volume, any stage on disk or the 3D-ΔPDF, into a figure for a paper. The figure and its rulers are on the left, the controls in four tabs on the right:"),
    li([{ text: "Slice.  ", bold: true }, { text: "The volume, the plane, the position (a slider, a typed value, or the plane before, after and through the origin; a reciprocal volume can also be cut between two planes, interpolated), Swap axes, and the region shown." }]),
    li([{ text: "Visual.  ", bold: true }, { text: "The colormap, its saturation and Reverse; the colour range, with the viewer pages' Auto, scales and Brightness; the colour bar; the grid (the HKL grid or the unit cell's edges, or through the ticks); the frame, the ticks and the axes' names; and the lettering: font, and for each kind (axis names, tick numbers, colour bar, title, panel letter) its size in pt, bold and italic. In a name, *H* is italic, x_{H} a subscript and Å^{-1} a superscript." }]),
    li([{ text: "Layout.  ", bold: true }, { text: "Saved settings (by name in this browser, or as a file), the canvas (a journal's template, or a size in cm or in), the panel's letter, title and margins." }]),
    li([{ text: "Info.  ", bold: true }, { text: "What is drawn, in words." }]),
    p("Drag on the figure moves the slice, Ctrl/⌘ + scroll or a pinch zooms, Box and a drag zooms to a rectangle, a double-click fits, and [ and ] step the cut. A section's axes are drawn at the angle they really make and to one scale, so a shell of constant |Q| is a circle in any cell; Axes at their true angle off draws them at right angles, as the reciprocal viewer pages do."),
    p("Save writes SVG, PDF or PNG. In the SVG and the PDF the frame, ticks, grid and colour bar are vector and the lettering stays text; the slice is one image whose samples are placed in the slice's own grid. The PDF is set in the PDF core fonts (Helvetica, Times or Courier, whichever is nearest the font chosen) and embeds none; a character they lack is written \"?\", and the page says so. The PNG is drawn from the SVG at the dpi asked for."),
  ];
}

// ───────────────────────────── SECTION 10  NEBULA Pilot ─────────────────────

function sec10() {
  const tool = (t) => t.split(", ").flatMap((name, i) =>
    [...(i ? [run(", ", { size: 18 })] : []), run(name, { font: MONO, size: 17, color: "16213A" })]);
  const group = (name) => [run(name, { bold: true, size: 18, color: NAVY })];
  return [
    h1(10, "NEBULA Pilot"),
    lead("An AI agent docked beside every page, which reads, judges, runs and tunes the reduction with you — from the app's own checks."),

    h2("10.1", "What It Is"),
    p("NEBULA Pilot is the console's AI agent: a panel docked beside every page. Connect a local model (Ollama, LM Studio) or a cloud one (OpenAI, Gemini, Anthropic), with one API key per provider, sent to that provider only; a cloud provider shows a warning that your run data leaves your device. docs/pilot-setup.md connects a model step by step."),
    ...callout("key", "The model explains; the app measures",
      "Every number the Pilot quotes comes from the app's deterministic, unit-tested metrics and checks. The model reads and explains them; it does not compute them. Each stage's verdict, and the verdict on the whole run, are computed by the checks' rules, not graded by the model."),
    p("The panel is one chat: free questions, one-click stage reviews, and two one-click requests, Assess the run and Tune for the best result. Four switches sit by the chat box: Tools, Follow (the figure it works on stays in view), Highlights and Vision."),

    h2("10.2", "Tools"),
    p("With Tools on, a reply is an agent loop of up to twelve rounds in which the model calls 30 tools (29 with the skills off), which run against the same data the viewer pages use:"),
    ...dataTable({
      head: ["Group", "Tools"],
      widths: [1900, CONTENT_W - 1900],
      rows: [
        [group("Skills"), tool("read_skill")],
        [group("Reading"), tool("describe_dataset, current_view, measure_reciprocal_cut, measure_dpdf_cut, line_profile, bragg_peaks, consistency_details, compare_datasets, configure_settings, run_log, run_verdict")],
        [group("Before a run"), tool("ring_survey, bragg_sense")],
        [group("Assessing"), tool("assess_stage, radial_profile, texture_check, qmax_coverage, symmetry_check, grain_check, ub_check, dpdf_peaks, compare_laue_classes")],
        [group("Display"), tool("dpdf_contrast, mark_region")],
        [group("Acting"), tool("update_settings, run_pipeline, tune_pipeline, show_in_viewer, regrid_refined_ub")],
      ],
    }),
    p("read_skill reads one of the written methods a stage is judged and tuned by; mark_region marks a region in the slice views for you to look at."),

    h2("10.3", "Before a Run: Ring Survey and Bragg Sensing"),
    p("Two tools are offered only on a dataset before its run, and auto mode's preflight runs both:"),
    li([{ text: "ring_survey", font: MONO, size: 20 }, { text: " reads the raw volume's powder rings as the ring stage would find them, with nothing removed: the stage's own detection, 3D ring test, aluminium lattice fit and phase match, as a dry run. It returns the Al lattice and its lines, the phase the match names for the other rings (as a possibility, with its evidence), the rings no line explains, the shells the 3D test could not judge, and what the stage would remove and keep. The raw view draws them." }]),
    li([{ text: "bragg_sense", font: MONO, size: 20 }, { text: " reads the raw volume's Bragg peaks, with nothing punched. On six raw sections it measures the strong peaks' shapes as the punch's fit would (tilt, elongation, lobes) and the share of each peak every footprint would leave with the run's punch settings. Its rule names the punch settings the peaks ask for, which the model sets citing the numbers. On a grid too coarse for a peak's shape it judges nothing, and says why." }]),

    h2("10.4", "Apply Cards and the Changes List"),
    p("A change a reply proposes shows as a card under the answer, with Apply, Edit and Dismiss: a setting the answer names with a value, a run its changes call for, each tuning trial. Apply goes through the same checks as the Pilot's own calls. Every change, yours, the Pilot's or auto mode's, is listed in Changes above the chat with Undo, and in the report's Decisions."),
    p([{ text: "Sample facts apply on your click only.  ", bold: true }, { text: "A card for a sample fact (the punch's supercell, the modulation), the edge trim, the Laue class and the symmetry average's switches, the |Q| band or the magnetic ion shows the value and its evidence. Your click counts as you stating the value; nothing the Pilot writes can apply such a fact." }]),
    ...figure("pilot-apply-cards.jpg", "Apply cards beside the Reciprocal cleanup page on the demo volume, with the Bragg punch's highlights on the views."),

    h2("10.5", "Highlights"),
    p("Each check draws what it measured where it measured it: leftover peaks and punch holes, ring shells, unmeasured space, the background's judged |Q| band, the Bragg peaks' footprints, the UB check's shift arrows, the ΔPDF features (+ red, − blue). A \"Now examining\" bar above the views names the step, links to it in the chat and holds the legend. The Highlights switch hides them. They clear when a run recomputes their stage, and cost no tokens."),

    h2("10.6", "Auto Mode"),
    p("Run auto analysis follows a fixed plan: a preflight of the raw volume, a run of what is missing or stale, each stage's checks, then a report. The app runs the checks and moves on by their verdicts. The model is asked only to fix a stage that needs attention (two tries at most) and to write the report; a fix that made its check worse is put back. Before the run, auto mode sets the punch settings the Bragg sensing recommends, and puts them back if the punch's check is worse with them than with the defaults. A sample fact pauses the run, before the stage it affects, for your click or Skip."),
    p("The Auto panel shows the Now line (what the run is doing), the activity log (one row a step, details on a click), the plan, the time worked and the tokens. Its limits are 30 minutes of working time (time waiting for you not counted), 12 model replies, $2 on Claude, and 16,000 output tokens a reply where the server sets no cap. Pause, Resume and Stop are always there; Stop ends the run with a report the app writes from what was checked, at no model cost. Undo auto changes puts the run's changes back."),
    ...figure("pilot-auto-done.jpg", "The Auto panel after a run on the demo volume: the plan with each stage's state, and the activity log."),

    h2("10.7", "Context Meter"),
    p("\"Context 62%\" by the chat box says how much of the model's window the next question takes, with room for the reply: neutral below 70 %, amber to 90 %, red above. From amber it offers Summarize and continue (the app's own summary of the earlier turns, with no model call and no measured numbers) or Start fresh. The chat says when earlier turns are no longer sent. The meter is hidden during an auto run, whose panel counts its tokens."),

    h2("10.8", "What the Pilot Will Not Do"),
    li([{ text: "Decide facts about your sample.  ", bold: true }, { text: "The modulation, the punch cell and the edge trim change only when your latest message names them or you click Apply on their card. The magnetic ion, the |Q| band and the symmetry average's settings, the Laue class above all, the model cannot change at all: it may suggest a class, with compare_laue_classes as its evidence." }]),
    li([{ text: "Answer without evidence.  ", bold: true }, { text: "Each verdict in an answer needs the tool that measures it, run in the same reply, and every number must come from a tool result. An answer that fails goes back to the model once; what still fails is noted under the reply." }]),
    li([{ text: "Change the ring removal on one cut.  ", bold: true }, { text: "A ring setting changes only on the 3D ring verdict: a bump on a single cut can be the crystal's own scattering." }]),
    li([{ text: "Touch your results while tuning.  ", bold: true }, { text: "Each tuning trial runs in its own folder, and the model proposes settings only from a checked catalog." }]),
    li([{ text: "Run two things at once.  ", bold: true }, { text: "Neither a run nor a tuning run starts while another is going, and Stop cancels the one the model started." }]),
    p("How the agent is tested, on scenarios with known answers and on synthetic volumes with a planted truth, and its results per model, are in docs/evals.md."),
  ];
}

// ───────────────────────────── SECTION 11  Examples ──────────────────────────

function sec11() {
  return [
    h1(11, "Worked Examples"),
    h2("11.1", "Quick Inspection of a New Dataset"),
    ...code(`import nebula3d
from nebula3d.visualization import plot_overview

vol = nebula3d.load("path/to/sample.nxs")
fig = plot_overview(vol, log_scale=True)
fig.savefig("overview.png", dpi=120)`, "python"),
    h2("11.2", "Locating and Profiling a Powder Ring"),
    ...code(`from nebula3d.visualization import plot_radial_profile, plot_azimuthal_map
import matplotlib.pyplot as plt

# Identify ring positions
fig, ax = plt.subplots()
plot_radial_profile(vol, ax=ax, mark_q=[2.69, 4.39, 5.07])

# Check the azimuthal texture T(phi)
plot_azimuthal_map(vol, q_center=2.69, q_width=0.05)`, "python"),
    h2("11.3", "Checking Bragg Punch Quality"),
    ...code(`import nebula3d
from nebula3d.visualization import plot_slice
import matplotlib.pyplot as plt

punched = nebula3d.load("data/processed/..._braggpunched.h5")
fig, axes = plt.subplots(1, 2, figsize=(12, 5))

# Integer-H: Bragg holes should be punched
plot_slice(punched, "kl", value=0.0, ax=axes[0],
           log_scale=True, title="H=0 (integer)")

# Fractional-H: diffuse should be preserved
plot_slice(punched, "kl", value=0.3333, interp=True, ax=axes[1],
           log_scale=True, title="H=1/3 (fractional)")
fig.savefig("bragg_check.png", dpi=110)`, "python"),
    h2("11.4", "Computing and Displaying the 3D-ΔPDF"),
    ...code(`import nebula3d
from nebula3d.analysis import compute_delta_pdf
from nebula3d.io import save_delta_pdf
import matplotlib.pyplot as plt

vol = nebula3d.load("data/processed/..._backfilled_flattened.h5")
dpdf = compute_delta_pdf(vol, apodization="gaussian", gaussian_sigma=0.4)
save_delta_pdf("output_delta_pdf.h5", dpdf.data,
               dpdf.x_axis, dpdf.y_axis, dpdf.z_axis,
               ub_matrix=vol.ub_matrix)

# Plot the central x-y section (z = 0); for an orthogonal cell
hk0 = dpdf.slice_hk0()
vmax = abs(hk0).max()
fig, ax = plt.subplots(figsize=(7, 6))
im = ax.imshow(hk0.T, origin="lower",
               extent=[dpdf.x_axis[0], dpdf.x_axis[-1],
                       dpdf.y_axis[0], dpdf.y_axis[-1]],
               cmap="RdBu_r", vmin=-vmax, vmax=vmax)
ax.set_xlabel("x_H (A)"); ax.set_ylabel("y_K (A)")
fig.colorbar(im, ax=ax, label="delta-rho (arb.)")
fig.savefig("delta_pdf_hk0.png", dpi=150)`, "python"),
    h2("11.5", "Symmetrizing a Volume and Running the Pipeline"),
    p("For an unsymmetrized volume: compare the Laue classes, declare the one you decide on, and run the whole pipeline with the symmetry average on."),
    ...code(`from nebula3d.pipeline import (
    PipelineParams, SymmetryAverageParams, load_input, run_pipeline,
)
from nebula3d.analysis.laue_compare import compare_laue_classes

raw = "data/raw/your_volume.nxs"

# 1. The evidence: every class the cell allows, compared by R_int
result = compare_laue_classes(load_input(raw, PipelineParams()))
print(result.suggestion, "-", result.reason)

# 2. Declare the class (yours to decide) and run
p = PipelineParams(
    symmetry_average_enabled=True,
    symmetry_average=SymmetryAverageParams(laue="mmm"),
)
paths = run_pipeline(raw, p, proc_dir="data/processed")
print(paths.symmetrized, paths.delta_pdf)`, "python"),
  ];
}

// ───────────────────────────── SECTION 12  Testing ──────────────────────────

function sec12() {
  return [
    h1(12, "Testing"),
    h2("12.1", "Running the Test Suite"),
    ...code(`# Full suite
PYTHONPATH=src python3 -m pytest

# Lint (ruff)
python3 -m ruff check src/ tests/

# Type check (mypy)
python3 -m mypy src/nebula3d --ignore-missing-imports --python-version 3.12`, "bash"),
    p("make check runs the three together; make check-web runs the console's lint, unit tests and builds."),
    h2("12.2", "Key Regression Tests"),
    ...dataTable({
      head: ["Test", "What it verifies"],
      widths: [3700, CONTENT_W - 3700], mono: [0],
      rows: [
        ["test_delta_pdf_centring_positive_peak", "FFT centring: a positive cosine input gives a positive real-space peak."],
        ["tests/test_symmetry_average.py", "The symmetry average, bit for bit (values and mask) against the NeXus Viewer's own code on the same inputs; invariance under every operation; the refusals."],
        ["tests/test_demo.py", "The demo volume through the whole pipeline: the signs of the 3D-ΔPDF at the neighbour vectors."],
        ["Ring subtraction (synthetic)", "A known Gaussian ring on a flat background is cleanly subtracted."],
        ["Bragg punch / search modes", "Masks match the expected punch radii and guard conditions."],
      ],
    }),
  ];
}

// ───────────────────────────── SECTION 13  Troubleshooting ──────────────────

function sec13() {
  const issue = (symptom, cause, fix) => [
    p([{ text: "Symptom.  ", bold: true, color: NAVY }, { text: symptom }], { after: 50 }),
    p([{ text: "Cause.  ", bold: true, color: NAVY }, { text: cause }], { after: 50 }),
    p([{ text: "Fix.  ", bold: true, color: NAVY }, { text: fix }], { after: 150 }),
  ];
  return [
    h1(13, "Known Limitations and Troubleshooting"),
    h2("13.1", "Near-Origin Spike"),
    ...issue(
      "A very strong feature at r < ~3 Å that dominates the colour scale.",
      "Residual high-|Q| Bragg leakage, discontinuities at punch-hole boundaries, and the direct-beam punch.",
      "Set colour scales from the p99 of |Δρ| at r > 3 Å — the default in all viewer scripts."),
    h2("13.2", "Axis Cross in ΔPDF"),
    ...issue(
      "A bright cross along the y_K = 0 and z_L = 0 axes in the real-space map.",
      "A residual separable diffuse envelope (see Section 4.6.3).",
      "Keep the background correction on (stage 4, the default). If floors still rise with |Q|, add its Q² term (Q2=1, flatten.q2_term) and set the sample's magnetic ion if it has one."),
    h2("13.3", "Rings Left, or Not Removed"),
    ...issue(
      "A ring pattern still visible after ring removal.",
      "The stage subtracts only the shells its 3D test confirms. A weak ring under the detection's 6σ floor goes undetected; on a grid too coarse (less than one voxel across 0.16 Å⁻¹) the log line ends on a ⚠ notice naming the candidates it could not confirm. Known limit: a weak ring beside a strong one can be subtracted at more than its amplitude.",
      "Use a finer grid."),
    h2("13.4", "Search Mode Punching Diffuse Structure"),
    ...issue(
      "Satellites or structured diffuse off the lattice are partially masked.",
      "The search punches sharp peaks off the lattice; nothing is protected by default.",
      "Declare the sample's modulation (PipelineParams.modulation, or the Configure page). With the scripts, add SEARCH_EXCLUDE_H_FRACTIONS=0.3333,0.6667."),
    h2("13.5", "Grid Too Coarse for the Punch"),
    ...issue(
      "The punch's done line ends on a ⚠ notice: \"grid too coarse for the Bragg punch's node test\".",
      "The node test reads each node's background in a shell that needs 8 measured voxels: a voxel of about 0.143 Å⁻¹ or less at the default radii. Nodes it cannot judge are left to the search pass, and Bragg peaks the search cannot see may remain.",
      "Use a finer grid."),
    h2("13.6", "The 3D-ΔPDF Stage Refuses the Volume"),
    li([{ text: "Origin.  ", bold: true }, { text: "The transform needs Q = 0 on each axis's centre voxel. Re-bin the volume with a bin centred at 0 on each axis (an odd number of bins), or crop an axis that runs further on one side symmetric about 0 (crop_hkl)." }]),
    li([{ text: "Coverage.  ", bold: true }, { text: "Where a gap in the coverage runs through Q = 0 and out to the box edge, the window, shrunk to the measured coverage, has no room left and the transform stops with a WindowSupportError. The symmetry average (stage 0) fills most such gaps." }]),
    h2("13.7", "Rank-1 SVD Failure in the Legacy Ring Model"),
    ...issue(
      "rank1_variance < 0.90 after fitting the legacy factored model (PatchedRingModel).",
      "Different rings have significantly different azimuthal textures; the shared T(φ) model is insufficient.",
      "Use the default pooled model, which assumes no shared texture."),
    h2("13.8", "Data Size"),
    p("The in-browser console stores volumes in float32 and holds up to about 80 M voxels in a desktop browser and about 5 M on a phone or tablet; when a volume or a run is too large it says so and gives the commands for the native mode, which has no size limit. The demo volume (161³, 4.2 M voxels) runs the full chain in about 5 s in the browser on an Apple-silicon Mac."),
    h2("13.9", "Known Gaps"),
    li("The reciprocal-space viewer pages draw a*, b*, c* at 90° on non-orthogonal cells; Figure production and the real-space views draw sections at their true angle."),
    li("The Laue comparison's rule constants are provisional (Section 4.1.3), and twinning can make a lower symmetry look higher."),
  ];
}

// ───────────────────────────── SECTION 14  Glossary ─────────────────────────

function sec14() {
  const terms = [
    ["Apodization", "A window applied to I(Q) before the FFT to suppress termination ripples (Hann, Gaussian)."],
    ["Backfill", "Replacement of masked (punched) voxels with estimated background intensities."],
    ["Background correction", "The flatten stage: the isotropic radial background subtracted."],
    ["Bragg peaks", "Sharp peaks at integer (and satellite) reciprocal-lattice nodes encoding the average structure."],
    ["Centrosymmetric", "Having inversion symmetry I(Q) = I(−Q); ensures the Fourier transform is real."],
    ["Diffuse scattering", "Broad, continuous intensity encoding disorder, short-range order, and dynamics."],
    ["Fractional HKL", "Reciprocal-lattice coordinates in units of a*, b*, c*; integers are Bragg positions."],
    ["Hann window", "A cosine-squared taper that smoothly suppresses the signal to zero at the Q boundary."],
    ["HKL grid", "The lines of integer h, k, l drawn on a reciprocal-space view."],
    ["HKLVolume", "The central data structure: 3D array plus axes, mask, σ, UB matrix, and instrument label."],
    ["Laue class", "Crystal point-group symmetry class (mmm, m−3m, 4/mmm…) determining equivalent Q positions."],
    ["Modulation", "A sample's declared satellites, which the punch's search leaves alone."],
    ["NEBULA Pilot", "The console's AI agent."],
    ["MAD", "Median Absolute Deviation; a robust spread measure, median(|x − median(x)|)."],
    ["Powder ring", "An azimuthally smooth band at fixed |Q| from polycrystalline material in the beam."],
    ["Punch", "To mask and remove a Bragg peak by setting a region of voxels invalid."],
    ["Q", "Cartesian momentum transfer (Å⁻¹); Q = UB·[h,k,l]ᵀ, |Q| = 2π/d (physics convention)."],
    ["R_int", "Agreement factor of symmetry-equivalent voxels, Σ|I − ⟨I⟩| / Σ|I|."],
    ["SNIP", "Sensitive Nonlinear Iterative Peak clipping; a morphological 1D baseline method."],
    ["Symmetry average", "Stage 0: each voxel takes the mean of its measured symmetry equivalents."],
    ["UB matrix", "Orientation (U) × metric (B) matrix; Q = UB·[h, k, l]ᵀ."],
    ["3D-ΔPDF", "Three-dimensional difference pair distribution function; the FT of diffuse scattering."],
  ];
  return [
    h1(14, "Glossary"),
    ...dataTable({
      head: ["Term", "Definition"],
      widths: [2500, CONTENT_W - 2500],
      rows: terms.map(t => [[run(t[0], { bold: true, size: 18, color: NAVY })], t[1]]),
    }),
  ];
}

// ───────────────────────────── SECTION 15  References ───────────────────────

function sec15() {
  const refs = [
    ['T. Weber and A. Simonov, "The three-dimensional pair distribution function analysis of disordered single crystals: basic concepts," Z. Kristallogr. 227, 238–247 (2012). DOI: 10.1524/zkri.2012.1504.'],
    ['A. Simonov, T. Weber, and W. Steurer, "Experimental uncertainties of three-dimensional pair distribution function investigations exemplified on the diffuse scattering from a tris-tert-butyl-1,3,5-benzene tricarboxamide single crystal," J. Appl. Cryst. 47, 2011–2018 (2014). DOI: 10.1107/S1600576714023668.'],
    ['A. Chambolle and T. Pock, "A First-Order Primal–Dual Algorithm for Convex Problems with Applications to Imaging," J. Math. Imaging Vision 40, 120–145 (2011). DOI: 10.1007/s10851-010-0251-1.'],
    ['M. Bertalmío, G. Sapiro, V. Caselles, and C. Ballester, "Image inpainting," Proc. ACM SIGGRAPH, 417–424 (2000). DOI: 10.1145/344779.344972.'],
    ['M. Bertero and P. Boccacci, Introduction to Inverse Problems in Imaging, IOP Publishing, Bristol (1998). ISBN: 978-0750304351.'],
    ['Mantid Project, "Mantid — Manipulation and Analysis Toolkit for Instrument Data," (2013–present). www.mantidproject.org.'],
    ['C. G. Ryan, E. Clayton, W. L. Griffin, S. H. Sie, and D. R. Cousens, "SNIP, a statistics-sensitive background treatment for the quantitative analysis of PIXE spectra in geoscience applications," Nucl. Instrum. Methods B 34, 396–402 (1988). DOI: 10.1016/0168-583X(88)90063-8.'],
    ['M. Kobas, T. Weber, and W. Steurer, "Structural disorder in the decagonal Al–Co–Ni. I. Patterson analysis of diffuse x-ray scattering data," Phys. Rev. B 71, 224205 (2005). DOI: 10.1103/PhysRevB.71.224205.'],
    ['A. Simonov, T. Weber, and W. Steurer, "Yell: a computer program for diffuse scattering analysis via three-dimensional delta pair distribution function refinement," J. Appl. Cryst. 47, 1146–1152 (2014). DOI: 10.1107/S1600576714008668.'],
  ];
  const W = 760;
  return [
    h1(15, "References"),
    new Table({
      width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: [W, CONTENT_W - W],
      rows: refs.map((r, i) => new TableRow({ children: [
        new TableCell({ width: { size: W, type: WidthType.DXA }, borders: { top: NB, bottom: NB, left: NB, right: NB },
          margins: { top: 60, bottom: 60, left: 0, right: 120 },
          children: [new Paragraph({ children: [run(`[${i + 1}]`, { bold: true, color: GOLD, size: 19 })] })] }),
        new TableCell({ width: { size: CONTENT_W - W, type: WidthType.DXA },
          borders: { top: NB, left: NB, right: NB, bottom: { style: BorderStyle.SINGLE, size: 2, color: RULE } },
          margins: { top: 60, bottom: 80, left: 0, right: 0 },
          children: [new Paragraph({ spacing: { line: 268, lineRule: "auto" }, children: [run(r[0], { size: 18 })] })] }),
      ] })),
    }),
  ];
}

// ═══════════════════════════════════════════════════════════════════════════
//  ASSEMBLE
// ═══════════════════════════════════════════════════════════════════════════

const doc = new Document({
  creator: "Tsung-Han Yang",
  title: "nebula3d — User & Reference Manual",
  description: "3D diffuse scattering analysis toolkit manual",
  numbering: {
    config: [{
      reference: "bul",
      levels: [
        { level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT,
          style: { run: { color: BLUE }, paragraph: { indent: { left: 580, hanging: 290 } } } },
        { level: 1, format: LevelFormat.BULLET, text: "–", alignment: AlignmentType.LEFT,
          style: { run: { color: STEEL }, paragraph: { indent: { left: 1080, hanging: 290 } } } },
      ],
    }],
  },
  styles: {
    default: { document: { run: { font: SANS, size: 21, color: INK }, paragraph: { spacing: { line: 278, lineRule: "auto" } } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 38, bold: true, font: SANS, color: NAVY },
        paragraph: { spacing: { before: 240, after: 200 },
          border: { bottom: { style: BorderStyle.SINGLE, size: 10, color: STEEL, space: 6 } },
          outlineLevel: 0, keepNext: true } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 28, bold: true, font: SANS, color: BLUE },
        paragraph: { spacing: { before: 320, after: 120 }, outlineLevel: 1, keepNext: true } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 23, bold: true, italic: true, font: SANS, color: STEEL },
        paragraph: { spacing: { before: 220, after: 80 }, outlineLevel: 2, keepNext: true } },
    ],
  },
  sections: [{
    properties: {
      titlePage: true,
      page: {
        size: { width: PAGE_W, height: PAGE_H },
        margin: { top: MT, right: MX, bottom: MB, left: MX, header: 680, footer: 540 },
      },
    },
    headers: { default: pageHeader(), first: emptyHeader },
    footers: { default: pageFooter(), first: emptyFooter },
    children: [
      ...cover(),
      ...toc(),
      ...sec1(), ...sec2(), ...sec3(), ...sec4(), ...sec5(), ...sec6(), ...sec7(),
      ...sec8(), ...sec9(), ...sec10(), ...sec11(), ...sec12(), ...sec13(),
      ...sec14(), ...sec15(),
    ],
  }],
});

const outPath = path.join(__dirname, "nebula3d_manual.docx");
Packer.toBuffer(doc).then(buffer => {
  fs.writeFileSync(outPath, buffer);
  console.log(`Written: ${outPath}  (${(buffer.length / 1024).toFixed(0)} KB)`);
});
