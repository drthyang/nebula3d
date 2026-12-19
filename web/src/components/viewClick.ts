// When a pointer's press and release on a slice view (ViewFrame.tsx) are a
// click: the pointer stayed within CLICK_PX of where it went down, the press
// was not a pan (the middle button, or Shift), and the Box zoom tool is not
// armed — then the press belongs to the box.

import type { ClickMode } from "../state/workspaceStore";

/** A press that travels further than this (px) is a drag. */
export const CLICK_PX = 4;

export function isViewClick(press: { moved: boolean; pan: boolean }, mode: ClickMode): boolean {
  return !press.moved && !press.pan && mode !== "box";
}
