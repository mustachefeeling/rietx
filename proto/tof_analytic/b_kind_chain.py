"""P1 (review tofan): a type-1/type-3 TOF kind that returns value and partials, its bases on a bank's frozen windows,
and two chains to parameter columns (per-reflection forward difference of phase_peaks, as the CW arm's
_peak_chain_column does; and the closed-form d-law chain for the instrument parameters).  Every column is checked
against a whole-model central difference of rietx's own CompiledTOFModel.evaluate.  Synthetic bank only.

usage: PYTHONPATH=<tree>/src python kind_chain.py <case> <out.json>
  case: gauss | pv | pv_gamma0 | pv_sigfloor
"""
from __future__ import annotations

import json
import math
import sys
import time

import numpy as np

import rietx as rx
from rietx.model.forward_tof import compile_tof_model
from rietx.model.profiles import tof as T
from rietx.model.profiles.pseudovoigt import _TCH_ETA, _TCH_GAMMA
from rietx.optimize.least_squares import _make_jacobian, fd_step, _fd_typicals, _column_extras, _column_identities
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter as P
from rietx.schemas.instrument import BackgroundChebyshev, ProfileTOF
from rietx.schemas.pattern import PatternData
from rietx.schemas.structure import Atom, Cell, Phase, Structure

print("rietx", rx.__file__, flush=True)
case = sys.argv[1]
out_path = sys.argv[2]


# ---------------------------------------------------------------- the kinds (scratch)
class B2BGaussKind:
    """GSAS type 1: slots (alpha, beta, sigma)."""
    slots = ("alpha", "beta", "sigma")

    def value(self, dt, a, b, s, g):
        return T.back_to_back_gaussian(dt, a, b, s)

    def value_and_partials(self, dt, a, b, s, g):
        h, d_dt, d_a, d_b, d_s = T.back_to_back_gaussian_derivs(dt, a, b, s)
        return h, d_dt, (d_a, d_b, d_s)


class B2BPVKind:
    """GSAS type 3: slots (alpha, beta, sigma, gamma).  The γ partial at γ = 0 is the right-hand limit, taken from
    the same closed form the shipped function refuses there (it is finite: dΓ/dγ → c1/5, q = 0, dq/dγ → 1/Γ_G);
    the value at γ = 0 is the Gaussian shape, selected as the forward selects it."""
    slots = ("alpha", "beta", "sigma", "gamma")

    def value(self, dt, a, b, s, g):
        return T.back_to_back_pseudovoigt(dt, a, b, s, g)

    def value_and_partials(self, dt, a, b, s, g):
        sig = np.asarray(s, dtype=np.float64)
        gam = np.asarray(g, dtype=np.float64)
        big_gamma, eta, sigma_gamma = T.tof_pseudovoigt_widths(sig, gam)
        h_g, g_dt, g_da, g_db, g_ds = T.back_to_back_gaussian_derivs(dt, a, b, sigma_gamma)
        h_l, l_dt, l_da, l_db, l_dw = T._lorentz_derivs(dt, a, b, big_gamma)
        one_m = 1.0 - eta
        h = np.where(gam == 0.0, h_g, one_m * h_g + eta * h_l)
        c1, c2, c3, c4 = _TCH_GAMMA
        e1, e2, e3 = _TCH_ETA
        gg = T.SQRT_8LN2 * sig
        den = 5.0 * big_gamma ** 4
        dgam_dgg = (5.0 * gg ** 4 + 4.0 * c1 * gg ** 3 * gam + 3.0 * c2 * gg ** 2 * gam ** 2
                    + 2.0 * c3 * gg * gam ** 3 + c4 * gam ** 4) / den
        dgam_dgl = (c1 * gg ** 4 + 2.0 * c2 * gg ** 3 * gam + 3.0 * c3 * gg ** 2 * gam ** 2
                    + 4.0 * c4 * gg * gam ** 3 + 5.0 * gam ** 4) / den
        dgam_dsig = dgam_dgg * T.SQRT_8LN2
        q = gam / big_gamma
        deta_dq = e1 + 2.0 * e2 * q + 3.0 * e3 * q * q
        dq_dsig = -(gam / (big_gamma * big_gamma)) * dgam_dsig
        dq_dgam = 1.0 / big_gamma - (gam / (big_gamma * big_gamma)) * dgam_dgl
        lg = h_l - h_g
        d_dt = one_m * g_dt + eta * l_dt
        d_a = one_m * g_da + eta * l_da
        d_b = one_m * g_db + eta * l_db
        d_s = (one_m * g_ds * (dgam_dsig / T.SQRT_8LN2) + eta * l_dw * dgam_dsig + deta_dq * dq_dsig * lg)
        d_g = (one_m * g_ds * (dgam_dgl / T.SQRT_8LN2) + eta * l_dw * dgam_dgl + deta_dq * dq_dgam * lg)
        return h, d_dt, (d_a, d_b, d_s, d_g)


# ---------------------------------------------------------------- the synthetic bank
GRID = np.arange(8000.0, 45000.0 + 2.5, 5.0)
PROFILE = dict(alpha1=0.45, beta0=0.055, beta1=0.003, sig1=300.0, sig2=4.0)
if case in ("pv", "pv_sigfloor"):
    PROFILE.update(gam1=8.0, gam2=1.5)
if case == "pv_gamma0":
    PROFILE.update(gam0=0.0, gam1=0.0, gam2=0.0)
if case == "pv_sigfloor":
    PROFILE.update(sig0=0.0, sig1=0.0, sig2=0.0)


def structure() -> Structure:
    si = Phase(name="Si", space_group="F d -3 m :2",
               cell=Cell(a=P(value=5.4311946), b=P(value=5.4311946), c=P(value=5.4311946),
                         alpha=P(value=90.0), beta=P(value=90.0), gamma=P(value=90.0)),
               scale=P(value=12.0, min=0.0),
               atoms=[Atom(label="Si", species="Si", x=P(value=0.125), y=P(value=0.125), z=P(value=0.125),
                           biso=P(value=0.5, min=0.0, max=5.0))])
    ru = Phase(name="TiO2", space_group="P 42/m n m",
               cell=Cell(a=P(value=4.5937), b=P(value=4.5937), c=P(value=2.9587),
                         alpha=P(value=90.0), beta=P(value=90.0), gamma=P(value=90.0)),
               scale=P(value=6.0, min=0.0),
               atoms=[Atom(label="Ti", species="Ti", x=P(value=0.0), y=P(value=0.0), z=P(value=0.0),
                           biso=P(value=0.4)),
                      Atom(label="O", species="O", x=P(value=0.3048), y=P(value=0.3048), z=P(value=0.0),
                           biso=P(value=0.6))])
    return Structure(phases=[si, ru])


def instrument():
    ins = rx.Instrument.tof_neutron_bank(difc=12000.0, tzero=-5.0, difa=-0.8, two_theta_bank_deg=90.0,
                                         profile=ProfileTOF(**{k: P(value=v, unit=None) for k, v in PROFILE.items()}))
    ins.background = BackgroundChebyshev(coefficients=[P(value=40.0), P(value=-8.0), P(value=0.0), P(value=0.0)])
    return ins


FREE = ["phases.0.scale", "phases.1.scale", "phases.0.cell.a", "phases.1.cell.a", "phases.1.cell.c",
        "phases.0.atoms.0.biso", "phases.1.atoms.1.biso",
        "instrument.source.difc", "instrument.source.difa", "instrument.source.tzero",
        "instrument.source.profile_tof.alpha0", "instrument.source.profile_tof.alpha1",
        "instrument.source.profile_tof.beta0", "instrument.source.profile_tof.beta1",
        "instrument.source.profile_tof.sig0", "instrument.source.profile_tof.sig1",
        "instrument.source.profile_tof.sig2"]
if case.startswith("pv"):
    FREE += ["instrument.source.profile_tof.gam0", "instrument.source.profile_tof.gam1",
             "instrument.source.profile_tof.gam2"]


def obj_at(root, path):
    parts = path.split(".")
    parts = parts if parts[0] == "phases" else parts[1:]
    o = root
    for p in parts:
        o = o[int(p)] if p.isdigit() else getattr(o, p)
    return o


st, ins = structure(), instrument()
for path in FREE:
    obj_at(st if path.startswith("phases") else ins, path).vary = True
# alpha0 at 0 would make its FD step 0-based; keep it 0 (the type-3 law) and let the step be the typical one
blank = PatternData(intensity_basis="density", tof=GRID.tolist(), intensity=[1.0] * len(GRID))
table = ParameterTable(st, ins)
model = compile_tof_model(st, ins, blank, moving_paths=set(table.moving_paths))
print("profile_kind", model.profile_kind, "n_points", model.n_points,
      "reflections", [len(cp.reflections.hkl) for cp in model.phases],
      "window points", [len(fw[0]) for fw in model.flat_windows], flush=True)
theta0 = table.x0()
values0 = table.decode(theta0)
free = table.free_paths
assert set(free) == set(FREE), (sorted(set(FREE) - set(free)), sorted(set(free) - set(FREE)))
kind = B2BGaussKind() if model.profile_kind == "gaussian" else B2BPVKind()


# ---------------------------------------------------------------- bases (scratch derivative_bases)
def bases(values):
    out = []
    for ip in range(len(model.phases)):
        idx, seg = model.flat_windows[ip]
        (pos, a, b, s, g, inten), = model.phase_peaks(ip, values)
        pos, a, b, s, g, inten = (np.asarray(v, dtype=np.float64) for v in (pos, a, b, s, g, inten))
        dt = model.tof[idx] - pos[seg]
        om, d_dt, parts = kind.value_and_partials(dt, a[seg], b[seg], s[seg], g[seg])
        out.append(dict(idx=idx, seg=seg, peaks=(pos, a, b, s, g, inten), omega=om, d_pos=-d_dt, parts=parts))
    return out


def chain_fd(B, theta, c, h):
    """the X-ray convention: per-reflection forward difference of phase_peaks, against the planes"""
    tp = theta.copy()
    tp[c] += h
    vp = table.decode(tp)
    col = np.zeros(model.n_points)
    for ip, b in enumerate(B):
        (pos1, a1, b1, s1, g1, i1), = model.phase_peaks(ip, vp)
        pos0, a0, b0, s0, g0, i0 = b["peaks"]
        seg = b["seg"]
        d_i = (np.asarray(i1) - i0) / h
        terms = d_i[seg] * b["omega"]
        coef_pos = i0 * (np.asarray(pos1) - pos0) / h
        terms = terms + coef_pos[seg] * b["d_pos"]
        shape0 = (a0, b0, s0, g0)[: len(kind.slots)]
        shape1 = (a1, b1, s1, g1)[: len(kind.slots)]
        for plane, x0, x1 in zip(b["parts"], shape0, shape1):
            coef = i0 * (np.asarray(x1) - x0) / h
            terms = terms + coef[seg] * plane
        col += np.bincount(b["idx"], weights=terms, minlength=model.n_points)
    return col


def chain_analytic(B, values, path):
    """closed-form d-law chain for instrument profile and calibration paths (intensity does not move)"""
    name = path.split(".")[-1]
    col = np.zeros(model.n_points)
    for ip, b in enumerate(B):
        cp = model.phases[ip]
        cell = tuple(values[f"phases.{ip}.cell.{k}"] for k in ("a", "b", "c", "alpha", "beta", "gamma"))
        from rietx.crystallography.lattice import d_spacings
        d = np.asarray(d_spacings(cp.reflections.hkl, *cell))
        pos, a, bb, s, g, inten = b["peaks"]
        dpos = np.zeros_like(d)
        dshape = [np.zeros_like(d) for _ in kind.slots]
        if name == "difc":
            dpos = d
        elif name == "difa":
            dpos = d * d
        elif name == "tzero":
            dpos = np.ones_like(d)
        elif name == "alpha0":
            dshape[0] = np.ones_like(d)
        elif name == "alpha1":
            dshape[0] = 1.0 / d
        elif name == "beta0":
            dshape[1] = np.ones_like(d)
        elif name == "beta1":
            dshape[1] = 1.0 / d ** 4
        elif name in ("sig0", "sig1", "sig2"):
            k = int(name[-1])
            # σ = sqrt(max(var, 0)); the plane is in σ, the law in σ²: ∂σ/∂var = 1/(2σ), zero on the clamp
            with np.errstate(divide="ignore", invalid="ignore"):
                dshape[2] = np.where(s > 0.0, d ** (2 * k) / (2.0 * s), 0.0)
        elif name in ("gam0", "gam1", "gam2"):
            dshape[3] = d ** int(name[-1])
        else:
            raise KeyError(path)
        seg = b["seg"]
        terms = (inten * dpos)[seg] * b["d_pos"]
        for plane, ds in zip(b["parts"], dshape):
            terms = terms + (inten * ds)[seg] * plane
        col += np.bincount(b["idx"], weights=terms, minlength=model.n_points)
    return col


def central(c, h):
    tp, tm = theta0.copy(), theta0.copy()
    tp[c] += h
    tm[c] -= h
    return (np.asarray(model.evaluate(table.decode(tp))) - np.asarray(model.evaluate(table.decode(tm)))) / (2 * h)


identities = _column_identities(table, _column_extras(table))
typ = _fd_typicals(table, identities)
B = bases(values0)
rows = []
for c, path in enumerate(free):
    h = fd_step(theta0[c], typ[c])
    # the reference: central difference at a step 1e-2 of the FD step's scale, and at twice it, to read its own floor
    hc = max(abs(theta0[c]), typ[c]) * 1e-5
    if path.endswith(("gam0", "gam1", "gam2", "sig0", "sig1", "sig2", "alpha0")) and theta0[c] == 0.0:
        # at a lower bound (0): the one-sided reference the solver itself would see
        tp = theta0.copy(); tp[c] += hc
        tp2 = theta0.copy(); tp2[c] += 2 * hc
        y0 = np.asarray(model.evaluate(values0))
        f1 = (np.asarray(model.evaluate(table.decode(tp))) - y0) / hc
        f2 = (np.asarray(model.evaluate(table.decode(tp2))) - y0) / (2 * hc)
        ref = 2 * f1 - f2          # Richardson, one-sided
        ref_floor = float(np.max(np.abs(f1 - f2)))
        ref_kind = "one-sided Richardson (value on the bound)"
    else:
        # Richardson on central differences: R(h) = (4C(h/2) - C(h))/3, O(h^4); its floor read off R(h) vs R(2h)
        hr = max(abs(theta0[c]), typ[c]) * 1e-4
        c1_, c2_, c4_ = central(c, hr / 2), central(c, hr), central(c, 2 * hr)
        ref = (4 * c1_ - c2_) / 3
        ref_floor = float(np.max(np.abs(ref - (4 * c2_ - c4_) / 3)))
        ref_kind = "central"
    scale = float(np.max(np.abs(ref))) or 1.0
    col_fd = chain_fd(B, theta0, c, h)
    row = dict(path=path, ref=ref_kind, ref_scale=scale, ref_self=ref_floor / scale,
               chain_fd=float(np.max(np.abs(col_fd - ref)) / scale))
    try:
        col_an = chain_analytic(B, values0, path)
        row["chain_analytic"] = float(np.max(np.abs(col_an - ref)) / scale)
    except KeyError:
        row["chain_analytic"] = None
    rows.append(row)
    print(f"  {path:42s} ref {ref_kind[:7]} self {row['ref_self']:.1e}  chain_fd {row['chain_fd']:.2e}  "
          f"chain_an {row['chain_analytic'] if row['chain_analytic'] is None else format(row['chain_analytic'], '.2e')}",
          flush=True)


# ---------------------------------------------------------------- the main FD Jacobian, and the column rietx builds
def timed(fn, reps):
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        r = fn()
        ts.append(time.perf_counter() - t0)
    return r, ts


jac_main = _make_jacobian(model, table)
J, t_fd = timed(lambda: jac_main(theta0), 3)
sqrt_w = 1.0 / np.asarray(model.sigma)


def chained_jacobian():
    Bx = bases(values0)
    out = np.zeros((model.n_points, len(free)))
    for c, path in enumerate(free):
        out[:, c] = chain_fd(Bx, theta0, c, fd_step(theta0[c], typ[c]))
    return out


_, t_chain = timed(chained_jacobian, 3)
_, t_bases = timed(lambda: bases(values0), 3)
_, t_eval = timed(lambda: model.evaluate(values0), 5)
# main's FD columns vs the central reference (what the FD fallback carries), data rows only
fd_err = []
for c, path in enumerate(free):
    hr = max(abs(theta0[c]), typ[c]) * 1e-4
    ref = (4 * central(c, hr / 2) - central(c, hr)) / 3
    col = -J[:model.n_points, c] / sqrt_w
    fd_err.append(float(np.max(np.abs(col - ref)) / (np.max(np.abs(ref)) or 1.0)))
out = dict(case=case, rietx_file=rx.__file__, profile_kind=model.profile_kind, n_points=model.n_points,
           window_points=[int(len(fw[0])) for fw in model.flat_windows], n_free=len(free),
           columns=rows, main_fd_vs_central=dict(zip(free, fd_err)),
           t_eval=t_eval, t_fd_jacobian=t_fd, t_bases=t_bases, t_chained_jacobian=t_chain,
           utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
json.dump(out, open(out_path, "w"), indent=1)
print(f"eval {min(t_eval)*1e3:.1f} ms | FD Jacobian (main) {min(t_fd):.3f}-{max(t_fd):.3f} s | bases "
      f"{min(t_bases):.3f}-{max(t_bases):.3f} s | chained Jacobian {min(t_chain):.3f}-{max(t_chain):.3f} s",
      flush=True)
for p_, e_ in zip(free, fd_err):
    print(f"  main FD column vs reference: {p_:42s} {e_:.2e}")
