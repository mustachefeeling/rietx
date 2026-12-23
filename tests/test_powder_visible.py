"""The powder class of a modulated model: :func:`isotropy.powder_visible` (issue #678, A4).

What a powder sees of a satellite is |F_⊥|² (or |Q·F|²) of its vector
amplitude **summed over sites**, added over every satellite at one d.  The
arms, each with what a failure would mean:

* the count: one Bravais orbit gives 1, 2, 3, 4 or 6 independent
  combinations of its Re(S S†) for a cubic, uniaxial, orthorhombic,
  monoclinic or triclinic **line** (Shirane 1959 for the first two), and the
  line's group, not the parent's, sets it;
* invariance: a parent operation's image (a domain on the line, or another
  arm of the star) and a global phase give the same powder;
* the multi-orbit positive arm: the phase between Ce₂Pd₂Sn's two Ce orbits,
  refined from a powder at 0.015(6) against δ(½ − 2x) = 0.0151 expected
  (Rodríguez-Carvajal & Bourée 2012, § 11.1), changes the shells, while a per-site Re(S S†) predicate (A4's withdrawn wording,
  the negative arm) cannot see it;
* chirality, the antisymmetric part, is never seen;
* at 2k ∈ L* the special case is :func:`isotropy.powder_intensities` and
  :func:`isotropy.powder_equivalent`'s classes, on main's type-I fcc fixture.
"""

from __future__ import annotations

from fractions import Fraction

import numpy as np
import pytest

from rietx.crystallography.adp import cartesian_basis
from rietx.crystallography.magnetic import isotropy
from rietx.crystallography.superspace import generate


def _lattice(cell) -> np.ndarray:
    """The row-vector lattice (rows a, b, c) of a cell, in Å."""
    return np.asarray(cartesian_basis(*cell), dtype=np.float64).T


def _sites(positions, waves, q, lattice):
    """A Fourier model as powder_visible takes it, from sites and their m = +1 amplitudes.

    ``waves`` are Cartesian S_j for the harmonic at +k (the m = −1 one is the
    conjugate, a real structure), converted to contravariant components on
    ``lattice``.  ``q`` is the declared q as floats; the amplitude of (h k l m)
    is F = Σ_j S_{m,j}·exp(2πi (H + m q)·r_j) (Rodríguez-Carvajal & Bourée 2012,
    eq. (43)).
    """
    r = np.asarray(positions, dtype=np.float64)
    s = np.asarray(waves, dtype=np.complex128) @ np.linalg.inv(lattice)
    qv = np.asarray(q, dtype=np.float64)

    def F(hklm):
        qf = hklm[:, :3] + hklm[:, 3:4] * qv
        phase = np.exp(2j * np.pi * (qf @ r.T))                       # (n, sites)
        plus = phase @ s
        minus = phase @ np.conj(s)
        return np.where((hklm[:, 3] > 0)[:, None], plus, minus)

    return F


# --------------------------------------------------------------------------
# the count, per line
# --------------------------------------------------------------------------

#: (basic group keeping ±q, q, cell, λ, expected count): a Bravais site at the
#: origin, one orbit, so F does not depend on H.  The cubic case is the R point
#: (½,½,½) reached as λ = ½ on (½,½,γ): no superspace group is cubic (a fully
#: rational q is a section), but every satellite of R is enumerated, and that set
#: is cubic.  Ce₂Pd₂Sn's line, P b a m (α,0,0) on a tetragonal metric, is 3, not 2.
COUNTS = [
    ("P 4/m m m", "(1/2,1/2,γ)", (4.0, 4.0, 4.0, 90, 90, 90), (Fraction(1, 2),), 1),
    ("P 4/m m m", "(0,0,γ)", (4.0, 4.0, 5.0, 90, 90, 90), (0.3,), 2),
    ("P 6/m m m", "(0,0,γ)", (4.0, 4.0, 5.0, 90, 90, 120), (0.3,), 2),
    ("P -3 m 1", "(0,0,γ)", (4.0, 4.0, 5.0, 90, 90, 120), (0.3,), 2),
    ("P m m m", "(α,0,0)", (4.0, 5.0, 6.0, 90, 90, 90), (0.3,), 3),
    ("P b a m", "(α,0,0)", (7.8, 7.8, 3.9, 90, 90, 90), (0.105,), 3),
    ("P 1 2/m 1", "(α,0,γ)", (4.0, 5.0, 6.0, 90, 100, 90), (0.3, 0.2), 4),
    ("P -1", "(α,β,γ)", (4.0, 5.0, 6.0, 80, 100, 110), (0.3, 0.2, 0.1), 6),
]


def _response(group, cell, lambdas, v, d_min=1.0):
    lattice = _lattice(cell)
    return isotropy.powder_visible(_sites([(0, 0, 0)], [v], (0, 0, 0), lattice), group,
                                   "magnetic", lattice=lattice, lambdas=lambdas,
                                   d_min=d_min).shell_intensity


@pytest.mark.parametrize("symbol, q, cell, lambdas, expected", COUNTS,
                         ids=[f"{c[0]} {c[1]}" for c in COUNTS])
def test_one_orbit_shows_as_many_combinations_as_its_lines_laue_class_has(
        symbol, q, cell, lambdas, expected):
    """The rank of Re(S S†) ↦ shell intensities is the line's invariant count.

    Each shell is linear in the site's 3×3 Re(S S†), so six real moments (the
    three axes and three sums of two) give its six columns by linearity; their
    rank is how many combinations a powder carries.  Measured (macOS arm64): the
    kept singular values are ≥ 0.18 of the largest and the dropped ones ≤ 2.2e-16,
    so the cut at 1e-9 separates nothing measured.
    """
    group = generate(symbol, q)[0]
    axes = [np.eye(3)[i] for i in range(3)]
    cols = [_response(group, cell, lambdas, v) for v in axes]
    for i, j in ((0, 1), (0, 2), (1, 2)):
        cols.append(_response(group, cell, lambdas, axes[i] + axes[j]) - cols[i] - cols[j])
    s = np.linalg.svd(np.column_stack(cols), compute_uv=False)
    assert int(np.sum(s > 1e-9 * s[0])) == expected
    assert np.all((s / s[0] > 0.1) | (s / s[0] < 1e-14))


# --------------------------------------------------------------------------
# Ce₂Pd₂Sn: the multi-orbit positive arm, and the per-site negative arm
# --------------------------------------------------------------------------

#: x_Ce and δ from Rodríguez-Carvajal & Bourée (2012) § 11.1 (k = (δ,0,0),
#: δ ≈ 0.105 at 4 K, x_Ce = 0.1781); the cell is a tetragonal metric of the
#: compound's shape chosen here (a = 7.8, c = 3.9 Å), not the published one.
CE_X, CE_DELTA = 0.1781, 0.105
CE_CELL = (7.8, 7.8, 3.9, 90, 90, 90)
#: Ob₁ = {Ce1, Ce4}, Ob₂ = {Ce3, Ce2}, the paper's table on p. 41
CE_SITES = {"Ce1": (CE_X, 0.5 + CE_X, 0.5), "Ce4": (0.5 + CE_X, 1 - CE_X, 0.5),
            "Ce3": (0.5 - CE_X, CE_X, 0.5), "Ce2": (1 - CE_X, 0.5 - CE_X, 0.5)}


def _ce_waves(phi, direction=(0, 0, 1)):
    """Γ₃: S(Ce1) = w, S(Ce4) = α*w, S(Ce3) = w′, S(Ce2) = α*w′, w′ = e^{−2πiφ}w, α = e^{πiδ}."""
    alpha = np.exp(1j * np.pi * CE_DELTA)
    w = np.asarray(direction, dtype=np.complex128)
    wp = np.exp(-2j * np.pi * phi) * w
    return [w, np.conj(alpha) * w, wp, np.conj(alpha) * wp]


@pytest.fixture(scope="module")
def ce_line():
    return generate("P b a m", "(α,0,0)")[0], _lattice(CE_CELL)


def _ce(ce_line, phi, *, d_min=1.2):
    group, lattice = ce_line
    model = _sites(list(CE_SITES.values()), _ce_waves(phi), (CE_DELTA, 0, 0), lattice)
    return isotropy.powder_visible(model, group, "magnetic", lattice=lattice,
                                   lambdas=(CE_DELTA,), d_min=d_min)


def _per_site(phi):
    """A4's withdrawn predicate: each site's own Re(S S†), sorted, which the Laue projection would only coarsen."""
    return sorted(np.round(np.real(np.outer(s, np.conj(s))), 15).ravel().tolist()
                  for s in _ce_waves(phi))


def test_the_inter_orbit_phase_of_ce2pd2sn_changes_what_a_powder_sees(ce_line):
    """φ = 0 against the constraint's φ = δ(½ − 2x) = 0.0151 (refined 0.015(6)).

    The positive arm: the shells differ by about 5 % of the largest.  The
    negative arm: the per-site predicate gives both the same numbers, so it
    would merge two models a powder refines apart.
    """
    phi = CE_DELTA * (0.5 - 2 * CE_X)
    assert phi == pytest.approx(0.0151, abs=1e-4)
    zero, locked = _ce(ce_line, 0.0), _ce(ce_line, phi)
    assert len(zero.shells) > 100
    gap = zero.scaled_residual(locked)
    assert gap > 1e-2
    assert _per_site(0.0) == _per_site(phi)
    # and the same model against itself is zero, so the gap is the phase's
    assert zero.scaled_residual(_ce(ce_line, 0.0)) == 0.0


# --------------------------------------------------------------------------
# what leaves the invariants alone
# --------------------------------------------------------------------------

def _imaged(positions, waves, q, lattice, rotation, translation):
    """A model's image under a parent operation (R, t), as a function of Q.

    Positions go to R r + t (not reduced, which carries the cell-origin phase);
    an axial moment to det(R)·R·S on contravariant components (Gallego et al.
    2012, eq. (3)); the propagation vector to k R⁻¹ (row).  Evaluated at any
    Q = H + m q by asking which harmonic of the image sits there.
    """
    rot = np.asarray(rotation, dtype=np.float64)
    r = np.asarray(positions, dtype=np.float64) @ rot.T + np.asarray(translation, dtype=np.float64)
    s = (np.asarray(waves, dtype=np.complex128) @ np.linalg.inv(lattice)) @ rot.T
    s = np.linalg.det(rot) * s
    k = np.asarray(q, dtype=np.float64) @ np.linalg.inv(rot)
    return r, s, k


def _evaluate_image(image, q_line):
    r, s, k = image
    qv = np.asarray(q_line, dtype=np.float64)

    def F(hklm):
        qf = hklm[:, :3] + hklm[:, 3:4] * qv
        phase = np.exp(2j * np.pi * (qf @ r.T))
        out = np.zeros((len(hklm), 3), dtype=np.complex128)
        for sign, amp in ((1, s), (-1, np.conj(s))):
            on = np.all(np.abs(qf - sign * k - np.round(qf - sign * k)) < 1e-9, axis=1)
            out[on] += phase[on] @ amp
        return out

    return F


def _random_waves(n, seed):
    rng = np.random.default_rng(seed)
    return rng.normal(size=(n, 3)) + 1j * rng.normal(size=(n, 3))


@pytest.mark.parametrize("rotation, translation", [
    (np.diag([1, -1, -1]), (0.5, 0.5, 0.0)),     # 2_x | ½ ½ 0, keeps k
    (np.diag([-1, 1, -1]), (0.5, 0.5, 0.0)),     # 2_y | ½ ½ 0, k → −k
    (-np.eye(3), (0.0, 0.0, 0.0)),               # −1, k → −k
], ids=["2x keeps k", "2y sends k to -k", "inversion"])
def test_a_domain_on_the_line_has_the_same_rows(ce_line, rotation, translation):
    """A parent operation that keeps ±q images the model onto a domain of the same line.

    A general four-site model (random complex waves, nothing of the parent
    symmetry kept), so equality is the orbit sum's doing and not the model's.
    """
    group, lattice = ce_line
    sites, waves = list(CE_SITES.values()), _random_waves(4, 7)
    q = (CE_DELTA, 0, 0)
    a = isotropy.powder_visible(_sites(sites, waves, q, lattice), group, "magnetic",
                                lattice=lattice, lambdas=(CE_DELTA,), d_min=1.2)
    b = isotropy.powder_visible(
        _evaluate_image(_imaged(sites, waves, q, lattice, rotation, translation), q),
        group, "magnetic", lattice=lattice, lambdas=(CE_DELTA,), d_min=1.2)
    assert np.allclose(a.intensity, b.intensity, rtol=1e-11, atol=1e-11 * a.intensity.max())
    # positive arm: a random second model is not the same powder
    c = isotropy.powder_visible(_sites(sites, _random_waves(4, 8), q, lattice), group,
                                "magnetic", lattice=lattice, lambdas=(CE_DELTA,), d_min=1.2)
    assert a.scaled_residual(c) > 1e-2


def test_another_arm_of_the_star_gives_the_same_powder(ce_line):
    """The 4-fold of P4/mbm sends (δ,0,0) to (0,δ,0): another line, the same lines of a powder.

    Evaluated on the (0,β,0) group; the shells, compared by d, agree.
    """
    group, lattice = ce_line
    sites, waves = list(CE_SITES.values()), _random_waves(4, 11)
    a = isotropy.powder_visible(_sites(sites, waves, (CE_DELTA, 0, 0), lattice), group,
                                "magnetic", lattice=lattice, lambdas=(CE_DELTA,), d_min=1.2)
    four = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    image = _imaged(sites, waves, (CE_DELTA, 0, 0), lattice, four, (0.0, 0.0, 0.0))
    assert np.allclose(image[2], (0, CE_DELTA, 0))
    other = generate("P b a m", "(0,β,0)")[0]
    b = isotropy.powder_visible(_evaluate_image(image, (0, CE_DELTA, 0)), other, "magnetic",
                                lattice=lattice, lambdas=(CE_DELTA,), d_min=1.2)
    assert np.allclose(a.shell_d, b.shell_d, rtol=1e-12)
    assert np.allclose(a.shell_intensity, b.shell_intensity, rtol=1e-11,
                       atol=1e-11 * a.shell_intensity.max())


def test_a_global_phase_leaves_every_row_alone(ce_line):
    """F_m → e^{2πi m τ}·F_m, a shift of the internal origin, cancels in |F|²."""
    group, lattice = ce_line
    sites, waves = list(CE_SITES.values()), _random_waves(4, 3)
    model = _sites(sites, waves, (CE_DELTA, 0, 0), lattice)

    def shifted(hklm):
        return np.exp(2j * np.pi * 0.137 * hklm[:, 3])[:, None] * model(hklm)

    a = isotropy.powder_visible(model, group, "magnetic", lattice=lattice,
                                lambdas=(CE_DELTA,), d_min=1.2)
    b = isotropy.powder_visible(shifted, group, "magnetic", lattice=lattice,
                                lambdas=(CE_DELTA,), d_min=1.2)
    assert np.allclose(a.intensity, b.intensity, rtol=1e-12, atol=1e-12 * a.intensity.max())


def test_chirality_is_never_seen():
    """A helix S = (x̂ + iŷ)/2 against its mirror image (x̂ − iŷ)/2, q ∥ c.

    The antisymmetric part Im(F × F̄) is there and flips sign (the positive arm:
    the two models do differ), and the rows are equal.
    """
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    cell = (4.0, 4.0, 5.0, 90, 90, 90)
    lattice = _lattice(cell)
    left = np.array([1, 1j, 0]) / 2
    right = np.conj(left)
    models = [_sites([(0, 0, 0)], [s], (0, 0, 0.3), lattice) for s in (left, right)]
    hklm = np.array([[1, 0, 0, 1]])
    chir = [np.imag(np.cross(m(hklm)[0] @ lattice, np.conj(m(hklm)[0] @ lattice)))
            for m in models]
    assert np.linalg.norm(chir[0]) > 0.1 and np.allclose(chir[0], -chir[1])
    a, b = (isotropy.powder_visible(m, group, "magnetic", lattice=lattice, lambdas=(0.3,),
                                    d_min=1.0) for m in models)
    assert np.allclose(a.intensity, b.intensity, rtol=1e-12, atol=1e-12 * a.intensity.max())


def test_the_displacive_kind_reads_q_dot_u():
    """A displacement along c is invisible at satellites with Q ⊥ c and seen at the others.

    The magnetic reading of the same amplitude is the reverse, so the kind is
    the projection and nothing else.
    """
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    model = _sites([(0, 0, 0)], [(0, 0, 1)], (0, 0, 0.3), lattice)
    out = {kind: isotropy.powder_visible(model, group, kind, lattice=lattice,
                                         lambdas=(0.3,), d_min=1.0) for kind in ("displacive",
                                                                                 "magnetic")}
    rows = out["magnetic"].hklm
    qz = rows[:, 2] + 0.3 * rows[:, 3]
    assert np.all(np.abs(qz) > 0)       # every satellite has a c component here
    dis, mag = out["displacive"], out["magnetic"]
    # |Q·u|² = (Q_z u_z)², |u_⊥|² = 1 − Q̂_z²: per Q, both fixed by the direction
    unit_z = np.abs(qz) / 5.0 * dis.d   # |Q_z|/|Q| with Q_z = qz/c
    per = dis.multiplicity
    assert np.allclose(dis.intensity, per * (qz / 5.0) ** 2, rtol=1e-10)
    assert np.allclose(mag.intensity, per * (1 - unit_z ** 2), rtol=1e-10)


# --------------------------------------------------------------------------
# 2k ∈ L*: the commensurate special case is the isotropy rung's
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def type_i():
    """main's type-I fcc fixture: F m -3 m 4a at k = (0, 0, 1), on F 4/m m m (0,0,γ) at λ = 1."""
    found = isotropy.candidates("F m -3 m", (0, 0, 0), (0, 0, 1))
    parent = isotropy.compatible_cell("F m -3 m")
    return found, parent, generate("F 4/m m m", "(0,0,γ)")[0]


def _from_candidate(candidate, magnetic_lattice, parent_lattice, amplitudes=None):
    """A candidate's moments as a Fourier model (or family) on the parent's (h k l m).

    The magnetic cell's own sum, M(Q) = Σ_j m_j·exp(2πi Q·r_j), at the
    Cartesian Q of each index, re-expressed on the parent's cell vectors, and
    halved: at 2k ∈ L* every Q is reached by +k and by −k, and a real moment
    m = S_k + S_{−k} has S_k = S_{−k} = m/2 there, the two amplitudes
    powder_visible adds before squaring.
    """
    pos = candidate.positions @ magnetic_lattice
    if amplitudes is None:
        patterns = candidate.configurations
    else:
        patterns = np.tensordot(amplitudes, candidate.configurations, axes=(0, 0))[None]
    moments = np.array([isotropy.moment_cartesian(p, magnetic_lattice) for p in patterns])
    to_parent = np.linalg.inv(parent_lattice)

    def family(hklm):
        q_cart = (hklm[:, :3] + hklm[:, 3:4] * np.array([0, 0, 1.0])) @ np.linalg.inv(
            parent_lattice).T
        phase = np.exp(2j * np.pi * (q_cart @ pos.T))
        return 0.5 * np.einsum("ns,psc->pnc", phase, moments @ to_parent)

    if amplitudes is None:
        return family
    return lambda hklm: family(hklm)[0]


def test_at_2k_in_lstar_the_shells_are_powder_intensities(type_i):
    """Shell by shell, powder_intensities is the domain count times powder_visible's.

    The isotropy rung sums its candidate's domains, each an isometry of a
    complete shell (module docstring), so the ratio is one constant per
    candidate (2, 4, 4 and 8 here) and every shell of the magnetic cell that
    holds no satellite is zero there.
    """
    found, parent, group = type_i
    magnetic = np.asarray(found.lattice, dtype=np.float64)
    refl = isotropy.reflections(magnetic, 1.5)
    rng = np.random.default_rng(3)
    ratios = []
    for candidate in found:
        amplitudes = rng.normal(size=candidate.free_amplitudes)
        theirs = isotropy.powder_intensities(candidate, amplitudes, refl)
        mine = isotropy.powder_visible(_from_candidate(candidate, magnetic, parent, amplitudes),
                                       group, "magnetic", lattice=parent,
                                       lambdas=(Fraction(1),), d_min=1.5)
        at = [int(np.argmin(np.abs(refl.shell_d - d))) for d in mine.shell_d]
        assert np.allclose(refl.shell_d[at], mine.shell_d, rtol=1e-12)
        lit = mine.shell_intensity > 1e-12 * mine.shell_intensity.max()
        ratio = theirs[at][lit] / mine.shell_intensity[lit]
        assert np.ptp(ratio) <= 1e-12 * ratio.mean()
        assert np.all(theirs[at][~lit] <= 1e-20 * theirs.max())
        rest = np.setdiff1d(np.arange(len(refl.shells)), at)
        assert np.all(theirs[rest] <= 1e-20 * theirs.max())
        ratios.append(round(float(ratio.mean()), 9))
    assert ratios == [2.0, 4.0, 4.0, 8.0]


def test_at_2k_in_lstar_the_family_verdicts_are_powder_equivalents_classes(type_i):
    """The relation on Fourier families gives main's classes: m ∥ c alone, the in-plane three together.

    ``test_the_type_i_fcc_cell_splits_the_moment_along_c_from_the_in_plane_ones``
    pins ((along,), in_plane) for :func:`isotropy.equivalence_classes` on the
    same candidates; here every pair is decided by
    :func:`isotropy.powder_visible_relations` alone.
    """
    found, parent, group = type_i
    magnetic = np.asarray(found.lattice, dtype=np.float64)
    along = [i for i, c in enumerate(found)
             if np.allclose(isotropy.moment_cartesian(c.configurations[0], magnetic)[:, :2], 0)]
    assert len(along) == 1
    families = [_from_candidate(c, magnetic, parent) for c in found]
    for i in range(len(found)):
        for j in range(i + 1, len(found)):
            there, back = isotropy.powder_visible_relations(
                families[i], families[j], group, "magnetic", lattice=parent,
                lambdas=(Fraction(1),), d_min=1.5, restarts=4)
            same = bool(there.contained and back.contained)
            assert same == (along[0] not in (i, j)), (i, j, there, back)


# --------------------------------------------------------------------------
# refusals, by name
# --------------------------------------------------------------------------

def _bravais(lattice):
    return _sites([(0, 0, 0)], [(1, 0, 0)], (0, 0, 0.3), lattice)


def test_a_three_dimensional_group_plus_q_is_refused():
    """A 3D group's Laue group merges the arms, so only a superspace group is taken."""
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    with pytest.raises(ValueError, match="is not a SuperspaceGroup.*too large by the number of arms"):
        isotropy.powder_visible(_bravais(lattice), "P 4/m m m", "magnetic", lattice=lattice,
                                lambdas=(0.3,), d_min=1.0)


def test_an_unknown_kind_is_refused_with_the_choices():
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    with pytest.raises(ValueError, match="unknown kind 'magentic'.*did you mean 'magnetic'"):
        isotropy.powder_visible(_bravais(lattice), group, "magentic", lattice=lattice,
                                lambdas=(0.3,), d_min=1.0)


def test_a_cell_that_cannot_carry_the_groups_laue_class_is_refused():
    """A tetragonal group on a cell with a ≠ b: an operation moves a satellite off its shell."""
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.3, 5.0, 90, 90, 90))
    with pytest.raises(ValueError, match="cannot carry the Laue class of .* sends"):
        isotropy.powder_visible(_bravais(lattice), group, "magnetic", lattice=lattice,
                                lambdas=(0.3,), d_min=1.0)


def test_a_wrongly_shaped_amplitude_is_refused_by_name():
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    with pytest.raises(ValueError, match=r"F must return \(n, 3\) complex amplitudes"):
        isotropy.powder_visible(lambda h: np.zeros((len(h), 2)), group, "magnetic",
                                lattice=lattice, lambdas=(0.3,), d_min=1.0)


@pytest.mark.parametrize("bad, message", [
    ({"lambdas": None}, "powder_visible: q=.* lambdas=None"),
    ({"lambdas": (0.3, 0.2)}, "powder_visible: "),
    ({"lambdas": (float("nan"),)}, "powder_visible: "),
    ({"harmonics": (0,)}, "powder_visible: harmonics="),
])
def test_a_refused_lambda_or_order_names_this_call(bad, message):
    """The satellite readers are shared, so their refusals must not name another function."""
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    with pytest.raises(ValueError, match=message):
        isotropy.powder_visible(_bravais(lattice), group, "magnetic", lattice=lattice,
                                **({"lambdas": (0.3,), "d_min": 1.0} | bad))


def test_results_from_different_satellite_sets_are_not_compared():
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    a, b = (isotropy.powder_visible(_bravais(lattice), group, "magnetic", lattice=lattice,
                                    lambdas=(0.3,), d_min=d) for d in (1.0, 1.5))
    with pytest.raises(ValueError, match="do not hold the same satellites"):
        a.scaled_residual(b)


def test_a_d_min_past_every_satellite_gives_a_shaped_empty_result():
    group = generate("P 4/m m m", "(0,0,γ)")[0]
    lattice = _lattice((4.0, 4.0, 5.0, 90, 90, 90))
    empty = isotropy.powder_visible(_bravais(lattice), group, "magnetic", lattice=lattice,
                                    lambdas=(0.3,), d_min=50.0)
    assert empty.hklm.shape == (0, 4) and empty.shell_intensity.shape == (0,)
    with pytest.raises(ValueError, match="no satellite has d >= 50.0"):
        isotropy.powder_visible_relations(lambda h: np.zeros((1, len(h), 3)),
                                          lambda h: np.zeros((1, len(h), 3)), group,
                                          "magnetic", lattice=lattice, lambdas=(0.3,),
                                          d_min=50.0)
