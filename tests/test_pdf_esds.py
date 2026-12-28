"""Whether the esds of a PDF fit are the scatter of its answers (#192).

Many noisy S(Q) of one crystal are made, transformed and refined, and the errors
are compared with the esds each fit reported.  Two spectra of noise are used,
white in Q[S(Q) − 1] and growing with Q, because the points of G(r) are
correlated differently under each.

The positive arm fits the same model in Q, where the points are independent and
the textbook esds hold; if that fails, the harness is wrong.  The null arm takes
the esds a powder fit would, from every point of the G(r) as if independent, and
has to fail.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from rietx.model.pdf_transform import transform_sq
from rietx.optimize.statistics import normal_covariance
from rietx.params.pdf import PDFParameterTable
from rietx.pdf_fit import PDFRefinement, _Esds, _even_noise, _Fit, _transform_of
from rietx.schemas.common import Parameter
from rietx.schemas.pdf import GaussianEnvelope, PDFInstrument, ReductionRecord, SQData
from rietx.schemas.structure import BondRestraint, Structure
from tests.test_pdf_model import CRYSTALS, _phase

P = Parameter
Q = np.arange(40, 1121) * 0.025
FREE = ["phases.0.cell.a", "phases.0.cell.c", "phases.0.atoms.*.biso", "phases.0.atoms.O1.dof.*",
        "instrument.scale", "instrument.envelope.qdamp"]


R = np.arange(150, 2001) * 0.01


def _models():
    phase = _phase(*CRYSTALS["wurtzite"])
    phase.atoms[0].aniso = None
    return (Structure(phases=[phase]),
            PDFInstrument(kind="pdf_xray", envelope=GaussianEnvelope(qdamp=P(value=.05))))


def _sq(f, esd):
    return SQData(q=Q.tolist(), values=f.tolist(), sigma=esd.tolist(), convention="F_reduced")


def _fit(f, esd, window="none", r=R, restraints=(), **cut):
    """A fit of the true model to the G(r) of ``f``, not yet solved."""
    sq = _sq(f, esd)
    data = transform_sq(sq, qmax=28.0, r=r, window=window, **cut)
    structure, instrument = _models()
    structure.phases[0].restraints = list(restraints)
    owner = PDFRefinement(structure, instrument, extension=20.0)
    table = PDFParameterTable(owner.structure, owner.instrument)
    table.set_vary(FREE, True)
    return _Fit(owner, owner.structure, owner.instrument, data, _transform_of(sq, data), table,
                400, 10)


def _in_q(fit, f, esd):
    """The same fit, turned to look at S(Q) itself: independent points."""
    fit.model.q_step = dataclasses.replace(fit.model.q_step, back=np.eye(len(Q)))
    fit.model.y_obs, fit.weight, fit.share = f, 1 / esd, 1.0
    return fit


def _noise(power, level=0.05):
    """The true F(Q), and esds that grow as Q to a power."""
    fit = _in_q(_fit(0 * Q, 0 * Q + 1), 0 * Q, 0 * Q + 1)
    truth = fit.model.evaluate(fit.table.decode(fit.table.x0()))
    esd = Q**power
    return truth, esd * level * np.sqrt(np.mean(truth**2) / np.mean(esd**2))


def _esds(fit):
    """The esds on each basis, and those of a powder fit, at where ``fit`` stands."""
    theta = fit.table.x0()
    out = [_Esds(fit).internal]
    transform, fit.transform = fit.transform, None
    out.append(_Esds(fit).internal)
    fit.transform = transform
    dense = normal_covariance(fit.jacobian(theta), fit.residual(theta), len(theta))[0]
    return [*out, np.sqrt(np.diag(dense))]


def replicate(seed, power, truth, esd):
    """``(error, esds)`` of one noisy S(Q), for each of :data:`ARMS`."""
    noisy = truth + np.random.default_rng(seed).normal(size=len(Q)) * esd
    fit = _fit(noisy, esd)
    start = fit.table.x0().copy()
    fit.solve()
    assert not fit.found
    error, esds = fit.table.x0() - start, _esds(fit)
    _in_q(fit, noisy, esd)
    theta = start
    for _ in range(4):
        jac = fit.jacobian(theta)
        cov = np.linalg.inv(jac.T @ jac)
        theta = theta - cov @ jac.T @ fit.residual(theta)
    return [(theta - start, np.sqrt(np.diag(cov)))] + [(error, e) for e in esds]


ARMS = ("q-space", "covariance", "nyquist", "dense")


def coverage(seeds, power):
    """``{arm: (pooled 1σ coverage, esd over scatter per parameter)}``."""
    truth, esd = _noise(power)
    rows = np.array([replicate(s, power, truth, esd) for s in seeds])
    out = {}
    for k, arm in enumerate(ARMS):
        error, reported = rows[:, k, 0], rows[:, k, 1]
        out[arm] = (float((np.abs(error) < reported).mean()),
                    np.median(reported, axis=0) / np.sqrt((error**2).mean(axis=0)))
    return out


@pytest.mark.slow
@pytest.mark.parametrize("power", [0, 1])
def test_the_esds_cover_the_scatter_of_refined_answers(power):
    found = coverage(range(120), power)
    assert abs(found["q-space"][0] - 0.68) < 0.05
    assert abs(found["covariance"][0] - 0.68) < 0.05
    assert ((found["covariance"][1] > 0.8) & (found["covariance"][1] < 1.25)).all()
    assert (found["nyquist"][1] > 0.8).all()
    assert found["dense"][0] < 0.35


@pytest.mark.parametrize("window", ["none", "lorch"])
@pytest.mark.parametrize("power", [0, 1])
def test_the_esds_are_the_scatter_of_the_linear_answer(power, window):
    """2000 noisy curves through the fit's own least squares, without refitting."""
    truth, esd = _noise(power)
    rng = np.random.default_rng(5)
    fit = _fit(truth + rng.normal(size=len(Q)) * esd, esd, window)
    theta = fit.table.x0()
    jac, weight = fit.jacobian(theta), fit.weight * np.sqrt(fit.share)
    noise = weight[:, None] * fit.transform.factor(R) @ rng.normal(size=(len(Q), 2000))
    scatter = np.linalg.lstsq(jac, noise, rcond=None)[0].std(axis=1)
    covariance, nyquist, dense = (e / scatter for e in _esds(fit))
    # ŝ is one draw's own, and the scatter is of the esds as given
    np.testing.assert_allclose(covariance / np.sqrt(_Esds(fit).chi2_red), 1, atol=0.06)
    assert (nyquist > 0.8).all()
    if power == 0:      # the noise this basis takes there to be, window and all
        np.testing.assert_allclose(nyquist / np.sqrt(_without_sq(fit).chi2_red), 1, atol=0.06)
    if window == "none":
        assert (dense < 0.6).all()


@pytest.mark.parametrize(("basis", "window"), [
    ("covariance", "none"), ("nyquist", "none"), ("nyquist", "lorch")])
def test_the_esds_are_the_textbook_formula_written_out(basis, window):
    """With a restraint, uneven weights, a short range and a cutoff at each end."""
    truth, esd = _noise(1)
    noisy = truth + np.random.default_rng(3).normal(size=len(Q)) * esd
    bond = BondRestraint(atom_i="Zn0", atom_j="O1", target=1.98, sigma=.004)
    fit = _fit(noisy, esd, window, r=np.arange(150, 451) * .01, restraints=[bond], qmin=2.0)
    fit.solve()
    ours, theta = _Esds(fit) if basis == "covariance" else _without_sq(fit), fit.table.x0()
    n = len(fit.data.r)
    rows = np.arange(n) if basis == "covariance" else np.arange(0, n, 11)
    share = .01 * 28 / np.pi if basis == "covariance" else 1.0
    weight = np.sqrt(share) / fit.data.sig()
    jac, resid = fit.jacobian(theta, None, weight), fit.residual(theta, None, weight)
    take = np.append(rows, n)
    assert len(resid) == n + 1
    a = jac[take].T @ jac[take]
    inverse = np.linalg.inv(a)
    q = Q[(Q >= 2.0) & (Q <= 28.0)]
    sines = np.sin(np.outer(np.array(fit.data.r)[rows], q))
    if basis == "nyquist":      # noise of one size at every Q, and σ(G) as the data give it
        sigma = (sines * (np.sinc(q / 28) if window == "lorch" else 1.0)**2) @ sines.T
        sigma /= np.sqrt(np.outer(np.diag(sigma), np.diag(sigma)))
    else:
        l_ = weight[:, None] * (2 / np.pi) * sines * .025
        sigma = (l_ * esd[(Q >= 2.0) & (Q <= 28.0)]**2) @ l_.T
    slopes, misfit = jac[rows], resid[rows]
    keeps = np.eye(len(rows)) - slopes @ inverse @ slopes.T
    s2 = misfit @ misfit / np.trace(keeps @ sigma @ keeps)
    cov = inverse @ (s2 * slopes.T @ sigma @ slopes + np.outer(jac[n], jac[n])) @ inverse
    np.testing.assert_allclose(ours.chi2_red, s2, rtol=1e-5)
    np.testing.assert_allclose(ours.internal, np.sqrt(np.diag(cov)), rtol=1e-4)
    root = np.sqrt(np.diag(cov))
    np.testing.assert_allclose(ours.correlation, cov / np.outer(root, root), atol=1e-4)
    if basis == "nyquist":
        observed = np.array(fit.data.g)[rows] * weight[rows]
        assert ours.rw == pytest.approx(np.linalg.norm(resid[rows]) / np.linalg.norm(observed))


@pytest.mark.parametrize("window", [None, "lorch"])
def test_even_noise_is_correlated_as_the_integral_over_q_says(window):
    """Between the cutoffs a file states, and over uneven points of an S(Q)."""
    r, fine = np.arange(20) * .11, np.linspace(1, 28, 40001)
    seen = np.sinc(fine / 28) if window else 1.0
    sines = np.sin(np.outer(r, fine)) * seen
    whole = np.trapezoid(sines[:, None] * sines, fine)
    size = np.sqrt(np.diag(whole))[1:]
    points = np.r_[np.arange(1, 8, .01), np.linspace(8, 28, 401)]
    summed = dict(rule="rectangle", n_q=len(points), q_even=False)
    for q, how in ((None, {}), (points, summed)):
        record = ReductionRecord(qmin=1.0, qmax=28.0, window=window, **how)
        ours = _even_noise(record, r, q)
        assert not ours[0].any()        # G(0) is 0 whatever the noise
        np.testing.assert_allclose((ours @ ours.T)[1:, 1:], whole[1:, 1:] / np.outer(size, size),
                                   atol=.003)


def _without_sq(fit):
    fit.transform = None
    return _Esds(fit)


def test_a_restraint_pulls_as_hard_whatever_the_grid():
    """It meets as many observations as were made, not as many as were drawn."""
    truth, esd = _noise(0)
    bond = BondRestraint(atom_i="Zn0", atom_j="O1", target=1.90, sigma=.001)
    z = []
    for step in (.01, .04):
        fit = _fit(truth, esd, r=np.arange(1.5, 10, step), restraints=[bond])
        fit.solve()
        z.append(fit.table.decode(fit.table.x0())["phases.0.atoms.O1.z"])
    assert abs(z[0] - .382) > .002
    assert z[1] == pytest.approx(z[0], abs=2e-4)


def test_what_the_data_do_not_determine_has_no_esd_on_either_basis():
    """Every occupancy and the scale, which one factor moves together."""
    truth, esd = _noise(0)
    fit = _fit(truth + np.random.default_rng(2).normal(size=len(Q)) * esd, esd)
    fit.table.set_vary(["*"], False)
    fit.table.set_vary(["phases.0.atoms.*.occ", "instrument.*", "phases.0.cell.*"], True)
    lost = [p.endswith((".occ", ".scale")) for p in fit.table.free_paths]
    for esds in (_Esds(fit), _without_sq(fit)):
        np.testing.assert_array_equal(np.isinf(esds.internal), lost)
        assert esds.n_flat == 1


def test_esds_the_data_came_with_are_the_ones_the_answer_is_judged_by():
    """An S(Q) without esds, and a G(r) the caller gave some."""
    truth, esd = _noise(0)
    fit = _fit(truth + np.random.default_rng(2).normal(size=len(Q)) * esd, esd)
    fit.transform.esd = None
    ours, alone = _Esds(fit), _without_sq(fit)
    assert ours.basis == "nyquist" and ours.chi2_red == pytest.approx(alone.chi2_red, rel=1e-12)
    np.testing.assert_allclose(ours.internal, alone.internal, rtol=1e-12)


def test_an_envelope_at_0_has_no_esd_of_the_step_s_making():
    """G(r) is even in qdamp: its slope there is 0, whatever a difference says."""
    truth, esd = _noise(0)
    fit = _fit(truth, esd)
    at = fit.table.free_paths.index("instrument.envelope.qdamp")
    next(e for e in fit.table.entries if e.path.endswith("qdamp")).value = 0.0
    theta = fit.table.x0()
    assert theta[at] == 0 and fit.jacobian(theta)[:, at].any()
    for esds in (_Esds(fit), _without_sq(fit)):
        assert np.isinf(esds.internal[at]) and np.isfinite(np.delete(esds.internal, at)).all()
