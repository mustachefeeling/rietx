"""Time-of-flight neutron counts of a made-up instrument, for ``test_pdf_tof.py``.

Nothing here comes from rietx, so that what the reduction gets back is a check on it.  The
sample is a crystal with one kind of atom, its S(Q) the sum of its Bragg peaks and of the
diffuse scattering of independent vibrations (Warren, X-ray Diffraction, 1969, ch. 11):

    S(Q) = 1 − e + Σ_G 2π²/(Q²·V·N)·|F_G|²·e·δ(Q − G),    e = exp(−B·Q²/8π²)

The vanadium's absorption and multiple scattering are counted neutron by neutron.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

#: µs per Å of wavelength per metre: m_n/h
US_PER_A_M = 252.7784
L1, L2 = 20.0, 1.5
ANGLES = {1: 40.0, 2: 90.0, 3: 145.0}
EXPOSURE = {"sample": 4.0, "can": 2.0, "empty": 2.0, "vanadium": 3.0}
CELL, BISO = 5.4310, 0.50
#: bin widths in µs, and where each begins
STEPS = [(1200.0, 2.0), (3600.0, 4.0), (9600.0, 8.0)]
T_END = 30800.0
RADIUS, HEIGHT = 0.3, 4.0          # cm, of the vanadium
_V_ATOMS = 6.11 / 50.9415 * 0.602214076      # per Å³
_V_SCATTER, _V_ABSORB, _V_COHERENT = 5.10, 5.08, 0.0184     # barn


def edges() -> np.ndarray:
    ends = [start for start, _ in STEPS[1:]] + [T_END]
    return np.concatenate([np.arange(start, end - step / 2, step) for (start, step), end
                           in zip(STEPS, ends, strict=True)] + [[T_END]])


def difc(bank: int) -> float:
    return US_PER_A_M * (L1 + L2) * 2 * np.sin(np.radians(ANGLES[bank]) / 2)


def rates(bank: int) -> tuple[float, float, float]:
    """``(alpha1, beta0, beta1)`` of a pulse with α = alpha1/d, β = beta0 + beta1/d⁴."""
    return 2000 / difc(bank), 500 / difc(bank), 500 / difc(bank)


#: Rise and decay over the flight time where the pulse is even and nothing lags.
EVEN = 0.0008


@lru_cache
def _bragg(cell: float, basis: tuple, qmax: float) -> tuple[np.ndarray, np.ndarray]:
    """``(G, Σ|F|²/N)`` of a cubic crystal, over every hkl of one length."""
    most = int(qmax * cell / (2 * np.pi)) + 1
    h, k, m = (x.ravel() for x in np.meshgrid(*[np.arange(-most, most + 1)] * 3, indexing="ij"))
    f = sum(np.exp(2j * np.pi * (h * x + k * y + m * z)) for x, y, z in basis)
    total = np.bincount(h**2 + k**2 + m**2, weights=np.abs(f)**2 / len(basis))
    n = np.flatnonzero(total > 1e-6)[1:]
    g = 2 * np.pi * np.sqrt(n) / cell
    return g[g < qmax], total[n][g < qmax]


FCC = [(0, 0, 0), (0, .5, .5), (.5, 0, .5), (.5, .5, 0)]
DIAMOND = tuple((x + s, y + s, z + s) for x, y, z in FCC for s in (0, .25))
BCC = ((0, 0, 0), (.5, .5, .5))


def _per_bin(t, bank, flux, crystal, pulse):
    """Counts per bin of flux·S over S's flat part: the diffuse part and the peaks."""
    cell, basis, biso = crystal
    d_edges, middle = t / difc(bank), 0.5 * (t[1:] + t[:-1])
    a1, b0, b1 = rates(bank)

    def lag(d):
        return (1 / (b0 + b1 / d**4) - d / a1) if pulse else 0 * d

    at = middle - lag(middle / difc(bank))
    q = 2 * np.pi * difc(bank) / at
    out = flux(at) * (1 - np.exp(-biso * q**2 / (8 * np.pi**2))) * np.diff(t)
    g, f2 = _bragg(cell, basis, 2 * np.pi / d_edges[0] * 1.05)
    d = 2 * np.pi / g
    time = difc(bank) * d
    area = (2 * np.pi**2 / (g**2 * cell**3) * f2 * np.exp(-biso * g**2 / (8 * np.pi**2))
            * time / g * flux(time))
    for one, size, where in zip(time, area, d, strict=True):
        a, b = (a1 / where, b0 + b1 / where**4) if pulse else [1 / (EVEN * one)] * 2
        lo, hi = np.searchsorted(t, [one - 40 / a, one + 40 / b])
        x = t[max(lo - 1, 0):hi + 1] - one
        below = np.where(x < 0, b / (a + b) * np.exp(a * np.minimum(x, 0)),
                         1 - a / (a + b) * np.exp(-b * np.maximum(x, 0)))
        out[max(lo - 1, 0):max(lo - 1, 0) + len(x) - 1] += size * np.diff(below)
    return out


def _spectrum(lam):
    """Neutrons per µs: a thermal hump and an epithermal tail that crosses into it."""
    return 9 * lam**-5 * np.exp(-3.4 / lam**2) + 1.1 / lam**0.9 / (1 + np.exp((lam - 1.1) / 0.25))


def _exit(x, u):
    """Distance from points in the rod to its surface, along unit vectors."""
    a = u[0]**2 + u[1]**2
    b = x[0] * u[0] + x[1] * u[1]
    side = (-b + np.sqrt(np.maximum(b**2 - a * (x[0]**2 + x[1]**2 - RADIUS**2), 0))) / a
    cap = (np.where(u[2] >= 0, HEIGHT / 2, -HEIGHT / 2) - x[2]) / np.where(u[2] == 0, 1e-30, u[2])
    return np.minimum(side, cap)


@lru_cache
def rod(bank: int, n: int = 60000) -> tuple:
    """``(coefficients of ln single, of multiple/single)`` in λ, followed neutron by neutron.

    Both are per neutron the rod would scatter once with nothing absorbed or scattered twice.
    """
    rng = np.random.default_rng(100 + bank)
    angle = np.radians(ANGLES[bank])
    lam = np.linspace(0.2, 5.8, 9)
    single, multiple = [], []
    for one in lam:
        scatter = _V_ATOMS * _V_SCATTER
        mu = scatter + _V_ATOMS * _V_ABSORB * one / 1.798
        y = rng.uniform(-RADIUS, RADIUS, n)
        x = np.array([-np.sqrt(RADIUS**2 - y**2), y, rng.uniform(-HEIGHT / 2, HEIGHT / 2, n)])
        u = np.array([np.ones(n), np.zeros(n), np.zeros(n)])
        out = np.array([np.full(n, np.cos(angle)), np.full(n, np.sin(angle)), np.zeros(n)])
        # per neutron: a beam over the diameter crosses πR/2 of rod on average
        weight, seen = np.full(n, 1 / (scatter * np.pi * RADIUS / 2)), []
        for _ in range(7):
            far = _exit(x, u)
            inside = -np.expm1(-mu * far)
            step = -np.log1p(-rng.uniform(size=n) * inside) / mu
            x = x + step * u
            weight = weight * inside * scatter / mu
            seen.append(np.mean(weight * np.exp(-mu * _exit(x, out))))
            c, phi = rng.uniform(-1, 1, n), rng.uniform(0, 2 * np.pi, n)
            s = np.sqrt(1 - c**2)
            u = np.array([s * np.cos(phi), s * np.sin(phi), c])
        single.append(seen[0])
        multiple.append(sum(seen[1:]) / seen[0])
    return np.polyfit(lam, np.log(single), 3), np.polyfit(lam, multiple, 3)


def expected(bank: int, *, pulse: bool = True, level: float = 40.0) -> dict[str, np.ndarray]:
    """The mean counts in each bin of the four runs."""
    t = edges()
    middle = 0.5 * (t[1:] + t[:-1])

    def wavelength(time):
        return time / (US_PER_A_M * (L1 + L2))

    gain = level * {1: 1.6, 2: 1.0, 3: 1.2}[bank]

    def flux(time):
        lam = wavelength(time)
        return gain * _spectrum(lam) * (1 - np.exp(-2.5 * lam))     # the detectors' efficiency

    lam = wavelength(middle)
    empty = gain * (0.03 * _spectrum(lam) + 0.02 + 0.03 * np.exp(-middle / 4000)) * np.diff(t)
    sample = _per_bin(t, bank, flux, (CELL, DIAMOND, BISO), pulse) + 0.04 * flux(middle) * np.diff(t)
    # a thin can of vanadium
    metal = (_V_COHERENT / _V_SCATTER * _per_bin(t, bank, flux, (3.024, BCC, 0.55), pulse)
             + (1 - _V_COHERENT / _V_SCATTER) * flux(middle) * np.diff(t))
    log_single, ratio = rod(bank)
    thick = np.exp(np.polyval(log_single, lam))
    runs = {"sample": sample + 0.25 * metal + empty, "can": 0.25 * metal + empty, "empty": empty,
            "vanadium": 1.5 * (metal * thick + flux(middle) * np.diff(t) * thick
                               * np.polyval(ratio, lam)) + empty}
    return {name: EXPOSURE[name] * counts for name, counts in runs.items()}
