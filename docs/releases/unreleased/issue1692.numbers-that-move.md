- **Magnetic atoms sharing one position are tested with every moment there at zero** (#1692).
  The test held only the sum Σ occ·m at zero, which two unlike ions can meet with large opposed
  moments that still scatter: with satellites below 35° alone it missed 0.5 μ_B on an
  Fe³⁺/Ru⁵⁺ position in all of 200 simulated patterns, and now finds it in 199. The position is
  supported where χ² rises by more than 9 × χ²_red·f² with one free moment, or 11.83 with two.
  Near the limit the higher cut finds fewer weak moments, 41 of 200 against 55 at 0.2 μ_B a
  position in a weak pattern. `cosited_delta_chi2_zero` is the rise at the new null, so it moves
  on every such position. Where the moments are supported and their sum is not, the note says
  so. A site refined with one moment for both atoms now has a verdict, where `supported` was
  `None`. No fitted value moves.
