import { describe, expect, it } from "vitest";

import { errorWords } from "../dataError";

const trace = (last: string) => `Traceback (most recent call last):\n  File "/lib/x.py", line 3, in f\n    raise it\n${last}\n`;

describe("the words of an error shown in a panel", () => {
  it("are the last line of a traceback, its last exception's", () => {
    expect(errorWords(trace("ValueError: no feature stands out"))).toBe("ValueError: no feature stands out");
    const chained = trace("KeyError: 'a'") + "\nDuring handling of the above exception, another exception occurred:\n\n" + trace("ValueError: b");
    expect(errorWords(chained)).toBe("ValueError: b");
  });

  it("are a known data error's own, without its class", () => {
    expect(errorWords(trace("nebula3d.io.delta_pdf_file.DeltaPdfUnitsError: the axes' units contradict one another")))
      .toBe("the axes' units contradict one another");
  });

  it("are the whole text when it is no traceback, as from the local version", () => {
    for (const text of ["400: this ΔPDF records no cell", "two\nlines", ""]) expect(errorWords(text)).toBe(text);
  });
});
