- In a joint fit, `STEPHENS_STRAIN_NOT_POSITIVE` and `PEAK_WIDTH_NOT_POSITIVE` name a coefficient
  that each pattern has as `pattern.<h>.…`, one finding per pattern. They named it bare, and only the
  first pattern's was reported. A shared coefficient is still named once, bare.
- `weights=` on a joint fit refuses a NaN or infinite weight, and names the entry.
