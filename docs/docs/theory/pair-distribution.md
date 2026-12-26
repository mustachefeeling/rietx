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

With no cutoff in $Q$, the model is a sum over the atoms $i$ of one cell and every atom $j$ of the crystal that is there at the same time as $i$:

```{math}
:label: pdf-pairs

G(r) = s\,B(r)\,\gamma_0(r) \left[ \frac{1}{N} \sum_i \sum_{j}
       \frac{b_i b_j}{\langle b \rangle^2}\, P(r; d_{ij}, \sigma_{ij}) - 4\pi r \rho_0 \right] ,
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.evaluate`

with $N$ the atoms in the cell, $\rho_0 = N/V$, $b$ a neutron scattering length, and $s$ the scale (equation 2 of doi:10.1107/S0021889899003532).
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

## The cutoff and the form factors

An X-ray $G(r)$ is made from intensities divided by $\langle f(Q) \rangle^2$, and the form factors of two elements fall off at different rates.
What a pair of species adds is therefore weighted at each $Q$:

```{math}
:label: pdf-weights

Q\,[S(Q) - 1] = \sum_{a \le b} \frac{f_a(Q)\, f_b(Q)}{\langle f(Q) \rangle^2}
                \int_0^{R} G_{ab}(r) \sin(Qr)\,dr
              - \int_0^{R} 4\pi r \rho_0\, B(r)\,\gamma_0(r) \sin(Qr)\,dr ,
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.evaluate`

{cite}`keen2001` (equations 55 to 57), with $G_{ab}$ the damped peaks of the pairs of species $a$ and $b$.
For neutrons $f$ is $b$ and the weight is a constant.
The sum {eq}`pdf-transform` then brings it back to $r$ over the points, rule and window the data were made with, and the model has the ripples the data have.
Where a file gives its cutoffs and not its points, the integral between them takes the place of the sum.

The damping comes before the cutoff, as it does in the measurement, where the resolution blurs $S(Q)$ and the cutoff then ends it.
The crystal is carried to $R$, past the last point, since a peak beyond the range sends its ripples into it.
How far is `extension`, and this is the error it leaves, as the root mean square over that of $G(r)$:

| `extension` (Å) | $Q_{\max}$ = 15 Å⁻¹ | $Q_{\max}$ = 25 Å⁻¹ |
|---|---|---|
| 0 | 0.059 | 0.040 |
| 10 | 0.011 | 0.0010 |
| 20 | 0.0012 | 0.0004 |
| 30 | 0.0004 | 0.0001 |

These are the worst of eight synthetic crystals with X-ray weights, from 1.5 to 20 Å, with a `qdamp` of 0.05 Å⁻¹.
A weaker damping needs more: the row for 20 Å becomes 0.0045 and 0.0018 at 0.03 Å⁻¹, and about 0.03 and 0.008 with none.
Under `window="lorch"` 20 Å leaves 0.00005 or less in every case.

The pairs of two atoms are listed as far out as the displacements of those two need, which costs memory when a B runs up.
With 20 independent atoms in P-1, data to 30 Å and an `extension` of 20 Å, a fit takes 0.6 GB.
It takes 0.8 GB with one atom at the largest B the fit allows, and 3.3 GB with all of them there.
A shorter range or `extension` takes less.

An $S(Q)$ in steps $\Delta Q$ repeats itself in $r$, so a pair at $2\pi/\Delta Q - r$ shows at $r$ in the data.
For data that end at 20 Å, steps of 0.02 Å⁻¹ fold in pairs 294 Å long and longer, which a `qdamp` of 0.05 Å⁻¹ has damped to nothing.
Steps of 0.1 Å⁻¹ fold in pairs from 43 Å, which that damping leaves a tenth of, and a crystal carried to 40 Å does not have them.

Form factors taken at $Q = 0$ make every weight a constant, which is the approximation of `weighting="f0"`.
The dispersion terms $f'$ and $f''$ are left out of the weights.

## Peak widths

The atoms' part of a peak's variance is

```{math}
:label: pdf-width

\sigma^2 = \sigma'^2 \left( 1 - \frac{\delta_1}{d} - \frac{\delta_2}{d^2} \right) ,
\qquad
\sigma'^2 = \hat{\mathbf{d}}^{\mathsf{T}} (\mathbf{U}_i + \mathbf{U}_j)\, \hat{\mathbf{d}} ,
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.atoms_variances`

with $\mathbf{U}$ the displacement tensors on Cartesian axes and $\hat{\mathbf{d}}$ the direction of the pair, so $\sigma'^2$ is the variance of the pair and not of one atom.
Atoms close together move together, which $\delta_1$ and $\delta_2$ describe: the $1/d^2$ form at low temperature and the $1/d$ form at high (doi:10.1103/PhysRevB.67.104301).
Where $r_{\mathrm{cut}}$ is declared, $\sigma$ is multiplied by one ratio for the pairs closer than it, and $\delta_1$ and $\delta_2$ do not refine.

The instrument widens the peaks further with distance.
Where its resolution is a constant share of $Q$, a pair's $\sin(Qd)$ is averaged over $Q(1+\varepsilon)$ with $\varepsilon$ Gaussian of standard deviation $a = \sigma(\Delta Q/Q)$, which leaves $\sin(Qd)\, e^{-a^2 d^2 Q^2/2}$.
That adds $a^2 d^2$ to the variance of every pair, whatever its atoms do, and is the `"additive"` broadening:

```{math}
:label: pdf-width-additive

\sigma^2 = \sigma'^2 \left( 1 - \frac{\delta_1}{d} - \frac{\delta_2}{d^2} \right) + a^2 d^2 .
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.variances`

It is equation 1 of doi:10.1107/S0021889803026670 for a pair.
Qiu et al. fit their equation 1 to the U of one atom, so their α is to be multiplied by √2 here.
They have no $\delta$, and leaving $a^2 d^2$ outside its factor is rietx's choice.

PDFgui's $Q_{\mathrm{broad}}$, the `"multiplicative"` broadening, is a factor on the atoms' variance instead:

```{math}
:label: pdf-width-multiplicative

\sigma^2 = \sigma'^2 \left( 1 - \frac{\delta_1}{d} - \frac{\delta_2}{d^2} + Q_{\mathrm{broad}}^2 d^2 \right) .
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.atoms_variances`

The two agree for a pair whose $\sigma'$ is $a/Q_{\mathrm{broad}}$, and for no other.

Atoms that make $\sigma^2$ zero or below draw no peak, and are refused rather than raised to a floor.
So is a $\sigma$ under 0.01 Å, since zero-point motion alone gives every pair more.
Both are judged on the atoms' part, before $a^2 d^2$ is added.

## Damping

```{math}
:label: pdf-damping

B(r) = e^{-r^2 Q_{\mathrm{damp}}^2/2} , \qquad
\gamma_0(r) = 1 - \frac{3r}{2D} + \frac{r^3}{2D^3} \quad (r < D),\ \text{else } 0 .
```

{source}`rietx.model.forward_pdf.CompiledPDFModel.envelope`

$B$ comes from a $Q$ resolution of constant width (equation 22 of doi:10.1107/S0108767391011327), and $\gamma_0$ from a spherical particle of diameter $D$ (doi:10.1107/S0108767309009714, § 4.2).

## From counts to S(Q)

`reduce_total_scattering` takes the polynomial route {cite}`juhas2013`.
With $I$ the counts less the scaled blanks, divided by the polarisation factor,

```{math}
:label: pdf-reduction

y = \frac{I}{\langle f\rangle^2}, \quad
t = \frac{\langle f^2\rangle}{\langle f\rangle^2}, \quad
k = \frac{\sum_i \Delta Q_i\, y_i t_i}{\sum_i \Delta Q_i\, y_i^2}, \qquad
F(Q) = Q\,(k y - t) - Q\,P(Q) .
```

{source}`rietx.model.pdf_reduction.reduce_total_scattering`

$k$ is the factor that brings $ky$ nearest to $t$, and is not an absolute scale.
$Q\,P(Q)$ is the least-squares fit of a polynomial with $n = r_\mathrm{poly}(Q_\mathrm{max} - Q_\mathrm{min})/\pi$ terms, weighted by $\Delta Q$.
Where $n$ lies between two whole numbers, the last term counts by its share.
The counts' esds and the blanks', with $c_b$ the scale of blank $b$ and $K(\theta)$ the polarisation factor, give

```{math}
:label: pdf-reduction-esd

\sigma(S) = \frac{k}{K\langle f\rangle^2}\sqrt{\sigma^2(I_\mathrm{sample}) + \sum_b c_b^2\,\sigma^2(I_b)} .
```

The polynomial takes off what no correction accounted for, such as Compton scattering and the rest of the background, as long as that varies slowly.

The polynomial also takes off the slow part of the crystal's own $F(Q)$.
That is a linear map, $F = \mathbf{M} F_\mathrm{m}$, and the points of the $S(Q)$ and $n$ give $\mathbf{M}$ exactly, so a model put through $\mathbf{M}$ is a model of the reduced data.
`refine_pdf` does that where the S(Q) came from `reduce_total_scattering`.

{source}`rietx.model.pdf_reduction.PolynomialStep`

This is what the step is worth, for counts made without noise and refined from 1.5 to 20 Å.
The X-ray counts hold Compton scattering that no correction takes off:

| Crystal | $r_\mathrm{poly}$ (Å) | $R_w$, model not put through | $R_w$, put through | $B_\mathrm{iso}$ made with (Å²) | not put through | put through |
|---|---|---|---|---|---|---|
| Ni, neutrons | 0.5 | 0.001 | 0.000 | 0.40 | 0.400 | 0.400 |
| | 0.9 | 0.008 | 0.000 | | 0.400 | 0.400 |
| | 2.3 | 0.082 | 0.000 | | 0.396 | 0.400 |
| O in Al₂O₃, X-rays | 0.5 | 0.116 | 0.119 | 0.35 | 0.340 | 0.342 |
| | 0.9 | 0.013 | 0.027 | | 0.348 | 0.349 |
| | 1.7 | 0.046 | 0.001 | | 0.351 | 0.350 |

A small $r_\mathrm{poly}$ leaves background in the data, and a large one takes more of the crystal.

### Time-of-flight counts

A time-of-flight bank counts every wavelength at one angle, and the beam and the detectors change with wavelength.
The scattering of a vanadium rod is nearly all incoherent, so it is flat in $Q$ and measures both.
With each run divided by its exposure and by the width of its bins, and $s$ the sample, $B$ the empty instrument, $C_b$ each blank and $V$ the vanadium,

```{math}
:label: pdf-tof-normalisation

y = \frac{(s - k_B B) - \sum_b c_b\,(C_b - k_B B)}{\varphi(\lambda)}, \qquad
\varphi(\lambda) = \frac{V - k_B B}{\sigma_s\,[A(\lambda) + m\,M(\lambda)]} .
```

{source}`rietx.model.pdf_tof.TOFRuns`

$\varphi$ is replaced by a smooth curve in $\ln\lambda$, so that neither the vanadium's noise nor its weak Bragg peaks get into $S(Q)$.
$y$ then goes through equation {eq}`pdf-reduction`.
$A$ is the share of the singly scattered neutrons that leave the rod towards the detector (doi:10.1063/1.1729034), with $\mu = n[\sigma_s + \sigma_a \lambda/1.798\,\text{Å}]$ and $L$ the path in and out:

```{math}
:label: pdf-tof-absorption

A(\lambda) = \langle e^{-\mu(\lambda) L}\rangle_\mathrm{rod} .
```

{source}`rietx.model.pdf_tof.rod_transmission`

$M$ is what is scattered more than once, taken as isotropic and elastic at every step (doi:10.1103/physrev.137.a1113).
The orders are then a geometric series, with $P$ the chance that a neutron set off anywhere in the rod, in any direction, meets a nucleus before it leaves, and $\bar A$ the mean of $A$ over the angles:

```{math}
:label: pdf-tof-multiple

M(\lambda) = \bar A\,\frac{\delta}{1 - \delta}, \qquad \delta = \frac{n\sigma_s}{\mu}\,P(\mu) .
```

{source}`rietx.model.pdf_tof.rod_collision`

A powder in its can absorbs and scatters twice as the rod does.
With $A_{i,j}$ the share of the scattering of $i$, the powder $s$ or the can $c$, that gets out through $j$ (doi:10.1063/1.1729034),

```{math}
:label: pdf-tof-can

A_{i,j}(\lambda) = \left\langle \exp\Big(-\sum_{l \in j} \mu_l(\lambda)\, L_l\Big)\right\rangle_i ,
\qquad G = \frac{A_{c,sc}}{A_{c,c}} .
```

{source}`rietx.model.pdf_tof.layer_transmission`

$L_l$ is the path in and out through the powder or the can.
Neutrons scattered more than once follow the rod's series, with a matrix for its ratio.
$P_{ij}$ is the chance that a neutron set off in $i$ scatters next in $j$, and $F_i$ holds $N\sigma_s$ of each, $N$ the atoms in the beam:

```{math}
:label: pdf-tof-can-multiple

M(\lambda) = \mathbf{F}\,\mathbf{P}\,(\mathbf{1} - \mathbf{P})^{-1}\,\bar{\mathbf{A}} .
```

{source}`rietx.model.pdf_tof.layer_collision`

With $f$ the share of the beam's height that the powder fills and $N_v\sigma_v$ the vanadium's $N\sigma_s$, the scattering of the powder is

```{math}
:label: pdf-tof-powder

y_s = \frac{1}{A_{s,sc}} \left[\, y - \frac{m_s f}{N_v \sigma_v}\,(M_{sc} - G\,M_c) \right] ,
\qquad c_\mathrm{can} \to c_\mathrm{can}\,(1 - f + f G) .
```

{source}`rietx.model.pdf_tof.TOFRuns`

The second relation is the can's factor in equation {eq}`pdf-tof-normalisation`: above the powder, the can stands as it did empty.
$m_s$ is `SampleMultiple.strength`.
Without a run of the empty can $M_c$ is not taken off, since nothing has removed it.
With `CanShading` off, $G$ is 1 in the second relation, and in the first it is the can's own `BlankCorrection.scale`.
$y_s$ over the number of atoms is the scattering per atom, $I(Q)$, taken over $\langle b\rangle^2$.
Its integral is fixed by the density $\rho_0$ of the crystal, since no two atoms are at the same place (doi:10.1107/S0365110X56002655, doi:10.1107/S0365110X57001085):

```{math}
:label: pdf-tof-integral

\int Q^2 \left[I(Q) - \frac{\sigma_s}{4\pi\langle b\rangle^2}\right] dQ = -2\pi^2 \rho_0 .
```

{source}`rietx.model.pdf_tof.TOFRuns`

Where the powder was weighed, the ratio of the two sides over the measured range tests the inputs.
Where it was not, the packing is the one that satisfies the equation.

The edges of a bin go to $Q = 2\pi/d$ through the bank's calibration.
The pulse is two exponentials, rising with $\alpha$ and decaying with $\beta$ {cite}`vondreele1982`.
Its mean lies off the time $t(d)$ of the peak's $d$-spacing by

```{math}
:label: pdf-tof-lag

\langle t\rangle = t(d) + \frac{1}{\beta(d)} - \frac{1}{\alpha(d)} .
```

{source}`rietx.model.profiles.tof.tof_alpha`

The banks are merged onto an even grid by overlap.
With $o_{ij}$ the part of bin $i$, of width $\Delta_i$ in $Q$, that lies in grid step $j$, and $W_j = \sum_i w_i o_{ij}$,

```{math}
:label: pdf-tof-merge

y_j = \frac{1}{W_j}\sum_i w_i\,y_i\,o_{ij}, \qquad
\operatorname{var}_j = \frac{1}{W_j^2}\sum_i w_i^2\,\sigma_i^2\,o_{ij}\,\Delta_i .
```

{source}`rietx.model.pdf_tof.TOFRuns`

$w_i$ is the smooth curve of $\phi$ in counts per unit of $Q$, times the bank's own weight and a parabola that is 0 at both limits of the bank, so a bank begins and ends without a step.
Neighbours on the grid share the noise of one bin.
$\operatorname{var}_j$ is the variance that gives a sum over many grid points, such as $G(r)$, its right variance when the points are taken as independent.
It is not the variance of the one point.

## Esds of a fit

The fit minimises $\sum_i w_i [G_\mathrm{obs}(r_i) - G_\mathrm{calc}(r_i)]^2$ over every point.
Its points are correlated, and the inverse of the normal matrix is then not the covariance of the answer.
With $\mathbf{J}$ the derivatives, $\mathbf{W}$ the weights, $\mathbf{A} = \mathbf{J}^{\mathsf{T}}\mathbf{W}\mathbf{J}$ and $\boldsymbol{\Sigma}$ the covariance matrix of $G$, it is

```{math}
:label: pdf-sandwich

\operatorname{Cov} = \hat{s}^2\, \mathbf{A}^{-1} \mathbf{J}^{\mathsf{T}} \mathbf{W} \boldsymbol{\Sigma} \mathbf{W} \mathbf{J}\, \mathbf{A}^{-1} ,
\qquad
\Sigma_{ij} = \sum_k T_{ik} T_{jk}\, \sigma^2(F_k) .
```

{source}`rietx.pdf_fit.PDFRefinement`

$\mathbf{T}$ is the sum of [the first section](#the-function-and-its-transform) and $\sigma(F_k)$ the esds of the $S(Q)$.
Where a polynomial was taken off, $\mathbf{T}\mathbf{M}$ takes the place of $\mathbf{T}$, because the noise went through it too.
$\hat{s}^2$ is the weighted sum of squares over the value it would have if the noise were the esds alone, the role $\chi^2_\mathrm{red}$ has in a powder fit.
Where a point of the $S(Q)$ has no esd, or the $S(Q)$ is not given, the same formula is taken over points a little under $\pi/Q_\mathrm{max}$ apart (doi:10.1103/PhysRevB.84.134105), for noise that is even in $F(Q)$: $\sigma^2(F_k)\,\Delta Q_k$ is one number.
Then $\boldsymbol{\Sigma}$ holds what the cutoffs and the window do to such noise, scaled to the esds of the $G(r)$ where it has them.
Any other noise is judged as if it were even.

Neither is the inverse matrix over every point, which is too small by about the square root of how many times over the curve is sampled.
In 400 noisy copies of an $S(Q)$ to 28 Å⁻¹, transformed to steps of 0.01 Å and refined with 7 parameters, this is how often an answer fell within one esd of the truth, where 0.68 is right:

| Esds from | Noise even in $F(Q)$ | Noise growing as $Q$ |
|---|---|---|
| the same model fitted to $S(Q)$ | 0.69 | 0.68 |
| `"covariance"` | 0.68 | 0.69 |
| `"nyquist"` | 0.68 | 0.85 |
| every point, as if independent | 0.21 | 0.33 |

So `"nyquist"` esds are too large, by a factor of about 2 for some parameters, where the noise grows with $Q$, as it does for an $S(Q)$ with even esds.
With `window="lorch"` and even noise the share was 0.68 on both bases, and 0.18 for every point as if independent.
A window that the record does not name is in neither the model nor the esds.
Both were tested on made noise only, and neither covers what a wrong model or a wrong reduction adds.
