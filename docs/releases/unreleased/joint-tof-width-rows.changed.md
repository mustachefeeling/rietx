- **A joint fit of time-of-flight banks no longer loses its result when a peak width reaches zero.** The solver
  could step a bank's Lorentzian width γ(d) or Gaussian variance σ²(d) below zero, and the fit then raised
  `ValueError` after its last stage. A joint fit now holds both at or above zero, as a fit of one bank does.
  With `solver="trf"` neither fit holds them.
