"""P2b: grid corners, the gamma = 0 partial, and a numpy compress variant of scaled_exp1."""
from __future__ import annotations

import itertools
import json
import os
import time
from pathlib import Path

import numpy as np

from rietx.model.profiles import tof as T

import tofk

HERE = Path(__file__).parent
OUT = Path(os.environ.get("PROTO_OUT", "out"))
OUT.mkdir(parents=True, exist_ok=True)
TJ = Path(os.environ.get("PROTO_ARRAYS", "arrays"))  # window arrays from measure_bank.py
NAMES = ("omega", "d_pos", "d_alpha", "d_beta", "d_sigma", "d_gamma")
out = {}

# (i) the grid, split
groups = {"sigma_at_floor_1e-4": {}, "gamma_1e-6": {}, "rest": {}}
for a, b, s, g in itertools.product((0.05, 0.3, 1.0, 5.0, 1e3), (0.01, 0.05, 0.3, 30.0), (1e-4, 0.05, 2.0, 10.0, 50.0),
                                    (1e-6, 0.01, 1.0, 10.0, 50.0)):
    dt = np.linspace(-(8 * s + 400 * g + 12 / a), 8 * s + 400 * g + 12 / b, 2001)
    one = np.ones(1)
    par = tofk.row_params(np.zeros(1), a * one, b * one, s * one, g * one)
    o6 = np.zeros((6, len(dt)))
    tofk.run(o6, dt, np.array([0]), np.array([len(dt)]), np.array([0, len(dt)]), par)
    with np.errstate(all="ignore"):
        ref = np.stack(T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g))
    ref[1] = -ref[1]
    grp = groups["sigma_at_floor_1e-4" if s == 1e-4 else "gamma_1e-6" if g == 1e-6 else "rest"]
    for k in range(6):
        e = float(np.max(np.abs(o6[k] - ref[k])) / np.max(np.abs(ref[k])))
        if e > grp.get(NAMES[k], (0.0,))[0]:
            grp[NAMES[k]] = (e, a, b, s, g)
out["grid_split"] = groups
for k, v in groups.items():
    print("(i)", k, {n: f"{e[0]:.1e}" for n, e in v.items()})

# (ii) gamma = 0
orig = T._concrete
res = {}
for a, b, s in ((0.3, 0.05, 10.0), (0.05, 0.02, 40.0), (2.0, 0.3, 3.0)):
    dt = np.linspace(-8 * s - 12 / a, 8 * s + 12 / b, 801)
    T._concrete = lambda x: None
    try:
        H, d_dt, d_a, d_b, d_s, d_g = T.back_to_back_pseudovoigt_derivs(dt, a, b, np.full_like(dt, s), np.zeros_like(dt))
    finally:
        T._concrete = orig
    f = lambda gg: T.back_to_back_pseudovoigt(dt, a, b, s, gg)
    f0 = T.back_to_back_gaussian(dt, a, b, s)
    errs = []
    for h in (1e-2, 1e-3, 1e-4):
        one_sided = (4 * f(h) - f(2 * h) - 3 * f0) / (2 * h)
        errs.append(float(np.max(np.abs(d_g - one_sided)) / np.max(np.abs(one_sided))))
    gH, g_dt, g_da, g_db, g_ds = T.back_to_back_gaussian_derivs(dt, a, b, s)
    res[f"{a},{b},{s}"] = dict(d_gamma_vs_one_sided_h_1em2_1em3_1em4=errs, finite=bool(np.all(np.isfinite(d_g))),
                               value_equals_gaussian=bool(np.array_equal(H, gH)),
                               other_partials_vs_gaussian=float(max(np.max(np.abs(x - y)) / np.max(np.abs(y)) for x, y in
                                                                    ((d_dt, g_dt), (d_a, g_da), (d_b, g_db), (d_s, g_ds)))),
                               continuity_value_gamma_1em9=float(np.max(np.abs(f(1e-9) - f0)) / np.max(f0)))
    print("(ii)", a, b, s, res[f"{a},{b},{s}"])
out["gamma_zero"] = res


# (iii) the compress variant, numpy only
def scaled_exp1_compress(z):
    z = np.asarray(z, dtype=np.complex128)
    absz = np.abs(z)
    use_series = (absz + z.real <= T._SERIES_WEDGE) & (absz <= T._SERIES_RADIUS)
    res_ = np.empty_like(z)
    zs = z[use_series]
    if zs.size:
        term = zs
        acc = zs
        for n in range(2, T._SERIES_TERMS + 1):
            term = -term * zs / n
            acc = acc + term / n
        res_[use_series] = np.exp(zs) * (-T._EULER_GAMMA - np.log(zs) + acc)
    zc = z[~use_series]
    if zc.size:
        dd = 1.0 / (zc + 1.0)
        f = dd
        c = None
        done = np.zeros(zc.shape, dtype=bool)
        for n in range(2, T._LENTZ_STEPS + 1):
            a_ = -float((n - 1) * (n - 1))
            b_ = zc + float(2 * n - 1)
            dd = b_ + a_ * dd
            dd = np.where(dd == 0.0, T._LENTZ_TINY + 0.0j, dd)
            c = b_ if c is None else b_ + a_ / c
            c = np.where(c == 0.0, T._LENTZ_TINY + 0.0j, c)
            dd = 1.0 / dd
            delta = c * dd
            f = np.where(done, f, f * delta)
            done = done | (np.abs(delta - 1.0) < T._LENTZ_TOL)
            if bool(np.all(done)):
                break
        res_[~use_series] = f
    return res_


z = np.load(TJ / "arrays_polaris4_p2.npz")
dt, a, b, s, g = (np.ascontiguousarray(z[k]) for k in ("dt", "alpha", "beta", "sigma", "gamma"))
G, eta, sG = T.tof_pseudovoigt_widths(s, g)
P = a * dt - 1j * (a * 0.5 * G)
Q = -b * dt + 1j * (b * 0.5 * G)


def spread(fn, n=3):
    ts = []
    r = None
    for _ in range(n):
        t0 = time.perf_counter()
        r = fn()
        ts.append(time.perf_counter() - t0)
    return [min(ts), max(ts)], r


comp = {}
for name, arg in (("P", P), ("Q", Q)):
    t_old, r_old = spread(lambda: T.scaled_exp1(arg))
    t_new, r_new = spread(lambda: scaled_exp1_compress(arg))
    absz = np.abs(arg)
    comp[name] = dict(shipped_s=t_old, compress_s=t_new, ratio=[t_old[0] / t_new[1], t_old[1] / t_new[0]],
                      bit_identical=bool(np.array_equal(r_old, r_new)),
                      frac_series=float(np.mean((absz + arg.real <= 8.0) & (absz <= 60.0))), n=int(arg.size))
    print("(iii)", name, comp[name])
out["compress"] = comp
(OUT / "p2b_out.json").write_text(json.dumps(out, indent=1, default=float))
