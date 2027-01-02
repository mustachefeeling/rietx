"""A plan that frees a magnetic width keeps the closing stage by default (#1850).

Ruled on #1708 (2026-11-19), before WP-2222 turned the closing stage off by
default: **a plan whose stages free ``magnetic_lor_size`` or
``magnetic_lor_strain`` keeps the closing stage at ``CLOSING_WINDOW_TOL``**,
as ``strategy.magnetic._close`` does, and an explicit
``closing_window_tol=None`` still turns it off.  The ground is
``MAGNETIC_SIZING_FLOOR``'s audit row: a width freed from zero is drawn on
windows sized at the 0.1° floor, which is safe "behind the closing stage
only".

The claim under test is the one the ruling buys: **with the closing stage the
answer does not depend on how the plan was staged.**  The three-step preset
and a one-stage plan freeing the same globs, both as a caller builds them,
land within the ruled start-test bar of the closing-stage answer.  The bar is
0.1 plain esd (``stderr_uncorrected``), the larger of the two arms' esds, on
every row but the background: the staged start test's bar (WP-2002, the sixth
round's Q2, ruled 2026-10-21; ``tests/test_staged_start_invariance.py``
``ESD_BAR``), stated before these fits were run.

**The control can fail.**  The one-stage plan with ``closing_window_tol=None``
passed explicitly runs no closing stage and must land outside the bar.  On
``main`` before this change both default arms ran that way, and #1850's
repro put the moment 0.10 esd (preset) and 0.22 esd (one stage, the
inflated esd) from the closing-stage answer.
"""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

import numpy as np
import pytest

import rietx as rx
from rietx.params.vector import ParameterTable
from rietx.schemas.plan import CLOSING_WINDOW_TOL, PlanSpec
from rietx.strategy.staged import (
    CLOSING_STAGE_NAME,
    MAGNETIC_WIDTH_STAGE_PATHS,
    PLAN_PRESETS,
    Stage,
)
from tests.test_magnetic import LAMBDA_CW
from tests.test_magnetic_width import SIZE, _mnf2

#: the ruled bar for a staged plan's start test, in plain esd (WP-2002, the
#: sixth round's Q2, 2026-10-21); the same number as
#: ``test_staged_start_invariance.ESD_BAR``
ESD_BAR = 0.1

_WIDTH_GLOBS = sorted({g for s in MAGNETIC_WIDTH_STAGE_PATHS for g in s})


def _one_stage(**kw) -> rx.RefinementPlan:
    """Every glob the preset frees, in one stage, as a caller writes it."""
    return rx.RefinementPlan(stages=[Stage("all_at_once", list(_WIDTH_GLOBS))], **kw)


# ======================================================== the plan's default

def _table(*, magnetic=True, source="neutron"):
    """The parameter table of a fit: MnF₂ (or its nuclear twin) on a source."""
    ph = _mnf2(magnetic=magnetic)
    ins = (rx.Instrument.constant_wavelength_neutron(LAMBDA_CW) if source == "neutron"
           else rx.Instrument.bragg_brentano())
    return ParameterTable(rx.Structure(phases=[ph]), ins)


def _settled(plan: rx.RefinementPlan, table) -> rx.RefinementPlan:
    """What a fit does first: settle an unset closing window from its table."""
    return plan._settled_for(table.would_move(plan._stage_globs()))


def test_the_preset_keeps_the_closing_stage_on_a_table_that_frees_a_width():
    plan = _settled(PLAN_PRESETS["magnetic_width"](), _table())
    assert plan.closing_window_tol == CLOSING_WINDOW_TOL
    assert plan.run_stages()[-1].name == CLOSING_STAGE_NAME
    assert plan.stage_window_tols()[-1] == CLOSING_WINDOW_TOL


@pytest.mark.parametrize("glob", [
    "phases.*.magnetic_lor_size", "phases.*.magnetic_lor_strain",
    "phases.0.magnetic_lor_size", "phases.*.magnetic_lor_*", "phases.*", "*"])
def test_a_glob_that_reaches_a_width_on_the_table_keeps_it(glob):
    plan = _settled(rx.RefinementPlan(stages=[Stage("w", [glob])]), _table())
    assert plan.closing_window_tol == CLOSING_WINDOW_TOL


@pytest.mark.parametrize("glob", ["*", "phases.*", "phases.0.*", "phases.*.*_strain",
                                  "phases.*.magnetic_lor_*"])
def test_a_glob_text_that_could_reach_a_width_frees_none_on_a_nuclear_table(glob):
    """Yue's ruling (#1854, 2026-12-07): the table decides, never the glob's
    text.  A nuclear phase carries no width row, so a catch-all reaches none and
    the fit keeps WP-2222's default.  (Before, ``*`` and ``phases.*`` gave the
    closing stage to every nuclear fit whose plan held one.)"""
    table = _table(magnetic=False)
    plan = _settled(rx.RefinementPlan(stages=[Stage("all", [glob])]), table)
    assert plan.closing_window_tol is None
    assert plan.closing_stage() is None


def test_a_width_the_pattern_cannot_draw_is_not_reached():
    """On an X-ray source the magnetic component is never drawn, so the table
    force-fixes both widths (WP-1073) and no glob frees them."""
    table = _table(source="xray")
    assert not any(p.endswith(("magnetic_lor_size", "magnetic_lor_strain"))
                   for p in table.would_free(["phases.*"]))
    plan = _settled(PLAN_PRESETS["magnetic_width"](), table)
    assert plan.closing_window_tol is None


def test_a_held_width_is_not_reached():
    table = _table()
    for path in ("phases.0.magnetic_lor_size", "phases.0.magnetic_lor_strain"):
        table.set_held([path], True)
    plan = _settled(PLAN_PRESETS["magnetic_width"](), table)
    assert plan.closing_window_tol is None


@pytest.mark.parametrize("name", ["mccusker_default", "mccusker_structural",
                                  "magnetic_structural", "profile_only"])
def test_a_shipped_plan_that_frees_no_width_keeps_the_wp2222_default(name):
    plan = _settled(PLAN_PRESETS[name](), _table())
    assert plan.closing_window_tol is None
    assert plan.closing_stage() is None


def test_an_explicit_value_is_never_settled():
    table = _table()
    off = _one_stage(closing_window_tol=None)
    assert _settled(off, table) is off and off.closing_stage() is None
    assert replace(PLAN_PRESETS["magnetic_width"](),
                   closing_window_tol=None).closing_stage() is None
    asked = rx.RefinementPlan(stages=[Stage("s", ["phases.*.scale"])],
                              closing_window_tol=2e-3)
    assert _settled(asked, _table(magnetic=False)).closing_window_tol == 2e-3


def test_an_unset_value_survives_a_copy_and_a_stage_added_in_place():
    """A copy (``replace``, a series' ladder) keeps ``"auto"``, not a number
    frozen before any table existed; and a stage appended in place
    (``examples/nac_11bm.py``) counts when the fit settles it."""
    plan = PLAN_PRESETS["mccusker_default"]()
    copy = replace(plan, correlation_guard=0.9)
    assert copy.closing_window_tol == "auto"
    plan.stages.append(Stage("magnetic_width", ["phases.*.magnetic_lor_size"]))
    for each in (plan, copy, replace(plan, correlation_guard=0.8)):
        assert _settled(each, _table()).closing_window_tol in (None, CLOSING_WINDOW_TOL)
    assert _settled(plan, _table()).closing_window_tol == CLOSING_WINDOW_TOL
    assert _settled(replace(plan, correlation_guard=0.8), _table()
                    ).closing_window_tol == CLOSING_WINDOW_TOL


def test_the_mirror_carries_auto_and_records_the_settled_number():
    """Both mirrors spell the unset value ``"auto"`` (#1854), so a document
    that omits it, or says ``auto``, settles from the table as code does; a
    fit records the number, and that record is a plan of its own."""
    table = _table()
    plan = PLAN_PRESETS["magnetic_width"]()
    preset = PlanSpec.from_plan(plan)
    assert preset.closing_window_tol == "auto"                     # nothing settled yet
    assert preset.to_plan() == plan and preset.preset_name() == "magnetic_width"
    assert PlanSpec.model_validate_json(preset.model_dump_json()) == preset
    settled = _settled(plan, table)
    spec = PlanSpec.from_plan(settled)
    assert spec.closing_window_tol == CLOSING_WINDOW_TOL
    assert PlanSpec.model_validate_json(spec.model_dump_json()) == spec
    assert spec.to_plan() == settled
    # matched by equality alone: the record names no preset (#1854)
    assert spec.preset_name() is None
    # a document that omits the field, or JSON with no key, reads "auto" and
    # settles as the code route does
    omitted = PlanSpec(stages=spec.stages)
    no_key = PlanSpec.model_validate({"stages": [s.model_dump() for s in spec.stages]})
    for doc in (omitted, no_key):
        assert doc.closing_window_tol == "auto"
        assert _settled(doc.to_plan(), table).closing_window_tol == CLOSING_WINDOW_TOL
    # the negative arm: an explicit null still declines it
    off = PlanSpec(stages=spec.stages, closing_window_tol=None)
    assert PlanSpec.model_validate_json(off.model_dump_json()).closing_window_tol is None
    assert _settled(off.to_plan(), table).closing_stage() is None
    assert PlanSpec.model_json_schema()["properties"]["closing_window_tol"]["default"] == "auto"


def test_a_nuclear_fit_with_a_catch_all_stage_runs_no_closing_stage():
    """End to end: the fit settles the field from its own table, so a nuclear
    fit with ``phases.*`` in a stage takes no closing stage, and records None."""
    from tests.test_schemas import make_lab6

    structure = make_lab6()
    structure.phases[0].scale.value = 1.0
    ins = rx.Instrument.constant_wavelength_neutron(LAMBDA_CW)
    ins.profile.u.value, ins.profile.w.value = 0.05, 0.03
    tt = np.arange(10.0, 120.0, 0.05)
    blank = rx.PatternData(two_theta=tt.tolist(), intensity=np.zeros_like(tt).tolist())
    y = np.asarray(rx.Refinement(structure.model_copy(deep=True),
                                 ins.model_copy(deep=True)).predict(blank))
    y = y / y.max() * 2.0e4 + 200.0
    data = rx.PatternData(two_theta=tt.tolist(), intensity=y.tolist(),
                          sigma=np.sqrt(y).tolist())
    ref = rx.Refinement(structure.model_copy(deep=True), ins.model_copy(deep=True))
    res = ref.fit(data, plan=rx.RefinementPlan(stages=[Stage("all", ["phases.*.scale"]),
                                                       Stage("catch", ["phases.*"])]))
    assert res.stages[-1].name != CLOSING_STAGE_NAME
    # what each step of the history says it ran at, a closing stage's 1e-3 included
    nodes = [n.action for n in ref.history.lineage(ref._head_id)
             if n.action.kind == "stage"]
    assert [(a.name, a.window_area_tol) for a in nodes] == [("all", None), ("catch", None)]


# ==================== a width tied to a freed variable moves (#1854, 2026-12-15)

SIZE_PATH = "phases.0.magnetic_lor_size"


def _follow(ref, by="tie"):
    """The magnetic size width made to follow ``vars.w``."""
    ref.add_variable("w", 0.0, min=0.0)
    if by == "tie":
        ref.tie(SIZE_PATH, {"vars.w": 1.0})
    else:
        ref.tie(SIZE_PATH, expression="2*w")
    return ref


def _tied_plan(**kw):
    """Everything the one-stage plan frees but the strain width, and the variable."""
    return rx.RefinementPlan(stages=[Stage("all_at_once", [
        "phases.*.scale", "instrument.background.c*", "phases.*.atoms.*.moment.dof*",
        "vars.*"])], **kw)


@pytest.mark.parametrize("by", ["tie", "expression"])
def test_a_width_that_follows_a_freed_variable_keeps_the_closing_stage(by):
    data, ins = _data_and_instrument()
    ref = _follow(rx.Refinement(rx.Structure(phases=[_mnf2()]), ins, history=False), by)
    table = ref._prepare_table(restore=False)
    globs = _tied_plan()._stage_globs()
    # no column of θ is a width, and the width moves all the same
    assert SIZE_PATH not in table.would_free(globs)
    moves = table.would_move(globs)
    assert SIZE_PATH in moves
    assert ref._settled_plan(_tied_plan()).closing_window_tol == CLOSING_WINDOW_TOL
    # with the variable left alone the width stands still
    still = rx.RefinementPlan(stages=[Stage("s", ["phases.*.scale", SIZE_PATH])])
    assert ref._settled_plan(still).closing_window_tol is None
    # one answer to "can this row move?": the table's own once the globs are freed
    table.set_vary(globs, True)
    assert moves == table.moving_paths


def test_a_tied_width_lands_on_the_closing_stage_answer():
    """Without the closing stage the width stopped 0.60 plain esd short of it."""
    data, ins = _data_and_instrument()

    def fit(**kw):
        start = _mnf2()
        start.scale.value = 0.02
        ref = _follow(rx.Refinement(rx.Structure(phases=[start]),
                                    ins.model_copy(deep=True), history=False))
        res = ref.fit(data, plan=_tied_plan(**kw))
        return res, {p.path: (p.value, p.stderr_uncorrected) for p in res.parameters}

    res, rows = fit()
    assert res.stages[-1].name == CLOSING_STAGE_NAME
    assert res.stages[-1].window_area_tol == CLOSING_WINDOW_TOL
    closed = fit(closing_window_tol=CLOSING_WINDOW_TOL)[1]
    assert _worst(rows, closed)[0] <= ESD_BAR
    declined = fit(closing_window_tol=None)[1]           # the control can fail
    assert _worst(declined, closed)[0] > ESD_BAR


@pytest.mark.parametrize("tied", [False, True], ids=["named", "tied"])
@pytest.mark.parametrize("mode", ["lebail", "pawley"])
def test_a_width_the_mode_holds_runs_no_closing_stage(mode, tied):
    """Le Bail and Pawley fix a magnetic width, so nothing there moves one.  A
    Le Bail fit whose width followed ``lor_size`` ran the closing stage, which
    moved ``lor_size`` by 2.4 plain esd."""
    data, ins = _data_and_instrument()
    ref = rx.Refinement(rx.Structure(phases=[_mnf2()]), ins, history=False)
    ref.set_vary(["*"], None)                            # the plan alone decides
    if tied:
        ref.tie(SIZE_PATH, {"phases.0.lor_size": 1.0})
    plan = rx.RefinementPlan(stages=[Stage("s", [
        "instrument.background.c*", "phases.*.cell.*", "phases.*.lor_size",
        *([] if tied else [SIZE_PATH])], max_iter=3)])
    res = ref.fit(data, mode=mode, plan=plan)
    assert [s.name for s in res.stages] == ["s"]
    # Rietveld draws it, so there the same plan closes
    assert [s.name for s in ref.fit(data, plan=plan).stages] == ["s", CLOSING_STAGE_NAME]


# =================== a plan nobody has settled does not list its stages (#1854)

@pytest.mark.parametrize("read", [
    "closing_stage", "run_stages", "stage_window_tols", "stage_lorentz_window_tols",
    "stage_ftols", "stage_shift_tols"])
def test_an_unsettled_plan_refuses_to_list_its_stages(read):
    plan = PLAN_PRESETS["magnetic_width"]()
    with pytest.raises(ValueError, match="closing_window_tol is 'auto'"):
        getattr(plan, read)()
    settled = getattr(_settled(plan, _table()), read)()
    if read != "closing_stage":
        assert len(settled) == len(plan.stages) + 1


def _window(tmp_path, monkeypatch):
    """A page on MnF₂ under ``magnetic_width``, whose runs are never started."""
    from rietx.gui.session import GuiSession

    data, ins = _data_and_instrument()
    start = _mnf2()
    start.scale.value = 0.02
    xye = tmp_path / "mnf2.xye"
    np.savetxt(xye, np.column_stack([data.two_theta, data.intensity,
                                     np.sqrt(np.maximum(data.intensity, 1.0))]))
    project = rx.Project.create(tmp_path / "mnf2.rex", pattern=xye, instrument=ins,
                                structure=rx.Structure(phases=[start]),
                                plan="magnetic_width")
    session = GuiSession(project, state_dir=tmp_path / "state")
    # the run is not started, so no event can correct the count
    monkeypatch.setattr(GuiSession, "_work", lambda self, call, stream, summarize:
                        stream.close())
    return session


@pytest.mark.parametrize("staged", [True, False])
def test_the_window_counts_the_closing_stage_from_the_start(tmp_path, monkeypatch, staged):
    """The progress line's stage count, before the fit's first event corrects it."""
    session = _window(tmp_path, monkeypatch)
    frame = session.run({"kind": "fit", "staged": staged})
    assert frame["run"]["n_stages"] == (len(PLAN_PRESETS["magnetic_width"]().stages)
                                        if staged else 1) + 1


def test_the_window_refuses_a_plan_it_cannot_count_in_its_own_words(tmp_path, monkeypatch):
    """A plan naming an atom by its place is refused by the table the count
    asks, and the page shows the reason, not an internal error."""
    from rietx.gui.session import GuiError

    session = _window(tmp_path, monkeypatch)
    session._need_project().refinement.set_vary(["*"], None)
    plan = {"stages": [{"name": "s", "turn_on": ["phases.0.atoms.0.biso"]}]}
    with pytest.raises(GuiError, match="atoms") as refused:
        session.run({"kind": "fit", "plan": plan})
    assert refused.value.where == ["plan"]


# ======================================================= a joint fit settles too

@pytest.mark.parametrize("globs", [
    ["phases.*.magnetic_lor_*"], ["phases.*"], ["pattern.1.*"], ["vars.*"], [SIZE_PATH],
    ["phases.*.scale", "instrument.background.c*"], ["phases.9.*"]])
@pytest.mark.parametrize("tied", [False, True], ids=["free", "tied"])
def test_the_joint_dry_runs_are_what_set_vary_does(globs, tied):
    """``would_free`` against the rows ``set_vary`` returns, and ``would_move``
    against ``moving_paths`` after it, with the table untouched by either."""
    ref = rx.JointRefinement(rx.Structure(phases=[_mnf2()]), [
        rx.Instrument.constant_wavelength_neutron(lam) for lam in (LAMBDA_CW, 1.2)])
    if tied:
        _follow(ref)
    table = ref.mtable
    table.set_vary(["*"], False)
    before = table.moving_paths
    frees, moves = table.would_free(globs), table.would_move(globs)
    assert table.moving_paths == before == []
    assert frees == table.set_vary(globs, True)
    assert moves == table.moving_paths
    if tied and globs in (["vars.*"], [SIZE_PATH]):
        assert SIZE_PATH in moves and SIZE_PATH not in frees


@pytest.mark.parametrize(("tied", "globs", "closes"), [
    (False, ["phases.*.magnetic_lor_size"], True),
    (True, ["vars.*"], True),
    (False, [], False)],
    ids=["width-freed", "width-tied", "no-width"])
def test_a_joint_fit_settles_the_closing_stage_from_its_own_table(tied, globs, closes):
    data, ins = _data_and_instrument()
    start = _mnf2()
    start.scale.value = 0.02
    ref = rx.JointRefinement(rx.Structure(phases=[start]), [ins, ins.model_copy(deep=True)])
    if tied:
        _follow(ref)
    plan = rx.RefinementPlan(stages=[
        Stage("s", ["phases.*.scale", "instrument.background.c*",
                    "phases.*.atoms.*.moment.dof*", *globs], max_iter=8)])
    # Pawley holds the width, so there none of the three closes
    assert ref._settled_plan(plan, "pawley").closing_window_tol is None
    res = ref.fit([data, data], plan=plan)
    ran = [(s.name, s.window_area_tol) for s in res.stages]
    assert ran == [("s", None)] + ([(CLOSING_STAGE_NAME, CLOSING_WINDOW_TOL)] if closes else [])


# ====================================== a fit with no plan (Yue on #1854, 2026-12-23)

def test_a_fit_with_no_plan_and_a_flagged_width_ends_on_the_closing_stage():
    """The flags' plan takes the ``"auto"`` default too, so its answer is the
    preset's.  Its own ``final`` stage, one more solve at the declared
    stages' windows, runs before the closing stage."""
    data, ins = _data_and_instrument()
    start = _mnf2()
    start.scale.value = 0.02
    ref = rx.Refinement(rx.Structure(phases=[start]), ins.model_copy(deep=True),
                        history=False)
    ref.set_vary(_WIDTH_GLOBS, True)
    res = ref.fit(data)
    assert [s.name for s in res.stages][-2:] == ["final", CLOSING_STAGE_NAME]
    assert res.stages[-1].window_area_tol == CLOSING_WINDOW_TOL
    rows = {p.path: (p.value, p.stderr_uncorrected) for p in res.parameters}
    worst, path = _worst(rows, _reference())
    assert worst <= ESD_BAR, f"{worst:.3f} plain esd on {path} (bar {ESD_BAR})"


# ======================================================== the answer (#1850)

@lru_cache(maxsize=1)
def _data_and_instrument():
    """#1850's repro: MnF₂ drawn at magnetic size 0.30° and 4.60 μ_B, seed 1343."""
    ph = _mnf2(size=SIZE)
    ph.scale.value = 0.02
    ins = rx.Instrument.constant_wavelength_neutron(LAMBDA_CW)
    ins.profile.u.value, ins.profile.w.value = 0.05, 0.03
    ins.background = rx.BackgroundChebyshev.with_terms(2)
    ins.background.coefficients[0].value = 20.0
    tt = np.arange(8.0, 140.0, 0.05)
    blank = rx.PatternData(two_theta=tt.tolist(), intensity=np.zeros_like(tt).tolist())
    y = np.asarray(rx.Refinement(rx.Structure(phases=[ph]),
                                 ins.model_copy(deep=True)).predict(blank))
    rng = np.random.default_rng(1343)
    data = rx.PatternData(two_theta=tt.tolist(), intensity=(
        y + rng.normal(0.0, np.sqrt(np.maximum(y, 1.0)))).tolist())
    return data, ins


def _fit(plan: rx.RefinementPlan):
    data, ins = _data_and_instrument()
    start = _mnf2()                     # every fit starts from width 0
    start.scale.value = 0.02
    res = rx.Refinement(rx.Structure(phases=[start]), ins.model_copy(deep=True),
                        history=False).fit(data, plan=plan)
    rows = {p.path: (p.value, p.stderr_uncorrected) for p in res.parameters}
    return res, rows


@lru_cache(maxsize=1)
def _reference():
    """The closing-stage answer: the preset with the closing stage asked for."""
    return _fit(replace(PLAN_PRESETS["magnetic_width"](),
                        closing_window_tol=CLOSING_WINDOW_TOL))[1]


def _worst(rows, ref):
    """Largest |Δ| over the larger of the two plain esds, background excluded."""
    worst = (0.0, None)
    for path, (value, e1) in rows.items():
        if path.startswith("instrument.background.") or path not in ref:
            continue
        v0, e0 = ref[path]
        esds = [e for e in (e0, e1) if e is not None and np.isfinite(e) and e > 0.0]
        if esds:
            worst = max(worst, (abs(value - v0) / max(esds), path), key=lambda t: t[0])
    return worst


@pytest.mark.parametrize("build", [
    pytest.param(lambda: PLAN_PRESETS["magnetic_width"](), id="preset"),
    pytest.param(_one_stage, id="one-stage")])
def test_the_answer_does_not_depend_on_how_the_plan_was_staged(build):
    res, rows = _fit(build())
    assert res.stages[-1].name == CLOSING_STAGE_NAME
    assert res.stages[-1].window_area_tol == CLOSING_WINDOW_TOL
    worst, path = _worst(rows, _reference())
    assert worst <= ESD_BAR, f"{worst:.3f} plain esd on {path} (bar {ESD_BAR})"


def test_the_bar_fails_without_the_closing_stage():
    """The control: the same one-stage plan with the closing stage declined
    lands outside the bar, so the comparison above can fail.  The margin is
    2.5 (0.249 plain esd against the 0.1 bar), measured on macOS arm64 only;
    both are converged fits, so the figure is a comparison, not a pin."""
    res, rows = _fit(_one_stage(closing_window_tol=None))
    assert res.stages[-1].name != CLOSING_STAGE_NAME
    worst, path = _worst(rows, _reference())
    assert worst > ESD_BAR, f"{worst:.3f} plain esd on {path}: the control did not fail"
