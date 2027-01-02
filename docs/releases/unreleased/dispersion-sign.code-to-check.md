- **`DISPERSION_NEGLECTED` gives each change in |f|² with its sign** (#2136). Its `value` is the change largest in
  size, −0.10 where turning the correction on lowers an element's |f|² by 10 %, where 1.15.0 gave 0.10. Code that
  compares `value` with a limit takes `abs(value)`.
