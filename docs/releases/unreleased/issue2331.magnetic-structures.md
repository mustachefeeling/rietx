- **`isotropy.candidates` takes a commensurate k whose 2k is outside the
  reciprocal lattice** (#2331), such as (⅓, ⅓, 0) or (0, 7/10, 0), for one arm
  pair (k, −k) of the star. It used to refuse every such k. The magnetic cell,
  the groups (BNS), the domains and the powder classes come out as they do at
  the other k, and the printed table says how many arms the star has and that
  several arms at once are not enumerated. Give the k exactly (`Fraction(1, 3)`
  or `"1/3"`): a float is refused there by name. `magnetic_supercell` states
  these candidates; `solve_magnetic` and `distortion_candidates` do not take
  such a k yet. Results at k = 0 and at 2k in the reciprocal lattice are
  unchanged.
