- **A joint fit says when its plan frees no moment** (#1692). Only a single fit asked
  `PLAN_FREES_NO_MOMENT`, so a joint fit under `mccusker_structural` gave the start moment back
  with no esd and no word.
- **A joint fit tests the moment of a position two magnetic atoms share** (#1692), over all its
  patterns: each pattern's rise of χ² is read in that pattern's own χ²_red·f², and the rises are
  added. It names a failed position in `MOMENT_UNSUPPORTED`.
