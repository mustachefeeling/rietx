- **A refused rigid-body fit names its floating origin.** A phase in a polar group (P 1
  included) that holds one rigid body and declares no `floating_origin` can still stop with
  `RIGID_BODY_TEMPLATE_DRIFT`. The message now gives the free directions and the call that
  fixes them, `Refinement.hold_floating_origin()`.
