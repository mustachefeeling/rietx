- **A time-of-flight fit refuses numbers given in degrees** (WP-2328). `fit`, `run_stage`, `evaluate` and a
  joint fit raise a `ValueError` naming the value where a bank's instrument still holds a
  constant-wavelength value (`zero_shift`, a specimen offset, `profile.u` to `profile.y`), which
  changed nothing before, and where a P-spline's knots all miss the fitted flight times. `fit` and
  `run_stage` refuse a stage's `window_slack_deg`, which was read as µs: 0.3 cut a bank's peak
  windows short and could widen an esd several times. `BackgroundPSpline.for_range` needs
  `knot_step_deg` where the range runs past 180.
