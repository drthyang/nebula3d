// The report as a self-contained HTML page (inline styles and images; prints
// to PDF from the browser) and as Markdown (images inline as data URLs).  Both
// are pure: every piece of text is escaped, and only PNG data URLs are taken
// as images.
//
// Both open on what a reader needs first: the goal and each check's verdict
// and numbers, the limitations that bear on them, the model's summary and the
// figures. The provenance — each check's criterion and measures, the dataset,
// the tuning trials, the agent's steps, the settings and the standing notes —
// follows in one "Details and provenance" section: collapsed on the page (it
// prints open, from the console's Print / PDF or the browser's own), in full
// in the Markdown, so the report still says how to reproduce it.

import { parseBlocks, type Block, type Inline } from "../markdown";
import { tidyNumbers } from "../numberText";
import { WORDS } from "../verdicts";
import { STANDING_CAVEATS, type Report, type ReportCheck, type Verdict } from "./report";

/** The report's caveats that bear on this run, and the notes every report carries. */
const caveatsOf = (r: Report): { limits: string[]; standing: string[] } => ({
  limits: r.caveats.filter((c) => !STANDING_CAVEATS.includes(c)),
  standing: r.caveats.filter((c) => STANDING_CAVEATS.includes(c)),
});

export const DETAILS_TITLE = "Details and provenance";
// The decisions on the Apply cards (apply/decisions.ts): what you applied, edited, dismissed and undid.
export const DECISIONS_TITLE = "Decisions";
// An auto run's plan, facts, limit and use (auto/report.ts).
export const AUTO_TITLE = "Auto run";
// The problems an auto run's checks found, computed (auto/problems.ts): never the model's words.
export const PROBLEMS_HEADING = "Problems the checks found";
const PROBLEMS_NOTE = "Computed from the checks' verdicts, not from the model's words.";

/** An auto run's lines after its plan: how it ended, the limit, the facts and held changes, the use. */
const autoLines = (a: NonNullable<Report["auto"]>): string[] => [
  a.ended,
  ...(a.limit ? [a.limit] : []),
  ...a.facts.map((f) => `Asked: ${f.fact} (${f.answer}).`),
  ...a.held.map((h) => `${h}.`),
  [a.replies, a.tokens, a.cost, a.time].filter(Boolean).join(" · "),
];

const esc = (s: string): string =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");

const isPng = (url: string): boolean => /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(url);


const when = (iso: string): string => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
};

// ---------------------------------------------------------------- Markdown

const mdCell = (s: string): string => s.replace(/\|/g, "\\|").replace(/\n/g, " ");

function mdTable(head: string[], rows: string[][]): string {
  return [
    `| ${head.map(mdCell).join(" | ")} |`,
    `| ${head.map(() => "---").join(" | ")} |`,
    ...rows.map((r) => `| ${r.map(mdCell).join(" | ")} |`),
  ].join("\n");
}

export function reportMarkdown(r: Report): string {
  const out: string[] = [];
  out.push(`# ${r.title}`, "");
  out.push(`*${r.kind} · ${when(r.created)} · ${r.model.provider}, ${r.model.model} (${r.model.local ? "local" : "cloud"})*`, "");
  if (r.question) out.push(`> ${r.question.replace(/\n/g, " ")}`, "");

  const { limits, standing } = caveatsOf(r);
  out.push("## Quality checks", "");
  out.push(`**Goal: ${r.achieved.text}.** *Computed from the checks below, not from the model's words.*`, "");
  out.push(mdTable(["Check", "Verdict", "Numbers"], r.checks.map((c) => [c.title, WORDS.label[c.verdict], c.headline])), "");

  if (limits.length) out.push("## Limitations", "", ...limits.map((c) => `- ${c}`), "");

  if (r.auto?.problems) out.push(`## ${PROBLEMS_HEADING}`, "", `*${PROBLEMS_NOTE}*`, "", ...r.auto.problems.map((l) => `- ${l}`), "");
  if (r.auto) {
    out.push(`## ${AUTO_TITLE}`, "", mdTable(["Step", "Outcome", "Evidence"], r.auto.plan.map((p) => [p.row, p.outcome, p.evidence])), "");
    out.push(...autoLines(r.auto).map((l) => `- ${l}`), "");
  }

  // Float noise the model copied reads rounded here too, as the page shows it (numberText.ts).
  if (r.narrative) out.push("## The model's summary", "", "*Written by the model; the numbers above are measured.*", "", tidyNumbers(r.narrative), "");

  if (r.figures.length) {
    out.push("## Figures", "");
    for (const f of r.figures) if (isPng(f.dataUrl)) out.push(`**${f.title}.** ${f.caption}`, "", `![${f.title}](${f.dataUrl})`, "");
  }

  out.push(`## ${DETAILS_TITLE}`, "");
  out.push("### The checks in detail", "");
  for (const c of r.checks) {
    out.push(`#### ${c.title} — ${WORDS.label[c.verdict]}`, "");
    if (c.criterion) out.push(`*Judged by:* ${c.criterion}`, "");
    out.push(mdTable(["Measure", "Value"], c.details), "");
  }

  out.push("### Dataset", "");
  out.push(mdTable(["", ""], datasetRows(r)), "");

  if (r.tuning?.length) {
    out.push("### Tuning", "");
    for (const t of r.tuning) {
      out.push(`#### ${t.stage}`, "");
      out.push(mdTable(["Trial", "Changes", "Numbers", "Chosen"], t.trials.map((x) => [`#${x.n}`, x.changes, x.headline, x.chosen ? "✓" : ""])), "");
      if (t.why) out.push(`*Why:* ${t.why}`, "");
    }
  }

  if (r.steps.length) {
    out.push("### What the agent did", "");
    out.push(mdTable(["Tool", "Result"], r.steps.map((s) => [s.tool, (s.ok ? "" : "failed: ") + s.summary])), "");
  }

  if (r.decisions?.length) {
    out.push(`### ${DECISIONS_TITLE}`, "");
    out.push(mdTable(["Time", "By", "Decision"], r.decisions.map((d) => [d.time, d.by, d.decision])), "");
  }

  out.push("### Settings used", "");
  for (const s of r.settings) out.push(`#### ${s.stage}`, "", s.note ?? mdTable(["Setting", "Value"], s.values), "");
  if (r.sampleFacts.length) out.push("#### Sample facts (set by the user)", "", mdTable(["Setting", "Value"], r.sampleFacts), "");

  if (standing.length) out.push("### Notes", "", ...standing.map((c) => `- ${c}`), "");
  out.push("---", "", "*Generated by NEBULA3D's NEBULA Pilot. Tables and figures come from nebula3d's deterministic metrics.*", "");
  return out.join("\n");
}

const datasetRows = (r: Report): [string, string][] =>
  [
    ["Dataset", r.dataset.label],
    ["Raw file", r.dataset.rawName],
    ["Temperature", r.dataset.temperature ?? "–"],
    ["Reciprocal grid", r.dataset.grid ?? "–"],
    ["Ranges", r.dataset.ranges ?? "–"],
    ["Unit cell", r.dataset.cell ?? "–"],
    ["3D-ΔPDF grid", r.dataset.dpdfGrid ?? "–"],
    ["Stage outputs", r.dataset.stages.join(", ") || "–"],
  ] as [string, string][];

// ---------------------------------------------------------------- HTML

function inlineHtml(nodes: Inline[]): string {
  return nodes
    .map((n) => {
      switch (n.type) {
        case "text":
          return esc(n.value);
        case "strong":
          return `<strong>${inlineHtml(n.children)}</strong>`;
        case "em":
          return `<em>${inlineHtml(n.children)}</em>`;
        case "code":
          return `<code>${esc(n.value)}</code>`;
        case "link":
          return /^https?:\/\//.test(n.href) ? `<a href="${esc(n.href)}">${inlineHtml(n.children)}</a>` : inlineHtml(n.children);
      }
    })
    .join("");
}

function blocksHtml(blocks: Block[]): string {
  return blocks
    .map((b) => {
      switch (b.type) {
        case "heading":
          return `<h4>${inlineHtml(b.inline)}</h4>`;
        case "paragraph":
          return `<p>${inlineHtml(b.inline)}</p>`;
        case "code":
          return `<pre>${esc(b.value)}</pre>`;
        case "list": {
          // An item's sub-list inside it; an ordered list from its own first number.
          const tag = b.ordered ? "ol" : "ul";
          const start = b.ordered && b.start !== undefined ? ` start="${b.start}"` : "";
          const items = b.items.map((it, i) => {
            const sub = b.nested?.[i];
            return `<li>${inlineHtml(it)}${sub ? blocksHtml([sub]) : ""}</li>`;
          });
          return `<${tag}${start}>${items.join("")}</${tag}>`;
        }
        case "table":
          return `<table><thead><tr>${b.header.map((h) => `<th>${inlineHtml(h)}</th>`).join("")}</tr></thead><tbody>${b.rows
            .map((row) => `<tr>${row.map((c) => `<td>${inlineHtml(c)}</td>`).join("")}</tr>`)
            .join("")}</tbody></table>`;
        case "blockquote":
          return `<blockquote>${inlineHtml(b.inline)}</blockquote>`;
        case "hr":
          return "<hr>";
      }
    })
    .join("\n");
}

const table = (rows: [string, string][], head?: [string, string]): string =>
  `<table class="kv">${head ? `<thead><tr><th>${esc(head[0])}</th><th>${esc(head[1])}</th></tr></thead>` : ""}<tbody>${rows
    .map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`)
    .join("")}</tbody></table>`;

const chip = (v: Verdict): string => `<span class="chip ${v}">${esc(WORDS.label[v])}</span>`;

const checkCard = (c: ReportCheck): string =>
  `<div class="card check"><div class="card-head"><h3>${esc(c.title)}</h3>${chip(c.verdict)}</div><p class="headline">${esc(c.headline)}</p></div>`;

const checkSection = (c: ReportCheck): string =>
  `<section class="check-detail"><div class="card-head"><h3>${esc(c.title)}</h3>${chip(c.verdict)}</div>` +
  (c.criterion ? `<p class="goal"><span>Judged by</span> ${esc(c.criterion)}</p>` : "") +
  table(c.details, ["Measure", "Value"]) +
  "</section>";

const STYLE = `
:root { --ink:#1b2230; --muted:#5d6678; --line:#e2e6ee; --paper:#ffffff; --tint:#f5f7fb; --accent:#3d74e0;
  --pass:#17865d; --pass-bg:#e5f5ee; --att:#b26a00; --att-bg:#fdf1de; --info:#5d6678; --info-bg:#eef1f6; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--tint); color: var(--ink);
  font: 14px/1.55 Inter, "Segoe UI", system-ui, -apple-system, Helvetica, Arial, sans-serif; }
.page { max-width: 980px; margin: 0 auto; padding: 40px 36px 56px; background: var(--paper); }
.brand { display: flex; align-items: center; gap: 10px; color: var(--accent); font-weight: 650; letter-spacing: .08em;
  font-size: 11px; text-transform: uppercase; }
.brand i { width: 9px; height: 9px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 0 4px #3d74e022; }
h1 { font-size: 26px; line-height: 1.25; margin: 10px 0 6px; letter-spacing: -.01em; }
.meta { color: var(--muted); font-size: 13px; margin: 0 0 18px; }
.meta b { color: var(--ink); font-weight: 600; }
.request { border-left: 3px solid var(--accent); background: var(--tint); padding: 10px 14px; border-radius: 0 8px 8px 0;
  margin: 0 0 26px; color: #2b3445; }
h2 { font-size: 17px; margin: 34px 0 12px; padding-bottom: 6px; border-bottom: 1px solid var(--line); }
h3 { font-size: 14.5px; margin: 0; }
h4 { font-size: 14px; margin: 14px 0 6px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; }
.card { border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; background: var(--paper); }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 6px; }
.headline { margin: 0; color: #2b3445; font-variant-numeric: tabular-nums; font-size: 13px; }
.chip { font-size: 11px; font-weight: 650; border-radius: 999px; padding: 2px 9px; white-space: nowrap; }
.chip.pass { color: var(--pass); background: var(--pass-bg); }
.chip.attention { color: var(--att); background: var(--att-bg); }
.chip.info { color: var(--info); background: var(--info-bg); }
.check-detail { margin: 0 0 18px; break-inside: avoid; }
.goal { color: var(--muted); font-size: 12.5px; margin: 4px 0 8px; }
.goal span { display: inline-block; font-size: 10.5px; font-weight: 700; letter-spacing: .06em; text-transform: uppercase;
  color: var(--accent); margin-right: 4px; }
table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; margin: 4px 0 6px; }
th, td { text-align: left; padding: 6px 9px; border-bottom: 1px solid var(--line); vertical-align: top; }
thead th { font-size: 11px; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); font-weight: 650; }
table.kv th[scope=row] { width: 38%; color: var(--muted); font-weight: 500; }
tbody tr:nth-child(even) td, tbody tr:nth-child(even) th[scope=row] { background: #fafbfd; }
.figures { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 14px; }
figure { margin: 0; break-inside: avoid; }
figure img { width: 100%; border-radius: 8px; border: 1px solid var(--line); background: #0d1117; display: block; }
figcaption { font-size: 12px; color: var(--muted); margin-top: 5px; }
figcaption b { color: var(--ink); }
.why { color: var(--muted); font-size: 12.5px; margin: 2px 0 14px; }
.narrative { border: 1px solid var(--line); border-radius: 10px; padding: 4px 16px; }
.note { color: var(--muted); font-size: 12px; font-style: italic; }
ul.caveats li { margin: 4px 0; }
pre { background: var(--tint); padding: 8px 10px; border-radius: 6px; overflow-x: auto; }
code { background: var(--tint); padding: 1px 4px; border-radius: 4px; font-size: 12.5px; }
footer { margin-top: 40px; padding-top: 12px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
ul.limits li { margin: 4px 0; }
details.provenance { margin-top: 34px; border-top: 1px solid var(--line); padding-top: 10px; }
details.provenance > summary { cursor: pointer; font-size: 17px; font-weight: 650; padding: 4px 0; }
details.provenance > summary span { color: var(--muted); font-size: 12.5px; font-weight: 400; margin-left: 6px; }
details.provenance h3.sub { font-size: 15px; margin: 26px 0 10px; padding-bottom: 4px; border-bottom: 1px solid var(--line); }
@media print { body { background: #fff; } .page { padding: 0; max-width: none; } h2 { break-after: avoid; }
  /* The printed report is the whole report: the provenance prints open from the browser's own
     Print too (Chrome/Edge 131+, Safari 18.4+, Firefox 143+; the console's Print / PDF opens it). */
  details.provenance::details-content { content-visibility: visible; }
  details.provenance > summary { list-style: none; } }
`;

export function reportHtml(r: Report): string {
  const figures = r.figures.filter((f) => isPng(f.dataUrl));
  const parts: string[] = [];
  parts.push(`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">`);
  parts.push(`<title>${esc(r.title)}</title><style>${STYLE}</style></head><body><main class="page">`);
  parts.push(`<div class="brand"><i></i>NEBULA3D · NEBULA Pilot report</div>`);
  parts.push(`<h1>${esc(r.dataset.label)}</h1>`);
  parts.push(
    `<p class="meta"><b>${esc(r.kind)}</b> · ${esc(when(r.created))} · ${esc(r.model.provider)}, <b>${esc(r.model.model)}</b> (${r.model.local ? "local" : "cloud"})</p>`,
  );
  if (r.question) parts.push(`<div class="request">${esc(r.question)}</div>`);

  const { limits, standing } = caveatsOf(r);
  parts.push(
    `<h2>Quality checks</h2><p class="achieved"><b>Goal: ${esc(r.achieved.text)}.</b> <span class="note">Computed from the checks below, not from the model's words.</span></p><div class="grid">${r.checks.map(checkCard).join("")}</div>`,
  );

  if (limits.length) parts.push(`<h2>Limitations</h2><ul class="limits">${limits.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`);
  if (r.auto?.problems) {
    parts.push(`<h2>${esc(PROBLEMS_HEADING)}</h2><p class="note">${esc(PROBLEMS_NOTE)}</p><ul class="limits">${r.auto.problems.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`);
  }
  if (r.auto) {
    parts.push(
      `<h2>${esc(AUTO_TITLE)}</h2><table><thead><tr><th>Step</th><th>Outcome</th><th>Evidence</th></tr></thead><tbody>${r.auto.plan
        .map((p) => `<tr><td>${esc(p.row)}</td><td>${esc(p.outcome)}</td><td>${esc(p.evidence)}</td></tr>`)
        .join("")}</tbody></table><ul class="limits">${autoLines(r.auto).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`,
    );
  }

  if (r.narrative) {
    parts.push(`<h2>The model's summary</h2><p class="note">Written by the model; the numbers above are measured.</p>`);
    parts.push(`<div class="narrative">${blocksHtml(parseBlocks(r.narrative))}</div>`);
  }

  if (figures.length) {
    parts.push(
      `<h2>Figures</h2><div class="figures">${figures
        .map((f) => `<figure><img src="${f.dataUrl}" alt="${esc(f.title)}"><figcaption><b>${esc(f.title)}.</b> ${esc(f.caption)}</figcaption></figure>`)
        .join("")}</div>`,
    );
  }

  // The provenance, collapsed: each check's criterion and measures, the
  // dataset, the tuning trials, the agent's steps, the settings, the notes.
  parts.push(
    `<details class="provenance"><summary>${esc(DETAILS_TITLE)}<span>each check's criterion and measures, the dataset, ${r.tuning?.length ? "the tuning trials, " : ""}the agent's steps and the settings used</span></summary>`,
  );
  parts.push(`<h3 class="sub">The checks in detail</h3>${r.checks.map(checkSection).join("")}`);
  parts.push(`<h3 class="sub">Dataset</h3>${table(datasetRows(r))}`);

  if (r.tuning?.length) {
    parts.push(`<h3 class="sub">Tuning</h3>`);
    for (const t of r.tuning) {
      parts.push(`<h4>${esc(t.stage)}</h4><table><thead><tr><th>Trial</th><th>Changes</th><th>Numbers</th><th>Chosen</th></tr></thead><tbody>`);
      parts.push(t.trials.map((x) => `<tr><td>#${x.n}</td><td>${esc(x.changes)}</td><td>${esc(x.headline)}</td><td>${x.chosen ? "✓" : ""}</td></tr>`).join(""));
      parts.push(`</tbody></table>${t.why ? `<p class="why">${esc(t.why)}</p>` : ""}`);
    }
  }

  if (r.steps.length) {
    parts.push(
      `<h3 class="sub">What the agent did</h3><table><thead><tr><th>Tool</th><th>Result</th></tr></thead><tbody>${r.steps
        .map((s) => `<tr><td><code>${esc(s.tool)}</code></td><td>${s.ok ? "" : "<b>failed:</b> "}${esc(s.summary)}</td></tr>`)
        .join("")}</tbody></table>`,
    );
  }

  if (r.decisions?.length) {
    parts.push(
      `<h3 class="sub">${esc(DECISIONS_TITLE)}</h3><table><thead><tr><th>Time</th><th>By</th><th>Decision</th></tr></thead><tbody>${r.decisions
        .map((d) => `<tr><td>${esc(d.time)}</td><td>${esc(d.by)}</td><td>${esc(d.decision)}</td></tr>`)
        .join("")}</tbody></table>`,
    );
  }

  parts.push(`<h3 class="sub">Settings used</h3><div class="grid">`);
  for (const s of r.settings) parts.push(`<div class="card"><h3>${esc(s.stage)}</h3>${s.note ? `<p>${esc(s.note)}</p>` : table(s.values)}</div>`);
  if (r.sampleFacts.length) parts.push(`<div class="card"><h3>Sample facts (set by the user)</h3>${table(r.sampleFacts)}</div>`);
  parts.push("</div>");

  if (standing.length) parts.push(`<h3 class="sub">Notes</h3><ul class="caveats">${standing.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`);
  parts.push("</details>");
  parts.push(
    `<footer>Generated by NEBULA3D's NEBULA Pilot on ${esc(when(r.created))}. Tables and figures come from nebula3d's deterministic metrics; the summary is the model's.</footer>`,
  );
  parts.push("</main></body></html>");
  return parts.join("\n");
}
