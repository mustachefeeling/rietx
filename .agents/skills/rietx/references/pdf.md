# 7m. Total scattering: a G(r), an S(Q) or an F(Q)

Load it when the file is a `.gr`, `.sq` or `.fq`, or when a `PDF_` code came back.

*A reference file of the `rietx` skill. The body it belongs to is [`SKILL.md`](../SKILL.md); section numbers are the ones the body cites.*

The calls are in `api-pdf.md`.

- **An S(Q) and a G(r) from one reduction**: `rx.compare_transform(sq, gr, qmax=…)` reports how far the G(r) is from that S(Q)'s transform. Read `best_relative_rms`, `best_scale` and `best_qmax` beside it: another cutoff, rule, window or scale, and a G(r) changed after it was made, all look alike here. To know how a G(r) was made, make it with `rx.transform_sq(sq, qmax=…)`.
- **Two G(r) to compare** (a standard and a sample, a series): make both with `transform_sq` at one `qmax`, `rule` and `window`, since each cutoff leaves its own ripples (Farrow et al. 2011, eq. 1).
- `record.qmax` is the last point used, and `record.header_qmax` is what a header claims.

| Code | Do **not** |
|---|---|
| `PDF_QMAX_CLIPPED` | (info — from `rx.transform_sq`) Quote the Q_max you asked for. The data end sooner; `value`, and `record.qmax`, is the one used. |
| `PDF_SIGMA_ABSENT` | (info — from `rx.read_pdf`, `rx.transform_sq`) Quote χ² or an esd from this file's own weights. It carries none, and none is invented. rietx has no fit to a G(r) yet. |
| `PDF_SIGMA_BANDED` | (info — from `rx.read_pdf`, `rx.transform_sq`) Fill the gap, or weight by the raw `sigma` column. `SQData.sig_f()` gives the esds with the gaps as NaN. Some of the esds are NaN, zero or negative, or a G(r) grid starts at r = 0; `sigma_gaps()` lists the ranges and `value` is the share of points. |
