// The line under a page's header when the open file has no unit cell: its
// real-space distances are in units of a, b, c.

import { NO_CELL_NOTICE, NO_CELL_TIP } from "./lengthUnit";
import { HelpTip } from "./ui";

export function NoCellNotice() {
  return (
    <div className="struct-note" role="note">
      <span>
        {NO_CELL_NOTICE} <HelpTip>{NO_CELL_TIP}</HelpTip>
      </span>
    </div>
  );
}
