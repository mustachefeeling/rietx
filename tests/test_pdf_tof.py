"""Time-of-flight neutron counts to S(Q), and what a fit makes of it (#192).

``tests/tof_counts.py`` makes the counts and shares nothing with rietx.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pytest

import rietx as rx
from rietx.model.pdf_tof import rod_collision, rod_transmission
from rietx.schemas.common import Parameter
from rietx.schemas.instrument import Instrument, ProfileTOF, TOFSource
from rietx.schemas.pdf import GaussianEnvelope, PDFInstrument, TOFCounts
from rietx.schemas.reduction import (
    BackgroundCorrection,
    BankReduction,
    BlankCorrection,
    PolynomialCorrection,
    PulseCorrection,
    ReductionModel,
    TOFReduction,
    VanadiumCorrection,
)
from rietx.schemas.structure import Atom, Cell, Phase, Structure
from tests import tof_counts as made

P = Parameter
R = np.arange(150, 2001) * 0.01
RUNS = ("sample", "can", "empty", "vanadium")


@lru_cache
def _expected(pulse=True):
    return {n: made.expected(n, pulse=pulse) for n in made.ANGLES}


def _runs(seed=None, pulse=True) -> dict:
    """The four runs, by name and bank; without a ``seed`` the counts are their means."""
    rng, edges = np.random.default_rng(seed), made.edges().tolist()
    out = {name: {} for name in RUNS}
    for n, counts in _expected(pulse).items():
        for name in RUNS:
            y = counts[name] if seed is None else rng.poisson(counts[name]).astype(float)
            out[name][n] = TOFCounts(edges=edges, intensity=y.tolist(),
                                     sigma=np.sqrt(np.maximum(y, 1)).tolist(),
                                     exposure=made.EXPOSURE[name], intensity_basis="counts")
    return out


def _calibration(pulse=True):
    out = {}
    for n, angle in made.ANGLES.items():
        a1, b0, b1 = made.rates(n) if pulse else (0, 0, 0)
        out[n] = Instrument(
            source=TOFSource(difc=P(value=made.difc(n)), two_theta_bank_deg=angle, l1_m=made.L1,
                             l2_m=made.L2, profile_tof=ProfileTOF(
                                 alpha0=P(value=0), alpha1=P(value=a1), beta0=P(value=b0),
                                 beta1=P(value=b1))))
    return out


def _model(pulse=True, **kw):
    return ReductionModel(**dict(
        radiation="neutron", composition={"Si": 1}, qmin=1.0, qmax=30.0,
        polynomial=PolynomialCorrection(r_poly=1.9), blanks={"can": BlankCorrection(scale=1.0)},
        tof=TOFReduction(vanadium=VanadiumCorrection(radius_mm=10 * made.RADIUS),
                         background=BackgroundCorrection(), pulse=PulseCorrection(on=pulse))) | kw)


def _reduce(runs, pulse=True, changes=None, model=None, **kw):
    given = dict(blanks={"can": runs["can"]}, vanadium=runs["vanadium"], background=runs["empty"],
                 calibration=_calibration(pulse)) | kw
    return rx.reduce_total_scattering(runs["sample"], model or _model(pulse), changes=changes,
                                      **given)


def _refine(sq, r=R):
    a = P(value=5.440)
    phase = Phase(name="diamond", space_group="F d -3 m:1", cell=Cell(
        a=a, b=a, c=a, alpha=P(value=90), beta=P(value=90), gamma=P(value=90)), atoms=[
        Atom(label="Si", species="Si", x=P(value=0.0), y=P(value=0.0), z=P(value=0.0),
             biso=P(value=0.7))])
    instrument = PDFInstrument(kind="pdf_neutron", broadening=rx.MultiplicativeBroadening(
        qbroad=P(value=0.01, min=0.0)),
                               envelope=GaussianEnvelope(qdamp=P(value=0.005, min=0.0)))
    return rx.refine_pdf(Structure(phases=[phase]), instrument,
                         rx.transform_sq(sq, qmax=30.0, r=r), sq=sq, extension=20.0,
                         stages=[["instrument.scale"],
                                 ["phases.0.cell.*", "instrument.broadening.qbroad"],
                                 ["phases.0.atoms.*.biso", "instrument.envelope.qdamp"]])


def _cell_and_biso(result):
    row = {p.path: p for p in result.parameters}
    (biso,) = (p for path, p in row.items() if path.endswith(".biso"))
    return row["phases.0.cell.a"], biso


def _off(runs, name, factor=1.0, **update):
    """``runs`` with one run's counts and esds times ``factor``, and ``update`` set on it."""
    return runs | {name: {n: one.model_copy(update=dict(
        intensity=[factor * y for y in one.intensity],
        sigma=[factor * s for s in one.sigma]) | update) for n, one in runs[name].items()}}


# -- the structure comes back ---------------------------------------------------

@pytest.mark.parametrize("pulse", [True, False], ids=["pulse", "even"])
def test_a_structure_comes_back_from_counts(pulse):
    exact = _cell_and_biso(_refine(_reduce(_runs(pulse=pulse), pulse)))
    assert exact[0].value == pytest.approx(made.CELL, rel=50e-6)
    assert exact[1].value == pytest.approx(made.BISO, rel=0.01)
    result = _refine(_reduce(_runs(3, pulse), pulse))
    assert result.statistics.esd_basis == "covariance"
    for row, true in zip(_cell_and_biso(result), (made.CELL, made.BISO), strict=True):
        assert abs(row.value - true) < 3 * row.stderr / np.sqrt(result.statistics.chi2_red)


def test_raw_vanadium_makes_the_atoms_shake_more():
    sq = _reduce(_runs(), changes={"tof.vanadium.absorption.on": False,
                                   "tof.vanadium.multiple_scattering.on": False})
    assert _cell_and_biso(_refine(sq))[1].value > 1.05 * made.BISO


@pytest.mark.parametrize("hkl", [(2, 2, 0), (4, 0, 0), (4, 4, 0)])
@pytest.mark.parametrize("bank", [2, 3])
def test_a_peak_lies_at_its_d_once_the_pulse_is_taken_out(bank, hkl):
    """The cell cannot say so: this pulse lags at some d, leads at others, and they cancel."""
    d = made.CELL / np.sqrt(np.dot(hkl, hkl))

    def off_by(sq):
        q, s = np.array(sq.banks[bank].q), np.array(sq.banks[bank].values)
        near = np.abs(q * d / (2 * np.pi) - 1) < 0.03
        ends = np.interp(q[near], q[near][[0, -1]], s[near][[0, -1]])
        return np.average(q[near], weights=s[near] - ends) * d / (2 * np.pi) - 1

    a1, b0, b1 = made.rates(bank)
    lag = (1 / (b0 + b1 / d**4) - d / a1) / (made.difc(bank) * d)
    assert lag > 3e-4
    grid = {"tof.q_step": 0.002, "qmax": 12.0}      # finer than the peaks are wide
    assert off_by(_reduce(_runs(), changes=grid)) == pytest.approx(0, abs=0.1 * lag)
    left_in = _reduce(_runs(), changes=grid | {"tof.pulse.on": False})
    assert off_by(left_in) == pytest.approx(-lag, rel=0.1)


# -- each step -------------------------------------------------------------------

def test_what_the_blanks_added_is_what_comes_off():
    """The can stands for itself alone, though the empty instrument is in its run too."""
    runs, rng = _runs(), np.random.default_rng(0)
    bare, full = {n: {} for n in RUNS}, {n: {} for n in RUNS}
    for n in made.ANGLES:
        rate = {name: np.array(runs[name][n].intensity) / made.EXPOSURE[name] for name in RUNS}
        empty = rate["empty"] * rng.uniform(0.5, 1.5, len(rate["empty"]))
        can = rate["can"] * rng.uniform(0.5, 1.5, len(empty))
        bare_rates = {"sample": rate["sample"], "can": 0 * can, "empty": 0 * empty,
                      "vanadium": rate["vanadium"]}
        full_rates = {"sample": rate["sample"] + 0.7 * can + empty, "can": can + empty,
                      "empty": empty, "vanadium": rate["vanadium"] + empty}
        for out, rates in ((bare, bare_rates), (full, full_rates)):
            for name, y in rates.items():
                out[name][n] = runs[name][n].model_copy(update={
                    "intensity": (y * made.EXPOSURE[name]).tolist()})
    off = {"tof.background.on": False, "blanks.can.on": False}
    without = _reduce(bare, changes=off)
    with_them = _reduce(full, changes={"blanks.can.scale": 0.7})
    # the vanadium's esds know the empty run, so its smooth curve moves within them
    assert np.allclose(with_them.values, without.values, atol=3e-3)
    wrong = _reduce(full, changes={"blanks.can.scale": 0.8})
    assert np.abs(np.subtract(wrong.values, without.values)).max() > 0.03


def test_the_esds_hold_each_run_by_its_net_share():
    """σ² is linear in the runs' own, by the square of what each is multiplied by."""
    runs = _runs()
    n_bins = len(made.edges()) - 1

    def only(name):
        quiet = runs
        for other in RUNS[:3]:
            flat = [made.EXPOSURE[other] * (1.0 if other == name else 1e-6)] * n_bins
            quiet = _off(quiet, other, sigma=flat)
        return np.array(_reduce(quiet, changes={"blanks.can.scale": 0.7}).sigma)

    sample = only("sample")
    assert np.allclose(only("can") / sample, 0.7, rtol=2e-3)
    assert np.allclose(only("empty") / sample, 0.3, rtol=2e-3)


def test_counts_and_exposure_go_together():
    runs = _runs(1)
    one = _reduce(runs)
    for name in RUNS:
        same = _off(runs, name, 2.0, exposure=2 * made.EXPOSURE[name])
        assert np.allclose(_reduce(same).values, one.values, rtol=1e-9)


def test_counts_and_their_density_reduce_to_the_same():
    runs, width = _runs(1), np.diff(made.edges())
    density = {name: {n: c.model_copy(update=dict(
        intensity=(np.array(c.intensity) / width).tolist(),
        sigma=(np.array(c.sigma) / width).tolist(), intensity_basis="density"))
        for n, c in run.items()} for name, run in runs.items()}
    assert np.allclose(_reduce(density).values, _reduce(runs).values, rtol=1e-9)


@pytest.mark.parametrize("bank", made.ANGLES)
def test_the_vanadium_is_what_neutrons_followed_one_by_one_make_of_it(bank):
    log_single, ratio = made.rod(bank)
    lam = np.array([0.4, 1.0, 2.0, 4.0])
    mu = made._V_ATOMS * (made._V_SCATTER + made._V_ABSORB * lam / 1.798)
    single = rod_transmission(mu, made.RADIUS, made.ANGLES[bank])
    assert np.allclose(single, np.exp(np.polyval(log_single, lam)), rtol=0.01)
    around = np.mean([rod_transmission(mu, made.RADIUS, a) for a in range(15, 180, 30)], axis=0)
    again = made._V_ATOMS * made._V_SCATTER / mu * rod_collision(mu, made.RADIUS, made.HEIGHT)
    # relative to all it scatters, which is what the beam is divided by
    assert np.allclose(around * again / (1 - again) / single, np.polyval(ratio, lam), atol=0.015)


def test_a_thin_rod_absorbs_by_its_mean_path():
    # a point of a disc is 8R/3π from its rim along any one direction, on average
    mu, radius = 1e-4, 0.5
    assert (1 - rod_transmission(mu, radius, 70.0)[0]) / mu == pytest.approx(
        2 * 8 * radius / (3 * np.pi), rel=1e-3)


def test_the_banks_average_to_the_merged_s_of_q():
    sq = _reduce(_runs(2))
    assert set(sq.banks) == set(made.ANGLES)
    q = np.array(sq.q)
    curves = {n: np.interp(q, b.q, b.values, left=np.nan, right=np.nan) for n, b in sq.banks.items()}
    low, high = np.nanmin(list(curves.values()), axis=0), np.nanmax(list(curves.values()), axis=0)
    assert (np.array(sq.values) > low - 1e-9).all() and (np.array(sq.values) < high + 1e-9).all()
    alone = _reduce(_runs(2), changes={"tof.banks": {1: BankReduction(on=False),
                                                     2: BankReduction(on=False)}, "qmin": 3.0})
    assert set(alone.banks) == {3}
    assert np.allclose(alone.banks[3].values, alone.values, rtol=1e-9)


# -- the record ------------------------------------------------------------------

def test_the_record_says_what_was_found_and_what_was_left():
    sq = _reduce(_runs(1))
    made_by = sq.record.reduction
    found = made_by.outcome.tof
    assert found.exposures["the sample"] == dict.fromkeys(made.ANGLES, 4.0)
    assert found.exposures["blanks['can']"][1] == 2.0
    assert "the sample's own absorption" in found.not_corrected
    for bank in found.banks.values():
        assert bank.difc_ratio == pytest.approx(1, abs=1e-4)
        assert bank.pulse_known and 0.8 < bank.vanadium_chi2 < 1.2
        assert bank.mu_r[0] < bank.mu_r[1]
    assert all(abs(one.ratio - 1) < 0.01 for one in found.overlaps) and len(found.overlaps) == 3
    a1, b0, b1 = made.rates(3)
    d = np.linspace(made.edges()[0], made.edges()[-1], 40001) / made.difc(3)
    lag = 1 / (b0 + b1 / d**4) - d / a1
    assert found.banks[3].pulse_shift == pytest.approx(np.abs(lag).max(), rel=2e-3)
    rod = made_by.tof.vanadium
    assert (rod.radius_mm.origin, rod.density.origin, rod.radius_mm.unit) == (
        "stated", "default", "mm")
    for part in (rod.absorption, rod.multiple_scattering, made_by.tof.pulse, made_by.tof.background):
        assert part.size > 0 and part.effect > 0
    assert type(sq).model_validate_json(sq.model_dump_json()) == sq
    again = rx.reduce_total_scattering(
        _runs(1)["sample"], made_by, blanks={"can": _runs(1)["can"]}, vanadium=_runs(1)["vanadium"],
        background=_runs(1)["empty"], calibration=_calibration())
    assert again.values == sq.values


@pytest.mark.parametrize("path", ["tof.vanadium.absorption.on",
                                  "tof.vanadium.multiple_scattering.on", "tof.pulse.on",
                                  "tof.background.on", "blanks.can.on", "polynomial.on"])
def test_each_correction_switches_off_and_had_said_how_much_it_did(path):
    grid = {"tof.q_step": 0.0138}       # without the pulse a bin has another width in Q
    on, off = _reduce(_runs(1), changes=grid), _reduce(_runs(1), changes=grid | {path: False})
    part = on.record.reduction
    for name in path.split(".")[:-1]:
        part = part[name] if isinstance(part, dict) else getattr(part, name)
    change = np.subtract(on.values, off.values)
    assert part.effect == pytest.approx(np.sqrt(np.mean(change**2)), rel=0.02)


def _swap(calibration):
    return calibration | {2: calibration[3], 3: calibration[2]}


def test_a_likely_mistake_moves_a_number_in_the_record():
    right = _reduce(_runs()).record.reduction.outcome.tof
    diameter = _reduce(_runs(), changes={"tof.vanadium.radius_mm": 20 * made.RADIUS})
    diameter = diameter.record.reduction.outcome.tof
    for n in made.ANGLES:
        assert diameter.banks[n].mu_r[1] == pytest.approx(2 * right.banks[n].mu_r[1], rel=1e-6)
    swapped = _reduce(_runs(), calibration=_swap(_calibration())).record.reduction.outcome.tof
    assert max(o.chi2 for o in swapped.overlaps) > 5 * max(o.chi2 for o in right.overlaps)
    unequal = _reduce(_off(_runs(), "can", exposure=1.0)).record.reduction.outcome.tof
    assert (right.exposures["blanks['can']"][1], unequal.exposures["blanks['can']"][1]) == (2, 1)
    with pytest.raises(ValueError, match="nothing is left of the vanadium .* exposures"):
        _reduce(_off(_runs(), "empty", exposure=1.0))


def _without(runs, name, bank):
    return {n: one for n, one in runs[name].items() if n != bank}


# -- the ends of a bank, and runs that are off --------------------------------------

def test_a_limit_past_what_a_bank_counted_is_its_own_end():
    """Else its last bins would keep nearly full weight, and the record would name a range
    nothing was counted in."""
    plain = _reduce(_runs(1))
    asked = _reduce(_runs(1), changes={"tof.banks": {
        n: BankReduction(qmin=0.1, qmax=60.0) for n in made.ANGLES}})
    np.testing.assert_array_equal(asked.values, plain.values)
    was, now = (one.record.reduction.outcome.tof for one in (plain, asked))
    assert (now.banks, now.overlaps) == (was.banks, was.overlaps)


def test_every_two_banks_that_share_a_range_are_compared():
    """However wide the bins a bank has where it is not used."""
    changes = {"tof.banks": {n: BankReduction(qmax=q) for n, q in {1: 10, 2: 18, 3: 32}.items()}}
    wide = [100.0, *made.edges()[1:].tolist()]
    runs = {name: {n: one.model_copy(update={"edges": wide}) for n, one in run.items()}
            for name, run in _runs(1).items()}
    found = _reduce(runs, changes=changes).record.reduction.outcome.tof.overlaps
    assert [(o.first, o.second) for o in found] == [(1, 2), (1, 3), (2, 3)]


def test_a_limit_inside_a_bin_does_not_move_the_banks_ratio():
    """Only bins used throughout are compared: a part of one that is not would count as 0."""
    # two limits between the same two bin centres, so the same bins are used
    q = 2 * np.pi * made.difc(2) / made.edges()[::-1]
    centre = (q[:-1] + q[1:]) / 2
    low, high = centre[(k := np.searchsorted(centre, 6.0)):k + 2]
    one, other = (_reduce(_runs(1), changes={"tof.banks": {2: BankReduction(qmin=float(
        low + part * (high - low)))}}).record.reduction.outcome.tof for part in (0.1, 0.9))
    assert one.banks[2].n_bins == other.banks[2].n_bins
    assert one.overlaps == other.overlaps


def test_a_rod_of_one_isotope_has_that_isotopes_mass():
    from rietx.model.pdf_tof import _rod
    args = 6.11, 1.0, 3.0, 40.0, 90.0, 0.5, 3.0
    natural, isotope = (_rod(((name, 1.0),), *args)[2](1.8) for name in ("V", "51V"))
    assert isotope == pytest.approx(natural, rel=0.05)


def test_the_pulse_is_sized_where_both_reductions_count():
    """Without the pulse a bank ends elsewhere, by up to its lag."""
    calibration = {3: _calibration()[3]}
    pulse = calibration[3].source.profile_tof       # rises faster and dies away slower
    pulse.alpha1.value, pulse.beta1.value = 4 * pulse.alpha1.value, 0.0
    end = _reduce(_runs(), calibration=calibration, changes=(only := {
        "tof.banks": {1: BankReduction(on=False), 2: BankReduction(on=False)},
        "qmin": 3.0})).record.reduction.outcome.tof.banks[3].qmax
    for qmax in (end - 0.02, end - 0.002):
        found = _reduce(_runs(), calibration=calibration, changes=only | {"qmax": qmax})
        assert found.record.reduction.tof.pulse.effect > 0


def test_a_run_that_is_off_is_recorded_and_not_asked_for_anything():
    runs, off = _runs(), {"tof.background.on": False}
    without = _reduce(runs, changes=off)
    lacking = _reduce(runs, background=_without(runs, "empty", 2), changes=off)
    assert lacking.values == without.values
    assert lacking.record.reduction.outcome.tof.background is not None
    dark = _off(runs, "can", sigma=[0.0] * (len(made.edges()) - 1))
    assert _reduce(dark, changes={"blanks.can.on": False}).values == _reduce(
        runs, changes={"blanks.can.on": False}).values
    with pytest.raises(ValueError, match="the background has nothing for bank 2"):
        _reduce(runs, background=_without(runs, "empty", 2))


def test_whether_the_pulse_comes_off_is_always_stated():
    with pytest.raises(ValueError, match="on"):
        PulseCorrection()


def test_a_part_of_a_record_put_in_a_new_part_can_be_edited():
    record = _reduce(_runs()).record.reduction
    tof = TOFReduction(vanadium=record.tof.vanadium, background=record.tof.background,
                       pulse=record.tof.pulse)
    tof.vanadium.radius_mm = 5.0
    assert (tof.vanadium.radius_mm.value, record.tof.vanadium.radius_mm.value) == (5, 3)
    with pytest.raises(ValueError, match="record of a reduction"):
        record.tof.vanadium.radius_mm = 5.0


def test_an_alloy_needs_its_own_density():
    alloy = dict(radius_mm=3.0, composition={"V": 0.95, "Nb": 0.05})
    with pytest.raises(ValueError, match="tof.vanadium.density: 6.11 g/cm³ is vanadium's"):
        _model(tof=TOFReduction(vanadium=VanadiumCorrection(**alloy)))
    model = _model(tof=TOFReduction(vanadium=VanadiumCorrection(**alloy, density=6.2)))
    assert model.tof.vanadium.density.origin == "stated"


# -- refusals ----------------------------------------------------------------------

@pytest.mark.parametrize("kw, said", [
    (dict(vanadium=None), "vanadium=, the vanadium run"),
    (dict(background=None), "background=, the run with nothing in the beam"),
    (dict(calibration=None), "an Instrument for each bank"),
    (dict(calibration={1: _calibration()[1]}), r"calibration= has nothing for banks 2, 3.*tof.banks.2.on"),
    (dict(calibration=_calibration(pulse=False)), "tof.pulse is on, and bank 1's calibration"),
    (dict(changes={"qmin": 0.05}), "no bank counts at Q = 0.05"),
    (dict(changes={"qmax": 80.0}), "bank 1 is used from"),
    (dict(changes={"tof.vanadium.radius_mm": None}), "the radius of the vanadium rod in mm"),
    (dict(changes={"tof.pulse": None}), "tof.pulse: PulseCorrection"),
    (dict(changes={"tof": None}), "the model has no tof"),
    (dict(changes={"tof.banks": {7: BankReduction()}}), r"names \[7\] and the sample has \[1, 2, 3\]"),
    (dict(changes={"tof.banks": {n: BankReduction(on=False) for n in made.ANGLES}}), "every bank is off"),
    (dict(changes={"tof.banks": {1: BankReduction(qmin=1.0, qmax=1.02)}}), "too few for its vanadium"),
    (dict(changes={"composition": {"Gd": 1}}), "resonance"),
    (dict(changes={"tof.vanadium.composition": {"Vv": 1}, "tof.vanadium.density": 6.0}),
     "tof.vanadium.composition.*Vv"),
    (dict(changes={"composition": {"Li7": 1}}), "composition=.*Li7"),
    (dict(changes={"gaps": "bridge"}), "gaps='bridge'"),
])
def test_what_cannot_be_reduced_is_refused(kw, said):
    with pytest.raises(ValueError, match=said):
        _reduce(_runs(), **kw)


def test_runs_that_are_not_banks_with_edges_are_refused():
    runs, wide = _runs(), made.edges()[::2]
    n = len(wide) - 1
    other = {b: TOFCounts(edges=wide.tolist(), intensity=[1.0] * n, sigma=[1.0] * n, exposure=1,
                          intensity_basis="counts") for b in made.ANGLES}
    with pytest.raises(ValueError, match="bank 1 of the vanadium has other bins"):
        _reduce(runs, vanadium=other)
    pattern = rx.PatternData(tof=[1.0, 2.0, 3.0], intensity=[1.0] * 3)
    with pytest.raises(TypeError, match="the vanadium is not a dict of bank number to TOFCounts"):
        _reduce(runs, vanadium=pattern)
    with pytest.raises(ValueError, match="sample is a dict of bank number"):
        rx.reduce_total_scattering(rx.PatternData(two_theta=[1.0, 2.0, 3.0], intensity=[1.0] * 3),
                                   _model(), blanks={"can": runs["can"]})
    dark = _off(runs, "can", sigma=[0.0] * (len(made.edges()) - 1))
    with pytest.raises(ValueError, match=r"bank 1 of blanks\['can'\] has .* bins .* esd is 0"):
        _reduce(dark)


def test_a_run_that_is_not_vanadium_is_refused():
    runs = _runs()
    with pytest.raises(ValueError, match="bank 1: nothing is left of the vanadium"):
        _reduce(runs, vanadium=runs["empty"])


@pytest.mark.parametrize("kw, said", [
    (dict(radiation="xray"), "are neutrons'"), (dict(wavelength=1.0), "a wavelength"),
    (dict(excluded_regions=[(1.0, 2.0)]), "tof.banks.<n>.qmin"),
    (dict(zero_shift=0.1), "tzero"),
    (dict(tof=TOFReduction(vanadium=VanadiumCorrection(radius_mm=0.0))), "radius_mm=0: it is above 0"),
    (dict(tof=TOFReduction(vanadium=VanadiumCorrection(composition={"V": 0}))), "each element"),
    (dict(tof=TOFReduction(banks={2: BankReduction(weight=0.0)})), "tof.banks.2.weight=0"),
])
def test_a_model_that_makes_no_sense_is_refused(kw, said):
    with pytest.raises(ValueError, match=said):
        _reduce(_runs(), model=_model(**kw))


@pytest.mark.parametrize("change, said", [
    (dict(edges=[1.0, 2.0, 3.0]), "n \\+ 1 edges"), (dict(edges=[1.0, 3.0, 2.0, 4.0]), "increasing"),
    (dict(intensity=[1.0, np.nan, 1.0]), "not finite"), (dict(exposure=0.0), "charge or monitor sum"),
])
def test_counts_that_make_no_sense_are_refused(change, said):
    with pytest.raises(ValueError, match=said):
        TOFCounts(**dict(edges=[1.0, 2.0, 3.0, 4.0], intensity=[1.0] * 3, sigma=[1.0] * 3,
                         exposure=1.0, intensity_basis="counts") | change)


# -- the reader --------------------------------------------------------------------

def _gsas(path, banks=(1,), bintype="TIME_MAP", steps=((1, 10000, 20), (4, 10060, 40)), n=8):
    """A GSAS file of counts, its steps in 100 ns ticks: 2 µs, then 4 µs from channel 4."""
    last = steps[-1][1] + (n - steps[-1][0]) * steps[-1][2]
    table = "".join(f"{v:8d}" for v in [*np.ravel(steps), last])
    lines = ["made up", f"TIME_MAP    1{3 * len(steps) + 1:5d}    1 TIME_MAP  100", table]
    for bank in banks:
        lines += [f"BANK {bank} {n} 2 {bintype} 1 ESD"]
        pairs = [f"{10.0 * bank + i:8.1f}{1.0 + i:8.1f}" for i in range(n)]
        lines += ["".join(pairs[:5]), "".join(pairs[5:])]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_the_reader_gives_every_bank_the_edges_its_file_states(tmp_path):
    runs = rx.read_tof_counts(_gsas(tmp_path / "run.gsa", banks=(1, 3)), exposure=2.5)
    assert set(runs) == {1, 3}
    # by hand: 1000 µs, three bins of 2, five of 4
    assert runs[1].edges == [1000, 1002, 1004, 1006, 1010, 1014, 1018, 1022, 1026]
    assert runs[3].intensity == [30.0 + i for i in range(8)]
    assert runs[3].sigma == [1.0 + i for i in range(8)]
    assert (runs[1].exposure, runs[1].intensity_basis) == (2.5, "counts")
    assert runs[1].metadata["source_file"] == "run.gsa"


def test_the_reader_refuses_edges_it_would_have_to_guess(tmp_path):
    with pytest.raises(ValueError, match="bank 1 is a RALF bank, which states no bin edges"):
        rx.read_tof_counts(_gsas(tmp_path / "b.gsa", bintype="RALF"), exposure=1)
    with pytest.raises(ValueError, match="bank 1 is in the file twice"):
        rx.read_tof_counts(_gsas(tmp_path / "c.gsa", banks=(1, 1)), exposure=1)
    with pytest.raises(ValueError, match="leaves a gap or an overlap"):
        rx.read_tof_counts(_gsas(tmp_path / "d.gsa", steps=((1, 10000, 20), (4, 10080, 40))), exposure=1)
    (tmp_path / "e.gsa").write_text("nothing here\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no BANK record"):
        rx.read_tof_counts(tmp_path / "e.gsa", exposure=1)


def test_a_channel_the_file_gives_no_esd_is_not_a_good_zero(tmp_path):
    """Its esd stays 0, which the reduction refuses by bank and number of bins."""
    text = _gsas(tmp_path / "f.gsa").read_text(encoding="utf-8").replace("    10.0     1.0", "     0.0     0.0")
    (tmp_path / "f.gsa").write_text(text, encoding="utf-8")
    assert rx.read_tof_counts(tmp_path / "f.gsa", exposure=1)[1].sigma[:2] == [0.0, 2.0]


def test_the_reader_says_what_it_did(tmp_path):
    path = _gsas(tmp_path / "g.gsa")
    path.write_text(path.read_text(encoding="utf-8").replace("BANK 1", "#BANK 1"), encoding="utf-8")
    said = []
    rx.read_tof_counts(path, exposure=1, diagnostics=said)
    assert [d.code for d in said] == ["GSAS_BANK_COMMENTED"]
    with pytest.raises(ValueError, match="h.gsa: bank 1: .*exposure=0"):
        rx.read_tof_counts(_gsas(tmp_path / "h.gsa"), exposure=0)


# -- the esds ------------------------------------------------------------------------

@pytest.mark.slow
def test_the_esds_cover_the_scatter_of_answers_from_counts():
    inside = []
    for seed in range(100):
        result = _refine(_reduce(_runs(seed)))
        inside += [abs(row.value - true) < row.stderr / np.sqrt(result.statistics.chi2_red)
                   for row, true in zip(_cell_and_biso(result), (made.CELL, made.BISO), strict=True)]
    assert np.mean(inside) == pytest.approx(0.68, abs=0.08)
