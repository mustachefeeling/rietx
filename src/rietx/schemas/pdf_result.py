"""What a fit to a G(r) returns.

A record of its own beside :class:`~rietx.schemas.results.RefinementResult`:
a G(r) has no angle, reflection, background or phase fraction, and its points
are not independent, which :class:`PDFStatistics` is about.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Base, Diagnostic, Provenance
from .pdf import PDFInstrument, PDFPeakShape, PDFWeighting, ReductionRecord
from .results import RefinedParameter
from .structure import Structure

#: Where a PDF fit's esds come from (:mod:`rietx.pdf_fit`).
PDFEsdBasis = Literal["covariance", "nyquist"]


class PDFStatistics(Base):
    """How good the fit is, and how much the data can say.

    ``rw`` is √(Σw(G_obs − G_calc)²/Σw G_obs²) over every point fitted.  The
    points are not independent: ``n_independent`` is (r_max − r_min)·Q_max/π or
    ``n_points``, the smaller,
    (Farrow et al., Phys. Rev. B 84, 134105, 2011, eq. 5), the most a G(r) cut
    at Q_max can hold, and ``oversampling`` is the points per one of them.
    ``rw_nyquist`` is ``rw`` over the points the esds were computed on, where
    those were fewer.

    ``chi2_red`` is ``None`` where the G(r) has no esds, since a χ² without
    them has no scale.  ``esd_basis`` says which of the two ways the parameter
    esds were computed (:mod:`rietx.pdf_fit`), ``None`` where there are none: the
    data state no cutoff, or hold no more independent points than there are free
    parameters.  ``n_covariance_points`` and ``covariance_step``
    (Å) are the points it used and their widest step, and
    ``covariance_step_over_nyquist`` that step over π/Q_max.

    ``folded`` is what the damping leaves of the nearest pairs that the steps of
    the S(Q) fold into the range and the crystal was not carried out to; a
    number that is not small asks for a longer ``extension``.  ``None`` for a
    G(r) that says nothing of its steps.
    """

    n_points: int
    rw: float
    n_independent: float | None = None
    oversampling: float | None = None
    rw_nyquist: float | None = None
    chi2_red: float | None = None
    esd_basis: PDFEsdBasis | None = None
    #: what the esds have been tested on, in words.
    esd_calibration: str | None = None
    n_covariance_points: int | None = None
    covariance_step: float | None = None
    covariance_step_over_nyquist: float | None = None
    folded: float | None = None


class PDFSupport(Base):
    """Independent observations against the structural parameters freed.

    McCusker et al. (1999, J. Appl. Cryst. 32, 36-50) ask for 3, and preferably
    5, observations per structural parameter in a Rietveld fit.  The ratio is
    reported and decides nothing.
    """

    n_independent: float | None = None
    n_structural_parameters: int
    independent_per_parameter: float | None = None


class PDFResult(Base):
    """The outcome of a :class:`~rietx.PDFRefinement` fit.

    ``parameters`` holds the rows the fit could move, as
    ``RefinementResult.parameters`` does, and ``structure`` and ``instrument``
    the refined models.  ``correlation`` is over ``free_paths``, in that order.
    ``weighting``, ``peak_shape`` and ``extension`` are the model's, and
    ``record`` says what the data were.  ``status`` is the last solve's.
    """

    status: Literal["converged", "max_iter"]
    parameters: list[RefinedParameter]
    statistics: PDFStatistics
    support: PDFSupport
    structure: Structure
    instrument: PDFInstrument
    free_paths: list[str]
    #: rows a stage asked for that stayed fixed, their own ``vary`` being False.
    kept_by_setting: list[str] = Field(default_factory=list)
    correlation: list[list[float]] | None = None
    weighting: PDFWeighting
    peak_shape: PDFPeakShape
    extension: float | None = None
    record: ReductionRecord
    r: list[float]
    g_obs: list[float]
    g_calc: list[float]
    sigma: list[float] | None = None
    #: evaluations of the model the solver made.
    n_iterations: int
    #: how many times the pairs of atoms were listed.
    n_compiles: int
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    provenance: Provenance
