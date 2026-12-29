"""Counts to S(Q) by the polynomial route, and what a fit does with it (#192).

The counts are made here from the F(Q) of a crystal, with a blank and a smooth
term that is not in the composition, so every number the reduction is given has
a true value.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.neutron import b_coh
from rietx.crystallography.scattering import f0
from rietx.model.pdf_reduction import PolynomialStep, polynomial_step
from rietx.pdf_fit import _even_noise, _transform_of
from rietx.schemas.common import Diagnostic, Parameter
from rietx.schemas.pattern import PatternData
from rietx.schemas.pdf import GaussianEnvelope, PDFInstrument, QCounts, SQData
from rietx.schemas.reduction import (
    BlankCorrection,
    PolarizationCorrection,
    PolynomialCorrection,
    ReductionModel,
    ReductionNumber,
)
from rietx.schemas.structure import Structure
from tests.test_pdf_model import CRYSTALS, _phase
from tests.test_pdf_qspace import _model

P = Parameter
LAM = 0.1617
ANGLE = np.arange(1.2, 34.0, 0.04)
COMPOSITION = {"Zn": 1, "O": 1}
#: under the Zn-O bond of 1.98 Å
R_POLY = 1.7
R = np.arange(150, 1501) * 0.01


def _q(angle):
    return 4 * np.pi / LAM * np.sin(np.radians(angle) / 2)


def _angle(q):
    return 2 * np.degrees(np.arcsin(q * LAM / (4 * np.pi)))


def _crystal():
    phase = _phase(*CRYSTALS["wurtzite"])
    phase.atoms[0].aniso = None
    phase.floating_origin = "hold"
    return phase


#: large enough that the crystal carried 20 Å past the data is all of it
QDAMP = 0.1


def _truth(kind, q):
    """F(Q) of the crystal at any points."""
    record = {"qmin": float(q[0]), "qmax": float(q[-1]), "rule": "rectangle", "window": "none",
              "n_q": len(q)}
    model, values = _model(_crystal(), kind, r=np.arange(1, 1501) * .01, qdamp=QDAMP,
                           record=record, q=q)
    model.q_step = dataclasses.replace(model.q_step, back=np.eye(len(q)))
    return model.evaluate(values)


def _averages(kind, q):
    f = [np.full(len(q), b_coh(s)) if kind == "neutron" else f0(s, q / (4 * np.pi))
         for s in COMPOSITION]
    return sum(f) / 2, sum(x**2 for x in f) / 2


def _polarized(q):
    return 0.6 + 0.4 * np.cos(np.radians(_angle(q)))**2


def _counts(kind="xray", q=None, level=2000.0, smooth=0.0):
    """``(sample, blank)`` counts, noiseless, for a blank counted half as long."""
    q = _q(ANGLE) if q is None else q
    mean, square = _averages(kind, q)
    y = mean**2 * _truth(kind, q) / q + square + smooth * square[0] * np.exp(-q / 8)
    if kind == "xray":
        y = y * _polarized(q)
    y = level * y / np.median(y)
    blank = 0.6 * level * (0.2 + np.exp(-((q - 1.8) / 1.2)**2))
    return y + 0.5 * blank, blank


def _pattern(y, q=None, esd=True):
    angle = ANGLE if q is None else _angle(q)
    return PatternData(two_theta=angle.tolist(), intensity=y.tolist(),
                       sigma=np.sqrt(np.maximum(y, 1)).tolist() if esd else None)


def _reduction(kind="xray", **kw):
    asked = dict(radiation=kind, composition=COMPOSITION, wavelength=LAM, qmin=1.0, qmax=22.0,
                 polynomial=PolynomialCorrection(r_poly=R_POLY),
                 blanks={"can": BlankCorrection(scale=0.5)})
    if kind == "xray":
        asked["polarization"] = PolarizationCorrection(fraction=0.6)
    return ReductionModel(**asked | kw)


def _reduce(kind="xray", q=None, counts=None, changes=None, **kw):
    sample, blank = _counts(kind, q) if counts is None else counts
    return rx.reduce_total_scattering(_pattern(sample, q), _reduction(kind, **kw),
                                      blanks={"can": _pattern(blank, q)}, changes=changes)


def _refine(kind, sq, moved=True, r=R, qmax=22.0, **kw):
    phase = _crystal()
    if moved:
        phase.cell.a.value = phase.cell.b.value = 3.256
        phase.atoms[0].biso.value, phase.atoms[1].biso.value = .6, .4
    instrument = PDFInstrument(kind=f"pdf_{kind}", envelope=GaussianEnvelope(
        qdamp=P(value=QDAMP, vary=False)))
    stages = [["instrument.scale"], ["phases.0.cell.*"], ["phases.0.atoms.*.biso"]]
    return rx.refine_pdf(Structure(phases=[phase]), instrument,
                         rx.transform_sq(sq, qmax=qmax, r=r, **kw), sq=sq, extension=20.0,
                         stages=stages)


def _values(result):
    return {p.path: p.value for p in result.parameters}


# -- the arithmetic ------------------------------------------------------------

def _written_out(q, y, t, r_poly, qmin, qmax):
    """The paper's steps by ordinary least squares, for a whole number of terms."""
    w = np.gradient(q)
    k = (w * y) @ t / ((w * y) @ y)
    f = q * (k * y - t)
    n = round(r_poly * (qmax - qmin) / np.pi)
    terms = q[:, None] * (q[:, None] / qmax)**np.arange(n)
    fit = np.linalg.lstsq(np.sqrt(w)[:, None] * terms, np.sqrt(w) * f, rcond=None)[0]
    return 1 + (f - terms @ fit) / q


@pytest.mark.parametrize("kind", ["xray", "neutron"])
def test_the_steps_are_the_ones_in_the_paper(kind):
    sample, blank = _counts(kind)
    r_poly = 8 * np.pi / 21.0
    sq = _reduce(kind, counts=(sample, blank), polynomial=PolynomialCorrection(r_poly=r_poly))
    q = _q(ANGLE)
    use = (q >= 1.0) & (q <= 22.0)
    mean, square = _averages(kind, q)
    y = (sample - 0.5 * blank) / (_polarized(q) if kind == "xray" else 1) / mean**2
    np.testing.assert_allclose(sq.q, q[use], rtol=1e-12)
    np.testing.assert_allclose(sq.values, _written_out(q[use], y[use], (square / mean**2)[use],
                                                       r_poly, 1.0, 22.0), atol=1e-8)


def test_terms_between_two_whole_numbers_are_the_share_of_the_two_fits():
    q = _q(ANGLE)[20:600]
    f = np.random.default_rng(1).normal(size=len(q))
    low, high, between = (PolynomialStep(q, q[0], q[-1], n).polynomial(f)[0] for n in (6, 7, 6.3))
    np.testing.assert_allclose(between, 0.7 * low + 0.3 * high, atol=1e-10)


def test_the_step_takes_off_polynomials_and_its_transpose_is_its_transpose():
    q = _q(ANGLE)[20:600]
    step = PolynomialStep(q, q[0], q[-1], 9.0)
    f = q * (3 - .2 * q + .01 * q**4)
    np.testing.assert_allclose(step.polynomial(f)[0], f, rtol=1e-9)
    rng = np.random.default_rng(2)
    f, columns = rng.normal(size=len(q)), rng.normal(size=(len(q), 3))
    step = PolynomialStep(q, q[0], q[-1], 9.4)
    np.testing.assert_allclose(f @ step.transposed(columns),
                               (f - step.polynomial(f)[0]) @ columns, atol=1e-10)


def test_the_coefficients_are_of_the_polynomial_that_was_taken_off():
    sq = _reduce()
    made = sq.record.reduction
    at = (2 * sq.q_values() - 23.0) / 21.0
    taken = np.polynomial.legendre.legval(at, made.outcome.coefficients)
    left = _reduce(changes={"polynomial.on": False})
    np.testing.assert_allclose(left.s() - sq.s(), taken, atol=1e-9)


def test_the_esds_are_the_scatter_of_the_counts():
    """Of G(r) as a fit takes them, and of S(Q) but for its low end, where the noise
    that the points share through the polynomial is larger than their own."""
    sample, blank = _counts()
    sq = _reduce(counts=(sample, blank))
    rng, r = np.random.default_rng(3), np.arange(100, 1500, 7) * .01
    s_many, g_many = [], []
    for _ in range(300):
        noisy = [y + rng.normal(size=len(y)) * np.sqrt(y) for y in (sample, blank)]
        one = _reduce(counts=noisy)
        s_many.append(one.values)
        g_many.append(rx.transform_sq(one, qmax=22.0, r=r).g)
    data, scatter = rx.transform_sq(sq, qmax=22.0, r=r), np.std(g_many, axis=0)
    in_r = scatter / np.linalg.norm(_transform_of(sq, data).factor(r), axis=1)
    assert np.mean(in_r) == pytest.approx(1, abs=0.03) and np.abs(in_r - 1).max() < 0.2
    # one esd a point does not know what the polynomial took from the noise
    assert (scatter / data.sig())[r < R_POLY].max() < 0.8
    in_q = np.std(s_many, axis=0) / np.asarray(sq.sigma)
    high = sq.q_values() > 4
    assert np.mean(in_q[high]) == pytest.approx(1, abs=0.03) and in_q[high].max() < 1.25
    assert in_q[0] > 3


def test_the_esds_are_the_counts_and_the_scaled_blanks_together():
    sample, blank = _counts()
    sq = _reduce(counts=(sample, blank))
    q = sq.q_values()
    used = np.isin(_q(ANGLE), q)
    var = sample[used] + .5**2 * np.maximum(blank[used], 1)
    level = sq.record.reduction.outcome.level.value
    np.testing.assert_allclose(
        sq.sigma, level * np.sqrt(var) / (_polarized(q) * _averages("xray", q)[0]**2), rtol=1e-9)


def test_even_noise_loses_what_the_polynomial_takes_from_it():
    """Where the counts have no esds, the noise a fit assumes went through the step as well."""
    sq, r = _reduce(), np.arange(1, 1000, 13) * .01
    q = sq.q_values()
    even = sq.model_copy(update={"sigma": (1 / (q * np.sqrt(np.gradient(q)))).tolist()})
    data = rx.transform_sq(even, qmax=22.0, r=r)
    transform = _transform_of(even, data)
    ours, known = _even_noise(data.record, r, transform.q, transform), transform.factor(r)
    known = known / np.linalg.norm(known, axis=1).max()
    np.testing.assert_allclose(ours @ ours.T, known @ known.T, atol=1e-9)
    size = np.linalg.norm(ours, axis=1)
    assert size[r < 1].max() < .3 and size[r > 3].min() > .8


# -- what a fit makes of it ----------------------------------------------------

@pytest.mark.parametrize("kind", ["xray", "neutron"])
def test_a_structure_comes_back_from_counts(kind):
    sq = _reduce(kind, counts=_counts(kind, smooth=0.3))
    result = _refine(kind, sq)
    assert result.status == "converged"
    got = _values(result)
    assert got["phases.0.cell.a"] == pytest.approx(3.25, abs=2e-5)
    assert got["phases.0.cell.c"] == pytest.approx(5.2, abs=5e-5)
    assert got["phases.0.atoms.Zn0.biso"] == pytest.approx(.5, abs=1e-3)
    assert got["phases.0.atoms.O1.biso"] == pytest.approx(.5, abs=5e-3)


def test_a_model_that_keeps_what_the_polynomial_took_is_wrong():
    sq = _reduce("neutron")
    told = _refine("neutron", sq)
    bare = sq.model_copy(update={"record": sq.record.model_copy(update={"reduction": None})})
    untold = _refine("neutron", bare)
    assert told.statistics.rw < 1e-4 < 0.05 < untold.statistics.rw


def test_the_transform_may_use_fewer_points_than_the_reduction():
    sq = _reduce("neutron")
    result = _refine("neutron", sq, qmax=17.0, qmin=2.0)
    assert result.statistics.rw < 1e-4
    assert _values(result)["phases.0.atoms.Zn0.biso"] == pytest.approx(.5, abs=1e-3)


def test_a_missing_esd_past_the_cutoff_leaves_the_fit_its_esds():
    """The polynomial was fitted to that point too, so the S(Q) no longer gives Σ."""
    sq = _reduce("neutron")
    holed = sq.model_copy(update={"sigma": [*sq.sigma[:-1], float("nan")]})
    whole, result = (_refine("neutron", of, qmax=17.0, qmin=2.0) for of in (sq, holed))
    assert whole.statistics.esd_basis == "covariance"
    assert result.statistics.esd_basis == "nyquist"
    assert all(p.stderr is not None for p in result.parameters if p.path in result.free_paths)


def test_a_fit_needs_the_s_of_q_the_polynomial_was_taken_off():
    sq = _reduce("neutron")
    data = rx.transform_sq(sq, qmax=22.0, r=R)
    phase, ins = Structure(phases=[_crystal()]), PDFInstrument(kind="pdf_neutron")
    with pytest.raises(ValueError, match="Pass that S.Q. as sq="):
        rx.refine_pdf(phase, ins, data, extension=20.0)
    bare = sq.model_copy(update={"record": sq.record.model_copy(update={"reduction": None})})
    with pytest.raises(ValueError, match="do not record the same polynomial"):
        rx.refine_pdf(phase, ins, data, sq=bare, extension=20.0)
    # the same numbers with another history are the same polynomial
    other = _reduce("neutron", polynomial=PolynomialCorrection(
        r_poly=ReductionNumber(value=R_POLY, origin="tuned")))
    assert _transform_of(other, data).polynomial is not None
    fewer = sq.model_copy(update={"q": sq.q[:-5], "values": sq.values[:-5],
                                  "sigma": sq.sigma[:-5]})
    with pytest.raises(ValueError, match="cannot be worked out again"):
        polynomial_step(fewer)


def coverage(seeds, use_blank_esd=True):
    """How often the planted cell edges and Biso lie within one reported esd, over all four.

    The blank is counted so briefly that, scaled up tenfold, it is as noisy as the sample."""
    sample, blank = _counts(level=400.0)
    clean, inside, crystal = (sample, blank / 20), [], _crystal()
    planted = {"phases.0.cell.a": crystal.cell.a.value, "phases.0.cell.c": crystal.cell.c.value,
               "phases.0.atoms.Zn0.biso": crystal.atoms[0].biso.value,
               "phases.0.atoms.O1.biso": crystal.atoms[1].biso.value}
    for seed in seeds:
        rng = np.random.default_rng(seed)
        esds = [np.sqrt(y) for y in clean]
        drawn = [y + rng.normal(size=len(y)) * e for y, e in zip(clean, esds, strict=True)]
        if not use_blank_esd:
            esds[1] = esds[1] * 1e-6
        given = [PatternData(two_theta=ANGLE.tolist(), intensity=y.tolist(), sigma=e.tolist())
                 for y, e in zip(drawn, esds, strict=True)]
        sq = rx.reduce_total_scattering(
            given[0], _reduction(blanks={"can": BlankCorrection(scale=10)}),
            blanks={"can": given[1]})
        result = _refine("xray", sq, moved=False)
        assert result.statistics.esd_basis == "covariance"
        for path, true in planted.items():
            row = next(p for p in result.parameters if p.path == path)
            esd = row.stderr / np.sqrt(result.statistics.chi2_red)  # of the counts alone
            inside.append(abs(row.value - true) < esd)
    return np.mean(inside)


@pytest.mark.slow
def test_the_esds_cover_the_scatter_of_answers_from_counts():
    assert coverage(range(200)) == pytest.approx(0.68, abs=0.05)
    assert coverage(range(60), use_blank_esd=False) < 0.6


# -- the record ----------------------------------------------------------------

def test_every_number_says_what_it_was_and_where_it_came_from():
    asked = _reduction(wavelength=ReductionNumber(value=LAM, stderr=1e-5, origin="measured"),
                       blanks={"can": BlankCorrection(scale=ReductionNumber(
                           value=0.5, origin="tuned"))})
    before = asked.model_dump()
    sample, blank = _counts()
    sq = rx.reduce_total_scattering(_pattern(sample), asked, blanks={"can": _pattern(blank)})
    made = sq.record.reduction
    assert asked.model_dump() == before and asked.outcome is None
    assert (made.wavelength.origin, made.wavelength.stderr, made.wavelength.unit) == (
        "measured", 1e-5, "A")
    assert (made.blanks["can"].scale.origin, made.blanks["can"].scale.min) == ("tuned", 0.0)
    assert (made.qmin.origin, made.zero_shift.origin, made.outcome.level.origin) == (
        "stated", "default", "computed")
    assert made.outcome.terms.value == pytest.approx(R_POLY * 21 / np.pi)
    assert (made.outcome.sample.n_points, made.outcome.n_points) == (len(ANGLE), len(sq.q))
    record = sq.record
    assert (record.radiation, record.composition, record.wavelength, record.rpoly) == (
        "xray", {"Zn": 1, "O": 1}, LAM, R_POLY)
    assert (record.normalisation, record.scale_is, record.sigma_source) == (
        "<f>^2", "arbitrary", "propagated")
    assert SQData.model_validate_json(sq.model_dump_json()) == sq
    assert rx.transform_sq(sq, qmax=20.0).record.reduction == made
    text = str(made)
    assert "[measured; 0 or more]" in text and "[tuned; 0 or more]" in text
    assert "[default]" in text and "0.6 [stated; 0 to 1]" in text


def test_one_number_changes_in_one_call():
    sample, blank = _counts()
    given = _pattern(sample), {"can": _pattern(blank)}
    first = rx.reduce_total_scattering(given[0], _reduction(blanks={"can": BlankCorrection(
        scale=ReductionNumber(value=0.5, stderr=.01, origin="measured"))}), blanks=given[1])
    again = rx.reduce_total_scattering(given[0], first.record.reduction, blanks=given[1])
    assert again == first
    assert again.record.reduction.blanks["can"].scale.origin == "measured"
    other = rx.reduce_total_scattering(given[0], first.record.reduction, blanks=given[1],
                                       changes={"blanks.can.scale": 0.55, "qmax": 20.0})
    scale = other.record.reduction.blanks["can"].scale
    assert (scale.value, scale.stderr, scale.origin, scale.min) == (0.55, None, "stated", 0.0)
    assert other.q[-1] <= 20.0 and other.record.reduction.qmin == first.record.reduction.qmin
    asked = _reduction(blanks={"can": BlankCorrection(scale=0.55)}, qmax=20.0)
    assert other == rx.reduce_total_scattering(given[0], asked, blanks=given[1])


@pytest.mark.parametrize("path", ["blanks.can.on", "polarization.on", "polynomial.on"])
def test_each_correction_switches_off_and_says_how_large_it_was(path):
    on, off = _reduce(), _reduce(changes={path: False})
    part = {"b": lambda m: m.blanks["can"]}.get(
        path[0], lambda m: getattr(m, path.split(".")[0]))
    w = np.gradient(on.q_values())
    moved = np.sqrt(w @ (on.s() - off.s())**2 / w.sum())
    made = part(on.record.reduction)
    assert made.effect == pytest.approx(moved, rel=1e-9) and made.size > 0
    assert (part(off.record.reduction).size, part(off.record.reduction).effect) == (None, None)


def test_a_part_of_a_record_is_a_part_of_a_new_model():
    made = _reduce().record.reduction
    model = _reduction(polynomial=made.polynomial, blanks=made.blanks)
    model.polynomial.r_poly = 1.5
    model.blanks["can"].scale.value = .4
    assert (made.polynomial.r_poly.value, made.blanks["can"].scale.value) == (R_POLY, .5)
    assert model.polynomial.r_poly.origin == "stated" and model.polynomial.r_poly.unit == "A"


def test_a_model_is_edited_until_it_is_used():
    model = _reduction(wavelength=ReductionNumber(value=LAM, stderr=1e-5, origin="measured"))
    model.wavelength.value = 0.2
    assert (model.wavelength.stderr, model.wavelength.origin) == (None, "stated")
    model.qmin = 2.0
    assert (model.qmin.value, model.qmin.origin, model.qmin.min, model.qmin.unit) == (
        2.0, "stated", 0.0, "A^-1")
    held = ReductionModel(radiation="neutron", polynomial={"r_poly": {"value": 1.0}})
    assert held.polynomial.r_poly.min == 0.0


def test_nothing_in_a_record_is_edited_in_place():
    made = _reduce().record.reduction
    for part, name in ((made, "qmin"), (made.qmin, "value"), (made.polynomial, "on"),
                       (made.outcome, "terms"), (made.outcome.sample, "n_points"),
                       (made.blanks["can"].scale, "origin")):
        with pytest.raises(ValueError, match="changes="):
            setattr(part, name, 1.0)
    again = ReductionModel.model_validate_json(made.model_dump_json())
    with pytest.raises(ValueError, match="changes="):
        again.polynomial.r_poly.value = 1.0


def test_a_blank_a_tenth_too_large_shows_as_the_number_it_was():
    """Nothing says it is wrong: the polynomial's size is no sign of it."""
    right, wrong = _reduce("neutron"), _reduce("neutron", changes={"blanks.can.scale": 0.55})
    made = wrong.record.reduction.blanks["can"]
    assert (made.scale.value, made.scale.origin) == (0.55, "stated")
    assert made.size > right.record.reduction.blanks["can"].size
    assert wrong.diagnostics == right.diagnostics == []


# -- the points ----------------------------------------------------------------

STEPPED = np.concatenate([np.arange(1.2, 12, .02), np.arange(12.02, 34, .06)])


@pytest.mark.parametrize("q", [_q(STEPPED), np.arange(.8, 23, .025)], ids=["stepped", "even"])
def test_any_grid_gives_the_same_structure(q):
    got = _values(_refine("neutron", _reduce("neutron", q=q)))
    assert got["phases.0.cell.a"] == pytest.approx(3.25, abs=2e-5)
    assert got["phases.0.atoms.Zn0.biso"] == pytest.approx(.5, abs=2e-3)


def test_counts_on_a_q_axis_reduce_to_the_same():
    sample, blank = _counts("neutron")
    on_q = [QCounts(q=_q(ANGLE).tolist(), intensity=y.tolist(), sigma=np.sqrt(y).tolist())
            for y in (sample, blank)]
    sq = rx.reduce_total_scattering(on_q[0], _reduction("neutron", wavelength=None),
                                    blanks={"can": on_q[1]})
    np.testing.assert_allclose(sq.values, _reduce("neutron").values, rtol=1e-9)
    assert sq.record.wavelength is None


def _with_holes(*holes):
    keep = np.ones(len(ANGLE), dtype=bool)
    for a, b in holes:
        keep[a:b] = False
    return _q(ANGLE[keep])


@pytest.mark.parametrize("holes", [[(300, 310)], [(300, 303), (305, 308)], [(300, 302)]],
                         ids=["ten", "two side by side", "two points"])
def test_a_hole_is_refused_unless_bridged(holes):
    q = _with_holes(*holes)
    with pytest.raises(ValueError, match="points are missing from the counts") as err:
        _reduce("neutron", q=q)
    assert f"{_q(ANGLE[299]):.4g}" in str(err.value) and "gaps='bridge'" in str(err.value)
    sq = _reduce("neutron", q=q, gaps="bridge")
    assert len(sq.record.reduction.outcome.bridged) == len(holes)
    assert _values(_refine("neutron", sq))["phases.0.atoms.Zn0.biso"] == pytest.approx(.5, abs=2e-3)


def test_one_missing_point_and_a_change_of_step_are_no_hole():
    [one] = _reduce("neutron", q=_with_holes((300, 301))).record.reduction.outcome.bridged
    assert one == pytest.approx((_q(ANGLE[299]), _q(ANGLE[301])))
    assert _reduce("neutron", q=_q(STEPPED)).record.reduction.outcome.bridged == []


@pytest.mark.parametrize("offset", [.004, .01, .02])
def test_two_scans_merged_into_one_have_no_hole(offset):
    angle = np.sort(np.r_[ANGLE, ANGLE[200:600] + offset])
    assert _reduce("neutron", q=_q(angle)).record.reduction.outcome.bridged == []


@pytest.mark.parametrize("name, region", [("qmin", (0, 4.5)), ("qmax", (25, 40))])
def test_a_hole_at_a_limit_is_refused_by_the_limit_it_belies(name, region):
    for gaps in ("refuse", "bridge"):
        with pytest.raises(ValueError, match=f"{name}=.*Set {name} there"):
            _reduce("neutron", excluded_regions=[region], gaps=gaps)
    holed = _with_holes((3, 60))
    with pytest.raises(ValueError, match="Set qmin there"):
        _reduce("neutron", q=holed)


def _dead(where, how):
    """The two neutron patterns, with ten dead channels in one of them, marked one of two ways."""
    patterns = [_pattern(y) for y in _counts("neutron")]
    marked = patterns[where]
    marked.intensity[300:310] = [0.0] * 10
    if how == "region":
        marked.excluded_regions = [(ANGLE[300] - .01, ANGLE[309] + .01)]
    else:
        marked.sigma[300:310] = [0.0 if how == "esd of 0" else float("nan")] * 10
    return patterns


@pytest.mark.parametrize("how", ["region", "esd of 0", "esd not a number"])
@pytest.mark.parametrize("where", [0, 1], ids=["sample", "blank"])
def test_a_channel_a_fit_would_leave_out_is_left_out(where, how):
    sample, blank = _dead(where, how)
    with pytest.raises(ValueError, match="10 between"):
        rx.reduce_total_scattering(sample, _reduction("neutron"), blanks={"can": blank})
    sq = rx.reduce_total_scattering(sample, _reduction("neutron", gaps="bridge"),
                                    blanks={"can": blank})
    assert sq.record.reduction.outcome.n_excluded == 10 and sq.sigma is not None
    assert not np.isin(sq.q, _q(ANGLE[300:310])).any()
    assert _values(_refine("neutron", sq))["phases.0.atoms.Zn0.biso"] == pytest.approx(.5, abs=2e-3)


def test_empty_channels_of_a_short_blank_can_be_kept():
    """0 counts with an esd of 0 is a measurement of a blank counted for a moment."""
    sample, blank = (_pattern(y) for y in _counts("neutron"))
    blank.intensity[400:] = blank.sigma[400:] = [0.0] * (len(ANGLE) - 400)
    with pytest.raises(ValueError, match=r"Set qmax there.*of blanks\['can'\] .*'poisson'"):
        rx.reduce_total_scattering(sample, _reduction("neutron"), blanks={"can": blank})
    blank.nonpositive_sigma = "poisson"
    sq = rx.reduce_total_scattering(sample, _reduction("neutron"), blanks={"can": blank})
    assert sq.record.reduction.outcome.n_excluded == 0
    assert min(sq.sigma) > 0


def test_a_limit_in_a_coarser_stretch_of_the_scan_is_no_hole():
    angle = np.r_[np.arange(1.2, 12.0, .02), np.arange(12.0, 34.0, .05)]
    q = _q(angle)
    at = np.searchsorted(angle, 12.0 - 1e-6)
    for share in (.1, .5, .9):
        limit = float(q[at] + share * (q[at + 1] - q[at]))
        assert _reduce("neutron", q=q, qmax=limit).record.reduction.outcome.bridged == []


def test_a_blank_that_is_off_decides_nothing():
    sample, blank = _dead(1, "esd of 0")
    off = {"blanks.can.on": False}
    sq = rx.reduce_total_scattering(sample, _reduction("neutron"), blanks={"can": blank},
                                    changes=off)
    assert sq.record.reduction.outcome.n_excluded == 0
    elsewhere = PatternData(two_theta=(ANGLE + .013).tolist(), intensity=blank.intensity)
    again = rx.reduce_total_scattering(sample, _reduction("neutron"), blanks={"can": elsewhere},
                                       changes=off)
    assert again.values == sq.values


def test_an_inverted_region_is_refused_as_a_fit_of_the_pattern_refuses_it():
    sample, blank = (_pattern(y) for y in _counts("neutron"))
    sample.excluded_regions.append((13.0, 12.0))
    with pytest.raises(ValueError, match="excluded region"):
        rx.reduce_total_scattering(sample, _reduction("neutron"), blanks={"can": blank})


def test_a_hole_the_transform_leaves_out_does_not_count_as_its_step():
    q = _with_holes((600, 640))
    sq = _reduce("neutron", q=q, gaps="bridge")
    cut = float(_q(ANGLE[590]))
    result = _refine("neutron", sq, moved=False, qmax=cut)
    whole = _refine("neutron", _reduce("neutron"), moved=False, qmax=cut)
    assert result.statistics.folded == pytest.approx(whole.statistics.folded, rel=1e-6)


def test_a_blank_lacking_a_point_beside_a_hole_is_refused():
    sample, blank = _counts("neutron")
    fewer = np.delete(np.arange(len(ANGLE)), 299)
    other = PatternData(two_theta=ANGLE[fewer].tolist(), intensity=blank[fewer].tolist())
    with pytest.raises(ValueError, match="has no point where the sample has one"):
        rx.reduce_total_scattering(
            _pattern(sample), _reduction("neutron", gaps="bridge", excluded_regions=[
                (ANGLE[300] - .01, ANGLE[500] + .01)]), blanks={"can": other})


def test_an_excluded_region_leaves_a_hole_and_counts_it():
    with pytest.raises(ValueError, match="10 between"):
        _reduce("neutron", excluded_regions=[(ANGLE[300] - .01, ANGLE[309] + .01)])
    sq = _reduce("neutron", gaps="bridge",
                 excluded_regions=[(ANGLE[300] - .01, ANGLE[309] + .01)])
    assert sq.record.reduction.outcome.n_excluded == 10


# -- what is refused -----------------------------------------------------------

def test_one_message_lists_everything_that_is_missing():
    sample, _ = _counts()
    with pytest.raises(ValueError) as err:
        rx.reduce_total_scattering(_pattern(sample), ReductionModel(radiation="xray"))
    for name in ("composition", "wavelength", "polarization", "qmin", "qmax", "polynomial.r_poly"):
        assert name in str(err.value)


@pytest.mark.parametrize("kw, said", [
    (dict(blanks={}), "no scale for it"),
    (dict(blanks={"can": BlankCorrection(scale=.5), "air": BlankCorrection(scale=1)}),
     "blanks= has no counts for it"),
    (dict(qmax=40.0), "ask for more than was counted"),
    (dict(qmin=0.1), "ask for more than was counted"),
    (dict(qmin=0.0), "0 < qmin < qmax"),
    (dict(polynomial=PolynomialCorrection(r_poly=.1)), "has to be 1 or more"),
    (dict(composition={"Xx": 1}), "composition="),
    (dict(blanks={"can": BlankCorrection(scale=50)}), "nothing is left"),
])
def test_input_that_cannot_be_reduced_is_refused(kw, said):
    with pytest.raises(ValueError, match=said):
        _reduce(**kw)


@pytest.mark.parametrize("kw, said", [
    (dict(density=5.6), "arbitrary scale"),
    (dict(radiation="neutron", polarization=PolarizationCorrection(fraction=.5)), "for X-rays"),
    (dict(qmin={"value": 1, "vary": True}), "no fit refines one"),
    (dict(composition={"Zn": 0}), "above 0"),
    (dict(qmin=-1.0), "outside bounds"),
    (dict(wavelength=0.0), "wavelength=0"),
])
def test_a_model_that_makes_no_sense_is_refused(kw, said):
    with pytest.raises(ValueError, match=said):
        ReductionModel(**dict(radiation="xray") | kw)


def test_other_counts_are_refused_by_what_they_are():
    sample, blank = _counts("neutron")
    model = _reduction("neutron")
    tof = PatternData(tof=(ANGLE * 1000).tolist(), intensity=sample.tolist())
    with pytest.raises(ValueError, match="time-of-flight"):
        rx.reduce_total_scattering(tof, model, blanks={"can": _pattern(blank)})
    on_q = QCounts(q=_q(ANGLE).tolist(), intensity=blank.tolist())
    with pytest.raises(ValueError, match="against 2θ and blanks"):
        rx.reduce_total_scattering(_pattern(sample), model, blanks={"can": on_q})
    with pytest.raises(ValueError, match="degrees of 2θ"):
        rx.reduce_total_scattering(on_q, model, blanks={"can": on_q},
                                   changes={"zero_shift": 0.01})
    other = PatternData(two_theta=(ANGLE + .01).tolist(), intensity=blank.tolist())
    with pytest.raises(ValueError, match="has no point where the sample has one"):
        rx.reduce_total_scattering(_pattern(sample), model, blanks={"can": other})
    with pytest.raises(TypeError, match="QCounts"):
        rx.reduce_total_scattering(sample, model, blanks={"can": _pattern(blank)})
    null = {"Ti": b_coh("O"), "O": -b_coh("Ti")}
    with pytest.raises(ValueError, match="average to zero"):
        rx.reduce_total_scattering(_pattern(sample), model, blanks={"can": _pattern(blank)},
                                   changes={"composition": null})


@pytest.mark.parametrize("path, hint", [
    ("blanks.can.scal", "blanks.can.scale"), ("blanks.cam.scale", "blanks.can.scale"),
    ("polynomial.rpoly", "polynomial.r_poly"), ("outcome", "it has"),
    ("polynomial.size", "polynomial.")])
def test_a_change_to_nothing_is_refused(path, hint):
    with pytest.raises(ValueError, match="to change") as err:
        _reduce(changes={path: 1.0})
    assert hint in str(err.value)


def test_a_change_to_a_part_and_inside_it_is_refused():
    with pytest.raises(ValueError, match="give one or the other"):
        _reduce(changes={"blanks": {"can": BlankCorrection(scale=.4)}, "blanks.can.scale": .3})


def test_a_beam_with_nothing_at_90_degrees_is_refused():
    angle = np.arange(10, 130.01, .1)
    counts = PatternData(two_theta=angle.tolist(), intensity=np.full(len(angle), 50.0).tolist())
    model = ReductionModel(radiation="xray", composition=COMPOSITION, wavelength=1.0, qmin=1.2,
                           qmax=11.0, polynomial=PolynomialCorrection(r_poly=1.0),
                           polarization=PolarizationCorrection(fraction=0.0))
    with pytest.raises(ValueError, match="2θ = 90°"):
        rx.reduce_total_scattering(counts, model)


def test_what_the_reader_said_of_the_counts_stays_with_the_s_of_q():
    sample, blank = (_pattern(y) for y in _counts())
    sample.diagnostics = [Diagnostic(level="info", code="PDF_SIGMA_BANDED", message="said")]
    sq = rx.reduce_total_scattering(sample, _reduction(), blanks={"can": blank})
    assert [d.message for d in sq.diagnostics] == ["said"]


def test_counts_without_esds_give_none_and_say_whose():
    sample, blank = _counts()
    sq = rx.reduce_total_scattering(_pattern(sample), _reduction(),
                                    blanks={"can": _pattern(blank, esd=False)})
    assert sq.sigma is None and sq.record.sigma_source is None
    assert [d.code for d in sq.diagnostics] == ["PDF_SIGMA_ABSENT"]
    assert "the can blank" in sq.diagnostics[0].message
    off = rx.reduce_total_scattering(_pattern(sample), _reduction(),
                                     blanks={"can": _pattern(blank, esd=False)},
                                     changes={"blanks.can.on": False})
    assert off.sigma is not None
