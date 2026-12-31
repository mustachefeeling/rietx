- **`RefinementPlan.run_stages()` raises `ValueError` on a plan whose `closing_window_tol` is `"auto"`, the default.**
  So do `closing_stage()`, `stage_ftols()`, `stage_window_tols()`, `stage_lorentz_window_tols()` and
  `stage_shift_tols()`. The fit's parameter table decides whether that plan closes, and the lists left the closing
  stage out without saying so. Set `plan.closing_window_tol` to `None` or `1e-3` first, read `plan.stages` for the
  declared stages, or read `result.stages` after the fit.
