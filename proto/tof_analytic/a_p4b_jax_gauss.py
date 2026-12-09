"""P4: the jax Jacobian of a TOF bank: does it exist, what does it cost, and does it agree with the chained columns."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np

import rietx as rx
from rietx.model.forward_tof import compile_tof_model
from rietx.model.profiles import tof as T
from rietx.optimize.least_squares import (_column_extras, _column_identities, _fd_typicals, _jacobian_for,
                                          _make_jacobian, fd_step)
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.instrument import BackgroundChebyshev, ProfileTOF
from rietx.schemas.structure import Structure

import tofk

HERE = Path(__file__).parent
OUT = Path(os.environ.get("PROTO_OUT", "out"))
OUT.mkdir(parents=True, exist_ok=True)
from cases import PROFILE_KEYS, build  # noqa: E402,F401  (the single-bank builder the measurements used)
sys.path.insert(0, str(HERE.parents[1]))  # the repository root, for tests.test_tof_refine
import jax

print("rietx", rx.__file__, "| jax", jax.__version__, "| load", os.getloadavg(), flush=True)
out = {}


def synthetic():
    from tests.test_tof_refine import _synthetic_pattern, bank, silicon
    structure = silicon()
    structure.phases[0].scale.value = 12.0
    ins = bank()
    ins.background.coefficients[0].value = 40.0
    data = _synthetic_pattern()
    table = ParameterTable(structure, ins)
    table.set_vary(["phases.*.cell.*", "phases.*.scale", "instrument.source.tzero", "instrument.source.difc",
                    *(f"instrument.source.profile_tof.{q}" for q in ("alpha1", "beta0", "beta1", "sig1")),
                    "phases.0.atoms.*.biso", "instrument.background.c*"], True)
    model = compile_tof_model(structure, ins, data, moving_paths=set(table.moving_paths))
    return table, model


def study(name, table, model, budget_s):
    theta = np.asarray(table.x0(), dtype=np.float64)
    free = list(table.free_paths)
    n = model.n_points
    row = dict(n_points=n, n_free=len(free), profile=model.profile_kind,
               n_reflections=[int(len(cp.reflections.hkl)) for cp in model.phases])
    jac_np = _make_jacobian(model, table)
    ts = []
    for _ in range(3):
        t0 = time.perf_counter()
        J_fd = np.asarray(jac_np(theta))[:n]
        ts.append(time.perf_counter() - t0)
    row["t_main_fd"] = [min(ts), max(ts)]
    print(name, "main FD", row["t_main_fd"], flush=True)
    t0 = time.perf_counter()
    jac_jax = _jacobian_for(model, table, "jax")
    J_jax = np.asarray(jac_jax(theta))[:n]
    row["t_jax_first_call"] = time.perf_counter() - t0
    print(name, "jax first call", row["t_jax_first_call"], flush=True)
    ts = []
    for _ in range(3):
        t0 = time.perf_counter()
        np.asarray(jac_jax(theta + 1e-9))
        ts.append(time.perf_counter() - t0)
        if sum(ts) > budget_s:
            break
    row["t_jax_later_calls"] = [min(ts), max(ts)]
    # the scratch chained columns
    extras = _column_extras(table)
    typ = _fd_typicals(table, _column_identities(table, extras))
    values = table.decode(theta)
    sqrt_w = 1.0 / np.asarray(model.sigma)
    grid = np.ascontiguousarray(model.tof, dtype=np.float64)
    bkg = {p: k for k, p in enumerate(model.bkg_paths)}
    mult = np.ones(n)
    if model.incident_spectrum(values) is not None:
        mult = mult * np.asarray(model.incident_spectrum(values))
    if model.channel_width_factor() is not None:
        mult = mult * np.asarray(model.channel_width_factor())

    def peaks(v, ip):
        (pos, al, be, si, ga, inten), = model.phase_peaks(ip, v)
        return [np.asarray(x, dtype=np.float64) for x in (pos, al, be, si, ga, inten)]

    def chain(kernel):
        J = np.zeros((n, len(free)))
        B = []
        for ip, cp in enumerate(model.phases):
            idx, seg = model.flat_windows[ip]
            pk = peaks(values, ip)
            if kernel:
                w0, w1 = np.asarray(cp.win[0, :, 0], np.int64), np.asarray(cp.win[0, :, 1], np.int64)
                k = np.flatnonzero(w1 > w0)
                i0, i1 = np.ascontiguousarray(w0[k]), np.ascontiguousarray(w1[k])
                ptr = np.concatenate([[0], np.cumsum(i1 - i0)]).astype(np.int64)
                o6 = np.empty((6, len(idx)))
                tofk.run(o6, grid, i0, i1, ptr, tofk.row_params(pk[0][k], pk[1][k], pk[2][k], pk[3][k], pk[4][k]))
                planes = o6
            else:
                H, d_dt, d_a, d_b, d_s = T.back_to_back_gaussian_derivs(
                    grid[idx] - pk[0][seg], pk[1][seg], pk[2][seg], pk[3][seg])
                planes = np.stack([H, -d_dt, d_a, d_b, d_s, np.zeros_like(H)])
            B.append((pk, planes, idx, seg))
        for c, path in enumerate(free):
            if path in bkg and not extras[c]:
                J[:, c] = -sqrt_w * model.bkg_design[bkg[path]]
                continue
            h = fd_step(theta[c], typ[c])
            tp = theta.copy()
            tp[c] += h
            vp = table.decode(tp)
            col = np.zeros(n)
            for ip, (pk, planes, idx, seg) in enumerate(B):
                d = [(b - a) / h for a, b in zip(pk, peaks(vp, ip))]
                plane = d[5][seg] * planes[0]
                acc = sum(planes[q + 1] * d[q][seg] for q in range(5))
                col += np.bincount(idx, weights=plane + pk[5][seg] * acc, minlength=n)
            J[:, c] = -sqrt_w * col * mult
        return J

    ts = []
    for _ in range(3):
        t0 = time.perf_counter()
        J_ch = chain(False)
        ts.append(time.perf_counter() - t0)
    row["t_chain_numpy"] = [min(ts), max(ts)]
    ts = []
    for _ in range(3):
        t0 = time.perf_counter()
        J_k = chain(False)
        ts.append(time.perf_counter() - t0)
    row["t_chain_kernel_serial"] = [min(ts), max(ts)]
    J_cd = np.zeros_like(J_fd)
    r = lambda v: sqrt_w * (model.y_obs - model.evaluate(v))
    for c in range(len(free)):
        h = fd_step(theta[c], typ[c])
        tp, tm = theta.copy(), theta.copy()
        tp[c] += h
        tm[c] -= h
        J_cd[:, c] = (r(table.decode(tp)) - r(table.decode(tm))) / (2 * h)
    nn = np.linalg.norm(J_jax, axis=0)
    nn[nn == 0] = 1.0
    cols = {}
    for c, p in enumerate(free):
        cols[p] = dict(main_fd=float(np.linalg.norm(J_fd[:, c] - J_jax[:, c]) / nn[c]),
                       central=float(np.linalg.norm(J_cd[:, c] - J_jax[:, c]) / nn[c]),
                       chain_numpy=float(np.linalg.norm(J_ch[:, c] - J_jax[:, c]) / nn[c]),
                       chain_kernel=float(np.linalg.norm(J_k[:, c] - J_jax[:, c]) / nn[c]))
    row["columns_vs_jax"] = cols
    row["worst_vs_jax"] = {k: max(v[k] for p, v in cols.items() if ".background." not in p)
                           for k in ("main_fd", "central", "chain_numpy", "chain_kernel")}
    out[name] = row
    print(name, json.dumps({k: v for k, v in row.items() if k != "columns_vs_jax"}), flush=True)
    for p, v in cols.items():
        if ".background.c" in p and not p.endswith("c0"):
            continue
        print("   ", p, {k: f"{x:.1e}" for k, x in v.items()}, flush=True)
    (OUT / "p4b_out.json").write_text(json.dumps(out, indent=1, default=float))


import signal
signal.alarm(240)
study("synthetic_si_type1", *synthetic(), budget_s=120)
if "--polaris" in sys.argv:
    structure, ins, data, table, model, meta = build("polaris1")
    study("polaris1", table, model, budget_s=300)
