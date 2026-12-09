"""Scratch helpers around the prototype kernel (review tofan)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np

import rietx_kernels as K
from rietx.model.profiles import tof as T
from rietx.model.profiles.faddeeva import _WEIDEMAN_A, _WEIDEMAN_L
from rietx.model.profiles.pseudovoigt import _TCH_ETA, _TCH_GAMMA

WA = np.ascontiguousarray(_WEIDEMAN_A, dtype=np.float64)
WL = float(_WEIDEMAN_L)
_POOLS: dict[int, ThreadPoolExecutor] = {}


def row_params(pos, alpha, beta, sigma, gamma):
    """(R, 13) per-row block: the scalars `back_to_back_pseudovoigt_derivs` builds, in its own arithmetic."""
    sig = np.asarray(sigma, dtype=np.float64)
    gam = np.asarray(gamma, dtype=np.float64)
    big_gamma, eta, sigma_gamma = T.tof_pseudovoigt_widths(sig, gam)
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
    width = np.where(big_gamma > 0.0, big_gamma, 1.0)
    cols = [pos, alpha, beta, sigma_gamma, width, eta, dgam_dsig / T.SQRT_8LN2, dgam_dsig, deta_dq * dq_dsig,
            dgam_dgl / T.SQRT_8LN2, dgam_dgl, deta_dq * dq_dgam, gam]
    return np.ascontiguousarray(np.stack([np.broadcast_to(np.asarray(c, dtype=np.float64), sig.shape)
                                          for c in cols], axis=1))


def run(out, x, i0, i1, ptr, par, threads=1):
    n = len(i0)
    if threads <= 1 or n < 2:
        K.tof_b2b_pv(out, x, i0, i1, ptr, par, WA, WL, 0, n)
        return out
    # split on work (window points), not on rows
    cuts = np.searchsorted(ptr, np.linspace(0, ptr[-1], threads + 1)[1:-1])
    edges = [0, *[int(c) for c in cuts], n]
    pool = _POOLS.setdefault(threads, ThreadPoolExecutor(max_workers=threads))
    futs = [pool.submit(K.tof_b2b_pv, out, x, i0, i1, ptr, par, WA, WL, a, b)
            for a, b in zip(edges[:-1], edges[1:]) if b > a]
    for f in futs:
        f.result()
    return out


def rows_from_flat(dt, *arrs):
    """Window boundaries of a flat (idx, seg) gather: dt rises inside a window and drops at the next one."""
    cut = np.flatnonzero(np.diff(dt) < 0) + 1
    ptr = np.concatenate([[0], cut, [len(dt)]]).astype(np.int64)
    first = ptr[:-1]
    return ptr, [np.ascontiguousarray(a[first]) for a in arrs]
