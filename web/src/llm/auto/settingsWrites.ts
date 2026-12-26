import { userOwnsTail } from "../../state/configWrites";
export { beginAutoSettings, userOwnsTail, userWrite, watchSettings, writeAutoSettings, type Fields, type SettingsWrite } from "../../state/configWrites";

export const TAIL_REFUSAL = "punchFootprint stays at tail: the user picked it, and auto mode leaves it alone.";
export const tailHeld = (auto: boolean | undefined, changes: Record<string, unknown>): boolean =>
  !!auto && userOwnsTail() && "punchFootprint" in changes && changes.punchFootprint !== "tail";
