- **A joint fit of time-of-flight banks holds each bank's peak widths at or above zero, as a fit of one bank does.**
  The solver could step a bank's Lorentzian width γ(d) or Gaussian variance σ²(d) below zero, and the fit then
  raised `ValueError` after its last stage. `solver="trf"` still holds no width.
- **A stage that moves a time-of-flight bank's lines puts its peak widths back to zero where they went below.**
  A stage that freed the cell or the calibration beside the widths could end with γ(d) or σ²(d) negative at a line's
  new d-spacing, and the fit then raised `ValueError`. The stage now moves the free width terms by the change that
  raises χ² least, and records it in `StageResult.widths_restored`. It never moves a fixed width, so a stage that
  refines the cell with the widths fixed can still raise. The message names the line.
- **A time-of-flight fit started with too wide a Gaussian variance no longer stops at zero variance.**
  A step could land on σ²(d) = 0, where the peak shape has no slope, and the fit then came back `converged` with
  `sig1` at 0. A solver step now goes at most half of the way to zero, in a single and a joint fit.
- **A time-of-flight bank's peak widths are held at or above zero only at its listed reflections.** They were also held
  at the two ends of the fitted range, and a width law that is negative past the last reflection came back biased, by
  many standard uncertainties. A fit that pressed a width at an end of the range now gives another answer, at a lower
  χ². The refined law may be negative past the last reflection. A pattern with a reflection there is then refused, and
  so is a later stage that moves a reflection there with the widths fixed.
