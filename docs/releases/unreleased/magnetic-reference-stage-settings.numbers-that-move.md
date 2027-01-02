- **`solve_magnetic(plan=)` fits its nuclear reference with your stages as you wrote
  them.** The reference took only a stage's paths and its axial tie, and ran two stages
  that differed by moment paths alone as one. Its χ² was then read on other peak windows
  than the trials', and ΔBIC counted the difference as magnetic. On four simulated
  patterns with 1000 ppm of strain and no moment, ΔBIC was 64 to 81 with
  `window_slack_deg=0.5` on both stages and −51 to −82 with 0.2; it is now −7 with
  either, the charge of one parameter. A plan that declares no slack could be hit too
  when a width starts at zero: one of twelve such patterns gave 60, now −10. A stage's
  `restraint_weight_scale` was dropped too: with a bond restraint on the phase and a
  weight of 1000, a pattern with no moment gave −2594, now −16. A
  stage's `max_iter` and `ftol` now hold for the reference as well. A fit continued after
  `max_iter` keeps its last stage's settings. Without `plan=` every number is unchanged.
