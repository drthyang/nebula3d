// The boot's downloads, watched for the first one that fails.
//
// Pyodide 0.27.7 and micropip 0.9.0 do not say when a file they fetch is
// refused, or breaks off on its way. The WebAssembly runtime leaves
// loadPyodide() pending for ever; a package is logged, and the boot goes on
// without it; a refused wheel is unzipped, error page and all ("File is not a
// zip file"). So while the boot runs, the worker's fetch answers through here,
// what reads an answer's body is watched too, and the first file that fails
// ends the boot, by its name. Nothing is copied: the requests are passed on as
// they are, and the answers are the browser's own, so the WebAssembly runtime
// is still compiled as it arrives.

/** A file of the boot that did not arrive; its message says which, and how. */
export class DownloadError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "DownloadError";
  }
}

/** The words of whatever was thrown: anything can be, null and undefined too, and some of it throws when read. */
export function thrownText(e: unknown): string {
  const none = "no reason given";
  try {
    return String((e as { message?: unknown } | null | undefined)?.message ?? e ?? none) || none;
  } catch {
    return none;
  }
}

/** What the boot fetches and compiles through: the worker's global scope. */
export interface DownloadScope {
  fetch: typeof fetch;
  /** Absent where the browser has it switched off; Pyodide says so itself. */
  WebAssembly?: {
    instantiateStreaming(
      source: Response | PromiseLike<Response>,
      imports?: WebAssembly.Imports,
    ): Promise<WebAssembly.WebAssemblyInstantiatedSource>;
  };
}

const urlOf = (input: RequestInfo | URL): string => (input instanceof Request ? input.url : String(input));

/** Whether an answer is a web page. No file of the boot is one: a block page, a sign-in page, a server's index. */
export const isWebPage = (res: Response): boolean => /^text\/html\b/i.test(res.headers.get("content-type") ?? "");

// The failure of a file whose answer was good, from what reading it threw. The
// browser gives a TypeError or a DOMException for a body that broke off, a
// SyntaxError for JSON that stops short, and a TypeError about the MIME type
// for a WebAssembly file that is something else (a filter's plain text).
// Anything else is not the download's doing: no memory for the file, or a
// browser that cannot compile it.
function bodyFailure(url: string, e: unknown): Error {
  const why = thrownText(e);
  if (/\bMIME type\b/i.test(why)) return new DownloadError(`something else came instead of ${url} (${why})`);
  const lost = e instanceof TypeError || e instanceof DOMException || e instanceof SyntaxError;
  return lost ? new DownloadError(`${url} did not arrive whole (${why})`) : new Error(`${url} could not be used (${why})`);
}

/**
 * Runs *work* with the fetches made through *scope* watched. Once a file
 * failed, that failure is the result, whatever *work* makes of it: it may wait
 * for ever, throw something else, or go on and succeed. A DownloadError of its
 * own stands (resolveWheelUrl: a missing manifest has its own advice). *work*
 * is given `arrived`, which throws the failure if there was one: to be called
 * before a step that builds on the files so far.
 */
export async function watchDownloads<T>(
  scope: DownloadScope,
  work: (arrived: () => void) => Promise<T>,
): Promise<T> {
  const wasm = scope.WebAssembly;
  const fetchFile = scope.fetch;
  const instantiateStreaming = wasm?.instantiateStreaming;
  const failures: Error[] = []; // the first one is the reason
  let stop: (e: Error) => void = () => undefined;
  const stopped = new Promise<never>((_, reject) => { stop = reject; });
  const fail = (e: Error) => {
    failures.push(e);
    // Only for work that would wait for ever; what the outcome is does not
    // depend on when this runs. A turn later, so work that throws a
    // DownloadError of its own on this answer has done so.
    setTimeout(() => stop(e), 0);
  };
  const arrived = () => {
    if (failures.length) throw failures[0];
  };
  scope.fetch = async (input, init) => {
    const url = urlOf(input);
    let res: Response;
    try {
      res = await fetchFile.call(scope, input, init);
    } catch (e) {
      // No answer, or one the browser refused (a package whose digest is wrong):
      // it gives no status for either.
      fail(new DownloadError(`could not fetch ${url} (${thrownText(e)})`));
      throw e;
    }
    if (!res.ok) {
      fail(new DownloadError(`HTTP ${res.status} for ${url}`));
    } else if (isWebPage(res)) {
      fail(new DownloadError(`a web page came instead of ${url}`));
    }
    // The ways Pyodide and micropip read an answer. The answer stays the
    // browser's own object, which instantiateStreaming takes and a wrapper
    // would not be.
    for (const way of ["arrayBuffer", "json", "text"] as const) {
      const read = res[way].bind(res) as () => Promise<never>;
      res[way] = () => read().catch((e: unknown) => {
        fail(bodyFailure(url, e));
        throw e;
      });
    }
    return res;
  };
  // The WebAssembly runtime's body is read here and by nothing else, and
  // Pyodide only logs what goes wrong.
  if (wasm && instantiateStreaming) {
    wasm.instantiateStreaming = async (source, imports) => {
      try {
        return await instantiateStreaming.call(wasm, source, imports);
      } catch (e) {
        fail(bodyFailure((await source).url, e)); // a request without an answer throws here, and is known already
        throw e;
      }
    };
  }
  try {
    const result = await Promise.race([work(arrived), stopped]);
    arrived();
    return result;
  } catch (e) {
    if (!(e instanceof DownloadError)) arrived();
    throw e;
  } finally {
    scope.fetch = fetchFile;
    if (wasm && instantiateStreaming) wasm.instantiateStreaming = instantiateStreaming;
  }
}
