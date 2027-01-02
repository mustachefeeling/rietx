- **`solve_magnetic`'s table calls a moment supported only when the fit gain agrees.** A
  moment now reads "supported" when it is above three of its own esds and its class's
  ΔBIC is above 6. On a position two magnetic atoms share, the rise of χ² with the moment
  held at zero stands in for the esds. It reads "undecided" when only the first holds, with both numbers
  printed: the pattern neither establishes the moment nor excludes it. A magnetic
  intensity goes as m², so three esds on the modulus are 1.5 on the intensity, and a
  pattern with no moment could print a supported row. `MomentRow.support` holds the word
  and `MomentRow.delta_bic` the class's ΔBIC. `MomentRow.supported`, `MagneticTrial.supported`
  and the ranking are unchanged. Code that reads `MomentRow.supported` as
  "this moment is established" should read `support == "supported"`.
- **`solve_magnetic` abstains when its best class gains little over the nuclear model.** A best
  class whose ΔBIC over the nuclear model is above 0 and at most 6 now gives
  `"abstained"`, where a lone one gave `"solved"`. The 6 is fixed and does not follow
  `tie_width`. The reason prints the ΔBIC. `MagneticSolution.best` is `None`; `trials[0]`
  is that class, with the same numbers as before.
