- **A fit with a one-sided tail (`tail_extent`) runs on the compiled kernels** (WP-2351).
  `rietx-kernels` 1.6.0 carries the tail twins of the four profile kernels, and a residual on the lab LaB6 pattern falls from 199 to 12 ms (one machine, darwin/arm64).
  A tail fit on the kernels lands within a stated bound of the numpy path's (`RIETX_COMPILED=0`), not on its bits; a fit with no tail is unchanged.
