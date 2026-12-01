import { describe, expect, it } from "vitest";

import { makeScaler } from "../../components/colorScale";
import { axisStep, barScale, MAX_TICKS, minorStep, multiples } from "../ticks";

describe("along an axis", () => {
  it("takes the multiples in the range, both ends included", () => {
    expect(multiples(-2, 2, 1)).toEqual([-2, -1, 0, 1, 2]);
    expect(multiples(-0.3, 0.3, 0.1)).toEqual([-0.3, -0.2, -0.1, 0, 0.1, 0.2, 0.3]);
    expect(Object.is(multiples(-1, 1, 1)[1], 0)).toBe(true); // never −0
  });
  it("draws none where there would be far too many, or the step is no step", () => {
    expect(multiples(0, 1, 1 / (MAX_TICKS + 1))).toEqual([]);
    expect(multiples(0, 1, 0)).toEqual([]);
    expect(multiples(1, 0, 1)).toEqual([]);
  });
  it("is round, and coarser where there is less room", () => {
    expect(axisStep(8, 200, 25)).toBe(1);
    expect(axisStep(8, 60, 25)).toBeGreaterThan(1);
    expect([1, 2, 5].map(minorStep).map((v) => Number(v.toPrecision(6)))).toEqual([0.2, 0.5, 1]);
    expect(minorStep(0.2)).toBeCloseTo(0.05, 12);
  });
});

describe("along the colour bar", () => {
  it.each(["lin", "asinh", "log"] as const)("%s: every tick is where its value has its colour, and they keep apart", (scale) => {
    const levels = { lo: scale === "log" ? 0.01 : 0, hi: 350 };
    const toT = makeScaler(levels, scale, 4);
    const { ticks, exponent } = barScale(toT, levels, scale, 100, 12);
    expect(ticks.length).toBeGreaterThan(2);
    for (const t of ticks) {
      expect(t.t).toBeCloseTo(toT(t.value), 9);
      expect(t.value).toBeGreaterThanOrEqual(levels.lo);
      expect(t.value).toBeLessThanOrEqual(levels.hi * (1 + 1e-9));
    }
    if (scale !== "lin") ticks.slice(1).forEach((t, i) => expect((t.t - ticks[i].t) * 100).toBeGreaterThanOrEqual(12 - 1e-9));
    expect(exponent).toBe(0);
  });
  it("takes a power of ten out of large and of small numbers, not of handy ones", () => {
    const of = (hi: number) => barScale(makeScaler({ lo: 0, hi }, "lin", 1), { lo: 0, hi }, "lin", 100, 12);
    expect(of(4e6).exponent).toBe(6);
    expect(of(4e6).ticks.map((t) => t.label)).toContain("2.0");
    expect(of(4e-5).exponent).toBe(-5);
    expect(of(400).exponent).toBe(0);
  });
  it("is symmetric for signed data", () => {
    const levels = { lo: -5, hi: 5 };
    const { ticks } = barScale(makeScaler(levels, "lin", 1, true), levels, "lin", 100, 12);
    expect(ticks.find((t) => t.value === 0)?.t).toBe(0.5);
    expect(ticks.map((t) => -t.value || 0).reverse()).toEqual(ticks.map((t) => t.value));
  });
  it("writes decades as powers, and has nothing to say of an empty range", () => {
    const levels = { lo: 1e-6, hi: 1e6 };
    const { ticks } = barScale(makeScaler(levels, "log", 1), levels, "log", 200, 12);
    expect(ticks.map((t) => t.label)).toContain("10^{6}");
    expect(ticks.map((t) => t.label)).toContain("1");
    expect(barScale(() => NaN, { lo: 1, hi: 1 }, "lin", 100, 10).ticks).toEqual([]);
  });
});
