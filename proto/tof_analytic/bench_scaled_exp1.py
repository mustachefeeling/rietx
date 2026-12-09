"""PROTOTYPE (proto/tof-analytic-20261209, rung R0): the branch-split numpy `scaled_exp1` against main's `where` form.

usage: PYTHONPATH=src python proto/tof_analytic/bench_scaled_exp1.py <out.json> [<arrays.npz> ...]

With no arrays it runs on a synthetic set of arguments (the type-3 bank of tests/test_tof_refine.py's shape
parameters, spread over a wide dt range).  With window arrays (written by measure_bank.py) it builds the two
`scaled_exp1` arguments the type-3 Lorentzian half uses, P = alpha*dt - i*alpha*Gamma/2 and
Q = -beta*dt + i*beta*Gamma/2, exactly as `back_to_back_lorentzian` does.

Checks, per argument array:
  * bit identity: `rietx.model.profiles.tof.scaled_exp1` (the branch-split form on this branch) against
    `_where_form` below (main's numpy path at 96cd174eb, copied verbatim);
  * positive arm: a variant that routes one wedge element to the continued fraction must NOT be bit-identical
    (if it were, the identity check could not fail);
  * timing, min and max of 5.
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np

import rietx as rx
from rietx.model.profiles import tof as T

print("rietx", rx.__file__, flush=True)


def _where_form(z, force_fraction=None):
    """Main's numpy path of scaled_exp1 (96cd174eb), verbatim but for the optional positive-arm switch."""
    z = np.asarray(z, dtype=np.complex128)
    absz = np.abs(z)
    use_series = (absz + np.real(z) <= T._SERIES_WEDGE) & (absz <= T._SERIES_RADIUS)
    if force_fraction is not None:
        use_series = use_series.copy()
        use_series.flat[force_fraction] = False
    zs = np.where(use_series, z, 1.0 + 0.0j)
    term = zs
    acc = zs
    for n in range(2, T._SERIES_TERMS + 1):
        term = -term * zs / n
        acc = acc + term / n
    series = np.exp(zs) * (-T._EULER_GAMMA - np.log(zs) + acc)
    zc = np.where(use_series, 100.0 + 0.0j, z)
    dd = 1.0 / (zc + 1.0)
    f = dd
    c = None
    done = absz < 0.0
    for n in range(2, T._LENTZ_STEPS + 1):
        a = -float((n - 1) * (n - 1))
        b = zc + float(2 * n - 1)
        dd = b + a * dd
        dd = np.where(dd == 0.0, T._LENTZ_TINY + 0.0j, dd)
        c = b if c is None else b + a / c
        c = np.where(c == 0.0, T._LENTZ_TINY + 0.0j, c)
        dd = 1.0 / dd
        delta = c * dd
        f = np.where(done, f, f * delta)
        done = done | (np.abs(delta - 1.0) < T._LENTZ_TOL)
        if bool(np.all(done)):
            break
    return np.where(use_series, series, f)


def spread(fn, n=5):
    ts, r = [], None
    for _ in range(n):
        t0 = time.perf_counter()
        r = fn()
        ts.append(time.perf_counter() - t0)
    return [min(ts), max(ts)], r


def arguments(path):
    if path is None:
        rng = np.random.default_rng(20261209)
        n = 200_000
        dt = rng.uniform(-3000.0, 6000.0, n)
        a = np.full(n, 0.12)
        b = np.full(n, 0.03)
        s = rng.uniform(5.0, 60.0, n)
        g = rng.uniform(0.5, 30.0, n)
        label = "synthetic"
    else:
        z = np.load(path)
        dt, a, b, s, g = (np.ascontiguousarray(z[k], dtype=np.float64) for k in ("dt", "alpha", "beta", "sigma",
                                                                                   "gamma"))
        label = path.rsplit("/", 1)[-1]
    big_gamma, _, _ = T.tof_pseudovoigt_widths(s, g)
    big_gamma = np.where(big_gamma > 0, big_gamma, 1.0)
    return label, {"P": a * dt - 1j * (a * 0.5 * big_gamma), "Q": -b * dt + 1j * (b * 0.5 * big_gamma)}


rows = []
for path in (sys.argv[2:] or [None]):
    label, args = arguments(path)
    for name, arg in args.items():
        t_old, r_old = spread(lambda: _where_form(arg))
        t_new, r_new = spread(lambda: T.scaled_exp1(arg))
        absz = np.abs(arg)
        wedge = (absz + arg.real <= T._SERIES_WEDGE) & (absz <= T._SERIES_RADIUS)
        positive_arm = None
        if wedge.any():
            k = int(np.flatnonzero(wedge.ravel())[0])
            positive_arm = not bool(np.array_equal(_where_form(arg, force_fraction=k), r_new))
        row = dict(arrays=label, argument=name, n=int(arg.size), frac_series=float(wedge.mean()),
                   bit_identical=bool(np.array_equal(r_old, r_new)),
                   positive_arm_detected=positive_arm,
                   where_form_s=t_old, split_form_s=t_new, speedup=[t_old[0] / t_new[1], t_old[1] / t_new[0]])
        rows.append(row)
        print(row, flush=True)
json.dump(dict(rietx_file=rx.__file__, utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), rows=rows),
          open(sys.argv[1], "w"), indent=1)
ok = all(r["bit_identical"] for r in rows) and all(r["positive_arm_detected"] in (True, None) for r in rows)
print("ALL BIT-IDENTICAL, positive arm detected" if ok else "FAILED", flush=True)
sys.exit(0 if ok else 1)
