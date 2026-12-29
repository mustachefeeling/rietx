"""The magnetic structure factor of a moment modulated by one wave vector.

The oracle is the package's **commensurate** path, which shares neither the
Fourier coefficient nor the transformed index: at a rational q and a stated
section t₀ every moment of the supercell is evaluated from M(x̄₄) at its own atom,
put on the phase :func:`magnetic_supercell` states, and scattered by
``magnetic_f2``.  The satellites of the superspace function that fall on one Q
are added with their section phases first.

A sign error in the coefficient at +mq is the mistake to fear, and it is invisible
on the easiest fixture.  So the same planted conjugate is run on an acentric
crystal with two orbits, where it must fail, and on one atom at an inversion
centre, where it passes unnoticed.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import warnings
from fractions import Fraction
from itertools import product

import numpy as np
import pytest

from rietx.crystallography.magnetic.form_factor import (
    _d_magnetic_form_factor,
    magnetic_form_factor,
    magnetic_ions,
)
from rietx.crystallography.magnetic.moments import dofs_from_moment
from rietx.crystallography.magnetic.operators import MagneticGroup, MagneticOperator
from rietx.crystallography.magnetic.scattering import compile_magnetic_sites, magnetic_f2
from rietx.crystallography.magnetic.supercell import magnetic_supercell
from rietx.crystallography.satellites import satellite_rows, superspace_allowed
from rietx.crystallography.structure_factor import compile_phase_sites
from rietx.crystallography.superspace import (
    FourierWave,
    ModulatedAtom,
    ModulatedMoment,
    ModulationVector,
    MomentWave,
    SuperspaceGroup,
    modulated_magnetic_structure_factors,
)
from rietx.crystallography.superspace import magnetic_structure_factor as mod
from rietx.crystallography.superspace.constraints import allowed_waves
from rietx.crystallography.symmetry import OperatorGroup
from rietx.schemas.common import Parameter as P
from rietx.schemas.structure import Atom, Cell, Moment, Phase

ANTI = "x1,x2,x3,x4+1/2,-1"


def group(free, ops, rational=(0, 0, 0)) -> SuperspaceGroup:
    return SuperspaceGroup.from_operations(
        ModulationVector(rational=rational, free=free), ["x1,x2,x3,x4", *ops])


@dataclasses.dataclass(frozen=True)
class Case:
    """A structure, the rational q it is compared at and the parent's 3D symbol."""

    group: SuperspaceGroup
    lam: Fraction
    cell: tuple[float, ...]
    moments: tuple[ModulatedMoment, ...]

    @property
    def lambdas(self) -> tuple[Fraction, ...]:
        """``lam`` on the line's first free direction, zero on the others."""
        return (self.lam,) + (Fraction(0),) * (len(self.group.q.free) - 1)

    @property
    def q(self) -> tuple[Fraction, ...]:
        line = self.group.q
        return tuple(Fraction(r) + self.lam * f
                     for r, f in zip(line.rational, line.free[0], strict=True))


def wave(k, cos, sin) -> MomentWave:
    return MomentWave((k,), cos, sin)


#: Two orbits on general positions; every kind of parameter the model has.
TWO_ORBITS = (
    ModulatedMoment("Mn3+", (0.13, 0.21, 0.17), biso=0.4, occupancy=0.9, waves=(
        wave(1, (1.1, -0.6, 2.0), (0.3, 1.7, -0.8)), wave(3, (0.2, 0.1, -0.3), (0.4, 0.0, 0.1)))),
    ModulatedMoment("Ho3+", (0.41, 0.33, 0.72), g=1.25, biso=0.2, waves=(
        wave(1, (-2.0, 3.1, 0.7), (1.5, 0.2, 4.0)),)),
)
#: The same with a constant moment and an even harmonic, for a group without {1'|0,0,0,1/2}.
CONE = (
    dataclasses.replace(TWO_ORBITS[0], constant=(0.5, -1.2, 0.9), waves=(
        *TWO_ORBITS[0].waves, wave(2, (0.3, 0.5, -0.1), (-0.2, 0.4, 0.6)))),
    dataclasses.replace(TWO_ORBITS[1], constant=(2.1, 0.4, -1.0)),
)

ORTHO = group(((1, 0, 0),), ["x1,-x2,-x3,x4+1/2", "-x1+1/2,-x2,x3+1/2,-x4", ANTI])
CASES = {
    # acentric, two orbits, ε = -1 operations and an internal shift of 1/2
    "P222 (a,0,0)": Case(ORTHO, Fraction(1, 4), (5.1, 6.3, 7.4, 90, 90, 90), TWO_ORBITS),
    "P222 (a,0,0), 2/7": Case(ORTHO, Fraction(2, 7), (5.1, 6.3, 7.4, 90, 90, 90), TWO_ORBITS),
    # polar, a shift of 1/4, which only the sign of δ separates from 3/4
    "P4 (0,0,g)": Case(group(((0, 0, 1),), ["-x2,x1,x3,x4+1/4"]),
                       Fraction(1, 5), (5.7, 5.7, 8.2, 90, 90, 90), CONE),
    "P3 (0,0,g)": Case(group(((0, 0, 1),), ["-x2,x1-x2,x3,x4+1/3", ANTI]),
                       Fraction(1, 6), (5.7, 5.7, 8.2, 90, 90, 120), TWO_ORBITS),
    # a rational part of q, so M is not zero; an oblique cell
    "P2 (1/2,0,g)": Case(group(((0, 0, 1),), ["-x1,-x2,x3,-x1+x4,-1"], (Fraction(1, 2), 0, 0)),
                         Fraction(1, 3), (5.2, 6.4, 7.1, 90, 90, 103), CONE),
    # improper operations, where the axial det(R) counts
    "Pm (a,0,g)": Case(group(((1, 0, 0), (0, 0, 1)), ["x1,-x2,x3,x4+1/2", ANTI]),
                       Fraction(1, 4), (5.2, 6.4, 7.1, 90, 98, 90), TWO_ORBITS),
    "P-4 (0,0,g)": Case(group(((0, 0, 1),), ["x2,-x1,-x3,-x4,-1"]),
                        Fraction(2, 5), (5.7, 5.7, 8.2, 90, 90, 90), CONE),
}
#: P 2 2 2 as the tables print it, whose section at q = 1/4 keeps every operation
#: at t₀ = 0 and 1/8 and only those with ε = +1 between.
P222 = Case(group(((1, 0, 0),), ["x1,-x2,-x3,x4+1/2", "-x1,-x2,x3,-x4", ANTI]),
            Fraction(1, 4), (5.1, 6.3, 7.4, 90, 90, 90), TWO_ORBITS)
#: One atom, whose site set is centrosymmetric whatever its moment does.
HELIX = Case(group(((1, 0, 0), (0, 1, 0), (0, 0, 1)), [ANTI]),
             Fraction(1, 4), (5.1, 6.3, 7.4, 82, 97, 105), (
                 ModulatedMoment("Fe3+", (0.0, 0.0, 0.0), waves=(
                     wave(1, (1.0, -2.0, 0.5), (0.4, 1.3, 2.0)),)),))
CENTRIC = Case(group(((1, 0, 0), (0, 1, 0), (0, 0, 1)), ["-x1,-x2,-x3,-x4", ANTI]),
               Fraction(1, 4), (5.1, 6.3, 7.4, 82, 97, 105), (
                   ModulatedMoment("Fe3+", (0.0, 0.0, 0.0), waves=(
                       wave(1, (1.0, -2.0, 0.5), (0.0, 0.0, 0.0)),)),))


def images(case: Case):
    """Every atom of the basic cell as (parent moment, position, M(x̄₄))."""
    out = []
    for a in case.moments:
        seen = []
        for op in case.group.all_operations():
            rot = np.array(op.rotation, dtype=float)
            r = rot @ a.xyz + [float(x) for x in op.translation]
            if any(np.allclose((r - s + 0.5) % 1.0, 0.5, atol=1e-9) for s in seen):
                continue
            seen.append(r)
            turn = op.theta * op.determinant * rot
            shift = float(np.dot(op.m, a.xyz)) + float(op.delta)

            def moment(x4, a=a, turn=turn, eps=op.epsilon, shift=shift):
                x = 2 * np.pi * eps * (x4 - shift)
                m = np.array(a.constant)
                for w in a.waves:
                    k = w.coeff[0]
                    m = m + np.cos(k * x) * np.array(w.cos) + np.sin(k * x) * np.array(w.sin)
                return turn @ m
            out.append((a, r, moment))
    return out


def phase(cell, atoms, symbol="P 1") -> Phase:
    names = ("a", "b", "c", "alpha", "beta", "gamma")
    return Phase(name="basic", space_group=symbol,
                 cell=Cell(**{n: P(value=float(v)) for n, v in zip(names, cell, strict=True)}),
                 atoms=[Atom(label=f"M{i}", species=a.ion.rstrip("+0123456789"),
                             x=P(value=float(r[0] % 1)), y=P(value=float(r[1] % 1)),
                             z=P(value=float(r[2] % 1)), occ=P(value=a.occupancy),
                             biso=P(value=a.biso or 0.0))
                        for i, (a, r) in enumerate(atoms)])


def supercell(case: Case, t0: float, symbol="P 1", child_group=None):
    """:func:`magnetic_supercell`'s phase with the moment M(x̄₄) at x̄₄ = q·r + t₀.

    The parent is every atom of the basic cell in P 1, or the asymmetric unit in
    ``symbol`` with the child's own magnetic group, which then makes the rest.
    """
    n = np.array([c.denominator for c in case.q])
    whole = images(case)
    parent = [(a, r) for a, r, _ in whole] if child_group is None else [
        (a, np.array(a.xyz)) for a in case.moments]
    statement = magnetic_supercell(
        phase(case.cell, parent, symbol),
        group=child_group or MagneticGroup.from_operations(
            [MagneticOperator.from_xyz("x,y,z,+1")]),
        transform=f"{n[0]}a,{n[1]}b,{n[2]}c;0,0,0", nuclear_group="magnetic",
        magnetic_species=[f"M{i}" for i in range(len(parent))],
        ion={f"M{i}": a.ion for i, (a, _) in enumerate(parent)},
        g={f"M{i}": a.g for i, (a, _) in enumerate(parent)})
    q = np.array([float(c) for c in case.q])
    atoms = []
    for atom in statement.phase.atoms:
        at = np.array([atom.x.value, atom.y.value, atom.z.value]) * n
        (a, r, moment), = [w for w in whole
                           if np.allclose((at - w[1] + 0.5) % 1.0, 0.5, atol=1e-9)]
        m = moment(q @ at + t0)
        atoms.append(atom.model_copy(update={"moment": Moment(
            crystalaxis_x=P(value=m[0]), crystalaxis_y=P(value=m[1]),
            crystalaxis_z=P(value=m[2]), ion=a.ion, g=a.g)}))
    return statement.phase.model_copy(update={"atoms": atoms}), n


def section_group(case: Case, t0: Fraction) -> MagneticGroup:
    """The magnetic group of the section t₀, in the supercell: an operation
    survives where δ − q·(v + l) + (ε − 1)·t₀ is an integer for a lattice vector l
    (Petříček, Fuksa & Dušek 2010, *Acta Cryst.* A66, 649, eq. (14)), θ carried."""
    n = [c.denominator for c in case.q]
    found = []
    for op in case.group.all_operations():
        for cell in product(*(range(k) for k in n)):
            v = [t + c for t, c in zip(op.translation, cell, strict=True)]
            x4 = op.delta - sum(a * b for a, b in zip(case.q, v, strict=True))
            if (x4 + (op.epsilon - 1) * t0).denominator == 1:
                rot = [[Fraction(op.rotation[i][j] * n[j], n[i]) for j in range(3)]
                       for i in range(3)]
                found.append(MagneticOperator.build(
                    [[int(x) for x in row] for row in rot],
                    [x / k for x, k in zip(v, n, strict=True)], op.theta))
    return MagneticGroup.from_operations(found)


def commensurate_f2(child: Phase, hkl: np.ndarray) -> np.ndarray:
    """``magnetic_f2`` with no average: each row its own orbit."""
    cell = child.cell.lengths_angles()
    sites = compile_magnetic_sites(child, compile_phase_sites(child, None, neutron=True).ops)
    basis = np.linalg.inv(np.linalg.cholesky(np.array(
        [[cell[i] * cell[j] * (1.0 if i == j else np.cos(np.radians(cell[6 - i - j])))
          for j in range(3)] for i in range(3)])))
    stol = 0.5 * np.linalg.norm(hkl @ basis.T, axis=1)
    return magnetic_f2(
        hkl, np.arange(len(hkl)), np.ones(len(hkl)), stol, sites, cell,
        [np.array([a.x.value, a.y.value, a.z.value]) for a in child.atoms],
        [a.occ.value for a in child.atoms], [a.biso.value for a in child.atoms],
        [dofs_from_moment(sites.frames[j], cell, a.moment.values())
         for j, a in enumerate(child.atoms)])


def grid(n, reach=2) -> np.ndarray:
    hkl = np.array(list(product(*(range(-reach * int(k), reach * int(k) + 1) for k in n))))
    return hkl[np.any(hkl != 0, axis=1)]


def coherent_f2(case: Case, n, hkl, t0: float, orders=3):
    """|Σ F⊥(h, m)·exp(−2πi m t₀)|² over the satellites on each supercell row."""
    q = [Fraction(c) for c in case.q]
    rows, where, phases = [], [], []
    for i, big in enumerate(hkl):
        for m in range(-orders, orders + 1):
            h = [Fraction(int(b), int(k)) - m * c for b, k, c in zip(big, n, q, strict=True)]
            if all(x.denominator == 1 for x in h):
                rows.append([int(x) for x in h] + [m])
                where.append(i)
                phases.append(np.exp(-2j * np.pi * m * t0))
    got = modulated_magnetic_structure_factors(
        case.group, [float(v) for v in case.lambdas], case.cell, case.moments, rows)
    total = np.zeros((len(hkl), 3), dtype=complex)
    np.add.at(total, where, np.array(phases)[:, None] * got.f_perpendicular)
    return (np.abs(total) ** 2).sum(axis=1)


def misfit(case: Case, t0: float, orders=3, **kw) -> float:
    """The largest row error, over the largest |F⊥|²."""
    child, n = supercell(case, t0, **kw)
    hkl = grid(n, 1 if np.prod(n) > 5 else 2)
    want = commensurate_f2(child, hkl) / float(np.prod(n)) ** 2
    return float(np.abs(coherent_f2(case, n, hkl, t0, orders) - want).max() / want.max())


@pytest.fixture
def conjugated(monkeypatch):
    """The planted fault: (C − iS)/2 at +mq."""
    right = mod._satellite_amplitude
    monkeypatch.setattr(mod, "_satellite_amplitude", lambda w, sign: right(w, -sign))


@pytest.mark.parametrize("t0", [0.0, 0.137])
@pytest.mark.parametrize("name", CASES)
def test_the_satellites_add_up_to_the_magnetic_supercell(name, t0):
    assert misfit(CASES[name], t0) < 1e-10


@pytest.mark.parametrize("name", CASES)
def test_the_supercell_sees_the_conjugate_on_two_orbits(name, conjugated):
    assert misfit(CASES[name], 0.137) > 1e-2


def test_one_atom_does_not_see_the_conjugate(monkeypatch):
    """Why the cases above have two orbits: on one atom the fault is silent,
    also where the moment turns and its coefficient does change."""
    right = mod._satellite_amplitude
    for fault in (False, True):
        if fault:
            monkeypatch.setattr(mod, "_satellite_amplitude", lambda w, sign: right(w, -sign))
        assert misfit(CENTRIC, 0.137) < 1e-10
        assert misfit(HELIX, 0.137) < 1e-10


@pytest.mark.parametrize("name, fault", [
    ("Pm (a,0,g)", "polar"), ("P-4 (0,0,g)", "polar"),
    ("P2 (1/2,0,g)", "theta"), ("P-4 (0,0,g)", "theta"),
    ("P4 (0,0,g)", "transposed"), ("P3 (0,0,g)", "transposed"),
    ("P222 (a,0,0)", "delta"), ("P4 (0,0,g)", "-delta"), ("P2 (1/2,0,g)", "M"),
])
def test_the_supercell_sees_a_wrong_symmetry_action(name, fault, monkeypatch):
    case, right = CASES[name], mod._op_arrays
    ops = case.group.all_operations()
    turn = {
        "polar": lambda o: o.theta * np.array(o.rotation, dtype=float),
        "theta": lambda o: o.determinant * np.array(o.rotation, dtype=float),
        "transposed": lambda o: o.theta * o.determinant * np.array(o.rotation, dtype=float).T,
    }.get(fault)
    if turn is not None:
        monkeypatch.setattr(mod, "_axial_matrices", lambda g: np.array([turn(o) for o in ops]))
    else:
        change = {"delta": lambda a: {"delta": 0 * a.delta},
                  "-delta": lambda a: {"delta": -a.delta},
                  "M": lambda a: {"m_row": 0 * a.m_row}}[fault]
        monkeypatch.setattr(mod, "_op_arrays", lambda g: dataclasses.replace(
            right(g), **change(right(g))))
    assert misfit(case, 0.137) > 1e-2


@pytest.mark.parametrize("t0, order", [(Fraction(0), 16), (Fraction(1, 8), 16),
                                       (Fraction(1, 16), 8)])
def test_a_supercell_stated_in_its_own_magnetic_group(t0, order):
    """The child's group, and not a list of moments, makes the rest of the cell."""
    child = section_group(P222, t0)
    assert len(child.all_operations()) == order // 2
    assert misfit(P222, float(t0), symbol="P 2 2 2", child_group=child) < 1e-10


def test_the_section_is_part_of_the_supercell():
    """Moments of one section under another section's group are another structure."""
    child = section_group(P222, Fraction(0))
    assert misfit(P222, 1 / 16, symbol="P 2 2 2", child_group=child) > 1e-2


def test_a_constant_moment_alone_is_the_k_zero_structure():
    case = CASES["P-4 (0,0,g)"]
    still = dataclasses.replace(case, lam=Fraction(0), moments=tuple(
        dataclasses.replace(a, waves=()) for a in CONE))
    assert misfit(still, 0.0) < 1e-12


def test_a_cone_needs_its_constant_moment():
    """The declared k = 0 part is what the main reflections measure."""
    case = CASES["P4 (0,0,g)"]
    rows = [[1, 0, 1, 0], [1, 0, 1, 1], [1, 0, 1, -1]]
    flat = tuple(dataclasses.replace(a, constant=(0.0, 0.0, 0.0)) for a in case.moments)
    cone, wave_only = (modulated_magnetic_structure_factors(
        case.group, 0.2137, case.cell, m, rows).f_squared for m in (case.moments, flat))
    assert cone[0] > 0.0 and wave_only[0] == 0.0
    assert np.allclose(cone[1:], wave_only[1:], rtol=1e-12)


# --------------------------------------------------------------------------
# symmetry at an irrational q

LAM = {"P2 (1/2,0,g)": (0.3412,), "Pm (a,0,g)": (0.2496, -0.1231)}
HKLM = np.array([r for r in product(range(-2, 3), range(-2, 3), range(-2, 3), range(-3, 4))
                 if any(r)])


def at(name, moments=None, rows=HKLM, **kw):
    case = CASES[name]
    return modulated_magnetic_structure_factors(
        case.group, LAM.get(name, (0.2137,)), case.cell, moments or case.moments, rows, **kw)


@pytest.mark.parametrize("name", CASES)
def test_a_row_the_group_forbids_is_zero_and_one_it_allows_is_not(name):
    """Read on the part of M a neutron sees, not on M: they differ along Q."""
    _, whole, seen = superspace_allowed(CASES[name].group, HKLM)
    got = at(name)
    size = got.f_squared / got.f_squared.max()
    assert size[~seen].max(initial=0.0) < 1e-24
    assert (size[seen] > 1e-12).all()
    assert (np.abs(got.f[whole & ~seen]).max(axis=1, initial=0.0) > 1e-6).all()


def test_the_cases_hold_rows_with_a_moment_only_along_q():
    """So the test above can tell the two labels apart."""
    _, whole, seen = superspace_allowed(CASES["P4 (0,0,g)"].group, HKLM)
    assert (whole & ~seen).any()


@pytest.mark.parametrize("name", CASES)
def test_one_row_stands_for_its_orbit_and_its_friedel_opposite(name):
    want = at(name).f_squared
    for op in CASES[name].group.operations:
        h = (HKLM[:, :3] @ np.array(op.rotation)
             + HKLM[:, 3:] * np.array(op.m))
        image = np.column_stack([h, op.epsilon * HKLM[:, 3]])
        for sign in (1, -1):
            assert np.allclose(at(name, rows=sign * image).f_squared, want, rtol=0,
                               atol=1e-12 * want.max())


@pytest.mark.parametrize("name", CASES)
def test_a_row_times_its_multiplicity_is_the_sum_over_its_orbit(name):
    """The multiplicity ``satellite_rows`` gives counts Friedel opposites too."""
    case, lam = CASES[name], LAM.get(name, (0.2137,))
    # to d = 1.93 Å; no index of these cells passes 5 there
    table = satellite_rows(case.group, case.cell, 1.0, (0.0, 30.0), lambdas=lam)
    rows = np.array([[*h, m] for h in product(range(-6, 7), repeat=3) for m in (-1, 1)])
    whole = at(name, rows=rows)
    inside = whole.d >= table.d.min() * (1 - 1e-9)
    assert np.sum(table.multiplicity) == inside.sum()
    total = whole.f_squared[inside].sum()
    one = at(name, rows=table.hklm).f_squared
    assert np.isclose(one @ table.multiplicity, total, rtol=1e-10)


@pytest.mark.parametrize("name, site", [
    ("P222 (a,0,0)", (0.13, 0.0, 0.0)), ("P4 (0,0,g)", (0.0, 0.0, 0.31)),
    ("P3 (0,0,g)", (1 / 3, 2 / 3, 0.31)), ("Pm (a,0,g)", (0.13, 0.5, 0.31)),
    ("P-4 (0,0,g)", (0.0, 0.5, 0.31)), ("P2 (1/2,0,g)", (0.5, 0.0, 0.31)),
    ("P2 (1/2,0,g)", (0.2, 0.3, 0.31)),
])
def test_a_special_position_carries_the_waves_the_group_allows(name, site):
    """Each member of the orbit with its own wave in P 1 gives the same sum, and a
    wave outside the allowed space is refused with the nearest one inside it."""
    case, free = CASES[name], CASES[name].group.q.free
    basic = OperatorGroup("basic", case.group.basic_xyz())
    allowed = allowed_waves(case.group, site, space_group=basic, harmonic=1, kind="magnetic")
    assert allowed.n_free > 0
    params = np.random.default_rng(1).normal(size=allowed.n_free)
    cos, sin = np.tensordot(params, allowed.basis, axes=1)
    lam = LAM.get(name, (0.2137,))
    got = modulated_magnetic_structure_factors(
        case.group, lam, case.cell, ModulatedMoment("Fe3+", site, wave(1, cos, sin)), HKLM)
    assert got.multiplicity == (len(allowed.orbit),)
    p1 = SuperspaceGroup.from_operations(
        ModulationVector(rational=case.group.q.rational, free=free), ["x1,x2,x3,x4"])
    want = modulated_magnetic_structure_factors(p1, lam, case.cell, [
        ModulatedMoment("Fe3+", m.position, wave(1, *c))
        for m, c in zip(allowed.orbit, allowed.coefficients(params), strict=True)], HKLM)
    assert np.abs(got.f - want.f).max() < 1e-12 * np.abs(want.f).max()
    if allowed.n_free == 6:
        return
    outside = np.array([cos, sin]) + np.array([[0.3, -0.2, 0.5], [0.1, 0.7, -0.4]])
    with pytest.raises(ValueError, match="nearest the site allows") as hit:
        modulated_magnetic_structure_factors(
            case.group, lam, case.cell, ModulatedMoment("Fe3+", site, wave(1, *outside)), HKLM)
    near = ast.literal_eval("(" + re.search(r"is cos=(.*)$", str(hit.value))[1]
                            .replace("sin=", "") + ")")
    modulated_magnetic_structure_factors(
        case.group, lam, case.cell, ModulatedMoment("Fe3+", site, wave(1, *near)), HKLM)


def test_components_along_unequal_axes_an_operation_mixes():
    """R acts on contravariant components: C-centred axes and their primitive cell,
    whose 2-fold takes a' into c' of another length, are one crystal."""
    a, b, c = 6.0, 5.0, 9.0
    cos, sin = np.array([1.0, -0.6, 2.0]), np.array([0.3, 1.7, -0.8])
    big = group(((0, 1, 0),), ["-x1,x2,-x3,x4+1/2"])
    # a' = a, b' = b, c' = a + c: x = x' + z', z = z'
    p = np.array([[1, 0, 1], [0, 1, 0], [0, 0, 1]], dtype=float)
    small = group(((0, 1, 0),), ["-x1,x2,-x3,x4+1/2"])
    lengths = np.array([a, b, np.hypot(a, c)])
    cell = (a, b, lengths[2], 90.0, np.degrees(np.arccos(a / lengths[2])), 90.0)
    x = np.array([0.13, 0.21, 0.17])
    inv = np.linalg.inv(p)

    def restated(v):
        return tuple(inv @ (np.array(v) / (a, b, c)) * lengths)
    rows = HKLM[:, :3] @ p
    f1 = modulated_magnetic_structure_factors(
        big, 0.2137, (a, b, c, 90, 90, 90), ModulatedMoment("Fe3+", x, wave(1, cos, sin)), HKLM)
    f2 = modulated_magnetic_structure_factors(
        small, 0.2137, cell, ModulatedMoment("Fe3+", inv @ x, wave(
            1, restated(cos), restated(sin))), np.column_stack([rows, HKLM[:, 3]]))
    assert np.allclose(f1.f_squared, f2.f_squared, rtol=0, atol=1e-12 * f1.f_squared.max())


# --------------------------------------------------------------------------
# derivatives

TRICLINIC = group(((1, 0, 0), (0, 1, 0), (0, 0, 1)), ["-x1,-x2,-x3,-x4+1/2"])
FULL = (CONE[0], dataclasses.replace(
    CONE[1], biso=None, u6=(.01, .012, .009, .002, -.001, .003)))
TRI_CELL, TRI_LAM = (5.1, 6.3, 7.4, 82.0, 97.0, 105.0), (0.2137, 0.341, -0.127)


def moved(name: str, step: float):
    """(lambdas, cell, moments) with the parameter ``name`` moved by ``step``."""
    lam, cell, moments = list(TRI_LAM), list(TRI_CELL), list(FULL)
    head, *rest = re.sub(r"\[(\d+)\]", r".\1", name).split(".")
    if head == "lambdas":
        lam[int(rest[0])] += step
    elif head == "cell":
        cell[("a", "b", "c", "alpha", "beta", "gamma").index(rest[0])] += step
    else:
        a = moments[int(rest[0])]

        def bump(values, i):
            return tuple(v + step * (k == i) for k, v in enumerate(values))
        what = rest[1]
        if what in "xyz":
            new = {"xyz": bump(a.xyz, "xyz".index(what))}
        elif what == "constant":
            new = {"constant": bump(a.constant, "xyz".index(rest[2]))}
        elif what in ("occupancy", "biso"):
            new = {what: getattr(a, what) + step}
        elif what.startswith("u"):
            new = {"u6": bump(a.u6, ("u11", "u22", "u33", "u12", "u13", "u23").index(what))}
        else:
            new = {"waves": tuple(
                dataclasses.replace(w, **{rest[2]: bump(getattr(w, rest[2]), "xyz".index(rest[3]))})
                if w.coeff == (int(what),) else w for w in a.waves)}
        moments[int(rest[0])] = dataclasses.replace(a, **new)
    return lam, cell, moments


def difference_errors() -> dict[str, float]:
    rows = HKLM[::5]                            # not 7, which would keep one order m
    assert set(rows[:, 3]) == set(range(-3, 4))
    lam, cell, moments = moved("lambdas.0", 0.0)
    got = modulated_magnetic_structure_factors(
        TRICLINIC, lam, cell, moments, rows, derivatives=True)
    out = {}
    for k, name in enumerate(got.derivatives.names):
        h = 1e-3
        f = [modulated_magnetic_structure_factors(TRICLINIC, *moved(name, s * h), rows)
             for s in (-2, -1, 1, 2)]
        for tag, value, column in (
                ("F", [x.f_perpendicular for x in f], got.derivatives.f_perpendicular[k]),
                ("F2", [x.f_squared for x in f], got.d_f_squared()[k])):
            want = (value[0] - 8 * value[1] + 8 * value[2] - value[3]) / (12 * h)
            out[f"{name} {tag}"] = float(np.abs(column - want).max() / np.abs(want).max())
    return out


def test_every_derivative_is_the_central_difference():
    errors = difference_errors()
    assert len(errors) == 2 * (26 + 19 + 3 + 6)   # atom 0, atom 1, q, cell
    assert max(errors.values()) < 1e-6, max(errors, key=errors.get)


def test_the_difference_sees_a_form_factor_held_fixed(monkeypatch):
    """The planted fault: q and the cell move s, and f with it."""
    monkeypatch.setattr(mod, "_d_magnetic_form_factor", lambda ion, s, g: 0.0 * s)
    errors = difference_errors()
    wrong = {n.split(" ")[0] for n, e in errors.items() if e > 1e-3}
    assert wrong == {n.split(" ")[0] for n in errors if n.startswith(("lambdas", "cell"))}


def test_the_slope_of_every_form_factor():
    s = np.concatenate([np.linspace(0.013, 1.2, 60), np.linspace(1.21, 5.9, 60)])
    h = 1e-3
    for ion in magnetic_ions():
        for g in (2.0, 1.2):
            f = [magnetic_form_factor(ion, s + k * h, g) for k in (-2, -1, 1, 2)]
            want = (f[0] - 8 * f[1] + 8 * f[2] - f[3]) / (12 * h)
            assert np.abs(_d_magnetic_form_factor(ion, s, g) - want).max() < 1e-6, ion


def test_no_derivatives_unless_asked():
    got = at("P222 (a,0,0)")
    assert got.derivatives is None
    with pytest.raises(ValueError, match="derivatives=True"):
        got.d_f_squared()


# --------------------------------------------------------------------------
# conventions a caller can get wrong, and refusals

def test_an_amplitude_counted_from_the_cell_origin_is_another_structure():
    """The likeliest misuse, which no check can see: S of exp(−2πi q·R_l) given as
    this wave.  The docstring's conversion gives the structure back."""
    q, cell = (0.2137, 0.0, 0.0), (5.1, 6.3, 7.4, 90, 90, 90)
    p1 = group(((1, 0, 0),), [])
    waves = [np.array([[1.1, -0.6, 2.0], [0.3, 1.7, -0.8]]),
             np.array([[-2.0, 3.1, 0.7], [1.5, 0.2, 4.0]])]
    sites = [(0.13, 0.21, 0.17), (0.41, 0.33, 0.72)]

    def f2(given):
        return modulated_magnetic_structure_factors(p1, q[0], cell, [
            ModulatedMoment("Fe3+", r, wave(1, *w)) for r, w in zip(sites, given, strict=True)],
            HKLM).f_squared
    s = [0.5 * (w[0] + 1j * w[1]) * np.exp(-2j * np.pi * np.dot(q, r))
         for w, r in zip(waves, sites, strict=True)]
    want = f2(waves)
    raw = f2([(2 * v.real, 2 * v.imag) for v in s])
    assert np.abs(raw - want).max() > 0.05 * want.max()
    t = [v * np.exp(2j * np.pi * np.dot(q, r)) for v, r in zip(s, sites, strict=True)]
    assert np.allclose(f2([(2 * v.real, 2 * v.imag) for v in t]), want, rtol=1e-12)


def test_a_site_just_off_an_axis_warns_and_a_rounded_one_does_not():
    """(0.333, 0.667) on a 3-fold axis is three atoms, and nine times |F|²."""
    case = CASES["P3 (0,0,g)"]

    def call(x, y):
        return modulated_magnetic_structure_factors(
            case.group, 0.2137, case.cell, ModulatedMoment("Fe3+", (x, y, 0.31)),
            [[1, 0, 1, 1]]).multiplicity
    with pytest.warns(UserWarning, match=r"moments\[0\].*0\.333"):
        assert call(0.333, 0.667) == (3,)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert call(0.3333, 0.6667) == call(1 / 3, 2 / 3) == (1,)
        assert call(0.13, 0.21) == (3,)


def test_held_images_make_a_step_off_the_axis_smooth():
    """Found again at each step, one atom on the 3-fold axis becomes three."""
    case, (x, y, z) = CASES["P3 (0,0,g)"], (1 / 3, 2 / 3, 0.31)
    rows = [[1, 0, 1, 1], [2, 1, 0, -1], [0, 1, 2, 3]]
    allowed = allowed_waves(case.group, (x, y, z), space_group=OperatorGroup(
        "basic", case.group.basic_xyz()), harmonic=1, kind="magnetic")
    cos, sin = np.tensordot(np.arange(1.0, allowed.n_free + 1), allowed.basis, axes=1)

    def call(step=0.0, bump=0.0, **kw):
        return modulated_magnetic_structure_factors(case.group, 0.2137, case.cell, ModulatedMoment(
            "Fe3+", (x + step, y, z), wave(1, cos + [bump, 0.0, 0.0], sin)), rows, **kw)
    on = call(derivatives=True)
    assert on.multiplicity == (1,) and len(on.images[0]) == 1
    held = {"images": on.images}
    assert np.array_equal(call(**held).f, on.f)
    assert call(2e-3).multiplicity == (3,)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for name, change in (("x", "step"), ("1.cos.x", "bump")):
            f = [call(**{change: k * 1e-3}, **held).f_perpendicular for k in (-2, -1, 1, 2)]
            want = (f[0] - 8 * f[1] + 8 * f[2] - f[3]) / 12e-3
            column = on.derivatives.f_perpendicular[on.derivatives.names.index(f"moments[0].{name}")]
            assert np.abs(want).max() > 0.1
            assert np.abs(column - want).max() < 1e-8 * np.abs(want).max()
    with pytest.raises(ValueError, match="leaves the atom in place"):
        call(bump=1e-3)


@pytest.mark.parametrize("images, words", [
    ([[0], [0]], "2 entries for 1 atoms"), ([[0, 0]], "does not name"), ([[99]], "does not name")])
def test_images_of_another_call_are_refused(images, words):
    with pytest.raises(ValueError, match=words):
        modulated_magnetic_structure_factors(ORTHO, 0.2137, ORTHO_CELL, [FE], [[1, 0, 0, 1]],
                                             images=images)


def test_the_form_factor_used_is_named():
    got = at("P222 (a,0,0)")
    assert len(got.form_factors) == 2
    assert "<j0> only" in got.form_factors[0] and "g = 1.25" in got.form_factors[1]


FE = ModulatedMoment("Fe3+", (0.1, 0.2, 0.3), wave(1, (1, 0, 0), (0, 1, 0)))
ORTHO_CELL = (5.1, 6.3, 7.4, 90, 90, 90)


@pytest.mark.parametrize("change, error, words", [
    ({"lambdas": Fraction(1, 4)}, ValueError, "commensurate"),
    ({"group": "P 2 2 2"}, TypeError, "SuperspaceGroup"),
    ({"hklm": [[1, 0, 0, 1], [0, 0, 0, 0]]}, ValueError, "Q = 0"),
    # 10(0.1 + 0.2) is 3 plus one rounding error, and a direction made of that is noise
    ({"lambdas": 0.1 + 0.2, "hklm": [[-3, 0, 0, 10]]}, ValueError, "Q = 0"),
    ({"hklm": [[1, 0, 0]]}, ValueError, "rows"),
    ({"cell": (5.1, 6.3, 7.4, 90, 95, 90)}, ValueError, "contradict"),
    ({"moments": [dataclasses.replace(FE, ion="Fe")]}, ValueError, "states no oxidation"),
    ({"moments": [dataclasses.replace(FE, ion="Ho3+")]}, ValueError, "ModulatedMoment.g"),
    ({"moments": [ModulatedMoment("Fe3+", (0.1, 0.0, 0.0), u6=(.01, .01, .01, .004, 0, 0))]},
     ValueError, r"^moments\[0\] .*changes u6"),
    ({"group": group(((1, 0, 0),), ["x1,x2,x3,x4,-1"]), "moments": [FE]}, ValueError,
     "no moment of any order"),
    ({"moments": [dataclasses.replace(FE, constant=(1, 0, 0))]}, ValueError,
     "odd harmonics only"),
    ({"moments": [dataclasses.replace(FE, waves=(wave(2, (1, 0, 0), (0, 0, 0)),))]},
     ValueError, "odd harmonics only"),
    ({"moments": [ModulatedAtom("Fe", (0.1, 0.2, 0.3), waves=(
        FourierWave("displacive", (1,), (0.01, 0, 0), (0, 0, 0)),))]}, TypeError,
     "position or occupation is modulated"),
])
def test_what_it_cannot_honour_is_refused_by_name(change, error, words):
    call = {"group": ORTHO, "lambdas": 0.2137, "cell": ORTHO_CELL, "moments": [FE],
            "hklm": [[1, 0, 0, 1]], **change}
    with pytest.raises(error, match=words):
        modulated_magnetic_structure_factors(**call)


@pytest.mark.parametrize("make, words", [
    (lambda: wave(0, (1, 0, 0), (0, 0, 0)), "ModulatedMoment.constant"),
    (lambda: MomentWave((1, 1), (1, 0, 0), (0, 0, 0)), "d = 1"),
    (lambda: wave(1, (1, 0), (0, 0, 0)), "3 numbers"),
    (lambda: wave(1, (np.nan, 0, 0), (0, 0, 0)), "not finite"),
    (lambda: dataclasses.replace(FE, waves=FE.waves * 2), "two waves of order 1"),
    (lambda: MomentWave((np.nan,), (1, 0, 0), (0, 0, 0)), "MomentWave.coeff"),
    (lambda: MomentWave("x", (1, 0, 0), (0, 0, 0)), "MomentWave.coeff"),
    (lambda: dataclasses.replace(FE, g="large"), "ModulatedMoment.g"),
    (lambda: dataclasses.replace(FE, g=-1.0), "ModulatedMoment.g"),
    (lambda: dataclasses.replace(FE, biso=1.0, u6=(.01,) * 6), "one displacement"),
])
def test_a_moment_that_is_not_one_is_refused(make, words):
    with pytest.raises(ValueError, match=words):
        make()


def test_an_order_may_be_a_bare_number():
    assert MomentWave(1, (1, 0, 0), (0, 0, 0)) == MomentWave(1.0, (1, 0, 0), (0, 0, 0))


@pytest.mark.parametrize("moments", [[], list(CONE)])
def test_no_rows_is_an_empty_answer(moments):
    ops = CASES["P4 (0,0,g)"]
    got = modulated_magnetic_structure_factors(
        ops.group, 0.2137, ops.cell, moments, np.zeros((0, 4)), derivatives=True)
    assert got.f_squared.shape == (0,) and got.f_perpendicular.shape == (0, 3)
    assert got.d_f_squared().shape == (len(got.derivatives.names), 0)


@pytest.mark.parametrize("size", [1e-7, 1e-4, 1.0, 30.0])
def test_the_amplitude_a_refusal_proposes_is_accepted(size):
    """Also for a small starting moment."""
    case = CASES["P3 (0,0,g)"]

    def call(cos, sin):
        modulated_magnetic_structure_factors(case.group, 0.2137, case.cell, ModulatedMoment(
            "Fe3+", (1 / 3, 2 / 3, 0.31), wave(1, cos, sin)), [[1, 0, 1, 1]])
    with pytest.raises(ValueError, match="nearest the site allows") as hit:
        call(size * np.array([0.7, -0.2, 0.5]), size * np.array([0.1, 0.7, -0.4]))
    near = re.search(r"is cos=(\[.*?\]), sin=(\[.*?\])", str(hit.value))
    call(*(ast.literal_eval(x) for x in near.groups()))
