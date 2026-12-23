- `read_pdf` reads a reduced total-scattering file (#192): G(r) as a `PDFData`, S(Q) or F(Q) as an
  `SQData`, from PDFgetX2, PDFgetX3, PDFgetN or a bare two-column file with `function=` stated.
  `read_pattern` still refuses these files, and its message now names `read_pdf`.
