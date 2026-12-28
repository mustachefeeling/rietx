- `solver="trf"` leaves a parameter where you put it when its column is exactly zero, as the
  default solver does. The origin of the only rigid body of a phase in P 1 ended up to 37
  cells away, at the same fit, because SciPy's solver spent its whole step on that column.
  A stage with no other free parameter now converges at once, where it ran to `max_iter`.
