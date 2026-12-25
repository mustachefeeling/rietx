- **`Refinement.distortion_minima` fits a distorted child from several starts and lists every place they end** (WP-1419, #2021).
  Each landing has its χ² and ΔBIC against the lowest, the starts that reached it, its mode amplitudes with their esds, and the bond lengths and angle variance of each coordination polyhedron; the call picks none.
  A fit that began at the generic seed now carries the note `DISTORTION_ONE_START`.
  The call is provisional: its fields may change in a 1.x release.
