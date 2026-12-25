# 7m. Total scattering: a G(r), an S(Q) or an F(Q)

Load it when the file is a `.gr`, `.sq` or `.fq`, or when a `PDF_` code came back.

*A reference file of the `rietx` skill. The body it belongs to is [`SKILL.md`](../SKILL.md); section numbers are the ones the body cites.*

The calls are in `api-pdf.md`.

- **Counts to S(Q)**: `rx.reduce_total_scattering(sample, model, blanks={...})`. For a fit in rietx put `polynomial.r_poly` a little under the shortest bond and pass the S(Q) as `sq=`. For a G(r) another program will fit, use about 0.9 Å. Read no density or coordination number from it unless `ReductionRecord.scale_is` is `"absolute"`. A small polynomial is no sign that the blank or a correction is right.
- **Time-of-flight counts to S(Q)**: `rx.read_tof_counts` for each run, `ReductionModel.tof`, `vanadium=`, `calibration=`. Set `tof.pulse` on only where the calibration's DIFC was refined with its rise and decay (Von Dreele et al. 1982): the file does not say, so ask. Give `tof.sample` a `SampleCorrection`, or the powder's absorption stays in and lowers B. Ask for the can's radii and metal, and whether the powder was weighed; do not guess them.
- **An S(Q) and a G(r) from one reduction**: `rx.compare_transform(sq, gr, qmax=…)` reports how far the G(r) is from that S(Q)'s transform. Read `best_relative_rms`, `best_scale` and `best_qmax` beside it: another cutoff, rule, window or scale, and a G(r) changed after it was made, all look alike here. To know how a G(r) was made, make it with `rx.transform_sq(sq, qmax=…)`.
- **Two G(r) to compare** (a standard and a sample, a series): make both with `transform_sq` at one `qmax`, `rule` and `window`, since each cutoff leaves its own ripples (Farrow et al. 2011, eq. 1).
- **A structure against a G(r)**: `rx.refine_pdf(structure, instrument, data, extension=20)`, one phase. It is not `rx.refine`: no wavelength, background or reflection enters. Read `PDFStatistics.rw`, then `PDFStatistics.esd_basis`, both on `result.statistics`. `"covariance"` means the S(Q)'s own esds reached the parameters, which needs `sq=` and an esd at every point. `"nyquist"` counts points a little under π/Q_max apart. `None` means no esds, and `PDF_NO_ESDS` says why. With `stages=`, only what the stages name is free, and a row flagged `vary=True` that none names is refused.
- **Do not quote** `n_points` as the number of observations. `PDFStatistics.n_independent` is that (Farrow et al. 2011, eq. 5), and `PDFSupport.independent_per_parameter` is it over the structural parameters freed.
- Give all the occupancies of a phase and the scale free together and they cannot be told apart: a factor on every occupancy is the scale.
- `record.qmax` is the last point used, and `record.header_qmax` is what a header claims.

| Code | Do **not** |
|---|---|
| `PDF_CAN_NOT_SUBTRACTED` | (warning — from `rx.reduce_total_scattering`) Read the S(Q) as the powder's alone. The can's Bragg peaks are in it. |
| `PDF_QMAX_CLIPPED` | (info — from `rx.transform_sq`) Quote the Q_max you asked for. The data end sooner; `value`, and `record.qmax`, is the one used. |
| `PDF_SIGMA_ABSENT` | (info — from `rx.read_pdf`, `rx.transform_sq`, `rx.reduce_total_scattering`) Quote χ² or an esd from this file's own weights. It carries none, and none is invented. A fit to it weighs every point alike and reports `rw` and no χ². |
| `PDF_NO_ESDS` | (warning — from `rx.refine_pdf`) Quote an esd, or a difference between two values as significant. The message names what the data lack. |
| `PDF_PAIRS_UNSETTLED` | (warning — from `rx.refine_pdf`) Quote the refined values. The pairs of atoms they rest on are not the ones they imply; refit from them. |
| `PDF_UNDERSAMPLED` | (warning — from `rx.refine_pdf`) Quote the refined values or their esds. The step in r is π/Q_max or more, so the curve holds less than was measured. |
| `PDF_SIGMA_BANDED` | (info — from `rx.read_pdf`, `rx.transform_sq`) Fill the gap, or weight by the raw `sigma` column. `SQData.sig_f()` gives the esds with the gaps as NaN. Some of the esds are NaN, zero or negative, or a G(r) grid starts at r = 0; `sigma_gaps()` lists the ranges and `value` is the share of points. |
| `PDF_WIDTH_NONPOSITIVE` | (warning — from `rx.refine_pdf`) Quote the displacements or any esd. The fit stopped against a peak of no width, not at a minimum. Hold that pair's displacement or δ and refit. |
