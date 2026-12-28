- A joint fit refuses to start a stage that frees a rigid body's turn in directions of
  which some are shared and some per-pattern, as
  `Declaration(per_pattern=["phases.0.rigid_bodies.0.rotation.2"])` does with the whole
  turn free. Such a fit converged up to 0.20° off, by an amount that depended on the number
  of stages, or stopped with an internal error where the joint fit solves in blocks. Make
  the whole turn per-pattern, share all of it, or free one direction alone, which is exact.
