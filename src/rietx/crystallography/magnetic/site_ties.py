"""What a declared magnetic space group makes of the atoms a phase lists.

A magnetic space group is a symmetry of the whole structure: its operations map
the nuclear structure onto itself, with time reversal acting on the moments
alone.  ``Phase.space_group`` can state less than that.  A supercell built for
k ≠ 0 lists the atoms an anti-translation relates as separate atoms, because
the nuclear group of the child cell has no such translation, and a nuclear
group written as the magnetic group's unprimed operations drops every primed
one.  Refined apart, such atoms leave the group the phase declares (issue
#1081), and the next ``Refinement`` refuses the result.

This module is the one derivation of what the group requires (WP-1327).  The
operations that act on the nuclear structure are the phase's own together with
the magnetic ones less their time reversal.  From that combined group:

* a site's freedom is what its stabiliser **in the combined group** leaves, for
  its position and its U^ij;
* two listed atoms in one orbit of it are one atom, and the second (its
  **copy**) takes the first one's occupancy and displacement parameters, its
  displacement through the rotation R that relates them (d′ = R·d,
  U′ = R·U·Rᵀ) and its moment through the axial law
  m′ = ε·det(R)·R·m (Gallego, Tasci, de la Flor, Perez-Mato & Aroyo, 2012,
  *J. Appl. Cryst.* **45**, 1236, eq. (3), p. 1239).

**Every tie is the identity.**  The copy's basis is its source's carried by the
operation, for the moment frame as for the coordinates, so the copy's degrees
of freedom are its source's numbers.  In a basis of its own a copy's moment
angles are not even affine in its source's once the operation turns the frame's
polar axis (``moments``), which is why the ties of an anti-translation alone
could be written that way and the rest could not.

``ParameterTable`` applies it at every build, so a single, joint or series fit
holds it and nothing has to be declared.  Where the combined group is the
phase's own nuclear group, which is every phase stated in the magnetic group's
own asymmetric unit, :func:`magnetic_site_ties` returns ``None`` and nothing
changes.
"""

from __future__ import annotations

import functools
import math
from dataclasses import dataclass, field
from fractions import Fraction

import gemmi
import numpy as np

from ..symmetry import (
    SITE_TOL,
    OperatorGroup,
    _op_arrays,
    _snapped_stabilizer,
    resolve_group,
)
from .moments import moment_frame
from .scattering import INVARIANCE_POS_TOL

__all__ = [
    "MagneticSiteTies",
    "SiteCopy",
    "amplitude_relations",
    "carried_tensor",
    "magnetic_site_ties",
    "moment_frames",
]

#: More distinct rotation parts than any lattice in three dimensions admits
#: (the order of m-3m).  Two groups that share no metric generate an unbounded
#: set, and this is where the closure stops: such a pair is no symmetry of one
#: structure, which ``check_group_is_structure_symmetry`` refuses by name.
_MAX_ROTATIONS = 48

#: Below this, relative to a mode's largest displacement, a relation between
#: amplitudes is rounding: the vectors are stored in float64 and the check the
#: table makes of one against its site symmetry is ``DISTORTION_SITE_TOL``.
_AMPLITUDE_TOL = 1e-6


@dataclass(frozen=True)
class SiteCopy:
    """An atom that is another atom's image: ``source``'s index, and how it follows."""

    source: int
    #: R of the operation that carries the source here, acting on fractional
    #: displacements: d′ = R·d
    rotation: np.ndarray
    #: ε·det(R)·R of the **magnetic** operation that does, acting on
    #: crystal-axis moment components, or ``None`` where either atom has no
    #: moment
    axial: np.ndarray | None = None


@dataclass(frozen=True)
class MagneticSiteTies:
    """What the combined group requires of one phase's listed atoms."""

    #: copy's atom index → :class:`SiteCopy`; a source is never itself a copy
    copies: dict[int, SiteCopy]
    #: atom index → the rotation parts of its stabiliser in the combined group
    stabilizers: dict[int, list[np.ndarray]]
    #: the combined group's distinct rotation parts, as a group with no
    #: translation: what the cell's metric has to be invariant under
    point_group: OperatorGroup
    #: whether ``point_group`` has rotations the phase's nuclear group has not
    lowers_cell: bool
    #: the combined operations as arrays, for a caller with positions of its own
    rotations: np.ndarray = field(repr=False)
    translations: np.ndarray = field(repr=False)


def _wrapped(d: np.ndarray) -> np.ndarray:
    return np.abs(d - np.round(d))


@functools.lru_cache(maxsize=256)
def _combined(space_group: str, operations: tuple[str, ...] | None,
              magnetic: tuple[tuple[str, ...], tuple[str, ...]]
              ) -> tuple[np.ndarray, np.ndarray, bool] | None:
    """The combined group's ``(R, t)`` and whether it adds a rotation.

    ``None`` where the magnetic operations add nothing to the nuclear group, or
    where the two generate no crystallographic group.  Exact: translations are
    integers over one common denominator, so closure is a set test.
    """
    from .operators import MagneticGroup

    group = MagneticGroup.from_xyz(*magnetic)
    sg = resolve_group(space_group, operations)
    unit = gemmi.Op.DEN
    nuclear = [(np.rint(r).astype(np.int64),
                [Fraction(int(round(v * unit)), unit) for v in t])
               for r, t in map(_op_arrays, sg.operations())]
    primed = [(op.matrix, [Fraction(v) for v in op.translation])
              for op in group.all_operations()]
    den = math.lcm(unit, *(v.denominator for _, t in primed for v in t))

    def key(r, t):
        return (tuple(int(v) for v in np.asarray(r).ravel()),
                tuple(int(v * den) % den for v in t))

    base = {key(r, t) for r, t in nuclear}
    extra = {key(r, t) for r, t in primed} - base
    if not extra:
        return None
    ops = base | extra
    generators = [(np.array(r).reshape(3, 3), np.array(t)) for r, t in sorted(extra)]
    generators += [(np.array(r).reshape(3, 3), np.array(t)) for r, t in sorted(base)]
    fresh = ops
    while fresh:
        rot = np.array([r for r, _ in fresh], dtype=np.int64).reshape(-1, 3, 3)
        tran = np.array([t for _, t in fresh], dtype=np.int64)
        found: set = set()
        for gr, gt in generators:
            r = (gr @ rot).reshape(-1, 9)
            t = (tran @ gr.T + gt) % den
            found.update(zip(map(tuple, r.tolist()), map(tuple, t.tolist()), strict=True))
        fresh = found - ops
        ops |= fresh
        if len({r for r, _ in ops}) > _MAX_ROTATIONS:
            return None
    ordered = sorted(ops)
    return (np.array([r for r, _ in ordered], dtype=np.float64).reshape(-1, 3, 3),
            np.array([t for _, t in ordered], dtype=np.float64) / den,
            {r for r, _ in ops} != {r for r, _ in base})


def _point_group(rotations: np.ndarray) -> OperatorGroup:
    distinct = np.unique(np.rint(rotations).astype(np.int64).reshape(-1, 9), axis=0)
    rows = []
    for r in distinct.reshape(-1, 3, 3):
        parts = []
        for row in r:
            text = "".join(f"{'+' if c > 0 else '-'}{'' if abs(c) == 1 else abs(int(c))}{axis}"
                           for c, axis in zip(row, "xyz", strict=True) if c)
            parts.append(text.lstrip("+"))
        rows.append(",".join(parts))
    return OperatorGroup(label="the declared magnetic group's lattice", xyz=tuple(rows))


def magnetic_site_ties(phase) -> MagneticSiteTies | None:
    """What ``phase.magnetic_symmetry`` requires of the atoms ``phase`` lists.

    ``None`` where the phase declares no magnetic group, or where the group
    adds nothing to the nuclear one.  An atom a distortion mode moves is
    matched at its base position, which has the group's symmetry whatever the
    amplitudes are.

    A copy is matched on position and **species**: two species sharing a site
    have both their copies at one position.  Two rows of one species sharing a
    site are told apart by occupancy and Biso.  A phase with moments has been
    through ``check_group_is_structure_symmetry``, so its group is a symmetry
    of it.  One without is not checked there, nothing in the forward model
    reads its group, and a group that is no symmetry of it gives ``None`` here.
    """
    if phase.magnetic_symmetry is None or not phase.atoms:
        return None
    ms = phase.magnetic_symmetry
    ops = phase.symmetry_operations
    combined = _combined(phase.space_group,
                         None if ops is None else tuple(str(s) for s in ops),
                         (tuple(ms.operations), tuple(ms.centerings)))
    if combined is None:
        return None
    rot, tran, lowers_cell = combined
    at = np.array([(a.x.value, a.y.value, a.z.value) for a in phase.atoms],
                  dtype=np.float64)
    modes = phase.distortion_modes
    if modes is not None:
        for j in range(len(at)):
            if any(any(v != 0.0 for v in mode.vectors[j]) for mode in modes.modes):
                at[j] = modes.base[j]
    # which rows could be each other's copy: one species, and not one position
    species = np.array([a.species for a in phase.atoms])
    apart = np.array([_wrapped(at - x).max(axis=1) > SITE_TOL for x in at])
    alike = species[:, None] == species[None, :]
    magnetic_ops = None
    copies: dict[int, SiteCopy] = {}
    stabilizers: dict[int, list[np.ndarray]] = {}
    for j, atom in enumerate(phase.atoms):
        fixed = _snapped_stabilizer(rot, tran, at[j], SITE_TOL)[2]
        stabilizers[j] = [np.rint(rot[i]).astype(np.int64) for i in fixed]
        if j in copies:
            continue
        later = [int(n) for n in np.flatnonzero(alike[j] & apart[j])
                 if n > j and n not in copies]
        if not later:
            continue
        # (operation, candidate): how far each image of j is from each of them
        offsets = _wrapped((rot @ at[j] + tran)[:, None] - at[later]).max(axis=2)
        for n, off in zip(later, offsets.T, strict=True):
            if off.min() > INVARIANCE_POS_TOL:
                continue
            other = phase.atoms[n]
            # rows of one species sharing the copy's site: the occupancy and
            # Biso say which is this atom's, and one row a site is all it has
            sharing = [int(m) for m in np.flatnonzero(alike[n] & ~apart[n]) if m != n]
            if sharing and (not _same_scalars(atom, other)
                            or any(copies[m].source == j for m in sharing if m in copies)):
                continue
            # several operations reach a special position, and they agree on
            # every displacement the site allows: a plain translation where
            # there is one, so the copy keeps the basis it would have alone,
            # and else the first in the group's sorted order
            reach = np.flatnonzero(off <= off.min() + 1e-9)
            best = next((i for i in reach if np.array_equal(rot[i], np.eye(3))), reach[0])
            axial = None
            if atom.moment is not None and other.moment is not None:
                if magnetic_ops is None:
                    magnetic_ops = ms.group().all_operations()
                axial = _axial_between(magnetic_ops, at[j], at[n])
            copies[n] = SiteCopy(j, np.rint(rot[best]).astype(np.int64), axial)
    if (not any(a.moment is not None for a in phase.atoms)
            and not _holds_on(phase, at, rot, stabilizers, copies)):
        return None
    return MagneticSiteTies(copies=copies, stabilizers=stabilizers,
                            point_group=_point_group(rot), lowers_cell=lowers_cell,
                            rotations=rot, translations=tran)


def _same_scalars(a, b) -> bool:
    """Equal occupancy and Biso, to the tolerance the group check asks them of
    a phase with moments (``scattering.group_symmetry_violations``)."""
    return (abs(a.occ.value - b.occ.value) <= 1e-4
            and abs(a.biso.value - b.biso.value) <= 1e-4)


def _axial_between(operations, source, target) -> np.ndarray | None:
    """ε·det(R)·R of a magnetic operation carrying ``source`` to ``target``.

    Any will do: two that reach one site differ by the source's magnetic
    stabiliser, which leaves every moment the site allows alone.
    """
    off = [float(_wrapped(op.act_on_site(source) - target).max()) for op in operations]
    if min(off) > INVARIANCE_POS_TOL:
        return None
    return next(op.moment_matrix() for op, d in zip(operations, off, strict=True)
                if d <= min(off) + 1e-9)


def _holds_on(phase, at, rot, stabilizers, copies) -> bool:
    """Whether the combined group is a symmetry of a phase without moments.

    Orbit counting: the images of a source under the combined group number
    |G|/|G_x|, and they are atoms of the phase exactly when the nuclear orbits
    of the source and its copies add up to that.  Equal occupancy and Biso are
    asked too.
    """
    from ..symmetry import site_orbit

    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    listed = [site_orbit(sg, x).multiplicity for x in at]
    for j, atom in enumerate(phase.atoms):
        if j in copies:
            continue
        mine = [n for n, c in copies.items() if c.source == j]
        if sum(listed[n] for n in (j, *mine)) * len(stabilizers[j]) != len(rot):
            return False
        for n in mine:
            other = phase.atoms[n]
            if (not _same_scalars(atom, other)
                    or (other.aniso is None) != (atom.aniso is None)):
                return False
    return True


def carried_tensor(rotation, u) -> np.ndarray:
    """R·U·Rᵀ on the six U^ij, in :data:`~..adp.U_NAMES` order.

    The action :func:`~..wyckoff.adp_basis` solves for the fixed points of, so
    a pattern carried by it is a pattern of the image's own site.
    """
    r = np.asarray(rotation, dtype=np.float64)
    u11, u22, u33, u12, u13, u23 = (float(v) for v in u)
    full = np.array([[u11, u12, u13], [u12, u22, u23], [u13, u23, u33]])
    m = r @ full @ r.T
    return np.array([m[0, 0], m[1, 1], m[2, 2], m[0, 1], m[0, 2], m[1, 2]])


def amplitude_relations(phase, ties: MagneticSiteTies
                        ) -> tuple[dict[int, dict[int, float]], frozenset[int]]:
    """The mode amplitudes the magnetic group fixes: ``(followers, forbidden)``.

    The displacement field u(j) = Σ_ν A_ν·v_ν(j) has the combined group's
    symmetry when u(j) = R·u(j) for every R of the site's stabiliser and
    u(n) = R·u(j) for every copy n of j.  Both are linear in the amplitudes, so
    what the group leaves is a null space.  ``followers`` maps an amplitude's
    index to ``{index: coefficient}`` over the amplitudes that stay free, and
    ``forbidden`` holds the ones the group requires to be zero.
    """
    modes = phase.distortion_modes.modes
    v = np.array([mode.vectors for mode in modes], dtype=np.float64)    # (m, atoms, 3)
    rows: list[np.ndarray] = []
    for j, stabilizer in ties.stabilizers.items():
        if j not in ties.copies:
            rows += [(v[:, j] @ np.asarray(r, dtype=np.float64).T - v[:, j]).T
                     for r in stabilizer]
    rows += [(v[:, n] - v[:, c.source] @ np.asarray(c.rotation, dtype=np.float64).T).T
             for n, c in ties.copies.items()]
    # each amplitude's column in units of its own field, so one tolerance reads
    # a mode of a light atom and one of a whole layer alike
    size = np.abs(v).max(axis=(1, 2))
    size[size == 0.0] = 1.0
    m = np.concatenate(rows) / size
    pivots: list[int] = []
    r = 0
    # Gauss-Jordan from the last amplitude, so what stays free is the first of
    # each related set, as a copy's source is the first atom of its orbit
    for c in range(m.shape[1] - 1, -1, -1):
        if r == len(m):
            break
        k = r + int(np.argmax(np.abs(m[r:, c])))
        if abs(m[k, c]) <= _AMPLITUDE_TOL:
            continue
        m[[r, k]] = m[[k, r]]
        m[r] /= m[r, c]
        others = np.arange(len(m)) != r
        m[others] -= np.outer(m[others, c], m[r])
        pivots.append(c)
        r += 1
    followers: dict[int, dict[int, float]] = {}
    forbidden: set[int] = set()
    for row, c in zip(m, pivots, strict=False):
        terms = {i: float(-row[i] * size[i] / size[c])
                 for i in range(m.shape[1]) if i != c and abs(row[i]) > _AMPLITUDE_TOL}
        if terms:
            followers[c] = terms
        else:
            forbidden.add(c)
    return followers, frozenset(forbidden)


def moment_frames(phase, ties: MagneticSiteTies | None = None, *, cell=None
                  ) -> dict[int, np.ndarray]:
    """The frame each moment-carrying atom's DOFs are read in, by atom index.

    A source's is :func:`~.moments.moment_frame` of its allowed subspace, and a
    copy's is its source's carried by the operation that relates them, so a
    copy's DOFs are its source's.  The one authority: the parameter table, the
    compiled model and a writer that spells a moment over its DOFs all build
    their frames here.  ``ties`` spares a caller that has them the derivation.
    """
    if phase.magnetic_symmetry is None:
        return {}
    if ties is None:
        ties = magnetic_site_ties(phase)
    if cell is None:
        cell = phase.cell.lengths_angles()
    group = phase.magnetic_symmetry.group()
    copies = {} if ties is None else ties.copies
    frames: dict[int, np.ndarray] = {}
    # a source precedes its copies in atom order
    for j, atom in enumerate(phase.atoms):
        if atom.moment is None:
            continue
        copy = copies.get(j)
        if copy is not None and copy.axial is not None:
            frames[j] = frames[copy.source] @ np.asarray(copy.axial, dtype=np.float64).T
        else:
            frames[j] = moment_frame(group.allowed_moment_basis(
                (atom.x.value, atom.y.value, atom.z.value)), cell)
    return frames
