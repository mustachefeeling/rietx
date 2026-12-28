"""The nuclear structure factor of a one-dimensionally modulated crystal.

An atom of the basic structure sits at r and carries modulation functions of
the internal coordinate of its **undisplaced** position, x̄₄ = q·(r + n) + t: a
displacement u(x̄₄) and an occupation p(x̄₄).  In an incommensurate crystal the
cells n sample x̄₄ uniformly, so the sum over cells is an integral over one
period.  With Q = h + m·q, h the three basic indices and m the satellite order,

    A(h, m) = exp(2πi h·r) ∫₀¹ p(x₄) exp{2πi [m x₄ + Q·u(x₄)]} dx₄

(van Smaalen, S. (2007). *Incommensurate Crystallography*, OUP, eq. (2.34), for
the displacement; Yamamoto, A. (1982). *Acta Cryst.* A**38**, 87, eq. (11), with
the occupation).  Two things in it are easy to get wrong.  The displacement is
multiplied by Q, the satellite's own vector, and not by h: the two agree on
every main reflection, so a test on main reflections passes either.  And r enters through h alone, because the waves are
functions of x̄₄ and q·r is already inside it.

**Symmetry.**  A superspace operation (R, v; M, ε, δ) carries the atom to
Rr + v, its internal coordinate to M·r + εx₄ + δ and its displacement to Ru.
Since qR = εq + M, the image's term is the parent's at transformed indices:

    F(h, m) = Σ_g exp[2πi(h·v + mδ)] Σ_a f_a(|Q|) T_a(QR) A_a(hR + mM, εm)

(Yamamoto 1982, eq. (15)), with T the Debye-Waller factor.  So every integral, and every derivative, is
taken on the atom as it was given.  An operation that maps the atom onto
itself is counted once, as on a three-dimensional special position.

**q and the cell.**  At fixed indices q moves Q = h + m·q, and with it the
exponent, by m·∂q·u; x̄₄ is integrated over and M and ε are integers, so nothing
else in the integral moves.  The cell leaves the integral alone, since r and u
are fractional.  Both move |Q|, and with it f and T, through the reciprocal metric G*.

**The integral** is evaluated numerically, the established method (Petříček,
V., Eigner, V., Dušek, M. & Čejchan, A. (2016). *Z. Kristallogr.* **231**, 301;
van Smaalen 2007, § 2.5).  A function of the whole period takes equally spaced
nodes, and an atom that exists on an interval only (:class:`Crenel`) takes
Gauss-Legendre nodes on that interval.  Both converge faster than any power of the node count.
Equally spaced nodes across the edge of a crenel do not: their error falls as
1/N.

Not built here, refused by name where it can be asked for
---------------------------------------------------------
* **d > 1**, more than one modulation vector.
* A **commensurate** q, given as an exact ``Fraction``: the cells then sample
  a finite set of x̄₄ and the section t₀ is a parameter of the model.
* **Magnetic** superspace groups, and moments: this is the nuclear part.
* A modulated displacement parameter, a sawtooth, orthogonalised harmonics and
  x-harmonics.
* Composite crystals, whose subsystems have different basic cells: a
  :class:`~rietx.crystallography.superspace.SuperspaceGroup` describes one.

Whether two different atoms occupy one place at the same x̄₄ is not examined.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from ..._nearmiss import check_choice
from ..adp import U_NAMES, VOIGT, reciprocal_axis_lengths, ustar_from_ucif
from ..lattice import direct_metric_tensor, reciprocal_metric_tensor
from ..neutron import b_coh
from ..scattering import f0, f0_slope
from ..symmetry import (
    _COINCIDENCE_TOL,
    _TWIN_SEARCH_FACTOR,
    SITE_TOL,
    TWIN_COORD_TOL,
    _coset_images,
    _snapped_stabilizer,
)
from .operators import SuperspaceGroup

__all__ = [
    "Crenel",
    "FourierWave",
    "LegendreWave",
    "ModulatedAtom",
    "ModulatedDerivatives",
    "ModulatedStructureFactors",
    "modulated_structure_factors",
]

_TWO_PI = 2.0 * math.pi

#: The largest change in one atom's structure-factor integral, a pure number
#: of size p ≤ 1, when its node count is doubled, at which the count is
#: accepted.  The value returned is the one on the doubled count.  Read in esds:
#: an error e in the integrals moves the worst of 178 parameters of a published
#: crenel structure by about 450e of its esd (15 322 powder reflections, taken
#: as independent), and 170e on a synthetic one, so 1e-5 keeps every move under
#: 0.005 esd even where the value returned is no better than the one before it.
#: 1e-2 moves one 4.5.
_QUADRATURE_TOL = 1e-5

#: Where the doubling gives up and raises.
_MAX_NODES = 8192

#: Relative round-off allowed when a tensor or a wave is asked whether the
#: symmetry of its own site leaves it alone; the test
#: :func:`~rietx.crystallography.wyckoff.adp_projection` applies to a U^ij.
_INVARIANCE_RTOL = 1e-6

#: Complex numbers held at once in one block of (row, node) pairs, 32 MB.
_BLOCK = 2_000_000

_KINDS = ("displacive", "occupational")
_RADIATIONS = ("xray", "neutron")
_AXES = ("x", "y", "z")
_CELL = ("a", "b", "c", "alpha", "beta", "gamma")

#: Modulation functions the literature names and this module does not compute.
_NOT_BUILT = {
    "thermal": "a modulated displacement parameter (U^ij as a function of x4)",
    "adp": "a modulated displacement parameter (U^ij as a function of x4)",
    "sawtooth": "a sawtooth displacement; a Crenel with a LegendreWave of order "
                "1 is the same straight line on an interval",
    "ortho-harmonic": "harmonics orthogonalised on a crenel's interval",
    "x-harmonic": "x-harmonics on a crenel's interval",
}

_MOMENT = ("is a modulated moment, which a nuclear structure factor has no term for; "
           "this module takes displacive and occupational waves")


def _finite(value, what: str, n: int) -> tuple[float, ...]:
    a = np.asarray(value, dtype=np.float64)
    if a.shape != (n,) and (n != 1 or a.shape):
        shape = "one number" if n == 1 else f"{n} numbers"
        raise ValueError(f"{what} takes {shape}, not {value!r}")
    if not np.all(np.isfinite(a)):
        raise ValueError(f"{what}={value!r} is not finite")
    return tuple(float(x) for x in a.reshape(-1))


@dataclass(frozen=True)
class Crenel:
    """The interval of x̄₄ on which an atom exists, ``centre`` ± ``width``/2.

    Both are in periods of the modulation: the block wave of Petříček, van der
    Lee & Evain (1995), *Acta Cryst.* A**51**, 529, eq. (4), and the IUCr
    dictionary's ``_atom_site_occ_special_func.crenel_c`` and ``crenel_w``.
    """

    centre: float
    width: float

    def __post_init__(self) -> None:
        for name in ("centre", "width"):
            object.__setattr__(self, name,
                               _finite(getattr(self, name), f"Crenel.{name}", 1)[0])
        if not 0.0 < self.width <= 1.0:
            raise ValueError(
                f"Crenel.width={self.width:g} is a fraction of the modulation "
                "period and lies in (0, 1]")


@dataclass(frozen=True)
class FourierWave:
    """One harmonic, ``cos``·cos(2πn x̄₄) + ``sin``·sin(2πn x̄₄).

    ``coeff`` is ``(n,)``, the harmonic's multiple of q.  A ``"displacive"``
    wave has three-component amplitudes in fractional coordinates (not Å) and
    is added to the position.  An ``"occupational"`` wave has scalar amplitudes
    and is added to :attr:`ModulatedAtom.occupancy`, not multiplied by it
    (Petříček, Eigner, Dušek & Čejchan (2016). *Z. Kristallogr.* **231**, 301,
    eq. (2)).
    """

    kind: str
    coeff: tuple[int, ...]
    cos: tuple[float, ...] | float
    sin: tuple[float, ...] | float

    def __post_init__(self) -> None:
        if self.kind == "magnetic":
            raise ValueError(f"FourierWave kind {self.kind!r} {_MOMENT}")
        if self.kind in _NOT_BUILT:
            raise ValueError(f"FourierWave kind {self.kind!r} is "
                             f"{_NOT_BUILT[self.kind]}, which is not built")
        check_choice("kind", self.kind, _KINDS)
        c = (self.coeff,) if isinstance(self.coeff, (int, np.integer)) else tuple(self.coeff)
        if len(c) != 1:
            raise ValueError(
                f"FourierWave.coeff={self.coeff!r} names {len(c)} modulation "
                "vectors; one is built (d = 1)")
        if isinstance(c[0], bool) or int(c[0]) != c[0] or c[0] < 1:
            raise ValueError(
                f"FourierWave.coeff={self.coeff!r} must be (n,) with n a positive "
                "integer. A constant occupation is the atom's occupancy. A constant "
                "displacement u0 is the position moved by u0, with the origin of "
                "every harmonic, and a crenel's centre, moved by q.u0")
        object.__setattr__(self, "coeff", (int(c[0]),))
        n = 3 if self.kind == "displacive" else 1
        for name in ("cos", "sin"):
            v = _finite(getattr(self, name), f"FourierWave.{name} ({self.kind})", n)
            object.__setattr__(self, name, v if n == 3 else v[0])


@dataclass(frozen=True)
class LegendreWave:
    """A displacement ``coefficients``·P_l(ξ) along a crenel, l = ``order``.

    ξ = 2(x̄₄ − centre)/width runs over (−1, 1) on the crenel's interval and P_l
    is the Legendre polynomial (Petříček, Eigner, Dušek & Čejchan (2016). *Z.
    Kristallogr.* **231**, 301, eqs (9)-(12)).  The three coefficients are in
    fractional coordinates.
    """

    kind: str
    order: int
    coefficients: tuple[float, float, float]

    def __post_init__(self) -> None:
        if self.kind == "magnetic":
            raise ValueError(f"LegendreWave kind {self.kind!r} {_MOMENT}")
        if self.kind == "occupational" or self.kind in _NOT_BUILT:
            what = _NOT_BUILT.get(self.kind, "a Legendre series in the occupation")
            raise ValueError(f"LegendreWave kind {self.kind!r} is {what}, which "
                             "is not built")
        check_choice("kind", self.kind, ("displacive",))
        if isinstance(self.order, bool) or int(self.order) != self.order or self.order < 1:
            raise ValueError(
                f"LegendreWave.order={self.order!r} must be a positive integer. A "
                "constant displacement u0 is the position moved by u0, with "
                "the crenel's centre and the origin of any harmonic moved by q.u0")
        object.__setattr__(self, "order", int(self.order))
        object.__setattr__(self, "coefficients",
                           _finite(self.coefficients, "LegendreWave.coefficients", 3))


@dataclass(frozen=True)
class ModulatedAtom:
    """One atom of the asymmetric unit and its modulation functions.

    ``xyz`` is the undisplaced position, whose q·r the waves count x̄₄ from.
    ``occupancy`` is the chemical occupancy **while the atom is there**: with a
    :class:`Crenel` the average over the crystal is ``occupancy * width``, which
    is the number some CIFs print as ``_atom_site_occupancy``.  The displacement
    parameter is ``biso`` (Å²) or ``u6``, the CIF U^ij in the order 11, 22, 33,
    12, 13, 23; neither is a point atom.
    """

    species: str
    xyz: tuple[float, float, float]
    occupancy: float = 1.0
    biso: float | None = None
    u6: tuple[float, ...] | None = None
    crenel: Crenel | None = None
    waves: tuple[FourierWave | LegendreWave, ...] = ()

    def __post_init__(self) -> None:
        put = object.__setattr__
        put(self, "xyz", _finite(self.xyz, "ModulatedAtom.xyz", 3))
        put(self, "occupancy", _finite(self.occupancy, "ModulatedAtom.occupancy", 1)[0])
        if self.biso is not None and self.u6 is not None:
            raise ValueError(
                f"atom {self.species!r} has both biso={self.biso!r} and u6={self.u6!r}; "
                "give one displacement parameter")
        if self.biso is not None:
            put(self, "biso", _finite(self.biso, "ModulatedAtom.biso", 1)[0])
        if self.u6 is not None:
            put(self, "u6", _finite(self.u6, "ModulatedAtom.u6", 6))
        if self.crenel is not None and not isinstance(self.crenel, Crenel):
            raise TypeError(
                f"ModulatedAtom.crenel takes one Crenel, not {self.crenel!r}. An atom "
                "present on two intervals is two atoms")
        waves = ((self.waves,) if isinstance(self.waves, (FourierWave, LegendreWave))
                 else tuple(self.waves))
        put(self, "waves", waves)
        seen = set()
        for w in waves:
            if not isinstance(w, (FourierWave, LegendreWave)):
                raise TypeError(f"ModulatedAtom.waves takes FourierWave and "
                                f"LegendreWave, not {type(w).__name__}")
            if isinstance(w, LegendreWave) and self.crenel is None:
                raise ValueError(
                    f"atom {self.species!r} has a LegendreWave of order {w.order} and "
                    "crenel=None. A Legendre polynomial runs over a crenel's "
                    "interval: give the atom a Crenel, or use a FourierWave")
            if w.kind == "occupational" and self.crenel is not None:
                raise ValueError(
                    f"atom {self.species!r} has an occupational FourierWave and a "
                    "Crenel, two statements of when it is present; give one")
            key = (type(w), w.kind, w.order if isinstance(w, LegendreWave) else w.coeff)
            if key in seen:
                raise ValueError(
                    f"atom {self.species!r} has two {w.kind} {type(w).__name__}s of "
                    f"order {key[2]}; add their amplitudes into one")
            seen.add(key)

    @property
    def _fourier(self) -> list[FourierWave]:
        return [w for w in self.waves
                if isinstance(w, FourierWave) and w.kind == "displacive"]

    @property
    def _occupational(self) -> list[FourierWave]:
        return [w for w in self.waves if w.kind == "occupational"]

    @property
    def _legendre(self) -> list[LegendreWave]:
        return [w for w in self.waves if isinstance(w, LegendreWave)]


@dataclass(frozen=True)
class ModulatedDerivatives:
    """∂a/∂p and ∂b/∂p, one row per parameter in ``names``, shape (P, N).

    A name is ``atoms[j].``, with j the atom's place in the call's list, and then
    ``x``, ``y``, ``z``, ``occupancy``, ``biso`` or ``u11``..``u23``,
    ``crenel.centre``, ``crenel.width``, ``displacive.n.cos.x`` and its like, ``occupational.n.sin`` or
    ``legendre.l.x``.  The orbit of each atom is held, so on a special position
    a row is the derivative along one coordinate of the constrained atom, to be
    combined as the site symmetry says.  Where an operation that keeps the atom
    has M ≠ 0, or the atom has a crenel, its s = M·r + δ turns with r: the allowed
    amplitudes and centre then move with the position, and the constrained
    derivative has their rows too.

    After the atoms come ``lambdas.k``, one per free component of q, and
    ``cell.a`` .. ``cell.gamma`` (per Å and per degree).  The six cell rows are
    independent: where the group ties two lengths, add their rows.  Both hold
    the indices, the fractional coordinates and amplitudes, the crenel in periods
    of x̄₄ and the U^ij of the CIF, whose U* moves with the cell.
    """

    names: tuple[str, ...]
    a: np.ndarray = field(repr=False)
    b: np.ndarray | None = field(repr=False)


@dataclass(frozen=True)
class ModulatedStructureFactors:
    """F(h k l m) and how accurately its integrals were summed.

    ``a`` carries f₀ + f′ (or the neutron length) and ``b`` carries f″, so that
    F = a + i·b; ``b`` is ``None`` when no dispersion was given.  Units are
    electrons for X-rays and fm for neutrons, per basic cell.

    ``multiplicity`` counts the images of each atom in the basic cell, two images
    at one place with different crenels being two.  ``nodes`` is each atom's
    node count, 0 where the integral is exact without one.  ``images`` holds, per
    atom, the operations of ``group.all_operations()`` that make those images.
    Passing both back, as ``nodes=`` and ``images=``, holds every discrete choice, so
    that F is a smooth function of the parameters.  ``quadrature_residual`` is, per
    reflection and in the units of F, the change when every count is halved,
    summed over atoms without cancellation (a count of the caller's that is too
    small to halve is held against a sufficient one).  Both rules converge faster than any
    power, so the error of the value returned is normally far smaller.
    """

    hklm: np.ndarray = field(repr=False)
    q: tuple[float, float, float]
    d: np.ndarray = field(repr=False)
    a: np.ndarray = field(repr=False)
    b: np.ndarray | None = field(repr=False)
    multiplicity: tuple[int, ...]
    nodes: tuple[int, ...]
    images: tuple[tuple[int, ...], ...] = field(repr=False)
    quadrature_residual: np.ndarray = field(repr=False)
    derivatives: ModulatedDerivatives | None = field(default=None, repr=False)

    @property
    def f(self) -> np.ndarray:
        """F(h k l m), complex."""
        return self.a if self.b is None else self.a + 1j * self.b

    @property
    def f_squared(self) -> np.ndarray:
        """|a|² + |b|²: |F|² averaged over (h k l m) and (−h −k −l −m), which a
        powder cannot separate (:mod:`rietx.crystallography.structure_factor`)."""
        out = np.abs(self.a) ** 2
        return out if self.b is None else out + np.abs(self.b) ** 2

    def d_f_squared(self) -> np.ndarray:
        """∂(:attr:`f_squared`)/∂p, (P, N), in the order of ``derivatives.names``."""
        if self.derivatives is None:
            raise ValueError("no derivatives were computed; call "
                             "modulated_structure_factors(..., derivatives=True)")
        out = 2.0 * (np.conj(self.a) * self.derivatives.a).real
        if self.b is not None:
            out = out + 2.0 * (np.conj(self.b) * self.derivatives.b).real
        return out


# --------------------------------------------------------------------------
# which operations make distinct images

@dataclass(frozen=True)
class _Ops:
    """The operation list as float arrays; ``m_row`` is M and ``eps`` is ε."""

    rot: np.ndarray
    tran: np.ndarray
    m_row: np.ndarray
    eps: np.ndarray
    delta: np.ndarray
    text: tuple[str, ...]


def _op_arrays(group: SuperspaceGroup) -> _Ops:
    ops = group.all_operations()
    return _Ops(np.array([o.rotation for o in ops], dtype=np.float64),
                np.array([[float(x) for x in o.translation] for o in ops]),
                np.array([o.m for o in ops], dtype=np.float64),
                np.array([o.epsilon for o in ops], dtype=np.float64),
                np.array([float(o.delta) for o in ops]),
                tuple(o.xyz() for o in ops))


def _wave_vector(atom: ModulatedAtom, astar: np.ndarray) -> list[tuple[str, np.ndarray]]:
    """What the site symmetry must leave alone, as (name, amplitudes) blocks."""
    out = []
    if atom.u6 is not None:
        out.append(("u6", np.asarray(ustar_from_ucif(atom.u6, astar))))
    for w in atom._fourier + atom._occupational:
        out.append((f"the {w.kind} FourierWave {w.coeff}",
                    np.array([np.atleast_1d(w.cos), np.atleast_1d(w.sin)])))
    for w in atom._legendre:
        out.append((f"the LegendreWave of order {w.order}", np.array([w.coefficients])))
    return out


def _point(atom: ModulatedAtom, ops: _Ops) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The operations on what tells two images apart, and that point: r, or
    (r, centre) where a crenel makes the atom a point of superspace.  A crenel of
    the whole period does so only as the origin of a Legendre wave."""
    r = np.array(atom.xyz)
    if atom.crenel is None or (atom.crenel.width == 1.0 and not atom._legendre):
        return ops.rot, ops.tran, r
    rot = np.zeros((len(ops.rot), 4, 4))
    rot[:, :3, :3], rot[:, 3, :3], rot[:, 3, 3] = ops.rot, ops.m_row, ops.eps
    return rot, np.column_stack([ops.tran, ops.delta]), np.append(r, atom.crenel.centre)


def _warn_near_special(atom: ModulatedAtom, index: int, ops: _Ops, images: int) -> bool:
    """Warn that an atom is counted where it is, just off a special position.

    0.333 for 1/3 is outside :data:`~rietx.crystallography.symmetry.SITE_TOL`, so
    one atom is summed as the three images around it.  How far off still reads as
    rounding is ``TWIN_COORD_TOL``, as in
    :func:`~rietx.crystallography.symmetry.site_twin_merge`, which takes three
    coordinates where a crenel's centre is a fourth.  Nothing is moved.  True
    where it warned.
    """
    rot, tran, p = _point(atom, ops)
    for factor in (_TWIN_SEARCH_FACTOR, 2.0, 1.0):
        near, shift, _ = _snapped_stabilizer(rot, tran, p, factor * TWIN_COORD_TOL)
        if not 0.0 < shift <= TWIN_COORD_TOL * (1.0 + 1e-9):
            continue
        after = len(_coset_images(rot, tran, near, _COINCIDENCE_TOL)[1])
        if after >= images:
            continue
        def shown(x):
            text = f"{tuple(round(float(c), 6) for c in x[:3])}"
            return text if len(x) == 3 else f"{text} with the crenel centre {x[3]:.6g}"
        warnings.warn(
            f"modulated_structure_factors: atoms[{index}] ({atom.species!r}) at {shown(p)} is not "
            f"on the special position {shown(near)} but within {TWIN_COORD_TOL:g} of it. It was "
            f"not moved there and is summed as {images} images in the cell; on the special "
            f"position it would be {after}. If the atom sits there, give the exact "
            f"numbers, such as 1/3 for 0.333", UserWarning, stacklevel=3)
        return True
    return False


def _warn_overlap(atom: ModulatedAtom, index: int, ops: _Ops, keep: list[int]) -> None:
    """Warn where a crenel atom and its own images fill one place more than once."""
    if atom.crenel is None or len(keep) < 2:
        return
    r, c, half = np.array(atom.xyz), atom.crenel.centre, 0.5 * atom.crenel.width
    place = ops.rot[keep] @ r + ops.tran[keep]
    centre = ops.m_row[keep] @ r + ops.eps[keep] * c + ops.delta[keep]
    off = place - place[0]
    here = centre[np.abs(off - np.round(off)).max(axis=1) <= TWIN_COORD_TOL]
    # the count rises only where an interval opens; an overlap shorter than the
    # tolerance is two intervals that meet
    x = (here - half + TWIN_COORD_TOL)[:, None] - here
    count = int((np.abs(x - np.round(x)) < half).sum(axis=1).max())
    if count > 1 and count * atom.occupancy > 1.0 + _INVARIANCE_RTOL:
        warnings.warn(
            f"modulated_structure_factors: atoms[{index}] ({atom.species!r}) has {len(here)} "
            f"images at one place, and their crenels of width {atom.crenel.width:.6g} overlap: "
            f"on part of the period {count} of them are there together, an occupation of "
            f"{count * atom.occupancy:.6g}. They are summed as given. An atom present all the "
            "time takes no crenel; otherwise the width or the centre is wrong for this "
            "site", UserWarning, stacklevel=3)


def _transformed(atom: ModulatedAtom, blocks, r: np.ndarray, ops: _Ops, g: int):
    """The same blocks on the image under operation g, x₄′ = M·r + εx₄ + δ.

    cos and sin of 2πn·ε(x₄′ − s) expanded in those of 2πn·x₄′, with
    s = M·r + δ; P_l(εξ) = ε^l·P_l(ξ); U* → R·U*·Rᵀ.
    """
    rot, eps = ops.rot[g], ops.eps[g]
    s = float(ops.m_row[g] @ r + ops.delta[g])
    n_fourier = len(atom._fourier)
    waves = [None] * (atom.u6 is not None) + atom._fourier + atom._occupational + atom._legendre
    out = []
    for k, (w, (_, amp)) in enumerate(zip(waves, blocks, strict=True)):
        if w is None:
            out.append(rot @ amp @ rot.T)
        elif isinstance(w, LegendreWave):
            out.append(eps ** w.order * amp @ rot.T)
        else:
            c, sn = math.cos(_TWO_PI * w.coeff[0] * s), math.sin(_TWO_PI * w.coeff[0] * s)
            new = np.array([amp[0] * c - eps * amp[1] * sn, amp[0] * sn + eps * amp[1] * c])
            vector = k - (atom.u6 is not None) < n_fourier
            out.append(new @ rot.T if vector else new)
    return out


def _proposed(x) -> list:
    """Amplitudes a message proposes, to ten figures of the largest.

    A fixed number of decimals would cut a small amplitude below what
    :data:`_INVARIANCE_RTOL` asks of it, and refuse the message's own numbers.
    """
    x = np.asarray(x, dtype=np.float64)
    largest = float(np.abs(x).max(initial=0.0))
    return np.round(x, 9 - math.floor(math.log10(largest)) if largest > 0.0 else 0).tolist()


def _orbit(atom: ModulatedAtom, index: int, ops: _Ops, astar: np.ndarray) -> list[int]:
    """The first operation reaching each distinct image of the atom.

    A crenel makes the atom a point (r, centre) of superspace, so two
    operations give one image only where both agree.  An atom present at every
    x̄₄ is a line, and r alone decides.  An operation that leaves the atom in
    place must leave its displacement parameter and waves as they were, or the
    input describes two atoms in one place: that is refused.
    """
    rot, tran, p = _point(atom, ops)
    snapped, _, stabiliser = _snapped_stabilizer(rot, tran, p, SITE_TOL)
    _, keep = _coset_images(rot, tran, snapped, _COINCIDENCE_TOL)
    if len(keep) * len(stabiliser) != len(rot):
        raise ValueError(
            f"atoms[{index}] ({atom.species!r}): {len(keep)} images against a site "
            f"symmetry of order {len(stabiliser)} in a group of {len(rot)} operations; "
            "the position is not consistent with the group's setting")
    blocks = _wave_vector(atom, astar)
    images = {g: _transformed(atom, blocks, snapped[:3], ops, g) for g in stabiliser}
    scale_u = np.outer(astar, astar)
    for k, (name, amp) in enumerate(blocks):
        unit = scale_u if name == "u6" else 1.0
        bar = _INVARIANCE_RTOL * max(float(np.abs(amp / unit).max()), 1e-6)
        for g in stabiliser:
            if np.abs((images[g][k] - amp) / unit).max() > bar:
                mean = np.mean([images[j][k] for j in stabiliser], axis=0) / unit
                if name == "u6":
                    mean = np.array([mean[i, j] for i, j in VOIGT])
                raise ValueError(
                    f"atoms[{index}] ({atom.species!r}): the operation {ops.text[g]} "
                    f"leaves the atom in place and changes {name}, so the group "
                    f"and the amplitudes contradict each other. The nearest "
                    f"amplitudes the site allows are {_proposed(mean)}")
    return keep


# --------------------------------------------------------------------------
# the integral over one period

def _legendre(order: int, xi: np.ndarray) -> np.ndarray:
    return np.polynomial.legendre.legval(xi, [0.0] * order + [1.0])


@dataclass(frozen=True)
class _Rule:
    """Nodes and what the integrand needs on them.

    ``weight`` sums to the crenel's width, or to 1.  ``shape`` is (K, J), one row
    per displacive amplitude vector, and ``slope`` its derivative in x₄ at fixed
    ξ; ``occupation`` the occupational rows.
    """

    x4: np.ndarray
    xi: np.ndarray | None
    weight: np.ndarray
    shape: np.ndarray
    slope: np.ndarray
    occupation: np.ndarray


def _fourier_rows(waves, x4) -> tuple[list, list]:
    rows, slopes = [], []
    for w in waves:
        k = _TWO_PI * w.coeff[0]
        c, s = np.cos(k * x4), np.sin(k * x4)
        rows += [c, s]
        slopes += [-k * s, k * c]
    return rows, slopes


def _rule(atom: ModulatedAtom, n: int) -> _Rule:
    """n nodes: equally spaced over a period, Gauss-Legendre on a crenel."""
    if atom.crenel is None:
        x4, xi, weight = np.arange(n) / n, None, np.full(n, 1.0 / n)
    else:
        xi, w = np.polynomial.legendre.leggauss(n)
        half = 0.5 * atom.crenel.width
        x4, weight = atom.crenel.centre + half * xi, half * w
    rows, slopes = _fourier_rows(atom._fourier, x4)
    for w in atom._legendre:
        rows.append(_legendre(w.order, xi))
        slopes.append(np.zeros(n))
    occupation, _ = _fourier_rows(atom._occupational, x4)
    empty = np.zeros((0, n))
    return _Rule(x4, xi, weight, np.array(rows) if rows else empty,
                 np.array(slopes) if slopes else empty,
                 np.array(occupation) if occupation else empty)


def _amplitudes(atom: ModulatedAtom) -> tuple[np.ndarray, np.ndarray]:
    """The displacive vectors (K, 3) and occupational scalars, in rule order."""
    u = [a for w in atom._fourier for a in (w.cos, w.sin)]
    u += [w.coefficients for w in atom._legendre]
    p = [a for w in atom._occupational for a in (w.cos, w.sin)]
    return np.array(u, dtype=np.float64).reshape(-1, 3), np.array(p, dtype=np.float64)


@dataclass
class _Integral:
    """I(Q, m) on (N,) rows, and its first derivatives when asked for.

    ``occ`` is ∂I/∂occupancy, ``wave`` (K, N) the integral weighted by each
    displacive shape (∂I/∂amplitude is 2πi·Q times it), ``p`` ∂I/∂(occupational
    amplitude), ``centre`` and ``width`` the crenel's.
    """

    value: np.ndarray
    occ: np.ndarray | None = None
    wave: np.ndarray | None = None
    p: np.ndarray | None = None
    centre: np.ndarray | None = None
    width: np.ndarray | None = None


def _integrate(atom: ModulatedAtom, q_rows: np.ndarray, m: np.ndarray, n: int,
               derivatives: bool) -> _Integral:
    """∫ p(x₄) exp{2πi[m x₄ + Q·u(x₄)]} dx₄ on every row, with n nodes."""
    rule = _rule(atom, n)
    u, p = _amplitudes(atom)
    occ = atom.occupancy + (p @ rule.occupation if len(p) else np.zeros(n))
    out = _Integral(np.empty(len(m), dtype=np.complex128))
    if derivatives:
        out.occ = np.empty_like(out.value)
        out.wave = np.empty((len(u), len(m)), dtype=np.complex128)
        out.p = np.empty((len(p), len(m)), dtype=np.complex128)
        if atom.crenel is not None:
            out.centre, out.width = np.empty_like(out.value), np.empty_like(out.value)
    step = max(1, _BLOCK // n)
    for lo in range(0, len(m), step):
        s = slice(lo, lo + step)
        qu = q_rows[s] @ u.T                                    # (B, K)
        e = np.exp(1j * _TWO_PI * (np.outer(m[s], rule.x4) + qu @ rule.shape))
        full = e * (rule.weight * occ)
        out.value[s] = full.sum(axis=1)
        if not derivatives:
            continue
        out.occ[s] = e @ rule.weight
        out.wave[:, s] = (full @ rule.shape.T).T
        out.p[:, s] = (e @ (rule.occupation * rule.weight).T).T
        if atom.crenel is not None:
            # x4 = centre + (width/2)ξ on fixed ξ: moving the interval moves the
            # phase under the nodes, and the width is also the Jacobian
            speed = 1j * _TWO_PI * (m[s][:, None] + qu @ rule.slope) * full
            out.centre[s] = speed.sum(axis=1)
            out.width[s] = (0.5 * speed @ rule.xi
                            + out.value[s] / atom.crenel.width)
    return out


def _modulated(atom: ModulatedAtom) -> bool:
    return atom.crenel is not None or bool(atom.waves)


def _first_nodes(atom: ModulatedAtom, q_rows: np.ndarray, m: np.ndarray) -> int:
    """A node count that resolves the integrand's phase, before any check.

    z = 2π|Q·u| is a wave's phase amplitude and J_k(z) dies once k > z, so
    equally spaced nodes must outnumber |m| + Σn(z + 2): fewer fold one order
    onto another, and a doubling then agrees with itself on a wrong value.  On a
    crenel the half-excursion of the phase plays that part.
    """
    m_max = float(np.abs(m).max(initial=0.0))
    u, _ = _amplitudes(atom)
    z = _TWO_PI * np.abs(q_rows @ u.T).max(axis=0, initial=0.0) if len(u) else np.zeros(0)
    nf = 2 * len(atom._fourier)
    zf = np.hypot(z[0:nf:2], z[1:nf:2])
    orders = np.array([w.coeff[0] for w in atom._fourier], dtype=np.float64)
    top = max((w.coeff[0] for w in atom._occupational), default=0)
    # the 2 also resolves the derivative in an amplitude that is still zero
    fourier = m_max + top + float(orders @ (zf + 2.0))
    if atom.crenel is None:
        return 8 + math.ceil(fourier)
    half = math.pi * atom.crenel.width * fourier
    half += sum(zl * wave.order for zl, wave in zip(z[nf:], atom._legendre))
    return 8 + math.ceil(half / 2.0)


def _converged(atom: ModulatedAtom, index: int, q_rows, m, nodes: int | None,
               derivatives: bool) -> tuple[_Integral, np.ndarray, int]:
    """The integral, its change since half the nodes, and the node count."""
    if not _modulated(atom):
        # u = 0 and p constant: ∫exp(2πi m x4) is 1 for m = 0 and 0 otherwise
        on = (m == 0).astype(np.complex128)
        out = _Integral(atom.occupancy * on)
        if derivatives:
            out.occ = on
            out.wave = out.p = np.zeros((0, len(m)), dtype=np.complex128)
        return out, np.zeros(len(m)), 0
    n = _first_nodes(atom, q_rows, m)
    if nodes is not None and nodes < 2:
        raise ValueError(f"atoms[{index}] ({atom.species!r}) is modulated and nodes gives "
                         f"it {nodes}; it takes 2 or more")
    if nodes is not None and n <= _MAX_NODES:
        fine = _integrate(atom, q_rows, m, nodes, derivatives)
        # half of too few nodes can share their error, so those meet enough
        other = nodes // 2 if nodes >= 2 * n else max(n, 2 * nodes)
        check = _integrate(atom, q_rows, m, other, False)
        return fine, np.abs(fine.value - check.value), nodes
    last = None
    while n <= _MAX_NODES:
        fine = _integrate(atom, q_rows, m, n, derivatives and last is not None)
        if last is not None:
            change = np.abs(fine.value - last)
            if change.max(initial=0.0) <= _QUADRATURE_TOL:
                return fine, change, n
        last, n = fine.value, 2 * n
    u, _ = _amplitudes(atom)
    raise ValueError(
        f"atoms[{index}] ({atom.species!r}): the structure-factor integral needs more "
        f"than {_MAX_NODES} nodes. Its phase 2π|Q·u| reaches "
        f"{_TWO_PI * np.abs(q_rows @ u.T).max(initial=0.0):.3g} rad, so an "
        "amplitude is far larger than a cell: amplitudes are fractional coordinates")


def _reciprocal_slopes(cell) -> tuple[np.ndarray, np.ndarray]:
    """∂G*/∂p, (6, 3, 3), and ∂ln a*_i/∂p, (6, 3), for p = a, b, c, α, β, γ.

    G*·G = 1 gives ∂G* = −G*·∂G·G*, and a*_i = √G*_ii.
    """
    lengths = np.array(cell[:3])
    angles = np.radians(cell[3:])
    g = np.asarray(direct_metric_tensor(*cell))
    gstar = np.asarray(reciprocal_metric_tensor(*cell))
    dg = np.zeros((6, 3, 3))
    for i in range(3):
        # G_ij = a_i a_j cos(ij): row and column i carry a_i, the diagonal twice
        dg[i, i, :] += g[i] / lengths[i]
        dg[i, :, i] += g[i] / lengths[i]
        j, k = (i + 1) % 3, (i + 2) % 3
        dg[3 + i, j, k] = dg[3 + i, k, j] = (
            -lengths[j] * lengths[k] * math.sin(angles[i]) * math.pi / 180.0)
    slopes = -gstar @ dg @ gstar
    return slopes, np.einsum("pii->pi", slopes) / (2.0 * np.diag(gstar))


def _slope_in_q(atom: ModulatedAtom, got: _Integral, dq: np.ndarray) -> np.ndarray:
    """∂I/∂p where Q moves by ``dq`` (N, 3) per unit p and x̄₄ stays put.

    Q enters the integral through Q·u alone, so this is 2πi times the integral
    weighted by dq·u.
    """
    u, _ = _amplitudes(atom)
    return 1j * _TWO_PI * np.einsum("nk,kn->n", dq @ u.T, got.wave)


# --------------------------------------------------------------------------
# the public call

def _checked_group(group) -> SuperspaceGroup:
    if not isinstance(group, SuperspaceGroup):
        raise TypeError(
            f"group must be a SuperspaceGroup, not {type(group).__name__} {group!r}. A "
            "three-dimensional space group and q do not fix how a symmetry "
            "operation shifts the phase of a wave: build the group with "
            "SuperspaceGroup.from_operations or parse_symbol")
    if group.is_magnetic:
        raise ValueError(
            f"{group.label()} is a magnetic superspace group (an operation carries "
            "time reversal). This is the nuclear structure factor, and a nucleus "
            "does not see time reversal: pass superspace.family(group), which "
            "keeps every operation and drops the reversal")
    return group


def _checked_q(group: SuperspaceGroup, lambdas) -> np.ndarray:
    values = (lambdas,) if np.ndim(lambdas) == 0 else tuple(lambdas)
    line = group.q
    if len(values) != len(line.free):
        raise ValueError(
            f"q = {line.label()} has {len(line.free)} free component(s) and lambdas="
            f"{lambdas!r} gives {len(values)}")
    exact = [v for v in values if isinstance(v, (Fraction, int, np.integer))]
    if exact or not values:
        raise ValueError(
            f"lambdas={lambdas!r} on q = {line.label()}: an exact number is a "
            "commensurate value, where the intensities depend on the section t0 "
            "and one average over a period is not the crystal. A commensurate q is "
            "not built here; give an incommensurate value as a float")
    lam = np.array(_finite(values, "lambdas", len(values)) if len(values) > 1
                   else _finite(values[0], "lambdas", 1))
    return (np.array([float(x) for x in line.rational])
            + lam @ np.array([[float(x) for x in f] for f in line.free]))


def _checked_rows(hklm) -> np.ndarray:
    rows = np.atleast_2d(np.asarray(hklm, dtype=np.float64))
    if rows.ndim != 2 or rows.shape[1] != 4:
        raise ValueError(
            f"hklm has shape {np.shape(hklm)}; it takes rows (h, k, l, m), one "
            "satellite order for one modulation vector")
    if not np.array_equal(rows, np.rint(rows)):
        raise ValueError("hklm takes integers: a satellite is (h, k, l, m), not "
                         "its fractional index h + m*q")
    return rows


def _checked_cell(cell, group: SuperspaceGroup) -> tuple[float, ...]:
    cell = _finite(cell, "cell", 6)
    g = np.asarray(direct_metric_tensor(*cell))
    unit = np.sqrt(np.outer(np.diag(g), np.diag(g)))
    if min(cell[:3]) <= 0.0 or not all(0.0 < x < 180.0 for x in cell[3:]):
        raise ValueError(f"cell={cell}: lengths are positive and angles lie between 0 and 180")
    if np.linalg.det(g / unit) <= _INVARIANCE_RTOL ** 2:
        raise ValueError(f"cell={cell}: no cell has these three angles together, its "
                         "volume would be zero or imaginary")
    for op in group.operations:
        r = np.asarray(op.rotation, dtype=np.float64)
        if np.abs((r.T @ g @ r - g) / unit).max() > _INVARIANCE_RTOL:
            raise ValueError(
                f"cell={cell} is not left alone by the operation {op.xyz()} of "
                f"{group.label()}: the cell and the group contradict each other")
    return cell


def _checked_nodes(nodes, n_atoms: int) -> list[int | None]:
    if nodes is None:
        return [None] * n_atoms
    given = [nodes] * n_atoms if np.ndim(nodes) == 0 else list(nodes)
    if len(given) != n_atoms:
        raise ValueError(f"nodes has {len(given)} entries for {n_atoms} atoms")
    if any(isinstance(n, bool) or int(n) != n or n < 0 for n in given):
        raise ValueError(f"nodes={nodes!r} takes whole numbers")
    return [int(n) for n in given]


def _checked_images(images, n_atoms: int, n_ops: int) -> list[list[int]] | None:
    if images is None:
        return None
    given = [list(x) for x in images]
    if len(given) != n_atoms:
        raise ValueError(f"images has {len(given)} entries for {n_atoms} atoms")
    for j, keep in enumerate(given):
        if (not keep or len(set(keep)) != len(keep) or n_ops % len(keep)
                or any(int(g) != g or not 0 <= g < n_ops for g in keep)):
            raise ValueError(
                f"images[{j}]={tuple(keep)!r} does not name the images of an atom in a group of "
                f"{n_ops} operations; pass back the images of an earlier result")
    return [[int(g) for g in keep] for keep in given]


def modulated_structure_factors(
    group: SuperspaceGroup,
    lambdas: float | Sequence[float],
    cell: Sequence[float],
    atoms: Sequence[ModulatedAtom],
    hklm,
    *,
    radiation: str = "xray",
    dispersion: Mapping[str, complex] | None = None,
    derivatives: bool = False,
    nodes: int | Sequence[int] | None = None,
    images: Sequence[Sequence[int]] | None = None,
) -> ModulatedStructureFactors:
    """F(h k l m) of an incommensurately modulated structure.

    The formula, its symmetry and its literature are this module's docstring
    (van Smaalen 2007, eq. (2.34); Yamamoto 1982, *Acta Cryst.* A**38**, 87,
    eqs (11) and (15)).

    Parameters
    ----------
    group : the superspace group; it carries the line q lies on.
    lambdas : the value of each free component of q, as floats.  An exact
        ``Fraction`` or ``int`` is a commensurate value and is refused.  A float is
        read as incommensurate whatever its digits, as in
        :func:`~rietx.crystallography.satellites.satellite_rows`.
    cell : (a, b, c, α, β, γ) of the basic cell, Å and degrees.
    atoms : the asymmetric unit.
    hklm : (N, 4) integers.  Every row asked for is computed, and none that was
        not: a sum of ``f_squared`` over the rows of each m shows what a cut in m
        leaves out.
    radiation : ``"xray"`` (Waasmaier-Kirfel f₀) or ``"neutron"`` (bound coherent
        lengths).
    dispersion : {species: f′ + i·f″}, from
        :func:`~rietx.crystallography.dispersion.dispersion_map`.
    derivatives : also return the analytic derivatives in every atom parameter,
        every free component of q and the six cell parameters.
    nodes : the quadrature count, one number or one per atom.  By default each
        atom's count is found by doubling.
    images : the ``images`` of an earlier result.  By default the images of each
        atom are found from where it is, and its waves are held to its site
        symmetry.  Given, they are taken as they are and neither is looked at
        again, so an atom a solver moves neither splits into its images nor is refused
        halfway through a step.  Keeping it on its site is then the caller's part.

    An atom within rounding of a special position (0.333 for 1/3) is summed where
    it is and warned about, since each of its images counts.

    Raises ``ValueError`` or ``TypeError`` before any work for an input it cannot
    honour, naming both sides of a contradiction.
    """
    group = _checked_group(group)
    qv = _checked_q(group, lambdas)
    cell = _checked_cell(cell, group)
    rows = _checked_rows(hklm)
    atoms = [atoms] if isinstance(atoms, ModulatedAtom) else list(atoms)
    for a in atoms:
        if not isinstance(a, ModulatedAtom):
            raise TypeError(f"atoms takes ModulatedAtom, not {type(a).__name__}")
    check_choice("radiation", radiation, _RADIATIONS)
    if radiation == "neutron" and dispersion is not None:
        raise ValueError("dispersion is an X-ray correction (f', f'' in electrons) and "
                         "radiation='neutron' has none; give one or the other")
    if dispersion is not None:
        missing = sorted({a.species for a in atoms} - set(dispersion))
        if missing:
            raise ValueError(f"dispersion has no entry for {missing}")
    counts = _checked_nodes(nodes, len(atoms))

    ops = _op_arrays(group)
    astar = np.asarray(reciprocal_axis_lengths(*cell))
    gstar = np.asarray(reciprocal_metric_tensor(*cell))
    orbits = _checked_images(images, len(atoms), len(ops.rot))
    if orbits is None:
        orbits = [_orbit(a, j, ops, astar) for j, a in enumerate(atoms)]
        for j, (a, keep) in enumerate(zip(atoms, orbits)):
            if not _warn_near_special(a, j, ops, len(keep)):
                _warn_overlap(a, j, ops, keep)

    h, m = rows[:, :3], rows[:, 3]
    q_rows = h + m[:, None] * qv
    inv_d = np.sqrt(np.maximum(np.einsum("ni,ij,nj->n", q_rows, gstar, q_rows), 0.0))
    stol = 0.5 * inv_d
    n_rows = len(rows)

    total_a = np.zeros(n_rows, dtype=np.complex128)
    total_b = None if dispersion is None else np.zeros(n_rows, dtype=np.complex128)
    residual = np.zeros(n_rows)
    names: list[str] = []
    col_a: list[np.ndarray] = []
    col_b: list[np.ndarray] = []
    used: list[int] = []
    if derivatives:
        free = np.array([[float(x) for x in f] for f in group.q.free])
        d_gstar, d_ln_astar = _reciprocal_slopes(cell)
        # ∂s² for each free component of q, then each cell parameter
        d_s2 = np.concatenate([
            0.5 * m * np.einsum("ni,ij,kj->kn", q_rows, gstar, free),
            0.25 * np.einsum("ni,pij,nj->pn", q_rows, d_gstar, q_rows)])
        lattice_a = np.zeros((len(d_s2), n_rows), dtype=np.complex128)
        lattice_b = np.zeros_like(lattice_a)

    for j, (atom, keep) in enumerate(zip(atoms, orbits)):
        if radiation == "neutron":
            fa, fb = np.full(n_rows, b_coh(atom.species)), None
        else:
            fa, fb = np.asarray(f0(atom.species, stol)), None
            if dispersion is not None:
                fa = fa + complex(dispersion[atom.species]).real
                fb = complex(dispersion[atom.species]).imag
        # the indices each image needs on the parent atom, (G, N, ·)
        h_g = np.stack([h @ ops.rot[g] + m[:, None] * ops.m_row[g] for g in keep])
        m_g = np.stack([ops.eps[g] * m for g in keep])
        q_g = h_g + m_g[..., None] * qv
        phase = np.exp(1j * _TWO_PI * (
            np.stack([h @ ops.tran[g] + m * ops.delta[g] for g in keep])
            + h_g @ np.array(atom.xyz)))
        if atom.u6 is not None:
            ustar = np.asarray(ustar_from_ucif(atom.u6, astar))
            phase = phase * np.exp(-2.0 * math.pi ** 2
                                   * np.einsum("gni,ij,gnj->gn", q_g, ustar, q_g))
        elif atom.biso is not None:
            phase = phase * np.exp(-atom.biso * stol ** 2)

        shape = m_g.shape
        got, change, n = _converged(atom, j, q_g.reshape(-1, 3), m_g.reshape(-1),
                                    counts[j], derivatives)
        used.append(n)
        term = phase * got.value.reshape(shape)                 # (G, N)
        geometric = term.sum(axis=0)
        total_a += fa * geometric
        if total_b is not None:
            total_b += fb * geometric
        size = np.abs(fa) if fb is None else np.hypot(fa, fb)
        residual += size * (np.abs(phase) * change.reshape(shape)).sum(axis=0)
        if not derivatives:
            continue

        def add(name: str, column: np.ndarray, j=j, fa=fa, fb=fb) -> None:
            names.append(f"atoms[{j}].{name}")
            col_a.append(fa * column)
            if fb is not None:
                col_b.append(fb * column)

        def summed(x: np.ndarray, phase=phase, shape=shape) -> np.ndarray:
            return (phase * x.reshape(shape)).sum(axis=0)

        for i, axis in enumerate(_AXES):
            add(axis, 1j * _TWO_PI * (h_g[..., i] * term).sum(axis=0))
        add("occupancy", summed(got.occ))
        if atom.biso is not None:
            add("biso", -stol ** 2 * geometric)
        if atom.u6 is not None:
            for name, (i, k) in zip(U_NAMES, VOIGT):
                fold = (1.0 if i == k else 2.0) * astar[i] * astar[k]
                add(name, -2.0 * math.pi ** 2 * fold
                    * (q_g[..., i] * q_g[..., k] * term).sum(axis=0))
        if atom.crenel is not None:
            add("crenel.centre", summed(got.centre))
            add("crenel.width", summed(got.width))
        labels = [f"displacive.{w.coeff[0]}.{part}" for w in atom._fourier
                  for part in ("cos", "sin")]
        labels += [f"legendre.{w.order}" for w in atom._legendre]
        for k, label in enumerate(labels):
            moment = phase * got.wave[k].reshape(shape)
            for i, axis in enumerate(_AXES):
                add(f"{label}.{axis}",
                    1j * _TWO_PI * (q_g[..., i] * moment).sum(axis=0))
        parts = [f"occupational.{w.coeff[0]}.{part}" for w in atom._occupational
                 for part in ("cos", "sin")]
        for k, label in enumerate(parts):
            add(label, summed(got.p[k]))

        # q and the cell move Q for every atom at once.  ∂(Σ_g T·phase·I):
        moved = np.zeros((len(d_s2), n_rows), dtype=np.complex128)
        for k, dq in enumerate(free):
            dq_g = m_g[..., None] * dq
            moved[k] = summed(_slope_in_q(atom, got, dq_g.reshape(-1, 3)))
            if atom.u6 is not None:
                moved[k] -= 4.0 * math.pi ** 2 * (
                    np.einsum("gni,ij,gnj->gn", q_g, ustar, dq_g) * term).sum(axis=0)
        if atom.u6 is not None:
            for p, ln in enumerate(d_ln_astar):
                d_ustar = ustar * (ln[:, None] + ln[None, :])
                moved[len(free) + p] = -2.0 * math.pi ** 2 * (
                    np.einsum("gni,ij,gnj->gn", q_g, d_ustar, q_g) * term).sum(axis=0)
        elif atom.biso is not None:
            moved -= atom.biso * d_s2 * geometric
        lattice_a += fa * moved
        if radiation == "xray":
            lattice_a += f0_slope(atom.species, stol) * d_s2 * geometric
        if fb is not None:
            lattice_b += fb * moved

    with np.errstate(divide="ignore"):
        d = 1.0 / inv_d
    grads = None
    if derivatives:
        names += [f"lambdas.{k}" for k in range(len(free))]
        names += [f"cell.{x}" for x in _CELL]
        grads = ModulatedDerivatives(
            tuple(names), np.vstack([*col_a, lattice_a]),
            None if total_b is None else np.vstack([*col_b, lattice_b]))
    return ModulatedStructureFactors(
        hklm=rows.astype(np.int64), q=tuple(float(x) for x in qv), d=d,
        a=total_a, b=total_b, multiplicity=tuple(len(k) for k in orbits),
        nodes=tuple(used), images=tuple(tuple(int(g) for g in k) for k in orbits),
        quadrature_residual=residual, derivatives=grads)
