"""The magnetic groups of a whole star of k (``magnetic/_full_star.py``).

The comparisons are of three kinds: an identity (two routes to one list of groups, a
sum that must close), a second engine asked the same question (``isotropy.candidates``
at one arm, spglib reading a generic member from its moments alone), and a published
arrangement.  Each comparison has an arm that must fail.
"""

from fractions import Fraction

import numpy as np
import pytest

from rietx.crystallography.magnetic import _full_star as fs
from rietx.crystallography.magnetic import isotropy
from rietx.crystallography.magnetic.operators import MagneticGroup
from rietx.crystallography.representation import irreps

Z, H, T, Q4 = Fraction(0), Fraction(1, 2), Fraction(1, 3), Fraction(1, 4)
GENERAL = (0.13, 0.21, 0.37)
ORIGIN = (0.0, 0.0, 0.0)

C2C = ("C 1 2/c 1", [(H, H, Z), (-H, H, Z)])
CUBIC_X = ("P m -3 m", [(Z, Z, H), (Z, H, Z), (H, Z, Z)])
CUBIC_M = ("P m -3 m", [(H, H, Z), (H, Z, H), (Z, H, H)])
TETRA_X = ("P 4/m m m", [(Z, H, Z), (H, Z, Z)])
TETRA_THIRD = ("P 4/m m m", [(T, Z, Z), (Z, T, Z)])
CUBIC_THIRD = ("P m -3 m", [(T, Z, Z), (Z, T, Z), (Z, Z, T)])


def _routes(group, arms, kept=None):
    """Per irrep of the star, (label, the groups' route, the directions' route over ``kept`` arms)."""
    sg = irreps._resolve(group)
    star = fs._whole_star(sg, arms)
    _, q, masks = fs._star_cell(sg, star)
    little = fs._Little(sg, star[0], q)
    found = fs._star_irreps(sg, star[0], q, little)
    groups = fs._group_route(q, masks, [i.character for i in found])
    for irrep, listed in zip(found, groups):
        space = fs._star_space(sg, q, little, irrep.members[0], star if kept is None else star[:kept])
        yield irrep.label, listed, fs._direction_route(q, space)


def _elements(q, group, cell_basis):
    """``group``, stated in the cell ``cell_basis``, as (element of G/L0, time reversal) pairs."""
    inverse = isotropy._exact_inverse(cell_basis)
    forward = [[Fraction(v) for v in row] for row in cell_basis]
    listed = {(op.rotation, op.translation, op.time_reversal) for op in group.all_operations()}
    out = set()
    for e in range(q.n):
        try:
            rotation = isotropy._rotation_in_cell(np.array(q.rotation(e), dtype=int), inverse, forward)
        except RuntimeError as refusal:            # this rotation does not keep that cell
            assert "not invariant" in str(refusal)
            continue
        shift = q.translation(e)
        moved = tuple(sum(inverse[i][j] * shift[j] for j in range(3)) % 1 for i in range(3))
        key = tuple(tuple(int(v) for v in row) for row in np.asarray(rotation))
        out |= {(e, theta) for theta in (1, -1) if (key, moved, theta) in listed}
    return out


def _conjugate_keys(q, elements):
    mask = np.zeros((2, q.n), dtype=bool)
    for e, theta in elements:
        mask[(1 - theta) // 2, e] = True
    return frozenset(fs._conjugates(q, mask))


def _quotient(group, arms):
    sg = irreps._resolve(group)
    return fs._star_cell(sg, fs._whole_star(sg, arms))[1]


# ------------------------------------------------------------------ the arm list

@pytest.mark.parametrize("arms, words", [
    ([(T, Z, Z), (Z, T, Z)], ["missing (0, 0, 1/3)", "(1/3, 0, 0), (0, 1/3, 0)"]),
    ([(T, Z, Z)], ["missing (0, 0, 1/3), (0, 1/3, 0)"]),
    ([(T, Z, Z), (Z, T, Z), (Z, Z, T), (H, Z, Z)], ["not in that star: (1/2, 0, 0)"]),
    ([(1 / 3, 0, 0), (0, 1 / 3, 0), (0, 0, 1 / 3)], ["float"]),
    ((T, Z, Z), ["list of propagation vectors", "[(k1, k2, k3)]"]),
    ([], ["list of propagation vectors"]),
])
def test_an_arm_list_that_is_not_one_whole_star_is_refused_by_name(arms, words):
    with pytest.raises(ValueError) as refusal:
        fs.full_star_candidates("P m -3 m", ORIGIN, arms)
    assert all(w in str(refusal.value) for w in words), str(refusal.value)
    assert "bug" not in str(refusal.value)


def test_an_arm_is_named_once_whichever_sign_it_is_given_with():
    sg = irreps._resolve("P 4/m m m")
    assert fs._whole_star(sg, [(T, Z, Z), (-T, Z, Z), (Z, -T, Z)]) == ((T, Z, Z), (Z, -T, Z))
    # P 3 has no inversion: -k is not in the star of k, and is still the same real arm
    assert fs._whole_star(irreps._resolve("P 3"), [(T, T, Z)]) == ((T, T, Z),)


# ------------------------------------------------------------------ the two routes

@pytest.mark.parametrize("group, arms", [
    C2C, TETRA_X, TETRA_THIRD, CUBIC_M,
    pytest.param(*CUBIC_X, marks=pytest.mark.slow), pytest.param(*CUBIC_THIRD, marks=pytest.mark.slow)])
def test_the_two_routes_give_one_list_and_a_dropped_arm_makes_them_differ(group, arms):
    for label, groups, directions in _routes(group, arms):
        assert len(fs._agree(label, groups, directions)) == len(groups)
    for label, groups, directions in _routes(group, arms, kept=len(arms) - 1):
        with pytest.raises(RuntimeError, match="the two routes disagree"):
            fs._agree(label, groups, directions)


@pytest.mark.parametrize("group, site, arms", [
    ("P -3", GENERAL, [(T, T, H)]), ("P 6/m", GENERAL, [(T, T, Z)]),
    ("P n m a", GENERAL, [(H, Z, H)]),
    ("F d -3 m:2", (0.0, 0.0, 0.0), [(Z, Z, Z)]),
    (C2C[0], GENERAL, C2C[1]), (TETRA_THIRD[0], GENERAL, TETRA_THIRD[1]),
    (CUBIC_M[0], GENERAL, CUBIC_M[1]),
    pytest.param(CUBIC_THIRD[0], ORIGIN, CUBIC_THIRD[1], marks=pytest.mark.slow)])
def test_the_one_arm_directions_are_the_candidates_of_that_arm(group, site, arms):
    """Operation for operation, at 2k inside and outside the reciprocal lattice, labels included."""
    star, q = fs.full_star_candidates(group, site, arms, identify_groups=False), _quotient(group, arms)
    one = isotropy.candidates(group, site, arms[0], identify_groups=False)
    assert [b.irrep for b in star.blocks] == list(dict.fromkeys(c.irrep_label for c in one))
    ours = sorted((c.irrep, c.free_amplitudes, sorted(_conjugate_keys(q, c.direction.stabilizer)))
                  for c in star if len(c.arms) == 1)
    theirs = sorted((c.irrep_label, c.free_amplitudes,
                     sorted(_conjugate_keys(q, _elements(q, c.group, c.cell.basis))))
                    for c in one)
    assert ours == theirs
    if len(arms) == 1:
        assert len(star) == len(one)
    # the arm that must fail: the same groups with every time reversal dropped
    plain = sorted((c.irrep, c.free_amplitudes,
                    sorted(_conjugate_keys(q, {(e, 1) for e, _ in c.direction.stabilizer})))
                   for c in star if len(c.arms) == 1)
    assert plain != theirs


# ------------------------------------------------------------- against the moments

@pytest.mark.parametrize("group, site, arms", [
    (C2C[0], GENERAL, C2C[1]), (TETRA_THIRD[0], ORIGIN, TETRA_THIRD[1]),
    (TETRA_X[0], GENERAL, TETRA_X[1]),
    pytest.param(CUBIC_THIRD[0], ORIGIN, CUBIC_THIRD[1], marks=pytest.mark.slow)])
def test_spglib_reads_each_group_from_the_moments_of_a_generic_member(group, site, arms):
    spglib = pytest.importorskip("spglib")
    star = fs.full_star_candidates(group, site, arms)
    big = np.array(star.basis, dtype=float)
    positions = star.positions @ np.linalg.inv(big).T % 1.0
    parent = np.linalg.solve(big.T, star.lattice)
    rng = np.random.default_rng(3)
    for c in star:
        fields = star.mode_fields(c)
        assert fields.shape[0] == c.free_amplitudes
        moments = np.tensordot(rng.normal(size=len(fields)), fields, axes=1) @ parent
        read = spglib.get_magnetic_symmetry_dataset(
            (star.lattice, positions, [1] * len(positions), 3 * moments / np.max(np.abs(moments))),
            symprec=1e-5)
        named = spglib.get_magnetic_spacegroup_type(read.uni_number).bns_number
        assert (named, len(read.rotations)) == (c.bns_number, len(c.direction.stabilizer)), c.label
        # the arm that must fail: one atom's moment replaced by another direction and size
        broken = moments / np.max(np.abs(moments))
        broken[0] = [0.31, -1.7, 0.93]
        read = spglib.get_magnetic_symmetry_dataset(
            (star.lattice, positions, [1] * len(positions), 3 * broken), symprec=1e-5)
        assert read is None or len(read.rotations) < len(c.direction.stabilizer) or len(
            c.direction.stabilizer) == 1


def test_every_operation_leaves_its_family_alone_and_a_wrong_time_reversal_does_not():
    star = fs.full_star_candidates(TETRA_THIRD[0], GENERAL, TETRA_THIRD[1], identify_groups=False)
    inverse = np.linalg.inv(np.array(star.basis, dtype=float))
    positions = star.positions @ inverse.T
    caught = 0
    for c in star:
        fields = star.mode_fields(c) @ inverse.T
        for op in c.group.all_operations():
            assert np.allclose(isotropy._apply_domain(op, positions, fields), fields, atol=1e-9)
            wrong = type(op)(op.rotation, op.translation, -op.time_reversal)
            caught += not np.allclose(isotropy._apply_domain(wrong, positions, fields), fields, atol=1e-3)
    assert caught == sum(len(c.direction.stabilizer) for c in star)


# ------------------------------------------------------------------ the arm shares

def test_arm_shares_sum_to_one_and_do_not_depend_on_the_basis_of_a_block():
    star = fs.full_star_candidates(CUBIC_M[0], GENERAL, CUBIC_M[1], identify_groups=False)
    rng = np.random.default_rng(11)
    state = star._state
    fields = rng.normal(size=star.positions.shape)
    shares = star.arm_shares(fields)
    assert {s.block for s in shares} == set(range(len(star.blocks)))
    per_block = np.array([s.share for s in shares]).reshape(len(star.blocks), 3)
    assert np.allclose(per_block.sum(axis=1), 1.0, rtol=0, atol=1e-12)
    before, turned = state.modes, []
    worst = 0.0
    for modes in before:                 # copies x 3N x r, turned as one basis of the whole block
        flat = modes.transpose(1, 0, 2).reshape(modes.shape[1], -1)
        rotation, _ = np.linalg.qr(rng.normal(size=(flat.shape[1],) * 2))
        turned.append((flat @ rotation).reshape(modes.shape[1], len(modes), -1).transpose(1, 0, 2))
    state.modes = tuple(turned)
    try:
        again = star.arm_shares(fields)
        # the arm that must fail: one stored weight per mode, summed without cross terms
        for index, (old, new) in enumerate(zip(before, turned)):
            x = state.whiten(fields)
            flat = new.transpose(1, 0, 2).reshape(new.shape[1], -1)
            amplitudes = flat.T @ x
            weights = np.array([state.arm_norms(column, star.arms) for column in flat.T])
            wrong = (amplitudes ** 2 @ weights) / (amplitudes @ amplitudes)
            worst = max(worst, np.max(np.abs(wrong - per_block[index])))
    finally:
        state.modes = before
    assert np.allclose([s.share for s in again], [s.share for s in shares], rtol=0, atol=1e-12)
    assert worst > 0.01


@pytest.mark.parametrize("group, site, arms", [
    (CUBIC_M[0], GENERAL, CUBIC_M[1]),
    pytest.param(CUBIC_THIRD[0], ORIGIN, CUBIC_THIRD[1], marks=pytest.mark.slow)])
def test_an_equal_three_arm_mode_gives_the_total_over_root_three_on_each_arm(group, site, arms):
    """At (1/3, 0, 0) k and -k are one arm: counted apart they would give the total over root six."""
    star = fs.full_star_candidates(group, site, arms, identify_groups=False)
    equal = [c for c in star if c.direction.rank == 1 and len(c.arms) == 3]
    assert equal
    for c in equal:
        field = star.mode_fields(c)[0]
        total = np.linalg.norm(star._state.whiten(field))
        amplitudes = [total * np.sqrt(s.share) for s in star.arm_shares(field)]
        assert np.allclose(amplitudes, total / np.sqrt(3), rtol=1e-12)
    single = next(c for c in star if len(c.arms) == 1)
    assert sorted(round(s.share, 12) for s in star.arm_shares(star.mode_fields(single)[0])) == [0, 0, 1]


def test_the_shares_are_of_the_moments_in_the_stated_cell():
    """Against Fourier sums over the parent translations of the moments in Å-frame components."""
    cell = np.diag([4.0, 4.0, 12.0])
    star = fs.full_star_candidates(TETRA_THIRD[0], GENERAL, TETRA_THIRD[1], cell=cell, identify_groups=False)
    placeholder = fs.full_star_candidates(TETRA_THIRD[0], GENERAL, TETRA_THIRD[1], identify_groups=False)
    field = np.random.default_rng(5).normal(size=star.positions.shape)
    by_atom = star.positions.reshape(-1, 9, 3)
    shifts = by_atom - by_atom[:, :1]

    def shares(part, frame):
        moments = (part @ frame).reshape(-1, 9, 3)
        out = []
        for k in star.arms:
            phase = np.exp(-2j * np.pi * (shifts @ np.array([float(c) for c in k])))
            out.append(2 * np.sum(np.abs(np.sum(phase[..., None] * moments, axis=1)) ** 2) / 9)
        return np.array(out) / np.sum(moments ** 2)

    got = np.array([s.share for s in star.arm_shares(field)]).reshape(len(star.blocks), 2)
    wrong = []
    for index, modes in enumerate(star._state.modes):
        flat = modes.transpose(1, 0, 2).reshape(modes.shape[1], -1)
        part = star._state.unwhiten((flat @ (flat.T @ star._state.whiten(field)))[None])[0]
        assert np.allclose(got[index], shares(part, cell), rtol=0, atol=1e-10)
        # the arm that must fail: the metric used when no cell is stated
        wrong.append(np.max(np.abs(got[index] - shares(part, isotropy.compatible_cell(star.space_group)))))
    assert max(wrong) > 0.01
    with pytest.raises(ValueError, match="cell="):
        placeholder.arm_shares(field)
    with pytest.raises(ValueError, match="finite"):
        star.arm_shares(field * np.nan)


def test_a_stated_cell_is_read_as_the_parents_and_the_patterns_are_orthonormal_in_it():
    cell = np.array([[4.0, 0.0, 0.0], [0.0, 4.00001, 0.0], [0.0, 0.0, 12.0]])
    star = fs.full_star_candidates(TETRA_THIRD[0], GENERAL, TETRA_THIRD[1], cell=cell, identify_groups=False)
    assert star.cell_reading.moved and "cell=" in str(star)
    parent = np.linalg.solve(np.array(star.basis, dtype=float).T, star.lattice)
    assert np.allclose(np.linalg.norm(parent, axis=1), [4.0, 4.0, 12.0], atol=2e-5)
    fields = star.mode_fields(star.candidates[0]) @ parent
    assert np.allclose(np.einsum("aij,bij->ab", fields, fields), np.eye(len(fields)), atol=1e-9)
    with pytest.raises(ValueError, match=r"full_star_candidates\(cell=\)"):
        fs.full_star_candidates(TETRA_THIRD[0], GENERAL, TETRA_THIRD[1], cell=np.diag([4.0, 5.0, 6.0]))


def test_the_arms_a_candidate_names_are_the_arms_its_moments_reach():
    star = fs.full_star_candidates(TETRA_THIRD[0], GENERAL, TETRA_THIRD[1], cell=np.diag([4.0, 4.0, 9.0]),
                                   identify_groups=False)
    for c in star:
        shares = np.array([[s.share for s in star.arm_shares(f)] for f in star.mode_fields(c)])
        assert tuple(a for a, s in zip(star.arms, shares.max(axis=0)) if s > 1e-9) == c.arms


# --------------------------------------------------------------- the irreps filter

def test_irreps_is_a_filter_on_the_same_list():
    whole = fs.full_star_candidates(TETRA_X[0], ORIGIN, TETRA_X[1])
    label = whole.blocks[1].irrep
    some = fs.full_star_candidates(TETRA_X[0], ORIGIN, TETRA_X[1], irreps=[(TETRA_X[1][0], label)])
    assert some.blocks == whole.blocks and some.irreps == (1,)
    assert [c.label for c in some] == [c.label for c in whole if c.irrep == label]
    with pytest.raises(ValueError, match="without its k"):
        fs.full_star_candidates(TETRA_X[0], ORIGIN, TETRA_X[1], irreps=[label])


# ------------------------------------------------------------ published structures

def _ca3cuni2(partner: float):
    """The published arrangement of Ca3CuNi2(PO4)4 and the star's candidates at its two sites.

    Pomjakushin (2014), *J. Phys.: Condens. Matter* **26**, 496002, § 2, eq. (1) and
    Table 1(a): k₁ = (½, ½, 0) on the first orbit and k₂ = (−½, ½, 0) on its image
    under −x, y, −z+½.  ``partner`` is the sign of the Ni across the Cu centre: +1 as
    published, −1 the arrangement one sentence of § 2 gives when read literally.
    """
    group, arms = C2C
    ni, m_ni = np.array([0.62065, 0.5353, 0.96795]), np.array([0.1539, -0.1984, -1.7917])
    cu, m_cu = np.array([0.0, 0.5, 0.0]), np.array([0.3238, -0.1426, -0.3601])
    turn, half = np.diag([-1.0, 1.0, -1.0]), np.array([0.0, 0.0, 0.5])
    stars = {"Ni": fs.full_star_candidates(group, tuple(ni), arms),
             "Cu": fs.full_star_candidates(group, tuple(cu), arms)}
    big = np.array(stars["Ni"].basis, dtype=float)
    parent = np.linalg.solve(big.T, stars["Ni"].lattice)
    unit = parent / np.linalg.norm(parent, axis=1)[:, None]

    def moment(x, species):
        first, m = (ni, m_ni) if species == "Ni" else (cu, m_cu)
        starts = [(first, 1.0)] + ([(2 * cu - first, partner)] if species == "Ni" else [])
        hits = []
        for start, sign in starts:
            for origin, value, k in ((start, m, (0.5, 0.5, 0.0)),
                                     (turn @ start + half, turn @ m, (-0.5, 0.5, 0.0))):
                for centring in (np.zeros(3), np.array([0.5, 0.5, 0.0])):
                    t = x - origin - centring
                    if np.allclose(t, np.round(t), atol=1e-6):
                        hits.append(sign * value * np.cos(2 * np.pi * np.dot(k, np.round(t) + centring)))
        (hit,) = hits
        return hit

    # Table 1(a)'s second-orbit rows, which the construction must return
    assert np.allclose(moment(np.array([0.37935, 0.5353, 0.53205]), "Ni"), [0.1539, 0.1984, -1.7917])
    assert np.allclose(moment(np.array([0.0, 0.5, 0.5]), "Cu"), [-0.3238, -0.1426, 0.3601])
    moments = {s: np.array([moment(x, s) for x in star.positions]) @ unit for s, star in stars.items()}
    return stars, moments, big, parent


def _five_points(partner: float) -> dict[int, bool]:
    spglib = pytest.importorskip("spglib")
    stars, moments, big, parent = _ca3cuni2(partner)
    positions = np.vstack([stars[s].positions for s in ("Ni", "Cu")]) @ np.linalg.inv(big).T
    types = [1] * len(moments["Ni"]) + [2] * len(moments["Cu"])
    read = spglib.get_magnetic_symmetry_dataset(
        (stars["Ni"].lattice, positions, types, np.vstack([moments["Ni"], moments["Cu"]])), symprec=1e-5)
    named = spglib.get_magnetic_spacegroup_type(read.uni_number).bns_number
    points = {1: named == "15.91"}
    at_cu = [b.irrep for b in stars["Cu"].blocks]
    points[2] = len(at_cu) == 1 and len(stars["Ni"].blocks) == 2
    own = at_cu[0]

    def outside(species, label):
        star = stars[species]
        general = max((c for c in star if c.irrep == label), key=lambda c: c.free_amplitudes)
        span = (star.mode_fields(general) @ parent).reshape(general.free_amplitudes, -1).T
        target = moments[species].reshape(-1)
        fit, *_ = np.linalg.lstsq(span, target, rcond=None)
        return np.linalg.norm(target - span @ fit) / np.linalg.norm(target)

    other = next(b.irrep for b in stars["Ni"].blocks if b.irrep != own)
    points[3] = outside("Ni", own) < 1e-8 and outside("Cu", own) < 1e-8 and outside("Ni", other) > 0.1
    small = next(i for i in irreps.small_irreps(C2C[0], C2C[1][0]) if i.label == own)
    points[4] = bool(np.isclose(small.characters[small.little.inversion_index], -1))
    points[5] = all(any(c.irrep == own and c.bns_number == "15.91" and len(c.arms) == 2
                        and len(c.direction.stabilizer) == len(read.rotations) for c in star)
                    for star in stars.values())
    return points


def test_the_published_two_arm_structure_of_ca3cuni2po44():
    assert _five_points(+1.0) == {1: True, 2: True, 3: True, 4: True, 5: True}


def test_that_bar_fails_on_the_arrangement_with_one_trimer_partner_reversed():
    assert _five_points(-1.0) == {1: False, 2: True, 3: False, 4: True, 5: False}


#: The groups of the published models' sections, named by spglib from their moments
#: alone at k = 1/4 and 1/3: (arms carried, BNS number, operations, the cell they
#: were counted in, in parent cells).  The models: CeAlGe, one and two arms of (α, 0, 0),
#: Puphal et al. (2020), *Phys. Rev. Lett.* **124**, 017202, supplement § IV; MnGe,
#: one, two and three arms of (0, β, 0), Pomjakushin et al. (2023), *Phys. Rev. B*
#: **107**, 024410, § IV B.  Both papers' k are incommensurate and print superspace
#: groups, so these names are derived, not quoted.
SECTIONS = {
    ("CeAlGe", Q4): [(1, "28.92", 8, 4), (1, "33.149", 8, 4), (1, "7.28", 4, 4), (2, "32.141", 8, 16),
                     (2, "78.23", 8, 16), (2, "76.11", 8, 16), (2, "7.31", 4, 16), (2, "1.3", 2, 16)],
    ("CeAlGe", T): [(1, "34.164", 8, 3), (1, "31.134", 8, 3), (1, "7.31", 4, 3), (2, "34.164", 8, 9),
                    (2, "78.24", 8, 9), (2, "76.12", 8, 9), (2, "7.31", 4, 9), (2, "1.3", 2, 9)],
    ("MnGe", Q4): [(1, "4.10", 4, 4), (1, "1.3", 2, 4), (2, "4.10", 4, 16), (2, "1.3", 2, 16),
                   (3, "146.12", 6, 64), (3, "1.3", 2, 64)],
    ("MnGe", T): [(1, "19.27", 4, 3), (1, "19.25", 4, 3), (1, "4.7", 2, 3), (2, "19.25", 4, 9),
                  (2, "4.9", 2, 9), (2, "4.7", 2, 9), (2, "1.1", 1, 9), (3, "198.9", 12, 27),
                  (3, "19.25", 4, 27), (3, "146.10", 3, 27), (3, "4.7", 2, 27), (3, "1.1", 1, 27)],
}
PARENTS = {"CeAlGe": ("I 41 m d", (0.0, 0.0, 0.0), lambda k: [(k, Z, Z), (Z, k, Z)]),
           "MnGe": ("P 21 3", (0.138, 0.138, 0.138), lambda k: [(Z, k, Z), (k, Z, Z), (Z, Z, k)])}


@pytest.mark.parametrize("compound, k", list(SECTIONS), ids=lambda v: str(v).replace("/", "_"))
def test_every_group_of_the_published_multi_k_models_is_in_the_list(compound, k):
    """Up to conjugacy: one class holds both hands where the parent has a mirror (76.11, 78.23).

    ``class_names`` says so on the candidate; naming every conjugate one by one is its oracle.
    """
    group, site, arms = PARENTS[compound]
    star = fs.full_star_candidates(group, site, arms(k))
    q = _quotient(group, arms(k))
    operators = fs._Operators(q, star.basis)
    volume = abs(np.linalg.det(np.array(star.basis, dtype=float)))

    def listed(irrep, named):
        out = set()
        for c in star:
            if c.irrep != irrep:
                continue
            mask = np.zeros((2, q.n), dtype=bool)
            for e, theta in c.direction.stabilizer:
                mask[(1 - theta) // 2, e] = True
            names = set()
            for packed in fs._conjugates(q, mask):
                rows = np.frombuffer(packed, dtype=np.uint8).reshape(2, -1)
                rows = np.unpackbits(rows, axis=1, count=q.n)
                member = MagneticGroup.from_operations(
                    [operators(int(e), 1 - 2 * p) for p in (0, 1) for e in np.flatnonzero(rows[p])])
                names.add(fs._identified(member, star.lattice).bns_number)
            assert names == set(c.class_names) and c.class_names[0] == c.bns_number
            out |= {(len(c.arms), name, round(len(c.direction.stabilizer) / volume, 6))
                    for name in (names if named == "class" else [c.bns_number])}
        return out

    # operations per parent cell do not depend on the cell the group is counted in
    wanted = {(n, bns, round(ops / cells, 6)) for n, bns, ops, cells in SECTIONS[compound, k]}
    own, other = (b.irrep for b in star.blocks)
    small = next(i for i in irreps.small_irreps(group, arms(k)[0]) if i.label == own)
    # the published irrep: -1 on the operation that keeps the arm, its translation phase apart
    ((w, character),) = [(w, c) for w, c in zip(small.little.translations, small.characters) if any(w)]
    assert np.isclose(character, -np.exp(-2j * np.pi * float(sum(a * b for a, b in zip(arms(k)[0], w)))))
    assert wanted <= listed(own, "class")
    missed = {row[1] for row in wanted - listed(own, "group")}
    assert missed == ({"78.23" if k == Q4 else "78.24"} if compound == "CeAlGe" else set())
    # the other irrep must miss some, but for MnGe at 1/4, where the two have the same group types
    assert (wanted <= listed(other, "class")) == ((compound, k) == ("MnGe", Q4))


# ------------------------------------------------------------------------ the size

@pytest.mark.slow
def test_three_arms_of_p_m_3_m_at_one_third_list_117_directions():
    star = fs.full_star_candidates(CUBIC_THIRD[0], ORIGIN, CUBIC_THIRD[1])
    assert len(star) == 117
    assert all(c.identification is not None for c in star)
