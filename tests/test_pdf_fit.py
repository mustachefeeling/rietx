"""Refining a structure against a G(r): the driver and its result (#192)."""

from __future__ import annotations

import numpy as np
import pytest

import rietx as rx
from rietx.model.pdf_transform import transform_sq
from rietx.pdf_fit import _nyquist_points
from rietx.schemas.common import Parameter
from rietx.schemas.pdf import GaussianEnvelope, PDFData, PDFInstrument, PDFTerms, SQData
from rietx.schemas.structure import BondRestraint, Structure
from tests.test_pdf_model import CRYSTALS, _phase
from tests.test_pdf_qspace import _model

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


def _start(phase, kind="xray", **moved):
    """The crystal with some values moved, and an instrument to refine with it."""
    phase = phase.model_copy(deep=True)
    for path, by in moved.items():
        row = phase
        for part in path.split("__"):
            row = row[int(part)] if part.isdigit() else getattr(row, part)
        row.value += by
    if phase.cell.gamma.value == 120:
        phase.cell.b.value = phase.cell.a.value
    ins = PDFInstrument(kind=f"pdf_{kind}", scale=P(value=.9, vary=True),
                        envelope=GaussianEnvelope(qdamp=P(value=.04, vary=True)))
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
    assert got["phases.0.atoms.1.z"] == pytest.approx(.382, abs=1e-7)
    assert got["phases.0.atoms.1.biso"] == pytest.approx(.5, abs=1e-5)
    assert got["instrument.scale"] == pytest.approx(1, abs=1e-6)
    assert result.statistics.rw < 1e-6
    # the models passed in are left alone, and the refined ones are in the result
    assert (start[0].model_dump(), start[1].model_dump()) == before
    assert result.structure.phases[0].cell.a.value == got["phases.0.cell.a"]
    assert rx.PDFResult.model_validate_json(result.model_dump_json()) == result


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
    result = rx.refine_pdf(*_start(phase, "neutron"), data)
    assert result.statistics.esd_basis is None and result.correlation is None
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
    phase.restraints = [BondRestraint(atom_i=0, atom_j=1, target=1.95, sigma=1e-5)]
    start = _start(phase)
    stages = [["instrument.*", "phases.0.atoms.1.dof.*"]]
    held = rx.refine_pdf(*start, data, stages=stages, extension=20.0)
    z = _values(held)["phases.0.atoms.1.z"]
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
        fit(data, stages=[["phases.0.nothing"]])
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
    slides = rx.refine_pdf(*_start(phase), data, extension=20.0,
                           stages=[["phases.0.atoms.*.dof.*"]])
    flat = next(d for d in slides.diagnostics if d.code == "FLAT_DIRECTION")
    assert flat.where == ["phases.0.atoms.0.dof.0", "phases.0.atoms.1.dof.0"]
    loose = rx.refine_pdf(*_start(phase), data, extension=20.0, stages=[["phases.0.atoms.*.occ"]])
    lost = next(d for d in loose.diagnostics if d.code == "COVARIANCE_DIRECTION_DISCARDED")
    assert lost.where == ["phases.0.atoms.0.occ", "phases.0.atoms.1.occ", "instrument.scale"]
    assert all(p.stderr is None for p in loose.parameters if p.path in lost.where)

    start = _start(phase, atoms__1__biso=.4)
    start[0].phases[0].atoms[1].biso.min = .7
    stopped = rx.refine_pdf(*start, data, extension=20.0, stages=[["phases.0.atoms.1.biso"]])
    row = next(p for p in stopped.parameters if p.path == "phases.0.atoms.1.biso")
    assert (row.value, row.at_bound, row.stderr) == (.7, True, None)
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
                         stages=[["phases.0.atoms.1.biso"]])


def test_a_fit_that_ends_against_the_edge_says_so():
    """Hold one B too high, and the other goes to nothing trying to make up for it."""
    stopped, free = _sharp(1.5), _sharp(.4)
    # the damping also goes as far as it can, and that limit is its own
    assert [d.code for d in stopped.diagnostics] == ["FLOOR_HIT", "PDF_WIDTH_NONPOSITIVE"]
    edge = stopped.diagnostics[1]
    assert "not at a minimum: the pair" in edge.message
    assert edge.where == ["phases.0.atoms.1.biso"]
    row = next(p for p in stopped.parameters if p.path in edge.where)
    assert 0 < row.value < .01 and row.stderr is None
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
    for j in range(3):
        assert _values(result)[f"phases.0.atoms.{j}.biso"] == pytest.approx(.1, abs=1e-4)
