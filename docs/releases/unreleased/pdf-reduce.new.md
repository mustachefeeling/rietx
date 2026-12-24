- `reduce_total_scattering` makes an S(Q) from X-ray or constant-wavelength neutron counts (#192): blanks,
  polarisation, and a polynomial in Q for what is left. `ReductionRecord.reduction` keeps every number with
  its origin, and `changes=` reduces again with one of them changed. `refine_pdf` puts its model through the
  same polynomial. The scale is arbitrary, so no coordination number comes from it.
