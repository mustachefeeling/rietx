# Total scattering

This page gives `read_pdf`, which reads a reduced total-scattering file, `transform_sq`, which makes a G(r) from an S(Q), `refine_pdf`, which refines a structure against a G(r), and the types they take and return.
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
It computes one phase.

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
| `PDFTerms.sratio`, `PDFTerms.rcut` | the older way to sharpen them: the σ the atoms give is multiplied by `sratio` for pairs closer than `rcut` Å, and an additive broadening is not. With `rcut` set the deltas are held, and without it `sratio` is |
| `PDFTerms.spdiameter` | the diameter of a spherical particle in Å, which fades G(r) to zero there (doi:10.1107/S0108767309009714), or `None` for a large crystal |

A `PDFInstrument` holds what the measurement adds:

| Field | Is |
|---|---|
| `PDFInstrument.kind` | `"pdf_neutron"` or `"pdf_xray"`, which has to be the data's radiation |
| `PDFInstrument.scale` | the factor on the whole of G(r) |
| `PDFInstrument.envelope` | a `GaussianEnvelope`: `GaussianEnvelope.qdamp`, in Å⁻¹, damps G(r) by $\exp(-r^2 q^2/2)$ with $q$ its value. `GaussianEnvelope.kind` is `"gaussian"` |
| `PDFInstrument.broadening` | the broadening that grows with distance: an `AdditiveBroadening`, a `MultiplicativeBroadening`, or `None` for none |
| `AdditiveBroadening.dq_over_q` | the relative Q resolution σ(ΔQ/Q), a standard deviation with no unit. `AdditiveBroadening.kind` is `"additive"` |
| `MultiplicativeBroadening.qbroad` | PDFgui's $Q_\mathrm{broad}$, in Å⁻¹. `MultiplicativeBroadening.kind` is `"multiplicative"` |

Two different numbers are called Q broadening, and `PDFInstrument.broadening` says which one you have.
`"additive"` takes the relative Q resolution σ(ΔQ/Q), which has no unit and adds its square times r² to the variance of every pair (doi:10.1107/S0021889803026670).
`"multiplicative"` takes PDFgui's $Q_\mathrm{broad}$ in Å⁻¹, which multiplies the pair's own variance by $1 + Q_\mathrm{broad}^2 r^2$, so it also depends on how much the atoms move.
The first describes the instrument where its resolution is close to proportional to Q.
Calibrated on a standard, it can be held on a sample fitted over the same range; free it once to see whether it stays, since a pattern merged from detectors of different resolution gives another value for another range.
The second can be held only if the sample's displacements are those of the standard; otherwise refine it on the sample.
For a standard with one kind of site the two convert: the first is the second times √(2U) of the standard.
The program a published number was used in does not prove which one it is.
If you cannot tell, refine it.

<!-- api-doc: no-exec — it needs the structure and data of the next section -->
```python
instrument = rx.PDFInstrument(
    kind="pdf_neutron",
    broadening=rx.AdditiveBroadening(dq_over_q=rx.Parameter(value=0.002)))
```

A pair whose σ² is zero or below, or whose σ is under 0.01 Å, has no peak to draw, and the model refuses it with `PDF_WIDTH_NONPOSITIVE` and the pair's name.
Zero displacements do that, and so does a δ too large for the shortest bond.
The width judged is the atoms' own, before an additive broadening, which would hide such a δ.

## Refine a structure

`rx.refine_pdf` refines a structure and a `PDFInstrument` together and returns a `PDFResult`.
The models you pass are left as they were.

<!-- api-doc: no-exec — it needs a reduced file on disk -->
```python
sq = rx.read_pdf("sample.sq")
gr = rx.transform_sq(sq, qmax=25.0)
structure = rx.Structure.from_cif("sample.cif")
instrument = rx.PDFInstrument(kind="pdf_xray")
fit = rx.refine_pdf(
    structure, instrument, gr, sq=sq, rmin=1.5, rmax=20.0, extension=20.0,
    stages=[["instrument.scale"], ["instrument.envelope.qdamp"],
            ["phases.0.cell.*"],
            ["phases.0.atoms.*.dof.*", "phases.0.atoms.*.biso"]])
print(fit.statistics.rw, fit.statistics.esd_basis)
```

Free the scale first, on its own: where the scale of the S(Q) is arbitrary, it can be a hundred times off the 1 that an instrument starts with, and a fit that frees the damping beside it then takes more steps to the same answer.

| Argument | Is |
|---|---|
| `sq` | the S(Q) that `transform_sq` made the G(r) from, which brings its esds. Another S(Q) is refused |
| `stages` | the rows to free, a list of paths or globs at a time, each kept free after its stage. Nothing else is free, and a row flagged `vary=True` that no stage names is refused, as is one that a G(r) does not depend on, such as the scale of the phase. Without it, the rows flagged `vary=True` refine in one stage. A path that frees nothing is refused, and a pattern that frees nothing is a `STAGE_PATH_NOT_FREE` |
| `rmin`, `rmax` | the distances to fit, in Å |
| `extension` | how far past `rmax` the crystal is carried before the cut in Q, in Å. It has no default, and is needed where the data state a cutoff: [the table](../theory/pair-distribution.md#the-cutoff-and-the-form-factors) shows what each value leaves out, and 20 left 0.0012 of the curve or less at a `qdamp` of 0.05 Å⁻¹ |
| `weighting` | `"exact"`, X-ray form factors at every Q, or `"f0"`, their value at Q = 0 |
| `peak_shape` | `"debye"` or `"pdffit"`, or `None` for the one that belongs with the weighting |

A `PDFRefinement` does the same in two steps, `rx.PDFRefinement(structure, instrument, extension=20.0).fit(gr)`, and keeps the refined models as `PDFRefinement.structure` and `PDFRefinement.instrument`, for a next fit.
What it was built with is on `PDFRefinement.weighting`, `PDFRefinement.peak_shape` and `PDFRefinement.extension`.
`PDFRefinement.fit` also takes `max_nfev`, the evaluations one solve may make, and `max_compiles`, the times the pairs may be listed again in one stage.

The atom pairs are listed at the starting values and listed again at the refined ones, until that no longer changes the fit.
`PDF_PAIRS_UNSETTLED` says when it still did.
Special positions, the ties that symmetry makes and anisotropic displacements work as they do for a powder pattern.
There is no way to tie two parameters yourself yet.
A parameter on its bound keeps an esd, which is the one it would have without the bound.
A value that G(r) is even about has none, as `qdamp` at 0 or a right angle that symmetry does not fix.
A `biso` stops where a pair would have no width left to draw, and `PDF_WIDTH_NONPOSITIVE` says when the fit wanted to go further.
It also stops where the tail of a peak would be longer than the data and `extension` together, and `BOUND_HIT` says so.
With a broadening free too, the two can grow past that together, and the fit ends with `PDF_PAIRS_UNSETTLED`.
A restraint is weighed against the esds of the data, so a G(r) without esds refuses one.
`PDFResult.restraints` lists what each one asks for and what the refined structure gives.
A restraint that names no image takes the nearest one, chosen again each time the pairs are listed.
Where its target is longer than the way to the midpoint of two images, it drives the atom from one to the other and back: `PDF_PAIRS_UNSETTLED` then names the restraint and both images, and `op_index` and `translation` say which is meant.
`floating_origin="hold"` fixes the origin of a polar cell, and `"centroid"` is refused.
A factor on all the occupancies is a factor on the scale, so those do not refine together.

### The esds

G(r) is a sine transform of an S(Q) that ends at $Q_\mathrm{max}$, so its points are not independent, and a range of $r$ holds at most $(r_\mathrm{max} - r_\mathrm{min})\,Q_\mathrm{max}/\pi$ of them {cite}`farrow2011`.
The fit uses every point, and `PDFStatistics.esd_basis` says how its esds allow for that:

| `esd_basis` | When | How |
|---|---|---|
| `"covariance"` | `sq` is given and every point of it has an esd | the esds of S(Q) are carried through the transform and the fit into the parameters, with all their correlations |
| `"nyquist"` | the data state a `qmax` | points a little under π/`qmax` apart are counted, with the correlation that the cutoffs and the window give even noise, and nothing is interpolated |
| `None` | the data state no `qmax`, hold no more independent points than there are free parameters, or have uneven steps and no esds from the S(Q) | there are no esds, and `PDF_NO_ESDS` says why |

[The theory page](../theory/pair-distribution.md#esds-of-a-fit) has the equations and how well each was found to hold.

| Field | Is |
|---|---|
| `PDFResult.status` | `"converged"`, or `"max_iter"` where the last solve ran out of evaluations |
| `PDFResult.parameters`, `PDFResult.free_paths`, `PDFResult.correlation` | the rows the fit could move with their esds, the free ones, and the correlations between those |
| `PDFResult.kept_by_setting` | the rows a stage asked for that stayed fixed because their own `vary` is `False` |
| `PDFResult.structure`, `PDFResult.instrument` | the refined models |
| `PDFResult.r`, `PDFResult.g_obs`, `PDFResult.g_calc`, `PDFResult.sigma` | the points fitted |
| `PDFResult.weighting`, `PDFResult.peak_shape`, `PDFResult.extension`, `PDFResult.record` | what the model was, and what the data were |
| `PDFResult.n_iterations`, `PDFResult.n_compiles` | the evaluations made, and the times the pairs were listed |
| `PDFResult.restraints` | each restraint's value, target and deviation over its σ, or `None` where the structure has none |
| `PDFResult.diagnostics`, `PDFResult.provenance` | what the fit found, and the version that ran it |
| `PDFResult.statistics`, `PDFResult.support` | the `PDFStatistics` and `PDFSupport` below |
| `PDFStatistics.rw` | √(Σw(`g_obs` − `g_calc`)²/Σw `g_obs`²) over every point fitted |
| `PDFStatistics.n_points`, `PDFStatistics.n_independent`, `PDFStatistics.oversampling` | the points fitted, the independent ones among them at most, and the first over the second |
| `PDFStatistics.n_covariance_points`, `PDFStatistics.covariance_step`, `PDFStatistics.covariance_step_over_nyquist` | the points the esds were computed on, their widest step in Å, and that over π/`qmax` |
| `PDFStatistics.rw_nyquist` | `rw` over those points |
| `PDFStatistics.chi2_red` | χ² over its expected value, or `None` for a G(r) without esds |
| `PDFStatistics.esd_calibration` | what the esds have been tested on |
| `PDFStatistics.folded` | what the damping leaves of the nearest pairs that the steps of S(Q) fold into the range and the model does not reach. A larger `extension` brings them in |
| `PDFSupport.n_independent`, `PDFSupport.n_structural_parameters`, `PDFSupport.independent_per_parameter` | the independent points, the structural parameters freed, and the first over the second |

`rw` values of two G(r) compare only where the range, the cutoff and the weights are the same.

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
