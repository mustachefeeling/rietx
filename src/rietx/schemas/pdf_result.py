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
from .results import RefinedParameter, RestraintReport
from .structure import Structure

#: Where a PDF fit's esds come from (:mod:`rietx.pdf_fit`).
PDFEsdBasis = Literal["covariance", "nyquist"]


class PDFStatistics(Base):
    """How good the fit is, and how much the data can say.

    Attributes
    ----------
    n_points
        How many points of the G(r) were fitted.
    rw
        The weighted residual √(Σw(G_obs − G_calc)²/ΣwG_obs²) over those points, a
        fraction. Every point has the same weight where the G(r) has no esds.
    n_independent
        The most independent values a G(r) cut at its Q_max can hold over the fitted
        range, never more than ``n_points``. ``None`` where the data state no Q_max.
    oversampling
        Fitted points per independent one.
    rw_nyquist
        ``rw`` over the points the esds were computed on, and ``rw`` itself where those
        are all the points fitted. ``None`` with no esds.
    chi2_red
        Reduced χ². ``None`` where the G(r) has no esds, since a χ² without them has no
        scale.
    esd_basis
        How the parameters' esds were computed: ``covariance`` from the noise of the
        S(Q), or ``nyquist`` from the G(r) and its cutoffs. ``None`` where there are no
        esds, and ``PDF_NO_ESDS`` in the diagnostics then says why.
    esd_calibration
        What those esds were tested on, in words. ``None`` with no esds.
    n_covariance_points
        How many points the esds were computed on.
    covariance_step
        The widest step between those points, in Å.
    covariance_step_over_nyquist
        That step divided by π/Q_max.
    folded
        How much of the nearest pairs beyond the crystal's edge the steps of the S(Q)
        fold into the range, after damping. If it is not small, use a longer
        ``extension``. ``None`` for a G(r) that does not state its Q steps.

    Notes
    -----
    ``rw`` is √(Σw(G_obs − G_calc)²/Σw G_obs²) over every point fitted.  The
    points are not independent: ``n_independent`` is (r_max − r_min)·Q_max/π or
    ``n_points``, the smaller,
    (Farrow et al., Phys. Rev. B 84, 134105, 2011, eq. 5), the most a G(r) cut
    at Q_max can hold, and ``oversampling`` is the points per one of them.
    ``rw_nyquist`` is ``rw`` over the points the esds were computed on.

    ``chi2_red`` is ``None`` where the G(r) has no esds, since a χ² without
    them has no scale.  ``esd_basis`` says which of the two ways the parameter
    esds were computed (:mod:`rietx.pdf_fit`), ``None`` where there are none:
    the data state no cutoff, hold no more independent points than there are free
    parameters, or have uneven steps in r and no S(Q).  ``n_covariance_points`` and ``covariance_step``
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

    Attributes
    ----------
    n_independent
        The independent values the data hold, as on ``PDFStatistics``. ``None`` where
        the data state no Q_max.
    n_structural_parameters
        How many free parameters belong to the structure.
    independent_per_parameter
        The first divided by the second. ``None`` where either is missing or zero.

    Notes
    -----
    McCusker et al. (1999, J. Appl. Cryst. 32, 36-50) ask for 3, and preferably
    5, observations per structural parameter in a Rietveld fit.  The ratio is
    reported and decides nothing.
    """

    n_independent: float | None = None
    n_structural_parameters: int
    independent_per_parameter: float | None = None


class PDFResult(Base):
    """The outcome of a :class:`~rietx.PDFRefinement` fit.

    Attributes
    ----------
    status
        ``converged``, or ``max_iter`` where the last solve stopped at its cap.
    parameters
        Every parameter the fit could move, tied ones included, with its value and esd.
    statistics
        How well the curve fits, and how much the data can say.
    support
        Independent observations against structural parameters.
    structure
        The refined structure, a copy.
    instrument
        The refined scale, damping and broadening, a copy.
    free_paths
        The paths of the refined parameters, in the order ``correlation`` uses.
    kept_by_setting
        Paths a stage asked for that stayed fixed because their own ``vary`` is
        ``False``.
    correlation
        The correlation matrix of the free parameters. ``None`` where there are no esds.
    weighting
        How the atoms' X-ray scattering entered the model, as the call chose.
    peak_shape
        The shape used for the peak of one pair.
    extension
        How many Å past the data the crystal was carried. ``None`` where none was given,
        and for a G(r) with no cutoff, whose range needs no crystal past it.
    record
        How the fitted G(r) was made, copied from the data.
    r
        The fitted distances, in Å.
    g_obs, g_calc
        The measured and the calculated G(r) at those distances, in Å⁻².
    sigma
        The esd the fit weighted each point by. ``None`` where the points had equal
        weight.
    n_iterations
        How many times the solver evaluated the model, all stages together.
    n_compiles
        How many times the pairs of atoms were listed.
    restraints
        What each restraint of the structure asks for and what the refined structure
        gives, as ``RefinementResult.restraints`` lists them. A bond that names no image
        is measured to the one the fit used. ``None`` where there are no restraints.
    diagnostics
        What the fit found. Empty where there was nothing to say.
    provenance
        The version of rietx, the solver and the time of the fit.

    Notes
    -----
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
    restraints: RestraintReport | None = None
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    provenance: Provenance
