"""P2 diagnostic: where the type-3 kernel's value leaves numpy's bits — elements whose two e^zE1 arguments both take
the continued fraction (pure arithmetic + hypot) against those where one takes the series (complex exp/log)."""
import sys

import numpy as np

import rietx_kernels as K
from rietx.model.profiles import faddeeva
from rietx.model.profiles import tof as T

z = np.load(sys.argv[1])
dt, a, b, s, g = (np.ascontiguousarray(z[k], dtype=np.float64) for k in ("dt", "alpha", "beta", "sigma", "gamma"))
n = len(dt)
change = np.flatnonzero((np.diff(a) != 0) | (np.diff(b) != 0) | (np.diff(s) != 0) | (np.diff(g) != 0)) + 1
starts = np.concatenate([[0], change])
off = np.concatenate([starts, [n]]).astype(np.int64)
R = len(starts)
o = [np.empty(n)] + [np.empty(0)] * 5
K.tof_b2b(*o, 0, 1, dt, off, np.arange(R, dtype=np.int64), np.zeros(R), a[starts].copy(), b[starts].copy(),
          s[starts].copy(), g[starts].copy(), float(faddeeva._WEIDEMAN_L), np.ascontiguousarray(faddeeva._WEIDEMAN_A),
          float(faddeeva._INV_SQRT_PI), T.SQRT_8LN2, 0, R)
ref = T.back_to_back_pseudovoigt(dt, a, b, s, g)
eq = o[0] == ref
big, eta, sg = T.tof_pseudovoigt_widths(s, g)
half = 0.5 * big
p = a * dt - 1j * (a * half)
q = -b * dt + 1j * (b * half)


def series(w):
    aw = np.abs(w)
    return (aw + w.real <= 8.0) & (aw <= 60.0)


sp, sq = series(p), series(q)
both_cf = ~sp & ~sq
print(f"elements {n}: both CF {both_cf.sum()}, bit-equal there {eq[both_cf].sum()} "
      f"({100 * eq[both_cf].mean():.2f} %); any series {(~both_cf).sum()}, bit-equal there {eq[~both_cf].sum()} "
      f"({100 * eq[~both_cf].mean() if (~both_cf).any() else float('nan'):.2f} %)")
# the Gaussian half alone, through the type-1 path of the kernel at sigma_gamma
o1 = [np.empty(n)] + [np.empty(0)] * 5
K.tof_b2b(*o1, 0, 0, dt, off, np.arange(R, dtype=np.int64), np.zeros(R), a[starts].copy(), b[starts].copy(),
          sg[starts].copy(), g[starts].copy(), float(faddeeva._WEIDEMAN_L), np.ascontiguousarray(faddeeva._WEIDEMAN_A),
          float(faddeeva._INV_SQRT_PI), T.SQRT_8LN2, 0, R)
print("Gaussian half at sigma_Gamma bit-equal:", int((o1[0] == T.back_to_back_gaussian(dt, a, b, sg)).sum()), "of", n)
# numpy's own complex arithmetic: is a*b reproduced by (ac - bd, ad + bc)?
x = p[:2000]
y = q[:2000]
m = x * y
mm = (x.real * y.real - x.imag * y.imag) + 1j * (x.real * y.imag + x.imag * y.real)
print("numpy complex mul == (ac-bd, ad+bc):", bool(np.array_equal(m, mm)))
lg = np.log(x)
lg2 = np.log(np.hypot(x.real, x.imag)) + 1j * np.arctan2(x.imag, x.real)
print("numpy complex log == (ln hypot, atan2):", int((lg == lg2).sum()), "of", len(x))
ex = np.exp(x / 50)
ex2 = np.exp((x / 50).real) * (np.cos((x / 50).imag) + 1j * np.sin((x / 50).imag))
print("numpy complex exp == exp*(cos, sin):", int((ex == ex2).sum()), "of", len(x))
