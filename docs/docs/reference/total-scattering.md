# Total scattering

This page gives `read_pdf`, which reads a reduced total-scattering file, `reduce_total_scattering`, which makes an S(Q) from counts, `read_tof_counts`, which reads time-of-flight counts for it, `transform_sq`, which makes a G(r) from an S(Q), `refine_pdf`, which refines a structure against a G(r), and the types they take and return.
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

## Make S(Q) from counts

`rx.reduce_total_scattering(sample, model, blanks=...)` returns the `SQData` for X-ray or neutron counts, by the polynomial route {cite}`juhas2013`.
[The theory page](../theory/pair-distribution.md#from-counts-to-s-q) has the equations.

<!-- api-doc: no-exec — it needs measured patterns on disk -->
```python
model = rx.ReductionModel(
    radiation="xray", composition={"Ce": 1, "O": 2},
    wavelength=rx.ReductionNumber(value=0.1617, origin="measured"),
    qmin=0.8, qmax=24.0,
    polarization=rx.PolarizationCorrection(on=False),
    polynomial=rx.PolynomialCorrection(r_poly=2.2),
    blanks={"capillary": rx.BlankCorrection(scale=0.1)})
counts = {"capillary": rx.read_pattern("capillary.xy")}
sq = rx.reduce_total_scattering(rx.read_pattern("sample.xy"), model, blanks=counts)
gr = rx.transform_sq(sq, qmax=24.0)
print(sq.record.reduction)
```

To change one number and reduce again, pass the record back with `changes`:

<!-- api-doc: no-exec — it needs measured patterns on disk -->
```python
sq2 = rx.reduce_total_scattering(
    rx.read_pattern("sample.xy"), sq.record.reduction, blanks=counts,
    changes={"blanks.capillary.scale": 0.12})
```

The sample and the blanks are `PatternData` against 2θ, or a `QCounts` where the integration program wrote Q.
[Time-of-flight counts](#time-of-flight-neutron-counts) need more, and have a section of their own.
A point is left out where a fit of the pattern would leave it out: in the pattern's own `excluded_regions`, or with an esd of 0 or less.
Where few counts were made, a good point can hold 0 counts with an esd of 0: set `nonpositive_sigma="poisson"` on that pattern, or a hole is refused that is none.
A blank has to be on the sample's points.
Nothing but time-of-flight banks, which have to be merged, is resampled onto an even grid of Q, because a value drawn between two points has a noise that its neighbours share, and peaks lose height.

The scale of the S(Q) is arbitrary, and `ReductionRecord.scale_is` says so.
A density, a packing fraction or a coordination number needs an absolute one, so none can be read from this S(Q) or its G(r).
The exception is a powder that was weighed and measured by [time of flight](#correct-for-the-powder-and-its-can), where `ReductionRecord.scale_is` can be `"absolute"`.
Read them with the polynomial off, as [that section](#correct-for-the-powder-and-its-can) says.
The X-ray form factors carry no resonant terms, so near an absorption edge of the sample the normalisation is off.

### Choose the reach of the polynomial

`PolynomialCorrection.r_poly` says how fast the polynomial may vary: it takes off what a distance under `r_poly` would show in F(Q).

- For a fit with `refine_pdf`, put it a little under the shortest bond. The model goes through the same polynomial, so nothing of the crystal is lost.
- For a G(r) that another program will fit, about 0.9 Å is a compromise, and the value of the example in {cite}`juhas2013`. That program does not know what the polynomial took from the crystal, so more is lost the larger `r_poly` is, and more background is left the smaller it is. [The theory page](../theory/pair-distribution.md#from-counts-to-s-q) has a table.

How large the polynomial is says nothing about whether the inputs are right.
A blank left out can make it smaller.

### The numbers and where they came from

Every number is a `ReductionNumber`: a `Parameter` with an `origin`.
A bare number is taken as `"stated"`.

| `ReductionNumber.origin` | The number was |
|---|---|
| `"measured"` | found by a measurement of its own |
| `"stated"` | given by you, and no more said |
| `"tuned"` | adjusted by you to the result |
| `"refined"` | found by a fit |
| `"default"` | filled in by rietx |
| `"computed"` | worked out by rietx from the counts |

| `ReductionModel` field | Is |
|---|---|
| `ReductionModel.radiation` | `"xray"` or `"neutron"` |
| `ReductionModel.composition` | the atoms of each element, in any amounts |
| `ReductionModel.wavelength` | in Å; needed for counts against 2θ and for a polarisation correction |
| `ReductionModel.zero_shift` | in degrees, taken off 2θ; 0 by default |
| `ReductionModel.qmin`, `ReductionModel.qmax` | the limits in Å⁻¹, inside the data |
| `ReductionModel.blanks` | a `BlankCorrection` for each blank, by name |
| `ReductionModel.polarization` | a `PolarizationCorrection`; X-rays need one, on or off |
| `ReductionModel.polynomial` | a `PolynomialCorrection` |
| `ReductionModel.excluded_regions` | ranges to leave out, in the units of the counts' axis |
| `ReductionModel.gaps` | `"refuse"`, or `"bridge"` to join the points on either side of a hole by a straight line |
| `ReductionModel.tof` | a `TOFReduction`, for time-of-flight counts and only for them |
| `ReductionModel.outcome` | the `ReductionOutcome`, filled in by the reduction |

What has no default and is missing is refused in one message.
Two or more missing points in a row are refused unless `gaps="bridge"`, because a hole puts ripples in the whole of G(r).
A hole at `qmin` or `qmax` is always refused: move the limit to where the counts begin.

| Correction | Is |
|---|---|
| `BlankCorrection.scale` | the factor on the blank before it is subtracted, which rietx does not guess |
| `PolarizationCorrection.fraction` | K in K + (1 − K)cos²2θ. A pattern averaged over whole rings of an area detector has 0.5 whatever the beam. Where the integration program has applied the correction, set `on=False` |
| `PolynomialCorrection.r_poly` | in Å, as above |
| `BlankCorrection.on`, `PolarizationCorrection.on`, `PolynomialCorrection.on` | whether it is applied |
| `BlankCorrection.size`, `PolarizationCorrection.size`, `PolynomialCorrection.size` | the root mean square over Q of its term in S(Q), with the rest held |
| `BlankCorrection.effect`, `PolarizationCorrection.effect`, `PolynomialCorrection.effect` | the root-mean-square change of S(Q) without it, with the rest worked out again |

| Outcome | Is |
|---|---|
| `ReductionOutcome.level` | k, the factor on the counts: fitted, or what the amount of powder gives, where that was weighed or a part of `TOFReduction.sample` is on |
| `ReductionOutcome.terms`, `ReductionOutcome.coefficients` | how many terms the polynomial has, and their coefficients in S(Q) on Legendre polynomials over `qmin` to `qmax` |
| `ReductionOutcome.n_points`, `ReductionOutcome.n_excluded` | the points used, and those between the limits that were left out |
| `ReductionOutcome.bridged` | the holes joined by a straight line, in Å⁻¹: single missing points, and with `gaps="bridge"` longer ones |
| `ReductionOutcome.tof` | a `TOFOutcome`, for time-of-flight counts |
| `ReductionOutcome.sample`, `ReductionOutcome.blanks` | a `ReductionSource` for each set of counts |
| `ReductionSource.file`, `ReductionSource.fingerprint`, `ReductionSource.n_points`, `ReductionSource.has_esds` | the file, a fingerprint of its positions and counts, how many points it has, and whether it came with esds |
| `ReductionSource.file_wavelength` | the wavelength the file states, recorded and never used |

The model you pass is not altered, and can be edited like any other.
Assigning to the record of a reduction that was made is refused: reduce again with `changes` instead.
A new value for a number is `"stated"` and has no esd, unless you pass a `ReductionNumber` that says otherwise.

The esds of S(Q) are those of the counts and the blanks, carried through.
They hold counting noise only, not the uncertainty of the wavelength or of a blank's scale.
They also leave out the noise that the points share through the polynomial.
At the low end of an X-ray S(Q), where the counts are best, that can be many times the esd given.
In G(r) that noise lies below `r_poly`, where the esds `transform_sq` gives are too large.
`refine_pdf` works out the right ones from the polynomial.
Where the sample or a blank has none, S(Q) has none, and the diagnostic names which.

### Time-of-flight neutron counts

Give the counts of each bank in flight time, and `model.tof`.
Four runs go in: the sample, its empty can, the empty instrument, and a vanadium rod, whose nearly flat scattering measures the beam and the detectors.

<!-- api-doc: no-exec — it needs measured runs on disk -->
```python
run = {name: rx.read_tof_counts(f"{name}.gsa", exposure=1)
       for name in ("sample", "can", "empty", "vanadium")}
model = rx.ReductionModel(
    radiation="neutron", composition={"Si": 1}, qmin=1.0, qmax=30.0,
    polynomial=rx.PolynomialCorrection(r_poly=1.9),
    blanks={"can": rx.BlankCorrection(scale=1.0)},
    tof=rx.TOFReduction(vanadium=rx.VanadiumCorrection(radius_mm=3.0),
                        background=rx.BackgroundCorrection(),
                        pulse=rx.PulseCorrection(on=False)))
sq = rx.reduce_total_scattering(
    run["sample"], model, blanks={"can": run["can"]}, vanadium=run["vanadium"],
    background=run["empty"], calibration=rx.read_gsas_tof_iparm("banks.iparm"))
print(sq.record.reduction)
for number, bank in sq.banks.items():
    print(number, bank.q[0], bank.q[-1])
```

`rx.read_tof_counts(path, exposure=...)` reads every bank of a GSAS file whose banks are `TIME_MAP`, with the bin edges the file states.
A count is divided by the width of its bin, and a width guessed from bin centres is wrong wherever the step changes, so a bank of another type is refused.
Pass a list as `diagnostics=` to hear what the reader did, such as reading a bank whose header is commented out.
Where you know the edges, build a `TOFCounts` for each bank yourself.

| `TOFCounts` field | Is |
|---|---|
| `TOFCounts.edges` | the flight times in µs where the bins begin and the last one ends: one more than there are counts |
| `TOFCounts.intensity`, `TOFCounts.sigma` | the counts and their esds; a bin with an esd of 0 is refused inside the bank's limits |
| `TOFCounts.intensity_basis` | `"counts"` for the counts in a bin, `"density"` for counts per µs |
| `TOFCounts.exposure` | the run's proton charge or monitor sum, in one unit for every run, or 1 where the counts are already divided by it |
| `TOFCounts.metadata` | what the file says of the run |

These are refused: no vanadium run, no radius for its rod, a bank with no calibration that is not switched off, and an element whose absorption is a resonance.

#### Take off the pulse's lag

A neutron pulse rises and decays, so the mean of a peak lies later than its d-spacing says, by 1/β − 1/α.
`PulseCorrection` takes that off.
It is right only where the calibration's DIFC was refined together with that rise and decay, in this peak shape, and no file says whether it was.
So you have to state `on`.
With `on=True`, a bank whose calibration has no rise or decay is refused.

#### Correct for the powder and its can

`TOFReduction.sample` takes a `SampleCorrection`, with three parts:

- `SampleAbsorption`: the powder and its can keep part of the powder's scattering.
- `CanShading`: with the powder in it, the can scatters less into the detector than it did empty.
- `SampleMultiple`: some neutrons scatter more than once.

Say what the can is, and how much is known of the powder:

<!-- api-doc: no-exec — it needs the model and the runs above -->
```python
can = rx.SampleCan(blank="can", inner_radius_mm=4.0, outer_radius_mm=4.2, composition={"V": 1})
sample = rx.SampleCorrection(amount="unknown", can=can, density=2.329, fill_height_mm=40)
sq = rx.reduce_total_scattering(
    run["sample"], model, blanks={"can": run["can"]}, vanadium=run["vanadium"],
    background=run["empty"], calibration=rx.read_gsas_tof_iparm("banks.iparm"),
    changes={"tof.sample": sample})
found = sq.record.reduction.outcome.tof.sample
print(found.packing, found.normalisation, found.not_absolute)
```

| `SampleCorrection.amount` | Needs | Gives |
|---|---|---|
| `"weighed"` | `mass_g`, `density`, `fill_height_mm`, and `VanadiumCorrection.height_mm`, the height of the beam | an absolute scale, where nothing in `SampleOutcome.not_absolute` is against it |
| `"unknown"` | `density` | an arbitrary scale. The packing is what you state, or it is tuned until the integral of $Q^2 I(Q)$ in {eq}`pdf-tof-integral` is the one the density calls for, which brings S(Q) to 1 at high Q |

A tuned packing takes up any error in the radii, the density, the fill height or the amount of vanadium, so it is no measurement of the powder.

With a weighed powder, `SampleOutcome.normalisation` is the integral of $Q^2 I(Q)$ over the one the density calls for.
It is 1 where every input and correction is right.
In a made pattern of palladium powder with a B of 0.50 Å², each error gave:

| Error | `SampleOutcome.normalisation` | B in Å² |
|---|---|---|
| none | 1.00 | 0.50 |
| `SampleAbsorption` off | 0.83 | 0.48 |
| `CanShading` off | 0.97 | 0.50 |
| `SampleMultiple` off | 1.10 | 0.50 |
| a mass 20 % too high | 0.84 | 0.51 |

The cell was the same in all of them, so a good fit does not show that the corrections are right.

Refused: a packing above 1, a can wider than the beam you state, and a model with no can radii, can composition or density.
So is a powder whose μ times radius passes 20 at the longest wavelength used, since next to nothing gets out of it.
Without a run of the empty can, `PDF_CAN_NOT_SUBTRACTED` says that the can is still in S(Q), and the packing has to be stated.
It also has to be stated where the empty instrument or any other blank is not subtracted.

`SampleOutcome.not_absolute` also names each blank that is off, a blank or background scale other than 1, and each input with the origin `"tuned"` or `"refined"`.

`transform_sq` adds nothing below the first point of the S(Q).
A crystal scatters next to nothing coherently there, so G(r) comes out too high by $(\langle b^2\rangle/\langle b\rangle^2)\,(2/\pi)\int_0^{Q_\mathrm{min}} Q \sin(Qr)\,dQ$.
The first factor is 1 for one element.
Take that off before you read a coordination number: from 1 Å⁻¹ up, it added 0.66 to palladium's 12.
Reduce with `changes={"polynomial.on": False}` for it too.
The polynomial takes the slow part of the crystal's own G(r) with it, and with an `r_poly` of 1.9 Å the 12 read 9.7.
A fit with `refine_pdf` needs neither, because its model starts at the same Q and goes through the same polynomial.

#### What is left in

Recoil is not corrected, and neither are the parts of `TOFReduction.sample` that are off.
`TOFOutcome.not_corrected` names them all.
The formulas take the multiple scattering as the same in every direction, the beam as even, and the powder as level.
They leave out the steps that Bragg edges put into the absorption.
The polynomial takes off the slow part of what adds to S(Q).
What multiplies it, such as absorption, goes into the displacement parameters of a fit.

#### The numbers of a time-of-flight reduction

| `ReductionModel.tof` part | Is |
|---|---|
| `TOFReduction.vanadium` | the `VanadiumCorrection` |
| `TOFReduction.background` | the `BackgroundCorrection`: the empty instrument, taken off the sample, each blank and the vanadium |
| `TOFReduction.pulse` | the `PulseCorrection` |
| `TOFReduction.sample` | the `SampleCorrection`, or `None` to correct for neither the powder nor its can |
| `SampleCorrection.amount` | `"weighed"` or `"unknown"`, as above |
| `SampleCorrection.can` | the `SampleCan` |
| `SampleCorrection.mass_g`, `SampleCorrection.density` | the powder's mass in g, and the density of its crystal in g/cm³, not of the powder |
| `SampleCorrection.fill_height_mm` | the height of the whole column of powder, in mm, from the bottom edge of the beam up; the beam's where left out |
| `SampleCorrection.packing` | the share of the can's inside that is solid; tuned where left out |
| `SampleCorrection.beam_width_mm` | the beam's width in mm. It is only checked against the can and the rod |
| `SampleCorrection.absorption`, `SampleCorrection.can_shading`, `SampleCorrection.multiple_scattering` | the three parts, all on unless you say |
| `SampleMultiple.strength` | a factor on that calculated intensity |
| `SampleCan.blank` | the name in `ReductionModel.blanks` of the run of this can empty, or `None` |
| `SampleCan.inner_radius_mm`, `SampleCan.outer_radius_mm` | the can's radii in mm |
| `SampleCan.composition`, `SampleCan.density` | its metal, and that metal's density in g/cm³, 6.11 for vanadium. Another metal needs its own |
| `TOFReduction.banks` | a `BankReduction` by bank number, for the banks that differ from its defaults |
| `TOFReduction.q_step` | the even step of the merged S(Q) in Å⁻¹; half the narrowest bin at `qmax` where left out |
| `VanadiumCorrection.radius_mm`, `VanadiumCorrection.height_mm` | the rod, in mm; the height is the part of it in the beam, 40 unless you say |
| `VanadiumCorrection.composition`, `VanadiumCorrection.density`, `VanadiumCorrection.packing` | the metal, its density in g/cm³, and the share of the rod's volume it fills: V, 6.11 and 1 unless you say. An alloy needs its own density |
| `VanadiumCorrection.absorption` | a `VanadiumAbsorption`: what the rod keeps from the detector |
| `VanadiumCorrection.multiple_scattering` | a `VanadiumMultiple`: neutrons scattered more than once |
| `VanadiumMultiple.strength` | a factor on that calculated intensity |
| `VanadiumCorrection.knots`, `VanadiumCorrection.clip` | the intervals of the smooth curve through the vanadium, and how many robust standard deviations off it a bin is set aside, as at a Bragg peak |
| `BackgroundCorrection.scale` | the factor on the empty instrument, 1 by default |
| `BankReduction.on`, `BankReduction.qmin`, `BankReduction.qmax` | whether the bank is used, and between which limits; one set past what the bank counted is the end of its counts |
| `BankReduction.weight` | a factor on the weight its vanadium counts give it in the merge |

Each correction has the three fields of the blanks' and the polynomial's.

| Field | Is |
|---|---|
| `BackgroundCorrection.on`, `PulseCorrection.on`, `VanadiumAbsorption.on`, `VanadiumMultiple.on`, `SampleAbsorption.on`, `CanShading.on`, `SampleMultiple.on` | whether it is applied |
| `BackgroundCorrection.size`, `PulseCorrection.size`, `VanadiumAbsorption.size`, `VanadiumMultiple.size`, `SampleAbsorption.size`, `CanShading.size`, `SampleMultiple.size` | the root mean square over Q of its term in S(Q), with the rest held, a tuned packing included |
| `BackgroundCorrection.effect`, `PulseCorrection.effect`, `VanadiumAbsorption.effect`, `VanadiumMultiple.effect`, `SampleAbsorption.effect`, `CanShading.effect`, `SampleMultiple.effect` | the root-mean-square change of S(Q) without it, with the rest worked out again. `None` where no packing can then be tuned, or nothing is left of the counts |

| Outcome | Is |
|---|---|
| `SQData.banks` | a `BankSQ` for each bank: what it alone says S(Q) is |
| `BankSQ.q`, `BankSQ.values`, `BankSQ.sigma` | that curve |
| `TOFOutcome.banks`, `TOFOutcome.overlaps` | a `BankOutcome` for each bank, and a `BankOverlap` for each two that share ten bins or more |
| `TOFOutcome.exposures`, `TOFOutcome.q_step` | what each run was divided by, and the step used |
| `TOFOutcome.vanadium`, `TOFOutcome.background` | the `ReductionSource` of each |
| `BankOutcome.qmin`, `BankOutcome.qmax`, `BankOutcome.n_bins` | the range and the bins used |
| `BankOutcome.mu_r`, `BankOutcome.multiple_ratio` | the vanadium's μ·radius, and its multiple over single scattering, at the shortest and the longest wavelength |
| `BankOutcome.n_clipped`, `BankOutcome.vanadium_chi2` | the vanadium bins set aside, and the reduced χ² of the smooth curve |
| `BankOutcome.difc_ratio` | the calibration's DIFC over the one the flight paths and the angle give; far from 1, the calibration is another bank's |
| `BankOutcome.pulse_known`, `BankOutcome.pulse_shift` | whether the calibration has a rise and a decay, and the largest shift taken off, in µs |
| `BankOutcome.sample_mu_r`, `BankOutcome.sample_transmission` | the powder's μ·radius, and the share of its scattering that gets out, at the same two wavelengths |
| `BankOutcome.can_shading`, `BankOutcome.sample_multiple_ratio` | the share of the empty can's scattering that still arrives, and the multiple scattering of powder and can over the single of the powder |
| `TOFOutcome.sample` | a `SampleOutcome` |
| `SampleOutcome.packing` | the share of the can's inside that is solid, and as its `origin` whether it was stated, computed from the mass or tuned. `None` where the amount is unknown and every part is off |
| `SampleOutcome.normalisation` | the integral of $Q^2 I(Q)$ over the one the density calls for. `None` where the packing was tuned, since tuning makes it 1 |
| `SampleOutcome.not_absolute`, `SampleOutcome.assumed` | what keeps the scale from being absolute, and what was taken for granted because you did not say |
| `BankOverlap.first`, `BankOverlap.second`, `BankOverlap.qmin`, `BankOverlap.qmax` | the two banks and the range they share |
| `BankOverlap.ratio`, `BankOverlap.chi2` | the ratio of their levels, 1 where they agree, and the reduced χ² of what is left. Bragg peaks raise the second, since the banks differ in resolution |

None of these numbers is held to a limit.
A `BankOverlap.ratio` well off 1 says that one of the two banks is wrong and not which.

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
So does one whose S(Q) `reduce_total_scattering` made.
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
| `sq` | the S(Q) that `transform_sq` made the G(r) from, which brings its esds. Another S(Q) is refused. It is needed where `reduce_total_scattering` made the S(Q), so that the model goes through the same polynomial |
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
| `QCounts.q`, `QCounts.intensity`, `QCounts.sigma`, `QCounts.metadata` | counts against Q in Å⁻¹ before any reduction, their esds or `None`, and the file's name |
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
| `ReductionRecord.reduction` | the `ReductionModel` of an S(Q) that `reduce_total_scattering` made, with every number and its origin |
| `ReductionRecord.scale_is` | `"arbitrary"` where the route cannot give S(Q) its true scale; `"absolute"` where it can |
| `ReductionRecord.sigma_source` | where the esds came from: `"file"`, `"propagated"` from the counts or through the transform, or `None` |
| `ReductionRecord.qmin`, `ReductionRecord.qmax` | the limits G(r) was transformed between |
| `ReductionRecord.rule`, `ReductionRecord.window`, `ReductionRecord.n_q`, `ReductionRecord.dq`, `ReductionRecord.q_even` | the rest of a transform rietx made: the rule, the window (`"none"` where none was applied), the number and mean spacing of the points, and whether their steps were even |
| `ReductionRecord.quadrature_endpoint_rms` | what the choice of rule is worth, over the root mean square of G(r) |
| `ReductionRecord.dr_nyquist` | π divided by `ReductionRecord.qmax`, the r step a G(r) has to stay under to keep all it holds |
