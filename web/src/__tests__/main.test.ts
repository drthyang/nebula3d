// The page's entry (main.tsx): it asks the failed queries again once the
// in-browser engine works (api/bootRecovery.ts), of the client the page uses.

import { isValidElement, type ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { queryClient } from "../api/queryClient";

const calls = vi.hoisted(() => ({ recover: vi.fn(), render: vi.fn() }));
vi.mock("../api/bootRecovery", () => ({ askAgainOnceBooted: calls.recover }));
vi.mock("react-dom/client", () => ({ createRoot: () => ({ render: calls.render }) }));
vi.mock("../App", () => ({ App: () => null }));

afterEach(() => vi.unstubAllGlobals());

it("asks again, once the engine works, what failed for want of it", async () => {
  vi.stubGlobal("document", { getElementById: () => ({}) });
  await import("../main");
  expect(calls.recover).toHaveBeenCalledTimes(1);
  expect(calls.recover).toHaveBeenCalledWith(queryClient);

  const clients: unknown[] = [];
  const walk = (node: ReactNode): void => {
    if (!isValidElement<{ client?: unknown; children?: ReactNode }>(node)) return;
    if (node.props.client) clients.push(node.props.client);
    walk(node.props.children);
  };
  walk(calls.render.mock.calls[0][0] as ReactNode);
  expect(clients).toEqual([queryClient]);
});
