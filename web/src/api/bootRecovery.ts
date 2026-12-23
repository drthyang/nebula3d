// Queries asked while the in-browser engine had failed to start hold that
// failure (pyodideEngine.ts BootError). They are asked again once a retry
// gave a working engine; a query that failed for a reason of its own is not.

import type { QueryClient } from "@tanstack/react-query";

import { BootError, subscribeBoot } from "./pyodideEngine";

export function askAgainOnceBooted(client: QueryClient): () => void {
  return subscribeBoot((s) => {
    if (s.ready) void client.invalidateQueries({ predicate: (q) => q.state.error instanceof BootError });
  });
}
