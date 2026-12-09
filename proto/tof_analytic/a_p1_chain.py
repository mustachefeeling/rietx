"""P1 (review tofan, Point C1): rietx's own type-3 derivatives against central differences, the d-law chain,
the special functions against mpmath, the edges, and the cost ratio.  numpy only; rietx main, read-only."""
from __future__ import annotations

import itertools
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

import rietx
from rietx.model.profiles import tof as T

HERE = Path(__file__).parent
OUT = Path(os.environ.get("PROTO_OUT", "out"))
OUT.mkdir(parents=True, exist_ok=True)
TJ = Path(os.environ.get("PROTO_ARRAYS", "arrays"))  # window arrays from measure_bank.py
print("rietx", rietx.__file__)
out = {}


def cd5(f, x, h):
    return (-f(x + 2 * h) + 8 * f(x + h) - 8 * f(x - h) + f(x - 2 * h)) / (12 * h)


# ------------------------------------------------------------------ (a) grid
def check(dt, a, b, s, g, tag):
    H, d_dt, d_a, d_b, d_s, d_g = T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g)
    hv = T.back_to_back_pseudovoigt(dt, a, b, s, g)
    ref = dict(
        dt=cd5(lambda x: T.back_to_back_pseudovoigt(x, a, b, s, g), dt, 1e-3 * np.maximum(s, 1.0)),
        alpha=cd5(lambda x: T.back_to_back_pseudovoigt(dt, x, b, s, g), a, 1e-3 * a),
        beta=cd5(lambda x: T.back_to_back_pseudovoigt(dt, a, x, s, g), b, 1e-3 * b),
        sigma=cd5(lambda x: T.back_to_back_pseudovoigt(dt, a, b, x, g), s, 1e-3 * s),
        gamma=cd5(lambda x: T.back_to_back_pseudovoigt(dt, a, b, s, x), g, 1e-3 * g),
    )
    an = dict(dt=d_dt, alpha=d_a, beta=d_b, sigma=d_s, gamma=d_g)
    res = {"value_bit_identical": bool(np.array_equal(H, hv))}
    for k in ref:
        scale = np.max(np.abs(ref[k]))
        res[k] = float(np.max(np.abs(an[k] - ref[k])) / scale)
    return res


worst = {}
worst_at = {}
n_sets = 0
for a, b, s, g in itertools.product((0.05, 0.3, 1.0, 5.0), (0.01, 0.05, 0.3), (2.0, 10.0, 50.0),
                                    (0.01, 1.0, 10.0, 50.0)):
    span = 8 * s + 12 * g + 12 / a
    dt = np.linspace(-span, 8 * s + 12 * g + 12 / b, 801)
    r = check(dt, a, b, s, g, "grid")
    n_sets += 1
    for k, v in r.items():
        if k == "value_bit_identical":
            worst[k] = worst.get(k, True) and v
        elif v > worst.get(k, 0.0):
            worst[k] = v
            worst_at[k] = (a, b, s, g)
out["a_grid"] = dict(n_parameter_sets=n_sets, points_each=801, worst_rel_to_column_max=worst,
                     worst_at_alpha_beta_sigma_gamma=worst_at)
print("(a) grid:", json.dumps(out["a_grid"], default=float))

z = np.load(TJ / "arrays_polaris2_p2.npz")
rng = np.random.default_rng(20261209)
pick = rng.choice(len(z["dt"]), 60000, replace=False)
dtR, aR, bR, sR, gR = (np.ascontiguousarray(z[k][pick]) for k in ("dt", "alpha", "beta", "sigma", "gamma"))
print("real arrays: n", len(z["dt"]), "alpha", aR.min(), aR.max(), "beta", bR.min(), bR.max(), "sigma", sR.min(),
      sR.max(), "gamma", gR.min(), gR.max(), "|dt| max", np.abs(dtR).max())
H, d_dt, d_a, d_b, d_s, d_g = T.back_to_back_pseudovoigt_derivs(dtR, aR, bR, sR, gR)
refs = dict(
    dt=(d_dt, cd5(lambda x: T.back_to_back_pseudovoigt(x, aR, bR, sR, gR), dtR, 1e-3 * sR)),
    alpha=(d_a, cd5(lambda x: T.back_to_back_pseudovoigt(dtR, x, bR, sR, gR), aR, 1e-3 * aR)),
    beta=(d_b, cd5(lambda x: T.back_to_back_pseudovoigt(dtR, aR, x, sR, gR), bR, 1e-3 * bR)),
    sigma=(d_s, cd5(lambda x: T.back_to_back_pseudovoigt(dtR, aR, bR, x, gR), sR, 1e-3 * sR)),
    gamma=(d_g, cd5(lambda x: T.back_to_back_pseudovoigt(dtR, aR, bR, sR, x), gR, 1e-3 * gR)),
)
out["a_real"] = {k: float(np.max(np.abs(an - cd)) / np.max(np.abs(cd))) for k, (an, cd) in refs.items()}
# the far-tail question: the same error relative to the LOCAL |derivative|, where the derivative is above 1e-9 of max
out["a_real_local"] = {}
for k, (an, cd) in refs.items():
    m = np.abs(cd) > 1e-9 * np.max(np.abs(cd))
    out["a_real_local"][k] = float(np.max(np.abs(an[m] - cd[m]) / np.abs(cd[m])))
print("(a) real window points, rel to column max:", out["a_real"])
print("(a) real window points, rel to local value:", out["a_real_local"])


# ------------------------------------------------------------------ (b) the d-law chain
def composed(x, d, p):
    """I(d)·H(x − T(d)) for one reflection, through rietx's own law functions."""
    tpos = T.tof_from_d(d, p["difc"], p["difa"], p["tzero"])
    al = T.tof_alpha(d, p["alpha0"], p["alpha1"])
    be = T.tof_beta(d, p["beta0"], p["beta1"])
    sg = np.sqrt(T.tof_sigma_sq(d, p["sig0"], p["sig1"], p["sig2"]))
    ga = T.tof_gamma(d, p["gam0"], p["gam1"], p["gam2"])
    return d ** 4 * T.back_to_back_pseudovoigt(x - tpos, al, be, sg, ga)


p0 = dict(difc=7000.0, difa=-3.0, tzero=-8.0, alpha0=0.02, alpha1=0.45, beta0=0.03, beta1=0.006,
          sig0=4.0, sig1=120.0, sig2=15.0, gam0=0.3, gam1=4.0, gam2=1.5)
chain_worst = {}
for d in (0.5, 0.9, 1.6, 2.7):
    tpos = T.tof_from_d(d, p0["difc"], p0["difa"], p0["tzero"])
    al = T.tof_alpha(d, p0["alpha0"], p0["alpha1"])
    be = T.tof_beta(d, p0["beta0"], p0["beta1"])
    var = T.tof_sigma_sq(d, p0["sig0"], p0["sig1"], p0["sig2"])
    sg = np.sqrt(var)
    ga = T.tof_gamma(d, p0["gam0"], p0["gam1"], p0["gam2"])
    x = tpos + np.linspace(-8 * sg - 12 * ga - 12 / al, 8 * sg + 12 * ga + 12 / be, 601)
    H, h_dt, h_a, h_b, h_s, h_g = T.back_to_back_pseudovoigt_derivs(x - tpos, al, be, sg, ga)
    inten = d ** 4
    an = dict(
        difc=-inten * h_dt * d, difa=-inten * h_dt * d * d, tzero=-inten * h_dt,
        alpha0=inten * h_a, alpha1=inten * h_a / d, beta0=inten * h_b, beta1=inten * h_b / d ** 4,
        sig0=inten * h_s / (2 * sg), sig1=inten * h_s * d ** 2 / (2 * sg), sig2=inten * h_s * d ** 4 / (2 * sg),
        gam0=inten * h_g, gam1=inten * h_g * d, gam2=inten * h_g * d * d,
    )
    for k, v in an.items():
        def f(val, k=k):
            q = dict(p0)
            q[k] = val
            return composed(x, d, q)
        h = 1e-3 * max(abs(p0[k]), 1e-3) if k not in ("difc",) else 1e-2
        ref = cd5(f, p0[k], h)
        e = float(np.max(np.abs(v - ref)) / np.max(np.abs(ref)))
        chain_worst[k] = max(chain_worst.get(k, 0.0), e)
    # d itself (what a cell column moves)
    an_d = (4 * d ** 3 * H + inten * (-h_dt * (p0["difc"] + 2 * p0["difa"] * d) + h_a * (-p0["alpha1"] / d ** 2)
                                      + h_b * (-4 * p0["beta1"] / d ** 5)
                                      + h_s * (2 * p0["sig1"] * d + 4 * p0["sig2"] * d ** 3) / (2 * sg)
                                      + h_g * (p0["gam1"] + 2 * p0["gam2"] * d)))
    ref = cd5(lambda dd: composed(x, dd, p0), d, 1e-6 * d)
    chain_worst["d"] = max(chain_worst.get("d", 0.0), float(np.max(np.abs(an_d - ref)) / np.max(np.abs(ref))))
out["b_chain_worst_rel_to_column_max"] = chain_worst
print("(b) chain:", chain_worst)

# ------------------------------------------------------------------ (c) special functions against mpmath
try:
    import mpmath as mp
    mp.mp.dps = 30

    def s_ref(zz):
        zz = mp.mpc(zz.real, zz.imag)
        return complex(mp.exp(zz) * mp.e1(zz))

    G, eta, sG = T.tof_pseudovoigt_widths(sR, gR)
    P = aR * dtR - 1j * (aR * 0.5 * G)
    Q = -bR * dtR + 1j * (bR * 0.5 * G)
    sub = rng.choice(len(P), 4000, replace=False)
    zz = np.concatenate([P[sub], Q[sub]])
    got = T.scaled_exp1(zz)
    ref = np.array([s_ref(v) for v in zz])
    rel = np.abs(got - ref) / np.abs(ref)
    in_series = (np.abs(zz) + zz.real <= 8.0) & (np.abs(zz) <= 60.0)
    out["c_exp1_on_bank_arguments"] = dict(
        n=len(zz), max_rel=float(rel.max()), max_rel_series=float(rel[in_series].max()) if in_series.any() else None,
        max_rel_cf=float(rel[~in_series].max()) if (~in_series).any() else None,
        frac_series=float(in_series.mean()),
        re_range=[float(zz.real.min()), float(zz.real.max())], abs_im_range=[float(np.abs(zz.imag).min()),
                                                                           float(np.abs(zz.imag).max())])
    print("(c) S(z) on bank arguments:", out["c_exp1_on_bank_arguments"])
    # the synthetic sweep: modulus and the angle from the negative real axis
    rows = []
    for eps in (1.0, 0.3, 0.1, 0.03, 1e-2, 1e-3, 1e-4, 1e-6):
        for r in (1e-3, 0.1, 1.0, 4.0, 7.9, 8.1, 20.0, 59.0, 61.0, 100.0, 300.0, 1e3, 1e4):
            zq = r * np.exp(1j * (np.pi - eps))
            g1 = complex(T.scaled_exp1(np.array([zq]))[0])
            rf = s_ref(zq)
            rows.append((eps, r, abs(g1 - rf) / abs(rf), abs(g1.imag - rf.imag) / max(abs(rf.imag), 1e-300)))
    arr = np.array(rows)
    out["c_exp1_sweep_near_negative_axis"] = [
        dict(angle_from_negative_axis=float(e), worst_rel=float(arr[arr[:, 0] == e][:, 2].max()),
             worst_rel_imag_part=float(arr[arr[:, 0] == e][:, 3].max()),
             at_modulus=float(arr[arr[:, 0] == e][np.argmax(arr[arr[:, 0] == e][:, 3]), 1]))
        for e in sorted(set(arr[:, 0]), reverse=True)]
    for row in out["c_exp1_sweep_near_negative_axis"]:
        print("   ", row)
    # right half plane and the imaginary axis
    worst_r = 0.0
    for ang in np.linspace(-np.pi / 2, np.pi / 2, 13):
        for r in (1e-3, 0.1, 1.0, 5.0, 30.0, 300.0, 1e4):
            zq = r * np.exp(1j * ang)
            if zq.imag == 0:
                zq = complex(zq.real, 1e-12)
            g1 = complex(T.scaled_exp1(np.array([zq]))[0])
            rf = s_ref(zq)
            worst_r = max(worst_r, abs(g1 - rf) / abs(rf))
    out["c_exp1_right_half_plane_worst_rel"] = worst_r
    print("(c) right half plane worst rel:", worst_r)
    xs = np.concatenate([np.linspace(0, 6, 61), np.geomspace(6, 1e4, 40)])
    ex = np.asarray(T._erfcx_abs(xs))
    rf = np.array([float(mp.exp(mp.mpf(v) ** 2) * mp.erfc(mp.mpf(v))) for v in xs])
    out["c_erfcx_worst_rel"] = float(np.max(np.abs(ex - rf) / rf))
    out["c_erfcx_worst_at"] = float(xs[np.argmax(np.abs(ex - rf) / rf)])
    print("(c) erfcx (Weideman N=32) worst rel:", out["c_erfcx_worst_rel"], "at x =", out["c_erfcx_worst_at"])
    # what the profile itself inherits: H_L on the bank arguments against mpmath
    HL = T.back_to_back_lorentzian(dtR[sub], aR[sub], bR[sub], G[sub])
    refL = []
    for i in sub:
        nrm = aR[i] * bR[i] / (2 * (aR[i] + bR[i]))
        refL.append(2 * nrm / np.pi * (s_ref(P[i]).imag - s_ref(Q[i]).imag))
    refL = np.array(refL)
    out["c_HL_on_bank_points"] = dict(max_abs_over_peak=float(np.max(np.abs(HL - refL)) / np.max(np.abs(refL))),
                                      max_rel_local=float(np.max(np.abs(HL - refL) / np.abs(refL))))
    print("(c) H_L against mpmath:", out["c_HL_on_bank_points"])
except ImportError as exc:
    print("(c) skipped:", exc)

# ------------------------------------------------------------------ (d) edges
edges = {}
dt = np.linspace(-200.0, 600.0, 1601)
for tag, (a, b, s, g) in dict(sigma_at_floor=(0.3, 0.05, 1e-4, 5.0), sigma_small=(0.3, 0.05, 0.05, 5.0),
                              gamma_tiny=(0.3, 0.05, 10.0, 1e-8), gamma_small=(0.3, 0.05, 10.0, 1e-3),
                              alpha_1e3=(1e3, 0.05, 10.0, 5.0), alpha_1e6=(1e6, 0.05, 10.0, 5.0),
                              beta_1e3=(0.3, 1e3, 10.0, 5.0), beta_tiny=(0.3, 1e-5, 10.0, 5.0)).items():
    with np.errstate(all="ignore"):
        outv = T.back_to_back_pseudovoigt_derivs(dt, a, b, s, g)
        r = check(dt, a, b, s, g, tag)
    edges[tag] = dict(all_finite=bool(all(np.all(np.isfinite(v)) for v in outv)),
                      max_abs={k: float(np.max(np.abs(v))) for k, v in zip(("H", "dt", "alpha", "beta", "sigma",
                                                                             "gamma"), outv)}, vs_cd=r)
    print("(d)", tag, "finite", edges[tag]["all_finite"], {k: f"{v:.1e}" for k, v in r.items() if k != "value_bit_identical"})
out["d_edges"] = edges
try:
    T.back_to_back_pseudovoigt_derivs(dt, 0.3, 0.05, 10.0, 0.0)
    out["d_gamma_zero"] = "returned"
except ValueError as exc:
    out["d_gamma_zero"] = "raises ValueError: " + str(exc)[:80]
print("(d) gamma = 0:", out["d_gamma_zero"])

# ------------------------------------------------------------------ (e) cost
full = {k: np.ascontiguousarray(z[k]) for k in ("dt", "alpha", "beta", "sigma", "gamma")}


def med(f, n=3):
    ts = []
    for _ in range(n):
        t0 = time.perf_counter()
        f()
        ts.append(time.perf_counter() - t0)
    return min(ts), max(ts)


args = (full["dt"], full["alpha"], full["beta"], full["sigma"], full["gamma"])
tv = med(lambda: T.back_to_back_pseudovoigt(*args))
td = med(lambda: T.back_to_back_pseudovoigt_derivs(*args))
Gf, _e, sGf = T.tof_pseudovoigt_widths(full["sigma"], full["gamma"])
tg = med(lambda: T.back_to_back_gaussian(full["dt"], full["alpha"], full["beta"], sGf))
tgd = med(lambda: T.back_to_back_gaussian_derivs(full["dt"], full["alpha"], full["beta"], sGf))
tl = med(lambda: T.back_to_back_lorentzian(full["dt"], full["alpha"], full["beta"], Gf))
tld = med(lambda: T._lorentz_derivs(full["dt"], full["alpha"], full["beta"], Gf))
n = len(full["dt"])
out["e_cost"] = dict(n=n, value_s=tv, derivs_s=td, ratio=[td[0] / tv[1], td[1] / tv[0]], gauss_value_s=tg,
                     gauss_derivs_s=tgd, lorentz_value_s=tl, lorentz_derivs_s=tld,
                     ns_per_point_value=[1e9 * tv[0] / n, 1e9 * tv[1] / n],
                     ns_per_point_lorentz=[1e9 * tl[0] / n, 1e9 * tl[1] / n],
                     ns_per_point_gauss=[1e9 * tg[0] / n, 1e9 * tg[1] / n])
print("(e) cost:", json.dumps(out["e_cost"]))
(OUT / "p1_out.json").write_text(json.dumps(out, indent=1, default=float))
