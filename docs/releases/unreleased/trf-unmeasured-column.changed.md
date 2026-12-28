- `solver="trf"` leaves a parameter the pattern does not measure where you put it.
  The origin of the only rigid body of a phase in P 1 ended up to 37 cells away, at the
  same fit, because SciPy's solver spent its whole step on the column that is zero. The
  default solver never moved it.
