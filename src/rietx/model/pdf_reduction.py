"""Counts to S(Q) by the polynomial route (Juhás et al., J. Appl. Cryst. 46, 560-566, 2013).

With I the counts less the blanks, over the polarisation factor, and ⟨f⟩, ⟨f²⟩
the composition averages of the scattering factors (b for neutrons):

    y = I/⟨f⟩²,   t = ⟨f²⟩/⟨f⟩²
    F_m(Q) = Q·(k·y − t),   k = Σ w y t / Σ w y²
    F(Q) = F_m(Q) − Q·P(Q),   S(Q) = 1 + F(Q)/Q

k is the least-squares factor that brings k·y nearest to t, so S(Q) nearest to
1.  Q·P(Q) is the least-squares fit of Q times a polynomial to F_m, with
n = r_poly·(Q_max − Q_min)/π terms: sin(Qr) has that many independent members
for r under r_poly on that range.  An n between two whole numbers gives the last
term that share of its weight, as the paper's blend of the two fits does,
because the orthogonal terms of the shorter fit are the first of the longer.

**Three departures from the paper.**  Its n is r_poly·Q_maxinst/π, for a fit from
Q = 0; the fit here is over the points there are.  Every sum over Q takes each
point with its own width ΔQ and nothing is resampled, because a straight line
drawn between points correlates their noise and lowers the peaks.  And a model
can go through the same step (:class:`PolynomialStep`): the polynomial takes off
the slow part of the crystal's own signal too, by a linear map F = M·F_m that is
known exactly, and a model that keeps that part is a model of other data.

Esds are the counts' and the blanks', carried through y and k, one a point.  The
noise that points share through the polynomial is left out.  It is large at the
low end of an X-ray S(Q), many times the esd there, and lies below r_poly in
G(r).  A column cannot hold it, for it is not each point's own; a fit works it
out from M.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

import numpy as np

from .._nearmiss import did_you_mean
from ..schemas.common import Diagnostic
from ..schemas.instrument import Instrument
from ..schemas.pattern import PatternData
from ..schemas.pdf import QCounts, ReductionRecord, SQData, TOFCounts
from ..schemas.project import check_interval
from ..schemas.reduction import (
    ReductionModel,
    ReductionNumber,
    ReductionOutcome,
    ReductionSource,
)

#: Points missing in a row from which a hole is refused.
MISSING_IN_A_ROW = 2
#: Steps on each side of a hole that say what a step is there.
_NEARBY = 5
#: How far a blank's point may lie from the sample's, in steps.  A hundredth, as
#: ``model.pdf_transform._even`` allows a printed grid.
_SAME_POINT = 0.01


class PolynomialStep:
    """What the polynomial of a reduction does to any F(Q) on its points: M = 1 − projection.

    ``q`` is every point the reduction kept.  The projection is onto Q times the
    polynomials, orthogonal under the widths ΔQ, the last with its share.
    """

    def __init__(self, q: np.ndarray, qmin: float, qmax: float, terms: float):
        whole = math.ceil(terms - 1e-9)
        self.q, self.root = q, np.sqrt(np.gradient(q))
        self.share = np.minimum(1.0, terms - np.arange(whole))
        legendre = np.polynomial.legendre.legvander(
            (2 * q - qmin - qmax) / (qmax - qmin), whole - 1)
        self.basis, self._upper = np.linalg.qr((self.root * q)[:, None] * legendre)

    def polynomial(self, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """``(Q·P(Q), coefficients of P)`` for one F(Q)."""
        along = self.share * (self.basis.T @ (self.root * f))
        return self.basis @ along / self.root, np.linalg.solve(self._upper, along)

    def transposed(self, columns: np.ndarray) -> np.ndarray:
        """Mᵀ·``columns``, one row per point: ``f @ transposed(c)`` is ``(M f) @ c``."""
        inner = self.basis.T @ (columns / self.root[:, None])
        return columns - self.root[:, None] * (self.basis @ (self.share[:, None] * inner))


def polynomial_step(sq: SQData) -> PolynomialStep | None:
    """The step the S(Q)'s own reduction took, or ``None`` where it took none."""
    made = sq.record.reduction
    if made is None or made.outcome is None or not made.polynomial.on:
        return None
    q = sq.q_values()
    if len(q) != made.outcome.n_points:
        raise ValueError(f"this S(Q) has {len(q)} points and its record says the reduction made "
                         f"{made.outcome.n_points}, so the polynomial that was taken off cannot "
                         "be worked out again. Pass the S(Q) as reduce_total_scattering returned "
                         "it, and cut the range with qmin= and qmax= of transform_sq")
    return PolynomialStep(q, made.qmin.value, made.qmax.value, made.outcome.terms.value)


def reduce_total_scattering(sample: PatternData | QCounts | Mapping[int, TOFCounts],
                            model: ReductionModel, *,
                            blanks: Mapping[str, PatternData | QCounts
                                            | Mapping[int, TOFCounts]] | None = None,
                            vanadium: Mapping[int, TOFCounts] | None = None,
                            background: Mapping[int, TOFCounts] | None = None,
                            calibration: Mapping[int, Instrument] | None = None,
                            changes: Mapping[str, Any] | None = None) -> SQData:
    """S(Q) from counts, by the polynomial route of the module docstring.

    Parameters
    ----------
    sample
        The counts to reduce: a pattern against 2θ, counts against Q, or a dict of bank
        number to counts for time-of-flight neutrons.
    model
        Every number and every correction of the reduction. It is not changed. The
        record of an earlier S(Q) can go in again.
    blanks
        The counts of each blank the model names, on the sample's points. ``None`` where
        the model names none.
    vanadium
        The vanadium run, by bank. Time-of-flight counts need it.
    background
        The run with nothing in the beam, by bank. Time-of-flight counts need it unless
        the model has it off.
    calibration
        The instrument of each bank, by number. Time-of-flight counts need it.
    changes
        New values for numbers of the model, by path, as ``{'blanks.capillary.scale':
        0.12}``.

    Notes
    -----
    ``sample`` is a constant-wavelength :class:`~rietx.schemas.pattern.PatternData`
    against 2θ, or a :class:`~rietx.schemas.pdf.QCounts` against Q.  ``blanks``
    holds the counts of each name in ``model.blanks``, on the sample's points.
    ``model`` is a :class:`~rietx.schemas.reduction.ReductionModel` and is not
    altered; the filled copy, with what every number was and where it came from,
    is ``SQData.record.reduction``.

    **Time-of-flight neutron counts** are a dict of bank number to
    :class:`~rietx.schemas.pdf.TOFCounts`, as :func:`rietx.read_tof_counts`
    returns, for the sample and every other run alike.  They need ``model.tof``,
    the ``vanadium`` run, the run with nothing in the beam as ``background``, and
    ``calibration``, the :class:`~rietx.schemas.instrument.Instrument` of each bank
    (:mod:`rietx.model.pdf_tof`).  The banks come back merged, and each alone in
    ``SQData.banks``.

    ``changes`` maps a path in the model to a new value, as
    ``{"blanks.capillary.scale": 0.12}``.  With the record of an earlier S(Q) as
    ``model``, that is the same reduction with one number changed.  A number
    changed this way loses its old esd and origin and is ``"stated"``, unless it
    is given as a :class:`~rietx.schemas.reduction.ReductionNumber` that says.

    The scale of S(Q) is arbitrary, so no density and no coordination number come
    from it, unless ``record.scale_is`` says ``"absolute"``: that takes ``tof.sample``
    with a weighed powder and every correction on.  How large the polynomial is does
    not say whether the inputs are right: a wrong blank or a missing correction can
    make it smaller.
    """
    if not isinstance(model, ReductionModel):
        raise TypeError(f"reduce_total_scattering takes a ReductionModel, not "
                        f"{type(model).__name__}")
    model = _changed(model, changes)
    white = isinstance(sample, Mapping)
    if not white and (model.tof is not None or any(
            run is not None for run in (vanadium, background, calibration))):
        raise ValueError("vanadium=, background=, calibration= and a model with tof are for "
                         "time-of-flight counts, and this sample is a "
                         f"{type(sample).__name__}. For those, sample is a dict of bank number to "
                         "TOFCounts, as read_tof_counts returns")
    _refuse_unmatched(model, dict(blanks or {}))
    if white:
        from .pdf_tof import TOFRuns
        counts = TOFRuns(sample, model, dict(blanks or {}), vanadium, background, calibration)
    else:
        counts = _Counts(sample, model, dict(blanks or {}))
    made = counts.reduce(model)
    filled = counts.sizes(model, made)
    filled = filled.model_copy(update={"outcome": counts.outcome(model, made)})
    model = ReductionModel.model_validate(filled.model_dump())
    sigma, found = counts.sigma(made)
    found = [note for data in (sample, *(blanks or {}).values())
             for note in getattr(data, "diagnostics", [])] + found
    record = ReductionRecord(
        radiation=model.radiation, composition=dict(model.composition), normalisation="<f>^2",
        wavelength=None if model.wavelength is None else model.wavelength.value,
        rpoly=model.polynomial.r_poly.value if model.polynomial.on else None,
        sigma_source=None if sigma is None else "propagated", scale_is=counts.scale_is(made),
        reduction=model)
    return SQData(q=counts.q.tolist(), values=made["s"].tolist(), sigma=sigma,
                  convention="S_fz", record=record,
                  metadata=dict((sample[min(sample)] if white else sample).metadata),
                  diagnostics=found, banks=counts.curves(made) if white else None)


def _refuse_unmatched(model: ReductionModel, given: dict) -> None:
    if set(given) != set(model.blanks):
        extra, short = sorted(set(given) - set(model.blanks)), sorted(set(model.blanks) - set(given))
        said = [f"blanks= has {', '.join(extra)} and the model gives no scale for "
                f"{'it' if len(extra) == 1 else 'them'}"] if extra else []
        said += [f"the model has {', '.join(short)} and blanks= has no counts for "
                 f"{'it' if len(short) == 1 else 'them'}"] if short else []
        raise ValueError("; ".join(said) + ". Give each blank both, under one name")


def _rms(values: np.ndarray, width: np.ndarray) -> float:
    return float(np.sqrt(width @ np.broadcast_to(values, width.shape)**2 / width.sum()))


# -- the model that was asked for ----------------------------------------------

def _changed(model: ReductionModel, changes: Mapping[str, Any] | None) -> ReductionModel:
    """A copy of ``model`` with ``changes`` made, and nothing left of an earlier outcome."""
    data = model.model_dump()
    data["outcome"] = None
    for part in (*data["blanks"].values(), data["polynomial"], data["polarization"]):
        if part is not None:
            part.update(size=None, effect=None)
    if (tof := data["tof"]) is not None:
        rod = tof["vanadium"] or {}
        powder = tof["sample"] or {}
        for part in (tof["background"], tof["pulse"], rod.get("absorption"),
                     rod.get("multiple_scattering"), powder.get("absorption"),
                     powder.get("can_shading"), powder.get("multiple_scattering")):
            if part is not None:
                part.update(size=None, effect=None)
    for path, value in (changes or {}).items():
        if twice := [other for other in changes if other.startswith(path + ".")]:
            raise ValueError(f"changes= sets {path!r} and, inside it, {', '.join(twice)}: give one "
                             "or the other")
        at, name = data, path
        if path not in _paths(model) and not _BANK_PATH.fullmatch(path):
            raise ValueError(_no_path(path, model))
        if path.startswith("tof."):
            *parts, name = path.split(".")
            for part in parts:       # a part the model does not have yet starts empty
                key = int(part) if part.isdigit() else part
                if at.get(key) is None:
                    at[key] = {}
                at = at[key]
        elif path.startswith("blanks."):
            blank, _, name = path[len("blanks."):].rpartition(".")
            at = data["blanks"][blank]
        elif "." in path:
            part, _, name = path.partition(".")
            if data[part] is None:       # a part the model does not have yet
                data[part] = {}
            at = data[part]
        at[name] = value
    return ReductionModel.model_validate(data)


#: A bank's own numbers, for a bank the model does not name yet as well.
_BANK_PATH = re.compile(r"tof\.banks\.\d+\.(on|qmin|qmax|weight)")


def _paths(model: ReductionModel) -> list[str]:
    from ..schemas.reduction import (
        BackgroundCorrection,
        BankReduction,
        BlankCorrection,
        CanShading,
        PolarizationCorrection,
        PolynomialCorrection,
        PulseCorrection,
        SampleAbsorption,
        SampleCan,
        SampleCorrection,
        SampleMultiple,
        TOFReduction,
        VanadiumAbsorption,
        VanadiumCorrection,
        VanadiumMultiple,
    )

    def of(prefix, kind):
        return [f"{prefix}.{name}" for name in kind.model_fields if name not in ("size", "effect")]

    out = [name for name in ReductionModel.model_fields if name != "outcome"]
    out += of("polarization", PolarizationCorrection) + of("polynomial", PolynomialCorrection)
    for blank in model.blanks:
        out += of(f"blanks.{blank}", BlankCorrection)
    for prefix, kind in {"tof": TOFReduction, "tof.vanadium": VanadiumCorrection,
                         "tof.vanadium.absorption": VanadiumAbsorption,
                         "tof.vanadium.multiple_scattering": VanadiumMultiple,
                         "tof.background": BackgroundCorrection, "tof.pulse": PulseCorrection,
                         "tof.sample": SampleCorrection, "tof.sample.can": SampleCan,
                         "tof.sample.absorption": SampleAbsorption,
                         "tof.sample.can_shading": CanShading,
                         "tof.sample.multiple_scattering": SampleMultiple,
                         **{f"tof.banks.{n}": BankReduction
                            for n in (model.tof.banks if model.tof else ())}}.items():
        out += of(prefix, kind)
    return out


def _no_path(path: str, model: ReductionModel) -> str:
    paths = _paths(model)
    return (f"changes={{{path!r}: ...}}: a reduction has no {path!r} to change; "
            f"{did_you_mean(path, paths, n=1) or 'it has ' + ', '.join(paths)}")


def _refuse_missing(model: ReductionModel, axis: str) -> None:
    """One message for everything the reduction needs and was not told."""
    wants = []
    if model.composition is None:
        wants.append("composition, the atoms of each element, as {'Ce': 1, 'O': 2}")
    pol = model.polarization
    if model.wavelength is None and axis == "2θ":
        wants.append("wavelength in Å, to put 2θ on Q")
    elif model.wavelength is None and pol is not None and pol.on:
        wants.append("wavelength in Å, to know the angle the polarization depends on")
    if model.radiation == "xray":
        if pol is None:
            wants.append("polarization: PolarizationCorrection(fraction=0.5) for whole rings or "
                         "an unpolarised beam, PolarizationCorrection(on=False) where the "
                         "integration program has applied it")
        elif pol.on and pol.fraction is None:
            wants.append("polarization.fraction, 0.5 for whole rings of a detector or an "
                         "unpolarised beam")
    if model.qmin is None:
        wants.append("qmin in Å⁻¹, past the beam stop")
    if model.qmax is None:
        wants.append("qmax in Å⁻¹, the end of the useful counts")
    if model.polynomial.on and model.polynomial.r_poly is None:
        wants.append("polynomial.r_poly in Å: a little under the shortest bond for a fit in rietx, "
                     "which puts its model through the same polynomial; about 0.9 for a G(r) "
                     "another program will fit")
    if wants:
        raise ValueError("this reduction needs, and has no default for: " + "; ".join(wants))


# -- the counts ----------------------------------------------------------------

def _columns(data, name: str):
    """``(axis, x, counts, esds or None, which points count, which have no usable esd)``.

    A point is left out where a fit of the pattern would leave it out: in one of
    its excluded regions, or with an esd of 0 or less unless
    ``nonpositive_sigma="poisson"`` weighs it.  A column of esds that holds no
    positive one is no column.
    """
    if isinstance(data, QCounts):
        axis, x, y, regions = "Q", data.q, data.intensity, ()
    elif isinstance(data, PatternData):
        if data.axis == "tof":
            raise ValueError(f"{name} is a time-of-flight pattern. Every point of one mixes "
                             "wavelengths, and a pattern does not keep the edges of its bins. "
                             "Read the file with read_tof_counts and give the vanadium run and the "
                             "calibration")
        axis, x, y, regions = "2θ", data.two_theta, data.intensity, data.excluded_regions
    else:
        raise TypeError(f"{name} is a {type(data).__name__}; reduce_total_scattering takes the "
                        "PatternData that read_pattern returns, or a QCounts")
    x, y = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    good = _outside(x, regions)
    s = None if data.sigma is None else np.asarray(data.sigma, dtype=np.float64)
    if s is None or not (s > 0).any():
        return axis, x, y, None, good, np.zeros(len(x), dtype=bool)
    if isinstance(data, PatternData) and data.nonpositive_sigma == "poisson":
        s = data.sig()
    dark = ~(np.isfinite(s) & (s > 0))
    return axis, x, y, s, good & ~dark, dark


def _outside(x: np.ndarray, regions) -> np.ndarray:
    out = np.ones(len(x), dtype=bool)
    for lo, hi in regions:
        check_interval("an excluded region", lo, hi)       # an append reaches no validator
        out &= (x < lo) | (x > hi)
    return out


def _step(steps: np.ndarray) -> float:
    """A step of these: the second widest, so that one hole among them is not taken for it
    and the short steps of two scans merged into one are not either."""
    return float(np.sort(steps)[-2:][0]) if len(steps) else 0.0


def _missing(x: np.ndarray, kept: np.ndarray) -> np.ndarray:
    """How many points are missing between each two kept neighbours.

    A step is what the steps nearby are, on whichever side they are wider, so a
    scan that changes its step has no hole there.
    """
    steps, at = np.diff(x), np.flatnonzero(kept)
    out = np.zeros(max(len(at) - 1, 0), dtype=int)
    for i, (a, b) in enumerate(zip(at[:-1], at[1:], strict=True)):
        step = max(_step(steps[max(a - _NEARBY, 0):a]), _step(steps[b:b + _NEARBY]))
        out[i] = max(round((x[b] - x[a]) / step) - 1, 0) if step else 0
    return out


def level_and_polynomial(q, width, y, t, model: ReductionModel, blanks: list[str],
                         level: float | None = None) -> dict:
    """k, P(Q) and S(Q) of the module docstring, from y and t on the points ``q``; with
    ``level``, k is that and not worked out from the counts."""
    w = width
    above, below = (w * y) @ t, (w * y) @ y
    if not above > 0:
        raise ValueError("nothing is left of the sample's counts after the blanks: their "
                         f"weighted mean is {above / (w @ t):.3g}. The scale of "
                         f"{', '.join(blanks) or 'the sample'} is too large, or the counts are "
                         "not this composition's")
    level = float(above / below) if level is None else level
    f, terms, coefficients = q * (level * y - t), 0.0, np.zeros(0)
    taken = np.zeros_like(f)
    if model.polynomial.on:
        terms = model.polynomial.r_poly.value * (model.qmax.value - model.qmin.value) / np.pi
        if not 1 <= terms < len(f):
            raise ValueError(
                f"polynomial.r_poly={model.polynomial.r_poly.value:g} Å over qmin="
                f"{model.qmin.value:g} to qmax={model.qmax.value:g} Å⁻¹ makes {terms:.2g} terms "
                f"for {len(f)} points; it has to be 1 or more and fewer than the points. Raise "
                "or lower r_poly, or set polynomial.on False")
        taken, coefficients = PolynomialStep(
            q, model.qmin.value, model.qmax.value, terms).polynomial(f)
    return {"s": 1 + (f - taken) / q, "level": level, "terms": terms,
            "coefficients": coefficients, "polynomial": taken / q}


class _Counts:
    """The points of one set of counts that a reduction uses, sample and blanks alike."""

    def __init__(self, sample, model: ReductionModel, given: dict):
        self.axis, x, y, s, good, dark = _columns(sample, "sample")
        _refuse_missing(model, self.axis)
        if self.axis == "Q" and model.zero_shift.value != 0:
            raise ValueError(f"zero_shift={model.zero_shift.value:g} is in degrees of 2θ, and "
                             "these counts are against Q")
        _refuse_unmatched(model, given)
        q, lam = x, None if model.wavelength is None else model.wavelength.value
        if self.axis == "2θ":
            q = 4 * np.pi / lam * np.sin(np.radians(x - model.zero_shift.value) / 2)
        lo, hi = model.qmin.value, model.qmax.value
        used = self._between(q, lo, hi)
        inside = int(used.sum())
        self.dark = {"the sample": int((used & dark).sum())}
        used &= good & _outside(x, model.excluded_regions)
        columns = {name: self._on(name, given[name], x, used)
                   for name, blank in model.blanks.items() if blank.on}
        for name, (*_, usable, dark) in columns.items():
            self.dark[f"blanks[{name!r}]"] = int((used & dark).sum())
            used &= usable
        self.n_excluded = inside - int(used.sum())
        if used.sum() < 3:
            raise ValueError(f"qmin={lo:g}, qmax={hi:g} leave {int(used.sum())} points, with "
                             f"{self.n_excluded} left out; a reduction needs 3 or more"
                             + self._why())
        self.bridged = self._holes(x, q, used, model.gaps, lo, hi)
        self.q, self.width = q[used], np.gradient(q[used])
        self.y, self.var = y[used], None if s is None else s[used]**2
        self.sources = {"sample": _source(sample, s is not None)}
        self.sources |= {name: _source(given[name], _columns(given[name], name)[3] is not None)
                         for name in model.blanks}
        self.blanks = {name: yb[used] for name, (yb, *_) in columns.items()}
        self.blank_var = {name: None if sb is None else sb[used]**2
                          for name, (_, sb, *_) in columns.items()}
        for name, counts in {"sample": self.y, **self.blanks}.items():
            if not np.isfinite(counts).all():
                raise ValueError(f"{name} has counts that are not finite between qmin and qmax")
        self.no_esds = [name for name, source in self.sources.items() if not source.has_esds
                        and (name == "sample" or name in columns)]
        if lam is not None and self.q[-1] * lam / (4 * np.pi) <= 1:
            self.cos2 = np.cos(2 * np.arcsin(self.q * lam / (4 * np.pi)))**2
        elif lam is not None:
            raise ValueError(f"qmax={hi:g} Å⁻¹ is past 4π/λ = {4 * np.pi / lam:.4g}, the most a "
                             f"wavelength of {lam:g} Å reaches")
        self.mean, self.ratio = _form(model, self.q)

    def _between(self, q, lo, hi) -> np.ndarray:
        if not 0 < lo < hi:
            raise ValueError(f"qmin={lo:g} and qmax={hi:g}: need 0 < qmin < qmax in Å⁻¹")
        if lo < q[0] - (q[1] - q[0]) or hi > q[-1] + (q[-1] - q[-2]):
            raise ValueError(f"qmin={lo:g} and qmax={hi:g} Å⁻¹ ask for more than was counted: the "
                             f"sample runs from {q[0]:.5g} to {q[-1]:.5g} Å⁻¹")
        return (q >= lo * (1 - 1e-9)) & (q <= hi * (1 + 1e-9))

    def _holes(self, x, q, used, rule, lo, hi) -> list[tuple[float, float]]:
        at, steps = np.flatnonzero(used), np.diff(q)
        for name, asked, i in ("qmin", lo, at[0]), ("qmax", hi, at[-1]):
            step = max(_step(steps[max(i - _NEARBY, 0):i]), _step(steps[i:i + _NEARBY]))
            if abs(q[i] - asked) >= MISSING_IN_A_ROW * step * (1 + 1e-9):
                raise ValueError(f"{name}={asked:g} Å⁻¹, and the counts there are missing or left "
                                 f"out: the nearest point used is at {q[i]:.5g}. Set {name} there"
                                 + self._why())
        missing = _missing(x, used)
        found = [(float(q[at[i]]), float(q[at[i + 1]]), int(missing[i]))
                 for i in np.flatnonzero(missing)]
        long = [hole for hole in found if hole[2] >= MISSING_IN_A_ROW]
        if long and rule == "refuse":
            said = ", ".join(f"{n} between {a:.4g} and {b:.4g}" for a, b, n in long[:3])
            raise ValueError(
                f"points are missing from the counts or left out, in Å⁻¹: {said}"
                f"{', …' * (len(long) > 3)}. "
                "G(r) is a sum over Q, so a hole puts ripples in all of it. Narrow qmin and qmax "
                "to leave it out, or set gaps='bridge' to join the points on either side by a "
                "straight line" + self._why())
        return [(a, b) for a, b, _ in found]

    def _why(self) -> str:
        """What a refusal adds where points went for want of an esd."""
        lost = " and ".join(f"{n} points of {name}" for name, n in self.dark.items() if n)
        return lost and (f". {lost} were left out because their esd is 0, less or not a number. If "
                         "they are good counts that came to 0, set nonpositive_sigma='poisson' "
                         "on that pattern, or give them esds")

    def _on(self, name, data, x, used):
        """``(counts, esds, usable, dark)`` of one blank on every point of the sample.

        Only the points ``used`` have to be there, and hold for a use."""
        axis, xb, yb, sb, good, dark = _columns(data, f"blanks[{name!r}]")
        if axis != self.axis:
            raise ValueError(f"the sample is against {self.axis} and blanks[{name!r}] against "
                             f"{axis}; reduce both from the same axis")
        near = np.clip(np.searchsorted(xb, x), 1, len(xb) - 1)
        near -= x - xb[near - 1] < xb[near] - x
        steps = np.diff(x)
        off = used & (np.abs(xb[near] - x) > _SAME_POINT * np.minimum(
            np.r_[steps[0], steps], np.r_[steps, steps[-1]]))
        if off.any():
            raise ValueError(
                f"blanks[{name!r}] has no point where the sample has one, at {self.axis} = "
                f"{x[off][0]:.5g} and {int(off.sum()) - 1} more of {int(used.sum())}. A blank "
                "drawn between its own points has esds that are too small, so integrate both on "
                "one grid")
        return yb[near], None if sb is None else sb[near], good[near], dark[near]

    def sizes(self, model: ReductionModel, made: dict) -> ReductionModel:
        """``model`` with the size and the effect of each part that is on filled in."""
        def without(**off) -> float:
            other = self.reduce(model.model_copy(update=off))["s"]
            return _rms(made["s"] - other, self.width)

        def sized(part, term, **off):
            return part.model_copy(update={"size": _rms(term, self.width) if part.on else None,
                                           "effect": without(**off) if part.on else None})

        def off(part):
            return part.model_copy(update={"on": False})

        filled = {"blanks": {
            name: sized(blank, made["level"] * made["blanks"].get(name, 0.0),
                        blanks={**model.blanks, name: off(blank)})
            for name, blank in model.blanks.items()}}
        if model.polarization is not None:
            filled["polarization"] = sized(
                model.polarization, made["level"] * made["polarization"],
                polarization=off(model.polarization))
        filled["polynomial"] = sized(model.polynomial, made["polynomial"],
                                     polynomial=off(model.polynomial))
        return model.model_copy(update=filled)

    # -- one pass ------------------------------------------------------
    def reduce(self, model: ReductionModel) -> dict:
        """S(Q) and the terms that made it, for one set of numbers."""
        gone = {name: blank.scale.value * self.blanks[name] for name, blank in model.blanks.items()
                if blank.on}
        net = self.y - sum(gone.values())
        pol = model.polarization
        factor = 1.0
        if pol is not None and pol.on:
            factor = pol.fraction.value + (1 - pol.fraction.value) * self.cos2
            if np.min(factor) < 1e-9:       # cos²90° is not 0 in floating point
                raise ValueError(f"polarization.fraction={pol.fraction.value:g} leaves no counts "
                                 "at 2θ = 90°, which is inside the range")
        norm = factor * self.mean**2
        out = level_and_polynomial(self.q, self.width, net / norm, self.ratio, model, list(gone))
        return out | {"norm": norm,
                "polarization": net / self.mean**2 * (1 / factor - 1),
                "blanks": {name: counts / norm for name, counts in gone.items()},
                "variance": None if self.no_esds else self.var + sum(
                    model.blanks[name].scale.value**2 * self.blank_var[name] for name in gone)}

    @staticmethod
    def scale_is(made: dict) -> str:
        return "arbitrary"

    def sigma(self, made: dict) -> tuple[list[float] | None, list[Diagnostic]]:
        if made["variance"] is not None:
            return (made["level"] * np.sqrt(made["variance"]) / made["norm"]).tolist(), []
        lack = [f"the {'sample' if name == 'sample' else name + ' blank'}" for name in self.no_esds]
        return None, [Diagnostic(
            level="info", code="PDF_SIGMA_ABSENT", where=list(self.no_esds),
            message=f"This S(Q) carries no esds, because the counts of {' and '.join(lack)} came "
                    "with none. None are guessed: an average over a detector is not a count, so "
                    "its square root is not its esd. For counts as a step scan records them, "
                    "give their square root as the pattern's sigma.")]

    def outcome(self, model: ReductionModel, made: dict) -> ReductionOutcome:
        def computed(value):
            return ReductionNumber(value=value, origin="computed")
        return ReductionOutcome(
            level=computed(made["level"]), terms=computed(made["terms"]),
            coefficients=made["coefficients"].tolist(), n_points=len(self.q),
            n_excluded=self.n_excluded, bridged=self.bridged, sample=self.sources["sample"],
            blanks={name: self.sources[name] for name in model.blanks})


def _source(data, has_esds: bool) -> ReductionSource:
    from ..history.store import fingerprint
    x, y = (data.q if isinstance(data, QCounts) else data.two_theta), data.intensity
    return ReductionSource(
        file=data.metadata.get("source_file"), fingerprint=fingerprint(x, y), n_points=len(x),
        has_esds=has_esds,
        file_wavelength=data.metadata.get("wavelength"))


def _form(model: ReductionModel, q: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """⟨f⟩ and ⟨f²⟩/⟨f⟩² at each Q."""
    names, amounts = zip(*model.composition.items(), strict=True)
    share = np.array(amounts, dtype=np.float64) / sum(amounts)
    try:
        if model.radiation == "neutron":
            from ..crystallography.neutron import b_coh
            f = np.array([np.full(len(q), b_coh(name)) for name in names])
        else:
            from ..crystallography.scattering import f0
            f = np.array([f0(name, q / (4 * np.pi)) for name in names])
    except (KeyError, ValueError) as exc:
        raise ValueError(f"composition={model.composition}: {exc.args[0]}") from None
    mean = share @ f
    if np.abs(mean).min() < 1e-6 * np.abs(f).max():
        raise ValueError(f"the scattering lengths of {model.composition} average to zero, and "
                         "S(Q) is divided by that average squared; a null-scattering "
                         "composition has no S(Q) in this normalisation")
    return mean, share @ f**2 / mean**2
