"""Refining a structure against a G(r): the driver and its result (#192)."""

from __future__ import annotations

import dataclasses
import re

import numpy as np
import pytest

import rietx as rx
from rietx import pdf_fit
from rietx.crystallography.twins import _landed_here, keep_landed_tensors
from rietx.model.forward import CompiledPhase
from rietx.model.forward_pdf import compile_pdf_model, site_splits
from rietx.model.pdf_transform import transform_sq
from rietx.params.pdf import PDFParameterTable
from rietx.pdf_fit import _nyquist_points
from rietx.schemas.common import Parameter
from rietx.schemas.pdf import GaussianEnvelope, PDFData, PDFInstrument, PDFTerms, SQData
from rietx.schemas.structure import AnisoU, BondRestraint, Structure
from tests.test_pdf_model import BROADENING, CRYSTALS, _broad, _phase
from tests.test_pdf_qspace import _model
from tests.test_site_multiplicity_kept import _toy

P = Parameter
R = np.arange(150, 1201) * 0.01
Q = np.arange(40, 1121) * 0.025
RECORD = {"qmin": float(Q[0]), "qmax": float(Q[-1]), "rule": "rectangle", "window": "none",
          "n_q": len(Q), "q_even": True}


def _true(name="wurtzite", kind="xray", r=R, pdf=None, record=RECORD, sigma=None):
    """A crystal and the noiseless G(r) of it."""
    phase = _phase(*CRYSTALS[name], pdf=pdf or PDFTerms())
    model, values = _model(phase, kind, r=r, qdamp=.05, record=dict(record))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(record),
                   sigma=None if sigma is None else [sigma] * len(r))
    return phase, data


def _start(phase, kind="xray", flagged=True, **moved):
    """The crystal with some values moved, and an instrument to refine with it."""
    phase = phase.model_copy(deep=True)
    for path, by in moved.items():
        row = phase
        for part in path.split("__"):
            row = row[int(part)] if part.isdigit() else getattr(row, part)
        row.value += by
    if phase.cell.gamma.value == 120:
        phase.cell.b.value = phase.cell.a.value
    ins = PDFInstrument(kind=f"pdf_{kind}", scale=P(value=.9, vary=flagged or None),
                        envelope=GaussianEnvelope(qdamp=P(value=.04, vary=flagged or None)))
    return Structure(phases=[phase]), ins


# not the occupancies: a factor on all of them is a factor on the scale
STAGES = [["instrument.*"], ["phases.0.cell.*"],
          ["phases.0.atoms.*.dof.*", "phases.0.atoms.*.biso", "phases.0.atoms.*.adp.*"]]


def _values(result):
    return {p.path: p.value for p in result.parameters}


@pytest.mark.parametrize("kind", ["xray", "neutron"])
def test_a_structure_comes_back(kind):
    phase, data = _true(kind=kind)
    start = _start(phase, kind, cell__a=.012, cell__c=-.02, atoms__1__z=.004, atoms__1__biso=.3)
    start[0].phases[0].floating_origin = "hold"
    before = start[0].model_dump(), start[1].model_dump()
    result = rx.refine_pdf(*start, data, stages=STAGES, extension=20.0)
    assert result.status == "converged"
    assert [d.code for d in result.diagnostics] == ["ORIGIN_FIXED_ON_POLAR_AXIS"]
    got = _values(result)
    assert got["phases.0.cell.a"] == pytest.approx(3.25, abs=1e-7)
    assert got["phases.0.cell.c"] == pytest.approx(5.2, abs=1e-7)
    assert got["phases.0.atoms.O1.z"] == pytest.approx(.382, abs=1e-7)
    assert got["phases.0.atoms.O1.biso"] == pytest.approx(.5, abs=1e-5)
    assert got["instrument.scale"] == pytest.approx(1, abs=1e-6)
    assert result.statistics.rw < 1e-6
    # the models passed in are left alone, and the refined ones are in the result
    assert (start[0].model_dump(), start[1].model_dump()) == before
    assert result.structure.phases[0].cell.a.value == got["phases.0.cell.a"]
    assert rx.PDFResult.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("scale", [.3, .5])
@pytest.mark.parametrize("qdamp", [.0136, .05])
def test_a_new_instrument_finds_its_scale_and_damping_together(qdamp, scale):
    """It starts at a damping of 0, where G(r) is even in it: the slope alone sent it so far
    that the curve was gone, and the fit called that converged."""
    r = np.arange(180, 1501, 2) * 0.01
    phase = _phase(*CRYSTALS["corundum"])
    model, values = _model(phase, "neutron", r=r, qdamp=qdamp, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=(scale * model.evaluate(values)).tolist(), record=dict(RECORD))
    result = rx.refine_pdf(Structure(phases=[phase]), PDFInstrument(kind="pdf_neutron"), data,
                           stages=[["instrument.scale", "instrument.envelope.qdamp"]],
                           extension=20.0)
    assert _values(result)["instrument.scale"] == pytest.approx(scale, rel=1e-5)
    assert _values(result)["instrument.envelope.qdamp"] == pytest.approx(qdamp, rel=1e-4)


@pytest.mark.parametrize("off", [100, 1e4])
@pytest.mark.parametrize("name", ["corundum", "wurtzite"])
def test_a_damping_freed_beside_a_scale_far_too_high_is_found(name, off):
    """The solver keeps the longest a column has been, and the damping's is as long as the
    scale is high.  It crawled from there, and three short steps read as convergence."""
    r = np.arange(180, 1501, 2) * 0.01
    phase = _phase(*CRYSTALS[name])
    model, values = _model(phase, "neutron", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    start = PDFInstrument(kind="pdf_neutron", scale=P(value=off))
    result = rx.refine_pdf(Structure(phases=[phase]), start, data,
                           stages=[["instrument.scale", "instrument.envelope.qdamp"]],
                           extension=20.0)
    assert _values(result)["instrument.scale"] == pytest.approx(1, rel=1e-5)
    assert _values(result)["instrument.envelope.qdamp"] == pytest.approx(.05, rel=1e-4)


@pytest.mark.parametrize("unit", [1e-3, 1e4])
def test_a_g_without_esds_gives_one_answer_in_any_unit(unit):
    """The solver stops at a fall it cannot measure, which it takes for 1e-12 of 1 or more."""
    r = np.arange(180, 1501, 2) * 0.01
    phase = _phase(*CRYSTALS["corundum"])
    model, values = _model(phase, "neutron", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=(unit * model.evaluate(values)).tolist(), record=dict(RECORD))
    result = rx.refine_pdf(Structure(phases=[phase]), PDFInstrument(kind="pdf_neutron"), data,
                           stages=[["instrument.scale", "instrument.envelope.qdamp"]],
                           extension=20.0)
    assert _values(result)["instrument.scale"] == pytest.approx(unit, rel=1e-5)
    assert _values(result)["instrument.envelope.qdamp"] == pytest.approx(.05, rel=1e-4)


def test_correlated_motion_leaves_its_bound_at_zero():
    phase, data = _true(pdf=PDFTerms(delta2=P(value=1.2)))
    start = _start(phase, pdf__delta2=-1.2)
    result = rx.refine_pdf(*start, data, stages=[["instrument.*", "phases.0.pdf.delta2"]],
                           extension=20.0)
    assert _values(result)["phases.0.pdf.delta2"] == pytest.approx(1.2, abs=1e-5)


def test_pairs_the_start_did_not_list_are_brought_in():
    """A cell 3 % too long lists too few pairs, and the first solve is wrong."""
    phase, data = _true()
    start = _start(phase, cell__a=.10, cell__c=.16)
    stages = [["instrument.*", "phases.0.cell.*"]]
    settled = rx.refine_pdf(*start, data, stages=stages, extension=20.0)
    assert settled.n_compiles > 2 and not settled.diagnostics
    assert _values(settled)["phases.0.cell.a"] == pytest.approx(3.25, abs=1e-7)
    once = rx.PDFRefinement(*start, extension=20.0).fit(data, stages=stages, max_compiles=1)
    assert [d.code for d in once.diagnostics] == ["PDF_PAIRS_UNSETTLED"]


def test_what_the_statistics_say_about_the_points():
    r = np.arange(150, 2001) * 0.01
    phase, data = _true(r=r, sigma=.02, record={"qmin": 0.0, "qmax": 28.0})
    result = rx.refine_pdf(*_start(phase), data, extension=20.0)
    s = result.statistics
    assert (s.n_points, round(s.n_independent)) == (1851, 165)
    assert s.oversampling == pytest.approx(11.2, abs=.1)
    assert (s.esd_basis, s.covariance_step) == ("nyquist", pytest.approx(.11))
    assert s.covariance_step_over_nyquist < 1 and s.folded is None
    assert s.chi2_red is not None and "untested on measured replicates" in s.esd_calibration
    assert all(p.stderr_uncorrected == p.stderr for p in result.parameters)
    assert result.support.n_structural_parameters == 0
    # without esds in the data there is no χ² to quote
    data.sigma = None
    assert rx.refine_pdf(*_start(phase), data, extension=20.0).statistics.chi2_red is None


@pytest.mark.parametrize(("dr", "fires"), [(.15, True), (.10, False)])
def test_a_step_past_the_nyquist_one_is_said(dr, fires):
    phase, data = _true(r=np.arange(1.5, 20, dr), record={"qmin": 0.0, "qmax": 28.0})
    found = rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
    assert [d.code for d in found] == ["PDF_UNDERSAMPLED"] * fires


def test_a_g_with_no_cutoff_gets_no_esds():
    phase, data = _true(kind="neutron", record={"qmin": None})
    result = rx.refine_pdf(*_start(phase, "neutron"), data, extension=20.0)
    assert result.statistics.esd_basis is None and result.correlation is None
    assert result.extension is None         # and nothing was carried past the data
    assert [d.message for d in result.diagnostics] == [
        "The parameters have no esds: the data state no Q_max."]
    assert all(p.stderr is None for p in result.parameters)
    assert result.status == "converged"


def test_every_kth_point_stays_under_the_step():
    np.testing.assert_array_equal(_nyquist_points(np.arange(10) * .01, .035), [0, 3, 6, 9])
    np.testing.assert_array_equal(_nyquist_points(np.arange(10) * .01, .03), [0, 2, 4, 6, 8])
    np.testing.assert_array_equal(_nyquist_points(np.arange(4) * .1, .03), [0, 1, 2, 3])


def _sq(sigma=None):
    f = np.sin(3 * Q)
    return SQData(q=Q.tolist(), values=f.tolist(), sigma=sigma, convention="F_reduced")


def test_the_s_of_q_decides_the_basis():
    phase, _ = _true()
    whole = _sq([.1] * len(Q))
    holed = _sq([.1] * 500 + [float("nan")] + [.1] * (len(Q) - 501))
    for sq, basis in ((whole, "covariance"), (holed, "nyquist")):
        data = transform_sq(sq, qmax=28.0, r=R)
        s = rx.refine_pdf(*_start(phase), data, sq=sq, extension=20.0).statistics
        assert s.esd_basis == basis
        assert (s.rw_nyquist == s.rw) is (basis == "covariance")
    # with a hole the S(Q) is still transformed, to a grid of its own
    n = int((R[-1] - R[0]) * 28 / np.pi) + 2
    assert s.n_covariance_points == n and s.covariance_step_over_nyquist < 1


def test_an_s_of_q_that_is_not_the_data_s_is_refused():
    phase, data = _true()
    with pytest.raises(ValueError, match="not the transform of the S"):
        rx.refine_pdf(*_start(phase), data, sq=_sq(), extension=20.0)
    data.record = data.record.model_copy(update={"rule": None})
    with pytest.raises(ValueError, match="does not say how it was made"):
        rx.refine_pdf(*_start(phase), data, sq=_sq(), extension=20.0)


def test_a_restraint_needs_esds_in_the_data_and_pulls_with_them():
    phase, data = _true(sigma=.02)
    phase.restraints = [BondRestraint(atom_i="Zn0", atom_j="O1", target=1.95, sigma=1e-5)]
    start = _start(phase)
    stages = [["instrument.*", "phases.0.atoms.O1.dof.*"]]
    held = rx.refine_pdf(*start, data, stages=stages, extension=20.0)
    z = _values(held)["phases.0.atoms.O1.z"]
    assert abs(z - .382) > .002
    data.sigma = None
    with pytest.raises(ValueError, match="weighed against the esds of the data"):
        rx.refine_pdf(*start, data, stages=stages, extension=20.0)


def test_the_range_is_cut_and_the_whole_of_it_drawn():
    phase, data = _true()
    result = rx.refine_pdf(*_start(phase), data, rmin=2.0, rmax=8.0, extension=20.0)
    assert (result.r[0], result.r[-1]) == (pytest.approx(2.0), pytest.approx(8.0))
    assert len(result.r) == len(result.g_obs) == len(result.g_calc) == 601


def test_what_a_fit_cannot_start_from_is_refused():
    phase, data = _true()
    start = _start(phase)
    fit = rx.PDFRefinement(*start, extension=20.0).fit
    with pytest.raises(ValueError, match="'phases.0.nothing' frees no parameter"):
        fit(data, stages=[["instrument.*", "phases.0.nothing"]])
    with pytest.raises(TypeError, match="takes a PDFData, not SQData"):
        fit(_sq())
    with pytest.raises(ValueError, match="leave 0 points"):
        fit(data, rmin=50.0)
    with pytest.raises(ValueError, match="max_compiles=0"):
        fit(data, max_compiles=0)
    start[1].scale.vary = start[1].envelope.qdamp.vary = False
    with pytest.raises(ValueError, match="nothing is free"):
        rx.refine_pdf(*start, data, extension=20.0)
    with pytest.raises(ValueError, match="state how far past it the crystal is carried"):
        rx.refine_pdf(*start, data)


def test_a_flat_direction_a_bound_and_a_bad_b_are_said():
    """What a powder fit says of its parameters, a G(r) fit says too."""
    phase, data = _true()
    slides = rx.refine_pdf(*_start(phase, flagged=False), data, extension=20.0,
                           stages=[["phases.0.atoms.*.dof.*"]])
    flat = next(d for d in slides.diagnostics if d.code == "FLAT_DIRECTION")
    assert flat.where == ["phases.0.atoms.Zn0.dof.0", "phases.0.atoms.O1.dof.0"]
    loose = rx.refine_pdf(*_start(phase, flagged=False), data, extension=20.0,
                          stages=[["instrument.scale", "phases.0.atoms.*.occ"]])
    lost = next(d for d in loose.diagnostics if d.code == "COVARIANCE_DIRECTION_DISCARDED")
    assert lost.where == ["phases.0.atoms.Zn0.occ", "phases.0.atoms.O1.occ", "instrument.scale"]
    assert all(p.stderr is None for p in loose.parameters if p.path in lost.where)

    start = _start(phase, flagged=False, atoms__1__biso=.4)
    start[0].phases[0].atoms[1].biso.min = .7
    stopped = rx.refine_pdf(*start, data, extension=20.0, stages=[["phases.0.atoms.O1.biso"]])
    row = next(p for p in stopped.parameters if p.path == "phases.0.atoms.O1.biso")
    # its esd is what freeing the bound would give, and so are its neighbours'
    assert (row.value, row.at_bound) == (.7, True) and row.stderr > 0
    assert "BOUND_HIT" in {d.code for d in stopped.diagnostics}

    start = _start(phase, atoms__1__biso=40.0)
    assert "BISO_UNUSUALLY_LARGE" in {
        d.code for d in rx.refine_pdf(*start, data, extension=20.0).diagnostics}
    start[0].phases[0].floating_origin = "centroid"
    with pytest.raises(ValueError, match="floating_origin='centroid'"):
        rx.refine_pdf(*start, data, extension=20.0)


def _sharp(biso):
    """A fit that holds one atom's B at ``biso``, 0.3 being the data's, and frees the other's."""
    phase, data = _true()
    phase.atoms[0].aniso = None
    phase.atoms[0].biso.value = phase.atoms[1].biso.value = .3
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data.g = model.evaluate(values).tolist()
    return rx.refine_pdf(*_start(phase, atoms__0__biso=biso - .3), data, extension=20.0,
                         stages=[["instrument.*", "phases.0.atoms.O1.biso"]])


def test_a_fit_that_ends_against_the_edge_says_so():
    """Hold one B too high, and the other goes to nothing trying to make up for it."""
    stopped, free = _sharp(1.5), _sharp(.4)
    # the damping also goes as far as it can, and that limit is its own
    assert [d.code for d in stopped.diagnostics] == ["FLOOR_HIT", "PDF_WIDTH_NONPOSITIVE"]
    edge = stopped.diagnostics[1]
    assert "not at a minimum: its next step would leave the pair" in edge.message
    assert edge.where == ["phases.0.atoms.O1.biso"]
    row = next(p for p in stopped.parameters if p.path in edge.where)
    assert 0 < row.value < .01
    assert free.diagnostics == []


def test_a_glob_may_find_nothing_and_a_path_may_not():
    phase, data = _true("shared site")
    stages = [["instrument.*"], ["phases.0.atoms.*.dof.*"]]
    assert rx.refine_pdf(*_start(phase), data, extension=20.0, stages=stages).free_paths == [
        "instrument.scale", "instrument.envelope.qdamp"]


def test_a_peak_can_narrow_past_the_grid_it_started_on():
    """The B of the data is a thirtieth of the start's, and the pairs' σ under a fifth."""
    phase, data = _true("shared site")
    for atom in phase.atoms:
        atom.biso.value = .1
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data.g = model.evaluate(values).tolist()
    start = _start(phase, atoms__0__biso=2.9, atoms__1__biso=2.9, atoms__2__biso=2.9)
    result = rx.refine_pdf(*start, data, extension=20.0,
                           stages=[["instrument.*", "phases.0.atoms.*.biso"]])
    assert result.status == "converged"
    assert not any(d.code.startswith("PDF_") for d in result.diagnostics)
    for atom in phase.atoms[:3]:
        assert _values(result)[f"phases.0.atoms.{atom.label}.biso"] == pytest.approx(.1, abs=1e-4)


def test_the_refined_models_hold_this_fit_s_esds_and_no_older_ones():
    phase, data = _true(sigma=.02)
    data.g = (np.array(data.g) + np.random.default_rng(1).normal(size=len(R)) * .02).tolist()
    start = _start(phase)
    start[0].phases[0].cell.a.stderr = start[0].phases[0].cell.c.stderr = .5
    result = rx.refine_pdf(*start, data, extension=20.0,
                           stages=[["instrument.*", "phases.0.cell.a"]])
    esd = {p.path: p.stderr for p in result.parameters}
    cell = result.structure.phases[0].cell
    assert 0 < cell.a.stderr < .01 and cell.a.stderr == esd["phases.0.cell.a"]
    assert cell.c.stderr is None
    assert result.instrument.scale.stderr == esd["instrument.scale"]


def test_only_what_the_stages_name_is_free_and_a_slip_is_refused():
    phase, data = _true()
    start = _start(phase, flagged=False)
    start[0].phases[0].cell.c.vary = False
    result = rx.refine_pdf(*start, data, extension=20.0,
                           stages=[["instrument.scale"], ["phases.0.cell.*"]])
    assert result.free_paths == ["phases.0.cell.a", "instrument.scale"]
    assert result.kept_by_setting == ["phases.0.cell.c"]
    start[0].phases[0].atoms[1].biso.vary = True
    fit = rx.PDFRefinement(*start, extension=20.0).fit
    with pytest.raises(ValueError, match=r"atoms.O1.biso: flagged vary=True, and no stage frees"):
        fit(data, stages=[["instrument.scale"], ["phases.0.cell.a"]])
    start[0].phases[0].atoms[1].biso.vary = None
    fit = rx.PDFRefinement(*start, extension=20.0).fit
    for stages, words in (
            ([["phases.4.cell.a"]], "'phases.4.cell.a' frees no parameter"),
            (["instrument.*"], "give a list of lists of paths"),
            ("instrument.*", "give a list of lists of paths"),
            ([], "has no stage to run")):
        with pytest.raises(ValueError, match=words):
            fit(data, stages=stages)
    with pytest.raises(ValueError, match="unknown weighting 'exakt'"):
        rx.PDFRefinement(*start, weighting="exakt")
    with pytest.raises(TypeError, match="takes a Structure as structure, not PDFInstrument"):
        rx.PDFRefinement(*start[::-1])
    with pytest.raises(TypeError, match="sq= takes the SQData"):
        fit(data, sq=data)


def test_only_the_last_stage_says_the_pairs_did_not_settle():
    phase, data = _true()
    start = _start(phase, cell__a=.10, cell__c=.16)
    result = rx.PDFRefinement(*start, extension=20.0).fit(
        data, stages=[["instrument.*", "phases.0.cell.*"]] + [["instrument.*"]] * 4,
        max_compiles=1)
    assert result.statistics.rw < 1e-6 and result.diagnostics == []


def _merging(gap):
    """Two half-occupied O that the data have 0.45 Å apart and the start ``gap``."""
    def phase(gap, occ):
        return _phase("P 1", (4.1, 5.3, 6.2, 90, 90, 90), [
            ("Ti", (0, 0, 0), 1, .5, None), ("O", (.4, .5, .5), occ, .8, None),
            ("O", (.4 + gap / 4.1, .5, .5), occ, .8, None)])
    model, values = _model(phase(.45, .5), "xray", r=R, qdamp=.05, record=dict(RECORD))
    step = model.q_step
    model.q_step = dataclasses.replace(step, back=np.eye(len(Q)))
    sq = SQData(q=Q.tolist(), values=model.evaluate(values).tolist(), convention="F_reduced")
    return _start(phase(gap, .6), flagged=False), sq


def test_a_list_that_is_refused_at_the_answer_is_said_and_breaks_nothing():
    """Two atoms, over-full together, that refine to nearer than two atoms can be."""
    start, sq = _merging(.9)
    data = transform_sq(sq, qmax=28.0, r=R)
    for given in (None, sq):
        result = rx.refine_pdf(*start, data, sq=given, extension=20.0,
                               stages=[["phases.0.atoms.O2.dof.0"]])
        found = [d for d in result.diagnostics if d.code.startswith("PDF_")]
        assert [d.code for d in found] == ["PDF_PAIRS_UNSETTLED"]
        assert "cannot be listed" in found[0].message
        assert result.statistics.esd_basis == "nyquist"


def test_a_flat_direction_is_no_edge():
    """Every occupancy and the scale: the step along it leads to an empty cell."""
    phase, data = _true("triclinic", sigma=.02)
    data.g = (np.array(data.g) + np.random.default_rng(1).normal(size=len(R)) * .02).tolist()
    result = rx.refine_pdf(*_start(phase), data, extension=20.0,
                           stages=[["instrument.*", "phases.0.atoms.*.occ"]])
    codes = {d.code for d in result.diagnostics}
    assert "PDF_WIDTH_NONPOSITIVE" not in codes
    assert "COVARIANCE_DIRECTION_DISCARDED" in codes


def test_more_parameters_than_points_get_no_esds():
    phase, data = _true(sigma=.02)
    result = rx.refine_pdf(*_start(phase), data, rmin=1.8, rmax=2.0, extension=20.0)
    assert result.statistics.n_independent < 2 and result.statistics.esd_basis is None
    assert [d.code for d in result.diagnostics if d.code != "HIGH_CORRELATION"] == [
        "PDF_NO_ESDS"]
    assert all(p.stderr is None for p in result.parameters)


def test_the_counts_the_cut_and_the_status_are_what_they_say(monkeypatch):
    phase, data = _true()
    data.sigma = np.linspace(.01, .1, len(R)).tolist()
    # what the esds call worthless changes nothing
    g = np.array(data.g)
    g[600:] += 5.0
    sigma = np.array(data.sigma)
    sigma[600:] = 1e9
    spoiled = data.model_copy(update={"g": g.tolist(), "sigma": sigma.tolist()})
    start = _start(phase, cell__a=.012, cell__c=-.02)
    stages = [["instrument.*"], ["phases.0.cell.*"]]
    assert _values(rx.refine_pdf(*start, spoiled, extension=20.0, stages=stages))[
        "phases.0.cell.a"] == pytest.approx(3.25, abs=1e-6)
    made, solve = [], pdf_fit._lm_outcome

    def counted(*a, **kw):
        made.append(solve(*a, **kw))
        return made[-1]
    monkeypatch.setattr(pdf_fit, "_lm_outcome", counted)
    result = rx.refine_pdf(*start, data, extension=20.0, stages=stages, rmin=4.0)
    np.testing.assert_allclose(result.sigma, data.sigma[250:])
    assert result.n_iterations == sum(o.nfev for o in made) and len(made) > 1
    assert result.support.independent_per_parameter == pytest.approx(
        result.statistics.n_independent / 2)
    short = rx.PDFRefinement(*start, extension=20.0).fit(data, stages=stages, max_nfev=2)
    assert short.status == "max_iter"


def test_a_start_on_its_upper_bound_can_leave_it():
    phase, data = _true()
    start = _start(phase, atoms__1__biso=.4)
    start[0].phases[0].atoms[1].biso.max = start[0].phases[0].atoms[1].biso.value
    result = rx.refine_pdf(*start, data, extension=20.0,
                           stages=[["instrument.*", "phases.0.atoms.O1.biso"]])
    assert _values(result)["phases.0.atoms.O1.biso"] == pytest.approx(.5, abs=1e-5)


def _isotropic(b):
    return _phase("P 1", (4, 4.4, 5.1, 90, 90, 90), [
        ("Zn", (0, 0, 0), 1, b, None), ("O", (.5, .5, .4), 1, b, None)])


def _solved_from(monkeypatch, b, **setting):
    """A noiseless crystal with B = 0.1, refined in its B from ``b``."""
    model, values = _model(_isotropic(.1), "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    for name, value in setting.items():
        monkeypatch.setattr(pdf_fit, name, value)
    return rx.refine_pdf(*_start(_isotropic(b)), data, extension=20.0,
                         stages=[["instrument.*", "phases.0.atoms.*.biso"]])


def test_a_solve_that_met_the_edge_of_its_grid_is_not_the_last(monkeypatch):
    """Whatever the cost says: with one that never changes, only the grid is left to ask."""
    result = _solved_from(monkeypatch, 1.5, _cost=lambda resid: 1.0)
    assert _values(result)["phases.0.atoms.O1.biso"] == pytest.approx(.1, abs=1e-3)


def test_a_noiseless_curve_settles_at_rounding(monkeypatch):
    result = _solved_from(monkeypatch, .2, FTOL=0.0)
    assert "PDF_PAIRS_UNSETTLED" not in {d.code for d in result.diagnostics}


def test_two_b_that_the_data_cannot_tell_apart_are_no_edge(monkeypatch):
    """Half a zinc and half a zinc on one site: what one B takes the other gives.

    A step along that may be a B of thousands, and listing the pairs of so
    broad a peak took gigabytes, so the question is asked of the pairs there are.
    """
    asked, compiled = pdf_fit._Fit.stopped_by, pdf_fit._Fit.compile

    def refused(*a, **kw):
        raise AssertionError("the edge check listed the pairs again")

    def watched(self, held):
        monkeypatch.setattr(pdf_fit._Fit, "compile", refused)
        try:
            return asked(self, held)
        finally:
            monkeypatch.setattr(pdf_fit._Fit, "compile", compiled)
    monkeypatch.setattr(pdf_fit._Fit, "stopped_by", watched)
    atoms = [("Zn", (0, 0, 0), .5, .4, None), ("Zn", (0, 0, 0), .5, .4, None),
             ("O", (.5, .5, .4), 1, .5, None)]
    phase = _phase("P 1", (4, 4.4, 5.1, 90, 90, 90), atoms)
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    noise = np.random.default_rng(4).normal(size=len(R)) * .05
    data = PDFData(r=R.tolist(), g=(model.evaluate(values) + noise).tolist(),
                   record=dict(RECORD))
    result = rx.refine_pdf(*_start(phase), data, extension=20.0,
                           stages=[["instrument.*", "phases.0.atoms.*.biso"]])
    assert "PDF_WIDTH_NONPOSITIVE" not in {d.code for d in result.diagnostics}


def test_a_step_that_gives_no_curve_is_taken_the_other_way():
    phase, data = _true()
    owner = rx.PDFRefinement(*_start(phase), extension=20.0)
    table = pdf_fit.PDFParameterTable(owner.structure, owner.instrument)
    fit = pdf_fit._Fit(owner, owner.structure, owner.instrument, data, None, table, 400, 10)
    theta, real = table.x0(), fit.residual
    want = fit.jacobian(theta)
    fit.residual = lambda at, *a: real(at, *a) * (np.nan if (at > theta).any() else 1.0)
    np.testing.assert_allclose(fit.jacobian(theta), want, rtol=1e-3,
                               atol=1e-4 * np.abs(want).max())


def test_a_pattern_that_frees_nothing_is_said():
    """The others still refine: a fixed position has no row for ``*.dof.*`` to find."""
    phase, data = _true()
    result = rx.PDFRefinement(*_start(phase), extension=20.0).fit(data, stages=[
        ["instrument.*"], ["phases.1.cell.*", "phases.0.cel.a*", "phases.0.cell.al*"]])
    said = [d for d in result.diagnostics if d.code == "STAGE_PATH_NOT_FREE"]
    assert [d.where for d in said] == [
        ["phases.1.cell.*"], ["phases.0.cel.a*"], ["phases.0.cell.al*"]]
    assert "Stage 2 asked for phases.1.cell.*, which matches no parameter" in said[0].message
    assert "phases.0.cell.a" in said[1].suggestion
    assert "phases.0.cell.alpha is fixed by the symmetry" in said[2].message
    assert result.free_paths == ["instrument.scale", "instrument.envelope.qdamp"]


def test_points_too_far_apart_are_not_counted_for_more_than_they_are():
    phase, data = _true(sigma=.02)
    few = np.arange(0, 350, 50)
    data = PDFData(r=R[few].tolist(), g=np.array(data.g)[few].tolist(), sigma=[.02] * 7,
                   record=dict(RECORD))
    result = rx.PDFRefinement(*_start(phase), extension=20.0).fit(data, stages=[
        ["instrument.*", "phases.0.cell.*", "phases.0.atoms.O1.biso", "phases.0.pdf.delta2"]])
    assert len(result.free_paths) == 6 == round(result.statistics.n_independent)
    assert result.statistics.esd_basis is None
    assert {"PDF_NO_ESDS", "PDF_UNDERSAMPLED"} <= {d.code for d in result.diagnostics}


def test_a_fit_that_ran_out_is_not_said_to_have_met_the_edge():
    phase, data = _true(sigma=.02)
    start = _start(phase, flagged=False, atoms__1__biso=2.5)
    for n, status in ((1, "max_iter"), (400, "converged")):
        result = rx.PDFRefinement(*start, extension=20.0).fit(
            data, stages=[["phases.0.atoms.*.biso"]], max_nfev=n)
        assert result.status == status
        assert "PDF_WIDTH_NONPOSITIVE" not in {d.code for d in result.diagnostics}


def test_uneven_steps_have_no_esds_without_those_of_the_s_of_q():
    """A dense stretch pulls on the fit by its points, and says no more for them."""
    phase, data = _true(sigma=.02)
    keep = np.r_[0:500, 500:len(R):8]
    data = PDFData(r=R[keep].tolist(), g=np.array(data.g)[keep].tolist(),
                   sigma=[.02] * len(keep), record=dict(RECORD))
    result = rx.refine_pdf(*_start(phase), data, extension=20.0)
    assert result.statistics.esd_basis is None
    said, = (d.message for d in result.diagnostics if d.code == "PDF_NO_ESDS")
    assert "the steps in r are uneven" in said


def test_a_floor_under_one_b_is_not_set_by_another_atom_s_pair():
    """The Zn-O pairs are sharpened fivefold and O spreads twentyfold: Zn has room."""
    phase = _phase(*CRYSTALS["wurtzite"], pdf=PDFTerms(rcut=2.5, sratio=P(value=.45)))
    phase.atoms[0].aniso = None
    phase.atoms[0].biso.value, phase.atoms[1].biso.value = .1, 2.0
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    for start in (.3, 1.5):
        result = rx.refine_pdf(*_start(phase, atoms__0__biso=start - .1), data, extension=20.0,
                               stages=[["instrument.*", "phases.0.atoms.*.biso"]])
        assert _values(result)["phases.0.atoms.Zn0.biso"] == pytest.approx(.1, abs=1e-4)
        assert result.diagnostics == []


def test_an_atom_the_data_do_not_show_costs_no_more_than_the_range():
    """Its B grows until a peak's tail is as long as the data and extension, and stops there.

    The pairs that reach the data go up as the cube of the distance, so without
    an end they filled the memory."""
    phase = _isotropic(.5)
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    noise = np.random.default_rng(1).normal(size=len(R)) * .02
    data = PDFData(r=R.tolist(), g=(model.evaluate(values) + noise).tolist(),
                   record=dict(RECORD))
    phase.atoms[1].z.value = .05
    result = rx.refine_pdf(*_start(phase), data, rmax=8.0, extension=8.0,
                           stages=[["instrument.*", "phases.0.atoms.*.biso"]])
    tail = np.sqrt(-2 * np.log(np.finfo(float).eps))        # σ to where a peak is nothing
    largest = 8 * np.pi**2 * (16.0 / tail)**2 / 2
    row = next(p for p in result.parameters if p.path == "phases.0.atoms.O1.biso")
    assert row.value == pytest.approx(largest, rel=1e-6)
    said = {d.code: d.message for d in result.diagnostics}
    assert set(said) == {"BOUND_HIT"} and row.at_bound
    assert "the largest B that this range" in said["BOUND_HIT"]
    phase.atoms[1].biso.value = 1.01 * largest
    with pytest.raises(ValueError, match="further than the data and their extension are long"):
        rx.refine_pdf(*_start(phase), data, rmax=8.0, extension=8.0)


def test_a_right_angle_no_symmetry_fixes_has_no_esd_of_the_step_s_making():
    """G(r) is even in β about 90° in this cell, so its slope there is 0."""
    phase = _phase("P 1", (4, 4.4, 5.1, 90, 90, 90), [
        ("Zn", (0, 0, 0), 1, .5, None), ("O", (.5, .5, .5), 1, .5, None)])
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    result = rx.refine_pdf(*_start(phase), data, extension=20.0,
                           stages=[["instrument.*", "phases.0.cell.a", "phases.0.cell.beta"]])
    esd = {p.path: p.stderr for p in result.parameters}
    assert esd["phases.0.cell.beta"] is None and esd["phases.0.cell.a"] > 0


def test_a_fit_goes_on_along_the_edge_it_met():
    """One B is driven to nothing first, and δ₂, which narrows the same pairs, is freed then."""
    phase = _phase(*CRYSTALS["wurtzite"], pdf=PDFTerms(delta2=P(value=2.5)))
    phase.atoms[0].aniso = None
    phase.atoms[0].biso.value = phase.atoms[1].biso.value = .3
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    phase.atoms[0].biso.value = 1.5
    rw = []
    for delta2, stages in ((.5, [["instrument.*", "phases.0.atoms.O1.biso"], ["phases.0.pdf.delta2"]]),
                           (2.5, [["instrument.*", "phases.0.atoms.O1.biso", "phases.0.pdf.delta2"]])):
        phase.pdf.delta2.value = delta2
        result = rx.refine_pdf(*_start(phase), data, extension=20.0, stages=stages)
        assert _values(result)["phases.0.atoms.O1.biso"] < .02
        rw.append(result.statistics.rw)
    assert rw[0] == pytest.approx(rw[1], rel=1e-3)


def test_a_broad_atom_is_no_unseen_one():
    """B = 10 Å² seen over 2.5 Å: the peak is as wide as the range, and there."""
    phase = _phase("P 1", (4, 4.4, 5.1, 90, 90, 90), [
        ("Zn", (0, 0, 0), 1, .5, None), ("O", (.5, .5, .4), 1, 10., None)])
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    phase.atoms[1].biso.value = 2.0
    result = rx.refine_pdf(*_start(phase, flagged=False), data, rmax=4.0, extension=20.0,
                           stages=[["phases.0.atoms.*.biso"]])
    assert result.parameters[1].value > 5       # scale and qdamp are held a little off
    assert "BOUND_HIT" not in {d.code for d in result.diagnostics}
    start = _start(phase, flagged=False)
    start[1].scale.value, start[1].envelope.qdamp.value = 1.0, .05
    result = rx.refine_pdf(*start, data, rmax=4.0, extension=20.0,
                           stages=[["phases.0.atoms.*.biso"]])
    assert _values(result)["phases.0.atoms.O1.biso"] == pytest.approx(10, abs=.05)
    assert result.diagnostics == []


def test_an_empty_site_holds_nothing_back():
    phase = _phase("P 1", (4, 4.4, 5.1, 90, 90, 90), [
        ("Zn", (0, 0, 0), 1, .5, None), ("O", (.5, .5, .4), 1, .5, None),
        ("O", (0, 0, .18), 0, .5, None)], pdf=PDFTerms(delta2=P(value=2.5)))
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    phase.pdf.delta2.value = 0.0
    result = rx.refine_pdf(*_start(phase), data, extension=20.0,
                           stages=[["instrument.*", "phases.0.pdf.delta2"]])
    assert _values(result)["phases.0.pdf.delta2"] == pytest.approx(2.5, abs=1e-4)


def test_whole_cells_change_nothing_and_very_many_are_refused():
    """The list of pairs was as large as the cells between two atoms were many."""
    phase, _ = _true("triclinic")
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    here = model.evaluate(values)
    for cells in (3.0, -40.0):
        moved = phase.model_copy(deep=True)
        moved.atoms[1].x.value += cells
        model, values = _model(moved, "xray", r=R, qdamp=.05, record=dict(RECORD))
        np.testing.assert_allclose(model.evaluate(values), here, atol=1e-9)
    moved.atoms[1].x.value = 3e10
    with pytest.raises(ValueError, match="atoms 0 and 1 of the phase.* cells away from each other"):
        _model(moved, "xray", r=R, qdamp=.05, record=dict(RECORD))


def test_a_grid_as_printed_is_even_enough_for_esds():
    phase = _phase(*CRYSTALS["wurtzite"])
    r = np.round(np.arange(1.5, 12, .0125), 3)
    model, values = _model(phase, "xray", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    assert rx.refine_pdf(*_start(phase), data, extension=20.0).statistics.esd_basis == "nyquist"


def test_data_coarser_than_the_s_of_q_allows_are_judged_on_their_own_points():
    phase, _ = _true()
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    sq = SQData(q=Q.tolist(), convention="F_reduced", values=dataclasses.replace(
        model, q_step=dataclasses.replace(model.q_step, back=np.eye(len(Q)))
    ).evaluate(values).tolist())
    data = transform_sq(sq, qmax=28.0, r=np.arange(1.5, 12, .2))
    result = rx.refine_pdf(*_start(phase), data, sq=sq, extension=20.0)
    assert result.statistics.n_covariance_points == len(data.r)


def test_a_trial_at_angles_that_make_no_cell_is_a_step_not_taken():
    phase, data = _true("triclinic")
    owner = rx.PDFRefinement(*_start(phase, flagged=False), extension=20.0)
    table = pdf_fit.PDFParameterTable(owner.structure, owner.instrument)
    table.set_vary(["phases.0.cell.alpha", "phases.0.cell.beta", "phases.0.cell.gamma"], True)
    fit = pdf_fit._Fit(owner, owner.structure, owner.instrument, data, None, table, 400, 10)
    curve = fit.residual(np.array([60.0, 60.0, 130.0]))
    assert len(curve) == len(fit.residual(table.x0())) and np.isnan(curve).all()


def test_a_limit_of_the_caller_s_own_is_not_called_the_model_s():
    phase, data = _true()
    start = _start(phase, atoms__1__biso=1.0)
    start[0].phases[0].atoms[1].biso.min = .9
    result = rx.refine_pdf(*start, data, extension=20.0,
                           stages=[["instrument.*", "phases.0.atoms.O1.biso"]])
    said, = (d for d in result.diagnostics if d.code == "BOUND_HIT")
    assert said.suggestion and "extension" not in said.message + said.suggestion


def test_a_narrow_pair_that_is_held_is_no_edge():
    """σ = 0.012 Å, which the model draws, and nothing free that would change it."""
    phase = _isotropic(8 * np.pi**2 * .012**2 / 2)
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    result = rx.refine_pdf(*_start(phase), data, extension=20.0,
                           stages=[["instrument.*", "phases.0.cell.a"]])
    assert result.statistics.rw < 1e-6 and result.diagnostics == []


#: Å², the tensor of an atom that is narrow along one direction off every axis
TILTED = (.0045, .0052, .0034, .0021, -.0016, .0012)


def _tilted(u, b):
    return _phase("P 1", (4.1, 5.3, 6.2, 81, 97, 104), [
        ("Ti", (.11, .23, .37), 1, b, None),
        ("O", (.55, .62, .71), 1, .5, AnisoU.from_values(u))], pdf=PDFTerms())


def _fit_of(phase, data, free, extension=4.0):
    owner = rx.PDFRefinement(*_start(phase, flagged=False), extension=extension)
    table = pdf_fit.PDFParameterTable(owner.structure, owner.instrument)
    table.set_vary(free, True)
    return pdf_fit._Fit(owner, owner.structure, owner.instrument, data, None, table, 400, 10)


NOTHING = PDFData(r=R.tolist(), g=np.zeros(len(R)).tolist(), record=dict(RECORD))


def test_the_rows_laid_for_isotropic_atoms_hold_every_pair():
    """Rows left out are ones another row reaches first, whatever way the fit goes."""
    phase = _tilted(TILTED, .5)
    phase.atoms[1].aniso = None
    phase.pdf.delta2 = P(value=1.0)
    fit = _fit_of(phase, NOTHING, ["phases.0.atoms.*.biso", "phases.0.pdf.delta2"])
    at, rng = fit.table.x0(), np.random.default_rng(3)
    rows, here, met = fit.widths(at), fit._variances(at), 0
    assert len(rows.T) < len(here) / 10
    for _ in range(200):
        way = rng.normal(size=len(at)) * np.maximum(np.abs(at), 1e-3)
        slope = (fit._variances(at + 1e-5 * way) - fit._variances(at - 1e-5 * way)) / 2e-5
        if (rows.T @ way).min() >= 0:
            assert slope.min() > -1e-6
            continue
        # as far as the rows let it go, and there along the tangents
        far = min(-(v / w) for v, w in zip(rows.T @ at + rows.c, rows.T @ way, strict=True)
                  if w < 0)
        assert (here + far * slope).min() == pytest.approx(2, rel=1e-3)
        met += 1
    assert met > 100


def test_a_pair_that_a_step_finds_too_narrow_gets_a_row():
    """A tensor's narrowest pair is in a direction, and need not have a row at first."""
    fit = _fit_of(_tilted((.007, .007, .007, 0, 0, 0), .5), NOTHING, ["phases.0.atoms.O1.adp.*"])
    at = fit.table.x0()
    fit.widths(at)
    first, found = set(fit.laid), 0
    for u in np.random.default_rng(1).normal(size=(20, 3)):
        u /= np.linalg.norm(u)
        flat = .007 * np.eye(3) - .0075 * np.outer(u, u)
        there = at.copy()
        there[:] = (flat[0, 0], flat[1, 1], flat[2, 2], flat[0, 1], flat[0, 2], flat[1, 2])
        fit.met, fit.watch = set(), True
        try:
            fit.residual(there)
        except pdf_fit._MetPairError:
            assert fit.met and not fit.met & first
            found += 1
        else:
            continue
        rows = fit.widths(at)
        assert fit.met <= fit.laid
        # with its row, that step is one the solver may not take
        assert (rows.T @ there + rows.c).min() < 0
    assert found


def test_a_narrow_tensor_ends_a_fit_with_a_result():
    """Its narrowest pair is in a direction, neither the nearest nor the furthest."""
    r = np.arange(150, 601, 2) * .01
    q = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))[0]
    u = q @ np.diag([.0008, .006, .009]) @ q.T
    true = _tilted((u[0, 0], u[1, 1], u[2, 2], u[0, 1], u[0, 2], u[1, 2]), .2)
    model, values = _model(true, "xray", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    for held in (.3, .8):
        result = rx.refine_pdf(
            *_start(_tilted((.007, .007, .007, .001, 0, 0), held), flagged=False), data, extension=4.0,
            stages=[["instrument.scale", "phases.0.atoms.O1.adp.*"]])
        assert result.status == "converged" and np.isfinite(result.statistics.rw)


def test_a_row_that_no_step_can_move_is_said(monkeypatch):
    phase, data = _true()
    fit = _fit_of(phase, data, ["instrument.scale", "phases.0.atoms.O1.biso"], 20.0)
    at, curve = fit.table.x0(), fit.residual
    column = fit.table.free_paths.index("phases.0.atoms.O1.biso")

    def none_beside(theta, model=None, weight=None):
        out = curve(theta, model, weight)
        return out if theta[column] == at[column] else out * np.nan
    monkeypatch.setattr(fit, "residual", none_beside)
    slopes = fit.jacobian(at)
    assert np.isfinite(slopes).all() and not slopes[:, column].any()
    where, said, _ = fit.stopped_by(np.zeros(len(at), dtype=bool))
    assert where == ["phases.0.atoms.O1.biso"] and "could not try phases.0.atoms.O1.biso" in said
    assert "not at a minimum" not in said


@pytest.mark.parametrize("start", [.004, 0.])
def test_a_relative_resolution_comes_back_with_the_displacements_of_two_sites(start):
    """Planted in made neutron data with noise, and started at twice its value and at its
    default, where G(r) is even about it."""
    r = np.arange(150, 4001) * .01
    q = np.arange(40, 2401) * .0125
    salt = _phase("F m -3 m", (5.64,) * 3 + (90,) * 3, [
        ("Na", (0, 0, 0), 1, .4, None), ("Cl", (.5, .5, .5), 1, .9, None)])
    record = {"qmin": float(q[0]), "qmax": float(q[-1]), "rule": "rectangle", "window": "none",
              "n_q": len(q), "q_even": True}
    st, ins = _start(salt, "neutron", flagged=False)
    ins.scale.value, ins.envelope.qdamp.value = 1.0, .02
    ins.broadening = _broad("additive", .002)
    table = pdf_fit.PDFParameterTable(st, ins)
    values = table.decode(table.x0())
    blank = PDFData(r=r.tolist(), g=[0.] * len(r), record=record)
    model = compile_pdf_model(st, ins, blank, values=values, extension=40.0, q=q)
    model.q_step = dataclasses.replace(model.q_step, back=np.eye(len(q)))
    f = model.evaluate(values)      # the F(Q) that the G(r) is the transform of
    esd = np.full(len(q), .02 * np.sqrt(np.mean(f**2)))
    noisy = f + esd * np.random.default_rng(20261225).standard_normal(len(q))
    sq = SQData(q=q.tolist(), values=noisy.tolist(), sigma=esd.tolist(), convention="F_reduced")
    st, ins = _start(salt, "neutron", flagged=False, atoms__0__biso=.2, atoms__1__biso=-.2)
    ins.envelope.qdamp.value = .02
    ins.broadening = _broad("additive", start)
    result = rx.refine_pdf(st, ins, transform_sq(sq, qmax=float(q[-1]), r=r), sq=sq,
                           extension=40.0, stages=[
        ["instrument.scale", "instrument.broadening.*", "phases.0.atoms.*.biso"]])
    assert result.status == "converged" and result.statistics.esd_basis == "covariance"
    got = {p.path: p for p in result.parameters}
    for path, true, least in (("instrument.broadening.dq_over_q", .002, 2e-4),
                              ("phases.0.atoms.Na0.biso", .4, .05),
                              ("phases.0.atoms.Cl1.biso", .9, .05)):
        assert 0 < got[path].stderr < least
        assert abs(got[path].value - true) < 2 * got[path].stderr


@pytest.mark.parametrize("kind, least", [("multiplicative", .02), ("additive", .004)])
def test_an_unseen_atom_with_a_free_broadening_is_named_with_it(kind, least):
    """The two together are too broad to list where neither is alone."""
    r = np.arange(150, 801, 2) * .01

    def crystal(*more):
        return _phase("P 1", (4, 4.4, 5.1, 90, 90, 90),
                      [("Zn", (0, 0, 0), 1, .5, None), *more])
    model, values = _model(crystal(), "xray", r=r, qdamp=.05, record=dict(RECORD),
                           extension=8.0)
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    structure, instrument = _start(crystal(("O", (.5, .5, .4), 1, 2., None)), flagged=False)
    instrument.scale.value, instrument.envelope.qdamp.value = 1.0, .05
    instrument.broadening = _broad(kind, least, min=least)
    result = rx.refine_pdf(structure, instrument, data, extension=8.0, stages=[
        ["instrument.scale", "instrument.broadening.*", "phases.0.atoms.*.biso"]])
    said, = (d.message for d in result.diagnostics if d.code == "PDF_PAIRS_UNSETTLED")
    assert BROADENING[kind] in said and "a B of" in said and "larger extension" in said
    assert all("largest B" not in d.message for d in result.diagnostics)
    # brought back under the largest B it ends at 0.10, with Qbroad in its place
    assert result.statistics.rw < .06


@pytest.mark.parametrize("kind, value", [
    ("multiplicative", .08), ("multiplicative", .15), ("additive", .03), ("additive", .05)])
def test_a_broadening_that_leaves_does_not_hold_a_b_back(kind, value):
    """The largest B was worked out at the broadening the fit started from."""
    r = np.arange(1., 4.001, .02)

    def phase(b):
        return _phase("P 1", (4.2, 4.6, 5.1, 90, 90, 90), [
            ("Zn", (0, 0, 0), 1, .6, None), ("O", (.5, .42, .12), 1, b, None)])
    record = {"qmin": None}
    model, values = _model(phase(7.), "neutron", r=r, record=record)
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=record)
    structure, instrument = _start(phase(2.), kind="neutron", flagged=False)
    instrument.broadening = _broad(kind, value)
    instrument.envelope.qdamp.value = values["instrument.envelope.qdamp"]
    result = rx.refine_pdf(structure, instrument, data, stages=[
        ["instrument.scale", "instrument.broadening.*", "phases.0.atoms.*.biso"]])
    assert _values(result)["phases.0.atoms.O1.biso"] == pytest.approx(7, abs=1e-3)
    assert "BOUND_HIT" not in {d.code for d in result.diagnostics
                               if "phases.0.atoms.O1.biso" in d.where}


@pytest.mark.parametrize("sratio", [1., 1.4])
@pytest.mark.parametrize("kind, value", [
    (None, 0.), ("multiplicative", .03), ("additive", .01), ("additive", .055)])
def test_the_largest_u_is_the_one_the_pairs_of_can_be_listed(kind, value, sratio):
    phase = _isotropic(.5)
    phase.pdf = PDFTerms(rcut=3.0, sratio=P(value=sratio))
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    if kind:
        values = {**values, f"instrument.broadening.{BROADENING[kind]}": value}
    largest = 8 * np.pi**2 * model.largest_u(values)
    at = {**values, "phases.0.atoms.Zn0.biso": largest * (1 - 1e-9)}
    assert model.radius(at).max() == pytest.approx(model.end + model.longest)
    with pytest.raises(ValueError, match="larger extension"):
        model.radius({**at, "phases.0.atoms.Zn0.biso": largest * 1.01})


def test_a_resolution_that_takes_up_the_whole_range_leaves_no_u():
    """Past a = longest/(TAIL·far) the instrument alone spreads a peak too far."""
    model, values = _model(_isotropic(.5), "xray", r=R, qdamp=.05, record=dict(RECORD))
    values = {**values, "instrument.broadening.dq_over_q": .06}
    assert model.largest_u(values) == 0
    with pytest.raises(ValueError, match="a larger extension is no cure. Give a smaller dq_over_q"):
        model.radius(values)


@pytest.mark.parametrize("kind", ["xray", "neutron"])
def test_the_checks_of_a_powder_fit_are_given_the_phase_of_one(kind, monkeypatch):
    """A check that starts to read another field of a phase finds it."""
    seen = []
    monkeypatch.setattr(pdf_fit, "check_biso_negative",
                        lambda table, model: seen.extend(model.phases) or [])
    phase, data = _true(kind=kind)
    rx.refine_pdf(*_start(phase, kind), data, extension=20.0)
    assert {type(p) for p in seen} == {CompiledPhase}
    assert not len(seen[0].reflections.d) and seen[0].mode == "rietveld"
    assert [len(rot) for rot, _ in seen[0].sites.ops] == [2, 2]


def test_only_a_step_that_gains_something_is_stopped_at_the_edge():
    """σ = 0.012 Å is drawn, and a fit that starts at it is at its minimum."""
    def crystal(sigma):
        return _isotropic(8 * np.pi**2 * sigma**2 / 2)
    model, values = _model(crystal(.012), "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    for start, stopped in ((.012, False), (.05, True)):
        structure, instrument = _start(crystal(start), flagged=False)
        instrument.scale.value, instrument.envelope.qdamp.value = 1.0, .05
        result = rx.refine_pdf(structure, instrument, data, extension=20.0,
                               stages=[["phases.0.atoms.*.biso"]])
        said = [d.message for d in result.diagnostics if d.code == "PDF_WIDTH_NONPOSITIVE"]
        assert bool(said) == stopped


def test_pairs_too_many_for_the_memory_end_the_listing_and_not_the_fit(monkeypatch):
    phase, data = _true()
    listed, times = pdf_fit._Fit.compile, []

    def compile_(self, *args, **kwargs):
        times.append(1)
        if len(times) > 1:
            raise MemoryError
        return listed(self, *args, **kwargs)
    monkeypatch.setattr(pdf_fit._Fit, "compile", compile_)
    result = rx.refine_pdf(*_start(phase, atoms__1__biso=.3), data, extension=20.0,
                           stages=[["instrument.*", "phases.0.atoms.*.biso"]])
    said, = (d for d in result.diagnostics if d.code == "PDF_PAIRS_UNSETTLED")
    assert "more than the memory holds" in said.message


def _salt(*b):
    return _phase("F m -3 m", (5.64,) * 3 + (90,) * 3, [
        (s, (x,) * 3, 1, each, None) for s, x, each in zip(("Na", "Cl"), (0, .5), b)])


@pytest.mark.parametrize("scale", [1., 2.])
@pytest.mark.parametrize("start", [0., 1e-6])
@pytest.mark.parametrize("kind, true", [
    ("additive", .01), ("additive", .0002), ("multiplicative", .078)])
def test_a_fit_leaves_a_broadening_of_none(kind, true, start, scale):
    """G(r) is even about it, so a slope alone sends the fit to where there are no peaks,
    and a step that is always long never arrives at a small one."""
    r = np.arange(150, 1501, 4) * .01
    blank = PDFData(r=r.tolist(), g=[0.] * len(r), record=dict(RECORD))
    structure, instrument = _start(_salt(.4, .9), "neutron", flagged=False)
    instrument.scale.value, instrument.envelope.qdamp.value = 1.0, .03
    instrument.broadening = _broad(kind, true)
    table = pdf_fit.PDFParameterTable(structure, instrument)
    values = table.decode(table.x0())
    g = compile_pdf_model(structure, instrument, blank, values=values, extension=10.0
                          ).evaluate(values)
    data = blank.model_copy(update={"g": g.tolist()})
    structure = Structure(phases=[_salt(.6, .6)])
    instrument.scale.value, instrument.envelope.qdamp.value = scale, .03
    instrument.broadening = _broad(kind, start)
    result = rx.refine_pdf(structure, instrument, data, extension=10.0, stages=[
        ["instrument.scale", "instrument.broadening.*", "phases.0.atoms.*.biso"]])
    got = {p.path: p.value for p in result.parameters}
    assert got[f"instrument.broadening.{BROADENING[kind]}"] == pytest.approx(true, rel=1e-3)
    assert result.statistics.rw < 1e-6


@pytest.mark.parametrize("kind, asked, said", [
    (None, "instrument.broadening.dq_over_q", "give the instrument a broadening, AdditiveBr"),
    (None, "instrument.qbroad", "give the instrument a broadening, AdditiveBr"),
    ("additive", "instrument.broadening.qbroad", "the one parameter instrument.broadening.dq_over_q"),
    ("multiplicative", "instrument.qbroad", "the one parameter instrument.broadening.qbroad")])
def test_a_stage_that_names_a_broadening_there_is_not_is_told_what_there_is(kind, asked, said):
    structure, instrument = _start(_salt(.6, .6), "neutron", flagged=False)
    instrument.broadening = kind and _broad(kind, .001)
    data = PDFData(r=R.tolist(), g=[0.] * len(R), record=dict(RECORD))
    with pytest.raises(ValueError, match=re.escape(said)):
        rx.refine_pdf(structure, instrument, data, extension=20.0, stages=[[asked]])


@pytest.mark.parametrize("crystal, glob, hint", [
    ("wurtzite", "phases.0.pdf.delta*", "pdf=PDFTerms"),
    ("wurtzite", "instrument.broadening.*", "AdditiveBroadening() or MultiplicativeBroadening()"),
    (None, "phases.*.atoms.*.dof.*", "No atom of this phase has a position"),
    (None, "phases.0.atoms.*.x", "Leave it out"),
    ("wurtzite", "phases.0.atoms.*.z", "dof rows")])
def test_what_is_said_of_a_pattern_could_be_done(crystal, glob, hint):
    fixed = ("F m -3 m", (4.1, 4.1, 4.1, 90, 90, 90), [("Cu", (0, 0, 0), 1, .5, None)])
    phase = _phase(*(CRYSTALS[crystal] if crystal else fixed))
    table = pdf_fit.PDFParameterTable(*_start(phase, flagged=False))
    assert hint in pdf_fit._freed_nothing(glob, 1, table).suggestion


def _with_an_empty_site(true, start, free, **setting):
    """An atom of no width that is not there: any step of its occupancy has no curve."""
    def crystal(a):
        return _phase("P 1", (a, 4.4, 5.1, 90, 90, 90), [
            ("O", (.5, 0, .6), 0, 0., None), ("Zn", (0, 0, 0), 1, .5, None),
            ("O", (.5, .5, .4), 1, .5, None)])
    r = np.arange(150, 801, 2) * .01
    model, values = _model(crystal(true), "xray", r=r, qdamp=.05, record=dict(RECORD),
                           extension=4.0)
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    structure, instrument = _start(crystal(start), flagged=False)
    instrument.scale.value, instrument.envelope.qdamp.value = 1.0, .05
    return rx.PDFRefinement(structure, instrument, extension=4.0).fit(
        data, stages=[["instrument.scale", "phases.0.atoms.O0.occ", free]], **setting)


def test_a_fit_that_ran_out_of_rounds_reads_the_list_it_ended_on():
    result = _with_an_empty_site(4.1, 3.9, "phases.0.cell.a", max_compiles=1)
    assert _values(result)["phases.0.cell.a"] == pytest.approx(4.1, abs=1e-4)
    said, = (d.message for d in result.diagnostics if d.code == "PDF_PAIRS_UNSETTLED")
    assert "after 1 round of listing" in said


def test_a_minimum_with_a_row_no_step_could_try_is_not_called_an_edge():
    result = _with_an_empty_site(4.1, 4.1, "instrument.envelope.qdamp")
    said, = (d for d in result.diagnostics if d.code == "PDF_WIDTH_NONPOSITIVE")
    assert result.statistics.rw < 1e-9 and said.where == ["phases.0.atoms.O0.occ"]
    assert "not at a minimum" not in said.message and "larger biso or U" in said.suggestion


def test_a_solve_that_meets_a_new_pair_leaves_that_pair_its_room():
    """Taken up where it jammed, the pair's row had none, and held nothing."""
    r = np.arange(150, 601, 2) * .01
    q = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))[0]
    u = q @ np.diag([.0008, .006, .009]) @ q.T
    model, values = _model(_tilted((u[0, 0], u[1, 1], u[2, 2], u[0, 1], u[0, 2], u[1, 2]), .2),
                           "xray", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    fit = _fit_of(_tilted((.007, .007, .007, .001, 0, 0), .8), data,
                  ["instrument.scale", "phases.0.atoms.O1.adp.*"])
    first = fit.model
    fit.max_compiles = 12
    kept, compiled = [], fit.compile

    def compile_(values, *more):
        if fit.model is first:
            kept.append(fit._variances(fit.table.x0()).min())
        return compiled(values, *more)
    fit.compile = compile_
    fit.solve()
    assert kept[0] > 1.5        # the rows stand at 2, and 1 is where there is no curve


def test_the_evaluations_of_a_solve_that_starts_over_are_counted(monkeypatch):
    r = np.arange(150, 601, 2) * .01
    q = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))[0]
    u = q @ np.diag([.0008, .006, .009]) @ q.T
    model, values = _model(_tilted((u[0, 0], u[1, 1], u[2, 2], u[0, 1], u[0, 2], u[1, 2]), .2),
                           "xray", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    solve, dropped, ends = pdf_fit._lm_outcome, [], []

    def counted(residual, *args, **kwargs):
        asked = []

        def one(theta):
            asked.append(1)
            return residual(theta)
        try:
            out = solve(one, *args, **kwargs)
        except pdf_fit._MetPairError:
            dropped.append(len(asked))
            raise
        ends.append(out.nfev)
        return out
    monkeypatch.setattr(pdf_fit, "_lm_outcome", counted)
    result = rx.refine_pdf(
        *_start(_tilted((.007, .007, .007, .001, 0, 0), .8), flagged=False), data, extension=4.0,
        stages=[["instrument.scale", "phases.0.atoms.O1.adp.*"]])
    assert dropped and result.n_iterations == sum(dropped) + sum(ends)


def test_a_solve_is_not_said_to_have_gone_past_its_cap():
    """The solver measures a curvature at a qdamp of 0, and does not count that."""
    phase = _isotropic(.5)
    model, values = _model(phase, "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    phase.atoms[1].biso.value, phase.cell.a.value = 1.5, 4.03
    structure, instrument = _start(phase, flagged=False)
    instrument.envelope.qdamp.value = 0.0
    fit = rx.PDFRefinement(structure, instrument, extension=4.0)
    result = fit.fit(data, max_nfev=12, max_compiles=1, stages=[
        ["instrument.*", "phases.0.atoms.*.biso", "phases.0.cell.a"]])
    assert result.n_iterations <= 12


def test_an_edge_is_looked_for_in_the_crystal_refined(monkeypatch):
    """The least-squares step moves the cell too, and a pair of that crystal is not in this one."""
    model, values = _model(_isotropic(.012), "xray", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    start = _isotropic(.03)
    start.cell.a.value *= 1.001
    fit = _fit_of(start, data, ["phases.0.atoms.*.biso", "phases.0.cell.a"], 20.0)
    look, asked = fit.model.too_narrow, []
    monkeypatch.setattr(fit.model, "too_narrow",
                        lambda at, *more: asked.append(at) or look(at, *more))
    fit.stopped_by(np.zeros(3, dtype=bool))
    (at,), here = asked, fit.table.decode(fit.table.x0())
    assert at["phases.0.cell.a"] == here["phases.0.cell.a"]
    assert at["phases.0.atoms.O1.biso"] < here["phases.0.atoms.O1.biso"]


def test_a_new_list_of_pairs_has_no_row_yet(monkeypatch):
    """Rows of the list before may be numbers past the end of this one."""
    fit = _fit_of(_isotropic(.5), NOTHING, ["phases.0.atoms.Zn0.biso"])
    fit.laid, seen = {10**9}, []
    monkeypatch.setattr(fit, "widths", lambda theta: seen.append(set(fit.laid)))
    fit.solve()
    assert seen and not any(seen)


def test_a_model_with_no_pair_in_range_has_none_too_narrow():
    r = np.arange(100, 301, 2) * .01
    phase = _phase("P 1", (12, 12, 12, 90, 90, 90), [("Zn", (0, 0, 0), 1, .5, None)])
    data = PDFData(r=r.tolist(), g=(-r).tolist(), record=dict(RECORD))
    fit = _fit_of(phase, data, ["phases.0.atoms.Zn0.biso"], 0.0)
    fit.watch = True
    assert len(fit.model.pairs.i) == 0 and fit._too_narrow(fit.table.x0()) == []


def test_a_noisy_minimum_near_the_edge_is_a_minimum():
    """σ = 0.0125 Å from below, with nothing left to gain but the rounding of a step."""
    def crystal(sigma):
        return _isotropic(8 * np.pi**2 * sigma**2 / 2)
    r = np.arange(150, 801, 2) * .01
    model, values = _model(crystal(.0125), "xray", r=r, qdamp=.05, record=dict(RECORD))
    noise = .02 * np.random.default_rng(1).normal(size=len(r))
    data = PDFData(r=r.tolist(), g=(model.evaluate(values) + noise).tolist(),
                   sigma=[.02] * len(r), record=dict(RECORD))
    structure, instrument = _start(crystal(.0115), flagged=False)
    instrument.scale.value, instrument.envelope.qdamp.value = 1.0, .05
    result = rx.refine_pdf(structure, instrument, data, extension=20.0,
                           stages=[["instrument.scale", "phases.0.atoms.*.biso"]])
    assert result.diagnostics == []
    assert _values(result)["phases.0.atoms.Zn0.biso"] == pytest.approx(
        8 * np.pi**2 * .0125**2 / 2, rel=.05)


def _split_pair(vary=None):
    """An oxygen at half occupancy off the mirror of P n m a, and the G(r) of it on the mirror."""
    phase = _toy(.27, occ=.5)
    for atom in phase.atoms:
        for c in (atom.x, atom.y, atom.z):
            c.vary = None
    o1 = phase.atoms[2]
    o1.x.vary = o1.y.vary = o1.z.vary = vary
    model, values = _model(_toy(.25), "neutron", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD),
                   sigma=[.02] * len(R))
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))
    return rx.PDFRefinement(Structure(phases=[phase]), ins, extension=20.0), data


ONTO_THE_MIRROR = [["instrument.scale", "phases.0.atoms.O1.dof.*"]]


def test_a_split_atom_that_lands_keeps_its_count_in_the_next_fit():
    ref, data = _split_pair()
    first = ref.fit(data, stages=ONTO_THE_MIRROR)
    kept = [d for d in first.diagnostics if d.code == "SITE_MULTIPLICITY_KEPT"]
    assert [d.where for d in kept] == [["phases.0.atoms.O1"]]
    assert "PDFRefinement" in kept[0].message and first.statistics.rw < 1e-6
    again = ref.fit(data, stages=[["instrument.scale"]])
    assert again.statistics.rw < 1e-6
    assert again.instrument.scale.value == pytest.approx(1, abs=1e-6)
    assert "SITE_MULTIPLICITY_KEPT" in [d.code for d in again.diagnostics]
    # a new occupancy is a new statement, and is counted on the mirror
    ref.structure.phases[0].atoms[2].occ.value = 1.0
    assert ref.fit(data, stages=[["instrument.scale"]]).statistics.rw < 1e-4


def test_an_atom_that_lands_on_a_fixed_position_loses_its_flag():
    """The start is one of eight images round the fluorite oxygen's position."""
    cell = {k: P(value=v) for k, v in dict(a=5.41, b=5.41, c=5.41, alpha=90., beta=90.,
                                           gamma=90.).items()}
    def ceria(x, occ, vary=None):
        o = {c: P(value=x, vary=vary) for c in "xyz"}
        return rx.Phase(name="CeO2", space_group="F m -3 m", cell=cell, atoms=[
            rx.Atom(label="Ce1", species="Ce", biso=P(value=.4), **{c: P(value=0.) for c in "xyz"}),
            rx.Atom(label="O1", species="O", occ=P(value=occ), biso=P(value=.6), **o)])
    model, values = _model(ceria(.25, 1.), "neutron", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD),
                   sigma=[.02] * len(R))
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))
    ref = rx.PDFRefinement(Structure(phases=[ceria(.256, .25, True)]), ins, extension=20.0)
    first = ref.fit(data, stages=ONTO_THE_MIRROR)
    assert first.structure.phases[0].atoms[1].x.vary is None
    assert "SITE_DOFS_RENUMBERED" in [d.code for d in first.diagnostics]
    assert ref.fit(data, stages=[["instrument.scale"]]).statistics.rw < 1e-5


def test_what_the_structure_leaves_open_is_said():
    phase, data = _true()
    start = _start(phase)
    start[0].phases[0].atoms[1].species = "O3-"
    said = rx.refine_pdf(*start, data, extension=20.0).diagnostics
    assert "SPECIES_FALLBACK_NEUTRAL" in [d.code for d in said]
    phase, data = _true(kind="neutron")
    start = _start(phase, "neutron")
    start[0].phases[0].atoms[0].species = "Gd"
    said = {d.code: d for d in rx.refine_pdf(*start, data, extension=20.0).diagnostics}
    assert said["NEUTRON_RESONANT_ABSORBER"].where == ["phases.0.atoms.Zn0"]


def test_a_space_group_that_names_no_setting_is_said():
    si = {c: P(value=.125) for c in "xyz"}
    cell = {k: P(value=v) for k, v in dict(a=5.431, b=5.431, c=5.431, alpha=90., beta=90.,
                                           gamma=90.).items()}
    phase = rx.Phase(name="Si", space_group="F d -3 m", cell=cell,
                     atoms=[rx.Atom(label="Si1", species="Si", biso=P(value=.5), **si)])
    data = _true()[1]
    said = rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
    assert "SPACE_GROUP_SETTING_ASSUMED" in [d.code for d in said]
    phase.space_group = "F d -3 m:2"
    said = rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
    assert "SPACE_GROUP_SETTING_ASSUMED" not in [d.code for d in said]


@pytest.mark.parametrize("stages, held", [
    ([["instrument.*"]], False), ([["instrument.*", "phases.0.atoms.*.dof.*"]], True)])
def test_a_held_origin_is_said_where_a_stage_met_it(stages, held):
    phase, data = _true()
    start = _start(phase)
    start[0].phases[0].floating_origin = "hold"
    said = [d for d in rx.refine_pdf(*start, data, stages=stages, extension=20.0).diagnostics
            if d.code == "ORIGIN_FIXED_ON_POLAR_AXIS"]
    assert len(said) == held
    assert all("unhold" not in d.suggestion for d in said)


def test_a_flagged_coordinate_the_origin_holds_is_said():
    phase, data = _true()
    start = _start(phase)
    start[0].phases[0].floating_origin = "hold"
    for atom in start[0].phases[0].atoms:
        atom.z.vary = True
    said = rx.refine_pdf(*start, data, extension=20.0).diagnostics
    assert "ORIGIN_FIXED_ON_POLAR_AXIS" in [d.code for d in said]


def test_a_contact_that_no_anti_bump_row_holds_is_said():
    from rietx.model.restraints import anti_bump_restraints
    phase, data = _true(sigma=.02)
    start = _start(phase, atoms__1__z=.02)
    moved = start[0].phases[0]
    # Zn-O is 1.95 Å along c at the answer and 2.05 Å at the start: no row at this margin
    moved.restraints = anti_bump_restraints(moved, {("Zn", "O"): 2.0}, margin=0.0)
    said = rx.refine_pdf(*start, data, stages=[["instrument.*"], ["phases.0.atoms.O1.dof.*"]],
                         extension=20.0).diagnostics
    assert "RESTRAINT_PAIRS_STALE" in [d.code for d in said]


def test_a_stage_that_is_no_list_is_refused_by_name():
    phase, data = _true()
    with pytest.raises(ValueError, match="stages holds a Stage.*list of paths"):
        rx.refine_pdf(*_start(phase), data, extension=20.0,
                      stages=[rx.Stage(name="s", turn_on=["instrument.*"])])


# -- what one PDFRefinement keeps between fits goes by the site -----------------------

FORBIDDEN = (.008, .012, .007, .003, .0005, .002)      # U12 and U23: not on the mirror


def _pair_with_a_tensor(y):
    phase = _split_pair()[0].structure.phases[0]
    phase.atoms[2].y.value = y
    phase.atoms[2].aniso = AnisoU.from_values(FORBIDDEN)
    return phase


def _landed(tensor=False):
    """A PDFRefinement whose oxygen ended on the mirror, and the G(r) that brought it there."""
    ref, data = _split_pair()
    if tensor:
        true = _pair_with_a_tensor(.25003)
        splits = site_splits(_pair_with_a_tensor(.27))
        true.atoms[2].aniso._landed_at = _landed_here(true.atoms[2])
        table = PDFParameterTable(Structure(phases=[true]), ref.instrument)
        values = table.decode(table.x0())
        model = compile_pdf_model(Structure(phases=[true]), ref.instrument, data, values=values,
                                  extension=20.0, splits=splits)
        data = data.model_copy(update={"g": model.evaluate(values).tolist()})
        ref = rx.PDFRefinement(Structure(phases=[_pair_with_a_tensor(.253)]), ref.instrument,
                               extension=20.0)
    return ref, data, ref.fit(data, stages=ONTO_THE_MIRROR)


def _codes(result):
    return [d.code for d in result.diagnostics]


SCALE = [["instrument.scale"]]


def test_a_landed_atom_keeps_its_count_under_another_label_and_place():
    ref, data, _ = _landed()
    atoms = ref.structure.phases[0].atoms
    atoms[2].label = "O9"
    atoms.reverse()
    again = ref.fit(data, stages=SCALE)
    assert again.statistics.rw < 1e-6
    assert [d.where for d in again.diagnostics if d.code == "SITE_MULTIPLICITY_KEPT"] == [
        ["phases.0.atoms.O9"]]


@pytest.mark.parametrize("tensor", [False, True])
def test_an_earlier_answer_put_back_has_the_count_it_was_fitted_at(tensor):
    ref, data, first = _landed(tensor)
    models = ref.structure, ref.instrument
    # another G(r) takes the atom along the mirror, so the last answer has it elsewhere
    phase = ref.structure.phases[0].model_copy(deep=True)
    phase.atoms[2].x.value += .004
    ref.structure = Structure(phases=[phase])
    ref.fit(data, stages=ONTO_THE_MIRROR)
    phase.atoms[2].occ.value = 1.0
    ref.fit(data, stages=SCALE)
    for structure, instrument in (models, (first.structure, first.instrument)):
        ref.structure, ref.instrument = structure, instrument
        again = ref.fit(data, stages=SCALE)
        assert again.statistics.rw < 1e-6 and "SITE_MULTIPLICITY_KEPT" in _codes(again)


def _kept_of(result):
    return sorted(at for d in result.diagnostics if d.code == "SITE_MULTIPLICITY_KEPT"
                  for at in d.where)


@pytest.mark.parametrize("first", [False, True], ids=["below", "above"])
@pytest.mark.parametrize("label", ["O1", "O9"], ids=["same label", "renamed"])
@pytest.mark.parametrize("tensor", [False, True], ids=["biso", "tensor"])
def test_an_atom_put_on_a_landed_site_is_counted_as_one_there(tensor, label, first):
    """Two edits with no fit between them are one of the cases: the landed atom has a new
    label, and the one put on its site has its occupancy."""
    ref, data, _ = _landed(tensor)
    atoms = ref.structure.phases[0].atoms
    second = atoms[2].model_copy(deep=True)
    second.label, second.species, second.aniso = "F1", "F", None
    atoms[2].label = label
    atoms.insert(2 if first else len(atoms), second)
    for _ in range(2):
        again = ref.fit(data, stages=SCALE)
        assert _kept_of(again) == [f"phases.0.atoms.{label}"]
    # taken off again, it leaves the answer that was
    ref.structure.phases[0].atoms = [a for a in ref.structure.phases[0].atoms if a.label != "F1"]
    back = ref.fit(data, stages=SCALE)
    assert back.statistics.rw < 1e-6 and _kept_of(back) == [f"phases.0.atoms.{label}"]


def test_two_atoms_that_land_on_one_site_both_keep_their_counts():
    ref, data = _split_pair()
    atoms = ref.structure.phases[0].atoms
    atoms[2].occ.value = .25
    atoms.append(atoms[2].model_copy(deep=True, update={"label": "O3"}))
    first = ref.fit(data, stages=[["instrument.scale", "phases.0.atoms.O1.dof.*",
                                   "phases.0.atoms.O3.dof.*"]])
    assert _kept_of(first) == ["phases.0.atoms.O1", "phases.0.atoms.O3"]
    assert first.statistics.rw < 1e-6
    # another label for one, another order, and a third atom of the same occupancy
    atoms = ref.structure.phases[0].atoms
    atoms[-1].label = "O9"
    atoms.reverse()
    again = ref.fit(data, stages=SCALE)
    assert _kept_of(again) == ["phases.0.atoms.O1", "phases.0.atoms.O9"]
    assert again.statistics.rw < 1e-6
    third = atoms[0].model_copy(deep=True)
    third.label, third.species = "F1", "F"
    ref.structure.phases[0].atoms.insert(0, third)
    assert _kept_of(ref.fit(data, stages=SCALE)) == ["phases.0.atoms.O1", "phases.0.atoms.O9"]


def test_a_landed_tensor_is_kept_and_one_atom_there_takes_an_allowed_one():
    ref, data, first = _landed(tensor=True)
    kept = next(d for d in first.diagnostics if d.code == "SITE_MULTIPLICITY_KEPT")
    assert "One atom there takes" in kept.message
    assert ref.fit(data, stages=SCALE).statistics.rw < 1e-6
    # what the message advises: one atom there, at occupancy 1
    ref.structure.phases[0].atoms[2].occ.value = 1.0
    with pytest.warns(UserWarning, match="the average over the position's symmetry"):
        one = ref.fit(data, stages=SCALE)
    assert one.structure.phases[0].atoms[2].aniso.values()[3:] == pytest.approx([0, .0005, 0])
    assert "SITE_MULTIPLICITY_KEPT" not in _codes(one)


def test_a_landed_tensor_is_its_site_s_after_a_file_and_not_once_edited():
    ref, data, _ = _landed(tensor=True)
    ref.structure = Structure.model_validate_json(ref.structure.model_dump_json())
    assert ref.fit(data, stages=SCALE).statistics.rw < 1e-6
    ref.structure.phases[0].atoms[2].aniso.u12.value = .002
    with pytest.raises(ValueError, match="not compatible with the site symmetry"):
        ref.fit(data, stages=SCALE)


def test_a_tensor_another_fit_left_is_a_statement_in_a_new_object():
    ref, data, first = _landed(tensor=True)
    with pytest.raises(ValueError, match="not compatible with the site symmetry"):
        rx.PDFRefinement(first.structure, ref.instrument, extension=20.0).fit(data, stages=SCALE)


def test_a_site_whose_count_is_kept_is_not_said_to_be_put_on_its_position():
    ref, data, _ = _landed()
    assert "SITE_SNAPPED_TO_SPECIAL_POSITION" not in _codes(ref.fit(data, stages=SCALE))
    # stated anew, it is
    ref.structure.phases[0].atoms[2].occ.value = 1.0
    assert "SITE_SNAPPED_TO_SPECIAL_POSITION" in _codes(ref.fit(data, stages=SCALE))


@pytest.mark.parametrize("flagged, held", [("x", False), ("z", True)])
def test_a_flag_on_another_axis_does_not_ask_for_the_held_one(flagged, held):
    cell = {k: P(value=v) for k, v in dict(a=5.1, b=6.2, c=4.8, alpha=90., beta=90.,
                                           gamma=90.).items()}
    atoms = [rx.Atom(label=label, species=label[:-1], biso=P(value=.5),
                     **{c: P(value=v, vary=True if c == flagged else None)
                        for c, v in zip("xyz", xyz, strict=True)})
             for label, xyz in (("Zn1", (.1, .12, 0.)), ("O1", (.31, .37, .38)))]
    phase = rx.Phase(name="p", space_group="P n a 21", cell=cell, atoms=atoms,
                     floating_origin="hold")
    model, values = _model(phase, "neutron", r=R, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=R.tolist(), g=model.evaluate(values).tolist(), record=dict(RECORD))
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))
    result = rx.refine_pdf(Structure(phases=[phase]), ins, data, extension=20.0)
    assert ("ORIGIN_FIXED_ON_POLAR_AXIS" in _codes(result)) is held


def test_a_structure_with_no_phase_is_refused_by_name():
    _, data = _true()
    with pytest.raises(ValueError, match="takes one phase, and the structure has 0"):
        rx.refine_pdf(Structure(phases=[]), _start(_true()[0])[1], data, extension=20.0)


def test_any_list_of_paths_is_a_stage_and_is_read_once():
    phase, data = _true()
    asked = [["instrument.*", "phases.0.cell.*"]]
    said = [_values(rx.refine_pdf(*_start(phase, cell__a=.01), data, extension=20.0, stages=given))
            for given in (asked, [set(asked[0])], [np.array(asked[0])],
                          (iter(stage) for stage in asked))]
    assert said[0] == said[2] == said[3] and said[1] == pytest.approx(said[0], rel=1e-9)
    with pytest.raises(ValueError, match="list of lists of paths.*not a Stage"):
        rx.refine_pdf(*_start(phase), data, extension=20.0,
                      stages=rx.Stage(name="s", turn_on=["instrument.*"]))


def test_a_pair_whose_two_places_are_one_point_keeps_its_two_widths():
    """The images of a kept site may coincide, and no coordinate tells them apart."""
    def curve(y):
        phase = _pair_with_a_tensor(y)
        keep_landed_tensors(Structure(phases=[phase]))
        structure = Structure(phases=[phase])
        ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))
        table = PDFParameterTable(structure, ins)
        values = table.decode(table.x0())
        blank = PDFData(r=R.tolist(), g=[0.0] * len(R), record=dict(RECORD))
        return compile_pdf_model(structure, ins, blank, values=values, extension=20.0,
                                 splits=site_splits(_pair_with_a_tensor(.27))).evaluate(values)
    on, near = curve(.25), curve(.25 + 1e-7)
    assert np.linalg.norm(on - near) < 1e-5 * np.linalg.norm(on)


# -- one answer to each question a fit is asked -------------------------------------

def _off_centre(z):
    """A perovskite with Ti at ``z``, between an oxygen at 0.08 and the next one up."""
    atoms = [rx.Atom(label=a, species=a[:-1], biso=P(value=.5),
                     **{c: P(value=v) for c, v in zip("xyz", xyz, strict=True)})
             for a, xyz in (("Pb1", (0, 0, 0)), ("Ti1", (.5, .5, z)), ("O1", (.5, .5, .08)),
                            ("O2", (.5, 0, .6)))]
    cell = {k: P(value=v) for k, v in dict(a=3.9, b=3.9, c=4.15, alpha=90., beta=90.,
                                           gamma=90.).items()}
    return rx.Phase(name="p", space_group="P 4 m m", cell=cell, atoms=atoms)


def test_a_restraint_follows_its_atom_to_the_near_image():
    """Ti starts past the midpoint of its two oxygens: what is restrained is the
    short contact at the answer, and a second fit has nothing to correct."""
    record = dict(qmin=0.0, qmax=25.0)
    r = np.arange(1.5, 10, .02)
    model, values = _model(_off_centre(.55), "neutron", r=r, qdamp=.05, record=record)
    g = model.evaluate(values) + np.random.default_rng(4).normal(0, .05, len(r))
    data = PDFData(r=r.tolist(), g=g.tolist(), sigma=[.05] * len(r), record=record)
    start = _off_centre(.59)
    start.restraints = [rx.BondRestraint(atom_i="Ti1", atom_j="O1", target=1.95, sigma=.01)]
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))
    ref = rx.PDFRefinement(Structure(phases=[start]), ins, extension=20.0)
    stages = [["phases.0.atoms.Ti1.dof.*"], ["instrument.scale"]]
    first, again = (_values(ref.fit(data, stages=stages)) for _ in range(2))
    path = next(p for p in first if p.startswith("phases.0.atoms.Ti1."))
    assert again[path] == pytest.approx(first[path], abs=1e-6)


@pytest.mark.parametrize("where", ["scale", "lor_size"])
def test_a_flag_a_g_does_not_read_is_refused(where):
    phase, data = _true()
    structure, ins = _start(phase)
    getattr(structure.phases[0], where).vary = True
    with pytest.raises(ValueError, match=rf"phases\.0\.{where}: flagged vary=True, and a G"):
        rx.refine_pdf(structure, ins, data, extension=20.0)


def test_a_gap_in_a_fine_grid_is_not_a_coarse_one():
    r = np.arange(1.5, 20, .02)
    phase, data = _true(r=r[(r < 8) | (r > 9)], record={"qmin": 0.0, "qmax": 28.0})
    found = rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
    assert "PDF_UNDERSAMPLED" not in [d.code for d in found]


def test_a_gap_in_a_coarse_grid_is_not_its_step():
    r = np.arange(1.5, 20, .15)
    phase, data = _true(r=r[(r < 8) | (r > 11)], record={"qmin": 0.0, "qmax": 28.0})
    found = rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
    said, = (d for d in found if d.code == "PDF_UNDERSAMPLED")
    assert said.value == pytest.approx(.15) and "above 20.94 Å⁻¹" in said.message


def test_esds_that_were_not_used_are_said():
    phase, data = _true(sigma=.02)
    data.sigma = [*data.sigma[:7], float("nan"), *data.sigma[8:]]
    result = rx.refine_pdf(*_start(phase), data, extension=20.0)
    said = next(d for d in result.diagnostics if d.code == "PDF_SIGMA_BANDED")
    assert said.message.startswith(f"1 of the {len(data.r)} points") and result.sigma is None
    assert f"r = {data.r[7]:.4g} Å" in said.message


def test_the_way_to_fit_the_points_that_have_esds_is_said_and_works():
    phase, data = _true(sigma=.02)
    data.sigma = [0.0 if k in (300, 900) else s for k, s in enumerate(data.sigma)]
    said = next(d.message for d in rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
                if d.code == "PDF_SIGMA_BANDED")
    rmin, rmax = map(float, re.search(r"rmin=([\d.]+), rmax=([\d.]+)\.$", said).groups())
    assert (rmin, rmax) == (data.r[301], data.r[899])
    again = rx.refine_pdf(*_start(phase), data, extension=20.0, rmin=rmin, rmax=rmax)
    assert again.statistics.chi2_red is not None and again.statistics.n_points == 599
    data.sigma = [0.0] * len(data.r)
    said = next(d.message for d in rx.refine_pdf(*_start(phase), data, extension=20.0).diagnostics
                if d.code == "PDF_SIGMA_BANDED")
    assert said.startswith(f"None of the {len(data.r)} points") and "rmin" not in said


def _onto_the_twofold_axis(restraints):
    """An oxygen that a fit brings onto the axis of P2/m, where the shorter list of its
    operations numbers them anew, and the G(r) that brings it there."""
    def phase(x, occ, vary=None):
        cell = {k: P(value=v) for k, v in dict(a=5.1, b=5.6, c=4.7, alpha=90., beta=97.,
                                               gamma=90.).items()}
        return rx.Phase(name="p", space_group="P 1 2/m 1", cell=cell, atoms=[
            rx.Atom(label="Ti1", species="Ti", biso=P(value=.5), x=P(value=.31), y=P(value=.22),
                    z=P(value=.27)),
            rx.Atom(label="O1", species="O", biso=P(value=.6), occ=P(value=occ),
                    x=P(value=x), y=P(value=.33), z=P(value=.7 * x))])
    r = np.arange(1.5, 10, .02)
    model, values = _model(phase(0, 1.), "neutron", r=r, qdamp=.05, record=dict(RECORD))
    data = PDFData(r=r.tolist(), g=model.evaluate(values).tolist(), sigma=[.05] * len(r),
                   record=dict(RECORD))
    start = phase(.03, .5)
    start.restraints = restraints(start)
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))
    return rx.PDFRefinement(Structure(phases=[start]), ins, extension=20.0), data


@pytest.mark.parametrize("op, length", [(1, 2.0001), (2, 3.6204)])
def test_a_restraint_names_the_same_image_after_its_atom_has_landed(op, length):
    ref, data = _onto_the_twofold_axis(lambda _: [rx.BondRestraint(
        atom_i="Ti1", atom_j="O1", target=length, sigma=1e-4, op_index=op)])
    first = ref.fit(data, stages=[["phases.0.atoms.*.dof.*"]])
    assert "SITE_MULTIPLICITY_KEPT" in _codes(first)
    again = ref.fit(data, stages=[["phases.0.atoms.Ti1.dof.*"]])
    for c in "xyz":
        was, now = (getattr(of.structure.phases[0].atoms[0], c).value for of in (first, again))
        assert now == pytest.approx(was, abs=1e-4)


def test_a_result_lists_its_restraints_and_reads_back_with_them():
    """One of each kind the phase can hold, against its own arithmetic on the refined cell."""
    ref, data = _onto_the_twofold_axis(lambda _: [
        rx.BondRestraint(atom_i="Ti1", atom_j="O1", target=1.95, sigma=.02),
        rx.TetherRestraint(atom_i="Ti1", atom_j="O1", max_distance=1.9, sigma=.05),
        rx.AngleRestraint(atom_i="O1", atom_j="Ti1", atom_k="O1", target_deg=100., sigma=2.,
                          op_index_i=0, op_index_k=1),
        rx.ValueRestraint(path="phases.0.cell.b", target=5.59, sigma=.01, weight=2.)])
    o1 = ref.structure.phases[0].atoms[1]
    o1.x.value, o1.z.value, o1.occ.value = 0., 0., 1.
    result = ref.fit(data, stages=[["phases.0.cell.b", "phases.0.atoms.*.dof.*"]])
    assert [(row.kind, row.atoms, row.path) for row in result.restraints.rows] == [
        ("bond", ["Ti1", "O1"], None), ("tether", ["Ti1", "O1"], None),
        ("angle", ["O1", "Ti1", "O1"], None), ("value", None, "phases.0.cell.b")]
    phase = result.structure.phases[0]
    a, b, c, _, beta, _ = phase.cell.lengths_angles()
    beta = np.radians(beta)
    axes = np.array([[a, 0, 0], [0, b, 0], [c * np.cos(beta), 0, c * np.sin(beta)]])
    ti, o = (np.array([at.x.value, at.y.value, at.z.value]) for at in phase.atoms)
    # the axis takes O1 to itself, and the mirror takes it to -y
    to, over = (o - ti) @ axes, (o * [1, -1, 1] - ti) @ axes
    near = min(np.linalg.norm((o * [1, m, 1] + n - ti) @ axes)
               for m in (1, -1) for n in np.ndindex(2, 2, 2))
    angle = np.degrees(np.arccos(to @ over / np.linalg.norm(to) / np.linalg.norm(over)))
    want = [(near, near - 1.95, .02), (near, max(near - 1.9, 0), .05),
            (angle, angle - 100, 2.), (b, b - 5.59, .01)]
    got = [(row.computed, row.deviation, row.sigma) for row in result.restraints.rows]
    assert np.allclose(got, want, rtol=0, atol=1e-9)
    assert result.restraints.restraint_chi2 == pytest.approx(
        sum(w * (d / s)**2 for w, (_, d, s) in zip((1, 1, 1, 2), want, strict=True)))
    assert rx.PDFResult.model_validate_json(result.model_dump_json()) == result
    # and with none there is no table
    ref.structure.phases[0].restraints = []
    assert ref.fit(data, stages=SCALE).restraints is None


def test_an_atom_that_lands_leaves_the_anti_bump_rows_readable():
    """The rows name images in the list the fit began with, and the search for a new
    contact at its end has to read them there."""
    from rietx.model.restraints import anti_bump_restraints
    ref, data = _onto_the_twofold_axis(
        lambda phase: anti_bump_restraints(phase, {("Ti", "O"): 2.1}, margin=1.8))
    assert max(row.op_index for row in ref.structure.phases[0].restraints) == 3
    for _ in range(2):
        said = _codes(ref.fit(data, stages=[["phases.0.atoms.*.dof.*"]]))
        assert "SITE_MULTIPLICITY_KEPT" in said and "RESTRAINT_PAIRS_STALE" not in said


def test_a_restraint_that_drives_its_own_image_away_is_named():
    """2.2 Å is past the midpoint of the two oxygens, 4.15 Å apart: held to the nearer one,
    Ti is pushed until the other is nearer, and so on."""
    record, r = dict(qmin=0.0, qmax=25.0), np.arange(1.5, 8, .05)
    model, values = _model(_off_centre(.55), "neutron", r=r, qdamp=.05, record=record)
    g = model.evaluate(values) + np.random.default_rng(4).normal(0, 1., len(r))
    data = PDFData(r=r.tolist(), g=g.tolist(), sigma=[1.] * len(r), record=record)
    ins = PDFInstrument(kind="pdf_neutron", envelope=GaussianEnvelope(qdamp=P(value=.05)))

    def fit(**image):
        start = _off_centre(.55)
        start.atoms[1].z.vary = True
        start.restraints = [rx.BondRestraint(atom_i="Ti1", atom_j="O1", target=2.2, sigma=.01,
                                             **image)]
        return rx.refine_pdf(Structure(phases=[start]), ins, data, extension=20.0)

    said, = fit().diagnostics
    assert said.code == "PDF_PAIRS_UNSETTLED" and "op_index" in said.suggestion
    images = re.findall(r"op_index=(\d+), translation=\((\d), (\d), (\d)\) is at ([\d.]+) Å",
                        said.message)
    assert "BondRestraint 0 (Ti1–O1) names no image" in said.message and len(images) == 2
    assert sum(float(at[-1]) for at in images) == pytest.approx(4.15, abs=2e-3)
    # what it says to do settles it, for either image
    for op, *cells, _ in images:
        done = fit(op_index=int(op), translation=tuple(map(int, cells)))
        assert not done.diagnostics and done.n_compiles < 4
