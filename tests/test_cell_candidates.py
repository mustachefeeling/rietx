"""WP-2069 chunk B: every displacive candidate of a parent in a stated cell (cell_candidates).

What is checked, and against what:

* **Counts against the #1225 spike** (ours, WP-2069 Context): Pm-3m in the LaMnO₃
  cell has 57 modes and 970 isotropy subgroups in 543 classes; in 2a, 2b, 2c
  (slow) 117 modes and 6 546 in 1 254.
* **Named children with their blocks**: LaMnO₃'s own Pnma (the shipped CIF's
  (P, p)) activates exactly R4+, M3+, X5+, R5+ and M2+ (WP-2069 acceptance;
  Campbell, Stokes, Tanner & Hatch 2006, *J. Appl. Cryst.* 39, 607, § 4.6),
  7 modes, none primary alone, and its minimal sets are the 8 pairs of D108.
* **Howard & Stokes (1998), *Acta Cryst.* B54, 782**: with ``irreps=`` R4+ ⊕
  M3+, each Table 1 tilt system whose lattice fits the cell is one candidate
  with its group and (P, p), and in 2a, 2b, 2c (slow) the list is p. 784's 25
  (Pm-3m included). R4+ and M3+ are found by their single-irrep children, not
  assumed: rietx's labels are positional.
* **Both isotropy checks**: they run on every class inside the call and a
  disagreement raises; a test breaks one of them and sees the raise.
* **Against ``distortion_basis``** (independent route: one basis per child, and
  spglib's reading of each block's generic field): per candidate, the multiset
  of (star, modes, the block's isotropy group number, primary) agrees.
* **D187's three per-arm rows** (a basis rotation inside a block leaves the
  shares unchanged while one weight per mode moves; a 3-arm block whose group
  permutes its arms gives 1/3 each; k and −k with 2k ∉ L* counted once).
* **Refusals**, each naming the fix, and the k content (offer 1) holding every
  block's star.
"""

from __future__ import annotations

import re
from collections import Counter
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.cif import structure_from_cif
from rietx.crystallography.magnetic import isotropy as I
from rietx.crystallography.representation import cell_candidates as CC
from rietx.crystallography.representation import distortion as D
from rietx.crystallography.representation import subgroups as S
from rietx.crystallography.representation.cell_candidates import cell_candidates
from rietx.crystallography.representation.irreps import star

pytestmark = pytest.mark.xdist_group("cell-candidates")  # module fixtures built once

DATA = Path(__file__).parent / "data"
h = Fraction(1, 2)
z = Fraction(0)
K_R, K_M, K_X, K_G = (h, h, h), (z, h, h), (z, z, h), (z, z, z)


def cols(*columns):
    """A matrix from its columns (the cell's axes in the parent's fractions)."""
    return [[c[i] for c in columns] for i in range(3)]


I3 = cols((1, 0, 0), (0, 1, 0), (0, 0, 1))
CUBE2 = cols((2, 0, 0), (0, 2, 0), (0, 0, 2))
LAMNO3_P = [[1, 0, -1], [0, 2, 0], [1, 0, 1]]  # a+c, 2b, -a+c (test_distortion_candidates.py)
LAMNO3_ORIGIN = [h, 0, h]
HS_CELL = cols((0, 1, 1), (2, 0, 0), (0, 1, -1))  # Howard & Stokes's a+b-b- cell

#: Howard & Stokes (1998), Table 1, p. 785 (as test_cell_subgroups.py reads it).
HOWARD_STOKES = [
    ("a0a0a0", "P m -3 m", 221, [(1, 0, 0), (0, 1, 0), (0, 0, 1)], (0, 0, 0)),
    ("a0a0c+", "P 4/m b m", 127, [(1, 1, 0), (-1, 1, 0), (0, 0, 1)], (0, 0, 0)),
    ("a0b+b+", "I 4/m m m", 139, [(0, 2, 0), (0, 0, 2), (2, 0, 0)], (h, h, Fraction(3, 2))),
    ("a+a+a+", "I m -3", 204, [(2, 0, 0), (0, 2, 0), (0, 0, 2)], (h, h, h)),
    ("a+b+c+", "I m m m", 71, [(2, 0, 0), (0, 2, 0), (0, 0, 2)], (h, h, h)),
    ("a0a0c-", "I 4/m c m", 140, [(1, 1, 0), (-1, 1, 0), (0, 0, 2)], (0, 0, 0)),
    ("a0b-b-", "I m m a", 74, [(0, 1, 1), (2, 0, 0), (0, 1, -1)], (0, 0, 0)),
    ("a-a-a-", "R -3 c:H", 167, [(-1, 1, 0), (0, -1, 1), (2, 2, 2)], (0, 0, 0)),
    ("a0b-c-", "C 1 2/m 1", 12, [(0, -2, 0), (2, 0, 0), (0, 1, 1)], (h, h, 0)),
    ("a-b-b-", "C 1 2/c 1", 15, [(2, -1, -1), (0, 1, -1), (0, 1, 1)], (h, h, 0)),
    ("a-b-c-", "P -1", 2, [(0, 1, 1), (1, 0, 1), (1, 1, 0)], (0, 0, 0)),
    ("a0b+c-", "C m c m", 63, [(2, 0, 0), (0, 0, -2), (0, 2, 0)], (h, 0, h)),
    ("a+b-b-", "P n m a", 62, [(0, 1, 1), (2, 0, 0), (0, 1, -1)], (0, 0, 0)),
    ("a+b-c-", "P 1 21/m 1", 11, [(0, -1, 1), (2, 0, 0), (0, 1, 1)], (0, 0, 0)),
    ("a+a+c-", "P 42/n m c:2", 137, [(2, 0, 0), (0, 2, 0), (0, 0, 2)], (0, 0, -1)),
]


def _atom(label, species, x, y, z_):
    return rx.Atom(label=label, species=species, x=rx.Parameter(value=x),
                   y=rx.Parameter(value=y), z=rx.Parameter(value=z_))


def _cell(a, b, c, al=90, be=90, ga=90):
    return rx.Cell(**{n: rx.Parameter(value=v) for n, v in
                      zip(("a", "b", "c", "alpha", "beta", "gamma"), (a, b, c, al, be, ga))})


def _perovskite():
    return rx.Phase(name="cubic", space_group="P m -3 m", cell=rx.Cell.cubic(3.9), atoms=[
        _atom("Mn", "Mn", 0, 0, 0), _atom("La", "La", 0.5, 0.5, 0.5), _atom("O", "O", 0.5, 0, 0)])


def _nacl():
    return rx.Phase(name="NaCl", space_group="F m -3 m", cell=rx.Cell.cubic(5.64), atoms=[
        _atom("Na", "Na", 0, 0, 0), _atom("Cl", "Cl", 0.5, 0.5, 0.5)])


def _p4mm():
    """A polar tetragonal parent: no operation takes (0, 0, 1/4) to its negative."""
    return rx.Phase(name="polar", space_group="P 4 m m", cell=_cell(4.0, 4.0, 4.2), atoms=[
        _atom("Ti", "Ti", 0, 0, 0), _atom("O", "O", 0.5, 0.5, 0.4)])


def _nias():
    return rx.Phase(name="NiAs", space_group="P 63/m m c", cell=_cell(3.61, 3.61, 5.03, 90, 90, 120),
                    atoms=[_atom("Ni", "Ni", 0, 0, 0), _atom("As", "As", 1 / 3, 2 / 3, 0.25)])


def _lamno3_pnma():
    return structure_from_cif(DATA / "gsas2_bt1_lamno3.cif").phases[0]


def _block(result, k, label):
    """The index of the block (k, label): k the block's own arm."""
    hits = [i for i, b in enumerate(result.blocks)
            if b.irrep == label and tuple(Fraction(c) for c in b.k) == tuple(k)]
    assert len(hits) == 1, (k, label, [str(b) for b in result.blocks])
    return hits[0]


def _describing(result, symbol, transform):
    return [c for c in result.candidates if c.subgroup.describes(symbol, transform)]


# ---------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def r4_m3():
    """R4+ and M3+ as rietx labels, each found by its single-irrep child.

    R4+ is the R-point irrep of the O site whose (a,a,a) child is R-3c (Howard &
    Stokes's a-a-a-; another R irrep also has an I4/mcm child); M3+ the M-point
    irrep whose child is P4/mbm *at the origin Table 1 gives a0a0c+* (M2+ also
    gives P4/mbm, at another origin).
    """
    parent = _perovskite()
    r4 = {c.irrep for c in I.distortion_candidates(parent, K_R, sites=["O"])
          if c.child_group == "R -3 c:H"}
    p4mbm = sorted({c.irrep for c in I.distortion_candidates(parent, K_M, sites=["O"])
                    if c.child_group == "P 4/m b m"})
    cell = cols((1, 1, 0), (-1, 1, 0), (0, 0, 1))
    m3 = [lab for lab in p4mbm
          if _describing(cell_candidates(parent, cell, irreps=[(K_M, lab)]), "P 4/m b m",
                         (cell, (0, 0, 0)))]
    assert r4 == {"S10"} and len(p4mbm) == 2 and m3 == ["S2"]
    return (K_R, "S10"), (K_M, "S2")


@pytest.fixture(scope="module")
def lamno3_cell():
    return cell_candidates(_perovskite(), LAMNO3_P)


@pytest.fixture(scope="module")
def own_cell():
    return cell_candidates(_perovskite(), I3)


@pytest.fixture(scope="module")
def nacl_cell():
    return cell_candidates(_nacl(), I3)


# ---------------------------------------------------------------- counts and named children

def test_the_lamno3_cell_reproduces_the_spike(lamno3_cell):
    """57 modes; 970 isotropy subgroups in 543 classes of the 694 (#1225's spike)."""
    r = lamno3_cell
    assert r.kind == "displacive" and r.irreps is None
    assert r.n_modes == 57 == sum(b.n_modes for b in r.blocks)
    assert len(r.cell.classes) == 694
    assert len(r.candidates) == 543
    assert sum(len(c.subgroup.domains) for c in r.candidates) == 970
    assert len(r.not_isotropy) == 694 - 543
    assert set(r.not_isotropy).isdisjoint(c.conjugacy_class for c in r.candidates)
    parent = r.candidates[0]
    assert parent.number == 221 and parent.n_modes == 0 and parent.blocks == ()
    assert parent.minimal_sets == ((),)
    last = r.candidates[-1]
    assert last.symbol == "P 1" and last.n_modes == 57


def test_lamno3s_pnma_activates_exactly_five_irreps(lamno3_cell, r4_m3):
    """R4+ and M3+ (named by their children) plus X5+, R5+ and M2+; 7 modes; none alone primary."""
    (pnma,) = _describing(lamno3_cell, "P n m a", (LAMNO3_P, LAMNO3_ORIGIN))
    blocks = {(tuple(Fraction(c) for c in b.k), b.irrep): b for b in pnma.blocks}
    assert pnma.n_modes == 7 and pnma.n_held == 0 and len(pnma.blocks) == 5
    assert blocks[r4_m3[0]].n_modes == 1 and blocks[r4_m3[1]].n_modes == 1
    stars = Counter((tuple(Fraction(c) for c in b.k), b.n_modes) for b in pnma.blocks)
    assert stars == Counter({(K_R, 1): 1, (K_M, 1): 2, (K_X, 2): 1, (K_R, 2): 1})
    assert not any(b.primary for b in pnma.blocks)
    # D108: the eight pairs whose isotropy groups meet in Pnma
    assert len(pnma.minimal_sets) == 8 and all(len(s) == 2 for s in pnma.minimal_sets)
    r4 = [i for i, b in enumerate(pnma.blocks) if (tuple(Fraction(c) for c in b.k), b.irrep) == r4_m3[0]]
    m3 = [i for i, b in enumerate(pnma.blocks) if (tuple(Fraction(c) for c in b.k), b.irrep) == r4_m3[1]]
    assert tuple(sorted(r4 + m3)) in pnma.minimal_sets
    # each block's group contains Pnma (the containment of offer 3)
    rep = (pnma.conjugacy_class, 0)
    assert all(lamno3_cell.cell.contains(b.isotropy, rep) for b in pnma.blocks)


def test_a_polar_child_of_the_perovskite_has_two_primary_irreps(own_cell):
    """D108's BaTiO3 row: Amm2's minimal sets are {GM4-} and {GM5-} alone."""
    gm = {b.irrep: b.n_modes for b in own_cell.blocks}
    assert gm == {"S9": 9, "S7": 3}  # T1u (4 copies less the translation) and T2u (O only)
    (amm2,) = [c for c in own_cell.candidates if c.number == 38]
    assert [(b.irrep, b.primary) for b in amm2.blocks] == [("S9", True), ("S7", True)]
    assert amm2.minimal_sets == ((0,), (1,))


def test_every_blocks_star_is_in_the_cells_k_content(lamno3_cell, nacl_cell):
    for r in (lamno3_cell, nacl_cell):
        content = {k for st in r.cell.k_content for k in st}
        group = r.cell.resolved_group
        for b in r.blocks:
            # the arms the cell holds; k (where the label is read) is an arm of the same star
            assert b.arms and all(tuple(Fraction(c) for c in a) in content for a in b.arms)
            assert set(star(group, b.arms[0])) == set(star(group, b.k))
        held = {a for b in r.blocks for a in b.arms}
        assert all(any(star(group, a) == star(group, k) for a in held)
                   for st in r.cell.k_content[1:] for k in st[:1])


# ---------------------------------------------------------------- irreps= as a filter and a hold

def test_the_tilt_filter_lists_each_fitting_howard_stokes_system(r4_m3):
    """In the a+b-b- cell, a Table 1 system is a candidate exactly when its lattice fits."""
    r = cell_candidates(_perovskite(), HS_CELL, irreps=list(r4_m3))
    assert r.n_modes == sum(r.blocks[i].n_modes for i in r.irreps)
    found = 0
    for glazer, symbol, number, vectors, origin in HOWARD_STOKES:
        P = cols(*vectors)
        group = S._rebuild(symbol, (P, origin))  # its whole lattice, centring included
        fits = all(S._integral(S._mv(group.Linv, tuple(Fraction(x) for x in col)))
                   for col in zip(*HS_CELL))
        hits = _describing(r, symbol, (P, origin))
        assert [c.number for c in hits] == ([number] if fits else []), glazer
        found += fits
    assert found >= 7
    (pnma,) = _describing(r, "P n m a", (cols(*HOWARD_STOKES[12][3]), HOWARD_STOKES[12][4]))
    # the hold: Pnma's group allows X5+, R5+ and M2+ too, held at zero by the statement
    assert pnma.n_modes == 2 and pnma.n_held == 5
    assert sorted(b.held for b in pnma.blocks) == [False, False, True, True, True]
    assert all(len(b.arms) == 1 for b in pnma.blocks)  # held blocks report their arms too


@pytest.mark.slow
def test_the_tilt_filter_gives_howard_and_stokess_25_in_the_doubled_cube(r4_m3):
    """p. 784: 25 distinct isotropy subgroups of M3+ + R4+, Pm-3m included; Table 1's 15 among them."""
    r = cell_candidates(_perovskite(), CUBE2, irreps=list(r4_m3))
    assert len(r.candidates) == 25
    for glazer, symbol, number, vectors, origin in HOWARD_STOKES:
        hits = _describing(r, symbol, (cols(*vectors), origin))
        assert [c.number for c in hits] == [number], glazer
    # culled from Table 1 as not "simple" (our note on p. 784): Pmmn, (abc00d)
    assert any(c.number == 59 for c in r.candidates)


@pytest.mark.parametrize("bad, match", [
    ("S10", "list of \\(k, label\\) pairs"),
    (((h, h, h), "S10"), "list of \\(k, label\\) pairs"),
    (["S10"], "\\(\\(1/2, 1/2, 1/2\\), 'S10'\\)"),
    (["R4+"], "no block of this cell is labelled 'R4\\+'"),
    ([], "irreps is empty"),
    ([((h, 0, 0), "S10")], "which is no block of this cell"),
    ([(K_R, "S10", 1)], "must be a \\(k, label\\) pair"),
])
def test_irreps_refuses_what_names_no_one_block(lamno3_cell, bad, match):
    with pytest.raises(ValueError, match=match):
        CC._named_blocks(bad, list(lamno3_cell.blocks), lamno3_cell.cell.resolved_group)


def test_a_label_read_at_another_arm_of_its_star_is_refused(nacl_cell):
    """Positional labels are numbered arm by arm: name a block at the arm its labels are read at."""
    b = nacl_cell.blocks[1]
    assert len(b.arms) == 3 and b.k == ("0", "0", "1")
    other = next(a for a in b.arms if a != b.k)
    with pytest.raises(ValueError, match="another arm of the star"):
        cell_candidates(_nacl(), I3, irreps=[(other, b.irrep)])
    r = cell_candidates(_nacl(), I3, irreps=[(b.k, b.irrep)])
    assert r.irreps == (1,)


# ---------------------------------------------------------------- the two isotropy checks

def test_the_two_isotropy_checks_are_both_run_and_a_disagreement_raises(monkeypatch):
    """The positive arm of the agreement: blind check 2 (no group above any class) and the call raises."""
    cell_candidates(_perovskite(), I3)  # agrees on every class
    monkeypatch.setattr(CC, "_contained", lambda small, packed: np.zeros(len(packed), dtype=bool))
    with pytest.raises(RuntimeError, match="the two isotropy checks disagree"):
        cell_candidates(_perovskite(), I3)


def _signature(parent, result, candidate):
    """(star, modes, the block's isotropy group number, primary) per block, both routes."""
    group = result.cell.resolved_group
    metric = D._stated_parent_metric(parent, takes_reference=False)
    P, p = candidate.transform
    big = np.array([[float(x) for x in row] for row in P])
    small = np.array([float(x) for x in p])
    child = I._child_phase_bare(parent, candidate.symbol, big, small, metric)
    basis = D.distortion_basis(parent, child, (big, small))
    theirs = Counter()
    for comp in basis.components:
        number = re.search(r"\((\d+)\)", comp.isotropy_group)
        theirs[(tuple(sorted(star(group, comp.k))), comp.n_modes,
                int(number.group(1)) if number else None, comp.primary)] += 1
    ours = Counter((tuple(sorted(star(group, b.k))), b.n_modes,
                    result.cell.classes[b.isotropy[0]].domains[b.isotropy[1]].number, b.primary)
                   for b in candidate.blocks)
    return ours, theirs


@pytest.mark.parametrize("make, cell", [
    (_perovskite, I3), (_perovskite, cols((1, 0, 0), (0, 1, 0), (0, 0, 2))),
    (_nias, cols((2, 1, 0), (-1, 1, 0), (0, 0, 1))), (_lamno3_pnma, cols((2, 0, 0), (0, 1, 0), (0, 0, 1))),
], ids=["perovskite-own", "perovskite-X", "NiAs-sqrt3", "Pnma-2a"])
def test_every_candidate_agrees_with_distortion_basis_of_its_own_child(make, cell):
    """Every candidate's blocks against an independent route: one basis per child, spglib's groups."""
    parent = make()
    r = cell_candidates(parent, cell)
    for c in r.candidates:
        ours, theirs = _signature(parent, r, c)
        assert ours == theirs, (c.symbol, c.conjugacy_class)


@pytest.mark.slow
@pytest.mark.parametrize("make, cell, every", [
    (_perovskite, LAMNO3_P, 1), (_perovskite, CUBE2, 20), (_nacl, I3, 1),
    (lambda: rx.Phase(name="MgAl2O4", space_group="F d -3 m:2", cell=rx.Cell.cubic(8.08), atoms=[
        _atom("Mg", "Mg", 0.125, 0.125, 0.125), _atom("Al", "Al", 0.5, 0.5, 0.5),
        _atom("O", "O", 0.2624, 0.2624, 0.2624)]), I3, 1),
    (lambda: rx.Phase(name="TiO2", space_group="P 42/m n m", cell=_cell(4.594, 4.594, 2.959), atoms=[
        _atom("Ti", "Ti", 0, 0, 0), _atom("O", "O", 0.305, 0.305, 0)]), CUBE2, 7),
    (_nias, cols((2, 0, 0), (0, 2, 0), (0, 0, 1)), 1),
    (_lamno3_pnma, CUBE2, 2),
], ids=["perovskite-LaMnO3", "perovskite-2", "NaCl", "spinel", "rutile-2", "NiAs-2", "Pnma-2"])
def test_the_range_of_parents_agrees_with_distortion_basis(make, cell, every):
    parent = make()
    r = cell_candidates(parent, cell)
    for c in r.candidates[::every]:
        ours, theirs = _signature(parent, r, c)
        assert ours == theirs, (c.symbol, c.conjugacy_class)


@pytest.mark.slow
def test_the_doubled_cube_reproduces_the_spike():
    """117 modes; 6546 isotropy subgroups in 1254 classes of the 1427 (#1225's spike)."""
    r = cell_candidates(_perovskite(), CUBE2)
    assert r.n_modes == 117 and len(r.cell.classes) == 1427
    assert len(r.candidates) == 1254
    assert sum(len(c.subgroup.domains) for c in r.candidates) == 6546


# ---------------------------------------------------------------- mode fields and per-arm shares (D187)

def test_mode_fields_are_orthonormal_and_kept_by_the_group(nacl_cell):
    r = nacl_cell
    metric = np.diag([5.64 ** 2] * 3)
    for c in (r.candidates[2], r.candidates[-1]):
        fields = r.mode_fields(c)
        assert [f.shape[0] for f in fields] == [b.n_modes for b in c.blocks]
        for f in fields:
            gram = np.einsum("mni,ij,qnj->mq", f, metric, f)
            assert np.allclose(gram, np.eye(len(f)), atol=1e-9)
    with pytest.raises(ValueError, match="not a candidate"):
        r.mode_fields(10 ** 6)


def test_a_block_whose_group_permutes_its_three_arms_gives_each_a_third(nacl_cell):
    """D187 row 2: P-43m keeps two X modes over three arms; every field of them is 1/3 per arm."""
    r = nacl_cell
    (c,) = [x for x in r.candidates if x.number == 215]
    (block,) = c.blocks
    assert block.n_modes == 2 and len(block.arms) == 3
    (fields,) = r.mode_fields(c)
    rng = np.random.default_rng(7)
    for _ in range(3):
        field = np.tensordot(rng.standard_normal(2), fields, axes=1)
        shares = [s.share for s in r.arm_shares(field)]
        assert len(shares) == 3 and np.allclose(shares, 1 / 3, atol=1e-12)


def test_a_basis_change_inside_a_block_leaves_the_shares_and_one_weight_per_mode_moves(nacl_cell):
    """D187 row 1, with its positive arm: stored per-mode weights depend on the basis."""
    r = nacl_cell
    c = r.candidates[-1]  # L_c's own P1: every mode of the cell
    i = next(j for j, b in enumerate(c.blocks) if b.n_modes == 12 and len(b.arms) == 3)
    B = r.mode_fields(c)[i]
    rng = np.random.default_rng(11)
    a = rng.standard_normal(len(B))
    rot, _ = np.linalg.qr(rng.standard_normal((len(B), len(B))))
    B2 = np.tensordot(rot.T, B, axes=1)  # another orthonormal basis of the same block
    field, field2 = np.tensordot(a, B, axes=1), np.tensordot(rot.T @ a, B2, axes=1)
    assert np.allclose(field, field2)
    true = [s.share for s in r.arm_shares(field)]
    assert np.isclose(sum(true), 1.0) and len(true) == 3

    def naive(basis, amps):  # one stored weight per mode: Σ a_m² · share(mode m)
        w = np.array([[s.share for s in r.arm_shares(m)] for m in basis])
        return (amps ** 2 @ w) / np.sum(amps ** 2)

    assert np.allclose([s.share for s in r.arm_shares(field2)], true, atol=1e-12)
    assert not np.allclose(naive(B, a), naive(B2, rot.T @ a), atol=1e-3)


def test_k_and_minus_k_are_one_arm_where_no_operation_joins_them():
    """D187 row 3: P4mm in a, b, 4c; (0, 0, 1/4) and its negative are two stars, one real arm."""
    r = cell_candidates(_p4mm(), cols((1, 0, 0), (0, 1, 0), (0, 0, 4)))
    quarter = [i for i, b in enumerate(r.blocks) if b.k == ("0", "0", "1/4")]
    assert quarter and all(r.blocks[i].arms == (("0", "0", "1/4"),) for i in quarter)
    assert not any(b.k == ("0", "0", "3/4") for b in r.blocks)
    p1 = r.candidates[-1]
    j = p1.blocks.index(next(b for b in p1.blocks if b.block == quarter[0]))
    field = r.mode_fields(p1)[j][0]
    (row,) = [s for s in r.arm_shares(field)]
    assert row.arm == ("0", "0", "1/4") and np.isclose(row.share, 1.0, atol=1e-12)
    # the positive arm: k alone (unfolded) holds half of a real field's norm
    pos, cell = r.positions, np.array([1.0, 1.0, 4.0])
    part = np.zeros(field.shape, dtype=complex)
    for t in range(4):  # the translations (0, 0, t) modulo the cell, k.t = t/4
        moved = np.empty_like(field)
        for n, p in enumerate(pos):
            d = (pos - (p + [0, 0, t])) / cell
            moved[np.argmin(np.abs(d - np.rint(d)).sum(axis=1))] = field[n]
        part += np.exp(-2j * np.pi * t / 4) * moved / 4
    assert np.isclose(np.vdot(part, part).real / np.sum(field ** 2), 0.5, atol=1e-9)


def test_arm_shares_refuses_a_field_of_the_wrong_shape(nacl_cell):
    with pytest.raises(ValueError, match="one displacement per atom of positions"):
        nacl_cell.arm_shares(np.zeros((3, 3)))
