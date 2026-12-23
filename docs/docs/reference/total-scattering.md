# Total scattering

This page gives `read_pdf`, which reads a reduced total-scattering file, and the types it returns.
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

These are the definitions of Keen, 2001 (doi:10.1107/S0021889800019993), and Farrow et al., 2011 (doi:10.1103/PhysRevB.84.134105).
A PDFgetX2 file whose header does not say `weight_isa=1` and `weighttype=0` was normalised another way, and is refused.

A file from PDFgetX2, PDFgetX3 or PDFgetN says which it holds, and so does an `#L` label with the unit Å⁻² or Å⁻¹ on its second column.
Any other file states a letter and not a convention, so `read_pdf` refuses it until you pass `function=`.
A `function=`, `radiation=` or `composition=` that contradicts the file raises and quotes both.
A composition is compared by its atom fractions, so `{"Si": 1, "O": 2}` agrees with a header that writes 0.3333 and 0.6667.
A file with two blocks of numbers is refused, because each block is a function of its own.

The limits `qmin=` and `qmax=` of a G(r) are yours to declare, in Å⁻¹.
The header's own limits are recorded and never used, because a header can name a limit past the last point measured.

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
| `ReductionRecord.sigma_source` | where the esds came from, `None` with none |
| `ReductionRecord.qmin`, `ReductionRecord.qmax` | the limits G(r) was transformed between |
| `ReductionRecord.dr_nyquist` | π divided by `ReductionRecord.qmax`, the r step a G(r) has to stay under to keep all it holds |
