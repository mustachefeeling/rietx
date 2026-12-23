"""Refine a structure against a measured G(r).

The fit runs on every point of the data.  Its esds do not come from those
points, because a G(r) is a sine transform of an S(Q) cut at Q_max: points
closer than π/Q_max say nothing new (Farrow et al., Phys. Rev. B 84, 134105,
2011), and counting them all makes an esd too small by the square root of how
many times over the curve is sampled.  Two ways to do it right are here, and
``PDFStatistics.esd_basis`` says which was used.

``"covariance"``
    The S(Q) is given and every point of it has an esd.  Those are carried
    through the transform into the whole covariance matrix Σ of G(r), and from
    there into the parameters: Cov = A⁻¹ Jᵀ W Σ W J A⁻¹ with A = JᵀWJ, the
    covariance of a least-squares estimate whose data are correlated.  It is
    scaled by ŝ² = rᵀr / E[rᵀr], the same role χ²_red plays in a powder fit.

``"nyquist"``
    Otherwise.  JᵀJ is summed over points a little under π/Q_max apart, scaled by
    χ²_red over the same points.  Nothing is interpolated: the points are
    some of the data's, or, with the S(Q) in hand and no esds in the G(r), a
    grid of their own that it is transformed to.

The Bérar-Lelann factor of a powder fit is not used.  It is made for a
residual whose points have independent noise, and here the noise itself is
correlated.
"""

from __future__ import annotations

import fnmatch
import math
import re
from collections.abc import Sequence
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from ._nearmiss import did_you_mean
from .model import rows
from .model.forward_pdf import NARROWEST, CompiledPDFModel, compile_pdf_model
from .model.pdf_transform import _sines, _used, _weights, transform_sq
from .optimize.lapack import lstsq
from .optimize.least_squares import _fd_typicals, _lm_outcome, fd_step
from .optimize.lm import FTOL
from .optimize.statistics import PINV_RCOND, discarded_directions, normal_factors
from .params.pdf import PDFParameterTable
from .schemas.common import Diagnostic, Provenance
from .schemas.pdf import (
    PDFData,
    PDFInstrument,
    PDFPeakShape,
    PDFWeighting,
    SQData,
)
from .schemas.pdf_result import PDFResult, PDFStatistics, PDFSupport
from .schemas.plan import CORRELATION_GUARD
from .schemas.results import RefinedParameter
from .schemas.structure import Structure
from .strategy.staged import (
    GuardFinding,
    GuardReport,
    _correlation_findings,
    bound_findings,
    check_adp_positive_definite,
    check_biso_negative,
    check_biso_plausible,
)

ESD_CALIBRATION = ("tested on synthetic white and Q-weighted noise only; "
                   "untested on measured replicates")


class PDFRefinement:
    """One structure and one G(r) instrument, refined together.

    Rows flagged ``vary=True`` in the models are free, as in a powder fit with
    no plan.  :meth:`fit` returns a :class:`~rietx.schemas.pdf_result.PDFResult` and
    leaves the refined values in :attr:`structure` and :attr:`instrument`,
    which are copies of what was passed.

    ``weighting``, ``peak_shape`` and ``extension`` are
    :func:`~rietx.model.forward_pdf.compile_pdf_model`'s: how an atom's X-ray
    scattering enters, the peak of one pair, and how many Å past the data the
    crystal is carried, which a G(r) with a cutoff in Q needs stated.

    A fit that raises leaves both models as they were.
    """

    def __init__(self, structure: Structure, instrument: PDFInstrument, *,
                 weighting: PDFWeighting = "exact",
                 peak_shape: PDFPeakShape | None = None,
                 extension: float | None = None):
        for name, given, kind in (("structure", structure, Structure),
                                  ("instrument", instrument, PDFInstrument)):
            if not isinstance(given, kind):
                raise TypeError(f"PDFRefinement takes a {kind.__name__} as {name}, not "
                                f"{type(given).__name__}")
        self.structure = structure.model_copy(deep=True)
        self.instrument = instrument.model_copy(deep=True)
        self.weighting = weighting
        self.peak_shape = peak_shape
        self.extension = extension

    def fit(self, data: PDFData, *, sq: SQData | None = None,
            stages: Sequence[Sequence[str]] | None = None,
            rmin: float | None = None, rmax: float | None = None,
            max_nfev: int = 400, max_compiles: int = 10) -> PDFResult:
        """Refine against ``data`` between ``rmin`` and ``rmax`` (Å).

        ``sq`` is the S(Q) that ``data`` was made from by
        :func:`~rietx.transform_sq`, and brings its esds.  ``stages`` frees
        rows a group at a time: each entry is a list of paths or globs, kept free
        after its stage, and nothing else is free.  Without it, the rows
        flagged ``vary=True`` refine in one.  A path that frees nothing is
        refused, and a pattern that frees nothing is a ``STAGE_PATH_NOT_FREE``.
        ``max_nfev`` caps the evaluations of one solve.

        Pairs are listed at the starting values.  After a solve they are
        listed again at the refined ones, and the solve repeats until the new
        list no longer changes the fit, ``max_compiles`` times a stage at most.
        """
        if not isinstance(data, PDFData):
            raise TypeError(f"PDFRefinement.fit takes a PDFData, not {type(data).__name__}; "
                            "read_pdf reads one, and transform_sq makes one from an S(Q)")
        if sq is not None and not isinstance(sq, SQData):
            raise TypeError(f"sq= takes the SQData that the G(r) was made from, not "
                            f"{type(sq).__name__}")
        if max_compiles < 1:
            raise ValueError(f"max_compiles={max_compiles}: need 1 or more")
        data = _between(data, rmin, rmax)
        transform = None if sq is None else _transform_of(sq, data)
        structure = self.structure.model_copy(deep=True)
        instrument = self.instrument.model_copy(deep=True)
        table = PDFParameterTable(structure, instrument)
        if any(rec.mode == "centroid" for rec in table.origin_phases.values()):
            raise ValueError("floating_origin='centroid' is a restraint a G(r) fit does not "
                             "build. Use floating_origin='hold'")
        _refuse_stages(stages)
        work = _Fit(self, structure, instrument, data, transform, table, max_nfev, max_compiles)
        if stages is not None:
            table.set_vary(["*"], False)
        for n, stage in enumerate([()] if stages is None else stages, 1):
            for glob in stage:
                if table.set_vary([glob], True):
                    continue
                if not any(c in glob for c in "*?["):
                    raise ValueError(f"stages: {glob!r} frees no parameter of this fit")
                work.asked.append(_freed_nothing(glob, n, table))
            if not table.free_paths:
                raise ValueError("nothing is free: set vary=True on what should refine, or name "
                                 "it in stages=[[...]]")
            work.solve()
        result = _result(self, work)
        self.structure, self.instrument = structure, instrument
        return result


def _refuse_stages(stages) -> None:
    """Refuse stages of the wrong shape."""
    if stages is None:
        return
    if isinstance(stages, str) or any(isinstance(stage, str) for stage in stages):
        raise ValueError(f"stages={stages!r}: give a list of lists of paths, one list a stage, "
                         "as in [['instrument.*'], ['phases.0.cell.*']]")
    if not len(stages):
        raise ValueError("stages=[] has no stage to run; leave it out to refine what is flagged "
                         "vary=True")


def _freed_nothing(glob: str, n: int, table: PDFParameterTable) -> Diagnostic:
    """What to say of a pattern that matched no row, or only rows no fit moves."""
    paths = [e.path for e in table.entries]
    held = [path for path in paths if fnmatch.fnmatchcase(path, glob)]
    hint = "" if held else did_you_mean(glob, paths, n=1)
    what = (f"matches only rows that are fixed or tied ({', '.join(held[:3])}"
            f"{', …' * (len(held) > 3)})" if held else "matches no parameter")
    return Diagnostic(
        level="warning", code="STAGE_PATH_NOT_FREE", where=[glob],
        message=f"Stage {n} asked for {glob}, which {what}, so nothing was freed for it.",
        suggestion=(f"{hint[:1].upper()}{hint[1:]}" if hint else
                    "PDFResult.free_paths lists what was refined."))


def refine_pdf(structure: Structure, instrument: PDFInstrument, data: PDFData, *,
               sq: SQData | None = None, stages: Sequence[Sequence[str]] | None = None,
               rmin: float | None = None, rmax: float | None = None,
               extension: float | None = None, weighting: PDFWeighting = "exact",
               peak_shape: PDFPeakShape | None = None) -> PDFResult:
    """Refine ``structure`` and ``instrument`` against a G(r), in one call.

    :class:`PDFRefinement` has the same arguments and says what they do.  The
    models passed in are left as they were; the refined ones are
    ``PDFResult.structure`` and ``PDFResult.instrument``.

    ``extension`` is how many Å past the data the crystal is carried before its
    G(r) is cut in Q, which data with a cutoff need stated.  20 leaves about
    0.001 of the curve at a ``qdamp`` of 0.05 Å⁻¹ (the manual has the table).
    ``weighting`` is ``"exact"``, X-ray form factors at every Q, or ``"f0"``,
    their value at Q = 0.  ``peak_shape`` is ``"debye"`` or ``"pdffit"``, and
    ``None`` takes the one that belongs with the weighting.
    """
    return PDFRefinement(structure, instrument, weighting=weighting,
                         peak_shape=peak_shape, extension=extension).fit(data, sq=sq, stages=stages,
                                                                         rmin=rmin, rmax=rmax)


def _between(data: PDFData, rmin: float | None, rmax: float | None) -> PDFData:
    r = data.r_values()
    keep = np.ones(len(r), dtype=bool)
    if rmin is not None:
        keep &= r >= rmin * (1 - 1e-9)
    if rmax is not None:
        keep &= r <= rmax * (1 + 1e-9)
    if keep.sum() < 2:
        raise ValueError(f"rmin={rmin}, rmax={rmax} leave {int(keep.sum())} points of a G(r) "
                         f"that runs from {r[0]:.4g} to {r[-1]:.4g} Å")
    if keep.all():
        return data
    cut = {"r": r[keep].tolist(), "g": data.g_values()[keep].tolist()}
    if data.sigma is not None:
        cut["sigma"] = np.asarray(data.sigma, dtype=np.float64)[keep].tolist()
    return data.model_copy(update=cut)


class _Transform:
    """The sum that made the data, and the esds that went into it."""

    def __init__(self, sq: SQData, data: PDFData):
        record = data.record
        if record.rule is None or record.qmax is None:
            raise ValueError("sq= needs the G(r) that transform_sq made from it; this one does "
                             "not say how it was made. Pass transform_sq(sq, qmax=...) as the "
                             "data")
        self.how = {"qmin": record.qmin, "qmax": record.qmax, "rule": record.rule,
                    "window": record.window or "none"}
        self.sq = sq
        used, _ = _used(sq, record.qmin, record.qmax, self.how["rule"], self.how["window"])
        self.q = sq.q_values()[used]
        self.weights = _weights(self.q, self.how["rule"], self.how["window"])
        esd = sq.sig_f()
        esd = None if esd is None else np.where(self.q == 0, 0.0, esd[used])
        #: σ(F) at the points used, or ``None`` where one has none
        self.esd = esd if esd is not None and np.isfinite(esd).all() else None

    def factor(self, r: np.ndarray) -> np.ndarray:
        """L with Σ = L Lᵀ, the covariance of G at ``r``."""
        return _sines(r, self.q) * (self.weights * self.esd)


def _transform_of(sq: SQData, data: PDFData) -> _Transform:
    out = _Transform(sq, data)
    again = _sines(data.r_values(), out.q) @ (sq.f()[_used(
        sq, out.how["qmin"], out.how["qmax"], out.how["rule"], out.how["window"])[0]]
        * out.weights)
    g = data.g_values()
    if np.abs(again - g).max() > 1e-6 * np.abs(g).max():
        raise ValueError("this G(r) is not the transform of the S(Q) in sq=, so the S(Q)'s esds "
                         "are not the G(r)'s. Pass transform_sq(sq, qmax=...) as the data")
    return out


def _spacing(record) -> float | None:
    """π/Q_max, or ``None`` where the data state no cutoff."""
    return math.pi / record.qmax if record.qmax else None


def _cost(residual: np.ndarray) -> float:
    return 0.5 * float(residual @ residual)


class _Fit:
    """The solves of one fit: the model of the moment, and where it stands."""

    def __init__(self, owner: PDFRefinement, structure: Structure, instrument: PDFInstrument,
                 data: PDFData, transform: _Transform | None, table: PDFParameterTable,
                 max_nfev: int, max_compiles: int):
        self.owner, self.data, self.transform, self.table = owner, data, transform, table
        self.structure, self.instrument = structure, instrument
        self.max_nfev, self.max_compiles = max_nfev, max_compiles
        #: the patterns that freed nothing, of any stage
        self.asked: list[Diagnostic] = []
        #: what the last solve found: an earlier stage's is cured or repeated by it
        self.found: list[Diagnostic] = []
        self.n_compiles = 0
        self.nfev = 0
        self.outcome = None
        r, spacing = data.r_values(), _spacing(data.record)
        sigma = data.sig()
        if sigma is None and any(phase.restraints for phase in structure.phases):
            raise ValueError("a restraint is weighed against the esds of the data, and this G(r) "
                             "has none at some point. Hold the parameter, or fit data with "
                             "esds")
        #: the share of an independent point one point of the data is, so a
        #: restraint meets as many observations as were made
        self.share = 1.0 if spacing is None else min(1.0, float(np.diff(r).mean()) / spacing)
        self.weight = (np.ones(len(r)) if sigma is None else 1.0 / sigma)
        self.sigma = sigma
        self.model = self.compile(table.decode(table.x0()))

    def compile(self, values: dict, data: PDFData | None = None) -> CompiledPDFModel:
        if data is None:
            self.n_compiles += 1
        return compile_pdf_model(self.structure, self.instrument, data or self.data,
                                 values=values, weighting=self.owner.weighting,
                                 peak_shape=self.owner.peak_shape,
                                 extension=self.owner.extension,
                                 q=None if self.transform is None else self.transform.q)

    def residual(self, theta: np.ndarray, model=None, weight=None) -> np.ndarray:
        """The weighted misfit of every point, then of every restraint."""
        model = self.model if model is None else model
        weight = self.weight * math.sqrt(self.share) if weight is None else weight
        return rows.assemble(model, rows.ResidualInputs(
            self.table.decode(theta), None, None, weight, model.y_obs, np))

    def jacobian(self, theta: np.ndarray, model=None, weight=None) -> np.ndarray:
        """∂residual/∂θ by forward differences, backward where a step gives no curve."""
        base = self.residual(theta, model, weight)
        lo, hi = self.table.bounds()
        out = np.empty((len(base), len(theta)))
        for c, typical in enumerate(_fd_typicals(self.table)):
            h = fd_step(theta[c], typical)
            for step in ((h, -h) if theta[c] + h <= hi[c] else (-h, h)):
                moved = theta.copy()
                moved[c] += step
                out[:, c] = (self.residual(moved, model, weight) - base) / step
                if np.isfinite(out[:, c]).all():
                    break
        return out

    def slopes(self, theta: np.ndarray, model=None, weight=None) -> np.ndarray:
        """:meth:`jacobian` with 0 where G(r) is even in a row that stands at 0.

        The solver needs the difference, to leave a start at 0.  An esd made of
        it would be a statement about the step.
        """
        out = self.jacobian(theta, model, weight)
        out[:, [value == 0 and path.endswith(("qdamp", "qbroad"))
                for path, value in zip(self.table.free_paths, theta, strict=True)]] = 0.0
        return out

    def limits(self, theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """The table's bounds, with each free B kept where every pair has a peak.

        A pair's σ² is (U_i + U_j) times what the δ take off it.  With each U
        above half of the narrowest σ² over the largest such factor, no pair
        is too narrow for the model.  The solver then goes along that edge,
        where a step into no curve at all would stop it dead.
        """
        lo, hi = self.table.bounds()
        lo = np.array(lo, dtype=np.float64)
        values = self.table.decode(theta)
        d, spread = self.model.distances_and_spreads(values)
        # an atom at rest with no occupancy has a spread of 0 and no say
        some = spread > 0
        left = self.model.variances(values, d, spread)[some] / spread[some]
        least = NARROWEST if self.model.q_step is None else self.model.q_step.finest
        edge = 8 * math.pi**2 * least**2 / (2 * left.min(initial=1.0)) * (1 + 1e-9)
        for c, path in enumerate(self.table.free_paths):
            if path.endswith(".biso"):
                lo[c] = max(lo[c], min(edge, theta[c]))
        return lo, hi

    def stopped_by(self, held: np.ndarray) -> str | None:
        """Which pair the least-squares step from here leaves no width, or ``None``.

        At a minimum that step is nothing.  A fit that ends against the edge
        of what the model can draw still wants to go past it.  A direction the
        data do not determine, by the cut the esds are made with, is no wish.
        Only the rows that make a width move here: a step is as long as the
        data are weak, and may end where there is no crystal.
        """
        theta = self.table.x0()
        jac = self.slopes(theta)[:, ~held]
        size = np.linalg.norm(jac, axis=0)
        size[size == 0] = 1.0
        step = np.zeros(len(theta))
        step[~held] = lstsq(jac / size, -self.residual(theta),
                             rcond=math.sqrt(PINV_RCOND))[0] / size
        lo, hi = self.table.bounds()
        step[[re.search(r"\.(biso|adp\.\w+|pdf\.\w+|qbroad)$", path) is None
              for path in self.table.free_paths]] = 0.0
        return self.model.too_narrow(self.table.decode(np.clip(theta + step, lo, hi)),
                                     [a.label for a in self.structure.phases[0].atoms])

    def solve(self) -> None:
        """Refine what is free, listing the pairs again until that changes nothing."""
        settled = refused = None
        self.found = []
        for tried in range(1, self.max_compiles + 1):
            theta = self.table.x0()
            lo, hi = self.limits(theta)
            self.outcome = _lm_outcome(self.residual, self.jacobian, theta, lo, hi,
                                       max_nfev=self.max_nfev, ftol=FTOL, inequalities=None,
                                       events=None, stage="pdf")
            self.nfev += self.outcome.nfev
            self.table.commit(self.outcome.x)
            before = _cost(self.residual(self.table.x0()))
            grid = self.model.q_step
            try:
                self.model = self.compile(self.table.decode(self.table.x0()))
            except ValueError as exc:
                refused = str(exc)
                break
            after = _cost(self.residual(self.table.x0()))
            # a noiseless curve ends at rounding, where a relative test never settles
            floor = np.finfo(float).eps * _cost(self.weight * self.model.y_obs)
            # a solve that met the edge of its grid of r stopped there, minimum or not
            finer = grid is not None and self.model.q_step.finest < grid.finest
            settled = not finer and abs(after - before) <= FTOL * before + floor
            if settled:
                return
        why = (f"listing the pairs at the refined values was refused: {refused}" if refused else
               f"the fit still changed when they were listed again, {tried} "
               f"time{'s' * (tried > 1)}")
        self.found.append(Diagnostic(
            level="warning", code="PDF_PAIRS_UNSETTLED", where=[], value=float(tried),
            message=f"The pairs of atoms this fit is made of did not settle: {why}.",
            suggestion="Start from the refined values, or free fewer parameters first."))


def _nyquist_points(r: np.ndarray, spacing: float) -> np.ndarray:
    """From the first point on, each time the furthest one under ``spacing`` away."""
    at, reach = [0], spacing * (1 - 1e-12)
    while (last := at[-1]) < len(r) - 1:
        after = max(int(np.searchsorted(r, r[last] + reach)) - 1, last + 1)
        if after == len(r) - 1 and at[1:] and (r[after] - r[last]
                                               < (r[last] - r[at[-2]]) * (1 - 1e-9)):
            break       # a last step shorter than the one before holds no point of its own
        at.append(after)
    return np.array(at)


def _independent(r: np.ndarray, spacing: float) -> float:
    """At most this many of the points are independent: Q_max·range/π, or all there are."""
    return min(float((r[-1] - r[0]) / spacing), float(len(r)))


class _Esds:
    """The covariance of the free parameters, on one of the two bases."""

    basis: str | None = None
    n_points: int | None = None
    step: float | None = None
    chi2_red: float | None = None
    rw: float | None = None
    internal: np.ndarray | None = None
    correlation: np.ndarray | None = None
    #: columns the data do not determine, alone or together, and how many ways
    touched: tuple[int, ...] = ()
    n_flat: int = 0

    def __init__(self, fit: _Fit):
        transform = fit.transform
        spacing = _spacing(fit.data.record)
        r, theta = fit.data.r_values(), fit.table.x0()
        if spacing is None or _independent(r, spacing) <= len(theta):
            return
        if transform is not None and transform.esd is not None:
            k, inv_d, (self.n_flat, touched) = self._sandwich(fit, transform, theta)
        else:
            k, inv_d, (self.n_flat, touched) = self._nyquist(fit, transform, theta, spacing)
        # a row on its bound stays in, so its esd and its neighbours' are marginal
        self.touched = tuple(int(c) for c in touched)
        scale = np.sqrt(np.clip(np.diag(k), 0.0, None))
        self.internal = np.where(inv_d > 0, inv_d * scale, np.inf)
        self.internal[list(self.touched)] = np.inf
        safe = np.where(scale > 0, scale, 1.0)
        self.correlation = np.clip(k / np.outer(safe, safe), -1.0, 1.0)
        np.fill_diagonal(self.correlation, 1.0)

    def _sandwich(self, fit, transform, theta):
        self.basis = "covariance"
        r = fit.data.r_values()
        self.n_points = len(r)
        self.step = float(np.diff(r).max())
        jac = fit.slopes(theta)
        resid = fit.residual(theta)
        # a residual whose χ²_red is 1 leaves the inverse as it is
        unit = np.zeros(len(resid))
        unit[0] = math.sqrt(max(len(resid) - jac.shape[1], 1))
        k, inv_d, _ = normal_factors(jac, unit, jac.shape[1])
        n = len(r)
        noise = (fit.weight * math.sqrt(fit.share))[:, None] * transform.factor(r)
        scaled = jac * inv_d
        inner = scaled[:n].T @ noise
        # what is left of the noise once the fit has taken its part
        left = noise - scaled[:n] @ (k @ inner)
        self.chi2_red = float(resid[:n] @ resid[:n]) / float(np.einsum("ij,ij->", left, left))
        middle = self.chi2_red * inner @ inner.T + scaled[n:].T @ scaled[n:]
        return k @ middle @ k, inv_d, discarded_directions(jac)

    def _nyquist(self, fit, transform, theta, spacing):
        self.basis = "nyquist"
        r, model, weight = fit.data.r_values(), fit.model, fit.weight
        at = _nyquist_points(r, spacing)
        # esds of the data's own have no place on another grid
        if transform is not None and fit.sigma is None:
            # one interval more than fits, so that the step stays under π/Q_max
            grid = np.linspace(r[0], r[-1], int((r[-1] - r[0]) / spacing) + 2)
            made = transform_sq(transform.sq, r=grid, **transform.how)
            try:
                model = fit.compile(fit.table.decode(theta), made)
            except ValueError:
                pass        # said by PDF_PAIRS_UNSETTLED; points of the data then
            else:
                r, weight, at = grid, np.ones(len(grid)), np.arange(len(grid))
        self.n_points = len(at)
        self.step = float(np.diff(r[at]).max())
        resid = fit.residual(theta, model, weight)
        jac = fit.slopes(theta, model, weight)
        take = np.concatenate([at, np.arange(len(r), len(resid))])
        self.rw = float(np.linalg.norm(resid[at]) / np.linalg.norm(model.y_obs[at] * weight[at]))
        k, inv_d, self.chi2_red = normal_factors(jac[take], resid[take], len(theta))
        return k, inv_d, discarded_directions(jac[take])


def _guards(fit: _Fit, esds: _Esds) -> GuardReport:
    """The checks of a powder fit that a G(r) fit can fail too, by the same functions."""
    table, sites, free = fit.table, fit.model.sites, fit.table.free_paths
    # a B on the model's own edge is ``stopped_by``'s to report, not a limit of the table's
    theta, (lo, hi) = table.x0(), table.bounds()
    active = np.where((theta <= lo) | (theta >= hi), fit.outcome.active_mask, 0)
    # what the two B checks read of a model: each site's operators, and whose B is live
    phases = [SimpleNamespace(sites=SimpleNamespace(
        ops=[(sites.rot[sites.of == j], None) for j in range(len(sites.multiplicity))],
        aniso=fit.model.aniso))]
    seen = SimpleNamespace(phases=phases)
    report = GuardReport(nonpositive_adps=check_adp_positive_definite(table),
                         large_biso=check_biso_plausible(table, seen),
                         negative_biso=check_biso_negative(table, seen))
    report.at_bounds = bound_findings((lo, hi), free, theta, active=active)
    if esds.correlation is not None:
        report.high_correlations, report.flat_directions = _correlation_findings(
            esds.correlation, free, CORRELATION_GUARD)
        paths = tuple(free[c] for c in esds.touched)
        if paths and not any(set(paths) <= set(f.paths) for f in report.flat_directions):
            report.discarded_directions = [GuardFinding.discarded_direction(paths, esds.n_flat)]
    return report


def _result(owner: PDFRefinement, fit: _Fit) -> PDFResult:
    table, data, model = fit.table, fit.data, fit.model
    theta = table.x0()
    held = np.asarray(fit.outcome.active_mask)[:len(theta)] != 0
    esds = _Esds(fit)
    values = table.decode(theta)
    calc = model.evaluate(values)
    r, g = data.r_values(), data.g_values()
    esd = ({} if esds.internal is None
           else table.stderr_physical(theta, esds.internal, esds.correlation))
    moving, free = set(table.moving_paths), table.free_paths
    guards = _guards(fit, esds)
    on_bound = {f.paths[0] for f in guards.at_bounds}
    spacing = _spacing(data.record)
    independent = None if spacing is None else _independent(r, spacing)
    structural = sum(p.startswith("phases.") for p in free)
    # both word what the table and the guards already hold
    from .refine import _apply_esds, _guard_diagnostics, _origin_diagnostics
    found = fit.asked + fit.found + _origin_diagnostics(table) + [
        d.model_copy(update={"suggestion": "Check the composition, the range in r and the δ."})
        if d.code == "BISO_UNUSUALLY_LARGE" else d for d in _guard_diagnostics(guards)]
    if independent is not None and independent <= len(free):
        found.append(Diagnostic(
            level="warning", code="DATA_SUPPORT_LOW", where=[], value=independent / len(free),
            message=(f"This range holds at most {independent:.3g} independent points, and "
                     f"{len(free)} parameters are free, so there are no esds."),
            suggestion="Fit a longer range, or free fewer parameters."))
    lo, hi = table.bounds()
    at_limit = held & ((theta <= lo) | (theta >= hi))
    # a solve that ran out is on its way, and its next step may be any length
    edge = fit.stopped_by(at_limit) if fit.outcome.status > 0 else None
    if edge is not None:
        found.append(Diagnostic(
            level="warning", code="PDF_WIDTH_NONPOSITIVE",
            where=[p for p, h in zip(free, held & ~at_limit, strict=True) if h],
            message=("The fit stopped at the edge of what a G(r) can be drawn for, and not at a "
                     f"minimum: {edge}"),
            suggestion="Hold the displacements or the δ of that pair at a known value."))
    step = float(np.diff(r).max())
    if spacing is not None and step >= spacing:
        found.append(Diagnostic(
            level="warning", code="PDF_UNDERSAMPLED", where=[], value=step,
            message=(f"This G(r) is sampled every {step:.4g} Å, and its cutoff of "
                     f"{data.record.qmax:.4g} Å⁻¹ needs a step under {spacing:.4g} Å. "
                     f"What S(Q) holds above {math.pi / step:.4g} Å⁻¹ is folded back."),
            suggestion="Transform the S(Q) again on a finer grid."))
    statistics = PDFStatistics(
        n_points=len(r), n_covariance_points=esds.n_points, covariance_step=esds.step,
        covariance_step_over_nyquist=(None if spacing is None or esds.step is None
                                      else esds.step / spacing),
        n_independent=independent,
        oversampling=None if not independent else len(r) / independent,
        rw=float(np.linalg.norm(fit.weight * (g - calc)) / np.linalg.norm(fit.weight * g)),
        rw_nyquist=esds.rw,
        chi2_red=esds.chi2_red if fit.sigma is not None else None,
        esd_basis=esds.basis,
        esd_calibration=None if esds.basis is None else ESD_CALIBRATION,
        folded=model.folded(values))
    parameters = [RefinedParameter(
        path=e.path, value=e.value, vary=e.vary, stderr=esd.get(e.path),
        stderr_uncorrected=esd.get(e.path),
        at_bound=e.path in on_bound if e.path in free else None, equations=[])
        for e in table.entries if e.path in moving]
    _apply_esds(table, parameters, fit.structure, fit.instrument)
    return PDFResult(
        status="converged" if fit.outcome.status > 0 else "max_iter",
        parameters=parameters,
        statistics=statistics,
        support=PDFSupport(
            n_independent=independent, n_structural_parameters=structural,
            independent_per_parameter=(None if independent is None or not structural
                                       else independent / structural)),
        structure=fit.structure.model_copy(deep=True),
        instrument=fit.instrument.model_copy(deep=True),
        free_paths=list(free),
        correlation=None if esds.correlation is None else esds.correlation.tolist(),
        weighting=owner.weighting, peak_shape=model.peak_shape,
        extension=owner.extension, record=data.record,
        r=r.tolist(), g_obs=g.tolist(), g_calc=calc.tolist(),
        sigma=None if fit.sigma is None else fit.sigma.tolist(),
        n_iterations=fit.nfev, n_compiles=fit.n_compiles, diagnostics=found,
        provenance=Provenance(package_version=_version(), solver="lm",
                              created_utc=datetime.now(timezone.utc).isoformat()))


def _version() -> str:
    from . import __version__
    return __version__
