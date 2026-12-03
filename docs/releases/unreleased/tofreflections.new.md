- **A bank fit's reflection table and refinement CIF.** After a time-of-flight bank fit,
  `Refinement.reflection_table`, `Refinement.write_reflection_table` and `Refinement.write_cif`
  raised `AttributeError`. Each row now carries d, |F|², the intensity and
  `ReflectionRow.tof_us`, the flight time in µs, with `wavelength` and `two_theta` `None`; the
  written table adds a `tof_us` column, and the CIF's `_refln` loop holds d and |F|² as for a
  scan. A constant-wavelength table and CIF are unchanged.
