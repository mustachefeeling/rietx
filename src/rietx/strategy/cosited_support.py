"""The support verdict and the profile interval of a mixed-occupancy position (issue #1692).

Where magnetic atoms share one position the powder measures only their moment
per position, |M| = |Σ occ_j·c_j| (``report.magnetic.cosited_moments``), and
the review of #1725 (2026-12-09, ruled 2026-12-10) found its
linearised esd the wrong instrument for the support verdict: at a true moment
of zero the ratio |M|/esd passed 3 on 2.5-7 % of synthetic fits, and on 197 of
200 fits that stopped in a flat valley.  So the verdict is read on a
likelihood ratio instead, measured by refits rather than by curvature.

**The zero-moment refit** (:func:`attach_position_support`).  After the fit, on
a fresh copy of the fitted model (``Refinement._trial``, never a residual
closure kept from the solve: a closure reused across solves stopped matching the
answer it was captured from on 21 of 4 800 fits), every moment on the position
is held at zero and everything else the fit freed is refitted until its χ² stops
falling as a profile point is
(:data:`~rietx.schemas.interval.PARAMETER_INTERVAL_SETTLE_RUNS`).  Δχ²(0) is the
data χ² reached less the fit's own, in units of the fit's χ²_red·f² (the scale
every esd and profile cut is read in), and the verdict is
:func:`~rietx.report.magnetic.position_supported`, at a cut that follows how many
moments were held (:func:`~rietx.report.magnetic.position_cut`).  The null was
Σ occ·m = 0 until 2026-12-23 (ruled on #1692): two unlike ions meet that with
large opposed moments, which still scatter, so it missed a real moment seen only
at low angle in all of 171 simulated fits, where every moment at zero found all
171.

Zero is written as rounding on the fitted value, which leaves the direction
where the fit left it (:class:`_Held`).  A modulus that something outside the
position follows is not tested, since holding it would change more than the
position.  One modulus for both atoms, the usual model of a mixed site, is one
moment held.  Only a group of two atoms with held occupancies is tested; any
other says so on its rows.

**The sum held at zero** (:func:`_zero_sum_refit`) is a second refit, where the
two moduli are free: the second atom is tied to the first so that Σ occ·c = 0
exactly (c₂ = −(occ₁/occ₂)·c₁), from two starts, the first atom's fitted moment
and half of it.  It decides no verdict.  Under its cut on a supported position
the note says the atoms carry moments whose sum is not established, and it is
the |M| = 0 point of the profile interval below.

A refit that lands a full profile cut below the fit says the fit stopped above
its minimum (D2 condition 2): the verdict is withheld with a pointer, and
nothing here re-minimises.

**The position's profile interval** (:func:`attach_position_intervals`, card
2).  Where D2 flags the position (an angle of the group left out at a
symmetry-fixed direction, or the position not supported, D2 condition 1), a
profile interval on |M| goes on each co-sited modulus row's
``RefinedParameter.interval`` in place of D2's profiles on the moduli, which
are not separately determined.  |M| is pinned through named variables: the
position moment's length and direction and the first atom's moment are
variables, and the second atom's moment DOFs are formulas of them
(``Refinement.tie(expression=...)``).  Each probe is two fresh refits from the
fit (the landing direction and the frame axis nearest it), the lower kept, so
the profile is a function of |M| alone and not of the path the walk took.
The ends are bracketed by doubling steps from the fit and solved with Brent's
method, as :func:`~rietx.strategy.parameter_interval.profile_interval`'s are;
the lower end is 0, a bound, where the refit with the sum at zero sits under the
cut.
D2 condition 2 withholds the interval, never the verdict.

The refits are the package's own: every one runs on a copy (``record=False``),
so the caller's history gains no node.  Source: the likelihood-ratio test of a
constraint (Hamilton, 1965, Acta Cryst. 18, 502) and the profile interval
(Venzon & Moolgavkar, 1988, Appl. Statist. 37, 87); on the boundary |M| = 0
its null is a χ̄² mixture (Self & Liang, 1987, J. Am. Statist. Assoc. 82, 605),
which is why the cut is not called an exact 3σ point
(:data:`~rietx.report.schemas.COSITED_SUPPORT_DELTA_CHI2`).
"""

from __future__ import annotations

import copy
import dataclasses

import numpy as np

from ..optimize.cancel import RefinementCancelled
from ..optimize.lm import ProfileStop
from ..params.vector import is_variable_path
from ..schemas.interval import (
    PARAMETER_INTERVAL_BRACKET_GROWTH,
    PARAMETER_INTERVAL_CHI2_TOL,
    PARAMETER_INTERVAL_LEVEL,
    PARAMETER_INTERVAL_MAX_REFITS,
    PARAMETER_INTERVAL_SETTLE_RUNS,
    PARAMETER_INTERVAL_STOP_TOL,
    PARAMETER_INTERVAL_XTOL,
    ParameterInterval,
    ParameterIntervalPoint,
)
from .fraction_profile import data_chi2
from .pinned_start import rows_of

#: The names the position profile's variables take in its private trials.
#: Never seen by a caller: they live on copies of the model only.
_V, _T, _P = "rxPosM", "rxPosTheta", "rxPosPhi"
_U = "rxPosU"


@dataclasses.dataclass(frozen=True)
class _Group:
    phase: int
    atoms: tuple[int, ...]
    #: each atom's path base (``phases.i.atoms.j``), parallel to ``atoms``
    sites: tuple[str, ...]
    n: int
    dof0: tuple[str, ...]
    #: why this position cannot be tested, where its rows alone say so
    refusal: str | None = None


def _groups(model) -> list[_Group]:
    out = []
    for ip, cp in enumerate(model.phases if model is not None else ()):
        msites = getattr(cp, "magnetic", None)
        for group in getattr(msites, "cosited", ()) if msites is not None else ():
            n = msites.n_dofs(group[0])
            if n:
                sites = tuple(cp.atom_bases[j] for j in group)
                out.append(_Group(ip, tuple(group), sites, n,
                                  tuple(f"{site}.moment.dof0" for site in sites)))
    return out


def _all_groups(refinement) -> list[_Group]:
    """Every co-sited position of a fit, single or joint."""
    return (_joint_groups(refinement) if hasattr(refinement, "mtable")
            else _groups(getattr(refinement, "_model", None)))


def _site(g: _Group, k: int) -> str:
    return g.sites[k]


@dataclasses.dataclass(frozen=True)
class _Yardstick:
    """What a position's refits are read against: the χ² with the moments free,
    and the unit of a rise.  A joint fit's is :func:`_joint_yardstick`."""

    chi2_fit: float
    scale: float
    patterns: int = 1

    @property
    def settled(self) -> float:
        """The fall of χ² under which a refit has settled."""
        return PARAMETER_INTERVAL_CHI2_TOL * _cut_quantile() * self.scale


@dataclasses.dataclass(frozen=True)
class _Held:
    """How a refit holds every modulus of a position at zero.

    ``rows`` are the fit's rows the moduli follow, each with its fitted value.
    A refit puts each at rounding on that value (machine epsilon times it) and
    not at 0, because the models keep a moment as crystal-axis components: at
    exactly 0 its angles are lost and read back as 0, and a site elsewhere whose
    direction is tied to them turns with them.  χ² then rises for the turn, and
    a position with no moment reads as supported (the two withdrawn builds of
    #1725).  ``angles`` are the rows that turn this position alone, held too
    since a moment of zero has no direction to refine; one that turns another
    site as well stays free, so that site refines as it did in the fit.
    ``directions`` are the position's own angles as the fit held them.  A fit
    can end at a modulus below zero, which the answer states as the same moment
    the other way round, at a positive modulus (``canonical_dofs``).  A site
    whose direction follows these angles keeps the fit's, so a refit starts there.
    ``moments`` is how many moduli move independently, and ``sites`` every site
    whose moment is then at zero: the position's own, and an equivalent position
    refined with the same two moments, as in a doubled cell.
    """

    rows: dict[str, float]
    angles: tuple[str, ...]
    directions: dict[str, float]
    moments: int
    sites: tuple[str, ...]

    def zero(self) -> dict[str, float]:
        """The values that hold every modulus of the position at zero."""
        eps = float(np.finfo(float).eps)
        return {**self.directions, **{p: eps * (abs(v) or 1.0)
                                      for p, v in self.rows.items()}}


def _sources(refinement, path: str) -> tuple[dict[str, float], float] | None:
    """The untied rows ``path`` is a linear sum of, with their coefficients, and
    the constant; ``None`` where a formula writes it or a row it follows."""
    out: dict[str, float] = {}
    const = 0.0
    for t, e in rows_of(refinement._scan_tables(), path):
        table = t.table
        derived = table.derived_paths()
        if e.path in derived:
            return None
        terms, const = ((((table._paths[e.path], 1.0),), 0.0) if e.tie is None
                        else table._flatten(e.tie, (e.path,)))
        summed: dict[str, float] = {}
        for i, c in terms:
            q = table.entries[i].path
            if q in derived:
                return None
            summed[t.name(q)] = summed.get(t.name(q), 0.0) + c
        out.update({q: c for q, c in summed.items() if c != 0.0})
    return out, const


def _followers(refinement, row: str) -> set[str]:
    """Every model row that moves with ``row``, named variables left out."""
    return {t.name(q) for t, e in rows_of(refinement._scan_tables(), row)
            for q in t.table.entry_reach()[e.path] if not is_variable_path(q)}


def _fitted_directions(refinement, sites, fitted, values) -> dict[str, float]:
    """The sites' own angles in the chart the fit solved in (:class:`_Held`)."""
    out: dict[str, float] = {}
    for site in sites:
        turned = float(fitted.get(f"{site}.moment.dof0", 0.0)) \
            * float(values[f"{site}.moment.dof0"]) < 0.0
        for k in (1, 2):
            p = f"{site}.moment.dof{k}"
            if p not in values:
                break
            if _sources(refinement, p) != ({p: 1.0}, 0.0):
                continue
            v = float(values[p])
            if p in fitted:
                v = float(fitted[p])
            elif turned:      # the same direction reversed: θ → π − θ, φ → φ + π
                v = np.pi - v if f"{site}.moment.dof{k + 1}" in values else v + np.pi
            out[p] = v
    return out


def _moved_elsewhere(trial, sites, values) -> str | None:
    """A row outside ``sites``' moments that a trial's pin moved off the fitted value,
    or ``None``.  A moment is compared as a vector, since two sets of numbers
    can state one moment."""
    from ..crystallography.magnetic.moments import _coefficients

    own = {f"{site}.moment" for site in sites}
    now: dict[str, dict[str, float]] = {}
    for r in trial.parameters():
        if r.path not in values or is_variable_path(r.path):
            continue
        if ".moment." in r.path:
            base, dot, k = r.path.rpartition(".dof")
            if not dot or base in own:      # a component, which the angles give
                continue
            now.setdefault(base, {})[k] = float(r.value)
        elif not np.isclose(float(r.value), float(values[r.path])):
            return r.path
    for base, dofs in now.items():
        here, fit = (np.array([v[k] for k in sorted(dofs)]) for v in (
            dofs, {k: float(values[f"{base}.dof{k}"]) for k in dofs}))
        if not np.allclose(_coefficients(here), _coefficients(fit)):
            return f"{base}.dof0"
    return None


def _every_modulus(refinement, g: _Group, free: set[str], fitted, values
                   ) -> _Held | str:
    """What holds every modulus of the group at zero, or why nothing can.

    ``fitted`` is the result's rows, in the numbers the solve ended on, and
    ``values`` the answer's.
    """
    rows: dict[str, float] = {}
    coefficients: list[dict[str, float]] = []
    for p in g.dof0:
        found = _sources(refinement, p)
        if found is None:
            return f"{p} follows a formula, and the refit holds plain ties only"
        terms, const = found
        if const != 0.0:
            return (f"{p} follows its tie to {const:g} μ_B where the row it is "
                    f"tied to is zero")
        if not terms or any(q not in free for q in terms):
            return f"{p} was not refined"
        coefficients.append(terms)
        rows.update({q: float(fitted[q]) for q in terms})
    names = list(rows)
    moments = int(np.linalg.matrix_rank(
        np.array([[c.get(q, 0.0) for q in names] for c in coefficients])))
    sites = list(g.sites)
    for p in sorted(set().union(*(_followers(refinement, q) for q in rows))
                    - set(g.dof0)):
        # with one moment refined for the position, whatever else follows it
        # leaves it untested (ruled on #1692).  Two free moments may be those of
        # an equivalent position too, which then goes to zero with this one
        # (:func:`_not_an_equivalent`)
        found = _sources(refinement, p) if p.endswith(".moment.dof0") else None
        if moments == 1 or found is None or found[1] != 0.0 or set(found[0]) - set(rows):
            return (f"{p} follows the same refined value as the position's "
                    f"moment, and holding that at zero would change both")
        sites.append(p.removesuffix(".moment.dof0"))
    if len(sites) > len(g.sites):
        lone = _not_an_equivalent(refinement, g, sites[len(g.sites):], values)
        if lone is not None:
            return (f"{lone}.moment.dof0 follows the same refined value as the "
                    f"position's moment and is not on an equivalent position, so "
                    f"holding that at zero would test both")
    own = {f"{site}.moment.dof{k}" for site in sites for k in range(3)}
    angles: list[str] = []
    for p in sorted(q for q in own if q in values and not q.endswith(".dof0")):
        found = _sources(refinement, p)
        angles += [q for q in (found[0] if found else ())
                   if q in free and _followers(refinement, q) <= own]
    return _Held(rows, tuple(dict.fromkeys(angles)),
                 _fitted_directions(refinement, sites, fitted, values),
                 moments, tuple(sites))


def _not_an_equivalent(refinement, g: _Group, sites, values) -> str | None:
    """The first of ``sites`` that is not an atom of a position like ``g``'s, or
    ``None``.

    Like it means two atoms on one position with the same occupancies, whose
    moduli follow the same refined values with the same coefficients up to a
    sign: the copies of one site in a doubled cell.  Any other site a tie brings
    along scatters in its own right, and its loss would read as this position's
    moment (a lone 4 μ_B site tied to an empty position gave Δχ² +36 000).
    """
    def like(position) -> list:
        return sorted((round(float(values[f"{site}.occ"]), 9),
                       sorted((q, round(abs(c), 9)) for q, c in
                              _sources(refinement, f"{site}.moment.dof0")[0].items()))
                      for site in position)

    grouped = {site: other.sites for other in _all_groups(refinement)
               for site in other.sites}
    for site in sites:
        position = grouped.get(site)
        if (position is None or not set(position) <= {*sites}
                or like(position) != like(g.sites)):
            return site
    return None


def _directions(g: _Group, values) -> np.ndarray:
    """Each atom's moment direction in the frame the position's atoms share."""
    from ..crystallography.magnetic.moments import _coefficients

    return np.array([_coefficients(np.array(
        [1.0, *(float(values[f"{site}.moment.dof{k}"]) for k in range(1, g.n))]))
        for site in g.sites])


def _one_direction(refinement, g: _Group, moving: set[str], values) -> bool:
    """Whether the group's moments lie along one direction the fit could not
    split, so that |Σ occ·m| is the one shared modulus times a constant.  Along
    it either way: the answer states a modulus tied by a negative factor as a
    positive one the other way round."""
    for k in range(1, g.n):
        a, b = (f"{site}.moment.dof{k}" for site in g.sites)
        if {a, b} & moving and (_sources(refinement, a) is None or (
                _sources(refinement, a) != _sources(refinement, b))):
            return False
    along = _directions(g, values)
    return bool(np.isclose(abs(along[0] @ along[1]), 1.0))


def _scale(result) -> float:
    stats = result.statistics
    inflation = stats.esd_inflation if stats.esd_inflation is not None else 1.0
    return stats.chi2 * inflation ** 2


def _cut_quantile() -> float:
    from .parameter_interval import interval_quantile

    return interval_quantile(PARAMETER_INTERVAL_LEVEL, False)


def _not_pinnable(g: _Group, moving: set[str], values,
                  held: _Held | str) -> str | None:
    """Why the zero-moment refit cannot test this group, or ``None``.

    ``moving`` is every row of the result: a row appears iff the fit could move
    it (``RefinedParameter``), so an occupancy that is tied to a free variable is
    in it, and the test reads held occupancies only.  ``held`` is
    :func:`_every_modulus`'s answer, a text where it found no way to hold them.
    """
    if g.refusal is not None:
        return g.refusal
    if len(g.atoms) != 2:
        return (f"{len(g.atoms)} atoms share the position; the zero-moment refit "
                f"tests two")
    for site in g.sites:
        if f"{site}.occ" not in values:
            return (f"{site}.occ is a row of each pattern where the moment is shared "
                    f"by the patterns")
        if f"{site}.occ" in moving:
            return (f"{site}.occ moves in the fit (refined or tied), and the "
                    f"refit tests a position at held occupancies only")
        if not float(values[f"{site}.occ"]) > 0.0:
            return f"{site}.occ is not positive"
    return held if isinstance(held, str) else None


def _settle(trial, data, label: str, cancel, settled: float):
    """Refit ``trial`` until its data χ² stops falling; (χ², result, runs, error)."""
    best, last, runs, error = None, None, 0, None
    trial._profile_stop = ProfileStop(
        tol=settled * PARAMETER_INTERVAL_STOP_TOL / PARAMETER_INTERVAL_CHI2_TOL)
    while runs < PARAMETER_INTERVAL_SETTLE_RUNS:
        runs += 1
        try:
            r = trial._run_refit(data, label, to_minimum=True, cancel=cancel)
        except RefinementCancelled:
            raise
        except Exception as exc:  # an unmeasurable point: say so, keep the best
            error = str(exc)
            break
        chi2 = data_chi2(r.statistics)
        if best is None or chi2 < best[0]:
            best = (chi2, r)
        if last is not None and last - chi2 <= settled:
            break
        last = chi2
    if best is None:
        return None, None, runs, error
    return best[0], best[1], runs, error


def _zero_refit(refinement, data, g: _Group, held: _Held, values, frozen,
                yard: _Yardstick, cancel):
    """Every moment on the position held at zero, the rest refitted, from one
    start since no moment is left to start: (χ², runs, why not)."""
    try:
        trial = refinement._trial(record=False)
        trial.set_values(held.zero())
        # pinned row by row (``Refinement._pin``), never by the setting, which a
        # moment's modulus shares with its angles
        trial._pin([*held.rows, *held.angles, *frozen])
        moved = _moved_elsewhere(trial, held.sites, values)
        if moved is not None:
            raise ValueError(f"{moved} would move with it")
    except (ValueError, KeyError) as exc:
        return None, 0, f"the position could not be pinned at zero ({exc})"
    chi2, _r, runs, error = _settle(trial, data, f"cosited_zero:{_site(g, 0)}",
                                    cancel, yard.settled)
    return chi2, runs, (None if chi2 is not None else
                        f"the zero-moment refit failed ({error})")


def _zero_sum_refit(refinement, data, g: _Group, held: _Held, values, frozen,
                    yard: _Yardstick, cancel):
    """Σ occ·m held at zero with both moments free, the rest refitted from two
    starts: (χ² or ``None``, the first atom's moment there, runs)."""
    a0, a1 = _site(g, 0), _site(g, 1)
    o0, o1 = float(values[f"{a0}.occ"]), float(values[f"{a1}.occ"])
    mu = float(values[f"{a0}.moment.dof0"])
    best, start, refits = None, {}, 0
    for fraction in (1.0, 0.5):
        try:
            trial = refinement._trial(record=False)
            if frozen:
                trial._pin(list(frozen))
            trial.set_values({f"{a0}.moment.dof0": fraction * mu})
            trial.tie(f"{a1}.moment.dof0", f"{a0}.moment.dof0", scale=-o0 / o1)
            for k in range(1, g.n):
                trial.tie(f"{a1}.moment.dof{k}", f"{a0}.moment.dof{k}")
            if _moved_elsewhere(trial, held.sites, values) is not None:
                continue
        except (ValueError, KeyError):
            continue
        chi2, r, runs, _error = _settle(trial, data, f"cosited_zero_sum:{a0}",
                                        cancel, yard.settled)
        refits += runs
        if chi2 is not None and (best is None or chi2 < best):
            best = chi2
            # a joint refit gives its statistics, and its tables hold the values
            rows = {p.path: p.value
                    for p in getattr(r, "parameters", None) or trial.parameters()}
            start = {f"{a0}.moment.dof{k}": float(rows[f"{a0}.moment.dof{k}"])
                     for k in range(g.n) if f"{a0}.moment.dof{k}" in rows}
    return best, start, refits


def _position_null(refinement, data, g: _Group, held: _Held, fitted, free, values,
                   frozen, yard: _Yardstick, cut, cancel):
    """One position's record: every moment at zero, and the sum at zero."""
    from ..report.magnetic import PositionNull

    chi2, runs, why = _zero_refit(refinement, data, g, held, values, frozen,
                                  yard, cancel)
    null = PositionNull(paths=g.dof0, chi2_fit=yard.chi2_fit, scale=yard.scale,
                        cut=cut, chi2_zero=chi2, n_refits=runs, reason=why,
                        moments=held.moments, patterns=yard.patterns)
    if chi2 is None:
        return null
    angles = {f"{site}.moment.dof{k}" for site in g.sites for k in range(1, g.n)}
    along = _directions(g, values)
    if (set(g.dof0) <= free and not angles & set(fitted)
            and not np.isclose(abs(along[0] @ along[1]), 1.0)):
        # two moments held along different directions sum to zero only at zero
        return dataclasses.replace(null, chi2_sum=chi2)
    if set(g.dof0) <= free:
        summed, start, more = _zero_sum_refit(refinement, data, g, held, values,
                                              frozen, yard, cancel)
        if summed is None:
            return dataclasses.replace(null, n_refits=runs + more)
        # every moment at zero is one way to have the sum at zero
        return dataclasses.replace(
            null, n_refits=runs + more, chi2_sum=min(summed, chi2),
            start=start if summed < chi2 else {})
    if (held.moments == 1 and _one_direction(refinement, g, set(fitted), values)
            and not _cancels(g, values)):
        return dataclasses.replace(null, chi2_sum=chi2)
    return null


def _cancels(g: _Group, values) -> bool:
    """Whether the occupancies make the sum zero whatever the one modulus is."""
    size = [float(values[f"{site}.occ"]) * float(values[f"{site}.moment.dof0"])
            for site in g.sites]
    total = np.asarray(size) @ _directions(g, values)
    return bool(np.linalg.norm(total) <= 1e-9 * max(map(abs, size)))


def live_position_nulls(refinement, result) -> dict | None:
    """``refinement``'s zero-moment refits when they are ``result``'s, else ``None``."""
    kept = getattr(refinement, "_position_nulls", None)
    if kept is None or kept[0] is not result:
        return None
    return kept[1]


def attach_position_support(refinement, data, *, cancel=None) -> None:
    """Refit every co-sited position with its moments held at zero.

    Stores the :class:`~rietx.report.magnetic.PositionNull` of each group on
    the refinement, keyed to the result (``Refinement._position_nulls``, read
    by :func:`live_position_nulls`; like the answer covariance it is never
    serialized), and rebuilds ``MOMENT_UNSUPPORTED`` from them.  A group the
    refit cannot pin still gets a record, with ``reason``.  Silent on a model
    with no co-sited group, and nothing is refitted there.  ``cancel`` reaches
    every refit; a cancelled run keeps the records it finished.

    Measured (Linux, one core, the Fe/Cr P 1 fixture at ×1 counts): 0.2 s a
    refit beside a 0.5 s fit, three refits a position with two free moduli.
    """
    result = refinement.result_
    model = getattr(refinement, "_model", None)
    groups = _groups(model)
    if result is None or not groups or refinement._answer is None:
        return
    yard = _Yardstick(data_chi2(result.statistics), _scale(result))
    nulls = _position_nulls(refinement, data, result, groups,
                            refinement._answer["values"],
                            {p.path for p in result.parameters}, yard, cancel)
    refinement._position_nulls = (result, nulls)
    _rebuild_unsupported(refinement, result, nulls)


def _position_nulls(refinement, data, result, groups, values, moving, yard,
                    cancel) -> dict:
    """Each group's :class:`~rietx.report.magnetic.PositionNull`, by its ``dof0``
    paths; a cancelled run gives the ones it finished."""
    from ..report.magnetic import PositionNull

    free = {p.path for p in result.parameters if p.vary}
    fitted = {p.path: p.value for p in result.parameters}
    frozen = tuple(result.stages[-1].held) if result.stages else ()
    cut = _cut_quantile()
    nulls: dict = {}
    for g in groups:
        held = _every_modulus(refinement, g, free, fitted, values)
        why = _not_pinnable(g, moving, values, held)
        if why is not None:
            nulls[g.dof0] = PositionNull(paths=g.dof0, chi2_fit=yard.chi2_fit,
                                         scale=yard.scale, cut=cut, reason=why,
                                         patterns=yard.patterns)
            continue
        try:
            nulls[g.dof0] = _position_null(
                refinement, data, g, held, fitted, free, values, frozen,
                yard, cut, cancel)
        except RefinementCancelled:
            break
    return nulls


def _joint_groups(joint) -> list[_Group]:
    """Every pattern's co-sited positions under the joint fit's names, one for a
    position whose moments the patterns share."""
    mt = joint.mtable
    out: dict[tuple[str, ...], _Group] = {}
    for h, model in enumerate(joint._models):
        for g in _groups(model):
            rows = [f"{site}.moment.dof{k}" for site in g.sites for k in range(g.n)]
            shared = {mt._canonical(h, p) == p for p in rows}
            sites = g.sites if True in shared else tuple(
                f"pattern.{h}.{site}" for site in g.sites)
            out.setdefault(tuple(f"{s}.moment.dof0" for s in sites), dataclasses.replace(
                g, sites=sites, dof0=tuple(f"{s}.moment.dof0" for s in sites),
                refusal=None if len(shared) == 1 else (
                    "the patterns share some of the position's moment rows and "
                    "each has its own of the others")))
    return list(out.values())


def _joint_yardstick(joint, data, cancel) -> tuple[object, _Yardstick | None]:
    """A joint fit's :class:`_Yardstick`.

    Each pattern's rise of χ² is read in that pattern's own χ²_red·f², the scale
    a fit of it alone would use, and summed.  A single χ²_red pooled over the
    patterns lets one the model fits badly hide a moment another one sees: an
    X-ray pattern at χ²_red 4.4 beside a neutron one hid 0.3 μ_B in 3 fits of 3.

    The refits minimise that same sum, by running at 1/(χ²_red,h·f_h²) as the
    pattern weights, and the χ² with the moments free is refitted so too, on a
    copy.  Read off refits at the fit's own weights, the sum could fall while
    the χ² they minimise rose: a pattern with no moment beside one with 1 μ_B at
    χ²_red 395 gave −180.  Returns the copy the refits start from, and the
    yardstick, ``None`` where that refit failed.
    """
    result = joint.result_
    probe = copy.copy(joint)
    probe._refit_weights = [1.0 / _scale(p) for p in result.patterns]
    trial = probe._trial(record=False)
    if result.stages:
        trial._pin(result.stages[-1].held)
    chi2, _r, _runs, _error = _settle(
        trial, data, "cosited_free", cancel, _Yardstick(0.0, 1.0).settled)
    return probe, (None if chi2 is None else
                   _Yardstick(chi2, 1.0, patterns=len(result.patterns)))


def attach_joint_position_support(joint, data, *, cancel=None) -> None:
    """:func:`attach_position_support` for a joint fit (issue #1692).

    One test a position, over every pattern, read on :func:`_joint_yardstick`.
    The records are kept under the joint fit's names, and
    :meth:`JointRefinement.report <rietx.joint.JointRefinement.report>` hands each
    pattern's report the ones it holds.  A failed position is named in
    ``MOMENT_UNSUPPORTED``.  A joint fit computes no profile interval.
    """
    result, mt = joint.result_, joint.mtable
    groups = _joint_groups(joint)
    if not groups:
        return
    # every row under its joint name, and under its own pattern's as well
    values, moving = {}, {p.path for p in result.parameters}
    for h, (table, answer) in enumerate(zip(mt.tables, joint._answer, strict=True)):
        for e in table.entries:
            scoped, name = f"pattern.{h}.{e.path}", mt._canonical(h, e.path)
            values[scoped] = values[name] = answer["values"][e.path]
            if {name, mt.row_path(h, e)} & moving:
                moving.add(scoped)
    values.update({p.path: p.value for p in joint.parameters()})
    try:
        probe, yard = _joint_yardstick(joint, data, cancel)
    except RefinementCancelled:
        return
    if yard is None:
        return
    nulls = _position_nulls(probe, data, result, groups, values, moving, yard, cancel)
    joint._position_nulls = (result, nulls)

    from ..report.magnetic import cosited_moments, moment_unsupported_diagnostics

    found: dict = {}
    for h, model in enumerate(joint._models):
        for c in cosited_moments(model, joint._answer[h]["values"], {},
                                 nulls=joint_pattern_nulls(joint, h)):
            if c.null is not None:
                paths = next(k for k in nulls
                             if tuple(mt._unscope(h, p) for p in k) == c.paths)
                found.setdefault(paths, dataclasses.replace(c, paths=paths))
    result.diagnostics = [*result.diagnostics,
                          *moment_unsupported_diagnostics([], list(found.values()))]


def joint_pattern_nulls(joint, h: int) -> dict | None:
    """The joint fit's records pattern ``h`` holds, under that pattern's names."""
    kept = live_position_nulls(joint, joint.result_)
    if kept is None:
        return None
    out = {}
    for paths, null in kept.items():
        own = tuple(joint.mtable._unscope(h, p) for p in paths)
        if None not in own:
            out[own] = dataclasses.replace(null, paths=own)
    return out


def _cosited(refinement, result, nulls):
    from ..report.magnetic import cosited_moments

    return cosited_moments(
        refinement._model, refinement._answer["values"],
        {p.path: p.stderr for p in result.parameters if p.stderr is not None},
        refinement._answer_covariance
        if (refinement._answer_covariance is not None
            and refinement._answer_covariance[0] is result) else None,
        nulls=nulls)


def _rebuild_unsupported(refinement, result, nulls) -> None:
    """``MOMENT_UNSUPPORTED`` from the positions' own verdicts, in place."""
    from ..report.magnetic import moment_unsupported_diagnostics

    rebuilt = moment_unsupported_diagnostics(result.parameters,
                                             _cosited(refinement, result, nulls))
    diagnostics = list(result.diagnostics)
    at = next((i for i, d in enumerate(diagnostics)
               if d.code == "MOMENT_UNSUPPORTED"), None)
    if at is not None:
        diagnostics[at:at + 1] = rebuilt
    else:
        diagnostics.extend(rebuilt)
    result.diagnostics = diagnostics


def flagged_positions(result, cosited) -> list:
    """The co-sited positions D2 flags (card 2): an angle of the group left
    out at a symmetry-fixed direction, or the position not supported (D2
    condition 1).  ``cosited`` is :func:`~rietx.report.magnetic.cosited_moments`'
    list."""
    from ..report.magnetic import flagged_moduli

    stage = result.stages[-1] if result.stages else None
    tests = getattr(stage, "moment_angle_tests", None) or []
    passed = next((t for t in tests if t.zeroed), None)
    zeroed = set(flagged_moduli(passed.paths)) if passed is not None else set()
    return [c for c in cosited
            if c.supported is False or any(p in zeroed for p in c.paths)]


def attach_position_intervals(refinement, data, *, cancel=None) -> dict:
    """Each flagged co-sited position's profile interval on |M| (card 2).

    Run beside D2's automatic intervals (``attach_stationary_intervals``,
    which calls this first) and in place of its profiles on the co-sited
    moduli.  The interval goes on every co-sited modulus row of the group
    (``RefinedParameter.interval``, its ``value`` |M| and its ``stderr`` the
    position's esd, ``path`` the row's), and on the group's
    :class:`~rietx.report.magnetic.PositionNull`.  One whose profile found the
    data χ² a full cut below the fit is withheld (D2 condition 2,
    :func:`~rietx.report.magnetic.modulus_profile_withheld`): the rows keep
    ``None`` and the record keeps it as ``interval_withheld``, which the note
    quotes by its lowest point.  Returns the groups' cosited moments, keyed
    by each modulus path, for the stationary finding to quote.
    """
    from ..report.magnetic import modulus_profile_withheld

    result = refinement.result_
    if result is None or refinement._answer is None or not _groups(refinement._model):
        return {}
    nulls = live_position_nulls(refinement, result)
    if not nulls:
        # no refit ran (switched off): still the positions, so D2's moduli
        # profiles skip the co-sited moduli, which are not separately determined
        return {p: c for c in _cosited(refinement, result, None) for p in c.paths}
    rows = {r.path: r for r in result.parameters}
    for c in flagged_positions(result, _cosited(refinement, result, nulls)):
        null = c.null
        if null is None or null.chi2_sum is None:
            continue
        try:
            interval = _position_profile(refinement, data, c, cancel=cancel)
        except RefinementCancelled:
            break
        if interval is None:
            continue
        if modulus_profile_withheld(interval):
            nulls[c.paths] = dataclasses.replace(null, interval_withheld=interval)
            continue
        nulls[c.paths] = dataclasses.replace(null, interval=interval)
        for p in c.paths:
            if p in rows:
                rows[p].interval = interval.model_copy(update={"path": p})
    return {p: c for c in _cosited(refinement, result, nulls) for p in c.paths}


def _position_profile(refinement, data, c, *, cancel=None):
    """The 95 % profile interval of one position's |M|, or ``None``.

    The profile-likelihood interval of Venzon & Moolgavkar (1988, Appl.
    Statist. 37, 87), whose lower end is the bound |M| = 0 where the refit with
    the sum at zero sits under the cut (Hamilton, 1965, Acta Cryst. 18, 502; Self &
    Liang, 1987, J. Am. Statist. Assoc. 82, 605).
    """
    result = refinement.result_
    model = refinement._model
    g = next(x for x in _groups(model) if x.dof0 == c.paths)
    values = refinement._answer["values"]
    a0, a1 = _site(g, 0), _site(g, 1)
    o0, o1 = float(values[f"{a0}.occ"]), float(values[f"{a1}.occ"])
    from ..crystallography.magnetic.moments import (
        _coefficients,
    )

    d0 = np.array([float(values[f"{a0}.moment.dof{k}"]) for k in range(g.n)])
    d1 = np.array([float(values[f"{a1}.moment.dof{k}"]) for k in range(g.n)])
    total = o0 * _coefficients(d0) + o1 * _coefficients(d1)
    v0 = float(np.linalg.norm(total))
    if not v0 > 0.0:
        return None
    frozen = tuple(result.stages[-1].held) if result.stages else ()
    free = {p.path for p in result.parameters if p.vary}
    if set(g.dof0) <= free:
        try:
            base, starts = _profile_base(refinement, g, o0, o1, d0, total,
                                         free - set(frozen))
        except (ValueError, KeyError):
            return None
        pins = (f"vars.{_V}",)

        def at(v: float) -> dict[str, float]:
            return {f"vars.{_V}": v}
    else:
        # one modulus for the position: |M| is that modulus times a constant
        # where both moments lie along one direction, and it steps the profile
        fitted = {p.path: p.value for p in result.parameters}
        held = _every_modulus(refinement, g, free, fitted, values)
        if isinstance(held, str) or not _one_direction(
                refinement, g, set(fitted), values):
            return None
        if len(held.rows) != 1:
            # several rows sum to the modulus, and no one of them steps it
            return None
        base, starts, pins = refinement._trial(record=False), [{}], tuple(held.rows)

        def at(v: float) -> dict[str, float]:
            # the answer's own sign, which goes with the answer's angles
            return {p: abs(x) * v / v0 if g.n > 1 else x * v / v0
                    for p, x in held.rows.items()}

        probe = refinement._trial(record=False)
        probe.set_values(at(v0))
        if _moved_elsewhere(probe, held.sites, values) is not None:
            return None
    null = c.null
    scale = null.scale
    cut = null.cut * scale
    chi2_fit = null.chi2_fit
    settled = PARAMETER_INTERVAL_CHI2_TOL * cut
    esd = c.esd
    step = esd if (esd is not None and 0.0 < esd <= v0) else 0.5 * v0
    points: list[ParameterIntervalPoint] = [ParameterIntervalPoint(
        value=0.0, runs=null.n_refits, chi2=null.chi2_sum,
        delta_chi2=null.chi2_sum - chi2_fit, status="converged")]
    measured = {v0: 0.0, 0.0: null.chi2_sum - chi2_fit}
    spent = {"n": 0}

    class _Stopped(Exception):
        pass

    def delta(v: float) -> float:
        if v in measured:
            return measured[v]
        if spent["n"] >= 2 * PARAMETER_INTERVAL_MAX_REFITS:
            raise _Stopped("refits")
        best, runs, status = None, 0, None
        for start in starts:
            trial = base._trial(record=False)
            trial._pin([*pins, *frozen])      # row by row, as above
            trial.set_values({**at(v), **start})
            chi2, r, n, _error = _settle(trial, data, f"cosited_interval:{a0}",
                                         cancel, settled)
            runs += n
            spent["n"] += n
            if chi2 is not None and (best is None or chi2 < best):
                best, status = chi2, r.status
        if best is None:
            points.append(ParameterIntervalPoint(value=v, runs=runs,
                                                 error="every start failed"))
            raise _Stopped("error")
        points.append(ParameterIntervalPoint(
            value=v, runs=runs, chi2=best, delta_chi2=best - chi2_fit,
            status=status))
        measured[v] = best - chi2_fit
        return measured[v]

    from scipy.optimize import brentq

    def side(sign: int):
        inner, k = v0, 0
        try:
            while True:
                v = v0 + sign * PARAMETER_INTERVAL_BRACKET_GROWTH ** k * step
                if sign < 0 and v <= 0.0:
                    if measured[0.0] < cut:
                        return 0.0, "bound"
                    v = 0.0
                if delta(v) >= cut:
                    break
                inner, k = v, k + 1
            a, b = sorted((inner, v))
            root = float(brentq(lambda x: delta(x) - cut, a, b,
                                xtol=PARAMETER_INTERVAL_XTOL * step))
            delta(root)
            return root, "threshold"
        except _Stopped as stop:
            return None, str(stop)

    if measured[0.0] < cut:
        lower, lower_stop = 0.0, "bound"
    else:
        lower, lower_stop = side(-1)
    upper, upper_stop = side(1)
    lowest = min([chi2_fit, *(p.chi2 for p in points if p.chi2 is not None)])
    return ParameterInterval(
        path=c.paths[0], value=v0, stderr=esd, at_bound=None,
        level=PARAMETER_INTERVAL_LEVEL, one_sided=False, quantile=null.cut,
        delta_chi2_cut=cut, lower=lower, upper=upper,
        lower_stop=lower_stop, upper_stop=upper_stop,
        chi2_fit=chi2_fit, chi2_lowest=lowest,
        fit_is_minimum=chi2_fit - lowest <= settled,
        points=points, n_refits=sum(p.runs for p in points[1:]))


def _profile_base(refinement, g: _Group, o0, o1, d0, total, free):
    """A private copy of the fit with |M| a variable, and the probe starts.

    The variables: |M|, its direction (one or two angles), and the first
    atom's moment DOFs, which the first atom's DOFs follow.  The second atom's
    DOFs are formulas of them, so that Σ occ·c = |M|·û exactly.  One DOF
    (a signed modulus on a fixed axis) needs no formula: M is linear in it.
    A direction the fit held (``free`` lacks that DOF on both atoms) stays a
    held variable at its fitted value, so the interval belongs to the model
    that was fitted and not to a larger one.
    """
    from ..crystallography.magnetic.moments import _dofs_from_coefficients

    a0, a1 = _site(g, 0), _site(g, 1)
    base = refinement._trial(record=False)
    v0 = float(np.linalg.norm(total))
    if g.n == 1:
        sign = 1.0 if total[0] >= 0.0 else -1.0
        base.add_variable(_V, v0, vary=True)
        base.tie(f"{a1}.moment.dof0", {f"vars.{_V}": sign / o1,
                                       f"{a0}.moment.dof0": -o0 / o1})
        mu = float(d0[0])
        return base, [{f"{a0}.moment.dof0": mu}, {f"{a0}.moment.dof0": 0.5 * mu}]
    angles = _dofs_from_coefficients(total)
    base.add_variable(_V, v0, vary=True)
    names = [_P] if g.n == 2 else [_T, _P]
    moves = [True] + [any(f"{_site(g, j)}.moment.dof{k}" in free for j in range(2))
                      for k in range(1, g.n)]
    for k, (name, value) in enumerate(zip(names, angles[1:], strict=True), 1):
        base.add_variable(name, float(value), vary=moves[k])
    for k in range(g.n):
        base.add_variable(f"{_U}{k}", float(d0[k]), vary=moves[k])
        base.tie(f"{a0}.moment.dof{k}", f"vars.{_U}{k}")
    r0, r1 = repr(float(o0)), repr(float(o1))
    if g.n == 2:
        m = [f"{_V}*cos({_P})", f"{_V}*sin({_P})"]
        c = [f"{_U}0*cos({_U}1)", f"{_U}0*sin({_U}1)"]
    else:
        m = [f"{_V}*sin({_T})*cos({_P})", f"{_V}*sin({_T})*sin({_P})",
             f"{_V}*cos({_T})"]
        c = [f"{_U}0*sin({_U}1)*cos({_U}2)", f"{_U}0*sin({_U}1)*sin({_U}2)",
             f"{_U}0*cos({_U}1)"]
    x = [f"(({mm}) - {r0}*({cc}))/{r1}" for mm, cc in zip(m, c, strict=True)]
    norm = "sqrt(" + " + ".join(f"({xi})^2" for xi in x) + ")"
    azimuth = f"atan(({x[1]})/({x[0]})) + if(({x[0]}) < 0, pi, 0)"
    base.tie(f"{a1}.moment.dof0", expression=norm)
    if g.n == 2:
        base.tie(f"{a1}.moment.dof1", expression=azimuth)
    else:
        base.tie(f"{a1}.moment.dof1", expression=f"acos(({x[2]})/{norm})")
        base.tie(f"{a1}.moment.dof2", expression=azimuth)
    # the frame axis nearest the landing direction, the second start
    unit = total / v0
    axis = np.zeros(g.n)
    i = int(np.argmax(np.abs(unit)))
    axis[i] = 1.0 if unit[i] >= 0.0 else -1.0
    near = _dofs_from_coefficients(axis)
    starts = []
    for direction in (angles, near):
        start = {f"vars.{name}": float(value if moves[k] else angles[k])
                 for k, (name, value) in enumerate(
                     zip(names, direction[1:], strict=True), 1)}
        start.update({f"vars.{_U}{k}": float(d0[k]) for k in range(g.n)})
        starts.append(start)
    return base, starts
