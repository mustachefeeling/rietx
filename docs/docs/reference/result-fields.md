# Result fields

This page says what each field of a `RefinementResult`, a `StageResult`, and the report's `ResidualPeak`, `TOFResidualPeak`, `FlankEvidence` and `StrainAnalysis` holds, and what it means when it is empty.
Two more pages hold the [series result fields](result-fields-series.md) and the [absorption and restraint fields](result-fields-records.md).

A number in a field costs nothing until you read it, so a statistic that does not tell one fit from another is kept in a field and explained here, not raised as a diagnostic on every run.
The entries are generated from `rietx.help.RESULT_FIELD_HELP`.
[The refinement result](result.md) and the [report reference](report.md) show the same types in use.

## Looking one up in code

`rietx.help.explain` takes a result field, named `Type.field`, or a diagnostic code, and returns its entry.
A name this version does not describe, such as a code read from an older file, returns `None`.

```python
from rietx.help import explain

entry = explain("RefinementResult.status")
print(entry.title)
print(explain("NO_SUCH_CODE"))
```

```text
Solver exit
None
```

```{include} ../_generated/result-fields.md
```
