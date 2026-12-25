"""A time-of-flight bank's refinable sample absorption factor, µR/λ.

Issue #1867, WP-2318.  ``Geometry.mu_r_per_angstrom`` is the parameter GSAS
refines per histogram (Larson & Von Dreele 2004, LAUR 86-748, "Powder
absorption factor", p. 134), applied per reflection through rietx's one
cylinder function (Rouse, Cooper, York & Chakera 1970, *Acta Cryst.* A26, 682)
at µR = k·λ_hkl, with k its value.  Each test can fail on its own arm: the off
state bit for bit, the identity with the computed-µR path, the derivative
against an analytic oracle, recovery of a known factor at three bank angles
with the Biso bias of leaving it out, a freed incident spectrum beside it, the
flags and presets that may free it, and the refusals.

**Every fixture here is synthetic.**  Silicon at the fixture cell of
:mod:`tests.test_tof_corrections`; the generating Biso is a number of the size
a room-temperature Si refinement gives, chosen here, not quoted.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import re
from fnmatch import fnmatchcase
from pathlib import Path

import numpy as np
import pytest

import rietx as rx
from rietx.model.absorption import (
    CYLINDER_MU_R_MAX,
    cylinder_absorption,
    cylinder_absorption_and_dmur,
    cylinder_mu_r_turning_point,
)
from rietx.model.forward_tof import compile_tof_model
from rietx.params.vector import ParameterTable
from rietx.schemas.pattern import PatternData
from rietx.strategy.staged import PLAN_PRESETS, plan_from_flags
from tests.test_tof_corrections import (
    TWELVE,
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
#: Å⁻¹.  µR = k·λ then runs about 0.09 to 0.54 over the fixture bank (λ from
#: 0.9 to 5.3 Å at 2θ = 90°): inside the Rouse domain at both ends and a
#: factor of six apart, so the correction has a shape in d.
FACTOR_GEN = 0.10
#: Å².  The generating displacement parameter.
BISO_GEN = 0.46
#: The Poisson seed of the recovery pattern, which the TOPAS kit reads too.
SEED = 20261127
#: The TOPAS v6 refinements of the same pattern (black box; README there).
TOPAS_KIT = Path(__file__).resolve().parent / "data" / "tof" / "topas_absorption_factor"


def factor_bank(value: float = FACTOR_GEN, **kwargs):
    ins = bank(**kwargs)
    ins.geometry.mu_r_per_angstrom = P(value=value)
    return ins


# ------------------------------------------------------------- the off state
def test_an_undeclared_factor_adds_no_row_and_zero_is_bit_identical_to_none():
    """``None`` is the build before this field; 0 multiplies by exactly 1.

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

    zero = factor_bank(0.0)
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
    """A(2θ_bank, k·λ_hkl) exactly, and exactly the radius path at (k, 0).

    The computed path carries µR(λ) = a·λ + b frozen at compile; the refined
    one is the same function with (a, b) = (k, 0) read per evaluation.  The
    whole pattern is compared, not only the factor, so a factor applied in the
    wrong place (per channel, or twice) fails here too.
    """
    st = silicon()
    ins = factor_bank(0.07)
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

    The same compiled model evaluated at two values of the factor gives two patterns,
    and µR at the two window ends is reported for the value asked about.  A
    caller that does not pass ``values`` is refused rather than handed the
    compile-time factor.
    """
    st = silicon()
    ins = factor_bank(0.05)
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


def test_the_derivative_matches_the_rouse_chain_and_a_central_difference():
    """dy/dk three ways that share no code path.

    The Bragg sum is linear in each reflection's absorption factor, so
    dy/dk is the same sum with A(µR_k) replaced by λ_k·dA/dµR(µR_k) — an
    exact oracle, built from ``cylinder_absorption_and_dmur`` (Rouse's
    expression differentiated by hand).  A central difference must approach it
    as O(h²), and this arm's solver uses finite differences
    (``CompiledTOFModel.analytic_jacobian`` is False), so this is the check on
    the column it builds.  jax's forward-mode derivative of the traced model is
    the third estimator, where jax is installed.

    The window is the long-wavelength half of the fixture bank, where µR is
    largest: the untraced jax pass costs about 1 s there and 20 s over the
    whole window, whose short-d end holds most of the reflections.
    """
    st = silicon()
    st.phases[0].scale.value = 2.0e4
    ins = factor_bank(FACTOR_GEN)
    whole = blank_pattern()
    half = whole.tof[len(whole.tof) // 2:]
    m = compile_tof_model(st, ins, PatternData(
        intensity_basis="density", tof=half, intensity=[1.0] * len(half)))
    v = values_of(st, ins)

    def dfactor(d, values=None):
        lam = np.asarray(m.wavelength_of(d))
        _a, da = cylinder_absorption_and_dmur(90.0, FACTOR_GEN * lam)
        return np.asarray(da) * lam

    oracle_model = dataclasses.replace(m)
    object.__setattr__(oracle_model, "absorption", dfactor)
    exact = (np.asarray(oracle_model.evaluate(v))
             - np.asarray(oracle_model.background(v)))
    scale = float(np.abs(exact).max())
    assert scale > 0.0 and np.all(exact <= 0.0)        # absorption only removes

    errors = []
    for h in (1e-4, 1e-5):
        fd = (_y(m, v, FACTOR_GEN + h) - _y(m, v, FACTOR_GEN - h)) / (2.0 * h)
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
                               (jnp.asarray(FACTOR_GEN),), (jnp.asarray(1.0),))
    assert float(np.abs(np.asarray(tangent) - exact).max()) / scale < 1e-10


# --------------------------------------------------------------- the recovery
BISO = "phases.0.atoms.0.biso"


def _fit(data, *, with_factor: bool = True, free=(), make=factor_bank, **kwargs):
    """Scale and background, then the cell, Biso, the factor and ``free``.

    ``make(value, **kwargs)`` builds the bank; the factor starts at 0, off the
    generating value on every arm."""
    ins = make(0.0, **kwargs)
    late = ["phases.*.cell.a", "phases.*.atoms.*.biso", *free]
    if with_factor:
        late.append(PATH)
    else:
        ins.geometry.mu_r_per_angstrom = None
    plan = rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("late", late),
    ])
    plan.intermediate_ftol = None
    return rx.Refinement(silicon(1.0), ins, history=False).fit(data, plan=plan)


def _rows(result) -> dict:
    return {p.path: p for p in result.parameters}


def _said(result):
    """The one absorption line a result carries."""
    said = [d for d in result.diagnostics if d.code == "SPECIMEN_ABSORPTION_TOF"]
    assert len(said) == 1 and said[0].where == [PATH]
    return said[0]


def _within(row, value: float, n: float = 3.0) -> bool:
    return row.stderr is not None and abs(row.value - value) < n * row.stderr


@pytest.mark.parametrize("two_theta", [30.0, 90.0, 150.0])
@pytest.mark.parametrize("factor", [0.05, 0.2, -0.05])
def test_a_known_factor_is_recovered_at_three_bank_angles(factor, two_theta):
    """Generated with µR/λ = 0.05, 0.2 and −0.05 Å⁻¹, refitted from 0.

    The factor and Biso both come back within three esds: at one angle the
    factor runs with λ and suppresses the long-d end, the opposite end from
    the Debye-Waller factor, so the constant-wavelength degeneracy is broken.
    The same pattern fitted without the factor is the arm that fails if the
    factor stops reaching the model.  Its Biso is off by the bias below
    (Å², measured 2026-12-25), low for a factor above 0 and high for one
    under 0.

    =========  ======  ======  ======
    µR/λ         30°     90°    150°
    =========  ======  ======  ======
    0.05       −0.15   −0.38   −0.47
    0.2        −0.55   −1.15   −1.15
    −0.05      +0.16   +0.49   +0.73
    =========  ======  ======  ======
    """
    data = _generated(silicon(BISO_GEN), factor_bank(factor, two_theta=two_theta),
                      seed=SEED)
    with_it = _fit(data, two_theta=two_theta)
    assert _within(_rows(with_it)[PATH], factor)
    assert _within(_rows(with_it)[BISO], BISO_GEN)

    without = _fit(data, with_factor=False, two_theta=two_theta)
    biso = _rows(without)[BISO]
    assert np.sign(biso.value - BISO_GEN) == -np.sign(factor)
    assert abs(biso.value - BISO_GEN) > max(0.1, 10.0 * biso.stderr)
    assert without.statistics.rwp > 3.0 * with_it.statistics.rwp
    assert "SPECIMEN_ABSORPTION_TOF" not in [d.code for d in without.diagnostics]


def test_the_report_states_the_refined_factor_and_mu_r_at_both_ends():
    """The value and µR at the ends of the window are the answer's, not the start's."""
    data = _generated(silicon(BISO_GEN), factor_bank(FACTOR_GEN), seed=SEED)
    result = _fit(data)
    factor = _rows(result)[PATH]
    said = _said(result)
    assert f"{factor.value:.4g}" in said.message
    # the arm the negative test's wording needs in order to mean anything
    assert "net factor" not in said.message
    lo, hi = compile_tof_model(silicon(), factor_bank(factor.value), data).mu_r_range
    assert f"runs {lo:.3f} to {hi:.3f}" in said.message
    assert 0.0 < lo < hi < CYLINDER_MU_R_MAX
    assert "ABSORPTION_MU_R_OUT_OF_RANGE" not in [d.code for d in result.diagnostics]
    _draw("factor_free", result)
    _draw("factor_absent", _fit(data, with_factor=False))


def test_past_rouses_range_the_warning_says_no_error_is_stated():
    """µR/λ = 0.3 Å⁻¹ reaches µR = 1.6 at 5.3 Å; 0.1 (above) stays silent."""
    data = _generated(silicon(BISO_GEN), factor_bank(0.3), seed=SEED)
    found = [d for d in _fit(data).diagnostics
             if d.code == "ABSORPTION_MU_R_OUT_OF_RANGE"]
    assert len(found) == 1 and found[0].where == [PATH]
    assert "no stated error" in found[0].message
    # a refined factor may be fitting something else: check it before the specimen
    assert found[0].suggestion.startswith("compare the refined value")
    assert "geometry.capillary_radius_mm computes" in found[0].suggestion


def test_two_banks_of_a_joint_fit_each_refine_their_own_factor():
    """The factor is the pattern's own row, and each bank reports its own.

    µR/λ is a net factor of one histogram, so a joint fit keeps one per bank
    unless the caller ties them.  The two generating values differ in sign,
    which one shared row could not describe.
    """
    from tests import test_tof_multibank as joint

    kinds = [(joint.BANK_90, joint.GRID_90, 0.10),
             (joint.BANK_150, joint.GRID_150, -0.04)]
    data, banks = [], []
    for seed, (kind, grid, factor) in enumerate(kinds, start=1):
        made = joint.bank(**kind)
        made.geometry.mu_r_per_angstrom = P(value=factor)
        data.append(joint.tof_pattern(made, grid, seed=seed, scale=60.0))
        start = joint.started_bank(**kind)
        start.geometry.mu_r_per_angstrom = P(value=0.0)
        banks.append(start)
    plan = joint.joint_plan()
    plan.stages[-1].turn_on.append(PATH)
    result = rx.JointRefinement(joint.started_structure(), banks).fit(
        data, plan=plan, telemetry=False)
    rows = _rows(result)
    for h, (_kind, _grid, factor) in enumerate(kinds):
        row = rows[f"pattern.{h}.{PATH}"]
        assert _within(row, factor), row
        said = _said(result.patterns[h]).message
        assert f"{row.value:.4g}" in said
        assert ("net factor" in said) == (factor < 0.0)


def _draw(name: str, result) -> None:
    """obs/calc/diff to ``tests/output/``, for eyes rather than an assertion."""
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    out = Path(__file__).resolve().parent / "output"
    out.mkdir(exist_ok=True)
    x, obs, calc = (np.asarray(v) for v in (result.tof, result.y_obs, result.y_calc))
    fig, (top, low) = plt.subplots(2, 1, sharex=True, figsize=(9, 5),
                                   height_ratios=[3, 1])
    top.plot(x, obs, ".", ms=2, color="0.4", label="obs")
    top.plot(x, calc, lw=0.8, color="C3", label="calc")
    top.set_yscale("log")
    top.legend()
    low.plot(x, obs - calc, lw=0.8, color="C0")
    low.set_xlabel("time of flight (µs)")
    fig.savefig(out / f"tof_absorption_{name}.png", dpi=110)
    plt.close(fig)


#: Å⁻¹.  A net factor of the size a weakly absorbing specimen over an
#: uncorrected vanadium rod gives (the #1867 review's Si-against-V estimate,
#: about −0.06): µR = k·λ then runs about −0.05 to −0.32 over the bank.
FACTOR_NET = -0.06


def test_a_negative_factor_is_off_any_bound_and_called_a_net_factor():
    """The field has no lower bound, and a negative refined value says what it is.

    An uncorrected vanadium normalisation puts 1/A_V(λ), which rises with λ,
    into the data, so the net factor A_specimen/A_V can need a value below 0
    (the #1867 review).  Refitted from 0 the value comes back off any bound (a
    floor at 0 would leave it there, ``FLOOR_HIT``).  The line calls it a net
    factor and not a specimen's µR/λ, and says that no error is stated below 0.
    """
    data = _generated(silicon(BISO_GEN), factor_bank(FACTOR_NET), seed=SEED)
    table = ParameterTable(silicon(), factor_bank(0.0))
    assert next(e for e in table.entries if e.path == PATH).lo == -np.inf

    result = _fit(data)
    factor = _rows(result)[PATH]
    assert _within(factor, FACTOR_NET) and factor.at_bound is False
    codes = [d.code for d in result.diagnostics]
    assert "FLOOR_HIT" not in codes and "BOUND_HIT" not in codes

    said = _said(result)
    assert "A specimen's own µR/λ cannot be negative" in said.message
    assert "beyond its esd it is a net factor, specimen over vanadium" in said.message
    assert "0 <= µR <= 1, so none is stated here" in said.message
    # the sign alone decides nothing: noise about zero is negative half the time
    assert said.suggestion.startswith("compare it with its esd")
    # µR < 0 is below Rouse's range, not past its top, and the warning about
    # the top stays silent
    lo, hi = compile_tof_model(silicon(), factor_bank(factor.value), data).mu_r_range
    assert hi < lo < 0.0
    assert "ABSORPTION_MU_R_OUT_OF_RANGE" not in codes


# --------------------------------------------------- beside a freed spectrum
SPECTRUM = "instrument.source.incident_spectrum.p"


def _exponential_bank(value: float):
    return factor_bank(value, spectrum=_spectrum())


def _chebyshev_bank(value: float):
    """GSAS function type 3: twelve Chebyshev terms in 2/T − 1."""
    return factor_bank(value, spectrum=_spectrum(3, TWELVE))


def test_freeing_the_incident_spectrum_beside_the_factor_widens_its_esd():
    """Two smooth functions of λ in one fit: what the result reports then.

    Generated with the synthetic type-1 spectrum and refitted twice on one
    pattern: spectrum held, then P1-P5 freed beside the factor and Biso.  Both
    fits recover the factor and Biso, and the freed fit's esd is more than ten
    times the held fit's, so the covariance with the spectrum is in the esd.
    """
    data = _generated(silicon(BISO_GEN), _exponential_bank(FACTOR_GEN), seed=SEED)
    spectrum = [f"{SPECTRUM}{i}" for i in range(1, 6)]
    held = _rows(_fit(data, make=_exponential_bank))
    freed = _rows(_fit(data, make=_exponential_bank, free=spectrum))
    assert not [p for p in spectrum if p in held]
    assert all(freed[p].stderr is not None for p in spectrum)
    for rows in (held, freed):
        assert _within(rows[PATH], FACTOR_GEN) and _within(rows[BISO], BISO_GEN)
    assert freed[PATH].stderr > 10.0 * held[PATH].stderr


def test_a_chebyshev_spectrum_freed_beside_the_factor_is_reported():
    """Held, the fit is clean; freed, ``HIGH_CORRELATION`` fires.

    One coefficient freed is a pair with the factor and the finding names it.
    Four freed are not separable at all: the pairs then name spectrum terms
    against each other and none names the factor, which came back at
    0.151(15) for 0.10 (2026-12-25).  The absorption line names the freed
    coefficients in both cases, so the factor's own line says it.
    """
    data = _generated(silicon(BISO_GEN), _chebyshev_bank(FACTOR_GEN), seed=SEED)

    def pairs(result) -> list[list[str]]:
        return [d.where for d in result.diagnostics if d.code == "HIGH_CORRELATION"]

    held = _fit(data, make=_chebyshev_bank)
    assert not pairs(held) and _within(_rows(held)[PATH], FACTOR_GEN)
    assert "Refined beside it" not in _said(held).message

    one = _fit(data, make=_chebyshev_bank, free=[f"{SPECTRUM}2"])
    assert any({PATH, f"{SPECTRUM}2"} == set(w) for w in pairs(one))
    assert _within(_rows(one)[PATH], FACTOR_GEN)
    assert f"Refined beside it: {SPECTRUM}2." in _said(one).message

    names = [f"{SPECTRUM}{i}" for i in range(2, 6)]
    four = _fit(data, make=_chebyshev_bank, free=names)
    assert pairs(four)
    assert f"Refined beside it: {', '.join(names)}." in _said(four).message


# ------------------------------------------------------ who may free the factor
def test_no_preset_frees_the_factor_and_the_users_flag_does():
    """``vary=True`` is the only thing that frees it: no preset's stage names it.

    The positive arms: the scale is matched by the presets through the same
    matcher, and a fit with no plan frees a flagged factor and leaves an
    unflagged one at its value.
    """
    table = ParameterTable(silicon(), factor_bank(0.0))
    paths = [e.path for e in table.entries]
    assert PATH in paths
    scaled = 0
    for name, build in PLAN_PRESETS.items():
        matched = {p for stage in build().stages for glob in stage.turn_on
                   for p in paths if fnmatchcase(p, glob)}
        assert PATH not in matched, name
        scaled += "phases.0.scale" in matched
    assert scaled

    assert PATH in [p for s in plan_from_flags([PATH, "phases.0.scale"]).stages
                    for p in s.turn_on]
    data = _generated(silicon(BISO_GEN), factor_bank(FACTOR_GEN), seed=SEED)
    for vary in (True, False):
        structure, ins = silicon(BISO_GEN), factor_bank(0.02)
        structure.phases[0].scale.vary = True
        ins.geometry.mu_r_per_angstrom.vary = vary
        ref = rx.Refinement(structure, ins, history=False)
        ref.set_vary("instrument.background.*", True)
        rows = _rows(ref.fit(data))
        value = ref.fitted_instrument.geometry.mu_r_per_angstrom.value
        if vary:
            assert _within(rows[PATH], FACTOR_GEN)
        else:
            assert value == 0.02


def test_an_instrument_saved_before_the_field_loads_as_none():
    old = bank().model_dump(mode="json")
    assert old["geometry"].pop("mu_r_per_angstrom") is None
    loaded = rx.Instrument.model_validate(old)
    assert loaded.geometry.mu_r_per_angstrom is None and loaded == bank()
    # and a declared one survives the round trip
    declared = factor_bank(-0.03)
    again = rx.Instrument.model_validate_json(declared.model_dump_json())
    assert again.geometry.mu_r_per_angstrom.value == -0.03


def test_the_cif_states_the_correction_a_bank_carried():
    """A bank's CIF said ``none`` whatever ran, a declared radius included."""
    from rietx.io.exporters import refinement_cif_doc

    data = _generated(silicon(BISO_GEN), factor_bank(FACTOR_NET), seed=SEED)

    def block(ins):
        structure = silicon(BISO_GEN)
        structure.phases[0].scale.vary = True
        ref = rx.Refinement(structure, ins, history=False)
        ref.set_vary("instrument.background.*", True)
        result = ref.fit(data)
        return refinement_cif_doc(result, ref.fitted_structure,
                                  ref.fitted_instrument)[0]

    kind = "_exptl_absorpt_correction_type"
    details = "_exptl_absorpt_process_details"
    assert block(bank()).find_value(kind) == "none"
    assert block(factor_bank(0.0)).find_value(kind) == "none"
    radius = block(bank(capillary_radius_mm=3.0))
    assert radius.find_value(kind) == "cylinder"
    assert "capillary radius" in " ".join(radius.find_value(details).split())
    net = block(factor_bank(FACTOR_NET))
    assert net.find_value(kind) == "cylinder"
    words = " ".join(net.find_value(details).split())
    assert "-0.06" in words
    # one sentence for either sign: a value within its esd of zero is not
    # called a net factor for having landed below it
    unmeasured = "net factor, specimen over vanadium, if the vanadium"
    assert unmeasured in words
    positive = block(factor_bank(FACTOR_GEN)).find_value(details)
    assert unmeasured in " ".join(positive.split())


def test_a_high_start_in_the_second_minimum_is_told_to_refit_from_zero():
    """Rouse's expression turns back up at µR = 1.9 at 150°, so χ² has two minima.

    From 0 the fit recovers 0.05 Å⁻¹.  From 0.2 it converges near 0.33 with a
    worse Rwp, and the warning names the turn and the start to use.  The
    warning below the turn (0.3 Å⁻¹ at 90°, tested above) does not say it.
    """
    def make(value: float):
        return factor_bank(value, two_theta=150.0)

    data = _generated(silicon(BISO_GEN), make(0.05), seed=SEED)
    good = _fit(data, make=make)
    high = _fit(data, make=lambda _value: make(0.2))
    assert _within(_rows(good)[PATH], 0.05)
    assert _rows(high)[PATH].value > 0.25
    assert high.statistics.rwp > 5.0 * good.statistics.rwp
    code = "ABSORPTION_MU_R_OUT_OF_RANGE"
    assert code not in [d.code for d in good.diagnostics]
    said = next(d for d in high.diagnostics if d.code == code).suggestion
    turn = cylinder_mu_r_turning_point(150.0)
    assert said.startswith("refit with the factor started at 0")
    assert f"stops falling at µR = {turn:.2f}" in said
    mu_r = np.linspace(0.0, 4.0, 4001)
    for angle in (90.0, 150.0):
        found = mu_r[np.argmin(cylinder_absorption(angle, mu_r))]
        assert abs(found - cylinder_mu_r_turning_point(angle)) < 1e-3


# ----------------------------------------------------------- the misuses
def test_an_explicit_zero_mu_r_beside_the_factor_is_not_a_second_source():
    """``mu_r = 0.0`` applies nothing, and a bank built with it is accepted."""
    ins = factor_bank(FACTOR_GEN)
    ins.geometry.mu_r = 0.0
    data = _generated(silicon(BISO_GEN), factor_bank(FACTOR_GEN), seed=SEED)
    got, want = (compile_tof_model(silicon(), i, data)
                 for i in (ins, factor_bank(FACTOR_GEN)))
    assert got.mu_r_range == want.mu_r_range


def test_a_radius_or_a_scalar_mu_r_beside_the_factor_is_refused_naming_both():
    """The likeliest misuse: two sources of one µR, the correction applied twice.

    Refused at construction and at assignment (``Geometry`` validates on
    assignment), naming both fields and the fix.
    """
    with pytest.raises(ValueError, match=r"mu_r_per_angstrom is declared together "
                                         r"with capillary_radius_mm.*Keep one"):
        rx.Geometry(kind="debye_scherrer", capillary_radius_mm=1.0,
                    mu_r_per_angstrom=P(value=0.1))
    ins = bank(capillary_radius_mm=1.0)
    with pytest.raises(ValueError, match="geometry.capillary_radius_mm = None"):
        ins.geometry.mu_r_per_angstrom = P(value=0.1)
    with pytest.raises(ValueError, match="together with mu_r"):
        rx.Geometry(kind="debye_scherrer", mu_r=0.3,
                    mu_r_per_angstrom=P(value=0.1))
    with pytest.raises(ValueError, match="applies only to debye_scherrer"):
        rx.Geometry(kind="flat_plate_transmission",
                    mu_r_per_angstrom=P(value=0.1))


def test_the_factor_on_a_constant_wavelength_source_is_refused_with_the_reason():
    """At one wavelength a free factor is a combination of scale and Biso.

    Refused by ``Instrument``'s validator, and — because an assignment to the
    geometry after construction re-runs only ``Geometry``'s validators — again
    by the parameter table, before the fit does any work.  The message quotes
    the manual's constant-wavelength sentence and names the fix.
    """
    cw = rx.Instrument.debye_scherrer(1.54)
    with pytest.raises(ValueError, match="indistinguishable from thermal motion"):
        rx.Instrument(source=cw.source,
                      geometry=rx.Geometry(kind="debye_scherrer",
                                           mu_r_per_angstrom=P(value=0.1)))

    cw.geometry.mu_r_per_angstrom = P(value=0.1, vary=True)
    st = silicon()
    with pytest.raises(ValueError, match=r"Set geometry.mu_r_per_angstrom = None"):
        ParameterTable(st, cw)
    grid = np.linspace(20.0, 120.0, 2001)
    data = rx.PatternData(two_theta=grid.tolist(), intensity=[1.0] * len(grid))
    with pytest.raises(ValueError, match="mu_r_per_angstrom"):
        rx.Refinement(st, cw, history=False).fit(data)


def test_a_scalar_mu_r_on_a_bank_is_answered_with_the_field_to_declare():
    """The line the refusal prints is run, and it builds the bank it promises."""
    with pytest.raises(ValueError, match=r"mu_r=0\.5.*instrument\.geometry\."
                                         r"mu_r_per_angstrom = Parameter"):
        rx.Instrument.tof_neutron_bank(difc=12000.0, two_theta_bank_deg=90.0,
                                       mu_r=0.5)
    ins = factor_bank(0.0)
    ins.geometry.__dict__["mu_r"] = 0.5      # past the validator, as a load may
    with pytest.raises(ValueError, match="mu_r_per_angstrom"):
        compile_tof_model(silicon(), ins, blank_pattern())


def test_a_topas_input_refuses_the_factor_rather_than_drop_it():
    from rietx.io.projects.topas_tof import from_tof

    with pytest.raises(ValueError, match="absorption correction"):
        from_tof(silicon(), factor_bank(0.1), data_file="x.xye")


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
    TOPAS on µR/λ and Biso on both arms.  The arm without the factor is the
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

    data = _generated(silicon(BISO_GEN), factor_bank(FACTOR_GEN), seed=SEED)
    for with_factor, tag in generate.TAGS.items():
        out = (TOPAS_KIT / f"{tag}.out").read_text(encoding="latin-1")
        rows = {p.path: p for p in _fit(data, with_factor=with_factor).parameters}
        b_topas, b_esd = _topas_value("beq bsi", out)
        assert abs(rows["phases.0.atoms.0.biso"].value - b_topas) < b_esd, tag
        if with_factor:
            k_topas, k_esd = _topas_value("prm ab", out)
            assert abs(rows[PATH].value - k_topas) < k_esd
            assert abs(b_topas - BISO_GEN) < 3.0 * b_esd
        else:
            assert b_topas < 0.0 and rows["phases.0.atoms.0.biso"].value < 0.0
