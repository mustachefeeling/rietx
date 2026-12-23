# Total scattering

This page gives `read_pdf`, which reads a reduced total-scattering file, `transform_sq`, which makes a G(r) from an S(Q), and the types they return and a structure needs.
A total-scattering measurement is reduced to a structure function on a Q axis and transformed into the pair distribution function (PDF), G(r), on a distance axis.
Neither is a powder pattern, so `read_pattern` refuses these files ([Pattern files](pattern-files.md)).

## Read a file

`rx.read_pdf(path)` returns a `PDFData` for G(r) and an `SQData` for S(Q) or F(Q).

<!-- api-doc: no-exec — it needs a reduced file on disk -->
```python
import rietx as rx

gr = rx.read_pdf("sample.gr", qmin=0.5, qmax=25.0)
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

## What a structure needs for G(r)

rietx computes the G(r) of a crystal from its pairs of atoms, with the equations on [the theory page](../theory/pair-distribution.md).
The cell, coordinates, occupancies and displacements are the `Phase`'s own.
This part computes one phase, and no fit uses it yet.

The model ends in Q where the data do, so it takes `ReductionRecord.qmin`, `ReductionRecord.qmax`, `ReductionRecord.rule` and `ReductionRecord.window` from the G(r)'s record.
`transform_sq` fills those in, with the number of points and whether their steps were even.
For a G(r) from a file, state `qmin` and `qmax` to `read_pdf`, and the model takes the integral between them.
A G(r) summed over uneven steps needs its S(Q) as well.
Where the header says F(Q) was damped before the transform, the file is refused, and `transform_sq` makes the G(r) from its S(Q).
A neutron G(r) whose record and header state no cutoff is compared with the sum over pairs alone, and an X-ray one is refused, because its peak shapes depend on the cutoff.

A partly occupied site counts by its occupancy.
Two atoms listed closer than 0.7 Å are alternatives on one site, since no bond is that short, and make no pair with each other.
Two that close whose occupancies sum to more than 1 are refused.
The halves of a site split wider than that are counted as a pair, whatever `disorder_group` says, and give a false peak at the distance between them.
Start the range you compare above it.

`Phase.pdf` holds the phase's other terms as a `PDFTerms`, and a powder pattern does not read them:

| Field | Is |
|---|---|
| `PDFTerms.delta1`, `PDFTerms.delta2` | δ₁ in Å and δ₂ in Å²: near atoms move together, so their peaks are sharper (doi:10.1103/PhysRevB.67.104301) |
| `PDFTerms.sratio`, `PDFTerms.rcut` | the older way to sharpen them: σ is multiplied by `sratio` for pairs closer than `rcut` Å. With `rcut` set the deltas are held, and without it `sratio` is |
| `PDFTerms.spdiameter` | the diameter of a spherical particle in Å, which fades G(r) to zero there (doi:10.1107/S0108767309009714), or `None` for a large crystal |

A `PDFInstrument` holds what the measurement adds:

| Field | Is |
|---|---|
| `PDFInstrument.kind` | `"pdf_neutron"` or `"pdf_xray"`, which has to be the data's radiation |
| `PDFInstrument.scale` | the factor on the whole of G(r) |
| `PDFInstrument.envelope` | a `GaussianEnvelope`: `GaussianEnvelope.qdamp`, in Å⁻¹, damps G(r) by $\exp(-r^2 q^2/2)$ with $q$ its value. `GaussianEnvelope.kind` is `"gaussian"` |
| `PDFInstrument.qbroad`, `PDFInstrument.qbroad_form` | the broadening that grows with distance, in Å⁻¹, and the form of it |

Published values of `qbroad` come in two forms, and one number means different widths under each.
`"multiplicative"` multiplies the pair's own variance by 1 + `qbroad`²r², and `"additive"` is $\sigma^2 + Q_\mathrm{broad}^2 r^2$ (doi:10.1107/S0021889803026670).
`PDFInstrument.qbroad_form` therefore has no default, and a non-zero or varying `qbroad` without it is refused.
Only `"multiplicative"` is computed so far.

A pair whose σ² is zero or below, or whose σ is under 0.01 Å, has no peak to draw, and the model refuses it with `PDF_WIDTH_NONPOSITIVE` and the pair's name.
Zero displacements do that, and so does a δ too large for the shortest bond.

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
| `ReductionRecord.rule`, `ReductionRecord.window`, `ReductionRecord.n_q`, `ReductionRecord.dq`, `ReductionRecord.q_even` | the rest of a transform rietx made: the rule, the window (`"none"` where none was applied), the number and mean spacing of the points, and whether their steps were even |
| `ReductionRecord.quadrature_endpoint_rms` | what the choice of rule is worth, over the root mean square of G(r) |
| `ReductionRecord.dr_nyquist` | π divided by `ReductionRecord.qmax`, the r step a G(r) has to stay under to keep all it holds |
