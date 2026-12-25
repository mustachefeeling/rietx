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

**The powder in its can**, where the model has a ``tof.sample``.  With f the share of
the beam's height the powder fills, G = A_c,sc/A_c,c and N·σ_s of the vanadium below,

    y = {net/φ − m·f·(M_sc − G·M_c)/(N·σ_s)} / A_s,sc,   k_can → k_can·(1 − f + f·G)

A_s,sc is what gets out of the powder's own scattering, A_c,sc of the can's with the
powder in it and A_c,c of the empty can's.  M_sc and M_c are the multiple scattering of
the two; with the shading off, G is 1 for the can's counts and k_can for M_c.  How much
powder there is follows from its mass, or is tuned: S(Q) then has the integral its density
calls for.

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
from typing import NamedTuple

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
    SampleOutcome,
    TOFOutcome,
    _Part,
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

def _inside(x, y, ux, uy, radius):
    """How much of the ray from a point along (ux, uy) lies inside a circle about the axis."""
    along = x * ux + y * uy
    half = np.sqrt(np.maximum(along**2 + radius**2 - x**2 - y**2, 0.0))
    return np.maximum(-along + half, 0.0) - np.maximum(-along - half, 0.0)


def layer_transmission(mus, radii, layer: int, two_theta_deg: float) -> np.ndarray:
    """Mean of exp(−ΣμL) over the cross-section of one of several layers about one axis, L
    the path in plus the path out through each.

    ``mus`` (cm⁻¹) has a row for each layer from the axis outwards, over any number of
    wavelengths, and ``radii`` (cm) is where each ends.  The beam is wider than the layers and
    even across them, and the detector is in the plane across their axis.  Points are
    Gauss-Legendre in the radius and even in the angle.

    With a powder in a can the two layers give A_s,sc and A_c,sc of Paalman, H. H. & Pings,
    C. J. (1962), J. Appl. Phys. 33, 2635-2639, and with nothing in the can A_c,c.  The mean is
    written here from the definition, not from their quadrature.
    """
    node, weight = np.polynomial.legendre.leggauss(32)
    inner = radii[layer - 1] if layer else 0.0
    r = inner + 0.5 * (radii[layer] - inner) * (node + 1)
    phi = (np.arange(96) + 0.5) * 2 * np.pi / 96
    x, y = np.outer(r, np.cos(phi)), np.outer(r, np.sin(phi))
    angle = math.radians(two_theta_deg)
    within = [_inside(x, y, -1.0, 0.0, radius)
              + _inside(x, y, math.cos(angle), math.sin(angle), radius) for radius in radii]
    paths = [within[0], *(b - a for a, b in zip(within, within[1:], strict=False))]
    share = np.repeat((weight * r)[:, None], 96, axis=1)
    share /= share.sum()
    return np.array([float((share * np.exp(-sum(m * path for m, path in zip(
        one, paths, strict=True)))).sum()) for one in np.atleast_2d(np.asarray(mus).T)])


def rod_transmission(mu, radius: float, two_theta_deg: float) -> np.ndarray:
    """:func:`layer_transmission` of a rod with nothing around it, ``mu`` an array."""
    return layer_transmission([np.atleast_1d(mu)], [radius], 0, two_theta_deg)


def layer_collision(mus, radii, height: float, layer: int) -> np.ndarray:
    """The chance that a neutron set off anywhere in one layer, in any direction, meets a
    nucleus of each layer next: a row for each wavelength, a column for each layer.

    ``mus`` and ``radii`` as in :func:`layer_transmission`, ``height`` in cm.  For one layer
    it is the δ of Blech, I. A. & Averbach, B. L. (1965), Phys. Rev. 137, A1113-A1116, but
    for σ_s/σ_t.
    """
    node, weight = np.polynomial.legendre.leggauss(16)
    inner = radii[layer - 1] if layer else 0.0
    r = inner + 0.5 * (radii[layer] - inner) * (node + 1)
    r_share = weight * (node + 1) / 2 if not layer else weight * r / (weight * r).sum()
    z, z_share = 0.5 * height * node, weight / 2
    phi = (np.arange(48) + 0.5) * 2 * np.pi / 48
    # cos of the angle to the axis, on (0, 1): the layers are the same both ways up
    cos, cos_share = 0.5 * (node + 1), weight / 2
    end = np.outer(0.5 * height - z, 1 / cos)
    # where the ray leaves each stretch of one layer, in the order it meets them
    x, ux = r[:, None], np.cos(phi)
    half = [np.sqrt(np.maximum((x * ux)**2 + radius**2 - x**2, 0.0)) for radius in radii]
    order = [(i, np.maximum(-x * ux - half[i - 1], 0.0)) for i in range(layer, 0, -1)]
    order += [(i, np.maximum(-x * ux + half[i], 0.0)) for i in range(len(radii))]
    out = np.zeros((np.shape(mus)[1], len(radii)))
    stops = [np.minimum(side[:, :, None, None] / np.sqrt(1 - cos**2), end) for _, side in order]
    for row, one in zip(out, np.asarray(mus).T, strict=True):
        left, depth, before = 1.0, 0.0, 0.0
        for (i, _), stop in zip(order, stops, strict=True):
            depth, before = depth + one[i] * (stop - before), stop
            now = float(np.einsum("i,k,l,ijkl->", r_share, z_share, cos_share,
                                  np.exp(-depth)) / 48)
            row[i], left = row[i] + (left - now), now
    return out


def rod_collision(mu, radius: float, height: float) -> np.ndarray:
    """:func:`layer_collision` of a rod with nothing around it, ``mu`` an array."""
    return layer_collision([np.atleast_1d(mu)], [radius], height, 0)[:, 0]


def _matter(composition: tuple) -> tuple[float, float]:
    """``(mass in g/mol, σ_s in barn)`` of the average atom."""
    from ..crystallography.neutron import properties
    from ..optimize.qpa import atomic_weight
    total = sum(amount for _, amount in composition)
    mass = sum(amount * atomic_weight(name) for name, amount in composition) / total
    return mass, sum(amount * (properties(name)["xs_coh_barn"] + properties(name)["xs_inc_barn"])
                     for name, amount in composition) / total


def _attenuation(composition: tuple, atoms: float, lam) -> np.ndarray:
    """μ in cm⁻¹ at each wavelength, for ``atoms`` per Å³."""
    from ..crystallography.neutron import total_cross_section_neutron
    total = sum(amount for _, amount in composition)
    return np.array([atoms * sum(amount * total_cross_section_neutron(name, float(one))
                                 for name, amount in composition) / total for one in lam])


#: Angles a neutron can leave at, for the mean over direction of how much gets out.  Against
#: 90 of them the mean is within 6e-5 up to a μ·radius of 10 and 2e-4 at 20.
_AROUND = range(15, 180, 30)
#: Chebyshev points in λ, and in the packing: what is interpolated is smooth in both.
_POINTS = 12
#: The same for a powder whose μ·radius can pass ``_STRONG``.
_POINTS_STRONG = 28
_STRONG = 5.0
#: The largest μ·radius of a powder that is worked out.  Next to nothing gets out of more.
MOST_ABSORBING = 20.0
#: The least packing a tuning looks for, as a share of the most.
_LEAST_TUNED = 1 / 64


def _chebyshev(low: float, high: float, points: int = _POINTS) -> np.ndarray:
    return 0.5 * (low + high) + 0.5 * (high - low) * np.cos(
        np.pi * (np.arange(points) + 0.5) / points)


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
    mass, scatter = _matter(composition)
    atoms = density * packing / mass * _ATOMS       # per Å³, so barn times this is 1/cm
    radius, height = radius_mm / 10, height_mm / 10
    lam = _chebyshev(shortest, longest)
    mu = _attenuation(composition, atoms, lam)
    absorbed = rod_transmission(mu, radius, two_theta)
    around = np.mean([rod_transmission(mu, radius, angle) for angle in _AROUND], axis=0)
    again = atoms * scatter / mu * rod_collision(mu, radius, height)

    def curve(values):
        return np.polynomial.Chebyshev.fit(lam, values, 11, domain=[shortest, longest])

    return curve(np.log(absorbed)), curve(around * again / (1 - again)), curve(mu * radius)


# -- the powder in its can -------------------------------------------------------

class _Specimen(NamedTuple):
    """What a powder and its can are, in cm and atoms per Å³ of solid."""

    powder: tuple
    can: tuple
    solid: float
    metal: float
    inner: float
    outer: float
    filled: float       # how much of the beam's height the powder fills
    height: float       # the beam's
    top: float = 1.0    # the packing at which its μ·radius is all that is worked out, up to 1


@lru_cache(maxsize=64)
def _in_can(what: _Specimen, two_theta: float, shortest: float, longest: float) -> np.ndarray:
    """``ln A_s,sc, ln G, M_sc, M_c, μr`` of a powder in its can, each as a Chebyshev series in
    the packing up to ``what.top`` and in λ between two wavelengths.

    G = A_c,sc/A_c,c is the share of the empty can's scattering that still arrives with the
    powder in it.  M = F·P(1 − P)⁻¹·Ā is the multiple scattering, in the units of N·σ_s
    (atoms per Å³, cm² and barn).  F holds N·σ_s of powder and can.  P_ij is the chance that a
    neutron set off in layer i scatters next in layer j.  Ā is as in :func:`_rod`, whose
    Ā·δ/(1 − δ) this is with one layer.  M_c is the empty can's own.

    Reference: Paalman, H. H. & Pings, C. J. (1962), J. Appl. Phys. 33, 2635-2639, for the
    factors; Blech, I. A. & Averbach, B. L. (1965), Phys. Rev. 137, A1113-A1116, for the
    series, here with a matrix for its ratio.
    """
    radii = [what.inner, what.outer]
    strongest = what.inner * _attenuation(what.powder, what.solid * what.top, [longest])[0]
    points = _POINTS if strongest <= _STRONG else _POINTS_STRONG
    lam = _chebyshev(shortest, longest, points)
    can = _attenuation(what.can, what.metal, lam)
    scatter = _matter(what.powder)[1], _matter(what.can)[1]

    def around(mus, layer):
        return np.mean([layer_transmission(mus, radii, layer, angle) for angle in _AROUND], axis=0)

    bare = [0 * can, can]
    alone = layer_transmission(bare, radii, 1, two_theta)
    again = scatter[1] * what.metal / can * layer_collision(bare, radii, what.height, 1)[:, 1]
    own = _scatterers(what) * around(bare, 1) * again / (1 - again)
    table = []
    for packing in _chebyshev(0.0, what.top, points):
        powder = _attenuation(what.powder, what.solid * packing, lam)
        full = [powder, can]
        ours, shaded = (layer_transmission(full, radii, layer, two_theta) for layer in (0, 1))
        meets = np.array([scatter[0] * what.solid * packing / powder,
                          scatter[1] * what.metal / can]).T
        chance = np.stack([meets * layer_collision(full, radii, what.filled, layer)
                           for layer in (0, 1)], axis=1)
        out = np.array([around(full, layer) for layer in (0, 1)]).T
        first = np.array([_scatterers(what, packing), _scatterers(what)])
        both = [first @ p @ np.linalg.inv(np.eye(2) - p) @ a
                for p, a in zip(chance, out, strict=True)]
        table.append([np.log(ours), np.log(shaded / alone), both, own, powder * what.inner])
    chebyshev = np.polynomial.chebyshev
    unit = _chebyshev(-1.0, 1.0, points)
    rows = chebyshev.chebfit(unit, np.reshape(table, (points, -1)), points - 1)
    rows = rows.reshape(points, 5, points)
    return np.array([chebyshev.chebfit(unit, rows[:, k].T, points - 1) for k in range(5)])


def _at(series: np.ndarray, share: float, lam, shortest: float, longest: float) -> np.ndarray:
    """What :func:`_in_can` tabulates, at one packing as a share of ``what.top`` and any
    wavelengths: a row for each."""
    chebyshev = np.polynomial.chebyshev
    in_lam = np.array([chebyshev.chebval(2 * share - 1, one.T) for one in series])
    return chebyshev.chebval((2 * np.asarray(lam) - shortest - longest) / (longest - shortest),
                             in_lam.T)


def _scatterers(what: _Specimen, packing: float | None = None) -> float:
    """N·σ_s of the powder at a packing, or of the can: atoms per Å³ of solid, cm² and barn."""
    if packing is None:
        return _matter(what.can)[1] * what.metal * np.pi * (what.outer**2 - what.inner**2)
    return _matter(what.powder)[1] * what.solid * packing * np.pi * what.inner**2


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


def _specimen(model: ReductionModel, longest: float | None = None) -> _Specimen:
    """The powder and the can of a model that has a ``tof.sample`` with nothing missing, for
    wavelengths up to ``longest``."""
    sample, can = model.tof.sample, model.tof.sample.can
    powder, metal = (tuple(sorted(one.items())) for one in (model.composition, can.composition))
    height = model.tof.vanadium.height_mm.value / 10
    filled, solid = sample.fill_height_mm, sample.density.value / _matter(powder)[0] * _ATOMS
    inner, top = can.inner_radius_mm.value / 10, 1.0
    if longest is not None:
        top = min(1.0, MOST_ABSORBING / (inner * float(_attenuation(powder, solid, [longest])[0])))
    return _Specimen(
        powder, metal, solid, can.density.value / _matter(metal)[0] * _ATOMS, inner,
        can.outer_radius_mm.value / 10, height if filled is None else min(filled.value / 10, height),
        height, top)


def _of_vanadium(model: ReductionModel) -> float:
    """N·σ_s of the vanadium rod, as :func:`_scatterers` has the powder's."""
    rod = model.tof.vanadium
    mass, scatter = _matter(tuple(sorted(rod.composition.items())))
    return scatter * rod.density.value * rod.packing.value / mass * _ATOMS * np.pi * (
        rod.radius_mm.value / 10)**2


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
        self.longest = float(self.lam[self.used].max())
        self.weight = np.where(self.used, asked.weight.value * 4 * (self.q - self.low)
                               * (self.high - self.q) / span**2, 0.0)

    def _rates(self, d):
        a0, a1, b0, b1 = self.pulse
        return np.array([tof_alpha(d, a0, a1), tof_beta(d, b0, b1)])

    def beam(self, model: ReductionModel) -> dict:
        """φ, the beam times the detectors, as the vanadium gives it."""
        tof, rod, used = model.tof, model.tof.vanadium, self.used
        empty = tof.background.scale.value if tof.background.on else 0.0
        nothing = np.zeros(len(self.q))
        base = self.counts.get("the background", nothing)
        base_var = self.var.get("the background", nothing)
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
        return {"flux": flux, "noise": noise, "chi2": chi2, "clipped": int((~kept).sum()), "ends": ends,
                "mu_r": tuple(float(v) for v in mu_r(np.array(ends))),
                "multiple": tuple(float(v) for v in again(np.array(ends)) / single)}

    def reduce(self, model: ReductionModel, beam: dict, packing: float | None = None) -> dict:
        """y, its variance and the weight of each bin, for one set of numbers.

        ``beam`` is this bank's own from :meth:`beam`, and ``packing`` the powder's, where the
        model has a ``tof.sample``.
        """
        tof, used, flux = model.tof, self.used, beam["flux"]
        empty = tof.background.scale.value if tof.background.on else 0.0
        nothing = np.zeros(len(self.q))
        base = self.counts.get("the background", nothing)
        base_var = self.var.get("the background", nothing)
        blanks = {f"blanks[{name!r}]": blank.scale.value
                  for name, blank in model.blanks.items() if blank.on}
        kept, more = {}, 0.0
        if packing is not None:
            kept = self._powder(model, packing, *beam["ends"])
            if (can := f"blanks[{tof.sample.can.blank!r}]") in blanks and tof.sample.can_shading.on:
                # above the powder the can stands as it does empty
                filled = kept["filled"]
                blanks[can] = blanks[can] * (1 - filled + filled * kept["shading"])
            more = kept["more"]
        left = empty * (1 - sum(blanks.values()))      # each blank takes its own share off
        net = self.counts["the sample"] - left * base - sum(
            scale * self.counts[name] for name, scale in blanks.items())
        var = self.var["the sample"] + left**2 * base_var + sum(
            scale**2 * self.var[name] for name, scale in blanks.items())
        y, var = net / flux, var / flux**2
        weight = self.weight * flux * self.per_q / beam["noise"]
        if packing is not None and tof.sample.multiple_scattering.on:
            y = y - more
        if packing is not None and tof.sample.absorption.on:
            y, var = y / kept["out"], var / kept["out"]**2
            weight = weight * kept["out"]
        return beam | {"y": np.where(used, y, 0.0), "var": np.where(used, var, 0.0),
                       "weight": weight, "powder": kept.get("ends")}

    def _powder(self, model: ReductionModel, packing: float, *ends) -> dict:
        """What the powder and its can do in this bank, on its bins; 1 and 0 where it is not used."""
        sample, what = model.tof.sample, _specimen(model, self.longest)
        series, share = _in_can(what, self.source.two_theta_bank_deg, *ends), packing / what.top
        out, shading = np.ones(len(self.q)), np.ones(len(self.q))
        more, filled = np.zeros(len(self.q)), what.filled / what.height
        log_out, log_shading, both, own, _ = _at(series, share, self.lam[self.used], *ends)
        out[self.used], shading[self.used] = np.exp(log_out), np.exp(log_shading)
        # in φ's units, which are the vanadium's N·σ_s
        strength = sample.multiple_scattering.strength.value * filled / _of_vanadium(model)
        if _can_goes(model):
            # its own went with it: all that arrives, or the share the caller's scale took off
            both = both - own * (np.exp(log_shading) if sample.can_shading.on
                                 else model.blanks[sample.can.blank].scale.value)
        more[self.used] = strength * both
        log_out, log_shading, both, _, mu_r = _at(series, share, np.array(ends), *ends)
        said = {"sample_mu_r": mu_r, "sample_transmission": np.exp(log_out),
                "can_shading": np.exp(log_shading),
                "sample_multiple_ratio": both / (_scatterers(what, packing) * np.exp(log_out))}
        return {"out": out, "shading": shading, "more": more, "filled": filled,
                "ends": {name: tuple(float(v) for v in pair) for name, pair in said.items()}}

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
    wants += _missing_sample(model)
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


def _missing_sample(model: ReductionModel) -> list[str]:
    sample, rod, wants = model.tof.sample, model.tof.vanadium, []
    if sample is None:
        return wants
    if sample.density is None:
        wants.append("tof.sample.density, of the crystal in g/cm³")
    if sample.can is None:
        wants.append("tof.sample.can: SampleCan(blank=..., inner_radius_mm=..., "
                     "outer_radius_mm=..., composition=...)")
    else:
        for name, what in {"inner_radius_mm": "in mm", "outer_radius_mm": "in mm",
                           "composition": "the metal, as {'V': 1}"}.items():
            if getattr(sample.can, name) is None:
                wants.append(f"tof.sample.can.{name}, {what}")
    if sample.amount == "weighed":
        if sample.mass_g is None:
            wants.append("tof.sample.mass_g, the powder in the can in g, or amount='unknown'")
        if sample.fill_height_mm is None:
            wants.append("tof.sample.fill_height_mm, how much of the beam's height the mass fills, "
                         "in mm, or amount='unknown'")
        if rod is not None and rod.height_mm.origin == "default":
            wants.append("tof.vanadium.height_mm, the beam's height in mm: how much powder the beam "
                         "meets beside the vanadium depends on it")
    elif sample.packing is None and _by_amount(model) and (lack := _nothing_to_tune_with(model)):
        wants.append(f"tof.sample.packing, because {lack} and tuning it to the level at high Q "
                     "would count what that left behind as powder")
    return wants


def _nothing_to_tune_with(model: ReductionModel) -> str:
    """Why the packing cannot be tuned in this model, or nothing."""
    can = model.tof.sample.can
    if can is not None and not _can_goes(model):
        return "no run of the empty can is subtracted"
    if (empty := model.tof.background) is not None and not (empty.on and empty.scale.value):
        return "the empty instrument is not subtracted"
    for name, blank in model.blanks.items():
        if not (blank.on and blank.scale.value):
            return f"blanks.{name} is not subtracted"
    return ""


def _can_goes(model: ReductionModel) -> bool:
    blank = model.blanks.get(model.tof.sample.can.blank)
    return blank is not None and blank.on and blank.scale.value > 0


def _by_amount(model: ReductionModel) -> bool:
    """Whether S(Q) stands over what the amount of powder scatters, and not over a fitted level:
    where that was weighed, or a part of ``tof.sample`` is on."""
    sample = model.tof.sample
    return sample is not None and (sample.amount == "weighed" or any(
        part.on for part in (sample.absorption, sample.can_shading, sample.multiple_scattering)))


def _adjusted(part, at: str) -> list[str]:
    """The numbers of a part that were adjusted to a result, by their names."""
    out = []
    for name, value in part:
        if isinstance(value, ReductionNumber):
            out += [f"{at}.{name} is {value.origin}"] if value.origin in ("tuned", "refined") else []
        elif isinstance(value, _Part):
            out += _adjusted(value, f"{at}.{name}")
    return out


def _not_absolute(model: ReductionModel) -> list[str]:
    """What keeps an S(Q) of a model with a ``tof.sample`` from a scale of its own."""
    tof, sample, rod = model.tof, model.tof.sample, model.tof.vanadium
    out = [] if sample.amount == "weighed" else ["the amount of powder is not known"]
    out += [] if _can_goes(model) else ["no run of the empty can is subtracted"]
    out += [f"blanks.{name} is off" for name, blank in model.blanks.items()
            if not blank.on and name != sample.can.blank]
    # the runs are over their exposures, so a scale that is not 1 says that one of those is wrong
    scales = {f"blanks.{name}": blank for name, blank in model.blanks.items()}
    out += [f"{name}.scale is {part.scale.value:g}, not 1" for name, part in {
        **scales, "tof.background": tof.background}.items() if part.on and part.scale.value != 1]
    parts = {"tof.background": tof.background, "tof.sample.absorption": sample.absorption,
             "tof.sample.can_shading": sample.can_shading,
             "tof.sample.multiple_scattering": sample.multiple_scattering,
             "tof.vanadium.absorption": rod.absorption,
             "tof.vanadium.multiple_scattering": rod.multiple_scattering}
    out += [f"{name} is off" for name, part in parts.items() if not part.on]
    out += [f"{name}.strength is {part.strength.value:g}, not 1" for name, part in parts.items()
            if part.on and getattr(part, "strength", None) and part.strength.value != 1]
    if sample.amount != "weighed":
        return out
    return out + [one for name, part in {**scales, "tof.background": tof.background,
                                         "tof.vanadium": rod, "tof.sample": sample}.items()
                  for one in _adjusted(part, name)]


def _not_corrected(model: ReductionModel) -> list[str]:
    sample = model.tof.sample
    done = [] if sample is None else [sample.absorption.on, sample.multiple_scattering.on,
                                      sample.can_shading.on and _can_goes(model)]
    return [what for i, what in enumerate(NOT_CORRECTED) if not (done[i:i + 1] or [False])[0]]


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
        self.expected = self._expected(model)

    def _expected(self, model: ReductionModel):
        """``(all the powder scatters per ⟨b⟩², what ∫Q²·y dQ comes to)`` on the scale of its
        amount: both 1/sr, the second with the −2π²ρ₀ that its density calls for.

        Reference: Krogh-Moe, J. (1956), Acta Cryst. 9, 951-953; Norman, N. (1957), Acta
        Cryst. 10, 370-373.
        """
        if model.tof.sample is None:
            return None
        what = _specimen(model)
        # b is in fm and σ in barn, 100 fm²
        level = 100 * _matter(what.powder)[1] / (4 * np.pi * self.mean**2)
        return level, float(self.width @ (self.q**2 * level)) - 2 * np.pi**2 * what.solid

    def _per_atom(self, model: ReductionModel, packing: float) -> float:
        """What turns y into the powder's scattering per atom over ⟨b⟩²."""
        what = _specimen(model)
        atoms = _scatterers(what, packing) / _matter(what.powder)[1] * what.filled / what.height
        return 100 * _of_vanadium(model) / (4 * np.pi * atoms)

    def _covered(self, has: np.ndarray) -> None:
        """Refuse a grid with points at which no bank counts."""
        if not has.all():
            bare = self.q[~has]
            raise ValueError(f"no bank counts at Q = {bare[0]:.4g} Å⁻¹ and {len(bare) - 1} more of "
                             f"{len(self.q)} points: {self._reach()}. Narrow qmin and qmax, or "
                             "widen a bank")

    def _tuned(self, model: ReductionModel, beams: dict, everywhere: bool) -> float:
        """The packing with which the powder's scattering has the integral its density calls for."""
        from scipy.optimize import brentq, minimize_scalar

        def over(packing):
            y, has = (self._merged(model, beams, packing)[name] for name in ("y", "has"))
            if everywhere:
                self._covered(has)
            weight, expected = self.width * self.q**2, self.expected[1]
            if not has.all():       # nor is what scatters evenly expected where no bank counts
                expected = expected - float(weight[~has] @ self.expected[0][~has])
            return self._per_atom(model, packing) * float(weight[has] @ y) / expected - 1

        top = self._top(model)
        tried = top * 2.0**np.arange(round(math.log2(_LEAST_TUNED)), 1)
        found = np.array([over(packing) for packing in tried])
        turns = len(where := np.flatnonzero((found[:-1] > 0) != (found[1:] > 0)))
        if (found > 0).all() and 0 < (low := int(found.argmin())) < len(tried) - 1:
            # it falls and then rises, and may go below between two of those tried
            lowest = minimize_scalar(over, bounds=(tried[low - 1], tried[low + 1]), method="bounded")
            turns = 2 if lowest.fun < 0 else 0
        if turns != 1:
            if turns:
                why = (f"{turns} packings between {tried[0]:.2g} and {top:.2g} give the integral "
                       "its density calls for, because this powder absorbs so much that more of it "
                       "scatters less. Give the packing")
            elif found[-1] > 0:
                why = (f"with the can packed {'solid' if top == 1 else f'to {top:.2g}'}, the powder "
                       f"still has {1 + found[-1]:.3g} times the scattering its density allows. The "
                       "radii, the density, the fill height, the vanadium or an exposure is wrong, or "
                       "a blank's scale is too small")
            else:
                why = (f"even a packing of {tried[0]:.2g} is too much for these counts. The scale of a "
                       "blank is too large, or the exposures are wrong. If neither is, give the "
                       "packing")
            raise ValueError(f"tof.sample.packing cannot be tuned: {why}")
        return float(brentq(over, tried[where[0]], tried[where[0] + 1], rtol=1e-10, xtol=1e-12))

    def _top(self, model: ReductionModel) -> float:
        """The largest packing at which the powder's μ·radius is one that is worked out."""
        return min(_specimen(model, bank.longest).top for bank in self.banks)

    def _refuse_black(self, model: ReductionModel, packing: float) -> None:
        if packing > (top := self._top(model)):
            longest = max(bank.longest for bank in self.banks)
            raise ValueError(
                f"tof.sample: at a packing of {packing:.3g} the powder's μ·radius is "
                f"{MOST_ABSORBING * packing / top:.3g} at {longest:.3g} Å, and next to nothing gets out "
                f"of it. Absorption is worked out up to {MOST_ABSORBING:g}. Leave the long wavelengths "
                "out with a larger tof.banks[n].qmin, or measure less powder in a thinner can")

    def _merged(self, model: ReductionModel, beams: dict, packing: float | None) -> dict:
        """y on ``self.q``, over ⟨b⟩²."""
        made = {bank.number: bank.reduce(model, beams[bank.number], packing) for bank in self.banks}
        parts = {bank.number: bank.on_grid(made[bank.number], self.grid) for bank in self.banks}
        top, weight, var = (sum(part[i] for part in parts.values()) for i in range(3))
        has = weight > 0
        norm = self.mean[has]**2
        return {"y": top[has] / weight[has] / norm, "variance": var[has] / weight[has]**2,
                "norm": norm, "banks": made, "parts": parts, "has": has}

    @staticmethod
    def _refuse_resonant(model: ReductionModel) -> None:
        from ..crystallography.neutron import is_resonant_absorber, total_cross_section_neutron
        for what, names in {"composition": model.composition,
                            "tof.vanadium.composition": model.tof.vanadium.composition,
                            **({} if model.tof.sample is None else {"tof.sample.can.composition":
                               model.tof.sample.can.composition})}.items():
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

    def reduce(self, model: ReductionModel, everywhere: bool = True,
               packing: float | None = None, own_level: bool | None = None) -> dict:
        """y, S(Q) and what they came from on ``self.q``; without ``everywhere``, on those of
        its points a bank counts at, which ``has`` says.  ``packing`` holds a powder's there.

        ``own_level``: S(Q) is y over what the packing says scatters, and not over the level
        fitted to y.  Left out, :func:`_by_amount` says.  The fitted level is
        <y>/<y²>, which the Bragg peaks of a crystal pull down.  A polynomial takes that up, and
        without one S(Q) would end below 1."""
        from .pdf_reduction import level_and_polynomial
        beams, sample = {bank.number: bank.beam(model) for bank in self.banks}, model.tof.sample
        if own_level is None:
            own_level = _by_amount(model)
        if own_level and packing is None:
            packing = sample._solid_share()
            if packing is None:
                packing = self._tuned(model, beams, everywhere)
        if packing is not None:
            self._refuse_black(model, packing)
        out = self._merged(model, beams, packing)
        has = out["has"]
        if everywhere:
            self._covered(has)
        level, ratio = None, self.ratio
        if own_level:
            level, ratio = self._per_atom(model, packing), self.expected[0]
        return out | level_and_polynomial(
            self.q[has], self.width[has], out["y"], ratio[has], model,
            [*model.blanks, "the background"], level) | {
                "packing": packing, "ratio": ratio, "own_level": own_level,
                "absolute": sample is not None and not _not_absolute(model),
                "can_goes": sample is None or _can_goes(model)}

    @staticmethod
    def scale_is(made: dict) -> str:
        return "absolute" if made["absolute"] else "arbitrary"

    def sigma(self, made: dict):
        from ..schemas.common import Diagnostic
        found = [] if made["can_goes"] else [Diagnostic(
            level="warning", code="PDF_CAN_NOT_SUBTRACTED", where=["tof.sample.can.blank"],
            message="No run of the empty can is subtracted, so what the can scatters is still in "
                    "this S(Q), its Bragg peaks with it. A polynomial takes off only what varies "
                    "slowly with Q.",
            suggestion="Give the run of the empty can in blanks, name it in tof.sample.can.blank, "
                       "and reduce again")]
        return (made["level"] * np.sqrt(made["variance"]) / made["norm"]).tolist(), found

    def sizes(self, model: ReductionModel, made: dict) -> ReductionModel:
        """``model`` with the size and the effect of each part that is on filled in."""
        from .pdf_reduction import _rms

        sample = model.tof.sample
        tuned = made["packing"] is not None and sample._solid_share() is None

        def compared(part, runs, changed, everywhere=True):
            """``part`` with what it did, given these runs and this model without it."""
            try:
                held = again = runs.reduce(changed, everywhere, made["packing"], made["own_level"])
            except ValueError:      # nothing is left of the counts
                held, again = runs._merged(changed, {bank.number: bank.beam(changed) for bank in
                                                     runs.banks}, made["packing"]), None
            if ((tuned or _by_amount(changed) != made["own_level"])
                    and changed.polynomial.on == model.polynomial.on):
                tunes = tuned and _by_amount(changed)
                try:        # a tuned packing would have come out otherwise, and so would the level
                    again = None if tunes and _nothing_to_tune_with(changed) else runs.reduce(
                        changed, everywhere)
                except ValueError:      # or no packing would have done
                    again = None
            has = held["has"]
            return part.model_copy(update={
                "size": _rms(made["level"] * (made["y"][has] - held["y"]), self.width[has]),
                "effect": None if again is None else _rms(made["s"][has] - again["s"],
                                                          self.width[has])})

        def sized(part, **without):
            if not part.on:
                return part.model_copy(update={"size": None, "effect": None})
            return compared(part, self, model.model_copy(update=without))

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
            pulse = compared(pulse, self._unshifted(model), model, everywhere=False)
        else:
            pulse = pulse.model_copy(update={"size": None, "effect": None})
        background = sized(model.tof.background, **in_tof(background=off(model.tof.background)))
        if sample is not None:
            sample = sample.model_copy(update={name: sized(part, **in_tof(
                sample=sample.model_copy(update={name: off(part)}))) for name, part in {
                    "absorption": sample.absorption, "can_shading": sample.can_shading,
                    "multiple_scattering": sample.multiple_scattering}.items()})
        tof = model.tof.model_copy(update={"vanadium": rod, "pulse": pulse,
                                           "background": background, "sample": sample})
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
            s = 1 + y - (made["ratio"] + made["polynomial"])[has]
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
                pulse_shift=float(np.abs(bank.shift).max()) if model.tof.pulse.on else None,
                **(one["powder"] or {}))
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
                not_corrected=_not_corrected(model), sample=self._of_powder(model, made)))

    def _of_powder(self, model: ReductionModel, made: dict) -> SampleOutcome | None:
        sample = model.tof.sample
        if sample is None:
            return None
        origin = "computed" if sample.amount == "weighed" else (
            "tuned" if sample.packing is None else sample.packing.origin)
        packing = made["packing"]
        whole = None if packing is None or origin == "tuned" else float(
            self._per_atom(model, packing) * ((self.width * self.q**2) @ made["y"]) / self.expected[1])
        assumed = [] if sample.beam_width_mm is not None else [
            "the beam is wider than the can and the vanadium rod: tof.sample.beam_width_mm was not "
            "given"]
        if sample.fill_height_mm is None:
            assumed.append(f"the powder fills the beam's {model.tof.vanadium.height_mm.value:g} mm: "
                           "tof.sample.fill_height_mm was not given")
        elif sample.fill_height_mm.value > model.tof.vanadium.height_mm.value:
            assumed.append(f"the powder fills the beam's {model.tof.vanadium.height_mm.value:g} mm, "
                           f"and the rest of its {sample.fill_height_mm.value:g} mm is outside it")
        if model.tof.vanadium.height_mm.origin == "default":
            assumed.append(f"the beam is {model.tof.vanadium.height_mm.value:g} mm high: "
                           "tof.vanadium.height_mm was not given")
        return SampleOutcome(
            packing=None if packing is None else ReductionNumber(value=packing, origin=origin),
            normalisation=whole,
            not_absolute=_not_absolute(model), assumed=assumed)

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
