"""Time-of-flight neutron counts to S(Q): what comes before the polynomial route.

Every run's counts are first divided by the width of their bins and by the run's
exposure.  With s the sample, B the empty instrument, C each blank and V the
vanadium, in one bank and one bin,

    net = s − k_B·B − Σ k_c·(C − k_B·B),    φ = (V − k_B·B) / [σ_s·(A + m·M)]
    y = net/φ

φ, the beam times the detectors, is replaced by a smooth curve in ln λ.  A is
the mean of exp(−μL) over the vanadium rod and M the neutrons it scattered more
than once, per σ_s; m is the caller's ``strength``.  y is the sample's scattering
on an arbitrary scale, so :mod:`rietx.model.pdf_reduction` takes it from there.

**Edges.**  A bin's edges go to Q through the bank's calibration, less the lag
1/β(d) − 1/α(d) of a pulse's mean behind its nominal time where that is on.

**Merging.**  The banks are put on one even grid by overlap: with o_ij the part of
time bin i that lies in grid bin j, and Δ_i the bin's own width in Q,

    y_j = Σ w_i y_i o_ij / W_j,   W_j = Σ w_i o_ij,   var_j = Σ w_i² σ_i² o_ij Δ_i / W_j²

Neighbours on the grid share noise.  var_j is not the variance of y_j: it is the
one that gives a sum over many grid points, taken as independent, the variance it
has.  G(r) is such a sum while r is small against π over the bin's width.

w_i is φ's smooth curve in counts per unit of Q, times the caller's weight and
4(Q − q0)(q1 − Q)/(q1 − q0)², which is 0 at both of the bank's limits.  A bank so
begins and ends without a step.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from functools import lru_cache

import numpy as np

from ..optimize import lapack
from ..schemas.instrument import Instrument, TOFSource
from ..schemas.pdf import BankSQ, TOFCounts
from ..schemas.reduction import (
    BankOutcome,
    BankOverlap,
    BankReduction,
    ReductionModel,
    ReductionNumber,
    ReductionOutcome,
    ReductionSource,
    TOFOutcome,
)
from .profiles.tof import tof_alpha, tof_beta

#: Avogadro's number in atoms per mol, times 1e-24 cm³ per Å³.
_ATOMS = 0.602214076
#: µs/Å per metre of flight path at sin θ = 1: 2·m_n/h from the CODATA constants.  The
#: form is Larson & Von Dreele's (2004, GSAS Technical Manual p. 141), who print 505.632.
DIFC_PER_METRE = 505.5568
#: Points of the merged S(Q) to a bin, at qmax and where the bins are narrowest there.
POINTS_PER_BIN = 2
#: What :class:`~rietx.schemas.reduction.TOFOutcome` says is left in S(Q).
NOT_CORRECTED = ["the sample's own absorption", "the sample's multiple scattering",
                 "what the sample and its can shade of each other", "recoil"]


# -- the vanadium rod ------------------------------------------------------------

def _to_rim(x, y, ux, uy, radius):
    """How far a point inside a circle is from its rim, along (ux, uy)."""
    along = x * ux + y * uy
    return -along + np.sqrt(np.maximum(along**2 + radius**2 - x**2 - y**2, 0.0))


def rod_transmission(mu, radius: float, two_theta_deg: float) -> np.ndarray:
    """Mean of exp(−μL) over a rod's cross-section, L the path in plus the path out.

    ``mu`` (cm⁻¹, an array) and ``radius`` (cm).  The rod stands across a beam wider
    than itself and the detector is in the plane across its axis.  Points are Gauss-Legendre in
    the radius and even in the angle.

    Reference: Paalman, H. H. & Pings, C. J. (1962), J. Appl. Phys. 33, 2635-2639,
    whose A_s,s this is for a sample with no cell.
    """
    node, weight = np.polynomial.legendre.leggauss(32)
    r = 0.5 * radius * (node + 1)
    phi = (np.arange(96) + 0.5) * 2 * np.pi / 96
    x, y = np.outer(r, np.cos(phi)), np.outer(r, np.sin(phi))
    angle = math.radians(two_theta_deg)
    path = (_to_rim(x, y, -1.0, 0.0, radius)
            + _to_rim(x, y, math.cos(angle), math.sin(angle), radius))
    share = np.repeat((weight * r)[:, None], 96, axis=1)
    share /= share.sum()
    return np.array([float((share * np.exp(-m * path)).sum()) for m in np.atleast_1d(mu)])


def rod_collision(mu, radius: float, height: float) -> np.ndarray:
    """The chance that a neutron set off anywhere in a rod, in any direction, meets a
    nucleus before it leaves: 1 − mean of exp(−μL), over the rod and the sphere.

    ``mu`` in cm⁻¹, ``radius`` and ``height`` in cm.  It is the δ of Blech, I. A. &
    Averbach, B. L. (1965), Phys. Rev. 137, A1113-A1116, but for σ_s/σ_t.
    """
    node, weight = np.polynomial.legendre.leggauss(16)
    r, r_share = 0.5 * radius * (node + 1), weight * (node + 1) / 2
    z, z_share = 0.5 * height * node, weight / 2
    phi = (np.arange(48) + 0.5) * 2 * np.pi / 48
    # cos of the angle to the axis, on (0, 1): the rod is the same both ways up
    cos, cos_share = 0.5 * (node + 1), weight / 2
    side = _to_rim(r[:, None], 0.0, np.cos(phi), np.sin(phi), radius)
    end = np.outer(0.5 * height - z, 1 / cos)
    path = np.minimum(side[:, :, None, None] / np.sqrt(1 - cos**2), end)
    return np.array([1 - float(np.einsum("i,k,l,ijkl->", r_share, z_share, cos_share,
                                         np.exp(-m * path)) / 48) for m in np.atleast_1d(mu)])


@lru_cache(maxsize=64)
def _rod(composition: tuple, density: float, packing: float, radius_mm: float,
         height_mm: float, two_theta: float, shortest: float, longest: float):
    """``(ln A, M, μR)`` as smooth functions of λ between two wavelengths.

    M = Ā·δ/(1 − δ), δ the chance of one more scattering and Ā the mean of A over
    the angles a neutron can leave at: the second and later orders leave the rod
    much as the first does, averaged over direction, for they come from all of it.

    Reference: Blech, I. A. & Averbach, B. L. (1965), Phys. Rev. 137, A1113-A1116, for
    the geometric series in δ.
    """
    from ..crystallography.neutron import properties, total_cross_section_neutron
    from ..optimize.qpa import atomic_weight
    total = sum(amount for _, amount in composition)
    mass = sum(amount * atomic_weight(name) for name, amount in composition) / total
    atoms = density * packing / mass * _ATOMS       # per Å³, so barn times this is 1/cm
    radius, height = radius_mm / 10, height_mm / 10
    # Chebyshev points: what is interpolated is smooth in λ
    lam = 0.5 * (shortest + longest) + 0.5 * (longest - shortest) * np.cos(
        np.pi * (np.arange(12) + 0.5) / 12)
    mu = np.array([atoms * sum(amount * total_cross_section_neutron(name, float(one))
                               for name, amount in composition) / total for one in lam])
    scatter = sum(amount * (properties(name)["xs_coh_barn"] + properties(name)["xs_inc_barn"])
                  for name, amount in composition) / total
    absorbed = rod_transmission(mu, radius, two_theta)
    around = np.mean([rod_transmission(mu, radius, angle) for angle in range(15, 180, 30)], axis=0)
    again = atoms * scatter / mu * rod_collision(mu, radius, height)

    def curve(values):
        return np.polynomial.Chebyshev.fit(lam, values, 11, domain=[shortest, longest])

    return curve(np.log(absorbed)), curve(around * again / (1 - again)), curve(mu * radius)


def _smooth(x: np.ndarray, counts: np.ndarray, shape: np.ndarray, noise: np.ndarray,
            floor: np.ndarray, knots: int, clip: float):
    """``(curve, bins kept, reduced χ²)`` of counts = shape·exp(spline(x)).

    ``noise`` is each bin's variance over its counts, ``floor`` the part of its
    variance that is not its own.  A bin's variance is taken from the curve and
    not from its own count, since that would favour the low ones.
    """
    from scipy.interpolate import BSpline
    inner = np.linspace(x.min(), x.max(), knots + 1)
    step = inner[1] - inner[0]
    grid = np.r_[inner[0] - step * np.arange(3, 0, -1), inner, inner[-1] + step * np.arange(1, 4)]
    design = BSpline.design_matrix(np.clip(x, inner[0], inner[-1]), grid, 3).toarray()
    where = np.clip(np.searchsorted(inner, x, side="right") - 1, 0, knots - 1)
    left = np.bincount(where, counts, minlength=knots)
    if (bare := np.flatnonzero((left <= 0) & (np.bincount(where, minlength=knots) > 0))).size:
        raise ValueError(
            "nothing is left of the vanadium after the empty instrument between "
            f"{math.exp(inner[bare[0]]):.4g} and {math.exp(inner[bare[0] + 1]):.4g} Å. Is this the "
            "vanadium, and are the runs' exposures and tof.background.scale right?")
    start = np.log(np.maximum(counts / shape, 0.05 * counts.sum() / shape.sum()))
    keep = np.ones(len(x), dtype=bool)
    coefficients = lapack.lstsq(design, start, rcond=None)[0]
    for _ in range(20):
        for _ in range(50):
            curve = shape * np.exp(design @ coefficients)
            spread = np.sqrt(noise * curve + floor)
            weighted = (curve / spread)[keep, None] * design[keep]
            move = lapack.lstsq(weighted, ((counts - curve) / spread)[keep], rcond=None)[0]
            coefficients = coefficients + np.clip(move, -1, 1)
            if np.abs(move).max() < 1e-9:
                break
        curve = shape * np.exp(design @ coefficients)
        off = (counts - curve) / np.sqrt(noise * curve + floor)
        middle = np.median(off[keep])
        robust = max(1.4826 * np.median(np.abs(off[keep] - middle)), 1.0)
        now = np.abs(off - middle) <= clip * robust
        if now.sum() < 2 * design.shape[1]:
            raise ValueError(f"{int((~now).sum())} of {len(x)} vanadium bins lie off any smooth "
                             "curve, so this run does not look like vanadium")
        if (now == keep).all():
            break
        keep = now
    chi2 = float((off[keep]**2).sum() / (keep.sum() - design.shape[1]))
    return curve / shape, keep, chi2


# -- one bank --------------------------------------------------------------------

def _overlap(edges: np.ndarray, height: np.ndarray, grid: np.ndarray) -> np.ndarray:
    """The integral of a curve flat within each bin over each interval of ``grid``."""
    total = np.r_[0.0, np.cumsum(height * np.diff(edges))]
    return np.diff(np.interp(grid, edges, total))


class _Bank:
    """One bank's runs, on edges in Q, ascending."""

    def __init__(self, number: int, runs: dict[str, TOFCounts], instrument: Instrument,
                 asked: BankReduction, model: ReductionModel):
        self.number, source = number, instrument.source
        edges = np.asarray(runs["the sample"].edges, dtype=np.float64)
        for name, run in runs.items():
            other = np.asarray(run.edges, dtype=np.float64)
            if len(other) != len(edges) or (np.abs(other - edges) > 1e-9 * edges).any():
                raise ValueError(f"bank {number} of {name} has other bins than the sample's. "
                                 "Histogram every run on the same edges")
        self.source = source
        profile = source.profile_tof
        self.pulse = [getattr(profile, name).value for name in ("alpha0", "alpha1",
                                                                "beta0", "beta1")]
        d = source.d_from_tof(edges)
        if not (d > 0).all():
            raise ValueError(f"bank {number}'s calibration puts flight time {edges[0]:g} µs at "
                             "no d-spacing. Is it this instrument's?")
        self.pulse_known = bool((self._rates(d) > 0).all())
        self.shift = np.zeros(len(edges))
        if model.tof.pulse.on:
            if not self.pulse_known:
                raise ValueError(
                    f"tof.pulse is on, and bank {number}'s calibration has no rise and decay "
                    "above 0 over its flight times: its file holds none, or holds those of "
                    "another profile function. Set tof.pulse.on False, or leave the bank out "
                    f"with tof.banks.{number}.on False")
            for _ in range(100):
                alpha, beta = self._rates(d)
                self.shift = 1 / beta - 1 / alpha
                now = source.d_from_tof(edges - self.shift)
                done = np.abs(now - d).max() < 1e-10
                d = now
                if done:
                    break
            else:
                raise ValueError(f"bank {number}'s pulse shift does not settle: its rise and "
                                 "decay do not belong with its DIFC")
        if not (np.diff(d) > 0).all():
            raise ValueError(f"bank {number}'s calibration does not give one d-spacing for each "
                             "flight time")
        self.edges = 2 * np.pi / d[::-1]
        self.width = np.diff(self.edges)
        self.q = 0.5 * (self.edges[1:] + self.edges[:-1])
        self.lam = 4 * np.pi * math.sin(math.radians(source.two_theta_bank_deg) / 2) / self.q
        dt = np.diff(edges)[::-1]
        self.per_q = dt / self.width
        self.counts, self.var = {}, {}
        for name, run in runs.items():
            scale = 1 / run.exposure
            if run.intensity_basis == "counts":
                scale = scale / dt
            self.counts[name] = np.asarray(run.intensity, dtype=np.float64)[::-1] * scale
            self.var[name] = (np.asarray(run.sigma, dtype=np.float64)[::-1] * scale)**2
        # a limit past the counts is their end: a bank is not used where it did not count
        first, last = float(self.edges[0]), float(self.edges[-1])
        self.low = first if asked.qmin is None else max(first, asked.qmin.value)
        self.high = last if asked.qmax is None else min(last, asked.qmax.value)
        if not self.low < self.high:
            raise ValueError(f"tof.banks.{number} runs from qmin={self.low:g} to qmax="
                             f"{self.high:g} Å⁻¹, and the bank counted from {first:.4g} to "
                             f"{last:.4g}")
        self.used = (self.q > self.low) & (self.q < self.high)
        if self.used.sum() < 4 * (model.tof.vanadium.knots + 3):
            raise ValueError(f"bank {number} has {int(self.used.sum())} bins between {self.low:.4g} "
                             f"and {self.high:.4g} Å⁻¹, too few for its vanadium's "
                             f"{model.tof.vanadium.knots} knots. It counted from "
                             f"{self.edges[0]:.4g} to {self.edges[-1]:.4g}")
        for name in runs:
            esd = self.var[name][self.used]
            if dark := int((~(np.isfinite(esd) & (esd > 0))).sum()):
                raise ValueError(
                    f"bank {number} of {name} has {dark} bins between {self.low:.4g} and "
                    f"{self.high:.4g} Å⁻¹ whose esd is 0, less or not a number. Narrow "
                    f"tof.banks.{number}.qmin and .qmax to leave them out, or give them esds")
        span = self.high - self.low
        self.weight = np.where(self.used, asked.weight.value * 4 * (self.q - self.low)
                               * (self.high - self.q) / span**2, 0.0)

    def _rates(self, d):
        a0, a1, b0, b1 = self.pulse
        return np.array([tof_alpha(d, a0, a1), tof_beta(d, b0, b1)])

    def reduce(self, model: ReductionModel) -> dict:
        """y, its variance and the weight of each bin, for one set of numbers."""
        tof, rod, used = model.tof, model.tof.vanadium, self.used
        empty = tof.background.scale.value if tof.background.on else 0.0
        nothing = np.zeros(len(self.q))
        base = self.counts.get("the background", nothing)
        base_var = self.var.get("the background", nothing)
        blanks = {f"blanks[{name!r}]": blank.scale.value
                  for name, blank in model.blanks.items() if blank.on}
        left = empty * (1 - sum(blanks.values()))      # each blank takes its own share off
        net = self.counts["the sample"] - left * base - sum(
            scale * self.counts[name] for name, scale in blanks.items())
        var = self.var["the sample"] + left**2 * base_var + sum(
            scale**2 * self.var[name] for name, scale in blanks.items())
        lam = self.lam[used]
        ends = float(lam.min()), float(lam.max())
        absorbed, again, mu_r = _rod(
            tuple(sorted(rod.composition.items())), rod.density.value, rod.packing.value,
            rod.radius_mm.value, rod.height_mm.value, self.source.two_theta_bank_deg, *ends)
        shape = np.exp(absorbed(lam)) if rod.absorption.on else np.ones(len(lam))
        single = np.exp(absorbed(np.array(ends)))
        if rod.multiple_scattering.on:
            shape = shape + rod.multiple_scattering.strength.value * again(lam)
        vanadium, vanadium_var = self.counts["the vanadium"], self.var["the vanadium"]
        # a program that scaled its counts scaled their variance twice
        noise = np.median((vanadium_var / np.maximum(vanadium, 1e-300))[used & (vanadium > 0)]
                          * self.per_q[used & (vanadium > 0)] * self.width[used & (vanadium > 0)])
        per_bin = noise / (self.per_q * self.width)[used]
        try:
            curve, kept, chi2 = _smooth(
                np.log(lam), (vanadium - empty * base)[used], shape, per_bin,
                per_bin * empty * np.abs(base[used]) + empty**2 * base_var[used],
                rod.knots, rod.clip)
        except ValueError as exc:
            raise ValueError(f"bank {self.number}: {exc}") from None
        flux = np.ones(len(self.q))
        flux[used] = curve
        return {"y": np.where(used, net / flux, 0.0), "var": np.where(used, var / flux**2, 0.0),
                "weight": self.weight * flux * self.per_q / noise,
                "chi2": chi2, "clipped": int((~kept).sum()), "ends": ends,
                "mu_r": tuple(float(v) for v in mu_r(np.array(ends))),
                "multiple": tuple(float(v) for v in again(np.array(ends)) / single)}

    def on_grid(self, made: dict, grid: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(Σ w y o, Σ w o, Σ w² σ² o Δ)`` over each interval of ``grid``."""
        w = made["weight"]
        return (_overlap(self.edges, w * made["y"], grid), _overlap(self.edges, w, grid),
                _overlap(self.edges, w**2 * made["var"] * self.width, grid))


# -- the reduction ---------------------------------------------------------------

def _refuse_missing_tof(model: ReductionModel, vanadium, background, calibration) -> None:
    """One message for what a time-of-flight reduction needs and was not told."""
    wants, tof = [], model.tof
    if model.composition is None:
        wants.append("composition, the atoms of each element, as {'Ce': 1, 'O': 2}")
    if vanadium is None:
        wants.append("vanadium=, the vanadium run: without it nothing says how the beam and the "
                     "detectors change with wavelength")
    if tof.vanadium is None or tof.vanadium.radius_mm is None:
        wants.append("tof.vanadium.radius_mm, the radius of the vanadium rod in mm")
    if tof.background is None:
        wants.append("tof.background: BackgroundCorrection() with background= the run with "
                     "nothing in the beam, or BackgroundCorrection(on=False)")
    elif tof.background.on and background is None:
        wants.append("background=, the run with nothing in the beam, or tof.background.on False")
    if tof.pulse is None:
        wants.append("tof.pulse: PulseCorrection(on=True) where the calibration's DIFC and pulse "
                     "shape were refined together, PulseCorrection(on=False) where they were not "
                     "or nobody knows")
    if calibration is None:
        wants.append("calibration=, an Instrument for each bank, as read_gsas_tof_iparm returns")
    if model.qmin is None:
        wants.append("qmin in Å⁻¹")
    if model.qmax is None:
        wants.append("qmax in Å⁻¹, the end of the useful counts")
    if model.polynomial.on and model.polynomial.r_poly is None:
        wants.append("polynomial.r_poly in Å, a little under the shortest bond")
    if wants:
        raise ValueError("this reduction needs, and has no default for: " + "; ".join(wants))


class TOFRuns:
    """The runs of a time-of-flight reduction; ``pdf_reduction._Counts`` for a white beam."""

    def __init__(self, sample, model: ReductionModel, blanks: dict, vanadium, background,
                 calibration):
        if model.tof is None:
            raise ValueError("the sample is time-of-flight banks and the model has no tof. Give it "
                             "tof=TOFReduction(...), which says what they need")
        _refuse_missing_tof(model, vanadium, background, calibration)
        self._refuse_resonant(model)
        runs = {"the sample": sample, **{f"blanks[{name!r}]": run for name, run in blanks.items()},
                "the vanadium": vanadium}
        if background is not None:
            runs["the background"] = background
        for name, run in runs.items():
            if not isinstance(run, Mapping) or not all(
                    isinstance(one, TOFCounts) for one in run.values()):
                raise TypeError(f"{name} is not a dict of bank number to TOFCounts, as "
                                "read_tof_counts returns. Time-of-flight runs are reduced with "
                                "their bin edges, bank by bank")
        self.runs, self.calibration = runs, calibration
        if unknown := sorted(set(model.tof.banks) - set(sample)):
            raise ValueError(f"tof.banks names {unknown} and the sample has {sorted(sample)}")
        used = [n for n in sorted(sample) if model.tof.banks.get(n, BankReduction()).on]
        if not used:
            raise ValueError("every bank is off, so there is nothing to reduce")
        off = {f"blanks[{name!r}]" for name, blank in model.blanks.items() if not blank.on}
        off |= set() if model.tof.background.on else {"the background"}
        self.on = on = {name: run for name, run in runs.items() if name not in off}
        for name, held in {**on, "calibration=": calibration}.items():
            if lack := [n for n in used if n not in held]:
                raise ValueError(f"{name} has nothing for bank{'s' * (len(lack) > 1)} "
                                 f"{', '.join(map(str, lack))}. Give it, or leave the bank out with "
                                 f"tof.banks.{lack[0]}.on False")
        for n in used:
            source = getattr(calibration[n], "source", None)
            if not isinstance(source, TOFSource):
                raise TypeError(f"calibration[{n}] is not a time-of-flight Instrument")
        self.banks = [_Bank(n, {name: run[n] for name, run in on.items()}, calibration[n],
                            model.tof.banks.get(n, BankReduction()), model) for n in used]
        lo, hi = model.qmin.value, model.qmax.value
        if not 0 < lo < hi:
            raise ValueError(f"qmin={lo:g} and qmax={hi:g}: need 0 < qmin < qmax in Å⁻¹")
        if model.tof.q_step is not None:
            self.q_step = model.tof.q_step
        else:
            at = [bank.width[np.argmin(np.abs(bank.q - hi))] for bank in self.banks
                  if bank.low < hi <= bank.high]
            if not at:
                raise ValueError(f"qmax={hi:g} Å⁻¹: " + self._reach())
            self.q_step = ReductionNumber(value=float(min(at)) / POINTS_PER_BIN, unit="A^-1", origin="computed")
        step = self.q_step.value
        self.q = lo + step * np.arange(int((hi - lo) / step + 1e-6) + 1)
        if len(self.q) < 3:
            raise ValueError(f"tof.q_step={step:g} Å⁻¹ puts {len(self.q)} points between qmin and "
                             "qmax; a reduction needs 3 or more")
        self.grid = np.r_[self.q - step / 2, self.q[-1] + step / 2]
        self.width = np.gradient(self.q)
        from .pdf_reduction import _form
        self.mean, self.ratio = _form(model, self.q)

    @staticmethod
    def _refuse_resonant(model: ReductionModel) -> None:
        from ..crystallography.neutron import is_resonant_absorber, total_cross_section_neutron
        for what, names in {"composition": model.composition,
                            "tof.vanadium.composition": model.tof.vanadium.composition}.items():
            try:
                bad = [name for name in names if is_resonant_absorber(name)]
                for name in names:
                    total_cross_section_neutron(name, 1.8)
            except (KeyError, ValueError) as exc:
                raise ValueError(f"{what}={names}: {exc.args[0]}") from None
            if bad:
                raise ValueError(f"{what} has {', '.join(bad)}, whose scattering length changes "
                                 "with wavelength near a resonance. Flight times span many "
                                 "wavelengths, so there is no one value to divide by")

    def _reach(self) -> str:
        return "; ".join(f"bank {b.number} is used from {b.low:.4g} to {b.high:.4g} Å⁻¹"
                         for b in self.banks)

    def reduce(self, model: ReductionModel, everywhere: bool = True) -> dict:
        """y, S(Q) and what they came from on ``self.q``; without ``everywhere``, on those of
        its points a bank counts at, which ``has`` says."""
        from .pdf_reduction import level_and_polynomial
        made = {bank.number: bank.reduce(model) for bank in self.banks}
        parts = {bank.number: bank.on_grid(made[bank.number], self.grid) for bank in self.banks}
        top, weight, var = (sum(part[i] for part in parts.values()) for i in range(3))
        has = weight > 0
        if everywhere and not has.all():
            bare = self.q[~has]
            raise ValueError(f"no bank counts at Q = {bare[0]:.4g} Å⁻¹ and {len(bare) - 1} more of "
                             f"{len(self.q)} points: {self._reach()}. Narrow qmin and qmax, or "
                             "widen a bank")
        norm = self.mean[has]**2
        y = top[has] / weight[has] / norm
        out = level_and_polynomial(self.q[has], self.width[has], y, self.ratio[has], model,
                                   [*model.blanks, "the background"])
        return out | {"y": y, "variance": var[has] / weight[has]**2, "norm": norm, "banks": made,
                      "parts": parts, "has": has}

    def sigma(self, made: dict):
        return (made["level"] * np.sqrt(made["variance"]) / made["norm"]).tolist(), []

    def sizes(self, model: ReductionModel, made: dict) -> ReductionModel:
        """``model`` with the size and the effect of each part that is on filled in."""
        from .pdf_reduction import _rms

        def sized(part, **without):
            if not part.on:
                return part.model_copy(update={"size": None, "effect": None})
            other = self.reduce(model.model_copy(update=without))
            return part.model_copy(update={
                "size": _rms(made["level"] * (made["y"] - other["y"]), self.width),
                "effect": _rms(made["s"] - other["s"], self.width)})

        def off(part):
            return part.model_copy(update={"on": False})

        def in_tof(**change):
            return {"tof": model.tof.model_copy(update=change)}

        rod = model.tof.vanadium
        blanks = {name: sized(blank, blanks={**model.blanks, name: off(blank)})
                  for name, blank in model.blanks.items()}
        polynomial = sized(model.polynomial, polynomial=off(model.polynomial))
        if model.polynomial.on:
            polynomial = polynomial.model_copy(update={"size": _rms(made["polynomial"], self.width)})
        rod = rod.model_copy(update={
            "absorption": sized(rod.absorption, **in_tof(
                vanadium=rod.model_copy(update={"absorption": off(rod.absorption)}))),
            "multiple_scattering": sized(rod.multiple_scattering, **in_tof(vanadium=rod.model_copy(
                update={"multiple_scattering": off(rod.multiple_scattering)})))})
        pulse = model.tof.pulse
        if pulse.on:
            # a bank ends elsewhere without it, so the two are compared where both count
            other = self._unshifted(model).reduce(model, everywhere=False)
            has = other["has"]
            pulse = pulse.model_copy(update={
                "size": _rms(made["level"] * (made["y"][has] - other["y"]), self.width[has]),
                "effect": _rms(made["s"][has] - other["s"], self.width[has])})
        else:
            pulse = pulse.model_copy(update={"size": None, "effect": None})
        background = sized(model.tof.background, **in_tof(background=off(model.tof.background)))
        tof = model.tof.model_copy(update={"vanadium": rod, "pulse": pulse,
                                           "background": background})
        return model.model_copy(update={"blanks": blanks, "polynomial": polynomial, "tof": tof})

    def _unshifted(self, model: ReductionModel) -> TOFRuns:
        """These runs with the pulse left out, on this grid."""
        import copy
        quiet = model.model_copy(update={"tof": model.tof.model_copy(update={
            "pulse": model.tof.pulse.model_copy(update={"on": False})})})
        out = copy.copy(self)
        out.banks = [_Bank(bank.number, {name: run[bank.number] for name, run in self.on.items()},
                           self.calibration[bank.number], BankReduction(
                               qmin=bank.low, qmax=bank.high, weight=quiet.tof.banks.get(
                                   bank.number, BankReduction()).weight), quiet)
                     for bank in self.banks]
        return out

    def curves(self, made: dict) -> dict[int, BankSQ]:
        """Each bank's own S(Q), with the merged level and polynomial."""
        out = {}
        for number, (top, weight, var) in made["parts"].items():
            has = weight > 0
            y = made["level"] * top[has] / weight[has] / (self.mean**2)[has]
            s = 1 + y - (self.ratio + made["polynomial"])[has]
            sigma = made["level"] * np.sqrt(var[has]) / weight[has] / (self.mean**2)[has]
            if has.sum() > 1:
                out[number] = BankSQ(q=self.q[has].tolist(), values=s.tolist(), sigma=sigma.tolist())
        return out

    def outcome(self, model: ReductionModel, made: dict) -> ReductionOutcome:
        def computed(value):
            return ReductionNumber(value=value, origin="computed")
        banks = {}
        for bank in self.banks:
            one, source = made["banks"][bank.number], bank.source
            paths = source.l1_m, source.l2_m
            nominal = None if None in paths else DIFC_PER_METRE * sum(paths) * math.sin(
                math.radians(source.two_theta_bank_deg) / 2)
            banks[bank.number] = BankOutcome(
                qmin=bank.low, qmax=bank.high, n_bins=int(bank.used.sum()), mu_r=one["mu_r"],
                multiple_ratio=one["multiple"], n_clipped=one["clipped"],
                vanadium_chi2=one["chi2"],
                difc_ratio=None if not nominal else source.difc.value / nominal,
                pulse_known=bank.pulse_known,
                pulse_shift=float(np.abs(bank.shift).max()) if model.tof.pulse.on else None)
        named = {name: _source(run) for name, run in self.runs.items()}
        return ReductionOutcome(
            level=computed(made["level"]), terms=computed(made["terms"]),
            coefficients=made["coefficients"].tolist(), n_points=len(self.q), n_excluded=0,
            sample=named["the sample"],
            blanks={name: named[f"blanks[{name!r}]"] for name in model.blanks},
            tof=TOFOutcome(
                q_step=self.q_step, banks=banks, overlaps=self._overlaps(model, made),
                exposures={name: {n: float(one.exposure) for n, one in run.items()}
                           for name, run in self.runs.items()},
                vanadium=named["the vanadium"], background=named.get("the background"),
                not_corrected=list(NOT_CORRECTED)))

    def _overlaps(self, model: ReductionModel, made: dict) -> list[BankOverlap]:
        out = []
        for i, a in enumerate(self.banks):
            for b in self.banks[i + 1:]:
                # whole bins alone: one a limit cuts through is not used, and would count as 0
                lo = max(*(bank.edges[:-1][bank.used][0] for bank in (a, b)), self.q[0])
                hi = min(*(bank.edges[1:][bank.used][-1] for bank in (a, b)), self.q[-1])
                near = [bank.width[(bank.q > lo) & (bank.q < hi)].max(initial=0)
                        for bank in (a, b)]
                if min(near) == 0 or hi - lo < 10 * max(near):
                    continue
                # wide enough that two of these share little noise
                grid = np.linspace(lo, hi, max(int((hi - lo) / (5 * max(near))), 2) + 1)
                (ya, va), (yb, vb) = (self._plain(bank, made, grid) for bank in (a, b))
                has = (va > 0) & (vb > 0)
                share = 1 / (va + vb)[has]
                ratio = float((share * ya[has]).sum() / (share * yb[has]).sum())
                chi2 = float(((ya - ratio * yb)[has]**2 / (va + ratio**2 * vb)[has]).sum()
                             / max(has.sum() - 1, 1))
                out.append(BankOverlap(first=a.number, second=b.number, qmin=float(lo),
                                       qmax=float(hi), ratio=ratio, chi2=chi2))
        return out

    @staticmethod
    def _plain(bank: _Bank, made: dict, grid: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """A bank's mean over each interval, every bin weighing its width, and its variance."""
        one, size = made["banks"][bank.number], np.diff(grid)
        return (_overlap(bank.edges, one["y"], grid) / size,
                _overlap(bank.edges, one["var"] * bank.width, grid) / size**2)


def _source(run: Mapping[int, TOFCounts]) -> ReductionSource:
    from ..history.store import fingerprint
    edges = np.concatenate([np.asarray(run[n].edges) for n in sorted(run)])
    counts = np.concatenate([np.asarray(run[n].intensity) for n in sorted(run)])
    first = run[min(run)]
    return ReductionSource(file=first.metadata.get("source_file"),
                           fingerprint=fingerprint(edges, counts), n_points=len(counts),
                           has_esds=True)
