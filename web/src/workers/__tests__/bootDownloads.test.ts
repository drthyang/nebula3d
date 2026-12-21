// The boot's downloads, watched (bootDownloads.ts). Each case is what Pyodide
// 0.27.7 / micropip 0.9.0 did in a browser when that file was refused.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DownloadError, watchDownloads } from "../bootDownloads";
import { resolveWheelUrl } from "../pyodideShared";

const WHEEL = "https://example.invalid/wheels/ab/nebula3d-0.7.0-py3-none-any.whl";
const page = (status: number) => new Response("<html>Access Denied</html>", { status, headers: { "content-type": "text/html" } });
const file = () => new Response("PK", { status: 200, headers: { "content-type": "application/octet-stream" } });
const scopeOf = (answer: () => Promise<Response>) => ({ fetch: vi.fn(answer) as unknown as typeof fetch });
const forEver = () => new Promise<never>(() => undefined);
const failure = (p: Promise<unknown>) => p.then(() => null, (e: Error) => e);

describe("watchDownloads", () => {
  it("lets a boot whose files arrive through, and gives fetch back", async () => {
    const scope = scopeOf(async () => file());
    const real = scope.fetch;
    const init = { cache: "no-cache" } as const;
    const text = await watchDownloads(scope, async () => (await scope.fetch(WHEEL, init)).text());
    expect(text).toBe("PK");
    expect(real).toHaveBeenCalledWith(WHEEL, init); // the request as it was made
    expect(scope.fetch).toBe(real);
  });

  it("ends a boot that would wait for ever (the WebAssembly runtime)", async () => {
    const scope = scopeOf(async () => page(403));
    const err = await failure(watchDownloads(scope, async () => { await scope.fetch(new URL("https://example.invalid/pyodide.asm.wasm")); await forEver(); }));
    expect(err?.message).toBe("HTTP 403 for https://example.invalid/pyodide.asm.wasm");
  });

  it("sees a request that got no answer, and a web page sent in the file's place", async () => {
    const dropped = scopeOf(() => Promise.reject(new TypeError("Failed to fetch")));
    const none = await failure(watchDownloads(dropped, async () => { await dropped.fetch(WHEEL).catch(() => undefined); await forEver(); }));
    expect(none).toBeInstanceOf(DownloadError);
    expect(none?.message).toBe(`could not fetch ${WHEEL} (Failed to fetch)`);

    const blockPage = scopeOf(async () => page(200));
    const html = await failure(watchDownloads(blockPage, async () => { await blockPage.fetch(WHEEL); await forEver(); }));
    expect(html).toBeInstanceOf(DownloadError);
    expect(html?.message).toBe(`a web page came instead of ${WHEEL}`);
  });

  it("leaves a failure that is no download's as it is", async () => {
    const scope = scopeOf(async () => file());
    const own = new Error("no such module");
    expect(await failure(watchDownloads(scope, () => Promise.reject(own)))).toBe(own);
  });

  it.each([
    ["a 404", page(404), "HTTP 404", true],
    ["the dev server's index page", page(200), "a web page came instead", true],
    ["a refusal, which brings a page of its own", page(403), "HTTP 403 for https://example.invalid/wheels/manifest.json", false],
  ])("gives the manifest's own words for %s", async (_, answer, words, advice) => {
    vi.stubGlobal("fetch", async () => answer);
    try {
      const err = await failure(watchDownloads(globalThis, () => resolveWheelUrl("https://example.invalid/")));
      expect(err).toBeInstanceOf(DownloadError);
      expect(err?.message).toContain(words);
      expect(err?.message.includes("make web-wheel")).toBe(advice); // for who builds the page, not for a visitor
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

// The step ends by itself, before any timer: the clock is stopped throughout.
describe("watchDownloads, of a step that does not wait", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("names the refused file and its status where the step says something else (the wheel)", async () => {
    const scope = scopeOf(async () => page(403));
    const real = scope.fetch;
    const err = await failure(
      watchDownloads(scope, async () => {
        await scope.fetch(WHEEL);
        throw new Error("zipfile.BadZipFile: File is not a zip file");
      }),
    );
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toBe(`HTTP 403 for ${WHEEL}`);
    expect(scope.fetch).toBe(real);
  });

  it("does not let a boot succeed without the file (a package, which is only logged)", async () => {
    const scope = scopeOf(async () => page(403));
    const err = await failure(watchDownloads(scope, async () => { await scope.fetch(new Request("https://example.invalid/numpy.whl")); return "booted"; }));
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toBe("HTTP 403 for https://example.invalid/numpy.whl");
  });

  it("names the first of several refused files", async () => {
    const scope = scopeOf(async () => page(403));
    const err = await failure(watchDownloads(scope, async () => { await scope.fetch("https://example.invalid/one"); await scope.fetch("https://example.invalid/two"); }));
    expect(err?.message).toBe("HTTP 403 for https://example.invalid/one");
  });

  it("tells the boot between its steps whether its files arrived", async () => {
    const ok = scopeOf(async () => file());
    await expect(watchDownloads(ok, async (arrived) => { await ok.fetch(WHEEL); arrived(); return "next"; })).resolves.toBe("next");

    const refused = scopeOf(async () => page(403));
    const next = vi.fn();
    const err = await failure(watchDownloads(refused, async (arrived) => { await refused.fetch(WHEEL); arrived(); next(); }));
    expect(err?.message).toBe(`HTTP 403 for ${WHEEL}`);
    expect(next).not.toHaveBeenCalled();
  });
});
