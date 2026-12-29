"""A powder in its can: absorption, the can as seen through it, multiple scattering, amounts.

``tests/tof_counts.py`` follows the neutrons one by one and shares nothing with rietx.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pytest

import rietx as rx
from rietx.model import pdf_tof
from rietx.model.pdf_tof import layer_collision, layer_transmission, rod_collision, rod_transmission
from rietx.schemas.pdf import GaussianEnvelope, PDFInstrument, TOFCounts
from rietx.schemas.reduction import (
    BackgroundCorrection,
    BlankCorrection,
    PolynomialCorrection,
    PulseCorrection,
    ReductionModel,
    ReductionNumber,
    SampleCan,
    SampleCorrection,
    TOFReduction,
    VanadiumCorrection,
)
from rietx.schemas.structure import Atom, Cell, Phase, Structure
from tests import tof_counts as made
from tests.test_pdf_tof import RUNS, P, R, _calibration, _cell_and_biso, _off

CAN = dict(blank="can", inner_radius_mm=10 * made.INNER, outer_radius_mm=10 * made.OUTER,
           composition={"V": 1})
WEIGHED = dict(amount="weighed", density=made.DENSITY, mass_g=made.MASS,
               fill_height_mm=10 * made.FILLED)
UNKNOWN = dict(amount="unknown", density=made.DENSITY, fill_height_mm=10 * made.FILLED)


@lru_cache
def _expected():
    return {n: made.expected_powder(n) for n in made.ANGLES}


def _runs(seed=None) -> dict:
    """The four runs, by name and bank; without a ``seed`` the counts are their means."""
    rng, edges = np.random.default_rng(seed), made.edges().tolist()
    out = {name: {} for name in RUNS}
    for n, counts in _expected().items():
        for name in RUNS:
            y = counts[name] if seed is None else rng.poisson(counts[name]).astype(float)
            out[name][n] = TOFCounts(edges=edges, intensity=y.tolist(),
                                     sigma=np.sqrt(np.maximum(y, 1)).tolist(),
                                     exposure=made.EXPOSURE[name], intensity_basis="counts")
    return out


def _model(sample=None, can=None, height=10 * made.HEIGHT, **kw):
    sample = dict(UNKNOWN if sample is None else sample)
    return ReductionModel(**dict(
        radiation="neutron", composition={"Pd": 1}, qmin=1.0, qmax=30.0,
        polynomial=PolynomialCorrection(r_poly=1.9), blanks={"can": BlankCorrection(scale=1.0)},
        tof=TOFReduction(
            vanadium=VanadiumCorrection(radius_mm=10 * made.RADIUS, **(
                {} if height is None else {"height_mm": height})),
            background=BackgroundCorrection(), pulse=PulseCorrection(on=False),
            sample=SampleCorrection(can=SampleCan(**CAN | (can or {})), **sample))) | kw)


def _reduce(runs, model=None, changes=None, **kw):
    given = dict(blanks={"can": runs["can"]}, vanadium=runs["vanadium"], background=runs["empty"],
                 calibration=_calibration(False)) | kw
    return rx.reduce_total_scattering(runs["sample"], model or _model(), changes=changes, **given)


def _refine(sq):
    a = P(value=3.896)
    phase = Phase(name="palladium", space_group="F m -3 m", cell=Cell(
        a=a, b=a, c=a, alpha=P(value=90), beta=P(value=90), gamma=P(value=90)), atoms=[
        Atom(label="Pd", species="Pd", x=P(value=0.0), y=P(value=0.0), z=P(value=0.0),
             biso=P(value=0.7))])
    instrument = PDFInstrument(kind="pdf_neutron", broadening=rx.MultiplicativeBroadening(
        qbroad=P(value=0.01, min=0.0)),
                               envelope=GaussianEnvelope(qdamp=P(value=0.005, min=0.0)))
    return rx.refine_pdf(Structure(phases=[phase]), instrument,
                         rx.transform_sq(sq, qmax=30.0, r=R), sq=sq, extension=20.0,
                         stages=[["instrument.scale"],
                                 ["phases.0.cell.*", "instrument.broadening.qbroad"],
                                 ["phases.0.atoms.*.biso", "instrument.envelope.qdamp"]])


def _found(sq):
    return sq.record.reduction.outcome.tof


def _neighbours(sq) -> float:
    """How many atoms the first shell of G(r) holds: ∫ r·G + 4πρr² over it.

    The transform starts at the data, and a crystal's S is 0 below them: that stretch, −(2/π)∫Q
    sin(Qr)dQ from 0 to 1 1/Å, is put back here. It is 0.66 of an atom."""
    gr = rx.transform_sq(sq, qmax=30.0, r=np.arange(2.25, 3.2501, 0.01))
    r = np.array(gr.r)
    g = np.array(gr.g) - 2 / np.pi * (np.sin(r) - r * np.cos(r)) / r**2
    return float(np.trapezoid(r * g + 4 * np.pi * made._PD_ATOMS * r**2, r))


# -- how much gets out -----------------------------------------------------------

#: Rouse, Cooper, York & Chakera (1970), Acta Cryst. A26, 682-691, Table 1(a): by μR, for
#: sin²θ from 0 to 0.7 in steps of 0.1
ROUSE = {0.1: (.8444, .8447, .8450, .8454, .8458, .8462, .8467, .8471),
         0.3: (.6043, .6064, .6087, .6111, .6136, .6162, .6189, .6217),
         0.5: (.4349, .4394, .4441, .4490, .4540, .4592, .4645, .4700),
         0.8: (.2687, .2764, .2843, .2924, .3005, .3087, .3171, .3257),
         1.0: (.1965, .2060, .2154, .2249, .2344, .2439, .2535, .2633)}


def test_a_rod_lets_out_what_rouse_tabulates():
    """At μR 0.8, sin²θ 0 the integral over the chords is 0.26855; 0.2687 is printed."""
    mu_r = np.array(list(ROUSE))
    for i, printed in enumerate(np.array(list(ROUSE.values())).T):
        angle = 2 * np.degrees(np.arcsin(np.sqrt(0.1 * i)))
        assert np.allclose(rod_transmission(mu_r, 1.0, angle), printed, atol=2e-4)


@pytest.mark.parametrize("inner, outer", [(0.45, 0.475), (0.29, 0.32)])
@pytest.mark.parametrize("angle", made.ANGLES.values())
def test_powder_and_can_let_out_what_an_even_count_of_points_does(inner, outer, angle):
    """The generator's paths, at points of equal area and not on rietx's nodes."""
    phi = (np.arange(181) + 0.37) * 2 * np.pi / 181
    out = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle)), 0.0])
    for layer, (low, high) in enumerate([(0, inner), (inner, outer)]):
        r = np.sqrt(low**2 + (high**2 - low**2) * (np.arange(400) + 0.5) / 400)
        x = np.array([np.outer(r, np.cos(phi)).ravel(), np.outer(r, np.sin(phi)).ravel()])
        x = np.array([*x, np.zeros(x.shape[1])])
        wall = powder = 0.0
        for way in ([-1.0, 0.0, 0.0], out):
            way = np.array(way)[:, None] * np.ones(x.shape[1])
            near, within, far = made.stretches(x, way, inner, outer, top=1.0)[0]
            wall, powder = wall + near + far, powder + within
        for mu, metal in [(0.2, 0.4), (1.5, 0.8), (4.0, 2.0), (0.0, 0.8)]:
            counted = np.mean(np.exp(-mu * powder - metal * wall))
            found = layer_transmission([[mu], [metal]], [inner, outer], layer, angle)[0]
            assert found == pytest.approx(counted, rel=2e-3)


def test_two_layers_of_one_metal_are_one_rod():
    mu, radii, share = np.array([0.3, 1.0, 3.0]), [0.45, 0.475], (0.45 / 0.475)**2
    one = [layer_transmission([mu, mu], radii, layer, 70.0) for layer in (0, 1)]
    assert np.allclose(share * one[0] + (1 - share) * one[1], rod_transmission(mu, 0.475, 70.0),
                       rtol=1e-5)
    one = [layer_collision([mu, mu], radii, 3.0, layer).sum(axis=1) for layer in (0, 1)]
    assert np.allclose(share * one[0] + (1 - share) * one[1], rod_collision(mu, 0.475, 3.0),
                       rtol=2e-5)


@pytest.mark.parametrize("angle", made.ANGLES.values())
def test_a_can_that_takes_nothing_leaves_a_rod_of_powder(angle):
    """A_s,s of Paalman & Pings, and no powder leaves the empty can: G is 1."""
    mu, none = np.array([0.3, 1.0, 3.0]), np.zeros(3)
    assert np.allclose(layer_transmission([mu, none], [0.45, 0.475], 0, angle),
                       rod_transmission(mu, 0.45, angle), rtol=1e-12)
    what = pdf_tof._specimen(_model())
    _, log_shading, both, own, _ = pdf_tof._at(
        pdf_tof._in_can(what, angle, 0.2, 5.8), 0.0, np.array([0.4, 2.0]), 0.2, 5.8)
    assert np.allclose(log_shading, 0, atol=1e-9)
    assert (0 < both).all() and (own > 0).all()


def test_a_mixed_powder_counts_all_that_it_scatters():
    """V2O5 by hand: σ_s holds the incoherent part, ⟨b⟩² the mean length, and ∫Q²I the density."""
    runs = _runs()
    model = _model(UNKNOWN | {"density": 3.36, "packing": 0.4}, composition={"V": 2, "O": 5})
    held = pdf_tof.TOFRuns(runs["sample"], model, {"can": runs["can"]}, runs["vanadium"],
                           runs["empty"], _calibration(False))
    scatter = (2 * (0.0184 + 5.08) + 5 * (4.232 + 0.0008)) / 7      # barn, Sears (1992)
    length = (2 * -0.3824 + 5 * 5.803) / 7                          # fm
    level, whole = held.expected
    assert level[0] == pytest.approx(100 * scatter / (4 * np.pi * length**2), rel=2e-3)
    atoms = 3.36 / ((2 * 50.9415 + 5 * 15.999) / 7) * 0.602214
    assert whole == pytest.approx(level[0] * (30**3 - 1) / 3 - 2 * np.pi**2 * atoms, rel=1e-3)
    assert whole < level[0] * (30**3 - 1) / 3


def test_a_neutron_goes_from_powder_to_can_as_often_as_back():
    """Σ_i V_i P_ij = Σ_j V_j P_ji: a path is the same length both ways."""
    mus, radii = [[0.8], [0.5]], [0.45, 0.475]
    there, back = (layer_collision(mus, radii, 3.0, layer)[0] for layer in (0, 1))
    volume = radii[0]**2, radii[1]**2 - radii[0]**2
    assert mus[0][0] * volume[0] * there[1] == pytest.approx(
        mus[1][0] * volume[1] * back[0], rel=2e-3)


@pytest.mark.parametrize("bank", made.ANGLES)
def test_it_is_what_neutrons_followed_one_by_one_make_of_it(bank):
    """Followed in the can as it stands, with bare wall above the powder."""
    what = pdf_tof._specimen(_model())
    lam, filled = np.array([0.4, 1.0, 2.0, 4.0]), made.FILLED / made.HEIGHT
    log_out, log_shading, both, own, _ = pdf_tof._at(
        pdf_tof._in_can(what, made.ANGLES[bank], 0.2, 5.8), made.PACKING, lam, 0.2, 5.8)
    full, bare = ([np.polyval(row, lam) for row in made.powder_in_can(bank, powder=powder).T]
                  for powder in (True, False))
    powder = filled * pdf_tof._scatterers(what, made.PACKING) * np.exp(log_out)
    assert np.allclose(full[0], powder, rtol=0.01)
    assert np.allclose(full[1], bare[1] * (1 - filled + filled * np.exp(log_shading)), rtol=0.015)
    # what is left of it after the can's own went with the empty can, over what it is taken from
    left = full[2] - bare[2] * (1 - filled + filled * np.exp(log_shading))
    assert np.allclose(filled * (both - np.exp(log_shading) * own) / powder, left / full[0],
                       atol=0.01)


# -- the structure and the amounts come back ---------------------------------------

def test_a_structure_comes_back_from_an_absorbing_powder_of_unknown_amount():
    sq = _reduce(_runs())
    cell, biso = _cell_and_biso(_refine(sq))
    assert cell.value == pytest.approx(made.PD_CELL, rel=50e-6)
    assert biso.value == pytest.approx(made.PD_BISO, rel=0.01)
    found = _found(sq).sample
    assert found.packing.value == pytest.approx(made.PACKING, rel=0.03)
    assert (found.packing.origin, found.normalisation) == ("tuned", None)
    assert sq.record.scale_is == "arbitrary"
    assert "the amount of powder is not known" in found.not_absolute
    left_in = _reduce(_runs(), changes={"tof.sample": None})
    assert _cell_and_biso(_refine(left_in))[1].value < 0.97 * made.PD_BISO


def test_a_weighed_powder_has_a_scale_and_a_coordination_number():
    changes = {"polynomial.on": False, "tof.sample": SampleCorrection(can=SampleCan(**CAN), **WEIGHED)}
    sq = _reduce(_runs(), changes=changes)
    found = _found(sq).sample
    assert (sq.record.scale_is, found.not_absolute) == ("absolute", [])
    assert found.packing.value == pytest.approx(made.PACKING, rel=1e-3)
    assert (found.packing.origin, sq.record.reduction.outcome.level.origin) == ("computed", "computed")
    assert found.normalisation == pytest.approx(1, abs=0.01)
    assert _neighbours(sq) == pytest.approx(12, rel=0.02)
    scale = next(p for p in _refine(sq).parameters if p.path == "instrument.scale")
    assert scale.value == pytest.approx(1, abs=0.03)


def test_the_polynomial_takes_atoms_off_a_shell_and_not_off_a_fit():
    """What the manual says of a coordination number, and why it is read without one."""
    sq = _reduce(_runs(), _model(WEIGHED))
    assert sq.record.reduction.polynomial.on and sq.record.scale_is == "absolute"
    assert _neighbours(sq) == pytest.approx(9.7, abs=0.1)
    scale = next(p for p in _refine(sq).parameters if p.path == "instrument.scale")
    assert scale.value == pytest.approx(1, abs=0.03)


@pytest.mark.parametrize("off, misses", [
    ("absorption", "normalisation"), ("can_shading", "normalisation"),
    ("multiple_scattering", "normalisation")])
def test_a_weighed_powder_shows_what_is_left_in(off, misses):
    sq = _reduce(_runs(), _model(WEIGHED), changes={f"tof.sample.{off}.on": False})
    found = _found(sq).sample
    assert abs(getattr(found, misses) - 1) > 0.02
    assert found.not_absolute == [f"tof.sample.{off} is off"]
    assert sq.record.scale_is == "arbitrary"


def test_a_wrong_mass_moves_the_normalisation():
    sq = _reduce(_runs(), _model(WEIGHED | {"mass_g": 1.2 * made.MASS}))
    assert _found(sq).sample.normalisation < 0.9


# -- the record --------------------------------------------------------------------

def test_a_reduction_without_a_sample_says_so_and_with_one_says_what_is_left():
    before = _found(_reduce(_runs(1), changes={"tof.sample": None}))
    after = _found(_reduce(_runs(1)))
    assert before.sample is None and before.banks[1].sample_transmission is None
    gone = [what for what in before.not_corrected if what not in after.not_corrected]
    assert gone == ["the sample's own absorption", "the sample's multiple scattering",
                    "what the sample and its can shade of each other"]
    for bank in after.banks.values():
        assert bank.sample_mu_r[0] < bank.sample_mu_r[1]
        assert 1 > bank.sample_transmission[0] > bank.sample_transmission[1] > 0
        assert 1 > bank.can_shading[0] > bank.can_shading[1] > 0
        assert bank.sample_multiple_ratio[0] > 0
    assert after.sample.assumed == ["the beam is wider than the can and the vanadium rod: "
                                    "tof.sample.beam_width_mm was not given"]


def test_a_record_reduces_to_the_same_again():
    runs = _runs(1)
    sq = _reduce(runs)
    assert type(sq).model_validate_json(sq.model_dump_json()) == sq
    assert _reduce(runs, sq.record.reduction).values == sq.values


@pytest.mark.parametrize("sample", [UNKNOWN, WEIGHED], ids=["unknown", "weighed"])
@pytest.mark.parametrize("part", ["absorption", "can_shading", "multiple_scattering"])
def test_each_switches_off_and_had_said_how_much_it_did(sample, part):
    on = _reduce(_runs(1), _model(sample))
    off = _reduce(_runs(1), _model(sample), changes={f"tof.sample.{part}.on": False})
    said = getattr(on.record.reduction.tof.sample, part)
    change = np.subtract(on.values, off.values)
    assert said.size > 0 and said.effect == pytest.approx(np.sqrt(np.mean(change**2)), rel=1e-6)
    done = getattr(off.record.reduction.tof.sample, part)
    assert (done.size, done.effect) == (None, None)


def test_the_last_part_that_is_on_had_said_what_leaving_it_out_does():
    """Without it the level is fitted again, and that is most of the change."""
    others = {f"tof.sample.{part}.on": False for part in ("can_shading", "multiple_scattering")}
    for sample in (UNKNOWN, UNKNOWN | {"packing": made.PACKING}):
        on = _reduce(_runs(1), _model(sample), changes=others)
        off = _reduce(_runs(1), _model(sample), changes=others | {"tof.sample.absorption.on": False})
        said = on.record.reduction.tof.sample.absorption
        change = np.subtract(on.values, off.values)
        assert said.effect == pytest.approx(np.sqrt(np.mean(change**2)), rel=1e-6)
        assert said.effect > 2 * said.size


@pytest.mark.parametrize("changes, said", [
    ({"blanks.can.scale": 0.9}, "blanks.can.scale is 0.9, not 1"),
    ({"tof.background.scale": 0.9}, "tof.background.scale is 0.9, not 1"),
    ({"blanks.can.scale": 0.0}, "no run of the empty can is subtracted"),
    ({"tof.sample.mass_g": ReductionNumber(value=made.MASS, origin="tuned")}, "tof.sample.mass_g is tuned"),
    ({"tof.sample.can.outer_radius_mm": ReductionNumber(value=10 * made.OUTER, origin="refined")},
     "tof.sample.can.outer_radius_mm is refined"),
    ({"tof.vanadium.radius_mm": ReductionNumber(value=3.0, origin="tuned")}, "tof.vanadium.radius_mm is tuned"),
])
def test_a_scale_that_was_adjusted_is_not_called_absolute(changes, said):
    assert _reduce(_runs(1), _model(WEIGHED)).record.scale_is == "absolute"
    sq = _reduce(_runs(1), _model(WEIGHED), changes=changes)
    assert sq.record.scale_is == "arbitrary"
    assert said in _found(sq).sample.not_absolute


def test_a_second_blank_that_is_off_is_named():
    runs, two = _runs(1), {name: BlankCorrection(scale=1.0) for name in ("can", "shield")}
    two["shield"].on = False
    sq = _reduce(runs, _model(WEIGHED, blanks=two),
                 blanks={"can": runs["can"], "shield": runs["empty"]})
    assert _found(sq).sample.not_absolute == ["blanks.shield is off"]
    assert sq.record.scale_is == "arbitrary"


def test_what_could_not_have_been_tuned_without_it_has_no_effect_on_record():
    part = _reduce(_runs(1)).record.reduction
    assert part.blanks["can"].effect is None and part.blanks["can"].size > 0


def test_a_tuned_powder_ends_at_one_without_a_polynomial():
    """The level fitted to y is <y>/<y²>, which this crystal's Bragg peaks pull down."""
    with_, without = (_reduce(_runs(), changes={"polynomial.on": on}) for on in (True, False))
    for sq in (with_, without):
        q, s = np.asarray(sq.q), np.asarray(sq.values)
        assert s[q > 0.75 * q[-1]].mean() == pytest.approx(1, abs=0.01)
    scale = next(p for p in _refine(without).parameters if p.path == "instrument.scale")
    assert scale.value == pytest.approx(1, abs=0.03)
    assert without.record.scale_is == with_.record.scale_is == "arbitrary"
    # so what the polynomial takes there is what the corrections left (measured 0.004), where
    # over the fitted level it takes 0.89 at every Q
    taken = (np.subtract(without.values, with_.values))[np.asarray(with_.q) > 8]
    assert np.sqrt(np.mean(taken**2)) < 0.02


def test_with_all_three_off_nothing_but_the_record_differs():
    parts = ("absorption", "can_shading", "multiple_scattering")
    off = _reduce(_runs(1), changes={f"tof.sample.{part}.on": False for part in parts})
    without = _reduce(_runs(1), changes={"tof.sample": None})
    assert (off.values, off.sigma) == (without.values, without.sigma)
    assert (_found(off).sample.packing, _found(off).sample.normalisation) == (None, None)
    effects = [sq.record.reduction.blanks["can"].effect for sq in (off, without)]
    assert effects[0] == effects[1] > 0


def test_nothing_is_tuned_where_no_part_needs_it():
    """With all three off no packing is used, so none has to be found."""
    parts = ("absorption", "can_shading", "multiple_scattering")
    off = {f"tof.sample.{part}.on": False for part in parts}
    sq = _reduce(_runs(1), changes=off | {"tof.background.on": False})
    assert _found(sq).sample.packing is None


def test_a_stated_packing_is_kept_and_its_level_reported():
    sq = _reduce(_runs(), _model(UNKNOWN | {"packing": made.PACKING}))
    found = _found(sq).sample
    assert (found.packing.value, found.packing.origin) == (made.PACKING, "stated")
    assert found.normalisation == pytest.approx(1, abs=0.01)
    assert sq.record.scale_is == "arbitrary"


def test_a_powder_higher_than_the_beam_fills_it():
    full = _reduce(_runs(1), _model(UNKNOWN | {"fill_height_mm": 10 * made.HEIGHT}))
    over = _reduce(_runs(1), _model(UNKNOWN | {"fill_height_mm": 70.0}))
    unsaid = _reduce(_runs(1), _model({k: v for k, v in UNKNOWN.items() if k != "fill_height_mm"}))
    assert full.values == over.values == unsaid.values
    assert any("the rest of its 70 mm is outside it" in one for one in _found(over).sample.assumed)
    assert any("fill_height_mm was not given" in one for one in _found(unsaid).sample.assumed)
    beam = _reduce(_runs(1), _model(height=None))
    assert any("tof.vanadium.height_mm was not given" in one
               for one in _found(beam).sample.assumed)


def test_no_run_of_the_empty_can_is_warned_of():
    sample = UNKNOWN | {"packing": made.PACKING}
    sq = _reduce(_runs(), _model(sample, can={"blank": None}, blanks={}), blanks=None)
    assert [d.code for d in sq.diagnostics] == ["PDF_CAN_NOT_SUBTRACTED"]
    assert "what the sample and its can shade of each other" in _found(sq).not_corrected
    assert _found(sq).sample.not_absolute == ["the amount of powder is not known",
                                              "no run of the empty can is subtracted"]
    sq = _reduce(_runs(), _model(sample), changes={"blanks.can.on": False})
    assert [d.code for d in sq.diagnostics] == ["PDF_CAN_NOT_SUBTRACTED"]
    with pytest.raises(ValueError, match="no run of the empty can"):
        _reduce(_runs(), changes={"blanks.can.scale": 0.0})


# -- powders that absorb -----------------------------------------------------------

def _strong(composition, density, packing):
    """The runs and model of a powder that scatters evenly and fills the can to ``packing``:
    what rietx's own forward terms make of it, so it tests the tuning and not the terms."""
    runs = _runs()
    model = _model(UNKNOWN | {"density": density}, composition=composition)
    held = pdf_tof.TOFRuns(runs["sample"], model, {"can": runs["can"]}, runs["vanadium"],
                           runs["empty"], _calibration(False))
    even = held.expected[1] / float(held.width @ held.q**2) / held._per_atom(model, packing)
    sample = {}
    for bank in held.banks:
        beam = bank.beam(model)
        kept = bank._powder(model, packing, *beam["ends"])
        empty, can = bank.counts["the background"], bank.counts["blanks['can']"]
        rate = (even * held.mean[0]**2 * kept["out"] + kept["more"]) * beam["flux"]
        rate = np.where(bank.used, rate, 0) + empty + (
            1 - kept["filled"] + kept["filled"] * kept["shading"]) * (can - empty)
        run = runs["sample"][bank.number]
        counts = rate[::-1] * np.diff(run.edges) * run.exposure
        sample[bank.number] = run.model_copy(update={
            "intensity": counts.tolist(), "sigma": np.sqrt(np.maximum(counts, 1)).tolist()})
    return {**runs, "sample": sample}, model


def test_a_tuning_finds_the_packing_of_a_powder_that_absorbs_so_much_that_more_scatters_less():
    runs, model = _strong({"6Li": 1, "F": 1}, 2.6, 0.1)
    sq = _reduce(runs, model)
    assert _found(sq).sample.packing.value == pytest.approx(0.1, rel=1e-3)
    # without the can's shading more is subtracted than was counted, so there is no S(Q) to compare
    shading = sq.record.reduction.tof.sample.can_shading
    assert shading.size > 0 and shading.effect is None


@pytest.mark.parametrize("packing", [0.1, 0.15])
def test_two_packings_that_do_are_refused_as_two(packing):
    """At 0.15 both lie between two of the packings that are tried."""
    runs, model = _strong({"B": 1, "N": 1}, 2.1, packing)
    with pytest.raises(ValueError, match="2 packings between"):
        _reduce(runs, model)


@pytest.mark.parametrize("composition, density", [({"6Li": 1, "F": 1}, 2.6), ({"Au": 1}, 19.3)])
def test_what_is_interpolated_for_a_strong_absorber_is_what_is_worked_out(composition, density):
    model = _model(UNKNOWN | {"density": density}, composition=composition)
    what = pdf_tof._specimen(model, 5.8)
    lam = np.array([0.3, 1.7, 4.4])
    for share in (0.1, 0.55, 0.95):
        mu = pdf_tof._attenuation(what.powder, what.solid * what.top * share, lam)
        assert what.inner * mu.max() < pdf_tof.MOST_ABSORBING
        metal = pdf_tof._attenuation(what.can, what.metal, lam)
        found = pdf_tof._at(pdf_tof._in_can(what, 90.0, 0.2, 5.8), share, lam, 0.2, 5.8)[0]
        worked_out = layer_transmission([mu, metal], [what.inner, what.outer], 0, 90.0)
        assert np.allclose(np.exp(found), worked_out, rtol=1e-3)


def test_a_powder_nothing_gets_out_of_is_refused():
    sample = UNKNOWN | {"density": 2.6, "packing": 0.6}
    with pytest.raises(ValueError, match="next to nothing gets out of it. Absorption is worked out up to 20"):
        _reduce(_runs(1), _model(sample, composition={"6Li": 1, "F": 1}))


# -- refusals ----------------------------------------------------------------------

@pytest.mark.parametrize("sample, can, said", [
    ({"packing": P(value=1.2, max=2.0)}, {}, "tof.sample.packing=1.2: it is the share"),
    ({"packing": 1.2}, {}, r"packing: value 1.2 lies outside bounds \[0.0, 1.0\]"),
    ({"mass_g": 3.0}, {}, "mass_g=3 with amount='unknown'"),
    (WEIGHED | {"packing": 0.5}, {}, "packing=0.5 with amount='weighed'"),
    (WEIGHED | {"mass_g": 30.0}, {}, "is packed to 1.31 of the crystal's"),
    ({"beam_width_mm": 9.0}, {}, "beam_width_mm=9: the can is 9.5 mm across"),
    ({"beam_width_mm": 5.0}, {}, "the vanadium rod is 6 mm across"),
    ({}, {"inner_radius_mm": 5.0}, "inner_radius_mm=5 and outer_radius_mm=4.75"),
    ({}, {"blank": "tin"}, "can.blank='tin': blanks has 'can'"),
    ({}, {"composition": {"Ti": 1}}, "tof.sample.can.density: 6.11"),
    ({"density": 0.0}, {}, "tof.sample.density=0: it is above 0"),
])
def test_a_powder_that_makes_no_sense_is_refused(sample, can, said):
    with pytest.raises(ValueError, match=said):
        _reduce(_runs(), _model(UNKNOWN | sample if "amount" not in sample else sample, can))


@pytest.mark.parametrize("sample, can, height, said", [
    ({"density": None}, {}, 40.0, "tof.sample.density, of the crystal"),
    ({}, {"inner_radius_mm": None}, 40.0, "tof.sample.can.inner_radius_mm, in mm"),
    ({}, {"composition": None}, 40.0, "tof.sample.can.composition, the metal"),
    (WEIGHED | {"mass_g": None}, {}, 40.0, "tof.sample.mass_g"),
    (WEIGHED | {"fill_height_mm": None}, {}, 40.0, "tof.sample.fill_height_mm"),
    (WEIGHED, {}, None, "tof.vanadium.height_mm, the beam's height"),
    ({}, {"blank": None}, 40.0, "tof.sample.packing, because no run of the empty can"),
])
def test_what_is_missing_is_named(sample, can, height, said):
    with pytest.raises(ValueError, match=said):
        _reduce(_runs(), _model(UNKNOWN | sample if "amount" not in sample else sample, can, height))


def test_tuning_needs_the_empty_instrument_off_the_counts():
    with pytest.raises(ValueError, match="tof.sample.packing, because the empty instrument"):
        _reduce(_runs(), changes={"tof.background.on": False})


def test_tuning_needs_every_blank_off_the_counts():
    runs, two = _runs(1), {name: BlankCorrection(scale=1.0) for name in ("can", "shield")}
    blanks = {"can": runs["can"], "shield": runs["empty"]}
    given = _reduce(runs, _model(blanks=two), blanks=blanks)
    assert given.record.reduction.blanks["shield"].effect is None
    for change in ({"blanks.shield.on": False}, {"blanks.shield.scale": 0.0}):
        with pytest.raises(ValueError, match="tof.sample.packing, because blanks.shield is not"):
            _reduce(runs, _model(blanks=two), blanks=blanks, changes=change)


def test_a_gap_between_the_banks_is_named_before_any_packing_is_tuned():
    runs = _runs()
    runs = _off(runs, "sample", 3.0)        # which no packing can make up for
    with pytest.raises(ValueError, match="no bank counts at Q"):
        _reduce(runs, changes={"qmax": 60.0, "tof.q_step": 0.02})


def test_a_tuning_over_part_of_the_range_finds_the_same_packing():
    """What the density calls for is counted only where a bank counts."""
    runs, model = _runs(), _model()
    held = pdf_tof.TOFRuns(runs["sample"], model, {"can": runs["can"]}, runs["vanadium"],
                           runs["empty"], _calibration(False))
    whole = held.reduce(model)["packing"]
    for bank in held.banks:
        bank.weight = np.where(bank.q < 24, bank.weight, 0.0)
    part = held.reduce(model, everywhere=False)
    assert not part["has"].all()
    assert part["packing"] == pytest.approx(whole, rel=0.01)


def test_the_multiple_scattering_of_a_can_taken_off_in_part_goes_in_part():
    """With the shading off the can's scale is what the powder lets through of it."""
    runs, model = _runs(), _model(WEIGHED)
    held = pdf_tof.TOFRuns(runs["sample"], model, {"can": runs["can"]}, runs["vanadium"],
                           runs["empty"], _calibration(False))
    bank = held.banks[0]
    ends = bank.beam(model)["ends"]

    def more(scale, shading):
        tof = model.tof.model_copy(update={"sample": model.tof.sample.model_copy(update={
            "can_shading": rx.CanShading(on=shading)})})
        one = model.model_copy(update={"tof": tof, "blanks": {"can": BlankCorrection(scale=scale)}})
        return bank._powder(one, made.PACKING, *ends)["more"][bank.used]

    none, half, whole = (more(scale, False) for scale in (0.0, 0.5, 1.0))
    assert np.allclose(none - half, half - whole, rtol=1e-9) and (none > whole).all()
    # with it on the scale only puts an exposure right, and all of the can has gone
    assert np.array_equal(more(0.9, True), more(1.0, True))


def test_a_can_whose_blank_is_not_said_is_refused():
    with pytest.raises(ValueError, match="blank"):
        SampleCan(inner_radius_mm=4.5, outer_radius_mm=4.75, composition={"V": 1})
    with pytest.raises(ValueError, match="amount"):
        SampleCorrection()


def test_a_level_no_packing_reaches_is_refused():
    runs = _runs()
    with pytest.raises(ValueError, match="with the can packed solid, the powder still has"):
        _reduce(_off(runs, "sample", 3.0))


def test_the_cans_scale_cannot_be_freed_beside_the_polynomial():
    with pytest.raises(ValueError, match="no fit refines one yet, and it could not be freed beside the polynomial"):
        BlankCorrection(scale=P(value=1.0, vary=True))
    with pytest.raises(ValueError, match="no fit refines one yet") as other:
        VanadiumCorrection(radius_mm=P(value=3.0, vary=True))
    assert "polynomial" not in str(other.value)


def test_a_can_of_a_metal_with_resonances_is_refused():
    with pytest.raises(ValueError, match="resonance"):
        _reduce(_runs(), _model(can={"composition": {"Cd": 1}, "density": 8.65}))


# -- the esds ----------------------------------------------------------------------

@pytest.mark.slow
def test_the_esds_cover_the_scatter_of_answers_from_an_absorbing_powder():
    inside = []
    for seed in range(100):
        result = _refine(_reduce(_runs(seed)))
        inside += [abs(row.value - true) < row.stderr / np.sqrt(result.statistics.chi2_red)
                   for row, true in zip(_cell_and_biso(result), (made.PD_CELL, made.PD_BISO),
                                        strict=True)]
    assert np.mean(inside) == pytest.approx(0.68, abs=0.08)
