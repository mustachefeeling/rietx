"""Every place a distortion fit ends, from several starts (WP-1419).

``Refinement.distortion_minima`` fits a child stated on mode amplitudes from
the statement's start, a start per block-sign class of the parent group in the
cell as it stands, a release start per irrep block and uniform random starts,
and lists the landings.  What is pinned, and against what:

* **The classes** by count on four children, against the held-cell census the
  search was designed from, and by what a class means: a kept operation leaves
  the powder pattern alone with the cell unmoved, a dropped one does not.
* **The landings** on patterns simulated with rietx's own forward model.
  LaMnO₃ in Pnma and restated in P2₁/m, and SrZrO₃ in Pnma (Perez-Mato,
  Orobengoa & Aroyo 2010, *Acta Cryst.* A66, 558, supplementary tables), each
  have a second minimum under Cu Kα where R4+ and R5+ trade the octahedral
  tilt; neutrons have one.  Verification, not validation: the reference is the
  planted structure.
* **What the call must not do**: change the refinement, pick, or hide a start.
"""

from __future__ import annotations

import functools
import math

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.representation import distortion as D
from rietx.history.events import EventStream
from rietx.model import compiled
from rietx.optimize.cancel import CancelToken, RefinementCancelled
from rietx.report import DistortionMinima
from rietx.report import distortion_minima as M
from rietx.schemas.instrument import Dispersion
from rietx.schemas.structure import (
    LinearRestraint,
    PreferredOrientation,
    Structure,
    ValueRestraint,
)
from rietx.strategy.staged import resolve_plan
from tests.test_displacive_statement import (
    AMPS,
    LAMNO3_T,
    NATAO3_T,
    _atom,
    _cell,
    at_parent,
    lamno3_child,
    lamno3_parent,
    natao3_child,
    natao3_parent,
    neutron,
    simulate,
)
from tests.test_distortion_domain_map import _p21m

GROUP = pytest.mark.xdist_group("distortion-minima")
PLAN = "mccusker_structural"
IDENTITY = ([[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0])
SRZRO3_T = ([[1, 0, -1], [0, 2, 0], [1, 0, 1]], [0.0, 0.0, 0.0])


# --------------------------------------------------------------------------
# the children
# --------------------------------------------------------------------------
def srzro3_parent():
    return rx.Phase(name="SrZrO3-cubic", space_group="P m -3 m", cell=rx.Cell.cubic(4.1514),
                    atoms=[_atom("Zr", "Zr", 0, 0, 0), _atom("Sr", "Sr", 0.5, 0.5, 0.5),
                           _atom("O", "O", 0.5, 0, 0)])


def srzro3_child():
    """The Pnma structure of Perez-Mato 2010's supplementary tables."""
    return rx.Phase(name="SrZrO3", space_group="P n m a", cell=_cell(5.81981, 8.20664, 5.7963),
                    atoms=[_atom("Zr1", "Zr", 0, 0, 0), _atom("Sr2", "Sr", 0.0245, 0.25, 0.4941),
                           _atom("O3", "O", 0.9849, 0.25, 0.9285),
                           _atom("O4", "O", 0.2841, 0.03562, 0.2165)])


def j2_child():
    """LaMnO₃ Pnma made monoclinic: β 90.6° and 0.004 Å-scale moves of half its split sites."""
    child = _p21m(lamno3_child())
    rng = np.random.default_rng(7)
    atoms = []
    for a in child.atoms:
        if a.label.endswith("a") and not str(a.species).startswith("Mn"):
            dx, dy, dz = rng.normal(0, 0.004, 3)
            moved = {"x": a.x.model_copy(update={"value": a.x.value + dx}),
                     "z": a.z.model_copy(update={"value": a.z.value + dz})}
            if not abs((a.y.value % 0.5) - 0.25) < 1e-6:
                moved["y"] = a.y.model_copy(update={"value": a.y.value + dy})
            a = a.model_copy(update=moved)
        atoms.append(a)
    cell = child.cell.model_copy(update={
        "beta": child.cell.beta.model_copy(update={"value": 90.6})})
    return child.model_copy(update={"atoms": atoms, "cell": cell})


CHILDREN = {
    "j2": (lamno3_child, j2_child, IDENTITY),
    "lamno3-p21m": (lamno3_parent, lambda: _p21m(lamno3_child()), LAMNO3_T),
    "lamno3-pnma": (lamno3_parent, lamno3_child, LAMNO3_T),
    "srzro3-pnma": (srzro3_parent, srzro3_child, SRZRO3_T),
}


@functools.cache
def stated(name, *, seeded=False):
    """The child on its amplitudes: the structure's own, or moved to the parent and seeded."""
    parent, child, transform = CHILDREN[name]
    parent, child = parent(), child()
    if seeded:
        child = at_parent(parent, child, transform)
    return D.displacive_statement(parent, child, transform).phase


def refinement(phase, instrument=None, history=False):
    return rx.Refinement(Structure(phases=[phase]).model_copy(deep=True),
                         instrument or neutron(), history=history)


def cu():
    """Cu Kα with anomalous scattering declared: the pinned χ² were measured with it on."""
    instrument = rx.Instrument.bragg_brentano(radiation="CuKa")
    instrument.source.dispersion = Dispersion()
    return instrument


@pytest.fixture
def kernels():
    """The compiled tier, declared for the tests that pin a χ²."""
    was = compiled.set_enabled(True)
    yield
    compiled.set_enabled(was)


@functools.cache
def cu_pattern(name, noise, peak):
    """Cu Kα, 15–90° by 0.02°, ``peak`` counts at the top on a thirtieth of that, Poisson."""
    tt = np.arange(15.0, 90.0, 0.02)
    y = np.asarray(refinement(stated(name), cu()).predict(tt))
    y = y / y.max() * peak + peak / 30.0
    counts = np.random.default_rng(noise).poisson(y).astype(float)
    return rx.PatternData(two_theta=tt.tolist(), intensity=counts.tolist(),
                          sigma=np.sqrt(np.maximum(counts, 1.0)).tolist())


@functools.cache
def neutron_pattern():
    return simulate(lamno3_child(), seed=11, tt=np.arange(10.0, 150.0, 0.1))


def block(minimum, irrep):
    """A_τ of the R-point block ``irrep``."""
    (row,) = [b for b in minimum.blocks
              if b.irrep == irrep and tuple(b.k) == ("1/2", "1/2", "1/2")]
    return row.a_tau


# rietx's small-irrep labels at R for the tilt pair AMPLIMODES prints as R5+ and R4+
EXCHANGED, TRUE = "S8", "S10"


def true_type(minimum):
    return block(minimum, TRUE) > block(minimum, EXCHANGED)


def variances(minimum):
    return [g.angle_variance for g in minimum.geometry if g.shape == "octahedron"]


# --------------------------------------------------------------------------
# the class starts
# --------------------------------------------------------------------------
@pytest.mark.parametrize("name, n", [("j2", 2), ("lamno3-p21m", 32), ("lamno3-pnma", 8),
                                     ("srzro3-pnma", 8)])
def test_the_classes_are_those_of_the_cell_as_it_stands(name, n):
    phase = stated(name, seeded=True)
    held = M.held_cell_map(phase).representatives
    carried = D.amplitude_action(phase).domain_map().representatives
    assert held is not None and 2 ** len(held.free) == n
    # with the cell carried P2₁/m has none at all: the difference this cut makes
    assert (None if carried is None else 2 ** len(carried.free)) == {
        "lamno3-p21m": None}.get(name, n)


def test_a_kept_operation_leaves_the_pattern_and_a_dropped_one_does_not():
    phase = stated("j2")
    whole = D.amplitude_action(phase).domain_map()
    kept = {r.tobytes() + t.tobytes() for r, t in M.held_cell_map(phase).operations}
    values = np.array([m.amplitude.value for m in phase.distortion_modes.modes])
    tt = np.arange(20.0, 90.0, 0.1)

    def pattern(a):
        ref = refinement(phase)
        ref.set_values({f"phases.0.distortion_modes.modes.{i}.amplitude": float(v)
                        for i, v in enumerate(a)})
        return np.asarray(ref.predict(tt))

    here = pattern(values)
    moved = {True: [], False: []}
    for g, (r, t) in enumerate(whole.operations):
        image = M._whole(whole, g) @ values
        if np.allclose(image, values):
            continue
        moved[r.tobytes() + t.tobytes() in kept].append(
            np.abs(pattern(image) - here).max() / here.max())
    assert len(moved[False]) and max(moved[False]) > 1e-3
    assert not moved[True] or max(moved[True]) < 1e-9


def test_a_class_start_signs_the_generic_seed_block_by_block():
    phase = stated("lamno3-pnma", seeded=True)
    dm = M.held_cell_map(phase)
    seed = D._generic_seed(7)[0] * D.DISTORTION_SEED
    for signs in dm.representatives:
        start = M.class_seed(dm.modes, signs)
        assert sorted(start) == list(range(7))
        for idx, s in zip(dm.modes, signs, strict=True):
            assert [start[i] for i in idx] == [s * seed[i] for i in idx]


def test_the_class_draw_is_seeded_keeps_class_0_and_never_lists_them_all():
    def draw(n, cap, seed):
        return M._draw_classes(n, cap, np.random.default_rng(seed))

    assert draw(8, 8, 0) == list(range(8)) and draw(32, 0, 0) == []
    a = draw(32, 8, 3)
    assert a == draw(32, 8, 3) and a != draw(32, 8, 4)
    assert a[0] == 0 and len(set(a)) == 8 and max(a) < 32
    huge = draw(2 ** 80, 8, 0)      # a P1 child of a large cell
    assert len(set(huge)) == 8 and max(huge) < 2 ** 80
    assert M._ranges([0, 3, 4], 8) == "1-2, 5-7" and M._ranges([0, 7], 8) == "1-6"


def test_a_held_amplitude_leaves_its_blocks_out_of_the_classes():
    phase = stated("lamno3-pnma")
    every = M.held_cell_map(phase)
    some = M.held_cell_map(phase, started=[0, 1])
    assert sorted(i for idx in some.modes for i in idx) == [0, 1]
    # an operation that would flip an amplitude left at its value is not kept
    assert len(some.operations) < len(every.operations)


# --------------------------------------------------------------------------
# the coordination polyhedra
# --------------------------------------------------------------------------
def test_the_ideal_shells_are_told_apart_and_the_variance_is_robinsons():
    octahedron = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1.0]])
    tetrahedron = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1.0]])
    square = octahedron[:4]
    h, r = 0.5, 1 / math.sqrt(3.0)     # unit edge, square side faces
    prism = np.array([[r * math.cos(t), r * math.sin(t), z] for z in (h, -h)
                      for t in (0.0, 2 * math.pi / 3, 4 * math.pi / 3)])

    def angles(v):
        return M._angles(v, np.linalg.norm(v, axis=1), np.eye(3))

    assert M._shape(angles(octahedron), 6) == "octahedron"
    assert M._shape(angles(tetrahedron), 4) == "tetrahedron"
    assert M._shape(angles(prism), 6) is None and M._shape(angles(square), 4) is None
    assert M._shape(angles(octahedron[:5]), 5) is None
    assert np.allclose(angles(prism), M._IDEAL[6]["prism"], atol=1e-3)


def test_a_polyhedron_is_the_parents_shell_read_in_the_child():
    phase = stated("lamno3-pnma")
    shells = M.parent_shells(phase)
    rows = {g.centre: g for g in M.polyhedra(shells, phase)}
    mn = next(g for c, g in rows.items() if c.startswith("Mn"))
    assert (mn.n, mn.shape, mn.ligands) == (6, "octahedron", ["O"])
    # the same six bonds and twelve angles by hand, from the orbit of each oxygen
    from rietx.crystallography.symmetry import expand_positions, get_spacegroup

    atoms = {a.label: np.array([a.x.value, a.y.value, a.z.value]) for a in phase.atoms}
    cell = np.array([phase.cell.a.value, phase.cell.b.value, phase.cell.c.value])
    bonds = []
    for label, xyz in atoms.items():
        if label.startswith("O"):
            for image in expand_positions(get_spacegroup("P n m a"), xyz):
                for n in np.ndindex(5, 5, 5):
                    bonds.append((image + np.array(n) - 2 - atoms[mn.centre]) * cell)
    bonds = np.array(sorted(bonds, key=np.linalg.norm)[:6])
    length = np.linalg.norm(bonds, axis=1)
    cos = (bonds @ bonds.T / np.outer(length, length))[np.triu_indices(6, 1)]
    near = np.sort(np.degrees(np.arccos(cos)))[:12]
    assert mn.angle_variance == pytest.approx(((near - 90.0) ** 2).sum() / 11, rel=1e-9)
    assert (mn.d_min, mn.d_mean, mn.d_max) == pytest.approx(
        (length.min(), length.mean(), length.max()), rel=1e-9)
    la = next(g for c, g in rows.items() if c.startswith("La"))
    assert la.n == 12 and la.shape is None and la.angle_variance is None


# --------------------------------------------------------------------------
# the call: what it refuses, before any fit
# --------------------------------------------------------------------------
@pytest.fixture
def no_fit(monkeypatch):
    def fit(*a, **k):
        raise AssertionError("a fit ran before the refusal")
    monkeypatch.setattr(rx.Refinement, "fit", fit)


@pytest.mark.parametrize("kw, says", [
    ({"n_uniform": -1}, "n_uniform"), ({"n_uniform": 2.5}, "n_uniform"),
    ({"max_class_starts": True}, "max_class_starts"), ({"seed": -1}, "seed"),
    ({"phase": 1}, "phase=1"), ({"phase": 0.0}, "phase=0.0"), ({"release": "no"}, "release"),
    ({"two_theta_limits": (90.0, 20.0)}, "two_theta_limits must run low to high"),
    ({"plan": rx.RefinementPlan(stages=[rx.Stage("scale", ["phases.*.scale"])])},
     "frees no mode amplitude"),
])
def test_a_bad_argument_is_refused_before_any_fit(no_fit, kw, says):
    ref = refinement(stated("lamno3-pnma", seeded=True))
    with pytest.raises(ValueError, match=says):
        ref.distortion_minima(neutron_pattern(), **{"plan": PLAN, **kw})


def test_a_phase_whose_atoms_its_own_intensities_fix_is_refused(no_fit):
    phase = stated("lamno3-pnma", seeded=True).model_copy(update={"intensities": "pawley"})
    with pytest.raises(ValueError, match="intensities='pawley'"):
        refinement(phase).distortion_minima(neutron_pattern(), plan=PLAN)


def test_a_phase_with_no_modes_is_refused_and_told_how_to_state_one(no_fit):
    with pytest.raises(ValueError, match=r"displacive_statement\(parent, child, transform\)"):
        refinement(lamno3_child()).distortion_minima(neutron_pattern(), plan=PLAN)


# --------------------------------------------------------------------------
# the call, on neutron LaMnO₃ from a few starts
# --------------------------------------------------------------------------
FEW = {"plan": PLAN, "n_uniform": 2, "max_class_starts": 3, "seed": 5}


@pytest.fixture(scope="module")
def few():
    """One small search after a fit, and what the refinement was before it."""
    ref = refinement(stated("lamno3-pnma", seeded=True), history=True)
    result = ref.fit(neutron_pattern(), plan=PLAN)
    before = (ref.structure.model_dump_json(), ref.instrument.model_dump_json(),
              ref.result_.model_dump_json(), len(ref.history.nodes), ref.history.head)
    events = []
    found = ref.distortion_minima(neutron_pattern(), events=events.append, **FEW)
    return ref, result, before, events, found


@GROUP
def test_the_refinement_its_history_and_its_result_are_left_alone(few):
    ref, result, before, _, _ = few
    assert ref.result_ is result
    assert before == (ref.structure.model_dump_json(), ref.instrument.model_dump_json(),
                      ref.result_.model_dump_json(), len(ref.history.nodes), ref.history.head)


@GROUP
def test_every_start_is_on_the_record_once(few):
    *_, found = few
    names = [s.name for s in found.starts]
    assert names[0] == "as stated" and len(set(names)) == len(names)
    kinds = [s.kind for s in found.starts]
    assert [kinds.count(k) for k in ("stated", "class", "release", "uniform")] == [1, 3, 5, 2]
    (left,) = found.not_run
    assert (left.kind, left.n) == ("class", 5) and "max_class_starts=3" in left.reason
    # each landed start is in exactly the landing it names, with its own χ²
    for i, m in enumerate(found.minima):
        mine = sorted((s for s in found.starts if s.landing == i), key=lambda s: s.chi2)
        assert sorted(m.starts) == sorted(s.name for s in mine)
        assert m.start_chi2 == [s.chi2 for s in mine]
        assert m.reached == len(mine) and m.chi2 == m.start_chi2[0]
        assert mine[0].end_amplitudes == list(m.amplitudes.values())
    assert found.minima[0].delta_bic == 0.0


@GROUP
def test_the_events_say_which_start_they_belong_to(few):
    *_, events, found = few
    fits = [e["data"] for e in events if e["kind"] == "fit_start"]
    # a release start is two refits: its block held, then freed
    assert [d["start_name"] for d in fits] == [
        s.name for s in found.starts for _ in range(2 if s.kind == "release" else 1)]
    assert all(d["start_n"] == len(found.starts) for d in fits)


@GROUP
def test_the_record_survives_json_without_its_fits(few):
    *_, found = few
    back = DistortionMinima.model_validate_json(found.model_dump_json())
    assert back.model_dump() == found.model_dump()
    assert back.class_start(4) == found.class_start(4)
    with pytest.raises(RuntimeError, match="set_values"):
        back.refinement(0)


@GROUP
def test_a_landings_refinement_is_that_fit_and_stands_alone(few):
    ref, *_, found = few
    landed = found.refinement(0)
    best = found.minima[0]
    rows = {p.path: p.value for p in landed.result_.parameters}
    assert {p: rows[p] for p in best.amplitudes} == pytest.approx(best.amplitudes, abs=1e-12)
    assert landed is not ref and landed.structure is not ref.structure
    # its next fit is the caller's own: it stays at the landing
    again = landed.fit(neutron_pattern(), plan=PLAN)
    assert again.statistics.chi2 == pytest.approx(
        landed.result_.statistics.chi2, rel=1e-6)


@GROUP
def test_a_class_start_can_be_run_by_hand(few):
    *_, found = few
    for s in found.starts:
        if s.kind == "class":
            assert list(found.class_start(s.class_number).values()) == s.amplitudes
    with pytest.raises(ValueError, match="numbered 0 to 7"):
        found.class_start(8)


@GROUP
@pytest.mark.parametrize("threads", ["1", "2"])
def test_the_same_call_gives_the_same_record_on_any_thread_count(few, monkeypatch, threads):
    from rietx.model.compiled import COMPILED_THREADS_ENV

    ref, *_, found = few
    monkeypatch.setenv(COMPILED_THREADS_ENV, threads)
    again = ref.distortion_minima(neutron_pattern(), **FEW)
    assert again.model_dump_json() == found.model_dump_json()


@GROUP
def test_a_start_that_fails_is_a_row_with_its_reason_and_the_rest_run(monkeypatch):
    real, calls = rx.Refinement.fit, []

    def fit(self, *a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("atom O4 sits near a mirror")
        return real(self, *a, **k)

    monkeypatch.setattr(rx.Refinement, "fit", fit)
    ref = refinement(stated("lamno3-pnma", seeded=True))
    found = ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=0, max_class_starts=2)
    first, second = found.starts
    assert first.landing is None and first.reason == "ValueError: atom O4 sits near a mirror"
    assert second.landing == 0 and found.minima[0].n_starts == 1
    # the releases start from the landing the stated start does not have
    assert {n.what for n in found.not_run if n.kind == "release"} and all(
        "that fit has none" in n.reason for n in found.not_run if n.kind == "release")


def test_no_landing_at_all_raises_with_the_reasons(monkeypatch):
    def fit(self, *a, **k):
        raise ValueError("nothing to see")

    monkeypatch.setattr(rx.Refinement, "fit", fit)
    ref = refinement(stated("lamno3-pnma", seeded=True))
    with pytest.raises(RuntimeError, match="as stated: ValueError: nothing to see"):
        ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=1)


@GROUP
def test_a_cancelled_search_returns_what_finished():
    token, done = CancelToken(), []

    def watch(event):
        if event["kind"] == "fit_end":
            done.append(event["data"]["start_name"])
            if len(done) == 2:
                token.cancel()

    ref = refinement(stated("lamno3-pnma", seeded=True))
    found = ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=1, release=False,
                                  events=watch, cancel=token)
    assert found.cancelled and [s.name for s in found.starts] == done
    assert [n.reason for n in found.not_run if n.what == "uniform 0"] == ["cancelled"]
    with pytest.raises(RefinementCancelled):
        ref.distortion_minima(neutron_pattern(), plan=PLAN, cancel=token)


@GROUP
def test_a_search_cancelled_inside_a_release_keeps_what_finished():
    token = CancelToken()

    def watch(event):
        if event["data"].get("start_name", "").endswith("then released"):
            token.cancel()

    ref = refinement(stated("lamno3-pnma", seeded=True))
    found = ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=0,
                                  max_class_starts=0, events=watch, cancel=token)
    assert found.cancelled and [s.name for s in found.starts] == ["as stated"]
    assert [n.reason for n in found.not_run if n.kind == "release"] == ["cancelled"] * 5


@GROUP
def test_an_error_in_the_callers_own_callback_is_not_a_failed_start():
    def watch(event):
        raise ValueError("no such event")

    ref = refinement(stated("lamno3-pnma", seeded=True))
    with pytest.raises(ValueError, match="^no such event$"):
        ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=0, max_class_starts=0,
                              events=watch)


@GROUP
def test_an_error_in_the_callers_own_snapshot_is_not_a_failed_start():
    class Stream(EventStream):
        def write_snapshot(self, *a, **k):
            raise ValueError("snapshot broke")

    ref = refinement(stated("lamno3-pnma", seeded=True))
    with pytest.raises(ValueError, match="^snapshot broke$"):
        ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=0, max_class_starts=0,
                              events=Stream())


def names(plan):
    return [s.name for s in resolve_plan(plan, "rietveld", neutron().geometry.kind).stages]


@GROUP
def test_a_search_after_a_one_stage_fit_runs_that_fits_stages(monkeypatch):
    """``staged=False`` frees all at once, which from the seed stops short of any minimum."""
    ref = refinement(stated("lamno3-pnma", seeded=True))
    ref.fit(neutron_pattern(), plan=PLAN, staged=False)
    plans = []

    def fit(self, *a, plan=None, **k):
        plans.append(plan)
        raise ValueError("seen")

    monkeypatch.setattr(rx.Refinement, "fit", fit)
    with pytest.raises(RuntimeError, match="seen"):
        ref.distortion_minima(neutron_pattern(), n_uniform=0, max_class_starts=0)
    assert [s.name for s in plans[0].stages] == names(PLAN)


@GROUP
@pytest.mark.parametrize("first, then", [(False, True), (True, False)])
def test_a_search_after_a_cancelled_fit_runs_the_cancelled_fits_stages(monkeypatch, first, then):
    ref = refinement(stated("lamno3-pnma", seeded=True))
    ref.fit(neutron_pattern(), plan="profile_only", staged=first)
    token = CancelToken()

    def watch(event):
        if event["kind"] == "stage_start":
            token.cancel()

    with pytest.raises(RefinementCancelled):
        ref.fit(neutron_pattern(), plan=PLAN, staged=then, events=watch, cancel=token)
    plans = []

    def fit(self, *a, plan=None, **k):
        plans.append(plan)
        raise ValueError("seen")

    monkeypatch.setattr(rx.Refinement, "fit", fit)
    with pytest.raises(RuntimeError, match="seen"):
        ref.distortion_minima(neutron_pattern(), n_uniform=0, max_class_starts=0)
    assert [s.name for s in plans[0].stages] == names(PLAN)


@GROUP
def test_a_landing_reached_by_a_release_searches_again_with_the_searches_plan():
    ref = refinement(stated("lamno3-pnma", seeded=True))
    # cut at 90°, where a second landing is one release's alone
    data = simulate(lamno3_child(), seed=1, tt=np.arange(10.0, 90.0, 0.1))
    found = ref.distortion_minima(data, plan=PLAN, n_uniform=0, max_class_starts=0)
    (only,) = [i for i, m in enumerate(found.minima)
               if all(s.endswith("then released") for s in m.starts)]
    again = found.refinement(only).distortion_minima(
        data, n_uniform=0, max_class_starts=0, release=False)
    assert [s.name for s in again.plan.stages] == names(PLAN)


# --------------------------------------------------------------------------
# what the amplitudes do not hold: a parent operation has to carry it too
# --------------------------------------------------------------------------
def abo3(ti2_occ=1.0, dz=0.0, do=0.0):
    """Cubic ABO₃ with c doubled: Ba and the axial O move along z between two Ti sites."""
    parent = rx.Phase(name="ABO3", space_group="P m -3 m", cell=rx.Cell.cubic(4.0),
                      atoms=[_atom("Ti", "Ti", 0, 0, 0), _atom("Ba", "Ba", 0.5, 0.5, 0.5),
                             _atom("O", "O", 0.5, 0, 0)])
    child = rx.Phase(name="ABO3-2c", space_group="P 4/m m m", cell=_cell(4.0, 4.0, 8.05),
                     atoms=[_atom("Ti1", "Ti", 0, 0, 0), _atom("Ti2", "Ti", 0, 0, 0.5),
                            _atom("Ba", "Ba", 0.5, 0.5, 0.25 + dz), _atom("Oa", "O", 0, 0, 0.25 + do),
                            _atom("Oe1", "O", 0.5, 0, 0), _atom("Oe2", "O", 0.5, 0, 0.5)])
    child.atoms[1].occ.value = ti2_occ
    return D.displacive_statement(parent, child, ([[1, 0, 0], [0, 1, 0], [0, 0, 2]],
                                                  [0.0, 0.0, 0.0])).phase


def n_kept(ref, plan=PLAN):
    """(operations that carry the whole model, all the parent's) under ``plan``."""
    plan = resolve_plan(plan, "rietveld", ref.instrument.geometry.kind)
    table = ref._table_for(ref.structure)
    table.set_vary(["*"], False)
    table.set_vary(sorted(ref._plan_frees(plan)), True)
    kept = M.carried_operations(ref.structure, 0, table)
    return sum(kept), len(kept)


def test_sites_that_differ_in_occupancy_or_species_are_not_exchanged():
    whole = n_kept(refinement(abo3()))
    assert whole[0] == whole[1]
    half = (whole[1] // 2, whole[1])            # c → −c about z = ¼ swaps Ti1 with Ti2
    assert n_kept(refinement(abo3(ti2_occ=0.6))) == half
    ions = abo3()
    ions.atoms[1].species = "Ti4+"
    assert n_kept(refinement(ions)) == half
    # two refined Biso exchange whatever they start from; held at two values they do not
    warm = abo3()
    warm.atoms[1].biso.value = 0.9
    free = refinement(warm)
    assert n_kept(free) == whole
    free.set_vary(["phases.0.atoms.0.biso", "phases.0.atoms.1.biso"], False)
    assert n_kept(free) == half
    # one occupancy refined and the other held is no exchange either
    one = refinement(abo3())
    one.set_vary("phases.0.atoms.1.occ", True)
    assert n_kept(one) == half
    # nor is an atom the operation leaves in place, its Biso tied to one of the two
    tied = refinement(abo3())
    tied.tie("phases.0.atoms.3.biso", "phases.0.atoms.0.biso")
    assert n_kept(tied) == half


def test_a_direction_or_a_restraint_keeps_only_the_operations_that_move_nothing():
    plain = n_kept(refinement(abo3()))
    textured = abo3()
    textured.preferred_orientation = PreferredOrientation(axis=(0, 0, 1))
    own = abo3()
    own.restraints = [ValueRestraint(path="phases.0.atoms.2.z", target=0.26, sigma=0.01)]
    across = Structure(phases=[abo3()], restraints=[LinearRestraint(
        terms=[("phases.0.atoms.0.occ", 1.0), ("phases.0.atoms.1.occ", 1.0)],
        target=2.0, sigma=0.01)])
    for ref in (refinement(textured), refinement(own),
                rx.Refinement(across, neutron(), history=False)):
        kept, every = n_kept(ref)
        assert every == plain[1] and 0 < kept < plain[0]


@GROUP
def test_two_structures_an_occupancy_tells_apart_are_two_landings():
    """With Ti2 at 0.6, Ba nearer Ti1 is not Ba nearer Ti2; with both full it is."""
    tt = np.arange(12.0, 110.0, 0.1)
    for occ, n_classes, n_landings in ((0.6, 2, 2), (1.0, 1, 1)):
        y = np.asarray(refinement(abo3(occ, 0.01, -0.012), cu()).predict(tt))
        counts = np.random.default_rng(1).poisson(y / y.max() * 2e4 + 200.0).astype(float)
        data = rx.PatternData(two_theta=tt.tolist(), intensity=counts.tolist(),
                              sigma=np.sqrt(np.maximum(counts, 1.0)).tolist())
        found = refinement(abo3(occ), cu()).distortion_minima(
            data, plan=PLAN, n_uniform=4, release=False)
        assert (found.n_classes, len(found.minima)) == (n_classes, n_landings)
        if n_landings == 2:
            assert found.minima[1].delta_bic > 50.0


# --------------------------------------------------------------------------
# ties, bounds and modes the parent leaves alone
# --------------------------------------------------------------------------
def begun(monkeypatch):
    """The amplitudes each fit began with, as the fits run."""
    real, began = rx.Refinement.fit, []

    def fit(self, *a, **k):
        began.append(M._amplitudes(self.structure.phases[0]).tolist())
        return real(self, *a, **k)

    monkeypatch.setattr(rx.Refinement, "fit", fit)
    return began


@GROUP
def test_a_tied_amplitude_follows_in_the_record_as_it_does_in_the_fit(monkeypatch):
    ref = refinement(stated("lamno3-pnma", seeded=True))
    path = "phases.0.distortion_modes.modes.{}.amplitude".format
    ref.tie(path(1), path(0))
    began = begun(monkeypatch)
    found = ref.distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=1,
                                  max_class_starts=2, release=False)
    assert found.n_classes == 8 and found.held == [path(1)]
    assert len(began) == len(found.starts) == 4
    for start, first in zip(found.starts, began, strict=True):
        assert start.amplitudes[0] == start.amplitudes[1]
        assert start.amplitudes == pytest.approx(first, abs=1e-12)


@GROUP
def test_a_uniform_start_stays_inside_the_amplitudes_own_bounds():
    phase = stated("lamno3-pnma", seeded=True).model_copy(deep=True)
    narrow = phase.distortion_modes.modes[0].amplitude
    narrow.min, narrow.max = -0.05, 0.02
    found = refinement(phase).distortion_minima(neutron_pattern(), plan=PLAN, n_uniform=4,
                                                max_class_starts=0, release=False)
    drawn = [s for s in found.starts if s.kind == "uniform"]
    assert len(drawn) == 4 and all(s.reason is None for s in drawn)
    assert all(-0.05 <= s.amplitudes[0] <= 0.02 for s in drawn)
    assert max(abs(a) for s in drawn for a in s.amplitudes[1:]) > 0.05


@GROUP
def test_a_mode_the_parent_leaves_alone_makes_no_class_and_keeps_its_value():
    """Rutile to Pnnm: the oxygen's move along the parent's own free coordinate has one sign."""
    def child(x, y):
        return rx.Phase(name="CaCl2-type", space_group="P n n m", cell=_cell(4.65, 4.54, 2.959),
                        atoms=[_atom("Ti", "Ti", 0, 0, 0), _atom("O", "O", x, y, 0)])

    parent = rx.Phase(name="rutile", space_group="P 42/m n m", cell=_cell(4.594, 4.594, 2.959),
                      atoms=[_atom("Ti", "Ti", 0, 0, 0), _atom("O", "O", 0.305, 0.305, 0)])
    phase = D.displacive_statement(parent, child(0.33, 0.27), IDENTITY).phase
    (own,) = [i for i, m in enumerate(phase.distortion_modes.modes) if m.parent_invariant]
    stays = phase.distortion_modes.modes[own].amplitude.value
    data = simulate(phase, seed=1, tt=np.arange(20.0, 120.0, 0.2))
    found = refinement(phase).distortion_minima(data, plan=PLAN, n_uniform=0)
    assert found.n_classes == 2 and stays != 0.0
    assert [s.amplitudes[own] for s in found.starts if s.amplitudes] == [stays] * 3
    (left,) = [n for n in found.not_run if n.kind == "release"]
    assert "leaves this block alone" in left.reason
    assert [s.kind for s in found.starts].count("release") == 1


# --------------------------------------------------------------------------
# the note at fit close
# --------------------------------------------------------------------------
CODE = "DISTORTION_ONE_START"


def test_the_seed_is_told_from_a_distorted_child_and_a_signed_start():
    seeded = Structure(phases=[stated("lamno3-pnma", seeded=True)])
    assert len(M.seeded_amplitudes(seeded)[0]) == 7
    assert M.seeded_amplitudes(Structure(phases=[stated("lamno3-pnma")])) == {}
    assert M.seeded_amplitudes(Structure(phases=[lamno3_child()])) == {}
    ref = refinement(stated("lamno3-pnma", seeded=True))
    dm = M.held_cell_map(ref.structure.phases[0])
    ref.set_values({f"phases.0.distortion_modes.modes.{i}.amplitude": v
                    for i, v in M.class_seed(dm.modes, dm.representatives[1]).items()})
    assert M.seeded_amplitudes(ref.structure) == {}
    # one mode has no ratio: the seed is its size
    one = D.displacive_statement(natao3_parent(), natao3_child(0.0), NATAO3_T).phase
    assert len(M.seeded_amplitudes(Structure(phases=[one]))[0]) == 1
    own = D.displacive_statement(natao3_parent(), natao3_child(), NATAO3_T).phase
    assert M.seeded_amplitudes(Structure(phases=[own])) == {}


@GROUP
def test_a_fit_from_the_seed_says_it_is_one_start_and_no_other_fit_does(few):
    ref, result, *_, found = few
    (note,) = [d for d in result.diagnostics if d.code == CODE]
    # with the phase named, so the call runs where two phases are stated on modes
    assert note.level == "info" and "ref.distortion_minima(data, phase=0)" in note.suggestion
    assert note.value == 7.0 and len(note.where) == 7
    # the search's own fits are its business
    assert all(CODE not in m.codes for m in found.minima)
    # from the published structure, and from where a fit left the amplitudes
    data = neutron_pattern()
    own = refinement(stated("lamno3-pnma"))
    for _ in range(2):
        assert CODE not in {d.code for d in own.fit(data, plan=PLAN).diagnostics}


@GROUP
def test_a_stage_that_frees_the_seed_says_so_and_one_that_does_not_stays_silent():
    ref = refinement(stated("lamno3-pnma", seeded=True))
    data = neutron_pattern()
    quiet = ref.run_stage(data, rx.Stage("scale", ["phases.*.scale", "instrument.background.*"]))
    assert CODE not in {d.code for d in quiet.diagnostics}
    said = ref.run_stage(data, rx.Stage("modes", [AMPS]))
    assert CODE in {d.code for d in said.diagnostics}


# --------------------------------------------------------------------------
# the known answers
# --------------------------------------------------------------------------
@pytest.mark.slow
@pytest.mark.xdist_group("distortion-minima-neutron")
def test_neutrons_give_lamno3_one_landing_from_every_physical_start():
    """The stated, class and release starts end in the planted structure.

    A few uniform starts stop in a false minimum with tens of times its χ²;
    it is listed, as every place is, and no rival.
    """
    ref = refinement(stated("lamno3-pnma", seeded=True))
    found = ref.distortion_minima(neutron_pattern(), plan=PLAN)
    assert len(found.starts) == 29 and all(s.reason is None for s in found.starts)
    assert {s.landing for s in found.starts if s.kind != "uniform"} == {0}
    assert all(m.chi2 > 20 * found.minima[0].chi2 for m in found.minima[1:])
    planted = {f"phases.0.distortion_modes.modes.{i}.amplitude": m.amplitude.value
               for i, m in enumerate(stated("lamno3-pnma").distortion_modes.modes)}
    best = found.minima[0]
    # up to a domain: the block norms are what every domain shares
    want = {}
    for (irrep, k, _), idx in M.distortion_blocks(stated("lamno3-pnma")).items():
        want[irrep, tuple(k)] = math.hypot(*[list(planted.values())[i] for i in idx])
    for b in best.blocks:
        assert abs(b.a_tau - want[b.irrep, tuple(b.k)]) < 4 * b.esd


@pytest.mark.slow
@pytest.mark.xdist_group("distortion-minima-pnma")
def test_lamno3_pnma_lists_both_landings(kernels):
    ref = refinement(stated("lamno3-pnma", seeded=True), cu())
    found = ref.distortion_minima(cu_pattern("lamno3-pnma", 3, 3000), plan=PLAN)
    best, other = found.minima
    assert true_type(best) and not true_type(other)
    assert other.chi2 - best.chi2 == pytest.approx(23.0, abs=0.5)
    # the planted octahedron's variance is 0.4 deg²; the exchanged tilt shears it
    assert max(variances(best)) < 13.0 and min(variances(other)) > 130.0
    assert best.reached + other.reached == 29


@pytest.mark.slow
@pytest.mark.xdist_group("distortion-minima-p21m")
def test_lamno3_p21m_lists_both_landings_and_names_the_classes_not_run():
    ref = refinement(stated("lamno3-p21m", seeded=True), cu())
    found = ref.distortion_minima(cu_pattern("lamno3-p21m", 3, 3000), plan=PLAN)
    assert found.n_classes == 32 and len(found.starts) == 31
    (left,) = found.not_run
    assert (left.kind, left.n) == ("class", 24)
    assert {true_type(m) for m in found.minima} == {True, False}
    assert true_type(found.minima[0])


@pytest.mark.slow
@pytest.mark.parametrize("noise", [
    pytest.param(n, marks=pytest.mark.xdist_group(f"distortion-minima-srzro3-{n}"))
    for n in (1, 2, 3)])
def test_srzro3_lists_the_landing_one_start_can_miss(kernels, noise):
    """At 1 000 counts the seed's own fit misses the lowest landing on noise 2 and 3."""
    data = cu_pattern("srzro3-pnma", noise, 1000)
    found = refinement(stated("srzro3-pnma", seeded=True), cu()).distortion_minima(data, plan=PLAN)
    lowest = {1: 3883.555, 2: 4043.364, 3: 4002.601}[noise]
    assert found.minima[0].chi2 == pytest.approx(lowest, abs=0.05)
    alone = found.starts[0]
    assert alone.kind == "stated" and (alone.landing > 0) == (noise != 1)


@pytest.mark.slow
@pytest.mark.xdist_group("distortion-minima-srzro3-3")
def test_without_uniform_and_release_starts_the_landing_is_missed_again(kernels):
    data = cu_pattern("srzro3-pnma", 3, 1000)
    found = refinement(stated("srzro3-pnma", seeded=True), cu()).distortion_minima(
        data, plan=PLAN, n_uniform=0, release=False)
    assert len(found.starts) == 8
    assert found.minima[0].chi2 > 4002.601 + 3.0
    assert {n.reason for n in found.not_run if n.kind == "release"} == {"release=False"}
