- **A magnetic phase that disappears during a stage gets its starting moment back whole.**
  When a phase falls below the noise at a stage's answer, rietx puts its cell, moment
  size and polar angle back where the stage found them. The azimuth, held because the
  powder cannot see it, was left where the answer had it: turned onto the flat meridian
  again, or moved by π when the polar angle crossed zero. The moment that came back was
  then another one. On simulated NiO in its rhombohedral cell and a blank pattern it
  returned at 6.5° to [111] instead of the starting 32.5°, in 3 of 12 fits. Every angle
  now goes back, through a caller's variable where one drives it, in single and joint
  fits; one tied to a phase the data still sees stays with that phase. A held angle of
  the phase that disappeared is no longer freed for the second solve, which a joint fit
  did every time.
  `StageResult.moment_turned` lists only turns that stand, and `StageResult.held` and
  `collapsed` no longer list a path twice. A stage in which no phase and no moment
  direction collapses gives the same numbers as before. Measured on simulation only.
