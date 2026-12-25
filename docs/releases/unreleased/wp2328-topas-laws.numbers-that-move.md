- **A TOPAS time-of-flight law is no longer read as the number written after it** (#2587, WP-2328).
  `prm w = 3D_spacing;: 4.5` read as a width of 4.5 µs at every d, for want of a space, and now reads as the law. A law in `Xo`, `Th`, `H`, `K`, `L` or `M`, and a law in a macro's argument (`TOF_PV(, = 30 D_spacing;: 45, …)`), read as that number too, and are now refused: rietx's law takes d alone.
  Two phases of one dataset that give a `local` of one name different laws are now refused, where the first was read for both.
  In every TOPAS file, a name that follows its factor with no space (`a = 2edge;`) now carries its refine flag and its tie.
