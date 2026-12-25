- **`subgroups.maximal`, `subgroups.wyckoff_positions` and `standard_setting` take a group with
  any origin** (#2639). A trigonal, hexagonal or cubic group given as an operation list could raise
  "this is a bug" when its origin was off the tabulated one by an odd multiple of 1/24, or by 1/48
  or 1/72. `standard_setting` could blame the cell instead.
