"""PROTOTYPE (proto/tof-analytic-20261209; first written as measurement TJ): analytic partials of rietx's TOF profile with respect to (position, alpha, beta,
sigma^2, gamma_L), written here from the literature only:

  Von Dreele, Jorgensen & Windsor (1982) J. Appl. Cryst. 15, 581, eqs. 10-15 (back-to-back exponentials (x) Gaussian:
    H_G = N[e^u erfc y + e^v erfc z], N = ab/(2(a+b)), u = a/2 (a s2 + 2 dt), v = b/2 (b s2 - 2 dt),
    y = (a s2 + dt)/sqrt(2 s2), z = (b s2 - dt)/sqrt(2 s2));
  the Lorentzian half H_L = (2N/pi){Im S(P) - Im S(Q)}, S(w) = e^w E1(w), P = a dt - i a G/2, Q = -b dt + i b G/2, as
    rietx's profiles/tof.py docstring derives it from the convolution integral (decision 1), with
    d/dw[e^w E1(w)] = e^w E1(w) - 1/w (Abramowitz & Stegun 5.1.26: E1'(w) = -e^{-w}/w);
  Thompson, Cox & Hastings (1987) J. Appl. Cryst. 20, 79, eqs. 4-5 (combined FWHM G and mixing eta), in rietx's
    combined-G reading H = (1-eta) H_G(sigma_G) + eta H_L(G), sigma_G = G/sqrt(8 ln 2).
Special functions erfcx and e^z E1(z) are rietx's own (profiles/tof.py, profiles/faddeeva.py); nothing else is shared.

Partials derived by hand (dt = T - pos; A = e^u erfc y, B = e^v erfc z, g = exp(-dt^2/(2 s2))):
  dH_G/ddt = N(aA - bB)
  dH_G/da  = b^2/(2(a+b)^2)(A+B) + N(a s2 + dt)A - N sqrt(2 s2/pi) g
  dH_G/db  = a^2/(2(a+b)^2)(A+B) + N(b s2 - dt)B - N sqrt(2 s2/pi) g
  dH_G/ds2 = N(a^2 A + b^2 B)/2 - (ab/2) g / sqrt(2 pi s2)
  dH_L/ddt = (2N/pi) Im[a S'(P) + b S'(Q)],  dH_L/dG = -(N/pi) Re[a S'(P) + b S'(Q)]
  dH_L/da  = (2/pi) b^2/(2(a+b)^2) Im[S(P)-S(Q)] + (2N/(pi a)) Im[P S(P)]  (P S'(P) = P S(P) - 1, real part drops)
  dH_L/db  = (2/pi) a^2/(2(a+b)^2) Im[S(P)-S(Q)] - (2N/(pi b)) Im[Q S(Q)]

usage: PYTHONPATH=src python proto/tof_analytic/partials_check.py <out.json> <arrays.npz> [<arrays.npz> ...]
"""
from __future__ import annotations

import json
import math
import statistics
import sys
import time

import numpy as np

import rietx as rx
from rietx.model.profiles import tof as T
from rietx.model.profiles.pseudovoigt import _TCH_ETA, _TCH_GAMMA

print("rietx", rx.__file__, flush=True)

# TCH87 eqs. 4-5, typed from the paper (not read from rietx); checked against rietx's constants below
TCH_G = (2.69269, 2.42843, 4.47163, 0.07842)
TCH_E = (1.36603, -0.47719, 0.11116)
assert tuple(TCH_G) == tuple(_TCH_GAMMA) and tuple(TCH_E) == tuple(_TCH_ETA), (_TCH_GAMMA, _TCH_ETA)
EIGHT_LN2 = 8.0 * math.log(2.0)
SQRT2PI = math.sqrt(2.0 * math.pi)


def gauss_half(dt, a, b, s2):
    """H_G and its partials in (dt, a, b, s2)."""
    rt = np.sqrt(2.0 * s2)
    y = (a * s2 + dt) / rt
    z = (b * s2 - dt) / rt
    u = 0.5 * a * (a * s2 + 2.0 * dt)
    v = 0.5 * b * (b * s2 - 2.0 * dt)
    g = np.exp(-dt * dt / (2.0 * s2))
    ey = g * T._erfcx_abs(y)       # e^{u-y^2} erfcx(|y|) = e^u erfc(|y|)
    ez = g * T._erfcx_abs(z)
    A = np.where(y >= 0.0, ey, 2.0 * np.exp(np.minimum(u, 0.0)) - ey)   # erfc(-x) = 2 - erfc(x)
    B = np.where(z >= 0.0, ez, 2.0 * np.exp(np.minimum(v, 0.0)) - ez)
    N = a * b / (2.0 * (a + b))
    H = N * (A + B)
    k = 1.0 / (2.0 * (a + b) ** 2)
    tail = N * np.sqrt(s2) * math.sqrt(2.0 / math.pi) * g
    d_dt = N * (a * A - b * B)
    d_a = b * b * k * (A + B) + N * (a * s2 + dt) * A - tail
    d_b = a * a * k * (A + B) + N * (b * s2 - dt) * B - tail
    d_s2 = 0.5 * N * (a * a * A + b * b * B) - 0.5 * a * b * g / (SQRT2PI * np.sqrt(s2))
    return H, d_dt, d_a, d_b, d_s2


def lorentz_half(dt, a, b, G):
    P = a * dt - 1j * (0.5 * a * G)
    Q = -b * dt + 1j * (0.5 * b * G)
    SP, SQ = T.scaled_exp1(P), T.scaled_exp1(Q)
    N = a * b / (2.0 * (a + b))
    H = (2.0 * N / math.pi) * (SP.imag - SQ.imag)
    comb = a * (SP - 1.0 / P) + b * (SQ - 1.0 / Q)
    k = 1.0 / (2.0 * (a + b) ** 2)
    d_dt = (2.0 * N / math.pi) * comb.imag
    d_G = -(N / math.pi) * comb.real
    diff = SP.imag - SQ.imag
    d_a = (2.0 / math.pi) * b * b * k * diff + (2.0 * N / (math.pi * a)) * (P * SP).imag
    d_b = (2.0 / math.pi) * a * a * k * diff - (2.0 * N / (math.pi * b)) * (Q * SQ).imag
    return H, d_dt, d_a, d_b, d_G


def profile_partials(dt, a, b, s2, gam):
    """(H, dH/dpos, dH/da, dH/db, dH/ds2, dH/dgamma) for rietx's type-3 shape (gam > 0), or type 1 (gam is None)."""
    if gam is None:
        H, d_dt, d_a, d_b, d_s2 = gauss_half(dt, a, b, s2)
        return H, -d_dt, d_a, d_b, d_s2, None
    c1, c2, c3, c4 = TCH_G
    e1, e2, e3 = TCH_E
    GG = np.sqrt(EIGHT_LN2 * s2)
    G5 = GG ** 5 + c1 * GG ** 4 * gam + c2 * GG ** 3 * gam ** 2 + c3 * GG ** 2 * gam ** 3 + c4 * GG * gam ** 4 + gam ** 5
    G = G5 ** 0.2
    q = gam / G
    eta = e1 * q + e2 * q * q + e3 * q ** 3
    sG2 = G * G / EIGHT_LN2
    hg, g_dt, g_a, g_b, g_s2 = gauss_half(dt, a, b, sG2)
    hl, l_dt, l_a, l_b, l_G = lorentz_half(dt, a, b, G)
    H = (1.0 - eta) * hg + eta * hl
    dG_dGG = (5 * GG ** 4 + 4 * c1 * GG ** 3 * gam + 3 * c2 * GG ** 2 * gam ** 2 + 2 * c3 * GG * gam ** 3
              + c4 * gam ** 4) / (5.0 * G ** 4)
    dG_dgam = (c1 * GG ** 4 + 2 * c2 * GG ** 3 * gam + 3 * c3 * GG ** 2 * gam ** 2 + 4 * c4 * GG * gam ** 3
               + 5 * gam ** 4) / (5.0 * G ** 4)
    dGG_ds2 = 0.5 * EIGHT_LN2 / GG
    dG_ds2 = dG_dGG * dGG_ds2
    dhg_dG = g_s2 * (2.0 * G / EIGHT_LN2)          # through sigma_G^2 = G^2/(8 ln 2)
    deta_dq = e1 + 2 * e2 * q + 3 * e3 * q * q
    dq_ds2 = -(gam / (G * G)) * dG_ds2
    dq_dgam = 1.0 / G - (gam / (G * G)) * dG_dgam
    lg = hl - hg
    d_pos = -((1.0 - eta) * g_dt + eta * l_dt)
    d_a = (1.0 - eta) * g_a + eta * l_a
    d_b = (1.0 - eta) * g_b + eta * l_b
    d_s2 = ((1.0 - eta) * dhg_dG + eta * l_G) * dG_ds2 + deta_dq * dq_ds2 * lg
    d_g = ((1.0 - eta) * dhg_dG + eta * l_G) * dG_dgam + deta_dq * dq_dgam * lg
    return H, d_pos, d_a, d_b, d_s2, d_g


def rietx_f(dt, a, b, s2, gam):
    s = np.sqrt(s2)
    if gam is None:
        return T.back_to_back_gaussian(dt, a, b, s)
    return T.back_to_back_pseudovoigt(dt, a, b, s, gam)


# ------------------------------------------------------------------ 1. agreement over a grid
def central(f, x, h):
    return (f(x + h) - f(x - h)) / (2.0 * h)


grid = []
worst = {k: 0.0 for k in ("pos", "alpha", "beta", "sigma2", "gamma")}
worst_vs_rietx = 0.0
value_vs_rietx = 0.0
for a in (0.02, 0.1, 0.4):
    for b in (0.005, 0.03, 0.1):
        for sig in (2.0, 10.0, 60.0):
            for gam in (None, 0.5, 5.0, 30.0):
                s2 = sig * sig
                width = 2.0 * (sig + (gam or 0.0)) + 3.0 / a + 3.0 / b
                dt = np.linspace(-6.0 / a - 4.0 * (sig + (gam or 0.0)),
                                 12.0 / b + 4.0 * (sig + (gam or 0.0)), 801)
                H, dp, da, db, ds2, dg = profile_partials(dt, a, b, s2, gam)
                f0 = rietx_f(dt, a, b, s2, gam)
                value_vs_rietx = max(value_vs_rietx, float(np.max(np.abs(H - f0)) / np.max(np.abs(f0))))
                pairs = [("pos", dp, lambda x: rietx_f(dt - x, a, b, s2, gam), 0.0, 1e-4 * width),
                         ("alpha", da, lambda x: rietx_f(dt, x, b, s2, gam), a, 1e-5 * a),
                         ("beta", db, lambda x: rietx_f(dt, a, x, s2, gam), b, 1e-5 * b),
                         ("sigma2", ds2, lambda x: rietx_f(dt, a, b, x, gam), s2, 1e-5 * s2)]
                if gam is not None:
                    pairs.append(("gamma", dg, lambda x: rietx_f(dt, a, b, s2, x), gam, 1e-5 * gam))
                row = dict(alpha=a, beta=b, sigma=sig, gamma=gam)
                for name, an, f, x0, h in pairs:
                    # two steps; the smaller error is truncation-limited, not cancellation-limited
                    errs = []
                    for hh in (h, 0.1 * h):
                        num = central(f, x0, hh)
                        errs.append(float(np.max(np.abs(an - num)) / np.max(np.abs(an))))
                    row[name] = min(errs)
                    worst[name] = max(worst[name], row[name])
                # against rietx's own (unused-by-the-Jacobian) *_derivs, converted to these variables
                if gam is None:
                    _h, r_dt, r_a, r_b, r_s = T.back_to_back_gaussian_derivs(dt, a, b, sig)
                    r = (-r_dt, r_a, r_b, r_s / (2 * sig))
                    mine = (dp, da, db, ds2)
                else:
                    _h, r_dt, r_a, r_b, r_s, r_g = T.back_to_back_pseudovoigt_derivs(dt, a, b, sig, gam)
                    r = (-r_dt, r_a, r_b, r_s / (2 * sig), r_g)
                    mine = (dp, da, db, ds2, dg)
                for m_, r_ in zip(mine, r):
                    worst_vs_rietx = max(worst_vs_rietx, float(np.max(np.abs(m_ - r_)) / np.max(np.abs(r_))))
                grid.append(row)
print(f"grid: {len(grid)} parameter sets x 801 dt; worst relative error vs central differences of rietx's "
      f"function: " + ", ".join(f"{k} {v:.1e}" for k, v in worst.items()), flush=True)
print(f"value vs rietx forward: {value_vs_rietx:.1e}; partials vs rietx's *_derivs: {worst_vs_rietx:.1e}", flush=True)


# ------------------------------------------------------------------ 2. timing on real arrays
def med(fn, reps=7):
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t0)
    return statistics.median(ts)


timing = []
for path in sys.argv[2:]:
    z = np.load(path)
    dt, a, b, s, g = z["dt"], z["alpha"], z["beta"], z["sigma"], z["gamma"]
    kind = str(z["kind"])
    gam = g if kind == "pseudovoigt" else None
    s2 = s * s
    t_f = med(lambda: rietx_f(dt, a, b, s2, gam))
    t_mine = med(lambda: profile_partials(dt, a, b, s2, gam))
    if gam is None:
        t_r = med(lambda: T.back_to_back_gaussian_derivs(dt, a, b, s))
    else:
        t_r = med(lambda: T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g))
    # where numpy's scaled_exp1 spends: every element pays the whole 130-term series AND the Lentz loop
    # until the slowest element converges; a per-element scalar loop pays one branch and its own step count
    row = dict(file=path, kind=kind, n=int(len(dt)), t_function=t_f, t_partials_mine=t_mine,
               t_partials_rietx=t_r, ratio_mine=t_mine / t_f, ratio_rietx=t_r / t_f)
    if gam is not None:
        GG = np.sqrt(EIGHT_LN2 * s2)
        G = (GG ** 5 + TCH_G[0] * GG ** 4 * g + TCH_G[1] * GG ** 3 * g ** 2 + TCH_G[2] * GG ** 2 * g ** 3
             + TCH_G[3] * GG * g ** 4 + g ** 5) ** 0.2
        steps = []
        for w in (a * dt - 1j * (0.5 * a * G), -b * dt + 1j * (0.5 * b * G)):
            aw = np.abs(w)
            ser = (aw + w.real <= 8.0) & (aw <= 60.0)
            zc = np.where(ser, 100.0 + 0j, w)
            dd = 1.0 / (zc + 1.0)
            c = None
            done = np.zeros(len(w), bool)
            need = np.full(len(w), 200)
            for n in range(2, 201):
                aa = -float((n - 1) ** 2)
                bb = zc + float(2 * n - 1)
                dd = bb + aa * dd
                c = bb if c is None else bb + aa / c
                dd = 1.0 / dd
                newly = (~done) & (np.abs(c * dd - 1.0) < 1e-15)
                need[newly] = n
                done |= newly
                if done.all():
                    break
            steps.append(dict(frac_series=float(ser.mean()), lentz_steps_run=int(n),
                              lentz_steps_mean_cf=float(need[~ser].mean()) if (~ser).any() else 0.0,
                              lentz_steps_p95_cf=float(np.percentile(need[~ser], 95)) if (~ser).any() else 0.0))
        row["scaled_exp1"] = steps
    timing.append(row)
    print(f"{path}: n={row['n']} {kind}: function {t_f*1e3:.1f} ms, my partials {t_mine*1e3:.1f} ms "
          f"({row['ratio_mine']:.2f}x), rietx partials {t_r*1e3:.1f} ms ({row['ratio_rietx']:.2f}x)"
          + (f" | E1: {row['scaled_exp1']}" if 'scaled_exp1' in row else ""), flush=True)

json.dump(dict(rietx_file=rx.__file__, worst_vs_central=worst, value_vs_rietx=value_vs_rietx,
               partials_vs_rietx_derivs=worst_vs_rietx, grid=grid, timing=timing,
               utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
          open(sys.argv[1], "w"), indent=1, default=float)
print("wrote", sys.argv[1])
