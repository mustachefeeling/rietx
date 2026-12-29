# Absorption and restraint fields

This page says what each field of an `AbsorptionCorrection` and a `RestraintRow` holds, and what it means when it is empty.
A fit has the first on `RefinementResult.absorption` when its specimen had a dimension, and the second in `RefinementResult.restraints.rows` when it carried soft restraints.
[The refinement result](result.md#absorption-correction) shows both in use, and the other fields are on [Result fields](result-fields.md).
The entries are generated from `rietx.help.RESULT_FIELD_HELP`, as those are.

```{include} ../_generated/result-fields-records.md
```
