- A joint fit refuses a rigid body's turn that is shared in some directions and
  per-pattern in others (`Declaration(per_pattern=["phases.0.rigid_bodies.0.rotation.2"])`).
  Such a fit converged up to 0.20° off, by an amount that depended on the number of
  stages, or stopped with an internal error where the joint fit solves in blocks. Make the
  whole turn per-pattern, or share all of it.
