"""P2 (review tofan, Point C2): the prototype Rust kernel against the numpy oracle, and its timing."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

import rietx
import rietx_kernels as K
from rietx.model.profiles import tof as T

import tofk

HERE = Path(__file__).parent
OUT = Path(os.environ.get("PROTO_OUT", "out"))
OUT.mkdir(parents=True, exist_ok=True)
TJ = Path(os.environ.get("PROTO_ARRAYS", "arrays"))  # window arrays from measure_bank.py
print("rietx", rietx.__file__, "| kernels", K.__file__, "ABI", K.KERNEL_ABI, "| load", os.getloadavg())
out = {}
NAMES = ("omega", "d_pos", "d_alpha", "d_beta", "d_sigma", "d_gamma")


def spread(fn, n=5):
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return [min(ts), max(ts)]


def compare(got, ref):
    res = {}
    for k, name in enumerate(NAMES[:got.shape[0]]):
        r, g = ref[k], got[k]
        mx = float(np.max(np.abs(r)))
        m = np.abs(r) > 1e-12 * mx
        res[name] = dict(max_abs_over_plane_max=float(np.max(np.abs(g - r)) / mx),
                         max_local_rel=float(np.max(np.abs(g[m] - r[m]) / np.abs(r[m]))),
                         bit_identical_fraction=float(np.mean(g == r)))
    return res


banks = {}
for bank in (2, 4):
    worst = {}
    tot = dict(n=0, rows=0, np_value=[0, 0], np_derivs=[0, 0], rs_value=[0, 0], rs_derivs=[0, 0],
               rs_derivs_t2=[0, 0], rs_derivs_t4=[0, 0], rs_derivs_t8=[0, 0], rs_value_t8=[0, 0])
    pad = dict(sum_width=0, rows_x_wmax=0)
    for ip in range(4):
        z = np.load(TJ / f"arrays_polaris{bank}_p{ip}.npz")
        dt = np.ascontiguousarray(z["dt"])
        a, b, s, g = (np.ascontiguousarray(z[k]) for k in ("alpha", "beta", "sigma", "gamma"))
        ptr, (ar, br, sr, gr) = tofk.rows_from_flat(dt, a, b, s, g)
        nrow, n = len(ptr) - 1, len(dt)
        # every element of a row carries the row's parameters (else the row split is wrong)
        seg = np.repeat(np.arange(nrow), np.diff(ptr))
        assert np.array_equal(ar[seg], a) and np.array_equal(sr[seg], s) and np.array_equal(gr[seg], g)
        par = tofk.row_params(np.zeros(nrow), ar, br, sr, gr)
        i0, i1 = np.ascontiguousarray(ptr[:-1]), np.ascontiguousarray(ptr[1:])
        o6 = np.zeros((6, n))
        o1 = np.zeros((1, n))
        tofk.run(o6, dt, i0, i1, ptr, par)
        tofk.run(o1, dt, i0, i1, ptr, par)
        H, d_dt, d_a, d_b, d_s, d_g = T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g)
        ref = np.stack([H, -d_dt, d_a, d_b, d_s, d_g])
        hv = T.back_to_back_pseudovoigt(dt, a, b, s, g)
        cmp6 = compare(o6, ref)
        cmp1 = compare(o1, hv[None])
        o6t = np.zeros((6, n))
        tofk.run(o6t, dt, i0, i1, ptr, par, threads=8)
        assert np.array_equal(o6t, o6), "the threaded split changed a bit"
        for name, row in {**cmp6, "omega_value_kernel": cmp1["omega"]}.items():
            w = worst.setdefault(name, dict(max_abs_over_plane_max=0.0, max_local_rel=0.0, bit_identical_fraction=1.0))
            w["max_abs_over_plane_max"] = max(w["max_abs_over_plane_max"], row["max_abs_over_plane_max"])
            w["max_local_rel"] = max(w["max_local_rel"], row["max_local_rel"])
            w["bit_identical_fraction"] = min(w["bit_identical_fraction"], row["bit_identical_fraction"])
        t = dict(np_value=spread(lambda: T.back_to_back_pseudovoigt(dt, a, b, s, g), 3),
                 np_derivs=spread(lambda: T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g), 3),
                 rs_value=spread(lambda: tofk.run(o1, dt, i0, i1, ptr, par)),
                 rs_derivs=spread(lambda: tofk.run(o6, dt, i0, i1, ptr, par)),
                 rs_derivs_t2=spread(lambda: tofk.run(o6, dt, i0, i1, ptr, par, 2)),
                 rs_derivs_t4=spread(lambda: tofk.run(o6, dt, i0, i1, ptr, par, 4)),
                 rs_derivs_t8=spread(lambda: tofk.run(o6, dt, i0, i1, ptr, par, 8)),
                 rs_value_t8=spread(lambda: tofk.run(o1, dt, i0, i1, ptr, par, 8)))
        for k, v in t.items():
            tot[k][0] += v[0]
            tot[k][1] += v[1]
        tot["n"] += n
        tot["rows"] += nrow
        wd = np.diff(ptr)
        pad["sum_width"] += int(wd.sum())
        pad["rows_x_wmax"] += int(nrow * wd.max())
        print(f"bank {bank} phase {ip}: rows {nrow} points {n} widths {wd.min()}..{wd.max()} | numpy derivs "
              f"{t['np_derivs'][0]:.3f} s, kernel K=6 {t['rs_derivs'][0]*1e3:.1f} ms serial, "
              f"{t['rs_derivs_t8'][0]*1e3:.1f} ms x8 | worst plane err {max(r['max_abs_over_plane_max'] for r in cmp6.values()):.1e}",
              flush=True)
    tot["ratio_derivs_serial"] = [tot["np_derivs"][0] / tot["rs_derivs"][1], tot["np_derivs"][1] / tot["rs_derivs"][0]]
    tot["ratio_derivs_t8"] = [tot["np_derivs"][0] / tot["rs_derivs_t8"][1], tot["np_derivs"][1] / tot["rs_derivs_t8"][0]]
    tot["ratio_value_serial"] = [tot["np_value"][0] / tot["rs_value"][1], tot["np_value"][1] / tot["rs_value"][0]]
    tot["ns_per_point_kernel_derivs"] = [1e9 * tot["rs_derivs"][0] / tot["n"], 1e9 * tot["rs_derivs"][1] / tot["n"]]
    tot["ns_per_point_kernel_value"] = [1e9 * tot["rs_value"][0] / tot["n"], 1e9 * tot["rs_value"][1] / tot["n"]]
    tot["ns_per_point_numpy_derivs"] = [1e9 * tot["np_derivs"][0] / tot["n"], 1e9 * tot["np_derivs"][1] / tot["n"]]
    pad["padded_over_flat"] = pad["rows_x_wmax"] / pad["sum_width"]
    banks[bank] = dict(agreement=worst, timing=tot, padding=pad)
    print(f"bank {bank}:", json.dumps(dict(timing=tot, padding=pad)))
    for name, row in worst.items():
        print(f"   {name:20s} {row}")
out["banks"] = banks

# the P1 grid, including the regimes a bank does not reach
import itertools
gw = dict(max_abs_over_plane_max=0.0, where=None)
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
    for k in range(6):
        e = float(np.max(np.abs(o6[k] - ref[k])) / np.max(np.abs(ref[k])))
        if not np.isfinite(e) or e > gw["max_abs_over_plane_max"]:
            gw = dict(max_abs_over_plane_max=e, where=(NAMES[k], a, b, s, g))
out["grid_500_sets"] = gw
print("grid (500 parameter sets x 2001 points):", gw)

# both against mpmath on a sample of bank points
try:
    import mpmath as mp
    mp.mp.dps = 30
    z = np.load(TJ / "arrays_polaris4_p2.npz")
    rng = np.random.default_rng(1)
    pick = np.sort(rng.choice(len(z["dt"]), 3000, replace=False))
    dt, a, b, s, g = (np.ascontiguousarray(z[k][pick]) for k in ("dt", "alpha", "beta", "sigma", "gamma"))
    G, eta, sG = T.tof_pseudovoigt_widths(s, g)
    truth = []
    for i in range(len(dt)):
        A, B, D, S, W = (mp.mpf(float(v)) for v in (a[i], b[i], dt[i], sG[i], G[i]))
        N = A * B / (2 * (A + B))
        u = A / 2 * (A * S * S + 2 * D)
        v = B / 2 * (B * S * S - 2 * D)
        y = (A * S * S + D) / (S * mp.sqrt(2))
        zz = (B * S * S - D) / (S * mp.sqrt(2))
        hg = N * (mp.exp(u) * mp.erfc(y) + mp.exp(v) * mp.erfc(zz))
        P = mp.mpc(A * D, -A * W / 2)
        Q = mp.mpc(-B * D, B * W / 2)
        hl = 2 * N / mp.pi * (mp.im(mp.exp(P) * mp.e1(P)) - mp.im(mp.exp(Q) * mp.e1(Q)))
        truth.append(float((1 - mp.mpf(float(eta[i]))) * hg + mp.mpf(float(eta[i])) * hl))
    truth = np.array(truth)
    hv = T.back_to_back_pseudovoigt(dt, a, b, s, g)
    n = len(dt)
    par = tofk.row_params(np.zeros(n), a, b, s, g)
    o1 = np.zeros((1, n))
    # one point per row: each sampled point is its own window
    xg = dt.copy()
    i0 = np.arange(n, dtype=np.int64)
    tofk.run(o1, xg, i0, i0 + 1, np.arange(n + 1, dtype=np.int64), par)
    mx = np.max(np.abs(truth))
    out["against_mpmath"] = dict(
        numpy_max_abs_over_max=float(np.max(np.abs(hv - truth)) / mx), kernel_max_abs_over_max=float(np.max(np.abs(o1[0] - truth)) / mx),
        numpy_max_local_rel=float(np.max(np.abs(hv - truth) / np.abs(truth))),
        kernel_max_local_rel=float(np.max(np.abs(o1[0] - truth) / np.abs(truth))))
    print("against mpmath (30 digits), 3000 window points of bank 4's largest phase:", out["against_mpmath"])
except ImportError as exc:
    print("mpmath arm skipped:", exc)
(OUT / "p2_out.json").write_text(json.dumps(out, indent=1, default=float))
