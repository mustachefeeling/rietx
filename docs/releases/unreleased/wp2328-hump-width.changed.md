- `HUMP_TOO_NARROW` no longer says that a background hump "has narrowed" on a
  time-of-flight bank. It says the width "refined to less than 4 instrumental
  widths" where the fit could move it, and "is narrower than 4 instrumental
  widths" where it could not (WP-2328). The code, its value, its level and its
  advice are unchanged. `GuardFinding.refined` holds the difference.
