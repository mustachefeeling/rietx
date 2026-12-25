"""Time-of-flight neutron counts of a made-up instrument, for ``test_pdf_tof.py``.

Nothing here comes from rietx, so that what the reduction gets back is a check on it.  The
sample is a crystal with one kind of atom, its S(Q) the sum of its Bragg peaks and of the
diffuse scattering of independent vibrations (Warren, X-ray Diffraction, 1969, ch. 11):

    S(Q) = 1 − e + Σ_G 2π²/(Q²·V·N)·|F_G|²·e·δ(Q − G),    e = exp(−B·Q²/8π²)

The vanadium's absorption and multiple scattering are counted neutron by neutron, and so are
those of :func:`expected_powder`, a weighed powder that fills part of its can.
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


def _wavelength(time):
    return time / (US_PER_A_M * (L1 + L2))


def _beam(t, bank: int, level: float):
    """``(the counts a time sees per unit of scattering, the empty instrument's per bin)``."""
    gain = level * {1: 1.6, 2: 1.0, 3: 1.2}[bank]

    def flux(time):
        lam = _wavelength(time)
        return gain * _spectrum(lam) * (1 - np.exp(-2.5 * lam))     # the detectors' efficiency

    middle = 0.5 * (t[1:] + t[:-1])
    lam = _wavelength(middle)
    return flux, gain * (0.03 * _spectrum(lam) + 0.02
                         + 0.03 * np.exp(-middle / 4000)) * np.diff(t)


def expected(bank: int, *, pulse: bool = True, level: float = 40.0) -> dict[str, np.ndarray]:
    """The mean counts in each bin of the four runs."""
    t = edges()
    middle = 0.5 * (t[1:] + t[:-1])
    flux, empty = _beam(t, bank, level)
    lam = _wavelength(middle)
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


# -- a weighed powder in a can ---------------------------------------------------

INNER, OUTER, FILLED = 0.45, 0.475, 3.0     # cm: the can's radii, and how high the powder stands
PACKING = 0.50
PD_CELL, PD_BISO, PD_MASS = 3.8907, 0.50, 106.42        # Å, Å², g/mol
_PD_ATOMS = 4 / PD_CELL**3
_PD_COHERENT, _PD_INCOHERENT, _PD_ABSORB = 4.39, 0.093, 6.9     # barn, the last at 1.798 Å
DENSITY = _PD_ATOMS * PD_MASS / 0.602214076     # g/cm³, of the crystal
MASS = DENSITY * PACKING * np.pi * INNER**2 * FILLED        # g


def stretches(x, u, inner=INNER, outer=OUTER, top=FILLED - HEIGHT / 2):
    """Lengths of a ray in the near wall, the powder and the far wall, and where each begins.

    The can stands from −HEIGHT/2 to HEIGHT/2 and the powder from its bottom to ``top``.
    """
    flat = np.maximum(u[0]**2 + u[1]**2, 1e-30)
    b = (x[0] * u[0] + x[1] * u[1]) / flat
    apart = b**2 - (x[0]**2 + x[1]**2) / flat

    def through(radius):
        half = np.sqrt(np.maximum(apart + radius**2 / flat, 0))
        return np.maximum(-b - half, 0), np.maximum(-b + half, 0)

    def level(z):       # when the ray is at this height
        return (z - x[2]) / np.where(u[2] == 0, 1e-30, u[2])

    end = np.maximum(level(np.where(u[2] >= 0, HEIGHT / 2, -HEIGHT / 2)), 0)
    enter, leave = (np.minimum(t, end) for t in through(outer))
    first, last = (np.clip(t, enter, leave) for t in through(inner))
    first = np.where(first == last, leave, first)       # it misses the inside
    last = np.maximum(first, last)
    over = level(top)
    into = np.where(u[2] < 0, np.maximum(first, over), first)
    out_of = np.where(u[2] >= 0, np.minimum(last, over), last)
    within = np.maximum(out_of - into, 0)
    return np.array([first - enter, within, leave - last]), np.array([enter, into, last])


@lru_cache
def powder_in_can(bank: int, powder: bool = True, packing: float = PACKING, n: int = 100000):
    """What reaches the detector, in units of N·σ_s of the beam's height (atoms/Å³·cm²·barn):
    quartics in λ of what the powder scattered once, the can once, and either more than once."""
    rng = np.random.default_rng(200 + bank + 10 * powder)
    angle = np.radians(ANGLES[bank])
    lam = np.linspace(0.2, 5.8, 13)
    tally = []
    out = np.array([np.cos(angle), np.sin(angle), 0.0])[:, None] * np.ones(n)
    for one in lam:
        pd = _PD_ATOMS * packing * powder
        scatter = np.array([_V_ATOMS * _V_SCATTER, pd * (_PD_COHERENT + _PD_INCOHERENT)])
        mu = scatter + np.array([_V_ATOMS * _V_ABSORB, pd * _PD_ABSORB]) * one / 1.798
        in_layer = np.array([0, 1, 0])      # wall, powder, wall
        # even over the beam in y and z, each neutron in its own strip
        y = OUTER * (2 * (rng.permutation(n) + rng.uniform(size=n)) / n - 1)
        x = np.array([np.full(n, -2 * OUTER), y, rng.uniform(-HEIGHT / 2, HEIGHT / 2, n)])
        u = np.array([1.0, 0.0, 0.0])[:, None] * np.ones(n)
        weight, seen = np.full(n, 2 * OUTER), np.zeros(3)
        for order in range(7):
            length, start = stretches(x, u)
            depth = np.cumsum(length * mu[in_layer][:, None], axis=0)
            hits = -np.expm1(-depth[-1])
            at = -np.log1p(-rng.uniform(size=n) * hits)
            where = np.minimum((at > depth).sum(axis=0), 2)
            layer = in_layer[where]
            left = depth[where, np.arange(n)] - at
            x = x + u * (start + length)[where, np.arange(n)] - u * left / mu[layer]
            weight = weight * hits * scatter[layer] / mu[layer]
            away = weight * np.exp(-(stretches(x, out)[0] * mu[in_layer][:, None]).sum(axis=0))
            if order:
                seen[2] += away.mean()
            else:
                seen[:2] = [away[layer == 1].sum() / n, away[layer == 0].sum() / n]
            c, phi = rng.uniform(-1, 1, n), rng.uniform(0, 2 * np.pi, n)
            s = np.sqrt(1 - c**2)
            u = np.array([s * np.cos(phi), s * np.sin(phi), c])
        tally.append(seen)
    return np.polyfit(lam, np.array(tally), 4)


def expected_powder(bank: int, *, level: float = 40.0, pulse: bool = False):
    """The mean counts in each bin of the four runs, every amount as it was weighed."""
    t = edges()
    middle = 0.5 * (t[1:] + t[:-1])
    lam = _wavelength(middle)
    flux, empty = _beam(t, bank, level)
    even = flux(middle) * np.diff(t)
    metal = (_V_COHERENT / _V_SCATTER * _per_bin(t, bank, flux, (3.024, BCC, 0.55), pulse)
             + (1 - _V_COHERENT / _V_SCATTER) * even)
    once = _per_bin(t, bank, flux, (PD_CELL, tuple(FCC), PD_BISO), pulse)
    powder = (_PD_COHERENT * once + _PD_INCOHERENT * even) / (_PD_COHERENT + _PD_INCOHERENT)
    full = [np.polyval(row, lam) for row in powder_in_can(bank).T]
    bare = [np.polyval(row, lam) for row in powder_in_can(bank, powder=False).T]
    log_single, ratio = rod(bank)
    thick = _V_ATOMS * _V_SCATTER * np.pi * RADIUS**2 * np.exp(np.polyval(log_single, lam))
    runs = {"sample": powder * full[0] + metal * full[1] + even * full[2],
            "can": metal * bare[1] + even * bare[2], "empty": 0.0,
            "vanadium": metal * thick + even * thick * np.polyval(ratio, lam)}
    # 14 counts for each of the rod's: about what the runs of :func:`expected` have
    return {name: EXPOSURE[name] * (14 * counts + empty) for name, counts in runs.items()}
