import { expect, it } from "vitest";

import { tempNum } from "../temperature";

it("sorts decimal and whole-number temperatures with null last", () => {
  const labels = [null, "300 K", "0.5 K", "20 K", "1.5 K", "0.3 K"];

  expect(labels.sort((a, b) => tempNum(a) - tempNum(b))).toEqual([
    "0.3 K", "0.5 K", "1.5 K", "20 K", "300 K", null,
  ]);
});
