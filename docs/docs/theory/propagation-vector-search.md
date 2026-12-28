(ch-k-search)=
# Propagation-vector search

This chapter states how a grid of propagation vectors is ranked against the peaks a nuclear model leaves, and the chance level each rank is read against.

The parent phase is known, so its nuclear lines are known. A propagation vector
$\mathbf{k}$ then predicts a satellite at each position of {eq}`sat-position`.
`rietx.indexing.ksearch.search_kvector` asks which $\mathbf{k}$ of a grid of step
1/{{ K_SEARCH_GRID_DENOMINATOR }} puts satellites where the unexplained peaks are. A
peak matches when a satellite lies within the match radius. The search reads
positions only, so it ranks and does not confirm. A refinement against the whole
profile does that.

## The chance of a match

A vector with many satellites in range matches some peaks by accident. De Wolff
judged an indexed line by the density of possible lines around it
{cite}`dewolff1968`, and the score here descends from that idea. The local band, the covered share and the tail
probability are rietx's own.

Take a band of fixed half-width about peak $i$. Let $p_i$ be the share of the band that
lies within the match radius of a satellite, with overlaps counted once. A peak
placed at random on its band matches with probability $p_i$. For $N$ independent peaks the
number of matches $X$ is then a sum of $N$ unequal coin tosses. The chance of
matching at least the $n$ peaks the vector does match, and its score, are

```{math}
:label: k-chance

P(\mathbf{k}) \;=\; \Pr(X \ge n), \qquad
X = \sum_{i=1}^{N} \mathrm{Bernoulli}(p_i), \qquad
S(\mathbf{k}) \;=\; -\log_{10} P(\mathbf{k}).
```

{source}`rietx.indexing.kvector.score_kvector`

A satellite inside the width of a nuclear line cannot be told from that line's
shoulder. By default, peaks within one full width at half maximum of a nuclear line are
set aside before scoring. The same windows are cut out of each band, so $p_i$ is a share of
the part a peak could have occupied.

A satellite the vector predicts where no peak was seen lowers no score directly. It
raises $p_i$ for the peaks near it.

## The chance level over a grid

The search scores many vectors and reports the best. The best of $N_k$ tries reaches a
low $P$ by accident far more often than one try does. Boole's inequality bounds that
chance {cite}`boole1854`: the probability that at least one of several events happens is
at most the sum of their probabilities, whether or not they are independent. Neighbouring
vectors of a grid match many of the same peaks, so independence could not be assumed.

The grid is divided into strata by symmetry: points, lines, planes, then the general
vectors. Stratum $s$ holds $n_s$ vectors and is given a share $w_s$ of the level $\alpha$,
with $\sum_s w_s = 1$. Holding each of its vectors to the score
$\log_{10}(n_s / w_s \alpha)$ gives

```{math}
:label: k-boole

\Pr\bigl(\text{some } \mathbf{k} \text{ reaches its level}\bigr)
\;\le\; \sum_s n_s \,\frac{w_s\,\alpha}{n_s} \;=\; \alpha.
```

{source}`rietx.indexing.kvector.kgrid_bound`

Each row of the ranking carries the same statement as an adjusted probability,

```{math}
:label: k-adjusted

\tilde{P}(\mathbf{k}) \;=\; \min\Bigl(1,\; \frac{n_s}{w_s}\,P(\mathbf{k})\Bigr),
```

{source}`rietx.indexing.ksearch.search_kvector`

and a row clears when $\tilde{P} \le \alpha$. The default weighting gives every vector the
same share, $w_s = n_s / N_k$, so $\tilde{P} = \min(1, N_k P)$ and every vector is held to
$\log_{10}(N_k/\alpha)$. A reader who wants another level compares $\tilde{P}$ with it. No
rerun is needed.

$N_k$ counts the vectors that were scored. A search its budget cut has a smaller $N_k$, and
its probabilities say nothing about the part left. The bound also says nothing about a
vector between grid points, or about peaks that are not placed at random.

## Peaks that crowd the nuclear lines

A nuclear profile with a wrong width leaves false peaks on the shoulders of its lines. They
are not placed at random, and {eq}`k-boole` does not cover them. The search has a second
test for them.

Let $d_i$ be the distance from peak $i$ to a nuclear line in units of that line's window,
smallest over the lines. Let $F_0(d)$ be the share of the range outside the windows that lies
within $d$ of a line. If the peaks were placed uniformly outside the windows, the values
$u_i = F_0(d_i)$ would be uniform on 0 to 1. Crowded peaks have small $u_i$. With the $u_i$ in
ascending order, the one-sided Kolmogorov-Smirnov statistic is

```{math}
:label: k-crowding

D^{+} \;=\; \max_{1 \le i \le N} \Bigl(\frac{i}{N} - u_{(i)}\Bigr),
```

{source}`rietx.indexing.ksearch.KCrowding`

and its probability is taken from the exact distribution for $N$ peaks
{cite}`birnbaum1951`. A small value has two readings: a profile misfit, or a real $\mathbf{k}$
whose satellites sit near nuclear lines. The search warns when it falls below $\alpha$, and
keeps every row.

## A vector between grid points

The grid holds rational vectors only. An incommensurate vector is declared as a line,

```{math}
:label: k-line

\mathbf{q}(\boldsymbol\lambda) \;=\; \mathbf{q}_r + \sum_j \lambda_j\,\mathbf{f}_j ,
```

with an exact rational part $\mathbf{q}_r$ and one integer direction $\mathbf{f}_j$ for each free
parameter $\lambda_j$. Its satellites are those of {eq}`sat-position` at $\mathbf{q}$.
`score_kline` gives the score of {eq}`k-chance` at each $\lambda$ the caller lists. It also
states how far one step of the list can move a satellite in 2θ, to be held against the match
radius. `kline_null` gives the highest score of the same list on shuffled peaks.

{source}`rietx.indexing.kline.score_kline`

`refine_kline` starts from one $\lambda$. It assigns each peak to the nearest satellite within the match
radius, then minimises

```{math}
:label: k-line-chi2

\chi^2(\boldsymbol\lambda) \;=\; \sum_i
\frac{\bigl(2\theta_i - 2\theta_{\mathrm{calc}}(\mathbf{H}_i + m_i\,\mathbf{q}(\boldsymbol\lambda)) - z\bigr)^2}{\sigma_i^2}
```

over the assigned peaks, with each $(\mathbf{H}_i, m_i)$ held and $z$ the zero shift. It assigns the
peaks again at the new $\lambda$. Satellites that share a position at every $\lambda$ count as one, as
$(2\,\bar1\,6\,\bar1)$ and $(2\,\bar1\,\bar6\,1)$ do on $R\bar3$: the cell relates them and the Laue class does not. The matching stops when the assignment repeats itself. Neither step raises
the sum in which an unassigned peak counts as one match radius, so the matching ends.

{source}`rietx.indexing.kline.refine_kline`

The answer is local. Satellites repeat along the line, so a start one spacing away settles on
a wrong assignment. That shows as unmatched peaks or as a large $\chi^2$ per degree of freedom,
and the result carries both. As many matched peaks as free parameters leave nothing to show it.

## The esd of a refined vector

Let $J$ hold the derivatives of the calculated 2θ by $\boldsymbol\lambda$, $K$ those by the cell and
the zero shift, and $W$ the weights $1/\sigma_i^2$. The cell and zero come from the nuclear fit,
with covariance $C$. An error in them moves every satellite, and $\boldsymbol\lambda$ shifts to
compensate. To first order, with peak errors independent of the nuclear fit's,

```{math}
:label: k-line-cov

\operatorname{cov}(\boldsymbol\lambda) \;=\; (J^\top W J)^{-1} + D\,C\,D^\top,
\qquad D \;=\; -(J^\top W J)^{-1} J^\top W K .
```

{source}`rietx.indexing.kline.refine_kline`

The first term alone is a lower limit. Without the nuclear fit the result says "positions
only". Peaks without an esd give a $\boldsymbol\lambda$ without one. An error in the wavelength or
from a displaced sample is in neither term.

`refine_kline` measures $\boldsymbol\lambda$ against each fraction the caller names, and against the
nearest one up to a denominator the caller gives. With the full covariance it gives the distance in
esd. With more than one free direction the joint distance is
$\sqrt{\boldsymbol\Delta^\top \operatorname{cov}(\boldsymbol\lambda)^{-1} \boldsymbol\Delta}$. It then also
gives the $\chi^2$ of the same peaks at the fraction itself, with no parameter fitted,

```{math}
:label: k-line-fraction

\chi^2_f \;=\; \mathbf{r}_f^\top \bigl(W^{-1} + K\,C\,K^\top\bigr)^{-1} \mathbf{r}_f ,
```

{source}`rietx.indexing.kline.KFraction`

where $\mathbf{r}_f$ holds each peak minus its nearest satellite at the fraction. Peaks that belong to
the fraction give about their number, and somewhat less where satellites lie close together. These are measurements and not a verdict: rietx does not call
a vector commensurate.

At some fractions two satellites meet. Those of $\mathbf{q}$ and $-\mathbf{q}$ do at $\lambda = \tfrac12$ on
$(0, 0, \gamma)$ of a primitive lattice. A peak near the meeting point is assigned to the satellite on its
own side, so its error is fitted as a shift, and $\boldsymbol\lambda$ comes out away from the fraction even
when the fraction is true. The bias grows against the esd with the number of peaks. The result
therefore gives no distance to such a fraction. It lists the peaks concerned and gives $\chi^2_f$, which
has no such bias. Satellites that pass within a peak esd of each other act the same way, as those of a
cell with $a$ nearly equal to $b$ do. Their peaks are listed as close, and the distance beside them
is too large where most of the matched peaks are listed.

Satellites of $\mathbf{q}$ and $-\mathbf{q}$ also meet at $k = 0$, on the points of the parent's reciprocal lattice.
Peaks that a poor nuclear model leaves on its own lines therefore settle at a small $\boldsymbol\lambda$ that looks
several esd from zero. The fit's reason says when every matched peak lies within the match radius of such a
point. Name 0 as a fraction and compare its $\chi^2_f$, which needs the peak esds and the nuclear fit.

The distance is to the fraction as written. On $(0, 0, \gamma)$ of a primitive lattice $\tfrac14$ and
$\tfrac34$ give the same satellites and the same $\chi^2_f$, at different distances.

A satellite can also turn back along the line. Those of $(\tfrac12, \tfrac12, \gamma)$ with $l = 0$ do at
$\gamma = 0$ where $\mathbf{c}^*$ is perpendicular to $\mathbf{a}^*$ and $\mathbf{b}^*$: the slope of 2θ is zero there. With $\mathbf{v}$ a unit vector along the line, $e$ the esd of
$\mathbf{q}$ along it from {eq}`k-line-cov`, and $\mathbf{b}$ the change of the weighted positions
from the quadratic part of $|\mathbf{Q}|^2$, per unit of squared length, the slope can vanish within one esd only if

```{math}
:label: k-line-turn

2\,e\,\lVert \mathbf{b} \rVert \;\ge\; \lVert W^{1/2} J\,\mathbf{v} \rVert .
```

{source}`rietx.indexing.kline.refine_kline`

Where that holds at the fitted value, in any of the directions the peaks measure independently, the
fit is undetermined and gives no $\boldsymbol\lambda$. Where it holds at a fraction, the distance to that
fraction is withheld.
