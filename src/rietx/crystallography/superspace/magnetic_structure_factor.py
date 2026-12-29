"""The magnetic structure factor of a one-dimensionally modulated moment.

An atom of the basic structure at r carries a moment that depends on the
internal coordinate x̄₄ = q·(r + n) + t of its position in cell n,

    M(x̄₄) = M₀ + Σ_k [C_k cos 2πk x̄₄ + S_k sin 2πk x̄₄]

(Petříček, V., Fuksa, J. & Dušek, M. (2010). *Acta Cryst.* A**66**, 649,
eq. (10); Perez-Mato, J. M., Ribeiro, J. L., Petříček, V. & Aroyo, M. I.
(2012). *J. Phys.: Condens. Matter* **24**, 163201, eq. (2)).  The argument is
taken at the atom's **full position**, so with Q = h + m·q the satellite of
order m sees one Fourier coefficient and the position enters through h alone:

    A(h, m) = exp(2πi h·r)·M̂(m),
    M̂(0) = M₀,   M̂(±k) = (C_k ± i·S_k)/2

(Petříček 2010 eq. (11)).  The + sign at +mq belongs to the exponent
exp(+2πi Q·r) this package uses throughout.  Its conjugate is the likeliest
wrong sign, and it is silent wherever every amplitude shares one phase, a
single atom on an inversion centre for one.

**Symmetry.**  An operation (R, v; M, ε, δ, θ) carries the atom to Rr + v, its
internal coordinate to M·r + εx₄ + δ, and its moment, an axial and time-odd
vector, to θ·det(R)·R·M (Perez-Mato 2012 eqs (5)-(6)).  Since qR = εq + M the
image's term is the parent's at transformed indices:

    F(h, m) = p Σ_g exp[2πi(h·v + mδ)] θ det(R) R
                 Σ_a o_a f_a(|Q|) T_a(QR) A_a(hR + mM, εm)

with p = γr₀/2, f the magnetic form factor, T the Debye-Waller factor and o the
occupancy.  R acts on contravariant components; the amplitudes a caller gives are
along unit vectors parallel to the cell axes, and are converted.

**What a neutron sees** is the part of F perpendicular to Q (Halpern, O. &
Johnson, M. H. (1939). *Phys. Rev.* **55**, 898), F⊥ = F − Q̂(Q̂·F).  Its square
is the same for every index row the group's operations relate, and for Friedel
opposites, so one row times its multiplicity under **this** group is the
powder intensity of one domain.

Not built here, refused by name where it can be asked for
---------------------------------------------------------
* **d > 1**, more than one modulation vector.
* A **commensurate** q, given as an exact ``Fraction``: the satellites then
  coincide and the section t₀ is a parameter of the model.
* A moment on an atom whose position or occupation is modulated too.  The two
  waves then mix orders and the sum has no closed form.
* An orbital moment beyond the dipole approximation of
  :func:`~rietx.crystallography.magnetic.form_factor.magnetic_form_factor`.
"""

from __future__ import annotations

import math
import numbers
from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from ..adp import U_NAMES, VOIGT, cartesian_basis, reciprocal_axis_lengths, ustar_from_ucif
from ..magnetic.form_factor import (
    _d_magnetic_form_factor,
    approximation_name,
    magnetic_form_factor,
    needs_explicit_g,
)
from ..magnetic.scattering import P_MAGNETIC_FM
from ..symmetry import SITE_TOL, OperatorGroup
from .constraints import _action, _site_frame, _warn_near_special
from .operators import SuperspaceGroup
from .structure_factor import (
    _CELL,
    _INVARIANCE_RTOL,
    ModulatedAtom,
    _checked_cell,
    _checked_images,
    _checked_q,
    _checked_rows,
    _finite,
    _op_arrays,
    _orbit,
    _reciprocal_slopes,
)

__all__ = [
    "ModulatedMagneticDerivatives",
    "ModulatedMagneticStructureFactors",
    "ModulatedMoment",
    "MomentWave",
    "modulated_magnetic_structure_factors",
]

_TWO_PI = 2.0 * math.pi
_AXES = ("x", "y", "z")


@dataclass(frozen=True)
class MomentWave:
    """One harmonic of a moment, ``cos``·cos(2πk x̄₄) + ``sin``·sin(2πk x̄₄).

    ``coeff`` is ``(k,)``, the harmonic's multiple of q.  ``cos`` and ``sin`` are
    in μ_B along unit vectors parallel to a, b and c, the axes of magCIF's
    ``_atom_site_moment.crystalaxis_*`` and of ``Atom.moment``.

    A program that writes m_l = S·exp(−2πi q·R_l) + c.c. from the **cell origin**
    R_l (Rodríguez-Carvajal, J. & Bourée, F. (2012). *EPJ Web Conf.* **22**,
    00010, eq. (34)) gives an S that is not this wave.  With
    T = S·exp(2πi q·r), ``cos`` is 2·Re T and ``sin`` is 2·Im T.
    """

    coeff: tuple[int, ...]
    cos: tuple[float, float, float]
    sin: tuple[float, float, float]

    def __post_init__(self) -> None:
        c = tuple(self.coeff) if isinstance(self.coeff, (tuple, list, np.ndarray)) \
            else (self.coeff,)
        if len(c) != 1:
            raise ValueError(
                f"MomentWave.coeff={self.coeff!r} names {len(c)} modulation "
                "vectors; one is built (d = 1)")
        if (isinstance(c[0], bool) or not isinstance(c[0], numbers.Real)
                or not math.isfinite(c[0]) or int(c[0]) != c[0] or c[0] < 1):
            raise ValueError(
                f"MomentWave.coeff={self.coeff!r} must be (k,) with k a positive "
                "integer. A moment that is the same in every cell is "
                "ModulatedMoment.constant")
        object.__setattr__(self, "coeff", (int(c[0]),))
        for name in ("cos", "sin"):
            object.__setattr__(self, name,
                               _finite(getattr(self, name), f"MomentWave.{name}", 3))


@dataclass(frozen=True)
class ModulatedMoment:
    """One magnetic atom of the asymmetric unit, its moment and its waves.

    ``ion`` names the form factor with its charge (``"Mn3+"``; ``"Fe0"`` for the
    neutral atom) and ``g`` its Landé factor, needed for a 4f or 5f ion.
    ``constant`` is the moment that does not change from cell to cell, the
    declared k = 0 component of a cone or a fan, in the units and along the axes
    of :class:`MomentWave`.  ``biso`` (Å²) or ``u6`` (CIF U^ij in the order 11,
    22, 33, 12, 13, 23) is the displacement parameter; neither is a point atom.
    """

    ion: str
    xyz: tuple[float, float, float]
    waves: tuple[MomentWave, ...] = ()
    constant: tuple[float, float, float] = (0.0, 0.0, 0.0)
    occupancy: float = 1.0
    biso: float | None = None
    u6: tuple[float, ...] | None = None
    g: float | None = None

    def __post_init__(self) -> None:
        put = object.__setattr__
        if not isinstance(self.ion, str):
            raise TypeError(f"ModulatedMoment.ion is a label such as 'Mn3+', "
                            f"not {self.ion!r}")
        put(self, "xyz", _finite(self.xyz, "ModulatedMoment.xyz", 3))
        put(self, "constant", _finite(self.constant, "ModulatedMoment.constant", 3))
        put(self, "occupancy",
            _finite(self.occupancy, "ModulatedMoment.occupancy", 1)[0])
        if self.biso is not None and self.u6 is not None:
            raise ValueError(
                f"moment {self.ion!r} has both biso={self.biso!r} and u6={self.u6!r}; "
                "give one displacement parameter")
        if self.biso is not None:
            put(self, "biso", _finite(self.biso, "ModulatedMoment.biso", 1)[0])
        if self.u6 is not None:
            put(self, "u6", _finite(self.u6, "ModulatedMoment.u6", 6))
        if self.g is not None and not (isinstance(self.g, numbers.Real)
                                       and math.isfinite(self.g) and self.g > 0):
            raise ValueError(f"ModulatedMoment.g={self.g!r} is not a Landé factor, a "
                             "positive number")
        waves = (self.waves,) if isinstance(self.waves, MomentWave) else tuple(self.waves)
        put(self, "waves", waves)
        seen = set()
        for w in waves:
            if not isinstance(w, MomentWave):
                raise TypeError(f"ModulatedMoment.waves takes MomentWave, not "
                                f"{type(w).__name__}")
            if w.coeff in seen:
                raise ValueError(
                    f"moment {self.ion!r} has two waves of order {w.coeff[0]}; add "
                    "their amplitudes into one")
            seen.add(w.coeff)


@dataclass(frozen=True)
class ModulatedMagneticDerivatives:
    """∂F⊥/∂p, shape (P, N, 3), one block per parameter in ``names``.

    A name is ``moments[j].`` and then ``constant.x``, ``k.cos.x`` or ``k.sin.x``
    (μ_B along a cell axis), ``x``, ``y``, ``z``, ``occupancy``, ``biso`` or
    ``u11``..``u23``; or ``lambdas.i``, a free component of q; or ``cell.a`` ..
    ``cell.gamma`` (Å and degrees).  The orbit of each atom is held, so where
    symmetry ties coordinates, amplitudes or cell lengths, a row is the
    derivative in one of them alone, to be combined as the symmetry says.  Where an
    operation that keeps the atom has M ≠ 0, its phase M·r + δ turns with r and the
    allowed amplitudes turn with the position, so the constrained derivative has
    their rows too.
    """

    names: tuple[str, ...]
    f_perpendicular: np.ndarray = field(repr=False)


@dataclass(frozen=True)
class ModulatedMagneticStructureFactors:
    """F_M(h k l m), a vector, per basic cell and in fm.

    ``f`` is the whole vector and ``f_perpendicular`` the part perpendicular to
    Q, (N, 3) complex in the Cartesian frame of
    :func:`~rietx.crystallography.adp.cartesian_basis`.  The unit is that of a
    neutron scattering length, so :attr:`f_squared` adds to a nuclear |F|² under
    one scale.  ``multiplicity`` counts the images of each **atom** in the basic
    cell; how many rows share a powder line is the ``multiplicity`` of
    :func:`~rietx.crystallography.satellites.satellite_rows`.  ``images`` holds, per atom, the operations of
    ``group.all_operations()`` that make those images; pass it back as ``images=``
    and F is a smooth function of the parameters.  ``form_factors`` names, per atom, the approximation its form factor
    is and the table row it came from.
    """

    hklm: np.ndarray = field(repr=False)
    q: tuple[float, float, float]
    d: np.ndarray = field(repr=False)
    f: np.ndarray = field(repr=False)
    f_perpendicular: np.ndarray = field(repr=False)
    multiplicity: tuple[int, ...]
    images: tuple[tuple[int, ...], ...] = field(repr=False)
    form_factors: tuple[str, ...]
    derivatives: ModulatedMagneticDerivatives | None = field(default=None, repr=False)

    @property
    def f_squared(self) -> np.ndarray:
        """|F⊥|² in fm², what an unpolarised neutron measures."""
        return (np.abs(self.f_perpendicular) ** 2).sum(axis=1)

    def d_f_squared(self) -> np.ndarray:
        """∂(:attr:`f_squared`)/∂p, (P, N), in the order of ``derivatives.names``."""
        if self.derivatives is None:
            raise ValueError("no derivatives were computed; call "
                             "modulated_magnetic_structure_factors(..., derivatives=True)")
        return 2.0 * np.einsum("nc,pnc->pn", np.conj(self.f_perpendicular),
                               self.derivatives.f_perpendicular).real


# --------------------------------------------------------------------------
# what the group allows

def _checked_group(group) -> SuperspaceGroup:
    if not isinstance(group, SuperspaceGroup):
        raise TypeError(
            f"group must be a SuperspaceGroup, not {type(group).__name__} {group!r}. A "
            "three-dimensional group and q do not fix how a symmetry operation "
            "shifts the phase of a wave, and their Laue class counts every arm of the "
            "star: build the group with SuperspaceGroup.from_operations or "
            "parse_magnetic_symbol")
    return group


def _axial_matrices(group: SuperspaceGroup) -> np.ndarray:
    """θ·det(R)·R per operation, on contravariant components: Petříček, Fuksa &
    Dušek (2010), *Acta Cryst.* A**66**, 649, eq. (2)."""
    return np.array([o.theta * o.determinant * np.array(o.rotation, dtype=np.float64)
                     for o in group.all_operations()])


def _check_site(moment: ModulatedMoment, index: int, group: SuperspaceGroup,
                lengths: np.ndarray) -> None:
    """Refuse an amplitude the symmetry of its own site changes.

    Such an input states two moments for one atom, and which one the sum would use
    depends on the order of the operation list.
    """
    ops, snapped, stabiliser, _, _ = _site_frame(group, moment.xyz, SITE_TOL)
    blocks = [(0, "constant", moment.constant, (0.0, 0.0, 0.0))]
    blocks += [(w.coeff[0], f"the wave of order {w.coeff[0]}", w.cos, w.sin)
               for w in moment.waves]
    unit = np.concatenate([lengths, lengths])
    for k, name, cos, sin in blocks:
        given = np.concatenate([cos, sin])
        size = np.abs(given).max()
        if size == 0.0:
            continue
        images = [_action(ops[g], k, snapped, "magnetic") @ (given / unit) * unit
                  for g in stabiliser]
        for g, image in zip(stabiliser, images, strict=True):
            if np.abs(image - given).max() <= _INVARIANCE_RTOL * size:
                continue
            # nine figures, well inside the test it must pass when it is given back
            mean = np.round(np.mean(images, axis=0), 9 - math.floor(math.log10(size))) + 0.0
            allowed = (f"constant={mean[:3].tolist()}" if k == 0 else
                       f"cos={mean[:3].tolist()}, sin={mean[3:].tolist()}")
            why = ""
            if ops[g].is_anti_translation and ops[g].delta == 0:
                why = (". This group holds time reversal by itself, so it allows no "
                       "moment of any order")
            elif ops[g].is_anti_translation and k % 2 == 0:
                why = (". This group holds an anti-translation, so its moments have odd "
                       "harmonics only and no constant part: a cone or a fan needs a "
                       "group without it")
            raise ValueError(
                f"moments[{index}] ({moment.ion!r}): the operation "
                f"{ops[g].xyz(magnetic=True)} leaves the atom in place and changes "
                f"{name}, so the group and the amplitudes contradict each other. The "
                f"nearest the site allows is {allowed}{why}")


# --------------------------------------------------------------------------
# the cell's share of the derivatives

def _d_cartesian_basis(d_gstar: np.ndarray, basis: np.ndarray) -> np.ndarray:
    """∂B/∂p from ∂G*/∂p, both (P, 3, 3), with G = BᵀB and B upper triangular.

    ∂B·B⁻¹ is upper triangular and its symmetric part is ½S, with
    S = B⁻ᵀ(∂G)B⁻¹ = −B(∂G*)Bᵀ.  So it is S above the diagonal and ½S on it.
    """
    s = -basis @ d_gstar @ basis.T
    return (np.triu(s, 1) + 0.5 * np.eye(3) * s) @ basis


def modulated_magnetic_structure_factors(
    group: SuperspaceGroup,
    lambdas: float | Sequence[float],
    cell: Sequence[float],
    moments: Sequence[ModulatedMoment],
    hklm,
    *,
    derivatives: bool = False,
    images: Sequence[Sequence[int]] | None = None,
) -> ModulatedMagneticStructureFactors:
    """F_M(h k l m) of moments modulated by one incommensurate wave vector.

    The formula, its symmetry and its literature are this module's docstring
    (Petříček, Fuksa & Dušek 2010, *Acta Cryst.* A**66**, 649, eqs (10)-(13)).

    Parameters
    ----------
    group : the magnetic superspace group; it carries the line q lies on.  A
        group without time reversal is read as it stands, every θ = +1.
    lambdas : the value of each free component of q, as floats.  An exact
        ``Fraction`` or ``int`` is a commensurate value and is refused.  A float is
        read as incommensurate whatever its digits, as in
        :func:`~rietx.crystallography.superspace.modulated_structure_factors`.
    cell : (a, b, c, α, β, γ) of the basic cell, Å and degrees.
    moments : the magnetic atoms of the asymmetric unit.  A non-magnetic atom
        is not among them.
    hklm : (N, 4) integers.  Every row asked for is computed and none is merged.
        (0, 0, 0, 0) has no direction to be perpendicular to and is refused.
    derivatives : also return the analytic derivatives of F⊥ in every
        amplitude, atom parameter, free component of q and cell parameter.
    images : the ``images`` of an earlier result.  By default the images of each
        atom are found from where it is, and its amplitudes are held to its site
        symmetry.  Given, they are taken as they are and neither is looked at
        again, so an atom a solver moves neither splits into its images nor is
        refused halfway through a step.  Keeping it on its site is then the
        caller's part.

    Raises ``ValueError``, ``TypeError`` or ``KeyError`` before any work for an
    input it cannot honour, naming both sides of a contradiction.  A site just off
    a special position, such as (0.333, 0.667, z), is counted where it is, with a
    warning.
    """
    group = _checked_group(group)
    qv = _checked_q(group, lambdas)
    cell = _checked_cell(cell, group)
    rows = _checked_rows(hklm)
    moments = [moments] if isinstance(moments, ModulatedMoment) else list(moments)
    for j, a in enumerate(moments):
        if not isinstance(a, ModulatedMoment):
            extra = (". Its position or occupation is modulated, and a moment on such "
                     "an atom is not built" if isinstance(a, ModulatedAtom) and
                     (a.waves or a.crenel is not None) else "")
            raise TypeError(f"moments takes ModulatedMoment, not {type(a).__name__}{extra}")
        if a.g is None and needs_explicit_g(a.ion):
            raise ValueError(
                f"moments[{j}] ({a.ion!r}): a 4f or 5f ion has an orbital moment, so its "
                "Landé factor is not 2 and has no default; give ModulatedMoment.g")

    lengths = np.array(cell[:3])
    astar = np.asarray(reciprocal_axis_lengths(*cell))
    basis = np.asarray(cartesian_basis(*cell), dtype=np.float64)

    h, m = rows[:, :3], rows[:, 3]
    n_rows = len(rows)
    q_rows = h + m[:, None] * qv
    q_cart = q_rows @ np.linalg.inv(basis)
    inv_d = np.linalg.norm(q_cart, axis=1)
    # h + m·q cancels to a few rounding errors of its terms where Q is zero
    terms = (np.abs(h) + np.abs(m[:, None] * qv)).max(axis=1)
    zero = np.abs(q_rows).max(axis=1) <= 8.0 * np.finfo(np.float64).eps * terms
    if zero.any():
        at = rows[int(np.argmax(zero))].astype(int).tolist()
        raise ValueError(f"hklm holds the row {at}, where Q = 0 has no direction and F "
                         "has no perpendicular part; leave it out")
    stol = 0.5 * inv_d
    q_hat = q_cart / inv_d[:, None]

    names = [approximation_name(a.ion, a.g, stol_max=float(stol.max(initial=0.0)))
             for a in moments]
    ops = _op_arrays(group)
    axial = _axial_matrices(group)
    orbits = _checked_images(images, len(moments), len(ops.rot))
    if orbits is None:
        _warn_near_special(OperatorGroup("basic group", group.basic_xyz()),
                           {f"moments[{j}]": a.xyz for j, a in enumerate(moments)},
                           caller="modulated_magnetic_structure_factors")
        orbits = []
        for j, a in enumerate(moments):
            try:
                orbits.append(_orbit(ModulatedAtom(a.ion, a.xyz, u6=a.u6), j, ops, astar))
            except ValueError as refused:
                # written for the nuclear function, whose argument is ``atoms``
                raise ValueError(str(refused).replace("atoms[", "moments[", 1)) from None
            _check_site(a, j, group, lengths)

    def perpendicular(v: np.ndarray) -> np.ndarray:
        return v - q_hat * np.einsum("nc,nc->n", q_hat, v)[:, None]

    total = np.zeros((n_rows, 3), dtype=np.complex128)      # contravariant, fm/Å
    labels: list[str] = []
    columns: list[np.ndarray] = []                          # ∂total, one per label
    # what q and the cell need of each atom, once the total is known
    kept = []

    for j, (a, keep) in enumerate(zip(moments, orbits, strict=True)):
        f = np.asarray(magnetic_form_factor(a.ion, stol, a.g), dtype=np.float64)
        per_occupancy = P_MAGNETIC_FM * f
        scale = a.occupancy * per_occupancy
        # the indices each image needs on the parent atom, (G, N, ·)
        h_g = np.stack([h @ ops.rot[g] + m[:, None] * ops.m_row[g] for g in keep])
        m_g = np.stack([ops.eps[g] * m for g in keep])
        q_g = h_g + m_g[..., None] * qv
        phase = np.exp(1j * _TWO_PI * (
            np.stack([h @ ops.tran[g] + m * ops.delta[g] for g in keep])
            + h_g @ np.array(a.xyz)))
        ustar = None
        if a.u6 is not None:
            ustar = np.asarray(ustar_from_ucif(a.u6, astar))
            phase = phase * np.exp(-2.0 * math.pi ** 2
                                   * np.einsum("gni,ij,gnj->gn", q_g, ustar, q_g))
        elif a.biso is not None:
            phase = phase * np.exp(-a.biso * stol ** 2)

        # M̂(m) per row, in μ_B along the unit axes; an image with ε = −1 takes
        # M̂(−m), its conjugate
        coefficient = np.zeros((n_rows, 3), dtype=np.complex128)
        coefficient[m == 0] = a.constant
        for w in a.waves:
            on = np.abs(m) == w.coeff[0]
            coefficient[on] = _satellite_amplitude(w, np.sign(m[on]))
        plus = ops.eps[keep] > 0
        amplitude = np.where(plus[:, None, None], coefficient, np.conj(coefficient))
        weight = scale * phase                                           # (G, N)
        image = np.einsum("gab,gnb->gna", axial[keep], amplitude / lengths)
        term = weight[..., None] * image                                 # (G, N, 3)
        own = term.sum(axis=0)
        total += own
        if not derivatives:
            continue

        def add(name: str, column: np.ndarray, j=j) -> None:
            labels.append(f"moments[{j}].{name}")
            columns.append(column)

        same = np.einsum("gn,gab->nab", weight * plus[:, None], axial[keep]) / lengths
        flipped = np.einsum("gn,gab->nab", weight * ~plus[:, None], axial[keep]) / lengths
        for i, axis in enumerate(_AXES):
            add(f"constant.{axis}", (same + flipped)[..., i] * (m == 0)[:, None])
        for w in a.waves:
            on = (np.abs(m) == w.coeff[0])[:, None]
            half = 0.5j * np.sign(m)[:, None]
            for i, axis in enumerate(_AXES):
                add(f"{w.coeff[0]}.cos.{axis}", 0.5 * on * (same + flipped)[..., i])
            for i, axis in enumerate(_AXES):
                add(f"{w.coeff[0]}.sin.{axis}", on * half * (same - flipped)[..., i])
        for i, axis in enumerate(_AXES):
            add(axis, 1j * _TWO_PI * np.einsum("gn,gna->na", h_g[..., i], term))
        add("occupancy", np.einsum("n,gn,gna->na", per_occupancy, phase, image))
        if a.biso is not None:
            add("biso", -(stol ** 2)[:, None] * own)
        if a.u6 is not None:
            for name, (i, k) in zip(U_NAMES, VOIGT, strict=True):
                fold = (1.0 if i == k else 2.0) * astar[i] * astar[k]
                add(name, -2.0 * math.pi ** 2 * fold
                    * np.einsum("gn,gna->na", q_g[..., i] * q_g[..., k], term))
        slope = _d_magnetic_form_factor(a.ion, stol, a.g)
        # ∂own at a change of s through f and biso: own/f would divide by a node of f
        per_f = np.einsum("n,gn,gna->na", np.full(n_rows, a.occupancy * P_MAGNETIC_FM),
                          phase, image)
        d_own_ds = slope[:, None] * per_f
        if a.biso is not None:
            d_own_ds = d_own_ds - 2.0 * a.biso * stol[:, None] * own
        kept.append((a, keep, m_g, q_g, ustar, term, weight, amplitude, d_own_ds))

    f = total @ basis.T
    f_perp = perpendicular(f)
    grads = None
    if derivatives:
        blocks = [perpendicular(c @ basis.T) for c in columns]

        def add_metric(name: str, d_total, d_q_cart, d_basis=None) -> None:
            """∂F⊥ where Q̂ moves too: P·∂F − ∂Q̂(Q̂·F) − Q̂(∂Q̂·F)."""
            d_f = d_total @ basis.T
            if d_basis is not None:
                d_f = d_f + total @ d_basis.T
            d_hat = perpendicular(d_q_cart) / inv_d[:, None]
            labels.append(name)
            blocks.append(perpendicular(d_f)
                          - d_hat * np.einsum("nc,nc->n", q_hat, f)[:, None]
                          - q_hat * np.einsum("nc,nc->n", d_hat, f)[:, None])

        for i, free in enumerate(group.q.free):
            line = np.array([float(x) for x in free])
            d_q_cart = np.outer(m, line) @ np.linalg.inv(basis)
            ds = 0.5 * np.einsum("nc,nc->n", q_hat, d_q_cart)
            d_total = np.zeros_like(total)
            for _, _, m_g, q_g, ustar, term, _, _, d_own_ds in kept:
                d_total += ds[:, None] * d_own_ds
                if ustar is not None:
                    log = -4.0 * math.pi ** 2 * m_g * (q_g @ ustar @ line)
                    d_total += np.einsum("gn,gna->na", log, term)
            add_metric(f"lambdas.{i}", d_total, d_q_cart)
        d_gstar, d_ln_astar = _reciprocal_slopes(cell)
        for p, d_basis in enumerate(_d_cartesian_basis(d_gstar, basis)):
            d_q_cart = -q_cart @ d_basis @ np.linalg.inv(basis)
            ds = 0.5 * np.einsum("nc,nc->n", q_hat, d_q_cart)
            d_total = np.zeros_like(total)
            for a, keep, _, q_g, _, term, weight, amplitude, d_own_ds in kept:
                d_total += ds[:, None] * d_own_ds
                if a.u6 is not None:
                    # U*_ij = a*_i a*_j U_ij
                    ln = d_ln_astar[p]
                    d_ustar = (np.asarray(ustar_from_ucif(a.u6, astar))
                               * (ln[:, None] + ln[None, :]))
                    log = -2.0 * math.pi ** 2 * np.einsum(
                        "gni,ij,gnj->gn", q_g, d_ustar, q_g)
                    d_total += np.einsum("gn,gna->na", log, term)
                if p < 3:
                    # a contravariant component is the one given over the axis length
                    d_total -= np.einsum("gn,ga,gn->na", weight, axial[keep][:, :, p],
                                         amplitude[..., p]) / lengths[p] ** 2
            add_metric(f"cell.{_CELL[p]}", d_total, d_q_cart, d_basis)
        grads = ModulatedMagneticDerivatives(tuple(labels), np.array(blocks))

    return ModulatedMagneticStructureFactors(
        hklm=rows.astype(np.int64), q=tuple(float(x) for x in qv), d=1.0 / inv_d,
        f=f, f_perpendicular=f_perp, multiplicity=tuple(len(k) for k in orbits),
        images=tuple(tuple(int(g) for g in k) for k in orbits),
        form_factors=tuple(names), derivatives=grads)


def _satellite_amplitude(wave: MomentWave, sign: np.ndarray) -> np.ndarray:
    """M̂(±k) = (C ± i·S)/2 for each sign, Petříček 2010 eq. (11)."""
    return 0.5 * (np.array(wave.cos) + 1j * sign[:, None] * np.array(wave.sin))
