// The boot panel of the Configure page (components/BootProgressPanel.tsx):
// what it says of a boot under way and of one that failed.

import { createElement, isValidElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { BootStatus } from "../../api/pyodideEngine";
import { BootProgressPanel } from "../BootProgressPanel";
import { QUICKSTART_URL } from "../handoffView";

const html = (status: BootStatus) => renderToStaticMarkup(createElement(BootProgressPanel, { status, onRetry: () => undefined }));
const REASON = "HTTP 403 for https://example.invalid/wheels/ab/nebula3d-0.7.0-py3-none-any.whl";
const failed = (over: Partial<BootStatus> = {}): BootStatus => ({
  phase: "error",
  message: "",
  ready: false,
  error: REASON,
  failed: { step: "wheel", download: true },
  ...over,
});

describe("the boot panel", () => {
  it("shows a boot under way with its bar, and nothing to press", () => {
    const out = html({ phase: "wheel", message: "", ready: false });
    expect(out).toContain("Installing nebula3d package…");
    expect(out).toContain('role="progressbar"');
    expect(out).not.toContain("<button");
  });

  it("names the step a boot failed at, the reason, and offers another try", () => {
    const out = html(failed());
    expect(out).toContain("Boot failed at “Installing nebula3d package”");
    expect(out).toContain(REASON);
    expect(out).toContain("Try again");
    expect(out).not.toContain('role="progressbar"');
    expect(out).not.toContain('class="spin"');
  });

  it("says a filter may be the reason only when a file did not arrive, and points to the native version either way", () => {
    const refused = html(failed());
    expect(refused).toContain("A network or security filter may be blocking the file.");
    expect(refused).toContain("nebula3d-web");
    expect(refused).toContain(QUICKSTART_URL);

    const other = html(failed({ error: "it broke", failed: { step: "runtime", download: false } }));
    expect(other).toContain("Boot failed at “Downloading Python runtime (~10 MB)”");
    expect(other).not.toContain("filter");
    expect(other).toContain(QUICKSTART_URL);
  });

  it("calls the retry when Try again is pressed", () => {
    const onRetry = vi.fn();
    // The panel has no state of its own: its elements, looked through for the button.
    const press = (node: ReactNode): void => {
      if (Array.isArray(node)) node.forEach(press);
      else if (isValidElement<{ children?: ReactNode; onClick?: () => void }>(node)) {
        if (node.type === "button") node.props.onClick?.();
        else press(node.props.children);
      }
    };
    press(BootProgressPanel({ status: failed(), onRetry }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("does not say the boot failed of a worker that stopped after it", () => {
    const out = html(failed({ error: "Worker error: x", failed: undefined }));
    expect(out).toContain("Compute engine stopped<");
    expect(out).not.toContain("Boot failed");
    expect(out).toContain("Worker error: x");
    expect(out).toContain("Try again");
  });
});
