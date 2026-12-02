import { describe, expect, it } from "vitest";

import { escapeXml, lineWidth, parseMarkup, plainText, roughMeasure, runsToSvg, tickText } from "../text";

describe("markup", () => {
  it("reads italics, sub- and superscripts", () => {
    expect(parseMarkup("*x*_{H} (Å^{-1})")).toEqual([
      { text: "x", italic: true, shift: 0 },
      { text: "H", italic: false, shift: -1 },
      { text: " (Å", italic: false, shift: 0 },
      { text: "−1", italic: false, shift: 1 },
      { text: ")", italic: false, shift: 0 },
    ]);
    expect(plainText("q_x")).toBe("qx");
  });
  it("leaves alone what is not markup", () => {
    expect(plainText("a * b")).toBe("a * b"); // a star without a partner
    expect(plainText("\\*H\\*")).toBe("*H*");
    expect(plainText("x_")).toBe("x_");
    expect(plainText("x_{H")).toBe("x{H"); // an open brace: one character
    expect(plainText("")).toBe("");
  });
  it("puts the baseline back after a script", () => {
    const svg = runsToSvg(parseMarkup("x_{H} y"), 10);
    const shifts = [...svg.matchAll(/dy="([^"]+)"/g)].map((m) => Number(m[1]));
    expect(shifts).toHaveLength(2);
    expect(shifts[0] + shifts[1]).toBeCloseTo(0, 6);
  });
  it("escapes what would end the text", () => {
    expect(runsToSvg(parseMarkup('<b>&"'), 7)).toBe("&lt;b&gt;&amp;&quot;");
    expect(escapeXml("a\u0000b\u001f")).toBe("ab");
  });
  it("a script is narrower than its line's letters", () => {
    expect(lineWidth("x_{H}", 10, roughMeasure)).toBeLessThan(lineWidth("xH", 10, roughMeasure));
  });
});

describe("tickText", () => {
  it.each([
    [0.5, 0.5, "0.5"], [1, 0.5, "1.0"], [-2, 1, "−2"], [0.25, 0.25, "0.25"], [-1e-12, 0.5, "0.0"], [200, 100, "200"], [-0, 1, "0"], [0.1 + 0.2, 0.1, "0.3"],
  ])("%s by %s is %s", (v, step, want) => expect(tickText(v, step)).toBe(want));
});
