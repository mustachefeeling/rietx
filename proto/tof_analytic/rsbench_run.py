"""PROTOTYPE (proto/tof-analytic-20261209; first written as measurement TJ): run the scratch Rust bench (rsbench/) on real window arrays and hold it against rietx's numpy.

usage: (cd proto/tof_analytic/rsbench && cargo build --release); PYTHONPATH=src python proto/tof_analytic/rsbench_run.py <out.json> <arrays.npz> [...]
"""
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import rietx as rx
from rietx.model.profiles import faddeeva as F
from rietx.model.profiles import tof as T

HERE = Path(__file__).parent
BIN = HERE / "rsbench" / "target" / "release" / "tjbench"
print("rietx", rx.__file__, flush=True)


def med(fn, reps=5):
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return min(ts)


rows = []
for path in sys.argv[2:]:
    z = np.load(path)
    dt, a, b, s, g = (np.ascontiguousarray(z[k], dtype=np.float64) for k in ("dt", "alpha", "beta", "sigma", "gamma"))
    kind = str(z["kind"])
    if kind != "pseudovoigt":
        g = np.zeros_like(g)
    d = Path(os.environ.get("PROTO_OUT", "out")) / "rsio" / Path(path).stem
    d.mkdir(parents=True, exist_ok=True)
    for name, arr in (("dt", dt), ("a", a), ("b", b), ("s", s), ("g", g)):
        arr.astype("<f8").tofile(d / f"{name}.f64")
    np.concatenate([[F._WEIDEMAN_L], F._WEIDEMAN_A]).astype("<f8").tofile(d / "weid.f64")
    res = {}
    for th in (1, 8):
        outp = subprocess.run([str(BIN), str(d), str(th), "5"], capture_output=True, text=True, check=True).stdout
        for line in outp.splitlines():
            what = line.split()[0]
            res[(what, th)] = float(line.split("best_s=")[1])
    f = (lambda: T.back_to_back_pseudovoigt(dt, a, b, s, g)) if kind == "pseudovoigt" else \
        (lambda: T.back_to_back_gaussian(dt, a, b, s))
    fd = (lambda: T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g)) if kind == "pseudovoigt" else \
        (lambda: T.back_to_back_gaussian_derivs(dt, a, b, s))
    t_np, t_np_d = med(f), med(fd)
    ref_h = np.asarray(f())
    ref_d = fd()
    got = {k: np.fromfile(d / f"{k}.out.f64", dtype="<f8") for k in ("h", "ddt", "da", "db", "ds", "dg")}
    agree = {"value": float(np.max(np.abs(got["h"] - ref_h)) / np.max(np.abs(ref_h)))}
    for k, r in zip(("ddt", "da", "db", "ds", "dg"), ref_d[1:]):
        r = np.asarray(r)
        agree[k] = float(np.max(np.abs(got[k] - r)) / np.max(np.abs(r)))
    row = dict(file=path, kind=kind, n=int(len(dt)), numpy_value_s=t_np, numpy_partials_s=t_np_d,
               rust_value_1t=res[("value", 1)], rust_partials_1t=res[("partials", 1)],
               rust_value_8t=res[("value", 8)], rust_partials_8t=res[("partials", 8)], agreement=agree)
    rows.append(row)
    print(f"{Path(path).name} n={row['n']} {kind}: numpy value {t_np*1e3:.1f} ms, partials {t_np_d*1e3:.1f} ms | "
          f"rust 1 thread value {row['rust_value_1t']*1e3:.1f} ms ({t_np/row['rust_value_1t']:.1f}x), partials "
          f"{row['rust_partials_1t']*1e3:.1f} ms ({t_np_d/row['rust_partials_1t']:.1f}x) | 8 threads value "
          f"{row['rust_value_8t']*1e3:.1f} ms ({t_np/row['rust_value_8t']:.1f}x), partials "
          f"{row['rust_partials_8t']*1e3:.1f} ms ({t_np_d/row['rust_partials_8t']:.1f}x) | agreement {agree}",
          flush=True)
json.dump(dict(rietx_file=rx.__file__, rows=rows, utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
          open(sys.argv[1], "w"), indent=1)
