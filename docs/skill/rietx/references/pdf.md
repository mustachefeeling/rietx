# 7m. Total scattering: a G(r), an S(Q) or an F(Q)

Load it when the file is a `.gr`, `.sq` or `.fq`, or when a `PDF_` code came back.

*A reference file of the `rietx` skill. The body it belongs to is [`SKILL.md`](../SKILL.md); section numbers are the ones the body cites.*

The calls are in `api-pdf.md`.

| Code | Do **not** |
|---|---|
| `PDF_SIGMA_ABSENT` | (info — from `rx.read_pdf`) Quote χ² or an esd from this file's own weights. It carries none, and none is invented. rietx has no fit to a G(r) yet. |
| `PDF_SIGMA_BANDED` | (info — from `rx.read_pdf`) Fill the gap, or weight by the raw `sigma` column. `SQData.sig_f()` gives the esds with the gaps as NaN. Some of the file's esds are NaN, zero or negative; the message lists the ranges and `value` is the share of points. |
