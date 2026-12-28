"""What turns counts into an S(Q) by the polynomial route: the numbers and their origins.

A :class:`ReductionModel` goes into :func:`rietx.reduce_total_scattering`, and a
filled copy comes back as ``SQData.record.reduction``.  Each number in it is a
:class:`ReductionNumber`, which says where the number came from as well as what
it is, because a scale read off a curve by eye and a measured one look alike
afterwards.

A model is edited like any other until it is used.  The filled copy is not: a
record changed after the counts were reduced is a record of some other
reduction, so a change makes a new one, with
``reduce_total_scattering(sample, model, changes={"polynomial.r_poly": 1.8})``.
"""

from __future__ import annotations

import math
from typing import ClassVar, Literal

from pydantic import Field, PrivateAttr, ValidationInfo, model_validator

from .common import Base, Parameter, _InheritsDeclaredDefaults

#: Which probe a reduction was for: it decides the pair weights.
PDFRadiation = Literal["xray", "neutron"]

#: Where a number of a reduction came from.  ``"measured"``: by an experiment of
#: its own.  ``"stated"``: the caller gave it and said no more.  ``"tuned"``: the
#: caller adjusted it to the result.  ``"refined"``: by a fit.  ``"default"``: rietx
#: filled it in.  ``"computed"``: rietx worked it out from the counts.
NumberOrigin = Literal["measured", "stated", "tuned", "refined", "default", "computed"]

#: What to do about two or more missing points in a row.
GapRule = Literal["refuse", "bridge"]


class _Closes(Base):
    """A schema that takes no assignment once it is part of a reduction that was made."""

    #: whether it is
    _made: bool = PrivateAttr(default=False)

    def __setattr__(self, name: str, value: object) -> None:
        if name in type(self).model_fields and self._made:
            raise ValueError(
                f"{name}: this is the record of a reduction that was made, so it is not edited in "
                "place. Reduce again with the change: reduce_total_scattering(sample, model, "
                "changes={'polynomial.r_poly': 1.8})")
        super().__setattr__(name, value)


class ReductionNumber(_Closes, Parameter):
    """One number of a reduction, and where it came from.

    Attributes
    ----------
    value
        The number itself, in ``unit``. Setting a new one clears ``stderr`` and makes
        ``origin`` ``stated``.
    vary
        Has to stay ``None`` or ``False``. No fit refines a reduction yet, so ``True``
        is refused.
    min, max
        The lowest and highest value it may take, limits included.
    unit
        The unit's name. No value is converted by it.
    stderr
        The esd of the number, where whoever gave it had one.
    origin
        Where the number came from: ``measured`` in an experiment of its own, ``stated``
        by the caller, ``tuned`` to the result, ``refined`` by a fit, ``default`` from
        rietx, or ``computed`` from the counts or other numbers.

    Notes
    -----
    ``value``, ``stderr``, ``unit``, ``min`` and ``max`` are ``Parameter``'s own.
    A bare number handed to a field is one with ``origin="stated"``.  ``vary=True``
    is refused, because no fit refines a reduction yet.  A new ``value`` is
    ``"stated"`` and has no esd, whatever the old one was.
    """

    origin: NumberOrigin = "stated"

    @model_validator(mode="after")
    def _held(self) -> "ReductionNumber":
        if self.vary:
            raise ValueError("vary=True on a number of a reduction: no fit refines one yet. "
                             "Leave vary out, and change the number with changes=")
        if not math.isfinite(self.value):
            raise ValueError(f"value={self.value}: a reduction needs a finite number")
        return self

    def __setattr__(self, name: str, value: object) -> None:
        new = name == "value" and value != self.value
        super().__setattr__(name, value)
        if new:
            self.stderr, self.origin = None, "stated"


class _Part(_Closes, _InheritsDeclaredDefaults):
    """A part of a reduction, where a bare number becomes a :class:`ReductionNumber`."""

    @classmethod
    def _inherit_declared(cls, name: str, raw: object) -> object:
        if cls._declared_default(name) is not None:
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                raw = {"value": raw}
            elif isinstance(raw, Parameter):
                # what was set and no more, so the rest still comes from the field
                raw = {k: getattr(raw, k) for k in raw.model_fields_set}
        return super()._inherit_declared(name, raw)

    @model_validator(mode="before")
    @classmethod
    def _inherit_declared_bounds(cls, data: object, info: ValidationInfo) -> object:
        """As the class above, for a part handed over as a dict as well: that one arrives with
        the name of the field that holds it, and an assignment with one of its own."""
        if not isinstance(data, dict) or info.field_name in cls.model_fields:
            return data
        return {name: cls._inherit_declared(name, raw) if name in cls.model_fields else raw
                for name, raw in data.items()}


def _number(value: float = 1.0, **kw):
    return lambda: ReductionNumber(value=value, **kw)


class _Correction(_Part):
    """What every correction reports.

    ``size`` is the root mean square over Q of its own term in S(Q), with the
    rest held.  ``effect`` is that of the change in S(Q) when it is left out and
    the rest is worked out again.  Both are filled in by the reduction, ``None``
    where ``on`` is False, and neither says whether the correction is right.
    """

    on: bool = True
    size: float | None = None
    effect: float | None = None


class BlankCorrection(_Correction):
    """``scale`` times a second measurement, subtracted from the counts.

    Attributes
    ----------
    on
        Whether the correction is applied.
    size
        The root mean square over Q of the correction's own term in S(Q), with the rest
        held. The reduction fills it in. ``None`` before one, and where ``on`` is
        ``False``.
    effect
        The root mean square over Q of how S(Q) changes when the correction is left out
        and the rest is worked out again. The reduction fills it in. ``None`` before
        one, where ``on`` is ``False``, and where nothing could be worked out without
        it.
    scale
        What the blank's counts are multiplied by before they are subtracted. It has no
        default, because no curve shows what it is.

    Notes
    -----
    ``scale`` has no default: it is the ratio of the two exposures times what
    the sample lets through, and no curve shows which it is.
    """

    _declared_optional: ClassVar[dict] = {"scale": _number(min=0.0)}

    scale: ReductionNumber


class PolarizationCorrection(_Correction):
    """The counts divided by ``fraction`` + (1 − ``fraction``)·cos²2θ, the form of
    ``Source.polarization`` (Larson & Von Dreele, 2004, GSAS manual).

    Attributes
    ----------
    on
        Whether the correction is applied.
    size
        The root mean square over Q of the correction's own term in S(Q), with the rest
        held. The reduction fills it in. ``None`` before one, and where ``on`` is
        ``False``.
    effect
        The root mean square over Q of how S(Q) changes when the correction is left out
        and the rest is worked out again. The reduction fills it in. ``None`` before
        one, where ``on`` is ``False``, and where nothing could be worked out without
        it.
    fraction
        The share of the beam polarised at right angles to the scattering plane. 0.5 is
        an unpolarised beam, and also counts averaged over whole rings of an area
        detector. It is needed where ``on`` is ``True``.

    Notes
    -----
    ``fraction`` is the share of the beam polarised at right angles to the
    scattering plane, K in ``Source.polarization``: 0.5 for an unpolarised beam.
    A pattern averaged over whole rings of an area detector sees every plane
    alike, so there it is 0.5 whatever the beam: at an azimuth φ from the
    polarisation the factor is 1 − sin²2θ·cos²φ, which averages to
    (1 + cos²2θ)/2.  Counts the integration program has already divided need
    ``on=False``.
    """

    _declared_optional: ClassVar[dict] = {"fraction": _number(0.5, min=0.0, max=1.0)}

    fraction: ReductionNumber | None = None


class PolynomialCorrection(_Correction):
    """A polynomial in Q taken off F(Q) = Q[S(Q) − 1] (Juhás et al., J. Appl. Cryst.
    46, 560-566, 2013).

    Attributes
    ----------
    on
        Whether the correction is applied.
    size
        The root mean square over Q of the correction's own term in S(Q), with the rest
        held. The reduction fills it in. ``None`` before one, and where ``on`` is
        ``False``.
    effect
        The root mean square over Q of how S(Q) changes when the correction is left out
        and the rest is worked out again. The reduction fills it in. ``None`` before
        one, where ``on`` is ``False``, and where nothing could be worked out without
        it.
    r_poly
        A distance in Å that sets how many terms the polynomial has, r_poly·(qmax −
        qmin)/π. The polynomial takes off what a shorter distance would show in F(Q). It
        is needed where ``on`` is ``True``.

    Notes
    -----
    ``r_poly`` (Å) sets how many terms it has: r_poly·(qmax − qmin)/π, which is
    how many independent sine waves of a distance under r_poly fit in the range.
    It takes off what varies slowly in Q, whatever that is: the background left
    over, and the part of the crystal's own signal that looks the same.
    """

    _declared_optional: ClassVar[dict] = {"r_poly": _number(min=0.0, unit="A")}

    r_poly: ReductionNumber | None = None


class ReductionSource(_Closes):
    """One set of counts that went in: its file, and a fingerprint of its positions and counts.

    Attributes
    ----------
    file
        The name of the file the counts came from. ``None`` for counts built in Python.
    fingerprint
        A hash of the positions and the counts, which tells whether two reductions had
        the same data.
    n_points
        How many counts there were.
    has_esds
        Whether they came with esds.
    file_wavelength
        The wavelength the file states, as text. It is recorded and never used.
    """

    file: str | None = None
    fingerprint: str
    n_points: int
    #: whether it came with esds
    has_esds: bool
    #: the wavelength the file itself states (Å), recorded and never used
    file_wavelength: str | None = None


class ReductionOutcome(_Closes):
    """What the reduction worked out, all of it anew on every call.

    Attributes
    ----------
    level
        The factor on the counts that puts S(Q) on its scale.
    terms
        How many terms the polynomial has. Between two whole numbers, the highest term
        counts in part. 0 with no polynomial.
    coefficients
        The polynomial's coefficients in S(Q), on Legendre polynomials over the Q range.
    n_points
        How many points the S(Q) has.
    n_excluded
        How many points between the limits were left out, in an excluded region or with
        an esd that is not positive.
    bridged
        The gaps in Å⁻¹ that were joined by a straight line.
    sample
        The sample's counts that went in.
    blanks
        The counts of each blank that went in, by name.
    """

    #: the factor on the counts that brings S(Q) nearest to 1, by least squares
    level: ReductionNumber
    #: how many terms the polynomial has, between two whole numbers where it is
    #: a share of the higher one; 0 with none
    terms: ReductionNumber
    #: of the polynomial in S(Q), on Legendre polynomials over [qmin, qmax]
    coefficients: list[float]
    n_points: int
    #: points between the limits left out: in an excluded region of the model or
    #: of a pattern, or with an esd of 0 or less where that excludes a channel
    n_excluded: int
    #: the holes joined by a straight line, in Å⁻¹: each single missing point,
    #: and with ``gaps="bridge"`` the longer ones
    bridged: list[tuple[float, float]] = Field(default_factory=list)
    sample: ReductionSource
    blanks: dict[str, ReductionSource] = Field(default_factory=dict)


#: What this route cannot give, asked for by the names people would use.
_ABSOLUTE = ("density", "mass", "packing", "packing_fraction", "coordination_number", "rho0")


class ReductionModel(_Part):
    """How counts become an S(Q): every number, every correction, and what is on.

    Attributes
    ----------
    radiation
        ``xray`` or ``neutron``.
    composition
        The amount of each element in the sample, relative to the others, as ``{'Ce': 1,
        'O': 2}``. A reduction needs it.
    wavelength
        The wavelength in Å. It is needed for counts against 2θ and for a polarisation
        correction.
    zero_shift
        Degrees taken off every 2θ.
    qmin, qmax
        The Q range of the S(Q) in Å⁻¹. Both are needed, and neither has a default.
    blanks
        The runs to subtract, by a name of your choice, each with its scale.
    polarization
        The polarisation correction. X-ray counts need one, on or off. ``None`` for
        neutrons.
    polynomial
        The polynomial taken off F(Q), which needs an ``r_poly`` while it is on.
    excluded_regions
        Intervals left out, each as (low, high) in the units of the counts' own axis.
    gaps
        What to do about two or more missing points in a row. ``refuse`` stops, and
        ``bridge`` joins the ends by a straight line.
    outcome
        What the reduction worked out. ``None`` until one was made.

    Notes
    -----
    Used by :func:`rietx.reduce_total_scattering`, whose result holds a copy of
    this with the sizes and ``outcome`` filled in.  That copy can go in again.

    ``wavelength`` (Å) is needed for counts against 2θ, and for a polarisation
    correction.  ``qmin``, ``qmax`` (Å⁻¹) and ``polynomial.r_poly`` are needed
    always, and X-rays need a ``polarization``, on or off.  None of them has a
    default, since none has a value most measurements share; what is missing is
    refused in one message.  ``zero_shift`` (degrees) is taken off 2θ.
    ``excluded_regions`` are in the units of the counts' own axis, and add to
    those the patterns carry themselves.

    The scale of the S(Q) is arbitrary: the polynomial route puts S(Q) near 1
    and does not know the sample's density, so a coordination number read off
    its G(r) means nothing.
    """

    _declared_optional: ClassVar[dict] = {
        "wavelength": _number(min=0.0, unit="A"),
        "qmin": _number(min=0.0, unit="A^-1"),
        "qmax": _number(min=0.0, unit="A^-1")}

    radiation: PDFRadiation
    #: atoms of each element, in any amounts: {"Ce": 1, "O": 2}
    composition: dict[str, float] | None = None
    wavelength: ReductionNumber | None = None
    zero_shift: ReductionNumber = Field(
        default_factory=lambda: ReductionNumber(value=0.0, unit="deg", origin="default"))
    qmin: ReductionNumber | None = None
    qmax: ReductionNumber | None = None
    blanks: dict[str, BlankCorrection] = Field(default_factory=dict)
    polarization: PolarizationCorrection | None = None
    polynomial: PolynomialCorrection = Field(default_factory=PolynomialCorrection)
    excluded_regions: list[tuple[float, float]] = Field(default_factory=list)
    #: two or more missing points in a row are refused unless this is "bridge"
    gaps: GapRule = "refuse"
    outcome: ReductionOutcome | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_absolute_scale(cls, data: object) -> object:
        asked = [k for k in _ABSOLUTE if isinstance(data, dict) and k in data]
        if asked:
            raise ValueError(
                f"{', '.join(asked)}: this route gives an S(Q) of arbitrary scale, so it has no "
                "use for the amount of sample and gives no coordination number. That takes a "
                "reduction with an absolute normalisation, which rietx does not have")
        return data

    @model_validator(mode="after")
    def _usable(self) -> "ReductionModel":
        from .project import check_interval
        for lo, hi in self.excluded_regions:
            check_interval("an excluded region", lo, hi)
        if self.wavelength is not None and self.wavelength.value == 0:
            raise ValueError("wavelength=0: give it in Å")
        if self.composition is not None:
            bad = {k: v for k, v in self.composition.items()
                   if not (math.isfinite(v) and v > 0)}
            if bad or not self.composition:
                raise ValueError(f"composition={self.composition}: give each element of the "
                                 "sample an amount above 0, as {'Ce': 1, 'O': 2}")
        if self.radiation == "neutron" and self.polarization is not None and self.polarization.on:
            raise ValueError("radiation='neutron' with a polarization that is on: the correction "
                             "is for X-rays. Leave polarization out")
        if self.outcome is not None:
            _close(self)
        else:       # a part of a record, reused here, is a copy that can be edited
            for name in ("polarization", "polynomial"):
                self.__dict__[name] = _open(getattr(self, name))
            self.__dict__["blanks"] = {name: _open(blank) for name, blank in self.blanks.items()}
        return self


def _open(part: _Correction | None) -> _Correction | None:
    return type(part).model_validate(part.model_dump()) if part is not None and part._made else part


def _close(part: Base) -> None:
    """Mark ``part`` and all it holds as the record of a reduction that was made."""
    if isinstance(part, _Closes):
        part._made = True
    for name in type(part).model_fields:
        held = getattr(part, name)
        for one in held.values() if isinstance(held, dict) else (held,):
            if isinstance(one, Base):
                _close(one)
