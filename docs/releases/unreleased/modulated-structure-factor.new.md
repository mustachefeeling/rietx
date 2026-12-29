- **The structure factor of an incommensurately modulated crystal is a library function.**
  `rietx.crystallography.superspace.modulated_structure_factors` takes a (3+1)D superspace group, a
  modulation vector and atoms carrying Fourier displacements, Fourier occupations, a crenel and
  Legendre displacements. It returns F(h k l m) and, on request, the analytic derivatives in every
  atom parameter, component of q and cell parameter. No refinement uses it yet.
