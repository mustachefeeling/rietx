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
from rietx.pdf_fit import PDFRefinement, _Esds, _Fit, _transform_of
from rietx.schemas.common import Parameter
from rietx.schemas.pdf import GaussianEnvelope, PDFInstrument, SQData
from rietx.schemas.structure import Structure
from tests.test_pdf_model import CRYSTALS, _phase

P = Parameter
Q = np.arange(40, 1121) * 0.025
FREE = ["phases.0.cell.a", "phases.0.cell.c", "phases.0.atoms.*.biso", "phases.0.atoms.1.dof.*",
        "instrument.scale", "instrument.envelope.qdamp"]


R = np.arange(150, 2001) * 0.01


def _models():
    phase = _phase(*CRYSTALS["wurtzite"])
    phase.atoms[0].aniso = None
    return (Structure(phases=[phase]),
            PDFInstrument(kind="pdf_xray", envelope=GaussianEnvelope(qdamp=P(value=.05))))


def _sq(f, esd):
    return SQData(q=Q.tolist(), values=f.tolist(), sigma=esd.tolist(), convention="F_reduced")


def _fit(f, esd, window="none"):
    """A fit of the true model to the G(r) of ``f``, not yet solved."""
    sq = _sq(f, esd)
    data = transform_sq(sq, qmax=28.0, r=R, window=window)
    owner = PDFRefinement(*_models(), extension=20.0)
    table = PDFParameterTable(owner.structure, owner.instrument)
    table.set_vary(FREE, True)
    return _Fit(owner, data, _transform_of(sq, data), table, 400, 10, [])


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
    held = np.zeros(len(theta), dtype=bool)
    out = [_Esds(fit, held).internal]
    transform, fit.transform = fit.transform, None
    out.append(_Esds(fit, held).internal)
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
    held = np.zeros(len(theta), dtype=bool)
    np.testing.assert_allclose(covariance / np.sqrt(_Esds(fit, held).chi2_red), 1, atol=0.06)
    # a Lorch window correlates points further apart than π/Q_max
    assert (nyquist > (0.8 if window == "none" else 0.7)).all()
    if window == "none":
        assert (dense < 0.6).all()
