"""PROTOTYPE (proto/tof-analytic-20261209; first written as measurement TJ): where a TOF bank fit's time goes on rietx main, and what a chained analytic Jacobian would cost.

usage: PYTHONPATH=src python proto/tof_analytic/measure_bank.py <case> <out.json> [reps_eval] [reps_jac]
  (writes each phase's window arrays to $PROTO_ARRAYS/arrays_<case>_p<i>.npz, the input of the benches)
  case = polaris1..polaris5 (POLARIS run 122381, Li7Zn0.5SiS6 at 448 K, one bank, 4 phases)
       | wish4 (WISH, DataShare ds/1408, MnNdMnSbO6 at 200 K, bank 4, 1 phase); see cases.py for the inputs

Measures on main (nothing in rietx edited):
  1. compile; one forward evaluation (median); its breakdown per phase (phase_peaks = d-law + |F|^2 + Lorentz...,
     |F|^2 alone, the profile Omega on the flat windows, Gaussian vs Lorentzian halves, the bincount scatter);
  2. one FD Jacobian through least_squares._make_jacobian (the dispatch main runs), median;
  3. a scratch "chained" analytic Jacobian: Omega's partials from profiles.tof.*_derivs (rietx's own, unused by the
     Jacobian on main) once per evaluation, each column = per-reflection scalar deltas (forward difference of
     phase_peaks, as the CW arm's _peak_chain_column does) chained through those planes, one bincount per phase
     touched.  Compared column by column with the FD Jacobian and with a whole-model central difference.
"""
from __future__ import annotations

import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

import numpy as np

import rietx as rx
from rietx.crystallography.lattice import d_spacings
from rietx.crystallography.structure_factor import structure_factors_squared
from rietx.model import compiled
from rietx.model.forward_tof import compile_tof_model
from rietx.model.profiles import tof as T
from rietx.optimize.least_squares import (_column_extras, _column_identities, _fd_typicals,
                                          _make_jacobian, fd_step)
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.instrument import BackgroundChebyshev, ProfileTOF
from rietx.schemas.structure import Structure

HERE = Path(__file__).parent
ARR = Path(os.environ.get("PROTO_ARRAYS", "arrays"))
ARR.mkdir(parents=True, exist_ok=True)
case = sys.argv[1]
out_path = Path(sys.argv[2])
R_EVAL = int(sys.argv[3]) if len(sys.argv) > 3 else 5
R_JAC = int(sys.argv[4]) if len(sys.argv) > 4 else 3
print("rietx", rx.__file__, "| compiled available", compiled.available(), "enabled", compiled.enabled(),
      "| RIETX_COMPILED", os.environ.get("RIETX_COMPILED"), flush=True)


def tnow():
    return time.perf_counter()


def med(fn, reps):
    ts = []
    out = None
    for _ in range(reps):
        t0 = tnow()
        out = fn()
        ts.append(tnow() - t0)
    return statistics.median(ts), min(ts), out


from cases import PROFILE_KEYS, build  # noqa: E402


t0 = tnow()
structure, ins, data, table, model, meta = build(case)
t_compile = tnow() - t0
theta = np.asarray(table.x0(), dtype=np.float64)
values = table.decode(theta)
free = list(table.free_paths)
pv = model.profile_kind == "pseudovoigt"
print(f"{case}: compiled in {t_compile:.2f} s, profile {model.profile_kind}, n_points {model.n_points}, "
      f"free {len(free)}", flush=True)


def family(path):
    if ".background." in path:
        return "background"
    if ".cell." in path:
        return "cell"
    if path.endswith(".scale"):
        return "scale"
    if ".atoms." in path:
        return "atoms"
    if "profile_tof" in path:
        return "profile"
    if path.startswith("instrument.source."):
        return "calibration"
    return "other"


fams = {}
for p in free:
    fams.setdefault(family(p), []).append(p)

# ---------------------------------------------------------------- 1. forward
t_eval, t_eval_min, y0 = med(lambda: model.evaluate(values), R_EVAL)
t_bkg, _, _ = med(lambda: model.background(values), R_EVAL)
phase_rows = []
for ip, cp in enumerate(model.phases):
    idx, seg = model.flat_windows[ip]
    cell = tuple(values[f"phases.{ip}.cell.{k}"] for k in ("a", "b", "c", "alpha", "beta", "gamma"))
    t_pk, _, pk = med(lambda: model.phase_peaks(ip, values), R_EVAL)
    (pos, al, be, si, ga, inten), = pk
    d = d_spacings(cp.reflections.hkl, *cell)
    sv = model._site_values(ip, values, cell)
    t_f2, _, _ = med(lambda: structure_factors_squared(cp.reflections.hkl, d, cp.sites, *sv), R_EVAL)
    pos = np.asarray(pos)
    dt = model.tof[idx] - pos[seg]
    a_s, b_s, s_s, g_s = (np.asarray(x)[seg] for x in (al, be, si, ga))
    t_om, _, om = med(lambda: model.profile(dt, a_s, b_s, s_s, g_s), R_EVAL)
    t_sc, _, _ = med(lambda: np.bincount(idx, weights=np.asarray(inten)[seg] * om,
                                         minlength=model.n_points), R_EVAL)
    t_ph, _, _ = med(lambda: model.phase_component(ip, values), R_EVAL)
    row = dict(phase=ip, name=structure.phases[ip].name, n_refl=int(len(cp.reflections.hkl)),
               n_refl_in_windows=int(len(np.unique(seg))), n_win=int(len(idx)),
               t_phase_component=t_ph, t_phase_peaks=t_pk, t_f2=t_f2, t_omega=t_om, t_scatter=t_sc)
    if pv and len(idx):
        G, eta, sG = T.tof_pseudovoigt_widths(s_s, g_s)
        t_g, _, _ = med(lambda: T.back_to_back_gaussian(dt, a_s, b_s, sG), R_EVAL)
        t_l, _, _ = med(lambda: T.back_to_back_lorentzian(dt, a_s, b_s, np.where(G > 0, G, 1.0)), R_EVAL)
        row.update(t_omega_gauss_half=t_g, t_omega_lorentz_half=t_l)
        # how far the numpy Lentz loop runs vs what each element needs
        pz = a_s * dt - 1j * (a_s * 0.5 * G)
        az = np.abs(pz)
        row["frac_series_P"] = float(np.mean((az + pz.real <= 8.0) & (az <= 60.0)))
    phase_rows.append(row)
    np.savez(ARR / f"arrays_{case}_p{ip}.npz", dt=dt, alpha=a_s, beta=b_s, sigma=s_s, gamma=g_s,
             kind=model.profile_kind)
    print(f"  phase {ip} {row['name']}: refl {row['n_refl']} win-points {row['n_win']} | component "
          f"{t_ph*1e3:.1f} ms = peaks {t_pk*1e3:.1f} (F2 {t_f2*1e3:.1f}) + omega {t_om*1e3:.1f} + scatter "
          f"{t_sc*1e3:.2f}" + (f" | gauss half {row['t_omega_gauss_half']*1e3:.1f} lorentz half "
                               f"{row['t_omega_lorentz_half']*1e3:.1f}" if 't_omega_gauss_half' in row else ""),
          flush=True)
print(f"  evaluate {t_eval*1e3:.1f} ms (min {t_eval_min*1e3:.1f}); background {t_bkg*1e3:.2f} ms", flush=True)

# ---------------------------------------------------------------- 2. FD Jacobian (main's dispatch)
jac = _make_jacobian(model, table)
t_jfd, t_jfd_min, J_fd = med(lambda: jac(theta), R_JAC)
J_fd = np.asarray(J_fd)
n_data = model.n_points
n_fd_cols = sum(len(v) for k, v in fams.items() if k != "background")
print(f"  FD Jacobian {t_jfd:.2f} s (min {t_jfd_min:.2f}); non-background columns {n_fd_cols}; "
      f"(cols+1)*eval = {(n_fd_cols+1)*t_eval:.2f} s", flush=True)

# ---------------------------------------------------------------- 3. chained analytic prototype
extras = _column_extras(table)
identities = _column_identities(table, extras)
typicals = _fd_typicals(table, identities)
sqrt_w = 1.0 / np.asarray(model.sigma)
bkg_index = {p: k for k, p in enumerate(model.bkg_paths)}


def per_channel(values):
    m = np.ones(n_data)
    s = model.incident_spectrum(values)
    if s is not None:
        m = m * np.asarray(s)
    w = model.channel_width_factor()
    if w is not None:
        m = m * np.asarray(w)
    return m


def bases(values):
    out = []
    for ip in range(len(model.phases)):
        idx, seg = model.flat_windows[ip]
        (pos, al, be, si, ga, inten), = model.phase_peaks(ip, values)
        pos = np.asarray(pos)
        dt = model.tof[idx] - pos[seg]
        a_s, b_s, s_s, g_s = (np.asarray(x)[seg] for x in (al, be, si, ga))
        if pv:
            hh, d_dt, d_a, d_b, d_s, d_g = T.back_to_back_pseudovoigt_derivs(dt, a_s, b_s, s_s, g_s)
        else:
            hh, d_dt, d_a, d_b, d_s = T.back_to_back_gaussian_derivs(dt, a_s, b_s, s_s)
            d_g = None
        out.append(dict(idx=idx, seg=seg, peaks=(pos, np.asarray(al), np.asarray(be), np.asarray(si),
                                                 np.asarray(ga), np.asarray(inten)),
                        H=hh, d=(-d_dt, d_a, d_b, d_s, d_g)))
    return out


timers = dict(bases=0.0, scalars=0.0, planes=0.0)


def chain_jacobian(theta, collect=None):
    values = table.decode(theta)
    t0 = tnow()
    B = bases(values)
    timers["bases"] += tnow() - t0
    mult = per_channel(values)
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
        for ip, bb in enumerate(B):
            t0 = tnow()
            (pos2, al2, be2, si2, ga2, in2), = model.phase_peaks(ip, vp)
            deltas = [(np.asarray(x2) - x1) / h for x2, x1 in zip((pos2, al2, be2, si2, ga2, in2), bb["peaks"])]
            timers["scalars"] += tnow() - t0
            if not any(np.any(dl != 0.0) for dl in deltas):
                continue
            t0 = tnow()
            seg, idx = bb["seg"], bb["idx"]
            inten = bb["peaks"][5][seg]
            plane = None
            for q in range(5):
                dq = deltas[q]
                if bb["d"][q] is None or not np.any(dq != 0.0):
                    continue
                term = bb["d"][q] * dq[seg]
                plane = term if plane is None else plane + term
            plane = inten * plane if plane is not None else np.zeros(len(idx))
            if np.any(deltas[5] != 0.0):
                plane = plane + deltas[5][seg] * bb["H"]
            col += np.bincount(idx, weights=plane, minlength=n_data)
            timers["planes"] += tnow() - t0
        J[:, c] = -sqrt_w * col * mult
    return J


ts = []
for _ in range(R_JAC):
    for k in timers:
        timers[k] = 0.0
    t0 = tnow()
    J_ch = chain_jacobian(theta)
    ts.append((tnow() - t0, dict(timers)))
t_jch = statistics.median(t for t, _ in ts)
tm = min(ts, key=lambda x: x[0])[1]
print(f"  chained prototype {t_jch:.3f} s: bases {tm['bases']:.3f}, per-column scalars (phase_peaks) "
      f"{tm['scalars']:.3f}, planes+scatter {tm['planes']:.3f}", flush=True)

# bases bit-identity of the value
B0 = bases(values)
omega_diff = 0.0
for ip, bb in enumerate(B0):
    idx, seg = bb["idx"], bb["seg"]
    pos, al, be, si, ga, _ = bb["peaks"]
    om = model.profile(model.tof[idx] - pos[seg], al[seg], be[seg], si[seg], ga[seg])
    if len(idx):
        omega_diff = max(omega_diff, float(np.max(np.abs(np.asarray(om) - bb["H"]))))

# whole-model central difference, the reference both are judged against
J_cd = np.zeros_like(J_ch)
r = lambda v: sqrt_w * (model.y_obs - model.evaluate(v))
for c, path in enumerate(free):
    h = fd_step(theta[c], typicals[c])
    tp, tm_ = theta.copy(), theta.copy()
    tp[c] += h
    tm_[c] -= h
    J_cd[:, c] = (r(table.decode(tp)) - r(table.decode(tm_))) / (2 * h)

cols = []
for c, path in enumerate(free):
    n_cd = np.linalg.norm(J_cd[:, c])
    nn = n_cd if n_cd > 0 else 1.0
    cols.append(dict(path=path, family=family(path), norm=float(n_cd),
                     rel_fd_vs_cd=float(np.linalg.norm(J_fd[:n_data, c] - J_cd[:, c]) / nn),
                     rel_chain_vs_cd=float(np.linalg.norm(J_ch[:, c] - J_cd[:, c]) / nn),
                     rel_chain_vs_fd=float(np.linalg.norm(J_ch[:, c] - J_fd[:n_data, c]) / nn)))
by_fam = {}
for row in cols:
    f = by_fam.setdefault(row["family"], dict(n=0, max_fd_vs_cd=0.0, max_chain_vs_cd=0.0, max_chain_vs_fd=0.0))
    f["n"] += 1
    f["max_fd_vs_cd"] = max(f["max_fd_vs_cd"], row["rel_fd_vs_cd"])
    f["max_chain_vs_cd"] = max(f["max_chain_vs_cd"], row["rel_chain_vs_cd"])
    f["max_chain_vs_fd"] = max(f["max_chain_vs_fd"], row["rel_chain_vs_fd"])
for k, f in by_fam.items():
    print(f"  {k:12s} n={f['n']:3d}  |FD-CD| {f['max_fd_vs_cd']:.1e}  |chain-CD| {f['max_chain_vs_cd']:.1e}  "
          f"|chain-FD| {f['max_chain_vs_fd']:.1e}", flush=True)
print(f"  max|H(derivs) - Omega(forward)| = {omega_diff:.2e}", flush=True)

# scatter-only cost per column, as a polished implementation would pay it (scalar partials taken as free):
# one combined plane + one bincount per (column, phase touched)
touch = []
for c, path in enumerate(free):
    if path in bkg_index:
        continue
    for ip, bb in enumerate(B0):
        tp = theta.copy()
        tp[c] += fd_step(theta[c], typicals[c])
        (pos2, al2, be2, si2, ga2, in2), = model.phase_peaks(ip, table.decode(tp))
        if any(np.any(np.asarray(x2) != x1) for x2, x1 in zip((pos2, al2, be2, si2, ga2, in2), bb["peaks"])):
            touch.append(ip)
scat = {}
for ip, bb in enumerate(B0):
    n = len(bb["idx"])
    if not n:
        scat[ip] = 0.0
        continue
    planes = [x for x in bb["d"] if x is not None]
    coef = [np.random.default_rng(0).standard_normal(n) for _ in planes]

    def one():
        pl = bb["H"] * coef[0]
        for x, cf in zip(planes, coef):
            pl = pl + x * cf
        return np.bincount(bb["idx"], weights=pl, minlength=n_data)
    scat[ip], _, _ = med(one, 5)
t_scatter_all = sum(scat[ip] for ip in touch)
t_bases, _, _ = med(lambda: bases(values), 3)
print(f"  polished estimate (numpy): bases {t_bases:.3f} s + scatter {t_scatter_all:.3f} s over "
      f"{len(touch)} (column, phase) pairs = {t_bases + t_scatter_all:.3f} s", flush=True)

res = dict(case=case, meta=meta, rietx_file=rx.__file__, compiled_available=compiled.available(), compiled_enabled=compiled.enabled(),
           env_RIETX_COMPILED=os.environ.get("RIETX_COMPILED"), load=os.getloadavg(),
           utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           t_compile=t_compile, profile_kind=model.profile_kind, n_points=model.n_points,
           n_free=len(free), families={k: len(v) for k, v in fams.items()}, n_fd_cols=n_fd_cols,
           t_eval=t_eval, t_eval_min=t_eval_min, t_background=t_bkg, phases=phase_rows,
           t_jac_fd=t_jfd, t_jac_fd_min=t_jfd_min, t_jac_chain=t_jch, chain_timers=tm,
           omega_vs_derivs_value_maxabs=omega_diff, columns=cols, by_family=by_fam,
           polished=dict(t_bases=t_bases, t_scatter=t_scatter_all, n_pairs=len(touch),
                         per_phase_scatter=scat))
out_path.write_text(json.dumps(res, indent=1, default=float))
print("wrote", out_path, flush=True)
