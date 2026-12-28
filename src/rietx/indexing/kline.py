"""A real propagation vector on a declared line: its score, its fit, its esd (WP-1418 M-8, K3a).

:mod:`~rietx.indexing.kvector` scores rational k on a grid of step 1/n and
claims nothing between the grid points.  An incommensurate vector sits between
them.  This module takes the line it sits on, q = q_r + Σ_j λ_j f_j (a
:class:`~rietx.crystallography.superspace.ModulationVector`: an exact rational
part and one integer direction per free parameter), and gives each step of
finding its λ as a public call:

* :func:`score_kline` scores the λ the caller lists, with the statistic of
  :func:`~rietx.indexing.kvector.score_kvector`, and states how far one step of
  the list moves a satellite;
* :func:`kline_null` gives the best score of that same list on shuffled peaks;
* :func:`refine_kline` refines λ from a start by least squares on the peak
  positions, with its esd, and measures it against the fractions the caller
  asks for.

**Nothing here ranks, picks or judges.**  No call returns a best row, chooses a
start, or says whether a λ is commensurate.  The line, the list, the start and
the match radius are required arguments.

**What an esd here covers.**  The peak esds, and, when the nuclear fit's cell
and zero are given with their covariance (:class:`KNuclearFit`), those too.
Every satellite position depends on the cell, so an esd from the peaks alone is
a lower limit.  It is labelled "positions only", and no distance to a fraction
is given on it.

Clean room: the positions are the package's own
(:func:`~rietx.crystallography.satellites.satellite_rows`), the rest is
weighted least squares and first-order propagation of a covariance.  No
other program's source was read.
"""

from __future__ import annotations

import itertools
import math
import operator
from collections.abc import Sequence, Set
from dataclasses import dataclass
from fractions import Fraction
from typing import Literal

import numpy as np
from scipy.optimize import least_squares

from ..crystallography.lattice import reciprocal_metric_tensor
from ..crystallography.representation.irreps import equivalent_kvectors
from ..crystallography.satellites import (
    satellite_positions,
    satellite_rows,
)
from ..crystallography.superspace import ModulationVector
from ..model.restraints import _metric_g_derivs
from .kvector import (
    _CHUNK,
    KParent,
    KPeaks,
    _draw,
    _exclude_windows,
    _harmonics,
    _positive,
    _score_rows,
    _scoring_exclusions,
    _two_theta,
    _windows,
    as_kpeaks,
)

__all__ = [
    "KLineScores",
    "KLineNull",
    "KNuclearFit",
    "KLineMatch",
    "KFraction",
    "KLineFit",
    "score_kline",
    "kline_null",
    "refine_kline",
]

Outcome = Literal["settled", "cycle", "undetermined"]
EsdBasis = Literal["positions only", "positions, cell and zero"]


# --------------------------------------------------------------------------
# reading the arguments
# --------------------------------------------------------------------------

def _line(q, where: str, name: str) -> ModulationVector:
    """``q`` as a line; ``name`` is the argument of ``where`` that takes its values."""
    said = (f"declare the line with a parameter letter, for example '(1/2,1/2,γ)', and pass "
            f"its value in {name}; a commensurate k on its own is scored by "
            "kvector.score_kvector")
    if isinstance(q, ModulationVector):
        return q
    if isinstance(q, str):
        try:
            return ModulationVector.parse(q)
        except ValueError as exc:
            raise ValueError(f"{where}: q={q!r} is not a modulation vector with a free "
                             f"direction ({exc}); {said}") from exc
    raise TypeError(f"{where}: q is {q!r} (type {type(q).__name__}), and a vector of numbers "
                    f"does not say which components are exact and which are free; {said}")


def _read_peaks(peaks, parent: KParent, where: str) -> tuple[KPeaks, np.ndarray]:
    """The positions, refused when they contradict the parent they are read with."""
    said = getattr(peaks, "wavelength", None)
    if said is not None and not math.isclose(float(said), parent.wavelength, rel_tol=1e-9):
        raise ValueError(
            f"{where}: the peak list was made at a wavelength of {float(said)} Å and the parent "
            f"has {parent.wavelength} Å. A 2θ means a different d at each, so give both the "
            "wavelength the pattern was measured at")
    flagged = [p for p in getattr(peaks, "peaks", None) or () if not getattr(p, "usable", True)]
    if flagged:
        first = flagged[0]
        raise ValueError(
            f"{where}: {len(flagged)} peak(s) of the list are flagged as not usable (first: "
            f"{first.two_theta}° 2θ, {', '.join(first.flags)}). Pass the list without them, "
            "peaks.model_copy(update={'peaks': peaks.usable()})")
    kp = as_kpeaks(peaks)
    tt = np.asarray(kp.two_theta, dtype=np.float64)
    out = ~((tt >= parent.two_theta_min) & (tt <= parent.two_theta_max))
    if out.any():
        raise ValueError(
            f"{where}: {int(out.sum())} peak(s) lie outside the parent's 2θ range "
            f"[{parent.two_theta_min}, {parent.two_theta_max}] (first: {float(tt[out][0])}). "
            "Satellites are computed inside that range only: drop the peak, or give the parent "
            "the measured range")
    return kp, tt


def _refuse_set(values, q: ModulationVector, where: str, name: str) -> None:
    if isinstance(values, Set):
        raise ValueError(f"{where}: {name}={values!r} is a set, which has no order to pair its "
                         f"values with the free directions of q={q.label()} or to step along; "
                         "pass a tuple, in the order of q.free")


def _is_real(x) -> bool:
    return (isinstance(x, (int, Fraction, float, np.integer, np.floating))
            and not isinstance(x, (bool, np.timedelta64)))


def _value(x, where: str, name: str):
    """One λ: an int or ``Fraction`` exact, a float real; else refused."""
    if not _is_real(x):
        raise TypeError(
            f"{where}: {name} holds {x!r} (type {type(x).__name__}), which is not a "
            "number; pass a float, or a Fraction for a commensurate value")
    if isinstance(x, Fraction):
        return x
    if isinstance(x, (int, np.integer)):
        return Fraction(int(x))
    v = float(x)
    if not math.isfinite(v):
        raise ValueError(f"{where}: {name} holds {x!r}, which is not finite")
    return v


def _grid(q: ModulationVector, lambdas, where: str) -> tuple[tuple, ...]:
    """The listed λ, one tuple per free direction."""
    n = q.dimension
    _refuse_set(lambdas, q, where, "lambdas")
    try:
        items = list(lambdas)
    except TypeError:
        items = None
    if items is not None and n == 1 and items and all(_is_real(x) for x in items):
        items = [items]
    if items is None or len(items) != n or any(_is_real(x) for x in items):
        raise ValueError(
            f"{where}: q={q.label()} has {n} free direction(s), and lambdas must give "
            f"one sequence of values for each, in the order of q.free; got {lambdas!r}")
    out = []
    for values in items:
        if isinstance(values, str):
            raise TypeError(f"{where}: lambdas holds {values!r}, a text; pass numbers, or a "
                            "Fraction for an exact value")
        _refuse_set(values, q, where, "lambdas")
        row = tuple(_value(x, where, "lambdas") for x in values)
        if not row:
            raise ValueError(f"{where}: lambdas gives a free direction no value")
        if len({float(x) for x in row}) != len(row):
            raise ValueError(f"{where}: lambdas gives the same value twice in one direction")
        out.append(row)
    return tuple(out)


def _start(q: ModulationVector, start) -> np.ndarray:
    _refuse_set(start, q, "refine_kline", "start")
    if isinstance(start, str):
        raise TypeError(f"refine_kline: start is {start!r}, a text; pass a number, or a Fraction "
                        "for an exact value")
    try:
        values = [start] if _is_real(start) else list(start)
    except TypeError:
        raise TypeError(f"refine_kline: start is {start!r}; pass one value per free direction "
                        f"of q={q.label()}, since where to begin is never assumed") from None
    if len(values) != q.dimension:
        raise ValueError(
            f"refine_kline: q={q.label()} has {q.dimension} free direction(s), and start "
            f"gives {len(values)} value(s); pass one per free direction, in the order of q.free")
    return np.array([float(_value(x, "refine_kline", "start")) for x in values])


def _is_lattice_point(parent: KParent, q: ModulationVector, point) -> bool:
    k = q.value(*(Fraction(x) for x in point))
    return (all(c.denominator == 1 for c in k)
            and equivalent_kvectors(parent.group, k, (0, 0, 0)))


def _zero_vector(parent: KParent, q: ModulationVector, lam) -> tuple[Fraction, ...] | None:
    """The λ nearest ``lam`` where q is a reciprocal-lattice vector, if that is near.

    q is integral only where every λ is a multiple of 1/D, D being the
    denominators of its rational part times the determinants of its free part.
    So the nearest such multiple is the only one closer than 1/(2D), and
    ``None`` means that no zero vector is.
    """
    free = np.asarray(q.free, dtype=np.int64)
    n = len(free)
    minors = [abs(round(float(np.linalg.det(free[:, list(c)]))))
              for c in itertools.combinations(range(3), n)]
    whole = math.lcm(*(c.denominator for c in q.rational)) * math.lcm(*(m for m in minors if m))
    near = tuple(Fraction(round(float(x) * whole), whole) for x in lam)
    return near if _is_lattice_point(parent, q, near) else None


def _refuse_lattice_point(parent: KParent, q: ModulationVector, point, where: str,
                          name: str) -> None:
    """Refuse a λ whose q is a reciprocal-lattice vector, by the caller's name."""
    if _is_lattice_point(parent, q, point):
        shown = ", ".join(str(x) for x in point)
        raise ValueError(
            f"{where}: {name} = {shown} puts q={q.label()} on a reciprocal-lattice vector "
            "(k = 0), where every satellite is a nuclear line; leave that value out")


# --------------------------------------------------------------------------
# 1. the score along the line
# --------------------------------------------------------------------------

@dataclass(frozen=True, repr=False)
class KLineScores:
    """The score at each λ the caller listed (:func:`score_kline`).

    ``points[i]`` is one λ per free direction, in the product order of
    ``lambdas``, never sorted by score.  ``scores[i]``, ``n_matched[i]`` and
    ``n_positions[i]`` are what
    :func:`~rietx.indexing.kvector.score_kvector` gives there, and
    ``positions[i]`` the satellites' 2θ.  ``n_positions[i]`` counts the values
    in it, so satellites that share a line but differ in the last digit count
    more than once.

    ``step_shift_deg[j]`` is the most a satellite inside the range can move, in
    ° 2θ, over the widest step of direction j: the step's change of |Q| at the
    top of the range, for the highest harmonic with q's free part along Q.  It
    is ``None`` for a direction with one value.  A list whose shift is larger
    than ``radius`` can step over a λ that matches every peak; ``coverage``
    states the two numbers side by side.
    """

    parent: KParent
    peaks: KPeaks
    q: ModulationVector
    lambdas: tuple[tuple, ...]
    harmonics: tuple[int, ...]
    radius: float
    band_deg: float
    exclude: tuple[tuple[float, float], ...]
    points: tuple[tuple, ...]
    scores: np.ndarray
    n_matched: np.ndarray
    n_positions: np.ndarray
    positions: tuple[np.ndarray, ...]
    step_shift_deg: tuple[float | None, ...]
    coverage: str

    def __repr__(self) -> str:
        return (f"KLineScores(q={self.q.label()}, {len(self.points)} values of λ, "
                f"N={len(self.peaks)} peaks; {self.coverage})")


def _step_shift(parent: KParent, q: ModulationVector, grid, harmonics) -> tuple:
    """The largest 2θ shift one step makes inside the range, per direction.

    |Q(λ + Δ)| − |Q(λ)| ≤ m |f*| Δ, and 2θ(|Q|) is convex, so the step that
    ends at the top of the range is the largest.
    """
    gstar = np.asarray(reciprocal_metric_tensor(*parent.cell))
    top = 2.0 * math.sin(math.radians(parent.two_theta_max / 2.0)) / parent.wavelength
    out = []
    for values, f in zip(grid, q.free):
        x = np.sort([float(v) for v in values])
        if len(x) < 2:
            out.append(None)
            continue
        fv = np.asarray(f, dtype=np.float64)
        ds = max(harmonics) * math.sqrt(float(fv @ gstar @ fv)) * float(np.diff(x).max())
        below = max(top - ds, 0.0)
        out.append(parent.two_theta_max
                   - math.degrees(2.0 * math.asin(below * parent.wavelength / 2.0)))
    return tuple(out)


def _line_coverage(q: ModulationVector, shifts, radius: float) -> str:
    parts = [f"one step moves a satellite by up to {s:.3g}° 2θ"
             + (f" in direction {j + 1}" if len(shifts) > 1 else "")
             for j, s in enumerate(shifts) if s is not None]
    head = "; ".join(parts) if parts else "one value of λ"
    return (f"{head}, against a match radius of {radius:g}°; nothing is claimed "
            f"about a λ that is not listed, or about a q off {q.label()}")


def score_kline(peaks, parent: KParent, q, lambdas, *, radius: float, band_deg: float,
                harmonics: Sequence[int] = (1,), exclude=()) -> KLineScores:
    """The score of every λ the caller lists on the line ``q``.

    ``q`` is a :class:`~rietx.crystallography.superspace.ModulationVector` or
    its text, ``"(1/2,1/2,γ)"``; a vector of numbers is refused, because it
    does not say which part is free.  ``lambdas`` gives one sequence of values
    per free direction (a plain sequence on a line with one), and every
    combination is scored.  A ``Fraction`` is an exact commensurate value and
    gives the score :func:`~rietx.indexing.kvector.score_kvector` gives that k.

    ``radius``, ``band_deg``, ``harmonics`` and ``exclude`` are
    :func:`~rietx.indexing.kvector.score_kvector`'s, with the same meaning, and
    so are the peaks: ° 2θ with the zero shift already taken out.

    The step is the caller's.  The result's ``step_shift_deg`` says how far one
    step moves a satellite at the top of the range, which is the number to hold
    against ``radius``.

    What this does **not** do: it does not sort, and it returns no best value.
    The highest of many scores is high by chance alone; :func:`kline_null`
    measures by how much for this list.
    """
    where = "score_kline"
    kp, tt = _read_peaks(peaks, parent, where)
    r = _positive(radius, "radius")
    band = _positive(band_deg, "band_deg")
    orders = _harmonics(harmonics)
    line = _line(q, where, "lambdas")
    grid = _grid(line, lambdas, where)
    lo, hi = parent.two_theta_min, parent.two_theta_max
    pairs, allowed = _scoring_exclusions(exclude, tt, lo, hi)
    points = tuple(itertools.product(*grid))
    for point in points:
        _refuse_lattice_point(parent, line, point, where, "lambdas")
    positions = []
    for point in points:
        d = satellite_positions(parent.group, parent.cell, parent.wavelength, (lo, hi),
                                line, point, orders)
        x = np.unique(_two_theta(d, parent.wavelength))
        positions.append(x[(x >= lo) & (x <= hi)])
    scores = np.zeros(len(points))
    matched = np.zeros(len(points), dtype=np.int64)
    for c in range(0, len(points), _CHUNK):
        _m, _p, n, _bp, score = _score_rows(_windows(positions[c:c + _CHUNK], r, lo, hi),
                                            tt, lo, hi, band, allowed)
        scores[c:c + _CHUNK], matched[c:c + _CHUNK] = score, n
    shifts = _step_shift(parent, line, grid, orders)
    return KLineScores(
        parent=parent, peaks=kp, q=line, lambdas=grid, harmonics=orders, radius=r,
        band_deg=band, exclude=pairs, points=points, scores=scores, n_matched=matched,
        n_positions=np.array([len(x) for x in positions], dtype=np.int64),
        positions=tuple(positions), step_shift_deg=shifts,
        coverage=_line_coverage(line, shifts, r))


# --------------------------------------------------------------------------
# 2. the null of the scan
# --------------------------------------------------------------------------

@dataclass(frozen=True, repr=False)
class KLineNull:
    """The best score of a scan on shuffled peaks (:func:`kline_null`).

    ``sample[s]`` is the highest score of shuffle s over the scan's own list,
    and ``shuffles[s]`` its positions.  ``scan_maximum`` is the highest score
    of the peaks themselves, and ``n_at_or_above`` how many shuffles reach it.
    Both are read off, not judged: no level is set here.
    """

    scan: KLineScores
    seed: int
    n_shuffles: int
    sample: tuple[float, ...]
    shuffles: tuple[tuple[float, ...], ...]
    scan_maximum: float
    n_at_or_above: int

    def __repr__(self) -> str:
        return (f"KLineNull(highest score of the scan {self.scan_maximum:.3f}, reached by "
                f"{self.n_at_or_above} of {self.n_shuffles} shuffles, seed={self.seed}; "
                f"{self.scan.coverage})")


def kline_null(scan: KLineScores, *, n_shuffles: int, seed: int) -> KLineNull:
    """The highest score of ``scan``'s list on shuffled peaks.

    Each shuffle draws as many positions as the scan has peaks, uniformly over
    the parent's 2θ range outside the scan's ``exclude`` windows, as
    :func:`~rietx.indexing.kvector.kgrid_null` draws them.  The list, the
    radius, the band, the harmonics and the windows are the scan's own, so the
    two cannot disagree.  The same seed gives the same sample.

    The shuffled peaks are independent and uniform.  Peaks that crowd the
    nuclear lines, as a misfitted profile leaves them, are neither, and this
    sample does not cover them.
    """
    if not isinstance(scan, KLineScores):
        raise TypeError(f"kline_null: scan must be the KLineScores of score_kline, "
                        f"not {type(scan).__name__}")
    n_sh = operator.index(n_shuffles)
    if n_sh < 1:
        raise ValueError(f"n_shuffles must be at least 1, got {n_shuffles!r}")
    seed_ = operator.index(seed)
    lo, hi = scan.parent.two_theta_min, scan.parent.two_theta_max
    pairs, allowed = _exclude_windows(scan.exclude, lo, hi)
    draws = _draw(allowed, np.random.default_rng(seed_), (n_sh, len(scan.peaks)))
    best = np.full(n_sh, -np.inf)
    for c in range(0, len(scan.points), _CHUNK):
        win = _windows(scan.positions[c:c + _CHUNK], scan.radius, lo, hi)
        for s in range(n_sh):
            score = _score_rows(win, draws[s], lo, hi, scan.band_deg,
                                allowed if pairs else None)[4]
            best[s] = max(best[s], float(score.max()))
    top = float(scan.scores.max())
    return KLineNull(scan=scan, seed=seed_, n_shuffles=n_sh,
                     sample=tuple(float(x) for x in best),
                     shuffles=tuple(tuple(float(x) for x in row) for row in draws),
                     scan_maximum=top, n_at_or_above=int((best >= top).sum()))


# --------------------------------------------------------------------------
# 3. the nuclear fit a λ leans on
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class KNuclearFit:
    """The nuclear fit's cell and zero, with their covariance.

    ``cell`` is the six constants in Å and degrees and must be the parent's.
    ``zero_deg`` is the zero shift still in the peak positions, in ° 2θ
    (observed = calculated + zero): 0 when it was taken out of them before.
    ``covariance`` is 7 × 7 over (a, b, c, α, β, γ, zero), in those units.  Its
    zero row is the fit's either way, because a shift that was subtracted is no
    better known for it.  A constant tied to another carries the same variance
    and their full covariance; a constant that was fixed has a zero row.

    The covariance is that of a fit whose errors are independent of the
    satellite peaks' errors.
    """

    cell: tuple[float, float, float, float, float, float]
    zero_deg: float
    covariance: tuple[tuple[float, ...], ...]

    def __post_init__(self) -> None:
        cell = tuple(float(c) for c in self.cell)
        if len(cell) != 6:
            raise ValueError(f"KNuclearFit: cell has six constants, got {len(cell)}")
        zero = float(self.zero_deg)
        if not math.isfinite(zero):
            raise ValueError(f"KNuclearFit: zero_deg is {self.zero_deg!r}, not a finite number")
        c = np.asarray(self.covariance, dtype=np.float64)
        if c.shape != (7, 7) or not np.isfinite(c).all():
            raise ValueError(
                "KNuclearFit: covariance must be a finite 7 x 7 matrix over (a, b, c, alpha, "
                f"beta, gamma, zero), got shape {c.shape}")
        var = np.diag(c)
        fixed = var == 0.0
        scale = np.sqrt(np.where(var > 0.0, var, 1.0))
        # in units of the esds, so that small esds hide no contradiction
        corr = c / np.outer(scale, scale)
        if ((var < 0.0).any() or c[fixed].any() or c[:, fixed].any()
                or np.abs(corr - corr.T).max() > 1e-6
                or np.linalg.eigvalsh((corr + corr.T) / 2.0).min() < -1e-6):
            raise ValueError(
                "KNuclearFit: covariance is not a covariance matrix (it must be symmetric, "
                "with no negative eigenvalue, and a constant without a variance has no "
                "covariance either); check the order (a, b, c, alpha, beta, gamma, zero) and "
                "that esds were squared")
        object.__setattr__(self, "cell", cell)
        object.__setattr__(self, "zero_deg", zero)
        object.__setattr__(self, "covariance", tuple(tuple(float(x) for x in row) for row in c))


_PAIRS = ((0, 0), (1, 1), (2, 2), (1, 2), (0, 2), (0, 1))


def _check_nuclear(nuclear, parent: KParent) -> None:
    if not isinstance(nuclear, KNuclearFit):
        raise TypeError("refine_kline: nuclear must be a KNuclearFit (cell, zero_deg, "
                        f"covariance), not {type(nuclear).__name__}")
    if not np.allclose(nuclear.cell, parent.cell, rtol=1e-9, atol=0.0):
        raise ValueError(
            f"refine_kline: nuclear.cell is {nuclear.cell} and parent.cell is {parent.cell}. "
            "The satellites are computed from the parent's cell, so the covariance must "
            "belong to that cell: build the KParent from the nuclear fit's cell, unrounded")
    # the cell may only vary in ways the parent's point group keeps
    jac = np.array([[d[i, j] for i, j in _PAIRS]
                    for d in _metric_g_derivs(parent.cell)]).T
    ops = [np.array(op.rot, dtype=np.float64) / op.DEN
           for op in parent.group.operations().sym_ops]
    proj = np.zeros((6, 6))
    for col, (i, j) in enumerate(_PAIRS):
        g = np.zeros((3, 3))
        g[i, j] = g[j, i] = 1.0
        mean = sum(r.T @ g @ r for r in ops) / len(ops)
        proj[:, col] = [mean[a, b] for a, b in _PAIRS]
    cov = jac @ np.asarray(nuclear.covariance)[:6, :6] @ jac.T
    out = (np.eye(6) - proj) @ cov @ (np.eye(6) - proj).T
    if np.diag(out).max() > 1e-6 * max(np.diag(cov).max(), np.finfo(float).tiny):
        raise ValueError(
            "refine_kline: nuclear.covariance lets the cell vary in a way the parent's space "
            f"group {parent.space_group} forbids. A constant tied to another carries the same "
            "variance and their full covariance (a = b gives var a = var b = cov(a, b)), and an "
            "angle the group fixes has a zero row and column")


# --------------------------------------------------------------------------
# 4. the refinement
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class KLineMatch:
    """One peak and the satellite it was refined against.

    ``peak`` indexes the peak list, ``hklm`` is the satellite's (h, k, l, m),
    ``two_theta_calc`` its position at the refined λ (zero shift included) and
    ``offset_deg`` the peak minus it.  Rows that share a position at every λ are
    one satellite, and the last of them in the order of (h, k, l, m) stands for
    all.  ``rows_within_radius`` counts the satellites inside the match radius of
    this peak: above one, the nearest was taken and another was as admissible.
    """

    peak: int
    hklm: tuple[int, int, int, int]
    two_theta_calc: float
    offset_deg: float
    rows_within_radius: int


@dataclass(frozen=True)
class KFraction:
    """A rational value beside a refined λ, measured against the same peaks.

    ``values`` is one ``Fraction`` per free direction.  ``named`` is true for a
    value the caller gave, false for the nearest one up to the caller's
    ``partner_max_denominator``.  The distances are to the value as written.
    One that gives the same satellites, as 3/4 does for 1/4 on (0, 0, γ) of a
    primitive lattice, has the same ``chi2`` and another distance.

    A value that makes q a reciprocal-lattice vector (k = 0) is allowed.  Its
    ``chi2`` is that of the peaks on the parent's lattice points, all of them,
    glide and screw absences included.  Satellites of q and −q meet there, so it
    has no distance.

    ``chi2`` is χ² of the matched peaks at ``values`` instead of at λ, each
    peak on its nearest satellite there.  Its weights hold the peak esds and
    the nuclear covariance, and no parameter is fitted, so peaks that belong to
    the fraction give about their number, and somewhat less where satellites
    lie close together.

    ``n_esd`` is |λ − value| / esd in each direction and ``n_esd_joint`` the
    same distance taken with the correlation, √(Δᵀ C⁻¹ Δ); with one direction
    they agree.  ``crossing`` lists the matched peaks (their indices) whose
    satellite meets another at ``values`` and leaves it at another rate, as
    those of q and −q do at ½.  Where the matched satellites together turn
    back within one esd of ``values``, as the (h k 0 ±1) of (1/2, 1/2, γ) do
    at 0, it lists every matched peak.  A satellite that reaches Q = 0 there
    turns back by itself, and its peak alone is listed.  When it is not empty both distances
    are ``None``: such a peak is matched to whichever satellite its error
    favours, so near the crossing λ is pushed away from it and the distance
    would call a true fraction several esd wrong.  Read ``chi2`` there.

    ``close`` lists the peaks not in ``crossing`` whose satellite lies, at
    ``values``, within the peak's own esd of another that moves at another
    rate, as in a cell with a nearly equal to b.  The same bias acts on them.
    The distances are given, and are too large where most peaks are listed;
    read ``chi2`` first.  It is ``None`` when the peaks have no esd.

    ``chi2`` and the distances are ``None`` as well when the peaks have no esd,
    the fit had no :class:`KNuclearFit`, or no satellite is in range there.
    """

    values: tuple[Fraction, ...]
    named: bool
    chi2: float | None
    n_esd: tuple[float, ...] | None
    n_esd_joint: float | None
    crossing: tuple[int, ...]
    close: tuple[int, ...] | None


@dataclass(frozen=True, repr=False)
class KLineFit:
    """λ refined on the peak positions (:func:`refine_kline`).

    ``outcome`` says how it ended, and ``reason`` puts it in words:

    * ``"settled"``: the assignment of peaks to satellites stopped changing;
    * ``"cycle"``: it came back to an earlier assignment without settling, which
      only peaks exactly between two satellites, or at the radius, can cause;
    * ``"undetermined"``: the matched peaks do not fix every λ, because they are
      too few, or because their satellites together turn back along the line
      within one esd of the fitted value, counting the cell and zero when a
      :class:`KNuclearFit` was given.

    Only a settled fit has a λ; on the other two every field from ``lambdas``
    down is ``None``.  A settled fit is a **local** answer: it is the λ nearest
    the start in the sense of the matching, and a start in the wrong place
    settles too, with peaks left in ``unmatched`` or a large ``chi2_reduced``.
    With no more matched peaks than free λ (``dof`` 0) nothing can show it.

    ``esd`` is one per free direction, ``covariance`` their matrix, the sum of
    ``covariance_peaks`` (the peak esds) and ``covariance_nuclear`` (the cell
    and zero; ``None`` without a :class:`KNuclearFit`), and ``correlation`` the
    matrix of its correlation coefficients.  ``esd_basis`` names what went in,
    and is ``None`` when the peaks have no esd; every peak then weighs the same
    in 2θ, and λ has no esd either.  The esd is **not** scaled by χ².

    ``chi2`` is Σ((obs − calc)/σ)² over the matched peaks, ``dof`` their number
    less the free λ, ``chi2_reduced`` the ratio (``None`` at zero dof), and
    ``rms_deg`` the unweighted rms offset.  An unmatched peak enters none of
    them, so read ``unmatched`` beside them.  ``shared`` lists the satellites
    more than one peak was assigned to, as groups of peak indices.

    ``partner`` is the nearest fraction up to the caller's
    ``partner_max_denominator`` that is not k = 0 (``None`` when no denominator
    was given, or when every fraction up to it is k = 0) and ``fractions`` the ones the caller named.  ``passes`` is each
    round of matching: the λ it was made at and how many peaks it matched.
    """

    parent: KParent
    peaks: KPeaks
    q: ModulationVector
    start: tuple[float, ...]
    harmonics: tuple[int, ...]
    radius: float
    nuclear: KNuclearFit | None
    outcome: Outcome
    reason: str
    passes: tuple[tuple[tuple[float, ...], int], ...]
    lambdas: tuple[float, ...] | None = None
    esd: tuple[float, ...] | None = None
    esd_basis: EsdBasis | None = None
    covariance: tuple[tuple[float, ...], ...] | None = None
    covariance_peaks: tuple[tuple[float, ...], ...] | None = None
    covariance_nuclear: tuple[tuple[float, ...], ...] | None = None
    correlation: tuple[tuple[float, ...], ...] | None = None
    matches: tuple[KLineMatch, ...] | None = None
    unmatched: tuple[int, ...] | None = None
    shared: tuple[tuple[int, ...], ...] | None = None
    chi2: float | None = None
    dof: int | None = None
    chi2_reduced: float | None = None
    rms_deg: float | None = None
    partner: KFraction | None = None
    fractions: tuple[KFraction, ...] | None = None

    def __repr__(self) -> str:
        if self.lambdas is None:
            return f"KLineFit(q={self.q.label()}, {self.outcome}: {self.reason})"
        esd = self.esd or (None,) * len(self.lambdas)
        shown = ", ".join(f"{x:.6g}" + ("" if e is None else f" ± {e:.2g}")
                          for x, e in zip(self.lambdas, esd))
        return f"KLineFit(q={self.q.label()}, λ = {shown}; {self.reason})"


def _peak_esds(peaks, kp: KPeaks, esd_deg) -> np.ndarray | None:
    """The peak esds in ° 2θ: the caller's, else a fitted list's own."""
    if esd_deg is None:
        rows = getattr(peaks, "peaks", None)
        if rows is None or getattr(peaks, "source", None) != "fitted":
            return None
        esd_deg = [p.two_theta_esd for p in rows]
        name = "the peak list's two_theta_esd"
    else:
        name = "esd_deg"
    if np.ndim(esd_deg) != 1 or len(esd_deg) != len(kp):
        raise ValueError(f"refine_kline: {name} must give one esd per peak ({len(kp)}), "
                         f"got shape {np.shape(esd_deg)}")
    e = np.array([math.nan if x is None else float(x) for x in esd_deg])
    bad = np.flatnonzero(~(np.isfinite(e) & (e > 0.0)))
    if len(bad):
        i = int(bad[0])
        raise ValueError(
            f"refine_kline: {name} is {esd_deg[i]!r} for peak {i} at {kp.two_theta[i]}° 2θ "
            f"({len(bad)} such peak(s)). A weight needs a positive esd: drop the peak, or give "
            "its esd in esd_deg")
    return e


def _named_fractions(q: ModulationVector, fractions) -> tuple[tuple[Fraction, ...], ...]:
    if isinstance(fractions, str) or _is_real(fractions):
        raise TypeError("refine_kline: fractions is a sequence; for one value write "
                        f"fractions=({fractions!r},)")
    try:
        items = tuple(fractions)
    except TypeError:
        raise TypeError(f"refine_kline: fractions is {fractions!r}; write a sequence of exact "
                        "values, such as (Fraction(1, 4),)") from None
    out = []
    for item in items:
        _refuse_set(item, q, "refine_kline", "fractions")
        try:
            parts = (item,) if isinstance(item, str) or _is_real(item) else tuple(item)
        except TypeError:
            parts = (item,)
        if any(not isinstance(p, (str, Fraction, int, np.integer)) or isinstance(p, bool)
               for p in parts):
            raise TypeError(f"refine_kline: fractions holds {item!r}; write an exact value, "
                            "such as Fraction(1, 4) or '1/4'")
        if len(parts) != q.dimension:
            raise ValueError(f"refine_kline: fractions holds {item!r}; q={q.label()} has "
                             f"{q.dimension} free direction(s), one value each")
        try:
            out.append(tuple(Fraction(p if isinstance(p, (str, Fraction)) else int(p))
                             for p in parts))
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"refine_kline: fractions holds {item!r}, which is not a rational "
                             "number; write it as Fraction(1, 4) or '1/4'") from exc
    return tuple(out)


def _nearest_fraction(parent: KParent, q: ModulationVector, lam, top: int
                      ) -> tuple[Fraction, ...] | None:
    """The nearest fractions with denominators up to ``top`` that are not k = 0.

    Each direction takes its own nearest.  Where that is a reciprocal-lattice
    vector, one direction moves to its next fraction, the one that moves least.
    """
    exact = [Fraction(float(x)) for x in lam]
    near = tuple(x.limit_denominator(top) for x in exact)
    if not _is_lattice_point(parent, q, near):
        return near
    others = []
    for j, x in enumerate(exact):
        for den in range(1, top + 1):
            low = math.floor(x * den)
            for num in (low - 1, low, low + 1, low + 2):
                value = Fraction(num, den)
                point = (*near[:j], value, *near[j + 1:])
                if value != near[j] and not _is_lattice_point(parent, q, point):
                    others.append((abs(value - x), point))
    return min(others)[1] if others else None


class _Line:
    """2θ of (h k l m) rows on one line, and its derivatives."""

    def __init__(self, parent: KParent, q: ModulationVector, zero: float) -> None:
        self.wavelength = parent.wavelength
        self.zero = zero
        self.gstar = np.asarray(reciprocal_metric_tensor(*parent.cell))
        self.dg = _metric_g_derivs(parent.cell)
        self.rational = np.array([float(c) for c in q.rational])
        self.free = np.asarray(q.free, dtype=np.float64)

    def _geometry(self, hklm: np.ndarray, lam: np.ndarray):
        idx = hklm[:, :3] + hklm[:, 3:4] * (self.rational + lam @ self.free)
        gq = idx @ self.gstar
        s = np.sqrt(np.einsum("ij,ij->i", gq, idx))
        sin_theta = np.clip(s * self.wavelength / 2.0, 0.0, 1.0 - 1e-12)
        # d(2θ)/d(s²) in degrees
        return gq, np.degrees(self.wavelength / (2.0 * s * np.sqrt(1.0 - sin_theta ** 2)))

    def squared(self, hklm, lam):
        """|Q|² in Å⁻² and its derivative by λ, finite at Q = 0 too."""
        idx = hklm[:, :3] + hklm[:, 3:4] * (self.rational + lam @ self.free)
        gq = idx @ self.gstar
        return (np.einsum("ij,ij->i", gq, idx),
                2.0 * hklm[:, 3][:, None] * (gq @ self.free.T))

    def two_theta(self, hklm, lam) -> np.ndarray:
        s = np.sqrt(self.squared(hklm, lam)[0])
        return np.degrees(2.0 * np.arcsin(np.clip(s * self.wavelength / 2.0, 0.0,
                                                  1.0 - 1e-12))) + self.zero

    def lines(self, hklm) -> np.ndarray:
        """A label per row, equal for rows with one position at every λ.

        |Q|² = a + b·λ + λ·c·λ, and c depends on |m| only, so rows agree at
        every λ when they agree in a, b and |m|.  Friedel mates do, and so do
        rows that the metric relates and the Laue class does not, such as
        (2 −1 6 −1) and (2 −1 −6 1) on R −3.
        """
        rows = np.asarray(hklm, dtype=np.float64)
        a, b = self.squared(rows, np.zeros(len(self.free)))
        label = np.unique(np.abs(rows[:, 3]), return_inverse=True)[1].reshape(-1)
        # the largest slope a row can have: its Q at λ = 0 along the free direction
        along = np.sqrt(np.einsum("ij,jk,ik->i", self.free, self.gstar, self.free))
        top = a.max(initial=0.0)
        steep = 2.0 * np.abs(rows[:, 3]).max(initial=0.0) * math.sqrt(top) * along
        for column, scale in zip((a, *b.T), (top, *steep)):
            order = np.lexsort((column, label))
            new = np.diff(label[order]) != 0
            new |= np.diff(column[order]) > 1e-9 * scale
            label[order] = np.concatenate([[0], np.cumsum(new)])
        return label

    def bend(self, hklm, lam) -> np.ndarray:
        """What the |m Δq|² term of |Q|² adds to 2θ, in ° per (Å⁻¹ of q)²."""
        return self._geometry(hklm, lam)[1] * hklm[:, 3] ** 2

    def d_lambda(self, hklm, lam) -> np.ndarray:
        gq, slope = self._geometry(hklm, lam)
        return 2.0 * (slope * hklm[:, 3])[:, None] * (gq @ self.free.T)

    def d_nuclear(self, hklm, lam) -> np.ndarray:
        """(N, 7): against a, b, c (Å), α, β, γ (°) and the zero (° 2θ)."""
        gq, slope = self._geometry(hklm, lam)
        cols = [-slope * np.einsum("ij,jk,ik->i", gq, np.asarray(d), gq) for d in self.dg]
        return np.stack([*cols, np.ones(len(hklm))], axis=1)


def _tuples(m: np.ndarray) -> tuple[tuple[float, ...], ...]:
    return tuple(tuple(float(x) for x in row) for row in m)


def _spread(model: _Line, held: np.ndarray, at: np.ndarray, weight: np.ndarray, unit: float,
            nuclear: KNuclearFit | None):
    """The two covariances of λ at ``at``, or ``None`` where the rows turn back.

    ``unit`` is the esd of a weighted position.  The singular values of the
    weighted Jacobian are taken with Δq in Å⁻¹, so that they depend on the
    satellites and not on the letters the line is written with, and the normal
    matrix, which would square their range, is never formed.

    2θ turns back where |Q|² does.  Along a unit vector v of q, |Q|² is
    quadratic in the distance t, so in the units of J its rate is J v + 2 t b,
    with b the bends.  That can vanish within the esd e of q along v only if
    2 e |b| ≥ |J v|, and then the slope at ``at`` says nothing about where the
    minimum lies.
    """
    with np.errstate(divide="ignore", invalid="ignore"):
        jac = model.d_lambda(held, at) * weight[:, None]
        bend = float(np.linalg.norm(model.bend(held, at) * weight))
    if not (np.isfinite(jac).all() and math.isfinite(bend)):
        return None                                                       # a row at Q = 0
    to_lambda = np.linalg.inv(np.linalg.cholesky(model.free @ model.gstar @ model.free.T)).T
    left, size, right = np.linalg.svd(jac @ to_lambda, full_matrices=False)
    if size[-1] <= size[0] * max(jac.shape) * np.finfo(np.float64).eps:
        return None
    axes = to_lambda @ right.T
    peaks = (axes * (unit / size) ** 2) @ axes.T
    esd2 = (unit / size) ** 2
    cell = None
    if nuclear is not None:
        lever = -(left / size).T @ (model.d_nuclear(held, at) * weight[:, None])
        moved = lever @ np.asarray(nuclear.covariance) @ lever.T
        cell = axes @ moved @ axes.T
        esd2 = esd2 + np.diag(moved)
    if np.any(2.0 * np.sqrt(esd2) * bend >= size):
        return None
    return peaks, cell


def _meeting(model: _Line, held: np.ndarray, rows: np.ndarray, at: np.ndarray,
             sigma: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    """Which ``held`` satellites meet another of ``rows`` at λ = ``at``, and which are close.

    Two meet when |Q|² agrees there and its slope along the line does not; rows
    that agree in both move together, so the choice shifts nothing.  Two are
    close when they do not meet and lie within the peak's own esd in 2θ.
    *(Chosen: WP-1418, 2026-12-25 — one esd; it decides what is listed and
    changes no number.)*
    """
    s2, slope = model.squared(rows, at)
    own, own_slope = model.squared(held, at)
    top = max(float(s2.max(initial=0.0)), float(own.max()))
    # the largest slope |Q|² can have: Q along the free direction
    along = float(np.sqrt(np.einsum("ij,jk,ik->i", model.free, model.gstar, model.free)).max())
    steep = 2.0 * float(np.abs(held[:, 3]).max()) * math.sqrt(top) * along
    apart = (np.abs(own_slope[:, None, :] - slope[None, :, :]) > 1e-7 * steep).any(axis=2)
    meets = (apart & (np.abs(own[:, None] - s2[None, :]) <= 1e-9 * top)).any(axis=1)
    if sigma is None:
        return meets, np.zeros(len(held), dtype=bool)
    gap = np.abs(model.two_theta(held, at)[:, None] - model.two_theta(rows, at)[None, :])
    return meets, (apart & (gap <= sigma[:, None])).any(axis=1) & ~meets


def refine_kline(peaks, parent: KParent, q, start, *, radius: float,
                 harmonics: Sequence[int] = (1,), esd_deg=None,
                 nuclear: KNuclearFit | None = None, fractions=(),
                 partner_max_denominator: int | None = None) -> KLineFit:
    """Refine the free parameters of ``q`` on the positions of ``peaks``.

    Each peak is assigned to the nearest satellite within ``radius`` (° 2θ); λ
    is refined by least squares on 2θ with the assigned (h k l m) held; the
    peaks are assigned again at the new λ, until the assignment repeats itself.
    The satellites are those of
    :func:`~rietx.crystallography.satellites.satellite_rows` for the declared
    ``harmonics``.

    ``q`` is a :class:`~rietx.crystallography.superspace.ModulationVector` or
    its text, ``"(1/2,1/2,γ)"``, and ``start`` one value per free direction (a
    plain number on a line with one).  **The start decides which answer is
    found.**  Satellites repeat along the line, and a start nearer to a
    neighbouring assignment settles on that one.  Take it from
    :func:`score_kline`, or from an independent measurement, and read
    ``unmatched`` and ``chi2_reduced`` on the result.  Peaks left on the nuclear
    lines settle too, near λ = 0; ``reason`` says when every matched peak would
    fit k = 0 within ``radius`` as well.

    ``esd_deg`` gives one esd per peak, in ° 2θ.  Without it a ``PeakList``
    that was fitted supplies its own (:class:`~rietx.schemas.indexing.ObservedPeak`
    says what they include).  With no esd at all every peak weighs the same in
    2θ and λ comes back without one; none is assumed.  ``nuclear`` is the nuclear fit
    (:class:`KNuclearFit`).  Without it the zero is taken as 0, the esd is
    labelled "positions only", and no distance to a fraction is given: a λ and
    its esd shift with the cell, and the peaks alone cannot say by how much.

    With σ_i the peak esds, W = diag(1/σ_i²), J = ∂2θ/∂λ and K = ∂2θ/∂(cell,
    zero) at the solution, the covariance of λ is

        (JᵀWJ)⁻¹ + D C Dᵀ,   D = −(JᵀWJ)⁻¹ JᵀW K,

    C being the nuclear covariance.  The wavelength and a sample displacement
    are held exact; an error in either is not in the esd.

    ``fractions`` are rational values to measure λ against, such as
    ``("1/4",)`` or ``("0",)`` for k = 0, and ``partner_max_denominator`` adds the nearest one with a
    denominator up to that number, nearest in each free direction by itself.  Each comes back as a :class:`KFraction`.

    What this does **not** do: it does not choose a start, compare two, or call
    a λ commensurate.  λ is refined as a real number throughout.

    **Where two satellites meet** (those of q and −q at λ = ½ on (0, 0, γ) of a
    primitive lattice) λ and its mirror value give the same positions, and the
    refined λ is biased away from the meeting point: each peak takes the
    satellite on its own side, so its error is fitted as a shift.  The bias
    grows against the esd with the number of peaks.  ``rows_within_radius``
    above one marks the peaks concerned and ``reason`` counts them; name the
    fraction and read its ``chi2``, not a distance in esd.  Satellites that pass
    within a peak esd of each other without meeting act the same way
    (:class:`KFraction`, ``close``).

    References: the satellites Q = H + m·q are eq. (1.1) of de Wolff, Janssen &
    Janner (1981), *Acta Cryst.* A**37**, 625.  An esd of a derived quantity
    takes the full covariance matrix of what it is derived from: Schwarzenbach
    et al. (1989), *Acta Cryst.* A**45**, 63.  The two-term covariance above is
    first-order propagation, derived here.
    """
    kp, obs = _read_peaks(peaks, parent, "refine_kline")
    r = _positive(radius, "radius")
    orders = _harmonics(harmonics)
    line = _line(q, "refine_kline", "start")
    lam = _start(line, start)
    _refuse_lattice_point(parent, line, [float(x) for x in lam], "refine_kline", "start")
    sigma = _peak_esds(peaks, kp, esd_deg)
    named = _named_fractions(line, fractions)
    if partner_max_denominator is not None:
        try:
            top = operator.index(partner_max_denominator)
        except TypeError:
            top = 0
        if top < 1 or isinstance(partner_max_denominator, bool):
            raise ValueError("refine_kline: partner_max_denominator must be a positive integer "
                             f"or None, got {partner_max_denominator!r}")
    if nuclear is not None:
        _check_nuclear(nuclear, parent)
    zero = 0.0 if nuclear is None else nuclear.zero_deg
    model = _Line(parent, line, zero)
    window = (max(parent.two_theta_min - zero - r, 0.0),
              min(parent.two_theta_max - zero + r, 180.0))
    n_free = line.dimension
    began = tuple(float(x) for x in lam)

    def satellites(at: np.ndarray, span) -> np.ndarray:
        at = tuple(float(x) for x in at)
        if _is_lattice_point(parent, line, at):
            # q = 0 has no satellites of its own: take the rows of a q beside
            # it, whose positions the caller computes at ``at``
            at = tuple(x + 1e-7 for x in at)
        return satellite_rows(parent.group, parent.cell, parent.wavelength, span, line, at,
                              orders).hklm

    def assign(at: np.ndarray):
        rows = satellites(at, window)
        if len(rows):
            # one row for each line, the same one at every λ: between rows
            # that share a position rounding would choose
            rows = rows[np.lexsort(rows.T[::-1])[::-1]]
            rows = rows[np.unique(model.lines(rows), return_index=True)[1]]
        if not len(rows) or not len(obs):
            return rows, np.full(len(obs), -1), np.zeros(len(obs), dtype=np.int64)
        gap = np.abs(obs[:, None] - model.two_theta(rows, at)[None, :])
        near = np.argmin(gap, axis=1)
        inside = gap <= r
        return rows, np.where(inside.any(axis=1), near, -1), inside.sum(axis=1)

    passes: list[tuple[tuple[float, ...], int]] = []
    seen: dict[tuple, int] = {}

    def ended(outcome: Outcome, reason: str, **found) -> KLineFit:
        return KLineFit(parent=parent, peaks=kp, q=line, start=began, harmonics=orders,
                        radius=r, nuclear=nuclear, outcome=outcome, reason=reason,
                        passes=tuple(passes), **found)

    last = None
    while True:
        rows, idx, count = assign(lam)
        hit = np.flatnonzero(idx >= 0)
        key = tuple(None if i < 0 else tuple(int(x) for x in rows[i]) for i in idx)
        passes.append((tuple(float(x) for x in lam), len(hit)))
        if key == last:
            break
        # Σ min(gap, radius)²/σ² never rises, in the matching or in the least
        # squares, so only an exact tie can bring an assignment back
        if key in seen:
            loop = len(passes) - 1 - seen[key]
            return ended("cycle", f"the assignment of peaks to satellites repeats every {loop} "
                                  "passes and never settles, so there is no refined λ; a "
                                  "smaller radius or another start may settle")
        seen[key] = len(passes) - 1
        held = rows[idx[hit]].astype(np.float64)
        if len(hit) < n_free:
            return ended("undetermined", f"{len(hit)} of {len(obs)} peaks lie within {r:g}° of "
                                         f"a satellite, and {n_free} free parameter(s) need at "
                                         "least as many")
        weight = np.ones(len(hit)) if sigma is None else 1.0 / sigma[hit]
        if np.linalg.matrix_rank(model.d_lambda(held, lam) * weight[:, None]) < n_free:
            return ended("undetermined", f"the {len(hit)} matched peaks do not fix every free "
                                         "parameter: their positions leave a combination of "
                                         "them open")
        fit = least_squares(
            lambda x: (model.two_theta(held, x) - obs[hit]) * weight, lam,
            jac=lambda x: model.d_lambda(held, x) * weight[:, None], method="lm",
            xtol=1e-14, ftol=1e-14, gtol=1e-14)
        if not fit.success:
            raise RuntimeError("refine_kline: the least squares did not converge on "
                               f"{len(hit)} matched peaks ({fit.message})")
        lam, last = fit.x, key

    calc = model.two_theta(held, lam)
    off = obs[hit] - calc
    # one esd moves a weighted position by one; without peak esds the unit is
    # the misfit itself
    unit = 1.0 if sigma is not None else float(np.sqrt(np.mean(off ** 2)))
    spread = _spread(model, held, lam, weight, unit, nuclear)
    if spread is None:
        stands = ("" if sigma is not None else
                  f" (the peaks have no esd, and their rms misfit {unit:.2g}° stands for it)")
        return ended("undetermined", f"the {len(hit)} matched satellites turn back along the "
                                     f"line within one esd of the fitted value{stands}, so "
                                     "their positions do not fix it")
    matches = tuple(
        KLineMatch(peak=int(i), hklm=key[i], two_theta_calc=float(c), offset_deg=float(o),
                   rows_within_radius=int(count[i]))
        for i, c, o in zip(hit, calc, off))
    groups: dict[tuple, list[int]] = {}
    for m in matches:
        groups.setdefault(m.hklm, []).append(m.peak)
    unmatched = tuple(int(i) for i in np.flatnonzero(idx < 0))
    dof = len(hit) - n_free
    chi2 = None if sigma is None else float(np.sum((off / sigma[hit]) ** 2))
    cov_peaks = cov_nuclear = cov = None
    basis: EsdBasis | None = None
    if sigma is not None:
        cov, cov_nuclear = spread
        cov_peaks = cov
        basis = "positions only"
        if cov_nuclear is not None:
            cov = cov_peaks + cov_nuclear
            basis = "positions, cell and zero"
    sd = None if cov is None else np.sqrt(np.diag(cov))

    def against(values: tuple[Fraction, ...], by_caller: bool) -> KFraction:
        at = np.array([float(v) for v in values])
        # a peak's own satellite bounds how far its nearest one can be, and one
        # close to that satellite is an esd further; a float λ keeps two
        # satellites that meet there as two rows
        own = model.two_theta(held, at)
        far = np.abs(own - obs[hit]) + 1e-6 + (0.0 if sigma is None else sigma[hit])
        there = satellites(at, (max(float(np.min(obs[hit] - far)) - zero, 0.0),
                                min(float(np.max(obs[hit] + far)) - zero, 180.0))
                           ).astype(np.float64)
        meet, near = _meeting(model, held, there, at, None if sigma is None else sigma[hit])
        # a satellite that reaches Q = 0 turns back there by itself
        s2 = model.squared(held, at)[0]
        origin = s2 <= 1e-9 * float(s2.max())
        rest = ~origin
        if rest.sum() < n_free or _spread(model, held[rest], at, weight[rest], unit,
                                          nuclear) is None:
            meet = np.ones(len(hit), dtype=bool)
        meet = meet | origin
        near = near & ~meet
        meets = tuple(int(i) for i in hit[meet])
        close = None if sigma is None else tuple(int(i) for i in hit[near])
        if cov_nuclear is None:
            return KFraction(values, by_caller, None, None, None, meets, close)
        s2, _slope = model.squared(there, at)
        there = there[(s2 > 0.0) & (np.sqrt(s2) * parent.wavelength < 2.0)]
        if not len(there):
            return KFraction(values, by_caller, None, None, None, meets, close)
        calc_there = model.two_theta(there, at)
        rows_there = there[np.argmin(np.abs(obs[hit][:, None] - calc_there[None, :]), axis=1)]
        k = model.d_nuclear(rows_there, at)
        res = obs[hit] - model.two_theta(rows_there, at)
        total = np.diag(sigma[hit] ** 2) + k @ np.asarray(nuclear.covariance) @ k.T
        chi2_there = float(res @ np.linalg.solve(total, res))
        if meets:
            return KFraction(values, by_caller, chi2_there, None, None, meets, close)
        delta = lam - at
        return KFraction(values, by_caller, chi2_there,
                         tuple(float(x) for x in np.abs(delta) / sd),
                         float(math.sqrt(delta @ np.linalg.solve(cov, delta))), meets, close)

    beside = tuple(against(v, True) for v in named)
    near = (None if partner_max_denominator is None
            else _nearest_fraction(parent, line, lam, top))
    partner = None if near is None else against(near, False)
    said = ("no peak esds, so every peak weighs the same and λ has no esd" if basis is None
            else f"esd from {basis}")
    if basis is None and getattr(peaks, "source", None) == "positions":
        said += (" (the list's own are marked as assumed and are not read; give measured ones "
                 "in esd_deg)")
    if nuclear is None:
        said += "; zero shift taken as 0"
    if dof == 0:
        said += "; as many λ as peaks, so nothing tests the assignment"
    double = int(np.sum(count[hit] > 1))
    if double:
        said += (f"; {double} matched peak(s) had another satellite within the radius, and "
                 "there the esd does not allow for the choice")
    null = _zero_vector(parent, line, lam)
    if null is not None:
        at = np.array([float(x) for x in null])
        rows = satellites(at, window)
        if len(rows) and (np.abs(obs[hit][:, None] - model.two_theta(rows, at)[None, :]
                                 ).min(axis=1) <= r).all():
            shown = ", ".join(str(x) for x in null)
            said += ("; every matched peak lies within the radius of a reciprocal-lattice point "
                     f"of the parent too, which is k = 0, at λ = {shown}: name that value in "
                     "fractions and compare its chi2")
    return ended(
        "settled", f"{len(hit)} of {len(obs)} peaks matched; {said}",
        lambdas=tuple(float(x) for x in lam),
        esd=None if sd is None else tuple(float(x) for x in sd), esd_basis=basis,
        covariance=None if cov is None else _tuples(cov),
        covariance_peaks=None if cov_peaks is None else _tuples(cov_peaks),
        covariance_nuclear=None if cov_nuclear is None else _tuples(cov_nuclear),
        correlation=None if cov is None else _tuples(cov / np.outer(sd, sd)),
        matches=matches, unmatched=unmatched,
        shared=tuple(tuple(v) for v in groups.values() if len(v) > 1),
        chi2=chi2, dof=dof,
        chi2_reduced=None if chi2 is None or dof == 0 else chi2 / dof,
        rms_deg=float(np.sqrt(np.mean(off ** 2))),
        partner=partner, fractions=beside)
