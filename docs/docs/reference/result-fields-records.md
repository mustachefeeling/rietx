# Absorption and restraint fields

This page says what each field of an `AbsorptionCorrection` and a `RestraintRow` holds, and what it means when it is empty.
A Rietveld fit that was asked for a specimen absorption correction has the first on `RefinementResult.absorption`, and one with soft restraints has the second in `RefinementResult.restraints.rows`.
A joint fit has both per pattern, on `patterns[h].absorption` and `patterns[h].restraints`.
A time-of-flight bank has no absorption record even where the correction ran, because µ changes with the wavelength along the pattern.
[The refinement result](result.md#absorption-correction) shows both in use, and the other fields are on [Result fields](result-fields.md).
The entries are generated from `rietx.help.RESULT_FIELD_HELP`, as those are.

```{include} ../_generated/result-fields-records.md
```
