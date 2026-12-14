- **A bank fit whose window holds an incident intensity I_i ≤ 0 is refused** (#1548 follow-up).
  An `ITYP` function evaluated outside the range it was fitted over can go negative, which multiplied the Bragg sum by a negative number in silence.
  `compile_tof_model`, and so `fit`, now raises `ValueError` naming the sub-ranges in µs, the spectrum's own window and the fix: `fit(two_theta_limits=(lo, hi))` in µs inside that window, or `IncidentSpectrum()` for data already divided by vanadium.
