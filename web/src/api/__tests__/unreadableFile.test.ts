import { afterEach, expect, it, vi } from "vitest";

import { fetchDpdfFeatures, fetchDpdfMeta, fetchDpdfSlice, fetchPairSignal } from "../client";

afterEach(() => vi.unstubAllGlobals());

const answers = (status: number, statusText: string, body: BodyInit) =>
  vi.stubGlobal("fetch", async () => new Response(body, { status, statusText }));

it("a ΔPDF file that is refused shows the reason the server gives, not only the status", async () => {
  const reason = "x.h5: the units of its x, y and z axes ('a', 'Angstrom', 'c') do not say whether they are in Å or in units of a, b and c.";
  answers(422, "Unprocessable Entity", JSON.stringify({ detail: reason }));
  await expect(fetchDpdfSlice("x", "xy", 0)).rejects.toThrow(reason);
  await expect(fetchDpdfMeta("x")).rejects.toThrow(reason);
  await expect(fetchDpdfFeatures("x")).rejects.toThrow(reason);
  await expect(fetchPairSignal("x", new Float64Array(3), [1, 1, 1], "k")).rejects.toThrow(reason);
  // FastAPI's own 422 (a list), a 422 without JSON, and any other status: the status, as before
  answers(422, "Unprocessable Entity", JSON.stringify({ detail: [{ loc: ["query", "value"] }] }));
  await expect(fetchDpdfSlice("x", "xy", 0)).rejects.toThrow("422 Unprocessable Entity");
  answers(422, "Unprocessable Entity", "oops");
  await expect(fetchDpdfSlice("x", "xy", 0)).rejects.toThrow("422 Unprocessable Entity");
  answers(404, "Not Found", JSON.stringify({ detail: "no such volume" }));
  await expect(fetchDpdfSlice("x", "xy", 0)).rejects.toThrow("404 Not Found");
});
