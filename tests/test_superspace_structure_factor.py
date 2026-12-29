"""The nuclear structure factor of a (3+1)D modulated crystal.

Each check has an oracle that does not share the module's arithmetic, and a
planted fault that must turn it red:

* **an explicit supercell**: a rational q makes an ordinary 3D crystal of N
  cells, summed atom by atom from positions, with no integral and no transformed
  index.  Averaged over the section t it is the superspace structure factor
  (van Smaalen 2007, *Incommensurate Crystallography*, § 2.5); one section alone
  is not;
* **Bessel functions**: one harmonic gives J_m(2π|Q·U|) (Petříček, Eigner, Dušek
  & Čejchan 2016, *Z. Kristallogr.* 231, 301, eq. (4b));
* **the block wave**: sin(πmΔ)/(πm) (the same paper, eq. (4a));
* **the unmodulated structure factor** of ``structure_factor.py``, on special
  positions, with U^ij and dispersion;
* **the extinction rules** of ``satellites.superspace_allowed``;
* central differences, for the derivatives in every atom parameter, q and the cell.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import warnings
from dataclasses import replace
from fractions import Fraction

import gemmi
import numpy as np
import pytest
from scipy.special import jv

from rietx.crystallography.adp import reciprocal_axis_lengths, ustar_from_ucif
from rietx.crystallography.lattice import reciprocal_metric_tensor
from rietx.crystallography.neutron import b_coh
from rietx.crystallography.satellites import superspace_allowed
from rietx.crystallography.scattering import f0
from rietx.crystallography.structure_factor import (
    PhaseSites,
    select_orbit_ops,
    structure_factors_squared,
)
from rietx.crystallography.superspace import (
    Crenel,
    FourierWave,
    LegendreWave,
    ModulatedAtom,
    ModulationVector,
    SuperspaceGroup,
    family,
    modulated_structure_factors,
    parse_symbol,
)
from rietx.crystallography.superspace import structure_factor as mod

CELL = (6.2, 6.1, 10.4, 90.0, 95.0, 90.0)
LAM = (0.2496, -0.0231)
GROUP = parse_symbol("P2/m(α,0,γ)0s")
P1 = SuperspaceGroup.from_operations(
    ModulationVector(rational=(0, 0, 0), free=((1, 0, 0), (0, 1, 0), (0, 0, 1))),
    ["x1,x2,x3,x4"])
DISPERSION = {"Ba": -0.9 + 3.0j, "Ti": 0.3 + 0.6j, "O": 0.02 + 0.01j}


def fourier(n, cos, sin):
    return FourierWave("displacive", (n,), cos, sin)


def atoms() -> list[ModulatedAtom]:
    """One atom of each kind of modulation, all on the general position."""
    return [
        ModulatedAtom("Ba", (0.13, 0.21, 0.17), 0.9, u6=(.01, .012, .009, .002, -.001, .003),
                      crenel=Crenel(0.31, 0.42),
                      waves=(LegendreWave("displacive", 1, (0.03, -0.02, 0.015)),
                             LegendreWave("displacive", 2, (-0.01, 0.02, 0.01)),
                             fourier(1, (0.01, 0.0, -0.01), (0.0, 0.015, 0.005)))),
        ModulatedAtom("Ti", (0.41, 0.33, 0.72), 1.0, biso=0.6,
                      waves=(fourier(1, (0.02, -0.01, 0.01), (0.01, 0.03, -0.02)),
                             fourier(2, (0.0, 0.01, 0.0), (0.005, 0.0, 0.01)))),
        ModulatedAtom("O", (0.72, 0.11, 0.35), 0.7,
                      waves=(FourierWave("occupational", (1,), 0.15, -0.1),
                             fourier(1, (0.01, 0.02, 0.0), (0.0, -0.01, 0.01)))),
    ]


def rows(n=60, m=3, seed=0) -> np.ndarray:
    out = np.random.default_rng(seed).integers(-4, 5, (n, 4))
    out[:, 3] = np.arange(n) % (2 * m + 1) - m
    return out[np.any(out != 0, axis=1)]


# --------------------------------------------------------------------------
# an explicit supercell

def supercell_average(group, q, n_cells, cell, asym, hklm, *, sections=None, along_b=1):
    """Σ over the atoms of ``n_cells`` real cells, times e^{2πi m t}, over t.

    Every image is an atom with a position, an interval and a displacement
    computed from x₄ in its own frame; the average over t in (0, 1/N) is taken
    piece by piece between the values where an atom enters or leaves.
    """
    h = np.asarray(hklm, dtype=float)
    big_q = h[:, :3] + h[:, 3:] * q
    g = np.asarray(reciprocal_metric_tensor(*cell))
    stol = 0.5 * np.sqrt(np.einsum("ni,ij,nj->n", big_q, g, big_q))
    astar = np.asarray(reciprocal_axis_lengths(*cell))
    images, edges = [], [0.0, 1.0 / n_cells]
    for a in asym:
        for op in group.all_operations():
            rot = np.array(op.rotation, dtype=float)
            r = rot @ a.xyz + np.array([float(x) for x in op.translation])
            shift = float(np.dot(op.m, a.xyz) + float(op.delta))
            f = np.asarray(f0(a.species, stol)) * a.occupancy
            if a.u6 is not None:
                u = rot @ np.asarray(ustar_from_ucif(a.u6, astar)) @ rot.T
                f = f * np.exp(-2 * np.pi**2 * np.einsum("ni,ij,nj->n", big_q, u, big_q))
            elif a.biso is not None:
                f = f * np.exp(-a.biso * stol**2)
            images.append((a, rot, op.epsilon, r, shift, f))
            if a.crenel is not None:
                for side in (-0.5, 0.5):
                    x4 = op.epsilon * a.crenel.centre + shift + side * a.crenel.width
                    edges.append((x4 - q @ r) % (1.0 / n_cells))
    if sections is None:
        edges = np.unique(np.round(edges, 13))
        x, w = np.polynomial.legendre.leggauss(12)
        half = 0.5 * np.diff(edges)[:, None]
        t = (0.5 * (edges[1:] + edges[:-1])[:, None] + half * x).ravel()
        weight = (half * w * n_cells).ravel()
    else:
        t, weight = np.array(sections), np.full(len(sections), 1.0 / len(sections))
    total = np.zeros(len(h), dtype=complex)
    for a, rot, eps, r, shift, f in images:
        for n in range(n_cells):
            place = r + np.array([n // along_b, n % along_b, 0.0])
            x4 = eps * (q @ place + t - shift)
            present, u = np.ones(len(t)), np.zeros((len(t), 3))
            xi = None
            if a.crenel is not None:
                off = (x4 - a.crenel.centre + 0.5) % 1.0 - 0.5
                xi = 2.0 * off / a.crenel.width
                present = (np.abs(xi) < 1.0).astype(float)
            for wave in a.waves:
                if isinstance(wave, LegendreWave):
                    p = {1: xi, 2: 1.5 * xi**2 - 0.5}[wave.order]
                    u = u + np.outer(p, wave.coefficients)
                    continue
                angle = 2 * np.pi * wave.coeff[0] * x4
                value = np.outer(np.cos(angle), wave.cos) + np.outer(np.sin(angle), wave.sin)
                if wave.kind == "occupational":
                    present = present + value[:, 0] / a.occupancy
                else:
                    u = u + value
            phase = big_q @ (place + u @ rot.T).T + np.outer(h[:, 3], t)
            total += f / n_cells * (np.exp(2j * np.pi * phase) @ (present * weight))
    return total


@pytest.mark.parametrize("p, n", [(1, 4), (2, 7), (4, 17)])
def test_the_average_over_sections_of_an_explicit_supercell(p, n):
    hklm = rows()
    got = modulated_structure_factors(GROUP, (p / n, 0.0), CELL, atoms(), hklm, nodes=64)
    want = supercell_average(GROUP, np.array([p / n, 0, 0]), n, CELL, atoms(), hklm)
    scale = np.abs(want).max()
    assert scale > 20.0
    assert np.abs(got.f - want).max() < 1e-10 * scale


def test_the_supercell_average_where_q_has_a_rational_component(monkeypatch):
    """q = (2/7, 1/2, 0): the mirror and the twofold carry M = (0, -1, 0).

    Fourteen cells, 7 along a by 2 along b.  Dropping M or its sign must show."""
    line = ModulationVector(rational=(0, Fraction(1, 2), 0), free=((1, 0, 0),))
    group = SuperspaceGroup.from_operations(
        line, ["x1,x2,x3,x4", "x1,-x2,x3,-x2+x4", "x1,-x2,-x3,-x2+x4", "x1,x2,-x3,x4"])
    assert any(any(op.m) for op in group.operations)
    cell, hklm = (6.2, 6.1, 10.4, 90.0, 90.0, 90.0), rows()

    def error():
        got = modulated_structure_factors(group, 2 / 7, cell, atoms(), hklm, nodes=64)
        return np.abs(got.f - want).max() / np.abs(want).max()

    want = supercell_average(group, np.array([2 / 7, 0.5, 0]), 14, cell, atoms(), hklm, along_b=2)
    assert error() < 1e-10
    right = mod._op_arrays
    for sign in (0.0, -1.0):
        monkeypatch.setattr(mod, "_op_arrays", lambda g, sign=sign: replace(
            right(g), m_row=sign * right(g).m_row))
        assert error() > (1e-2 if sign == 0.0 else 1e-10)


def test_the_supercell_sees_a_displacement_multiplied_by_h_in_place_of_big_q(monkeypatch):
    """The planted fault: main reflections pass it, every satellite order fails."""
    q = np.array([0.25, 0.0, 0.0])
    hklm = rows(120)
    want = supercell_average(GROUP, q, 4, CELL, atoms(), hklm)
    right = mod._integrate
    monkeypatch.setattr(mod, "_integrate", lambda atom, big_q, m, n, d:
                        right(atom, big_q - m[:, None] * q, m, n, d))
    bad = modulated_structure_factors(GROUP, (0.25, 0.0), CELL, atoms(), hklm, nodes=64)
    error = np.abs(bad.f - want) / np.abs(want).max()
    order = np.abs(hklm[:, 3])
    assert error[order == 0].max() < 1e-10
    for m in (1, 2, 3):
        assert error[order == m].max() > 1e-3


def test_one_section_is_not_the_average():
    """Why a commensurate q is refused: its intensities depend on t."""
    hklm, q = rows(), np.array([0.25, 0.0, 0.0])
    a, b = (np.abs(supercell_average(GROUP, q, 4, CELL, atoms(), hklm, sections=[t]))
            for t in (0.01, 0.13))
    assert np.abs(a - b).max() > 0.05 * a.max()


# --------------------------------------------------------------------------
# closed forms

def test_one_harmonic_is_a_bessel_function():
    cos, sin = np.array([0.05, -0.02, 0.03]), np.array([-0.01, 0.04, 0.02])
    r, lam, cell = np.array([0.13, 0.27, 0.41]), (0.3412, 0.4091, 0.2752), (6, 7, 8, 91, 97, 102)
    hklm = rows(200, m=5)
    got = modulated_structure_factors(
        P1, lam, cell, [ModulatedAtom("Ti", tuple(r), waves=(fourier(1, cos, sin),))], hklm)
    big_q = hklm[:, :3] + hklm[:, 3:] * np.array(lam)
    m = hklm[:, 3]
    z = 2 * np.pi * np.hypot(big_q @ cos, big_q @ sin)
    phi = np.arctan2(big_q @ sin, big_q @ cos)
    want = (np.asarray(f0("Ti", 0.5 / got.d)) * np.exp(2j * np.pi * hklm[:, :3] @ r)
            * 1j**m * jv(m, z) * np.exp(1j * m * phi))
    assert z.max() > 2.0
    assert np.abs(got.f - want).max() < 1e-12 * np.abs(want).max()


def test_a_crenel_and_an_occupation_harmonic_have_closed_forms():
    hklm = np.array([[1, 0, 2, m] for m in range(-4, 5)])
    m = hklm[:, 3]
    lam, cell = (0.21, 0.33, 0.17), (6, 7, 8, 90, 90, 90)
    c, w, r = 0.37, 0.28, (0.1, 0.2, 0.3)
    got = modulated_structure_factors(
        P1, lam, cell, [ModulatedAtom("Ti", r, 0.8, crenel=Crenel(c, w))], hklm,
        radiation="neutron")
    head = b_coh("Ti") * np.exp(2j * np.pi * hklm[:, :3] @ np.array(r))
    want = head * 0.8 * w * np.sinc(m * w) * np.exp(2j * np.pi * m * c)
    assert np.abs(got.f - want).max() < 1e-13
    got = modulated_structure_factors(
        P1, lam, cell, [ModulatedAtom("Ti", r, 0.8, waves=(
            FourierWave("occupational", (2,), 0.3, -0.2),))], hklm, radiation="neutron")
    coefficient = {0: 0.8, 2: 0.15 - 0.1j, -2: 0.15 + 0.1j}
    want = head * np.array([coefficient.get(k, 0.0) for k in m])
    assert np.abs(got.f - want).max() < 1e-13


# --------------------------------------------------------------------------
# what it reduces to, and its symmetry

@pytest.mark.parametrize("symbol, basic, lam, cell", [
    ("P2_1/c(α,0,γ)00", "P 1 21/c 1", (0.21, 0.13), (6.2, 7.1, 9.4, 90, 104, 90)),
    ("P6_3/mmc(0,0,γ)0000", "P 63/m m c", (0.21,), (5.2, 5.2, 8.4, 90, 90, 120)),
])
def test_without_waves_it_is_the_structure_factor_of_the_basic_structure(
        symbol, basic, lam, cell):
    sg = gemmi.SpaceGroup(basic)
    hexagonal = cell[5] == 120
    xyz = np.array([[0, 0, 0], [1 / 3, 2 / 3, 0.25], [0.1, 0.2, 0.6]]
                   if hexagonal else [[0, 0, 0], [0.11, 0.23, 0.31], [0.4, 0.7, 0.15]])
    u6 = (.01, .01, .02, .005, 0, 0) if hexagonal else (.01, .02, .015, .002, .003, -.001)
    species, occ = ["Ba", "Ti", "O"], np.array([1.0, 0.8, 0.6])
    asym = [ModulatedAtom("Ba", tuple(xyz[0]), 1.0, u6=u6),
            ModulatedAtom("Ti", tuple(xyz[1]), 0.8, biso=0.7),
            ModulatedAtom("O", tuple(xyz[2]), 0.6, biso=1.1)]
    hkl = np.array([(h, k, el) for h in range(-3, 4) for k in range(-3, 4)
                    for el in range(4) if (h, k, el) != (0, 0, 0)])
    got = modulated_structure_factors(
        parse_symbol(symbol), lam, cell, asym,
        np.vstack([np.column_stack([hkl, np.zeros(len(hkl), int)]),
                   np.column_stack([hkl, np.ones(len(hkl), int)])]),
        dispersion=DISPERSION)
    sites = PhaseSites(ops=[select_orbit_ops(sg, x) for x in xyz], species=species,
                       aniso=[True, False, False],
                       f_anom=np.array([DISPERSION[s] for s in species]))
    n = len(hkl)
    want = structure_factors_squared(
        hkl, got.d[:n], sites, xyz, occ, np.array([0.0, 0.7, 1.1]),
        uaniso=np.array([u6, u6, u6]), astar=np.asarray(reciprocal_axis_lengths(*cell)))
    assert got.multiplicity == tuple(len(o[0]) for o in sites.ops)
    assert got.nodes == (0, 0, 0) and not got.quadrature_residual.any()
    assert np.abs(got.f_squared[:n] - want).max() < 1e-12 * want.max()
    assert not got.f_squared[n:].any()


@pytest.mark.parametrize("symbol, lam, cell", [
    ("P2/m(α,0,γ)0s", LAM, CELL),
    ("P2_1/c(α,0,γ)00", LAM, CELL),
    ("Pnma(0,β,0)000", (0.317,), (7.1, 5.3, 6.4, 90, 90, 90)),
])
def test_a_row_the_group_forbids_is_zero(symbol, lam, cell, monkeypatch):
    group = parse_symbol(symbol)
    hklm = np.array([(h, k, el, m) for h in range(-2, 3) for k in range(-2, 3)
                     for el in range(-2, 3) for m in range(-2, 3)
                     if (h, k, el, m) != (0, 0, 0, 0)])
    allowed = superspace_allowed(group, hklm)[0]
    f = np.abs(modulated_structure_factors(group, lam, cell, atoms(), hklm).f)
    assert 0 < (~allowed).sum() < len(allowed)
    assert f[~allowed].max() < 1e-12 * f.max()
    assert np.median(f[allowed]) > 1e-3 * f.max()
    if symbol.endswith("0s"):          # the planted fault: δ dropped
        right = mod._op_arrays
        monkeypatch.setattr(mod, "_op_arrays", lambda g: dataclasses.replace(
            right(g), delta=np.zeros(len(right(g).delta))))
        f = np.abs(modulated_structure_factors(group, lam, cell, atoms(), hklm).f)
        assert f[~allowed].max() > 1e-2 * f.max()


def test_friedel_opposites_average_to_f_squared():
    hklm = rows()
    p2 = SuperspaceGroup.from_operations(GROUP.q, ["x1,x2,x3,x4", "-x1,x2,-x3,-x4+1/2"])
    kw = dict(dispersion=DISPERSION, nodes=48)
    plus = modulated_structure_factors(p2, LAM, CELL, atoms(), hklm, **kw)
    minus = modulated_structure_factors(p2, LAM, CELL, atoms(), -hklm, **kw)
    a, b = np.abs(plus.f) ** 2, np.abs(minus.f) ** 2
    assert np.abs(a - b).max() > 1e-2 * a.max()
    assert np.allclose(0.5 * (a + b), plus.f_squared, rtol=0, atol=1e-12 * a.max())


# --------------------------------------------------------------------------
# derivatives

def _moved(asym, name: str, step: float):
    """The atoms with the parameter ``name`` moved by ``step``."""
    head, *rest = name.split(".")
    j = int(head[len("atoms["):-1])
    a, axis = asym[j], {"x": 0, "y": 1, "z": 2}

    def bump(t, i):
        return tuple(v + step * (k == i) for k, v in enumerate(t))

    if rest[0] in axis:
        new = dataclasses.replace(a, xyz=bump(a.xyz, axis[rest[0]]))
    elif rest[0] in ("occupancy", "biso"):
        new = dataclasses.replace(a, **{rest[0]: getattr(a, rest[0]) + step})
    elif rest[0].startswith("u"):
        i = ("u11", "u22", "u33", "u12", "u13", "u23").index(rest[0])
        new = dataclasses.replace(a, u6=bump(a.u6, i))
    elif rest[0] == "crenel":
        new = dataclasses.replace(a, crenel=dataclasses.replace(
            a.crenel, **{rest[1]: getattr(a.crenel, rest[1]) + step}))
    else:
        waves = []
        for w in a.waves:
            if isinstance(w, LegendreWave):
                if rest[:2] == ["legendre", str(w.order)]:
                    w = dataclasses.replace(
                        w, coefficients=bump(w.coefficients, axis[rest[2]]))
            elif rest[:2] == [w.kind, str(w.coeff[0])]:
                old = getattr(w, rest[2])
                w = dataclasses.replace(w, **{rest[2]: bump(old, axis[rest[3]])
                                              if w.kind == "displacive" else old + step})
            waves.append(w)
        new = dataclasses.replace(a, waves=tuple(waves))
    assert new != a, name
    return [new if k == j else b for k, b in enumerate(asym)]


LATTICE = {"lambdas.0", "lambdas.1", "cell.a", "cell.b", "cell.c",
           "cell.alpha", "cell.beta", "cell.gamma"}


def _derivative_errors(group=GROUP, lam=LAM, cell=CELL, only=None, **kw):
    kw = kw or dict(dispersion=DISPERSION)
    kw = dict(nodes=48, **kw)
    hklm = rows(40)
    got = modulated_structure_factors(group, lam, cell, atoms(), hklm, derivatives=True, **kw)

    def at(name, step):
        values = {"atoms": atoms(), "lambdas": list(lam), "cell": list(cell)}
        kind, which = name.split(".")[:2]
        if kind.startswith("atoms["):
            values["atoms"] = _moved(atoms(), name, step)
        else:
            i = ("a", "b", "c", "alpha", "beta", "gamma").index(which) if kind == "cell" else int(which)
            values[kind][i] += step
        return modulated_structure_factors(group, values["lambdas"], values["cell"],
                                           values["atoms"], hklm, **kw)

    out = {}
    for k, name in enumerate(got.derivatives.names):
        if only is not None and name not in only:
            continue
        # fourth-order central difference: its own error is 1e-11 here
        near, far = [(at(name, s), at(name, -s)) for s in (1e-3, 2e-3)]

        def slope(what):
            d1, d2 = (what(p) - what(m) for p, m in (near, far))
            return (8 * d1 - d2) / (12 * 1e-3)
        pairs = [(got.derivatives.a[k], slope(lambda r: r.a)),
                 (got.d_f_squared()[k], slope(lambda r: r.f_squared))]
        if got.b is not None:
            pairs.append((got.derivatives.b[k], slope(lambda r: r.b)))
        errors = []
        for ours, theirs in pairs:
            assert np.abs(theirs).max() > 0
            errors.append(np.abs(ours - theirs).max() / np.abs(theirs).max())
        out[name] = max(errors)
    return out


@pytest.fixture
def any_cell(monkeypatch):
    """Let a difference step α and γ of a monoclinic cell, which a call refuses."""
    monkeypatch.setattr(mod, "_checked_cell", lambda cell, group: tuple(map(float, cell)))


def test_every_analytic_derivative_agrees_with_a_finite_difference(any_cell):
    errors = _derivative_errors()
    assert len(errors) == (4 + 6 + 2 + 12 + 5 + 12 + 4 + 2 + 6) + 2 + 6
    assert set(errors) >= LATTICE
    assert max(errors.values()) < 1e-6, max(errors, key=errors.get)


def test_the_lattice_derivatives_of_a_neutron_triclinic_crystal():
    """No f0 to lean on, three free components of q, and no right angle."""
    names = {f"lambdas.{k}" for k in range(3)} | {n for n in LATTICE if n.startswith("cell")}
    errors = _derivative_errors(P1, (0.2496, 0.1113, -0.0231), (6.2, 6.7, 10.4, 83.0, 95.0, 101.0),
                                names, radiation="neutron")
    assert set(errors) == names
    assert max(errors.values()) < 1e-6, max(errors, key=errors.get)


@pytest.mark.parametrize("fault, seen", [
    # Q left out of the exponent: only q moves Q.u at fixed amplitudes
    (dict(_slope_in_q=lambda atom, got, dq: np.zeros(len(dq))), {"lambdas.0", "lambdas.1"}),
    # U^ij read as U*, which does not know the cell; α and γ are at 90°, where
    # no reciprocal length moves
    (dict(_reciprocal_slopes=lambda cell, right=mod._reciprocal_slopes:
          (right(cell)[0], np.zeros((6, 3)))), {"cell.a", "cell.b", "cell.c", "cell.beta"}),
    # a form factor that stays where it was
    (dict(f0_slope=lambda species, stol: np.zeros(len(stol))), LATTICE),
])
def test_the_finite_difference_sees_a_short_lattice_derivative(any_cell, monkeypatch, fault, seen):
    for name, wrong in fault.items():
        monkeypatch.setattr(mod, name, wrong)
    errors = _derivative_errors()
    assert {k for k, v in errors.items() if v > 1e-3} == seen
    assert max(v for k, v in errors.items() if k not in seen) < 1e-6


def test_the_origin_row_has_finite_lattice_derivatives():
    """1/d is zero at h = m = 0, where its own derivative has no value."""
    got = modulated_structure_factors(GROUP, LAM, CELL, atoms(), [[0, 0, 0, 0]], derivatives=True)
    lattice = got.derivatives.a[[n in LATTICE for n in got.derivatives.names]]
    assert lattice.shape == (8, 1) and np.array_equal(lattice, np.zeros((8, 1)))


def test_the_finite_difference_sees_a_width_derivative_without_its_end_points(any_cell, monkeypatch):
    """The planted fault: widening a crenel also adds what lies at its ends."""
    right = mod._integrate

    def short(atom, big_q, m, n, derivatives):
        out = right(atom, big_q, m, n, derivatives)
        if out.width is not None:
            out.width = out.width - out.value / atom.crenel.width
        return out

    monkeypatch.setattr(mod, "_integrate", short)
    errors = _derivative_errors()
    assert {k for k, v in errors.items() if v > 1e-3} == {"atoms[0].crenel.width"}


# --------------------------------------------------------------------------
# the quadrature

def test_the_node_count_is_found_and_reported():
    hklm = rows()
    got = modulated_structure_factors(GROUP, LAM, CELL, atoms(), hklm)
    exact = modulated_structure_factors(GROUP, LAM, CELL, atoms(), hklm, nodes=200)
    error = np.abs(got.f - exact.f)
    assert all(n > 0 for n in got.nodes)
    assert np.all(error <= got.quadrature_residual + 1e-12 * np.abs(exact.f).max())
    again = modulated_structure_factors(GROUP, LAM, CELL, atoms(), hklm, nodes=got.nodes)
    assert np.array_equal(again.f, got.f) and again.nodes == got.nodes
    # too few nodes, asked for by name: the residual says so
    poor = modulated_structure_factors(GROUP, LAM, CELL, atoms(), hklm, nodes=6)
    assert poor.quadrature_residual.max() > 1e4 * got.quadrature_residual.max()


@pytest.mark.parametrize("width", [None, 1.0, 0.6, 0.05])
@pytest.mark.parametrize("turns", [0.0, 0.3, 3.0, 12.0])
def test_the_accepted_count_meets_the_bar(width, turns):
    """The integral against 1000 nodes, from no modulation to a phase that turns
    twelve times, every order to |m| = 12, harmonics alone and on an interval."""
    u = 0.5 * turns
    waves = [fourier(1, (u, 0, 0), (0, 0.5 * u, 0)), fourier(3, (0, 0, 0.3 * u), (0.2 * u, 0, 0))]
    if width is not None:
        waves += [LegendreWave("displacive", n, (0.4 * u / n, 0, 0)) for n in (1, 2, 5)]
    else:
        waves.append(FourierWave("occupational", (2,), 0.2, -0.1))
    atom = ModulatedAtom("Ti", (0, 0, 0), occupancy=0.7, waves=tuple(waves),
                         crenel=None if width is None else Crenel(0.31, width))
    m = np.arange(-12.0, 13.0)
    q = np.column_stack([1 + 0.01 * m, 0.5 - 0.01 * m, np.full(m.size, 0.4)])
    got, _, n = mod._converged(atom, 0, q, m, None, False)
    want = mod._integrate(atom, q, m, 1000, False).value
    assert n < 1000
    assert np.abs(got.value - want).max() < mod._QUADRATURE_TOL


def test_the_block_size_changes_no_number(monkeypatch):
    whole = modulated_structure_factors(GROUP, LAM, CELL, atoms(), rows(), derivatives=True)
    monkeypatch.setattr(mod, "_BLOCK", 1)
    single = modulated_structure_factors(GROUP, LAM, CELL, atoms(), rows(), derivatives=True)
    assert single.nodes == whole.nodes
    # one row at a time takes another BLAS path, so the bar is rounding, not the bit
    np.testing.assert_allclose(single.f, whole.f, rtol=0, atol=1e-13 * np.abs(whole.f).max())
    a, b = single.derivatives.a, whole.derivatives.a
    np.testing.assert_allclose(a, b, rtol=0, atol=1e-13 * np.abs(b).max())


def test_a_count_too_small_to_halve_is_not_called_converged():
    """At m = 4 both 4 and 2 equally spaced nodes read e^{2πi·4x₄} as 1, so they
    agree on a full main reflection where the satellite is all but absent."""
    atom = ModulatedAtom("Ti", (0, 0, 0), waves=(fourier(1, (0.01, 0, 0), (0, 0, 0)),))
    integral = [mod._integrate(atom, np.array([[1.0, 0, 0]]), np.array([4.0]), n, False)
                .value[0] for n in (4, 2, 32)]
    assert abs(integral[0] - integral[1]) < 0.01 and abs(integral[0] - integral[2]) > 0.9
    got = modulated_structure_factors(P1, (0.21, 0.33, 0.17), (6, 7, 8, 90, 90, 90), [atom],
                                      [[1, 0, 0, 4]], radiation="neutron", nodes=4)
    assert got.quadrature_residual[0] > 0.9 * abs(b_coh("Ti"))


def test_equal_spacing_across_a_crenel_edge_does_not_converge():
    """Why a crenel takes Gauss-Legendre nodes on its own interval."""
    c, w, m = 0.31, 0.42, 1
    want = w * np.sinc(m * w) * np.exp(2j * np.pi * m * c)
    x4 = np.arange(64) / 64
    inside = np.abs((x4 - c + 0.5) % 1.0 - 0.5) < w / 2
    assert abs(np.mean(inside * np.exp(2j * np.pi * m * x4)) - want) > 1e-3
    atom = ModulatedAtom("Ti", (0, 0, 0), crenel=Crenel(c, w))
    got = mod._integrate(atom, np.array([[1.0, 0, 0]]), np.array([1.0]), 12, False)
    assert abs(got.value[0] - want) < 1e-13


def test_a_large_amplitude_takes_more_nodes_and_stays_right():
    """2πQ·U near 60, where a fixed count of 32 is wrong by the whole value."""
    lam, cell = (0.21, 0.33, 0.17), (6, 7, 8, 90, 90, 90)
    hklm = np.array([[19, 0, 0, m] for m in range(-3, 4)])
    atom = ModulatedAtom("Ti", (0, 0, 0), waves=(fourier(1, (0.5, 0, 0), (0, 0, 0)),))
    got = modulated_structure_factors(P1, lam, cell, [atom], hklm, radiation="neutron")
    z = 2 * np.pi * 0.5 * (19 + hklm[:, 3] * lam[0])
    want = b_coh("Ti") * 1j**hklm[:, 3] * jv(hklm[:, 3], z)
    assert z.max() > 60 and got.nodes[0] > 64
    assert np.abs(got.f - want).max() < 1e-11
    poor = modulated_structure_factors(P1, lam, cell, [atom], hklm, radiation="neutron", nodes=32)
    assert np.abs(poor.f - want).max() > 0.3 and poor.quadrature_residual.max() > 0.3


def test_an_amplitude_in_the_wrong_unit_raises():
    atom = ModulatedAtom("Ti", (0, 0, 0), waves=(fourier(1, (300.0, 0, 0), (0, 0, 0)),))
    with pytest.raises(ValueError, match="amplitudes are fractional coordinates"):
        modulated_structure_factors(P1, (0.21, 0.33, 0.17), (6, 7, 8, 90, 90, 90),
                                    [atom], [[4, 0, 0, 1]])


# --------------------------------------------------------------------------
# special positions

def test_an_atom_on_a_mirror_is_counted_once():
    """2/m with a half shift: the mirror maps x₄ to x₄ + ½, so at y = 0 it moves
    the crenel and makes two atoms, where an unmodulated atom has one image."""
    group = parse_symbol("P2/m(α,0,γ)00")
    plain = ModulatedAtom("Ti", (0.2, 0.0, 0.3), crenel=Crenel(0.2, 0.4))
    hklm = rows()
    on = modulated_structure_factors(group, LAM, CELL, [plain], hklm)
    assert on.multiplicity == (2,)
    assert modulated_structure_factors(GROUP, LAM, CELL, [plain], hklm).multiplicity == (4,)
    off = modulated_structure_factors(
        group, LAM, CELL, [dataclasses.replace(plain, xyz=(0.2, 1e-3, 0.3))], hklm)
    assert off.multiplicity == (4,)
    small = np.abs(hklm[:, 1]) == 0
    assert np.allclose(off.f[small], 2 * on.f[small], rtol=0, atol=1e-10)


@pytest.mark.parametrize("amplitude", [1e-2, 1e-5, 1e-7, 1e-10])
def test_the_proposed_amplitudes_are_accepted_back(amplitude):
    """Inversion with an internal shift of 1/7 ties cos to sin by an irrational factor."""
    group = SuperspaceGroup.from_operations(
        ModulationVector(rational=(0, 0, 0), free=((1, 0, 0), (0, 0, 1))),
        ["x1,x2,x3,x4", "-x1+1/3,-x2,-x3,-x4+1/7"])

    def call(cos, sin):
        atom = ModulatedAtom("Ti", (1 / 6, 0, 0), waves=(fourier(1, tuple(cos), tuple(sin)),))
        return modulated_structure_factors(group, LAM, CELL, [atom], [[1, 0, 1, 1]])

    with pytest.raises(ValueError, match="nearest amplitudes") as caught:
        call([amplitude, 0.31 * amplitude, 0.7 * amplitude],
             [amplitude / 3, 0.7 * amplitude, amplitude / 7])
    proposed = ast.literal_eval(re.search(r"allows are (\[.*\])", str(caught.value))[1])
    assert np.abs(proposed).max() > 0.1 * amplitude
    call(*proposed)


@pytest.mark.parametrize("crenel, occupancy, multiplicity, count", [
    (Crenel(0.2, 0.5), 1.0, 4, None),       # the two images share the period out
    (Crenel(0.2, 0.7), 1.0, 4, 2),
    (Crenel(0.2, 0.7), 0.5, 4, None),       # two half atoms fill the place once
    (Crenel(0.2, 1.0), 1.0, 2, None),       # present throughout: no crenel at all
])
def test_images_of_a_crenel_atom_that_fill_one_place_twice(crenel, occupancy, multiplicity, count):
    """On the mirror of P2/m(α,0,γ)0s, whose δ = 1/2 moves the interval half a period."""
    atom = ModulatedAtom("Ti", (0.2, 0, 0.3), occupancy, crenel=crenel)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        got = modulated_structure_factors(GROUP, LAM, CELL, [atom], rows())
    assert got.multiplicity == (multiplicity,)
    if count is None:
        assert not caught
    else:
        (only,) = caught
        assert f"{count} of them are there together" in str(only.message)
        assert only.filename == __file__
    if crenel.width == 1.0:
        bare = modulated_structure_factors(GROUP, LAM, CELL, [replace(atom, crenel=None)], rows())
        assert np.abs(got.f - bare.f).max() < 1e-12 * np.abs(bare.f).max()


def test_images_passed_back_hold_what_a_moving_atom_would_change():
    """Three things that jump or stop when a solver steps one coordinate alone."""
    inversion = parse_symbol("P-1(α,β,γ)0")
    lam3 = (0.21, 0.13, 0.31)

    def call(group, lam, cell, atom, **held):
        return modulated_structure_factors(group, lam, cell, [atom], [[1, 0, 1, 0], [1, 1, 0, 1]],
                                           nodes=32, **held)

    # a crenel leaving the inversion centre of superspace, in steps of 1e-4
    crenel = [ModulatedAtom("Ti", ZERO, crenel=Crenel(c, 0.4)) for c in (0.0, 1e-4)]
    first = call(inversion, lam3, CELL, crenel[0])
    with pytest.warns(UserWarning, match="not on the special position"):
        assert call(inversion, lam3, CELL, crenel[1]).multiplicity == (2,)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        held = call(inversion, lam3, CELL, crenel[1], images=first.images)
    assert held.multiplicity == first.multiplicity == (1,)
    assert np.abs(held.f - first.f).max() < 1e-2 * np.abs(first.f).max()

    # M ≠ 0: the allowed phase is that of s = x + 1/2 and turns with x
    line = ModulationVector(rational=(Fraction(1, 2), 0, 0), free=((0, 1, 0),))
    group = SuperspaceGroup.from_operations(
        line, ["x1,x2,x3,x4", "x1,-x2,-x3,x1-x4+1/2"])
    cell = (6.2, 6.1, 10.4, 90.0, 90.0, 90.0)
    turn = 2 * np.pi * 0.7 / 2
    wave = fourier(1, (0.02 * np.cos(turn), 0, 0), (0.02 * np.sin(turn), 0, 0))
    atom = ModulatedAtom("Ti", (0.2, 0, 0), waves=(wave,))
    first = call(group, 0.23, cell, atom)
    moved = replace(atom, xyz=(0.2 + 1e-4, 0, 0))
    with pytest.raises(ValueError, match="contradict each other"):
        call(group, 0.23, cell, moved)
    held = call(group, 0.23, cell, moved, images=first.images)
    assert 0 < np.abs(held.f - first.f).max() < 1e-2 * np.abs(first.f).max()
    assert np.array_equal(call(group, 0.23, cell, atom, images=first.images).f, first.f)


@pytest.mark.parametrize("images", [(), ((),), ((0, 0),), ((0, 1, 2),), ((9,),), ((0.5,),)])
def test_images_that_no_result_returned_are_refused(images):
    with pytest.raises(ValueError, match="images"):
        modulated_structure_factors(GROUP, LAM, CELL, atoms()[:1], rows(), images=images)


def test_a_magnetic_group_is_sent_to_the_family_that_scatters_the_same():
    """Nuclei do not see θ: dropping the primed operations would lose images."""
    line = ModulationVector(rational=(0, 0, 0), free=((1, 0, 0), (0, 0, 1)))
    magnetic = SuperspaceGroup.from_operations(
        line, ["x1,x2,x3,x4,+1", "-x1,x2,-x3,-x4,-1", "-x1,-x2,-x3,-x4,+1", "x1,-x2,x3,x4,-1"])
    with pytest.raises(ValueError, match=r"pass superspace\.family\(group\)"):
        modulated_structure_factors(magnetic, LAM, CELL, atoms(), rows())
    plain = SuperspaceGroup.from_operations(
        line, ["x1,x2,x3,x4", "-x1,x2,-x3,-x4", "-x1,-x2,-x3,-x4", "x1,-x2,x3,x4"])
    got, want = (modulated_structure_factors(g, LAM, CELL, atoms(), rows()).f
                 for g in (family(magnetic), plain))
    assert np.abs(got - want).max() < 1e-12 * np.abs(want).max()


@pytest.mark.parametrize("cell", [
    (-6.0, 6, 7, 90, 90, 90), (0.0, 6, 7, 90, 90, 90), (5, 6, 7, 150, 150, 150),
    (5, 6, 7, 30, 30, 100), (5, 6, 7, 90, 180, 90), (5, 6, 7, 60, 60, 120)])
def test_a_cell_that_cannot_exist_is_refused(cell):
    with pytest.raises(ValueError, match="cell="):
        modulated_structure_factors(P1, (0.2, 0.1, 0.3), cell, atoms(), rows())


@pytest.mark.parametrize("width", [0.8, 1.0])
@pytest.mark.parametrize("n", [8, 12])
def test_a_harmonic_still_at_zero_has_its_derivative_resolved(width, n):
    """The doubling sees F alone, which such a harmonic does not enter."""
    atom = ModulatedAtom("Ti", (0.1, 0.2, 0.3), crenel=Crenel(0.31, width),
                         waves=(fourier(n, ZERO, ZERO),))
    got, fine = (modulated_structure_factors(P1, (0.2, 0.1, 0.3), CELL, [atom], rows(),
                                             derivatives=True, nodes=k).derivatives.a
                 for k in (None, 300))
    assert np.abs(got - fine).max() < 1e-9 * np.abs(fine).max()


def test_allowed_waves_feed_an_occupational_wave():
    """Its amplitudes come as arrays of one number."""
    wave = FourierWave("occupational", (1,), np.array([0.1]), np.array([-0.2]))
    assert (wave.cos, wave.sin) == (0.1, -0.2)


HEXAGONAL = (5.0, 5.0, 7.0, 90.0, 90.0, 120.0)


@pytest.mark.parametrize("site, crenel, images, warned", [
    ((1 / 3, 2 / 3, 0.21), None, 2, None),
    ((0.3333, 0.6667, 0.21), None, 2, None),      # within SITE_TOL: read as 1/3
    ((0.333, 0.667, 0.21), None, 6, 2),
    ((0.33, 0.67, 0.21), None, 6, None),          # a split atom, not rounding
    ((0.333, 0.667, 0.21), Crenel(0.2, 0.4), 6, 2),
    ((0.0, 0.0, 0.0), Crenel(0.4997, 0.4), 2, 1),   # the centre is a coordinate too
    ((0.0, 0.0, 0.0), Crenel(0.25, 0.4), 2, None),
])
def test_an_atom_just_off_a_special_position_is_warned_about(site, crenel, images, warned):
    group = parse_symbol("P-3m1(0,0,γ)000")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        got = modulated_structure_factors(group, 0.23, HEXAGONAL,
                                          [ModulatedAtom("Ti", site, crenel=crenel)],
                                          [[1, 0, 1, 0]])
    assert got.multiplicity == (images,)
    if warned is None:
        assert not caught
    else:
        (only,) = caught
        assert f"summed as {images} images" in str(only.message)
        assert f"it would be {warned}." in str(only.message)
        assert only.filename == __file__


def test_a_wave_its_site_symmetry_forbids_is_refused_with_the_nearest_allowed():
    # at the origin of P2/m(α0γ)0s the inversion takes u(x4) to -u(-x4), so a
    # cosine is not allowed; the mirror adds a half period and flips y
    bad = ModulatedAtom("Ti", (0, 0, 0), waves=(fourier(1, (0.01, 0.01, 0), (0, 0.02, 0)),))
    with pytest.raises(ValueError, match="contradict each other") as caught:
        modulated_structure_factors(GROUP, LAM, CELL, [bad], [[1, 0, 0, 0]])
    nearest = np.array(ast.literal_eval(re.search(r"allows are (\[.*\])", str(caught.value))[1]))
    assert np.allclose(nearest, [[0, 0, 0], [0, 0.02, 0]])
    good = dataclasses.replace(bad, waves=(fourier(1, nearest[0], nearest[1]),))
    assert modulated_structure_factors(
        GROUP, LAM, CELL, [good], [[1, 0, 0, 0]]).multiplicity == (1,)
    with pytest.raises(ValueError, match="changes u6"):
        modulated_structure_factors(GROUP, LAM, CELL, [
            ModulatedAtom("Ti", (0, 0, 0), u6=(.01, .01, .01, .004, 0, 0))], [[1, 0, 0, 0]])


# --------------------------------------------------------------------------
# refusals: what cannot be honoured, and contradictions, before any work

CELL3D = "group must be a SuperspaceGroup, not SpaceGroup"


@pytest.mark.parametrize("change, error, message", [
    (dict(group=gemmi.SpaceGroup("P 1 2/m 1")), TypeError, CELL3D),
    (dict(group=parse_symbol("P-1.1'(α,β,γ)0s"), lambdas=(.1, .2, .3)), ValueError,
     "magnetic superspace group"),
    (dict(lambdas=(Fraction(1, 4), 0)), ValueError, "commensurate value"),
    (dict(lambdas=(Fraction(1, 4), 0.013)), ValueError, "commensurate value"),
    (dict(lambdas=0.25), ValueError, "2 free component"),
    (dict(lambdas=(0.25, float("nan"))), ValueError, "not finite"),
    (dict(hklm=[[1, 0, 0, 1, 0]]), ValueError, "one modulation vector"),
    (dict(hklm=[[1.25, 0, 0, 1]]), ValueError, "not its fractional index"),
    (dict(cell=(6.2, 6.1, 10.4, 91.0, 95.0, 90.0)), ValueError,
     "cell and the group contradict"),
    (dict(radiation="neutrons"), ValueError, "neutron"),
    (dict(radiation="neutron", dispersion=DISPERSION), ValueError, "radiation='neutron'"),
    (dict(dispersion={"Ba": 1j}), ValueError, "no entry for"),
    (dict(nodes=(8, 8)), ValueError, "2 entries for 3 atoms"),
    (dict(nodes=8.5), ValueError, "whole numbers"),
    (dict(nodes=(0, 8, 8)), ValueError, "takes 2 or more"),
    (dict(atoms=["Ti"]), TypeError, "ModulatedAtom, not str"),
])
def test_a_call_that_cannot_be_honoured_is_refused(change, error, message):
    call = dict(group=GROUP, lambdas=LAM, cell=CELL, atoms=atoms(), hklm=[[1, 0, 0, 1]])
    modulated_structure_factors(**call)
    with pytest.raises(error, match=re.escape(message)):
        modulated_structure_factors(**{**call, **change})


ZERO = (0.0, 0.0, 0.0)
CRENEL = Crenel(0.2, 0.5)


@pytest.mark.parametrize("make, message", [
    (lambda: Crenel(0.2, 0.0), "lies in (0, 1]"),
    (lambda: Crenel(0.2, 1.2), "lies in (0, 1]"),
    (lambda: FourierWave("displacive", (1, 1), ZERO, ZERO), "2 modulation vectors"),
    (lambda: FourierWave("displacive", (0,), ZERO, ZERO), "moved by q.u0"),
    (lambda: FourierWave("displacive", (1,), 0.1, 0.1), "takes 3 numbers"),
    (lambda: FourierWave("occupational", (1,), ZERO, ZERO), "takes one number"),
    (lambda: FourierWave("displacment", (1,), ZERO, ZERO), "displacive"),
    (lambda: FourierWave("thermal", (1,), ZERO, ZERO), "displacement parameter"),
    (lambda: FourierWave("sawtooth", (1,), ZERO, ZERO), "LegendreWave of order 1"),
    (lambda: FourierWave("magnetic", (1,), ZERO, ZERO), "modulated moment"),
    (lambda: LegendreWave("x-harmonic", 1, ZERO), "x-harmonics"),
    (lambda: LegendreWave("ortho-harmonic", 1, ZERO), "orthogonalised"),
    (lambda: LegendreWave("occupational", 1, ZERO), "Legendre series in the occupation"),
    (lambda: LegendreWave("displacive", 0, ZERO), "positive integer"),
    (lambda: ModulatedAtom("Ti", ZERO, waves=(LegendreWave("displacive", 1, ZERO),)),
     "crenel=None"),
    (lambda: ModulatedAtom("Ti", ZERO, crenel=(CRENEL, CRENEL)), "is two atoms"),
    (lambda: ModulatedAtom("Ti", ZERO, crenel=CRENEL, waves=(
        FourierWave("occupational", (1,), 0.1, 0.0),)), "two statements"),
    (lambda: ModulatedAtom("Ti", ZERO, waves=(fourier(1, ZERO, ZERO),) * 2),
     "add their amplitudes"),
    (lambda: ModulatedAtom("Ti", ZERO, biso=0.5, u6=(.01,) * 6), "both biso=0.5"),
])
def test_an_atom_that_contradicts_itself_or_is_not_built_is_refused(make, message):
    with pytest.raises((ValueError, TypeError), match=re.escape(message)):
        make()


def test_the_likeliest_mistake_is_the_cif_average_occupancy():
    """A CIF prints occupancy × width for a crenel atom.  Both are legal numbers,
    so the docstring says which is meant and the value shows it."""
    one = ModulatedAtom("Ti", (0.1, 0.2, 0.3), crenel=Crenel(0.2, 0.5))
    f = modulated_structure_factors(GROUP, LAM, CELL, [one], [[0, 0, 0, 0]],
                                    radiation="neutron").f
    assert np.isclose(f[0].real, 4 * 0.5 * b_coh("Ti"))
    assert "occupancy * width" in ModulatedAtom.__doc__
