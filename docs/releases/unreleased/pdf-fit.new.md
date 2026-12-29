- `refine_pdf` refines a structure against a G(r) (#192): one phase, neutron or X-ray, on every point.
  The parameter esds come from the S(Q)'s own esds through the whole covariance matrix of G(r)
  where they are given, and otherwise from points a little under π/Q_max apart, never from the full grid.
  `PDFResult.statistics` says which, and how many independent points the data hold.
  `PDFResult.restraints` lists each restraint with its value, target and deviation.
