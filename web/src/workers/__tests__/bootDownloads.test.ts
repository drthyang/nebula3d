// The boot's downloads, watched (bootDownloads.ts). Each case is what Pyodide
// 0.27.7 / micropip 0.9.0 did in a browser when that file was refused, or
// broke off on its way.

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DownloadError, watchDownloads, type DownloadScope } from "../bootDownloads";
import { resolveWheelUrl } from "../pyodideShared";

const WHEEL = "https://example.invalid/wheels/ab/nebula3d-0.7.0-py3-none-any.whl";
const page = (status: number) => new Response("<html>Access Denied</html>", { status, headers: { "content-type": "text/html" } });
const file = () => new Response("PK", { status: 200, headers: { "content-type": "application/octet-stream" } });
const scopeOf = (answer: () => Promise<Response>) => ({
  fetch: vi.fn(answer) as unknown as typeof fetch,
  WebAssembly: { instantiateStreaming: WebAssembly.instantiateStreaming.bind(WebAssembly) } as Required<DownloadScope>["WebAssembly"],
});
// An answer that is good until its body breaks off, in Chrome's words for it.
const cut = (type: string, start = new TextEncoder().encode("{")) =>
  new Response(
    new ReadableStream({
      start: (c) => c.enqueue(start),
      pull: (c) => c.error(new TypeError("Failed to fetch")),
    }),
    { status: 200, headers: { "content-type": type } },
  );
const at = (url: string, res: Response) => Object.defineProperty(res, "url", { value: url });
const WASM = "https://example.invalid/pyodide.asm.wasm";
const EMPTY_MODULE = new Uint8Array([0, 0x61, 0x73, 0x6d, 1, 0, 0, 0]);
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

  // What Pyodide does with the runtime (getInstantiateWasmFunc): it logs what
  // instantiateStreaming threw, and nothing goes on. Node compiles it here.
  const startRuntime = async (scope: DownloadScope) => {
    await scope.WebAssembly!.instantiateStreaming(scope.fetch(WASM)).catch(() => undefined);
    await forEver();
  };

  it("ends a boot whose WebAssembly runtime breaks off on its way", async () => {
    const scope = scopeOf(async () => at(WASM, cut("application/wasm", EMPTY_MODULE)));
    const real = scope.WebAssembly.instantiateStreaming;
    const err = await failure(watchDownloads(scope, () => startRuntime(scope)));
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toBe(`${WASM} did not arrive whole (Failed to fetch)`);
    expect(scope.WebAssembly.instantiateStreaming).toBe(real);
  });

  it("ends a boot that got plain text for its runtime, and does not say it broke off", async () => {
    const scope = scopeOf(async () => at(WASM, new Response("Blocked", { headers: { "content-type": "text/plain" } })));
    const err = await failure(watchDownloads(scope, () => startRuntime(scope)));
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toContain(`something else came instead of ${WASM} (`); // the browser's own words follow
  });

  it("ends a boot whose runtime arrived and cannot start, and does not call it a download's failure", async () => {
    const scope = scopeOf(async () => at(WASM, file()));
    scope.WebAssembly.instantiateStreaming = () => Promise.reject(new RangeError("Out of memory"));
    const err = await failure(watchDownloads(scope, () => startRuntime(scope)));
    expect(err).not.toBeInstanceOf(DownloadError);
    expect(err?.message).toBe(`${WASM} could not be used (Out of memory)`);
  });

  it("compiles the runtime from the browser's own answer, as it arrives and once", async () => {
    const answer = new Response(EMPTY_MODULE, { headers: { "content-type": "application/wasm" } });
    const clone = vi.spyOn(answer, "clone");
    const scope = scopeOf(async () => answer);
    const compile = vi.spyOn(scope.WebAssembly, "instantiateStreaming");
    const started = await watchDownloads(scope, () => scope.WebAssembly.instantiateStreaming(scope.fetch(WASM)));
    expect(started.instance).toBeInstanceOf(WebAssembly.Instance);
    expect(await compile.mock.calls[0][0]).toBe(answer); // not a copy, nor a wrapper
    expect(clone).not.toHaveBeenCalled();
  });

  it("watches the fetches of a browser that has WebAssembly switched off", async () => {
    const scope: DownloadScope = { fetch: async () => page(403) };
    const err = await failure(watchDownloads(scope, async () => { await scope.fetch(WHEEL); }));
    expect(err?.message).toBe(`HTTP 403 for ${WHEEL}`);
  });
});

// The manifest's answer in a development build and in a deployed one.
describe("the wheel's manifest", () => {
  const MANIFEST = "https://example.invalid/wheels/manifest.json";
  afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

  it.each([
    ["a 404", 404, `HTTP 404 for ${MANIFEST}`, true],
    ["the server's index page, or a sign-in page", 200, `a web page came instead of ${MANIFEST}`, true],
    ["a refusal, which brings a page of its own", 403, `HTTP 403 for ${MANIFEST}`, false],
  ])("is not there: %s", async (_, status, words, advice) => {
    vi.stubGlobal("fetch", async () => page(status));
    const ask = () => failure(watchDownloads(globalThis, () => resolveWheelUrl("https://example.invalid/")));

    vi.stubEnv("DEV", false);
    const visitor = await ask();
    expect(visitor).toBeInstanceOf(DownloadError);
    expect(visitor?.message).toBe(words); // nothing about building it

    vi.stubEnv("DEV", true);
    const developer = await ask();
    expect(developer?.message).toContain(words);
    expect(developer?.message.includes("make web-wheel")).toBe(advice);
    expect(developer?.message).not.toContain("missing");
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

  it.each([
    ["the standard library", "python_stdlib.zip", "application/zip", (r: Response) => r.arrayBuffer(), "Program terminated with exit(1)"],
    ["the lock file", "pyodide-lock.json", "application/json", (r: Response) => r.json(), "Failed to fetch"],
    ["the wheel", "nebula3d.whl", "application/octet-stream", (r: Response) => r.arrayBuffer(), "AttributeError: 'NoneType' object has no attribute 'message'"],
  ])("names a file that breaks off on its way: %s", async (_, name, type, read, says) => {
    const url = `https://example.invalid/${name}`;
    const scope = scopeOf(async () => cut(type));
    const err = await failure(
      watchDownloads(scope, async () => {
        await read(await scope.fetch(url)).catch(() => { throw new Error(says); });
      }),
    );
    expect(err).toBeInstanceOf(DownloadError);
    expect(err?.message).toBe(`${url} did not arrive whole (Failed to fetch)`);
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
