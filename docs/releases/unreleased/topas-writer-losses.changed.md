- **The TOPAS writer no longer drops a propagation vector under `p1_expand=True`, or a `free=` entry without a word.**
  A phase with its own `propagation_vector` was restated in P 1, which clears the field, and the file was written as if none had been stated. It is now refused by name, as it is without `p1_expand`. A supercell that records its parent k writes as before.
  `free=` takes full dot-paths, so a pattern such as `*cell*` freed nothing. `TOPAS_FIELD_NOT_WRITTEN` now names each entry that names no parameter.
