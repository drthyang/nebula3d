// The viewer's display defaults.

import { describe, expect, it } from "vitest";

import { useViewerStore } from "../viewerStore";

describe("the Bragg tiles' colour scale", () => {
  it("opens on asinh, on Auto limits", () => {
    const s = useViewerStore.getInitialState();
    expect(s.braggScale).toBe("asinh");
    expect(s.braggLevels).toBeNull();
  });

  it("leaves the other slice views' scale as it was", () => {
    expect(useViewerStore.getInitialState().scale).toBe("lin");
  });
});
