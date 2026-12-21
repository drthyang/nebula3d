// The boot's downloads, watched (bootDownloads.ts). Each case is what Pyodide
// 0.27.7 / micropip 0.9.0 did in a browser when that file was refused.

import { describe, expect, it, vi } from "vitest";

import { DownloadError, watchDownloads } from "../bootDownloads";
import { resolveWheelUrl } from "../pyodideShared";

const WHEEL = "https://example.invalid/wheels/ab/nebula3d-0.7.0-py3-none-any.whl";
const page = (status: number) => new Response("<html>Access Denied</html>", { status, headers: { "content-type": "text/html" } });
const file = () => new Response("PK", { status: 200, headers: { "content-type": "application/octet-stream" } });
const scopeOf = (answer: () => Promise<Response>) => ({ fetch: vi.fn(answer) as unknown as typeof fetch });
const later = <T>(f: () => T) => new Promise<T>((r) => setTimeout(() => r(f()), 5));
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

  it("names the refused file and its status where the step says something else (the wheel)", async () => {
    const scope = scopeOf(async () => page(403));
    const real = scope.fetch;
    const err = await failure(
      watchDownloads(scope, async () => {
        await scope.fetch(WHEEL);
        await later(() => undefined);
        throw new Error("zipfile.BadZipFile: File is not a zip file");
      }),
    );
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toBe(`HTTP 403 for ${WHEEL}`);
    expect(scope.fetch).toBe(real);
  });

  it("ends a boot that would wait for ever (the WebAssembly runtime)", async () => {
    const scope = scopeOf(async () => page(403));
    const err = await failure(watchDownloads(scope, async () => { await scope.fetch(new URL("https://example.invalid/pyodide.asm.wasm")); await new Promise(() => undefined); }));
    expect(err?.message).toBe("HTTP 403 for https://example.invalid/pyodide.asm.wasm");
  });

  it("ends a boot that would go on without the file (a package)", async () => {
    const scope = scopeOf(async () => page(403));
    const next = vi.fn();
    const err = await failure(watchDownloads(scope, async () => { await scope.fetch(new Request("https://example.invalid/numpy.whl")); await later(next); }));
    expect(err?.message).toBe("HTTP 403 for https://example.invalid/numpy.whl");
    expect(next).not.toHaveBeenCalled();
  });

  it("sees a request that got no answer, and a web page sent in the file's place", async () => {
    const dropped = scopeOf(() => Promise.reject(new TypeError("Failed to fetch")));
    const none = await failure(watchDownloads(dropped, async () => { await dropped.fetch(WHEEL).catch(() => undefined); await new Promise(() => undefined); }));
    expect(none).toBeInstanceOf(DownloadError);
    expect(none?.message).toBe(`could not fetch ${WHEEL} (Failed to fetch)`);

    const blockPage = scopeOf(async () => page(200));
    const html = await failure(watchDownloads(blockPage, async () => { await blockPage.fetch(WHEEL); await new Promise(() => undefined); }));
    expect(html).toBeInstanceOf(DownloadError);
    expect(html?.message).toBe(`a web page came instead of ${WHEEL}`);
  });

  it("leaves a failure that is no download's as it is", async () => {
    const scope = scopeOf(async () => file());
    const own = new Error("no such module");
    expect(await failure(watchDownloads(scope, () => Promise.reject(own)))).toBe(own);
  });

  it.each([
    ["a 404", new Response("", { status: 404 }), "HTTP 404", true],
    ["the dev server's index page", page(200), "a web page came instead", true],
    ["a refusal", new Response("", { status: 403 }), "HTTP 403 for https://example.invalid/wheels/manifest.json", false],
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
