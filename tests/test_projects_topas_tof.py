"""Time-of-flight datasets in a TOPAS ``.inp`` (``io/projects/topas_tof.py``).

Every fixture is written inline from the Technical Reference's grammar and the
laws measured against TOPAS v6 (``tests/data/README.md`` § TOPAS time of
flight); no archive file and no archive number is used. Each law test states
the measurement it pins, so a change that breaks one names which.
"""

import math
import re
from pathlib import Path

import numpy as np
import pytest

from rietx.io.projects import topas_tof as TT
from rietx.io.projects.topas import TopasInpError, read_topas_inp, to_structure
from rietx.model.profiles.pseudovoigt import tch_gamma_eta
from rietx.schemas import Parameter
from rietx.schemas.instrument import (
    BackgroundChebyshev,
    IncidentSpectrum,
    Instrument,
    ProfileTOF,
)
from rietx.schemas.structure import Atom, Cell, Phase, Structure

LN1000 = math.log(1000.0)


def _inp(directory: Path, text: str, name: str = "tof.inp") -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


#: One phase, written the way `str` blocks are; its profile lines are added
#: per test, so what reads is attributable to the line that was added.
_PHASE = ('  str\n    phase_name "P"\n    space_group "P m -3 m"\n'
          '    a 4.0 b 4.0 c 4.0 al 90 be 90 ga 90\n    scale @ 0.001\n'
          '    site A1 x 0 y 0 z 0 occ Ni 1 beq 0.5\n')
_HEAD = ('xdd "bank.xye"\n  neutron_data\n  TOF_LAM(0.001)\n'
         '  start_X 5000 finish_X 30000\n'
         '  TOF_x_axis_calibration(!t0, 7.5, t1, 10000, !t2, -3.25)\n'
         '  scale_pks = D_spacing^4;\n')
#: A whole representable shape: TOF_PV for the widths, one TOF_Exponential
#: per side in the two laws rietx's α and β follow.
_SHAPE = ('    TOF_PV(@, 50, @, 0.3, t1)\n'
          '    TOF_Exponential(!a0, 20, !a1, 4, 1, t1, -)\n'
          '    TOF_Exponential(!b0, 2, !b1, 0.5, 4, t1, +)\n')


def _bank(tmp_path, head=_HEAD, phase=_PHASE + _SHAPE):
    model = read_topas_inp(_inp(tmp_path, head + phase))
    return model, model.tof_banks[0]


# ------------------------------------------------------------ the equations

@pytest.mark.parametrize("expr, value", [
    ("6 / 2 3", 9.0),            # juxtaposition is `*`, same rank, left to right
    ("8 / 2 Sqrt(4)", 8.0),
    ("2 ^ 3 2", 16.0),           # `^` binds tighter than juxtaposition
    ("2 3 ^ 2", 18.0),
    ("-2^2", -4.0),              # unary minus below `^`
    ("2^3^2", 512.0),            # `^` is right-associative
    ("12 / 2 / 3", 2.0),
    ("2 (3 + 1)", 8.0),
    ("-Ln(0.001) / 2", LN1000 / 2),
])
def test_an_equation_evaluates_as_topas_evaluates_it(expr, value):
    """Each value is TOPAS v6's own `: value` write-back for the same text."""
    law, why = TT._law(expr, {})
    assert why is None and law(1.0) == pytest.approx(value, rel=1e-14)


def test_an_unknown_name_is_unreadable_rather_than_zero():
    law, why = TT._law("a + D_spacing", {})
    assert law is None and "`a`" in why


# ----------------------------------------------------------- what is mapped

def test_tof_x_axis_calibration_is_tzero_difc_difa_with_its_flags(tmp_path):
    """Measured: `Xo = t0 + t1·d + t2·d²` exactly. A name is a refine flag."""
    _, bank = _bank(tmp_path)
    cal = {k: (p.value, p.vary) for k, p in bank.calibration.items()}
    # WP-2341 B2: the reader carries the file's flag again
    assert cal == {"tzero": (7.5, None), "difc": (10000.0, None),
                   "difa": (-3.25, None), "difb": (0.0, False)}


def test_pk_xo_in_an_argument_free_macro_is_the_calibration(tmp_path):
    """The archive's form: `pk_xo` written inside a user macro the bank
    invokes. The values come from the declarations, as do the flags."""
    head = ('macro tof_axis { pk_xo = zero + difc D_spacing + difa D_spacing^2; }\n'
            'xdd "bank.xye"\n  neutron_data\n  TOF_LAM(0.001)\n'
            '  local !zero 3 local difc 9000 local !difa 1.5\n'
            '  tof_axis\n  scale_pks = D_spacing^4;\n')
    _, bank = _bank(tmp_path, head=head, phase=_PHASE + _SHAPE.replace("t1", "difc"))
    cal = {k: (p.value, p.vary) for k, p in bank.calibration.items()}
    # WP-2341 B2: the reader carries the file's flag again
    assert cal == {"tzero": (3.0, None), "difc": (9000.0, None),
                   "difa": (1.5, None), "difb": (0.0, None)}


def test_tof_pv_is_a_tch_pair_that_reproduces_its_fwhm_and_eta(tmp_path):
    """Measured: TOF_PV(fw, F, lor, η, t1) is a pseudo-Voigt of FWHM
    10⁻⁵·F·t1·d and fraction η. The imported σ² and γ must give exactly that
    back through rietx's own TCH blend, at every d."""
    _, bank = _bank(tmp_path)
    p = {k: v.value for k, v in bank.profile.items()}
    for d in (0.4, 1.0, 2.5, 6.0):
        sig2 = p["sig0"] + p["sig1"] * d ** 2 + p["sig2"] * d ** 4
        gam = p["gam0"] + p["gam1"] * d + p["gam2"] * d ** 2
        fwhm, eta = tch_gamma_eta(np.array(math.sqrt(8 * math.log(2) * sig2)),
                                  np.array(gam))
        assert float(fwhm) == pytest.approx(1e-5 * 50 * 10000 * d, rel=1e-9)
        assert float(eta) == pytest.approx(0.3, rel=1e-9)


def test_tof_exponential_is_alpha_on_the_early_side_and_beta_on_the_late(tmp_path):
    """Measured: rate = ln(1000)·(a0 + a1/d^w)/t1, `−` early, `+` late. So
    w = 1 on `−` is α₀ + α₁/d and w = 4 on `+` is β₀ + β₁/d⁴."""
    _, bank = _bank(tmp_path)
    p = {k: v.value for k, v in bank.profile.items()}
    assert p["alpha0"] == pytest.approx(LN1000 * 20 / 10000, rel=1e-12)
    assert p["alpha1"] == pytest.approx(LN1000 * 4 / 10000, rel=1e-12)
    assert p["beta0"] == pytest.approx(LN1000 * 2 / 10000, rel=1e-12)
    assert p["beta1"] == pytest.approx(LN1000 * 0.5 / 10000, rel=1e-12)
    assert not bank.refused


def test_exp_conv_const_is_a_rate_by_its_sign(tmp_path):
    """Measured: `exp_conv_const c` decays at −ln(0.001)/c, late for c > 0."""
    shape = ('    peak_type pv pv_lor 0 pv_fwhm = 3 D_spacing;\n'
             '    exp_conv_const = Ln(0.001) / (0.1 + 0.4 / D_spacing);\n'
             '    exp_conv_const = -Ln(0.001) / (0.03 + 0.002 / D_spacing^4);\n')
    _, bank = _bank(tmp_path, phase=_PHASE + shape)
    p = {k: v.value for k, v in bank.profile.items()}
    assert (p["alpha0"], p["alpha1"]) == pytest.approx((0.1, 0.4), rel=1e-12)
    assert (p["beta0"], p["beta1"]) == pytest.approx((0.03, 0.002), rel=1e-12)
    assert p["sig1"] == pytest.approx(9 / (8 * math.log(2)), rel=1e-12)
    assert p["gam1"] == 0.0


def test_the_range_the_background_and_tof_lam_are_read(tmp_path):
    head = _HEAD + "  bkg @ 10 -2 0.5\n  extra_X_left 40\n"
    _, bank = _bank(tmp_path, head=head)
    assert (bank.start_x, bank.finish_x, bank.tof_lam) == (5000.0, 30000.0, 0.001)
    # WP-2341 B2: the reader carries the file's flag again
    assert [(c.value, c.vary) for c in bank.background] == [
        (10.0, None), (-2.0, None), (0.5, None)]
    assert bank.extra_x == (40.0, 0.5)


# ----------------------------------------------------- what is refused, why

@pytest.mark.parametrize("change, construct", [
    # a stack that is not push/one/bring/one/add-pop is another shape
    (lambda s: s.replace("    TOF_Exponential(!b0", "    push_peak\n    TOF_Exponential(!b0"),
     "peak stack"),
    (lambda s: s + "    user_defined_convolution = X; min 0 max 1\n", "user_defined_convolution"),
    (lambda s: s + "    hat = 2;\n", "hat"),
    (lambda s: s + "    TOF_Exponential(!c0, 9, !c1, 0, 4, t1, +)\n", "late-side exponential"),
    (lambda s: s.replace("    TOF_Exponential(!a0, 20, !a1, 4, 1, t1, -)\n", ""),
     "early-side exponential"),
    (lambda s: s.replace("4, 1, t1, -)", "4, 4, t1, -)"), "early-side exponential"),
    (lambda s: s + "    peak_type fp\n", "peak_type fp"),
    (lambda s: s + "    more_accurate_Voigt\n", "more_accurate_Voigt"),
    (lambda s: s + "    TOF_CS_L(@, 100, t1)\n", "TOF_CS_L"),
    (lambda s: s.replace("site A1 x 0 y 0 z 0 occ Ni 1 beq 0.5",
                         "site A1 x 0 y 0 z 0 occ Ni 1 beq 0.5 mlx 1"), "mlx"),
])
def test_what_rietx_cannot_carry_is_refused_by_name(tmp_path, change, construct):
    """Each is a different function, not a nearby one, so it is refused rather
    than approximated — and named, so the caller knows which."""
    model, bank = _bank(tmp_path, phase=change(_PHASE + _SHAPE))
    assert construct in [c for c, _ in bank.refused]
    with pytest.raises(TopasInpError, match=re.escape(construct)):
        TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


#: The beamline ``GSAS_btb`` form of the same two exponentials: a peak stack,
#: one per member, nothing weighted.
_STACK = ('    TOF_PV(@, 50, @, 0.3, t1)\n'
          '    push_peak\n'
          '    TOF_Exponential(!a0, 20, !a1, 4, 1, t1, -)\n'
          '    bring_2nd_peak_to_top\n'
          '    TOF_Exponential(!b0, 2, !b1, 0.5, 4, t1, +)\n'
          '    add_pop_1st_2nd_peak\n')


def test_the_unweighted_peak_stack_is_the_back_to_back_pair(tmp_path):
    """Measured against TOPAS v6 (``tests/data/tof/topas_stack/``): the
    un-weighted stack is the same pulse as the two exponentials in series, so
    it reads to the same profile and builds, refusing nothing."""
    model, stack = _bank(tmp_path, phase=_PHASE + _STACK)
    (tmp_path / "series").mkdir()
    _, series = _bank(tmp_path / "series")
    assert stack.refused == []
    assert {k: v.value for k, v in stack.profile.items()} == pytest.approx(
        {k: v.value for k, v in series.profile.items()}, rel=1e-15)
    assert stack.sources["peak stack"].startswith("push_peak")
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


@pytest.mark.parametrize("weight", ["    scale_top_peak 3\n",
                                    "    set_top_peak_area 0.5\n"])
def test_a_weighted_peak_stack_is_refused_as_a_different_kind(tmp_path, weight):
    """The positive arm: the same stack with one member weighted is a pair with
    a step at the junction (TOPAS's ``scale_top_peak 3`` moves the peak 0.14 of
    its maximum off the pulse, measured), so it is refused by name."""
    phase = _PHASE + _STACK.replace("    add_pop_1st_2nd_peak\n",
                                    weight + "    add_pop_1st_2nd_peak\n")
    model, bank = _bank(tmp_path, phase=phase)
    kw = weight.split()[0]
    assert [c for c, _ in bank.refused] == [kw]
    assert "different kind" in dict(bank.refused)[kw]
    with pytest.raises(TopasInpError, match=kw):
        TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


def test_no_refusal_says_a_stack_is_a_sum_of_two_pulses(tmp_path):
    """The old refusal's reason was wrong (Von Dreele, Jorgensen & Windsor 1982
    eq. 10 *is* the weighted sum) and is gone from the module."""
    import inspect

    assert "sum of two" not in inspect.getsource(TT)


@pytest.mark.parametrize("scale, construct", [
    ("  scale_pks = D_spacing^pow;\n", "scale_pks = D_spacing^pow"),
    ("  scale_pks = Exp(-0.1 D_spacing);\n", "scale_pks = Exp(-0.1 D_spacing)"),
    ("", "scale_pks = D_spacing^4"),        # absent: TOPAS's intensity then has no d⁴
])
def test_a_scale_other_than_d4_is_refused(tmp_path, scale, construct):
    head = _HEAD.replace("  scale_pks = D_spacing^4;\n", scale)
    _, bank = _bank(tmp_path, head=head)
    assert construct in [c for c, _ in bank.refused]


def test_a_calibration_that_is_not_the_four_term_relation_is_refused(tmp_path):
    head = _HEAD.replace("  TOF_x_axis_calibration(!t0, 7.5, t1, 10000, !t2, -3.25)\n",
                         "  local t1 10000\n  pk_xo = t1 D_spacing + 2 D_spacing^3;\n")
    _, bank = _bank(tmp_path, head=head)
    assert "pk_xo" in [c for c, _ in bank.refused]


def test_a_macro_with_arguments_stating_the_shape_is_refused(tmp_path):
    head = ("macro shape(c, v) { prm c v exp_conv_const = c; }\n" + _HEAD)
    phase = _PHASE + _SHAPE + "    shape(!s0, 5)\n"
    _, bank = _bank(tmp_path, head=head, phase=phase)
    assert "macro shape(…)" in [c for c, _ in bank.refused]


def test_phases_of_one_bank_stating_different_shapes_are_refused(tmp_path):
    other = (_PHASE.replace('"P"', '"Q"')
             + _SHAPE.replace("TOF_PV(@, 50", "TOF_PV(@, 60"))
    _, bank = _bank(tmp_path, phase=_PHASE + _SHAPE + other)
    assert "per-phase profile" in [c for c, _ in bank.refused]


def test_to_structure_still_refuses_a_time_of_flight_dataset(tmp_path):
    """The structure of a bank is built through `to_tof_refinement`, which
    converts its scale; `to_structure` says so instead of building it."""
    model, _ = _bank(tmp_path)
    with pytest.raises(TopasInpError, match="to_tof_refinement"):
        to_structure(model)


# ---------------------------------------------------------------- building

def test_the_scale_is_converted_by_the_measured_factor(tmp_path):
    """Measured: TOPAS's reflection intensity is rietx's × 0.01/sin θ_bank at
    one scale, so S_rietx = S_TOPAS · 0.01 / sin θ_bank."""
    model, _ = _bank(tmp_path)
    st, ins = TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=60.0)
    assert st.phases[0].scale.value == pytest.approx(
        0.001 * 0.01 / math.sin(math.radians(30.0)), rel=1e-15)
    assert ins.source.two_theta_bank_deg == 60.0
    # WP-2341 B2: the reader carries the file's flag again
    assert ins.source.difc.vary is None and ins.source.tzero.vary is None


def test_a_bank_with_refusals_does_not_build(tmp_path):
    model, _ = _bank(tmp_path, phase=_PHASE + _SHAPE + "    hat = 2;\n")
    with pytest.raises(TopasInpError, match="refused rather than approximated"):
        TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


# ----------------------------------------------------------------- writing

def _model(gam=(0.5, 1.2, 0.3), difb=0.0, vary=False):
    P = lambda v, free=False: Parameter(value=float(v), vary=free)  # noqa: E731
    st = Structure(phases=[Phase(
        name="NiO", space_group="Fm-3m",
        cell=Cell(a=P(4.177, True), b=P(4.177), c=P(4.177), alpha=P(90),
                  beta=P(90), gamma=P(90)),
        atoms=[Atom(label="Ni1", species="Ni", x=P(0), y=P(0), z=P(0), occ=P(1),
                    biso=P(0.5, True)),
               Atom(label="O1", species="O", x=P(0.5), y=P(0.5), z=P(0.5),
                    occ=P(1), biso=P(0.7))],
        scale=P(2.5, True))])
    prof = ProfileTOF(alpha0=P(0.1, vary), alpha1=0.45, beta0=0.03,
                      beta1=P(0.004, vary), sig0=2.0, sig1=40.0, sig2=1.5,
                      gam0=gam[0], gam1=gam[1], gam2=gam[2])
    ins = Instrument.tof_neutron_bank(10000.0, two_theta_bank_deg=90.0,
                                      difa=-3.25, tzero=7.5, difb=difb,
                                      profile=prof)
    return st, ins.model_copy(update={"background": BackgroundChebyshev(
        coefficients=[P(10.0), P(-2.0), P(0.5)])})


@pytest.mark.parametrize("gam, difb, vary", [
    ((0.5, 1.2, 0.3), 0.0, False),      # profile type 3
    ((0.0, 0.0, 0.0), 0.0, True),       # type 1, two coefficients free
    ((0.5, 1.2, 0.3), 25.0, False),     # DIFB: the hand-written pk_xo path
])
def test_a_written_bank_reads_back_identical(tmp_path, gam, difb, vary):
    """rietx → `.inp` → rietx: every value and flag the writer states comes
    back bit for bit (and TOPAS computes it to its own truncation floor —
    measured, not asserted here)."""
    st, ins = _model(gam, difb, vary)
    text = TT.from_tof(st, ins, data_file="bank.xye", x_range=(5000.0, 30000.0))
    model = read_topas_inp(_inp(tmp_path, text))
    st2, ins2 = TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)
    for key in ("difc", "difa", "tzero", "difb"):
        a, b = getattr(ins.source, key), getattr(ins2.source, key)
        assert a.value == b.value, key
        # WP-2341 B2: the reader carries the file's flag again
        # (a DIFB the file does not state is held by the reader, not read)
        assert b.vary is (False if key == "difb" and b.value == 0.0 else None), key
    for key in ProfileTOF.model_fields:
        a, b = getattr(ins.source.profile_tof, key), getattr(ins2.source.profile_tof, key)
        assert a.value == b.value, key
        # WP-2341 B2: the reader carries the file's flag again
        assert b.vary is None, key
    assert [c.value for c in ins2.background.coefficients] == [10.0, -2.0, 0.5]
    assert st2.phases[0].scale.value == st.phases[0].scale.value
    assert [(at.x.value, at.biso.value) for at in st2.phases[0].atoms] == [
        (at.x.value, at.biso.value) for at in st.phases[0].atoms]
    # WP-2341 B2: the reader carries the file's flag again
    assert all(at.biso.vary is None for at in st2.phases[0].atoms)


def test_the_writer_states_nothing_topas_refuses(tmp_path):
    """Two of TOPAS's own refusals, measured: `+ -c` is "Invalid equation",
    and a parameter declared twice stops the run. And never `fp` or `xo_Is`."""
    st, ins = _model()
    text = TT.from_tof(st, ins, data_file="bank.xye", x_range=(5000.0, 30000.0))
    assert not re.search(r"[-+]\s+-", text)
    names = re.findall(r"\bprm\s+[!@]?(\w+)", text) + re.findall(
        r"[!@](\w+)\s*,", text.split("TOF_x_axis_calibration(")[1].split(")")[0])
    assert len(names) == len(set(names))
    assert "peak_type pv" in text and "fp" not in text.split() and "xo_Is" not in text


# ------------------------------------ a law judged over the range the file states

#: The shape of ``test_exp_conv_const_is_a_rate_by_its_sign``: every law
#: stated as an equation the reader evaluates.  ``{f}``, ``{l}``, ``{a}`` and
#: ``{b}`` each take a term added to one of them.
_LAWS = ("    peak_type pv pv_lor = 0.3{l}; pv_fwhm = 3 D_spacing{f};\n"
         "    exp_conv_const = Ln(0.001) / (0.1 + 0.4 / D_spacing{a});\n"
         "    exp_conv_const = -Ln(0.001) / (0.03 + 0.002 / D_spacing^4{b});\n")
_CAL = "  TOF_x_axis_calibration(!t0, 7.5, t1, 10000, !t2, -3.25)\n"
_CAL_EQ = "  pk_xo = 7.5 + 10000 D_spacing - 3.25 D_spacing^2{t};\n"
#: Terms no sum of powers of d makes, under 1e-34 over 0.25 to 8 Å.
_SHORT = " + 0.1 Exp(-4000 (D_spacing - 0.11)^2)"
_LONG = " + 0.1 Exp(20 (D_spacing - 12))"


def _judged(tmp_path, ends, cal=_CAL, macros="", **terms):
    laws = dict.fromkeys("flabt", "") | terms
    head = macros + _HEAD.replace("start_X 5000 finish_X 30000", ends)
    head = head.replace(_CAL, cal.format(**laws))
    return _bank(tmp_path, head=head, phase=_PHASE + _LAWS.format(**laws))


@pytest.mark.parametrize("ends, term, out", [
    ("start_X 1000 finish_X 30000", _SHORT, (0.099, 0.25)),
    ("start_X 5000 finish_X 120000", _LONG, (8, 12.06)),
    ("start_X 1000", _SHORT, (0.099, 0.25)),    # one end: the other is the data's
    ("finish_X 120000", _LONG, (8, 12.06)),
    ("start_X 0 finish_X 30000", _SHORT, (0.007, 0.25)),       # before any peak
    ("start_X 5000 finish_X 1e9", _LONG, (8, 257)),            # after every peak
    ("start_X 2400 finish_X 30000 extra_X_left 1500", _SHORT, (0.08, 0.25)),
])
@pytest.mark.parametrize("law, construct", [
    ("f", "peak width"), ("l", "peak width"), ("a", "early-side exponential"),
    ("b", "late-side exponential"), ("t", "pk_xo")])
def test_a_law_that_departs_only_where_the_bank_reaches_is_refused(
        tmp_path, law, construct, ends, term, out):
    """A law no powers of d make is judged on 0.25 to 8 Å and on out to the
    ends the file states.  One that agrees with rietx's over the first alone
    used to be read as rietx's, with the term lost and nothing said."""
    model, bank = _judged(tmp_path, ends, _CAL_EQ if law == "t" else _CAL,
                          **{law: term})
    assert [c for c, _ in bank.refused] == [construct]
    (why,) = [w for _, w in bank.refused]
    d = re.search(r"over d = 0.25 to 8 Å and departs from it at d = (\S+) Å", why)[1]
    assert out[0] < float(d) < out[1]
    with pytest.raises(TopasInpError, match="departs from it at d"):
        TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


@pytest.mark.parametrize("term", [
    " + 100 Sqrt((10 - D_spacing)^2)", " + 100 ((10 - D_spacing)^2)^0.5",
    " + 1e-25 D_spacing^20"])
def test_a_calibration_is_judged_by_its_values_whatever_it_is_written_with(
        tmp_path, term):
    """None takes a function of D_spacing, and each leaves rietx's law past 8 Å:
    the kink of a root at 10 Å, a power under 1e-9 of the flight time at 8 Å."""
    for ends, refused in (("start_X 5000 finish_X 200000", ["pk_xo"]),
                          ("start_X 5000 finish_X 30000", [])):
        _, bank = _judged(tmp_path, ends, _CAL_EQ, t=term)
        assert [c for c, _ in bank.refused] == refused


@pytest.mark.parametrize("term", [
    " + 0.001 (Sqrt((10 - D_spacing)^2) + D_spacing - 10)", " + (D_spacing/20)^30"])
@pytest.mark.parametrize("law, construct", [
    ("f", "peak width"), ("l", "peak width"), ("a", "early-side exponential"),
    ("b", "late-side exponential")])
def test_a_law_of_powers_and_roots_is_judged_past_the_long_end(
        tmp_path, law, construct, term):
    """A kink at 10 Å and a power under 1e-9 at 8 Å, both without a function."""
    for ends, refused in (("start_X 5000 finish_X 260000", [construct]),
                          ("start_X 5000 finish_X 30000", [])):
        assert [c for c, _ in _judged(tmp_path, ends, **{law: term})[1].refused] == refused


@pytest.mark.parametrize("rate", ["0.03 + 1e-16 / D_spacing^4",
                                  "0.71553975528362934 + 3.0353221052651159e-11 / D_spacing^4"])
def test_a_small_decay_term_is_not_refused_for_its_rounding(tmp_path, rate):
    """1/d⁴ at 0.0078 Å is a million times that at 0.25 Å, and so is what the
    fit rounds β₁ by."""
    shape = _LAWS.format(**dict.fromkeys("flab", "")).replace(
        "0.03 + 0.002 / D_spacing^4", rate)
    head = _HEAD.replace("start_X 5000", "start_X 0")
    assert not _bank(tmp_path, head=head, phase=_PHASE + shape)[1].refused


def test_a_fraction_held_to_zero_is_judged_where_it_leaves_it(tmp_path):
    """Negative over 0.25 to 8 Å, which a pseudo-Voigt reads as Gaussian, and
    0.6 at 15 Å: no function of D_spacing, and no Gaussian."""
    shape = re.sub(r"pv_lor[^;]*;", "pv_lor = 0.1 (D_spacing - 9);",
                   _LAWS.format(**dict.fromkeys("flab", "")))
    shape = re.sub(r"pv_fwhm[^;]*;", "pv_fwhm = 20 D_spacing;", shape)
    for end, refused in (("150000", ["peak width"]), ("30000", [])):
        head = _HEAD.replace("finish_X 30000", f"finish_X {end}")
        _, bank = _bank(tmp_path, head=head, phase=_PHASE + shape)
        assert [c for c, _ in bank.refused] == refused


@pytest.mark.parametrize("law, construct, term", [
    ("t", "pk_xo", " + (4 - D_spacing)^0.5"), ("t", "pk_xo", " + 1/(D_spacing - 8)"),
    ("t", "pk_xo", " + D_spacing^400"), ("f", "peak width", " + (4 - D_spacing)^0.5"),
    ("l", "peak width", " + 1/(D_spacing - 8)"),
    ("a", "early-side exponential", " + 0.01 (4 - D_spacing)^0.5"),
    ("t", "pk_xo", " + (1 - Ln(D_spacing))^0.5"),
    ("b", "late-side exponential", " + 0.01 (1 - Ln(D_spacing))^0.5"),
    ("b", "late-side exponential", " + 0.01 Ln(4 - D_spacing)")])
def test_a_law_with_no_real_value_at_some_d_is_refused_by_name(
        tmp_path, law, construct, term):
    """Real at 1 Å and not at 8: the bank is refused, and the file still reads."""
    _, bank = _judged(tmp_path, "start_X 5000 finish_X 30000",
                      _CAL_EQ if law == "t" else _CAL, **{law: term})
    assert construct in [c for c, _ in bank.refused]


@pytest.mark.parametrize("ends, macros", [
    ("Win", "macro Win { start_X 2400 finish_X 30000 extra_X_left 1500 }\n"),
    ("start_X 2400 finish_X 30000 extra_X_left = 3 500;", "")])
def test_an_extra_range_is_read_as_the_ends_are(tmp_path, ends, macros):
    _, bank = _judged(tmp_path, ends, macros=macros, f=_SHORT)
    assert bank.extra_x == (1500.0, 0.5)
    assert [c for c, _ in bank.refused] == ["peak width"]


def test_a_decay_that_vanishes_at_long_d_hides_nothing_at_short_d(tmp_path):
    """β₀ = 0: the decay takes 1e7 µs at 8 Å, which must not set what counts
    as agreement at 0.1 Å, where it takes 0.3 µs."""
    shape = _LAWS.format(**dict.fromkeys("flab", "")).replace(
        "(0.03 + 0.002 / D_spacing^4)",
        "(0.002 / D_spacing^4 + 0.01 Exp(-4000 (D_spacing - 0.11)^2))")
    head = _HEAD.replace("start_X 5000", "start_X 1000")
    _, bank = _bank(tmp_path, head=head, phase=_PHASE + shape)
    assert [c for c, _ in bank.refused] == ["late-side exponential"]


@pytest.mark.parametrize("ends", ["", "start_X 5000 finish_X 30000",
                                  "start_X 5000", "finish_X 79799"])
def test_with_no_end_outside_the_fixed_range_decides(tmp_path, ends):
    """0.25 to 8 Å is the whole of it where the file states no end beyond it,
    the data file's range being unread here."""
    _, bank = _judged(tmp_path, ends, f=_SHORT + _LONG)
    assert not bank.refused


@pytest.mark.parametrize("sig, gam, alpha, beta", [
    # σ² of 0.0001 to 2.8e5 µs²: what is rounding at 8 Å is not at 0.1 Å
    ((0.000143, 0.00645, 69.3), (0.0147, 0.000159, 0.0), (0.1, 0.4), (0.03, 0.002)),
    ((0.0, 9.0, 0.0), (5.0, -0.5, 0.0), (0.1, 0.4), (0.03, 0.002)),    # γ < 0 past 10 Å
    ((1.0, 9.0, 0.0), (-0.5, 3.0, 0.3), (0.1, 0.4), (0.03, 0.002)),    # and under 0.17 Å
    # and so far below that the width is not real past 12 Å, in the file as here
    ((1.0, 1.0, 0.001), (0.0, 4.0, -4 / 9), (0.1, 0.4), (0.03, 0.002)),
    ((0.0, 9.0, 0.0), (0.0, 0.0, 0.0), (-0.01, 0.2), (1e-6, 0.3)),     # α < 0 past 20 Å
    ((0.0, 0.0, 2.0), (0.0, 0.0, 0.0), (0.0, 0.9), (0.0, 0.002)),
])
@pytest.mark.parametrize("ends", ["start_X 1000 finish_X 260000",
                                  "start_X LO finish_X LO"])
def test_a_written_law_reads_back_whatever_its_size_or_sign(
        tmp_path, ends, sig, gam, alpha, beta):
    st, ins = _model(gam=gam)
    values = dict(zip(("sig0", "sig1", "sig2", "alpha0", "alpha1", "beta0", "beta1"),
                      sig + alpha + beta))
    pr = ins.source.profile_tof
    pr = pr.model_copy(update={k: getattr(pr, k).model_copy(update={"value": v})
                               for k, v in values.items()})
    ins = ins.model_copy(update={"source": ins.source.model_copy(
        update={"profile_tof": pr})})
    text = TT.from_tof(st, ins, data_file="bank.xye", x_range=(1000.0, 260000.0),
                       extra_x=(100.0, 100.0))
    text = re.sub(r"start_X\s+\S+\s+finish_X\s+\S+", ends, text)
    assert ends in text and "TOF_Exponential" not in text
    path = tmp_path / "back.inp"
    path.write_text(text, encoding="utf-8")
    bank = read_topas_inp(path).tof_banks[0]
    assert not bank.refused
    for key, v in (values | dict(zip(("gam0", "gam1", "gam2"), gam))).items():
        assert bank.profile[key].value == pytest.approx(v, rel=1e-6, abs=1e-9)


def _two_banks(tmp_path, ends, between="", after="", term=_SHORT,
               opener=None, head=""):
    """Two datasets of one file, ``ends`` the range each states itself, with
    text between them and after them; ``term`` is in the width of both."""
    laws = _LAWS.format(**(dict.fromkeys("flab", "") | {"f": term}))
    one, two = (_HEAD.replace("start_X 5000 finish_X 30000", e) + _PHASE + laws
                for e in ends)
    path = tmp_path / "two.inp"
    text = head + one + between + two + after
    if opener:
        text = re.sub(r"\bxdd\s+\S+", opener, text)
        assert text.count(opener) == 2
    path.write_text(text, encoding="utf-8")
    return list(read_topas_inp(path).tof_banks.values())


@pytest.mark.parametrize("loop", [
    "for xdds { start_X 1000 finish_X 30000 }\n",
    "for xdds 1 to 2 { start_X 1000 finish_X 30000 }\n",
    "macro Range { start_X 1000 finish_X 30000 }\nfor xdds { Range }\n"])
def test_a_range_a_loop_states_is_read_for_the_banks_it_reaches(tmp_path, loop):
    for term, refused in ((_SHORT, ["peak width"]), ("", [])):
        banks = _two_banks(tmp_path, ("", ""), after=loop, term=term)
        assert [(b.start_x, b.finish_x) for b in banks] == [(1000.0, 30000.0)] * 2
        assert [[c for c, _ in b.refused] for b in banks] == [refused] * 2


@pytest.mark.parametrize("between, after, reached", [
    # a loop reaches the datasets opened above it and none below
    ("for xdds { start_X 1000 }\n", "", [1000.0, 5000.0]),
    # `N to M` counts them from 1, wherever the loop is written
    ("", "for xdds 1 to 1 { start_X 1000 }\n", [1000.0, 5000.0]),
    ("", "for xdds 2 to 2 { start_X 1000 }\n", [None, None]),
])
def test_a_loop_says_nothing_of_a_bank_it_does_not_reach(
        tmp_path, between, after, reached):
    """A loop's range used to make the range of every bank in the file
    unknown, and one written in a bank it does not reach to be read as its."""
    banks = _two_banks(tmp_path, ("finish_X 30000", "start_X 5000 finish_X 30000"),
                       between, after)
    assert [b.start_x for b in banks] == reached
    if reached[1] is None:          # the second states 5000 and the loop 1000
        assert not banks[0].refused
        (why,) = [w for _, w in banks[1].refused]
        assert "`start_X 5000` and `start_X 1000`, which differ" in why
    else:
        assert [[c for c, _ in b.refused] for b in banks] == [["peak width"], []]


@pytest.mark.parametrize("macro, call, reads", [
    ("macro R { for xdds { start_X 1000 } }\n", "R\n", (1000.0, 1000.0)),
    ("macro R { for xdds 1 to 1 { start_X 1000 } }\n", "R\n", (1000.0, None)),
    ("macro Q { R }\nmacro R { for xdds 2 to 2 { start_X 1000 } }\n", "Q\n", (None, 1000.0)),
    ("macro R(a) { for xdds { start_X a } }\n", "R(1000)\n", ("?", "?")),
])
def test_a_loop_in_a_macro_reaches_the_banks_above_the_call(
        tmp_path, macro, call, reads):
    """It was read as the calling dataset's alone, whatever it reaches."""
    banks = _two_banks(tmp_path, ("finish_X 30000",) * 2, after=macro + call)
    for bank, at in zip(banks, reads):
        assert bank.start_x == (None if at == "?" else at)
        assert [c for c, _ in bank.refused] == (["peak width"] if at else [])
        assert ("does not read" in str(bank.refused)) is (at == "?")


@pytest.mark.parametrize("loop, reached", [
    ("for xdds 1 to 1 { start_X 1000 }\n", [1000.0, 5000.0]),
    # a dataset made from an equation is not one this reader counts
    ("yobs_eqn !lab = 1; min 1 max 2 del 1\nfor xdds 1 to 1 { start_X 1000 }\n",
     [None, None])])
def test_a_loop_counts_the_datasets_a_data_file_macro_opens(tmp_path, loop, reached):
    banks = _two_banks(tmp_path, ("finish_X 30000", "start_X 5000 finish_X 30000"),
                       after=loop, opener='XYE("bank.xye")')
    assert [b.start_x for b in banks] == reached


@pytest.mark.parametrize("head, after, starts", [
    # a name each loop declares for itself
    ("", "for xdds 1 to 1 { local Lo 1000; start_X = Lo; }\n"
     "for xdds 2 to 2 { local Lo 900; start_X = Lo; }\n", (1000.0, 900.0)),
    ("", "for xdds { local Lo 1000; start_X = Lo;: 5000 }\n", (1000.0, 1000.0)),
    # one it states twice
    ("", "for xdds { local Lo 5000 }\nfor xdds { local Lo 1000 start_X = Lo; }\n",
     ("?", "?")),
    # a dataset opened where this reader does not count it
    ('macro Mon { xdd "mon.xye" }\nMon\n',
     "for xdds 2 to 2 { start_X 1000 }\n", ("?", "?")),
    ('prm q 1 xdd "mon.xye"\n', "for xdds 2 to 2 { start_X 1000 }\n", ("?", "?")),
    ('macro Mon { xdd "mon.xye" }\nMon\n',
     "for xdds { start_X 1000 }\n", (1000.0, 1000.0)),
    # a macro no call reaches, named in a string of one that is called
    ('macro Range { for xdds { start_X 1000 } }\n'
     'macro Save { out "Range.txt" }\n', "Save\n", (None, None)),
])
def test_a_loops_range_is_given_to_a_bank_only_where_that_is_certain(
        tmp_path, head, after, starts):
    banks = _two_banks(tmp_path, ("finish_X 30000",) * 2, after=after, head=head)
    assert [b.start_x for b in banks] == [None if x == "?" else x for x in starts]
    for bank, at in zip(banks, starts):
        assert ("does not read" in str(bank.refused)) is (at == "?")
        assert bool(bank.refused) is (at is not None)


@pytest.mark.parametrize("macro", [
    "macro Bkg(c) { fit_obj = c Exp(-(X - Get(start_X)) / 100); }\n",
    "macro Bkg(c) {\n#ifdef LONG\nprm q = Get( start_X );\n#endif\n}\n",
    'macro Bkg(c) { out "a.txt" Out_String("start_X finish_X\\n") }\n',
    'macro Bkg { out "a.txt" Out_String("start_X finish_X\\n") }\n'])
def test_a_macro_that_only_names_an_end_states_none(tmp_path, macro):
    call = "Bkg(3)" if "(c)" in macro else "Bkg"
    _, bank = _judged(tmp_path, f"start_X 5000 finish_X 30000 {call}", macros=macro,
                      f=_SHORT)
    assert (bank.start_x, bank.finish_x, bank.refused) == (5000.0, 30000.0, [])


def test_a_loop_whose_instances_do_not_read_leaves_the_banks_above_unknown(tmp_path):
    banks = _two_banks(tmp_path, ("finish_X 30000", "start_X 5000 finish_X 30000"),
                       between="macro First { 1 to 1 }\nfor xdds First { start_X 1000 }\n")
    assert [b.start_x for b in banks] == [None, 5000.0]
    assert not banks[1].refused
    (why,) = [w for _, w in banks[0].refused]
    assert "`for xdds First`" in why


@pytest.mark.parametrize("ends, read", [
    ("start_X = Xm;: 1000 finish_X = Xn; : 3.e4", (1000.0, 30000.0)),
    ("start_X @ = Xm;: 1000` finish_X 30000", (1000.0, 30000.0)),
    # an equation that evaluates is the file's own, and what TOPAS would use
    ("start_X = 2 500;: 5000 finish_X 30000", (1000.0, 30000.0))])
def test_an_end_reads_as_the_value_topas_printed_after_its_equation(
        tmp_path, ends, read):
    for term, refused in ((_SHORT, ["peak width"]), ("", [])):
        _, bank = _judged(tmp_path, ends, f=term)
        assert (bank.start_x, bank.finish_x) == read
        assert [c for c, _ in bank.refused] == refused
        assert not any("does not read" in why for _, why in bank.refused)


@pytest.mark.parametrize("law, construct", [
    ("f", "peak width"), ("l", "peak width"), ("a", "early-side exponential"),
    ("b", "late-side exponential"), ("t", "pk_xo")])
@pytest.mark.parametrize("ends, keyword, words", [
    ("start_X = If(1, 1000, 2); finish_X 30000", "start_X",
     "`start_X = If(1, 1000, 2);`"),
    ("start_X 5000 finish_X HI", "finish_X", "`finish_X HI`"),
    ("start_X 5000 start_X 1000 finish_X 30000", "start_X",
     "`start_X 5000` and `start_X 1000`"),
    ("start_X @ LO finish_X 30000", "start_X", "`start_X @ LO`"),
    ("start_X !Xs\n LO finish_X 30000", "start_X", "`start_X !Xs LO`"),
    ("Window(1000) finish_X 30000", "start_X", "macro `Window`"),
])
def test_a_law_that_can_bend_is_refused_where_an_end_does_not_read(
        tmp_path, law, construct, ends, keyword, words):
    """Exp of d agrees with rietx's law over 0.25 to 8 Å and may leave it where
    the bank reaches, and the file's word on how far that is does not read.
    The same law with that end as a number is judged, and reads."""
    macros = "macro Window(a) { start_X a }\nmacro HI { 30000 }\n"
    cal = _CAL_EQ if law == "t" else _CAL
    model, bank = _judged(tmp_path, ends, cal, macros, **{law: _SHORT})
    assert [c for c, _ in bank.refused] == [construct]
    (why,) = [w for _, w in bank.refused]
    other = {"start_X": "finish_X", "finish_X": "start_X"}[keyword]
    assert words in why and f"give {keyword} once" in why and other not in why
    assert "Exp(-4000 (D_spacing - 0.11)^2)" in why
    with pytest.raises(TopasInpError, match=f"give {keyword} once"):
        TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)
    model, bank = _judged(tmp_path, "start_X 5000 finish_X 30000", cal, macros,
                          **{law: _SHORT})
    assert not bank.refused
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


def test_a_macros_law_is_not_judged_by_the_range(tmp_path):
    """A sum of powers of d by definition, here one whose rate changes sign at
    20 Å: it reads as it does where the file states no range."""
    shape = _SHAPE.replace("TOF_Exponential(!a0, 20, !a1, 4, 1, t1, -)",
                           "TOF_Exponential(!a0, -20, !a1, 400, 1, t1, -)")
    assert shape != _SHAPE
    got = [_bank(tmp_path, head=_HEAD.replace("start_X 5000 finish_X 30000", ends),
                 phase=_PHASE + shape)[1] for ends in ("", "start_X 1000 finish_X 260000")]
    assert not got[1].refused and got[0].profile == got[1].profile


@pytest.mark.parametrize("ends", [
    "start_X 1000 finish_X 30000", "start_X 5000 finish_X 260000",
    "start_X 90000", "finish_X 1.e3", "start_X 0 finish_X 1e9",
    "start_X = 2 500; finish_X = 40 Sqrt(1e6);",
    "start_X = If(1, 5, 2); finish_X = 1000 D_spacing;", "Window(1000, 2e5)"])
@pytest.mark.parametrize("terms", [{}, dict(f=" + 0 Sqrt(D_spacing^2)", b=" + 0^(2 + 1)")])
@pytest.mark.parametrize("cal", [
    _CAL, _CAL_EQ, "  pk_xo = 7.5 + 10000 D_spacing - 3.25 D_spacing^2 + 25 / D_spacing;\n",
    "  pk_xo = 10000 D_spacing - 500 D_spacing^2 - 4 / D_spacing;\n"])   # turns at 10 Å
def test_a_law_of_rietxs_own_reads_the_same_at_any_range(tmp_path, ends, cal, terms):
    macros = "macro Window(a, b) { start_X a finish_X b }\n"
    want = _judged(tmp_path, "start_X 5000 finish_X 30000", cal, macros)[1]
    model, bank = _judged(tmp_path, ends, cal, macros, **terms)
    assert not bank.refused
    assert (bank.calibration, bank.profile) == (want.calibration, want.profile)
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)


def test_the_judged_grid_runs_out_to_the_stated_ends(tmp_path):
    """Both ends included, no coarser than 0.25 to 8 Å is sampled, and placed
    by bisection: ``TOFSource.d_from_tof`` does not converge at this one."""
    model, bank = _judged(
        tmp_path, "start_X 1010 finish_X 120000",
        "  pk_xo = 7.5 + 10000 D_spacing - 3.25 D_spacing^2 + 25 / D_spacing;\n")
    source = TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)[1].source
    with pytest.raises(ValueError, match="did not converge"):
        source.d_from_tof(1010.0)
    d = np.sort(np.concatenate([TT._beyond(bank), TT._D_SAMPLES]))
    assert source.tof_from_d(d[[0, -1]]) == pytest.approx([1009.5, 120000.5])
    fixed = np.diff(np.log(TT._D_SAMPLES)).max()
    assert np.diff(np.log(d)).max() <= fixed * (1 + 1e-9)


@pytest.mark.parametrize("ends, macros, read", [
    # read: a number, an equation that is one, an argument-free macro
    ("start_X 1.e3 finish_X 30000", "", (1000.0, 30000.0)),
    ("start_X = 2 500; finish_X 30000", "", (1000.0, 30000.0)),
    ("Window", "macro Window { start_X 1000 finish_X 30000 }\n", (1000.0, 30000.0)),
    ("Outer", "macro Outer { Window }\nmacro Window { start_X 1000 finish_X 30000 }\n",
     (1000.0, 30000.0)),
    ("start_X @ 1.e3 finish_X 30000", "", (1000.0, 30000.0)),
    ("start_X 1000 finish_X 30000 prm q = Get(start_X);", "", (1000.0, 30000.0)),
    # stated, and not known here
    ("start_X LO finish_X 30000", "macro LO { 1000 }\n", (None, 30000.0)),
    ("start_X @ finish_X 30000", "", (None, 30000.0)),
    ("start_X 5000 finish_X 30000 Window", "macro Window { start_X 1000 }\n",
     (None, 30000.0)),
    ("start_X = If(1, 1000, 2); finish_X 30000", "", (None, 30000.0)),
    ("start_X = Ln((5 - 10)^0.5); finish_X 30000", "", (None, 30000.0)),
    ("start_X = 1000 D_spacing; finish_X 30000", "", (None, 30000.0)),
    ("start_X 5000 start_X 1000 finish_X 30000", "", (None, 30000.0)),
    ("Window(1000)", "macro Window(a) { start_X a finish_X 30000 }\n", (None, None)),
    ("Window", "macro Window {\n#ifdef LONG\nstart_X 1000\n#else\nstart_X 5000\n"
     "#endif\nfinish_X 30000\n}\n", (None, None)),
    ("Window", "#prm n = 2;\nmacro Window {\n#if (n == 1)\nstart_X 1000\n#else\n"
     "start_X 5000\n#endif\nfinish_X 30000\n}\n", (None, None)),
    ("Window", "macro Five { start_X 5000 }\nmacro Window {\n#ifdef LONG\nFive\n"
     "#endif\nfinish_X 30000\n}\n", (None, None)),
    ("Window", "#ifdef LONG\nmacro Window { start_X 5000 finish_X 30000 }\n#else\n"
     "macro Window { start_X 1000 finish_X 30000 }\n#endif\n", (None, None)),
])
def test_an_end_this_reader_cannot_read_is_not_guessed(tmp_path, ends, macros, read):
    """A law that departs below 0.25 Å is refused where ``start_X`` reads, for
    departing there; where it does not, because it may.  A law of powers of d
    reads either way."""
    _, bank = _judged(tmp_path, ends, macros=macros, f=_SHORT)
    assert (bank.start_x, bank.finish_x) == read
    assert [c for c, _ in bank.refused] == ["peak width"]
    for end, at in zip(("start_X", "finish_X"), read):
        assert (end in bank.refused[0][1].partition(" give ")[2]) is (at is None)
    assert not _judged(tmp_path, ends, macros=macros)[1].refused


@pytest.mark.parametrize("ends, terms, refused", [
    # a bank from 20 to 25 Å: a term at 12 Å is not in it
    ("start_X 200000 finish_X 250000", dict(f=" + 0.1 Exp(-40 (D_spacing - 12)^2)"), []),
    ("start_X 5000 finish_X 30000", dict(f=" + 0.1 / (1 + 10^(50 D_spacing))"), []),
    # past 10 Å the decay turns into a rise of the same length
    ("start_X 5000 finish_X 260000", dict(b=") (Abs(10 - D_spacing) / (10 - D_spacing)"),
     ["late-side exponential"]),
    ("start_X 5000 finish_X 1e300", dict(f=" + 0 Exp(-D_spacing)"), []),
    ("start_X 1e-322 finish_X 30000", dict(f=" + 0 Exp(-D_spacing)"), []),
])
def test_a_law_is_judged_only_where_the_bank_is(tmp_path, ends, terms, refused):
    assert [c for c, _ in _judged(tmp_path, ends, **terms)[1].refused] == refused


@pytest.mark.parametrize("term, bends", [
    ("+ Exp(-D_spacing)", True), ("+ Ln(2 + (D_spacing))", True), ("+ Abs(q)", True),
    ("+ q", True), ("2^D_spacing", True), ("2^-(1 + D_spacing)", True),
    ("+ 2^Exp(D_spacing)", True), ("2^2^D_spacing", True),
    ("Exp(2) D_spacing", False), ("Exp(p) + D_spacing", False), ("Sqrt(D_spacing)", False),
    ("(1 + D_spacing)^0.2", False), ("D_spacing^2 Ln(0.001)", False),
    ("Ln(0.001) / (0.1 + 0.4 / D_spacing)", False), ("+ s", False)])
def test_which_laws_a_range_can_matter_for(term, bends):
    names = {"p": 2.0, "q": "3 Sin(r)", "r": "D_spacing", "s": "2 r + p"}
    assert TT._bends(TT._Eq("3 D_spacing " + term, names)) is bends


def test_a_calibration_behind_an_if_in_a_macro_stays_refused(tmp_path):
    """Neither branch is taken: the macro's two ``pk_xo`` are two statements."""
    _, bank = _judged(
        tmp_path, "start_X 5000 finish_X 30000", "  Cal\n",
        "#prm n = 2;\nmacro Cal {\n#if (n == 1)\npk_xo = 7.5 + 10000 D_spacing;\n"
        "#else\npk_xo = 7.5 + 20000 D_spacing;\n#endif\n}\n")
    assert "TOF_x_axis_calibration / pk_xo" in [c for c, _ in bank.refused]


# ---------------------------------------------- the extra range a writer states

def test_the_writer_names_the_extra_range_rietx_keeps(tmp_path):
    """TOPAS generates reflections only within extra_X of the range (default
    0.5); rietx keeps a peak whose window reaches in. Without this a peak just
    below start_X was missing on the TOPAS side (measured, 6e-3 of the max)."""
    st, ins = _model()
    text = TT.from_tof(st, ins, data_file="bank.xye", x_range=(5000.0, 30000.0))
    left = float(re.search(r"extra_X_left (\S+)", text)[1])
    beta = 0.03 + 0.004 / (ins.source.d_from_tof(5000.0)) ** 4
    assert left > -math.log(1e-4) / beta


def test_the_written_extra_range_holds_a_lorentzian_banks_pattern_at_start_x():
    """#1548 review round 3, follow-up 1: ``_extra_x``'s resolution term is
    6σ + 10γ, and a Lorentzian 10 FWHM out is 1/401 of its peak.  Measured
    here on a bank whose peak is all but Lorentzian at start_X (η 0.995,
    γ 21 µs, σ 0.67 µs): rietx's Bragg pattern at start_X, from the
    reflections TOPAS would not generate (it generates only within extra_X
    of the range, tests/data/README.md), as a fraction of the pattern's
    maximum.  Measured 4.2e-5 under the written extra_X_left, 1.08e-4
    without its 10γ term, 1.02e-3 under TOPAS's default of 0.5: so the term
    halves an edge defect already nine times under TOPAS's own 1e-3
    exponential cut, and the default, nine times worse again, is the arm that
    fails."""
    from rietx.model.forward_tof import compile_tof_model
    from rietx.params.vector import ParameterTable
    from rietx.schemas.pattern import PatternData

    start, finish = 5000.0, 30000.0
    st, ins = _model(gam=(10.0, 20.0, 4.0))
    pr = ins.source.profile_tof
    pr = pr.model_copy(update={k: getattr(pr, k).model_copy(update={"value": v})
                               for k, v in (("sig0", 0.2), ("sig1", 1.0), ("sig2", 0.0))})
    ins = ins.model_copy(update={"source": ins.source.model_copy(
        update={"profile_tof": pr})})
    src = ins.source
    left, _ = TT._extra_x(src, (start, finish))
    d0 = float(src.d_from_tof(start))
    beta = pr.beta0.value + pr.beta1.value / d0 ** 4
    sigma = math.sqrt(pr.sig0.value + pr.sig1.value * d0 ** 2 + pr.sig2.value * d0 ** 4)
    gamma = pr.gam0.value + pr.gam1.value * d0 + pr.gam2.value * d0 ** 2
    assert left == pytest.approx(TT._TAIL_EFOLDS / beta + 6.0 * sigma + 10.0 * gamma)

    # every reflection that can reach start_X, from a grid reaching far below
    x = np.arange(2000.0, finish, 5.0)
    model = compile_tof_model(st, ins, PatternData(
        intensity_basis="density", tof=x.tolist(), intensity=[1.0] * len(x)))
    values = {e.path: e.value for e in ParameterTable(st, ins).entries}
    (pos, a, b, s, g, inten), = model.phase_peaks(0, values)
    pos, inten = np.asarray(pos), np.asarray(inten)
    y_max = float(np.max(np.asarray(model.phase_component(0, values))[x >= start]))

    def missing(extra_left):
        out = pos < start - extra_left
        omega = model.profile(start - pos[out], *(np.asarray(q)[out] for q in (a, b, s, g)))
        return float(np.sum(inten[out] * omega)) / y_max

    written, no_gamma, default = (missing(left), missing(left - 10.0 * gamma),
                                  missing(0.5))
    assert written < 1e-4 < no_gamma < 2e-4
    assert default > 5.0 * no_gamma


def test_the_extra_range_follows_the_windows_tolerance():
    """#1548 round-2 item 4: the writer's tail is the window's own, derived
    from the imported ``forward_tof.TOF_WINDOW_AREA_TOL`` rather than
    respelled, so one retune moves both.  The equality alone would pass a
    respelled ``-log(1e-4)`` too, so the assignment is read as well."""
    import ast
    import inspect

    from rietx.model import forward_tof

    assert TT.TOF_WINDOW_AREA_TOL is forward_tof.TOF_WINDOW_AREA_TOL
    assert TT._TAIL_EFOLDS == forward_tof.TAIL_EFOLDS
    (node,) = [n for n in ast.parse(inspect.getsource(TT)).body
               if isinstance(n, ast.Assign)
               and any(getattr(t, "id", None) == "_TAIL_EFOLDS" for t in n.targets)]
    names = {n.id for n in ast.walk(node.value) if isinstance(n, ast.Name)}
    numbers = [n.value for n in ast.walk(node.value)
               if isinstance(n, ast.Constant) and isinstance(n.value, float)]
    assert "TOF_WINDOW_AREA_TOL" in names and not numbers


@pytest.mark.parametrize("update, needle", [
    (lambda st, ins: (st, ins.model_copy(update={"source": ins.source.model_copy(
        update={"incident_spectrum": IncidentSpectrum(itype=1, coefficients=[Parameter(value=1.0)] * 11)})})),
     "incident spectrum"),
    (lambda st, ins: (st, ins.model_copy(update={"source": ins.source.model_copy(
        update={"profile_tof": ProfileTOF(alpha0=0.1, beta0=0.03)})})), "zero-width"),
    (lambda st, ins: (st, ins.model_copy(update={"background": BackgroundChebyshev(
        coefficients=[Parameter(value=1.0, vary=True), Parameter(value=0.0)])})),
     "one refine flag"),
])
def test_the_writer_refuses_what_it_cannot_state(update, needle):
    st, ins = update(*_model())
    with pytest.raises(ValueError, match=needle):
        TT.from_tof(st, ins, data_file="bank.xye", x_range=(5000.0, 30000.0))


def test_a_refined_macro_argument_the_bank_cannot_carry_is_named(tmp_path):
    """#1548 review, item 5.  ``TOF_PV(@, 50, @, 0.3, t1)`` refines the
    width and the Lorentzian fraction, and the bank's σ and γ coefficients
    are derived from them, with no one declaration whose flag they are; they
    arrive held.  io/CLAUDE.md: a flag the model cannot honour is dropped at
    warning, naming what it costs.  The control holds the same arguments
    with ``!``, and nothing is reported."""
    model, bank = _bank(tmp_path)
    held = dict(bank.held)
    assert held and all(p.startswith("instrument.source.profile_tof.")
                        for p in held)
    assert set(held) <= {f"instrument.source.profile_tof.{k}"
                         for k in ("sig0", "sig1", "sig2", "gam0", "gam1", "gam2")}
    diagnostics = []
    _, ins = TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0,
                                  diagnostics=diagnostics)
    (d,) = [d for d in diagnostics if d.code == "TOPAS_TOF_FLAG_HELD"]
    assert d.level == "warning" and sorted(d.where) == sorted(held)
    assert "fewer than the file's refinement" in d.message
    for path in held:
        assert not getattr(ins.source.profile_tof, path.rsplit(".", 1)[-1]).vary

    (tmp_path / "held").mkdir()
    model, bank = _bank(tmp_path / "held",
                        phase=_PHASE + _SHAPE.replace("TOF_PV(@, 50, @, 0.3",
                                                      "TOF_PV(!, 50, !, 0.3"))
    assert bank.held == []
    quiet = []
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0,
                         diagnostics=quiet)
    assert "TOPAS_TOF_FLAG_HELD" not in [d.code for d in quiet]


def test_the_held_flag_counts_the_files_refined_names_not_the_coefficients(
        tmp_path):
    """#1548 round-2 item 5.  What the file refines is its names, and what the
    bank holds is its coefficients; on the fixture's ``TOF_PV(@, 50, @, 0.3)``
    both are two, so a message counting coefficients passed by coincidence.
    ``TOF_PV(@fw, 50, !lor, 0.3)`` refines one name that feeds two
    coefficients (σ₁ and γ₁ both follow the FWHM): the built model is one
    free parameter short of the file's, not two, and freeing both
    coefficients is a larger space than the file's one name."""
    model, bank = _bank(tmp_path, phase=_PHASE + _SHAPE.replace(
        "TOF_PV(@, 50, @, 0.3", "TOF_PV(@fw, 50, !lor, 0.3"))
    assert len(bank.held) == 2
    assert {n for _, names in bank.held for n in names} == {"fw"}
    diagnostics = []
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0,
                         diagnostics=diagnostics)
    (d,) = [d for d in diagnostics if d.code == "TOPAS_TOF_FLAG_HELD"]
    assert len(d.where) == 2
    assert "refines 1 name (fw)" in d.message
    assert "1 free parameter fewer" in d.message
    assert "larger space than the file's" in d.suggestion

    # two unnamed refined arguments are two names, not one ``TOF_PV``
    (tmp_path / "unnamed").mkdir()
    model, bank = _bank(tmp_path / "unnamed")
    diagnostics = []
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0,
                         diagnostics=diagnostics)
    (d,) = [d for d in diagnostics if d.code == "TOPAS_TOF_FLAG_HELD"]
    assert "refines 2 names" in d.message
    assert "2 free parameters fewer" in d.message
    assert "larger space" not in d.suggestion
    # round 4 item 3: both arguments feed σ and γ alike, so each is named
    # once and the coefficients are listed bare
    assert d.message.count("TOF_PV's FWHM") == 1
    assert d.message.count("TOF_PV's Lorentzian fraction") == 1
    assert "(sig1, gam1)" in d.message

    # names feeding different coefficients: grouped, each name still once
    (tmp_path / "mixed").mkdir()
    model, bank = _bank(tmp_path / "mixed", phase=_PHASE + _SHAPE.replace(
        "TOF_PV(@, 50, @, 0.3", "TOF_PV(@fw, 50, !lor, 0.3").replace(
        "!a0, 20", "@a0, 20"))
    diagnostics = []
    TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0,
                         diagnostics=diagnostics)
    (d,) = [d for d in diagnostics if d.code == "TOPAS_TOF_FLAG_HELD"]
    assert "sig1, gam1 from fw; alpha0, alpha1, beta0, beta1 from a0" in d.message
    assert d.message.count(" fw") == 1 and d.message.count(" a0") == 1


# ------------------------------------------- a law through a declaration (#2587)

_PK = "  pk_xo = 10000 D_spacing;\n"
_DIRECT = {
    "fwhm": "3 D_spacing",
    "lor": "0.3",
    "early": "Ln(0.001) / (0.1 + 0.4 / D_spacing)",
    "late": "-Ln(0.001) / (0.03 + 0.002 / D_spacing^4)",
}


def _declared(tmp_path, decls="", head=_HEAD, top="", **laws):
    """A bank whose shape is stated by equations, ``laws`` replacing some."""
    law = {**_DIRECT, **laws}
    tmp_path.mkdir(exist_ok=True)
    return _bank(tmp_path, head=top + head, phase=_PHASE + (
        f"    peak_type pv\n    {decls}\n"
        f"    pv_lor = {law['lor']};\n    pv_fwhm = {law['fwhm']};\n"
        f"    exp_conv_const = {law['early']};\n"
        f"    exp_conv_const = {law['late']};\n"))


def _read_as(bank):
    return ({k: p.value for k, p in bank.calibration.items()},
            {k: p.value for k, p in bank.profile.items()},
            bank.refused, bank.ends)


@pytest.mark.parametrize("decls, laws", [
    ("prm w = 3 D_spacing;{}", dict(fwhm="w")),
    ("prm w = 3D_spacing;{}", dict(fwhm="w")),
    ("prm w = 3 D_spacing;{}\n    prm u = 1w;{}", dict(fwhm="u")),
    ("local w = 3 D_spacing;{}", dict(fwhm="w")),
    ("prm w = 3 D_spacing;{}\n    prm u = w;{}", dict(fwhm="u")),
    ("prm w = 3 D_spacing;{}\n    prm u = 1 w;", dict(fwhm="u")),
    ("prm u = 1 w;{}\n    prm w = 3 D_spacing;", dict(fwhm="u")),
    ("prm !w = 0.3 + 0 D_spacing;{}", dict(lor="w")),
    ("prm w = 0.1 + 0.4 / D_spacing;{}", dict(early="Ln(0.001) / w")),
    ("prm w = 0.03 + 0.002 / D_spacing^4;{}", dict(late="-Ln(0.001) / w")),
])
@pytest.mark.parametrize("tail", [": 4.5", ": 0", ": 4.5`_0.1"])
def test_a_declaration_reaching_d_reads_as_its_equation_whatever_is_printed(
        tmp_path, decls, laws, tail):
    """TOPAS's ``;: 4.5`` is the equation at one d; the law is the equation."""
    _, plain = _declared(tmp_path / "plain", decls.replace("{}", ""), **laws)
    _, printed = _declared(tmp_path / "printed", decls.replace("{}", tail), **laws)
    assert not plain.refused
    assert _read_as(printed) == _read_as(plain)


@pytest.mark.parametrize("tail", ["", ": 4.5"])
def test_pk_xo_through_a_declaration_reads_as_its_equation(tmp_path, tail):
    head = _HEAD.replace(
        "  TOF_x_axis_calibration(!t0, 7.5, t1, 10000, !t2, -3.25)\n", _PK)
    _, direct = _declared(tmp_path / "direct", head=head)
    _, through = _declared(tmp_path / "through", f"prm w = 10000 D_spacing;{tail}",
                           head=head.replace(_PK, "  pk_xo = w;\n"))
    assert not direct.refused
    assert _read_as(through) == _read_as(direct)


def test_a_declaration_above_the_first_dataset_reads_as_its_equation(tmp_path):
    _, direct = _declared(tmp_path / "direct")
    _, through = _declared(tmp_path / "top", top="prm w = 3 D_spacing;: 4.5\n",
                           fwhm="w")
    assert _read_as(through) == _read_as(direct)


def test_a_declaration_that_does_not_reach_d_reads_its_printed_value(tmp_path):
    """``Xk`` is no name this reader has, so only the print gives ``k``."""
    _, direct = _declared(tmp_path / "direct", fwhm="3 D_spacing")
    _, through = _declared(tmp_path / "through", "prm k = Xk;: 3",
                           fwhm="k D_spacing")
    assert not through.refused
    assert _read_as(through) == _read_as(direct)


@pytest.mark.parametrize("tail", ["", ": 4.5"])
def test_a_law_that_can_bend_is_seen_through_a_declaration(tmp_path, tail):
    head = _HEAD.replace("finish_X 30000", "finish_X HI")
    _, bank = _declared(tmp_path, f"prm w = 3 D_spacing{_SHORT};{tail}",
                        head=head, top="macro HI { 30000 }\n", fwhm="w")
    assert [c for c, _ in bank.refused] == ["peak width"]
    assert "give finish_X once" in bank.refused[0][1]


@pytest.mark.parametrize("tail", ["", ": 4.5"])
def test_an_equation_reaching_d_that_does_not_read_is_refused_despite_a_print(
        tmp_path, tail):
    _, bank = _declared(tmp_path, f"prm w = If(D_spacing > 1, 1, 2);{tail}",
                        fwhm="w")
    assert [c for c, _ in bank.refused] == ["pv_fwhm / pv_lor"]


@pytest.mark.parametrize("tail", ["", ": 10000"])
def test_a_macro_argument_takes_no_printed_value_of_a_law_of_d(tmp_path, tail):
    """``TOF_PV``'s last argument is a constant, which a law of d is not."""
    _, bank = _bank(tmp_path, phase=_PHASE + f"    prm tw = 10000 D_spacing;{tail}\n"
                    + _SHAPE.replace("@, 0.3, t1)", "@, 0.3, tw)"))
    assert [c for c, _ in bank.refused] == ["TOF_PV"]


@pytest.mark.parametrize("stated, read", [
    ("start_X = w;", None), ("start_X = w;: 1000", 1000.0)])
def test_an_end_through_a_declaration_of_d_takes_the_ends_own_print(
        tmp_path, stated, read):
    _, bank = _declared(tmp_path, head=_HEAD.replace("start_X 5000", stated),
                        top="prm w = 3 D_spacing;: 4.5\n")
    assert bank.start_x == read


@pytest.mark.parametrize("number_first", [True, False])
def test_a_name_one_phase_states_as_a_number_is_not_overwritten_by_anothers_law(
        tmp_path, number_first):
    """``local`` belongs to its phase: where the phases differ, the bank is
    refused."""
    number = "    local w 4.5\n    peak_type pv pv_lor = 0.3; pv_fwhm = w;\n"
    law = ("    local w = 3 D_spacing;: 4.5\n"
           "    peak_type pv pv_lor = 0.3; pv_fwhm = 3 D_spacing;\n")
    rates = (f"    exp_conv_const = {_DIRECT['early']};\n"
             f"    exp_conv_const = {_DIRECT['late']};\n")
    pair = (number, law) if number_first else (law, number)
    _, bank = _bank(tmp_path, phase="".join(_PHASE + one + rates for one in pair))
    assert [c for c, _ in bank.refused] == ["per-phase profile"]


@pytest.mark.parametrize("word", ["Xo", "Th", "H", "K", "L", "M"])
@pytest.mark.parametrize("tail", ["", ": 4.5", ": 0"])
@pytest.mark.parametrize("law, construct", [
    ("fwhm", "pv_fwhm / pv_lor"), ("lor", "pv_fwhm / pv_lor"),
    ("late", "exp_conv_const")])
def test_a_law_of_another_word_that_varies_by_reflection_is_not_its_print(
        tmp_path, word, tail, law, construct):
    """The peak keywords take ``H K L M Xo Th`` as well as ``D_spacing``
    (Technical Reference v6, Table 2-3), so a print is that of one peak."""
    _, bank = _declared(tmp_path, f"prm w = 0.1 + 0.001 {word};{tail}\n"
                        "    prm u = 2 w;" + tail, **{law: "u"})
    assert construct in [c for c, _ in bank.refused]
    assert f"`{word}` is not a name" in str(bank.refused)


@pytest.mark.parametrize("arg", [
    "= 3 D_spacing;{}", "= w;{}", "w2 = 3D_spacing;{}", "= 2 Xo;{}"])
@pytest.mark.parametrize("tail", ["", ": 4.5"])
@pytest.mark.parametrize("macro, slot", [
    ("TOF_PV", "@, 50"), ("TOF_PV", "@, 0.3"), ("TOF_Exponential", "!b0, 2"),
    ("TOF_x_axis_calibration", "!t0, 7.5")])
def test_a_law_written_in_a_macro_argument_is_not_its_print(
        tmp_path, arg, tail, macro, slot):
    """A macro's argument is a constant here, and an equation in it that varies
    by reflection has none, printed or not."""
    text = _HEAD + _PHASE + "    prm w = 3 D_spacing;: 4.5\n" + _SHAPE
    assert text.count(slot + ",") == 1
    text = text.replace(slot + ",", ", " + arg.format(tail) + ",")
    bank = read_topas_inp(_inp(tmp_path, text)).tof_banks[0]
    assert macro in [c for c, _ in bank.refused]


@pytest.mark.parametrize("one, two", [
    ("local w 4.5", "local w = 3 D_spacing;: 4.5"),
    ("local w 4.5", "local w 5.5"),
    ("local w = 3 D_spacing;: 4.5", "local w = 5 D_spacing;: 7"),
    ("local w = 3 D_spacing;", "local w = 5 D_spacing;"),
    ("local w = 9/2;: 4.5", "local w = 3 D_spacing;: 4.5"),
    # the same words over a name that differs
    ("local k 3\n    local w = k D_spacing;", "local k 5\n    local w = k D_spacing;"),
    ("local k 3\n    local w = 2*k;", "local k 5\n    local w = 2*k;"),
])
@pytest.mark.parametrize("swap", [False, True])
def test_two_phases_that_state_one_name_differently_are_refused(
        tmp_path, one, two, swap):
    """``local`` belongs to its phase (Technical Reference v6, § 2.4).  Both
    phases read the first one's, so they never differed and the bank built."""
    if swap:
        one, two = two, one
    laws = ("    peak_type pv pv_lor = 0.3; pv_fwhm = w;\n"
            f"    exp_conv_const = {_DIRECT['early']};\n"
            f"    exp_conv_const = {_DIRECT['late']};\n")
    phases = [f"{_PHASE}    {said}\n{laws}" for said in (one, two)]
    model, bank = _bank(tmp_path, phase="".join(phases))
    assert [c for c, _ in bank.refused] == ["per-phase profile"]
    with pytest.raises(TopasInpError, match="per-phase profile"):
        TT.to_tof_refinement(model, dataset=0, two_theta_bank_deg=90.0)
    _, same = _bank(tmp_path, phase=phases[0] + phases[0])
    assert not same.refused


@pytest.mark.parametrize("top, head, one, two, refused", [
    # the outer `w` is what the phase without its own reads
    ("local w 3\n", "", "", "local w 5", True),
    ("local w 3\n", "", "", "local w 3", False),
    ("local w = 3 D_spacing;\n", "", "local w = 3 D_spacing;: 4.5", "", False),
    ("", "", "local w 5", "local w = 5.0;", False),
    # a `prm` belongs to the file, whichever phase states it
    ("", "", "prm w 3", "", False), ("", "", "", "prm w = 3 D_spacing;: 4.5", False),
])
@pytest.mark.parametrize("swap", [False, True])
def test_a_phase_reads_its_own_name_or_the_one_outside_it(
        tmp_path, top, head, one, two, refused, swap):
    laws = ("    peak_type pv pv_lor = 0.3; pv_fwhm = w;\n"
            f"    exp_conv_const = {_DIRECT['early']};\n"
            f"    exp_conv_const = {_DIRECT['late']};\n")
    _, bank = _bank(tmp_path, head=top + _HEAD + head, phase="".join(
        f"{_PHASE}    {said}\n{laws}" for said in ((two, one) if swap else (one, two))))
    assert [c for c, _ in bank.refused] == ["per-phase profile"] * refused


def test_a_dataset_reads_the_files_own_name_and_not_another_datasets(tmp_path):
    laws = ("    peak_type pv pv_lor = 0; pv_fwhm = w;\n"
            f"    exp_conv_const = {_DIRECT['early']};\n"
            f"    exp_conv_const = {_DIRECT['late']};\n")
    text = "local w = 2 D_spacing;\n" + "\n".join(
        f"{_HEAD}{_PHASE}    {said}\n{laws}" for said in ("", "local w = 3 D_spacing;: 5"))
    banks = read_topas_inp(_inp(tmp_path, text)).tof_banks
    assert [banks[k].profile["sig1"].value * 8 * np.log(2) for k in (0, 1)] == (
        pytest.approx([4.0, 9.0]))


@pytest.mark.parametrize("head", ["local w 4.5", "local w = 5 D_spacing;: 7"])
def test_a_name_a_phase_states_again_under_its_dataset_is_the_phases(tmp_path, head):
    """The innermost ``local``, as in C (Technical Reference v6, § 2.4)."""
    _, bank = _declared(tmp_path, "local w = 3 D_spacing;: 4.5",
                        head=_HEAD + f"  {head}\n", fwhm="w")
    _, direct = _declared(tmp_path / "direct")
    assert not bank.refused and _read_as(bank) == _read_as(direct)


@pytest.mark.parametrize("top, head, decls, width", [
    ("local k 3\n", "local w = 5*k;", "local k 5", 15.0),
    ("local w = 1.5 D_spacing;\n", "local q = 3 w;: 7", "local w 1.5", 4.5),
    ("local v = 3*w;: 25.5\nlocal w = 5 D_spacing;: 8.5\n", "local w 3", "", 15.0),
])
def test_an_equation_is_read_with_the_names_seen_where_it_is_written(
        tmp_path, top, head, decls, width):
    law = {"local w = 5*k;": "w", "local q = 3 w;: 7": "q"}.get(head, "v")
    text = f"{top}{_HEAD}  {head}\n" + _phases(f"{decls} {_f(law)}")
    assert _widths(tmp_path, text) == pytest.approx([width])


@pytest.mark.parametrize("one, two", [
    ("prm q 4", "prm q 5"), ("prm q = 2 b;", "prm q = b;"),
    ("local a 1 prm q = a;", "local a 2 prm q = a;")])
def test_a_prm_stated_in_two_ways_is_refused_with_both(tmp_path, one, two):
    """TOPAS calls it a redefinition error (Technical Reference v6, § 2.6)."""
    text = "prm b 3\n" + "".join(_HEAD + _phases(f"{x} {_f('q')}") for x in (one, two))
    for bank in read_topas_inp(_inp(tmp_path, text)).tof_banks.values():
        (why,) = [w for c, w in bank.refused if c == "pv_fwhm / pv_lor"]
        assert all(f"`{x[x.index('q'):]}`" in why for x in (one, two))


def test_a_name_stated_twice_that_no_law_reads_refuses_nothing(tmp_path):
    _, bank = _bank(tmp_path, phase=_PHASE + "    local q 1\n" + _SHAPE
                    + _PHASE + "    local q 2\n" + _SHAPE)
    assert not bank.refused


@pytest.mark.parametrize("one, two, reads", [
    # an equation the reader's symbol table does not resolve took dataset 0's number
    ("local w = 3 D_spacing;: 4.5", "local w = 2 Sqrt(4);", 4.0),
    ("local w 7", "local w = 2 2;", 4.0),
    ("local k 3\n    local w = k*q;", "local k 5\n    local w = k*q;", 10.0),
])
def test_a_dataset_reads_its_own_equation_and_not_anothers_number(
        tmp_path, one, two, reads):
    laws = ("    peak_type pv pv_lor = 0; pv_fwhm = w;\n"
            f"    exp_conv_const = {_DIRECT['early']};\n"
            f"    exp_conv_const = {_DIRECT['late']};\n")
    text = "prm q 2\n" + "\n".join(f"{_HEAD}{_PHASE}    {said}\n{laws}"
                                   for said in (one, two))
    bank = read_topas_inp(_inp(tmp_path, text)).tof_banks[1]
    assert not bank.refused
    assert bank.profile["sig0"].value == pytest.approx(reads ** 2 / (8 * np.log(2)))


@pytest.mark.parametrize("tail", ["", ": 4.5"])
def test_an_equation_above_the_datasets_is_not_read_with_a_datasets_own_name(
        tmp_path, tail):
    """``w`` is written where ``k`` is 2, whatever a dataset calls ``k``."""
    text = f"local k 2\nlocal w = k D_spacing;{tail}\n{_HEAD}" + _phases(f"local k 5 {_f('w')}")
    assert _widths(tmp_path, text) == pytest.approx([2.0])


@pytest.mark.parametrize("tail", ["", ": 4.5"])
def test_an_equation_above_the_datasets_reads_with_or_without_a_print(tmp_path, tail):
    _, direct = _declared(tmp_path / "direct")
    _, through = _declared(tmp_path / "top", fwhm="u", top=(
        f"local k = 6 / 2;\nprm w = k D_spacing;{tail}\nprm u = 1 w;{tail}\n"))
    assert not through.refused
    assert _read_as(through) == _read_as(direct)


def test_an_end_whose_print_is_only_asked_for_does_not_read_as_zero(tmp_path):
    """``: 0`` asks TOPAS to write the value (Technical Reference v6, § 2.5)."""
    for term, refused in ((_SHORT, ["peak width"]), ("", [])):
        _, bank = _judged(tmp_path, "start_X = Xm;: 0 finish_X = Xn; : 0", f=term)
        assert (bank.start_x, bank.finish_x) == (None, None)
        assert [c for c, _ in bank.refused] == refused


@pytest.mark.parametrize("one, two", [
    ("local w = 3 D_spacing;", "local w = 3.0  D_spacing;: 4.5"),
    ("local w 4.5", "local w = 9/2;"), ("local w 4.5", "local w @ 4.50`_0.1"),
])
def test_one_statement_in_two_spellings_is_one(tmp_path, one, two):
    laws = ("    peak_type pv pv_lor = 0.3; pv_fwhm = w;\n"
            f"    exp_conv_const = {_DIRECT['early']};\n"
            f"    exp_conv_const = {_DIRECT['late']};\n")
    _, bank = _bank(tmp_path, phase="".join(
        f"{_PHASE}    {said}\n{laws}" for said in (one, two)))
    assert not bank.refused


@pytest.mark.parametrize("top, fwhm", [
    ("", "k D_spacing"), ("prm w = k D_spacing;\n", "w")])
def test_a_declaration_written_out_in_a_string_states_nothing(tmp_path, top, fwhm):
    save = 'macro Save { out "o.inc" append Out(k, "prm k = %11.5f;\\n") }\n'
    said = "prm k 3\n    Save\n    out \"p.inc\" Out(k, \"prm k = %11.5f;\\n\")"
    _, direct = _declared(tmp_path / "direct")
    _, bank = _declared(tmp_path / "saved", said, top=save + top, fwhm=fwhm)
    assert not bank.refused
    assert _read_as(bank)[1] == pytest.approx(_read_as(direct)[1])


@pytest.mark.parametrize("own, loop, widths", [
    # a loop's `local` belongs to the datasets the loop reaches
    (("", "local w 5\n"), "for xdds 1 to 1 { local w 3 }\n", (3.0, 5.0)),
    (("", "local w 5\n"), "for xdds 1 to 1 { local w = 1 3;: 3 }\n", (3.0, 5.0)),
    (("local w 5\n", "local w 5\n"), "for xdds { local w 5.0 }\n", (5.0, 5.0)),
    (("local w 5\n", ""), "for xdds { local w 3 }\n", (None, 3.0)),
    (("local w 5\n", "local w 3\n"),
     "macro N { 1 to 1 }\nfor xdds N { local w 3 }\n", (None, 3.0)),
    (("", "local w 5\n"), "macro L { for xdds 1 to 1 { local w 3 } }\nL\n",
     (3.0, 5.0)),
])
def test_a_name_a_loop_declares_is_that_of_the_datasets_it_reaches(
        tmp_path, own, loop, widths):
    laws = ("    peak_type pv pv_lor = 0; pv_fwhm = w;\n"
            f"    exp_conv_const = {_DIRECT['early']};\n"
            f"    exp_conv_const = {_DIRECT['late']};\n")
    text = "\n".join(f"{_HEAD}  {said}{_PHASE}{laws}" for said in own) + loop
    banks = read_topas_inp(_inp(tmp_path, text)).tof_banks.values()
    for bank, width in zip(banks, widths, strict=True):
        if width is None:
            assert [c for c, _ in bank.refused] == ["pv_fwhm / pv_lor"]
            assert "`w`" in bank.refused[0][1]
        else:
            assert not bank.refused
            assert bank.profile["sig0"].value == pytest.approx(
                width ** 2 / (8 * np.log(2)))


@pytest.mark.parametrize("loop, at", [
    ("for xdds { local Lo 5000 }\n", 5000.0),
    ("for xdds 1 to 1 { local Lo 700 }\n", 5000.0),
    ("for xdds 2 to 2 { local Lo 700 }\n", None)])
def test_a_banks_own_range_reads_beside_a_loop_that_names_the_same(
        tmp_path, loop, at):
    banks = _two_banks(tmp_path, ("start_X 5000 finish_X 30000",
                                  "local Lo 5000 start_X = Lo; finish_X 30000"),
                       after=loop)
    assert banks[1].start_x == at
    assert bool(banks[1].refused) is (at is None)


_ENDS = (f"    exp_conv_const = {_DIRECT['early']};\n"
         f"    exp_conv_const = {_DIRECT['late']};\n")


def _widths(tmp_path, text):
    """The width each bank of ``text`` has at d = 1, or ``None`` if refused."""
    return [None if b.refused else math.sqrt(8 * math.log(2) * sum(
        b.profile[k].value for k in ("sig0", "sig1", "sig2")))
        for b in read_topas_inp(_inp(tmp_path, text)).tof_banks.values()]


def _phases(*said):
    """A phase each, whose width is ``w`` where it says nothing else."""
    return "".join(f"{_PHASE}    peak_type pv pv_lor = 0;\n    {s}\n"
                   + ("" if "pv_fwhm" in s else "    pv_fwhm = w;\n") + _ENDS
                   for s in said)


@pytest.mark.parametrize("eq, one", [("3*w", "6"), ("3 w", "6"), ("w D_spacing", "2 D_spacing")])
@pytest.mark.parametrize("swap", [False, True])
def test_a_prm_over_a_phases_local_is_that_phases_everywhere(tmp_path, eq, one, swap):
    """``q`` is written where ``w`` is 5, whichever phase reads it."""
    said = [f"local w 5\n    prm q = {eq};\n    pv_fwhm = {one};", "pv_fwhm = q;"]
    text = "local w 2\n" + _HEAD + _phases(*(said[::-1] if swap else said))
    assert _widths(tmp_path, text) == [None]
    if "D" not in eq:                       # and it reads, where that is a number
        text = text.replace(f"= {one};", "= 15;")
        assert _widths(tmp_path, text) == pytest.approx([15.0])


def test_a_prm_over_another_datasets_local_is_that_datasets(tmp_path):
    text = ("local w 2\n" + _HEAD + _phases("pv_fwhm = q;") + _HEAD
            + _phases("local w 5\n    prm q = 3*w;\n    pv_fwhm = q;"))
    assert _widths(tmp_path, text) == pytest.approx([15.0, 15.0])


def test_a_prm_over_a_name_another_dataset_states_twice_reads_the_inner_one(tmp_path):
    text = (_HEAD + _phases("pv_fwhm = q;") + _HEAD + "local w 2\n"
            + _phases("local w 5\n    prm q = 3*w;\n    pv_fwhm = 15;"))
    assert _widths(tmp_path, text) == pytest.approx([15.0, 15.0])


def test_a_name_only_another_datasets_loop_declares_is_no_end_here(tmp_path):
    banks = _two_banks(tmp_path, ("start_X 5000 finish_X 30000",
                                  "start_X = Lo; finish_X 30000"),
                       after="for xdds 1 to 1 { local Lo 700 }\n")
    assert banks[1].start_x is None and "start_X = Lo;" in str(banks[1].refused)


@pytest.mark.parametrize("head, top, body, width", [
    ("local w 5\n", "", "W", None), ("", "local w 5\n", "W", None),
    ("", "local w 5\n", "local w 3", None), ("", "", "local w 3", None),
    # the loop says what the file says, so it does not matter whom it reaches
    ("", "prm w 3\n", "local w 3.0", 3.0), ("local w 3\n", "", "W", 3.0)])
def test_a_name_a_loop_of_unknown_reach_states_is_not_the_outer_one(
        tmp_path, head, top, body, width):
    text = ("macro W { local w 3 }\nmacro N { 1 to 1 }\n" + top + _HEAD + head
            + _phases("") + f"for xdds N {{ {body} }}\n")
    assert _widths(tmp_path, text) == [width and pytest.approx(width)]


@pytest.mark.parametrize("loop, said, width", [
    ("for strs { local w 3 }", ("", ""), 3.0),
    ("for strs 1 to 1 { local w 3 }", ("", "pv_fwhm = 3;"), 3.0),
    ("for strs 2 to 2 { local w 3 }", ("pv_fwhm = 3;", ""), 3.0),
    ("for strs 1 to 1 { local w 3 }", ("", ""), None),
    ("for xdds { for strs { local w 3 } }", ("", ""), 3.0),
])
def test_a_name_a_loop_over_phases_declares_is_that_of_each_it_reaches(
        tmp_path, loop, said, width):
    text = "local w 5\n" + _HEAD + _phases(*said) + loop + "\n"
    assert _widths(tmp_path, text) == [width and pytest.approx(width)]


@pytest.mark.parametrize("eq", ["3*k", "3 k"])
def test_an_equation_above_the_datasets_is_a_macro_argument_too(tmp_path, eq):
    call = _SHAPE.replace("@, 50,", "@, = w;,")
    assert "= w;" in call
    text = f"local w = {eq};\nlocal k 2\n{_HEAD}" + _PHASE + call
    (alone,) = _widths(tmp_path, text)
    assert alone is not None
    (both,) = _widths(tmp_path, text + _PHASE + "    local w 6\n" + call)
    assert both == pytest.approx(alone)


def _f(width):
    return f"pv_fwhm = {width};"


@pytest.mark.parametrize("top, banks, loop, widths", [
    # each bank is (its head, its phases); `q` is written where `w` is 5
    ("local w 2\nprm r = 2*q;", [("", [_f("r")]), ("", ["local w 5 prm q = 3*w; " + _f("r")])],
     "", [30, 30]),
    # the print of a `local` is no print of the statement before it
    ("", [("", [_f("q")]), ("", ["prm q = 3;\n    local w = 2*4;: 8\n    " + _f("q")])],
     "", [3, 3]),
    ("", [("", [_f("q"), "prm q = 3;\n    local w = 2*4;: 8\n    " + _f("q")])], "", [3]),
    # a name above the datasets is not one another dataset uses for itself
    ("local k 2\nlocal w = 3*k;", [("", [_f("w")]), ("scale w 0.001\n", [_f(4)])], "", [6, 4]),
    ("local q 4", [("", [_f("q")]), ("", ["local w 5 prm q = 3*w; " + _f(15)])], "", [4, 15]),
    # two statements of one `prm`, over two `local`s
    ("", [("", [_f("q"), "local w 5 prm q = 3*w; " + _f(6),
                "local w 2 prm q = 3*w; " + _f(6)])], "", [None]),
    ("", [("", [_f("q")]), ("", ["local w 5 prm q = w D_spacing; " + _f(6)]),
          ("", ["local w 2 prm q = 3*w; " + _f(6)])], "", [None, 6, 6]),
    # a loop written in a dataset it does not reach
    ("local w 2", [("", [_f("q")]), ("", ["prm q = 3*w; " + _f(6)])],
     "for xdds 1 to 1 { local w 5 }", [6, 6]),
    ("macro N { 1 to 1 }\nlocal w 5", [("", [_f("w")])],
     "for xdds N { for strs { local w 3 } }", [None]),
    ("macro N { 1 to 1 }\nlocal w 5", [("", [_f("w")])],
     "for strs N { local w 3 }\nfor strs N { local u 3 }", [None]),
    # a phase's `prm` sees the dataset's head
    ("local k 10", [("local k 2\n", [_f("q"), "local w 5 prm q = k*w; " + _f(50)])],
     "", [None]),
    ("", [("local k 2\n", [_f("q"), "local w 5 prm q = k*w; " + _f("q")])], "", [10]),
    # one `prm` in two datasets, stated in two ways
    ("", [("", [_f("q"), "prm q 4 " + _f(4)]), ("", ["local w 5 prm q = 3*w; " + _f(15)])],
     "", [None, 15]),
    ("", [("local q = 2*w;\n", ["prm w 3 " + _f("q")]), ("local w 4\n", [_f("w")])],
     "", [6, 4]),
    ("", [("", [_f("q")]), ("local w 5 prm q = 3*w;\n", ["local w 2 " + _f(15)])],
     "", [15, 15]),
    # an inner statement is the one read, and an outer equation keeps its own
    ("", [("local w 5\n", [_f("w"), "local w 3 " + _f(5)])], "", [5]),
    ("", [("local w 5\n", ["local w = 3;: 3 " + _f("w")])], "", [3]),
    ("local k 2\nlocal w = 3 k;", [("local k 5\n", ["local k 7 " + _f("w")])], "", [6]),
    ("local k 2\nlocal w = k D_spacing;: 9", [("local k 5\n", [_f("w")])], "", [2]),
    # TOPAS's print is right where a constant does not evaluate, inside or out
    ("local w = 3 Xk;: 6", [("", [_f("w"), "local v = w/2;: 3 " + _f("2 v")])], "", [6]),
])
def test_a_name_is_read_in_the_scope_that_states_it(
        tmp_path, top, banks, loop, widths):
    """``local`` scopes a name to the file, a dataset or a phase, as C does
    (Technical Reference v6, § 2.4); a ``prm`` is the file's, over the names
    seen where it is written."""
    text = f"{top}\n" + "\n".join(
        f"{_HEAD}{head}{_phases(*said)}" for head, said in banks) + loop + "\n"
    assert _widths(tmp_path, text) == [w and pytest.approx(w) for w in widths]


def test_a_macro_argument_another_dataset_states_as_a_prm_is_not_settled(tmp_path):
    """The macro declares ``dc``, and one name is one ``prm`` (§ 2.6)."""
    laws = _HEAD.replace("t1, 10000", "dc, 10000") + _phases(_f("0.0003 dc"))
    assert _widths(tmp_path, laws) == pytest.approx([3.0])
    text = laws + _HEAD + _phases("local w 5 prm dc = w D_spacing; " + _f(15))
    assert _widths(tmp_path, text) == [None, pytest.approx(15.0)]


def _headed(head, *said):
    """A dataset whose head states the width, and its phases' declarations."""
    return _HEAD + f"  {head}\n" + "".join(
        f"{_PHASE}    peak_type pv pv_lor = 0;\n    {s}\n{_ENDS}" for s in said)


@pytest.mark.parametrize("top, text, width", [
    ("", _headed("local w 5 pv_fwhm = w;", "local w 3"), 5.0),
    ("local w 5\n", _headed("pv_fwhm = w;", "local w 3"), 5.0),
    ("macro F { pv_fwhm = w; }\nlocal w 5\n", _headed("F", "local w 3"), 5.0),
    ("local w 5\n", _headed("pv_fwhm = w;", "local w 3", ""), 5.0),
    # a phase's `prm` is the file's, so the head sees it
    ("", _headed("pv_fwhm = 2 w;", "prm w 3"), 6.0)])
def test_a_law_in_the_datasets_head_reads_the_heads_names(tmp_path, top, text, width):
    assert _widths(tmp_path, top + text) == pytest.approx([width])


def test_a_calibration_in_the_datasets_head_reads_the_heads_names(tmp_path):
    head = _HEAD.replace("!t0, 7.5", "!t0, = z;")
    assert head != _HEAD
    for top, own in (("local z 7\n", ""), ("", "  local z 7\n")):
        (bank,) = read_topas_inp(_inp(tmp_path, top + head + own + _phases(
            f"local z 0.5 {_f(3)}"))).tof_banks.values()
        assert not bank.refused and bank.calibration["tzero"].value == 7.0


def test_an_end_over_a_name_a_phase_states_again_is_not_the_phases(tmp_path):
    text = ("local Lo 5000\n" + _HEAD + "  start_X = Lo;\n"
            + _phases(f"local Lo 7000 {_f(3)}"))
    (bank,) = read_topas_inp(_inp(tmp_path, text)).tof_banks.values()
    assert bank.start_x != 7000


@pytest.mark.parametrize("one, two", [
    ("CS_L(cs, 200) pv_fwhm = 0.01 cs;", "CS_L(cs, 300) pv_fwhm = 0.01 cs;"),
    ("beq b1 0.5 pv_fwhm = b1;", "beq b1 0.7 pv_fwhm = b1;"),
    # not evaluated here, so TOPAS's numbers are what tells the two apart
    ("prm w = Get(a);: 4 pv_fwhm = w;", "prm w = Get(a);: 5 pv_fwhm = w;"),
    ("local g = Get(a);: 4 prm q = 2 g; pv_fwhm = q;",
     "local g = Get(a);: 5 prm q = 2 g; pv_fwhm = q;"),
])
def test_two_phases_that_give_one_name_two_values_build_no_bank(tmp_path, one, two):
    assert _widths(tmp_path, _HEAD + _phases(one, two)) == [None]
    (alone,) = _widths(tmp_path, _HEAD + _phases(one, one))
    assert alone is not None


@pytest.mark.parametrize("top, head, phase", [
    ("prm k 3", "", "scale sc = 2*k; pv_fwhm = sc;"),
    ("local w 3", "", "beq bb = 2*w; pv_fwhm = bb;"),
    ("", "prm k 3", "a lp = 2*k; pv_fwhm = lp;")])
def test_a_keywords_equation_reads_the_names_outside_it(tmp_path, top, head, phase):
    text = f"{top}\n{_HEAD}  {head}\n{_phases(phase)}"
    assert _widths(tmp_path, text) == pytest.approx([6.0])


def test_a_long_chain_of_names_reads(tmp_path):
    chain = "prm q0 = 3;\n" + "".join(
        f"prm q{i} = q{i - 1} + 0.1*q{i - 1} - 0.1*q{i - 1};\n" for i in range(1, 400))
    assert _widths(tmp_path, chain + _HEAD + _phases(_f("q399"))) == pytest.approx([3.0])
    # stated twice, it may refuse, and does not raise
    twice = chain + _HEAD + _phases(chain + _f(3))
    assert _widths(tmp_path, twice) == pytest.approx([3.0])


@pytest.mark.parametrize("said", ["prm w = 9/2;: 0 pv_fwhm = w;",
                                  "scale w = 9/2;: 0 pv_fwhm = w;"])
def test_a_print_that_is_only_asked_for_is_not_the_names_value(tmp_path, said):
    """``: 0`` asks TOPAS to write the value (Technical Reference v6, § 2.5)."""
    assert _widths(tmp_path, _HEAD + _phases(said)) == pytest.approx([4.5])


def test_a_macro_arguments_print_that_is_only_asked_for_is_not_its_value(tmp_path):
    (bank,) = read_topas_inp(_inp(tmp_path, _HEAD.replace(
        "!t0, 7.5", "!t0, = 15/2;: 0") + _phases(_f(3)))).tof_banks.values()
    assert not bank.refused and bank.calibration["tzero"].value == 7.5


@pytest.mark.parametrize("top", [
    "prm a 1\nprm b = a + 1;\nprm w = a + b;",
    "prm a = Get(x);: 1\nprm b = a + 1;\nprm w = a + b;"])
def test_a_name_reached_by_two_ways_keeps_its_number(top):
    # asked of the scope, `w` first: a bank asks in no fixed order
    assert TT._Scope(top)["w"] == 3.0


@pytest.mark.parametrize("one, two, widths", [
    # one text, and two numbers TOPAS printed after it
    ("prm w = Get(x);: 2.2681", "prm w = Get(x);: 2.2684", [None, None]),
    ("prm w = 2 k;: 4.1 prm k 2", "prm w = 2 k;: 4.3", [None, None]),
    ("local g = Get(x);: 2.2681 prm w = 2 g;", "local g = Get(x);: 2.2684 prm w = 2 g;",
     [None, None]),
    # a print one of them lacks tells nothing apart
    ("prm w = Get(x);: 4", "prm w = Get(x);", [4, 4]),
    ("prm w = Get(x);: 0", "prm w = Get(x);: 4", [4, 4]),
    # a number a macro of the file's names, against another dataset's `prm`
    ("prm w 4", "Lim(w, 3)", [4, None]),
])
def test_one_prm_in_two_datasets_is_one_number(tmp_path, one, two, widths):
    text = "".join(_HEAD + _phases(f"{x} {_f('w')}") for x in (one, two))
    assert _widths(tmp_path, text) == [w and pytest.approx(w) for w in widths]


def test_two_prints_of_one_equation_are_both_in_the_refusal(tmp_path):
    text = "".join(_HEAD + _phases(f"prm w = Get(x);: {x} {_f('w')}") for x in (4, 5))
    for bank in read_topas_inp(_inp(tmp_path, text)).tof_banks.values():
        assert all(f"`w = Get(x);: {x}`" in bank.refused[0][1] for x in (4, 5))


@pytest.mark.parametrize("top, said, width", [
    ("prm w 5\n", "prm q = Max(w, 3); pv_fwhm = w;", 5),
    ("", "beq w 0.5 prm q = Max(w, 3); pv_fwhm = w;", 0.5),
    ("prm w 5\n", "scale sc = 2 w; prm q = Max(w, 3); pv_fwhm = sc;", 10)])
def test_a_functions_arguments_declare_nothing(tmp_path, top, said, width):
    assert _widths(tmp_path, top.replace("\\\n", "\n") + _HEAD + _phases(said)) == (
        pytest.approx([width]))


def test_a_term_topas_evaluated_to_zero_is_zero(tmp_path):
    """``0.00000`` is written by TOPAS, where a bare ``0`` asks it to."""
    text = _HEAD + _phases("prm base 3 prm more = If(base > 5, base, 0);: 0.00000 "
                           "pv_fwhm = base + more;")
    assert _widths(tmp_path, text) == pytest.approx([3.0])
    head = _HEAD.replace("!t2, -3.25", "!t2, = Max(q, 0);: 0.00000")
    (bank,) = read_topas_inp(_inp(tmp_path, head + _phases(_f(3)))).tof_banks.values()
    assert not bank.refused and bank.calibration["difa"].value == 0.0


@pytest.mark.parametrize("top, head", [("", "local Lo 6000 start_X = Lo;"),
                                       ("prm Lo 6000\n", "start_X = Lo;")])
def test_an_end_in_the_datasets_head_reads_the_heads_names(tmp_path, top, head):
    text = (top + _HEAD.replace("start_X 5000", head)
            + _phases("local Lo 7000 pv_fwhm = 3 Exp(Ln(D_spacing));"))
    (bank,) = read_topas_inp(_inp(tmp_path, text)).tof_banks.values()
    assert bank.start_x == 6000 and not bank.refused


def test_a_keywords_equation_keeps_its_parentheses(tmp_path):
    said = "prm k 2 scale sc = (1 + k)*2; prm u = 2; pv_fwhm = sc;"
    assert _widths(tmp_path, _HEAD + _phases(said)) == pytest.approx([6.0])


_UNKNOWN = "macro NB { 1 }\n"


@pytest.mark.parametrize("text, width", [
    # the print of another equation that ends in the same words
    ("prm k 4\n" + _HEAD + _phases("scale = 0.001 k;: 0.0041 a lpa = k; pv_fwhm = lpa;"), 4),
    ("prm !k 5\nprm w = 2*Get(k);\n" + _HEAD + _phases("pv_fwhm = w;"), 10),
    # a call that refers to what the calibration declares
    ("macro Restrain(p, v, s) { penalty = ((p - v)/s)^2; }\n" + _HEAD
     + _phases("Restrain(t1, 9990, 5) pv_fwhm = 0.0005 t1;"), 5),
    # a `prm` is the file's, whichever dataset the loop reaches
    (_UNKNOWN + _HEAD + _phases("pv_fwhm = w;") + "for xdds 1 to NB { prm w 5 }\n", 5),
    # a phase's own `local` is inside anything a loop over datasets declares
    (_UNKNOWN + _HEAD + _phases("local w 5 pv_fwhm = w;")
     + "for xdds 1 to NB { local w 3 }\n", 5),
])
def test_a_name_reads_past_what_is_not_its_statement(tmp_path, text, width):
    assert _widths(tmp_path, text) == pytest.approx([width])


@pytest.mark.parametrize("top, head, after, said", [
    # in a phase of another kind, and in a macro the head calls
    ("local tm 6000\n", "", "  hkl_Is\n    local tm 5000\n    start_X = tm;\n", ""),
    ("macro R { start_X = tm; }\n", "local tm 5000\n  R", "", "local tm 4000 "),
])
def test_an_end_reads_the_names_seen_where_it_stands(tmp_path, top, head, after, said):
    text = (top + _HEAD.replace("start_X 5000", head) + after + _phases(said + _f(3)))
    (bank,) = read_topas_inp(_inp(tmp_path, text)).tof_banks.values()
    assert bank.start_x == 5000


_BUMP = "fit_obj = a1 Exp(-((X - xc)/w)^2); prm a1 3 prm xc 7000 {} w 200\n"


@pytest.mark.parametrize("text, widths", [
    (_HEAD + _phases("prm w 5 pv_fwhm = w;") + "  " + _BUMP.format("prm"), [5]),
    (_HEAD + _phases("local w 5 pv_fwhm = w; " + _BUMP.format("local")), [5]),
    ("prm w 5\n" + _HEAD + _phases("pv_fwhm = w;") + "  " + _BUMP.format("prm"), [5]),
    ("macro Bump { " + _BUMP.format("prm") + " }\nmacro W { prm w 5 }\n" + _HEAD
     + "  Bump\n  W\n" + _phases("pv_fwhm = w;"), [5]),
    (_HEAD + _phases("prm w 5 pv_fwhm = w;") + "  " + _BUMP.format("prm")
     + _HEAD + _phases("pv_fwhm = w;"), [5, 5]),
    # the only statement there is
    (_HEAD + _phases("pv_fwhm = w;") + "  " + _BUMP.format("prm"), [200]),
])
def test_what_follows_a_fit_obj_is_its_own(tmp_path, text, widths):
    """A parameter "lives locally to the fit_obj as it is defined after" it
    (Technical Reference v6), so it is no second statement of the bank's."""
    assert _widths(tmp_path, text) == pytest.approx(widths)


def _bumped(before, t1="10000"):
    """A dataset head with ``before`` in front of its calibration."""
    return _HEAD.replace("TOF_x_axis_calibration(", f"{before} TOF_x_axis_calibration(").replace(
        "t1, 10000", f"t1, {t1}")


_ONE_LINE = "prm a1 3 fit_obj = a1 Exp(-((X - 7000)/300)^2);"


@pytest.mark.parametrize("text, widths", [
    # a macro argument after one on its line is the dataset's all the same
    (_bumped(_ONE_LINE) + _phases("pv_fwhm = 0.0005 t1;")
     + _bumped("", 20000) + _phases("pv_fwhm = 0.0005 t1;"), [5, 10]),
    (_bumped("") + _phases("pv_fwhm = 0.0005 t1;")
     + _bumped(_ONE_LINE, 20000) + _phases("pv_fwhm = 0.0005 t1;"), [5, 10]),
    # one a conditional holds may not be there
    ("prm w 9\nmacro Setup {\n#ifdef BUMP\nfit_obj = 1; prm a1 3\n#endif\nlocal w 5\n}\n"
     + _HEAD + "  Setup\n" + _phases("pv_fwhm = w;"), [5]),
    ("macro Bump {\n#ifdef BUMP\n" + _BUMP.format("local") + "#endif\n}\n"
     + _HEAD + "  Bump\n" + _phases("prm w 5 pv_fwhm = w;"), [5]),
    # nor does one in a loop reach the next loop
    ("local w 9\n" + _HEAD + _phases("pv_fwhm = w;")
     + "for xdds { fit_obj = 1; prm a1 3 }\nfor xdds { local w 5 }\n", [5]),
    ("prm w 9\n" + _HEAD + _phases("pv_fwhm = w;")
     + "for strs { fit_obj = 1; prm a1 3 }\nfor strs { local w 5 }\n", [5]),
    # in a loop, itself or by a macro
    (_HEAD + _phases("prm w 5 pv_fwhm = w;")
     + "for xdds { " + _BUMP.format("prm") + " }\n", [5]),
    ("macro Bump { " + _BUMP.format("prm") + " }\n" + _HEAD
     + _phases("prm w 5 pv_fwhm = w;") + "for xdds { Bump }\n", [5]),
    # its own equations read its own names
    ("prm q 1\n" + _HEAD + _phases("pv_fwhm = w;") + "  fit_obj = 1; prm q 5 prm w = 2 q;\n",
     [10]),
])
def test_a_fit_obj_hides_nothing_of_the_bank(tmp_path, text, widths):
    assert _widths(tmp_path, text) == pytest.approx(widths)
