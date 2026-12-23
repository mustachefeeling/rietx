# Total scattering

This page gives `read_pdf`, which reads a reduced total-scattering file, `transform_sq`, which makes a G(r) from an S(Q), and the types they return.
A total-scattering measurement is reduced to a structure function on a Q axis and transformed into the pair distribution function (PDF), G(r), on a distance axis.
Neither is a powder pattern, so `read_pattern` refuses these files ([Pattern files](pattern-files.md)).

## Read a file

`rx.read_pdf(path)` returns a `PDFData` for G(r) and an `SQData` for S(Q) or F(Q).

<!-- api-doc: no-exec — it needs a reduced file on disk -->
```python
import rietx as rx

gr = rx.read_pdf("sample.gr", qmax=25.0)
sq = rx.read_pdf("sample.sq")
print(gr.record.header_qmax, [d.code for d in sq.diagnostics])
```

rietx reads three functions, each in one convention:

| `function=` | Function | Unit |
|---|---|---|
| `"G_pdf"` | G(r) = 4πr[ρ(r) − ρ₀] | Å⁻² |
| `"S_fz"` | the Faber-Ziman S(Q), which tends to 1 | none |
| `"F_reduced"` | F(Q) = Q[S(Q) − 1] | Å⁻¹ |

These are the definitions of Keen {cite}`keen2001` and of Farrow and coworkers {cite}`farrow2011`.
A PDFgetX2 file whose header does not say `weight_isa=1` and `weighttype=0` was normalised another way, and is refused.

A file from PDFgetX2, PDFgetX3 or PDFgetN says which it holds, and so does an `#L` label with the unit Å⁻² or Å⁻¹ on its second column.
Any other file states a letter and not a convention, so `read_pdf` refuses it until you pass `function=`.
A `function=`, `radiation=` or `composition=` that contradicts the file raises and quotes both.
A composition is compared by its atom fractions, so `{"Si": 1, "O": 2}` agrees with a header that writes 0.3333 and 0.6667.
A file with two blocks of numbers is refused, because each block is a function of its own.

The limits `qmin=` and `qmax=` of a G(r) are yours to declare, in Å⁻¹.
The header's own limits are recorded and never used, because a header can name a limit past the last point measured.

## Make G(r) from S(Q)

`rx.transform_sq(sq, qmax=25.0)` returns the `PDFData` for an S(Q) or F(Q), as a sum over the file's own points {cite}`farrow2011`:

$$
G(r) = \frac{2}{\pi} \sum_k F(Q_k)\, M(Q_k) \sin(Q_k r)\, \Delta Q_k .
$$

M(Q) is 1, or with `window="lorch"` it is sin(πQ/Q′)/(πQ/Q′), where Q′ is the last point used {cite}`lorch1969`.

<!-- api-doc: no-exec — it needs a reduced file on disk -->
```python
sq = rx.read_pdf("sample.sq")
gr = rx.transform_sq(sq, qmax=25.0)
print(gr.record.qmax, gr.record.quadrature_endpoint_rms)
```

| Argument | Is |
|---|---|
| `qmin`, `qmax` | the limits in Å⁻¹; where the data end more than a step before `qmax`, `PDF_QMAX_CLIPPED` says so |
| `r`, `rmax` | the distances in Å, or how far to run in steps of 0.01 Å (20 Å unless you say) |
| `rule` | `"rectangle"` gives each point its spacing, as PDFgetX2 and PDFgetX3 do; `"trapezoid"` halves the first and the last |
| `window` | `"none"`, or `"lorch"`, which trades termination ripples for width |

The sum starts at `qmin` or at the first point of the S(Q), and nothing is extrapolated below the data.
The esds of S(Q) go through the same sum (doi:10.1107/S0108767391011327) when every point used above Q = 0 has one, and G(r) has none otherwise.
G(0) is 0 whatever S(Q) is, so a grid that starts at r = 0 has no esd there.
They are the diagonal only, and neighbouring points of G(r) are correlated.

`compare_transform(sq, gr, qmax=25.0)` says how far a file's G(r) is from the transform of its S(Q), as a `TransformComparison`.
It takes the cutoffs, rule and window from the G(r)'s record where `transform_sq` made it.
A difference has several possible causes, which these numbers do not tell apart: another cutoff, rule, window or scale, or a G(r) changed after it was made.

| Field | Is |
|---|---|
| `TransformComparison.relative_rms` | the root-mean-square difference over that of G(r), at the stated cutoff and scale 1 |
| `TransformComparison.max_deviation` | the largest difference over the root mean square of G(r) |
| `TransformComparison.best_relative_rms`, `TransformComparison.best_scale`, `TransformComparison.best_qmax` | the closest the two come with any point of the S(Q) as the cutoff, and the scale and cutoff that do it |
| `TransformComparison.qmin`, `TransformComparison.qmax`, `TransformComparison.header_qmax` | the cutoffs used, and the upper one the G(r)'s header states |
| `TransformComparison.rule`, `TransformComparison.window` | the rule and the window used |
| `TransformComparison.rmin`, `TransformComparison.rmax` | the distances compared |
| `TransformComparison.diagnostics` | `PDF_QMAX_CLIPPED`, where the data end more than a step before the cutoff asked for |

## The data

| Name | Is |
|---|---|
| `PDFData.r`, `PDFData.g` | the distances in Å and G(r) in Å⁻² |
| `PDFData.convention` | always `"G_pdf"` |
| `SQData.q`, `SQData.values` | Q in Å⁻¹, and the function as the file holds it |
| `SQData.convention` | `"S_fz"` or `"F_reduced"`, which `values` is |
| `PDFData.sigma`, `SQData.sigma` | the file's esds, a missing one as NaN, or `None` where the file has no usable one |
| `PDFData.record`, `SQData.record` | the `ReductionRecord` |
| `PDFData.metadata`, `SQData.metadata` | the file's name |
| `PDFData.diagnostics`, `SQData.diagnostics` | what the reader found, such as esds that are absent or have gaps |

`PDFData.r_values`, `PDFData.g_values` and `SQData.q_values` give the columns as arrays.
`SQData.f` and `SQData.s` give F(Q) and S(Q) from whichever was stored, and `SQData.sig_f` gives the esd of F(Q).
`PDFData.sig` gives the esds only when every point has a positive one, and `None` otherwise.
`PDFData.sigma_gaps` and `SQData.sigma_gaps` list the ranges without one.
No Poisson value stands in for a missing esd, because G(r) is signed and is not a count.

## The reduction record

`ReductionRecord` keeps what the file says about how it was made, and `None` always means not stated.

| Field | Is |
|---|---|
| `ReductionRecord.writer`, `ReductionRecord.writer_version` | the program whose header the file carries |
| `ReductionRecord.labels` | the first two column labels, as written |
| `ReductionRecord.radiation`, `ReductionRecord.wavelength` | `"xray"` or `"neutron"`, and the wavelength in Å |
| `ReductionRecord.composition` | the atoms of each element, in the file's own amounts |
| `ReductionRecord.normalisation` | the divisor of S(Q): `"<f>^2"` is Faber-Ziman |
| `ReductionRecord.header_qmin`, `ReductionRecord.header_qmax`, `ReductionRecord.header_qmaxinst` | the limits the header states |
| `ReductionRecord.rpoly` | the distance under which PDFgetX3's polynomial correction can leave artefacts, in Å |
| `ReductionRecord.header_rho0` | the header's number density, often a program default |
| `ReductionRecord.corrections` | PDFgetX2's correction switches |
| `ReductionRecord.sigma_source` | where the esds came from: `"file"`, `"propagated"` through the transform, or `None` |
| `ReductionRecord.qmin`, `ReductionRecord.qmax` | the limits G(r) was transformed between |
| `ReductionRecord.rule`, `ReductionRecord.window`, `ReductionRecord.n_q`, `ReductionRecord.dq` | the rest of a transform rietx made: the rule, the window (`"none"` where none was applied), and the number and mean spacing of the points |
| `ReductionRecord.quadrature_endpoint_rms` | what the choice of rule is worth, over the root mean square of G(r) |
| `ReductionRecord.dr_nyquist` | π divided by `ReductionRecord.qmax`, the r step a G(r) has to stay under to keep all it holds |
