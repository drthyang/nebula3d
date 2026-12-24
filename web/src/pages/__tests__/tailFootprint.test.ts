// The Tail-following footprint on the Configure page (pages/PipelineConfig.tsx;
// owner, D-159 B and D-160 A): a fourth choice of Footprint, second in the
// list, and the H guard field greyed and reading "off" where the run has no
// guard (under it, with no modulation declared). Rendered to markup from the
// pipeline store. A render to markup reads a zustand store's initial state,
// not its current one, so the store's hook is stood in for here by one that
// reads the current state; the store itself is the real one.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PipelineConfig } from "../../state/pipelineStore";

vi.mock("../../state/pipelineStore", async (original) => {
  const real = await original<typeof import("../../state/pipelineStore")>();
  const store = real.usePipelineStore;
  const hook = <T,>(selector: (s: ReturnType<typeof store.getState>) => T): T => selector(store.getState());
  return { ...real, usePipelineStore: Object.assign(hook, { getState: store.getState, getInitialState: store.getInitialState, setState: store.setState, subscribe: store.subscribe }) };
});

const { usePipelineStore } = await import("../../state/pipelineStore");
const { PipelineConfig: Page } = await import("../PipelineConfig");

const initial = usePipelineStore.getInitialState();
afterEach(() => usePipelineStore.setState(initial, true));

function page(settings: Partial<PipelineConfig> = {}): string {
  usePipelineStore.setState(settings);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Page, { onStarted: () => undefined })));
}

/** The one tag of `kind` whose attributes hold `words`. */
function tag(html: string, kind: string, words: string): string {
  const found = (html.match(new RegExp(`<${kind}\\b[^>]*>`, "g")) ?? []).filter((t) => t.includes(words));
  if (found.length !== 1) throw new Error(`${found.length} <${kind}> with "${words}"`);
  return found[0];
}
const attr = (t: string, name: string): string | null => t.match(new RegExp(`\\s${name}="([^"]*)"`))?.[1] ?? null;
const disabled = (t: string): boolean => /\sdisabled(=""|\s|>)/.test(t);

/** The H guard's field, found by what only its title says. */
const guard = (html: string): string => tag(html, "input", "Integer punches stop this far from their node");
/** The Footprint drop-down: its tag, and its choices as [value, label, selected] in order. */
function footprint(html: string): { select: string; options: [string, string, boolean][] } {
  const select = tag(html, "select", "How far each peak is punched.");
  const body = html.slice(html.indexOf(select) + select.length).split("</select>")[0];
  const options = [...body.matchAll(/<option([^>]*)>([^<]*)<\/option>/g)].map((m): [string, string, boolean] => [attr(m[1], "value") ?? "", m[2], /\sselected/.test(m[1])]);
  return { select, options };
}

describe("the Footprint drop-down", () => {
  it("has Tail-following as a fourth choice, second in the list, and Own width still the default", () => {
    const { options } = footprint(page());
    expect(options).toEqual([
      ["", "Own width (default)", true],
      ["tail", "Tail-following (shared profile, H guard off)", false],
      ["profile", "Profile-matched (shared width)", false],
      ["ellipsoid", "Ellipsoid", false],
    ]);
    expect(initial.punchFootprint).toBe("");
  });

  it("says what Tail-following is, before the ellipsoid", () => {
    const { select, options } = footprint(page({ punchFootprint: "tail" }));
    expect(options.filter((o) => o[2]).map((o) => o[0])).toEqual(["tail"]);
    expect(attr(select, "title")).toContain(
      "punched as far as it stays above the noise. Tail-following: the Profile-matched hole with the H guard off unless a modulation is declared, for peaks with a skirt in every direction (the run log shows the skirt reading). Ellipsoid: ",
    );
  });
});

describe("the H guard field", () => {
  it("is a working field with the default as its placeholder, whatever the other footprints", () => {
    for (const punchFootprint of ["", "profile", "ellipsoid"]) {
      const field = guard(page({ punchFootprint, punchHGuard: "0.2" }));
      expect([disabled(field), attr(field, "placeholder"), attr(field, "value")]).toEqual([false, "0.12", "0.2"]);
    }
  });

  it("is greyed and reads off under Tail-following with no modulation declared", () => {
    for (const modulationK of ["", "none"]) {
      const field = guard(page({ punchFootprint: "tail", modulationK }));
      expect([disabled(field), attr(field, "placeholder"), attr(field, "value")]).toEqual([true, "off", ""]);
    }
    // A width typed before is not shown as if it held, and the store keeps it.
    const typed = guard(page({ punchFootprint: "tail", punchHGuard: "0.2" }));
    expect([disabled(typed), attr(typed, "placeholder"), attr(typed, "value")]).toEqual([true, "off", ""]);
    expect(usePipelineStore.getState().punchHGuard).toBe("0.2");
  });

  it("works as before under Tail-following once a modulation is declared", () => {
    const blank = guard(page({ punchFootprint: "tail", modulationK: "1/3, 0, 0" }));
    expect([disabled(blank), attr(blank, "placeholder"), attr(blank, "value")]).toEqual([false, "0.12", ""]);
    const typed = guard(page({ punchFootprint: "tail", modulationK: "1/3, 0, 0", punchHGuard: "0.2" }));
    expect([disabled(typed), attr(typed, "placeholder"), attr(typed, "value")]).toEqual([false, "0.12", "0.2"]);
  });

  it("says in its title when the guard is off", () => {
    expect(attr(guard(page()), "title")).toMatch(/0 turns the guard off\. With the Tail-following footprint and no modulation declared the guard is off\.$/);
  });
});

describe("the settings that name the footprints", () => {
  it("name Tail-following with the others", () => {
    const html = page({ punchFootprint: "tail" });
    const reach = tag(html, "input", "each peak is punched out to where its tail falls to this");
    expect(attr(reach, "title")).toMatch(/^Own-width, tail-following and profile-matched footprints: /);
    expect(disabled(reach)).toBe(false);
    expect(html).toContain("Acts only with the ellipsoid footprint: with own, tail-following or profile it changes nothing.");
  });
});
