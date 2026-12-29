"""WP-2017 group R4: WP-2002's floor-hold arm on group R's four families (PR #1577, Q39).

``width_twins_held`` holds the instrument's width when a specimen twin of the same angular shape is
free with it.  The alternative WP-2002's 9th session prototyped holds the specimen width that lands
on its floor of 0 and frees the instrument's.  Parts, one task kind each:

- ``r4`` the four families of group R's part R1 (``lab6cbn``, ``cpd1a``, ``nac``, ``cucr_cold``),
  arms ``held`` (shipped), ``floor`` and ``none`` (no hold), each from the protocol's Biso, 0.5 and
  1.5 A^2 on every atom (the start WP-2002 found the answer to depend on), and ``noise`` (held,
  starts x(1 + 1e-12)).  ``floor`` is two fits: the shipped one names the specimen rows on their
  floor, then the plan runs again from the start with those rows held at the floor from the first
  stage and the instrument column freed.  A column with no twin on its floor stays held.
  ``cucr_cold``'s instrument comes from a ``.prm``, whose widths a plan may no longer free
  (``HOLD_BLOCKED_PLAN``), so every arm unlocks them; group R ran before that lock.
- ``seeds`` cpd-1a with ``FLOOR_SEEDS`` x1, x10, /10, under the shipped hold (``shipped``) and
  with ``instrument.profile.w`` held too (``w_held``).  1/cos^2 - tan^2 = 1, so W - d with every
  ``gauss_size`` + d and every ``gauss_strain`` - d leaves the pattern unchanged; ``flat`` is
  the norm of that combination of the last Jacobian's columns over the norm of W's.

    .venv/bin/python docs/wp/2017-batch/group_r4.py          # every task
    .venv/bin/python docs/wp/2017-batch/group_r4.py canary   # nac held and floor
    .venv/bin/python docs/wp/2017-batch/group_r4.py summary  # write group_r4_summary.md

``WP2017R_RAW`` and ``WP2017R_WORKERS`` as in group_r.py.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import group_p as gp  # noqa: E402
import group_r as gr  # noqa: E402
import numpy as np  # noqa: E402

import rietx as rx  # noqa: E402
from rietx.params import vector  # noqa: E402

refine_mod = gr.refine_mod
ls = importlib.import_module("rietx.optimize.least_squares")
gr.JSONL = gr.RAW / "group_r4.jsonl"
SUMMARY = HERE / "group_r4_summary.md"
ARMS = ("held", "floor", "none")
BISO = (None, 0.5, 1.5)
FLAT_ROWS = ("instrument.profile.w", "phases.0.gauss_size", "phases.0.gauss_strain")


def _hold_floored(floored: set[str]):
    def hold(table, unseen):
        out = [p for p in table.free_paths if p in floored]
        for p in out:
            table.entries[table._paths[p]].value = 0.0
        reach = refine_mod._reach_beyond_self(table, out) if out else {}
        table.set_vary(out, False)
        table.refresh_ties()
        held, more, pairs = refine_mod._hold_width_twins(table, unseen)
        return out + held, reach | more, pairs
    return hold


def _fit(family: str, hold, biso=None, nudge=False):
    data, st, ins, plan, kw = gr._r1_build(family)
    if family == "cucr_cold":
        for name in gr.WIDTHS:
            getattr(ins.profile, name).vary = None
    if biso is not None:
        for phase in st.phases:
            for atom in phase.atoms:
                atom.biso.value = biso
    real = refine_mod._hold_width_twins
    ref = rx.Refinement(st, ins, history=False)
    if nudge:
        gp._nudged(ref)

    def call(table, unseen):
        with gp._set(refine_mod, _hold_width_twins=real):
            return hold(table, unseen)

    with gp._set(refine_mod, _hold_width_twins=call if hold else real):
        result = ref.fit(data, plan=plan, **kw)
    return ref, result, data


def _on_floor(ref) -> set[str]:
    """Specimen widths at 0; the caller keeps the ones a stage named as a free twin."""
    return {f"phases.{i}.{n}" for i, ph in enumerate(ref.fitted_structure.phases)
            for n in gr.PHASE_WIDTHS if getattr(ph, n).value <= 0.0}


def _r4(task: dict) -> dict:
    family, arm, biso = task["family"], task["arm"], task["biso"]
    hold = (lambda table, unseen: ([], {}, {})) if arm == "none" else None
    ref, result, data = _fit(family, hold, biso, nudge=arm == "noise")
    extra = {}
    if arm == "floor":
        twins = {t for s in result.stages for ts in s.width_twins_held.values() for t in ts}
        floored = _on_floor(ref) & twins
        extra = {"floored": sorted(floored), "first_rwp": result.statistics.rwp}
        if floored:
            ref, result, data = _fit(family, _hold_floored(floored), biso)
    return gr._row(ref, result, data) | extra


def _seeds(task: dict) -> dict:
    factor, w_held = task["factor"], task["arm"] == "w_held"

    def hold(table, unseen):
        held, reach, pairs = refine_mod._hold_width_twins(table, unseen)
        w = FLAT_ROWS[0]
        if any(p.endswith("gauss_size") for p in table.free_paths) and table.set_vary([w], False):
            held, reach = held + [w], reach | refine_mod._reach_beyond_self(table, [w])
        return held, reach, pairs

    last: dict = {}
    real = ls._make_jacobian

    def make(model, table, *a, **kw):
        jac = real(model, table, *a, **kw)

        def wrapped(theta, *b, **k):
            out = jac(theta, *b, **k)
            last.update(J=np.array(out), names=list(table.free_paths))
            return out
        return wrapped

    old = dict(vector.FLOOR_SEEDS)
    try:
        for k in vector.FLOOR_SEEDS:
            vector.FLOOR_SEEDS[k] = old[k] * factor
        with gp._set(ls, _make_jacobian=make):
            ref, result, data = _fit("cpd1a", hold if w_held else None)
    finally:
        vector.FLOOR_SEEDS.update(old)
    row = gr._row(ref, result, data)
    names, J = last["names"], last["J"]
    col = {p: J[:, c] for c, p in enumerate(names)}
    flat = None
    if FLAT_ROWS[0] in col:
        v = -col[FLAT_ROWS[0]]
        for i in range(len(ref.fitted_structure.phases)):
            v = v + col[f"phases.{i}.gauss_size"] - col[f"phases.{i}.gauss_strain"]
        flat = float(np.linalg.norm(v) / np.linalg.norm(col[FLAT_ROWS[0]]))
    return row | {"flat": flat, "last_free": names}


gr.PARTS.update(r4=_r4, seeds=_seeds)


def fit_one(task: dict) -> dict:          # spawned workers import this module, not group_r
    return gr.fit_one(task)


def _key(t: dict) -> tuple:
    return (t["part"], t["family"], t["arm"], str(t.get("biso")), str(t.get("factor")))


def _tasks() -> list[dict]:
    tasks = [{"part": "r4", "family": f, "arm": a, "biso": b}
             for f in gr.R1_FAMILIES for a in ARMS for b in BISO]
    tasks += [{"part": "r4", "family": f, "arm": "noise", "biso": None} for f in gr.R1_FAMILIES]
    return tasks + [{"part": "seeds", "family": "cpd1a", "arm": a, "factor": x}
                    for a in ("shipped", "w_held") for x in (1.0, 10.0, 0.1)]


def summary() -> None:
    rows = {_key(r): r for r in gr.read_rows()}
    meta = next((r["meta"] for r in rows.values() if "meta" in r), {})
    f = gp._fmt
    lines = ["# WP-2017 group R4, read from group_r4.jsonl", "",
             f"head {meta.get('head', '?')[:9]}, {meta.get('platform', '?')}, numpy "
             f"{meta.get('numpy', '?')}, rietx-kernels {meta.get('kernels', '?')}, compiled tier on.",
             f"{len(rows)} rows, {sum('error' in r for r in rows.values())} errors.", ""]
    lines += [f"- error: {k}: {r['error']}" for k, r in rows.items() if "error" in r]
    lines += ["## R4. The floor-hold arm", "",
              "Start shift: the largest move of a row that is not background between the Biso 0.5 "
              "and 1.5 starts of one arm, plain esd over the larger esd (bar 0.1). Against held: the "
              "same measure against the held arm of the same start.", "",
              "| family | arm | Biso start | Rwp | evals | against held | row | off the widths | "
              "QPA wt % | X, Y | specimen rows held at 0 | flat/bound codes |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for fam in gr.R1_FAMILIES:
        for arm in (*ARMS, "noise"):
            for b in BISO:
                r = rows.get(("r4", fam, arm, str(b), "None"))
                if r is None or "error" in r:
                    continue
                base = rows.get(("r4", fam, "held", str(b), "None"))
                s, p = gp._shift(r["rows"], base["rows"])
                o, _ = gp._shift(gr._off_widths(r["rows"]), gr._off_widths(base["rows"]))
                lines.append(
                    f"| {fam} | {arm} | {b or 'protocol'} | {r['rwp']:.6f} | {r['n_eval']} | {f(s)} | "
                    f"{p or '-'} | {f(o)} | {gr._frac(r)} | {gr._wd(r, ['instrument.profile.x', 'instrument.profile.y'])} | "
                    f"{', '.join(r.get('floored', [])) or '-'} | {gr._flat_codes(r)} |")
    lines += ["", "| family | arm | start shift | row | off the widths | row |", "|---|---|---|---|---|---|"]
    for fam in gr.R1_FAMILIES:
        for arm in ARMS:
            a, b = (rows.get(("r4", fam, arm, x, "None")) for x in ("0.5", "1.5"))
            if not a or not b or "error" in a or "error" in b:
                continue
            s, p = gp._shift(a["rows"], b["rows"])
            o, q = gp._shift(gr._off_widths(a["rows"]), gr._off_widths(b["rows"]))
            lines.append(f"| {fam} | {arm} | {f(s)} | {p or '-'} | {f(o)} | {q or '-'} |")
    lines += ["", "## Floor seeds on cpd-1a's state", "",
              "| hold | FLOOR_SEEDS | Rwp | W esd | gauss_size esds | gauss_strain esds | flat "
              "combination over W's column | codes |", "|---|---|---|---|---|---|---|---|"]
    for arm in ("shipped", "w_held"):
        for x in (1.0, 10.0, 0.1):
            r = rows.get(("seeds", "cpd1a", arm, "None", str(x)))
            if r is None or "error" in r:
                continue
            esd = {p: v[1] for p, v in r["rows"].items()}
            g = lambda n, esd=esd: ", ".join(f(esd.get(f"phases.{i}.{n}")) for i in range(3))  # noqa: E731
            lines.append(f"| {arm} | x{x:g} | {r['rwp']:.6f} | {f(esd.get(FLAT_ROWS[0]))} | "
                         f"{g('gauss_size')} | {g('gauss_strain')} | {f(r['flat'])} | {gr._flat_codes(r)} |")
    SUMMARY.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(SUMMARY.read_text())


def main(argv: list[str]) -> None:
    if argv == ["summary"]:
        return summary()
    tasks = _tasks()
    if argv == ["canary"]:
        tasks = [t for t in tasks if t["family"] == "nac" and t["arm"] in ("held", "floor")
                 and t.get("biso") is None]
    gr._key, gr.fit_one = _key, fit_one
    gr.sweep(tasks)
    return None


if __name__ == "__main__":
    main(sys.argv[1:])
