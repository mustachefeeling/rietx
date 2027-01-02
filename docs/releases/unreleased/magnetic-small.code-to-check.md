- **A satellite row of `reflection_table` states no intensity after a Rietveld fit.** With a
  propagation vector declared and no moment, `ReflectionRow.intensity` and `relative_intensity`
  read 0 on every satellite, as if it had been calculated. They are now `None`, and the written
  table leaves the cells empty. A Le Bail or Pawley fit still gives them. Code that adds up
  `intensity` over the rows should skip `None`.
