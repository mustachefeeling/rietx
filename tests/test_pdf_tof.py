"""Time-of-flight neutron counts to S(Q), and what a fit makes of it (#192).

``tests/tof_counts.py`` makes the counts and shares nothing with rietx.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pytest

import rietx as rx
from rietx.schemas.common import Parameter
from rietx.schemas.instrument import Instrument, ProfileTOF, TOFSource
from rietx.schemas.pdf import GaussianEnvelope, PDFInstrument, TOFCounts
from rietx.schemas.reduction import (
    BackgroundCorrection,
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
    instrument = PDFInstrument(kind="pdf_neutron", qbroad=P(value=0.01, min=0.0),
                               qbroad_form="multiplicative",
                               envelope=GaussianEnvelope(qdamp=P(value=0.005, min=0.0)))
    return rx.refine_pdf(Structure(phases=[phase]), instrument,
                         rx.transform_sq(sq, qmax=30.0, r=r), sq=sq, extension=20.0,
                         stages=[["instrument.scale"], ["phases.0.cell.*", "instrument.qbroad"],
                                 ["phases.0.atoms.*.biso", "instrument.envelope.qdamp"]])


def _cell_and_biso(result):
    row = {p.path: p for p in result.parameters}
    return row["phases.0.cell.a"], row["phases.0.atoms.0.biso"]
