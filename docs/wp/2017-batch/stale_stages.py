"""WP-2017 Q33: every stage's window loss over the test suite's fits, under both rules of
``STAGE_WINDOWS_STALE``.

A pytest plugin and its reader.  ``last`` is the rule until Q33 (the last stage, and the one before
a closing stage); ``every`` the shipped one.  ``STALE_FACTOR`` multiplies every cell length of the
first Rietveld fit of a ``Refinement`` (a phase on a parent cell is left alone), so the tests'
own assertions fail there and only the records count.  A displaced fit is matched to its own start
by a hash of the pattern, the models, the plan and the arguments.

    cd <repo>; export PYTHONPATH=src:docs/wp/2017-batch
    STALE_OUT=<dir>/own STALE_FACTOR=1    pytest -p stale_stages -m "" tests/test_acceptance_*.py ...
    STALE_OUT=<dir>/x03 STALE_FACTOR=1.03 STALE_ALARM=900 pytest -p stale_stages -m "" ...
    python docs/wp/2017-batch/stale_stages.py <dir>      # write stale_stages_summary.md
"""

from __future__ import annotations

import collections
import functools
import hashlib
import importlib
import json
import os
import re
import signal
import sys
from pathlib import Path

FACTOR = float(os.environ.get("STALE_FACTOR", "1"))
ALARM = int(os.environ.get("STALE_ALARM", "0"))


def _write(row: dict) -> None:
    row |= {"test": os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0], "factor": FACTOR}
    with open(f"{os.environ['STALE_OUT']}.{os.getpid()}.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _stages(stages) -> list:
    from rietx.model.forward import recorded_window_tol
    return [[s.name, s.window_loss, recorded_window_tol(s.window_area_tol),
             s.window_area_tol is not None, s.window_refit_loss, s.status] for s in stages]


def pytest_configure(config) -> None:
    single, joint = (importlib.import_module(f"rietx.{n}") for n in ("refine", "joint"))
    real, fit = single._window_loss_diagnostics, single.Refinement.fit

    def logged(stages, where="single"):
        _write({"kind": "call", "where": where, "stages": _stages(stages)})
        return real(stages)

    single._window_loss_diagnostics = logged
    joint._window_loss_diagnostics = functools.partial(logged, where="joint")

    @functools.wraps(fit)
    def wrapped(self, data, *a, **kw):
        first = not getattr(self, "_stale_seen", False)
        self._stale_seen = True
        skip = ("plan", "events", "progress", "cancel", "label")
        ident = "|".join([repr(list(data.intensity)[:50]), str(len(data.intensity)),
                          self.structure.model_dump_json(), self.instrument.model_dump_json(),
                          repr(kw.get("plan")), str(first),
                          repr(sorted((k, repr(v)) for k, v in kw.items() if k not in skip))])
        key = hashlib.sha1(ident.encode()).hexdigest()[:16]
        moved = FACTOR != 1 and first and kw.get("mode", "rietveld") == "rietveld"
        if moved:
            for p in self.structure.phases:
                if getattr(p, "parent_cell", None) is None:
                    for n in "abc":
                        getattr(p.cell, n).value *= FACTOR
        r = fit(self, data, *a, **kw)
        _write({"kind": "fit", "key": key, "moved": moved, "rwp": r.statistics.rwp,
                "stages": _stages(r.stages)})
        return r

    single.Refinement.fit = wrapped


def pytest_runtest_setup(item) -> None:
    if ALARM:
        def stop(*_):
            raise TimeoutError(f"stale_stages: {ALARM} s")
        signal.signal(signal.SIGALRM, stop)
        signal.alarm(ALARM)


def pytest_runtest_teardown(item) -> None:
    if ALARM:
        signal.alarm(0)


def summary(folder: str) -> None:
    rows = [json.loads(line) for f in sorted(Path(folder).glob("*.jsonl")) for line in open(f)]

    def past(s) -> bool:
        return s[1] is not None and s[1] > s[2]

    def every(r) -> bool:
        return any(map(past, r["stages"]))

    def last(r) -> bool:
        st = r["stages"]
        return past(st[-1]) or (len(st) > 1 and st[-1][0] == "closing" and st[-1][3] and past(st[-2]))

    base = {r["key"]: r["rwp"] for r in rows
            if r["kind"] == "fit" and r["factor"] == 1 and "rwp" in r}
    out = ["# STAGE_WINDOWS_STALE on every stage, over the suite's own fits", "",
           "Written by stale_stages.py. `last` is the rule until Q33, `every` the shipped one. A fit "
           "counts once however many tests share it. `worse` ends more than 2 % above its own start's "
           "Rwp, `back` within it. `acceptance`: the fits of tests/test_acceptance_*.py alone; only fits with a counterpart from their own start are in those "
           "columns.", "",
           "| Cells | Fits | Stages | last | every | acceptance: fits, last, every | "
           "worse: fits, last, every | back: fits, last, every |",
           "|---|---|---|---|---|---|---|---|"]
    where = []
    for factor in sorted({r["factor"] for r in rows}):
        calls = {json.dumps([s[:3] for s in r["stages"]]): r for r in rows
                 if r["kind"] == "call" and r["factor"] == factor and r["stages"]}.values()
        fits = {r["key"]: r for r in rows if r["kind"] == "fit" and r["factor"] == factor
                and r.get("moved") and "rwp" in r and r["key"] in base}.values()
        cols = []
        for worse in (True, False):
            g = [r for r in fits if (r["rwp"] > 1.02 * base[r["key"]]) is worse]
            cols.append(f"{len(g)}, {sum(map(last, g))}, {sum(map(every, g))}" if g else "-")
        acc = [r for r in calls if "test_acceptance_" in r["test"]]
        out.append(f"| x{factor:g} | {len(calls)} | {sum(len(r['stages']) for r in calls)} | "
                   f"{sum(map(last, calls))} | {sum(map(every, calls))} | "
                   f"{len(acc)}, {sum(map(last, acc))}, {sum(map(every, acc))} | {cols[0]} | {cols[1]} |")
        for (name), n in sorted(collections.Counter(
                re.sub(r"tests/test_|\.py.*", "", r["test"]) for r in calls if every(r)).items()):
            m = sum(last(r) for r in calls if name == re.sub(r"tests/test_|\.py.*", "", r["test"]))
            where.append(f"| x{factor:g} | {name} | {m} | {n} |")
    out += ["", "| Cells | Test file | last | every |", "|---|---|---|---|", *where]
    path = Path(__file__).with_name("stale_stages_summary.md")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(path.read_text())


if __name__ == "__main__":
    summary(sys.argv[1])
