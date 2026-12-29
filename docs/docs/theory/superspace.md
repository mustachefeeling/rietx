(ch-superspace)=
# Superspace groups for one-dimensional modulations

A crystal whose atoms are displaced, or whose sites are occupied, by a wave of
wave vector $\mathbf{q}$ that is not a reciprocal-lattice vector has no
three-dimensional translation symmetry left. It is periodic in a
four-dimensional superspace instead, and its symmetry is a (3+1)D superspace
group {cite}`dewolff1981`. This chapter is the operator algebra `rietx` builds
those groups with: how two of them are compared, their one-line symbols, and the
three-dimensional group of a commensurate section. It ends with the nuclear
and the magnetic structure factor of a modulated structure, which are library
functions. No refinement calls them yet: a pattern is still computed from a
three-dimensional structure.

## The operators

The coordinates are three external ones, $\mathbf{x}$, and one internal one,
$x_4 = \mathbf{q}\cdot\mathbf{x} + t$, the argument of the modulation function
in the section $t$. In this basis the superspace lattice is $\mathbb{Z}^4$
{cite}`stokes2011`, and an operation is the augmented matrix

```{math}
:label: ss-operator

A(g) \;=\; \begin{pmatrix} R & 0 & \mathbf{v} \\ \mathbf{M} & \varepsilon & \delta
\\ 0 & 0 & 1 \end{pmatrix},
\qquad
\mathbf{q}R \;=\; \varepsilon\,\mathbf{q} + \mathbf{M},
```

{source}`rietx.crystallography.superspace.SuperspaceOperator`

with $R$ and $\mathbf{v}$ the operation of the basic space group,
$\varepsilon = \pm 1$ its action on the internal axis, $\mathbf{M}$ an integer
row fixed by $\mathbf{q}$, and $\delta$ the internal translation. The second
equation is the compatibility condition: an incommensurate $\mathbf{q}$ is
mapped to $\pm\mathbf{q}$ up to a reciprocal-lattice vector, which forces its
irrational part onto a subspace on which every point operation acts as a sign.
In the section phase the operation reads $t' = \varepsilon t + \delta -
\mathbf{q}\cdot\mathbf{v}$.

Composition is the matrix product, and its only non-trivial entry is the
internal translation of the product,

```{math}
:label: ss-composition

\delta_{ab} \;=\; \mathbf{M}_a\cdot\mathbf{v}_b + \varepsilon_a\,\delta_b + \delta_a
\pmod 1,
```

{source}`rietx.crystallography.superspace.SuperspaceOperator`

which is the rule $\tau_3 = \tau_1 + \varepsilon_1\tau_2$ of
{cite}`dewolff1981` written in the lattice basis.

## Generating the groups

Given a basic space group and the form of $\mathbf{q}$, everything in
{eq}`ss-operator` is fixed except $\delta$, and closure under
{eq}`ss-composition` is a set of linear congruences modulo 1 in the unknown
$\delta$ of each coset representative. Its real solutions are the shifts of
the internal origin alone, which move every $\varepsilon = -1$ operation by
the same amount and can be fixed by one equation; what is left is a finite
set, solved exactly by integer row reduction. Two solutions describe the same
group when an affine map of superspace that normalises the basic group,
together with $\mathbf{q} \to \pm\mathbf{q} + \mathbf{H}$ for a
reciprocal-lattice vector $\mathbf{H}$, takes one onto the other
{cite}`vansmaalen2013`:

```{math}
:label: ss-equivalence

S \;=\; \begin{pmatrix} P & 0 & \mathbf{p} \\ \mathbf{S}_M & S_\varepsilon &
S_\delta \\ 0 & 0 & 1 \end{pmatrix},
\qquad
g_2 \;=\; S\,g_1\,S^{-1}.
```

{source}`rietx.crystallography.superspace.equivalent`

The generator counts {{ N_SUPERSPACE_GROUPS_D1 }} inequivalent groups over the 230 basic groups and
{{ N_BRAVAIS_CLASSES_D1 }} Bravais classes of (3+1)D lattices, the numbers of {cite}`yamamoto1985` and
{cite}`stokes2011`, and the test suite asserts both. Groups are compared as
operator lists under {eq}`ss-equivalence`, never as symbols: a symbol is
unique only together with $\mathbf{q}$ and the reflection conditions, and
$\mathbf{q} \to \mathbf{c}^* - \mathbf{q}$ turns the bottom line of one group
into the printed bottom line of an inequivalent one {cite}`yamamoto1985`.

## Symbols

A one-line symbol is the basic group's symbol, $\mathbf{q}$, and one letter per
generator of that symbol, the generator's internal intrinsic translation

```{math}
:label: ss-symbol-letter

\tau \;=\; \delta - \mathbf{q}_r\cdot\mathbf{v},
```

{source}`rietx.crystallography.superspace.symbol`

written 0, s, t, q or h for 0, 1/2, 1/3, 1/4 or 1/6, with $\mathbf{q}_r$ the
rational part of $\mathbf{q}$. An $\varepsilon = -1$ generator always prints 0.
When $\mathbf{q}_r \neq 0$, adding a lattice translation to a generator changes
$\tau$, so a convention picks one: the printer follows the four steps of
{cite}`stokes2011` § 5.2, and returns the ITC-C spelling for the {{ N_ITC_C_EXCEPTIONS }} groups
where that convention and ITC-C differ.

## Commensurate sections

At a rational $\mathbf{q}$ the structure is a superstructure, and which
three-dimensional space group it has depends on the section phase $t_0$. An
operation survives in the section when, for some lattice vector
$(\mathbf{l}, l_4)$,

```{math}
:label: ss-section

\delta + l_4 - \mathbf{q}\cdot(\mathbf{v} + \mathbf{l}) + (\varepsilon - 1)\,t_0
\;=\; 0,
```

{source}`rietx.crystallography.superspace.SuperspaceGroup.section`

and becomes the operation $\{R \mid \mathbf{v} + \mathbf{l}\}$ of the
supercell {cite}`orlov2008`. An $\varepsilon = +1$ operation survives at every
$t_0$ or at none; an $\varepsilon = -1$ one only at a discrete set of sections,
so at rational $\mathbf{q}$ the phase $t_0$ is a parameter of the model. The
test suite reproduces every cell of the two worked tables of
{cite}`orlov2008`.

## Magnetic superspace groups

A magnetic structure modulated along one direction has a (3+1)D symmetry group
whose operations may carry time reversal. Each operation then has a sign
$\theta = \pm 1$ beside {eq}`ss-operator`, $-1$ for a primed operation, and the
signs compose as a product {cite}`perezmato2012`:

```{math}
:label: ss-magnetic-composition

(g_a, \theta_a)\,(g_b, \theta_b) \;=\; (g_a g_b,\; \theta_a\theta_b).
```

{source}`rietx.crystallography.superspace.SuperspaceOperator`

$\theta$ moves nothing in superspace. It is a sign on time-odd quantities: a
moment transforms as $\theta \det(R)\,R$, a displacement as $R$. Pure time
reversal $\{1'|0000\}$ and the anti-translations $\{1'|\mathbf{v}\}$ have the
identity point part, and `rietx` carries them among a group's centrings, as the
magCIF centring loop does.

{cite}`stokes2022` sort the groups into four construct types, with $F$ the
group with every prime removed and $D$ an index-2 subgroup: type 1 is $F$
itself, type 2 the grey group $F + F1'$, type 3 is $D + (F - D)1'$ with the
same lattice, and type 4 is $D + D\{1'|\mathbf{v}\}$ with $2\mathbf{v}$ a
lattice vector. The groups over one superspace group are generated in two
ways. Taking it as $F$, its point generators are primed in every way that
forms a group (types 1 and 3). Taking it as $D$, an anti-translation is added
for each of the sixteen classes of $\mathbf{v}$ with $2\mathbf{v}$ a lattice
vector, and the ones that would add translations are dropped (types 2 and 4).
The results are compared under the equivalence of {eq}`ss-equivalence` with
$\theta$ compared on every operation. The test suite asserts the printed
tables of {cite}`stokes2022` over $P222(0,0,\gamma)000$ and $I222(0,0,\gamma)000$,
and, as a slow test, their count of {{ N_MAGNETIC_SUPERSPACE_GROUPS_D1 }} groups
for one modulation vector. Types 1 to 3 come out as printed; type 4 comes out
two short, which the suite keeps visible as an expected failure.

{source}`rietx.crystallography.superspace.magnetic_superspace_groups`

Every single-$\mathbf{k}$ incommensurate magnetic phase has the group

```{math}
:label: ss-time-reversal-shift

\Omega \;=\; G + \{1' \mid 0\,0\,0\,\tfrac12\}\,G
```

{source}`rietx.crystallography.superspace.SuperspaceGroup.with_time_reversal_shift`

with $G$ a non-magnetic superspace group {cite}`perezmato2012`. The operation
$\{1'|000\tfrac12\}$ multiplies the $n$-th harmonic of a moment by
$\theta\,e^{i\pi n} = -(-1)^n$ and of a displacement by $(-1)^n$. So the moment
modulation keeps odd harmonics only, and a structural modulation it induces
keeps even ones. $\{1'|0000\}$ and $\{1|000\tfrac12\}$ are distinct
operations.

{source}`rietx.crystallography.superspace.SuperspaceOperator.harmonic_factor`

A symbol is the unified magnetic symbol {cite}`campbell2022` of the basic
magnetic group merged with the superspace symbol: $P22'2'(0,0,\gamma)000$ for
type 3, and for types 2 and 4 one phase letter per generator plus one for
$1'$, as in $P222.1'(0,0,\gamma)000s$, which is $\{1'|000\tfrac12\}$ over
$P222(0,0,\gamma)000$ and not the grey group $P222.1'(0,0,\gamma)0000$. As for
the non-magnetic groups, the operator list is the primary datum and a symbol is
a label.

## The group of an irrep at an incommensurate k

For $\mathbf{k} = \mathbf{r} + \lambda\mathbf{d}$ on a symmetry line, the little
group is computed exactly from the declared line, never from a float: an
operation belongs to $G_{\mathbf{k}}$ when $\mathbf{d}R = \mathbf{d}$ and
$\mathbf{r}R - \mathbf{r}$ is a reciprocal-lattice vector, and to the extended
group $G_{\mathbf{k},-\mathbf{k}}$ also when $\mathbf{d}R = -\mathbf{d}$ with
$\mathbf{r}R + \mathbf{r}$ in the reciprocal lattice. This is the same rule
{eq}`ss-operator` imposes on a superspace operation, and one function serves
both.

{source}`rietx.crystallography.representation.irreps.little_group_on_line`

A field $\sum_i c_i\psi_i + \mathrm{c.c.}$ built on a small irrep $D$ is
invariant under the superspace operation $(g, \theta, \delta)$ when

```{math}
:label: ss-irrep-invariance

e^{2\pi i(\delta - \mathbf{k}\cdot\mathbf{v})}\,\mathbf{c}
\;=\; \Gamma(g, \theta)\,\mathbf{c},
```

{source}`rietx.crystallography.representation.incommensurate.operation_matrix`

with $\Gamma(g,\theta) = \theta D(g)$ for $\varepsilon = +1$ and an
conjugate-linear map onto the $-\mathbf{k}$ arm for $\varepsilon = -1$
{cite}`perezmato2012`. For a one-dimensional irrep every operation of the
grey extended little group survives, with $e^{2\pi i\delta} =
\theta\,e^{2\pi i\mathbf{k}\cdot\mathbf{v}}D(g)$: an internal translation of
$\tfrac12$ where that product is $-1$, and of $\tfrac13$, $\tfrac14$ or
$\tfrac16$, with its sign, on polar axes. For a larger irrep the order
parameter can point in several directions, and each class of directions with
its own stabiliser gives one group.

{source}`rietx.crystallography.representation.incommensurate.isotropy_superspace_groups`


## The waves a group allows on a site

A modulation of atom $\mu$ is a Fourier series in the internal coordinate,
$A_\mu(x_4) = \sum_n [A_{\mu,nc}\cos 2\pi n x_4 + A_{\mu,ns}\sin 2\pi n x_4]$,
with $x_4 = \mathbf{q}\cdot(\mathbf{L} + \mathbf{r}_\mu) + t$ taken at the full
basic position of the atom {cite}`perezmato2012` and shifted by a global phase
$t$ {cite}`dewolff1981`. An operation
$(R, \theta \mid \mathbf{v}, \delta)$ of the group that takes atom $\nu$ to atom
$\mu$ plus a lattice vector imposes

```{math}
:label: ss-wave-invariance

A_\mu(\varepsilon x_4 + \delta + M\cdot\mathbf{r}_\nu) \;=\; T(R, \theta)\, A_\nu(x_4),
```

{source}`rietx.crystallography.superspace.constraints.allowed_waves`

with $T = \theta \det(R)\,R$ for a moment, $R$ for a displacement and $1$ for a
scalar such as an occupation {cite}`perezmato2012`. In this lattice basis $\delta$ is the
internal translation of the operation and $M$ the integer row of
{eq}`ss-operator`. $R$ acts on the vector components untransposed, as it does on
a site's coordinates. For the $n$-th harmonic, with $a = 2\pi n(\delta +
M\cdot\mathbf{r}_\nu)$, the rule maps the coefficients as

```{math}
:label: ss-wave-map

\begin{pmatrix} A_{\mu,nc} \\ A_{\mu,ns} \end{pmatrix}
\;=\;
\begin{pmatrix} \cos a & -\varepsilon \sin a \\ \sin a & \varepsilon \cos a \end{pmatrix}
\otimes T
\begin{pmatrix} A_{\nu,nc} \\ A_{\nu,ns} \end{pmatrix},
```

{source}`rietx.crystallography.superspace.constraints.allowed_waves`

so $\varepsilon = -1$ reflects the pair (with no shift it reverses the sine
part alone), and an internal shift $c$ rotates the pair by $2\pi n c$. The operations that keep the
site fix its free coefficients: the average of the map over them is a
projector onto the coefficients they allow. The other operations carry those
coefficients onto each member of the orbit, which gives the sign patterns that
published tables print. The test suite asserts the patterns of
{cite}`stokes2022` on $A2_1'2'2(0,0,\gamma)000$ and those of
{cite}`perezmato2012`, among them a helix forced by an internal shift of
$\tfrac14$ on a fourfold axis, where a wrong sign of the shift gives the
other hand. A site and a group
in different settings are refused unless a transformation between them is
given.

For a parent group, a line of $\mathbf{q}$ and a kind, the groups the small
irreps give are listed with the number of free parameters each allows on each
site. A group smaller than the parent splits a site's orbit into several.
Each split orbit has its own free coefficients, so the list gives a
representative position, a multiplicity and a count for each one, and their
total. The position comes with the tolerance to read it back at. On $P4/mmm$ along $(0,0,\gamma)$, a moment on the general position has
6 free parameters at $n = 1$ where the group keeps all 16 positions in one
orbit. It has 48 where the group splits them into eight orbits of two.

Some irreps are not built: those that an operation taking $\mathbf{k}$ to
$-\mathbf{k}$ pairs with a different irrep, as inversion does with the two
complex irreps of $P4/m$ along $(0,0,\gamma)$, and those where the
matrix relating the two arms squares to the wrong sign, as on $P\bar4$ along
$(0,0,\gamma)$. Each is named with its reason, and the list is then marked
incomplete. A line where no irrep can be built is refused. The list is not
ranked.

{source}`rietx.crystallography.representation.wave_candidates.candidate_groups`

(ss-structure-factor-section)=
## The structure factor

An atom of the basic structure at $\mathbf{r}$ carries functions of
$\bar{x}_4 = \mathbf{q}\cdot(\mathbf{r} + \mathbf{n}) + t$, the internal
coordinate of its position before displacement in cell $\mathbf{n}$: a displacement
$\mathbf{u}(\bar{x}_4)$ and an occupation $p(\bar{x}_4)$. The cells of an
incommensurate crystal sample $\bar{x}_4$ uniformly, so the sum over cells is
an integral over one period. With $\mathbf{h}$ the three basic indices, $m$ the
satellite order and $\mathbf{Q} = \mathbf{h} + m\mathbf{q}$, one atom
contributes {cite}`vansmaalen2007,yamamoto1982`

```{math}
:label: ss-atom-integral

A(\mathbf{h}, m) \;=\; e^{2\pi i\,\mathbf{h}\cdot\mathbf{r}} \int_0^1
p(\bar{x}_4)\, \exp\bigl\{2\pi i\,[\,m\bar{x}_4 +
\mathbf{Q}\cdot\mathbf{u}(\bar{x}_4)\,]\bigr\}\, d\bar{x}_4 .
```

{source}`rietx.crystallography.superspace.modulated_structure_factors`

The displacement is multiplied by $\mathbf{Q}$, the vector the satellite is
measured at, and not by $\mathbf{h}$. The two agree at $m = 0$. The position
enters through $\mathbf{h}$ alone, because $\mathbf{q}\cdot\mathbf{r}$ is
already inside $\bar{x}_4$.

An operation of {eq}`ss-operator` takes the internal coordinate to
$\mathbf{M}\cdot\mathbf{r} + \varepsilon\bar{x}_4 + \delta$ and the
displacement to $R\mathbf{u}$. Because $\mathbf{q}R = \varepsilon\mathbf{q} +
\mathbf{M}$, the image's term is the parent's at transformed indices, and the
sum over the group is {cite}`yamamoto1982`

```{math}
:label: ss-structure-factor

F(\mathbf{h}, m) \;=\; \sum_g e^{2\pi i(\mathbf{h}\cdot\mathbf{v} + m\delta)}
\sum_a f_a(|\mathbf{Q}|)\, T_a(\mathbf{Q}R)\,
A_a(\mathbf{h}R + m\mathbf{M},\, \varepsilon m),
```

{source}`rietx.crystallography.superspace.modulated_structure_factors`

with $T$ the Debye-Waller factor. An operation that maps the atom onto itself
is counted once. A wave that the symmetry of its own site does not allow is
refused, and the message gives the nearest allowed amplitudes. An atom close to a
special position, such as 0.333 for 1/3, is summed where it is, with a warning.
A warning also names an atom whose crenel overlaps that of its own image at the
same place, since the two together exceed full occupation there.

Which images are distinct is decided from the coordinates, so it can change when
an atom moves by a small step. The result carries the choice as `images`. Passed
back with `nodes`, it makes $F$ a smooth function of the parameters, and the
waves are then not checked against the site symmetry again. Where an operation
that keeps the atom has $\mathbf{M} \neq 0$, the phase
$\mathbf{M}\cdot\mathbf{r} + \delta$ turns with the position, and the
amplitudes the site allows turn with it.

A component $\lambda$ of $\mathbf{q}$ moves $\mathbf{Q}$ at fixed indices, with
$\partial\mathbf{Q} = m\,\partial\mathbf{q}$. In the integral only the
displacement term follows, because $\bar{x}_4$ is integrated over and
$\mathbf{M}$ and $\varepsilon$ are integers:

```{math}
:label: ss-atom-integral-q

\frac{\partial A}{\partial\lambda} \;=\; 2\pi i\,m\,
e^{2\pi i\,\mathbf{h}\cdot\mathbf{r}} \int_0^1
\Bigl(\frac{\partial\mathbf{q}}{\partial\lambda}\cdot\mathbf{u}\Bigr)\,
p\, \exp\bigl\{2\pi i\,[\,m\bar{x}_4 + \mathbf{Q}\cdot\mathbf{u}\,]\bigr\}\,
d\bar{x}_4 .
```

{source}`rietx.crystallography.superspace.modulated_structure_factors`

A cell parameter $c$ leaves the integral alone, because positions and amplitudes are
fractional. Both change $s^2 = \tfrac14\,\mathbf{Q}G^*\mathbf{Q}^T$, and so the
form factor and the Debye-Waller factor, through

```{math}
:label: ss-metric-slopes

\frac{\partial s^2}{\partial\lambda} = \tfrac12\,m\,
\mathbf{Q}\,G^*\Bigl(\frac{\partial\mathbf{q}}{\partial\lambda}\Bigr)^{\!T},
\qquad
\frac{\partial s^2}{\partial c} = -\tfrac14\,
\mathbf{Q}\,G^*\,\frac{\partial G}{\partial c}\,G^*\,\mathbf{Q}^T .
```

{source}`rietx.crystallography.superspace.modulated_structure_factors`

### Modulation functions

A displacement or an occupation is a sum of harmonics
$\mathbf{A}_n\cos 2\pi n\bar{x}_4 + \mathbf{B}_n\sin 2\pi n\bar{x}_4$. An atom
present on part of the period only has a crenel, an interval of width $\Delta$
centred on $x_4^0$ {cite}`petricek1995`. On that interval harmonics are no
longer orthogonal, and Legendre polynomials are {cite}`petricek2016`:

```{math}
:label: ss-legendre

\mathbf{u}(\bar{x}_4) \;=\; \sum_{l \ge 1} \mathbf{U}_l\, P_l(\xi),
\qquad
\xi \;=\; \frac{2(\bar{x}_4 - x_4^0)}{\Delta}, \quad -1 < \xi < 1 .
```

{source}`rietx.crystallography.superspace.LegendreWave`

The term $l = 1$ is a straight line, which is the sawtooth displacement.

The occupancy of a {class}`~rietx.crystallography.superspace.ModulatedAtom` is
the occupation where the atom is present. A CIF may give the average over the
whole period instead. For an atom with a crenel that number is $\Delta$ times
smaller.

### The integral

The integral is evaluated numerically, which allows any modulation function
{cite}`petricek2016`. A function of the whole period takes equally spaced
nodes. An atom with a crenel takes Gauss-Legendre nodes on its interval, since
equally spaced nodes across an edge converge only as the inverse of their
number. The count is doubled until doubling changes no integral by more than
{{ MODULATION_QUADRATURE_TOL }}, on a scale where a fully occupied atom without
modulation has the integral 1. That bar is set in error bars. On one published
structure with crenels (178 parameters, 15 322 powder reflections taken as
independent) an error of that size moves no parameter by more than 0.005 of its
esd. The result carries the last change as `quadrature_residual`, which shows
what a fixed `nodes` count costs.

For one harmonic, $\mathbf{u} = \mathbf{B}\sin 2\pi\bar{x}_4$, and full
occupation, the integral is a Bessel function of the first kind,

```{math}
:label: ss-bessel

\int_0^1 \exp\bigl\{2\pi i\,[\,m x + \mathbf{Q}\cdot\mathbf{B}\sin 2\pi x\,]
\bigr\}\,dx \;=\; J_{-m}(2\pi\,\mathbf{Q}\cdot\mathbf{B}),
```

{source}`rietx.crystallography.superspace.modulated_structure_factors`

so every order $m$ has some intensity, which falls with $|m|$ while the
argument is small {cite}`vansmaalen2007`. The test suite checks the function
against this limit, against explicit supercells at rational $\mathbf{q}$
averaged over the section $t_0$, and, for the derivatives, against finite
differences.

A commensurate $\mathbf{q}$ is refused here. Its cells sample a finite set of
$\bar{x}_4$, so its structure factor depends on $t_0$. Magnetic groups,
modulated displacement parameters, and more than one modulation vector are
refused too. The next section takes a magnetic group.

## The magnetic structure factor

A moment that turns or changes size from cell to cell is a function of the same
internal coordinate {cite}`petricek2010`,

```{math}
:label: ss-moment-wave

\mathbf{M}(\bar{x}_4) \;=\; \mathbf{M}_0 + \sum_{k \ge 1}
\bigl[\,\mathbf{C}_k\cos 2\pi k\bar{x}_4 + \mathbf{S}_k\sin 2\pi k\bar{x}_4\,\bigr] .
```

{source}`rietx.crystallography.superspace.ModulatedMoment`

$\mathbf{M}_0$ is the part that is the same in every cell, as in a conical
structure. The moment enters the structure factor linearly, so no integral is
left and each satellite measures one Fourier coefficient. One atom contributes
{cite}`petricek2010`

```{math}
:label: ss-moment-coefficient

A(\mathbf{h}, m) \;=\; e^{2\pi i\,\mathbf{h}\cdot\mathbf{r}}\,\hat{\mathbf{M}}(m),
\qquad
\hat{\mathbf{M}}(0) = \mathbf{M}_0,
\quad
\hat{\mathbf{M}}(\pm k) = \tfrac{1}{2}(\mathbf{C}_k \pm i\,\mathbf{S}_k) .
```

{source}`rietx.crystallography.superspace.modulated_magnetic_structure_factors`

A moment is an axial vector that time reversal changes the sign of. An operation
with time-reversal sign $\theta$ therefore takes it to
$\theta\det(R)\,R\,\mathbf{M}$ {cite}`perezmato2012`, and the sum over the group is

```{math}
:label: ss-magnetic-structure-factor

\mathbf{F}(\mathbf{h}, m) \;=\; p \sum_g
e^{2\pi i(\mathbf{h}\cdot\mathbf{v} + m\delta)}\,\theta\det(R)\,R
\sum_a o_a f_a(|\mathbf{Q}|)\, T_a(\mathbf{Q}R)\,
\mathbf{A}_a(\mathbf{h}R + m\mathbf{M},\, \varepsilon m),
```

{source}`rietx.crystallography.superspace.modulated_magnetic_structure_factors`

with $p$ the magnetic scattering length per μ<sub>B</sub>, $o$ the occupancy, $f$ the
magnetic form factor and $T$ the Debye-Waller factor. The row $\mathbf{M}$ in the
last argument is the one of {eq}`ss-operator` and not a moment. A neutron sees the
part of $\mathbf{F}$ perpendicular to $\mathbf{Q}$, as in {eq}`int-Fperp`.

The square of that part is the same for all the rows the group relates to one
another, and for Friedel opposites. One row times the number of rows so related is
therefore the powder intensity of one domain. For a satellite that number is the
`multiplicity` that {func}`~rietx.crystallography.satellites.satellite_rows` gives
for the superspace group. The parent structure can have a higher Laue class, and
the rows it relates beyond these can belong to other domains.

Two conventions change a structure without an error message. The amplitudes are
in μ<sub>B</sub> along unit vectors parallel to the cell axes. Their phase is
counted from the atom, through $\mathbf{q}\cdot(\mathbf{r} + \mathbf{n})$, and not
from the origin of its cell. An amplitude $\mathbf{S}$ of
$\mathbf{S}\,e^{-2\pi i\,\mathbf{q}\cdot\mathbf{n}} + \text{c.c.}$, which other
programs write {cite}`rodriguezcarvajal2012`, converts through
$\mathbf{T} = \mathbf{S}\,e^{2\pi i\,\mathbf{q}\cdot\mathbf{r}}$, and then
$\mathbf{C} = 2\,\mathrm{Re}\,\mathbf{T}$ and
$\mathbf{S}_1 = 2\,\mathrm{Im}\,\mathbf{T}$.

A group that holds $\{1'|0\,0\,0\,\tfrac12\}$ allows odd harmonics only, so a
constant moment or a second harmonic is refused under it {cite}`petricek2010`. A
moment on an atom whose position or occupation is modulated too is not built.

Which images of an atom are distinct depends on its position, so a small step off a
special position changes $\mathbf{F}$ at once. The result carries `images`. Passing
it back holds that choice, and $\mathbf{F}$ is then a smooth function of the
parameters.

The test suite compares the function with moments placed one by one in the
magnetic supercell at a rational $\mathbf{q}$ and a given $t_0$, and its
derivatives with finite differences. It has not been compared with a measured
pattern.
