- **`score_kvector` and `score_kgrid` count each satellite line once.** `n_positions` counted
  two orbits on one line twice when their 2θ differed in the last digit (61 for 44 lines in one
  P -3 cell). Matches and scores were right. A list of `ObservedPeak` is now read as the
  `PeakList` holding it, and `harmonics=1` is refused with the form to use.
