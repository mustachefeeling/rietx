"""Coordinates that start about a centre of symmetry the space group lacks.

A powder line carries the mean |F|² of h and -h, which is the same for a
structure and its inverse.  Where the atoms as placed have a centre, the
pattern is therefore even in every coordinate that is odd under it, and its
derivative there is zero.  Computed, the column is rounding, 1e-15 of a live
one, which the solver scaled up to unit length and followed: free atoms ended
1e12 cells away, a rigid body lost a turn the data did measure, and nothing
said so.  ``_centred_columns`` finds such a column from the symmetry and writes
it as an exact zero, and ``COORDINATES_AT_A_CENTRE`` names it.

The oracle for which columns are zero is the pattern itself: the size of each
column as it is computed, with nothing about symmetry in it.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from rietx import Refinement
from rietx.crystallography.bodies import add_body
from rietx.model import rows as row_layout
from rietx.model.forward import compile_model
from rietx.optimize import least_squares as LS
from rietx.params.vector import AffineTie, ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.pattern import PatternData
from rietx.schemas.structure import (
    AngleRestraint,
    AnisoU,
    Atom,
    BondRestraint,
    Cell,
    Phase,
    Structure,
)
from rietx.strategy.staged import RefinementPlan, Stage
from tests.test_rigid_body import INS, _angle_deg, _turned, rotation, synthesize

MONOCLINIC = (6.1, 7.2, 8.3, 90, 101, 90)
UPRIGHT = (1.0, 0.0, 0.0, 0.0)
LINE = [[0, 0, 0], [0, 0, 1.9], [0, 0, 3.1]]
TRIANGLE = [[0, 0, 0], [0, 0, 1.9], [1.2, 0, 2.6]]
TURN = "phases.0.rigid_bodies.0.rotation."


def _cell(a, b, c, al=90, be=90, ga=90) -> Cell:
    return Cell(a=P(value=a), b=P(value=b), c=P(value=c),
                alpha=P(value=al), beta=P(value=be), gamma=P(value=ga))


def _atom(label, species, x, y, z, biso=0.6, occ=1.0, **more) -> Atom:
    return Atom(label=label, species=species, x=P(value=x), y=P(value=y), z=P(value=z),
                biso=P(value=biso), occ=P(value=occ), **more)


def _structure(space_group, cell, atoms) -> Structure:
    return Structure(phases=[Phase(name="t", space_group=space_group, cell=_cell(*cell),
                                   scale=P(value=1e-2), atoms=atoms)])


def p21(y_br, y_fe, y_o) -> Structure:
    return _structure("P 1 21 1", MONOCLINIC, [
        _atom("Br", "Br", 0.1, y_br, 0.2), _atom("Fe", "Fe", 0.55, y_fe, 0.4),
        _atom("O", "O", 0.3, y_o, 0.75)])


def _pair(biso=0.6, occ=1.0, species="O") -> Structure:
    """Br between two O that a centre at y = 0.2 swaps."""
    return _structure("P 1 21 1", MONOCLINIC, [
        _atom("Br", "Br", 0.1, 0.2, 0.2), _atom("O1", "O", 0.3, 0.35, 0.75),
        _atom("O2", species, 0.3, 0.05, 0.75, biso, occ)])


def _perovskite(ti=0.0, o=0.0) -> Structure:
    return _structure("P 4 m m", (4.0, 4.0, 4.04), [
        _atom("Ba", "Ba", 0, 0, 0), _atom("Ti", "Ti", 0.5, 0.5, 0.5 + ti),
        _atom("O1", "O", 0.5, 0.5, o), _atom("O2", "O", 0.5, 0, 0.5 + o)])


def _body(q=UPRIGHT, template=LINE) -> Structure:
    seed = _structure("P 1 21 1", MONOCLINIC, [_atom("s", "C", 0, 0, 0)]).phases[0]
    phase = add_body(seed, "l", ["A0", "A1", "A2"], ["Br", "C", "O"],
                     np.array(template, dtype=float), (0.1, 0.2, 0.2), orientation=q, biso=1.0)
    phase.atoms = phase.atoms[1:]
    return Structure(phases=[phase])


def compiled(structure, more=()):
    """Every coordinate of ``structure`` free (a body's origin and turn where it
    has one), with the scale."""
    table = ParameterTable(structure, INS)
    own = [e.path for e in table.entries
           if (".rigid_bodies." in e.path if structure.phases[0].rigid_bodies
               else ".dof." in e.path)]
    table.set_vary([*own, "phases.0.scale", *more], True)
    tt = np.arange(8.0, 70.0, 0.02)
    blank = PatternData(two_theta=tt.tolist(), intensity=np.ones_like(tt).tolist())
    return structure, compile_model(structure, INS, blank, mode="rietveld"), table


def _still_and_flat(structure):
    """``(found, flat)``: the coordinate columns the rules write as zeros, and
    those whose computed size is under 1e-9 of the scale's, by path."""
    _s, model, table = compiled(structure)
    theta = table.x0()
    n = row_layout.layout(model)[0].n
    size = np.linalg.norm(LS._make_jacobian(model, table)(theta)[:n], axis=0)
    scale = size[table.free_paths.index("phases.0.scale")] * structure.phases[0].scale.value
    flat = {p for c, p in enumerate(table.free_paths) if size[c] < 1e-9 * scale}
    written = LS._jacobian_for(model, table, "numpy")(theta)[:n]
    found = {p for c, p in enumerate(table.free_paths) if not written[:, c].any()}
    return found, flat


# ------------------------------------------------- which columns, by the pattern
@pytest.mark.parametrize("structure, count", [
    pytest.param(p21(0.2, 0.2, 0.2), 3, id="P21-one-y"),
    pytest.param(p21(0.2, 0.2, 0.7), 3, id="P21-one-y-through-the-screw"),
    pytest.param(p21(0.2, 0.31, 0.7), 0, id="P21-general"),
    pytest.param(p21(0.2, 0.200001, 0.2), 0, id="P21-a-millionth-off"),
    pytest.param(_pair(), 1, id="P21-a-swapped-pair"),
    pytest.param(_pair(biso=0.9), 0, id="P21-a-pair-of-two-B"),
    pytest.param(_pair(species="N"), 0, id="P21-a-pair-of-two-species"),
    pytest.param(_pair(occ=0.8), 0, id="P21-a-pair-of-two-occupancies"),
    pytest.param(_perovskite(), 4, id="P4mm-cubic-coordinates"),
    pytest.param(_perovskite(0.01, -0.02), 0, id="P4mm-polar"),
    pytest.param(_structure("P 63 m c", (3.25, 3.25, 5.2, 90, 90, 120), [
        _atom("Zn", "Zn", 1 / 3, 2 / 3, 0), _atom("O", "O", 1 / 3, 2 / 3, 0.5)]),
        2, id="P63mc-flat-layers"),
    pytest.param(_structure("P 63 m c", (3.25, 3.25, 5.2, 90, 90, 120), [
        _atom("Zn", "Zn", 1 / 3, 2 / 3, 0), _atom("O", "O", 1 / 3, 2 / 3, 0.375)]),
        0, id="P63mc-zincite"),
    pytest.param(_structure("P 21 21 21", (5, 6, 7), [_atom("Fe", "Fe", 0.25, 0.2, 0.3)]),
                 1, id="P212121-one-atom-at-a-quarter"),
    pytest.param(_structure("F -4 3 m", (5.4, 5.4, 5.4), [
        _atom("Zn", "Zn", 0, 0, 0), _atom("S", "S", 0.25, 0.25, 0.25),
        _atom("Cl", "Cl", 0.1, 0.1, 0.1)]), 0, id="F-43m"),
    pytest.param(_body(), 2, id="body-line-in-plane"),
    pytest.param(_body(_turned(UPRIGHT, 17.0, (0, 1, 0))), 2, id="body-line-turned-in-plane"),
    pytest.param(_body(template=TRIANGLE), 3, id="body-triangle-in-plane"),
    pytest.param(_body(_turned(UPRIGHT, 3.0, (1, 0, 0)), TRIANGLE), 1, id="body-tilted"),
])
def test_the_columns_written_as_zero_are_those_the_pattern_does_not_have(structure, count):
    """Both ways, for a column that is a slide of the whole phase as well as for
    one at a centre: ``count`` says how many there are."""
    found, flat = _still_and_flat(structure)
    assert found == flat
    assert len(found) == count


def test_a_displacement_tensor_can_break_the_centre():
    """Atoms of P 2₁ at one y have the mirror of P 2₁/m, unless a tensor is not
    symmetric under it (U12 or U23)."""
    def with_tensor(u23):
        s = p21(0.2, 0.2, 0.2)
        s.phases[0].atoms[1].aniso = AnisoU(**{k: P(value=v) for k, v in dict(
            u11=0.01, u22=0.02, u33=0.015, u12=0.0, u13=0.002, u23=u23).items()})
        return s
    found, flat = _still_and_flat(with_tensor(0.0))
    assert found == flat and len(found) >= 3
    found, flat = _still_and_flat(with_tensor(0.004))
    assert found == flat and not found


def test_bodies_with_a_centre_of_their_own_are_found_in_any_pose():
    """The rounding of a turn and of a skew cell keeps every atom within the
    allowance: thirty random poses, each with its centre on P 2₁'s own."""
    rng = np.random.default_rng(7)
    for _ in range(30):
        half = rng.uniform(-6, 6, (4, 3))
        q = rng.normal(size=4)
        seed = _structure("P 1 21 1", (*rng.uniform(14, 30, 3), 90, rng.uniform(91, 140), 90),
                          [_atom("s", "C", 0, 0, 0)]).phases[0]
        phase = add_body(seed, "b", [f"A{k}" for k in range(8)], ["Br", "C", "O", "N"] * 2,
                         np.vstack([half, -half]), (0.25, float(rng.uniform(-1, 1)), 0.25),
                         orientation=rotation.canonical_quaternion(q / np.linalg.norm(q)),
                         biso=1.0)
        phase.atoms = phase.atoms[1:]
        _s, model, table = compiled(Structure(phases=[phase]))
        found, _maps = LS._centred_columns(model, table, table.x0(),
                                           LS._centre_candidates(model, table))
        assert {table.free_paths[c].split(".b.")[-1].split("bodies.0.")[-1] for c in found} == {
            "origin.dof.0", "origin.dof.1", "origin.dof.2"}


# ------------------------------------------------------------------ the fits
def _fit(start, truth, globs, solver="lm"):
    ref = Refinement(start, INS.model_copy(deep=True), history=False, solver=solver)
    result = ref.fit(synthesize(truth), plan=RefinementPlan(stages=[Stage(
        "s", ["phases.*.scale", "instrument.background.*", *globs], max_iter=200)]))
    return ref, result


def _named(result, code="COORDINATES_AT_A_CENTRE"):
    return [d for d in result.diagnostics if d.code == code]


def test_a_flat_body_keeps_the_turn_the_data_measure():
    """A flat molecule of P 2₁ in the a-c plane, 2° off its place in that plane.
    Its two tilts are at a centre.  Read as slopes they took the third turn
    with them: Rwp 0.178, still 2° off."""
    ref, result = _fit(_body(_turned(UPRIGHT, 2.0, (0, 1, 0)), TRIANGLE),
                       _body(template=TRIANGLE), [TURN + "*"])
    pose = ref.fitted_structure.phases[0].rigid_bodies[0].orientation
    assert _angle_deg(pose, UPRIGHT) < 0.05
    assert result.statistics.rwp < 1.1 * result.statistics.rexp
    esds = {p.path: p.stderr for p in result.parameters if p.path.startswith(TURN)}
    assert esds[TURN + "0"] is None and esds[TURN + "2"] is None
    assert 0.0 < esds[TURN + "1"] < 1e-3


def test_a_tilted_body_started_flat_says_why_it_stayed():
    """The truth is tilted 25° out of the plane the start lies in.  No slope
    leads there, so the fit converges flat at a poor Rwp; the finding names the
    tilt, and does not advise holding it alone.  Started half a degree off the
    plane, the same fit gets there and says nothing."""
    truth = _body(_turned(UPRIGHT, 25.0, (1, 0, 0)))
    ref, result = _fit(_body(), truth, [TURN + "*"])
    assert result.status == "converged" and result.statistics.rwp > 0.3
    (found,) = _named(result)
    assert found.level == "warning" and found.where == [TURN + "1"]
    assert "P 1 21 1 does not have" in found.message and "start again" in found.suggestion
    assert "a body's whole turn together" in found.suggestion
    assert not _named(result, "RIGID_BODY_UNSUPPORTED")
    # the control: the plane left, the slope is there
    ref, result = _fit(_body(_turned(UPRIGHT, 0.5, (1, 0, 0))), truth, [TURN + "*"])
    pose = ref.fitted_structure.phases[0].rigid_bodies[0].orientation
    want = truth.phases[0].rigid_bodies[0].orientation
    assert _angle_deg(pose, want) < 0.05 and not _named(result)


@pytest.mark.parametrize("structure, paths", [
    (p21(0.2, 0.2, 0.2), ["phases.0.atoms.Fe.dof.1", "phases.0.atoms.O.dof.1"]),
    (_perovskite(), ["phases.0.atoms.Ti.dof.0", "phases.0.atoms.O1.dof.0",
                     "phases.0.atoms.O2.dof.0"])], ids=["P21", "P4mm"])
def test_free_atoms_stay_in_their_cell_and_are_named(structure, paths):
    """Two free y of P 2₁, and a polar perovskite at its cubic coordinates: the
    coordinates end bit for bit where they started, with no esd.  They ended up
    to 1e13 cells away, or in place with an esd of 1e12."""
    ref, result = _fit(structure.model_copy(deep=True), structure, paths)
    rows = {p.path: p for p in result.parameters}
    for path in paths:
        assert rows[path].value == 0.0 or path not in rows
        assert rows[path].stderr is None
    before, after = structure.phases[0].atoms, ref.fitted_structure.phases[0].atoms
    for a, b in zip(before, after, strict=True):
        assert (a.x.value, a.y.value, a.z.value) == (b.x.value, b.y.value, b.z.value)
    (found,) = _named(result)
    assert found.where == paths


def test_a_joint_fit_names_the_coordinates_once():
    from rietx.joint import JointRefinement

    structure = p21(0.2, 0.2, 0.2)
    data = synthesize(structure)
    joint = JointRefinement(structure.model_copy(deep=True),
                            [INS.model_copy(deep=True), INS.model_copy(deep=True)])
    result = joint.fit([data, data], plan=RefinementPlan(stages=[Stage(
        "s", ["phases.*.scale", "phases.0.atoms.Fe.dof.*"], max_iter=60)]))
    (found,) = _named(result)
    assert found.where == ["phases.0.atoms.Fe.dof.1"]
    assert "JointRefinement.hold" in found.suggestion


def test_a_distance_along_the_centre_is_no_slope_either():
    """A distance in the plane is even in y too, so its row is an exact zero
    beside the data's.  A distance to an atom off the plane is a real slope, and
    so is one to a screw image, half a cell up."""
    def rows(partner_y, x=0.35, z=0.5):
        s = _structure("P 1 21 1", MONOCLINIC, [
            _atom("Br", "Br", 0.1, 0.2, 0.2), _atom("Fe", "Fe", 0.45, 0.2, 0.3),
            _atom("O", "O", x, partner_y, z, occ=1.0 if partner_y == 0.2 else 0.0)])
        s.phases[0].restraints = [BondRestraint(atom_i="Fe", atom_j="O", target=2.0,
                                                sigma=0.02)]
        _s, model, table = compiled(s)
        block = row_layout.block(model, "soft_restraint")
        c = table.free_paths.index("phases.0.atoms.Fe.dof.1")
        J = LS._jacobian_for(model, table, "numpy")(table.x0())
        assert not J[:row_layout.layout(model)[0].n, c].any()
        return J[block.start:block.stop, c]
    assert not rows(0.2).any()
    assert math.fabs(rows(0.35)[0]) > 1.0
    assert math.fabs(rows(0.2, 0.3, 0.75)[0]) > 1.0


# ------------------------------------------------------- two atoms it exchanges
def _nd_fe_o(dfe=0.0, do=0.0) -> Structure:
    """A Pnma perovskite in its polar subgroup, where the mirror's two O are two
    sites."""
    return _structure("P n 21 a", (5.6, 7.7, 5.35), [
        _atom("Nd", "Nd", 0.05, 0.25, 0.99), _atom("Fe", "Fe", 0, dfe, 0.5),
        _atom("O1", "O", 0.48, 0.25 + do, 0.08), _atom("O2a", "O", 0.29, 0.04, 0.71),
        _atom("O2b", "O", 0.29, 0.46, 0.71)])


@pytest.mark.parametrize("space_group, cell, w", [
    ("P 1", (6, 7, 8, 85, 95, 100), (0.13, 0.4, 0.71)),
    ("P 1 21 1", MONOCLINIC, (0.5, 0.37, 0.0)),
    ("P 3", (7, 7, 8, 90, 90, 120), (0.0, 0.0, 0.37)),
    ("P 21 21 21", (7, 8, 9), (0.5, 0.0, 0.5)),
    ("P -6 2 m", (9, 9, 6, 90, 90, 120), (0.0, 0.0, 0.0))])
def test_the_columns_of_exchanged_atoms_keep_their_exchange(space_group, cell, w):
    """Three pairs of atoms at x and w - x, the second taken through one of the
    group's operations.  The columns as computed, with nothing about symmetry in
    them, already obey the map; and the map leaves no more columns than the
    pattern has, but for the one an occupancy shares with the scale."""
    from rietx.crystallography.symmetry import resolve_group
    from rietx.optimize.least_squares import _group_arrays, group_key

    rng = np.random.default_rng(5)
    _o, rot, tran = _group_arrays(group_key(resolve_group(space_group)))
    atoms = []
    for k, species in enumerate(["Br", "O", "O"]):
        x, m = rng.uniform(0.05, 0.45, 3), rng.integers(len(rot))
        for tag, at in (("a", x), ("b", rot[m] @ (np.array(w) - x) + tran[m])):
            atoms.append(_atom(f"{species}{k}{tag}", species, *map(float, at), 0.5 + 0.2 * k))
    _s, model, table = compiled(_structure(space_group, cell, atoms),
                                ["phases.0.atoms.*.biso", "phases.0.atoms.*.occ"])
    theta, n = table.x0(), row_layout.layout(model)[0].n
    J = LS._make_jacobian(model, table)(theta)[:n]
    found, maps = LS._centred_columns(model, table, theta, LS._centre_candidates(model, table))
    even = np.eye(J.shape[1])
    for columns, m, _off in maps:
        even[np.ix_(columns, columns)] = m
    mapped = {table.free_paths[c] for columns, _m, _off in maps for c in columns}
    assert not found and mapped == set(table.free_paths) - {"phases.0.scale"}
    np.testing.assert_allclose(J @ even, J, atol=1e-12 * np.abs(J).max())
    unit = J / np.linalg.norm(J, axis=0)
    assert np.linalg.matrix_rank(even) == np.linalg.matrix_rank(unit, tol=1e-9) + 1


def test_exchanged_atoms_stay_exchanged_with_every_parameter_free():
    """The structural preset frees every coordinate and B.  The true structure is
    polar, so the centre is a saddle: a difference of 1e-15 between the two O grew
    to 1e-7 in ten steps, the finding was lost, and esds read 1e5 cells."""
    ref = Refinement(_nd_fe_o(), INS.model_copy(deep=True), history=False)
    result = ref.fit(synthesize(_nd_fe_o(0.02, -0.02)), plan="mccusker_structural")
    a, b = (next(x for x in ref.fitted_structure.phases[0].atoms if x.label == k)
            for k in ("O2a", "O2b"))
    assert abs(a.x.value - b.x.value) < 1e-12 and abs(a.y.value + b.y.value - 0.5) < 1e-12
    assert abs(a.biso.value - b.biso.value) < 1e-10
    assert all(p.stderr is None or p.stderr < 0.1
               for p in result.parameters if ".dof." in p.path)
    (found,) = _named(result)
    assert {"phases.0.atoms.Nd.dof.1", "phases.0.atoms.O1.dof.1"} <= set(found.where)


# ------------------------------------------------------------- with restraints
def test_a_restraint_does_not_silence_the_finding():
    """Two equal bonds hold Br between its two O and give its y an esd.  The data
    are as silent about it as without them: Rwp 0.073 against 0.029."""
    start, truth = _pair(), _pair()
    for s in (start, truth):
        for a in s.phases[0].atoms[1:]:
            a.z.value = 0.35
    truth.phases[0].atoms[0].y.value = 0.24
    start.phases[0].restraints = [BondRestraint(atom_i="Br", atom_j=o, target=1.9, sigma=0.02)
                                  for o in ("O1", "O2")]
    _ref, result = _fit(start, truth, ["phases.0.atoms.Br.dof.*"])
    esd = {p.path: p.stderr for p in result.parameters}["phases.0.atoms.Br.dof.1"]
    assert result.statistics.rwp > 2 * result.statistics.rexp and 0.0 < esd < 0.1
    (found,) = _named(result)
    assert found.where == ["phases.0.atoms.Br.dof.1"]
    assert "comes from the restraints" in found.message


def _restraint_rows(structure, path):
    _s, model, table = compiled(structure)
    block, c = row_layout.block(model, "soft_restraint"), table.free_paths.index(path)
    raw = LS._make_jacobian(model, table)(table.x0())
    J = LS._jacobian_for(model, table, "numpy")(table.x0())
    assert not J[:row_layout.layout(model)[0].n, c].any()
    return raw[block.start:block.stop, c], J[block.start:block.stop, c]


def test_an_angle_between_exchanged_atoms_leaves_no_rounding():
    """O1-Br-O2 is even in Br's y by the exchange of its ends, so the sum of its
    two arms cancels: 1e-15 of rounding was the column's only entry, and gave
    esds of 1e13 cells in 5 of 12 such fits."""
    rng, left = np.random.default_rng(3), 0
    for _ in range(12):
        s = _pair()
        s.phases[0].atoms[0].y.value = y = float(rng.uniform(0, 1))
        for a, sign in zip(s.phases[0].atoms[1:], (1, -1), strict=True):
            a.y.value, a.z.value = y + sign * 0.137, 0.35
        s.phases[0].restraints = [AngleRestraint(atom_i="O1", atom_j="Br", atom_k="O2",
                                                 target_deg=100.0, sigma=2.0)]
        raw, row = _restraint_rows(s, "phases.0.atoms.Br.dof.1")
        left += bool(raw.any())
        assert not row.any()
    assert left                 # the rounding is there to be taken out


def test_a_distance_inside_a_body_is_no_slope_for_its_tilt():
    """A body's own distances do not change when it turns.  Their rounding was all
    a tilt at a centre had, and cost the turn beside it (Rwp 0.114 for 0.028)."""
    s = _body(_turned(UPRIGHT, 17.0, (0, 1, 0)), TRIANGLE)
    s.phases[0].restraints = [BondRestraint(atom_i="A0", atom_j="A2", target=2.0, sigma=0.02)]
    for k in "02":
        assert not _restraint_rows(s, TURN + k)[1].any()


def test_the_advice_for_a_body_is_to_turn_it():
    """A body's atom cannot be moved by itself (RIGID_BODY_TEMPLATE_DRIFT)."""
    _ref, result = _fit(_body(), _body(), [TURN + "*"])
    (found,) = _named(result)
    assert "the rigid body turned" in found.suggestion
    assert "atoms moved" not in found.suggestion


def test_an_occupancy_that_fills_an_empty_atom_is_not_exchanged():
    """S1 on O1's site at zero occupancy, S1.occ = 1 - O1.occ: O1's column has S1's
    share in it and O2's has not, though the two O are a pair in every place that
    scatters.  The map took them for one, and changed both by their own size."""
    s = _pair()
    s.phases[0].atoms.append(_atom("S1", "S", 0.3, 0.35, 0.75, occ=0.0))
    o1, o2 = "phases.0.atoms.O1.occ", "phases.0.atoms.O2.occ"
    tt = np.arange(8.0, 70.0, 0.02)
    blank = PatternData(two_theta=tt.tolist(), intensity=np.ones_like(tt).tolist())
    table = ParameterTable(s, INS)
    table.set_tie("phases.0.atoms.S1.occ", AffineTie(terms=((o1, -1.0),), const=1.0))
    table.set_vary([o1, o2, "phases.0.atoms.O1.dof.1", "phases.0.atoms.O2.dof.1"], True)
    model = compile_model(s, INS, blank, mode="rietveld")
    n, theta = row_layout.layout(model)[0].n, table.x0()
    raw = LS._make_jacobian(model, table)(theta)[:n]
    J = LS._jacobian_for(model, table, "numpy")(theta)[:n]
    np.testing.assert_allclose(J, raw, atol=1e-12 * np.abs(raw).max())
    mapped = {table.free_paths[c] for columns, _m, _off in LS._centred_columns(
        model, table, theta, LS._centre_candidates(model, table))[1] for c in columns}
    assert o1 not in mapped


def _molecule(shift=0.0) -> Structure:
    """P 2₁/c coordinates written out in P 2₁, no atom on a centre."""
    at = [("Br", 0.12, 0.17, 0.23), ("O", 0.31, 0.08, 0.41), ("C", 0.22, 0.38, 0.09)]
    atoms = []
    for species, x, y, z in at:
        atoms += [_atom(f"{species}1", species, x + shift, y, z),
                  _atom(f"{species}2", species, 1 - x, 1 - y, 1 - z)]
    return _structure("P 1 21 1", MONOCLINIC, atoms)


def test_a_phase_of_exchanged_pairs_alone_is_named_too():
    """No coordinate is still by itself, and the fit can not leave the centre all
    the same.  Started 0.002 off, it gets there and says nothing."""
    globs = ["phases.0.atoms.*.dof.*"]
    _ref, result = _fit(_molecule(), _molecule(0.02), globs)
    assert result.statistics.rwp > 1.5 * result.statistics.rexp
    (found,) = _named(result)
    assert "phases.0.atoms.Br1.dof.0" in found.where
    assert "atoms the centre exchanges" in found.message
    assert "a step up and a step down" not in found.message
    _ref, result = _fit(_molecule(0.002), _molecule(0.02), globs)
    assert result.statistics.rwp < 1.2 * result.statistics.rexp and not _named(result)


def test_two_atoms_of_p1_have_no_other_start():
    """Two like atoms of P 1 have a centre wherever they are: what the exchange
    turns around is a slide of the phase, and there is no start off it."""
    s = _structure("P 1", (5, 6, 7, 85, 95, 100), [
        _atom("Fe1", "Fe", 0.1, 0.2, 0.3), _atom("Fe2", "Fe", 0.45, 0.61, 0.78)])
    _ref, result = _fit(s, s.model_copy(deep=True), ["phases.0.atoms.Fe1.dof.*",
                                                     "phases.0.atoms.Fe2.dof.*"])
    assert not _named(result)
