- **A power law fits through a zero base.** In a `parametric` equation, the derivative of
  `x^n` in `n` was NaN at `x = 0`, so a joint fit of an Avrami series whose first pattern
  is at `t = 0` stopped with "SVD did not converge". It is now 0 for `n > 0`.
