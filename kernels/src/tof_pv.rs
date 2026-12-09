//! PROTOTYPE (proto/tof-analytic-20261209; review arm A, P2), not for merging.  The GSAS type-3
//! time-of-flight shape (back-to-back exponentials ⊗ TCH pseudo-Voigt) and
//! its five partials over a row range, transcribed from
//! `rietx/model/profiles/tof.py` at 96cd174eb: `_gauss_parts`,
//! `back_to_back_gaussian_derivs`, `scaled_exp1`, `_lorentz_derivs` and the
//! blend of `back_to_back_pseudovoigt_derivs`.
//!
//! Layout: flat (CSR) planes.  Row r is one reflection; its window is the
//! grid points `i0[r]..i1[r]` and its outputs occupy `ptr[r]..ptr[r+1]` of each
//! plane, so disjoint row ranges write disjoint memory.
//!
//! Per-row parameters `par[r]` (13 doubles), all computed by numpy from the
//! module's own functions so the kernel differences nothing:
//! pos, alpha, beta, sigma_Gamma, Gamma, eta, ks_g, ks_l, ks_e, kg_g, kg_l,
//! kg_e, gamma.
//!
//! Transcendentals: `exp`, `ln`, `sin`, `cos`, `atan2`, `hypot` from the
//! platform library (a stated bound, not the bit).  erfcx is the Weideman
//! N = 32 rational form on the imaginary axis, where it is real arithmetic.
//! e^z·E₁(z) keeps the module's wedge switch, its series (A&S 5.1.11) and its
//! modified-Lentz continued fraction (A&S 5.1.22); the one departure is that
//! the series stops per element once a term no longer changes the sum, where
//! numpy runs all 130 terms on every element.

use crate::{disjoint, err, sl, span, P};
use numpy::{PyArray2, PyArrayMethods, PyReadonlyArray1, PyReadonlyArray2, PyUntypedArrayMethods};
use pyo3::prelude::*;
use std::f64::consts::{PI, SQRT_2};

const EULER: f64 = 0.577_215_664_901_532_9;
const MIN_SIGMA: f64 = 1e-4;
const NPAR: usize = 13;
const SERIES_WEDGE: f64 = 8.0;
const SERIES_RADIUS: f64 = 60.0;
const SERIES_TERMS: usize = 130;
const LENTZ_STEPS: usize = 200;
const LENTZ_TOL: f64 = 1e-15;
const LENTZ_TINY: f64 = 1e-300;

#[derive(Clone, Copy)]
struct C {
    re: f64,
    im: f64,
}

#[inline(always)]
fn cmul(a: C, b: C) -> C {
    C { re: a.re * b.re - a.im * b.im, im: a.re * b.im + a.im * b.re }
}

/// Smith's division, the reciprocal-multiply form.
#[inline(always)]
fn cdiv(a: C, b: C) -> C {
    if b.re.abs() >= b.im.abs() {
        let rat = b.im / b.re;
        let scl = 1.0 / (b.re + b.im * rat);
        C { re: (a.re + a.im * rat) * scl, im: (a.im - a.re * rat) * scl }
    } else {
        let rat = b.re / b.im;
        let scl = 1.0 / (b.im + b.re * rat);
        C { re: (a.re * rat + a.im) * scl, im: (a.im * rat - a.re) * scl }
    }
}

/// e^z·E₁(z), `scaled_exp1`.  Returns the value and whether the series ran.
#[inline(always)]
fn scaled_exp1(z: C) -> C {
    let absz = z.re.hypot(z.im);
    if absz + z.re <= SERIES_WEDGE && absz <= SERIES_RADIUS {
        let mut term = z;
        let mut acc = z;
        for n in 2..=SERIES_TERMS {
            let rn = 1.0 / (n as f64);
            let t = cmul(C { re: -term.re, im: -term.im }, z);
            term = C { re: t.re * rn, im: t.im * rn };
            let add = C { re: term.re * rn, im: term.im * rn };
            let nr = acc.re + add.re;
            let ni = acc.im + add.im;
            let same = nr == acc.re && ni == acc.im;
            acc = C { re: nr, im: ni };
            if same && (n as f64) > absz {
                break;
            }
        }
        let e = z.re.exp();
        let ez = C { re: e * z.im.cos(), im: e * z.im.sin() };
        let inner = C { re: -EULER - absz.ln() + acc.re, im: -z.im.atan2(z.re) + acc.im };
        cmul(ez, inner)
    } else {
        let one = C { re: 1.0, im: 0.0 };
        let mut dd = cdiv(one, C { re: z.re + 1.0, im: z.im });
        let mut f = dd;
        let mut c = C { re: 0.0, im: 0.0 };
        for n in 2..=LENTZ_STEPS {
            let a = -(((n - 1) * (n - 1)) as f64);
            let b = C { re: z.re + (2 * n - 1) as f64, im: z.im };
            dd = C { re: b.re + a * dd.re, im: b.im + a * dd.im };
            if dd.re == 0.0 && dd.im == 0.0 {
                dd = C { re: LENTZ_TINY, im: 0.0 };
            }
            c = if n == 2 {
                b
            } else {
                let q = cdiv(C { re: a, im: 0.0 }, c);
                C { re: b.re + q.re, im: b.im + q.im }
            };
            if c.re == 0.0 && c.im == 0.0 {
                c = C { re: LENTZ_TINY, im: 0.0 };
            }
            dd = cdiv(one, dd);
            let delta = cmul(c, dd);
            f = cmul(f, delta);
            if (delta.re - 1.0).hypot(delta.im) < LENTZ_TOL {
                break;
            }
        }
        f
    }
}

/// erfcx(x) for x ≥ 0: Re w(ix), Weideman (1994) with the module's coefficients.
#[inline(always)]
fn erfcx_pos(x: f64, wa: &[f64], wl: f64, inv_sqrt_pi: f64) -> f64 {
    let lm = wl + x;
    let rl = 1.0 / lm;
    let zd = (wl - x) * rl;
    let mut p = wa[0] * zd + wa[1];
    for &c in &wa[2..] {
        p = p * zd + c;
    }
    (2.0 * p) * (1.0 / (lm * lm)) + inv_sqrt_pi * rl
}

#[allow(clippy::too_many_arguments)]
unsafe fn loop_rows(out: *mut f64, n_out: usize, k: usize, x: &[f64], i0: &[i64], i1: &[i64],
                    ptr: &[i64], par: &[f64], wa: &[f64], wl: f64, lo: usize, hi: usize) {
    let inv_sqrt_pi = 1.0 / PI.sqrt();
    let sqrt_2_over_pi = (2.0 / PI).sqrt();
    for r in lo..hi {
        let p = &par[r * NPAR..(r + 1) * NPAR];
        let (pos, alpha, beta, sig, gam_big, eta) = (p[0], p[1], p[2], p[3], p[4], p[5]);
        let (ks_g, ks_l, ks_e, kg_g, kg_l, kg_e, gamma) = (p[6], p[7], p[8], p[9], p[10], p[11], p[12]);
        let a = i0[r] as usize;
        let n = (i1[r] - i0[r]) as usize;
        let xs = &x[a..a + n];
        let o = ptr[r] as usize;
        // per-row constants, as numpy broadcasts them
        let sc = sig.max(MIN_SIGMA);
        let s2c = sc * sc;
        let rt = sc * SQRT_2;
        let norm = alpha * beta / (2.0 * (alpha + beta));
        let s2 = sig * sig;
        let ssum2 = 2.0 * (alpha + beta) * (alpha + beta);
        let half = 0.5 * gam_big;
        let one_m = 1.0 - eta;
        let lorentz = gamma != 0.0;
        for c in 0..n {
            let dt = xs[c] - pos;
            // --- Gaussian half (_gauss_parts)
            let y = (alpha * s2c + dt) / rt;
            let z = (beta * s2c - dt) / rt;
            let u = 0.5 * alpha * (alpha * s2c + 2.0 * dt);
            let v = 0.5 * beta * (beta * s2c - 2.0 * dt);
            let g = (-(dt * dt) / (2.0 * s2c)).exp();
            let gy = g * erfcx_pos(y.abs(), wa, wl, inv_sqrt_pi);
            let gz = g * erfcx_pos(z.abs(), wa, wl, inv_sqrt_pi);
            let at = if y >= 0.0 { gy } else { 2.0 * u.min(0.0).exp() - gy };
            let bt = if z >= 0.0 { gz } else { 2.0 * v.min(0.0).exp() - gz };
            let h_g = norm * (at + bt);
            if !lorentz {
                unsafe { *out.add(o + c) = h_g };
                continue;
            }
            // --- Lorentzian half (_lorentz_parts)
            let pz = C { re: alpha * dt, im: -(alpha * half) };
            let qz = C { re: -beta * dt, im: beta * half };
            let sp = scaled_exp1(pz);
            let sq = scaled_exp1(qz);
            let diff_im = sp.im - sq.im;
            let h_l = (2.0 * norm / PI) * diff_im;
            let h = one_m * h_g + eta * h_l;
            unsafe { *out.add(o + c) = h };
            if k == 1 {
                continue;
            }
            // --- Gaussian partials (back_to_back_gaussian_derivs)
            let ab = at + bt;
            let gauss_tail = norm * sig * sqrt_2_over_pi * g;
            let g_dt = norm * (alpha * at - beta * bt);
            let g_ds = norm * (alpha * alpha * sig * at + beta * beta * sig * bt)
                - 0.5 * alpha * beta * sqrt_2_over_pi * g;
            let g_da = (beta * beta / ssum2) * ab + norm * (alpha * s2 + dt) * at - gauss_tail;
            let g_db = (alpha * alpha / ssum2) * ab + norm * (beta * s2 - dt) * bt - gauss_tail;
            // --- Lorentzian partials (_lorentz_derivs)
            let one = C { re: 1.0, im: 0.0 };
            let ip = cdiv(one, pz);
            let iq = cdiv(one, qz);
            let dsp = C { re: sp.re - ip.re, im: sp.im - ip.im };
            let dsq = C { re: sq.re - iq.re, im: sq.im - iq.im };
            let comb = C { re: alpha * dsp.re + beta * dsq.re, im: alpha * dsp.im + beta * dsq.im };
            let l_dt = (2.0 * norm / PI) * comb.im;
            let l_dw = -(norm / PI) * comb.re;
            let l_da = (2.0 / PI) * (beta * beta / ssum2) * diff_im
                + (2.0 * norm / (PI * alpha)) * cmul(pz, sp).im;
            let l_db = (2.0 / PI) * (alpha * alpha / ssum2) * diff_im
                - (2.0 * norm / (PI * beta)) * cmul(qz, sq).im;
            // --- the blend (back_to_back_pseudovoigt_derivs)
            let lg = h_l - h_g;
            let d_dt = one_m * g_dt + eta * l_dt;
            let d_a = one_m * g_da + eta * l_da;
            let d_b = one_m * g_db + eta * l_db;
            let d_s = one_m * g_ds * ks_g + eta * l_dw * ks_l + ks_e * lg;
            let d_g = one_m * g_ds * kg_g + eta * l_dw * kg_l + kg_e * lg;
            unsafe {
                *out.add(n_out + o + c) = -d_dt;
                *out.add(2 * n_out + o + c) = d_a;
                *out.add(3 * n_out + o + c) = d_b;
                *out.add(4 * n_out + o + c) = d_s;
                *out.add(5 * n_out + o + c) = d_g;
            }
        }
    }
}

/// Ω (K = 1) or Ω and its five partials (K = 6: Ω, ∂/∂pos, ∂/∂α, ∂/∂β, ∂/∂σ,
/// ∂/∂γ) of rows `lo..hi`, into `out` (K, N) at `ptr[r]..ptr[r+1]`.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn tof_b2b_pv(
    py: Python<'_>,
    out: &Bound<'_, PyArray2<f64>>,
    x: PyReadonlyArray1<'_, f64>,
    i0: PyReadonlyArray1<'_, i64>,
    i1: PyReadonlyArray1<'_, i64>,
    ptr: PyReadonlyArray1<'_, i64>,
    par: PyReadonlyArray2<'_, f64>,
    wa: PyReadonlyArray1<'_, f64>,
    wl: f64,
    lo: usize,
    hi: usize,
) -> PyResult<()> {
    if !out.is_c_contiguous() {
        return err("out must be C-contiguous");
    }
    if unsafe { (*out.as_array_ptr()).flags } & numpy::npyffi::NPY_ARRAY_WRITEABLE == 0 {
        return err("out must be writeable");
    }
    let (k, n_out) = (out.shape()[0], out.shape()[1]);
    if k != 1 && k != 6 {
        return err(format!("out has {k} planes, 1 or 6 expected"));
    }
    let (x, i0, i1, ptr, wa) = (sl(&x)?, sl(&i0)?, sl(&i1)?, sl(&ptr)?, sl(&wa)?);
    if !par.is_c_contiguous() {
        return err("par must be C-contiguous");
    }
    let ps = par.shape();
    let nr = i0.len();
    if ps[1] != NPAR || ps[0] != nr || i1.len() != nr || ptr.len() != nr + 1 {
        return err("par, i0, i1 and ptr disagree on the row count or par is not 13 wide");
    }
    if wa.len() < 2 {
        return err("wa needs the Weideman coefficients");
    }
    if lo > hi || hi > nr {
        return err(format!("row range {lo}..{hi} outside 0..{nr}"));
    }
    if ptr[0] < 0 {
        return err("ptr starts below zero");
    }
    for r in 0..nr {
        if i0[r] < 0 || i1[r] < i0[r] || i1[r] as usize > x.len() {
            return err(format!("window {}..{} of row {r} is not inside x", i0[r], i1[r]));
        }
        if ptr[r + 1] - ptr[r] != i1[r] - i0[r] {
            return err(format!("ptr does not match the width of row {r}"));
        }
    }
    if ptr[nr] as usize > n_out {
        return err("ptr runs past the output planes");
    }
    let par = par.as_slice().map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    let p = out.data();
    let os = (p as usize, p as usize + out.len() * size_of::<f64>());
    disjoint(&[os], &[span(x), span(i0), span(i1), span(ptr), span(par), span(wa)])?;
    let o = P(p);
    py.detach(|| unsafe { loop_rows(o.get(), n_out, k, x, i0, i1, ptr, par, wa, wl, lo, hi) });
    Ok(())
}
