- **A joint fit of time-of-flight banks holds each bank's peak widths at or above zero, as a fit of one bank does.**
  The solver could step a bank's Lorentzian width γ(d) or Gaussian variance σ²(d) below zero, and the fit then
  raised `ValueError` after its last stage. A stage that frees the cell beside all three `gam` terms can still end
  that way, in either kind of fit, and `solver="trf"` holds no width.
