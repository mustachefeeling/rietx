"""Several banks, one structure: the joint fit admits time of flight (T-5).

A time-of-flight experiment is several detector banks of one sample, each with
its own DIFC/TZERO, angle, resolution and channel width, and one structure.
This file is the rung where :class:`~rietx.joint.JointRefinement`
takes that list.

**Every fixture is synthetic and written here.**  No line of any real
instrument file enters this repository: the banks below are a plausible 90°
and 150° pair with round constants, and each pattern is generated from the
model it is then refined against, with Poisson noise.

The constant-wavelength joint path is pinned by ``tests/test_multi_pattern*``
(unchanged here) and by
:func:`test_a_constant_wavelength_joint_fit_compiles_the_same_objects`.
"""

from __future__ import annotations

import dataclasses
import functools
import re

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.lattice import d_spacings
from rietx.params.multi import MultiParameterTable
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.instrument import BackgroundChebyshev, ProfileTOF
from rietx.schemas.pattern import PatternData
from rietx.schemas.structure import Atom, Cell, Phase, Structure

pytestmark = pytest.mark.xdist_group("tof_multibank")

# ----------------------------------------------------------------------
# the two synthetic banks and a constant-wavelength pattern
# ----------------------------------------------------------------------
#: The generating cell: silicon's, near enough to be recognisable, and compared
#: against no certificate here.
A_GEN = 5.4311946

#: The two banks differ in every per-bank quantity there is, which is what makes
#: "nothing per-bank is shared" a test rather than a hope.
BANK_90 = dict(difc=12000.0, tzero=-5.0, two_theta=90.0)
BANK_150 = dict(difc=15500.0, tzero=3.0, two_theta=150.0,
                alpha1=0.35, beta0=0.040, sig1=180.0)
GRID_90 = (8000.0, 45000.0, 5.0)
GRID_150 = (10000.0, 52000.0, 6.0)

#: How far out the fits start: 0.5 % on the cell, 20 µs on each TZERO, 2x on
#: the scale (``tests.test_tof_refine``'s displacement, so the arms compare).
CELL_OFFSET, TZERO_OFFSET, SCALE_START = 1.005, -20.0, 6.0

CW_LAMBDA = 1.5406


def silicon(a: float = A_GEN) -> Structure:
    """Si, Fd-3m:2, one atom on 8a: no free coordinate, one Biso."""
    return Structure(phases=[Phase(
        name="Si", space_group="F d -3 m :2",
        cell=Cell(a=P(value=a), b=P(value=a), c=P(value=a),
                  alpha=P(value=90.0), beta=P(value=90.0),
                  gamma=P(value=90.0)),
        scale=P(value=1.0, min=0.0),
        atoms=[Atom(label="Si", species="Si", x=P(value=0.125),
                    y=P(value=0.125), z=P(value=0.125),
                    biso=P(value=0.5, min=0.0, max=5.0))])])


def bank(*, difc: float, tzero: float, two_theta: float, n_background: int = 4,
         capillary_radius_mm: float | None = None, **profile) -> rx.Instrument:
    """One synthetic bank with a Chebyshev background."""
    coeffs = dict(alpha1=0.45, beta0=0.055, beta1=0.003, sig1=300.0)
    coeffs.update(profile)
    ins = rx.Instrument.tof_neutron_bank(
        difc=difc, tzero=tzero, two_theta_bank_deg=two_theta,
        capillary_radius_mm=capillary_radius_mm,
        profile=ProfileTOF(**{k: P(value=v, unit=None)
                              for k, v in coeffs.items()}))
    ins.background = BackgroundChebyshev(
        coefficients=[P(value=0.0) for _ in range(n_background)])
    return ins


def cw_instrument(wavelength: float = CW_LAMBDA,
                  n_background: int = 4) -> rx.Instrument:
    ins = rx.Instrument.debye_scherrer(wavelength=wavelength)
    ins.background = BackgroundChebyshev(
        coefficients=[P(value=0.0) for _ in range(n_background)])
    ins.profile.u.value, ins.profile.v.value = 0.02, -0.01
    ins.profile.w.value = 0.008
    return ins


def _poisson_from(model, structure, instrument, seed: int) -> np.ndarray:
    table = ParameterTable(structure, instrument)
    y = np.asarray(model.evaluate(table.decode(table.x0())), dtype=np.float64)
    return np.random.default_rng(seed).poisson(
        np.maximum(y, 0.0)).astype(np.float64)


def tof_pattern(ins: rx.Instrument, grid: tuple[float, float, float], *,
                seed: int, scale: float = 12.0, background=(40.0, -8.0),
                a: float = A_GEN, sigma: bool = True) -> PatternData:
    """A bank generated from the model it will be refined against.

    ``intensity_basis="counts"`` (a Mantid ``SaveGSS`` export's declaration),
    and σ = √y from the Poisson draw, written as the file's esd column, as a
    reduction would write it.
    """
    from rietx.model.forward_tof import compile_tof_model

    lo, hi, step = grid
    x = np.arange(lo, hi + 0.5 * step, step)
    blank = PatternData(tof=x.tolist(), intensity=[1.0] * len(x),
                        intensity_basis="counts")
    gen = ins.model_copy(deep=True)
    for k, v in enumerate(background):
        gen.background.coefficients[k].value = v
    structure = silicon(a)
    structure.phases[0].scale.value = scale
    y = _poisson_from(compile_tof_model(structure, gen, blank), structure, gen,
                      seed)
    return PatternData(tof=x.tolist(), intensity=y.tolist(),
                       sigma=np.sqrt(np.maximum(y, 1.0)).tolist() if sigma else None,
                       intensity_basis="counts")


def cw_pattern(ins: rx.Instrument, *, seed: int, lo: float = 15.0,
               hi: float = 120.0, step: float = 0.02, scale: float = 0.05,
               background=(40.0, -5.0)) -> PatternData:
    """The constant-wavelength pattern of the same specimen (small scale,
    so the generating and fitted compiles' one-channel window difference stays
    under one σ)."""
    from rietx.model.forward import compile_model

    x = np.arange(lo, hi + 0.5 * step, step)
    blank = PatternData(two_theta=x.tolist(), intensity=[1.0] * len(x))
    gen = ins.model_copy(deep=True)
    for k, v in enumerate(background):
        gen.background.coefficients[k].value = v
    structure = silicon()
    structure.phases[0].scale.value = scale
    y = _poisson_from(compile_model(structure, gen, blank), structure, gen, seed)
    return PatternData(two_theta=x.tolist(), intensity=y.tolist())


def started_bank(**gen) -> rx.Instrument:
    """The bank as the fit starts from it: TZERO 20 µs out, nothing else."""
    off = dict(gen)
    off["tzero"] = gen["tzero"] + TZERO_OFFSET
    return bank(**off)


def started_structure() -> Structure:
    s = silicon(a=A_GEN * CELL_OFFSET)
    s.phases[0].scale.value = SCALE_START
    return s


def joint_plan(*, cw: bool = False) -> rx.RefinementPlan:
    """Per-bank scale, background and TZERO free, the cell shared.

    The profile stays at its calibrated values, which is what a bank standard
    is for: with α free as well the cell and ``profile_tof.alpha1`` correlate
    at ρ ≈ −1 on the 90° bank (a rise rate moves a centroid), and the esd this
    file compares would measure that degeneracy rather than the joint gain.
    """
    calibration = ["instrument.source.tzero"]
    if cw:
        calibration.append("instrument.zero_shift")
    return rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("calibration", calibration),
        rx.Stage("cell", ["phases.*.cell.a"]),
        rx.Stage("displacement", ["phases.*.atoms.*.biso"]),
    ])


@pytest.fixture(scope="module")
def patterns() -> list[PatternData]:
    return [tof_pattern(bank(**BANK_90), GRID_90, seed=1),
            tof_pattern(bank(**BANK_150), GRID_150, seed=2),
            cw_pattern(cw_instrument(), seed=3)]


@pytest.fixture(scope="module")
def two_bank_fit(patterns):
    """Two synthetic banks of one Si cell, refined jointly."""
    ref = rx.JointRefinement(
        started_structure(),
        [started_bank(**BANK_90), started_bank(**BANK_150)])
    return ref, ref.fit(patterns[:2], plan=joint_plan(), telemetry=False)


@pytest.fixture(scope="module")
def single_bank_esds(patterns):
    """esd(a) from refining each bank alone, for the joint-vs-single check."""
    out = []
    for gen, data in ((BANK_90, patterns[0]), (BANK_150, patterns[1])):
        res = rx.Refinement(started_structure(), started_bank(**gen),
                            history=False).fit(data, plan=joint_plan(),
                                               telemetry=False)
        out.append(res.parameter("phases.0.cell.a").stderr)
    return out


# ----------------------------------------------------------------------
# 1. two banks, one structure
# ----------------------------------------------------------------------
def test_two_banks_refine_one_cell_better_than_either_alone(two_bank_fit,
                                                            single_bank_esds):
    """The positive arm.  Two banks are two measurements of one quantity, so
    the joint esd beats both, by the amount two independent measurements
    combine by: the check that says the residual is stacked rather than that
    one pattern won."""
    _ref, result = two_bank_fit
    assert result.status == "converged"
    a = result.parameter("phases.0.cell.a")
    assert a.stderr is not None and a.stderr > 0.0
    assert abs(a.value - A_GEN) < 3.0 * a.stderr
    assert a.stderr < min(single_bank_esds), (a.stderr, single_bank_esds)
    combined = 1.0 / np.sqrt(sum(1.0 / e ** 2 for e in single_bank_esds))
    assert a.stderr == pytest.approx(combined, rel=0.15)


def test_each_bank_keeps_its_own_calibration(two_bank_fit):
    """Per-bank stays per-bank: both TZEROs started 20 µs out in the same
    direction, and each returns to *its own* generating value, which two
    numbers sharing one column could not do."""
    _ref, result = two_bank_fit
    for h, gen in enumerate((BANK_90, BANK_150)):
        row = result.parameter(f"pattern.{h}.instrument.source.tzero")
        assert abs(row.value - gen["tzero"]) < 1.0, (h, row.value)
    shared = {r.path for r in result.parameters if not r.path.startswith("pattern.")}
    assert not any(".source." in p or ".background." in p or p.endswith(".scale")
                   for p in shared), sorted(shared)


def test_the_sharing_defaults_are_the_practice_split(two_bank_fit):
    """Per bank: scale, background, calibration, instrument profile.  Shared:
    the structure (cell, coordinates, ADPs), extinction and the sample widths.
    Attfield (2004, p. 100): "an individual background and peak shape
    function, but the sample parameters are common"."""
    ref, _result = two_bank_fit
    sharing = ref.mtable.sharing
    for path in ("phases.0.scale", "instrument.background.c0",
                 "instrument.source.difc", "instrument.source.tzero",
                 "instrument.source.profile_tof.alpha1",
                 "instrument.source.profile_tof.sig1"):
        assert not sharing.is_shared(path), path
    for path in ("phases.0.cell.a", "phases.0.atoms.Si.biso",
                 "phases.0.extinction", "phases.0.lor_size",
                 "phases.0.gauss_strain"):
        assert sharing.is_shared(path), path


def test_a_profile_term_can_be_constrained_equal_across_banks():
    """The default keeps each bank's profile its own; a ``SharingMap``
    override makes a term one column across banks, as a moderator's α₁ and
    β₀ are constrained equal over the banks of an MgO TOF refinement (the
    practice the checks register lists as TOF-P168).  The negative arm is
    the default: one column per bank."""
    from rietx.params.multi import SharingMap

    paths = ["instrument.source.profile_tof.alpha1",
             "instrument.source.profile_tof.beta0"]
    banks = [started_bank(**BANK_90), started_bank(**BANK_150)]
    shared = MultiParameterTable(started_structure(), banks,
                                 sharing=SharingMap(shared=paths))
    shared.set_vary(paths, True)
    assert sorted(p for p in shared.free_paths if "profile_tof" in p) == paths
    own = MultiParameterTable(started_structure(), banks)
    own.set_vary(paths, True)
    assert sorted(p for p in own.free_paths if "profile_tof" in p) == sorted(
        f"pattern.{h}.{p}" for h in (0, 1) for p in paths)


def test_absorption_is_held_and_one_coefficient_across_banks():
    """Absorption is computed from composition and held (no refinable row on
    either bank), and it is one sample coefficient: µR per ångström is the
    same for two banks of one capillary, each applying it at its own angle."""
    banks = [bank(**BANK_90, capillary_radius_mm=3.0),
             bank(**BANK_150, capillary_radius_mm=3.0)]
    ref = rx.JointRefinement(silicon(), banks)
    for table in ref.mtable.tables:
        assert not any("mu_r" in e.path or "absorption" in e.path
                       for e in table.entries if e.vary or not e.locked)
    mus = [ins.geometry.mu_r for ins in ref.fitted_instruments]
    sources = set(ref._mu_r_source)
    assert len(sources) == 1, sources
    assert mus[0] == mus[1]


def test_a_bank_pattern_carries_microseconds_and_never_two_theta(two_bank_fit):
    """The T-1 fence at the one member that could break it on this path."""
    _ref, result = two_bank_fit
    for h in range(2):
        hist = result.patterns[h]
        assert hist.axis == "tof"
        assert hist.two_theta is None
        assert hist.tof is not None and len(hist.tof) == len(hist.y_obs)
        assert min(hist.tof) > 1000.0        # microseconds, not degrees
        view = result.for_pattern(h)
        assert view.axis == "tof" and view.two_theta is None
        assert view.tof == hist.tof
    assert result.axis == "tof"
    assert result.two_theta is None
    assert result.tof == result.patterns[0].tof


def test_the_ticks_of_a_bank_come_from_its_own_calibration(two_bank_fit):
    """Two banks of one cell put one reflection at two flight times."""
    _ref, result = two_bank_fit
    ticks = [sorted(result.patterns[h].ticks["Si"]) for h in range(2)]
    assert ticks[0] and ticks[1] and ticks[0] != ticks[1]
    for h, hist in enumerate(result.patterns):
        lo, hi = min(hist.tof), max(hist.tof)
        assert sum(lo <= t <= hi for t in ticks[h]) > 5, h
    assert max(ticks[1]) > max(ticks[0])      # the larger DIFC


def test_each_bank_reports_its_own_rwp_and_its_own_channel_width(two_bank_fit):
    """A pooled Rwp would hide a badly fitting bank, and the statements a bank
    owes (its channel width) are per pattern."""
    _ref, result = two_bank_fit
    rwps = [h.statistics.rwp for h in result.patterns]
    assert len(set(rwps)) == 2
    for hist in result.patterns:
        assert hist.statistics.chi2 < 1.3
        codes = {d.code for d in hist.diagnostics}
        assert "TOF_CHANNEL_WIDTH_APPLIED" in codes


def test_each_banks_view_plots_and_writes_its_cif(two_bank_fit, tmp_path):
    """#1985 on the joint path.  A joint fit has no reflection table and no
    ``write_cif`` for any kind of pattern, so what a bank of one has after the
    fit is its view: ``for_pattern(h)`` draws on its own flight times with no
    ``x_axis``, and its refinement CIF names neutrons.  Both read the single
    fit's code, which took 2θ and X-rays for granted."""
    import gemmi

    from rietx.io.exporters import write_refinement_cif

    ref, result = two_bank_fit
    for h in range(2):
        view = result.for_pattern(h)
        ax = view.plot().get_axes()[0]
        assert "flight" in ax.get_xlabel()
        write_refinement_cif(view, ref.fitted_structures[h],
                             ref.fitted_instruments[h], tmp_path / f"{h}.cif")
        block = gemmi.cif.read(str(tmp_path / f"{h}.cif"))[0]
        assert block.find_value("_diffrn_radiation_probe") == "neutron"
        assert all(gemmi.cif.as_string(v).startswith("Sears")
                   for v in block.find_loop("_atom_type_scat_source"))
    with pytest.raises(ValueError, match=r"for_pattern\(h\)"):
        result.plot()


def test_a_joint_fit_report_builds_per_bank(two_bank_fit):
    ref, _result = two_bank_fit
    for h in range(2):
        report = ref.report(h)
        assert report is not None


# ----------------------------------------------------------------------
# 2. negative controls
# ----------------------------------------------------------------------
def test_a_crossed_pair_is_refused_naming_its_pattern(patterns):
    banks = [started_bank(**BANK_90), started_bank(**BANK_150)]
    ref = rx.JointRefinement(started_structure(), banks)
    with pytest.raises(ValueError) as exc:
        ref.fit([patterns[0], patterns[2]])          # a 2θ scan on a bank
    message = str(exc.value)
    assert message.startswith("JointRefinement.fit(), pattern 1 of 2")
    assert "neutron_tof bank" in message

    mixed = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), cw_instrument()])
    with pytest.raises(ValueError) as exc:
        mixed.fit([patterns[0], patterns[1]])        # a bank on a CW source
    message = str(exc.value)
    assert message.startswith("JointRefinement.fit(), pattern 1 of 2")
    assert "time of flight in microseconds" in message


def test_a_bank_with_no_esd_column_is_refused_in_a_joint_fit(patterns):
    """Unit inter-bank weights make σ the balance between banks, so a bank
    without one is refused by name, unless the caller states the weights."""
    bare = tof_pattern(bank(**BANK_150), GRID_150, seed=2, sigma=False)
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    with pytest.raises(ValueError, match=r"pattern 1 is a time-of-flight bank "
                                         r"with no esd column"):
        ref.fit([patterns[0], bare], plan=joint_plan(), telemetry=False)
    # stating the balance is accepted, and recorded
    result = ref.fit([patterns[0], bare], plan=joint_plan(), weights=[1.0, 1.0],
                     telemetry=False)
    assert result.provenance.notes["pattern_weights"]


def test_a_declined_profile_is_refused_naming_its_pattern(patterns):
    """An all-zero ``ProfileTOF`` has no peak shape: the compiler's refusal,
    reached through the joint path with the pattern's address."""
    flat = rx.Instrument.tof_neutron_bank(
        difc=BANK_150["difc"], tzero=BANK_150["tzero"],
        two_theta_bank_deg=BANK_150["two_theta"], profile=ProfileTOF())
    flat.background = BackgroundChebyshev(
        coefficients=[P(value=0.0) for _ in range(4)])
    ref = rx.JointRefinement(started_structure(),
                                      [started_bank(**BANK_90), flat])
    with pytest.raises(ValueError) as exc:
        ref.fit(patterns[:2], plan=joint_plan(), telemetry=False)
    message = str(exc.value)
    assert message.startswith("JointRefinement.fit(), pattern 1 of 2")
    assert "compile_tof_model" in message
    assert str(exc.value.__cause__) in message


def test_le_bail_and_pawley_are_still_refused(patterns):
    """Le Bail by the joint fit's own door (WP-2104: no seam for its
    partition); Pawley, which a joint fit over 2θ scans now runs, by the
    flight-time compiler, which states that refusal once, the pattern's
    address added."""
    ref = rx.JointRefinement(
        started_structure(),
        [started_bank(**BANK_90), started_bank(**BANK_150)])
    with pytest.raises(NotImplementedError, match="Le Bail's partition"):
        ref.fit(patterns[:2], mode="lebail")
    with pytest.raises(ValueError, match=r"pattern 0 of 2: compile_tof_model\(\): "
                                         r"mode='pawley' is not implemented"):
        ref.fit(patterns[:2], mode="pawley", plan="mccusker_default", telemetry=False)


def test_a_joint_fit_over_banks_is_a_legitimate_object():
    """The class no longer refuses a ``neutron_tof`` instrument at
    construction, and each bank registers its own calibration and profile."""
    ref = rx.JointRefinement(
        silicon(), [bank(**BANK_90), bank(**BANK_150)])
    assert [i.source.kind for i in ref.fitted_instruments] == \
        ["neutron_tof", "neutron_tof"]
    paths = {e.path for e in ref.mtable.tables[0].entries}
    assert "instrument.source.difc" in paths
    assert "instrument.source.profile_tof.sig1" in paths
    # and a bank list declares no wavelength scaling of the size column
    assert all(not s for s in ref.mtable.value_scales)


# ----------------------------------------------------------------------
# 3. the constant-wavelength path, unmoved
# ----------------------------------------------------------------------
def test_a_constant_wavelength_joint_fit_compiles_the_same_objects():
    """A 2θ-only joint refinement reaches exactly the objects it did before the
    routing: the same compiler, class and grid."""
    from rietx.model.forward import CompiledModel, compile_model
    from rietx.refine import _compile_for

    data = [cw_pattern(cw_instrument(1.0), seed=31, lo=20.0, hi=60.0, step=0.1),
            cw_pattern(cw_instrument(2.0), seed=32, lo=20.0, hi=60.0, step=0.1)]
    mtable = MultiParameterTable(started_structure(),
                                 [cw_instrument(1.0), cw_instrument(2.0)])
    mtable.apply_to_models()
    for s, i, d in zip(mtable.structures, mtable.instruments, data, strict=True):
        routed = _compile_for(s, i, d)
        direct = compile_model(s, i, d)
        assert isinstance(routed, CompiledModel)
        assert routed.axis == "two_theta"
        assert np.array_equal(routed.tt, direct.tt)


# ----------------------------------------------------------------------
# 4. the reference bank (T-5b): at most N − 1 DIFCs free beside a free cell
# ----------------------------------------------------------------------
#: A sample-position offset on the 90° bank: its peaks sit where a DIFC 1.5e-3
#: smaller puts them, which the file's DIFC (the fit's start) does not know.
#: The HRPD furnace run measured −1.65e-3 on its 90° bank.
POSITION_OFFSET = -1.5e-3


def _offset_patterns() -> list[PatternData]:
    gen90 = dict(BANK_90)
    gen90["difc"] = BANK_90["difc"] * (1.0 + POSITION_OFFSET)
    return [tof_pattern(bank(**gen90), GRID_90, seed=1),
            tof_pattern(bank(**BANK_150), GRID_150, seed=2)]


def _position_plan(extra: list[str]) -> rx.RefinementPlan:
    return rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("calibration", ["instrument.source.tzero"]),
        rx.Stage("cell", ["phases.*.cell.a", *extra]),
        rx.Stage("displacement", ["phases.*.atoms.*.biso"]),
    ])


@pytest.fixture(scope="module")
def offset_patterns() -> list[PatternData]:
    return _offset_patterns()


def test_every_bank_difc_free_beside_a_free_cell_is_refused_by_name(offset_patterns):
    """The positive arm of the N − 1 rule: TOF = DIFC·d, so every DIFC free
    with the shared cell is an exactly flat direction, refused naming the
    count and the bank to hold (the highest-angle one)."""
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\..*Hold "
                                         r"pattern\.1\.instrument\.source\.difc"):
        ref.fit(offset_patterns, plan=_position_plan(["instrument.source.difc"]),
                telemetry=False)


def test_every_difc_free_against_a_held_cell_is_a_calibration_and_allowed(
        offset_patterns):
    """The negative arm: with the cell held (a certified standard), every
    bank's DIFC is measurable, as the single-bank calibration is."""
    s = silicon()
    s.phases[0].scale.value = SCALE_START
    ref = rx.JointRefinement(
        s, [started_bank(**BANK_90), started_bank(**BANK_150)])
    plan = rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("calibration", ["instrument.source.tzero",
                                 "instrument.source.difc"])])
    result = ref.fit(offset_patterns, plan=plan, telemetry=False)
    d0 = result.parameter("pattern.0.instrument.source.difc")
    assert d0.value / BANK_90["difc"] - 1.0 == pytest.approx(POSITION_OFFSET,
                                                             abs=5e-5)


@pytest.mark.parametrize("metric", ["phases.0.cell.a", "phases.0.parent_cell.a"])
def test_a_free_parent_cell_beside_every_difc_free_is_refused_as_a_free_cell_is(metric):
    """A subgroup phase's d scale moves with its parent cell, and the rule
    counts a free parent cell as a free cell.  Its early return asked for a
    ``.cell.`` length only, so a free parent cell beside every DIFC free
    skipped the refusal and the flat direction reached the solver.  With one
    DIFC held the same free set is a measurement and passes."""
    from rietx.params.multi import DIFC_PATH, check_calibration_freedom

    mtable = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)]).mtable
    difcs = [f"pattern.{h}.{DIFC_PATH}" for h in (0, 1)]
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\."):
        check_calibration_freedom(mtable, [metric, *difcs])
    check_calibration_freedom(mtable, [metric, difcs[0]])


def test_one_held_reference_bank_recovers_the_offset_and_the_cell(offset_patterns):
    """N − 1 free: the 150° bank's DIFC held, the 90° bank's free.  The offset
    comes back as that bank's DIFC and the shared cell at the generating one,
    where holding both splits the offset into the cell."""
    held = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)]
    ).fit(offset_patterns, plan=_position_plan([]), telemetry=False)
    a_held = held.parameter("phases.0.cell.a")
    assert abs(a_held.value / A_GEN - 1.0) > 2e-4      # the offset leaks in
    freed = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)]
    ).fit(offset_patterns, plan=_position_plan(["pattern.0.instrument.source.difc"]),
          telemetry=False)
    a = freed.parameter("phases.0.cell.a")
    assert abs(a.value - A_GEN) < 3.0 * a.stderr
    d0 = freed.parameter("pattern.0.instrument.source.difc")
    assert d0.value / BANK_90["difc"] - 1.0 == pytest.approx(POSITION_OFFSET,
                                                             abs=2e-5)
    assert all(h.statistics.chi2 < 1.3 for h in freed.patterns)


# ----------------------------------------------------------------------
# 4a. a DIFC or a cell moved only through a tie is not held (#2018, round 1)
# ----------------------------------------------------------------------
# Interpretation table, written before the arms ran:
#
# | arm      | the fit                                         | expected                    | a miss would mean                          |
# |----------|-------------------------------------------------|-----------------------------|--------------------------------------------|
# | negative | bank 1's DIFC tied to a free variable, bank 0's | refused: 2 of 2 DIFCs free  | a DIFC moved through a tie reads as held   |
# |          | DIFC free, the cell free                        | beside a free cell          | and pins a scale that is moving            |
# | negative | the cell tied to a free variable, both DIFCs    | refused, the same           | a cell moved through a tie is no free cell |
# |          | free                                            |                             | to the rule                                |
# | positive | bank 1's DIFC tied to a free variable, bank 0's | admitted; bank 0 is the     | the reference is picked off the free       |
# |          | held, the cell free                             | reference and the 150° bank | columns, and the moving bank is "held"     |
# |          |                                                 | is named as free            |                                            |
_DIFC = "instrument.source.difc"


def _banks_with_difc_through_a_tie() -> rx.JointRefinement:
    """Bank 1's DIFC is its start times one free variable ``g``: the DIFC is
    no free column, and it moves."""
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    ref.add_variable("g", 1.0)
    ref.tie(f"pattern.1.{_DIFC}", "vars.g", scale=BANK_150["difc"])
    return ref


def test_a_difc_moved_only_through_a_tie_counts_as_free_beside_a_free_cell():
    """Both DIFCs move beside the free cell (bank 0's as a column, bank 1's
    through its tie to ``vars.g``): one product, a flat direction, refused as
    two free DIFCs are.  ``free_paths`` names ``vars.g`` and bank 0's DIFC
    only, so the rule read bank 1's DIFC as held, pinned the scale with it and
    let the fit through."""
    mtable = _banks_with_difc_through_a_tie().mtable
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\."):
        mtable.set_vary(["phases.0.cell.a", f"pattern.0.{_DIFC}",
                         f"pattern.1.{_DIFC}"], True)


def test_the_refusal_for_a_tied_difc_reaches_fit_before_any_stage(offset_patterns):
    ref = _banks_with_difc_through_a_tie()
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\."):
        ref.fit(offset_patterns,
                plan=_position_plan([_DIFC]), telemetry=False)


def test_a_cell_moved_only_through_a_tie_counts_as_a_free_cell():
    """The cell length is tied to a free variable, so it is no column and it
    moves; with both DIFCs free the product is flat as it is for a free cell."""
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    ref.add_variable("h", 1.0)
    ref.tie("phases.0.cell.a", "vars.h", scale=A_GEN)
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\."):
        ref.mtable.set_vary(["phases.0.cell.a", f"pattern.0.{_DIFC}",
                             f"pattern.1.{_DIFC}"], True)


def _two_phases_one_in_each_bank(tie_through_variable: bool):
    """Phase 0 only in bank 0, phase 1 (a copy) only in bank 1; their cells
    follow one free column.  Bank 0's DIFC held and bank 1's free is a valid
    fit: bank 0 measures the cell, so bank 1's DIFC is measurable against it."""
    def two(a, b):
        s = silicon()
        s.phases[0].scale.value = a
        second = s.phases[0].model_copy(deep=True)
        second.name = "Si_b"
        second.scale.value = b
        s.phases.append(second)
        return s

    ref = rx.JointRefinement(
        [two(1.0, 0.0), two(0.0, 1.0)],
        [started_bank(**BANK_90), started_bank(**BANK_150)])
    if tie_through_variable:
        ref.add_variable("h", 1.0)
        ref.tie("phases.0.cell.a", "vars.h", scale=A_GEN)
        ref.tie("phases.1.cell.a", "vars.h", scale=A_GEN)
        free = ["vars.h"]
    else:
        ref.tie("phases.1.cell.a", "phases.0.cell.a")
        free = ["phases.0.cell.a"]
    return ref, free


@pytest.mark.parametrize("through_variable", [False, True])
def test_two_phases_whose_cells_follow_one_column_are_one_cell(through_variable):
    """The second phase's cell moves only through its tie, and it follows the
    column that moves the first's: bank 0 (holding its DIFC) measures that
    cell, so bank 1's DIFC beside it is a measurement and is admitted, as it
    is on ``main``.  Counting the tied cell as a cell of its own, unlinked to
    the column it follows, refused this valid fit.  Negative arm: with bank 0's
    DIFC free as well the product is flat, and is refused."""
    ref, free = _two_phases_one_in_each_bank(through_variable)
    ref.mtable.set_vary([*free, f"pattern.1.{_DIFC}"], True)
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\."):
        ref.mtable.set_vary([f"pattern.0.{_DIFC}"], True)


def _cubic_cell_per_pattern_by_a(per_pattern: list[str]) -> rx.JointRefinement:
    return rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)],
        declare=rx.Declaration(per_pattern=per_pattern))


def test_a_cell_declared_per_pattern_by_its_a_alone_holds_the_other_patterns_scale():
    """``per_pattern=["phases.0.cell.a"]`` leaves ``b`` and ``c`` as rows tied to
    ``a``, per pattern because their source is (:func:`row_shared`), though no
    glob names them.  Only pattern 0's cell is free here, so pattern 1's
    cell is held and its DIFC is measurable against it (the cell is not free
    in pattern 1): admitted, as on ``main``.  Read bare, ``b`` and ``c`` moved
    in every pattern and the fit was refused (yue-here #2520, round 1).
    Controls: pattern 0's own DIFC free beside its own free cell is still
    refused, and the same fit with the whole cell per pattern is admitted."""
    ref = _cubic_cell_per_pattern_by_a(["phases.0.cell.a"])
    ref.mtable.set_vary(["pattern.0.phases.0.cell.a", f"pattern.1.{_DIFC}"], True)
    moving = ref.mtable.moving_paths
    assert "pattern.0.phases.0.cell.b" in moving
    assert not any(p in moving for p in ("phases.0.cell.b", "pattern.1.phases.0.cell.b"))
    with pytest.raises(ValueError, match=r"cannot vary while the cell is per-pattern"):
        ref.mtable.set_vary([f"pattern.0.{_DIFC}"], True)

    whole = _cubic_cell_per_pattern_by_a(["phases.*.cell.*"])
    whole.mtable.set_vary(["pattern.0.phases.0.cell.a", f"pattern.1.{_DIFC}"], True)


def test_the_reference_bank_is_the_one_whose_difc_nothing_moves():
    """Bank 0's DIFC is held and bank 1's moves through its tie, beside a free
    cell: the 90° bank is the reference, so the highest-angle bank is free
    and ``BANK_REFERENCE_NOT_HIGHEST_ANGLE`` says so.  Read off the free
    columns, bank 1 was the reference and the warning was silent.  Positive
    arm: with bank 1's DIFC held and bank 0's free it is the reference and
    nothing is raised."""
    from types import SimpleNamespace

    from rietx.report.tof_banks import reference_bank, reference_not_highest

    models = [SimpleNamespace(axis="tof"), SimpleNamespace(axis="tof")]
    mtable = _banks_with_difc_through_a_tie().mtable
    mtable.set_vary(["phases.0.cell.a", f"pattern.1.{_DIFC}"], True)
    assert f"pattern.1.{_DIFC}" not in mtable.free_paths
    assert f"pattern.1.{_DIFC}" in mtable.moving_paths
    assert reference_bank(models, mtable) == 0
    (warn,) = reference_not_highest(models, mtable)
    assert warn.where == [f"pattern.1.{_DIFC}"]

    plain = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)]).mtable
    plain.set_vary(["phases.0.cell.a", f"pattern.0.{_DIFC}"], True)
    assert reference_bank(models, plain) == 1
    assert reference_not_highest(models, plain) == []


# ----------------------------------------------------------------------
# 4b. a held-cell standard anchors its bank (the standard-plus-sample joint fit)
# ----------------------------------------------------------------------
# Interpretation table, written before the arms ran:
#
# | arm      | the fit                                       | expected        | a miss would mean                    |
# |----------|-----------------------------------------------|-----------------|--------------------------------------|
# | positive | Si cell held + CeO2 cell free + one DIFC      | admitted; the   | the rule still refuses a standard    |
# |          | shared by the Si and CeO2 runs, free          | planted DIFC    | beside a sample, or the pair cannot  |
# |          |                                               | back within 3σ  | carry a calibration                  |
# | negative | the same with the Si cell freed               | refused, naming | the rule lost its teeth: the shared  |
# |          |                                               | the count       | DIFC and both cells are one product  |
# | apart    | per-run DIFCs; Si (held) only in run 0, CeO2  | refused, naming | the standard's pin leaked to a bank  |
# |          | (free) only in run 1                          | pattern.1's DIFC   | that shares no phase with it         |
#
#: CeO2's generating cell, near ceria's, compared against nothing here.
A_CEO2 = 5.4111

#: Both runs are on one bank (the 90° one), which put every peak where a DIFC
#: 1.5e-3 smaller than the file's does; the fit starts from the file's.
DIFC_PLANTED = BANK_90["difc"] * (1.0 + POSITION_OFFSET)


def ceria(a: float = A_CEO2) -> Phase:
    """CeO2, Fm-3m: Ce on 4a, O on 8c, no free coordinate."""
    return Phase(
        name="CeO2", space_group="F m -3 m",
        cell=Cell(a=P(value=a), b=P(value=a), c=P(value=a),
                  alpha=P(value=90.0), beta=P(value=90.0),
                  gamma=P(value=90.0)),
        scale=P(value=1.0, min=0.0),
        atoms=[Atom(label="Ce", species="Ce", x=P(value=0.0), y=P(value=0.0),
                    z=P(value=0.0), biso=P(value=0.4, min=0.0, max=5.0)),
               Atom(label="O", species="O", x=P(value=0.25), y=P(value=0.25),
                    z=P(value=0.25), biso=P(value=0.6, min=0.0, max=5.0))])


def _standard_and_sample(si_scale: float, ceo2_scale: float, *,
                         ceo2_a: float = A_CEO2) -> Structure:
    """Both phases in one run's structure; the absent one's scale is zero."""
    si = silicon().phases[0]
    si.scale.value = si_scale
    ce = ceria(ceo2_a)
    ce.scale.value = ceo2_scale
    return Structure(phases=[si, ce])


def _run(structure: Structure, *, seed: int) -> PatternData:
    """One run on the 90° bank at the planted DIFC, from ``structure``."""
    from rietx.model.forward_tof import compile_tof_model

    lo, hi, step = GRID_90
    x = np.arange(lo, hi + 0.5 * step, step)
    blank = PatternData(tof=x.tolist(), intensity=[1.0] * len(x),
                        intensity_basis="counts")
    gen = bank(**dict(BANK_90, difc=DIFC_PLANTED))
    gen.background.coefficients[0].value = 40.0
    y = _poisson_from(compile_tof_model(structure, gen, blank), structure, gen, seed)
    return PatternData(tof=x.tolist(), intensity=y.tolist(),
                       sigma=np.sqrt(np.maximum(y, 1.0)).tolist(),
                       intensity_basis="counts")


@pytest.fixture(scope="module")
def standard_and_sample_runs() -> list[PatternData]:
    return [_run(_standard_and_sample(12.0, 0.0), seed=11),
            _run(_standard_and_sample(0.0, 6.0), seed=12)]


def _anchor_refinement(*, shared_difc: bool = True) -> rx.JointRefinement:
    from rietx.params.multi import DIFC_PATH

    starts = [_standard_and_sample(SCALE_START, 0.0, ceo2_a=A_CEO2 * 1.002),
              _standard_and_sample(0.0, SCALE_START, ceo2_a=A_CEO2 * 1.002)]
    return rx.JointRefinement(
        starts, [bank(**BANK_90), bank(**BANK_90)],
        declare=rx.Declaration(shared=[DIFC_PATH]) if shared_difc else None)


def _anchor_plan(*, si_cell_free: bool = False,
                 difc: str = "instrument.source.difc") -> rx.RefinementPlan:
    cells = ["phases.1.cell.a"] + (["phases.0.cell.a"] if si_cell_free else [])
    return rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["pattern.0.phases.0.scale", "pattern.1.phases.1.scale",
                               "instrument.background.c*"]),
        rx.Stage("calibration", [difc]),
        rx.Stage("cell", [*cells, difc]),
    ])


def test_a_held_standard_cell_anchors_a_shared_difc_beside_a_free_sample_cell(
        standard_and_sample_runs):
    """Positive arm: the Si cell held pins the d scale of the bank it is seen
    on, so the DIFC that Si and CeO2 share is a calibration, and the CeO2 cell
    beside it a measurement.  Before the anchor, this was refused."""
    result = _anchor_refinement().fit(standard_and_sample_runs, plan=_anchor_plan(),
                                      telemetry=False)
    difc = result.parameter("instrument.source.difc")
    assert abs(difc.value - DIFC_PLANTED) < 3.0 * difc.stderr
    assert difc.value / BANK_90["difc"] - 1.0 == pytest.approx(POSITION_OFFSET,
                                                               abs=5e-5)
    a = result.parameter("phases.1.cell.a")
    assert abs(a.value - A_CEO2) < 3.0 * a.stderr


def test_the_same_pair_with_the_standard_cell_free_is_refused_by_name(
        standard_and_sample_runs):
    """Negative arm: free the Si cell too and nothing in the fit knows a d
    spacing, so the shared DIFC and both cells are one product."""
    with pytest.raises(ValueError, match=r"2 of 2 bank DIFCs are free beside a "
                                         r"free cell; hold one\..*held cell"):
        _anchor_refinement().fit(standard_and_sample_runs,
                                 plan=_anchor_plan(si_cell_free=True),
                                 telemetry=False)


def test_a_standard_pins_only_the_banks_it_shares_a_phase_with(
        standard_and_sample_runs):
    """Per-run DIFCs, Si only in run 0 and CeO2 only in run 1: run 0's DIFC is
    a calibration, but run 1's DIFC and the CeO2 cell are one product that no
    held cell reaches, so that DIFC alone is refused."""
    with pytest.raises(ValueError, match=r"pattern\.1\.instrument\.source\.difc is "
                                         r"free beside the free cell of CeO2"):
        _anchor_refinement(shared_difc=False).fit(
            standard_and_sample_runs,
            plan=_anchor_plan(difc="instrument.source.difc"), telemetry=False)


def test_a_two_phase_joint_fit_returns_each_banks_weight_fractions():
    """#2073 on the joint path.  Each bank's result is built by the single
    fit's ``_quantify_phases``, so a mixture on two banks raised there as it
    did on one.  Each bank keeps its own scales, and both see one specimen, so
    each bank's fractions are the generating ones.  Both phases are Si with
    Z·M equal: W₀ = S₀V₀/(S₀V₀ + S₁V₁)."""
    from rietx.model.forward_tof import compile_tof_model

    a_b = 5.6

    def mixture(s0: float, s1: float) -> Structure:
        st = silicon()
        st.phases.append(silicon(a_b).phases[0].model_copy(update={"name": "Si-b"}))
        st.phases[0].scale.value, st.phases[1].scale.value = s0, s1
        return st

    data = []
    for seed, (gen, grid, k) in enumerate(((BANK_90, GRID_90, 1.0),
                                           (BANK_150, GRID_150, 0.5)), start=21):
        lo, hi, step = grid
        x = np.arange(lo, hi + 0.5 * step, step)
        blank = PatternData(tof=x.tolist(), intensity=[1.0] * len(x),
                            intensity_basis="counts")
        ins = bank(**gen)
        ins.background.coefficients[0].value = 40.0
        # the banks' absolute scales differ and the ratio of the phases does not
        truth = mixture(12.0 * k, 6.0 * k)
        y = _poisson_from(compile_tof_model(truth, ins, blank), truth, ins, seed)
        data.append(PatternData(tof=x.tolist(), intensity=y.tolist(),
                                sigma=np.sqrt(np.maximum(y, 1.0)).tolist(),
                                intensity_basis="counts"))
    result = rx.JointRefinement(
        mixture(8.0, 8.0), [bank(**BANK_90), bank(**BANK_150)]).fit(
            data, plan=rx.RefinementPlan(stages=[rx.Stage(
                "scale_bkg", ["phases.*.scale", "instrument.background.c*"])]),
            telemetry=False)
    s0v0, s1v1 = 2.0 * A_GEN ** 3, a_b ** 3
    for h, pattern in enumerate(result.patterns):
        assert pattern.axis == "tof" and pattern.qpa is not None, h
        assert [p.weight_fraction for p in pattern.qpa.phases] == pytest.approx(
            [s0v0 / (s0v0 + s1v1), s1v1 / (s0v0 + s1v1)], abs=5e-3), h


# ----------------------------------------------------------------------
# 5. what the joint fit says about its banks (report.tof_banks)
# ----------------------------------------------------------------------
def _codes(result) -> dict[str, list]:
    out: dict[str, list] = {}
    for d in result.diagnostics:
        out.setdefault(d.code, []).append(d)
    return out


def test_the_weight_shares_name_each_bank_and_each_shared_column(two_bank_fit):
    _ref, result = two_bank_fit
    (shares,) = _codes(result)["BANK_WEIGHT_SHARES"]
    assert shares.level == "info"
    for word in ("points", "χ²", "Bragg weight", "cell",
                 "ADPs"):
        assert word in shares.message


def test_an_offset_bank_with_both_difcs_held_raises_the_misfit_warning(offset_patterns):
    """Both DIFCs held over a 90° bank offset by −1.5e-3: the joint fit's own
    diagnostics carry the misfit warning, so the code is raised from the fit
    and not only from the stubs below."""
    result = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)]
    ).fit(offset_patterns, plan=_position_plan([]), telemetry=False)
    assert "BANK_MISFIT_ABOVE_OTHERS" in _codes(result)


def test_leave_one_out_is_opt_in_and_names_the_compromise(offset_patterns):
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    plain = ref.fit(offset_patterns, plan=_position_plan([]), telemetry=False)
    assert "BANK_LEAVE_ONE_OUT" not in _codes(plain)
    result = ref.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
                     leave_one_out=True)
    rows = _codes(result)["BANK_LEAVE_ONE_OUT"]
    assert [d.where for d in rows] == [["pattern.0"], ["pattern.1"]]
    # each bank alone reads a different cell, so dropping either moves it by
    # many joint esds
    assert all(d.value > 10.0 for d in rows)
    assert all(re.search(r"refit converged, \d+ evaluations, cap 40 evaluations",
                         d.message) for d in rows)


def test_leave_one_out_frees_the_answers_free_set_whatever_is_set_to_refine(
        offset_patterns):
    """WP-2341: the refit is a trial on copies.  A row set to refine that the
    answer held is freed by no stage of the refit, which a caller's own fit
    refuses; the trial runs, and the caller's settings stay as they were."""
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    plan = _position_plan([])
    ref.fit(offset_patterns, plan=plan, telemetry=False)
    ref.mtable.write_settings(["phases.0.atoms.Si.occ"], True)
    before = [t.paths_with_setting(True) for t in ref.mtable.tables]
    assert any(before)
    rows = ref._leave_one_out(offset_patterns, [None, None], [1.0, 1.0], None, None,
                              plan)
    assert len(rows) == 2 and not [d.message for d in rows if "did not run" in d.message]
    assert [t.paths_with_setting(True) for t in ref.mtable.tables] == before


def test_a_capped_leave_one_out_refit_settles_nothing(offset_patterns, monkeypatch):
    """A refit stopped at its cap has not reached the answer without the
    pattern, so its shift follows where it stopped and names nothing: the row
    carries no value and says it settled nothing (#2018 round 2).  The cap is
    forced: every leave-one-out refit comes back ``max_iter`` whatever the
    solver would have done, since where a solver stops moves with the
    platform's libm (``tests/CLAUDE.md``) and the decision under test is what
    the row does with a capped refit.  Positive arm: the test above reads the
    unforced refits, which converge inside the cap and carry a value."""
    from rietx.report import tof_banks

    real = rx.JointRefinement.fit
    forced, caps = [], []

    def capped(self, data, *args, **kwargs):
        result = real(self, data, *args, **kwargs)
        plan = kwargs.get("plan")
        if plan is not None and [st.name for st in plan.stages] == ["leave_one_out"]:
            result.status = "max_iter"
            forced.append(len(data))
            caps.append(plan.stages[0].max_iter)
        return result

    monkeypatch.setattr(rx.JointRefinement, "fit", capped)
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    result = ref.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
                     leave_one_out=True)
    assert forced == [1, 1], forced
    rows = _codes(result)["BANK_LEAVE_ONE_OUT"]
    assert [d.where for d in rows] == [["pattern.0"], ["pattern.1"]]
    refit_cap = tof_banks.refit_cap

    # the cap reaches the refit's stage, as built, whatever the solver does
    assert set(caps) == {tof_banks.LEAVE_ONE_OUT_MAX_ITER}, caps
    for d in rows:
        n = int(d.where[0].split(".")[1])
        assert d.value is None, d
        assert f"Without pattern {n} the refit settled nothing" in d.message
        assert "refit max_iter, " in d.message
        assert f"cap {refit_cap()} evaluations" in d.message
        assert "names the pattern" not in d.message


def test_leave_one_out_streams_its_refits_and_stops_on_cancel(offset_patterns):
    """#2018 round 2, finding 4: each
    leave-one-out refit reaches ``events`` stamped ``refit="leave_one_out"``
    and ``left_out``, one capped stage each, and ``cancel`` stops it and every
    refit after it, the answer kept and each row saying so."""
    from rietx.optimize.cancel import CancelToken

    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])
    events: list[dict] = []
    ref.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
            events=events.append, leave_one_out=True)
    loo = [e for e in events if e["data"].get("refit") == "leave_one_out"]
    assert [e["data"]["left_out"] for e in loo if e["kind"] == "fit_start"] == [0, 1]
    assert [e["data"]["left_out"] for e in loo if e["kind"] == "fit_end"] == [0, 1]
    assert [e["data"]["stage"] for e in loo if e["kind"] == "stage_start"] == [
        "leave_one_out", "leave_one_out"]
    # the run's own fit_end is the last event, unstamped
    assert events[-1]["kind"] == "fit_end" and "refit" not in events[-1]["data"]

    token = CancelToken()

    def on_event(event):
        if event["kind"] == "fit_start" and event["data"].get("refit"):
            token.cancel()

    result = ref.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
                     events=on_event, cancel=token, leave_one_out=True)
    assert token.is_set()
    assert result.parameter("phases.0.cell.a").value > 0.0
    rows = _codes(result)["BANK_LEAVE_ONE_OUT"]
    assert [d.message for d in rows] == [
        f"Without pattern {h} the refit was cancelled: no shift read." for h in (0, 1)]


def test_the_refits_take_a_shared_size_beside_a_scan(patterns):
    """A bank + scan list with a non-zero shared size: each pattern's copy
    holds it in its own unit, so a refit built from the copies as they stand
    scaled it twice and was refused as starts that disagree.  Built from the
    copies put back into the column, every leave-one-out row reads a shift
    (on ``a8604b3`` and on the merge before this fix, "did not run")."""
    start = started_structure()
    start.phases[0].lor_size.value = 1e-3
    start.phases[0].lor_size.unit = "1/A"
    result = rx.JointRefinement(
        start, [started_bank(**BANK_90), started_bank(**BANK_150), cw_instrument()]
    ).fit(patterns, plan=joint_plan(cw=True), telemetry=False, leave_one_out=True)
    rows = _codes(result)["BANK_LEAVE_ONE_OUT"]
    assert len(rows) == 3
    assert not [d.message for d in rows if "did not run" in d.message]
    assert all(d.value is not None and np.isfinite(d.value) for d in rows)


def test_column_starts_rebuild_the_joint_table_it_came_from():
    """``joint._column_starts`` over every pattern, in either list order,
    gives starts whose joint table holds the copies it was read from: what
    the leave-one-out refits are built from."""
    from rietx.joint import JointRefinement, _column_starts

    for order in ((0, 1), (1, 0)):
        start = silicon()
        start.phases[0].lor_size.value = 1e-3
        start.phases[0].lor_size.unit = "1/A"
        ins = [bank(**BANK_90), cw_instrument()]
        ins = [ins[i] for i in order]
        mt = JointRefinement(start, ins).mtable
        again = JointRefinement(_column_starts(mt, [0, 1]), ins).mtable
        assert [s.phases[0].lor_size.value for s in again.structures] == pytest.approx(
            [s.phases[0].lor_size.value for s in mt.structures], rel=1e-12)


def test_the_fisher_shares_slice_the_data_rows_of_a_stack_with_penalty_rows(
        offset_patterns):
    """A joint Jacobian that keeps a P-spline background's penalty rows is
    every pattern's data rows, then those rows below them (``model/rows.py``).
    The shares slice the data rows by that layout and still come out; sliced
    by channel count against ``J.shape[0] == sum(n_points)`` they dropped out
    without a word."""
    from rietx.model import rows as row_layout
    from rietx.model.forward_tof import compile_tof_model
    from rietx.report import tof_banks
    from rietx.schemas.instrument import BackgroundPSpline

    structure = started_structure()
    structure.phases[0].cell.a.vary = True
    banks = []
    for grid, gen in ((GRID_90, BANK_90), (GRID_150, BANK_150)):
        ins = started_bank(**gen)
        ins.background = BackgroundPSpline.for_range(
            grid[0], grid[1], knot_step_deg=6000.0)
        banks.append(ins)
    mtable = MultiParameterTable(structure, banks)
    models = [compile_tof_model(structure, ins, d)
              for ins, d in zip(banks, offset_patterns, strict=True)]
    n_data = sum(m.n_points for m in models)
    n_rows = sum(row_layout.n_rows(m) for m in models)
    assert n_rows > n_data and mtable.n_shared
    rng = np.random.default_rng(3)
    jac = rng.normal(size=(n_rows, len(mtable.free_paths)))
    ycalc = [np.asarray(m.y_obs, dtype=float) for m in models]
    (shares,) = tof_banks.weight_shares(
        models, mtable, ycalc, [0.0 * y for y in ycalc], jac, [1.0, 1.0])
    assert "cell " in shares.message
    # and a Jacobian short of the data rows is said, not dropped
    (short,) = tof_banks.weight_shares(
        models, mtable, ycalc, [0.0 * y for y in ycalc], jac[:n_data - 1], [1.0, 1.0])
    assert "Fisher shares not computed" in short.message


def test_a_bank_result_restarts_and_its_range_is_read_in_microseconds(
        two_bank_fit, patterns):
    """``refit(result=)`` on a result holding banks: a bank's result carries
    ``tof`` and no ``two_theta``, and the restart's shape check read
    ``len(hist.two_theta)``, a ``TypeError``.  It reads the abscissa the
    result has.  A result fitted over part of a bank is still refused without
    its limits, the range printed in µs, and restarts with them."""
    def fresh():
        return rx.JointRefinement(
            started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])

    _ref, result = two_bank_fit
    again = fresh().refit(patterns[:2], result=result, telemetry=False)
    assert again.status == "converged"
    assert again.parameter("phases.0.cell.a").value == pytest.approx(
        result.parameter("phases.0.cell.a").value, abs=1e-6)

    lo, hi, _step = GRID_90
    limits = [(lo, lo + 0.6 * (hi - lo)), None]
    part = fresh().fit(patterns[:2], plan=joint_plan(), telemetry=False,
                       tof_limits=limits)
    with pytest.raises(ValueError, match=r"fitted pattern 0 on \d+ channels, "
                                         r"8000-30200 µs, and this pattern has more"):
        fresh().refit(patterns[:2], result=part, telemetry=False)
    assert fresh().refit(patterns[:2], result=part, telemetry=False,
                         tof_limits=limits).status == "converged"


def test_leave_one_out_reads_no_shift_from_a_phase_the_refit_holds(
        standard_and_sample_runs):
    """A standard beside a sample: CeO2 is seen in run 1 only, so the refit
    without run 1 holds its cell and leaves that row out of its result.  The
    row says the path was held and reads the shifts it has; as built, the
    lookup raised ``KeyError('phases.1.cell.a')`` out of a finished fit.
    Without run 0 no standard pins the DIFC, and the row says the refit did
    not run."""
    result = _anchor_refinement().fit(standard_and_sample_runs, plan=_anchor_plan(),
                                      telemetry=False, leave_one_out=True)
    rows = {d.where[0]: d for d in _codes(result)["BANK_LEAVE_ONE_OUT"]}
    assert set(rows) == {"pattern.0", "pattern.1"}
    without_sample = rows["pattern.1"].message
    assert ("Held without pattern 1, so no shift is read: phases.1.cell.a."
            in without_sample)
    assert "instrument.source.difc" in without_sample.split("Held without")[0]
    assert "phases.1.cell.a" not in without_sample.split("Held without")[0]
    # Without run 0 the refit's only pattern is the caller's run 1, so the
    # refit's own advice ("Hold pattern.0.…difc") named the DIFC of the run
    # it had dropped (#2018 round 6, finding 3): the row quotes the reason
    # alone and says the caller's fit stands
    without_standard = rows["pattern.0"].message
    assert without_standard == (
        "Without pattern 0 the refit did not run, so no shift is read: 1 of 1 "
        "bank DIFCs are free beside a free cell. That refusal is the refit's "
        "alone; this fit's own answer stands.")
    assert "Hold " not in without_standard and "pattern.0." not in without_standard


def test_a_refit_refusal_is_quoted_in_the_callers_pattern_numbers():
    """The refusal comes from the shortened list, so every ``pattern N`` and
    ``pattern.N.`` it names is the refit's: mapped back through ``keep``, and
    cut to its first clause, the advice after it addressing a refit the
    caller does not run (#2018 round 6, finding 3)."""
    from rietx.joint import _refit_refusal_reason

    keep = [0, 2]  # pattern 1 dropped from three
    exc = ValueError(
        "pattern.1.instrument.source.difc is free beside the free cell of CeO2, "
        "and no held DIFC shares a phase with pattern 1: TOF = DIFC·d, so "
        "scaling it and that cell together leaves every position unchanged. "
        "Hold pattern.1.instrument.source.difc, hold the cell.")
    assert _refit_refusal_reason(exc, keep) == (
        "pattern.2.instrument.source.difc is free beside the free cell of CeO2, "
        "and no held DIFC shares a phase with pattern 2: TOF = DIFC·d, so "
        "scaling it and that cell together leaves every position unchanged")
    assert _refit_refusal_reason(
        ValueError("1 of 1 bank DIFCs are free beside a free cell; hold one. "
                   "Hold pattern.0.instrument.source.difc"), [1]) == (
        "1 of 1 bank DIFCs are free beside a free cell")


def test_leave_one_out_on_a_parametric_fit_is_refused_before_any_work(
        offset_patterns, monkeypatch):
    """Rule 4's new-API test: ``leave_one_out=True`` on a parametric joint fit
    cannot be honoured, so the call raises at entry, naming the argument and
    the fix, before one solve has run."""
    from rietx import joint
    from rietx.schemas.parametric import CoordinateTable, ParametricEquation

    def solved(*args, **kwargs):
        raise AssertionError("a stage ran before the refusal")

    monkeypatch.setattr(joint, "run_multi_least_squares", solved)
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)],
        coordinates=CoordinateTable(columns={"T": [300.0, 500.0]}, units={"T": "K"}),
        declare=rx.Declaration(parametric=[
            ParametricEquation(name="a", target="phases.0.cell.a",
                               basis="polynomial", terms=[[], ["T"]])]))
    with pytest.raises(NotImplementedError, match="leave_one_out=True.*parametric"
                       ".*leave_one_out=False"):
        ref.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
                leave_one_out=True)


def _no_solve(monkeypatch) -> None:
    from rietx import joint

    def solved(*args, **kwargs):
        raise AssertionError("a stage ran before the refusal")

    monkeypatch.setattr(joint, "run_multi_least_squares", solved)


def test_leave_one_out_with_pawley_is_refused_before_any_work(patterns, monkeypatch):
    """The refits are Rietveld refits from the answer's structure.  As built,
    a Pawley joint fit's refits ran as Rietveld without a word and their
    shifts were read against the Pawley answer; the call is refused at entry,
    naming the argument and the fix."""
    _no_solve(monkeypatch)
    scans = [cw_pattern(cw_instrument(), seed=3), cw_pattern(cw_instrument(), seed=4)]
    ref = rx.JointRefinement(started_structure(), [cw_instrument(), cw_instrument()])
    with pytest.raises(NotImplementedError, match=r"leave_one_out=True.*mode='pawley'"
                       r".*leave_one_out=False"):
        ref.fit(scans, plan=joint_plan(cw=True), telemetry=False, mode="pawley",
                leave_one_out=True)


def test_leave_one_out_with_a_tie_or_a_variable_is_refused_before_any_work(
        offset_patterns, monkeypatch):
    """The refits are built from the structures and the declaration, so a
    caller's tie or variable would be dropped: a tied row would stay put while
    its source moved.  Refused at entry, naming what is declared and the fix;
    without them the same call runs (the opt-in test above)."""
    _no_solve(monkeypatch)

    def fresh():
        return rx.JointRefinement(
            started_structure(), [started_bank(**BANK_90), started_bank(**BANK_150)])

    tied = fresh()
    tied.tie("pattern.0.instrument.source.profile_tof.beta1",
             "pattern.0.instrument.source.profile_tof.beta0")
    with pytest.raises(NotImplementedError, match=r"leave_one_out=True.*ties or "
                       r"variables.*profile_tof\.beta1.*leave_one_out=False"):
        tied.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
                 leave_one_out=True)

    with_var = fresh()
    with_var.add_variable("k", 1.0)
    with pytest.raises(NotImplementedError, match=r"leave_one_out=True.*ties or "
                       r"variables.*vars\.k.*leave_one_out=False"):
        with_var.fit(offset_patterns, plan=_position_plan([]), telemetry=False,
                     leave_one_out=True)


def test_leave_one_out_with_one_pattern_warns_and_writes_no_row(offset_patterns):
    ref = rx.JointRefinement(started_structure(), [started_bank(**BANK_90)])
    with pytest.warns(UserWarning, match="leave_one_out=True does nothing for one "
                      "pattern"):
        result = ref.fit(offset_patterns[:1], plan=_position_plan([]),
                         telemetry=False, leave_one_out=True)
    assert "BANK_LEAVE_ONE_OUT" not in _codes(result)


# ----------------------------------------------------------------------
# 6. a bank beside a constant-wavelength scan (T-5c)
# ----------------------------------------------------------------------
@pytest.fixture(scope="module")
def mixed_fit(patterns):
    """Two banks and a constant-wavelength pattern of the same structure."""
    ref = rx.JointRefinement(
        started_structure(),
        [started_bank(**BANK_90), started_bank(**BANK_150), cw_instrument()])
    return ref, ref.fit(patterns, plan=joint_plan(cw=True), telemetry=False)


def test_a_mixed_list_shares_the_cell_and_keeps_both_axes(mixed_fit):
    _ref, result = mixed_fit
    assert result.status == "converged"
    assert [h.axis for h in result.patterns] == ["tof", "tof", "two_theta"]
    a = result.parameter("phases.0.cell.a")
    assert abs(a.value - A_GEN) < 3.0 * a.stderr
    assert result.patterns[2].two_theta is not None
    assert result.patterns[2].tof is None


def test_each_pattern_of_a_mixed_fit_plots_on_its_own_axis(mixed_fit):
    """The view's own axis, not pattern 0's (#1985)."""
    _ref, result = mixed_fit[:2]
    for h, pattern in enumerate(result.patterns):
        label = result.for_pattern(h).plot().get_axes()[0].get_xlabel()
        assert ("flight" in label) == (pattern.axis == "tof"), (h, label)
        assert ("theta" in label) == (pattern.axis == "two_theta"), (h, label)


def test_the_shared_column_is_the_full_finite_difference_on_a_mixed_pair(mixed_fit):
    """The stacked Jacobian's shared cell column against a central difference
    of the stacked residual: the CW pattern's analytic rows and the banks'
    finite-difference rows meet in one column."""
    from rietx.optimize.least_squares import _multi_closures

    ref, _result = mixed_fit
    mt = ref.mtable
    mt.set_vary(["phases.*.cell.a", "phases.*.scale"], True)
    resid, jac, _n = _multi_closures(ref._models, mt)
    theta = np.asarray(mt.x0(), dtype=float)
    k = list(mt.free_paths).index("phases.0.cell.a")
    h = 1e-7 * abs(theta[k])
    up, dn = theta.copy(), theta.copy()
    up[k] += h
    dn[k] -= h
    fd = (resid(up) - resid(dn)) / (2 * h)
    col = jac(theta)[:, k]
    n = [m.n_points for m in ref._models]
    cw = slice(n[0] + n[1], n[0] + n[1] + n[2])
    banks = slice(0, n[0] + n[1])
    # the scan's rows are its analytic column, exact against a central difference
    assert np.max(np.abs(col[cw] - fd[cw])) <= 1e-5 * np.max(np.abs(fd[cw]))
    # the banks' rows are the arm's own (forward) finite difference, O(h)
    assert np.max(np.abs(col[banks] - fd[banks])) <= 2e-3 * np.max(np.abs(fd[banks]))
    assert np.any(fd[banks] != 0.0)


def test_the_size_column_converts_between_a_bank_and_a_scan():
    """K/L in Å⁻¹ on a bank, (180/π)·K·λ/L in degrees on a scan: the factor
    between a scan's copy and the shared column is (180/π)·λ for ``lor_size``
    and its square for ``gauss_size``, and a bank's copy is the column itself,
    in either list order (the column is a bank's unit whenever one is
    listed)."""
    import math

    for instruments, cw in (([bank(**BANK_90), cw_instrument()], 1),
                            ([cw_instrument(), bank(**BANK_90)], 0)):
        scale = rx.JointRefinement(silicon(), instruments).mtable.value_scales
        assert scale[1 - cw] == {}
        assert scale[cw]["phases.0.lor_size"] == pytest.approx(math.degrees(CW_LAMBDA))
        assert scale[cw]["phases.0.gauss_size"] == pytest.approx(
            math.degrees(CW_LAMBDA) ** 2)


@functools.lru_cache(maxsize=1)
def _one_crystallite_pair():
    """A bank and a scan of one 500 Å crystallite (K = 1), each in its own
    unit: (the bank's data, the scan's data, K/L in Å⁻¹)."""
    import math

    from rietx.model.forward import compile_model
    from rietx.model.forward_tof import compile_tof_model

    k_over_l = 1.0 / 500.0
    gen = silicon()
    gen.phases[0].scale.value = 12.0
    gen.phases[0].lor_size.value = k_over_l
    gen.phases[0].lor_size.unit = "1/A"      # a bank's K/L (#1942)
    b = bank(**BANK_90)
    for kk, v in enumerate((40.0, -8.0)):
        b.background.coefficients[kk].value = v
    x = np.arange(8000.0, 45000.0, 5.0)
    blank = PatternData(tof=x.tolist(), intensity=[1.0] * len(x), intensity_basis="counts")
    y = _poisson_from(compile_tof_model(gen, b, blank), gen, b, 11)
    tof = PatternData(tof=x.tolist(), intensity=y.tolist(),
                      sigma=np.sqrt(np.maximum(y, 1.0)).tolist(), intensity_basis="counts")
    gen_cw = silicon()
    gen_cw.phases[0].scale.value = 0.05
    gen_cw.phases[0].lor_size.value = math.degrees(CW_LAMBDA) * k_over_l
    c = cw_instrument()
    for kk, v in enumerate((40.0, -5.0)):
        c.background.coefficients[kk].value = v
    tt = np.arange(15.0, 120.0, 0.02)
    blank = PatternData(two_theta=tt.tolist(), intensity=[1.0] * len(tt))
    y = _poisson_from(compile_model(gen_cw, c, blank), gen_cw, c, 12)
    cw = PatternData(two_theta=tt.tolist(), intensity=y.tolist())
    return tof, cw, k_over_l


def _one_crystallite_fit(bank_first: bool):
    tof, cw, k_over_l = _one_crystallite_pair()
    start = silicon()
    start.phases[0].scale.value = SCALE_START
    start.phases[0].lor_size.value = 0.5 * k_over_l
    # a bank is listed, so the shared column is K/L in Å⁻¹ (#1942)
    start.phases[0].lor_size.unit = "1/A"
    plan = rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("size", ["phases.*.lor_size"])])
    instruments = [bank(**BANK_90), cw_instrument()]
    data = [tof, cw]
    if not bank_first:
        instruments, data = instruments[::-1], data[::-1]
    joint = rx.JointRefinement(start, instruments)
    # each pattern's copy names its own arm's unit (#1942), so neither
    # compiler refuses the size the other arm holds
    units = [s.phases[0].lor_size.unit for s in joint.mtable.structures]
    assert units == (["1/A", "deg"] if bank_first else ["deg", "1/A"])
    return joint, joint.fit(data, plan=plan, telemetry=False), k_over_l


def test_one_crystallite_size_across_a_bank_and_a_scan():
    """Patterns of one 500 Å crystallite, refit jointly with one shared
    ``lor_size``: the column comes back at the size, K/L in Å⁻¹."""
    _, result, k_over_l = _one_crystallite_fit(bank_first=True)
    row = result.parameter("phases.0.lor_size")
    assert row.value == pytest.approx(k_over_l, rel=0.05)
    assert "SIZE_NORMALISED_ACROSS_WAVELENGTHS" in _codes(result)


def test_the_shared_size_column_does_not_depend_on_the_list_order():
    """With a bank listed the shared size column is K/L
    in Å⁻¹ whichever pattern comes first.  On ``a8604b3`` it took pattern 0's
    unit, so the scan-first list read the same crystallite about 88× larger
    (the (180/π)·λ factor), or refused a start stated in Å⁻¹.  One 500 Å
    crystallite, both orders: one column value, one esd, one size, and the
    events stream and ``parameters()`` print the same number."""
    import math

    fits = [_one_crystallite_fit(bank_first=b) for b in (True, False)]
    rows = [r.parameter("phases.0.lor_size") for _, r, _ in fits]
    k_over_l = fits[0][2]
    for row in rows:
        assert row.value == pytest.approx(k_over_l, rel=0.05)
    assert rows[1].value == pytest.approx(rows[0].value, rel=1e-6)
    assert rows[1].stderr == pytest.approx(rows[0].stderr, rel=1e-3)
    # the size the result's microstructure block reads is one too, in Å
    sizes = [next(t for t in r.microstructure[0].terms
                  if t.path == "phases.0.lor_size") for _, r, _ in fits]
    assert sizes[0].kind == "size" and sizes[0].value is not None
    assert sizes[1].value == pytest.approx(sizes[0].value, rel=1e-6)
    for joint, result, _ in fits:
        listed = {p.path: p.value for p in joint.parameters()}
        assert listed["phases.0.lor_size"] == pytest.approx(
            result.parameter("phases.0.lor_size").value, rel=1e-12)
        # each copy holds its own unit's coefficient of the one column
        cw = 1 if joint.mtable.instruments[1].source.kind != "neutron_tof" else 0
        vals = [s.phases[0].lor_size.value for s in joint.mtable.structures]
        assert vals[cw] == pytest.approx(vals[1 - cw] * math.degrees(CW_LAMBDA), rel=1e-12)
    assert "pattern 0's" not in " ".join(
        d.message for _, r, _ in fits for d in r.diagnostics
        if d.code == "SIZE_NORMALISED_ACROSS_WAVELENGTHS")


@pytest.mark.parametrize("per_pattern", [False, True])
def test_the_size_cap_beside_a_scan_is_one_width_in_each_tables_unit(per_pattern):
    """The runaway guard on a size across a bank and a scan: the widest cap is
    chosen in the bank's unit and each table holds it in its own, K/L in Å⁻¹
    on the bank and degrees at λ on the scan.  As built the unit factor was
    read from the shared ``phases.0.lor_size`` scale, so with the size per
    pattern it was 1.0 on both and the two tables took one raw number, the
    larger of a cap in degrees and a cap in Å⁻¹."""
    import math

    from rietx.model.forward import compile_model
    from rietx.model.forward_tof import compile_tof_model
    from rietx.optimize.least_squares import (
        _freeze_size_cap,
        _freeze_size_cap_multi,
    )

    tof, cw, _ = _one_crystallite_pair()
    instruments = [bank(**BANK_90), cw_instrument()]
    models = [compile_tof_model(silicon(), instruments[0], tof),
              compile_model(silicon(), instruments[1], cw)]
    joint = rx.JointRefinement(
        silicon(), instruments,
        declare=rx.Declaration(per_pattern=["phases.*.lor_size"]) if per_pattern
        else None)
    own = []
    for model, table in zip(models, joint.mtable.tables, strict=True):
        _freeze_size_cap(model, table)
        own.append(table._size_cap)
    unit = math.degrees(CW_LAMBDA)
    _freeze_size_cap_multi(models, joint.mtable)
    on_bank, on_scan = (t._size_cap for t in joint.mtable.tables)
    assert on_bank == pytest.approx(max(own[0], own[1] / unit), rel=1e-12)
    assert on_scan == pytest.approx(on_bank * unit, rel=1e-12)
    assert on_scan != pytest.approx(on_bank)


def test_a_shared_size_stated_in_the_other_arms_unit_is_refused(patterns):
    """The shared size column is a bank's K/L in Å⁻¹; a non-zero start
    stated in degrees is not renamed, and the bank's compile refuses it with
    the conversion (#1942's message), pattern named.  The same start in K/L
    is admitted (the arm above)."""
    start = started_structure()
    start.phases[0].lor_size.value = 1e-3          # unit left at 'deg'
    joint = rx.JointRefinement(start, [started_bank(**BANK_90), cw_instrument()])
    assert [s.phases[0].lor_size.unit for s in joint.mtable.structures] == ["deg", "deg"]
    with pytest.raises(ValueError, match=r"pattern 0 of 2: compile_tof_model\(\): "
                                         r"phases\.0\.lor_size = 0\.001 is stored in 'deg'"):
        joint.fit([patterns[0], patterns[2]], plan=joint_plan(cw=True), telemetry=False)


def test_the_fitted_range_beside_a_scan_is_one_span_per_axis():
    """The range a phase-support message quotes: a bank beside a scan has two
    axes, so each gets its span in its own unit.  As built one span covered
    both and read "15-5.2e+04 µs".  A list on one axis keeps its one span."""
    from types import SimpleNamespace

    from rietx.refine import _range_text

    scan = SimpleNamespace(axis="two_theta", x_min=15.0, x_max=120.0)
    b90 = SimpleNamespace(axis="tof", x_min=8000.0, x_max=45000.0)
    b150 = SimpleNamespace(axis="tof", x_min=10000.0, x_max=52000.0)
    assert _range_text(scan) == "15-120°"
    assert _range_text(b90, b150) == "8000-5.2e+04 µs"
    assert _range_text(b90, scan, b150) == "15-120° and 8000-5.2e+04 µs"


def test_a_joint_fits_windows_each_name_their_axis(patterns):
    """Degrees for the scan, µs for the bank, or one window in Å for both
    (WP-2075, #2174)."""
    ref = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), cw_instrument()])
    pair, kw = [patterns[0], patterns[2]], dict(plan=joint_plan(cw=True), telemetry=False)
    for window in ({"two_theta_limits": (20.0, 90.0)}, {"tof_limits": (10000.0, 30000.0)}):
        with pytest.raises(ValueError, match="do not share an abscissa") as caught:
            ref.fit(pair, **window, **kw)
        assert "one d_limits=(low, high) in Å for all of them" in str(caught.value)
    with pytest.raises(ValueError, match=r"pattern 0 of 2: two_theta_limits is a "
                                         r"window in degrees 2θ, and this pattern is "
                                         r"a time-of-flight bank"):
        ref.fit(pair, two_theta_limits=[(10000.0, 30000.0), (20.0, 90.0)], **kw)
    with pytest.raises(ValueError, match="pattern 1 of 2: two_theta_limits and "
                                         "d_limits are each a window"):
        ref.fit(pair, two_theta_limits=[None, (20.0, 90.0)],
                d_limits=[None, (1.0, 3.0)], **kw)
    with pytest.raises(ValueError, match="tof_limits has 1 entries for 2 patterns"):
        ref.fit(pair, tof_limits=[(10000.0, 30000.0)], **kw)

    result = ref.fit(pair, tof_limits=[(10000.0, 30000.0), None],
                     two_theta_limits=[None, (20.0, 90.0)], **kw)
    assert min(result.patterns[0].tof) >= 10000.0
    assert max(result.patterns[0].tof) <= 30000.0
    assert min(result.patterns[1].two_theta) >= 20.0
    again = ref.refit(pair, telemetry=False)
    assert [len(p.x()) for p in again.patterns] == [len(p.x()) for p in result.patterns]

    one = rx.JointRefinement(
        started_structure(), [started_bank(**BANK_90), cw_instrument()]).fit(
            pair, d_limits=(1.0, 2.4), **kw)
    d_bank = started_bank(**BANK_90).source.d_from_tof(np.array(one.patterns[0].tof))
    d_scan = CW_LAMBDA / (2 * np.sin(np.radians(0.5 * np.array(one.patterns[1].two_theta))))
    for d in (d_bank, d_scan):
        assert d.min() == pytest.approx(1.0, abs=0.002) and d.min() >= 1.0
        assert d.max() == pytest.approx(2.4, abs=0.02) and d.max() <= 2.4


def test_the_sigma_message_states_the_weight_as_the_ratio_squared():
    """ratio = scatter/σ, and a point's weight is 1/σ², so the weight a bank
    carries over the weight its scatter justifies is ratio², not 1/ratio²: σ
    twice the scatter (ratio 0.5) gives the bank a quarter of its due."""
    from types import SimpleNamespace

    from rietx.report.tof_banks import sigma_suspect

    rng = np.random.default_rng(3)
    n = 4000
    y = 100.0 + 0.5 * 10.0 * rng.standard_normal(n)
    model = SimpleNamespace(n_points=n, flat_windows=[], y_obs=y,
                            sigma=np.full(n, 10.0))
    (d,) = sigma_suspect(0, model, np.full(n, 100.0), measured=True)
    assert d.value == pytest.approx(0.5, abs=0.03)
    assert f"carries {d.value ** 2:.2g} × the weight its counts justify" in d.message
    assert d.value ** 2 < 0.3


def test_the_sigma_message_prints_each_lag_and_reads_growth_as_misfit():
    """The message prints the lag-2 and lag-3 readings, states
    the weight only if the scatter is counting noise, and reads growth with lag
    as unmodelled signal; the suggestion says to model the extra lines first.
    The bank: σ = 10 noise that the file's σ states correctly, plus a smooth
    signal of amplitude 15 and period 12 channels the model lacks, so the
    lag-k reading is √(1 + 15² (1 − cos 2πk/12) / (2 · 10²)): 1.25 at lag 2
    and 1.46 at lag 3.  The four
    rows are dated and name the facilities, not "ISIS only"."""
    import re
    from types import SimpleNamespace

    from rietx._audit import ROWS
    from rietx.report.tof_banks import sigma_suspect

    rng = np.random.default_rng(5)
    n = 6000
    signal = 15.0 * np.sin(2 * np.pi * np.arange(n) / 12)
    y = 100.0 + signal + 10.0 * rng.standard_normal(n)
    model = SimpleNamespace(n_points=n, flat_windows=[], y_obs=y, sigma=np.full(n, 10.0))
    (d,) = sigma_suspect(0, model, np.full(n, 100.0), measured=True)
    lags = re.search(r"lag 2: ([0-9.]+), lag 3: ([0-9.]+)", d.message)
    assert lags, d.message
    lag2, lag3 = (float(g) for g in lags.groups())
    assert lag2 == pytest.approx(1.25, abs=0.04) and lag3 == pytest.approx(1.46, abs=0.04)
    assert d.value == pytest.approx((lag2 + lag3) / 2, abs=2e-3)
    assert "if this scatter is counting noise" in d.message
    assert "grows with lag is unmodelled signal between the reflections" in d.message
    assert "J-PARC" in d.message and "untested beyond ISIS" not in d.message
    assert d.suggestion.endswith("if the scatter grows with lag, model the extra lines first")
    dated = {r.name: r for r in ROWS if r.name in (
        "rietx.report.tof_banks.SIGMA_LAGS", "rietx.report.tof_banks.SIGMA_MIN_PAIRS",
        "rietx.report.tof_banks.SIGMA_RATIO_BAND", "BANK_SIGMA_SUSPECT")}
    assert len(dated) == 4
    for r in dated.values():
        assert r.approved == "2026-12-11" and "Ruled by Mike on PR #2018." in r.grounds
        assert "ISIS only" not in r.evidence and "J-PARC" in r.evidence


def _misfit_stub(red: float, *, axis: str, n: int = 1000):
    """A compiled pattern as ``misfit_above_others`` reads it, its residual set so
    that χ²/N is ``red`` exactly against a y_calc of 10 on a zero background."""
    from types import SimpleNamespace

    return SimpleNamespace(axis=axis, n_points=n, y_obs=np.full(n, 10.0 + np.sqrt(red)),
                           sigma=np.ones(n))


def _misfit_above(reds_axes, weights=None):
    """``misfit_above_others`` on stubs given as (χ²_red, axis) or (χ²_red, axis, N),
    under the caller's pattern ``weights`` (default 1 each)."""
    from rietx.report.tof_banks import misfit_above_others

    models = [_misfit_stub(spec[0], axis=spec[1], n=spec[2] if len(spec) > 2 else 1000)
              for spec in reds_axes]
    return misfit_above_others(models, [np.full(m.n_points, 10.0) for m in models],
                            [np.zeros(m.n_points) for m in models],
                            [0] * len(models), weights or [1.0] * len(models))


def test_the_misfit_warning_fires_on_the_ratio_and_reports_the_shares():
    """The ratio alone gates the warning, and the bank's shares of
    the excess and of the Bragg weight are numbers in it.  Six banks at
    χ²_red 1, 1, 1, 4, 4, 4: each bad bank holds a third of the excess, so a
    majority-share gate kept all three silent (the arm that must fail: the
    head as built), while each stands 4x above the others' median of 1.
    Two banks at N 5000/1000, χ²_red 1.5/3.2: the second holds 47 % of the
    excess, silent under the share, 2.1x the first's, so it fires."""
    from rietx.report import tof_banks

    six = _misfit_above([(r, "tof") for r in (1.0, 1.0, 1.0, 4.0, 4.0, 4.0)])
    assert [d.where for d in six] == [["pattern.3"], ["pattern.4"], ["pattern.5"]]
    for d in six:
        assert d.value == pytest.approx(1 / 3)
        assert "holds 33 % of the banks' excess χ²" in d.message
        assert "and 17 % of the Bragg weight" in d.message
        assert "BANK_WEIGHT_SHARES" in d.message
    (two,) = _misfit_above([(1.5, "tof", 5000), (3.2, "tof", 1000)])
    assert two.where == ["pattern.1"]
    assert two.value == pytest.approx(2200 / 4700)
    # the ratio still gates: a bank under 2x the others' median stays silent
    assert _misfit_above([(1.0, "tof"), (1.0, "tof"), (1.9, "tof")]) == []
    assert not hasattr(tof_banks, "MISFIT_SHARE")


def test_the_misfit_warning_reads_the_misfit_and_not_the_callers_weight(patterns):
    """A bank's χ²_red says how well it is fitted, whatever ``weights=`` the
    caller gave it.  Multiplied in, a weight of 4 read a clean bank as a χ²_red
    of 4 and fired on it, and a weight of 0.2 silenced a bank at 5, the
    down-weighting the suggestion warns about.  The Bragg weight is the bank's
    pull on the answer, so there the weight counts."""
    clean = [(1.0, "tof"), (1.05, "tof")]
    for weights in ([1.0, 4.0], [1.0, 0.1], [0.25, 1.0]):
        assert _misfit_above(clean, weights) == [], weights
    (d,) = _misfit_above([(1.0, "tof"), (5.0, "tof")], [1.0, 0.2])
    assert d.where == ["pattern.1"] and d.value == pytest.approx(1.0)
    assert "χ²_red is 5, above" in d.message
    assert "and 17 % of the Bragg weight" in d.message
    # through the verb, against the χ²_red the result itself reports
    ref = rx.JointRefinement(started_structure(),
                             [started_bank(**BANK_90), started_bank(**BANK_150)])
    result = ref.fit(patterns[:2], plan=joint_plan(), weights=[1.0, 4.0],
                     telemetry=False)
    assert all(h.statistics.gof ** 2 < 1.2 for h in result.patterns)
    assert "BANK_MISFIT_ABOVE_OTHERS" not in _codes(result)


def test_the_misfit_warning_names_the_families_it_was_measured_on():
    """With the ratio as the only gate, the warning and its help
    say where it was measured (ISIS and LANSCE NPDF banks as rietx fits,
    J-PARC SuperHRPD on the authors' fits, firing there with no known truth)
    and that it is untested beyond them.  The head as built says neither."""
    from rietx.help import explain

    def names_the_families(text):
        assert "LANSCE NPDF" in text
        assert "SuperHRPD" in text and "no known truth" in text
        assert "ntested beyond these" in text

    names_the_families(explain("BANK_MISFIT_ABOVE_OTHERS").description)
    (d,) = _misfit_above([(1.0, "tof"), (1.0, "tof"), (4.0, "tof")])
    names_the_families(d.message)


def test_two_banks_misfitting_together_both_fire_and_the_fix_names_a_missing_phase():
    """Four banks with two at 3.5x the others'
    median, each holding half the excess and so neither a majority: both
    fire (the head as built stayed silent).  The suggestion and the help
    name a phase or term missing from the model besides window, profile and
    background, and the help says "most" of the excess nowhere."""
    from rietx.help import explain

    text = explain("BANK_MISFIT_ABOVE_OTHERS").description
    assert "missing phase or term" in text and "magnetic phase" in text
    assert "Most of" not in text and "Bragg weight" in text
    pair = _misfit_above([(r, "tof") for r in (1.0, 1.0, 3.5, 3.5)])
    assert [d.where for d in pair] == [["pattern.2"], ["pattern.3"]]
    for d in pair:
        assert d.value == pytest.approx(0.5)
        assert "a phase or term missing from the model" in d.suggestion
        assert "a smaller weight still biases" in d.suggestion


def test_a_scan_holding_the_excess_beside_clean_banks_is_not_ranked():
    """Two clean banks and an X-ray scan at χ²_red 50: the scan holds nearly all
    the excess (as the I11 scan of a published POLARIS + I11 fit does), but
    the code ranks banks against banks, so it stays silent.  Counting the scan
    as a bank fires on it, so the stub can tell the two designs apart."""
    banks = [(1.1, "tof"), (1.0, "tof")]
    assert _misfit_above(banks + [(50.0, "two_theta")]) == []
    (wrong,) = _misfit_above(banks + [(50.0, "tof")])
    assert wrong.where == ["pattern.2"]


def test_a_faulted_bank_beside_a_scan_still_fires():
    """Positive arm: a bank at χ²_red 9 beside a clean bank and a worse-fitting
    scan.  The scan is left out, the bank holds the banks' excess, and the
    code names it by its place in the list."""
    (d,) = _misfit_above([(1.0, "tof"), (20.0, "two_theta"), (9.0, "tof")])
    assert d.where == ["pattern.2"]
    assert d.value == pytest.approx(1.0)
    assert "other banks' median 1" in d.message


def test_one_bank_beside_a_scan_is_below_the_minimum_bank_count():
    """The two-pattern minimum applies to banks: one bank and one scan rank
    nothing, whichever holds the excess."""
    assert _misfit_above([(9.0, "tof"), (1.0, "two_theta")]) == []
    assert _misfit_above([(1.0, "tof"), (9.0, "two_theta")]) == []


def test_a_bank_warning_is_a_warning_to_a_reader_quoting_shared_numbers():
    """Both per-bank warnings name the bank as a whole (``where=["pattern.h"]``)
    and their rows' ``responds`` tell a reader to quote no shared cell, ADP or
    scale before reading the bank.  Read as no path, a bare ``pattern.h``
    made each ``info`` under every deliverable but ``series`` (#2018, step-back
    sb2018r3 P2), so a reader quoting a cell or a structure was never warned.
    Positive arm: ``BANK_REFERENCE_NOT_HIGHEST_ANGLE``, whose ``where`` is a
    path inside the bank, already reads ``warning`` under ``cell`` and
    ``calibration``."""
    from types import SimpleNamespace

    from rietx.purposes import PURPOSES
    from rietx.report.tof_banks import sigma_suspect
    from rietx.schemas.common import Diagnostic
    from rietx.schemas.results import level_under

    (misfit,) = _misfit_above([(1.0, "tof"), (1.0, "tof"), (9.0, "tof")])
    rng = np.random.default_rng(3)
    n = 4000
    model = SimpleNamespace(n_points=n, flat_windows=[],
                            y_obs=100.0 + 0.5 * 10.0 * rng.standard_normal(n),
                            sigma=np.full(n, 10.0))
    (sigma,) = sigma_suspect(1, model, np.full(n, 100.0), measured=True)
    assert misfit.where == ["pattern.2"] and sigma.where == ["pattern.1"]
    for d in (misfit, sigma):
        assert d.level == "warning"
        for purpose in ("cell", "structure", "qpa"):
            assert level_under(d, purpose) == "warning", (d.code, purpose)
        assert {level_under(d, p) for p in PURPOSES} == {"warning"}, d.code

    inside = Diagnostic(level="warning", code="BANK_REFERENCE_NOT_HIGHEST_ANGLE",
                        where=["pattern.1.instrument.source.difc"], value=90.0,
                        message="positive arm")
    assert level_under(inside, "cell") == "warning"
    assert level_under(inside, "calibration") == "warning"


def test_one_extinction_means_the_same_block_on_banks_at_any_angle():
    """TOF-X1 across banks.  Extinction is shared in a joint fit, so
    ``phases.*.extinction`` (D², µm²) must be one quantity on every bank.
    Since #1906 a bank's Sabine x is 0.01·ext·|F|²·(λ/V)² with no
    polarisation factor, so x/λ² is the same number on a 90° and a 150° bank
    for every reflection; with the X-ray prefactor, 0.079411·(1 + cos²2θ)/2,
    the two would differ by (1 + cos²180°)/(1 + cos²300°) = 1.6, and this
    fails.  Each bank's model ratio to its ext = 0 twin is the E that x
    gives at that bank's own angle, so the bank call site is on the path."""
    from rietx.model.extinction import sabine_extinction_and_dx
    from rietx.model.forward_tof import compile_tof_model
    from tests.test_tof_corrections import _f2_and_volume, blank_pattern, values_of
    from tests.test_tof_corrections import bank as corr_bank
    from tests.test_tof_corrections import silicon as corr_silicon

    ext = 400.0
    per_bank = []
    for angle in (90.0, 150.0):
        st = corr_silicon(biso=0.0)
        st.phases[0].extinction = ext
        ins = corr_bank(two_theta=angle)
        m = compile_tof_model(st, ins, blank_pattern())
        v = values_of(st, ins)
        f2, volume, d = _f2_and_volume(m, v)
        lam = np.asarray(m.wavelength_of(d))
        e, _, x = sabine_extinction_and_dx(f2, lam, volume, angle, ext, neutron=True)
        plain_st = corr_silicon(biso=0.0)
        plain = compile_tof_model(plain_st, ins, blank_pattern())
        ratio = (np.asarray(m.phase_peaks(0, v)[0][-1])
                 / np.asarray(plain.phase_peaks(0, values_of(plain_st, ins))[0][-1]))
        np.testing.assert_allclose(ratio, e, rtol=1e-12)
        np.testing.assert_allclose(x / lam ** 2, 0.01 * ext * f2 / volume ** 2, rtol=1e-12)
        per_bank.append(dict(zip(map(tuple, m.phases[0].reflections.hkl), x / lam ** 2)))
    common = set(per_bank[0]) & set(per_bank[1])
    assert len(common) >= 3
    for hkl in common:
        assert per_bank[0][hkl] == pytest.approx(per_bank[1][hkl], rel=1e-12)


# ----------------------------------------------------------------------
# a bank's widths held inside the joint step
# ----------------------------------------------------------------------
PROF = "instrument.source.profile_tof."
GAMMA_TERMS = [PROF + "gam0", PROF + "gam1"]
SIGMA_TERMS = [PROF + "sig0", PROF + "sig1", PROF + "sig2"]


@functools.lru_cache(maxsize=None)
def _bank_data(h: int, gam0: float) -> PatternData:
    """Bank ``h`` with a true γ(d) of ``gam0`` µs, on every second channel of
    its grid: the arms below are two fits each."""
    gen, (lo, hi, step) = ((BANK_90, GRID_90), (BANK_150, GRID_150))[h]
    return tof_pattern(bank(**gen, gam0=gam0), (lo, hi, 2 * step), seed=h + 1)


def _pulled_joint(kind: str, pulled: tuple[int, ...], *, tied: str = "",
                  cw: bool = False):
    """A joint fit in which the banks of ``pulled`` ask for a negative width.

    ``gamma``: no true Lorentzian, and σ² held at twice the truth, so only a
    negative γ(d) narrows the peaks; a bank not pulled has a true ``gam0`` of
    20 µs.  ``sigma``: σ²(d) starts at five times the truth with a negative,
    unbounded ``sig2`` (a facility file's, WP-2146), and the first steps
    overshoot zero at the long-d end.  ``tied`` makes the terms one column for
    both banks (``"shared"``) or a line in a coordinate (``"parametric"``);
    ``cw`` puts a constant-wavelength pattern in the second bank's place, with
    its own Lorentzian terms free.
    """
    from rietx.schemas.parametric import CoordinateTable, ParametricEquation

    data, instruments = [], []
    for h, gen in enumerate((BANK_90, BANK_150)):
        true, start = gen.get("sig1", 300.0), dict(gen)
        data.append(_bank_data(h, 20.0 if kind == "gamma" and h not in pulled else 0.0))
        if kind == "gamma":
            start["gam0"] = 2.0 if h in pulled else 15.0
            start["sig1"] = 2.0 * true if h in pulled else true
        elif h in pulled:
            start["sig1"] = 1500.0 if tied else 5.0 * true
        ins = bank(**start)
        if kind == "sigma":
            ins.source.profile_tof.sig2 = P(value=-10.0 if h in pulled else 0.0,
                                            min=-np.inf, unit=None)
        instruments.append(ins)
    terms = GAMMA_TERMS if kind == "gamma" else SIGMA_TERMS
    free = list(terms)
    if cw:
        data[1], instruments[1] = cw_pattern(cw_instrument(), seed=3), cw_instrument()
        free += ["instrument.profile.x", "instrument.profile.y"]
    for ins in instruments:
        ins.background.coefficients[0].value = 40.0
        ins.background.coefficients[1].value = -8.0
    kw = {}
    if tied == "shared":
        kw["declare"] = rx.Declaration(shared=terms)
    elif tied == "parametric":
        kw["declare"] = rx.Declaration(parametric=[
            ParametricEquation(name=f"line{k}", target=t, basis="polynomial",
                               terms=[[], ["T"]])
            for k, t in enumerate(terms[-2:])])
        kw["coordinates"] = CoordinateTable(columns={"T": [100.0, 200.0]})
    structure = silicon()
    structure.phases[0].scale.value = 12.0
    ref = rx.JointRefinement(structure, instruments, **kw)
    plan = rx.RefinementPlan(stages=[
        rx.Stage("scale_bkg", ["phases.*.scale", "instrument.background.c*"]),
        rx.Stage("widths", ["phases.*.scale", *free])])
    return ref, data, plan


def _width_curves(ref, data) -> list[tuple[np.ndarray, np.ndarray]]:
    """Each bank's fitted (γ(d), σ²(d)) over its own data."""
    out = []
    for ins, pattern in zip(ref.fitted_instruments, data, strict=True):
        if pattern.tof is None:
            continue
        p, difc = ins.source.profile_tof, ins.source.difc.value
        d = np.linspace(min(pattern.tof) / difc, max(pattern.tof) / difc, 400)
        out.append((p.gam0.value + p.gam1.value * d + p.gam2.value * d ** 2,
                    p.sig0.value + p.sig1.value * d ** 2 + p.sig2.value * d ** 4))
    return out


def _without_the_bank_rows(monkeypatch) -> None:
    from rietx.optimize import least_squares as ls

    monkeypatch.setattr(ls, "tof_gamma_inequalities", lambda m, t, x: [])
    monkeypatch.setattr(ls, "tof_sigma_sq_inequalities", lambda m, t, x: [])


@pytest.mark.parametrize("kind", ["gamma", "sigma"])
@pytest.mark.parametrize("arm", [
    dict(pulled=(0,)), dict(pulled=(1,)), dict(pulled=(0, 1)),
    dict(pulled=(0, 1), tied="shared"), dict(pulled=(0, 1), tied="parametric"),
    dict(pulled=(0,), cw=True),
], ids=["first", "second", "both", "shared", "parametric", "with-cw"])
def test_a_joint_step_cannot_take_a_banks_width_below_zero(kind, arm, monkeypatch):
    """The joint runner holds each bank's γ(d) and σ²(d) at or above zero
    inside the step, as the single runner does.  Without the rows the stage
    ends on a negative width and the result warns: the first half proves the
    trap is reachable in each arm, and the second that the rows fit the data
    better than a law cut at zero afterwards."""
    ref, data, plan = _pulled_joint(kind, **arm)
    with monkeypatch.context() as m:
        _without_the_bank_rows(m)
        loose = ref.fit(data, plan=plan, telemetry=False)
    assert len(_width_warnings(loose)) == len(arm["pulled"])

    ref, data, plan = _pulled_joint(kind, **arm)
    result = ref.fit(data, plan=plan, telemetry=False)
    assert result.status == "converged" and not _width_warnings(result)
    assert result.statistics.chi2 < 0.99 * loose.statistics.chi2
    curves = _width_curves(ref, data)
    for gamma, sigma_sq in curves:
        # a held width comes back a rounding either side of its face
        assert gamma.min() >= -1e-9 and sigma_sq.min() >= -1e-9
    if kind == "gamma":
        # each pulled bank sits on its face, a bank not pulled at its truth
        for h, (gamma, _) in enumerate(curves):
            if h in arm["pulled"]:
                assert gamma.min() < 1e-3
            else:
                assert gamma.min() == pytest.approx(20.0, rel=0.05)
        assert any(d.code == "CONSTRAINT_ACTIVE" for d in result.diagnostics)
    elif arm.get("tied") != "shared":
        # the rows let the variance through to the generating one
        for h, ins in enumerate(ref.fitted_instruments[:len(curves)]):
            true = (BANK_90, BANK_150)[h].get("sig1", 300.0)
            assert ins.source.profile_tof.sig1.value == pytest.approx(true, rel=0.1)


@pytest.mark.parametrize("h", [0, 1], ids=["first", "second"])
def test_a_variance_started_too_wide_finds_its_way_back_from_the_face(h):
    """One bank fitted alone from the ``sigma`` arms' start: five times the
    true variance and a negative ``sig2``.  The first steps overshoot σ²(d) = 0
    at the long-d end.  σ = √σ² has no slope at the face, so a step that landed
    there stayed: the second bank came back ``converged`` at ``sig1`` = 0
    (Rwp 0.61) where the truth is 180.  The rows are interior ones, and the
    start's own distance to the face shrinks by at most half a step."""
    ref, data, plan = _pulled_joint("sigma", (0, 1))
    alone = rx.Refinement(ref.mtable.structures[h], ref.mtable.instruments[h])
    result = alone.fit(data[h], plan=plan, telemetry=False)
    assert result.stages[-1].n_constraint_truncations > 0, "no row shaped a step"
    true = (BANK_90, BANK_150)[h].get("sig1", 300.0)
    p = alone.fitted_instrument.source.profile_tof
    assert p.sig1.value == pytest.approx(true, rel=0.02)
    assert result.statistics.rwp < 0.05


def test_two_banks_with_no_lorentzian_width_return_a_joint_fit():
    """A true ``gam1`` of 0 with counting noise: the least-squares optimum is
    at a negative ``gam1`` about half the time, and the joint fit then raised
    from its closing compile where each bank fitted alone came back.  Here the
    whole model is free, and the start is the truth's own width."""
    data = [_bank_data(0, 0.0), _bank_data(1, 0.0)]
    ref = rx.JointRefinement(started_structure(),
                             [started_bank(**BANK_90), started_bank(**BANK_150)])
    plan = joint_plan()
    plan.stages.append(rx.Stage("widths", [PROF + "sig1", PROF + "gam1"]))
    result = ref.fit(data, plan=plan, telemetry=False)
    values = [result.parameter(f"pattern.{h}.{PROF}gam1").value for h in (0, 1)]
    for gamma, _ in _width_curves(ref, data):
        assert gamma.min() >= -1e-9
    assert min(values) < 1e-9, "neither bank asked for a negative width"


def test_every_row_of_the_single_fit_reaches_the_joint_step():
    """``model_inequalities`` is the list a single fit steps under.  Asked of
    each pattern of a mixed joint fit, it is what the joint runner lays on its
    own columns, so a builder added for one runner cannot miss the other."""
    from rietx.optimize import least_squares as ls
    from rietx.refine import _compile_for

    instruments = [bank(**BANK_90, gam0=2.0), bank(**BANK_150, gam0=2.0),
                   cw_instrument()]
    instruments[2].profile.x.value = 0.01
    mt = MultiParameterTable(silicon(), instruments)
    mt.set_vary([PROF + "gam*", PROF + "sig*", "instrument.profile.*"], True)
    data = [_bank_data(0, 0.0), _bank_data(1, 0.0), cw_pattern(cw_instrument(), seed=3)]
    models = [_compile_for(s, ins, d, mode="rietveld", limits=None,
                           moving_paths=set(t.moving_paths))
              for s, ins, d, t in zip(mt.structures, mt.instruments, data,
                                      mt.tables, strict=True)]
    x0 = mt.x0()
    joint = {b.label: b for b in ls._joint_positivity_inequalities(models, mt, x0)
             + ls._joint_width_inequalities(models, mt, x0)}
    single = {f"pattern.{h} {b.label}": (h, b)
              for h, (m, t, x) in enumerate(zip(models, mt.tables, mt.split(x0),
                                                strict=True))
              for b in ls.model_inequalities(m, t, x)}
    assert joint.keys() == single.keys()
    assert {label.split(" ", 1)[1] for label in joint} == {
        "instrument.source.profile_tof γ(d)", "instrument.source.profile_tof σ²(d)",
        "instrument.profile (phases.0)", "instrument.profile Lorentzian (phases.0)"}
    for label, (h, block) in single.items():
        cols = np.asarray(mt.col_map(h))
        np.testing.assert_array_equal(joint[label].T[:, cols], block.T)
        np.testing.assert_array_equal(joint[label].c, block.c)
        assert np.count_nonzero(joint[label].T) == np.count_nonzero(block.T)


def _fit_with_positive_widths():
    """Every number of a joint fit in which no width comes near zero."""
    data = [_bank_data(0, 20.0), _bank_data(1, 20.0)]
    ref = rx.JointRefinement(started_structure(), [
        started_bank(**BANK_90, gam0=15.0), started_bank(**BANK_150, gam0=15.0)])
    plan = joint_plan()
    plan.stages.append(rx.Stage("widths", [PROF + "sig1", PROF + "gam0"]))
    r = ref.fit(data, plan=plan, telemetry=False)
    assert not any(d.code == "CONSTRAINT_ACTIVE" for d in r.diagnostics)
    return ([(p.path, p.value, p.stderr) for p in r.parameters],
            [h.y_calc for h in r.patterns], r.statistics.rwp,
            [s.n_iterations for s in r.stages])


def test_rows_that_never_bind_leave_a_joint_fit_bit_for_bit(monkeypatch):
    """Widths positive all the way: the same numbers with the bank rows as
    without them, to the last bit."""
    from rietx.model import compiled

    was = compiled.set_enabled(False)       # both arms on one tier, by name
    try:
        held = _fit_with_positive_widths()
        _without_the_bank_rows(monkeypatch)
        assert held == _fit_with_positive_widths()
    finally:
        compiled.set_enabled(was)


# ----------------------------------------------------------------------
# a line the stage moved takes the width law with it
# ----------------------------------------------------------------------
GAMMA3 = [PROF + f"gam{k}" for k in range(3)]
SIGMA3 = [PROF + f"sig{k}" for k in range(3)]
D_220 = A_GEN / np.sqrt(8.0)


def _law_bank(h: int, **laws) -> rx.Instrument:
    """Bank ``h`` with ``gam`` and ``sig`` as three unbounded coefficients."""
    ins = bank(**(BANK_90, BANK_150)[h])
    for name, values in laws.items():
        for k, v in enumerate(values):
            setattr(ins.source.profile_tof, f"{name}{k}",
                    P(value=v, min=-np.inf, unit=None))
    ins.background.coefficients[0].value = 40.0
    ins.background.coefficients[1].value = -8.0
    return ins


BASE = ["phases.*.scale", "instrument.background.c*"]
CELL = ["phases.*.cell.a"]
CELL_A = "phases.0.cell.a"
#: a γ(d) that is zero at silicon's last line in range, 111, and falling
LAST_LINE = (20.0, -20.0 * np.sqrt(3.0) / A_GEN, 0.0)


@functools.lru_cache(maxsize=None)
def _law_data(h: int, seed: int, a: float = A_GEN, **laws) -> PatternData:
    return tof_pattern(_law_bank(h, **laws), (GRID_90, GRID_150)[h], seed=seed, a=a)


def _last_line_data(h: int, seed: int, longer: float = 0.0) -> PatternData:
    """Bank ``h`` with γ(d) zero at 111, of a cell ``longer`` than A_GEN."""
    a = A_GEN * (1.0 + longer)
    return _law_data(h, seed, a=a, gam=(20.0, -20.0 * np.sqrt(3.0) / a, 0.0))


def _off_cell(off: float, instruments: list, **kw):
    """A refinement of silicon whose cell starts ``off`` out: joint over two."""
    structure = silicon(A_GEN * (1.0 + off))
    structure.phases[0].scale.value = 12.0
    return (rx.JointRefinement(structure, instruments, **kw) if len(instruments) > 1
            else rx.Refinement(structure, instruments[0], **kw))


def _width_warnings(result) -> list:
    """The fit's RESOLUTION_NOT_POSITIVE findings, a joint fit's per pattern."""
    found = [d for d in result.diagnostics if d.code == "RESOLUTION_NOT_POSITIVE"]
    for h in getattr(result, "patterns", None) or []:
        found += [d for d in h.diagnostics if d.code == "RESOLUTION_NOT_POSITIVE"]
    return found


def _assert_near(result, truth: dict[str, float], esds: float) -> None:
    for path, true in truth.items():
        p = result.parameter(path)
        assert abs(p.value - true) < esds * p.stderr, (path, p.value, true, p.stderr)


def _gammas(ref) -> list[float]:
    return _gammas_of(ref.fitted_instrument)


def _gammas_of(instrument) -> list[float]:
    prof = instrument.source.profile_tof
    return [getattr(prof, f"gam{k}").value for k in range(3)]


def _moved_line_fit(banks: tuple[int, ...], truth: dict, start: dict, free: list[str],
                    *, off: float, widths_first: bool = False, seed: int = 1,
                    lo: float | None = None, tzero: bool = True,
                    cell_free: bool = True):
    """``(refinement, result)`` of a fit whose cell starts ``off`` out and
    whose last stage frees it beside ``free``, unless ``cell_free`` is off:
    one bank alone, or both."""
    data = []
    for h in banks:
        grid = (GRID_90, GRID_150)[h]
        data.append(tof_pattern(_law_bank(h, **truth), (lo or grid[0], *grid[1:]),
                                seed=seed + h))
    structure = silicon(A_GEN * (1.0 + off))
    structure.phases[0].scale.value = 12.0
    base = ["phases.*.scale", "instrument.background.c*"]
    cell = (["phases.*.cell.a"] + ["instrument.source.tzero"] * tzero) * cell_free
    stages = [rx.Stage("base", base), rx.Stage("cell", base + free + cell)]
    if widths_first:
        stages.insert(1, rx.Stage("widths", base + free))
    instruments = [_law_bank(h, **start) for h in banks]
    if len(banks) > 1:
        ref, data = rx.JointRefinement(structure, instruments), data
    else:
        ref, data = rx.Refinement(structure, instruments[0]), data[0]
    return ref, ref.fit(data, plan=rx.RefinementPlan(stages=stages), telemetry=False)


def _spied(monkeypatch) -> list[tuple]:
    """``(solve's answer, reported answer, what was put back, free paths)`` of
    each solve."""
    from rietx.optimize import least_squares as ls

    seen, real = [], ls._restore_tof_widths

    def spy(res, histograms, *a):
        out = real(res, histograms, *a)
        paths = [""] * len(res.x)
        for prefix, _h, _m, table, cols in histograms:
            for c, p in zip(cols, table.free_paths, strict=True):
                paths[c] = p
        seen.append((res, out[0], out[1], paths))
        return out

    monkeypatch.setattr(ls, "_restore_tof_widths", spy)
    return seen


def _touching(k: float, d0: float) -> tuple[float, float, float]:
    """k·(d − d0)²: a γ law that is zero at ``d0`` and nowhere else."""
    return k * d0 * d0, -2.0 * k * d0, k


@pytest.mark.parametrize("banks", [(0,), (1,), (0, 1)], ids=["first", "second", "joint"])
def test_a_line_the_cell_moves_takes_gamma_with_it(banks, monkeypatch):
    """γ(d) = 6(d − d₂₂₀)² is zero at one line.  The rows of the stage that
    frees the cell sit at that line's d before it moved, so the answer has
    γ < 0 at the new d.  Left there, the line is drawn at zero width and the fit
    warns: the first half.  Put back at the new lines, no line is below zero,
    and the stage says what it did."""
    from rietx.optimize import least_squares as ls

    truth = _touching(6.0, D_220)
    fit = functools.partial(_moved_line_fit, banks, dict(gam=truth),
                            dict(gam=(8.0, -1.0, 0.5)), GAMMA3, off=0.003,
                            widths_first=True)
    with monkeypatch.context() as m:
        m.setattr(ls, "_restore_tof_widths", lambda res, *a: (res, None))
        _ref, left = fit()
        assert left.status == "converged"
        assert len(_width_warnings(left)) == len(banks)

    seen = _spied(monkeypatch)
    _ref, result = fit()
    assert result.status == "converged"
    assert not _width_warnings(result)
    for h in banks:
        prefix = f"pattern.{h}." if len(banks) > 1 else ""
        for path, true in zip(GAMMA3, truth, strict=True):
            p = result.parameter(prefix + path)
            assert abs(p.value - true) < 4.0 * p.stderr
    (stage,) = [s for s in result.stages if s.widths_restored]
    assert stage.name == "cell"
    assert [(w.pattern, w.law) for w in stage.widths_restored] == [
        (h if len(banks) > 1 else None, "gamma") for h in banks]
    for w in stage.widths_restored:
        assert w.d == pytest.approx(D_220, rel=1e-4) and 0.0 < w.depth < 1e-2
    # only γ moved, by the rise the entry quotes, and the report is that point
    (solve, answer, put_back, paths), = [s for s in seen if s[2]]
    moved = {paths[i] for i in np.flatnonzero(solve.x != answer.x)}
    assert moved == set(GAMMA3)
    assert answer.cost - solve.cost == put_back[0].cost_change < 0.5
    assert stage.cost_final == answer.cost
    assert stage.n_constraint_truncations == solve.n_truncated + 1


def test_a_stage_that_starts_on_the_face_ends_near_the_solves_answer(monkeypatch):
    """The law is already zero at the line when the stage that moves the line
    starts, so a step held to the start's rows alone could go nowhere.  The
    answer is the solve's, its cost up by less than 1 in χ²."""
    seen = _spied(monkeypatch)
    start = _touching(6.0, D_220 * 1.003)
    _ref, result = _moved_line_fit((1,), dict(gam=_touching(6.0, D_220)),
                                   dict(gam=start), GAMMA3, off=0.003)
    (w,) = result.stages[-1].widths_restored
    solve, answer = seen[-1][:2]
    assert 0.0 <= 2.0 * (answer.cost - solve.cost) < 1.0
    assert result.statistics.chi2 < 1.1


def test_a_line_the_refined_cell_brings_in_takes_the_variance_with_it(monkeypatch):
    """The σ²(d) twin of the line at h² + k² + l² = 72.  Its rows never land,
    so a line that only moves stays above zero, and a new one need not."""
    d_72 = A_GEN / np.sqrt(72.0)
    truth = (-200.0 * d_72 ** 2, 200.0, 0.0)
    seen = _spied(monkeypatch)
    _ref, result = _moved_line_fit((0,), dict(sig=truth), dict(sig=(0.0, 160.0, 0.0)),
                                   SIGMA3[:2], off=-0.003, lo=8023.0, tzero=False, seed=5)
    (w,) = result.stages[-1].widths_restored
    assert w.law == "sigma_sq" and w.d == pytest.approx(d_72, rel=1e-4)
    for path, true in zip(SIGMA3[:2], truth, strict=False):
        p = result.parameter(path)
        assert abs(p.value - true) < 4.0 * p.stderr
    solve, answer, _w, paths = [s for s in seen if s[2]][0]
    assert {paths[i] for i in np.flatnonzero(solve.x != answer.x)} == set(SIGMA3[:2])


def test_a_fixed_width_coefficient_is_not_moved_to_put_a_law_back():
    """gam2 held at its true value: the other two carry the restore."""
    truth = _touching(6.0, D_220)
    ref, result = _moved_line_fit((1,), dict(gam=truth), dict(gam=(8.0, -1.0, truth[2])),
                                  GAMMA3[:2], off=0.003, widths_first=True)
    assert result.stages[-1].widths_restored
    assert ref.fitted_instrument.source.profile_tof.gam2.value == truth[2]


@pytest.mark.parametrize("seed", [1, 2])
@pytest.mark.parametrize("hold", [False, True], ids=["free", "fixed"])
def test_a_law_a_later_stage_fixes_is_drawn_at_zero_where_the_line_moved(hold, seed):
    """γ(d) = 20 − 6.38 d is zero at silicon's last line, and the cell starts
    0.03 % short.  One stage refines the widths and the next the cell, which
    takes that line out along the law.  Free, the widths follow.  Fixed, they
    keep every bit, the line is drawn at zero width, and the warning names it."""
    data = _last_line_data(0, seed)
    ref = _off_cell(-0.0003, [_law_bank(0, gam=(20.0, -5.0, 0.0))])
    stages = [rx.Stage("base", BASE), rx.Stage("widths", BASE + GAMMA3[:2]),
              rx.Stage("cell", CELL, turn_off=GAMMA3[:2] * hold)]
    result = ref.fit(data, plan=rx.RefinementPlan(stages=stages), telemetry=False)
    assert result.status == "converged"
    assert result.statistics.chi2 < (1.3 if hold else 1.1)
    if not hold:
        _assert_near(result, dict(zip(GAMMA3[:2], LAST_LINE, strict=False)), 4.0)
        return
    _assert_near(result, {CELL_A: A_GEN}, 3.0)
    (widths,) = [n for n in ref.history.nodes.values() if n.action.name == "widths"]
    assert _gammas(ref) == _gammas_of(widths.state.instrument)
    (warning,) = _width_warnings(result)
    assert warning.level == "warning" and warning.where == GAMMA3
    assert re.search(r"γ\(d\).* below zero at 1 of \d+ reflections, lowest at "
                     r"d = 3\.135\d Å \([-−]0\.00\d+ µs\)", warning.message)


@pytest.mark.parametrize("seed", [1, 2])
@pytest.mark.parametrize("free", [True, False], ids=["widths-free", "widths-fixed"])
def test_a_fitted_bank_can_be_fitted_again_on_a_longer_cell(free, seed):
    """The answer of a first fit leaves γ(d) on zero at the last line.  A second
    sample whose cell is 0.3 % longer has that line below the law, and the
    default stage order refines the cell before the widths."""
    first = _off_cell(0.0, [_law_bank(0, gam=(20.0, -5.0, 0.0))])
    first.fit(_last_line_data(0, seed), telemetry=False, plan=rx.RefinementPlan(
        stages=[rx.Stage("base", BASE), rx.Stage("widths", BASE + GAMMA3[:2])]))
    structure, ins = first.fitted_structure, first.fitted_instrument
    structure.phases[0].scale.vary = True
    for axis in "abc":
        getattr(structure.phases[0].cell, axis).vary = True
    for c in ins.background.coefficients:
        c.vary = True
    for k in (0, 1):
        getattr(ins.source.profile_tof, f"gam{k}").vary = free
    held = [getattr(ins.source.profile_tof, f"gam{k}").value for k in range(3)]
    ref = rx.Refinement(structure, ins)
    result = ref.fit(_last_line_data(0, seed + 50, longer=0.003), telemetry=False)
    assert result.status == "converged"
    assert result.statistics.chi2 < 1.1
    seeded = {p for s in result.stages for p in s.seeded}
    assert seeded & set(GAMMA3) == (set(GAMMA3[:2]) if free else set())
    if not free:
        assert _gammas(ref) == held


@pytest.mark.parametrize("seed", [1, 2])
def test_a_joint_fit_that_fixes_the_widths_last_answers_and_names_the_bank(seed):
    ref = _off_cell(-0.0003, [_law_bank(h, gam=(20.0, -5.0, 0.0)) for h in (0, 1)])
    result = ref.fit([_last_line_data(h, seed + h) for h in (0, 1)], telemetry=False,
                     plan=rx.RefinementPlan(stages=[
                         rx.Stage("base", BASE), rx.Stage("widths", BASE + GAMMA3[:2]),
                         rx.Stage("cell", CELL, turn_off=GAMMA3[:2])]))
    assert result.status == "converged"
    assert result.statistics.chi2 < 1.4
    assert not [d for d in result.diagnostics if d.code == "RESOLUTION_NOT_POSITIVE"]
    for bank_ in result.patterns:
        (warning,) = [d for d in bank_.diagnostics if d.code == "RESOLUTION_NOT_POSITIVE"]
        assert warning.where == GAMMA3


STATED = {
    # law: (truth, starts, what has no positive width anywhere)
    "gam": ((3.0, 1.0, 0.0), [(3.0, -1.0, 0.0), (20.0, -10.0, 0.0), (30.0, -30.0, 0.0)]),
    "sig": ((0.0, 180.0, 0.0), [(0.0, 200.0, -40.0), (0.0, 200.0, -22.0),
                                (0.0, 900.0, -300.0)]),
}
STATED_FREE = {"gam": [PROF + "gam0", PROF + "gam1"], "sig": [PROF + "sig1", PROF + "sig2"]}


def _stated_fit(name: str, start: tuple, *, free: bool,
                banks: tuple[int, ...] = (0,), **kw):
    truth = STATED[name][0]
    data = [_law_data(h, 1 + h, **{name: truth}) for h in banks]
    ref = _off_cell(0.0003, [_law_bank(h, **{name: start}) for h in banks], **kw)
    widths = STATED_FREE[name] * free
    stages = [rx.Stage("base", BASE), rx.Stage("widths", BASE + widths),
              rx.Stage("cell", BASE + widths + CELL)]
    return ref, ref.fit(data if len(banks) > 1 else data[0],
                        plan=rx.RefinementPlan(stages=stages), telemetry=False)


@pytest.mark.parametrize("banks", [(0,), (0, 1)], ids=["single", "joint"])
@pytest.mark.parametrize("name, start", [(n, s) for n, (_t, ss) in STATED.items() for s in ss])
def test_a_law_stated_below_zero_is_refined_from_the_nearest_one_that_is_not(name, start,
                                                                              banks):
    """The stage that frees the widths first puts them on the nearest law that
    is not negative at any reflection, and the fit then finds the truth.
    Without that move 30 − 30 d ended on a model that is not a number."""
    _ref, result = _stated_fit(name, start, free=True, banks=banks)
    assert result.status == "converged"
    assert result.statistics.chi2 < 1.1
    for h in banks:
        prefix = f"pattern.{h}." if len(banks) > 1 else ""
        _assert_near(result, {prefix + p: STATED[name][0][int(p[-1])]
                              for p in STATED_FREE[name]}, 3.0)
        moved = {p for p in result.stages[1].seeded}
        assert {prefix + p for p in STATED_FREE[name]} <= moved
    assert not result.stages[0].seeded and not _width_warnings(result)


@pytest.mark.parametrize("name, start", [(n, s) for n, (_t, ss) in STATED.items() for s in ss])
def test_a_law_stated_below_zero_and_fixed_is_kept_and_warned(name, start):
    ref, result = _stated_fit(name, start, free=False)
    prof = ref.fitted_instrument.source.profile_tof
    assert tuple(getattr(prof, f"{name}{k}").value for k in range(3)) == start
    assert np.isfinite(result.statistics.chi2) and result.statistics.chi2 > 5.0
    (warning,) = _width_warnings(result)
    assert ("Lorentzian" if name == "gam" else "Gaussian") in warning.message


@pytest.mark.parametrize("free", [True, False], ids=["free", "fixed"])
def test_a_law_positive_at_no_reflection_is_refused_by_name(free):
    with pytest.raises(ValueError, match=r"γ\(d\).*not above zero at any reflection of "
                                         r"this bank.*d = 3\.13\d+ Å.*gam0"):
        _stated_fit("gam", (-3.0, -1.0, 0.0), free=free)


def test_a_width_held_at_zero_on_a_line_grows_back_once_it_is_freed():
    """γ is cut at zero only while its coefficients are held.  Cut while free,
    it would have no slope at the line and stay there."""
    d_111 = A_GEN / np.sqrt(3.0)
    truth = (3.0, 1.0, 0.0)
    ref = _off_cell(0.0, [_law_bank(0, gam=(20.0, -20.0 / d_111, 0.0))])
    result = ref.fit(_law_data(0, 1, gam=truth), telemetry=False,
                     plan=rx.RefinementPlan(stages=[
                         rx.Stage("held", BASE + CELL),
                         rx.Stage("freed", BASE + CELL + GAMMA3[:2]),
                         # on windows as wide as the widths have grown
                         rx.Stage("closing", BASE + CELL + GAMMA3[:2])]))
    g0, g1 = (result.parameter(p) for p in GAMMA3[:2])
    at_line = g0.value + g1.value * d_111
    assert at_line > 0.0
    assert abs(at_line - (3.0 + d_111)) < 3.0 * np.hypot(g0.stderr, d_111 * g1.stderr)
    assert result.statistics.chi2 < 1.1


def test_the_answer_with_a_line_at_zero_width_is_drawn_again_as_it_was():
    """``replay`` and ``predict`` compile the reported values afresh.  Both draw
    the reported curve, and a grid that holds only the line at zero is drawn."""
    data = _last_line_data(0, 1)
    ref = _off_cell(-0.0003, [_law_bank(0, gam=(20.0, -5.0, 0.0))])
    result = ref.fit(data, telemetry=False, plan=rx.RefinementPlan(stages=[
        rx.Stage("base", BASE), rx.Stage("widths", BASE + GAMMA3[:2]),
        rx.Stage("cell", CELL, turn_off=GAMMA3[:2])]))
    assert _width_warnings(result)
    y = np.asarray(result.y_calc)
    x = np.asarray(result.tof if result.tof is not None else data.tof)
    np.testing.assert_allclose(ref.predict(x), y, rtol=1e-9)
    again = rx.replay(ref.history, result.node_id, data)
    np.testing.assert_allclose(again.y_calc, y, rtol=1e-9)
    assert _width_warnings(again)
    near = np.abs(x / BANK_90["difc"] - A_GEN / np.sqrt(3.0)) < 0.05
    assert near.sum() > 20
    # the background's polynomial is scaled to the grid, so the peak alone
    peak = ref.predict(x[near]) - ref.background(x[near])
    np.testing.assert_allclose(peak, (y - ref.background(x))[near], atol=1e-6 * y.max())


def test_a_small_phase_all_on_the_negative_stretch_is_not_refused():
    """"No line has a width" is asked of the bank, never of one phase: here the
    second phase's only listed reflections lie where the law is below zero."""
    from rietx.model.forward_tof import compile_tof_model

    structure = silicon()
    small = silicon(3.6).phases[0].model_copy(update={"name": "small"})
    structure.phases.append(small)
    d_small = 3.6 / np.sqrt(3.0)
    # zero just below the small phase's longest line, on a range that starts there
    law = (-60.0, 60.0 / (d_small + 0.05), 0.0)
    ins = _law_bank(0, gam=law)
    lo = BANK_90["difc"] * (d_small - 0.02)
    data = tof_pattern(_law_bank(0), (lo, *GRID_90[1:]), seed=1)
    model = compile_tof_model(structure, ins, data)
    values = {e.path: e.value for e in ParameterTable(structure, ins).entries}
    small_d = np.asarray(d_spacings(model.phases[1].reflections.hkl, 3.6, 3.6, 3.6,
                                    90.0, 90.0, 90.0))
    assert len(small_d) and np.all(law[0] + law[1] * small_d < 0.0)
    gamma = np.asarray(model.shape_parameters(small_d, values)[3])
    assert np.all(gamma == 0.0)
    assert np.all(np.isfinite(model.evaluate(values)))


@pytest.mark.parametrize("cell_free", [False, True], ids=["cell-held", "cell-free"])
def test_a_law_no_line_took_below_zero_is_not_touched(cell_free, monkeypatch):
    """Held at zero by its rows with the cell fixed, or well above zero with it
    free: the field stays ``None`` and every number is the solve's own."""
    from rietx.optimize import least_squares as ls

    def fit():
        if cell_free:
            law = dict(gam=(20.0, 0.0, 0.0))
            return _moved_line_fit((0, 1), law, law, GAMMA3[:2], off=0.003)[1]
        ref, data, plan = _pulled_joint("gamma", (0, 1))
        return ref.fit(data, plan=plan, telemetry=False)

    result = fit()
    assert [s.widths_restored for s in result.stages] == [None] * len(result.stages)
    monkeypatch.setattr(ls, "_restore_tof_widths", lambda res, *a: (res, None))
    plain = fit()
    assert [p.model_dump() for p in result.parameters] == [
        p.model_dump() for p in plain.parameters]
    assert result.statistics.chi2 == plain.statistics.chi2


@pytest.mark.parametrize("banks", [(0,), (0, 1)], ids=["single", "joint"])
def test_trf_reports_the_curve_of_its_own_values_where_a_law_ends_below_zero(banks):
    """Nothing holds the widths under TRF.  From data whose last line has no
    Lorentzian width the law ends well below zero there: the result is finite,
    χ² is that of the reported values, and each bank warns."""
    truth = (20.0, -25.0 * np.sqrt(3.0) / A_GEN, 0.0)         # γ = −5 at 111
    data = [_law_data(h, 1 + h, gam=truth) for h in banks]
    ref = _off_cell(-0.0003, [_law_bank(h, gam=(8.0, 0.0, 0.0)) for h in banks],
                    solver="trf")
    result = ref.fit(data if len(banks) > 1 else data[0], telemetry=False,
                     plan=rx.RefinementPlan(stages=[
                         rx.Stage("base", BASE), rx.Stage("widths", BASE + GAMMA3[:2]),
                         rx.Stage("cell", BASE + GAMMA3[:2] + CELL)]))
    assert result.status == "converged"
    assert result.statistics.chi2 < 1.1
    warnings = _width_warnings(result)
    assert len(warnings) == len(banks)
    assert all(-7.0 < w.value < -3.0 for w in warnings)
    if len(banks) == 1:
        np.testing.assert_allclose(ref.predict(np.asarray(result.tof)),
                                   result.y_calc, rtol=1e-9)


@pytest.mark.parametrize("held", [True, False], ids=["held", "free"])
def test_the_instrument_width_is_not_read_where_the_law_is_negative(held):
    """γ(d) = 20 − 6d is positive at silicon's last line and negative past it.
    The scale a hump is judged against is no number there, whether or not the
    compiled model cuts the law at zero."""
    from rietx.model.forward_tof import compile_tof_model
    from rietx.params.vector import ParameterTable

    structure, ins = silicon(), _law_bank(0, gam=(20.0, -6.0, 0.0))
    model = compile_tof_model(structure, ins, _law_data(0, 1),
                              moving_paths=set() if held else set(GAMMA3))
    assert ("gamma" in model.cut_widths) is held
    table = ParameterTable(structure, ins)
    width = model.instrument_fwhm_us(np.array([3.0, 3.6]) * BANK_90["difc"],
                                     table.decode(table.x0()))
    assert np.isfinite(width[0]) and np.isnan(width[1])


def test_a_law_no_step_can_put_back_is_drawn_at_zero_and_warned(monkeypatch):
    """Where the constrained step has no solution the answer is left as the
    solve made it, the reported curve has that line at zero, and the fit warns."""
    from rietx.optimize import least_squares as ls
    from rietx.optimize import lm

    def none(*a, **k):
        raise lm._NoConstrainedStep("no step")

    real = ls._restore_tof_widths

    def restore(*a):
        with monkeypatch.context() as m:
            m.setattr(lm, "_solve_constrained_step", none)
            return real(*a)

    monkeypatch.setattr(ls, "_restore_tof_widths", restore)
    ref, result = _moved_line_fit((0,), dict(gam=_touching(6.0, D_220)),
                                  dict(gam=(8.0, -1.0, 0.5)), GAMMA3, off=0.003,
                                  widths_first=True)
    assert result.status == "converged"
    assert result.stages[-1].widths_restored is None
    (warning,) = _width_warnings(result)
    assert "below zero at" in warning.message
    # the curve is the one a compile of the reported values draws
    np.testing.assert_allclose(ref.predict(np.asarray(result.tof)), result.y_calc, rtol=1e-9)


def test_a_true_zero_width_returns_with_the_cell_started_off(monkeypatch):
    """True γ = 0 at every line, so half the rows' faces are pressed whatever
    the noise, started at 3 + d µs with the cell 0.3 % long and all freed in one
    stage.  The answer is the solve's with γ alone moved."""
    law, start = dict(gam=(0.0, 0.0, 0.0)), dict(gam=(3.0, 1.0, 0.0))
    for banks, chi2 in (((0,), 1.0307), ((0, 1), 1.0432)):
        seen = _spied(monkeypatch)
        _ref, result = _moved_line_fit(banks, law, start, GAMMA3, off=0.003)
        assert result.statistics.chi2 == pytest.approx(chi2, abs=1e-3)
        assert result.stages[-1].widths_restored
        solve, answer, _w, paths = [s for s in seen if s[2]][0]
        assert {paths[i] for i in np.flatnonzero(solve.x != answer.x)} <= set(GAMMA3)


def test_a_line_the_refined_cell_brings_in_is_put_back_too():
    """The cell starts 0.3 % short, which leaves the reflections at
    h² + k² + l² = 72 just below the listed range, and γ(d) = 30(d − d₇₂) is
    zero at them.  No row knew of the line, and the answer had γ < 0 at it."""
    d_72 = A_GEN / np.sqrt(72.0)
    ref, result = _moved_line_fit((0,), dict(gam=(-30.0 * d_72, 30.0, 0.0)),
                                  dict(gam=(5.0, 20.0, 0.0)), GAMMA3[:2], off=-0.003,
                                  lo=8023.0, tzero=False)
    (w,) = result.stages[-1].widths_restored
    assert w.d == pytest.approx(d_72, rel=1e-4)
    p = ref.fitted_instrument.source.profile_tof
    assert p.gam0.value + p.gam1.value * w.d == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize("banks", [(0,), (0, 1)], ids=["single", "joint"])
@pytest.mark.parametrize("name, truth, start", [
    ("gam", (20.0, -6.0), (15.0, -3.0)), ("sig", (0.0, 400.0, -32.0), (0.0, 350.0, -15.0))])
def test_a_width_law_negative_past_the_last_line_is_refined_unbiased(name, truth, start,
                                                                     banks):
    """Positive at silicon's last line (3.136 Å) and negative at the banks'
    longest d.  A row at the end of the range held the law up where no line
    reads it: gam0 came back at 16.6, many esds from 20."""
    free = [PROF + f"{name}{k}" for k, v in enumerate(truth) if v]
    _ref, result = _moved_line_fit(banks, {name: truth}, {name: start}, free, off=0.0,
                                   cell_free=False)
    assert result.status == "converged"
    for h in banks:
        prefix = f"pattern.{h}." if len(banks) > 1 else ""
        for path in free:
            p = result.parameter(prefix + path)
            assert abs(p.value - truth[int(path[-1])]) < 4.0 * p.stderr


@pytest.mark.parametrize("banks", [(0,), (0, 1)], ids=["single", "joint"])
def test_a_variance_started_far_too_wide_never_lands_on_zero(banks):
    """σ² started at 1500·d² − 2·d⁴ on data drawn at 300·d² (900 and 180·d² on
    the second bank).  A step allowed onto the face landed there from this
    start and stayed, ``converged`` at a reduced χ² of 461 alone and 237
    joint."""

    data = [tof_pattern(bank(**(BANK_90, BANK_150)[h]), (GRID_90, GRID_150)[h],
                        seed=1 + h) for h in banks]
    true = (300.0, 180.0)
    instruments = [_law_bank(h, sig=(0.0, 5.0 * true[h], -2.0)) for h in banks]
    for ins in instruments:
        ins.source.profile_tof.sig0 = P(value=0.0, min=0.0, unit=None)
        ins.source.profile_tof.sig1 = P(value=ins.source.profile_tof.sig1.value,
                                        min=0.0, unit=None)
    structure = silicon()
    structure.phases[0].scale.value = 12.0
    base = ["phases.*.scale", "instrument.background.c*"]
    plan = rx.RefinementPlan(stages=[rx.Stage("base", base),
                                     rx.Stage("widths", base + SIGMA3)])
    if len(banks) > 1:
        ref = rx.JointRefinement(structure, instruments)
        result = ref.fit(data, plan=plan, telemetry=False)
        fitted = ref.fitted_instruments
    else:
        ref = rx.Refinement(structure, instruments[0])
        result = ref.fit(data[0], plan=plan, telemetry=False)
        fitted = [ref.fitted_instrument]
    assert result.statistics.chi2 < 1.2
    for h, ins in zip(banks, fitted, strict=True):
        assert ins.source.profile_tof.sig1.value == pytest.approx(true[h], rel=0.1)


def test_a_variance_that_is_zero_in_truth_is_still_reached(monkeypatch):
    """The cost of never landing: σ²(d) is 0.01 µs² at the last line, and the
    rows are approached by halves.  The answer is the landing one's."""
    from rietx.optimize import lm

    d_111 = A_GEN / np.sqrt(3.0)
    gamma = (8.0, 0.0, 0.0)
    fit = functools.partial(
        _moved_line_fit, (0,),
        dict(gam=gamma, sig=(0.0, 40.0, -40.0 / d_111 ** 2 + 0.01 / d_111 ** 4)),
        dict(gam=gamma, sig=(0.0, 60.0, -5.0)), SIGMA3[1:], off=0.0, cell_free=False)
    halves = fit()[1]
    floor = lm.LinearInequality.floor

    def landing(self, slack, after=None):
        return floor(dataclasses.replace(self, never_lands=False), slack, after)

    monkeypatch.setattr(lm.LinearInequality, "floor", landing)
    lands = fit()[1]
    assert halves.status == lands.status == "converged"
    assert halves.statistics.chi2 == pytest.approx(lands.statistics.chi2, abs=3e-3)


def test_a_block_that_never_lands_stops_at_half_its_slack():
    """The box-only step may go past the face by any amount: an interior row
    then lands on it, and one that never lands keeps half its slack."""
    from rietx.optimize.lm import LinearInequality

    slack, far = np.array([2.0, 0.0, -1.0]), np.array([-50.0, -50.0, -50.0])
    kw = dict(T=np.eye(3), c=np.zeros(3), interior=True)
    np.testing.assert_array_equal(LinearInequality(**kw).floor(slack, far), [0.0, 0.0, -1.0])
    np.testing.assert_array_equal(
        LinearInequality(**kw, never_lands=True).floor(slack, far), [1.0, 0.0, -1.0])
