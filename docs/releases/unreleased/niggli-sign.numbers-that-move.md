- **A primitive monoclinic cell given in an oblique basis reduces to its obtuse angle.**
  The check `reduce_cell` makes on its result (#2243) counted a parameter within ε of
  zero as positive, so a reduced cell with two right angles could come back with the third
  one acute: 69.08° for 110.92° on a cell near the tie |a·c| = a²/2, re-set by a basis
  with elements up to 13. The check now reads each sign as Grosse-Kunstleve, Sauter &
  Adams (2004) state it. The lattice was right either way; its reduced form was not unique.
