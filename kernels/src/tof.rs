//! PROTOTYPE (proto/tof-analytic-20261209; review arm B, P2), not for merging.  The time-of-flight back-to-back profile, GSAS type 1
//! (⊗ Gaussian) and type 3 (⊗ TCH pseudo-Voigt, combined-Γ reading), value and partials, over a range of
//! reflection rows whose windows are laid out flat (CSR offsets), releasing the GIL.
//!
//! Every expression transcribes the numpy line in `rietx/model/profiles/tof.py` (and `faddeeva.py`,
//! `pseudovoigt.tch_gamma_eta`) operation for operation and association for association, **including what numpy
//! does to a complex expression**: a real scalar is promoted to `(r, 0)` and multiplied as a complex number, and a
//! complex quotient is numpy's Smith-style loop (`rat = in2i/in2r; scl = 1/(in2r + in2i*rat); …`), so a division
//! by a real `n` is a multiplication by `1/n`.  `x**2` is numpy's `square` (x*x); any other power is libm `pow`.
//! The transcendentals are the platform libm's (`exp`, `cos`, `sin`, `ln`, `atan2`, `hypot`, `pow`) where numpy
//! may use its own SIMD routines or the platform's complex functions: that is the stated bound, measured.
//!
//! Per element, each `scaled_exp1` argument takes one branch and its continued fraction stops when its own
//! convergence test passes — numpy runs every element through both branches and the fraction until all have
//! converged, but an element's value is frozen at its own convergence there too, so the arithmetic per element is
//! the same sequence.

use crate::{err, per_row, sl, P};
use numpy::{PyArray1, PyArrayMethods, PyReadonlyArray1, PyUntypedArrayMethods};
use pyo3::prelude::*;
use std::f64::consts::PI;

const SQRT2: f64 = std::f64::consts::SQRT_2;
const EULER: f64 = 0.5772156649015328606;
const MIN_SIGMA_US: f64 = 1e-4;
const SERIES_WEDGE: f64 = 8.0;
const SERIES_RADIUS: f64 = 60.0;
const SERIES_TERMS: usize = 130;
const LENTZ_STEPS: usize = 200;
const LENTZ_TOL: f64 = 1e-15;
const LENTZ_TINY: f64 = 1e-300;
const TCH_G: [f64; 4] = [2.69269, 2.42843, 4.47163, 0.07842];
const TCH_E: [f64; 3] = [1.36603, -0.47719, 0.11116];

#[derive(Clone, Copy)]
struct C {
    re: f64,
    im: f64,
}

#[inline(always)]
fn c(re: f64, im: f64) -> C {
    C { re, im }
}

/// numpy complex multiply: (ac − bd, ad + bc)
#[inline(always)]
fn mul(a: C, b: C) -> C {
    c(a.re * b.re - a.im * b.im, a.re * b.im + a.im * b.re)
}

/// numpy complex divide (Smith's form, as numpy's loop writes it)
#[inline(always)]
fn div(a: C, b: C) -> C {
    let (in2r_abs, in2i_abs) = (b.re.abs(), b.im.abs());
    if in2r_abs >= in2i_abs {
        let rat = b.im / b.re;
        let scl = 1.0 / (b.re + b.im * rat);
        c((a.re + a.im * rat) * scl, (a.im - a.re * rat) * scl)
    } else {
        let rat = b.re / b.im;
        let scl = 1.0 / (b.im + b.re * rat);
        c((a.re * rat + a.im) * scl, (a.im * rat - a.re) * scl)
    }
}

#[inline(always)]
fn cabs(a: C) -> f64 {
    a.re.hypot(a.im)
}

#[inline(always)]
fn cexp(a: C) -> C {
    let e = a.re.exp();
    c(e * a.im.cos(), e * a.im.sin())
}

#[inline(always)]
fn clog(a: C) -> C {
    c(cabs(a).ln(), a.im.atan2(a.re))
}

/// e^z E₁(z), `profiles.tof.scaled_exp1` for one element.
fn scaled_exp1(z: C) -> C {
    let absz = cabs(z);
    if absz + z.re <= SERIES_WEDGE && absz <= SERIES_RADIUS {
        let mut term = z;
        let mut acc = z;
        for n in 2..=SERIES_TERMS {
            let nn = c(n as f64, 0.0);
            term = div(mul(c(-term.re, -term.im), z), nn);
            let t = div(term, nn);
            acc = c(acc.re + t.re, acc.im + t.im);
        }
        let lg = clog(z);
        let inner = c(-EULER - lg.re, 0.0 - lg.im);
        let inner = c(inner.re + acc.re, inner.im + acc.im);
        return mul(cexp(z), inner);
    }
    // continued fraction, modified Lentz from f₁ = D₁ = 1/b₁
    let one = c(1.0, 0.0);
    let mut dd = div(one, c(z.re + 1.0, z.im + 0.0));
    let mut f = dd;
    let mut cc: Option<C> = None;
    for n in 2..=LENTZ_STEPS {
        let a = -(((n - 1) * (n - 1)) as f64);
        let b = c(z.re + (2 * n - 1) as f64, z.im + 0.0);
        let adr = mul(c(a, 0.0), dd);
        dd = c(b.re + adr.re, b.im + adr.im);
        if dd.re == 0.0 && dd.im == 0.0 {
            dd = c(LENTZ_TINY, 0.0);
        }
        let mut cn = match cc {
            None => b,
            Some(prev) => {
                let q = div(c(a, 0.0), prev);
                c(b.re + q.re, b.im + q.im)
            }
        };
        if cn.re == 0.0 && cn.im == 0.0 {
            cn = c(LENTZ_TINY, 0.0);
        }
        cc = Some(cn);
        dd = div(one, dd);
        let delta = mul(cn, dd);
        f = mul(f, delta);
        if cabs(c(delta.re - 1.0, delta.im - 0.0)) < LENTZ_TOL {
            break;
        }
    }
    f
}

/// erfcx(|x|) = Re w(i|x|), Weideman N = 32, as numpy computes it on a purely imaginary argument.
#[inline(always)]
fn erfcx_abs(x: f64, wl: f64, wa: &[f64], inv_sqrt_pi: f64) -> f64 {
    let ax = x.abs();
    let lm = c(wl + ax, 0.0 - 0.0);
    let num = c(wl + (-ax), 0.0 + 0.0);
    let zd = div(num, lm);
    let mut p = c(wa[0], 0.0);
    p = mul(p, zd);
    p = c(p.re + wa[1], p.im + 0.0);
    for &k in &wa[2..] {
        p = mul(p, zd);
        p = c(p.re + k, p.im + 0.0);
    }
    let two_p = mul(c(2.0, 0.0), p);
    let t1 = div(two_p, mul(lm, lm));
    let t2 = div(c(inv_sqrt_pi, 0.0), lm);
    t1.re + t2.re
}

struct Gauss {
    norm: f64,
    a: f64,
    b: f64,
    g: f64,
}

#[inline(always)]
fn gauss_parts(dt: f64, al: f64, be: f64, sigma: f64, wl: f64, wa: &[f64], isp: f64) -> Gauss {
    let s = sigma.max(MIN_SIGMA_US);
    let s2 = s * s;
    let rt = s * SQRT2;
    let y = (al * s2 + dt) / rt;
    let z = (be * s2 - dt) / rt;
    let u = 0.5 * al * (al * s2 + 2.0 * dt);
    let v = 0.5 * be * (be * s2 - 2.0 * dt);
    let g = (-(dt * dt) / (2.0 * s2)).exp();
    let gy = g * erfcx_abs(y, wl, wa, isp);
    let gz = g * erfcx_abs(z, wl, wa, isp);
    let a = if y >= 0.0 { gy } else { 2.0 * u.min(0.0).exp() - gy };
    let b = if z >= 0.0 { gz } else { 2.0 * v.min(0.0).exp() - gz };
    let norm = al * be / (2.0 * (al + be));
    Gauss { norm, a, b, g }
}

/// (h, d_dt, d_α, d_β, d_σ) of back_to_back_gaussian_derivs; `sigma` unfloored, as the numpy function takes it
#[inline(always)]
fn gauss_derivs(dt: f64, al: f64, be: f64, sigma: f64, wl: f64, wa: &[f64], isp: f64) -> [f64; 5] {
    let gp = gauss_parts(dt, al, be, sigma, wl, wa, isp);
    let (norm, a, b, g) = (gp.norm, gp.a, gp.b, gp.g);
    let h = norm * (a + b);
    let s2 = sigma * sigma;
    let ab = a + b;
    let ssum2 = 2.0 * (al + be) * (al + be);
    let c0 = (2.0 / PI).sqrt();
    let gauss_tail = norm * sigma * c0 * g;
    let d_dt = norm * (al * a - be * b);
    let d_sigma = norm * (al * al * sigma * a + be * be * sigma * b) - 0.5 * al * be * c0 * g;
    let d_alpha = (be * be / ssum2) * ab + norm * (al * s2 + dt) * a - gauss_tail;
    let d_beta = (al * al / ssum2) * ab + norm * (be * s2 - dt) * b - gauss_tail;
    [h, d_dt, d_alpha, d_beta, d_sigma]
}

struct Lor {
    norm: f64,
    p: C,
    q: C,
    sp: C,
    sq: C,
}

#[inline(always)]
fn lorentz_parts(dt: f64, al: f64, be: f64, width: f64) -> Lor {
    let half = 0.5 * width;
    let p = c(al * dt - 0.0, 0.0 - al * half);
    let q = c(-be * dt + 0.0, 0.0 + be * half);
    let norm = al * be / (2.0 * (al + be));
    Lor { norm, p, q, sp: scaled_exp1(p), sq: scaled_exp1(q) }
}

#[inline(always)]
fn lorentz_value(l: &Lor) -> f64 {
    (2.0 * l.norm / PI) * (l.sp.im - l.sq.im)
}

#[inline(always)]
fn lorentz_derivs(dt: f64, al: f64, be: f64, width: f64) -> [f64; 5] {
    let l = lorentz_parts(dt, al, be, width);
    let h = lorentz_value(&l);
    let one = c(1.0, 0.0);
    let ip = div(one, l.p);
    let iq = div(one, l.q);
    let dsp = c(l.sp.re - ip.re, l.sp.im - ip.im);
    let dsq = c(l.sq.re - iq.re, l.sq.im - iq.im);
    let ca = mul(c(al, 0.0), dsp);
    let cb = mul(c(be, 0.0), dsq);
    let comb = c(ca.re + cb.re, ca.im + cb.im);
    let diff_im = l.sp.im - l.sq.im;
    let ssum2 = 2.0 * (al + be) * (al + be);
    let d_dt = (2.0 * l.norm / PI) * comb.im;
    let d_width = -(l.norm / PI) * comb.re;
    let d_alpha = (2.0 / PI) * (be * be / ssum2) * diff_im + (2.0 * l.norm / (PI * al)) * mul(l.p, l.sp).im;
    let d_beta = (2.0 / PI) * (al * al / ssum2) * diff_im - (2.0 * l.norm / (PI * be)) * mul(l.q, l.sq).im;
    [h, d_dt, d_alpha, d_beta, d_width]
}

/// (Γ, η, σ_Γ) of tof_pseudovoigt_widths, once per row
#[inline(always)]
fn widths(sig: f64, gam: f64, s8: f64) -> (f64, f64, f64) {
    let gg = s8 * sig;
    let gl = gam;
    let [c1, c2, c3, c4] = TCH_G;
    let gamma5 = gg.powf(5.0) + c1 * gg.powf(4.0) * gl + c2 * gg.powf(3.0) * (gl * gl)
        + c3 * (gg * gg) * gl.powf(3.0) + c4 * gg * gl.powf(4.0) + gl.powf(5.0);
    let big = gamma5.powf(0.2);
    let q = if big > 0.0 { gl / big } else { 0.0 };
    let [e1, e2, e3] = TCH_E;
    let eta = e1 * q + e2 * (q * q) + e3 * q.powf(3.0);
    if gam == 0.0 { (gg, 0.0, sig) } else { (big, eta, big / s8) }
}

/// One row's per-row constants for the type-3 partials (the TCH chain), as the numpy function computes them.
struct PvRow {
    big: f64,
    eta: f64,
    sg: f64,
    dgam_dsig: f64,
    dgam_dgl: f64,
    deta_dq: f64,
    dq_dsig: f64,
    dq_dgam: f64,
}

#[inline(always)]
fn pv_row(sig: f64, gam: f64, s8: f64) -> PvRow {
    let (big, eta, sg) = widths(sig, gam, s8);
    let [c1, c2, c3, c4] = TCH_G;
    let [e1, e2, e3] = TCH_E;
    let gg = s8 * sig;
    let den = 5.0 * big.powf(4.0);
    let dgam_dgg = (5.0 * gg.powf(4.0) + 4.0 * c1 * gg.powf(3.0) * gam + 3.0 * c2 * (gg * gg) * (gam * gam)
        + 2.0 * c3 * gg * gam.powf(3.0) + c4 * gam.powf(4.0)) / den;
    let dgam_dgl = (c1 * gg.powf(4.0) + 2.0 * c2 * gg.powf(3.0) * gam + 3.0 * c3 * (gg * gg) * (gam * gam)
        + 4.0 * c4 * gg * gam.powf(3.0) + 5.0 * gam.powf(4.0)) / den;
    let dgam_dsig = dgam_dgg * s8;
    let q = gam / big;
    let deta_dq = e1 + 2.0 * e2 * q + 3.0 * e3 * q * q;
    let dq_dsig = -(gam / (big * big)) * dgam_dsig;
    let dq_dgam = 1.0 / big - (gam / (big * big)) * dgam_dgl;
    PvRow { big, eta, sg, dgam_dsig, dgam_dgl, deta_dq, dq_dsig, dq_dgam }
}

#[allow(clippy::too_many_arguments)]
unsafe fn tof_loop(out: [P<f64>; 6], want: i64, kind: i64, x: &[f64], off: &[i64], rows: &[i64], pos: &[f64],
                   al: &[f64], be: &[f64], sg: &[f64], gm: &[f64], wl: f64, wa: &[f64], isp: f64, s8: f64,
                   lo: usize, hi: usize) {
    for r in lo..hi {
        let j = rows[r] as usize;
        let (a0, b0, p0) = (off[j] as usize, off[j + 1] as usize, pos[j]);
        let (a, b, s, g) = (al[j], be[j], sg[j], gm[j]);
        if kind == 0 || (want == 0 && g == 0.0) {
            // type 1, or a type-3 row whose γ is zero: the Gaussian shape, selected
            for e in a0..b0 {
                let dt = x[e] - p0;
                if want == 0 {
                    let gp = gauss_parts(dt, a, b, s, wl, wa, isp);
                    unsafe { *out[0].get().add(e) = gp.norm * (gp.a + gp.b) };
                } else {
                    let d = gauss_derivs(dt, a, b, s, wl, wa, isp);
                    for k in 0..5 {
                        unsafe { *out[k].get().add(e) = d[k] };
                    }
                }
            }
            continue;
        }
        if want == 0 {
            let (big, eta, sgam) = widths(s, g, s8);
            let width = if big > 0.0 { big } else { 1.0 };
            for e in a0..b0 {
                let dt = x[e] - p0;
                let gp = gauss_parts(dt, a, b, sgam, wl, wa, isp);
                let h_g = gp.norm * (gp.a + gp.b);
                let h_l = lorentz_value(&lorentz_parts(dt, a, b, width));
                unsafe { *out[0].get().add(e) = (1.0 - eta) * h_g + eta * h_l };
            }
            continue;
        }
        let pr = pv_row(s, g, s8);
        let one_m = 1.0 - pr.eta;
        for e in a0..b0 {
            let dt = x[e] - p0;
            let gd = gauss_derivs(dt, a, b, pr.sg, wl, wa, isp);
            let ld = lorentz_derivs(dt, a, b, pr.big);
            let lg = ld[0] - gd[0];
            let vals = [
                one_m * gd[0] + pr.eta * ld[0],
                one_m * gd[1] + pr.eta * ld[1],
                one_m * gd[2] + pr.eta * ld[2],
                one_m * gd[3] + pr.eta * ld[3],
                one_m * gd[4] * (pr.dgam_dsig / s8) + pr.eta * ld[4] * pr.dgam_dsig + pr.deta_dq * pr.dq_dsig * lg,
                one_m * gd[4] * (pr.dgam_dgl / s8) + pr.eta * ld[4] * pr.dgam_dgl + pr.deta_dq * pr.dq_dgam * lg,
            ];
            for k in 0..6 {
                unsafe { *out[k].get().add(e) = vals[k] };
            }
        }
    }
}

fn out1(name: &str, a: &Bound<'_, PyArray1<f64>>, n: usize) -> PyResult<P<f64>> {
    if !a.is_c_contiguous() || a.len() != n {
        return err(format!("{name} must be C-contiguous with {n} entries"));
    }
    Ok(P(a.data()))
}

/// `want` 0: the forward Ω into `o0` (the others unread); 1: Ω and ∂/∂dt, ∂/∂α, ∂/∂β, ∂/∂σ (and ∂/∂γ on type 3)
/// into `o0..o5`.  `kind` 0 = type 1, 1 = type 3.  Rows `rows[lo..hi]`; row j's window is `x[off[j]..off[j+1]]`.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub fn tof_b2b(py: Python<'_>, o0: &Bound<'_, PyArray1<f64>>, o1: &Bound<'_, PyArray1<f64>>,
               o2: &Bound<'_, PyArray1<f64>>, o3: &Bound<'_, PyArray1<f64>>, o4: &Bound<'_, PyArray1<f64>>,
               o5: &Bound<'_, PyArray1<f64>>, want: i64, kind: i64, x: PyReadonlyArray1<'_, f64>,
               off: PyReadonlyArray1<'_, i64>, rows: PyReadonlyArray1<'_, i64>, pos: PyReadonlyArray1<'_, f64>,
               alpha: PyReadonlyArray1<'_, f64>, beta: PyReadonlyArray1<'_, f64>,
               sigma: PyReadonlyArray1<'_, f64>, gamma: PyReadonlyArray1<'_, f64>,
               weideman_l: f64, weideman_a: PyReadonlyArray1<'_, f64>, inv_sqrt_pi: f64, sqrt_8ln2: f64,
               lo: usize, hi: usize) -> PyResult<()> {
    let (x, off, rows, pos) = (sl(&x)?, sl(&off)?, sl(&rows)?, sl(&pos)?);
    let (al, be, sg, gm, wa) = (sl(&alpha)?, sl(&beta)?, sl(&sigma)?, sl(&gamma)?, sl(&weideman_a)?);
    let n = pos.len();
    per_row(n, "pos", &[("alpha", al.len()), ("beta", be.len()), ("sigma", sg.len()), ("gamma", gm.len()),
                        ("off - 1", off.len().saturating_sub(1))])?;
    if lo > hi || hi > rows.len() || wa.len() < 2 || !(0..=1).contains(&want) || !(0..=1).contains(&kind) {
        return err("bad row range, Weideman coefficients, want or kind");
    }
    let nx = x.len();
    for w in off.windows(2) {
        if w[0] < 0 || w[1] < w[0] || w[1] as usize > nx {
            return err("offsets must be non-decreasing inside x");
        }
    }
    for &j in &rows[lo..hi] {
        if j < 0 || j as usize >= n {
            return err(format!("row {j} outside 0..{n}"));
        }
    }
    let outs = [out1("o0", o0, nx)?, out1("o1", o1, if want == 1 { nx } else { o1.len() })?,
                out1("o2", o2, if want == 1 { nx } else { o2.len() })?,
                out1("o3", o3, if want == 1 { nx } else { o3.len() })?,
                out1("o4", o4, if want == 1 { nx } else { o4.len() })?,
                out1("o5", o5, if want == 1 && kind == 1 { nx } else { o5.len() })?];
    py.detach(|| unsafe {
        tof_loop(outs, want, kind, x, off, rows, pos, al, be, sg, gm, weideman_l, wa, inv_sqrt_pi, sqrt_8ln2, lo, hi)
    });
    Ok(())
}
