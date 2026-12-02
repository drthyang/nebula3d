// compare_laue_classes' verdict words, one reading's (tools/defs/compare_laue_classes.ts).

import type { LaueVerdict } from "../../../api/types";

const r2 = (x: number | null | undefined): number | null => (x == null || !Number.isFinite(x) ? null : Number(x.toFixed(2)));

/** One reading's verdict, in words; an unbounded rise (against a class at exactly 0) reads ∞. */
export function verdictWords(v: LaueVerdict | null): string {
  if (v?.exact) return "holds exactly";
  if (!v || !v.judged) return "not judged";
  if (v.rises) return `rose ${v.rise == null ? "∞" : r2(v.rise)}× against ${v.against}`;
  return v.supported ? "supported" : "a subgroup rose";
}
