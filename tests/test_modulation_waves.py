"""The waves on an atom (N-W4b): the stored T form, the one S ↔ T builder, ±q,
t₀ and the parity refusal F6 fixed.

The convention tests follow F6 Q4-49: a global conjugation is invisible on a
centrosymmetric one-orbit set, so the builder is pinned on an **acentric,
two-orbit** cell, where the relative phase of the two orbits is what a wrong
sign changes.  The oracle is analytic: one plane-wave displacement field
u(x) = A cos 2πm q·x + B sin 2πm q·x sampled at every atom's full position has
the same T coefficients (A, B) on every atom, and its S coefficients follow
from the angle-sum identity, so neither side is computed by the code under
test.  Everything is synthetic.
"""
from __future__ import annotations

import math

import numpy as np
import pytest
from pydantic import ValidationError

import rietx as rx
from rietx.crystallography.superspace.operators import SuperspaceGroup
from rietx.crystallography.superspace.operators import SuperspaceOperator as Op
from rietx.schemas.modulation import (
    Modulation,
    ModulationVector,
    Wave,
    _origin_shift,
    cell_origin_coefficients,
    check_wave_parity,
    minus_q,
    time_reversal_half_shift,
    wave_from_cell_origin,
)

P = rx.Parameter
LINE = "(α,0,γ)"
Q = (0.31, 0.0, 0.17)
#: an acentric P1 cell with two orbits whose q·r differ
R1 = (0.10, 0.20, 0.30)
R2 = (0.37, 0.61, 0.84)
A = np.array([0.012, -0.004, 0.007])
B = np.array([-0.003, 0.009, 0.005])


def _mod(harmonics=(1, 2)):
    return Modulation(vectors=[ModulationVector(
        line=LINE, lambdas=[P(value=Q[0]), P(value=Q[2])])], harmonics=harmonics)


def _wave(kind="displacive", m=1, cos=A, sin=B, function="fourier"):
    return Wave(kind=kind, function=function, coeff=(m,),
                cos=tuple(P(value=float(x)) for x in cos),
                sin=tuple(P(value=float(x)) for x in sin))


def _s_of_plane_wave(r, m=1):
    """S coefficients of the plane wave, by the angle-sum identity alone."""
    phi = 2.0 * math.pi * m * float(np.dot(Q, r))
    return A * math.cos(phi) + B * math.sin(phi), B * math.cos(phi) - A * math.sin(phi)


# ------------------------------------------------------------- the stored form

def test_crenel_and_sawtooth_are_refused_by_name():
    for name in ("crenel", "sawtooth"):
        with pytest.raises(ValidationError, match="MODULATION_WAVE_FUNCTION_NOT_BUILT"):
            _wave(function=name)
    with pytest.raises(ValidationError, match="not a wave function"):
        _wave(function="legendre")


def test_only_the_plus_m_term_is_stored_and_each_kind_has_its_components():
    with pytest.raises(ValidationError, match="conjugate"):
        _wave(m=-1)
    with pytest.raises(ValidationError, match="zero vector"):
        _wave(m=0)
    with pytest.raises(ValidationError, match="1 component"):
        _wave(kind="occupational")
    assert _wave(kind="occupational", cos=[0.1], sin=[0.0]).harmonic == 1


def test_a_wave_needs_a_declared_order_and_a_modulation():
    atom = rx.Atom(label="Ti", species="Ti", x=P(value=R1[0]), y=P(value=R1[1]),
                   z=P(value=R1[2]), waves=(_wave(m=3),))
    cell = rx.Cell(a=P(value=5.0), b=P(value=6.0), c=P(value=7.0), alpha=P(value=90.0),
                   beta=P(value=90.0), gamma=P(value=90.0))
    with pytest.raises(ValidationError, match="no row"):
        rx.Phase(name="M", space_group="P 1", cell=cell, atoms=[atom], modulation=_mod())
    with pytest.raises(ValidationError, match="declares no modulation"):
        rx.Phase(name="M", space_group="P 1", cell=cell, atoms=[atom])
    two = atom.model_copy(update={"waves": (_wave(m=1), _wave(m=1))})
    with pytest.raises(ValidationError, match="two displacive"):
        rx.Phase(name="M", space_group="P 1", cell=cell, atoms=[two], modulation=_mod())
    ok = atom.model_copy(update={"waves": (_wave(m=1), _wave(m=2))})
    phase = rx.Phase(name="M", space_group="P 1", cell=cell, atoms=[ok], modulation=_mod())
    text = phase.model_dump_json()
    assert rx.Phase.model_validate_json(text).model_dump_json() == text


# ------------------------------------------------- the S ↔ T builder (F6 Q4-49)

@pytest.mark.parametrize("m", [1, 2, 3])
def test_the_builder_agrees_with_the_analytic_s_form_on_both_orbits(m):
    """T → S equals the angle-sum S on each of two orbits, and S → T returns the
    one T every atom of a plane wave shares."""
    mod, wave = _mod(harmonics=(1, 2, 3)), _wave(m=m)
    for r in (R1, R2):
        s_cos, s_sin = _s_of_plane_wave(r, m)
        got_cos, got_sin = cell_origin_coefficients(wave, modulation=mod, position=r)
        assert np.allclose(got_cos, s_cos, rtol=0, atol=1e-16)
        assert np.allclose(got_sin, s_sin, rtol=0, atol=1e-16)
        back = wave_from_cell_origin(kind="displacive", coeff=(m,), cos=s_cos, sin=s_sin,
                                     modulation=mod, position=r)
        assert np.allclose(back.coefficients()[0], A, rtol=0, atol=1e-17)
        assert np.allclose(back.coefficients()[1], B, rtol=0, atol=1e-17)


def test_a_sign_error_in_the_builder_is_seen_on_two_orbits_and_not_on_a_centric_one():
    """The test's own positive arm: a builder that conjugates (the wrong sign of
    the phase factor) returns two different T for the one plane wave on the
    acentric two-orbit set, by far more than rounding; at r = 0, the centric
    one-orbit control, it is invisible.  So a centric fixture cannot pin the
    builder (F6 Q4-49, measured there as 1e-16 against 0.65/0.56)."""
    def wrong(r):
        s_cos, s_sin = _s_of_plane_wave(r)
        phi = 2.0 * math.pi * float(np.dot(Q, r))
        return _origin_shift(s_cos, s_sin, phi)        # +φ where −φ belongs

    t1, t2 = wrong(R1), wrong(R2)
    spread = max(np.max(np.abs(t1[0] - t2[0])), np.max(np.abs(t1[1] - t2[1])))
    assert spread > 0.1 * np.max(np.abs(A))
    t0 = wrong((0.0, 0.0, 0.0))
    assert np.array_equal(t0[0], A) and np.array_equal(t0[1], B)


def test_t_to_s_to_t_returns_t_to_rounding():
    """T → S → T on the acentric two-orbit set: back to within a few ulp.

    Not bitwise: each direction multiplies by a cosine and a sine of the
    phase, and cos²φ + sin²φ is 1 only to rounding in floating point."""
    mod = _mod()
    wave = _wave()
    worst = 0.0
    for r in (R1, R2):
        s = cell_origin_coefficients(wave, modulation=mod, position=r)
        back = wave_from_cell_origin(kind="displacive", coeff=(1,), cos=s[0], sin=s[1],
                                     modulation=mod, position=r).coefficients()
        worst = max(worst, float(np.max(np.abs(np.concatenate(back) - np.concatenate([A, B])))))
    assert worst <= 4 * np.spacing(np.max(np.abs(np.concatenate([A, B]))))


def test_minus_q_conjugates_t_and_twice_is_the_identity():
    """Restated against −q the same plane wave has sin → −sin: the amplitude at
    +mq is conjugated (F6 row j).  Twice is the identity, bit for bit."""
    wave = _wave()
    flipped = minus_q(wave)
    assert np.array_equal(flipped.coefficients()[0], A)
    assert np.array_equal(flipped.coefficients()[1], -B)
    assert minus_q(flipped).model_dump_json() == wave.model_dump_json()
    # the field at −q, sampled at a full position, is the flipped wave's
    x = np.array(R2) + np.array([2.0, -1.0, 3.0])
    arg = 2.0 * math.pi * float(np.dot(Q, x))
    u_plus = A * math.cos(arg) + B * math.sin(arg)
    c, s = flipped.coefficients()
    u_minus = c * math.cos(-arg) + s * math.sin(-arg)
    assert np.allclose(u_plus, u_minus, rtol=0, atol=1e-17)


# --------------------------------------------------------------- parity (F6)

def _grey():
    return SuperspaceGroup.from_operations("(0,0,γ)", [Op.from_xyz("x1,x2,x3,x4+1/2,-1")])


def test_an_even_moment_wave_under_the_grey_operation_is_refused_by_name():
    grey = _grey()
    assert time_reversal_half_shift(grey) is not None
    with pytest.raises(ValueError, match="MODULATION_EVEN_MOMENT_HARMONIC") as exc:
        check_wave_parity(grey, [_wave(kind="magnetic", m=2)], where="atom Ho1")
    assert "x4+1/2" in str(exc.value) and "Ho1" in str(exc.value)
    # odd moment orders and every displacive order pass this check
    check_wave_parity(grey, [_wave(kind="magnetic", m=1), _wave(kind="magnetic", m=3),
                             _wave(kind="displacive", m=2)])


def test_without_the_grey_operation_an_even_moment_wave_is_accepted():
    """Ho₃Co's k = 0 part with 1′ removed: the group holds no {1′|0,0,0,½}."""
    plain = SuperspaceGroup.from_operations("(0,0,γ)", [Op.from_xyz("-x1,-x2,x3,x4")])
    assert time_reversal_half_shift(plain) is None
    check_wave_parity(plain, [_wave(kind="magnetic", m=2)])
    shifted = SuperspaceGroup.from_operations("(0,0,γ)", [Op.from_xyz("x1,x2,x3,x4+1/2")])
    assert time_reversal_half_shift(shifted) is None      # θ = +1: not time reversal


# ------------------------------------------- wired to N-W2b's bases (WP-2381)

def _colin():
    from tests.test_superspace_constraints import COLIN, COLIN_HO, group

    return group("(0,β,0)", COLIN), COLIN_HO


def test_the_wave_kinds_are_the_constraint_builders():
    from rietx.crystallography.superspace.constraints import WAVE_KINDS as BUILDER
    from rietx.schemas.modulation import WAVE_KINDS

    assert WAVE_KINDS == tuple(BUILDER)


def test_a_wave_from_the_allowed_basis_stores_the_builders_t_coefficients():
    """Colin et al. 2025 Table 1, Ho 8f in Cmcm.1′(0,β,0)s0ss: the first harmonic
    allows My and Mz, cos and sin; the stored wave carries exactly the
    builder's coefficients for the chosen member, Mx zero."""
    from rietx.crystallography.superspace.constraints import allowed_waves
    from rietx.schemas.modulation import wave_from_allowed

    g, ho = _colin()
    w = allowed_waves(g, ho, space_group="C m c m", harmonic=1, kind="magnetic")
    params = np.arange(1.0, w.n_free + 1.0)
    for member in range(len(w.orbit)):
        wave = wave_from_allowed(w, params, member=member)
        want = w.coefficients(params)[member]
        assert wave.kind == "magnetic" and wave.coeff == (1,)
        assert np.array_equal(np.array(wave.coefficients()), want)
        assert wave.coefficients()[0][0] == 0.0 and wave.coefficients()[1][0] == 0.0


def test_the_builders_empty_even_basis_and_the_parity_refusal_agree():
    """Two independent statements of one rule: N-W2b's projector finds no
    second-harmonic moment on Ho 8f, and N-W4b refuses one by name."""
    from rietx.crystallography.superspace.constraints import allowed_waves
    from rietx.schemas.modulation import wave_from_allowed

    g, ho = _colin()
    even = allowed_waves(g, ho, space_group="C m c m", harmonic=2, kind="magnetic")
    assert even.n_free == 0
    with pytest.raises(ValueError, match="MODULATION_EVEN_MOMENT_HARMONIC"):
        wave_from_allowed(even, [])
    odd = allowed_waves(g, ho, space_group="C m c m", harmonic=3, kind="magnetic")
    assert odd.n_free > 0
    wave_from_allowed(odd, np.ones(odd.n_free))
