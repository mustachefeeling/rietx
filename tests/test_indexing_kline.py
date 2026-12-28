"""WP-1418 M-8, K3a: a real λ on a declared line, its score, its fit and its esd.

Synthetic Pnma (5.74 × 7.70 × 5.54 Å), CW neutrons at λ 2.41 Å over 10-140°,
peak esd 0.02°, match radius 0.12°: the caller's explicit arguments here, since
the module has no defaults for them.

Interpretation, written before the runs:

* Planted 0.26, ten peaks: λ comes back within 6e-4 with ¼ printed beside it
  more than 10 esd away.  Fails if λ is drawn to the grid or the esd is wide.
* Planted ¼: ¼ lies within 2 esd, and over 200 noise draws the pulls have mean
  0 ± 0.15 and width 1 ± 0.1.  Fails if the esd is not the scatter.
* A cell off by 3 esd: the positions-only esd misses the truth by far and the
  one with the cell's covariance covers it.  Over 200 drawn cells the pulls
  have width 1 with the covariance and several without it.
* Two free directions: both λ and their correlation come back.
* Planted ½, where satellites meet: no distance is given, and χ² at ½ is about
  one per peak; on a planted 0.48 it is far above.
* Satellites that turn back within one esd of the answer: no value is given.
* A start one satellite spacing away: peaks stay unmatched or χ² is large.
"""

from __future__ import annotations

import inspect
from fractions import Fraction as F

import numpy as np
import pytest

from rietx.crystallography.satellites import satellite_positions, satellite_rows
from rietx.crystallography.superspace import ModulationVector
from rietx.indexing import kline
from rietx.indexing.kline import (
    KNuclearFit,
    kline_null,
    refine_kline,
    score_kline,
)
from rietx.indexing.kvector import KParent, lattice_two_theta, score_kvector
from rietx.schemas.indexing import ObservedPeak, PeakList, q_esd_of_two_theta

CELL = (5.74, 7.70, 5.54, 90.0, 90.0, 90.0)
WAVELENGTH = 2.41
RADIUS = 0.12
SIGMA = 0.02
PNMA = KParent("P n m a", CELL, WAVELENGTH, 10.0, 140.0)
LINE = "(0,γ,0)"
#: esds of a, b, c (Å), the angles (fixed) and the zero (° 2θ)
CELL_ESD = np.array([5e-3, 5e-3, 5e-3, 0.0, 0.0, 0.0, 0.01])
COV = np.diag(CELL_ESD ** 2)


def _two_theta(d):
    return np.degrees(2.0 * np.arcsin(WAVELENGTH / (2.0 * np.asarray(d))))


def _satellites(parent, q, lam):
    """Satellite 2θ off the nuclear lines, well inside the range, ascending."""
    nuc = lattice_two_theta(parent.group, parent.cell, parent.wavelength, 140.0, 10.0)
    x = np.sort(_two_theta(satellite_positions(parent.group, parent.cell, WAVELENGTH,
                                               (10.0, 140.0), q, lam)))
    x = x[(x > 10.2) & (x < 139.8)]
    return x[np.min(np.abs(x[:, None] - nuc[None, :]), axis=1) > RADIUS]


def _planted(q, lam, n, seed, *, parent=PNMA, sigma=SIGMA):
    x = _satellites(parent, q, lam)[:n]
    assert len(x) == n
    return np.sort(x + np.random.default_rng(seed).normal(0.0, sigma, n))


def _esd(peaks):
    return [SIGMA] * len(peaks)


# ============================================================ the refinement

def test_a_planted_026_comes_back_and_a_quarter_is_far():
    pk = _planted(LINE, (0.26,), 10, 1)
    fit = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk),
                       nuclear=KNuclearFit(CELL, 0.0, COV), partner_max_denominator=12)
    assert fit.outcome == "settled"
    assert abs(fit.lambdas[0] - 0.26) < 6e-4
    assert fit.unmatched == ()
    assert fit.partner.values == (F(1, 4),) and not fit.partner.named
    assert fit.partner.n_esd[0] > 10.0
    assert fit.partner.n_esd_joint == pytest.approx(fit.partner.n_esd[0])
    assert fit.partner.chi2 > 5.0 * len(pk) and fit.partner.crossing == ()
    assert fit.esd_basis == "positions, cell and zero"


def test_a_planted_quarter_has_unit_pulls():
    clean = _satellites(PNMA, LINE, (0.25,))
    # satellites that coincide at ¼ carry one peak there
    clean = clean[np.concatenate([[True], np.diff(clean) > 1e-6])][:10]
    rng = np.random.default_rng(20261225)
    exact = KNuclearFit(CELL, 0.0, np.zeros((7, 7)))
    pulls = []
    for _ in range(200):
        pk = np.sort(clean + rng.normal(0.0, SIGMA, len(clean)))
        fit = refine_kline(pk, PNMA, LINE, 0.252, radius=RADIUS, esd_deg=_esd(pk),
                           nuclear=exact, fractions=("1/4",))
        pulls.append((fit.lambdas[0] - 0.25) / fit.esd[0])
        assert fit.fractions[0].n_esd[0] == pytest.approx(abs(pulls[-1]))
    assert abs(pulls[0]) < 2.0
    assert abs(np.mean(pulls)) < 0.15
    assert abs(np.std(pulls, ddof=1) - 1.0) < 0.1


def _at_half(lam, draws, seed, cov):
    """χ² per peak at ½, and |λ - ½| / esd, over noise draws of 20 peaks at ``lam``."""
    clean = _satellites(PNMA, LINE, (lam,))
    clean = clean[np.concatenate([[True], np.diff(clean) > 1e-6])][:20]
    rng = np.random.default_rng(seed)
    per_peak, away = [], []
    for _ in range(draws):
        shift = rng.multivariate_normal(np.zeros(7), cov)
        cell = tuple(np.array(CELL) + shift[:6])
        parent = KParent("P n m a", cell, WAVELENGTH, 10.0, 140.0)
        pk = np.sort(clean + rng.normal(0.0, SIGMA, len(clean)))
        fit = refine_kline(pk, parent, LINE, lam - 0.002, radius=0.3, esd_deg=_esd(pk),
                           nuclear=KNuclearFit(cell, shift[6], cov), fractions=("1/2",))
        (half,) = fit.fractions
        assert half.crossing == tuple(m.peak for m in fit.matches)
        assert half.n_esd is None and half.n_esd_joint is None
        per_peak.append(half.chi2 / len(fit.matches))
        away.append(abs(fit.lambdas[0] - 0.5) / fit.esd[0])
    return np.array(per_peak), np.array(away), fit


def test_a_true_half_is_kept_by_its_chi2_and_given_no_distance():
    """At ½ the satellites of q and -q meet.  Each peak takes the one on its own
    side, so λ is biased off ½: the distance in esd would exclude the truth and
    is withheld, and χ² at ½ is what tells.  Interpretation, before the run: χ²
    per peak has mean 1 ± 0.1 on a true ½ (100 draws of 20 peaks) and is far
    above it on a planted 0.48."""
    small = np.diag((CELL_ESD / 10.0) ** 2)
    true, away, fit = _at_half(0.5, 100, 11, small)
    print(f"true 1/2: chi2/N {true.mean():.3f}, withheld distance {np.median(away):.2f} esd")
    assert np.median(away) > 2.0                       # what the withheld number would say
    assert abs(true.mean() - 1.0) < 0.1
    assert "another satellite within the radius" in fit.reason
    false, _, _ = _at_half(0.48, 5, 12, small)
    assert false.min() > 5.0


def test_satellites_that_turn_back_do_not_fix_the_value():
    """2θ of an (h k 0 ±1) of (1/2,1/2,γ) is even in γ.  Peaks shifted below its
    minimum bring the fit to γ = 0, where the slope is zero; peaks shifted above
    it give a γ away from a true 0, and the distance is withheld."""
    a, b = CELL[:2]
    clean = np.sort(_two_theta([1.0 / np.hypot(h / a, k / b)
                                for h, k in ((0.5, 0.5), (1.5, 0.5), (0.5, 1.5))]))
    exact = KNuclearFit(CELL, 0.0, np.zeros((7, 7)))

    def fit(shift):
        return refine_kline(clean + shift, PNMA, "(1/2,1/2,γ)", 0.03, radius=0.3,
                            esd_deg=[0.02] * 3, nuclear=exact, fractions=("0",))
    below = fit(np.array([-0.02, -0.01, -0.02]))
    assert below.outcome == "undetermined" and "turn back" in below.reason
    assert below.lambdas is None and below.esd is None
    above = fit(np.array([0.02, 0.01, 0.02]))
    assert above.outcome == "settled"
    assert above.fractions[0].crossing == (0, 1, 2) and above.fractions[0].n_esd is None
    assert above.fractions[0].chi2 == pytest.approx(2.25)


def _even_in_gamma(shift, sigma, cov, **kw):
    """Three (h k 0 ±1) peaks of (1/2,1/2,γ), all moved up from their minimum at γ = 0."""
    a, b = CELL[:2]
    pk = shift + np.sort(_two_theta([1.0 / np.hypot(h / a, k / b)
                                     for h, k in ((0.5, 0.5), (1.5, 0.5), (0.5, 1.5))]))
    return refine_kline(pk, PNMA, "(1/2,1/2,γ)", 0.03, radius=0.3, esd_deg=[sigma] * 3,
                        nuclear=KNuclearFit(CELL, 0.0, cov), **kw)


def test_turning_back_is_judged_within_the_whole_esd():
    """|Q|² = c + γ² turns back at 0, so a γ whose esd reaches 0 is not fixed.

    Written before the run: at a shift of 0.005° the fit sits at γ = 0.018.  A peak
    esd of 0.02° gives an esd of 0.022, which reaches 0; one of 0.002° gives
    0.0022, which does not; and the same 0.002° with the cell's covariance gives
    0.03, which does again."""
    none = np.zeros((7, 7))
    assert _even_in_gamma(0.005, 0.02, none).outcome == "undetermined"
    assert _even_in_gamma(0.005, 0.002, COV).outcome == "undetermined"
    sharp = _even_in_gamma(0.005, 0.002, none)
    assert sharp.outcome == "settled" and sharp.lambdas[0] > 5.0 * sharp.esd[0]
    # on |Q|² = c + γ² the slope at γ vanishes a distance γ away: the limit is one esd
    for sigma, ends in ((0.9, "settled"), (1.1, "undetermined")):
        assert _even_in_gamma(0.005, 0.002 * sigma * sharp.lambdas[0] / sharp.esd[0],
                              none).outcome == ends
    # the same at a fraction: γ = 0.036, and at 1/100 only the cell's part reaches 0
    for cov, listed in ((none, ()), (COV, (0, 1, 2))):
        fit = _even_in_gamma(0.02, 0.002, cov, fractions=("1/100",))
        assert fit.outcome == "settled" and fit.fractions[0].crossing == listed
    # with no peak esds the rms misfit stands for one, and the text says so
    a, b = CELL[:2]
    pk = np.sort(_two_theta([1.0 / np.hypot(h / a, k / b)
                             for h, k in ((0.5, 0.5), (1.5, 0.5), (0.5, 1.5))]))
    assert refine_kline(pk + [0.02, 0.03, 0.02], PNMA, "(1/2,1/2,γ)", 0.03,
                        radius=0.3).outcome == "settled"
    loose = refine_kline(pk - [0.02, 0.01, 0.02], PNMA, "(1/2,1/2,γ)", 0.03, radius=0.3)
    assert loose.outcome == "undetermined" and "rms misfit" in loose.reason


@pytest.mark.parametrize(("group", "cell", "line"), [
    ("P 1 21/c 1", (5.1, 6.2, 7.3, 90.0, 103.0, 90.0), "(α,1/2,γ)"),
    ("P n m a", CELL, "(α,1/2,γ)"),
    ("P 6/m m m", (5.1, 5.1, 7.3, 90.0, 90.0, 120.0), "(α,β,1/2)"),
])
def test_one_blind_direction_of_two_ends_the_fit_or_withholds_the_distance(group, cell, line):
    """Peaks (h 0 0 1) at (0.3, 0) fix one direction and turn back along the other.

    Written before the run: every draw either ends undetermined or settles with
    finite esds and no distance to (3/10, 0), whose satellites turn back there."""
    parent = KParent(group, cell, WAVELENGTH, 5.0, 150.0)
    model = kline._Line(parent, ModulationVector.parse(line), 0.0)
    rows = np.array([[h, 0, 0, 1] for h in (0, 1, -1, -2)], dtype=float)
    clean = np.sort(model.two_theta(rows, np.array([0.3, 0.0])))
    rng = np.random.default_rng(1)
    ends = []
    for _ in range(60):
        pk = clean + rng.normal(0.0, SIGMA, 4)
        fit = refine_kline(pk, parent, line, (0.3, 0.02), radius=0.3, esd_deg=[SIGMA] * 4,
                           nuclear=KNuclearFit(cell, 0.0, np.zeros((7, 7))),
                           fractions=((F(3, 10), F(0)),))
        ends.append(fit.outcome)
        if fit.outcome == "settled":
            assert np.isfinite(fit.esd).all() and min(fit.esd) > 0.0
            assert min(np.linalg.eigvalsh(np.array(fit.covariance))) > 0.0
            if group == "P n m a":
                assert fit.fractions[0].crossing == tuple(m.peak for m in fit.matches)
                assert fit.fractions[0].n_esd is None
    assert "undetermined" in ends


def test_satellites_closer_than_the_peak_esd_are_listed():
    """With a nearly equal to b the satellites of (α,1/4,0) pair up at ¼ without
    meeting, and λ is biased off a true ¼ as at a crossing.  Written before the
    run: over 40 draws most peaks are listed as close, the median distance is above
    1.5 esd, and χ² at ¼ stays below one per peak.  With b 2 % longer the pairs
    are several esd apart, few peaks are listed and the median is under 1.2."""
    def draws(b):
        cell = (5.0, b, 7.0, 90.0, 90.0, 90.0)
        parent = KParent("P m m m", cell, WAVELENGTH, 10.0, 140.0)
        x = _satellites(parent, "(α,1/4,0)", (0.25,))
        x = x[np.concatenate([[True], np.diff(x) > 0.05])][:20]
        rng = np.random.default_rng(3)
        out = []
        for _ in range(40):
            pk = x + rng.normal(0.0, SIGMA, len(x))
            fit = refine_kline(pk, parent, "(α,1/4,0)", 0.2503, radius=0.1, esd_deg=_esd(pk),
                               nuclear=KNuclearFit(cell, 0.0, np.zeros((7, 7))),
                               fractions=("1/4",))
            quarter = fit.fractions[0]
            assert quarter.crossing == ()
            out.append((quarter.n_esd[0], len(quarter.close), quarter.chi2 / len(fit.matches)))
        return np.median(np.array(out), axis=0)
    paired, apart = draws(5.0005), draws(5.1)
    print("paired", paired, "apart", apart)
    assert paired[0] > 1.5 and paired[1] > 10 and paired[2] < 1.1
    assert apart[0] < 1.2 and apart[1] < 5


def _own_two_theta(rows, q, lam, cell, zero=0.0):
    """2θ of (h k l m) from the direct metric, independent of the module under test."""
    a, b, c = cell[:3]
    al, be, ga = np.cos(np.radians(cell[3:]))
    direct = np.array([[a * a, a * b * ga, a * c * be], [a * b * ga, b * b, b * c * al],
                       [a * c * be, b * c * al, c * c]])
    k = np.array([float(x) for x in q.rational]) + np.asarray(lam) @ np.array(q.free, float)
    idx = rows[:, :3] + rows[:, 3:4] * k
    s = np.sqrt(np.einsum("ij,jk,ik->i", idx, np.linalg.inv(direct), idx))
    return np.degrees(2.0 * np.arcsin(WAVELENGTH * s / 2.0)) + zero


def test_the_covariances_are_those_of_finite_differences_with_unequal_esds():
    """Both terms, on two directions of an oblique cell, with esds that differ by
    ten, a full nuclear covariance, a shuffled list and two peaks unmatched."""
    cell, q = (5.1, 6.2, 7.3, 81.0, 97.0, 104.0), ModulationVector.parse("(α,1/2,γ)")
    parent = KParent("P -1", cell, WAVELENGTH, 5.0, 140.0)
    lam = np.array([0.21, 0.37])
    rng = np.random.default_rng(5)
    x = _satellites(parent, q, tuple(lam))
    x = x[np.concatenate([[True], np.diff(x) > 0.3])][:14]
    sigma = np.concatenate([np.geomspace(0.004, 0.04, 14), [0.01, 0.01]])
    pk = np.concatenate([x, [x[3] + 0.15, x[8] + 0.15]])
    pk[:14] += rng.normal(0.0, sigma[:14])
    order = rng.permutation(16)
    half = rng.normal(size=(7, 7))
    size = np.array([2e-4, 2e-4, 2e-4, 3e-3, 3e-3, 3e-3, 4e-3])
    cov = np.outer(size, size) * (half @ half.T) / 7.0
    fit = refine_kline(pk[order], parent, q, tuple(lam), radius=0.1, esd_deg=sigma[order],
                       nuclear=KNuclearFit(cell, 0.0, cov))
    assert fit.outcome == "settled" and len(fit.matches) == 14
    rows = np.array([m.hklm for m in fit.matches], dtype=float)
    weight = 1.0 / sigma[order][[m.peak for m in fit.matches]]
    at = np.array(fit.lambdas)

    def slopes(f, x0, h):
        return np.stack([(f(x0 + d) - f(x0 - d)) / (2.0 * h) for d in np.eye(len(x0)) * h],
                        axis=1)
    jac = weight[:, None] * slopes(lambda v: _own_two_theta(rows, q, v, cell), at, 1e-6)
    lever = weight[:, None] * slopes(
        lambda v: _own_two_theta(rows, q, at, v[:6], v[6]), np.array([*cell, 0.0]), 1e-5)
    normal = np.linalg.inv(jac.T @ jac)
    moved = normal @ jac.T @ lever
    assert np.array(fit.covariance_peaks) == pytest.approx(normal, rel=1e-4)
    assert np.array(fit.covariance_nuclear) == pytest.approx(moved @ cov @ moved.T, rel=1e-4)
    assert np.array(fit.covariance) == pytest.approx(normal + moved @ cov @ moved.T, rel=1e-4)


def test_the_listed_peaks_are_those_of_a_count_over_every_satellite():
    """``crossing`` and ``close`` hold the caller's own peak numbers.  Shuffled
    lists with unequal esds and two unmatched peaks, against every satellite of
    the whole range, the first and last of the list included.  At 1/6 the third
    order meets its negative and the first order does not."""
    listed = {"crossing": 0, "close": 0, "ends": 0, "neither": 0}
    for line, value, orders, b, seed in [
            (*arm, s) for s in range(12)
            for arm in (("(α,1/4,0)", F(1, 4), (1,), 5.02), ("(α,1/4,0)", F(1, 4), (1,), 10.05),
                        ("(0,0,γ)", F(1, 6), (1, 3), 5.02))]:
        q, at = ModulationVector.parse(line), np.array([float(value)])
        cell = (b - 0.02, b, 7.0, 90.0, 90.0, 90.0)
        parent = KParent("P m m m", cell, WAVELENGTH, 5.0, 140.0)
        rng = np.random.default_rng(seed)
        every = satellite_rows(parent.group, cell, WAVELENGTH, (1.0, 175.0), q, tuple(at),
                               orders).hklm.astype(float)
        x = np.unique(np.round(_own_two_theta(every, q, at + 3e-4, cell), 5))
        x = x[(x > 12.0) & (x < 100.0)]
        x = x[np.concatenate([[True], np.diff(x) > 0.01])]
        x = np.sort(rng.choice(x[:40], 9, replace=False))
        sigma = rng.choice([0.005, 0.02, 0.05], 11)
        pk = np.concatenate([x + rng.normal(0.0, 0.2, 9) * sigma[:9], [x[0] - 1.0, x[-1] + 1.0]])
        order = rng.permutation(11)
        fit = refine_kline(pk[order], parent, q, at[0] + 3e-4, radius=0.06,
                           esd_deg=sigma[order], harmonics=orders,
                           nuclear=KNuclearFit(cell, 0.0, np.zeros((7, 7))),
                           fractions=(value,))
        if fit.outcome != "settled":
            continue
        here = _own_two_theta(every, q, at, cell)
        later = _own_two_theta(every, q, at + 1e-3, cell)
        crossing, close = [], []
        for m in fit.matches:
            row = np.array([m.hklm], dtype=float)
            gap = np.abs(here - _own_two_theta(row, q, at, cell))
            parts = np.abs((later - here) - (_own_two_theta(row, q, at + 1e-3, cell)
                                             - _own_two_theta(row, q, at, cell))) > 1e-7
            if (parts & (gap < 1e-6)).any():
                crossing.append(m.peak)
            elif (parts & (gap <= sigma[order][m.peak])).any():
                close.append(m.peak)
        got = fit.fractions[0]
        assert got.crossing == tuple(sorted(crossing)) and got.close == tuple(sorted(close))
        listed["crossing"] += len(crossing)
        listed["close"] += len(close)
        listed["neither"] += len(fit.matches) - len(crossing) - len(close)
        by_angle = sorted(fit.matches, key=lambda m: m.two_theta_calc)
        listed["ends"] += len({by_angle[0].peak, by_angle[-1].peak} & set(close))
    print("listed", listed)
    assert min(listed["close"], listed["crossing"], listed["neither"]) > 20
    assert listed["ends"] > 3


def test_a_close_satellite_beyond_the_last_peak_is_seen():
    """The satellites at ¼ are at 10.884° and 10.928°; the one peak is assigned to
    the second and its esd of 0.05° reaches the first."""
    cell = (10.0, 10.05, 7.0, 90.0, 90.0, 90.0)
    fit = refine_kline([10.986], KParent("P m m m", cell, WAVELENGTH, 5.0, 140.0), "(α,1/4,0)",
                       0.2503, radius=0.15, esd_deg=[0.05],
                       nuclear=KNuclearFit(cell, 0.0, np.zeros((7, 7))), fractions=("1/4",))
    assert fit.fractions[0].close == (0,)


def test_a_satellite_that_reaches_the_origin_is_listed_alone():
    """The third-order (0 -1 0 3) of (0,γ,0) is at Q = 0 for γ = ⅓; the other
    peaks do not turn back there."""
    parent = KParent("P n m a", CELL, WAVELENGTH, 1.5, 140.0)
    q, lam = ModulationVector.parse(LINE), (0.28,)
    x = _satellites(parent, LINE, lam)
    x = x[np.concatenate([[True], np.diff(x) > 0.3])][:10]
    low = _own_two_theta(np.array([[0.0, -1.0, 0.0, 3.0]]), q, lam, CELL)
    pk = np.concatenate([x, low])
    fit = refine_kline(pk, parent, LINE, 0.2805, radius=0.1, esd_deg=_esd(pk),
                       nuclear=KNuclearFit(CELL, 0.0, np.zeros((7, 7))), fractions=("1/3",),
                       harmonics=(1, 3))
    assert fit.outcome == "settled" and fit.unmatched == ()
    assert fit.fractions[0].crossing == (10,) and fit.fractions[0].n_esd is None
    assert fit.fractions[0].chi2 > 100.0


def test_a_far_fraction_is_compared_with_the_satellites_it_has_there():
    """χ² at a fraction pairs each peak with the nearest satellite *there*, also
    one that is beyond 2θ = 180° at the refined λ."""
    cell = (3.0, 3.2, 3.1, 90.0, 90.0, 90.0)
    parent = KParent("P m m m", cell, WAVELENGTH, 5.0, 170.0)
    pk = np.unique(np.round(_two_theta(satellite_positions(
        parent.group, cell, WAVELENGTH, (5.0, 165.0), "(0,0,γ)", (0.3,))), 6))
    fit = refine_kline(pk, parent, "(0,0,γ)", 0.3, radius=0.05, esd_deg=[0.02] * len(pk),
                       nuclear=KNuclearFit(cell, 0.0, np.zeros((7, 7))),
                       fractions=("1/10", "2/5"))
    for got, value in zip(fit.fractions, (0.1, 0.4)):
        at = _two_theta(satellite_positions(parent.group, cell, WAVELENGTH, (0.0, 180.0),
                                            "(0,0,γ)", (value,)))
        gap = np.abs(pk[:, None] - at[None, :]).min(axis=1)
        assert got.chi2 == pytest.approx(np.sum((gap / 0.02) ** 2), rel=1e-6)


def test_a_fit_reads_no_satellite_beyond_the_measured_range(monkeypatch):
    """The cost follows the measured range: a large cell at a short wavelength
    has millions of satellites up to 180°."""
    parent = KParent("P m m m", (12.0, 12.5, 30.0, 90.0, 90.0, 90.0), 0.4, 1.0, 8.0)
    d = np.asarray(satellite_positions(parent.group, parent.cell, 0.4, (1.0, 5.0), "(0,0,γ)",
                                       (0.3,)))
    pk = np.unique(np.round(np.degrees(2.0 * np.arcsin(0.4 / (2.0 * d))), 6))[:4]
    asked = []

    def counted(*args, **kwargs):
        asked.append(args[3][1])
        return satellite_rows(*args, **kwargs)
    monkeypatch.setattr(kline, "satellite_rows", counted)
    fit = refine_kline(pk, parent, "(0,0,γ)", 0.3, radius=0.01, esd_deg=[0.002] * 4,
                       fractions=("1/3",))
    assert fit.outcome == "settled" and max(asked) < 9.0


def test_a_zero_vector_is_never_the_partner():
    pk = _planted(LINE, (0.03,), 10, 1)
    fit = refine_kline(pk, PNMA, LINE, 0.031, radius=RADIUS, esd_deg=_esd(pk),
                       nuclear=KNuclearFit(CELL, 0.0, COV), partner_max_denominator=12)
    assert fit.outcome == "settled" and fit.partner.values == (F(1, 12),)
    # on a line where every value up to the denominator is k = 0 there is none
    whole = refine_kline(pk, PNMA, LINE, 0.031, radius=RADIUS, partner_max_denominator=1)
    assert whole.partner is None


def _nuclear_lines(n):
    lines = np.unique(np.round(lattice_two_theta(PNMA.group, CELL, WAVELENGTH, 140.0, 10.0), 7))
    return lines[lines > 10.5][:n]


def test_peaks_on_the_nuclear_lines_are_said_to_fit_a_zero_vector():
    """Satellites of ±q meet at k = 0 as at ½, so noise pushes λ off 0 there."""
    rng = np.random.default_rng(2)
    away, at_zero = [], []
    for _ in range(20):
        pk = _nuclear_lines(20) + rng.normal(0.0, SIGMA, 20)
        fit = refine_kline(pk, PNMA, LINE, 0.003, radius=0.3, esd_deg=_esd(pk),
                           nuclear=KNuclearFit(CELL, 0.0, COV), fractions=("0",))
        assert fit.outcome == "settled" and "k = 0" in fit.reason
        zero = fit.fractions[0]
        assert zero.crossing and zero.n_esd is None and zero.n_esd_joint is None
        away.append(abs(fit.lambdas[0]) / np.sqrt(fit.covariance_peaks[0][0]))
        at_zero.append(zero.chi2 / 20)
    print(f"true k = 0: median distance {np.median(away):.1f} positions-only esd, "
          f"χ² at 0 {np.mean(at_zero):.2f} per peak")
    # unbiased noise has a median of 0.67 esd
    assert np.median(away) > 2.0 * 0.67 and 0.6 < np.mean(at_zero) < 1.4
    # a vector that is not zero is not said to be, and χ² at 0 refutes it
    pk = _planted(LINE, (0.26,), 10, 1)
    fit = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk),
                       nuclear=KNuclearFit(CELL, 0.0, COV), fractions=("0",))
    assert "k = 0" not in fit.reason and fit.fractions[0].chi2 > 20.0 * len(pk)


def test_some_peaks_beside_a_nuclear_line_do_not_make_it_a_zero_vector():
    """k = 0 is named when it fits every matched peak, not when it fits a few."""
    d = satellite_positions(PNMA.group, CELL, WAVELENGTH, (10.5, 139.0), LINE, (0.26,))
    pk = np.unique(np.round(_two_theta(d), 7))[:25]
    lines = _nuclear_lines(None)
    beside = np.abs(pk[:, None] - lines[None, :]).min(axis=1) <= RADIUS
    assert 0 < beside.sum() < len(pk)
    fit = refine_kline(pk, PNMA, LINE, 0.26, radius=RADIUS, esd_deg=_esd(pk))
    assert fit.outcome == "settled" and not fit.unmatched and "k = 0" not in fit.reason


@pytest.mark.parametrize("start", [0.02, 0.98, 1.03, 2.02])
def test_a_zero_vector_is_named_wherever_the_line_repeats_it(start):
    """On R −3 m, γ = 1 is no lattice vector, and peaks with h − k ≠ 0 mod 3 fit it."""
    parent = KParent("R -3 m:H", (4.1, 4.1, 30.0, 90.0, 90.0, 120.0), WAVELENGTH, 10.0, 140.0)
    lines = np.unique(np.round(lattice_two_theta(parent.group, parent.cell, WAVELENGTH,
                                                 140.0, 10.0), 7))
    rows = satellite_rows(parent.group, parent.cell, WAVELENGTH, (10.0, 139.0), "(0,0,γ)",
                          (1e-6,)).hklm
    off = _two_theta(satellite_rows(parent.group, parent.cell, WAVELENGTH, (10.0, 139.0),
                                    "(0,0,γ)", (1e-6,)).d)[(rows[:, 0] - rows[:, 1]) % 3 != 0]
    pk = np.array([x for x in lines if np.min(np.abs(off - x)) < 1e-3])[:8]
    pk = pk + np.random.default_rng(5).normal(0.0, SIGMA, len(pk))
    fit = refine_kline(pk, parent, "(0,0,γ)", start, radius=0.15, esd_deg=_esd(pk))
    assert fit.outcome == "settled" and not fit.unmatched and "k = 0" in fit.reason


def test_an_undetermined_fit_on_nuclear_lines_says_so_too():
    parent = KParent("P 4/m m m", (5.74, 5.74, 7.7, 90.0, 90.0, 90.0), WAVELENGTH, 10.0, 140.0)
    line = ModulationVector.parse("(0,0,γ)")
    pk = np.array([_own_two_theta(np.array([h]), line, (0.0,), parent.cell)[0]
                   for h in ((1, 0, 0, 1), (1, 1, 0, 1), (2, 0, 0, 1), (2, 1, 0, 1))])
    fit = refine_kline(pk, parent, "(0,0,γ)", 0.02, radius=0.2, esd_deg=_esd(pk))
    assert fit.outcome == "undetermined" and "k = 0" in fit.reason


def test_the_edges_of_a_fraction_at_a_zero_vector():
    # the mate that meets a lone satellite is found without a peak esd too
    pairs = 0
    for x in _nuclear_lines(None):
        for shift in (-0.03, 0.0, 0.03):
            bare = refine_kline([x + shift], PNMA, LINE, 0.004, radius=0.1, fractions=("0",))
            full = refine_kline([x + shift], PNMA, LINE, 0.004, radius=0.1, fractions=("0",),
                                esd_deg=[SIGMA], nuclear=KNuclearFit(CELL, 0.0, COV))
            if bare.outcome == full.outcome == "settled":
                assert bare.fractions[0].crossing == full.fractions[0].crossing == (0,)
                pairs += 1
    assert pairs > 20
    # (3 0 0 ±1) has no slope at 0: rounding must not pass for one without an esd
    lone = refine_kline([78.0807], PNMA, LINE, 0.004, radius=0.1, fractions=("0",))
    assert lone.fractions[0].crossing == (0,)
    # (0 0 0 ±1) has no line of its own at k = 0: χ² is then to the nearest lattice point
    low = KParent("P n m a", CELL, WAVELENGTH, 3.0, 140.0)
    fit = refine_kline([3.2], low, LINE, 0.178, radius=0.3, esd_deg=[SIGMA],
                       nuclear=KNuclearFit(CELL, 0.0, COV), fractions=("0", "1"))
    assert fit.fractions[0].chi2 == pytest.approx(fit.fractions[1].chi2) and \
        fit.fractions[0].chi2 > 1e5


def test_a_fit_that_lands_on_a_zero_vector_ends_and_says_so():
    line = np.degrees(2.0 * np.arcsin(WAVELENGTH * 3.0 / (2.0 * CELL[1])))    # (0 3 0)
    landed = [refine_kline([line], PNMA, LINE, s, radius=0.5)
              for s in np.round(np.linspace(-0.026, 0.026, 40), 4)]
    assert any(p[0][0] == 0.0 for fit in landed for p in fit.passes)
    assert all(fit.outcome == "settled" and "k = 0" in fit.reason for fit in landed)


#: Laue class below the symmetry of the cell: rows no operation relates share a position
LOWER = [("R -3:H", (5.1237, 5.1237, 14.2119, 90.0, 90.0, 120.0), "(0,0,γ)"),
         ("P m -3", (7.9133,) * 3 + (90.0,) * 3, "(0,0,γ)"),
         ("P 4/m", (6.5432, 6.5432, 9.1234, 90.0, 90.0, 90.0), "(α,0,1/2)")]


@pytest.mark.parametrize(("group", "cell", "line"), LOWER)
def test_rows_that_share_every_position_do_not_keep_a_fit_from_settling(
        group, cell, line, monkeypatch):
    """Rounding picks between two such rows, differently at each λ.  About one fit
    in a hundred ended as a cycle by it; here the row order decides every tie."""
    parent = KParent(group, cell, WAVELENGTH, 8.0, 120.0)
    d = satellite_positions(parent.group, cell, WAVELENGTH, (8.5, 119.0), line, (0.3534,))
    x = np.unique(np.round(_two_theta(d), 7))[:25]
    pk = x + np.random.default_rng(11).normal(0.0, 0.01, len(x))
    plain = refine_kline(pk, parent, line, 0.3534, radius=0.08, esd_deg=[0.01] * len(pk))
    turn = iter(range(100))
    exact = kline._Line.two_theta

    def reordered(*args):
        rows = satellite_rows(*args)
        return type("Rows", (), {"hklm": rows.hklm[::1 if next(turn) % 2 else -1]})

    monkeypatch.setattr(kline, "satellite_rows", reordered)
    monkeypatch.setattr(kline._Line, "two_theta",
                        lambda self, rows, lam: np.round(exact(self, rows, lam), 9))
    fit = refine_kline(pk, parent, line, 0.3534, radius=0.08, esd_deg=[0.01] * len(pk))
    assert plain.outcome == fit.outcome == "settled"
    assert [m.hklm for m in fit.matches] == [m.hklm for m in plain.matches]


def test_a_line_counts_once_however_many_rows_share_it():
    parent = KParent("P -3", (6.1237, 6.1237, 7.2119, 90.0, 90.0, 120.0), WAVELENGTH, 8.0, 110.0)
    d = satellite_positions(parent.group, parent.cell, WAVELENGTH, (8.5, 109.0), "(0,0,γ)", (0.17,))
    x = np.unique(np.round(_two_theta(d), 7))[:18]
    fit = refine_kline(x, parent, "(0,0,γ)", 0.17, radius=1e-3, esd_deg=[0.01] * 18)
    assert [m.rows_within_radius for m in fit.matches] == [1] * 18
    assert "another satellite" not in fit.reason
    # two peaks either side of one line share it, whichever row the rounding favours
    alone = [i for i in range(18) if np.min(np.abs(np.delete(x, i) - x[i])) > 0.1]
    assert len(alone) > 5
    for i in alone:
        pk = np.concatenate([np.delete(x, i), [x[i] - 0.01, x[i] + 0.01]])
        fit = refine_kline(pk, parent, "(0,0,γ)", 0.17, radius=0.05, esd_deg=[0.01] * 19)
        assert (17, 18) in fit.shared


def test_rows_of_different_order_or_slope_are_different_lines():
    """The arm of the merge that must not fire: ±q, and a cell with a near b."""
    q = ModulationVector.parse("(0,γ,0)")
    model = kline._Line(PNMA, q, 0.0)
    rows = np.array([[1, 1, 0, 1], [1, 2, 0, -1], [1, -1, 0, -1]])
    at_half = model.lines(rows)
    assert at_half[0] == at_half[2] != at_half[1]                     # Friedel mates only
    near = KParent("P 2/m", (5.74, 5.7401, 5.54, 90.0, 90.0, 90.0), WAVELENGTH, 10.0, 140.0)
    got = kline._Line(near, ModulationVector.parse("(0,0,γ)"), 0.0).lines(
        np.array([[1, 0, 0, 1], [0, 1, 0, 1], [1, 0, 0, 2]]))
    assert len(set(got.tolist())) == 3


def test_as_many_values_as_peaks_says_that_nothing_tests_them():
    pk = _planted(LINE, (0.26,), 10, 1)
    fit = refine_kline(pk[:1], PNMA, LINE, 0.262, radius=RADIUS, esd_deg=[SIGMA])
    assert fit.dof == 0 and fit.chi2_reduced is None
    assert "nothing tests the assignment" in fit.reason


def _sharp(cell, shifts=0.0):
    """Ten peaks of (0,0,0.26) at esd 0.005°, read against ``cell``."""
    parent = KParent("P n m a", cell, WAVELENGTH, 10.0, 140.0)
    pk = _satellites(PNMA, "(0,0,γ)", (0.26,))[:10] + shifts
    return parent, pk, [0.005] * len(pk)


def test_the_cell_covariance_is_what_covers_a_wrong_cell():
    noise = np.random.default_rng(1).normal(0.0, 0.005, 10)
    wrong = (*CELL[:2], CELL[2] + 3.0 * CELL_ESD[2], *CELL[3:])
    parent, pk, esd = _sharp(wrong, noise)
    bare = refine_kline(pk, parent, "(0,0,γ)", 0.261, radius=RADIUS, esd_deg=esd,
                        partner_max_denominator=12)
    full = refine_kline(pk, parent, "(0,0,γ)", 0.261, radius=RADIUS, esd_deg=esd,
                        nuclear=KNuclearFit(wrong, 0.0, COV))
    assert bare.lambdas == full.lambdas
    assert bare.esd_basis == "positions only"
    assert bare.partner.values == (F(1, 4),) and bare.partner.chi2 is None
    assert bare.partner.n_esd is None and bare.partner.n_esd_joint is None
    miss = abs(full.lambdas[0] - 0.26)
    print(f"miss {miss:.2e}, esd {bare.esd[0]:.2e} -> {full.esd[0]:.2e}")
    assert bare.esd[0] == pytest.approx(0.9e-4, rel=0.1)
    assert full.esd[0] == pytest.approx(2.8e-4, rel=0.1)
    assert miss > 6.0 * bare.esd[0]                # the positions alone exclude the truth
    assert miss < 3.0 * full.esd[0]                # the cell's esd covers it
    assert np.array(full.covariance) == pytest.approx(
        np.array(full.covariance_peaks) + np.array(full.covariance_nuclear))


def test_pulls_over_drawn_cells_need_the_covariance():
    rng = np.random.default_rng(7)
    bare, full = [], []
    for _ in range(200):
        step = rng.normal(0.0, CELL_ESD)
        cell = tuple(np.array(CELL) + step[:6])
        parent, pk, esd = _sharp(cell, rng.normal(0.0, 0.005, 10))
        fit = refine_kline(pk, parent, "(0,0,γ)", 0.26, radius=0.3, esd_deg=esd,
                           nuclear=KNuclearFit(cell, step[6], COV))
        miss = fit.lambdas[0] - 0.26
        full.append(miss / fit.esd[0])
        bare.append(miss / np.sqrt(fit.covariance_peaks[0][0]))
    print(f"pull width {np.std(bare):.2f} -> {np.std(full):.2f}")
    assert abs(np.mean(full)) < 0.15
    assert abs(np.std(full, ddof=1) - 1.0) < 0.1
    assert np.std(bare, ddof=1) > 2.0


def test_two_free_directions_come_back_with_their_correlation():
    truth = np.array([0.17, 0.31])
    pk = _planted("(α,0,γ)", tuple(truth), 14, 3)
    fit = refine_kline(pk, PNMA, "(α,0,γ)", (0.171, 0.309), radius=RADIUS, esd_deg=_esd(pk),
                       nuclear=KNuclearFit(CELL, 0.0, COV), fractions=(("1/6", "1/3"),))
    assert fit.outcome == "settled" and fit.unmatched == ()
    cov = np.array(fit.covariance)
    delta = np.array(fit.lambdas) - truth
    assert delta @ np.linalg.solve(cov, delta) < 9.2          # 99 % for two parameters
    assert fit.correlation[0][1] == pytest.approx(cov[0, 1] / np.sqrt(cov[0, 0] * cov[1, 1]))
    assert 0.0 < abs(fit.correlation[0][1]) < 1.0
    away = np.array(fit.lambdas) - np.array([1 / 6, 1 / 3])
    assert fit.fractions[0].n_esd_joint == pytest.approx(
        np.sqrt(away @ np.linalg.solve(cov, away)))


def test_a_start_in_the_wrong_basin_shows_it():
    """Every start off the planted λ (and its mirror, 1 − λ) must leave peaks
    unmatched, fail to settle, or carry a χ² no one would take for a fit."""
    pk = _planted(LINE, (0.26,), 10, 1)
    here = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk))
    assert here.unmatched == () and here.chi2_reduced < 3.0
    wrong = 0
    for radius in (RADIUS, 0.5):
        for start in np.linspace(0.02, 0.98, 97):
            fit = refine_kline(pk, PNMA, LINE, start, radius=radius, esd_deg=_esd(pk))
            if fit.outcome != "settled":
                assert fit.lambdas is None and fit.chi2 is None and fit.unmatched is None
                continue
            if min(abs(fit.lambdas[0] - 0.26), abs(fit.lambdas[0] - 0.74)) < 0.005:
                continue
            wrong += 1
            assert fit.unmatched or fit.chi2_reduced > 5.0
    assert wrong > 20


def test_a_repeated_assignment_returns_no_value(monkeypatch):
    """The matching cannot come back on its own (its truncated χ² never rises),
    so the guard is driven by satellites that change under the fit."""
    pk = _planted(LINE, (0.26,), 10, 1)
    turn = iter(range(100))

    def flipping(*args):
        rows = satellite_rows(*args)
        keep = next(turn) % 2
        return type("Rows", (), {"hklm": rows.hklm[keep:]})

    first = satellite_rows(PNMA.group, CELL, WAVELENGTH, (9.88, 140.12), LINE, (0.262,), (1,))
    assert abs(_two_theta(first.d[0]) - pk[0]) < RADIUS       # the row that comes and goes
    monkeypatch.setattr(kline, "satellite_rows", flipping)
    fit = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk))
    assert fit.outcome == "cycle" and "every 2 passes" in fit.reason
    assert fit.lambdas is None and fit.esd is None and fit.partner is None


def test_too_few_or_blind_peaks_are_undetermined():
    pk = _planted(LINE, (0.26,), 10, 1)
    none = refine_kline(pk[:1] + 1.0, PNMA, LINE, 0.262, radius=0.01)
    assert none.outcome == "undetermined" and none.passes[0][1] == 0
    # two peaks of the same satellite fix one combination of (α, γ)
    x = _satellites(PNMA, "(α,0,γ)", (0.17, 0.31))[0]
    blind = refine_kline([x - 0.01, x + 0.01], PNMA, "(α,0,γ)", (0.17, 0.31), radius=RADIUS)
    assert blind.outcome == "undetermined" and "combination" in blind.reason


def test_the_derivatives_are_the_finite_differences():
    q = ModulationVector.parse("(α,1/2,γ)")
    cell = (5.1, 6.2, 7.3, 81.0, 97.0, 104.0)
    parent = KParent("P -1", cell, WAVELENGTH, 5.0, 140.0)
    lam = np.array([0.21, 0.37])
    rows = satellite_rows("P -1", cell, WAVELENGTH, (5.0, 120.0), q, tuple(lam),
                          (1, 2)).hklm.astype(float)
    model = kline._Line(parent, q, 0.03)
    for j in range(2):
        h = np.eye(2)[j] * 1e-6
        slope = (model.two_theta(rows, lam + h) - model.two_theta(rows, lam - h)) / 2e-6
        assert model.d_lambda(rows, lam)[:, j] == pytest.approx(slope, rel=1e-5, abs=1e-5)
    got = model.d_nuclear(rows, lam)
    for p in range(6):
        up, down = np.array(cell), np.array(cell)
        up[p] += 1e-5
        down[p] -= 1e-5
        hi = kline._Line(KParent("P -1", tuple(up), WAVELENGTH, 5.0, 140.0), q, 0.03)
        lo = kline._Line(KParent("P -1", tuple(down), WAVELENGTH, 5.0, 140.0), q, 0.03)
        slope = (hi.two_theta(rows, lam) - lo.two_theta(rows, lam)) / 2e-5
        assert got[:, p] == pytest.approx(slope, rel=1e-5, abs=1e-5)
    assert (got[:, 6] == 1.0).all()
    # the |m Δq|² term: |Q|² is exactly quadratic, and 2θ follows it at the rate d(2θ)/d|Q|²
    step = np.array([1e-2, 0.0])
    second = (model.squared(rows, lam + step)[0] + model.squared(rows, lam - step)[0]
              - 2.0 * model.squared(rows, lam)[0]) / 2.0
    length = float(step @ model.free @ model.gstar @ model.free.T @ step)
    rate = model.d_lambda(rows, lam)[:, 0] / model.squared(rows, lam)[1][:, 0]
    assert model.bend(rows, lam) == pytest.approx(second * rate / length, rel=1e-6)
    # a satellite at Q = 0 has no slope, so it fixes nothing
    zero = np.array([[0.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 1.0]])
    assert kline._spread(model, zero, lam, np.ones(3), 1.0, None) is None


def test_a_zero_shift_is_added_to_the_calculated_positions():
    pk = _planted(LINE, (0.26,), 10, 1)
    fit = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk),
                       nuclear=KNuclearFit(CELL, 0.0, COV))
    moved = refine_kline(pk + 0.05, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk),
                         nuclear=KNuclearFit(CELL, 0.05, COV))
    assert moved.lambdas[0] == pytest.approx(fit.lambdas[0], abs=1e-9)


# ============================================================ the esd's source

def test_no_esd_is_invented():
    pk = _planted(LINE, (0.26,), 10, 1)
    fit = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS,
                       nuclear=KNuclearFit(CELL, 0.0, COV), partner_max_denominator=12)
    assert fit.outcome == "settled" and abs(fit.lambdas[0] - 0.26) < 2e-3
    assert fit.esd is None and fit.esd_basis is None and fit.covariance is None
    assert fit.chi2 is None and fit.partner.n_esd is None and fit.partner.close is None
    assert "every peak weighs the same" in fit.reason
    assert fit.rms_deg == pytest.approx(SIGMA, rel=0.6)


def _peak_list(pk, source):
    q = (2.0 * np.sin(np.radians(pk / 2.0)) / WAVELENGTH) ** 2
    esd = q_esd_of_two_theta(pk, np.full(len(pk), SIGMA), WAVELENGTH)
    return PeakList(peaks=[ObservedPeak(two_theta=float(x), two_theta_esd=SIGMA, intensity=1.0,
                                        intensity_esd=0.1, q=float(v), q_esd=float(e), fwhm=0.3,
                                        eta=0.0, group=i, n_in_group=1, chi2_red=1.0)
                           for i, (x, v, e) in enumerate(zip(pk, q, esd))],
                    wavelength=WAVELENGTH, two_theta_min=10.0, two_theta_max=140.0,
                    source=source)


def test_a_fitted_peak_list_brings_its_esds_and_a_typed_one_does_not():
    pk = _planted(LINE, (0.26,), 10, 1)
    want = refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=_esd(pk))
    fitted = refine_kline(_peak_list(pk, "fitted"), PNMA, LINE, 0.262, radius=RADIUS)
    assert fitted.esd == want.esd
    typed = refine_kline(_peak_list(pk, "positions"), PNMA, LINE, 0.262, radius=RADIUS)
    assert typed.esd is None and "marked as assumed and are not read" in typed.reason
    assert "assumed" not in refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS).reason


@pytest.mark.parametrize("bad", [0.0, -0.02, float("inf"), float("nan"), None])
def test_an_esd_that_is_no_weight_is_refused_by_peak(bad):
    pk = _planted(LINE, (0.26,), 10, 1)
    esd = _esd(pk)
    esd[3] = bad
    with pytest.raises(ValueError, match="peak 3 at"):
        refine_kline(pk, PNMA, LINE, 0.262, radius=RADIUS, esd_deg=esd)


# ============================================================ the scan

def test_the_score_at_a_fraction_is_score_kvectors():
    pk = _planted(LINE, (0.26,), 10, 1)
    windows = [(x, 0.05) for x in
               lattice_two_theta(PNMA.group, CELL, WAVELENGTH, 140.0, 10.0)]
    for exclude in ((), windows):
        scan = score_kline(pk, PNMA, LINE, [F(1, 4), F(18, 64), F(1, 2)], radius=RADIUS,
                           band_deg=5.0, exclude=exclude, harmonics=(1, 2))
        for i, lam in enumerate((F(1, 4), F(18, 64), F(1, 2))):
            one = score_kvector(pk, PNMA, (0, lam, 0), radius=RADIUS, band_deg=5.0,
                                exclude=exclude, harmonics=(1, 2))
            assert scan.scores[i] == pytest.approx(one.score, abs=1e-9)
            assert scan.n_matched[i] == one.n_matched


def test_a_scan_finds_the_planted_value_above_its_null_and_noise_does_not():
    grid = np.arange(0.002, 0.5, 0.002)
    pk = _planted(LINE, (0.26,), 10, 1)
    scan = score_kline(pk, PNMA, LINE, grid, radius=RADIUS, band_deg=5.0)
    assert scan.n_matched[129] == 10 and scan.points[129][0] == pytest.approx(0.26)
    # a 0.12° radius resolves λ to a few 1e-3 here, so the top is a plateau
    assert scan.points[int(np.argmax(scan.scores))][0] == pytest.approx(0.26, abs=0.006)
    assert scan.points == tuple((float(x),) for x in grid)          # never sorted
    null = kline_null(scan, n_shuffles=100, seed=3)
    assert null.n_at_or_above == 0
    assert null.sample == kline_null(scan, n_shuffles=100, seed=3).sample
    assert null.sample != kline_null(scan, n_shuffles=100, seed=4).sample
    # the negative arm: a shuffle scored as if it were the peaks is one of the sample
    noise = score_kline(null.shuffles[5], PNMA, LINE, grid, radius=RADIUS, band_deg=5.0)
    assert noise.scores.max() == pytest.approx(null.sample[5])
    assert kline_null(noise, n_shuffles=100, seed=11).n_at_or_above > 5


def test_the_step_shift_bounds_every_satellite_and_is_nearly_met():
    grid = [0.250, 0.262]
    scan = score_kline([50.0], PNMA, LINE, grid, radius=RADIUS, band_deg=5.0)
    (bound,) = scan.step_shift_deg
    q = ModulationVector.parse(LINE)
    rows = satellite_rows(PNMA.group, CELL, WAVELENGTH, (10.0, 140.0), q, (0.25,), (1,)).hklm
    model = kline._Line(PNMA, q, 0.0)
    at = [model.two_theta(rows.astype(float), np.array([x])) for x in grid]
    inside = (at[0] <= 140.0) & (at[1] <= 140.0)
    moved = np.abs(at[1] - at[0])[inside].max()
    assert 0.6 * bound < moved <= bound
    assert f"{bound:.3g}°" in scan.coverage and "0.12°" in scan.coverage
    assert score_kline([50.0], PNMA, LINE, [0.25], radius=RADIUS,
                       band_deg=5.0).step_shift_deg == (None,)


def test_two_directions_are_scanned_as_a_product():
    pk = _planted("(α,0,γ)", (0.17, 0.31), 14, 3)
    scan = score_kline(pk, PNMA, "(α,0,γ)", ([0.15, 0.17], [0.29, 0.31, 0.33]),
                       radius=RADIUS, band_deg=5.0)
    assert len(scan.points) == 6 and len(scan.step_shift_deg) == 2
    assert scan.points[int(np.argmax(scan.scores))] == (0.17, 0.31)


# ============================================================ what is refused

def test_nothing_is_ranked_and_no_extent_has_a_default():
    for record in (kline.KLineScores, kline.KLineNull, kline.KLineFit):
        assert not {"best", "top", "best_or_none"} & set(dir(record))
    for call, names in ((score_kline, ("lambdas", "radius", "band_deg")),
                        (kline_null, ("n_shuffles", "seed")),
                        (refine_kline, ("start", "radius"))):
        pars = inspect.signature(call).parameters
        assert all(pars[n].default is inspect.Parameter.empty for n in names)
    assert inspect.signature(refine_kline).parameters["partner_max_denominator"].default is None


def test_a_vector_of_numbers_is_not_a_line():
    for call in (lambda: refine_kline([50.0], PNMA, (0, 0.26, 0), 0.26, radius=RADIUS),
                 lambda: score_kline([50.0], PNMA, (0, 0.26, 0), [0.26], radius=RADIUS,
                                     band_deg=5.0)):
        with pytest.raises(TypeError, match="declare the line"):
            call()


def test_the_other_likely_misuses_are_refused_by_name():
    pk = _planted(LINE, (0.26,), 10, 1)

    def fit(q=LINE, start=0.26, parent=PNMA, **kw):
        return refine_kline(pk, parent, q, start, radius=RADIUS, **kw)

    with pytest.raises(ValueError, match="start = 0.0 .*k = 0"):
        fit(start=0)
    with pytest.raises(TypeError, match="start is None"):
        fit(start=None)
    with pytest.raises(ValueError, match="start gives 1 value"):
        fit(q="(α,0,γ)")
    with pytest.raises(ValueError, match="lambdas = 0.*k = 0"):
        score_kline(pk, PNMA, LINE, [0, 0.1], radius=RADIUS, band_deg=5.0)
    with pytest.raises(ValueError, match="one sequence of values for each"):
        score_kline(pk, PNMA, "(α,0,γ)", [0.1, 0.2], radius=RADIUS, band_deg=5.0)
    with pytest.raises(ValueError, match="same value twice"):
        score_kline(pk, PNMA, LINE, [0.1, 0.1], radius=RADIUS, band_deg=5.0)
    with pytest.raises(ValueError, match="one esd per peak"):
        fit(esd_deg=0.02)
    for bad in (0.25, True, None):
        with pytest.raises(TypeError, match="fractions holds .*exact value"):
            fit(fractions=(bad,))
    for bad in (True, None):
        with pytest.raises(TypeError, match="fractions is .*write a sequence"):
            fit(fractions=bad)
    assert fit(q="(α,0,γ)", start=(0.4, 0.25), fractions=((np.int64(1), "1/4"),)).outcome
    with pytest.raises(TypeError, match="fractions is a sequence"):
        fit(fractions="1/4")
    for bad in ("1/0", "a quarter"):
        with pytest.raises(ValueError, match="fractions holds .* not a rational"):
            fit(fractions=(bad,))
    with pytest.raises(ValueError, match="fractions=.* is a set"):
        fit(q="(α,0,γ)", start=(0.4, 0.25), fractions=({F(2, 5), F(1, 4)},))
    with pytest.raises(ValueError, match="nuclear.cell is"):
        fit(nuclear=KNuclearFit((5.741, *CELL[1:]), 0.0, COV))
    with pytest.raises(TypeError, match="must be a KNuclearFit"):
        fit(nuclear=CELL)
    for bad in (0, 2.5, True):
        with pytest.raises(ValueError, match="partner_max_denominator must be"):
            fit(partner_max_denominator=bad)
    with pytest.raises(TypeError, match="start is '1/4', a text"):
        refine_kline(pk, PNMA, LINE, "1/4", radius=RADIUS)
    with pytest.raises(TypeError, match="lambdas holds '1/4'"):
        score_kline(pk, PNMA, LINE, ["1/4"], radius=RADIUS, band_deg=5.0)
    with pytest.raises(ValueError, match="start=.* is a set"):
        fit(q="(α,0,γ)", start={0.17, 0.31})
    with pytest.raises(ValueError, match="lambdas=.* is a set"):
        score_kline(pk, PNMA, "(α,0,γ)", {(0.1, 0.2), (0.3, 0.4)}, radius=RADIUS, band_deg=5.0)
    flagged = _peak_list(pk, "fitted")
    flagged.peaks[1].flags.append("ghost_kbeta")
    with pytest.raises(ValueError, match=r"1 peak\(s\) of the list are flagged .*ghost_kbeta"):
        refine_kline(flagged, PNMA, LINE, 0.26, radius=RADIUS)
    with pytest.raises(ValueError, match="value in start"):
        fit(q="(0,1/4,0)")
    with pytest.raises(ValueError, match=r"1 peak\(s\) lie outside"):
        refine_kline([5.0], PNMA, LINE, 0.26, radius=RADIUS)
    other = KParent("P n m a", CELL, 1.5406, 10.0, 140.0)
    with pytest.raises(ValueError, match="2.41 Å and the parent has 1.5406 Å"):
        refine_kline(_peak_list(pk, "fitted"), other, LINE, 0.26, radius=RADIUS)
    with pytest.raises(TypeError, match="KLineScores"):
        kline_null(pk, n_shuffles=10, seed=1)


def test_a_covariance_that_contradicts_itself_or_the_symmetry_is_refused():
    with pytest.raises(ValueError, match="7 x 7"):
        KNuclearFit(CELL, 0.0, COV[:6, :6])
    with pytest.raises(ValueError, match="not a covariance matrix"):
        KNuclearFit(CELL, 0.0, -COV)
    with pytest.raises(ValueError, match="not a covariance matrix"):
        KNuclearFit(CELL, 0.0, -COV * 1e-4)            # small esds hide nothing
    loose = COV.copy()
    loose[0, 3] = loose[3, 0] = 5e-7                   # α is fixed and still varies with a
    with pytest.raises(ValueError, match="not a covariance matrix"):
        KNuclearFit(CELL, 0.0, loose)
    tetragonal = (3.57, 3.57, 12.43, 90.0, 90.0, 90.0)
    parent = KParent("I 4/m m m", tetragonal, WAVELENGTH, 10.0, 140.0)
    tied = COV.copy()
    tied[0, 1] = tied[1, 0] = tied[0, 0]
    x = _satellites(parent, "(α,0,0)", (0.57,))[:6]
    ok = refine_kline(x, parent, "(α,0,0)", 0.571, radius=RADIUS, esd_deg=_esd(x),
                      nuclear=KNuclearFit(tetragonal, 0.0, tied))
    assert ok.lambdas[0] == pytest.approx(0.57, abs=1e-6)
    with pytest.raises(ValueError, match="group I 4/m m m forbids"):
        refine_kline(x, parent, "(α,0,0)", 0.571, radius=RADIUS, esd_deg=_esd(x),
                     nuclear=KNuclearFit(tetragonal, 0.0, COV))
