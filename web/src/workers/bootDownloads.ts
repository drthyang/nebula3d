// The boot's downloads, watched for the first one that fails.
//
// Pyodide 0.27.7 and micropip 0.9.0 do not say when a file they fetch is
// refused. An HTTP error for the WebAssembly runtime leaves loadPyodide()
// pending for ever; one for a package is logged, and the boot goes on without
// it; one for a wheel is unzipped, error page and all ("File is not a zip
// file"). So while the boot runs, the worker's fetch answers through here and
// the first failed download ends the boot, naming the file and the status.
// The requests themselves are passed on as they are.

/** A file of the boot that did not arrive; its message says which, and how. */
export class DownloadError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "DownloadError";
  }
}

const urlOf = (input: RequestInfo | URL): string => (input instanceof Request ? input.url : String(input));

/** Whether an answer is a web page. No file of the boot is one: a block page, a sign-in page, a server's index. */
export const isWebPage = (res: Response): boolean => /^text\/html\b/i.test(res.headers.get("content-type") ?? "");

/**
 * Runs *work* with the fetches made through *scope* watched. Once one of them
 * failed the result is a DownloadError, whatever *work* makes of it: it may
 * wait for ever, throw something else, or go on and succeed. Its own
 * DownloadError stands (resolveWheelUrl: a missing manifest has its own
 * advice). *work* is given `arrived`, which throws the failure if there was
 * one: to be called before a step that builds on the files so far.
 */
export async function watchDownloads<T>(
  scope: { fetch: typeof fetch },
  work: (arrived: () => void) => Promise<T>,
): Promise<T> {
  const real = scope.fetch;
  const failures: DownloadError[] = []; // the first one is the reason
  let stop: (e: DownloadError) => void = () => undefined;
  const stopped = new Promise<never>((_, reject) => { stop = reject; });
  const fail = (e: DownloadError) => {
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
    let res: Response;
    try {
      res = await real.call(scope, input, init);
    } catch (e) {
      // No answer, or one the browser refused (a package whose digest is wrong):
      // it gives no status for either.
      fail(new DownloadError(`could not fetch ${urlOf(input)} (${(e as Error).message})`));
      throw e;
    }
    if (!res.ok) {
      fail(new DownloadError(`HTTP ${res.status} for ${urlOf(input)}`));
    } else if (isWebPage(res)) {
      fail(new DownloadError(`a web page came instead of ${urlOf(input)}`));
    }
    return res;
  };
  try {
    const result = await Promise.race([work(arrived), stopped]);
    arrived();
    return result;
  } catch (e) {
    if (!(e instanceof DownloadError)) arrived();
    throw e;
  } finally {
    scope.fetch = real;
  }
}
