"""G(r) with the cutoff in Q and the X-ray form factors in it (#192).

The oracle is Debye's sum over every pair of a crystal, taken in Q and never on
a grid of r.  Damping keeps the crystal finite: a Gaussian envelope times a
Gaussian peak is a Gaussian again, so the damped sum has a closed form and no
edge.
"""

from __future__ import annotations

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.neutron import b_coh
from rietx.crystallography.scattering import f0
from rietx.model import forward_pdf
from rietx.model.forward_pdf import compile_pdf_model
from rietx.model.pdf_transform import transform_sq
from rietx.params.pdf import PDFParameterTable
from rietx.schemas.common import Parameter
from rietx.schemas.pdf import GaussianEnvelope, PDFData, PDFInstrument, PDFTerms, SQData
from rietx.schemas.structure import Structure
from tests.test_pdf_model import CRYSTALS, _crystal, _phase, _relative
from tests.test_pdf_reader import getn, put, rows

P = Parameter
R = np.arange(150, 2001, 2) * 0.01
DAMP = 0.15


def _model(phase, kind="xray", r=R, qdamp=DAMP, record=None, extension=20.0, **kw):
    st = Structure(phases=[phase])
    ins = PDFInstrument(kind=f"pdf_{kind}", envelope=GaussianEnvelope(qdamp=P(value=qdamp)))
    table = PDFParameterTable(st, ins)
    values = table.decode(table.x0())
    record = {"qmin": 0.0} | (record or {"qmax": 25.0})
    data = PDFData(r=list(r), g=[0.0] * len(r), record=record)
    return compile_pdf_model(st, ins, data, values=values, extension=extension, **kw), values


def _debye(phase, values, q, kind, damp=DAMP, radius=45.0, at_zero=False):
    """Q[S(Q) − 1] of a damped crystal, from every pair of it within ``radius``."""
    cell, m = _crystal(phase, values)
    of = np.array([j for j, _, _ in cell])
    x, u = np.array([y for _, y, _ in cell]), np.array([t for _, _, t in cell])
    occ = np.array([a.occ.value for a in phase.atoms])
    species = [a.species for a in phase.atoms]
    f = (np.array([np.full(len(q), b_coh(s)) for s in species]) if kind == "neutron"
         else np.array([f0(s, 0 * q if at_zero else q / (4 * np.pi)) for s in species]))
    content = np.bincount(of) * occ
    mean = (content / content.sum()) @ f
    reach = np.ceil(radius * np.linalg.norm(np.linalg.inv(m), axis=1)).astype(int) + 1
    grid = np.stack(np.meshgrid(*(np.arange(-k, k + 1) for k in reach), indexing="ij"),
                    axis=-1).reshape(-1, 3)
    out = np.zeros(len(q))
    first = [int(np.flatnonzero(of == i)[0]) for i in range(len(species))]
    for i, a in enumerate(first):
        for j in range(len(species)):
            line = np.concatenate([(x[k] + grid - x[a]) @ m.T for k in np.flatnonzero(of == j)])
            tensor = np.repeat(u[of == j], len(grid), axis=0) + u[a]
            d = np.linalg.norm(line, axis=1)
            keep = (d > .7) & (d < radius)
            line, d, tensor = line[keep], d[keep], tensor[keep]
            var = np.einsum("ka,kab,kb->k", line, tensor, line) / d**2
            # equal pairs once: the sum below is over Q × distinct pairs
            key, n = np.unique(np.round(np.column_stack([d, var]), 9), axis=0,
                               return_counts=True)
            d, var = key.T
            shrink = 1 + damp**2 * var
            height = n * np.exp(-(damp * d) ** 2 / 2 / shrink) / np.sqrt(shrink) / d
            total = np.zeros(len(q))
            for part in np.array_split(np.arange(len(d)), max(1, len(d) // 2000)):
                total += height[part] @ (np.sin(np.outer(d[part] / shrink[part], q))
                                         * np.exp(-np.outer(var[part] / shrink[part], q**2 / 2)))
            out += (content[i] * occ[j] / content.sum()) * f[i] * f[j] / mean**2 * total
    rho = content.sum() / abs(np.linalg.det(m))
    return out - 4 * np.pi * rho * np.sqrt(np.pi / 2) * q / damp**3 * np.exp(-(q / damp)**2 / 2)


def _panels(low, high, reach=90.0):
    x, w = np.polynomial.legendre.leggauss(24)
    ends = np.linspace(low, high, int((high - low) * reach / 20) + 2)
    half = np.diff(ends)[:, None] / 2
    return (ends[:-1, None] + half * (1 + x)).ravel(), (half * w).ravel()


@pytest.mark.parametrize("kind", ["xray", "neutron"])
@pytest.mark.parametrize("name", ["corundum", "wurtzite", "monoclinic", "shared site"])
def test_the_model_is_the_debye_sum_to_the_cutoff(name, kind):
    for low, high in ((0.0, 25.0), (0.8, 14.0)):
        model, values = _model(_phase(*CRYSTALS[name]), kind, record={"qmin": low, "qmax": high})
        q, w = _panels(low, high)
        f = _debye(_phase(*CRYSTALS[name]), values, q, kind)
        g = (2 / np.pi) * np.sin(np.outer(R, q)) @ (w * f)
        assert _relative(model.evaluate(values), g) < 1e-6


@pytest.mark.parametrize("shape", ["debye", "pdffit"])
@pytest.mark.parametrize("name", ["corundum", "pyrochlore", "loose dimer"])
def test_the_grid_of_r_is_the_integral_to_the_end_of_the_crystal(name, shape):
    """At an ordinary damping, where the crystal ends in full swing."""
    model, values = _model(_phase(*CRYSTALS[name]), qdamp=.05, peak_shape=shape)
    ours = model.evaluate(values)
    x, w = np.polynomial.legendre.leggauss(8)
    ends = np.linspace(0, model.end, 3000)
    half = np.diff(ends)[:, None] / 2
    model.q_step.r = (ends[:-1, None] + half * (1 + x)).ravel()
    model.q_step.into = (np.sin(np.outer(model.q_step.r, model.q_step.q))
                         * (half * w).ravel()[:, None])
    assert _relative(ours, model.evaluate(values)) < 5e-4


def test_form_factors_at_q_0_give_the_debye_sum_of_their_own():
    """``"f0"`` is off by over 5 %, and is its own Debye sum."""
    phase = _phase(*CRYSTALS["corundum"])
    exact, values = _model(phase)
    at_zero, _ = _model(phase, weighting="f0", peak_shape="debye")
    q, w = _panels(0.0, 25.0)
    sines = (2 / np.pi) * np.sin(np.outer(R, q))
    g = sines @ (w * _debye(phase, values, q, "xray", at_zero=True))
    assert _relative(at_zero.evaluate(values), g) < 5e-4
    assert _relative(at_zero.evaluate(values), exact.evaluate(values)) > 0.05


def test_the_weighting_brings_its_own_peak_shape_and_neutrons_have_none():
    phase = _phase(*CRYSTALS["corundum"])
    shapes = {(kind, weighting): _model(phase, kind, weighting=weighting)[0].peak_shape
              for kind in ("xray", "neutron") for weighting in ("exact", "f0")}
    assert shapes == {("xray", "exact"): "debye", ("xray", "f0"): "pdffit",
                      ("neutron", "exact"): "debye", ("neutron", "f0"): "debye"}
    a, values = _model(phase, "neutron", weighting="exact")
    b, _ = _model(phase, "neutron", weighting="f0")
    np.testing.assert_array_equal(a.evaluate(values), b.evaluate(values))


@pytest.mark.parametrize("rule", ["rectangle", "trapezoid"])
@pytest.mark.parametrize("window", ["none", "lorch"])
def test_the_model_makes_the_sum_its_data_were_made_with(rule, window):
    phase = _phase(*CRYSTALS["wurtzite"])
    _, values = _model(phase)
    q = np.arange(31, 1201) * 0.02       # even steps
    f = _debye(phase, values, q, "xray")
    made = transform_sq(SQData(q=q.tolist(), values=f.tolist(), convention="F_reduced"),
                        r=R, rule=rule, window=window, qmin=0.7, qmax=22.0)
    model, _ = _model(phase, record=made.record.model_dump())
    assert _relative(model.evaluate(values), made.g_values()) < 1e-6
    assert model.folded(values) < 1e-6
    # a G(r) that says its cutoffs and window alone gets the integral
    bare = {"qmin": made.record.qmin, "qmax": made.record.qmax, "window": window}
    model, _ = _model(phase, record=bare)
    off = _relative(model.evaluate(values), made.g_values())
    assert off < 5e-4 if rule == "trapezoid" else off > 1e-5


def test_a_g_with_no_cutoff_is_the_bare_sum_and_one_far_out_changes_nothing():
    phase = _phase(*CRYSTALS["corundum"])
    data = PDFData(r=list(R), g=[0.0] * len(R))
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=DAMP)))
    _, values = _model(phase, "neutron")
    bare = compile_pdf_model(Structure(phases=[phase]), ins, data, values=values)
    assert bare.q_step is None
    cut, _ = _model(phase, "neutron", record={"qmax": 120.0})
    assert _relative(cut.evaluate(values), bare.evaluate(values)) < 1e-6


def _made(at, extension=20.0, qdamp=.06, **kw):
    """A G(r) summed over the points ``at`` of a crystal's own S(Q), the model of
    it, and how far apart they are."""
    phase = _phase(*CRYSTALS["wurtzite"])
    _, values = _model(phase, qdamp=qdamp)
    f = _debye(phase, values, at, "xray", damp=qdamp, radius=130.)
    made = transform_sq(SQData(q=at.tolist(), values=f.tolist(), convention="F_reduced"),
                        r=R, qmax=20.0)
    model, _ = _model(phase, qdamp=qdamp, record=made.record.model_dump(), extension=extension,
                      **kw)
    return model, values, _relative(model.evaluate(values), made.g_values())


def test_coarse_steps_fold_far_pairs_in_and_the_model_says_what_it_lacks():
    q = np.arange(5, 201) * 0.1
    model, values, off = _made(q)
    assert model.folded(values) == pytest.approx(np.exp(-((2 * np.pi / .1 - 20) * .06)**2 / 2))
    assert off > 0.01
    model, values, off = _made(q, extension=80.0)
    assert model.folded(values) < 1e-7 and off < 1e-6


def test_uneven_steps_need_the_points_themselves():
    q = np.concatenate([np.arange(25, 500) * .02, np.arange(100, 201) * .1])
    with pytest.raises(ValueError, match="uneven steps.*pass the S.Q. as sq="):
        _made(q, extension=80.0)
    model, values, off = _made(q, extension=80.0, q=q)
    assert off < 1e-6
    # what is folded in goes by the widest step
    near, values, _ = _made(q, q=q)
    assert near.folded(values) == pytest.approx(np.exp(-((2 * np.pi / .1 - 20) * .06)**2 / 2))
    for wrong in (np.linspace(q[0], q[-1], len(q)), q[1:], q[::-1], q[:-1], np.append(q, 21.0), q[::2], q[None], []):
        with pytest.raises(ValueError, match="Give the points the transform used and no others"):
            _made(q, q=wrong)
    assert _made(q, q=q.tolist())[0].q_step.q[-1] == q[-1]
    # each of these is wrong in one way: too few of them, or off at one end
    even = np.arange(25, 1001) * .02
    assert _made(even, q=even)[1]
    for wrong in (np.linspace(.5, 20, 900), np.linspace(.6, 20, 976), np.linspace(.5, 19, 976)):
        with pytest.raises(ValueError, match="Give the points the transform used and no others"):
            _made(even, q=wrong)
    printed = np.round(np.linspace(.5, 20, 1000), 5)
    assert _made(printed)[0].q_step.q[1] == pytest.approx(printed[1], abs=1e-5)


@pytest.mark.parametrize("by", [1.9, 5])
def test_the_grid_of_r_is_frozen_and_a_peak_it_would_miss_gives_no_curve(by):
    phase = _phase(*CRYSTALS["corundum"])
    model, values = _model(phase)
    first = model.evaluate(values)
    narrow = dict(values)
    for atom in phase.atoms:
        narrow[f"phases.0.atoms.{atom.label}.biso"] /= by**2
        atom.biso.value /= by**2
    q, w = _panels(0.0, 25.0)
    g = (2 / np.pi) * np.sin(np.outer(R, q)) @ (w * _debye(phase, narrow, q, "xray"))
    if by < 2:
        assert _relative(model.evaluate(narrow), g) < 1e-6
    else:
        assert np.isnan(model.evaluate(narrow)).all()
    # a curve does not depend on what was asked before it
    np.testing.assert_array_equal(model.evaluate(values), first)
    again, _ = _model(phase)
    assert _relative(again.evaluate(narrow), g) < 1e-6


def test_an_atom_can_be_refined_away_from_an_occupancy_of_0():
    """One stiller than the rest, whose pairs the first curve does not have."""
    phase = _phase(*CRYSTALS["corundum"])
    phase.atoms[1].occ.value, phase.atoms[1].biso.value = 0.0, .03
    model, values = _model(phase)
    assert model.q_step.finest < .02
    here = model.evaluate(values)
    values["phases.0.atoms.O1.occ"] = 1e-6
    assert _relative(model.evaluate(values), here) < 1e-4


def test_the_grid_is_laid_for_the_narrowest_pair_of_all():
    phase = _phase(*CRYSTALS["wurtzite"], pdf=PDFTerms(delta2=P(value=3.6)))
    model, values = _model(phase)
    sigma = model.peaks(values)[-1]
    assert sigma.min() < np.median(sigma) / 3
    assert model.q_step.finest <= sigma.min() / 2


def test_the_integral_over_q_is_fine_enough_for_the_longest_pair(monkeypatch):
    phase = _phase(*CRYSTALS["corundum"])
    model, values = _model(phase, qdamp=0.0)
    points = forward_pdf._q_points
    monkeypatch.setattr(forward_pdf, "_q_points", lambda record, reach, q:
                        points(record, 3 * reach, q))
    finer, _ = _model(phase, qdamp=0.0)
    assert len(finer.q_step.q) > 2 * len(model.q_step.q)
    assert _relative(model.evaluate(values), finer.evaluate(values)) < 1e-11
    assert model.folded(values) is None


def test_a_peak_too_narrow_to_exist_gives_no_curve():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms())
    model, values = _model(phase)
    d, spread = model.distances_and_spreads(values)
    critical = (d**2).min()
    uncut, _ = _model(phase, "neutron", record={"qmin": None})
    values["phases.0.pdf.delta2"] = critical * (1 - 1e-4)
    assert np.isnan(model.evaluate(values)).all()
    assert np.isnan(uncut.evaluate(values)).all()
    phase.pdf.delta2.value = critical * (1 - 1e-4)
    with pytest.raises(ValueError, match="PDF_WIDTH_NONPOSITIVE.*from a σ of 0.01 "):
        _model(phase)


def test_a_scale_multiplies_and_a_lost_width_gives_no_curve():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms())
    model, values = _model(phase)
    g = model.evaluate(values)
    np.testing.assert_allclose(model.evaluate(dict(values, **{"instrument.scale": .5})), g / 2)
    assert np.isnan(model.evaluate(dict(values, **{"phases.0.pdf.delta2": 50.}))).all()


@pytest.mark.parametrize(("name", "qmax"), [("corundum", 15.0), ("pyrochlore", 25.0),
                                            ("shared site", 25.0)])
def test_the_extension_is_worth_what_the_manual_says(name, qmax):
    """The error of ending the crystal 20 Å past the data, at an ordinary damping."""
    far, values = _model(_phase(*CRYSTALS[name]), qdamp=.05, record={"qmax": qmax}, extension=130.)
    near, _ = _model(_phase(*CRYSTALS[name]), qdamp=.05, record={"qmax": qmax})
    none, _ = _model(_phase(*CRYSTALS[name]), qdamp=.05, record={"qmax": qmax}, extension=0.)
    truth = far.evaluate(values)
    assert _relative(near.evaluate(values), truth) < 1.1e-3
    assert _relative(none.evaluate(values), truth) > 2 * _relative(near.evaluate(values), truth)


@pytest.mark.parametrize(("record", "words"), [
    ({"qmin": None, "qmax": 25.0}, "qmin = None and record.qmax = 25.0: state where"),
    ({"qmin": None, "qmax": 25.0, "header_qmin": .8}, "the header says qmin = 0.8"),
    ({"qmax": 25.0, "rule": "rectangle", "n_q": 90}, "does not say whether the S.Q. it was"),
    ({"qmax": 0.0}, "need 0 ≤ qmin < qmax"), ({"qmin": 3.0, "qmax": 3.0}, "need 0 ≤ qmin < qmax"),
    ({"qmax": float("nan")}, "need 0 ≤ qmin < qmax"),
    ({"qmax": 25.0, "rule": "rectangle"}, "n_q = None does not say how many"),
    ({"qmax": 25.0, "rule": "rectangle", "n_q": 1}, "n_q = 1 does not say how many")])
def test_a_cutoff_half_stated_is_refused(record, words):
    for kind in ("xray", "neutron"):
        with pytest.raises(ValueError, match=words):
            _model(_phase(*CRYSTALS["corundum"]), kind, record=record)


@pytest.mark.parametrize("record", [
    {"radiation": "neutron"}, {"qmin": None, "header_qmax": 25.0}, {"qmin": None, "rule": "rectangle"}, {"qmin": None, "window": "lorch"}])
def test_neutrons_that_say_a_part_of_a_cutoff_are_not_taken_as_uncut(record):
    phase = _phase(*CRYSTALS["corundum"])
    with pytest.raises(ValueError, match="record.qmax = None.*: state where the transform"):
        _model(phase, "neutron", record=record)
    with pytest.raises(ValueError, match="this G.r.'s record.rule is None"):
        _model(phase, q=R)
    with pytest.raises(ValueError, match="extension=-5"):
        _model(phase, "neutron", record={"qmin": None}, extension=-5.0)


def test_a_file_damped_before_its_transform_is_refused(tmp_path):
    phase = _phase(*CRYSTALS["corundum"])
    text = getn("r G(r) dr dG(r)", rows(R, 0 * R, 0 * R, 0 * R + 1))
    for start, damped in ((33, False), (25, True)):
        path = put(tmp_path, f"{start}.gr", text.replace("startDampQ=33", f"startDampQ={start}"))
        record = rx.read_pdf(path, qmin=0.8, qmax=32.0).record.model_dump()
        assert record["corrections"] == {"dampfq_isa": damped}
        if not damped:
            _model(phase, "neutron", record=record)
            continue
        with pytest.raises(ValueError, match="damped before the transform"):
            _model(phase, "neutron", record=record)


def test_x_rays_with_no_cutoff_and_a_bad_extension_are_refused():
    phase = _phase(*CRYSTALS["corundum"])
    with pytest.raises(ValueError, match="an X-ray G.r. depends on the cutoff"):
        _model(phase, record={"radiation": "xray"})
    with pytest.raises(ValueError, match="state how far past it the crystal is carried"):
        _model(phase, extension=None)
    with pytest.raises(ValueError, match="extension=-1"):
        _model(phase, extension=-1.)
    with pytest.raises(ValueError, match="weighting"):
        _model(phase, weighting="faber")


@pytest.mark.parametrize("n", [1, 2, 99, 100, 101, 9851])
def test_the_sines_in_two_tables_are_the_matrix_written_out(n):
    r, q = np.arange(150, 150 + n) * .01, np.sort(np.random.default_rng(n).uniform(.4, 28., 300))
    weight = np.linspace(-1, 2, len(q))
    kept, whole = forward_pdf._sine_matrix(r, q, weight), np.sin(np.outer(r, q)) * weight
    assert isinstance(kept, forward_pdf._Sines)
    over_r = np.random.default_rng(1).normal(size=(3, n))
    over_q = np.random.default_rng(2).normal(size=(3, len(q)))
    for ours, x, matrix in ((kept, over_r, whole), (kept.T, over_q, whole.T)):
        # the rounding of the phase, Qr, over the terms of the sum
        room = 8 * np.spacing(q[-1] * r[-1]) * np.abs(x).sum(axis=1, keepdims=True)
        assert (np.abs(x @ ours - x @ matrix) <= room).all()
        np.testing.assert_array_equal(x[0] @ ours, (x @ ours)[0])


def test_an_uneven_grid_gives_the_same_curve_through_the_whole_matrix():
    """One point a millionth of a step off is enough, and the curve shows no seam."""
    phase = _phase(*CRYSTALS["corundum"])
    even, values = _model(phase, r=R)
    moved = R.copy()
    moved[7] += 1e-8
    uneven, _ = _model(phase, r=moved)
    assert isinstance(uneven.q_step.back, np.ndarray)
    assert not isinstance(even.q_step.back, np.ndarray)
    away = np.arange(len(R)) != 7
    np.testing.assert_allclose(uneven.evaluate(values)[away], even.evaluate(values)[away],
                               rtol=0, atol=1e-11 * np.abs(even.evaluate(values)).max())
