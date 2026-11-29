"""A time-of-flight bank's refinable sample absorption factor A_B = µR/λ.

Issue #1867.  ``Geometry.mu_r_per_angstrom`` is GSAS's histogram absorption
parameter (Larson & Von Dreele 2004, LAUR 86-748, "Powder absorption factor",
p. 134), applied per reflection through rietx's one cylinder function (Rouse,
Cooper, York & Chakera 1970, *Acta Cryst.* A26, 682) at µR = A_B·λ_hkl.  The
tests below are the verification the feature ships with (DESIGN-RULES Rule 2):
the off state, an exact identity with the computed-µR path, the derivative
against an analytic oracle and a finite difference, recovery of a known A_B
from a synthetic bank with a control that fails without it, and the two
refusals that are its likeliest misuses (Rule 4).

**Every fixture here is synthetic.**  Silicon at the fixture cell of
:mod:`tests.test_tof_corrections`; the generating Biso is a number of the size
a room-temperature Si refinement gives, chosen here, not quoted.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import re
from pathlib import Path

import numpy as np
import pytest

import rietx as rx
from rietx.model.absorption import (
    CYLINDER_MU_R_MAX,
    cylinder_absorption,
    cylinder_absorption_and_dmur,
)
from rietx.model.forward_tof import compile_tof_model
from rietx.params.vector import ParameterTable
from tests.test_tof_corrections import (
    TOF_HI,
    TOF_LO,
    _d_of,
    _generated,
    _spectrum,
    bank,
    blank_pattern,
    silicon,
    values_of,
)

P = rx.Parameter
PATH = "instrument.geometry.mu_r_per_angstrom"
#: Å⁻¹.  µR = A_B·λ then runs about 0.09 to 0.54 over the fixture bank (λ from
#: 0.9 to 5.3 Å at 2θ = 90°): inside the Rouse domain at both ends and a
#: factor of six apart, so the correction has a shape in d.
AB_GEN = 0.10
#: Å².  The generating displacement parameter.
BISO_GEN = 0.46
#: The Poisson seed of the recovery pattern, which the TOPAS kit reads too.
SEED = 20261127
#: The TOPAS v6 refinements of the same pattern (black box; README there).
TOPAS_KIT = Path(__file__).resolve().parent / "data" / "tof" / "topas_absorption_factor"


def ab_bank(value: float = AB_GEN, **kwargs):
    ins = bank(**kwargs)
    ins.geometry.mu_r_per_angstrom = P(value=value)
    return ins


# ------------------------------------------------------------- the off state
def test_an_undeclared_factor_adds_no_row_and_zero_is_bit_identical_to_none():
    """``None`` is the build before this field; A_B = 0 multiplies by exactly 1.

    Two statements, each able to fail alone.  An undeclared factor registers
    no table row and compiles no path, so every existing bank is the
    arithmetic it was.  A declared factor at zero is ``exp(−0.0)`` = 1.0 per
    reflection, so the pattern is the undeclared one **bit for bit**, which is
    what lets a stage free it from zero without moving the start.
    """
    st = silicon()
    plain = bank()
    assert PATH not in {e.path for e in ParameterTable(st, plain).entries}
    m_plain = compile_tof_model(st, plain, blank_pattern())
    assert m_plain.absorption_factor_path is None
    assert m_plain.absorption(np.array([2.0, 1.0]), values_of(st, plain)) is None

    zero = ab_bank(0.0)
    table = ParameterTable(st, zero)
    row = next(e for e in table.entries if e.path == PATH)
    assert row.value == 0.0 and not row.vary
    assert table._units[PATH] == "1/A"
    m_zero = compile_tof_model(st, zero, blank_pattern())
    assert m_zero.absorption_factor_path == PATH
    y_plain = np.asarray(m_plain.evaluate(values_of(st, plain)))
    y_zero = np.asarray(m_zero.evaluate(values_of(st, zero)))
    assert np.array_equal(y_plain, y_zero)


# --------------------------------------------------------------- the identity
def test_the_factor_is_rouse_at_each_reflections_own_mu_r():
    """A(2θ_bank, A_B·λ_hkl) exactly, and exactly the radius path at (A_B, 0).

    The computed path carries µR(λ) = a·λ + b frozen at compile; the refined
    one is the same function with (a, b) = (A_B, 0) read per evaluation.  The
    whole pattern is compared, not only the factor, so a factor applied in the
    wrong place (per channel, or twice) fails here too.
    """
    st = silicon()
    ins = ab_bank(0.07)
    m = compile_tof_model(st, ins, blank_pattern())
    v = values_of(st, ins)
    d = np.asarray(_d_of(m, 0, v))
    lam = np.asarray(m.wavelength_of(d))
    assert np.array_equal(np.asarray(m.absorption(d, v)),
                          np.asarray(cylinder_absorption(90.0, 0.07 * lam)))

    radius = compile_tof_model(st, bank(capillary_radius_mm=3.0), blank_pattern())
    forced = dataclasses.replace(radius, absorption_terms=(0.07, 0.0))
    assert np.array_equal(np.asarray(forced.absorption(d)),
                          np.asarray(m.absorption(d, v)))
    assert np.array_equal(np.asarray(forced.evaluate(v)),
                          np.asarray(m.evaluate(v)))


def test_the_factor_is_read_per_evaluation_and_the_span_follows_it():
    """A free parameter, not a compile-frozen constant like (a, b).

    The same compiled model evaluated at two values of A_B gives two patterns,
    and µR at the two window ends is reported for the value asked about.  A
    caller that does not pass ``values`` is refused rather than handed the
    compile-time factor.
    """
    st = silicon()
    ins = ab_bank(0.05)
    m = compile_tof_model(st, ins, blank_pattern())
    v = values_of(st, ins)
    y1 = np.asarray(m.evaluate(v))
    y2 = np.asarray(m.evaluate({**v, PATH: 0.15}))
    assert not np.array_equal(y1, y2)

    lo, hi = m.mu_r_span({**v, PATH: 0.15})
    lo0, hi0 = m.mu_r_range
    assert (lo, hi) == pytest.approx((3.0 * lo0, 3.0 * hi0), rel=1e-12)
    mu_r = 0.15 * np.asarray(m.wavelength_of(_d_of(m, 0, v)))
    assert mu_r.min() >= lo and mu_r.max() <= hi

    with pytest.raises(ValueError, match="pass values="):
        m.absorption(np.array([2.0]))


# ------------------------------------------------------------- the derivative
def _y(model, values, ab):
    return np.asarray(model.evaluate({**values, PATH: ab}), dtype=np.float64)


def test_d_ycalc_d_ab_matches_the_analytic_rouse_chain_and_a_central_difference():
    """dy/dA_B three ways that share no code path.

    The Bragg sum is linear in each reflection's absorption factor, so
    dy/dA_B is the same sum with A(µR_k) replaced by λ_k·dA/dµR(µR_k) — an
    exact oracle, built from ``cylinder_absorption_and_dmur`` (Rouse's
    expression differentiated by hand).  A central difference must approach it
    as O(h²), and this arm's solver uses finite differences
    (``CompiledTOFModel.analytic_jacobian`` is False), so this is the check on
    the column it builds.  jax's forward-mode derivative of the traced model is
    the third estimator, where jax is installed.
    """
    st = silicon()
    st.phases[0].scale.value = 2.0e4
    ins = ab_bank(AB_GEN)
    m = compile_tof_model(st, ins, blank_pattern())
    v = values_of(st, ins)

    def dfactor(d, values=None):
        lam = np.asarray(m.wavelength_of(d))
        _a, da = cylinder_absorption_and_dmur(90.0, AB_GEN * lam)
        return np.asarray(da) * lam

    oracle_model = dataclasses.replace(m)
    object.__setattr__(oracle_model, "absorption", dfactor)
    exact = (np.asarray(oracle_model.evaluate(v))
             - np.asarray(oracle_model.background(v)))
    scale = float(np.abs(exact).max())
    assert scale > 0.0 and np.all(exact <= 0.0)        # absorption only removes

    errors = []
    for h in (1e-4, 1e-5):
        fd = (_y(m, v, AB_GEN + h) - _y(m, v, AB_GEN - h)) / (2.0 * h)
        errors.append(float(np.abs(fd - exact).max()) / scale)
    assert errors[1] < 1e-8
    assert errors[1] < errors[0] / 50.0                # O(h²): ×100 per decade

    try:
        import jax
        import jax.numpy as jnp

        from rietx.backend.api import resolve_backend
        from rietx.backend.traced import active
        xp = resolve_backend("jax")
    except Exception as exc:  # pragma: no cover - depends on the install
        pytest.skip(f"jax backend unavailable: {exc}")
    with active(xp):
        traced = {k: jnp.asarray(x) for k, x in v.items()}
        _y0, tangent = jax.jvp(lambda ab: m.evaluate({**traced, PATH: ab}),
                               (jnp.asarray(AB_GEN),), (jnp.asarray(1.0),))
    assert float(np.abs(np.asarray(tangent) - exact).max()) / scale < 1e-10


# --------------------------------------------------------------- the recovery
def _fit(data, *, with_factor: bool):
    ins = ab_bank(0.0) if with_factor else bank()
    late = ["phases.*.cell.a", "phases.*.atoms.*.biso"]
    if with_factor:
        late.append(PATH)
    plan = rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("late", late),
    ])
    plan.intermediate_ftol = None
    return rx.Refinement(silicon(1.0), ins, history=False).fit(data, plan=plan)


def _long_d_ratio(result) -> float:
    """Integrated (obs − bkg)/(calc − bkg) over the longest-d quarter of the bank."""
    tof = np.asarray(result.tof)
    keep = tof >= TOF_LO + 0.75 * (TOF_HI - TOF_LO)
    obs = np.asarray(result.y_obs)[keep] - np.asarray(result.y_background)[keep]
    calc = np.asarray(result.y_calc)[keep] - np.asarray(result.y_background)[keep]
    return float(obs.sum() / calc.sum())


def test_a_known_factor_is_recovered_and_leaving_it_out_leaves_the_long_d_deficit():
    """Generated with A_B = 0.10 Å⁻¹ and Biso = 0.46 Å², refitted from A_B = 0.

    With the factor free beside Biso both come back within three esds — the
    degeneracy the constant-wavelength case has is broken because the factor
    runs with λ at one angle and so suppresses the long-d end, the opposite
    end from the Debye-Waller factor.  The control is the same pattern fitted
    without the factor: the long-d lines stay short of the data (the
    obs/calc ratio of the longest-d quarter below 0.95) and Biso is driven
    far from where it was generated, so this test fails if the factor stops
    reaching the model.  The report states the refined A_B and µR at both ends
    of the window, under the parameter's own path.
    """
    data = _generated(silicon(BISO_GEN), ab_bank(AB_GEN), seed=SEED)

    with_it = _fit(data, with_factor=True)
    rows = {p.path: p for p in with_it.parameters}
    ab, biso = rows[PATH], rows["phases.0.atoms.0.biso"]
    assert ab.stderr is not None and biso.stderr is not None
    assert abs(ab.value - AB_GEN) < 3.0 * ab.stderr
    assert abs(biso.value - BISO_GEN) < 3.0 * biso.stderr
    assert abs(_long_d_ratio(with_it) - 1.0) < 0.005

    said = [d for d in with_it.diagnostics if d.code == "SPECIMEN_ABSORPTION_TOF"]
    assert len(said) == 1 and said[0].where == [PATH]
    assert f"{ab.value:.4g}" in said[0].message
    # a positive factor is not called a net factor: the arm the negative
    # test's wording assertion needs in order to mean anything
    assert "net factor" not in said[0].message
    # µR at both window ends, for the refined A_B (not the starting 0): the
    # same pair a model compiled at the refined value carries
    lo, hi = compile_tof_model(silicon(), ab_bank(ab.value), data).mu_r_range
    assert f"runs {lo:.3f} to {hi:.3f}" in said[0].message
    assert 0.0 < lo < hi < CYLINDER_MU_R_MAX
    assert not [d for d in with_it.diagnostics
                if d.code == "ABSORPTION_MU_R_OUT_OF_RANGE"]

    without = _fit(data, with_factor=False)
    b_without = {p.path: p for p in without.parameters}["phases.0.atoms.0.biso"]
    assert _long_d_ratio(without) < 0.95
    assert abs(b_without.value - BISO_GEN) > 10.0 * b_without.stderr
    assert "SPECIMEN_ABSORPTION_TOF" not in [d.code for d in without.diagnostics]


#: Å⁻¹.  A net factor of the size a weakly absorbing specimen over an
#: uncorrected vanadium rod gives (the #1867 review's Si-against-V estimate,
#: about −0.06): µR = A_B·λ then runs about −0.05 to −0.32 over the bank.
AB_NET = -0.06


def test_a_negative_factor_is_recovered_off_any_bound_and_called_a_net_factor():
    """The field has no lower bound, and a negative refined value says what it is.

    An uncorrected vanadium normalisation puts 1/A_V(λ), which rises with λ,
    into the data, so the net factor A_specimen/A_V can need A_B < 0 (the
    #1867 review).  Generated at A_B = −0.06 and refitted from 0: the value
    comes back within three esds and off any bound (a floor at 0 would leave
    it sitting there, ``FLOOR_HIT``), and the info line calls it a net factor
    and not a specimen's µR/λ, with advice to match.  The positive recovery
    test above asserts the wording is absent there, so this cannot pass on a
    message that always says it.
    """
    data = _generated(silicon(BISO_GEN), ab_bank(AB_NET), seed=SEED)
    table = ParameterTable(silicon(), ab_bank(0.0))
    assert next(e for e in table.entries if e.path == PATH).lo == -np.inf

    result = _fit(data, with_factor=True)
    ab = {p.path: p for p in result.parameters}[PATH]
    assert ab.stderr is not None
    assert abs(ab.value - AB_NET) < 3.0 * ab.stderr
    assert ab.at_bound is False
    codes = [d.code for d in result.diagnostics]
    assert "FLOOR_HIT" not in codes and "BOUND_HIT" not in codes

    said = [d for d in result.diagnostics if d.code == "SPECIMEN_ABSORPTION_TOF"]
    assert len(said) == 1 and said[0].where == [PATH]
    assert "net factor and not a specimen's µR/λ" in said[0].message
    assert "Rouse fit's domain" in said[0].message
    assert said[0].suggestion.startswith("quote A_B as a net factor")
    # µR < 0 is below the domain, not past its top: the long-λ warning is
    # about µR > CYLINDER_MU_R_MAX and stays silent
    lo, hi = compile_tof_model(silicon(), ab_bank(ab.value), data).mu_r_range
    assert hi < lo < 0.0
    assert "ABSORPTION_MU_R_OUT_OF_RANGE" not in codes


def _spectrum_bank(value: float):
    ins = bank(spectrum=_spectrum())
    ins.geometry.mu_r_per_angstrom = P(value=value)
    return ins


def test_freeing_the_incident_spectrum_beside_the_factor_widens_its_esd():
    """Two smooth functions of λ in one fit: what the result reports then.

    The incident-spectrum coefficients are held by default; a caller who frees
    them beside A_B has the moderator's shape and the absorption factor both
    acting on the intensity along the bank (the #1867 review's request).
    Generated with the synthetic type-1 spectrum and A_B = 0.10, refitted from
    A_B = 0 twice on the same pattern: spectrum held, then P1-P5 (the constant
    and the first two amplitude/rate pairs) freed beside A_B and Biso.

    What is pinned is the shape the answer takes, not a landing: both fits put
    A_B and Biso within three esds of where they were generated, and the
    freed fit's A_B esd is more than ten times the held fit's (135× when this
    was written), so the covariance with the spectrum is carried in the esd
    rather than hidden.  The pair warnings are not asserted: with five
    coefficients free they name spectrum-spectrum pairs, and the shared
    direction between A_B and the spectrum spans several columns, which a
    pairwise ρ does not see.
    """
    data = _generated(silicon(BISO_GEN), _spectrum_bank(AB_GEN), seed=SEED)
    spectrum = [f"instrument.source.incident_spectrum.p{i}" for i in range(1, 6)]

    def fit(free_spectrum: bool):
        late = ["phases.*.cell.a", "phases.*.atoms.*.biso", PATH]
        if free_spectrum:
            late += spectrum
        plan = rx.RefinementPlan(stages=[
            rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
            rx.Stage("late", late),
        ])
        plan.intermediate_ftol = None
        result = rx.Refinement(silicon(1.0), _spectrum_bank(0.0),
                               history=False).fit(data, plan=plan)
        return {p.path: p for p in result.parameters}

    held, freed = fit(False), fit(True)
    assert not [p for p in spectrum if p in held]
    assert all(freed[p].stderr is not None for p in spectrum)
    for rows in (held, freed):
        ab, biso = rows[PATH], rows["phases.0.atoms.0.biso"]
        assert ab.stderr is not None and biso.stderr is not None
        assert abs(ab.value - AB_GEN) < 3.0 * ab.stderr
        assert abs(biso.value - BISO_GEN) < 3.0 * biso.stderr
    assert freed[PATH].stderr > 10.0 * held[PATH].stderr


# ----------------------------------------------------------- the misuses
def test_a_radius_or_a_scalar_mu_r_beside_the_factor_is_refused_naming_both():
    """The likeliest misuse: two sources of one µR, the correction applied twice.

    Refused at construction and at assignment (``Geometry`` validates on
    assignment), naming both fields and the fix.
    """
    with pytest.raises(ValueError, match=r"mu_r_per_angstrom is declared together "
                                         r"with capillary_radius_mm.*Keep one"):
        rx.Geometry(capillary_radius_mm=1.0, mu_r_per_angstrom=P(value=0.1))
    ins = bank(capillary_radius_mm=1.0)
    with pytest.raises(ValueError, match="geometry.capillary_radius_mm = None"):
        ins.geometry.mu_r_per_angstrom = P(value=0.1)
    with pytest.raises(ValueError, match="together with mu_r"):
        rx.Geometry(mu_r=0.3, mu_r_per_angstrom=P(value=0.1))
    with pytest.raises(ValueError, match="applies only to debye_scherrer"):
        rx.Geometry(kind="flat_plate_transmission",
                    mu_r_per_angstrom=P(value=0.1))


def test_the_factor_on_a_constant_wavelength_source_is_refused_with_the_reason():
    """At one wavelength a free A_B is a combination of scale and Biso.

    Refused by ``Instrument``'s validator, and — because an assignment to the
    geometry after construction re-runs only ``Geometry``'s validators — again
    by the parameter table, before the fit does any work.  The message quotes
    the manual's constant-wavelength sentence and names the fix.
    """
    cw = rx.Instrument.debye_scherrer(1.54)
    with pytest.raises(ValueError, match="indistinguishable from thermal motion"):
        rx.Instrument(source=cw.source,
                      geometry=rx.Geometry(mu_r_per_angstrom=P(value=0.1)))

    cw.geometry.mu_r_per_angstrom = P(value=0.1, vary=True)
    st = silicon()
    with pytest.raises(ValueError, match=r"Set geometry.mu_r_per_angstrom = None"):
        ParameterTable(st, cw)
    grid = np.linspace(20.0, 120.0, 2001)
    data = rx.PatternData(two_theta=grid.tolist(), intensity=[1.0] * len(grid))
    with pytest.raises(ValueError, match="mu_r_per_angstrom"):
        rx.Refinement(st, cw, history=False).fit(data)


# ----------------------------------------------------------- the other code
def _topas_value(name: str, out: str) -> tuple[float, float]:
    """``(value, esd)`` of a TOPAS ``name value`_esd`` token in a ``.out``."""
    m = re.search(rf"{name}\s+(-?[\d.]+)`_([\d.]+)", out)
    assert m, f"{name} not in the TOPAS output"
    return float(m.group(1)), float(m.group(2))


def test_topas_refines_the_same_factor_and_biso_from_the_same_pattern():
    """Cross-code verification (Rule 2's weakest form), under one protocol.

    TOPAS v6, a black box, refined this file's recovery pattern twice with
    the Rouse factor written into ``scale_pks`` and without it, freeing what
    :func:`_fit` frees.  The inputs are this tree's (``generate.py``
    reproduces them byte for byte), and rietx lands within one TOPAS esd of
    TOPAS on A_B and Biso on both arms.  The arm without the factor is the
    positive control: there both codes put Biso below zero, far from the
    other arm, so a comparison that could not see the factor would fail.
    """
    spec = importlib.util.spec_from_file_location("topas_ab_generate",
                                                  TOPAS_KIT / "generate.py")
    generate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generate)
    for with_factor, tag in generate.TAGS.items():
        vendored = (TOPAS_KIT / f"{tag}.inp").read_text(encoding="latin-1")
        assert vendored == generate.inp_text(with_factor), tag

    data = _generated(silicon(BISO_GEN), ab_bank(AB_GEN), seed=SEED)
    for with_factor, tag in generate.TAGS.items():
        out = (TOPAS_KIT / f"{tag}.out").read_text(encoding="latin-1")
        rows = {p.path: p for p in _fit(data, with_factor=with_factor).parameters}
        b_topas, b_esd = _topas_value("beq bsi", out)
        assert abs(rows["phases.0.atoms.0.biso"].value - b_topas) < b_esd, tag
        if with_factor:
            ab_topas, ab_esd = _topas_value("prm ab", out)
            assert abs(rows[PATH].value - ab_topas) < ab_esd
            assert abs(b_topas - BISO_GEN) < 3.0 * b_esd
        else:
            assert b_topas < 0.0 and rows["phases.0.atoms.0.biso"].value < 0.0
