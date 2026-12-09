"""P2 (review tofan): the scratch Rust kernel tof_b2b against rietx's numpy profile functions on the real window
arrays TJ saved (read only).  Rows are rebuilt as runs of equal (alpha, beta, sigma, gamma), i.e. one reflection's
window each; x = dt and pos = 0, so the kernel's x - pos is dt exactly.
usage: PYTHONPATH=<tree>/src venv/bin/python bench.py <npz> <label> <out.json> [threads]
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import rietx
import rietx_kernels as K
from rietx.model.profiles import faddeeva
from rietx.model.profiles import tof as T

print("rietx", rietx.__file__, "| kernels", K.__file__, flush=True)
npz, label, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
threads = int(sys.argv[4]) if len(sys.argv) > 4 else 8
z = np.load(npz)
dt, a, b, s, g = (np.ascontiguousarray(z[k], dtype=np.float64) for k in ("dt", "alpha", "beta", "sigma", "gamma"))
kind_name = str(z["kind"])
kind = 0 if kind_name == "gaussian" else 1
n = len(dt)
change = np.flatnonzero((np.diff(a) != 0) | (np.diff(b) != 0) | (np.diff(s) != 0) | (np.diff(g) != 0)) + 1
starts = np.concatenate([[0], change])
off = np.concatenate([starts, [n]]).astype(np.int64)
R = len(starts)
ra, rb, rs, rg = a[starts].copy(), b[starts].copy(), s[starts].copy(), g[starts].copy()
pos = np.zeros(R)
rows = np.arange(R, dtype=np.int64)
WL, WA, ISP, S8 = float(faddeeva._WEIDEMAN_L), np.ascontiguousarray(faddeeva._WEIDEMAN_A), float(faddeeva._INV_SQRT_PI), T.SQRT_8LN2
print(f"{label}: {kind_name}, {n} window points, {R} rows (mean {n / R:.0f} points/row)", flush=True)


def numpy_forward():
    return T.back_to_back_gaussian(dt, a, b, s) if kind == 0 else T.back_to_back_pseudovoigt(dt, a, b, s, g)


def numpy_bases():
    if kind == 0:
        return T.back_to_back_gaussian_derivs(dt, a, b, s)
    return T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g)


def kern(want, nthreads):
    outs = [np.empty(n) for _ in range(6 if want else 1)] + [np.empty(0)] * (0 if want else 5)
    if want and kind == 0:
        outs[5] = np.empty(0)

    def run(lo, hi):
        K.tof_b2b(*outs, want, kind, dt, off, rows, pos, ra, rb, rs, rg, WL, WA, ISP, S8, lo, hi)

    if nthreads == 1:
        run(0, R)
    else:
        # split on estimated work (window points), as compiled._splits does, into 4x as many tasks as workers
        cum = off[1:]
        cuts = np.searchsorted(cum, np.linspace(0, n, 4 * nthreads + 1)[1:-1])
        bounds = np.unique(np.concatenate([[0], cuts, [R]]))
        list(POOL.map(lambda lh: run(*lh), zip(bounds[:-1], bounds[1:])))
    return outs if want else outs[0]


POOL = ThreadPoolExecutor(threads)


def timed(fn, reps):
    ts = []
    r = None
    for _ in range(reps):
        t0 = time.perf_counter()
        r = fn()
        ts.append(time.perf_counter() - t0)
    return r, ts


reps = 3
f_np, t_fnp = timed(numpy_forward, reps)
b_np, t_bnp = timed(numpy_bases, reps)
f_k1, t_fk1 = timed(lambda: kern(0, 1), reps)
b_k1, t_bk1 = timed(lambda: kern(1, 1), reps)
f_kt, t_fkt = timed(lambda: kern(0, threads), reps)
b_kt, t_bkt = timed(lambda: kern(1, threads), reps)

names = ["omega", "d_dt", "d_alpha", "d_beta", "d_sigma", "d_gamma"][: 5 if kind == 0 else 6]
agree = {}


def cmp(name, ref, got):
    ref, got = np.asarray(ref), np.asarray(got)
    bit = int(np.count_nonzero(ref == got))
    scale = float(np.max(np.abs(ref))) or 1.0
    rel = float(np.max(np.abs(ref - got))) / scale
    elem = np.abs(ref - got) / np.maximum(np.abs(ref), 1e-300)
    agree[name] = dict(bit_equal=bit, of=len(ref), max_rel_to_plane_max=rel,
                       max_rel_elementwise=float(np.max(elem[np.abs(ref) > 1e-12 * scale])) if np.any(np.abs(ref) > 1e-12 * scale) else 0.0)
    print(f"  {name:8s} bit-equal {bit}/{len(ref)} ({100 * bit / len(ref):.2f} %)  max|diff|/max|plane| {rel:.1e}"
          f"  elementwise (|ref|>1e-12 max) {agree[name]['max_rel_elementwise']:.1e}", flush=True)


cmp("forward", f_np, f_k1)
cmp("forward_threaded", f_np, f_kt)
for k, nm in enumerate(names):
    cmp(nm, b_np[k], b_k1[k])
assert all(np.array_equal(x, y) for x, y in zip(b_k1, b_kt)), "threaded bases differ from serial"
# the value the bases return against the forward (one spelling?)
cmp("bases_value_vs_forward", f_np, b_k1[0])


def rng(ts):
    return f"{min(ts) * 1e3:.1f}-{max(ts) * 1e3:.1f} ms"


print(f"numpy forward {rng(t_fnp)} | bases {rng(t_bnp)}")
print(f"kernel 1 thread forward {rng(t_fk1)} ({min(t_fnp) / min(t_fk1):.1f}x) | bases {rng(t_bk1)} ({min(t_bnp) / min(t_bk1):.1f}x)")
print(f"kernel {threads} threads forward {rng(t_fkt)} ({min(t_fnp) / min(t_fkt):.1f}x) | bases {rng(t_bkt)} ({min(t_bnp) / min(t_bkt):.1f}x)")
json.dump(dict(label=label, kind=kind_name, n=n, rows=R, threads=threads, agree=agree,
               t_numpy_forward=t_fnp, t_numpy_bases=t_bnp, t_k1_forward=t_fk1, t_k1_bases=t_bk1,
               t_kt_forward=t_fkt, t_kt_bases=t_bkt, utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
          open(out_path, "w"), indent=1)
