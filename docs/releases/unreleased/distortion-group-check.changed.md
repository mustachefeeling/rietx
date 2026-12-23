- `distortion_basis`, `mode_amplitudes` and `distortion_candidates` now find each component's `isotropy_group` by checking the parent's operations one by one against its modes, in place of asking spglib about a displaced structure.
  Two answers change.
  In a large child spglib could name a supergroup: one component of a 2×2×6 perovskite cell (120 atoms) read I4/mmm and is Fmmm, as in the 2×2×2 cell.
  Where the parent's atoms are more symmetric than its stated space group, the name could be no subgroup of that group, and `primary` was read from it; the name is now always a subgroup of the stated parent.
  `primary` on `IrrepModes` and `ModeAmplitude` is always `True` or `False`, never `None`.
