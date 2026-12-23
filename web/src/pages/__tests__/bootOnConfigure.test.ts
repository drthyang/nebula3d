// The Configure page of the in-browser build while its engine starts, after it
// failed to, and once it runs: which of the page's buttons work, and what Try
// again does (pages/PipelineConfig.tsx). Rendered to markup, with the engine's
// status set and the boot panel's props caught; what the panel makes of them
// is bootPanel.test.ts's.

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { BootStatus } from "../../api/pyodideEngine";

const seen = vi.hoisted(() => ({
  status: null as unknown,
  panel: null as { status: unknown; onRetry: () => void } | null,
  ensureBooted: vi.fn<(o?: { again?: boolean }) => Promise<void>>(() => Promise.reject(new Error("refused again"))),
}));
vi.mock("../../api/pyodideEngine", async (original) => ({
  ...(await original<typeof import("../../api/pyodideEngine")>()),
  PYODIDE_MODE: true,
  getBootStatus: () => seen.status,
  ensureBooted: seen.ensureBooted,
}));
vi.mock("../../components/BootProgressPanel", () => ({
  BootProgressPanel: (props: { status: unknown; onRetry: () => void }) => {
    seen.panel = props;
    return "the boot panel";
  },
}));

const { PipelineConfig } = await import("../PipelineConfig");

const STATUS: Record<string, BootStatus> = {
  idle: { phase: "idle", message: "not started", ready: false },
  starting: { phase: "wheel", message: "", ready: false },
  failed: { phase: "error", message: "", ready: false, error: "HTTP 403", failed: { step: "wheel", download: true } },
  stopped: { phase: "error", message: "", ready: false, error: "Worker error: x" },
  ready: { phase: "ready", message: "", ready: true },
};

beforeEach(() => {
  seen.panel = null;
  seen.ensureBooted.mockClear();
});

function page(status: BootStatus): string {
  seen.status = status;
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(PipelineConfig, { onStarted: () => undefined })));
}
// Whether the button with these words can be pressed.
const works = (html: string, words: string): boolean => {
  const button = html.match(/<button[^>]*>(?:(?!<\/button>).)*/gs)?.find((b) => b.includes(words));
  if (!button) throw new Error(`no button ${words}`);
  return !/^<button[^>]*\sdisabled/.test(button);
};

describe("the Configure page and the in-browser engine's boot", () => {
  it.each([
    ["idle", true, false],
    ["starting", false, true],
    ["failed", true, true], // a load boots again
    ["stopped", true, true],
    ["ready", true, false],
  ])("%s: the loads work: %s, the boot panel shows: %s", (name, loads, panel) => {
    const html = page(STATUS[name]);
    expect(works(html, "Load volume…")).toBe(loads);
    expect(works(html, "Use demo")).toBe(loads);
    expect(html.includes("the boot panel")).toBe(panel);
    if (panel) expect(seen.panel?.status).toBe(STATUS[name]);
  });

  it("boots again on Try again", () => {
    page(STATUS.failed);
    expect(seen.ensureBooted).not.toHaveBeenCalled();
    seen.panel?.onRetry();
    expect(seen.ensureBooted).toHaveBeenCalledWith({ again: true });
  });
});
