- **`solve_magnetic`'s table calls a moment supported only when the fit gain agrees.** A
  moment now reads "supported" when it is above three of its own esds and its class's
  ΔBIC is above 6. It reads "undecided" when only the first holds, with both numbers
  printed: the pattern neither establishes the moment nor excludes it. A magnetic
  intensity goes as m², so three esds on the modulus are 1.5 on the intensity, and a
  pattern with no moment could print a supported row. `MomentRow.support` holds the word
  and `MomentRow.delta_bic` the class's ΔBIC. `MomentRow.supported`, `MagneticTrial.supported`
  and the ranking are unchanged. Code that reads `MomentRow.supported` as
  "this moment is established" should read `support == "supported"`.
- **`solve_magnetic` abstains when its best class gains little over the nuclear model.** A best
  class whose ΔBIC over the nuclear model is 6 or less now gives `"abstained"`, where a lone one
  gave `"solved"`. The reason prints the ΔBIC and the classes are listed best first;
  `MagneticSolution.best` is `None`.
