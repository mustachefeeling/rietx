"""A stage that moves a cell angle keeps the flat-moment hold at its answer.

The flat-moment hold (#599) turns a moment onto its flat meridian and holds the
azimuth, and the answer asks again whether that azimuth is still flat.  The
moment frame is orthonormal in the unit-vector metric of the cell the stage
*started* at, while ``magnetic_f2`` reads the components through the live cell.
On main a stage that also freed the cell angle let the frame go stale: a turn
on the frame's coefficient sphere stopped being a rigid rotation, the flat
rotation about [111] read as moving the pattern (1.6e-5 of the modulus response
after a 2e-3° move, against the 1e-6 floor), the hold was released at the
answer, and the modulus came back with no esd or an esd of hundreds of μB.
Freeing only the cell length moves no angle, so that arm kept its hold.

The fixture is a synthetic NiO pattern on its rhombohedral subgroup R-3m:R
(a = 4.177/√2 Å), k = (½ ½ ½), BNS 2.7, with the published modulus and angle to
[111] of Pomjakushin (2024), *Acta Cryst. B* **80**, 385,
https://doi.org/10.1107/S205252062400756X: |m| = 1.94 μB at ψ = 71°.  CW neutrons
at 1.886 Å, Poisson noise.  R-3m:R keeps its threefold for any α, so the
rotation about [111] is flat whatever α the fit reaches.
"""

from __future__ import annotations

import dataclasses
import importlib
import math
from fractions import Fraction

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.magnetic.isotropy import candidates
from rietx.crystallography.magnetic.moments import (
    dofs_in_frame,
    moment_frame,
    moment_from_dofs,
    unit_metric,
)
from rietx.crystallography.magnetic.operators import (
    _crystalaxis_to_cartesian_matrix,
    moment_to_cartesian,
)
from rietx.crystallography.magnetic.supercell import magnetic_supercell
from rietx.model import compiled
from rietx.model.forward import compile_model
from rietx.optimize.least_squares import NonFiniteStop
from rietx.params.vector import ParameterTable
from rietx.refine import _flat_rotation_axis, _reframe_at_answer
from rietx.schemas.common import Parameter as P
from rietx.schemas.structure import Atom, Cell, Moment, Phase

LAM = 1.886
TT = np.arange(5.0, 160.0, 0.05)
SITE = "phases.0.atoms.0"
MOMENT = f"{SITE}.moment"
A = "phases.0.parent_cell.cell.a"
ALPHA = "phases.0.parent_cell.cell.alpha"
BASE = ["phases.*.scale", "instrument.background.c*"]
MOM = BASE + ["phases.*.atoms.*.moment.dof*"]
CODES = ("FLAT_DIRECTION", "MOMENT_UNSUPPORTED")
COMPONENTS = [f"{MOMENT}.crystalaxis_{k}" for k in "xyz"]

# the module fixture ``data`` is shared by every fit here (tests/CLAUDE.md
# § Shared fixtures)
pytestmark = pytest.mark.xdist_group("magnetic-flat-hold-live-cell")


def _child(alpha: float) -> Phase:
    """NiO on R-3m:R at ``alpha``, its BNS 2.7 child with a Ni2+ moment."""
    ar = 4.177 / 2 ** 0.5

    def atom(label, xyz):
        return Atom(label=label, species=label, x=P(value=xyz[0]), y=P(value=xyz[1]),
                    z=P(value=xyz[2]), occ=P(value=1.0), biso=P(value=0.3))

    parent = Phase(name="NiO", space_group="R -3 m:R",
                   cell=Cell(**{k: P(value=ar) for k in "abc"},
                             **{k: P(value=alpha) for k in ("alpha", "beta", "gamma")}),
                   atoms=[atom("Ni", (0, 0, 0)), atom("O", (0.5, 0.5, 0.5))])
    half = (Fraction(1, 2),) * 3
    group = next(c for c in candidates(parent.space_group, (0, 0, 0), half).candidates
                 if c.bns_number == "2.7")
    return magnetic_supercell(parent, group, magnetic_species="Ni", ion="Ni2+",
                              magnitude=2.0).phase


def _with_moment(phase: Phase, components) -> Phase:
    phase = phase.model_copy(deep=True)
    g = phase.atoms[0].moment.g
    phase.atoms[0].moment = Moment.from_values(tuple(map(float, components)), "Ni2+",
                                               vary=True)
    phase.atoms[0].moment.g = g
    return phase


def _cell6(phase: Phase):
    return tuple(float(getattr(phase.cell, k).value)
                 for k in ("a", "b", "c", "alpha", "beta", "gamma"))


def _axis_111(cell):
    """[111] of the cubic parent, a lattice direction of the child, in Cartesian."""
    return (_crystalaxis_to_cartesian_matrix(cell) * np.array(cell[:3])) @ np.array(
        [-0.5, 1.0, 1.0])


def _truth_components(phase: Phase, psi=71.0, azimuth=30.0, mu=1.94):
    cell = _cell6(phase)
    u = _axis_111(cell)
    u /= np.linalg.norm(u)
    t = np.cross(u, [0.0, 0.0, 1.0])
    t /= np.linalg.norm(t)
    w = np.cross(u, t)
    ps, az = math.radians(psi), math.radians(azimuth)
    m = mu * (math.cos(ps) * u + math.sin(ps) * (math.cos(az) * t + math.sin(az) * w))
    basis = np.column_stack([moment_to_cartesian(e, cell) for e in np.eye(3)])
    return np.linalg.solve(basis, m)


def _psi(components, cell) -> float:
    m = moment_to_cartesian(np.asarray(components, float), cell)
    u = _axis_111(cell)
    return math.degrees(math.acos(min(1.0, abs(m @ u) / np.linalg.norm(m)
                                      / np.linalg.norm(u))))


def _pattern(instrument, seed) -> rx.PatternData:
    start = _child(60.0)
    truth = rx.Structure(phases=[_with_moment(start, _truth_components(start))])
    blank = rx.PatternData(two_theta=TT.tolist(), intensity=[1.0] * len(TT))
    table = ParameterTable(truth, instrument)
    y = np.asarray(compile_model(truth, instrument, blank, mode="rietveld").evaluate(
        table.decode(table.x0())))
    counts = np.random.default_rng(seed).poisson(y + 20.0).astype(float)
    return rx.PatternData(two_theta=TT.tolist(), intensity=counts.tolist())


@pytest.fixture(scope="module")
def data():
    return _pattern(rx.Instrument.constant_wavelength_neutron(LAM), seed=3)


def _plan(extra):
    """scale → moment → a third stage that adds ``extra``: the hold acts at
    the third stage's start, and the answer asks whether it still holds."""
    return rx.RefinementPlan(stages=[rx.Stage("scale", BASE), rx.Stage("moment", MOM),
                                     rx.Stage("third", MOM + extra)])


def _fit(data, alpha0, extra, *, auto_intervals=True, plan=None):
    ref = rx.Refinement(rx.Structure(phases=[_with_moment(_child(alpha0), (3.0, 0.2, 0.2))]),
                        rx.Instrument.constant_wavelength_neutron(LAM))
    ref._auto_intervals = auto_intervals
    return ref, ref.fit(data, plan=plan or _plan(extra))


def _rows(result):
    return {p.path: p for p in result.parameters}


@pytest.mark.parametrize(("alpha0", "extra"), [
    (60.0, [ALPHA]),
    (60.0, [A, ALPHA]),       # α moves -1.5e-4°: released on main
    (60.002, [ALPHA]),        # α moves -2e-3°: released on main, esd 554 μB
    (60.002, [A, ALPHA]),     # released on main, esd 812 μB
])
def test_a_stage_that_frees_the_angle_keeps_the_hold(data, alpha0, extra):
    """The azimuth stays held at the answer, the modulus keeps a real esd, and
    the report says nothing about a flat direction or an unsupported moment."""
    ref, result = _fit(data, alpha0, extra)
    stage = result.stages[-1]
    assert stage.held == [f"{MOMENT}.dof2"], stage.held
    assert stage.released == []
    assert set(stage.moment_flat_axes) == {SITE}
    row = _rows(result)[f"{MOMENT}.dof0"]
    assert row.stderr is not None and row.stderr < 0.02, row.stderr
    assert row.value == pytest.approx(1.94, abs=3 * row.stderr)
    assert not {d.code for d in result.diagnostics} & set(CODES)
    fitted = ref.fitted_structure.phases[0]
    assert _psi(fitted.atoms[0].moment.values(), _cell6(fitted)) == pytest.approx(71.0, abs=1.0)


def test_a_hold_through_variables_is_asked_in_the_answer_s_frame(data):
    """Review of #2271, item 3: the reframe gate reads columns by their reach.

    Both angles driven by ``vars.theta`` and ``vars.phi``: the hold holds
    ``vars.phi`` and the free path is ``vars.theta``, so no angle *name* is
    free or held.  Read by name, the gate skipped the answer's reframe, the
    release question ran in a frame α had left non-orthonormal, read the
    flat rotation as visible and let ``vars.phi`` go, and the modulus came
    back with no esd.  Read through ``entry_reach``, the hold stays.
    """
    from rietx.refine import _asks_moment_angle

    ref = rx.Refinement(rx.Structure(phases=[_with_moment(_child(60.002), (3.0, 0.2, 0.2))]),
                        rx.Instrument.constant_wavelength_neutron(LAM))
    stated = {r.path: r.value for r in ref.parameters()}
    for dof, name in (("dof1", "theta"), ("dof2", "phi")):
        ref.add_variable(name, stated[f"{MOMENT}.{dof}"], vary=True)
        ref.tie(f"{MOMENT}.{dof}", f"vars.{name}")
    reach = ref._working_table().entry_reach()
    moment = BASE + [f"{MOMENT}.dof0", "vars.*"]
    result = ref.fit(data, plan=rx.RefinementPlan(stages=[
        rx.Stage("scale", BASE), rx.Stage("moment", moment),
        rx.Stage("third", moment + [ALPHA])]))
    stage = result.stages[-1]
    assert stage.held == ["vars.phi"], stage.held
    assert stage.released == []
    assert stage.moment_turned == [SITE]
    row = _rows(result)[f"{MOMENT}.dof0"]
    assert row.stderr is not None and row.stderr < 0.02, row.stderr
    assert not {d.code for d in result.diagnostics} & set(CODES)
    # the gate itself: by name it asks nothing, by reach it asks
    assert not _asks_moment_angle(["vars.theta"], ["vars.phi"])
    assert _asks_moment_angle(["vars.theta"], ["vars.phi"], reach)


def test_the_modulus_is_the_moment_at_the_cell_the_stage_hands_on(data):
    """The answer's frame is built at the answer's cell, so the modulus DOF is
    |m| there: on main a 2e-3° move left them 3e-5 of |m| apart (8e-3° left
    4.8944 against 4.8937 μB)."""
    ref, result = _fit(data, 60.002, [A, ALPHA])
    fitted = ref.fitted_structure.phases[0]
    m = np.asarray(fitted.atoms[0].moment.values(), float)
    modulus = float(np.sqrt(m @ unit_metric(_cell6(fitted)) @ m))
    assert abs(_rows(result)[f"{MOMENT}.dof0"].value) == pytest.approx(modulus, rel=1e-7)


@pytest.mark.parametrize(("alpha0", "pinned"), [
    (60.0, (1.9433877229878018, 0.008239656384349398, 2.4627322813512844)),
    (60.002, (1.9416405818489266, 0.011265120451588747, 2.4915933240613497)),
])
def test_freeing_only_the_length_moves_no_number(data, alpha0, pinned, monkeypatch):
    """The positive arm: a length moves no angle and so no frame.  No answer is
    reframed, so no stage solves again, and the numbers are main's (3afd015d9,
    darwin/arm64, compiled tier on, declared here as tests/CLAUDE.md § Quoting
    numbers asks; the tolerance is for another platform's libm, far looser
    than bit-identity and far tighter than the hold's release moved them)."""
    refine = importlib.import_module("rietx.refine")  # the module; rx.refine is a verb
    monkeypatch.setattr(compiled, "_ENABLED", True)  # ``compiled.set_enabled(True)``, undone

    reframed: list[list[str]] = []
    real = refine._reframe_at_answer

    def spy(*args):
        reframed.append(real(*args))
        return reframed[-1]

    monkeypatch.setattr(refine, "_reframe_at_answer", spy)
    _ref, result = _fit(data, alpha0, [A])
    assert reframed and not any(reframed), reframed
    assert result.stages[-1].held == [f"{MOMENT}.dof2"]
    rows = _rows(result)
    got = (rows[f"{MOMENT}.dof0"].value, rows[f"{MOMENT}.dof0"].stderr,
           rows[f"{MOMENT}.dof1"].value)
    np.testing.assert_allclose(got, pinned, rtol=1e-6)


def test_the_probe_at_the_answer_agrees_with_a_fresh_compile():
    """The mechanism, without a fit: α moves 2e-3° after the compile.

    The stage's own model, with its frame from the compile-time cell, no
    longer finds the flat axis (the defect, and this test's positive arm); a
    fresh compile at the moved cell does; after ``_reframe_at_answer`` the
    stage's model gives the fresh compile's axis, and the pattern has not
    moved, since the components are what the reframe keeps.
    """
    start = _child(60.0)
    structure = rx.Structure(phases=[_with_moment(start, _truth_components(start))])
    instrument = rx.Instrument.constant_wavelength_neutron(LAM)
    grid = rx.PatternData(two_theta=TT.tolist(), intensity=[1.0] * len(TT))
    table = ParameterTable(structure, instrument)
    table.set_vary([f"{MOMENT}.dof*", ALPHA], True)
    model = compile_model(structure, instrument, grid, mode="rietveld")
    table.push_moment_frames(model)

    by_path = {e.path: e for e in table.entries}
    by_path[ALPHA].value = 60.002
    table.refresh_ties()
    values = table.decode(table.x0())
    assert values["phases.0.cell.alpha"] != pytest.approx(_cell6(start)[3], abs=1e-6)
    y_before = np.asarray(model.evaluate(values))
    assert _flat_rotation_axis(model, values, MOMENT) is None

    moved = structure.model_copy(deep=True)
    table.apply_to_models(moved, instrument.model_copy(deep=True))
    fresh_table = ParameterTable(moved, instrument)
    fresh = compile_model(moved, instrument, grid, mode="rietveld")
    fresh_table.push_moment_frames(fresh)
    fresh_axis = _flat_rotation_axis(fresh, fresh_table.decode(fresh_table.x0()), MOMENT)
    assert fresh_axis is not None

    assert _reframe_at_answer(model, table, [f"{MOMENT}.dof2"]) == [SITE]
    values = table.decode(table.x0())
    np.testing.assert_allclose(np.asarray(model.evaluate(values)), y_before,
                               rtol=1e-10, atol=1e-9 * float(np.max(y_before)))
    axis = _flat_rotation_axis(model, values, MOMENT)
    assert axis is not None
    assert abs(float(axis @ fresh_axis)) == pytest.approx(1.0, abs=1e-6)
    np.testing.assert_allclose(table.moment_frames()[SITE],
                               fresh_table.moment_frames()[SITE], atol=1e-12)


def test_the_joint_path_keeps_the_hold_too():
    """The joint runner asks the same question of the same frame: two neutron
    histograms, α seeded 2e-3° off and freed.  On main nothing was held at the
    answer and the modulus came back with no esd."""
    instruments = [rx.Instrument.constant_wavelength_neutron(LAM),
                   rx.Instrument.constant_wavelength_neutron(2.45)]
    patterns = [_pattern(ins, seed) for ins, seed in zip(instruments, (3, 4), strict=True)]
    joint = rx.JointRefinement(
        rx.Structure(phases=[_with_moment(_child(60.002), (3.0, 0.2, 0.2))]), instruments)
    result = joint.fit(patterns, plan=_plan([ALPHA]))
    assert result.stages[-1].held == [f"{MOMENT}.dof2"], result.stages[-1].held
    row = _rows(result)[f"{MOMENT}.dof0"]
    assert row.stderr is not None and row.stderr < 0.02, row.stderr
    assert not {d.code for d in result.diagnostics} & set(CODES)


def _modulus_gap(ref, result) -> float:
    """|dof0| against |m| of the written-back components at the written-back
    cell: zero wherever the frame is orthonormal at the cell handed on."""
    fitted = ref.fitted_structure.phases[0]
    m = np.asarray(fitted.atoms[0].moment.values(), float)
    modulus = float(np.sqrt(m @ unit_metric(_cell6(fitted)) @ m))
    return abs(abs(_rows(result)[f"{MOMENT}.dof0"].value) - modulus)


def _third_stage_patched(data, monkeypatch, second_call, *, plan=None):
    """``_fit`` from α 60.7 freeing α, with the third stage's second solve
    replaced by ``second_call(real, model, table, **kwargs)``; returns the
    refinement, the result, and the third stage's start values and frames.
    ``plan`` replaces `_plan`'s three stages."""
    refine = importlib.import_module("rietx.refine")
    real = refine.run_least_squares
    starts: list[tuple[dict[str, float], dict[str, np.ndarray]]] = []

    def solve(model, table, **kwargs):
        if kwargs.get("stage") != "third":
            return real(model, table, **kwargs)
        starts.append((table.decode(table.x0()), table.moment_frames()))
        if len(starts) == 1:
            return real(model, table, **kwargs)
        return second_call(real, model, table, **kwargs)

    monkeypatch.setattr(refine, "run_least_squares", solve)
    # Neither caller reads an interval; at α 60.7 the automatic profile interval
    # would refit two moment DOFs and cost ~25 s (as ``Refinement._trial`` does).
    ref, result = _fit(data, 60.7, [ALPHA], auto_intervals=False, plan=plan)
    assert len(starts) == 2, "the answer's reframe bought no second solve"
    return ref, result, starts[0]


def test_a_second_solve_stopped_non_finite_puts_the_frame_back_too(data, monkeypatch):
    """Review of #1908, item 1, as measured there: the third stage's second
    solve reports a non-finite stop, so every path goes back to where the
    stage found it, and the frame goes back with the values.  The written-back
    moment is the stage start's and the modulus DOF is |m| at the restored
    cell; with the start's DOFs read through the answer's frame they were
    8.1e-4 μB apart."""
    def stopped(real, model, table, **kwargs):
        outcome = real(model, table, **kwargs)
        return dataclasses.replace(outcome, non_finite=NonFiniteStop(
            "jacobian", (), tuple(table.free_paths)))

    ref, result, (start, frames) = _third_stage_patched(data, monkeypatch, stopped)
    assert "STAGE_NOT_FINITE" in {d.code for d in result.diagnostics}
    fitted = ref.fitted_structure.phases[0]
    assert fitted.parent_cell.cell.alpha.value == start[ALPHA]
    np.testing.assert_allclose(
        fitted.atoms[0].moment.values(),
        moment_from_dofs(frames[SITE], [start[f"{MOMENT}.dof{k}"] for k in range(3)]),
        rtol=1e-12, atol=1e-14)
    assert _modulus_gap(ref, result) < 1e-12


def test_a_cell_put_back_after_the_second_solve_rebuilds_the_frame(data, monkeypatch):
    """Review of #1908, item 1, the cell runaway reset after the second
    solve: α goes back where the stage found it and the moment stays, so
    the answer's frame, built at another cell, is rebuilt at the restored
    one, and the modulus DOF is |m| there."""
    def escaped(real, model, table, **kwargs):
        outcome = real(model, table, **kwargs)
        theta = np.array(outcome.theta, dtype=np.float64)
        theta[table.free_paths.index(ALPHA)] += 10.0  # past CELL_SAFETY_ANGLE_DEG
        return dataclasses.replace(outcome, theta=theta)

    ref, result, (start, _) = _third_stage_patched(data, monkeypatch, escaped)
    assert "CELL_RUNAWAY" in {d.code for d in result.diagnostics}
    assert ref.fitted_structure.phases[0].parent_cell.cell.alpha.value == start[ALPHA]
    assert _modulus_gap(ref, result) < 1e-12


def _cell_of(values):
    return [values[f"phases.0.cell.{k}"] for k in ("a", "b", "c", "alpha", "beta", "gamma")]


def test_a_restore_reads_the_start_values_in_the_start_frames():
    """The restore itself, without a fit, for the collapse's partial restore
    and the cell-only one: α moved 0.7° and the frame was rebuilt there.  A
    polar angle put back is the start's angle in the start's frame, the rest
    of the moment kept; a cell put back alone takes the frame back to the
    start cell's, the moment kept.  Where no frame was rebuilt, the restore
    only writes."""
    start_phase = _child(60.0)
    structure = rx.Structure(phases=[_with_moment(start_phase,
                                                  _truth_components(start_phase))])
    instrument = rx.Instrument.constant_wavelength_neutron(LAM)

    def table_at_start():
        table = ParameterTable(structure, instrument)
        table.set_vary([f"{MOMENT}.dof*", ALPHA], True)
        return table, table.decode(table.x0()), table.moment_frames()

    def moved():
        table, start, frames = table_at_start()
        by_path = {e.path: e for e in table.entries}
        by_path[ALPHA].value = 60.7
        by_path[f"{MOMENT}.dof2"].value += 0.3
        table.refresh_ties()
        assert table.reframe_moments_at_values() == [SITE]
        return table, start, frames

    def components(table):
        by_path = {e.path: e for e in table.entries}
        return np.array([by_path[c].value for c in COMPONENTS])

    # a polar angle restored, the cell left where the answer has it
    table, start, frames = moved()
    table._refresh_moment_components()
    in_start = dofs_in_frame(frames[SITE], components(table))
    want = moment_from_dofs(frames[SITE],
                            [in_start[0], start[f"{MOMENT}.dof1"], in_start[2]])
    assert table.restore_stage_start(start, [f"{MOMENT}.dof1"], frames)
    after = table.decode(table.x0())
    assert after[ALPHA] == 60.7
    np.testing.assert_allclose(components(table), want, rtol=1e-12, atol=1e-14)
    held = table.moment_frames()[SITE]
    np.testing.assert_allclose(held, moment_frame(held, _cell_of(after)), atol=1e-12)

    # the cell alone restored: the moment kept, its frame the start cell's
    table, start, frames = moved()
    table._refresh_moment_components()
    before = components(table)
    assert table.restore_stage_start(start, [ALPHA], frames)
    after = table.decode(table.x0())
    m = components(table)
    np.testing.assert_allclose(m, before, rtol=1e-12, atol=1e-14)
    np.testing.assert_allclose(table.moment_frames()[SITE], frames[SITE], atol=1e-12)
    assert abs(after[f"{MOMENT}.dof0"]) == pytest.approx(
        float(np.sqrt(m @ unit_metric(_cell_of(after)) @ m)), rel=1e-12)

    # no frame rebuilt since the start: the values are written, no frame moves
    table, start, frames = table_at_start()
    {e.path: e for e in table.entries}[ALPHA].value = 60.7
    table.refresh_ties()
    assert table.restore_stage_start(start, [ALPHA], frames) == []
    assert table.moment_frames()[SITE] is frames[SITE]
    assert table.decode(table.x0())[ALPHA] == start[ALPHA]


def test_the_joint_second_solve_stopped_non_finite_puts_the_frame_back_too(monkeypatch):
    """The joint runner's restore to the stage start
    (``joint._restore_stage_start``), as the single runner's: two patterns,
    α seeded at 60.7 and freed, the third stage's second solve stopped."""
    jointmod = importlib.import_module("rietx.joint")
    real = jointmod.run_multi_least_squares
    starts: list[list[dict[str, float]]] = []
    frames: list[list[dict[str, np.ndarray]]] = []

    def solve(models, mtable, **kwargs):
        if kwargs.get("stage") != "third":
            return real(models, mtable, **kwargs)
        starts.append(mtable.decode(mtable.x0()))
        frames.append([t.moment_frames() for t in mtable.tables])
        outcome = real(models, mtable, **kwargs)
        if len(starts) == 1:
            return outcome
        return dataclasses.replace(outcome, non_finite=NonFiniteStop(
            "jacobian", (), tuple(mtable.free_paths)))

    monkeypatch.setattr(jointmod, "run_multi_least_squares", solve)
    instruments = [rx.Instrument.constant_wavelength_neutron(LAM),
                   rx.Instrument.constant_wavelength_neutron(2.45)]
    patterns = [_pattern(ins, seed) for ins, seed in zip(instruments, (3, 4), strict=True)]
    joint = rx.JointRefinement(
        rx.Structure(phases=[_with_moment(_child(60.7), (3.0, 0.2, 0.2))]), instruments)
    result = joint.fit(patterns, plan=_plan([ALPHA]))
    assert len(starts) == 2, "the answer's reframe bought no second solve"
    assert "STAGE_NOT_FINITE" in {d.code for d in result.diagnostics}
    for h, table in enumerate(joint.mtable.tables):
        values = table.decode(table.x0())
        start, frame = starts[0][h], frames[0][h][SITE]
        m = moment_from_dofs(table.moment_frames()[SITE],
                             [values[f"{MOMENT}.dof{k}"] for k in range(3)])
        np.testing.assert_allclose(
            m, moment_from_dofs(frame, [start[f"{MOMENT}.dof{k}"] for k in range(3)]),
            rtol=1e-12, atol=1e-14)
        assert abs(values[f"{MOMENT}.dof0"]) == pytest.approx(
            float(np.sqrt(m @ unit_metric(_cell_of(values)) @ m)), rel=1e-12)


def test_a_collapse_that_puts_the_cell_back_turns_about_the_axis_it_found(data, monkeypatch):
    """Review of #1908, round 3 (follow-up): the single runner's collapse
    finds a flat combination in the answer's frame, and the same restore puts
    the phase's cell back, so the frame is rebuilt at the start cell before
    the turn.  The axis is carried across as a lattice direction (not in
    crystal-axis components alone), so the turn is about [111] in the
    restored frame and the record names [111].

    The collapse is forced: the third stage's start-of-stage hold is turned
    off, so both angles run free while α moves from 60.7°, and the answer's
    phase collapse also puts α back.  The moment is first freed in that stage,
    so it starts off the flat meridian: a stage before it would have turned it
    there already, and the moment written back would then say nothing about
    this turn.  Read uncarried in the start frame, the axis is 0.005° off: the
    turn misses the floor and is refused, and the moment stays 0.17 off the
    meridian's plane (the sine of the angle).
    """
    refine = importlib.import_module("rietx.refine")
    real_hold = refine._hold_flat_moments
    real_unsupported = refine._unsupported_phase_paths

    def hold(model, table):
        if ALPHA in table.free_paths:
            return [], {}, {}, {}
        return real_hold(model, table)

    def unsupported(model, table, *args, **kwargs):
        found = real_unsupported(model, table, *args, **kwargs)
        if kwargs.get("at_answer") and ALPHA in table.free_paths:
            return [*found, ALPHA]
        return found

    monkeypatch.setattr(refine, "_hold_flat_moments", hold)
    monkeypatch.setattr(refine, "_unsupported_phase_paths", unsupported)
    ref, result, (start, frames) = _third_stage_patched(
        data, monkeypatch, lambda real, model, table, **kwargs: real(model, table, **kwargs),
        plan=rx.RefinementPlan(stages=[rx.Stage("scale", BASE),
                                       rx.Stage("third", MOM + [ALPHA])]))
    stage = result.stages[-1]
    assert f"{MOMENT}.dof2" in stage.held and ALPHA in stage.held, stage.held
    fitted = ref.fitted_structure.phases[0]
    assert fitted.parent_cell.cell.alpha.value == start[ALPHA]
    cell = _cell6(fitted)
    u = _axis_111(cell)
    u /= np.linalg.norm(u)
    recorded = moment_to_cartesian(np.asarray(stage.moment_flat_axes[SITE], float), cell)
    assert abs(float(recorded @ u)) / np.linalg.norm(recorded) == pytest.approx(1.0, abs=1e-6)
    assert stage.moment_turned == [SITE], stage.moment_turned
    # on the meridian through [111] and the frame's pole: the held azimuth's
    # tangent is the flat rotation, and the polar angle the second solve frees
    # keeps the moment in that plane
    m = moment_to_cartesian(np.asarray(fitted.atoms[0].moment.values(), float), cell)
    pole = moment_to_cartesian(moment_from_dofs(frames[SITE], [1.0, 0.0, 0.0]), cell)
    pole /= np.linalg.norm(pole)
    off_plane = abs(float(np.linalg.det(np.column_stack([m / np.linalg.norm(m), u, pole]))))
    assert off_plane < 1e-6, off_plane


# ---------------------------------------------------------------------------
# a collapse puts the whole moment direction back
# ---------------------------------------------------------------------------
def _blank(seed, n=1):
    """``n`` patterns with no phase in them: Poisson counts of mean 20."""
    rng = np.random.default_rng(seed)
    return [rx.PatternData(two_theta=TT.tolist(), intensity=rng.poisson(
        np.full(len(TT), 20.0)).astype(float).tolist()) for _ in range(n)]


def _collapse(monkeypatch, seed, alpha0, *, joint=False, scale=1.0, variables=(),
              turn_off=(), patterns=None, second=None):
    """One stage freeing scale, moment and α.  Returns the stage's result and
    each solve's start as ``(moment components, frames, free paths)``, then the
    refinement.  ``second(outcome, table)`` replaces the second solve's outcome.
    ``variables`` names the angles a caller's ``vars.X`` drives."""
    module = importlib.import_module("rietx.joint" if joint else "rietx.refine")
    solver = "run_multi_least_squares" if joint else "run_least_squares"
    real = getattr(module, solver)
    starts = []

    def solve(model, table, **kwargs):
        own = table.tables[0] if joint else table
        values, frames = own.decode(own.x0()), own.moment_frames()
        starts.append((moment_from_dofs(
            frames[SITE], [values[f"{MOMENT}.dof{k}"] for k in range(3)]),
            _cell_of(values), list(table.free_paths)))
        outcome = real(model, table, **kwargs)
        return second(outcome, table) if second and len(starts) == 2 else outcome

    monkeypatch.setattr(module, solver, solve)
    structure = rx.Structure(phases=[_with_moment(
        _child(alpha0), scale * np.array([3.0, 0.2, 0.2]))])
    instruments = [rx.Instrument.constant_wavelength_neutron(lam) for lam in (LAM, 2.45)]
    if joint:
        ref = rx.JointRefinement(structure, instruments)
        data = patterns or _blank(seed, 2)
    else:
        ref = rx.Refinement(structure, instruments[0], history=False)
        ref._auto_intervals = False
        data = (patterns or _blank(seed))[0]
    free = BASE + [f"{MOMENT}.dof{k}" for k in range(3) if k not in variables]
    for k in variables:
        stated = {p.path: p.value for p in ref.parameters()}[f"{MOMENT}.dof{k}"]
        ref.add_variable(f"angle{k}", stated, vary=True)
        ref.tie(f"{MOMENT}.dof{k}", f"vars.angle{k}")
        free.append(f"vars.angle{k}")
    result = ref.fit(data, plan=rx.RefinementPlan(
        stages=[rx.Stage("all", free + [ALPHA], turn_off=list(turn_off))]))
    return result.stages[-1], starts, ref


def _assert_restarts_at_the_start(stage, starts):
    assert f"{MOMENT}.dof0" in stage.collapsed, stage.collapsed
    assert len(starts) == 2
    (start, cell, _), (again, cell2, free) = starts
    assert _psi(again, cell2) == pytest.approx(_psi(start, cell), abs=1e-6)
    np.testing.assert_allclose(again, start, rtol=1e-9, atol=1e-12 * np.linalg.norm(start))
    # and the second solve moves nothing of the phase the data cannot see
    assert not [p for p in free if ".moment." in p or p.startswith("vars.")], free


@pytest.mark.parametrize("alpha0", [60.0, 60.7])
def test_a_phase_that_collapses_gets_its_whole_moment_back(monkeypatch, alpha0):
    """Six blank patterns: the phase looks visible at its seed and collapses at
    the answer, which puts it back where the stage found it.  The azimuth is held
    from the stage start and is not one of the columns that refined, so the
    restore left it where the answer had it: with seeds 2 and 5 from 60.0° and
    seed 2 from 60.7° that is π away, and the moment came back at 6.5° to [111]
    instead of 32.5°, an angle the pattern does see."""
    for seed in range(6):
        with monkeypatch.context() as patch:
            stage, starts, ref = _collapse(patch, seed, alpha0)
        _assert_restarts_at_the_start(stage, starts)
        fitted = ref.fitted_structure.phases[0]
        assert _psi(fitted.atoms[0].moment.values(), _cell6(fitted)) == pytest.approx(
            {60.0: 32.47, 60.7: 32.87}[alpha0], abs=0.01), seed
        # the start's turn stands, and no path is on a record twice
        assert stage.moment_turned == [SITE]
        assert len(set(stage.held)) == len(stage.held), stage.held
        assert len(set(stage.collapsed)) == len(stage.collapsed), stage.collapsed


@pytest.mark.parametrize("variables", [(2,), (1, 2)])
def test_the_direction_goes_back_through_the_variable_that_drives_it(monkeypatch, variables):
    """The turn writes a caller's ``vars.X`` where one drives an angle, so the
    restore writes it too: the tied angle alone would follow its tie back."""
    stage, starts, ref = _collapse(monkeypatch, 2, 60.0, variables=variables)
    _assert_restarts_at_the_start(stage, starts)
    assert "vars.angle2" in stage.held


def test_an_azimuth_the_plan_turned_off_goes_back_too(monkeypatch):
    """No turn runs here: the polar angle crosses zero and the commit restates
    the moment with the azimuth π further on.  The polar angle alone put back
    left a moment the stage never started from."""
    stage, starts, _ = _collapse(monkeypatch, 2, 60.7, turn_off=[f"{MOMENT}.dof2"])
    _assert_restarts_at_the_start(stage, starts)
    assert stage.moment_turned == []


def _refuse_the_start_turn(monkeypatch, joint=False):
    """The stage start's turn refused, as it is where a small moment reads
    roundoff on both sides of the floor.  Returns the sites each later turn
    took."""
    module = importlib.import_module("rietx.joint" if joint else "rietx.refine")
    name = "_turn_flat_axes_multi" if joint else "_turn_onto_meridians"
    real, asked, turned = getattr(module, name), [], []

    def turn(models, table, axes):
        if axes:
            asked.append(axes)
            if len(asked) == 1:
                return [] if joint else {}
        found = real(models, table, axes)
        turned.extend(found)
        return found

    monkeypatch.setattr(module, name, turn)
    return turned


def test_a_turn_the_collapse_undoes_is_not_recorded(monkeypatch):
    """Refused at the stage start, the turn is made at the answer.  The collapse
    puts the direction back, so no turn stands."""
    turned = _refuse_the_start_turn(monkeypatch)
    stage, starts, _ = _collapse(monkeypatch, 0, 60.0)
    assert turned == [SITE]
    _assert_restarts_at_the_start(stage, starts)
    assert stage.moment_turned == []


def test_a_collapsed_phase_keeps_the_direction_it_held(monkeypatch):
    """Both angles held at the stage start, as a modulus under the floor leaves
    them.  At the answer the polar angle reads as seen and was released, in a
    phase the same answer found collapsed: the second solve refined it.  The
    hold is made here, since a modulus that small sits on roundoff."""
    refine = importlib.import_module("rietx.refine")
    angles = [f"{MOMENT}.dof1", f"{MOMENT}.dof2"]

    def hold(model, table):
        table.set_vary(angles, False)
        return list(angles), {}, {}, {}

    monkeypatch.setattr(refine, "_hold_flat_moments", hold)
    stage, starts, _ = _collapse(monkeypatch, 0, 60.0)
    _assert_restarts_at_the_start(stage, starts)
    assert not stage.released and set(angles) <= set(stage.held)


def _stopped(outcome, table):
    return dataclasses.replace(outcome, non_finite=NonFiniteStop(
        "jacobian", (), tuple(table.free_paths)))


@pytest.mark.parametrize("joint", [False, True])
def test_a_turn_undone_by_a_stopped_solve_is_not_recorded(monkeypatch, joint):
    """The phase is there, and its moment is first turned at the answer.  The
    second solve then stops on a non-finite model, so every value goes back to
    the stage start, the turn with them, and the record names no turn."""
    instruments = [rx.Instrument.constant_wavelength_neutron(lam) for lam in (LAM, 2.45)]
    patterns = [_pattern(ins, seed) for ins, seed in zip(instruments, (3, 4), strict=True)]
    turned = _refuse_the_start_turn(monkeypatch, joint)
    stage, starts, _ = _collapse(monkeypatch, None, 60.0, joint=joint,
                                 patterns=patterns, second=_stopped)
    assert len(starts) == 2 and turned == [SITE], turned
    assert stage.moment_turned == []


@pytest.mark.parametrize("scale", [1.0, 1e-8])
def test_the_joint_runner_puts_the_whole_direction_back(monkeypatch, scale):
    """Two blank patterns.  The joint runner restored the polar angle beside an
    azimuth the commit had moved by π, and then released that azimuth: with its
    polar column gone it read as seen, and the second solve refined it alone in
    a phase no pattern shows."""
    for seed in range(3):
        with monkeypatch.context() as patch:
            stage, starts, _ = _collapse(patch, seed, 60.0, joint=True, scale=scale)
        _assert_restarts_at_the_start(stage, starts)
        assert f"{MOMENT}.dof2" in stage.held and not stage.released


#: a seed direction off the flat meridian (μB), from ``default_rng(0)``: at the
#: scales below its phase collapses in one place and is plain in another
OFF_MERIDIAN = np.array([0.2514604, -0.2642097, 1.2808453])


@pytest.mark.parametrize("scale", [1.0, 1e-12])
def test_a_variable_over_the_blank_patterns_leaves_the_moment_alone(scale):
    """Three patterns, the phase in the first, and one Biso equation over the
    other two.  Its coefficient is a shared column by name and moves only the
    blank patterns' rows, so its collapse is no news of the phase.  Read by name
    it kept the visible phase on a tiny seed's direction."""
    from rietx.schemas.parametric import ParametricEquation

    instruments = [rx.Instrument.constant_wavelength_neutron(lam)
                   for lam in (LAM, 2.45, 2.0)]
    biso = "phases.0.atoms.0.biso"
    ref = rx.JointRefinement(
        rx.Structure(phases=[_with_moment(_child(60.0), scale * OFF_MERIDIAN)]),
        instruments, declare=rx.Declaration(parametric=[ParametricEquation(
            name="b", target=biso, basis="constant", patterns=[1, 2])]))
    result = ref.fit([_pattern(instruments[0], 3), *_blank(11, 2)],
                     plan=rx.RefinementPlan(stages=[rx.Stage("all", MOM + [biso])]))
    collapsed = result.stages[-1].collapsed
    assert collapsed and all(p.startswith("vars.b") for p in collapsed), collapsed
    phase = ref.fitted_structures[0].phases[0]
    assert _psi(phase.atoms[0].moment.values(), _cell6(phase)) == pytest.approx(70.5, abs=0.3)


def test_a_joint_azimuth_a_visible_phase_follows_is_asked_again():
    """Phase 0 is absent and phase 1, in both patterns, takes its azimuth from
    it.  The hold's column moves both, so phase 0's collapse alone does not keep
    it: it is asked again at the answer, and released for the phase that is
    there."""
    ghost = _child(60.0)
    ghost.name = "ghost"
    for cell in (ghost.cell, ghost.parent_cell.cell):
        for k in "abc":
            getattr(cell, k).value *= 1.05
    instruments = [rx.Instrument.constant_wavelength_neutron(lam) for lam in (LAM, 2.45)]
    ref = rx.JointRefinement(rx.Structure(phases=[
        _with_moment(ghost, OFF_MERIDIAN), _with_moment(_child(60.0), OFF_MERIDIAN)]),
        instruments)
    absent, there = (f"phases.{i}.atoms.0.moment.dof2" for i in (0, 1))
    ref.tie(there, absent)
    result = ref.fit([_pattern(ins, seed) for ins, seed in zip(instruments, (3, 4), strict=True)],
                     plan=rx.RefinementPlan(stages=[rx.Stage(
                         "all", MOM + ["phases.*.parent_cell.cell.alpha"])]))
    stage = result.stages[-1]
    assert "phases.0.atoms.0.moment.dof0" in stage.collapsed
    assert absent in stage.released and absent not in stage.held


@pytest.mark.parametrize("scale", [1.0, 1e-10])
def test_a_phase_one_pattern_shows_keeps_its_moment(monkeypatch, scale):
    """A joint fit with Biso per pattern, the phase in the first pattern only.
    The second pattern's own Biso collapses, and the shared moment must not go
    back with it: put back in the blank pattern's table alone it was two
    moments (scale 1), and not asked again at the answer it stayed on a tiny
    seed's direction, 25° from [111] against the truth's 71° (scale 1e-10)."""
    module = importlib.import_module("rietx.joint")
    real, starts = module.run_multi_least_squares, []

    def solve(models, mtable, **kwargs):
        starts.append([[t.decode(t.x0())[f"{MOMENT}.dof{k}"] for k in range(3)]
                       for t in mtable.tables])
        return real(models, mtable, **kwargs)

    monkeypatch.setattr(module, "run_multi_least_squares", solve)
    instruments = [rx.Instrument.constant_wavelength_neutron(lam) for lam in (LAM, 2.45)]
    biso = "phases.0.atoms.*.biso"
    ref = rx.JointRefinement(
        rx.Structure(phases=[_with_moment(_child(60.0), scale * OFF_MERIDIAN)]),
        instruments, declare=rx.Declaration(per_pattern=[biso]))
    result = ref.fit([_pattern(instruments[0], 3), _blank(11)[0]], plan=rx.RefinementPlan(
        stages=[rx.Stage("all", MOM + [biso])]))
    collapsed = result.stages[-1].collapsed
    assert collapsed and all(p.startswith("pattern.1.") for p in collapsed), collapsed
    for first, second in starts:
        assert first == second
    for structure in ref.fitted_structures:
        phase = structure.phases[0]
        assert _psi(phase.atoms[0].moment.values(), _cell6(phase)) == pytest.approx(
            70.5, abs=0.2)


@pytest.mark.parametrize("tied", ["both", "azimuth"])
def test_a_tie_to_a_visible_phase_keeps_its_direction_from_going_back(monkeypatch, tied):
    """Phase 0 is absent and phase 1 is there, their angles tied.  An entry goes
    back, and a hold is kept, only when everything it moves collapsed.  With both
    angles on one pair of variables the hold was kept for the absent phase and
    the visible one stayed at its seed's 25°; with the azimuth tied the visible
    phase's turn was undone beneath its turned polar angle."""
    refine = importlib.import_module("rietx.refine")
    real, starts = refine.run_least_squares, []

    def solve(model, table, **kwargs):
        starts.append(table.decode(table.x0()))
        return real(model, table, **kwargs)

    monkeypatch.setattr(refine, "run_least_squares", solve)
    ghost = _child(60.0)
    ghost.name = "ghost"
    for cell in (ghost.cell, ghost.parent_cell.cell):
        for k in "abc":
            getattr(cell, k).value *= 1.05
    instrument = rx.Instrument.constant_wavelength_neutron(LAM)
    seed = 1e-10 * OFF_MERIDIAN
    ref = rx.Refinement(rx.Structure(phases=[
        _with_moment(ghost, seed), _with_moment(_child(60.0), seed)]), instrument,
        history=False)
    ref._auto_intervals = False
    absent, there = (f"phases.{i}.atoms.0.moment" for i in (0, 1))
    free = BASE + [f"{absent}.dof0", f"{there}.dof0"]
    if tied == "both":
        stated = {p.path: p.value for p in ref.parameters()}
        for k in (1, 2):
            ref.add_variable(f"angle{k}", stated[f"{there}.dof{k}"], vary=True)
            for base in (absent, there):
                ref.tie(f"{base}.dof{k}", f"vars.angle{k}")
            free.append(f"vars.angle{k}")
    else:
        ref.tie(f"{absent}.dof2", f"{there}.dof2")
        free += [f"{there}.dof1", f"{there}.dof2", f"{absent}.dof1"]
    result = ref.fit(_pattern(instrument, 3), plan=rx.RefinementPlan(
        stages=[rx.Stage("all", free)]))
    stage = result.stages[-1]
    assert f"{absent}.dof0" in stage.collapsed and f"{there}.dof0" not in stage.collapsed
    if tied == "azimuth":
        # turned at the answer, and that turn stands: on the flat meridian
        assert stage.moment_turned == ["phases.1.atoms.0"]
        azimuth = starts[1][f"{there}.dof2"]
        assert abs(math.remainder(azimuth - math.pi / 6, math.pi)) < 1e-3, azimuth
    fitted = ref.fitted_structure.phases[1]
    assert _psi(fitted.atoms[0].moment.values(), _cell6(fitted)) == pytest.approx(
        70.6, abs=0.2)
