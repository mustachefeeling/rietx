- `Phase.modulation` declares an incommensurate modulation vector on its line, with one refinable
  value per free direction, and the satellite orders a fit carries as reflection rows. A Pawley or
  Le Bail fit puts intensity on them and refines q with the cell; a Rietveld stage gives a
  satellite zero intensity, as for a propagation vector. `Atom.waves` stores Fourier waves in the
  full-position (T) form, with one converter from the cell-origin (S) form. A commensurate q needs
  its section `t0`; an incommensurate one refuses it. The type is provisional by declaration.
  No structure factor reads a wave yet.
