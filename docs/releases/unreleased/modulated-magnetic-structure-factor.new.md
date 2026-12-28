- **The magnetic structure factor of an incommensurate structure is a library function.**
  `rietx.crystallography.superspace.modulated_magnetic_structure_factors` takes a magnetic (3+1)D
  superspace group, a modulation vector and moments given as Fourier waves, with an optional part
  that is the same in every cell. It returns the vector F(h k l m), its part perpendicular to Q
  and, on request, the analytic derivatives in every amplitude, atom parameter, component of q and
  cell parameter. No refinement uses it yet.
