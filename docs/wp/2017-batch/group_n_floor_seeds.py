"""WP-2017 group N, follow-up: both ``FLOOR_SEEDS`` constants on ``main`` after #2715's fix.

``FLOOR_SEED_DEG`` (every deg size, and its square every deg^2 size) and ``FLOOR_SEED_UM2`` (the um^2 size) at x1,
x10 and /10, against group N's noise arm (every refinable nonzero start x(1 + 1e-12)).
A refit per arm gives every row's value and esd.  At the shipped answer the covariance is
also read off each arm's Jacobian and off the jax backend's, which takes no step, and once
more with the flat width direction projected out of the Jacobian before the inversion.
``unmarked`` turns ``refine.width_flat_basis`` off, the state before #2715: it is the
control, and cpd-1a's W esd must follow the step there.

    python docs/wp/2017-batch/group_n_floor_seeds.py deg cpd1a     # under a minute a family
    python docs/wp/2017-batch/group_n_floor_seeds.py um2 fap
    python docs/wp/2017-batch/group_n_floor_seeds.py um2 tof       # a synthetic bank
    WP2017_DATA=<dir> python docs/wp/2017-batch/group_n_floor_seeds.py um2 si1   # measured

Families: cpd1a to cpd1h, fap, nac, lab6, pbso4n, pbso4x, lamno3; ``um2`` also corundum;
``deg`` also cpd1a-wheld (W held once the sample widths are free) and pbso4n-lor, lamno3-lor,
nac-lor (the Lorentzian specimen widths freed last, X and Y held).

Measured time-of-flight banks, ``um2`` only: si1, si2 (ISIS HRPD, Si SRM 640e), mn1, mn2, mn5
(ISIS WISH, MnNdMnSbO6 at 200 K).  Their starts, free rows, sources and file hashes are in
``group_n_floor_seeds_tof.json``; the patterns are not vendored, so ``WP2017_DATA`` names the
directory that holds them.  They are also read with extinction set to 0 and every other value
left at the answer, where the seed sets the step whatever extinction ended at.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import sys
import warnings
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import rietx as rx  # noqa: E402
from rietx.optimize import least_squares as ls  # noqa: E402
from rietx.params import vector  # noqa: E402

refine = importlib.import_module("rietx.refine")   # rx.refine is the function
SHIPPED = dict(vector.FLOOR_SEEDS)
NUDGE = 1e-12
TOF_BANKS = json.loads(Path(__file__).with_name("group_n_floor_seeds_tof.json").read_text(
    encoding="utf-8"))
UNITS = {"deg": ("deg", "deg^2"), "um2": ("um^2",)}


def measured_bank(name):
    """One bank of ``TOF_BANKS``: every row in one stage, from an earlier fit's values."""
    b = TOF_BANKS[name]
    path = Path(os.environ["WP2017_DATA"]) / b["file"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != b["sha256"]:
        raise SystemExit(f"{path.name} is not the file the start values belong to")
    data = rx.read_pattern(path, **({"bank": b["bank"]} if b["bank"] else {}))
    data = data.model_copy(update={"excluded_regions": [tuple(r) for r in b["excluded"]]}
                           | ({"intensity_basis": "density"} if b["density"] else {}))
    return (data, rx.Structure.model_validate(b["structure"]),
            rx.Instrument.model_validate(b["instrument"]),
            rx.RefinementPlan(stages=[rx.Stage("all", b["free"], max_iter=200)]),
            {"tof_limits": tuple(b["limits"])})


def build(family):
    """(data, structure, instrument, plan, fit kwargs) as the acceptance suite fits them."""
    if family in TOF_BANKS:
        return measured_bank(family)
    name, _, variant = family.partition("-")
    if name in ("lab6", "fap", "nac"):
        from tests.test_window_domain import _protocol
        data, st, ins, plan, kw = _protocol(name)
    elif name.startswith("cpd1") or name == "corundum":
        import tests.test_acceptance_qpa_roundrobin as q
        one = name == "corundum"
        data = rx.read_pattern(q.DATA / ("corundum.prn" if one else f"cpd-1{name[-1]}.prn"))
        st = rx.Structure(phases=[q.corundum_phase()] if one else
                          [q.corundum_phase(), q.zincite_phase(), q.fluorite_phase()])
        ins, plan, kw = q.qarr_instrument(), q.qpa_plan(), {}
        q.seed_scales(st, ins, data)
    elif name in ("pbso4n", "pbso4x"):
        import tests.test_acceptance_pbso4_round_robin as p
        n = name == "pbso4n"
        data = rx.read_pattern(p.GPX, scan=0 if n else 1)
        st, ins, plan = (p._single_crystal_structure(), (p._neutron if n else p._xray)(data),
                         p._plan())
        kw = {"two_theta_limits": p.NEUTRON_LIMITS if n else p.XRAY_LIMITS}
    elif name == "lamno3":
        import tests.test_acceptance_magnetic_lamno3 as m
        from rietx.crystallography.cif import structure_from_cif
        data = rx.read_pattern(m.DATA / "gsas2_bt1_lamno3_50K.gsas").model_copy(
            update={"excluded_regions": [m.CONTAMINANT]})
        st, ins = structure_from_cif(m.DATA / "gsas2_bt1_lamno3.cif"), m._instrument()
        plan, kw = m._plan(m.NUCLEAR_STAGES), {"two_theta_limits": m.LIMITS}
    else:
        raise SystemExit(f"unknown family {family!r}")
    if variant == "wheld":
        next(s for s in plan.stages if s.name == "sample_broadening").turn_off = [
            "instrument.profile.w"]
    elif variant == "lor":
        plan.stages.append(rx.Stage("lor", ["phases.0.lor_size", "phases.0.lor_strain"],
                                    turn_off=["instrument.profile.x", "instrument.profile.y"]))
    return data, st, ins, plan, kw


def scaled(which, factor):
    """The constant times ``factor``: the deg^2 size is its square, so it goes by factor^2."""
    return {u: SHIPPED[u] * factor ** (2 if u == "deg^2" else 1) for u in UNITS[which]}


def fit(which, family, factor=1.0, *, noise=0, marked=True):
    """``noise`` is the sign of the nudge on every nonzero start, 0 for none."""
    data, st, ins, plan, kw = build(family)
    if which == "um2":
        st.phases[0].extinction = 0.0
        if not any("extinction" in g for s in plan.stages for g in s.turn_on):
            plan.stages.append(rx.Stage("extinction", ["phases.0.extinction"], seed=1e-3))
    ref = rx.Refinement(st, ins, history=False)
    if noise:
        nudge = noise * NUDGE
        ref.set_values({r.path: r.value * (1 + (nudge if r.lo <= r.value * (1 + nudge) <= r.hi
                                                else -nudge))
                        for r in ref.parameters() if r.refinable and r.value != 0.0})
    basis = refine.width_flat_basis
    vector.FLOOR_SEEDS.update(scaled(which, factor))
    if not marked:
        refine.width_flat_basis = lambda *a, **k: None
    try:
        return ref, ref.fit(data, plan=plan, telemetry=False, **kw)
    finally:
        vector.FLOOR_SEEDS.update(SHIPPED)
        refine.width_flat_basis = basis


def worst(new, old, names) -> str:
    """The esd ratio furthest from 1, its row, and how many rows move past 5e-5 and 1 %."""
    r = [(a / b, n) for a, b, n in zip(new, old, names, strict=True) if a and b]
    top = max(r, key=lambda t: abs(t[0] - 1.0))
    return (f"{top[0]:.6f} {top[1]} ({sum(abs(x - 1) >= 5e-5 for x, _ in r)} rows past 5e-5, "
            f"{sum(abs(x - 1) > 0.01 for x, _ in r)} past 1 %)")


def at_the_answer(which, ref, *, exact=None, zero=False):
    """The covariance at the shipped answer, per Jacobian, against the jax backend's.

    ``zero`` moves extinction alone to 0 first: not a fit, but where the seed is read.
    Returns the jax Jacobian's function, for ``exact`` on a second call to reuse."""
    model = ref._model
    table, theta = ref._answer_covariance[1:3]
    theta = np.array(theta, dtype=np.float64)
    ext = "phases.0.extinction"
    if zero:
        theta[list(table.free_paths).index(ext)] = 0.0
        print("  extinction set to 0, the rest at the answer:")
    probe = ls._make_residual(model, table)
    fun, face = probe(theta), ls._jacobian_for(model, table, "numpy")
    names, n = list(table.free_paths), len(theta)

    def esds(jac):
        u = ls.measure_uncertainties(model, table, theta, jac, fun, probe=probe,
                                     face_jacobian=face)
        return [float(v) if np.isfinite(v) else None for v in u.stderr]

    flat = refine.width_flat_basis([model], [table], [np.arange(n)], theta)
    keep = np.eye(n) if flat is None else np.eye(n) - flat @ flat.T
    exact = exact or ls._jacobian_for(model, table, "jax")
    truth = esds(np.asarray(exact(theta)) @ keep)
    print(f"  flat width directions: {0 if flat is None else flat.shape[1]}")
    for factor in (1.0, 10.0, 0.1) + ((1e-4, 1e3, 1e6) if which == "um2" else ()):
        vector.FLOOR_SEEDS.update(scaled(which, factor))
        try:
            jac = ls._jacobian_for(model, table, "numpy")(theta)
        finally:
            vector.FLOOR_SEEDS.update(SHIPPED)
        print(f"  x{factor:g} over the accurate esd: as built {worst(esds(jac), truth, names)}")
        print(f"  {'':{len(f'x{factor:g}')}} projected {worst(esds(jac @ keep), truth, names)}")
        if which == "um2":
            own, true = (e[names.index(ext)] for e in (esds(jac), truth))
            print(f"  {'':{len(f'x{factor:g}')}} extinction's own "
                  f"{own / true if own and true else None}")
    return exact


def tof_bank():
    """The um^2 size where the whole model is differenced: extinction on a synthetic bank."""
    from rietx.model.forward_tof import compile_tof_model
    from rietx.params.vector import ParameterTable
    from tests import test_forward_tof as t
    from tests.test_cross_backend import _forward_richardson

    data, _ = t.synthetic_pattern()
    for ext in (0.0, 1.0):
        st, ins = t.silicon(), t.bank()
        st.phases[0].extinction = ext
        table = ParameterTable(st, ins)
        table.set_vary(["*"], False)
        table.set_vary(["phases.0.scale", "phases.0.cell.a", "phases.0.atoms.*.biso",
                        "phases.0.extinction", "instrument.background.*"], True)
        model = compile_tof_model(st, ins, data)
        theta = table.x0()
        fun = ls._make_residual(model, table)(theta)
        esd = {}
        for factor in (1.0, 10.0, 0.1):
            vector.FLOOR_SEEDS.update(scaled("um2", factor))
            try:
                jac = ls._jacobian_for(model, table, "numpy")(theta)
            finally:
                vector.FLOOR_SEEDS.update(SHIPPED)
            esd[factor] = ls.covariance_estimates(jac, fun, len(theta))[0]
        near, far = (ls.covariance_estimates(j, fun, len(theta))[0]
                     for j in _forward_richardson(model, table, theta))
        print(f"tof bank, extinction {ext:g}: "
              f"x10 {worst(esd[10.0], esd[1.0], table.free_paths)}; "
              f"/10 {worst(esd[0.1], esd[1.0], table.free_paths)}; x1 over Richardson "
              f"{worst(esd[1.0], near, table.free_paths)}, Richardson's own "
              f"{worst(far, near, table.free_paths)}")


def main(which, family) -> None:
    warnings.simplefilter("ignore")
    print("rietx", Path(rx.__file__).parent.name, rx.__version__, which, family)
    if family == "tof":
        return tof_bank()
    arms = {"x1": (1.0, {}), "x10": (10.0, {}), "/10": (0.1, {}), "noise": (1.0, {"noise": 1})}
    if family in TOF_BANKS:
        arms["noise-"] = (1.0, {"noise": -1})
    if which == "deg" and family == "cpd1a":
        arms |= {f"unmarked {a}": (arms[a][0], {"marked": False}) for a in ("x1", "x10", "/10")}
    first = None
    for arm, (factor, how) in arms.items():
        ref, res = fit(which, family, factor, **how)
        rows = {p.path: (p.value, p.stderr) for p in res.parameters}
        if first is None:
            first, base = ref, rows
        moved = max(abs(rows[p][0] - v) / e for p, (v, e) in base.items() if e)
        blind = max(((abs(rows[p][0] - v), p) for p, (v, e) in base.items() if not e),
                    default=None)
        shown = [p for p in ("instrument.profile.w", "phases.1.lor_size", "phases.0.extinction")
                 if p in rows and (which == "um2") == p.endswith("extinction")]
        print(f"  {arm}: Rwp {res.statistics.rwp:.9f}; values within {moved:.1e} esd; esd ratio "
              f"{worst([r[1] for r in rows.values()], [base[p][1] for p in rows], list(rows))}; "
              f"rows with an esd {sum(e is not None for _, e in rows.values())} of {len(rows)}; "
              + (f"a row without one moves {blind[0]:.1e} ({blind[1]}); " if blind else "")
              + ", ".join(f"{p} {rows[p][0]:.6g} esd {rows[p][1] and round(rows[p][1], 6)}"
                          for p in shown))
    exact = at_the_answer(which, first)
    if family in TOF_BANKS:
        at_the_answer(which, first, exact=exact, zero=True)


if __name__ == "__main__":
    main(*sys.argv[1:3])
