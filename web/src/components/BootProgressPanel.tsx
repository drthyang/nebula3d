// The in-browser engine's start-up on the Configure page: its steps while the
// one-time WASM download runs, and, when it failed, the step, the reason and a
// way to try again (api/pyodideEngine.ts BootStatus). An engine that started
// and stopped later is shown here too.

import { bootPercent, FILTER_HINT, type BootStatus } from "../api/pyodideEngine";
import { QUICKSTART_URL } from "./handoffView";

const BOOT_PHASE_LABELS: Record<string, string> = {
  runtime: "Downloading Python runtime (~10 MB)…",
  packages: "Loading numpy, scipy, h5py…",
  wheel: "Installing nebula3d package…",
  ready: "Compute engine ready",
  error: "Boot failed",
};

export function BootProgressPanel({ status, onRetry }: { status: BootStatus; onRetry: () => void }) {
  const pct = bootPercent(status);
  const isError = status.phase === "error";
  const isReady = status.phase === "ready";
  const step = status.failed?.step;

  return (
    <div className={`boot-panel${isError ? " boot-panel--error" : isReady ? " boot-panel--ready" : ""}`}>
      <div className="boot-panel-icon">
        {isError ? (
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
            <circle cx="7" cy="7" r="6" stroke="currentColor" strokeWidth="1.5" />
            <path d="M5 5l4 4M9 5l-4 4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        ) : isReady ? (
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
            <circle cx="7" cy="7" r="6" stroke="currentColor" strokeWidth="1.5" />
            <path d="M4.5 7l2 2 3-3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        ) : (
          <span className="spin" />
        )}
      </div>
      <div className="boot-panel-body" role={isError ? "alert" : undefined}>
        <span className="boot-panel-label">
          {isError && !status.failed ? "Compute engine stopped" : BOOT_PHASE_LABELS[status.phase] ?? status.message}
          {isError && step && ` at “${BOOT_PHASE_LABELS[step].replace("…", "")}”`}
        </span>
        {!isReady && !isError && (
          <div className="boot-panel-bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
            <div className="boot-panel-fill" style={{ width: `${pct}%` }} />
          </div>
        )}
        {isError && <span className="boot-panel-error">{status.error}</span>}
        {isError && status.failed && (
          <span className="boot-panel-label">
            {status.failed.download && `${FILTER_HINT} `}
            The native version (<code>nebula3d-web</code>) runs on your computer instead:{" "}
            <a href={QUICKSTART_URL} target="_blank" rel="noopener noreferrer">
              Quickstart ↗
            </a>
          </span>
        )}
        {isError && (
          <button type="button" className="btn btn-ghost btn-sm boot-panel-retry" onClick={onRetry}>
            Try again
          </button>
        )}
      </div>
    </div>
  );
}
