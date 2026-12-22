- **The powder class of a modulated model** (issue #678, provisional).
  `isotropy.powder_visible(F, group, kind, ...)` takes a model's satellite amplitudes summed over sites, on a superspace group, and returns what a powder pattern sees of them, one Laue invariant per satellite row.
  `powder_visible_relations` compares two families of such models with `powder_equivalent`'s certificates and draws.
