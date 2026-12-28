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
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.pattern import PatternData
from rietx.schemas.structure import AnisoU, Atom, BondRestraint, Cell, Phase, Structure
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
        found = LS._centred_columns(model, table, table.x0(),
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
