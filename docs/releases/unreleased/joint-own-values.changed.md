- A joint fit's per-pattern view and report quote that pattern's own crystallite size and strain where
  each pattern has its own, or an equation sets them. They quoted pattern 0's in every pattern. A width
  a pattern held while another refined it is left out of its view.
- `JointRefinement.refit()` runs under every setting of the plan the fit ran. It dropped
  `phase_support_sigma`, `correlation_guard`, `window_slack_deg`, `lorentz_window_tol` and
  `shift_over_esd_tol`.
- A finding that names a whole pattern, such as `BANK_LEAVE_ONE_OUT`, reaches that pattern's view.
- `WAVELENGTH_CALIBRATION` in a joint fit says so where no pattern with a held wavelength shows the
  phase the refined wavelength is measured on, and no cell it shows is held.
