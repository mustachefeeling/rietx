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

from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from .common import Base, Diagnostic

#: The total-scattering functions rietx reads (module docstring).
CorrelationFunction = Literal["G_pdf", "S_fz", "F_reduced"]

#: The unit of each function's ordinate; ``""`` is a pure number.
CORRELATION_UNITS: dict[str, str] = {
    "G_pdf": "Å⁻²", "S_fz": "", "F_reduced": "Å⁻¹"}

#: Which probe a reduction was for: it decides the pair weights.
PDFRadiation = Literal["xray", "neutron"]


#: How the sum over S(Q) weights its first and last points, and what multiplies
#: F(Q) in it (:mod:`rietx.model.pdf_transform`).
QuadratureRule = Literal["rectangle", "trapezoid"]
TransformWindow = Literal["none", "lorch"]


class ReductionRecord(Base):
    """How a total-scattering function was made, as far as the file says.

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


class SQData(Base):
    """A reduced structure function on a Q axis: S(Q), or F(Q) = Q[S(Q) − 1].

    ``values`` and ``sigma`` are what the file holds, in ``convention``;
    :meth:`f` and :meth:`s` give either function whichever was stored.
    """

    q: list[float]
    values: list[float]
    sigma: list[float] | None = None
    convention: Literal["S_fz", "F_reduced"]
    record: ReductionRecord = Field(default_factory=ReductionRecord)
    metadata: dict[str, str] = Field(default_factory=dict)
    #: what the reader found, kept for a caller who passed no list for it.
    diagnostics: list[Diagnostic] = Field(default_factory=list)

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
