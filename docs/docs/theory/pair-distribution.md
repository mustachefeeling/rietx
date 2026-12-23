(sec-pdf)=
# The pair distribution function

A reduced total-scattering measurement gives $G(r)$, whose peaks sit at the distances between atoms.
[Total scattering](../reference/total-scattering.md) says how to read one and what a structure has to declare.
This page gives the equations.

## The function and its transform

With $\rho(r)$ the density of atoms at a distance $r$ from an atom, and $\rho_0$ the density of the sample,

```{math}
:label: pdf-g

G(r) = 4\pi r\,[\rho(r) - \rho_0] = \frac{2}{\pi} \int_0^\infty Q\,[S(Q) - 1] \sin(Qr)\,dQ ,
```

{source}`rietx.model.pdf_transform.transform_sq`

{cite}`keen2001` (equations 43 and 46).
Data end at an upper cutoff $Q_{\max}$, so the integral is a sum over the measured points $Q_k$ between the two cutoffs,

```{math}
:label: pdf-transform

G(r) = \frac{2}{\pi} \sum_k \Delta Q_k\, M(Q_k)\, Q_k\,[S(Q_k) - 1] \sin(Q_k r) ,
```

{source}`rietx.model.pdf_transform.transform_sq`

with $\Delta Q_k$ the local spacing and $M$ the window: 1, or $\sin(\pi Q/Q_{\max})/(\pi Q/Q_{\max})$ {cite}`lorch1969`.
The cutoff leaves ripples of period $2\pi/Q_{\max}$, and points closer than $\pi/Q_{\max}$ in $r$ hold nothing new {cite}`farrow2011`.

## The sum over pairs

The model sums over the atoms $i$ of one cell and every atom $j$ of the crystal that is there at the same time as $i$:

```{math}
:label: pdf-pairs

G(r) = s\,B(r)\,\gamma_0(r) \left[ \frac{1}{N} \sum_i \sum_{j}
       \frac{b_i b_j}{\langle b \rangle^2}\, P(r; d_{ij}, \sigma_{ij}) - 4\pi r \rho_0 \right] ,
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.evaluate`

with $N$ the atoms in the cell, $\rho_0 = N/V$, $b$ a scattering length, and $s$ the scale (equation 2 of doi:10.1107/S0021889899003532).
A partly occupied site counts by its occupancy, in the pairs, in $N$ and in $\langle b \rangle$.

$P$ is the peak of one pair, with two forms.
The Debye equation gives a pair the term $\sin(Qd)/d$ in $Q[S(Q)-1]$, and with a displacement factor $e^{-\sigma^2 Q^2/2}$ its transform is

```{math}
:label: pdf-peak-debye

P(r; d, \sigma) = \frac{1}{d} \left[ \mathcal{N}(r - d) - \mathcal{N}(r + d) \right] ,
\qquad \mathcal{N}(x) = \frac{e^{-x^2/2\sigma^2}}{\sqrt{2\pi}\,\sigma} ,
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.partials`

(doi:10.1107/S0108767309009714, § 2).
The other form, `"pdffit"`, divides the Gaussian by $r$ rather than by $d$: $P = \mathcal{N}(r-d)/r$.
The two differ most one $\sigma$ from the peak, by $0.6\,\sigma/d$ of its height.

Pairs are listed once per stage, one row for each orbit of neighbours under the site symmetry of atom $i$.
Such pairs keep one length whatever the refined parameters do.
Two orbits that happen to be equally long at the start stay two rows, because an atom that moves can part them.

## Peak widths

```{math}
:label: pdf-width

\sigma^2 = \hat{\mathbf{d}}^{\mathsf{T}} (\mathbf{U}_i + \mathbf{U}_j)\, \hat{\mathbf{d}}
\left( 1 - \frac{\delta_1}{d} - \frac{\delta_2}{d^2} + Q_{\mathrm{broad}}^2 d^2 \right) ,
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.variances`

with $\mathbf{U}$ the displacement tensors on Cartesian axes and $\hat{\mathbf{d}}$ the direction of the pair.
Atoms close together move together, which $\delta_1$ and $\delta_2$ describe: the $1/d^2$ form at low temperature and the $1/d$ form at high (doi:10.1103/PhysRevB.67.104301).
Where $r_{\mathrm{cut}}$ is declared, $\sigma$ is multiplied by one ratio for the pairs closer than it, and $\delta_1$ and $\delta_2$ do not refine.
$Q_{\mathrm{broad}}$ is the instrument's.
Some published values are defined by $\sigma^2 + Q_{\mathrm{broad}}^2 d^2$ (equation 1 of doi:10.1107/S0021889803026670), which is another width for the same number.

A $\sigma^2$ of zero or below draws no peak, and is refused rather than raised to a floor.

## Damping

```{math}
:label: pdf-damping

B(r) = e^{-r^2 Q_{\mathrm{damp}}^2/2} , \qquad
\gamma_0(r) = 1 - \frac{3r}{2D} + \frac{r^3}{2D^3} \quad (r < D),\ \text{else } 0 .
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.envelope`

$B$ comes from a $Q$ resolution of constant width (equation 22 of doi:10.1107/S0108767391011327), and $\gamma_0$ from a spherical particle of diameter $D$ (doi:10.1107/S0108767309009714, § 4.2).
