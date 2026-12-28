"""Total-scattering data: a pair distribution function G(r), or the S(Q) it came from.

Neither is a powder pattern, so neither is a :class:`~rietx.schemas.pattern.PatternData`:
the abscissa is a distance in Å or a scattering vector in Å⁻¹, and the ordinate
is signed, so no counting statistic can be read off it.  :func:`rietx.read_pdf`
fills these from a reduced file.

**Three functions, one definition each.**  With ρ₀ the number density of the
sample and ⟨f⟩ the composition-averaged scattering factor (b for neutrons):

- ``"S_fz"``: S(Q) in the Faber-Ziman normalisation,
  S(Q) − 1 = [I_coh(Q) − ⟨f²⟩] / ⟨f⟩², which tends to 1 (Keen, J. Appl. Cryst.
  34, 172-177, 2001, eqs 19 and 55).
- ``"F_reduced"``: F(Q) = Q[S(Q) − 1], in Å⁻¹.
- ``"G_pdf"``: G(r) = (2/π) ∫ F(Q) sin(Qr) dQ = 4πr[ρ(r) − ρ₀], in Å⁻²
  (Keen 2001, eqs 43 and 46; Farrow et al., Phys. Rev. B 84, 134105, 2011, eq. 1).

Keen's own G(r), D(r) and T(r) carry other factors and are not in the list: no
code here writes them, and a name nothing writes would be a claim.
"""

from __future__ import annotations

from typing import ClassVar, Literal

import numpy as np
from pydantic import Field, model_validator

from .common import Base, Diagnostic, Parameter, _InheritsDeclaredDefaults
from .pattern import IntensityBasis
from .reduction import PDFRadiation, ReductionModel

#: The total-scattering functions rietx reads (module docstring).
CorrelationFunction = Literal["G_pdf", "S_fz", "F_reduced"]

#: The unit of each function's ordinate; ``""`` is a pure number.
CORRELATION_UNITS: dict[str, str] = {
    "G_pdf": "Å⁻²", "S_fz": "", "F_reduced": "Å⁻¹"}

#: How the sum over S(Q) weights its first and last points, and what multiplies
#: F(Q) in it (:mod:`rietx.model.pdf_transform`).
QuadratureRule = Literal["rectangle", "trapezoid"]
TransformWindow = Literal["none", "lorch"]


class ReductionRecord(Base):
    """How a total-scattering function was made, as far as the file says.

    Attributes
    ----------
    writer
        The program whose header the file carries. ``None`` where the file does not say.
    writer_version
        That program's version, as the header gives it.
    labels
        The column labels of the axis and of the function, as written in the file.
    radiation
        ``xray`` or ``neutron``, from the header or from the caller. ``None`` is not
        stated.
    wavelength
        The wavelength in Å the reduction was made with. ``None`` is not stated.
    composition
        The amount of each element, relative to the others. ``None`` is not stated.
    normalisation
        What S(Q) was divided by. ``<f>^2`` is the square of the average scattering
        factor, the one convention rietx reads. ``None`` is not stated.
    header_qmin, header_qmax
        The Q limits in Å⁻¹ that the header states. They are recorded and never used,
        because a header can name a limit past the last measured point.
    header_qmaxinst
        The Q in Å⁻¹ up to which PDFgetX3 used the measured pattern, from its header.
    rpoly
        The distance in Å below which the polynomial correction can leave false features
        in G(r). ``None`` where no polynomial was taken off, or none is stated.
    header_rho0
        The number density in the header, in atoms Å⁻³. It is often a program's default,
        so a fit takes the density from its cell instead.
    corrections
        PDFgetX2's correction switches by the name the file gives them, each on or off.
    reduction
        Every number of a reduction rietx made from counts, and where each came from.
        ``None`` on a file that was read.
    scale_is
        ``absolute`` where the counts, the vanadium and a weighed powder fix the scale
        of S(Q), and ``arbitrary`` where the reduction cannot. ``None`` on a file that
        was read.
    sigma_source
        ``file`` for esds read from the file's own column, ``propagated`` for esds
        worked out from the data behind this function. ``None`` with no esds.
    qmin, qmax
        The Q limits in Å⁻¹ this G(r) was transformed between: the caller's for a file
        that was read, the first and last points used for a transform rietx made.
        ``None`` is not stated.
    rule
        How the sum over S(Q) weighted its end points. ``None`` on a file that was read.
    window
        What multiplied F(Q) before the transform. ``none`` is no window, and ``None`` a
        file that does not say.
    n_q
        How many points of S(Q) the transform used. ``None`` on a file that was read.
    dq
        The mean spacing of those points, in Å⁻¹.
    q_even
        Whether those points are evenly spaced, each within a hundredth of a step of
        where an even grid has it.
    quadrature_endpoint_rms
        How far the two end-point rules differ, as a root mean square over r divided by
        that of G(r). Small means the choice of ``rule`` does not matter.

    Notes
    -----
    Two groups of fields, and which one a number is in says who stated it.
    ``header_*`` and the fields down to ``corrections`` are the file's own
    words: they are recorded and never applied, since a header can disagree
    with the columns under it (a stated Q_max past the last measured point is
    the common case).  ``qmin`` and ``qmax`` are the limits *this* G(r) was
    transformed between: the caller's where :func:`rietx.read_pdf` read it, and
    the first and last points used where :func:`rietx.transform_sq` made it.
    ``None`` is always "not stated".
    """

    #: the program whose header the file carries.
    writer: Literal["PDFgetX2", "PDFgetX3", "PDFgetN"] | None = None
    writer_version: str | None = None
    #: the column labels of the abscissa and ordinate, as written.
    labels: tuple[str, str] | None = None
    radiation: PDFRadiation | None = None
    wavelength: float | None = None
    #: atoms of each element, in the file's own amounts (relative).
    composition: dict[str, float] | None = None
    #: the denominator of S(Q), where the header states it or the program's
    #: paper does (PDFgetX3).  A file divided by ⟨f²⟩ is refused, not recorded.
    normalisation: Literal["<f>^2"] | None = None
    header_qmin: float | None = None
    header_qmax: float | None = None
    #: PDFgetX3's Q_maxinst and r_poly: its polynomial correction can leave
    #: features below r_poly (Juhás et al., J. Appl. Cryst. 46, 560, 2013).
    header_qmaxinst: float | None = None
    rpoly: float | None = None
    #: the number density in the header, atoms Å⁻³.  A program default more
    #: often than a measurement, so a model takes ρ₀ from its cell instead.
    header_rho0: float | None = None
    #: PDFgetX2's correction switches, verbatim name to on or off.
    corrections: dict[str, bool] | None = None
    #: every number of a reduction rietx made from counts, and where each came
    #: from (:func:`rietx.reduce_total_scattering`); ``None`` on a file that was
    #: read.  The model of a fit goes through the same polynomial as the data.
    reduction: ReductionModel | None = None
    #: ``"arbitrary"`` where the route cannot give S(Q) its true scale, ``"absolute"`` where
    #: the counts, the vanadium and the weighed powder give it.
    scale_is: Literal["arbitrary", "absolute"] | None = None

    #: where the esds came from: the file's own column, or the S(Q)'s esds
    #: through the transform.  ``None`` with none.
    sigma_source: Literal["file", "propagated"] | None = None
    qmin: float | None = None
    qmax: float | None = None
    #: the rest of a transform rietx made; ``None`` on a file that was read,
    #: and ``window="none"`` where none was applied.
    rule: QuadratureRule | None = None
    window: TransformWindow | None = None
    #: points of S(Q) used, and their mean spacing in Å⁻¹.
    n_q: int | None = None
    dq: float | None = None
    #: whether those points are in even steps, each within a hundredth of one.
    q_even: bool | None = None
    #: rms over r of what the two rules differ by, relative to rms G.
    quadrature_endpoint_rms: float | None = None

    @property
    def dr_nyquist(self) -> float | None:
        """π/Q_max in Å: the coarsest r step that keeps all G(r) holds.

        Farrow et al., Phys. Rev. B 84, 134105 (2011), eq. 3; the step has to be smaller than this,
        not equal to it.  ``None`` until ``qmax`` is stated.
        """
        return None if self.qmax is None else float(np.pi / self.qmax)


def _check_columns(x: list[float], y: list[float], sigma: list[float] | None,
                   *, axis: str) -> None:
    if len(x) != len(y) or (sigma is not None and len(sigma) != len(x)):
        raise ValueError(
            f"{axis}, the function and sigma have {len(x)}, {len(y)} and "
            f"{'no' if sigma is None else len(sigma)} values; they need the same number")
    if len(x) < 2:
        raise ValueError(f"{len(x)} point is not a function of {axis}")
    xa, ya = np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64)
    if not (np.isfinite(xa).all() and np.isfinite(ya).all()):
        raise ValueError(f"{axis} and the function need finite values")
    if xa[0] < 0 or not (np.diff(xa) > 0).all():
        raise ValueError(f"{axis} has to start at or above 0 and increase")


def _sigma_gaps(x: np.ndarray, sigma: np.ndarray | None) -> list[tuple[float, float]]:
    """The runs of ``x`` whose esd is missing, zero or negative."""
    if sigma is None:
        return [(float(x[0]), float(x[-1]))]
    bad = ~(np.isfinite(sigma) & (sigma > 0))
    edges = np.flatnonzero(np.diff(np.r_[False, bad, False].astype(int)))
    return [(float(x[a]), float(x[b - 1])) for a, b in zip(edges[::2], edges[1::2])]


class PDFData(Base):
    """A reduced pair distribution function G(r).

    Attributes
    ----------
    r
        The distances in Å, starting at or above 0 and increasing.
    g
        G(r) at each distance, in Å⁻².
    sigma
        The esd of each point as the file or the transform gives it, NaN where one is
        missing. ``None`` means there are no esds, and none are guessed.
    convention
        Which G(r) this is. ``G_pdf`` is 4πr[ρ(r) − ρ₀], the only one rietx holds.
    record
        How the function was made, as far as that is known.
    metadata
        What else the reader kept from the file, as text.
    diagnostics
        What the reader or the transform found. Empty where there was nothing to say.

    Notes
    -----
    ``r`` is in Å and ``g`` in Å⁻², in the ``"G_pdf"`` convention of the module
    docstring.  ``sigma`` keeps the file's own values, a missing one as NaN;
    nothing is filled in, and :meth:`sig` answers with an array only when every
    point has a usable esd.
    """

    r: list[float]
    g: list[float]
    sigma: list[float] | None = None
    convention: Literal["G_pdf"] = "G_pdf"
    record: ReductionRecord = Field(default_factory=ReductionRecord)
    metadata: dict[str, str] = Field(default_factory=dict)
    #: what the reader found, kept for a caller who passed no list for it.
    diagnostics: list[Diagnostic] = Field(default_factory=list)

    @model_validator(mode="after")
    def _columns(self) -> PDFData:
        _check_columns(self.r, self.g, self.sigma, axis="r")
        return self

    def r_values(self) -> np.ndarray:
        return np.asarray(self.r, dtype=np.float64)

    def g_values(self) -> np.ndarray:
        return np.asarray(self.g, dtype=np.float64)

    def sig(self) -> np.ndarray | None:
        """σ(G) at every point, or ``None`` when any point lacks one.

        There is no Poisson fallback: G is signed and is not a count.
        """
        if self.sigma is None or self.sigma_gaps():
            return None
        return np.asarray(self.sigma, dtype=np.float64)

    def sigma_gaps(self) -> list[tuple[float, float]]:
        """The r ranges with no usable esd; empty when every point has one."""
        s = None if self.sigma is None else np.asarray(self.sigma, dtype=np.float64)
        return _sigma_gaps(self.r_values(), s)


class QCounts(Base):
    """Counts on a Q axis, before any reduction.

    Attributes
    ----------
    q
        The scattering vectors in Å⁻¹, starting at or above 0 and increasing.
    intensity
        The counts at each point.
    sigma
        The esd of each count. ``None`` means there are none, and none are guessed.
    metadata
        What the source said about the counts, as text. ``source_file`` is copied into
        the record of a reduction.

    Notes
    -----
    A constant-wavelength pattern against 2θ is a :class:`PatternData`; this is
    for counts an integration program has already put on Q (Å⁻¹).  ``sigma`` is
    ``None`` where the file has no esds, and none are guessed.
    """

    q: list[float]
    intensity: list[float]
    sigma: list[float] | None = None
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _columns(self) -> QCounts:
        _check_columns(self.q, self.intensity, self.sigma, axis="Q")
        return self


class TOFCounts(Base):
    """The counts of one time-of-flight bank in one run, bin by bin.

    Attributes
    ----------
    edges
        The flight times in µs where the bins begin, and where the last one ends, so
        there is one more than there are counts.
    intensity
        The counts of each bin, on the basis ``intensity_basis`` names.
    sigma
        The esd of each count. It is needed.
    exposure
        What the run is divided by before it is compared with another, such as its
        proton charge, in one unit for every run. 1 where that has been done.
    intensity_basis
        ``counts`` in a bin, or their ``density``, counts per µs.
    metadata
        What the source said about the counts, as text. ``source_file`` is copied into
        the record of a reduction.

    Notes
    -----
    ``edges`` are the flight times in µs where the bins begin, and where the last
    one ends, so there is one more of them than of ``intensity``.  Counts are
    divided by the width of their bin, and a width taken from bin centres is wrong
    wherever the step changes; :func:`rietx.read_tof_counts` reads the edges a file
    states.  ``sigma`` is needed: for counts as recorded it is their square root.

    ``intensity_basis`` says whether ``intensity`` is the ``"counts"`` in a bin or
    their ``"density"`` per µs, as on :class:`~rietx.schemas.pattern.PatternData`.
    ``exposure`` is what the run is divided by before it is compared with another:
    its proton charge or monitor sum, in one unit for every run, or 1 where that
    has been done.
    """

    edges: list[float]
    intensity: list[float]
    sigma: list[float]
    exposure: float
    intensity_basis: IntensityBasis
    metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _columns(self) -> TOFCounts:
        n = len(self.intensity)
        if len(self.edges) != n + 1 or len(self.sigma) != n or n < 2:
            raise ValueError(f"{len(self.edges)} edges, {n} counts and {len(self.sigma)} esds: "
                             "n bins have n counts, n esds and n + 1 edges, and need n of 2 or more")
        edges = np.asarray(self.edges, dtype=np.float64)
        if not (np.isfinite(edges).all() and edges[0] > 0 and (np.diff(edges) > 0).all()):
            raise ValueError("edges are flight times in µs: finite, above 0 and increasing")
        if not np.isfinite(np.asarray(self.intensity, dtype=np.float64)).all():
            raise ValueError("a count that is not finite")
        if not (np.isfinite(self.exposure) and self.exposure > 0):
            raise ValueError(f"exposure={self.exposure}: give the run's charge or monitor sum, or "
                             "1 where its counts are already divided by it")
        return self


class BankSQ(Base):
    """What one bank alone says S(Q) is, over the part of the range it reaches.

    Attributes
    ----------
    q
        The scattering vectors in Å⁻¹ that the bank reaches.
    values
        S(Q) from this bank alone, on the merged one's scale.
    sigma
        The esd of each value.

    Notes
    -----
    On the merged S(Q)'s own scale and less the same polynomial, so the banks,
    weighted as they were merged, average to the merged S(Q).
    """

    q: list[float]
    values: list[float]
    sigma: list[float]

    @model_validator(mode="after")
    def _columns(self) -> BankSQ:
        _check_columns(self.q, self.values, self.sigma, axis="Q")
        return self


class SQData(Base):
    """A reduced structure function on a Q axis: S(Q), or F(Q) = Q[S(Q) − 1].

    Attributes
    ----------
    q
        The scattering vectors in Å⁻¹, starting at or above 0 and increasing.
    values
        S(Q), or F(Q) in Å⁻¹, as ``convention`` says.
    sigma
        The esd of each value, NaN where one is missing. ``None`` means there are no
        esds, and none are guessed.
    convention
        ``S_fz`` for S(Q) divided by the squared average scattering factor, which tends
        to 1, or ``F_reduced`` for F(Q) = Q[S(Q) − 1].
    record
        How the function was made, as far as that is known.
    metadata
        What else the reader kept from the file, as text.
    diagnostics
        What the reader or the reduction found. Empty where there was nothing to say.
    banks
        Each detector bank's own S(Q) by bank number, where this one was merged from
        several. ``None`` otherwise.

    Notes
    -----
    ``values`` and ``sigma`` are what the file holds, in ``convention``;
    :meth:`f` and :meth:`s` give either function whichever was stored.

    ``banks`` holds each detector bank's own curve where the S(Q) was merged from
    several.  The esds of a merged S(Q) are for sums over Q, which is what G(r)
    and a fit are: its points are finer than the counts' bins, so neighbours share
    noise, and each ``sigma`` is set so that adding the points as if they were
    independent gives the right total.  One point's own scatter is smaller.
    """

    q: list[float]
    values: list[float]
    sigma: list[float] | None = None
    convention: Literal["S_fz", "F_reduced"]
    record: ReductionRecord = Field(default_factory=ReductionRecord)
    metadata: dict[str, str] = Field(default_factory=dict)
    #: what the reader found, kept for a caller who passed no list for it.
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    #: by bank number, for an S(Q) merged from time-of-flight banks
    banks: dict[int, BankSQ] | None = None

    @model_validator(mode="after")
    def _columns(self) -> SQData:
        _check_columns(self.q, self.values, self.sigma, axis="Q")
        return self

    def q_values(self) -> np.ndarray:
        return np.asarray(self.q, dtype=np.float64)

    def f(self) -> np.ndarray:
        """F(Q) = Q[S(Q) − 1] in Å⁻¹ (Farrow et al., Phys. Rev. B 84, 134105, 2011, eq. 1)."""
        y = np.asarray(self.values, dtype=np.float64)
        return y if self.convention == "F_reduced" else self.q_values() * (y - 1.0)

    def s(self) -> np.ndarray:
        """S(Q); NaN at Q = 0 where only F(Q) was stored."""
        y = np.asarray(self.values, dtype=np.float64)
        if self.convention == "S_fz":
            return y
        q = self.q_values()
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(q > 0, 1.0 + y / q, np.nan)

    def sig_f(self) -> np.ndarray | None:
        """σ(F); NaN wherever it is no weight, ``None`` with no esd column.

        That is a missing, zero or negative esd, and σ(S) at Q = 0, where
        F = Q[S − 1] is 0 whatever S is.
        """
        if self.sigma is None:
            return None
        s = np.asarray(self.sigma, dtype=np.float64)
        s = s if self.convention == "F_reduced" else self.q_values() * s
        return np.where(np.isfinite(s) & (s > 0), s, np.nan)

    def sigma_gaps(self) -> list[tuple[float, float]]:
        """The Q ranges with no usable esd; empty when every point has one."""
        s = None if self.sigma is None else np.asarray(self.sigma, dtype=np.float64)
        return _sigma_gaps(self.q_values(), s)


class TransformComparison(Base):
    """A file's G(r) against the transform of the S(Q) it is said to come from.

    Attributes
    ----------
    qmin, qmax
        The Q limits in Å⁻¹ of the transform that was compared.
    header_qmax
        The Q_max in Å⁻¹ that the G(r)'s header states. It is shown for comparison and
        not used.
    rule
        How the sum weighted its end points.
    window
        What multiplied F(Q) in the transform.
    rmin, rmax
        The first and last distance compared, in Å.
    relative_rms
        The root mean square of the difference, divided by that of the G(r), at the
        stated ``qmax`` and with no scale factor.
    max_deviation
        The largest difference at one point, divided by the root mean square of the
        G(r).
    best_relative_rms
        ``relative_rms`` at the scale and the Q_max that bring the two closest.
    best_scale
        The factor on the transform at that closest match.
    best_qmax
        The Q_max in Å⁻¹ at that closest match, a point of the S(Q).
    diagnostics
        What the transform found. Empty where there was nothing to say.

    Notes
    -----
    ``relative_rms`` is rms(ΔG)/rms(G) at the stated ``qmax`` with no scale, and
    ``max_deviation`` is max|ΔG|/rms(G).  The ``best_*`` fields are the scale
    and the Q_max, of every point of the S(Q), that bring the two closest.  No
    threshold is applied.
    """

    qmin: float
    qmax: float
    header_qmax: float | None = None
    rule: QuadratureRule
    window: TransformWindow
    rmin: float
    rmax: float
    relative_rms: float
    max_deviation: float
    best_relative_rms: float
    best_scale: float
    best_qmax: float
    diagnostics: list[Diagnostic] = Field(default_factory=list)


#: The shape a pair's peak takes (:func:`rietx.model.forward_pdf.compile_pdf_model`).
PDFPeakShape = Literal["debye", "pdffit"]
#: How an atom's X-ray scattering enters G(r) (same function).
PDFWeighting = Literal["exact", "f0"]


class PDFTerms(_InheritsDeclaredDefaults):
    """What a phase needs for G(r) beyond its cell and atoms.

    Attributes
    ----------
    rcut
        The distance in Å under which ``sratio`` narrows the peaks. Without one
        ``sratio`` has to be 1. With one, ``delta1`` and ``delta2`` have to be held.

    Notes
    -----
    The spread of a pair at distance r is
    σ² = σ′²·(1 − δ₁/r − δ₂/r²), with σ′² the two atoms' displacements along
    the line between them (Proffen & Billinge, J. Appl. Cryst. 32, 572-575,
    1999, eq. 3, for δ₂; Jeong et al., Phys. Rev. B 67, 104301, 2003, for δ₁),
    and what ``PDFInstrument.broadening`` adds.  ``delta1`` (Å) and ``delta2``
    (Å²) sharpen the near peaks, whose atoms move together.  ``sratio`` is the
    older way to say it: it multiplies σ′ for pairs closer than ``rcut`` (Å).
    One effect, so a varying δ beside an ``sratio`` that is not 1 is refused.

    ``rcut`` says which of the two a phase uses: with it, the deltas are held.

    ``spdiameter`` (Å) is the diameter of a spherical particle: the whole of
    G(r) is multiplied by γ₀(r) = 1 − 3r/2D + r³/2D³ (Farrow & Billinge, Acta
    Cryst. A65, 232-239, 2009, § 4.2).  ``None`` is a crystal large against
    the fitted range.
    """

    # G is divided by nothing at a diameter of an atom or more, and no particle
    # is smaller than one
    _declared_optional: ClassVar[dict] = {
        "spdiameter": lambda: Parameter(value=50.0, min=1.0, unit="A")}

    delta1: Parameter = Field(
        default_factory=lambda: Parameter(value=0.0, min=0.0, unit="A"))
    delta2: Parameter = Field(
        default_factory=lambda: Parameter(value=0.0, min=0.0, unit="A^2"))
    sratio: Parameter = Field(
        default_factory=lambda: Parameter(value=1.0, min=0.0))
    rcut: float | None = Field(default=None, gt=0.0)
    spdiameter: Parameter | None = None

    @model_validator(mode="after")
    def _one_sharpening(self) -> "PDFTerms":
        ratio = self.sratio.value != 1.0 or self.sratio.vary is True
        if ratio and self.rcut is None:
            raise ValueError(
                "sratio multiplies the peak widths of pairs closer than rcut, and "
                "rcut is not set; give rcut in Å, or leave sratio at 1")
        if self.rcut is not None and (self.delta1.vary or self.delta2.vary):
            raise ValueError(
                "sratio and a varying delta1 or delta2 both sharpen the near peaks, "
                "so the fit could not tell them apart; hold both deltas, or leave "
                "rcut unset and sratio at 1")
        d = self.spdiameter
        if d is not None and (d.value <= 0 or d.min <= 0):
            raise ValueError(
                f"spdiameter={d.value:g} with a lower bound of {d.min:g}: a particle has a "
                f"diameter above 0 Å. Leave spdiameter None for a large crystal")
        return self


class GaussianEnvelope(_InheritsDeclaredDefaults):
    """G(r) damped by exp(−(r·Q_damp)²/2): a Q resolution that is a Gaussian
    of constant width (Toby & Egami, Acta Cryst. A48, 336-346, 1992, eq. 22).

    Attributes
    ----------
    kind
        Marks a Gaussian envelope in a stored file.
    """

    kind: Literal["gaussian"] = "gaussian"
    qdamp: Parameter = Field(
        default_factory=lambda: Parameter(value=0.0, min=0.0, unit="A^-1"))


class MultiplicativeBroadening(_InheritsDeclaredDefaults):
    """Peaks widened in proportion to the atoms' own displacements, by PDFgui's Q_broad.

    Attributes
    ----------
    kind
        Marks PDFgui's form of the broadening in a stored file.

    Notes
    -----
    σ² = σ′²(1 − δ₁/r − δ₂/r² + Q_broad²·r²), the PDFgui manual's § 5.4, with
    ``qbroad`` the Q_broad in Å⁻¹.  The same instrument needs another value for
    atoms that move more or less, so refine it on the sample.
    """

    kind: Literal["multiplicative"] = "multiplicative"
    qbroad: Parameter = Field(
        default_factory=lambda: Parameter(value=0.0, min=0.0, unit="A^-1"))


class AdditiveBroadening(_InheritsDeclaredDefaults):
    """Peaks widened by the instrument's relative Q resolution, whatever the atoms do.

    Attributes
    ----------
    kind
        Marks the additive form of the broadening in a stored file.

    Notes
    -----
    σ² = σ′²(1 − δ₁/r − δ₂/r²) + a²·r² (after Qiu et al., J. Appl. Cryst. 37,
    110-116, 2004, eq. 1).  ``dq_over_q`` is a = σ(ΔQ/Q), a pure number and a
    standard deviation: a full width at half maximum is 2.355 times it.  The α
    of that paper's Table 2 was fitted to the U of one atom, and √2 times it is
    this number.
    """

    kind: Literal["additive"] = "additive"
    dq_over_q: Parameter = Field(
        default_factory=lambda: Parameter(value=0.0, min=0.0))


class PDFInstrument(_InheritsDeclaredDefaults):
    """What the measurement does to G(r): a scale, an envelope, a broadening.

    Attributes
    ----------
    kind
        The radiation, ``pdf_xray`` or ``pdf_neutron``. It has to match the data.
    envelope
        How the Q resolution damps G(r) as r grows. It starts at no damping.
    broadening
        How the Q resolution widens the peaks as r grows, as one of two forms that take
        different numbers. ``None`` is no widening.

    Notes
    -----
    ``kind`` is the radiation, which must be the data's.  ``scale`` multiplies
    the whole model.  ``envelope`` damps it with r.  ``broadening`` widens the
    peaks with r, and is ``None`` for none.  Two different numbers are published
    for it, and one is not the other in another unit, so there is no default
    kind: an :class:`AdditiveBroadening` holds the relative Q resolution and a
    :class:`MultiplicativeBroadening` PDFgui's Q_broad.

    Cutoffs, the grid and the transform's rule are facts of the data, and live
    on :class:`PDFData`'s ``record``.
    """

    kind: Literal["pdf_xray", "pdf_neutron"]
    scale: Parameter = Field(
        default_factory=lambda: Parameter(value=1.0, min=0.0))
    envelope: GaussianEnvelope = Field(default_factory=GaussianEnvelope)
    broadening: MultiplicativeBroadening | AdditiveBroadening | None = Field(
        default=None, discriminator="kind")

    @model_validator(mode="before")
    @classmethod
    def _broadening_has_a_kind(cls, data: object) -> object:
        if isinstance(data, dict) and (given := {"qbroad", "dq_over_q"} & data.keys()):
            raise ValueError(
                f"{' and '.join(sorted(given))}: a Q broadening goes in broadening=, which "
                f"says which of two numbers it is. kind 'multiplicative', "
                f"MultiplicativeBroadening(qbroad=...), is PDFgui's Q_broad in 1/Å; "
                f"kind 'additive', AdditiveBroadening(dq_over_q=...), is the relative Q "
                f"resolution sigma(dQ/Q), which has no unit")
        return data
