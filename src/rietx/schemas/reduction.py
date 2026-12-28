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
#: caller adjusted it to the result, or rietx did where the caller asked for that.
#: ``"refined"``: by a fit.  ``"default"``: rietx filled it in.  ``"computed"``: rietx
#: worked it out from the counts or from other numbers.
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

    @model_validator(mode="after")
    def _open_parts(self) -> "_Part":
        """A part of a record, reused in a new part, is a copy that can be edited."""
        for name in type(self).model_fields:
            held = getattr(self, name)
            if isinstance(held, _Part):
                self.__dict__[name] = _open(held)
            elif isinstance(held, dict):
                self.__dict__[name] = {key: _open(one) if isinstance(one, _Part) else one
                                       for key, one in held.items()}
        return self


#: What a :class:`VanadiumCorrection` assumes until told: the metal's density in g/cm³,
#: the height in the beam in mm, the intervals of the smooth curve and its clip.
VANADIUM_DENSITY = 6.11
VANADIUM_HEIGHT_MM = 40.0
VANADIUM_KNOTS = 24
VANADIUM_CLIP = 4.0


def _number(value: float = 1.0, **kw):
    return lambda: ReductionNumber(value=value, **kw)


class _Correction(_Part):
    """What every correction reports.

    ``size`` is the root mean square over Q of its own term in S(Q), with the
    rest held.  ``effect`` is that of the change in S(Q) when it is left out and
    the rest is worked out again.  Both are filled in by the reduction, ``None``
    where ``on`` is False, and neither says whether the correction is right.
    A tuned packing is held for ``size`` and tuned again for ``effect``, which is
    ``None`` where without the correction nothing could be tuned, or nothing is
    left of the counts.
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
    the sample lets through, and no curve shows which it is.  Time-of-flight runs
    are divided by their exposures before, so there it is what the sample lets
    through alone.  Where a :class:`SampleCorrection` calculates that, with
    ``can_shading``, the can's is 1.
    """

    _declared_optional: ClassVar[dict] = {"scale": _number(min=0.0)}

    scale: ReductionNumber

    @classmethod
    def _inherit_declared(cls, name: str, raw: object) -> object:
        if raw.get("vary") if isinstance(raw, dict) else getattr(raw, "vary", False):
            raise ValueError("vary=True on a blank's scale: no fit refines one yet, and it could not "
                             "be freed beside the polynomial, because both take off what varies "
                             "slowly with Q and nothing tells them apart. Leave vary out, and change "
                             "the number with changes=")
        return super()._inherit_declared(name, raw)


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


class BackgroundCorrection(BlankCorrection):
    """``scale`` times the run with nothing in the beam, taken off every other run.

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
        What the empty run's counts are multiplied by before they are subtracted. Runs
        are compared per unit of exposure, so it starts at 1.

    Notes
    -----
    It comes off the sample, each blank and the vanadium alike, so a blank's own
    ``scale`` stands for that blank alone.  Runs are compared per unit of
    exposure, which makes 1 the scale to start from.
    """

    _declared_optional: ClassVar[dict] = {"scale": _number(1.0, min=0.0)}

    scale: ReductionNumber = Field(
        default_factory=lambda: ReductionNumber(value=1.0, min=0.0, origin="default"))


class PulseCorrection(_Correction):
    """The flight time less 1/β(d) − 1/α(d), by which the mean of a peak lags the time its
    d-spacing gives: the mean of the pulse of Von Dreele, Jorgensen & Windsor (J. Appl.
    Cryst. 15, 581-589, 1982), exponentials that rise with α and decay with β.

    Attributes
    ----------
    on
        Whether to take the pulse's mean delay off each flight time. It has no default.
        It is right only where the bank's calibration was refined with this pulse shape.
    size
        The root mean square over Q of the correction's own term in S(Q), with the rest
        held. The reduction fills it in. ``None`` before one, and where ``on`` is
        ``False``.
    effect
        The root mean square over Q of how S(Q) changes when the correction is left out
        and the rest is worked out again. The reduction fills it in. ``None`` before
        one, where ``on`` is ``False``, and where nothing could be worked out without
        it.

    Notes
    -----
    α and β are the bank's ``source.profile_tof``.  Right only where they and the
    bank's DIFC came out of one refinement, with this pulse shape.  No file says
    that, so ``on`` is the caller's to state.
    """

    on: bool


class VanadiumAbsorption(_Correction):
    """What the vanadium rod keeps from the detector: the mean of exp(−μL) over the rod, L
    the path in and out (Paalman & Pings, J. Appl. Phys. 33, 2635-2639, 1962).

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
    """


class VanadiumMultiple(_Correction):
    """Neutrons the vanadium scattered more than once, in the approximation of Blech &
    Averbach (Phys. Rev. 137, A1113-A1116, 1965): each scattering isotropic and
    elastic, so the orders form a geometric series.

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
    strength
        A factor on the calculated intensity. 1 is as calculated.

    Notes
    -----
    ``strength`` multiplies the calculated intensity; 1 is as calculated.
    """

    _declared_optional: ClassVar[dict] = {"strength": _number(1.0, min=0.0)}

    strength: ReductionNumber = Field(
        default_factory=lambda: ReductionNumber(value=1.0, min=0.0, origin="default"))


class VanadiumCorrection(_Part):
    """The vanadium rod whose nearly flat scattering measures the beam and the detectors.

    Attributes
    ----------
    radius_mm
        The rod's radius in mm. It has no default.
    height_mm
        How much of the rod is in the beam, in mm.
    composition
        The rod's elements and their amounts, vanadium unless given.
    density
        The metal's density in g/cm³, vanadium's unless given. A rod of another
        composition needs its own.
    packing
        The share of the rod's volume that is metal, up to 1.
    absorption
        The correction for what the rod absorbs.
    multiple_scattering
        The correction for neutrons the rod scattered more than once.
    knots
        How many intervals the smooth curve through the vanadium has. More follow the
        counts more closely, noise and Bragg peaks included.
    clip
        How many robust standard deviations from that curve a bin may lie before it is
        set aside.

    Notes
    -----
    ``radius_mm`` has no default.  μ is worked out from ``composition``,
    ``density`` (g/cm³) and ``packing``, the share of the rod's volume that is
    metal.  The rod stands across the beam and is bathed in it over ``height_mm``.

    The measured rod over its calculated scattering is the beam times the
    detectors, and varies slowly with wavelength: a cubic spline in ln λ with
    ``knots`` intervals is fitted to it, so neither its noise nor vanadium's own weak
    Bragg peaks get into S(Q).  A bin further than ``clip`` robust standard
    deviations from the curve is set aside and the fit repeated.
    """

    _declared_optional: ClassVar[dict] = {
        "radius_mm": _number(min=0.0, unit="mm"),
        "height_mm": _number(VANADIUM_HEIGHT_MM, min=0.0, unit="mm"),
        "density": _number(VANADIUM_DENSITY, min=0.0, unit="g/cm^3"),
        "packing": _number(1.0, min=0.0, max=1.0)}

    radius_mm: ReductionNumber | None = None
    height_mm: ReductionNumber = Field(default_factory=lambda: ReductionNumber(
        value=VANADIUM_HEIGHT_MM, min=0.0, unit="mm", origin="default"))
    composition: dict[str, float] = Field(default_factory=lambda: {"V": 1.0})
    density: ReductionNumber = Field(default_factory=lambda: ReductionNumber(
        value=VANADIUM_DENSITY, min=0.0, unit="g/cm^3", origin="default"))
    packing: ReductionNumber = Field(default_factory=lambda: ReductionNumber(
        value=1.0, min=0.0, max=1.0, origin="default"))
    absorption: VanadiumAbsorption = Field(default_factory=VanadiumAbsorption)
    multiple_scattering: VanadiumMultiple = Field(default_factory=VanadiumMultiple)
    knots: int = Field(default=VANADIUM_KNOTS, ge=4)
    clip: float = Field(default=VANADIUM_CLIP, gt=0)


class SampleCan(_Part):
    """The can the powder is in: a tube upright in the beam.

    Attributes
    ----------
    blank
        The name, in the model's ``blanks``, of the run of this can empty. ``None`` says
        there is no such run.
    inner_radius_mm, outer_radius_mm
        The can's two radii in mm. They have no default.
    composition
        The can's elements and their amounts. It has no default.
    density
        The metal's density in g/cm³, vanadium's unless given. A can of another metal
        needs its own.

    Notes
    -----
    ``blank`` is the name in ``ReductionModel.blanks`` of the run of this can
    empty, or ``None`` where there is none; it has to be said.  The radii and
    ``composition`` have no default.  ``density`` (g/cm³) is vanadium's unless
    given, and a can of another metal has to give it.
    """

    _declared_optional: ClassVar[dict] = {
        "inner_radius_mm": _number(min=0.0, unit="mm"),
        "outer_radius_mm": _number(min=0.0, unit="mm"),
        "density": _number(VANADIUM_DENSITY, min=0.0, unit="g/cm^3")}

    blank: str | None
    inner_radius_mm: ReductionNumber | None = None
    outer_radius_mm: ReductionNumber | None = None
    composition: dict[str, float] | None = None
    density: ReductionNumber = Field(default_factory=lambda: ReductionNumber(
        value=VANADIUM_DENSITY, min=0.0, unit="g/cm^3", origin="default"))


class SampleAbsorption(_Correction):
    """What the powder and its can keep of the powder's own scattering: the mean of
    exp(−ΣμL) over the powder, A_s,sc of Paalman & Pings (J. Appl. Phys. 33, 2635-2639,
    1962).  The counts left after every subtraction are divided by it.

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
    """


class CanShading(_Correction):
    """The can's scattering as it arrives with the powder in it: the empty can's times
    A_c,sc/A_c,c (Paalman & Pings, J. Appl. Phys. 33, 2635-2639, 1962).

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
    """


class SampleMultiple(VanadiumMultiple):
    """Neutrons the powder and its can scattered more than once, by the series of
    :class:`VanadiumMultiple` with the powder and the can as its two regions.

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
    strength
        A factor on the calculated intensity. 1 is as calculated.

    Notes
    -----
    ``strength`` multiplies the calculated intensity; 1 is as calculated.
    """


class SampleCorrection(_Part):
    """What the powder and its can do to the counts beside scattering once.

    Attributes
    ----------
    amount
        ``weighed`` where the powder's mass is known, which gives S(Q) an absolute
        scale. ``unknown`` where it is not, and the scale is then arbitrary.
    can
        The can the powder is in.
    density
        The crystal's density in g/cm³, never the powder's.
    mass_g
        The powder's mass in g, for ``weighed`` alone.
    fill_height_mm
        The height of the whole column of powder in mm, from the bottom edge of the beam
        up. Without one, with ``unknown``, the powder fills the beam.
    packing
        The share of the can's inside that is solid, for ``unknown`` alone. ``None``
        tunes it until S(Q) tends to 1 at high Q.
    beam_width_mm
        The beam's width in mm, checked against the can and the rod. ``None`` takes the
        beam as wider than both, and the outcome says so.
    absorption
        The correction for what the powder and its can absorb.
    can_shading
        The correction for how the powder shades the can's own scattering.
    multiple_scattering
        The correction for neutrons scattered more than once.

    Notes
    -----
    ``amount`` says what is known of the powder.  ``"weighed"``: ``mass_g`` in the
    can, filling it to ``fill_height_mm``.  S(Q) then has a scale of its own, which
    ``ReductionRecord.scale_is`` calls ``"absolute"`` where every correction is on
    and none of the numbers behind it was adjusted to the result.
    ``"unknown"``: ``packing``, the share of the can's inside that is solid, is
    what the caller gives.  Left out, it is tuned until the integral of Q²·I(Q) is
    the one the density calls for, which brings S(Q) to 1 at high Q.
    The scale is then arbitrary, because tuning takes up any error in the radii,
    the density, the fill or the vanadium.

    ``density`` (g/cm³) is the crystal's, never the powder's.  ``fill_height_mm``
    is the height of the whole column of powder, the one ``mass_g`` fills, standing from the
    bottom edge of the beam up.  What rises above the beam, ``tof.vanadium.height_mm`` high,
    scatters nothing.  Left out with ``"unknown"``, the powder fills the beam.  ``beam_width_mm`` is there to be checked:
    the formulas need a beam wider than the can.
    """

    _declared_optional: ClassVar[dict] = {
        "mass_g": _number(min=0.0, unit="g"), "density": _number(min=0.0, unit="g/cm^3"),
        "fill_height_mm": _number(min=0.0, unit="mm"),
        "beam_width_mm": _number(min=0.0, unit="mm"),
        "packing": _number(min=0.0, max=1.0)}

    amount: Literal["weighed", "unknown"]
    can: SampleCan | None = None
    density: ReductionNumber | None = None
    mass_g: ReductionNumber | None = None
    fill_height_mm: ReductionNumber | None = None
    packing: ReductionNumber | None = None
    beam_width_mm: ReductionNumber | None = None
    absorption: SampleAbsorption = Field(default_factory=SampleAbsorption)
    can_shading: CanShading = Field(default_factory=CanShading)
    multiple_scattering: SampleMultiple = Field(default_factory=SampleMultiple)

    def _solid_share(self) -> float | None:
        """The packing that is stated or follows from the mass; ``None`` where it has to be tuned."""
        if self.amount == "unknown":
            return None if self.packing is None else self.packing.value
        inside = math.pi * (self.can.inner_radius_mm.value / 10)**2 * self.fill_height_mm.value / 10
        return self.mass_g.value / (self.density.value * inside)


class BankReduction(_Part):
    """How one detector bank enters the merged S(Q).

    Attributes
    ----------
    on
        Whether the bank is used. A bank with no calibration has to be ``False``.
    qmin, qmax
        The Q range in Å⁻¹ used from the bank. ``None`` is the end of what it counted.
    weight
        A factor on the weight the vanadium counts give the bank in the merge.

    Notes
    -----
    ``qmin`` and ``qmax`` (Å⁻¹) default to the ends of what the bank counted, and
    one set beyond an end is that end.
    ``weight`` multiplies the weight the vanadium counts give it.  ``on=False``
    leaves the bank out, and a bank with no calibration has to be left out.
    """

    _declared_optional: ClassVar[dict] = {
        "qmin": _number(min=0.0, unit="A^-1"), "qmax": _number(min=0.0, unit="A^-1"),
        "weight": _number(1.0, min=0.0)}

    on: bool = True
    qmin: ReductionNumber | None = None
    qmax: ReductionNumber | None = None
    weight: ReductionNumber = Field(
        default_factory=lambda: ReductionNumber(value=1.0, min=0.0, origin="default"))


class TOFReduction(_Part):
    """What a reduction of time-of-flight neutron counts needs beyond a :class:`ReductionModel`.

    Attributes
    ----------
    vanadium
        The vanadium rod that measures the beam and the detectors. It has to be given.
    background
        How the run with nothing in the beam is taken off. It has to be given, and may
        be ``on=False``.
    pulse
        The correction for the pulse's delay. It has to be given, and may be
        ``on=False``.
    sample
        The corrections for what the powder and its can absorb and scatter twice.
        ``None`` leaves both in S(Q).
    banks
        The banks that differ from the defaults, by number.
    q_step
        The even step of the merged S(Q), in Å⁻¹. ``None`` is half the narrowest bin any
        bank has at the largest Q.

    Notes
    -----
    ``vanadium``, ``background`` and ``pulse`` have to be given; the last two may
    be ``on=False``.  ``sample`` corrects for what the powder and its can absorb and
    scatter twice; left out, both stay in S(Q).  ``banks`` names only the banks that differ from
    :class:`BankReduction`'s defaults.  ``q_step`` (Å⁻¹) is the even step of the
    merged S(Q); left out, it is half the narrowest bin any bank has at ``qmax``.
    """

    _declared_optional: ClassVar[dict] = {"q_step": _number(min=0.0, unit="A^-1")}

    vanadium: VanadiumCorrection | None = None
    background: BackgroundCorrection | None = None
    pulse: PulseCorrection | None = None
    sample: SampleCorrection | None = None
    banks: dict[int, BankReduction] = Field(default_factory=dict)
    q_step: ReductionNumber | None = None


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


class BankOutcome(_Closes):
    """What the reduction found in one bank.  Each number is for the caller to judge: none is
    held to a limit.

    Attributes
    ----------
    qmin, qmax
        The Q range in Å⁻¹ used from the bank.
    n_bins
        How many of its bins were used.
    mu_r
        The vanadium's absorption, μ times the radius, at the shortest and the longest
        wavelength used.
    multiple_ratio
        The rod's multiple scattering over its single scattering, at the same two
        wavelengths.
    n_clipped
        How many bins of the vanadium were set aside as Bragg peaks or outliers.
    vanadium_chi2
        Reduced χ² of the smooth curve through the vanadium, over the bins kept.
    difc_ratio
        The calibration's DIFC over the one the bank's flight paths and angle give. Near
        1 where the calibration belongs to this bank. ``None`` where the calibration
        states no paths.
    pulse_known
        Whether the calibration has a rise and a decay that the pulse correction could
        use.
    pulse_shift
        The largest shift taken off a flight time, in µs. ``None`` where the correction
        is off.
    sample_mu_r
        The powder's absorption, μ times the radius, at the shortest and the longest
        wavelength used. ``None`` where the sample correction is not used, here and in
        the next three.
    sample_transmission
        The share of the powder's scattering that gets out, at the same two wavelengths.
    can_shading
        The share of the empty can's scattering that still gets out with the powder in
        it, at the same two.
    sample_multiple_ratio
        The multiple scattering of powder and can over the powder's single scattering,
        at the same two.
    """

    qmin: float
    qmax: float
    n_bins: int
    #: the vanadium's μ·radius at the shortest and the longest wavelength used
    mu_r: tuple[float, float]
    #: multiple over single scattering of the rod, at the same two
    multiple_ratio: tuple[float, float]
    #: bins of the vanadium set aside as Bragg peaks or outliers
    n_clipped: int
    #: reduced χ² of the vanadium's smooth curve, over the bins kept
    vanadium_chi2: float
    #: the bank's DIFC over the one its flight paths and angle give; near 1 where
    #: the calibration is this bank's.  ``None`` where the file states no paths
    difc_ratio: float | None = None
    #: whether the calibration holds a rise and a decay the pulse correction could use
    pulse_known: bool
    #: the largest shift taken off a flight time, µs
    pulse_shift: float | None = None
    #: with ``tof.sample``, at the same two wavelengths: the powder's μ·radius,
    sample_mu_r: tuple[float, float] | None = None
    #: the share of its scattering that gets out,
    sample_transmission: tuple[float, float] | None = None
    #: the share of the empty can's that does with the powder in it,
    can_shading: tuple[float, float] | None = None
    #: and the multiple scattering of powder and can over the single of the powder
    sample_multiple_ratio: tuple[float, float] | None = None


class BankOverlap(_Closes):
    """Two banks over ten or more bins they share: the ratio of their levels, 1 where they agree.

    Attributes
    ----------
    first, second
        The numbers of the two banks.
    qmin, qmax
        The Q range in Å⁻¹ they share.
    ratio
        The first bank's level over the second's. 1 where they agree.
    chi2
        Reduced χ² of what differs between them after that ratio. Bragg peaks raise it,
        because the two resolutions differ.

    Notes
    -----
    ``chi2`` is that of their difference, bin by bin, after the ratio.  Two banks
    differ in resolution, so Bragg peaks raise it even when nothing is wrong.
    """

    first: int
    second: int
    qmin: float
    qmax: float
    ratio: float
    chi2: float


class SampleOutcome(_Closes):
    """What the reduction worked out about the powder, or took for granted.

    Attributes
    ----------
    packing
        The share of the can's inside that is solid. Its ``origin`` says whether it was
        stated, computed from the mass or tuned. ``None`` where the amount is unknown
        and every sample correction is off.
    normalisation
        An integral over S(Q) divided by what the powder's density calls for. It is 1
        where the amount, the radii, the vanadium and every correction are right.
        ``None`` where the packing was tuned, which makes it 1, and where there is no
        packing.
    not_absolute
        What keeps the scale of S(Q) from being absolute. Empty where it is.
    assumed
        What was taken for granted because the model did not say.

    Notes
    -----
    ``normalisation`` is the integral of Q²·I(Q) over the one the powder's cross-section and
    density call for (Krogh-Moe, Acta Cryst. 9, 951-953, 1956; Norman, Acta Cryst. 10, 370-373,
    1957), with I on the scale the amount of powder gives.  It is 1 where the amount, the
    radii, the vanadium and every correction are right, and no limit is held to it.  ``None``
    where the packing was tuned, since tuning makes it 1, and where there is none.
    """

    #: the share of the can's inside that is solid: stated, computed from the mass, or tuned;
    #: ``None`` where the amount is unknown and every part of ``tof.sample`` is off
    packing: ReductionNumber | None = None
    normalisation: float | None = None
    #: what keeps the scale from being absolute; empty where it is
    not_absolute: list[str] = Field(default_factory=list)
    #: what was taken for granted because nothing was said
    assumed: list[str] = Field(default_factory=list)


class TOFOutcome(_Closes):
    """What the reduction of time-of-flight counts worked out.

    Attributes
    ----------
    q_step
        The even step of the merged S(Q), in Å⁻¹.
    banks
        What was found in each bank, by number.
    overlaps
        Every two banks that share ten bins or more, compared.
    exposures
        What each run was divided by, by run and bank.
    vanadium
        The vanadium counts that went in.
    background
        The counts with nothing in the beam that went in. ``None`` where no such run was
        given.
    not_corrected
        What the reduction leaves in S(Q), in words.
    sample
        What came out for the powder. ``None`` where the sample correction is not used.

    Notes
    -----
    ``not_corrected`` names what it leaves in S(Q).  The polynomial takes off the
    slow part of what adds to S(Q); what multiplies it, such as the sample's own
    absorption, goes into the displacement parameters of a fit.
    """

    q_step: ReductionNumber
    banks: dict[int, BankOutcome]
    overlaps: list[BankOverlap] = Field(default_factory=list)
    #: the exposure each run was divided by, by run and bank
    exposures: dict[str, dict[int, float]]
    vanadium: ReductionSource
    background: ReductionSource | None = None
    not_corrected: list[str]
    #: with ``tof.sample``, what came out for the powder
    sample: SampleOutcome | None = None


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
    tof
        What only time-of-flight counts have. ``None`` for the others.
    """

    #: the factor on the counts: the one that brings S(Q) nearest to 1 by least squares, or
    #: the one the amount of powder gives, where that was weighed or a part of
    #: ``tof.sample`` is on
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
    #: for time-of-flight counts, what only they have
    tof: TOFOutcome | None = None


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
        correction, and stays out for time-of-flight counts.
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
    tof
        What time-of-flight counts need besides. ``None`` for the others.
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

    ``tof`` is for time-of-flight neutron counts, and only for them.  Their
    wavelength differs from bin to bin and comes from the calibration, so
    ``wavelength`` stays out.

    The scale of the S(Q) is arbitrary: the polynomial route puts S(Q) near 1
    and does not know the sample's density, so a coordination number read off
    its G(r) means nothing.  The exception is time-of-flight counts of a weighed
    powder, with ``tof.sample``.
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
    tof: TOFReduction | None = None
    outcome: ReductionOutcome | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_absolute_scale(cls, data: object) -> object:
        asked = [k for k in _ABSOLUTE if isinstance(data, dict) and k in data]
        if asked:
            raise ValueError(
                f"{', '.join(asked)}: this route gives an S(Q) of arbitrary scale, so it has no "
                "use for the amount of sample and gives no coordination number. That takes an "
                "absolute normalisation, which rietx has for time-of-flight counts of a weighed "
                "powder: tof.sample, a SampleCorrection, takes its mass, density and packing")
        return data

    @model_validator(mode="after")
    def _usable(self) -> "ReductionModel":
        from .project import check_interval
        for lo, hi in self.excluded_regions:
            check_interval("an excluded region", lo, hi)
        if self.wavelength is not None and self.wavelength.value == 0:
            raise ValueError("wavelength=0: give it in Å")
        if self.composition is not None:
            if _bad_composition(self.composition):
                raise ValueError(f"composition={self.composition}: give each element of the "
                                 "sample an amount above 0, as {'Ce': 1, 'O': 2}")
        if self.radiation == "neutron" and self.polarization is not None and self.polarization.on:
            raise ValueError("radiation='neutron' with a polarization that is on: the correction "
                             "is for X-rays. Leave polarization out")
        self._usable_tof()
        if self.outcome is not None:
            _close(self)
        return self

    def _usable_tof(self) -> None:
        """Refuse what time-of-flight counts cannot be reduced with, in one message."""
        if self.tof is None:
            return
        wrong = []
        if self.radiation != "neutron":
            wrong.append("radiation='xray': counts against flight time are neutrons'")
        if self.wavelength is not None:
            wrong.append("a wavelength: each flight time has its own, from the calibration")
        if self.polarization is not None:
            wrong.append("a polarization: that is for X-rays")
        if self.zero_shift.value != 0:
            wrong.append("a zero_shift: it is in degrees of 2θ, and a bank's offset is its "
                         "calibration's tzero")
        if self.gaps != "refuse":
            wrong.append(f"gaps={self.gaps!r}: where no bank counted there is nothing to bridge "
                         "from. Widen a bank, or narrow qmin and qmax")
        if self.excluded_regions:
            wrong.append("excluded_regions: a flight time is another Q in each bank. Set "
                         "tof.banks.<n>.qmin and .qmax")
        vanadium = self.tof.vanadium
        if vanadium is not None:
            for name in ("radius_mm", "height_mm", "density", "packing"):
                number = getattr(vanadium, name)
                if number is not None and not number.value > 0:
                    wrong.append(f"tof.vanadium.{name}={number.value:g}: it is above 0")
            if vanadium.packing.value > 1:
                wrong.append(f"tof.vanadium.packing={vanadium.packing.value:g}: it is a share, up to 1")
            if _bad_composition(vanadium.composition):
                wrong.append(f"tof.vanadium.composition={vanadium.composition}: give each element "
                             "an amount above 0, as {'V': 1}")
            elif set(vanadium.composition) != {"V"} and vanadium.density.origin == "default":
                wrong.append(f"tof.vanadium.density: {VANADIUM_DENSITY:g} g/cm³ is vanadium's, and "
                             f"the rod is {vanadium.composition}. Give the alloy's own")
        wrong += self._wrong_sample()
        if self.tof.q_step is not None and not self.tof.q_step.value > 0:
            wrong.append(f"tof.q_step={self.tof.q_step.value:g}: it is above 0, in Å⁻¹")
        for number, bank in self.tof.banks.items():
            if not bank.weight.value > 0:
                wrong.append(f"tof.banks.{number}.weight={bank.weight.value:g}: it is above 0; "
                             "on=False leaves a bank out")
        if wrong:
            raise ValueError("a model with tof does not take: " + "; ".join(wrong))


    def _wrong_sample(self) -> list[str]:
        """What is wrong with ``tof.sample``, whatever is still missing from it."""
        sample, wrong = self.tof.sample, []
        if sample is None:
            return wrong
        for name in ("density", "mass_g", "fill_height_mm", "beam_width_mm", "packing"):
            number = getattr(sample, name)
            if number is not None and not number.value > 0:
                wrong.append(f"tof.sample.{name}={number.value:g}: it is above 0")
        if sample.amount == "weighed" and sample.packing is not None:
            wrong.append(f"tof.sample.packing={sample.packing.value:g} with amount='weighed': the "
                         "mass and the fill height give the packing. Leave it out, or say "
                         "amount='unknown'")
        if sample.amount == "unknown" and sample.mass_g is not None:
            wrong.append(f"tof.sample.mass_g={sample.mass_g.value:g} with amount='unknown': say "
                         "amount='weighed', or leave the mass out")
        if sample.packing is not None and sample.packing.value > 1:
            wrong.append(f"tof.sample.packing={sample.packing.value:g}: it is the share of the "
                         "can's inside that is solid, up to 1")
        can = sample.can
        if can is None:
            return wrong
        radii = {name: getattr(can, name) for name in ("inner_radius_mm", "outer_radius_mm")}
        for name, number in {**radii, "density": can.density}.items():
            if number is not None and not number.value > 0:
                wrong.append(f"tof.sample.can.{name}={number.value:g}: it is above 0")
        inner, outer = (None if n is None else n.value for n in radii.values())
        if None not in (inner, outer) and inner >= outer:
            wrong.append(f"tof.sample.can.inner_radius_mm={inner:g} and outer_radius_mm={outer:g}: "
                         "the outer one is larger")
        if can.composition is not None:
            if _bad_composition(can.composition):
                wrong.append(f"tof.sample.can.composition={can.composition}: give each element an "
                             "amount above 0, as {'V': 1}")
            elif set(can.composition) != {"V"} and can.density.origin == "default":
                wrong.append(f"tof.sample.can.density: {VANADIUM_DENSITY:g} g/cm³ is vanadium's, "
                             f"and the can is {can.composition}. Give the metal's own")
        if can.blank is not None and can.blank not in self.blanks:
            wrong.append(f"tof.sample.can.blank={can.blank!r}: blanks has "
                         f"{', '.join(map(repr, self.blanks)) or 'nothing'}. Name the run of this "
                         "can empty, or None where there is none")
        if (beam := sample.beam_width_mm) is not None:
            rod = None if self.tof.vanadium is None else self.tof.vanadium.radius_mm
            for what, radius in {"can": outer, "vanadium rod": rod and rod.value}.items():
                if radius is not None and 2 * radius > beam.value:
                    wrong.append(f"tof.sample.beam_width_mm={beam.value:g}: the {what} is "
                                 f"{2 * radius:g} mm across, and absorption is worked out for a beam "
                                 "that is wider than what stands in it")
        if (sample.amount == "weighed" and not wrong and None not in (
                inner, sample.density, sample.mass_g, sample.fill_height_mm)
                and (packing := sample._solid_share()) > 1):
            wrong.append(f"tof.sample: {sample.mass_g.value:g} g filling a can of radius {inner:g} mm "
                         f"to {sample.fill_height_mm.value:g} mm is packed to {packing:.3g} of the "
                         f"crystal's {sample.density.value:g} g/cm³, more than all of it. One of "
                         "the four is wrong")
        return wrong


def _bad_composition(composition: dict[str, float]) -> bool:
    return not composition or any(not (math.isfinite(v) and v > 0) for v in composition.values())


def _open(part: _Part) -> _Part:
    return type(part).model_validate(part.model_dump()) if part._made else part


def _close(part: Base) -> None:
    """Mark ``part`` and all it holds as the record of a reduction that was made."""
    if isinstance(part, _Closes):
        part._made = True
    for name in type(part).model_fields:
        held = getattr(part, name)
        for one in (held.values() if isinstance(held, dict) else
                    held if isinstance(held, list) else (held,)):
            if isinstance(one, Base):
                _close(one)
