"""P3 (review tofan, Point C2): main's FD Jacobian against a chained Jacobian on numpy planes and on the prototype
kernel's planes, five single-bank POLARIS models (public POLARIS run 122381; built by cases.py's `build`)."""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np

import rietx as rx
import rietx_kernels as K
from rietx.model import compiled
from rietx.model.forward_tof import compile_tof_model
from rietx.model.profiles import tof as T
from rietx.optimize.least_squares import (_column_extras, _column_identities, _fd_typicals, _make_jacobian,
                                          fd_step)
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.instrument import BackgroundChebyshev, ProfileTOF
from rietx.schemas.structure import Structure

import tofk

HERE = Path(__file__).parent
OUT = Path(os.environ.get("PROTO_OUT", "out"))
OUT.mkdir(parents=True, exist_ok=True)
from cases import PROFILE_KEYS, build  # noqa: E402,F401  (the single-bank builder the measurements used)

print("rietx", rx.__file__, "| kernels", K.__file__, "| compiled enabled", compiled.enabled(), "| load", os.getloadavg(),
      flush=True)
cases = sys.argv[1:] or ["polaris1", "polaris2", "polaris3", "polaris4", "polaris5"]
CD_CASES = {"polaris2"}
out = {}


def spread(fn, n=3):
    ts = []
    r = None
    for _ in range(n):
        t0 = time.perf_counter()
        r = fn()
        ts.append(time.perf_counter() - t0)
    return [min(ts), max(ts)], r


for case in cases:
    structure, ins, data, table, model, meta = build(case)
    theta = np.asarray(table.x0(), dtype=np.float64)
    values = table.decode(theta)
    free = list(table.free_paths)
    n_data = model.n_points
    extras = _column_extras(table)
    identities = _column_identities(table, extras)
    typicals = _fd_typicals(table, identities)
    sqrt_w = 1.0 / np.asarray(model.sigma)
    bkg_index = {p: k for k, p in enumerate(model.bkg_paths)}
    grid = np.ascontiguousarray(model.tof, dtype=np.float64)
    assert model.profile_kind == "pseudovoigt"
    mult = np.ones(n_data)
    if model.incident_spectrum(values) is not None:
        mult = mult * np.asarray(model.incident_spectrum(values))
    if model.channel_width_factor() is not None:
        mult = mult * np.asarray(model.channel_width_factor())

    # frozen layout per phase: the rows with a window, in reflection order, and the flat gather they imply
    lay = []
    for ip, cp in enumerate(model.phases):
        w0 = np.asarray(cp.win[0, :, 0], dtype=np.int64)
        w1 = np.asarray(cp.win[0, :, 1], dtype=np.int64)
        k = np.flatnonzero(w1 > w0)
        i0, i1 = np.ascontiguousarray(w0[k]), np.ascontiguousarray(w1[k])
        ptr = np.concatenate([[0], np.cumsum(i1 - i0)]).astype(np.int64)
        idx = np.concatenate([np.arange(a, b) for a, b in zip(i0, i1)]) if len(k) else np.zeros(0, dtype=np.int64)
        seg = np.repeat(k, i1 - i0)
        fi, fs = model.flat_windows[ip]
        assert np.array_equal(fi, idx) and np.array_equal(fs, seg), "layout differs from model.flat_windows"
        lay.append(dict(k=k, i0=i0, i1=i1, ptr=ptr, idx=idx, seg=seg, n=int(ptr[-1])))

    def peaks_of(vals, ip):
        (pos, al, be, si, ga, inten), = model.phase_peaks(ip, vals)
        return [np.asarray(v, dtype=np.float64) for v in (pos, al, be, si, ga, inten)]

    def bases_numpy(vals):
        res = []
        for ip, L in enumerate(lay):
            pk = peaks_of(vals, ip)
            if not L["n"]:
                res.append((pk, None))
                continue
            seg = L["seg"]
            dt = grid[L["idx"]] - pk[0][seg]
            H, d_dt, d_a, d_b, d_s, d_g = T.back_to_back_pseudovoigt_derivs(dt, pk[1][seg], pk[2][seg], pk[3][seg],
                                                                            pk[4][seg])
            res.append((pk, np.stack([H, -d_dt, d_a, d_b, d_s, d_g])))
        return res

    def bases_kernel(vals, threads):
        res = []
        for ip, L in enumerate(lay):
            pk = peaks_of(vals, ip)
            if not L["n"]:
                res.append((pk, None))
                continue
            k = L["k"]
            par = tofk.row_params(pk[0][k], pk[1][k], pk[2][k], pk[3][k], pk[4][k])
            o6 = np.empty((6, L["n"]))
            tofk.run(o6, grid, L["i0"], L["i1"], L["ptr"], par, threads)
            res.append((pk, o6))
        return res

    timers = dict(bases=0.0, scalars=0.0, scatter=0.0)

    def chain(theta, bases_fn):
        vals = table.decode(theta)
        t0 = time.perf_counter()
        B = bases_fn(vals)
        timers["bases"] = time.perf_counter() - t0
        timers["scalars"] = timers["scatter"] = 0.0
        J = np.zeros((n_data, len(free)))
        for c, path in enumerate(free):
            if path in bkg_index and not extras[c]:
                J[:, c] = -sqrt_w * model.bkg_design[bkg_index[path]]
                continue
            h = fd_step(theta[c], typicals[c])
            tp = theta.copy()
            tp[c] += h
            vp = table.decode(tp)
            col = np.zeros(n_data)
            for ip, ((pk, planes), L) in enumerate(zip(B, lay)):
                if planes is None:
                    continue
                t0 = time.perf_counter()
                pk2 = peaks_of(vp, ip)
                d = [(b - a) / h for a, b in zip(pk, pk2)]
                timers["scalars"] += time.perf_counter() - t0
                if not any(np.any(x != 0.0) for x in d):
                    continue
                t0 = time.perf_counter()
                seg = L["seg"]
                acc = None
                for q in range(5):                      # pos, alpha, beta, sigma, gamma
                    if np.any(d[q] != 0.0):
                        term = planes[q + 1] * d[q][seg]
                        acc = term if acc is None else acc + term
                plane = pk[5][seg] * acc if acc is not None else np.zeros(L["n"])
                if np.any(d[5] != 0.0):
                    plane = plane + d[5][seg] * planes[0]
                col += np.bincount(L["idx"], weights=plane, minlength=n_data)
                timers["scatter"] += time.perf_counter() - t0
            J[:, c] = -sqrt_w * col * mult
        return J

    def eval_kernel(vals, threads):
        y = np.asarray(model.background(vals), dtype=np.float64).copy()
        bragg = np.zeros(n_data)
        for ip, L in enumerate(lay):
            if not L["n"]:
                continue
            pk = peaks_of(vals, ip)
            k = L["k"]
            par = tofk.row_params(pk[0][k], pk[1][k], pk[2][k], pk[3][k], pk[4][k])
            o1 = np.empty((1, L["n"]))
            tofk.run(o1, grid, L["i0"], L["i1"], L["ptr"], par, threads)
            bragg += np.bincount(L["idx"], weights=pk[5][L["seg"]] * o1[0], minlength=n_data)
        return y + bragg * mult

    row = dict(n_points=n_data, n_free=len(free), window_points=[L["n"] for L in lay],
               n_fd_cols=len([p for p in free if p not in bkg_index]), load_start=os.getloadavg())
    # (d) forward
    row["t_eval_main"], y_main = spread(lambda: model.evaluate(values))
    row["t_eval_kernel_serial"], y_k = spread(lambda: eval_kernel(values, 1), 5)
    row["t_eval_kernel_t8"], _ = spread(lambda: eval_kernel(values, 8), 5)
    y_main = np.asarray(y_main)
    row["eval_kernel_vs_main_max_abs_over_sigma"] = float(np.max(np.abs(y_k - y_main) / np.asarray(model.sigma)))
    row["eval_kernel_vs_main_max_rel_to_ymax"] = float(np.max(np.abs(y_k - y_main)) / np.max(np.abs(y_main)))
    # (a) main's FD Jacobian, once
    jac = _make_jacobian(model, table)
    t0 = time.perf_counter()
    J_fd = np.asarray(jac(theta))[:n_data]
    row["t_jac_main_fd"] = time.perf_counter() - t0
    # (b) the chained Jacobians
    row["t_jac_chain_numpy"], J_np = spread(lambda: chain(theta, bases_numpy))
    row["chain_numpy_breakdown"] = dict(timers)
    row["t_jac_chain_kernel_serial"], J_k = spread(lambda: chain(theta, lambda v: bases_kernel(v, 1)))
    row["chain_kernel_serial_breakdown"] = dict(timers)
    row["t_jac_chain_kernel_t8"], J_k8 = spread(lambda: chain(theta, lambda v: bases_kernel(v, 8)))
    row["chain_kernel_t8_breakdown"] = dict(timers)
    assert np.array_equal(J_k, J_k8)
    row["ratio_main_over_chain_numpy"] = [row["t_jac_main_fd"] / row["t_jac_chain_numpy"][1],
                                          row["t_jac_main_fd"] / row["t_jac_chain_numpy"][0]]
    row["ratio_main_over_chain_kernel_serial"] = [row["t_jac_main_fd"] / row["t_jac_chain_kernel_serial"][1],
                                                  row["t_jac_main_fd"] / row["t_jac_chain_kernel_serial"][0]]
    row["ratio_main_over_chain_kernel_t8"] = [row["t_jac_main_fd"] / row["t_jac_chain_kernel_t8"][1],
                                              row["t_jac_main_fd"] / row["t_jac_chain_kernel_t8"][0]]
    # (c) agreement
    norms = np.linalg.norm(J_fd, axis=0)
    norms[norms == 0] = 1.0
    row["kernel_vs_numpy_chain_max_col_rel"] = float(np.max(np.linalg.norm(J_k - J_np, axis=0) / norms))
    row["chain_kernel_vs_main_fd_max_col_rel"] = float(np.max(np.linalg.norm(J_k - J_fd, axis=0) / norms))
    if case in CD_CASES:
        J_cd = np.zeros_like(J_k)
        r = lambda v: sqrt_w * (model.y_obs - model.evaluate(v))
        for c in range(len(free)):
            h = fd_step(theta[c], typicals[c])
            tp, tm = theta.copy(), theta.copy()
            tp[c] += h
            tm[c] -= h
            J_cd[:, c] = (r(table.decode(tp)) - r(table.decode(tm))) / (2 * h)
        nn = np.linalg.norm(J_cd, axis=0)
        nn[nn == 0] = 1.0
        fam = lambda p: ("background" if ".background." in p else "cell" if ".cell." in p else "scale"
                         if p.endswith(".scale") else "profile")
        by = {}
        for c, p in enumerate(free):
            f = by.setdefault(fam(p), dict(main_fd_vs_cd=0.0, chain_numpy_vs_cd=0.0, chain_kernel_vs_cd=0.0))
            f["main_fd_vs_cd"] = max(f["main_fd_vs_cd"], float(np.linalg.norm(J_fd[:, c] - J_cd[:, c]) / nn[c]))
            f["chain_numpy_vs_cd"] = max(f["chain_numpy_vs_cd"], float(np.linalg.norm(J_np[:, c] - J_cd[:, c]) / nn[c]))
            f["chain_kernel_vs_cd"] = max(f["chain_kernel_vs_cd"], float(np.linalg.norm(J_k[:, c] - J_cd[:, c]) / nn[c]))
        row["vs_central_difference_by_family"] = by
    row["load_end"] = os.getloadavg()
    out[case] = row
    print(case, json.dumps(row, default=float), flush=True)
    (OUT / "p3_out.json").write_text(json.dumps(out, indent=1, default=float))

tot = {k: [sum(out[c][k][0] for c in out), sum(out[c][k][1] for c in out)]
       for k in ("t_jac_chain_numpy", "t_jac_chain_kernel_serial", "t_jac_chain_kernel_t8", "t_eval_main",
                 "t_eval_kernel_serial", "t_eval_kernel_t8")}
tot["t_jac_main_fd"] = sum(out[c]["t_jac_main_fd"] for c in out)
print("ALL BANKS", json.dumps(tot))
out["all"] = tot
(OUT / "p3_out.json").write_text(json.dumps(out, indent=1, default=float))
