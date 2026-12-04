- **A fit with the monochromator box runs on the compiled kernels** (WP-2324).
  `rietx-kernels` 1.6.0 adds the box twins of the four profile kernels, and rietx's pin rises to `rietx-kernels>=1.6,<2`; a 1.5 wheel is declined whole, with the one warning naming the pin.
  The box's `erf` and `erfc` come from the `libm` crate and numpy's from scipy, so a box fit on the kernels lands within a stated bound of the numpy path's (`RIETX_COMPILED=0`), not on its bits; a fit with no box is unchanged.
