import { userOwnsTail } from "../../state/configWrites";
export { beginAutoSettings, patchSettingsOf, userOwnsTail, userWrite, watchSettings, writeAutoSettings, type Fields, type SettingsWrite } from "../../state/configWrites";

export const TAIL_REFUSAL = "punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.";
export const tailHeld = (auto: boolean | undefined, changes: Record<string, unknown>, dataset?: string): boolean =>
  !!auto && userOwnsTail(dataset) && "punchFootprint" in changes && changes.punchFootprint !== "tail";
