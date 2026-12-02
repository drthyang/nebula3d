// compare_laue_classes' verdict words (THY-86): a class rising against a class
// whose equivalents agree to the last bit has no finite rise, written ∞; a
// class that holds exactly reads so.

import { describe, expect, it } from "vitest";

import { verdictWords } from "../tools/shared/laueVerdict";

describe("compare_laue_classes' verdict words", () => {
  it("write an unbounded rise as ∞, a finite one to two decimals", () => {
    expect(verdictWords({ supported: false, rises: true, against: "-1", rise: null, judged: true })).toBe("rose ∞× against -1");
    expect(verdictWords({ supported: false, rises: true, against: "-1", rise: 1.234, judged: true })).toBe("rose 1.23× against -1");
  });

  it("say a class holds exactly, and leave the rest as before", () => {
    expect(verdictWords({ supported: true, rises: false, against: null, rise: null, judged: true, exact: true })).toBe("holds exactly");
    expect(verdictWords({ supported: false, rises: false, against: null, rise: null, judged: false })).toBe("not judged");
    expect(verdictWords({ supported: true, rises: false, against: "-1", rise: 1.01, judged: true })).toBe("supported");
  });
});
