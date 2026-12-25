- **A joint fit of time-of-flight banks holds each bank's peak widths at or above zero, as a fit of one bank does.**
  The solver could step a bank's Lorentzian width γ(d) or Gaussian variance σ²(d) below zero, and the fit then
  raised `ValueError` after its last stage. A stage that frees the cell beside all three `gam` terms can still end
  that way, in either kind of fit, and `solver="trf"` holds no width.
- **A time-of-flight fit started with too wide a Gaussian variance no longer stops at zero variance.**
  A step could land on σ²(d) = 0, where the peak shape has no slope, and the fit then came back `converged` with
  `sig1` at 0. A step now goes at most half of the way to zero unless the data ask for no width there, in a single
  and a joint fit.
