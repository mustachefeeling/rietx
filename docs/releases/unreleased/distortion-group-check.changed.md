- `distortion_basis`, `mode_amplitudes` and `distortion_candidates` now find each component's `isotropy_group` by checking the parent's operations one by one against its modes, in place of asking spglib about a displaced structure.
  Three answers change.
  In a large child spglib could name a supergroup: one component of a 2×2×6 perovskite cell (120 atoms) was reported as I4/mmm and is now reported as Fmmm, as in the 2×2×2 cell.
  Where the parent's atoms are more symmetric than its stated space group, the reported group could lie outside the stated one, and `primary` was read from it; the reported group is now always a subgroup of the stated parent.
  Under a left-handed transform the reported group was the mirror image (P6_4 for a child of P6_222); it is now the parent's own (P6_2).
  `primary` on `IrrepModes` and `ModeAmplitude` is always `True` or `False`, never `None`.
- A child's origin typed in decimals, such as 0.3333333 for 1/3, no longer stops `distortion_basis` with "the irrep subspaces span … this is a bug".
