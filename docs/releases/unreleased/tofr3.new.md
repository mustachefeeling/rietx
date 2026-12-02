- **A bank says when an incident spectrum was applied** (#1548 follow-ups).
  `TOF_INCIDENT_SPECTRUM_APPLIED` (info) quotes I_i at both ends of the fitted window and the factor across it, since a spectrum applied to a histogram already divided by a vanadium run gives its slope to Biso.
  `TOF_INCIDENT_SPECTRUM_EXTRAPOLATED` (warning) fires when the fit window reaches past the range the spectrum's `ITYP` record was fitted over, and says by how many µs.
  A phase that carries its own `symmetry_operations` (a child cell with a bracketed label) now compiles on a bank from its operation list, as on a scan, where it used to be refused as an unknown symbol.
  `to_tof_refinement(..., diagnostics=)` adds `TOPAS_TOF_LAW_RANGE` (info) when a law the `.inp` states as an equation was checked over d = 0.25 to 8 Å and the bank's own range leaves it.
