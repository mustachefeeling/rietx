"""Building rigid bodies: from placed atoms, or a template placed as new atoms.

The schema is ``schemas.structure.RigidBody`` and the refinement map is
``params.bodies.RigidBodyBlock`` (WP-1805); this module is the caller's side:

* :func:`body_from_atoms` — a body over atoms a phase already holds, its
  template their Cartesian positions about their centroid, so declaring it
  moves nothing (the table decodes them back to < 1e-12);
* :func:`add_body` — a template (a ``Fragment`` from ``fragments.from_zmatrix``,
  or Cartesian points) placed at an origin and orientation as **new** atoms;
* :func:`zmatrix_body_from_atoms` — a body over placed atoms whose template is
  a Z-matrix along a declared spanning tree, so its bond lengths, angles and
  dihedrals refine (WP-1814);
* :func:`place_body_atoms` — rewrite every body atom from its body, after a
  caller moved a body's origin or orientation by hand;
* :func:`body_fractional` — where a body puts its atoms, without a table;
* :func:`site_alignments` — every orientation a special position allows a
  template, for a search that must start from each (WP-2342).

All use the one map the table uses, x_i = o + M⁻¹·R·T_i, with M the
closed-form frame of ``params.derived``.

**A body on a special position** (WP-1807) lists one atom per image under its
origin's site symmetry G_o; the space group places the rest, as it does for
any atom.  :func:`body_from_atoms` takes the origin it is given
(``origin=``, an atom label or a point) so that the origin can sit on the
element the atoms share, and :func:`add_body`, the one caller that sees the
whole fragment, checks it maps onto itself under G_o and keeps the first atom
of each image set.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..schemas.common import Parameter
from ..schemas.structure import (
    Atom,
    BodyOrigin,
    BodyTorsion,
    Phase,
    RigidBody,
    ZLine,
    zmatrix_template,
)
from . import rotation


def _frames(cell):
    from ..params.derived import cartesian_frame, fractional_frame
    return (np.asarray(cartesian_frame(tuple(cell)), dtype=np.float64),
            np.asarray(fractional_frame(tuple(cell)), dtype=np.float64))


def _points(body: RigidBody) -> np.ndarray:
    """The body-frame points the map places: the template after its torsions."""
    from ..params.bodies import apply_torsions

    pts = np.asarray(body.template, dtype=np.float64)
    if not body.torsions:
        return pts
    member = {label: i for i, label in enumerate(body.atoms)}
    return apply_torsions(
        pts, [(member[t.axis[0]], member[t.axis[1]], [member[m] for m in t.moves])
              for t in body.torsions], [t.angle for t in body.torsions])


def body_fractional(body: RigidBody, cell) -> np.ndarray:
    """Fractional coordinates (n, 3) of ``body``'s atoms at its record."""
    _, minv = _frames(cell)
    r = np.asarray(rotation.matrix_from_quaternion(np.array(body.orientation)))
    return np.asarray(body.origin.values()) + _points(body) @ (minv @ r).T


def body_from_atoms(phase: Phase, labels: Sequence[str], name: str, *,
                    rotation_vary: bool | None = None, origin_vary: bool | None = None,
                    origin: str | Sequence[float] | None = None) -> RigidBody:
    """A body over atoms ``phase`` already holds, placed where they are.

    The template is the atoms' Cartesian coordinates about the origin (Å), the
    orientation the identity: so the body reproduces the atoms exactly and
    refining it moves them as one.  ``origin`` is the label of an atom of the
    phase, a fractional point, or ``None`` for the atoms' centroid.  The atoms
    are taken as stored — each at its listed position, never a symmetry image
    — so a molecule split across the asymmetric unit must be listed whole
    first, unless the body sits on a special position: then list one atom per
    image under the origin's site symmetry and put the origin on the element
    they share (PbSO₄'s SO₄ on the Pnma mirror: S, O1, O2, O3 with
    ``origin="S"``), which the table refines with only the turns that site
    allows (WP-1807).
    """
    by_label = {a.label: a for a in phase.atoms}
    missing = [lab for lab in labels if lab not in by_label]
    if isinstance(origin, str) and origin not in by_label:
        missing.append(origin)
    if missing:
        raise ValueError(f"phase {phase.name!r} has no atom(s) {missing}")
    cell = phase.cell.lengths_angles()
    m, _ = _frames(cell)
    frac = np.array([[by_label[lab].x.value, by_label[lab].y.value,
                      by_label[lab].z.value] for lab in labels])
    if origin is None:
        centre = frac.mean(axis=0)
    elif isinstance(origin, str):
        a = by_label[origin]
        centre = np.array([a.x.value, a.y.value, a.z.value], dtype=np.float64)
    else:
        centre = np.asarray(origin, dtype=np.float64).reshape(3)
    template = (frac - centre) @ m.T
    return RigidBody(
        name=name, atoms=list(labels),
        template=[tuple(float(v) for v in t) for t in template],
        origin=BodyOrigin(**{c: Parameter(value=float(v), vary=origin_vary)
                             for c, v in zip("xyz", centre, strict=True)}),
        rotation_vary=rotation_vary)


def _internals(a, b, c, d) -> tuple[float, float, float]:
    """(r, angle, dihedral) that place ``a`` from ``b``, ``c``, ``d`` (Cartesian Å).

    The inverse of ``fragments._place``: with û = (b − c)/|b − c| and p̂ the
    unit part of d − c perpendicular to û, w = a − b has angle
    atan2(|w⊥|, −w·û) and dihedral atan2(w⊥·(û × p̂), w⊥·p̂), so placing from
    them returns ``a`` to rounding whatever the frame.  ``d`` is ``None`` for
    line 2, which ``zmatrix_points`` places in its reference half-plane.  An
    ``a`` on the line b–c (|w⊥| ≤ ``COLLINEAR_TOL``·|w|) reads exactly 0° or
    180° with a dihedral of 0, whatever the line's direction.
    """
    from .fragments import COLLINEAR_TOL

    w = a - b
    r = float(np.linalg.norm(w))
    u = (b - c) / np.linalg.norm(b - c)
    along = float(w @ u)
    perp = w - along * u
    if float(np.linalg.norm(perp)) <= COLLINEAR_TOL * r:
        # a on the line b–c (to ``COLLINEAR_TOL``, the dihedral's own test):
        # exactly 0° or 180°, which ``zmatrix_points`` reads as on the line,
        # in any direction; its dihedral then moves nothing and reads 0.  The
        # rounding of a linear group not laid along a Cartesian axis would
        # otherwise leave 180° − ε, and a later line over the collinear
        # triple is refused (#1665)
        return r, (0.0 if along < 0.0 else 180.0), 0.0
    angle = float(np.degrees(np.arctan2(np.linalg.norm(perp), -along)))
    if d is None:
        return r, angle, 0.0
    p = d - c
    full = float(np.linalg.norm(p))
    p = p - (p @ u) * u
    norm = float(np.linalg.norm(p))
    if norm <= COLLINEAR_TOL * full:
        # d on the line b–c (to ``COLLINEAR_TOL``): the reference half-plane is undefined, and so is
        # the dihedral; 0 matches ``zmatrix_points`` on an angle of 0° or 180°
        return r, angle, 0.0
    p = p / norm
    dihedral = float(np.degrees(np.arctan2(perp @ np.cross(u, p), perp @ p)))
    return r, angle, dihedral


def zmatrix_body_from_atoms(phase: Phase, labels: Sequence[str], name: str, *,
                            tree: Sequence[tuple[str, str]],
                            origin: str | None = None) -> RigidBody:
    """A Z-matrix body over atoms ``phase`` already holds, placed where they are (WP-1814).

    ``tree`` declares the spanning tree the Z-matrix follows, as bonds (pairs
    of labels) joining every atom of ``labels`` exactly once: it is never
    perceived from distances, since which bonds a ring's tree leaves out
    decides what a refined internal moves (a free tree bond in a ring moves
    the closure bond too).  The Z-matrix is rooted at ``origin`` (an atom of
    ``labels``) or at ``labels[0]``, and lists the atoms breadth-first from
    there, which is the body's atom order: each atom is placed from its tree
    parent (b), b's parent or an earlier neighbour (c), and the first earlier
    atom that makes b, c, d non-collinear (d).  Its internals are read off
    the atoms, each left to the plan (``vary=None``, WP-2341).

    c₀ is the Z-frame centroid with ``origin=None``, and the body's origin
    the atoms' centroid; with ``origin`` it is that atom, which sits at the
    Z-matrix's line 0, so no internal moves it.  R₀ is the proper rotation
    taking Z(ζ₀) − c₀ onto the atoms (Kabsch 1976, *Acta Cryst.* A32, 922).
    A molecule with a collinear stretch that no earlier atom opens is refused
    by the Z-matrix (place it from a dummy, by writing the lines by hand), and
    so is a b, c, d so nearly collinear that its line does not put the atom back
    (``fragments.check_placement``).
    """
    by_label = {a.label: a for a in phase.atoms}
    labels = list(dict.fromkeys(labels))
    missing = [lab for lab in labels if lab not in by_label]
    if missing:
        raise ValueError(f"phase {phase.name!r} has no atom(s) {missing}")
    root = labels[0] if origin is None else origin
    if root not in labels:
        raise ValueError(f"zmatrix_body_from_atoms {name!r}: origin {root!r} is not in labels")
    neigh: dict[str, list[str]] = {lab: [] for lab in labels}
    for pair in tree:
        i, j = pair
        if i not in neigh or j not in neigh or i == j:
            raise ValueError(f"zmatrix_body_from_atoms {name!r}: tree bond {tuple(pair)} "
                             "must join two different atoms of labels")
        neigh[i].append(j)
        neigh[j].append(i)
    order, parent = [root], {root: None}
    for lab in order:
        for nb in neigh[lab]:
            if nb not in parent:
                parent[nb] = lab
                order.append(nb)
    if len(tree) != len(labels) - 1 or len(order) != len(labels):
        raise ValueError(
            f"zmatrix_body_from_atoms {name!r}: the tree's {len(tree)} bonds must "
            f"join all {len(labels)} atoms without a cycle (a spanning tree has "
            f"{len(labels) - 1}); it reaches {len(order)}")
    m, _ = _frames(phase.cell.lengths_angles())
    xyz = {lab: m @ np.array([by_label[lab].x.value, by_label[lab].y.value,
                              by_label[lab].z.value]) for lab in order}
    line = {lab: i for i, lab in enumerate(order)}
    from .fragments import COLLINEAR_TOL, _collinear_sine, check_placement, proper_rotation

    zm = []
    for i, lab in enumerate(order):
        if i == 0:
            zm.append(ZLine(atom=lab))
            continue
        b = parent[lab]
        if i == 1:
            r = float(np.linalg.norm(xyz[lab] - xyz[b]))
            zm.append(ZLine(atom=lab, b=0, r=Parameter(value=r)))
            continue
        earlier = order[:i]
        c = parent[b] if parent[b] is not None else next(
            x for x in earlier if x != b)
        if i == 2:
            r, angle, _ = _internals(xyz[lab], xyz[b], xyz[c], None)
            zm.append(ZLine(atom=lab, b=line[b], c=line[c], r=Parameter(value=r),
                            angle=Parameter(value=angle)))
            continue
        pool = [x for x in (parent[c], *neigh[b], *earlier)
                if x is not None and x in line and line[x] < i and x not in (b, c)]
        d = next((x for x in pool if _collinear_sine(xyz[b], xyz[c], xyz[x])
                  >= COLLINEAR_TOL), pool[0])
        r, angle, dihedral = _internals(xyz[lab], xyz[b], xyz[c], xyz[d])
        zm.append(ZLine(atom=lab, b=line[b], c=line[c], d=line[d],
                        r=Parameter(value=r), angle=Parameter(value=angle),
                        dihedral=Parameter(value=dihedral)))
    z = np.asarray(zmatrix_template(zm, (0.0, 0.0, 0.0)), dtype=np.float64)
    x = np.array([xyz[lab] for lab in order])
    check_placement(x, z, [ln.refs() for ln in zm], order,
                    who=f"zmatrix_body_from_atoms {name!r}",
                    advice="list the bond to an atom off that line earlier in the "
                           "tree, or write the lines by hand with a dummy")
    c0 = z.mean(axis=0) if origin is None else z[0]
    centre = x.mean(axis=0) if origin is None else x[0]
    rot = proper_rotation(z - c0, x - centre)
    q = rotation.canonical_quaternion(rotation.quaternion_from_matrix(rot))
    frac_centre = np.linalg.solve(m, centre)
    return RigidBody(
        name=name, atoms=list(order),
        template=[tuple(float(v) for v in t) for t in z - c0],
        origin=BodyOrigin(**{c: Parameter(value=float(v))
                             for c, v in zip("xyz", frac_centre, strict=True)}),
        orientation=tuple(float(v) for v in np.asarray(q)),
        zmatrix=zm, zmatrix_origin=tuple(float(v) for v in c0))


def add_body(phase: Phase, name: str, labels: Sequence[str],
             species: Sequence[str], template, origin, *,
             orientation=(1.0, 0.0, 0.0, 0.0), biso: float = 1.0,
             occ: float = 1.0, centre: bool = True, rotation_vary: bool | None = None,
             origin_vary: bool | None = None, torsions: Sequence[BodyTorsion] = (),
             zmatrix: Sequence[ZLine] | None = None) -> Phase:
    """A copy of ``phase`` with a body's atoms appended and the body declared.

    ``template`` is (n, 3) Cartesian Å, or a ``fragments.Fragment`` (its
    ``xyz``); with ``centre`` it is shifted to its centroid first, so ``origin``
    (fractional) is where the body's centroid goes.

    **With ``zmatrix``** (WP-1814; ``template=None``) the template is the
    Z-matrix's, Z(ζ) − c₀, and its internals refine: each line's ``atom`` is
    the label in ``labels`` (``None`` for a dummy).  c₀
    (``RigidBody.zmatrix_origin``) is frozen here: the Z-frame centroid of the
    atoms with ``centre``, the Z-matrix's own origin (line 0) without.  On a special position the
    centroid is first projected onto the site's fixed space, so the shift
    commutes with the site operations and a template typed to three decimals
    keeps the miss ``RIGID_BODY_INVARIANCE_TOL`` bounds.  ``orientation`` is a unit
    quaternion (w, x, y, z), stored canonical.  ``torsions`` (WP-1808) are
    declared on the body and applied before the pose.  The new atoms take
    ``biso`` and ``occ`` and are written at the positions the body gives them.

    **With ``origin`` on a special position** (WP-1807) the whole template must
    map onto itself under the origin's site symmetry G_o: each point's image
    lands on a same-species point within ``RIGID_BODY_INVARIANCE_TOL``, or the
    call refuses ``RIGID_BODY_NOT_INVARIANT`` naming the first point that
    misses.  It then keeps the first listed point of each image set — the
    space group places the others — and warns naming the labels it dropped.
    A Z-matrix keeps a dropped atom's line as a dummy, placed where the image
    is at declaration and still a reference for later lines; a free internal
    that would part it from the image is refused at stage start
    (:func:`zmatrix_image_standins`).
    """
    c0 = np.zeros(3)
    if zmatrix is not None:
        if template is not None:
            raise ValueError(f"add_body {name!r}: pass template=None with zmatrix; "
                             "the Z-matrix is the template")
        zmatrix = [ZLine.model_validate(z) for z in zmatrix]
        pts = np.asarray(zmatrix_template(zmatrix, (0.0, 0.0, 0.0)), dtype=np.float64)
    else:
        pts = np.asarray(getattr(template, "xyz", template), dtype=np.float64)
    if pts.shape != (len(labels), 3) or len(species) != len(labels):
        raise ValueError(
            f"add_body {name!r}: {len(labels)} labels, {len(species)} species "
            f"and a template of shape {pts.shape} do not agree")
    if centre:
        c0 = _site_fixed_part(phase, origin, pts.mean(axis=0))
        pts = pts - c0
    q = rotation.canonical_quaternion(np.asarray(orientation, dtype=np.float64)
                                      / np.linalg.norm(orientation))
    body = RigidBody(
        name=name, atoms=list(labels),
        template=[tuple(float(v) for v in t) for t in pts],
        origin=BodyOrigin(**{c: Parameter(value=float(v), vary=origin_vary)
                             for c, v in zip("xyz", origin, strict=True)}),
        orientation=tuple(float(v) for v in np.asarray(q)),
        rotation_vary=rotation_vary, torsions=list(torsions),
        zmatrix=list(zmatrix or []),
        zmatrix_origin=tuple(float(v) for v in c0) if zmatrix else (0.0, 0.0, 0.0))
    frac = body_fractional(body, phase.cell.lengths_angles())
    keep = _site_representatives(phase, name, labels, species, body, frac)
    if len(keep) < len(labels):
        dropped = [lab for k, lab in enumerate(labels) if k not in keep]
        warnings.warn(
            f"add_body {name!r}: its origin is on a special position, so the "
            f"space group places {dropped} as images of the atoms kept; the "
            f"body lists {len(keep)} of the template's {len(labels)} points",
            UserWarning, stacklevel=2)
        for t in torsions:
            named = {*t.axis, *t.moves} & set(dropped)
            if named:
                raise ValueError(
                    f"add_body {name!r}: its torsion {t.name!r} names "
                    f"{sorted(named)[0]!r}, which the space group places as an "
                    "image of an atom kept; a twist of one image is not a twist "
                    "of its set — name the kept atom in the torsion instead")
        labels = [labels[k] for k in keep]
        species = [species[k] for k in keep]
        frac = frac[keep]
        # a Z-matrix keeps every line: a dropped atom's line becomes a dummy,
        # placed where the image is at declaration and still a reference for
        # later lines.  Nothing ties it to the image after that: a free
        # internal that would part the two is refused at stage start
        # (zmatrix_image_standins, ``ParameterTable.refuse_free_internals``)
        lines = [z.model_copy(update={"atom": z.atom if z.atom in labels else None})
                 for z in body.zmatrix]
        body = RigidBody.model_validate({
            **body.model_dump(), "atoms": list(labels),
            "template": [body.template[k] for k in keep],
            "zmatrix": [z.model_dump() for z in lines]})
    atoms = list(phase.atoms) + [
        Atom(label=lab, species=sp, x=Parameter(value=float(f[0])),
             y=Parameter(value=float(f[1])), z=Parameter(value=float(f[2])),
             occ=Parameter(value=occ), biso=Parameter(value=biso))
        for lab, sp, f in zip(labels, species, frac, strict=True)]
    # validated, not ``model_copy``'d: the phase's own checks (a label the
    # phase already has, an atom in two bodies) then raise here, where the
    # mistake is made, rather than at the next JSON round trip (#801)
    return Phase.model_validate({
        **phase.model_dump(), "atoms": [a.model_dump() for a in atoms],
        "rigid_bodies": [*phase.model_dump()["rigid_bodies"], body.model_dump()]})


def _site_fixed_part(phase: Phase, origin, v: np.ndarray) -> np.ndarray:
    """``v`` (Cartesian Å) projected onto the fixed space of the origin's site group.

    The mean of the site's Cartesian W_g, so ``v`` itself at a general origin.
    Centring a typed template on its plain centroid moves every point by the
    centroid's rounding error ε̄, which a site operation does not fix and which
    adds (I − W)·ε̄ to each miss; the fixed part of the centroid is W-invariant
    and adds nothing (WP-1807, #1005 round 3).
    """
    from .symmetry import resolve_group, site_orbit

    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    orbit = site_orbit(sg, np.asarray(origin, dtype=np.float64))
    if len(orbit.stabilizer_ops) == 1:
        return v
    m, minv = _frames(phase.cell.lengths_angles())
    proj = sum(m @ r.astype(np.float64) @ minv for r in orbit.stabilizer)
    return (proj / len(orbit.stabilizer)) @ v


def _site_representatives(phase: Phase, name: str, labels, species, body,
                          frac: np.ndarray, *, who: str = "add_body") -> list[int]:
    """The template indices :func:`add_body` keeps: all, at a general origin.

    On a special position, every point's image under each g ∈ G_o (the
    Cartesian W_g = M·R_g·M⁻¹ about the origin, which g fixes) must land on a
    same-species point within ``RIGID_BODY_INVARIANCE_TOL``; the first listed
    point of each image set is kept.  ``who`` is the caller the refusal names.
    """
    from ..schemas.structure import RIGID_BODY_INVARIANCE_TOL
    from .symmetry import _group_arrays, group_key, resolve_group, site_orbit

    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    origin = np.asarray(body.origin.values(), dtype=np.float64)
    orbit = site_orbit(sg, origin)
    if len(orbit.stabilizer_ops) == 1:
        return list(range(len(labels)))
    ops = _group_arrays(group_key(sg))[0]
    m, minv = _frames(phase.cell.lengths_angles())
    rel = (frac - origin) @ m.T
    # G_o is a group, so the images of point k over every g are its whole
    # image set, the same set for each member: keep k when it is the least
    first = list(range(len(labels)))
    for g, r in zip(orbit.stabilizer_ops, orbit.stabilizer, strict=True):
        w = m @ r.astype(np.float64) @ minv
        for k, p in enumerate(rel):
            d = np.linalg.norm(rel - w @ p, axis=1)
            same = [j for j in np.argsort(d)
                    if species[j] == species[k] and d[j] <= RIGID_BODY_INVARIANCE_TOL]
            if not same:
                raise ValueError(
                    f"RIGID_BODY_NOT_INVARIANT: {who} {name!r} has its origin "
                    f"on a special position of {phase.space_group!r} (site "
                    f"symmetry of order {len(orbit.stabilizer_ops)}), and its "
                    f"point {labels[k]!r} maps under {ops[int(g)].triplet()} "
                    f"{min(float(d[j]) for j in range(len(d)) if species[j] == species[k]):.3g}"
                    f" Å from the nearest {species[k]!r} point "
                    "of the template; a body on a site must map onto itself under "
                    "the site's symmetry — orient it so that it does, put its "
                    "origin on a site whose symmetry it has, state the structure in "
                    "a subgroup where this site is less special, or list it "
                    "as atoms and declare the body over one atom per image "
                    "(body_from_atoms(..., origin=...))")
            first[k] = min(first[k], int(same[0]))
    return [k for k in range(len(labels)) if first[k] == k]


@dataclass(frozen=True, eq=False)
class SiteAlignment:
    """One way a body can sit on a site, from :func:`site_alignments`.

    ``orientation`` is a canonical unit quaternion (w, x, y, z), as
    :func:`add_body` takes it.  ``turn_axes`` rows are the unit Cartesian
    directions the body may still turn about there, and ``origin_basis`` rows
    the fractional directions its origin may move along, as
    ``wyckoff.SiteConstraints.coord_basis`` states them.  They are read from
    the whole body.  The parameter table reads its rotation DOFs from the atoms
    a body lists, one per image, and where those lie on one line and the body
    does not it refuses the body or leaves out a turn.
    """

    orientation: tuple[float, float, float, float]
    turn_axes: np.ndarray  # (0 to 3, 3) float64, Cartesian
    origin_basis: np.ndarray  # (0 to 3, 3) int


def site_alignments(phase: Phase, name: str, labels: Sequence[str],
                    species: Sequence[str], template, origin, *,
                    orientation=(1.0, 0.0, 0.0, 0.0)) -> list[SiteAlignment]:
    """Every discrete way a body fits the site at ``origin``, each once (WP-2342).

    The arguments are :func:`add_body`'s, and with ``centre=False`` it accepts
    every ``orientation`` returned, unless the site makes all the atoms images of one (N₂ on a
    centre), which leaves a body of one atom.  ``template`` is given about its
    centroid.  A template ``orientation`` does not align with the site is
    refused ``RIGID_BODY_NOT_INVARIANT``, whatever occupancy it would take.

    With G_o the origin's site-symmetry group (International Tables for
    Crystallography Vol. A, Hahn ed., 2005, sect. 8.3.2), R fits when
    R⁻¹·G_o·R lies in the body's own symmetry group B: the condition a molecule
    on a Wyckoff position meets in crystal structure prediction (Fredericks et
    al., 2021, *Comput. Phys. Commun.* **261**, 107810).  Two fits are one alignment when a turn the site
    allows (``turn_axes``) joins them, or when a proper operation of B does,
    since the atoms are then the same.  So a sulfate on a 3-fold has two (its
    apex up or down the axis) and one on a 2-fold has one.  A continuous family
    is returned once, at an arbitrary point of its free turn, and never sampled.
    The given orientation stands for its own alignment, and is first; the order
    of the others carries no meaning.

    The alignments are found from B's elements and not by acting on the given
    orientation with the normaliser of G_o, which reaches only one class of
    subgroup of B: a carbonate lies in a mirror or stands across it, and no
    operation of the mirror's normaliser takes one to the other.

    The site's own axes are fixed by the cell, so the list holds at any cell the
    group allows, except in rhombohedral axes, where the parameter table
    refuses a body on a site (state the phase in hexagonal axes).
    """
    from ..params.bodies import RigidBodyBlock, rotation_axes
    from ..schemas.structure import RIGID_BODY_INVARIANCE_TOL
    from .symmetry import resolve_group
    from .wyckoff import axial_basis, coordinate_basis, stabilizer_rotations

    pts = np.asarray(getattr(template, "xyz", template), dtype=np.float64)
    if pts.shape != (len(labels), 3) or len(species) != len(labels):
        raise ValueError(
            f"site_alignments {name!r}: {len(labels)} labels, {len(species)} species "
            f"and a template of shape {pts.shape} do not agree")
    if not np.isfinite(np.asarray(origin, dtype=np.float64)).all():
        raise ValueError(f"site_alignments {name!r}: origin "
                         f"{tuple(float(v) for v in origin)} is not a point")
    # half the bound is one point's rounding, so a template typed about its
    # centroid passes; and an offset m moves an image from its atom by at most
    # 2|m|, so one that passes keeps every image within the bound as it is given
    off = float(np.linalg.norm(pts.mean(axis=0)))
    if not off <= RIGID_BODY_INVARIANCE_TOL / 2.0:  # a NaN too
        raise ValueError(
            f"site_alignments {name!r}: the template's centroid is {off:.3g} Å from "
            "its zero point; give it about its centroid (xyz - xyz.mean(axis=0))")
    # points nearer than twice the bound could both be another's image, and
    # which atom goes where would have no answer
    other = np.array([[a != b for b in species] for a in species])
    gap = np.linalg.norm(pts[:, None] - pts[None], axis=2)
    gap[other | np.eye(len(pts), dtype=bool)] = np.inf
    i, j = divmod(int(np.argmin(gap)), len(pts))
    if gap[i, j] <= 2.0 * RIGID_BODY_INVARIANCE_TOL:
        raise ValueError(
            f"site_alignments {name!r}: points {labels[i]!r} and {labels[j]!r} are both "
            f"{species[i]!r} and {float(gap[i, j]):.3g} Å apart; list each atom once")
    cell = phase.cell.lengths_angles()
    m, minv = _frames(cell)
    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    rots = stabilizer_rotations(sg, origin)
    ops = [m @ r.astype(np.float64) @ minv for r in rots]
    axial = axial_basis(rots)
    turns = None
    if len(axial) < 3:
        turns = m @ axial.T.astype(np.float64)
        turns = turns / np.linalg.norm(turns, axis=0)

    def quaternion(r) -> np.ndarray:
        return np.asarray(rotation.canonical_quaternion(rotation.quaternion_from_matrix(r)))

    def check(q) -> None:
        body = RigidBody(
            name=name, atoms=list(labels), template=[tuple(map(float, t)) for t in pts],
            origin=BodyOrigin(**{c: Parameter(value=float(v))
                                 for c, v in zip("xyz", origin, strict=True)}),
            orientation=tuple(map(float, q)))
        _site_representatives(phase, name, labels, species, body,
                              body_fractional(body, cell), who="site_alignments")

    def fits(r) -> bool:
        try:
            check(quaternion(r))
        except ValueError as exc:
            if str(exc).startswith("RIGID_BODY_NOT_INVARIANT"):
                return False
            raise
        return True

    given = np.asarray(orientation, dtype=np.float64)
    given = np.asarray(rotation.canonical_quaternion(given / np.linalg.norm(given)))
    check(given)
    r0 = np.asarray(rotation.matrix_from_quaternion(given), dtype=np.float64)
    if turns is None:  # site symmetry 1 or -1: every orientation is one family
        found = [r0]
    elif rotation_axes(pts).shape[1] == 2:
        found = _linear_alignments(pts, other, rots, ops, r0, fits)
    else:
        found = _solid_alignments(pts, other, rots, ops, r0, fits)
    out = []
    for r in found:
        q = given if r is r0 else quaternion(r)
        # the table's own increment basis, so the turns are the ones a fit has
        block = RigidBodyBlock(
            phase_base="", body_base="", atom_bases=[str(lab) for lab in labels],
            template=pts, q0=q, site_axes=turns, labels=labels)
        out.append(SiteAlignment(orientation=tuple(float(v) for v in q),
                                 turn_axes=np.array(block.axes.T),
                                 origin_basis=coordinate_basis(rots)))
    return out


def _proper_axis(w: np.ndarray) -> tuple[int, int, np.ndarray | None]:
    """(det, trace of det·W to the nearest integer, unit axis of det·W).

    The axis is ``None`` for ±1.  det·W + its transpose is
    2(cos φ·𝟙 + (1 − cos φ)·u·uᵀ), so the column of u·uᵀ with the largest
    diagonal is u, up to its sign.
    """
    det = 1 if np.linalg.det(w) > 0.0 else -1
    p = det * w
    trace = float(np.trace(p))
    if round(trace) == 3:
        return det, 3, None
    uu = (p + p.T) / 2.0 - (trace - 1.0) / 2.0 * np.eye(3)
    k = int(np.argmax(np.round(np.diag(uu), 6)))
    return det, round(trace), uu[:, k] / np.linalg.norm(uu[:, k])


def _axis_frame(p: np.ndarray, q: np.ndarray | None = None) -> np.ndarray:
    """A right-handed orthonormal frame (columns) with p first and q in the
    plane of the first two; without ``q``, any."""
    if q is None:
        q = np.eye(3)[int(np.argmin(np.abs(p)))]
    e1 = p / np.linalg.norm(p)
    e3 = np.cross(p, q)
    e3 = e3 / np.linalg.norm(e3)
    return np.stack([e1, np.cross(e3, e1), e3], axis=1)


def _point_map(moved: np.ndarray, pts: np.ndarray, other: np.ndarray
               ) -> tuple[int, ...] | None:
    """The nearest point of ``pts`` to each of ``moved``, or ``None`` when two
    of them share one.  ``other[i, j]`` marks a pair of different species."""
    d = np.linalg.norm(moved[:, None] - pts[None], axis=2)
    d[other] = np.inf
    to = tuple(int(j) for j in np.argmin(d, axis=1))
    return to if len(set(to)) == len(to) else None


def _body_operations(pts: np.ndarray, other: np.ndarray
                     ) -> dict[tuple[tuple[int, ...], int], np.ndarray]:
    """B, the point operations that map a non-linear body onto itself, by
    (point map, determinant), which names an operation of such a body uniquely.

    Two points that span a plane with the centroid fix an operation up to a
    reflection, so B is read from every pair they could map to.  Each is
    refitted over all points (Kabsch 1976, *Acta Cryst.* A32, 922), and belongs
    to B when its root-mean-square miss is within ``RIGID_BODY_INVARIANCE_TOL``:
    any operation that holds every point to that bound passes, since the fit
    minimises the mean square.  B is then closed under products, which a
    template near the bound could otherwise leave one short.
    """
    from ..schemas.structure import RIGID_BODY_INVARIANCE_TOL as tol
    from .fragments import proper_rotation

    def fitted(to, det) -> np.ndarray:
        return det * proper_rotation(pts, det * pts[list(to)])

    radius = np.linalg.norm(pts, axis=1)
    i = int(np.argmax(radius))
    j = int(np.argmax(np.linalg.norm(np.cross(pts, pts[i]), axis=1)))
    here = _axis_frame(pts[i], pts[j])
    apart = np.linalg.norm(pts[i] - pts[j])
    out: dict[tuple[tuple[int, ...], int], np.ndarray] = {}
    # a point and its image agree to ``tol`` in radius, so two pairs to twice it
    first = np.flatnonzero(~other[i] & (np.abs(radius - radius[i]) <= tol))
    second = np.flatnonzero(~other[j] & (np.abs(radius - radius[j]) <= tol))
    for a in first:
        for b in second:
            if (a == b or abs(np.linalg.norm(pts[a] - pts[b]) - apart) > 2.0 * tol
                    or not np.cross(pts[a], pts[b]).any()):
                continue
            there = _axis_frame(pts[a], pts[b])
            for det in (1, -1):
                w = there @ np.diag([1.0, 1.0, float(det)]) @ here.T
                to = _point_map(pts @ w.T, pts, other)
                if to is None or (to, det) in out:
                    continue
                w = fitted(to, det)
                miss = pts @ w.T - pts[list(to)]
                if np.sqrt((miss * miss).sum(axis=1).mean()) <= tol:
                    out[to, det] = w
    read, every = list(out), list(out)
    for to, det in every:  # grows as products are found
        for to2, det2 in read:
            key = tuple(to[k] for k in to2), det * det2
            if key not in out:
                out[key] = fitted(*key)
                every.append(key)
    return out


def _settle(r: np.ndarray, pts: np.ndarray, other: np.ndarray, ops
            ) -> tuple[np.ndarray, list[tuple[int, ...]]] | None:
    """``r`` moved onto the nearest orientation the site keeps, and the point
    map of each operation **there**; ``None`` when an operation has none.

    Each step fits the template to the site average of its own images, which
    the site keeps exactly.  A template typed to three decimals has axes good
    to its rounding only, and this spreads that rounding over every point.
    The maps are read again at every step: a start built from two axes at the
    wrong angle to each other can begin where an image is as near to one atom
    as to the next, and end where the answer is neither tie.
    """
    from .fragments import proper_rotation

    # from a true start the error squares at each step and rounding is two or
    # three away; the cap only ends a start that has nowhere to go
    for _ in range(50):
        at = pts @ r.T
        maps = [_point_map(at @ w.T, at, other) for w in ops]
        if any(p is None for p in maps):
            return None
        mean = sum(at[list(p)] @ np.linalg.inv(w).T
                   for w, p in zip(ops, maps, strict=True)) / len(ops)
        new = proper_rotation(pts, mean)
        step = float(np.abs(new - r).max())
        r = new
        if step <= 1e-14:
            break
    return r, maps


def _solid_alignments(pts, other, rots, ops, r0, fits) -> list[np.ndarray]:
    """:func:`site_alignments` for a body that is not linear.

    One axis n₁ of the site fixes a fit up to its free turn, and a second,
    n₂, fixes it fully where the site fixes no direction.  Each candidate
    takes them onto axes of B's elements of the same kind.  Two fits are one
    when some proper b ∈ B carries R₁⁻¹·W_g·R₁ to R₂⁻¹·W_g·R₂ for every g
    **and** R₁⁻¹·n to R₂⁻¹·n for each axis, not to its reverse: R₂·b·R₁⁻¹
    then commutes with the site and keeps its axes, so it is a turn the site
    allows.  The operations alone cannot tell a polar body up a 2-fold from
    one down it.  Every comparison is of point maps or of a sign.
    """
    from .wyckoff import axial_basis

    group = _body_operations(pts - pts.mean(axis=0), other)
    proper = [(np.array(to), w) for (to, det), w in group.items() if det == 1]
    kinds = [_proper_axis(w) for w in ops]
    turning = sorted((k for k, (_, _, n) in enumerate(kinds) if n is not None),
                     key=lambda k: -kinds[k][1])
    use = [turning[0]]
    use += [k for k in turning if not len(axial_basis([rots[use[0]], rots[k]]))][:1]
    axes = [kinds[k][2] for k in use]

    def joined(maps, ways, maps2, ways2) -> bool:
        return any(all(np.array_equal(to[list(p)], np.array(p2)[to])
                       for p, p2 in zip(maps, maps2, strict=True))
                   and all((w @ u) @ u2 > 0.0 for u, u2 in zip(ways, ways2, strict=True))
                   for to, w in proper)

    def directions(k):
        det, trace, _ = kinds[k]
        for (to, d), w in group.items():
            # an element and its inverse share an axis: the first of the two
            if d != det or to > tuple(int(i) for i in np.argsort(to)):
                continue
            _, t, u = _proper_axis(w)
            if u is not None and t == trace:
                yield from ((to, u), (to, -u))

    # n₁ onto one direction of each class: R·b⁻¹ is R's alignment, so the
    # others give nothing new
    first: list[tuple[tuple[int, ...], np.ndarray]] = []
    for to, u in directions(use[0]):
        if not any(joined([to], [u], [to2], [u2]) for to2, u2 in first):
            first.append((to, u))
    if len(axes) == 1:
        seeds = [_axis_frame(axes[0]) @ _axis_frame(u).T for _, u in first]
    else:
        there = _axis_frame(*axes)
        second = [v for _, v in directions(use[1])]
        seeds = [there @ _axis_frame(u, v).T for _, u in first
                 for v in second if np.cross(u, v).any()]
    at = pts @ r0.T
    found = [(r0, [_point_map(at @ w.T, at, other) for w in ops], [r0.T @ n for n in axes])]
    for seed in seeds:
        settled = _settle(seed, pts, other, ops)
        if settled is None or any((p, det) not in group for p, (det, _, _)
                                  in zip(settled[1], kinds, strict=True)):
            continue
        r, maps = settled
        ways = [r.T @ n for n in axes]
        if any(joined(maps, ways, maps2, ways2) for _, maps2, ways2 in found):
            continue
        # a template near the bound meets it in some of the equivalent poses
        # R·b⁻¹ and not in others, so each is asked before the fit is given up
        for again in (r, *(r @ w.T for _, w in proper)):
            settled = _settle(again, pts, other, ops)
            if settled is not None and fits(settled[0]):
                r, maps = settled
                found.append((r, maps, [r.T @ n for n in axes]))
                break
    return [r for r, _, _ in found]


def _linear_alignments(pts, other, rots, ops, r0, fits) -> list[np.ndarray]:
    """:func:`site_alignments` for a linear body, whose line is all it has.

    Every site operation keeps the line or reverses it, so the line lies along
    a site axis, or perpendicular to the only one there is, where it turns.
    A body that reads the same reversed has one alignment where another has two.
    """
    from ..params.bodies import rotation_axes
    from ..schemas.structure import RIGID_BODY_INVARIANCE_TOL
    from .wyckoff import axial_basis

    across = rotation_axes(pts)
    line = np.cross(across[:, 0], across[:, 1])
    about = pts - pts.mean(axis=0)
    back = _point_map(-about, about, other)
    miss = None if back is None else about + about[list(back)]
    same_reversed = (miss is not None and np.sqrt((miss * miss).sum(axis=1).mean())
                     <= RIGID_BODY_INVARIANCE_TOL)
    axes: list[tuple[np.ndarray, np.ndarray]] = []
    for r, w in zip(rots, ops, strict=True):
        n = _proper_axis(w)[2]
        if n is not None and not any(len(axial_basis([r, r2])) for r2, _ in axes):
            axes.append((r, n))
    ways = [(n, not same_reversed) for _, n in axes]
    if len(axes) == 1:
        ways.append((_axis_frame(axes[0][1])[:, 1], False))
    # the given orientation's own: the direction its line is nearest to, where
    # anywhere across a lone axis is one direction
    u = r0 @ line
    near = [abs(float(u @ n)) for n, _ in ways]
    if len(axes) == 1:
        near[1] = float(np.sqrt(max(0.0, 1.0 - near[0] ** 2)))
    own = int(np.argmax(near))
    found = [r0]
    for k, (n, both) in enumerate(ways):
        for v in (n, -n):
            if k == own and (not both or float(u @ v) > 0.0):
                continue
            r = _axis_frame(v) @ _axis_frame(line).T
            if fits(r):
                found.append(r)
                if not both:  # the other way up is the same alignment
                    break
    return found


def zmatrix_image_standins(phase: Phase, body: RigidBody
                           ) -> list[tuple[int, int, int, np.ndarray]]:
    """The dummy lines of a Z body on a special position that stand in for a site image.

    :func:`add_body` keeps a dropped image's line as a dummy, placed where the
    image is at declaration, and later lines may still be placed from it.
    Nothing ties it to the image afterwards: a free internal that moves the
    kept atom and not its stand-in (or the reverse) leaves every line placed
    from the stand-in following a point that is no longer an atom, while that
    line's held internals still read as if it were (WP-1814, #1665).

    Read off the geometry at the record: a dummy line j stands in for the
    image of member line k under g ∈ G_o when z_j − c₀ = W·(z_k − c₀) to
    ``RIGID_BODY_INVARIANCE_TOL``, with W = R₀ᵀ·W_g·R₀ the site operation in
    the body frame and the image not k itself.  A turn the site allows
    commutes with G_o, so W does not change while the body turns.  Only a
    stand-in some member line is placed from (as b, c or d, directly or
    through other lines) is returned, as (j, k, m, W) with m the first such
    member line.  Empty at a general origin.
    """
    from ..schemas.structure import RIGID_BODY_INVARIANCE_TOL
    from .fragments import zmatrix_points
    from .symmetry import resolve_group, site_orbit

    if not body.zmatrix:
        return []
    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    orbit = site_orbit(sg, np.asarray(body.origin.values(), dtype=np.float64))
    if len(orbit.stabilizer_ops) == 1:
        return []
    refs = [z.refs() for z in body.zmatrix]
    z = zmatrix_points(refs, [tuple(p.value for _, p in ln.internals())
                              for ln in body.zmatrix]) - np.asarray(body.zmatrix_origin)
    members = [i for i, ln in enumerate(body.zmatrix) if ln.atom is not None]
    m, minv = _frames(phase.cell.lengths_angles())
    r0 = np.asarray(rotation.matrix_from_quaternion(np.array(body.orientation)),
                    dtype=np.float64)
    ops = [r0.T @ (m @ r.astype(np.float64) @ minv) @ r0 for r in orbit.stabilizer]
    out = []
    for j, line in enumerate(body.zmatrix):
        if line.atom is not None:
            continue
        # the lines placed from j, directly or through other lines
        placed = {j}
        for i in range(j + 1, len(refs)):
            if any(k in placed for k in refs[i]):
                placed.add(i)
        users = sorted(i for i in placed - {j} if body.zmatrix[i].atom is not None)
        if not users:
            continue
        hit = next(((k, w) for w in ops for k in members
                    if np.linalg.norm(w @ z[k] - z[k]) > RIGID_BODY_INVARIANCE_TOL
                    and np.linalg.norm(z[j] - w @ z[k]) <= RIGID_BODY_INVARIANCE_TOL),
                   None)
        if hit is not None:
            out.append((j, hit[0], users[0], hit[1]))
    return out


def place_body_atoms(phase: Phase) -> Phase:
    """A copy of ``phase`` with every body atom rewritten from its body.

    A Z body's template is rewritten from its Z-matrix first (WP-1814), so an
    internal edited by hand reaches the atoms too.
    """
    out = phase.model_copy(deep=True)
    cell = out.cell.lengths_angles()
    index = {a.label: a for a in out.atoms}
    for body in out.rigid_bodies:
        if body.zmatrix:
            body.template = zmatrix_template(body.zmatrix, body.zmatrix_origin)
        for lab, f in zip(body.atoms, body_fractional(body, cell), strict=True):
            atom = index[lab]
            atom.x.value, atom.y.value, atom.z.value = (float(v) for v in f)
    return out
