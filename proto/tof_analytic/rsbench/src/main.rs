// PROTOTYPE (proto/tof-analytic-20261209; first written as measurement TJ): std-only micro-benchmark, not rietx code: rietx's type-3 TOF shape (back-to-back exponentials x TCH
// pseudo-Voigt, combined-Gamma reading) and its five partials, one element at a time, the way a compiled-tier kernel
// would compute them.  Same numerics as rietx's numpy path: erfcx(|x|) = Re w(i|x|) by Weideman N=32 (coefficients
// passed in from rietx), e^z E1(z) by the A&S 5.1.11 series in the wedge and the A&S 5.1.22 continued fraction
// (modified Lentz) elsewhere -- but each element takes ONE branch and stops its fraction when IT has converged.
// usage: tjbench <dir> <threads> <reps>   (reads dir/{dt,a,b,s,g,weid}.f64, writes dir/{h,dpos,da,db,ds,dg}.out.f64)
use std::fs;
use std::time::Instant;

#[derive(Clone, Copy)]
struct C { re: f64, im: f64 }
impl C {
    fn new(re: f64, im: f64) -> C { C { re, im } }
    fn add(self, o: C) -> C { C::new(self.re + o.re, self.im + o.im) }
    fn sub(self, o: C) -> C { C::new(self.re - o.re, self.im - o.im) }
    fn mul(self, o: C) -> C { C::new(self.re * o.re - self.im * o.im, self.re * o.im + self.im * o.re) }
    fn scale(self, k: f64) -> C { C::new(self.re * k, self.im * k) }
    fn inv(self) -> C { let d = self.re * self.re + self.im * self.im; C::new(self.re / d, -self.im / d) }
    fn abs(self) -> f64 { self.re.hypot(self.im) }
    fn exp(self) -> C { let e = self.re.exp(); C::new(e * self.im.cos(), e * self.im.sin()) }
    fn ln(self) -> C { C::new(self.abs().ln(), self.im.atan2(self.re)) }
}

const EULER: f64 = 0.5772156649015328606;

fn scaled_exp1(z: C) -> C {
    let az = z.abs();
    if az + z.re <= 8.0 && az <= 60.0 {
        let mut term = z;
        let mut acc = z;
        for n in 2..=130 {
            term = term.mul(z).scale(-1.0 / n as f64);
            acc = acc.add(term.scale(1.0 / n as f64));
        }
        return z.exp().mul(C::new(-EULER, 0.0).sub(z.ln()).add(acc));
    }
    let mut dd = z.add(C::new(1.0, 0.0)).inv();
    let mut f = dd;
    let mut c: Option<C> = None;
    for n in 2..=200 {
        let a = -(((n - 1) * (n - 1)) as f64);
        let b = z.add(C::new((2 * n - 1) as f64, 0.0));
        dd = b.add(dd.scale(a));
        if dd.re == 0.0 && dd.im == 0.0 { dd = C::new(1e-300, 0.0); }
        let cc = match c { None => b, Some(cp) => b.add(cp.inv().scale(a)) };
        let cc = if cc.re == 0.0 && cc.im == 0.0 { C::new(1e-300, 0.0) } else { cc };
        c = Some(cc);
        dd = dd.inv();
        let delta = cc.mul(dd);
        f = f.mul(delta);
        if delta.sub(C::new(1.0, 0.0)).abs() < 1e-15 { break; }
    }
    f
}

struct W { l: f64, a: Vec<f64> }
const INV_SQRT_PI: f64 = 0.5641895835477563;

fn erfcx_abs(w: &W, x: f64) -> f64 {
    // w(i|x|): z = i|x| makes L - iz = L + |x| and the disc map (L - |x|)/(L + |x|) real, so this is real arithmetic
    let lm = w.l + x.abs();
    let zd = (w.l - x.abs()) / lm;
    let mut p = w.a[0] * zd + w.a[1];
    for c in &w.a[2..] { p = p * zd + c; }
    2.0 * p / (lm * lm) + INV_SQRT_PI / lm
}

const TG: [f64; 4] = [2.69269, 2.42843, 4.47163, 0.07842];
const TE: [f64; 3] = [1.36603, -0.47719, 0.11116];
const SQRT_8LN2: f64 = 2.3548200450309493;
const SQRT_2_OVER_PI: f64 = 0.7978845608028654;

// Gaussian half at std sg: (H, d_dt, d_a, d_b, d_sigma)
fn gauss(w: &W, dt: f64, a: f64, b: f64, sg: f64, derivs: bool) -> [f64; 5] {
    let sg = sg.max(1e-4);
    let s2 = sg * sg;
    let rt = sg * std::f64::consts::SQRT_2;
    let y = (a * s2 + dt) / rt;
    let z = (b * s2 - dt) / rt;
    let u = 0.5 * a * (a * s2 + 2.0 * dt);
    let v = 0.5 * b * (b * s2 - 2.0 * dt);
    let g = (-(dt * dt) / (2.0 * s2)).exp();
    let gy = g * erfcx_abs(w, y);
    let gz = g * erfcx_abs(w, z);
    let at = if y >= 0.0 { gy } else { 2.0 * u.min(0.0).exp() - gy };
    let bt = if z >= 0.0 { gz } else { 2.0 * v.min(0.0).exp() - gz };
    let n = a * b / (2.0 * (a + b));
    let h = n * (at + bt);
    if !derivs { return [h, 0.0, 0.0, 0.0, 0.0]; }
    let ab = at + bt;
    let ss2 = 2.0 * (a + b) * (a + b);
    let tail = n * sg * SQRT_2_OVER_PI * g;
    [h, n * (a * at - b * bt),
     (b * b / ss2) * ab + n * (a * s2 + dt) * at - tail,
     (a * a / ss2) * ab + n * (b * s2 - dt) * bt - tail,
     n * (a * a * sg * at + b * b * sg * bt) - 0.5 * a * b * SQRT_2_OVER_PI * g]
}

// Lorentzian half at FWHM gw: (H, d_dt, d_a, d_b, d_width)
fn lorentz(dt: f64, a: f64, b: f64, gw: f64, derivs: bool) -> [f64; 5] {
    let p = C::new(a * dt, -a * 0.5 * gw);
    let q = C::new(-b * dt, b * 0.5 * gw);
    let sp = scaled_exp1(p);
    let sq = scaled_exp1(q);
    let n = a * b / (2.0 * (a + b));
    let pi = std::f64::consts::PI;
    let h = (2.0 * n / pi) * (sp.im - sq.im);
    if !derivs { return [h, 0.0, 0.0, 0.0, 0.0]; }
    let comb = sp.sub(p.inv()).scale(a).add(sq.sub(q.inv()).scale(b));
    let diff = sp.im - sq.im;
    let ss2 = 2.0 * (a + b) * (a + b);
    [h, (2.0 * n / pi) * comb.im, -(n / pi) * comb.re,
     (2.0 / pi) * (b * b / ss2) * diff + (2.0 * n / (pi * a)) * p.mul(sp).im,
     (2.0 / pi) * (a * a / ss2) * diff - (2.0 * n / (pi * b)) * q.mul(sq).im]
}

// returns (H, dH/ddt, dH/da, dH/db, dH/dsigma, dH/dgamma)
fn pv(w: &W, dt: f64, a: f64, b: f64, s: f64, gm: f64, derivs: bool) -> [f64; 6] {
    if gm == 0.0 {
        let r = gauss(w, dt, a, b, s, derivs);
        return [r[0], r[1], r[2], r[3], r[4], 0.0];
    }
    let gg = SQRT_8LN2 * s;
    let g5 = gg.powi(5) + TG[0] * gg.powi(4) * gm + TG[1] * gg.powi(3) * gm * gm
        + TG[2] * gg * gg * gm.powi(3) + TG[3] * gg * gm.powi(4) + gm.powi(5);
    let big = g5.powf(0.2);
    let qq = gm / big;
    let eta = TE[0] * qq + TE[1] * qq * qq + TE[2] * qq * qq * qq;
    let sgam = big / SQRT_8LN2;
    let hg = gauss(w, dt, a, b, sgam, derivs);
    let l = lorentz(dt, a, b, big, derivs);
    let om = 1.0 - eta;
    let h = om * hg[0] + eta * l[0];
    if !derivs { return [h, 0.0, 0.0, 0.0, 0.0, 0.0]; }
    let den = 5.0 * big.powi(4);
    let dgg = (5.0 * gg.powi(4) + 4.0 * TG[0] * gg.powi(3) * gm + 3.0 * TG[1] * gg * gg * gm * gm
        + 2.0 * TG[2] * gg * gm.powi(3) + TG[3] * gm.powi(4)) / den;
    let dgl = (TG[0] * gg.powi(4) + 2.0 * TG[1] * gg.powi(3) * gm + 3.0 * TG[2] * gg * gg * gm * gm
        + 4.0 * TG[3] * gg * gm.powi(3) + 5.0 * gm.powi(4)) / den;
    let dgs = dgg * SQRT_8LN2;
    let deta = TE[0] + 2.0 * TE[1] * qq + 3.0 * TE[2] * qq * qq;
    let dq_s = -(gm / (big * big)) * dgs;
    let dq_g = 1.0 / big - (gm / (big * big)) * dgl;
    let lg = l[0] - hg[0];
    [h, om * hg[1] + eta * l[1], om * hg[2] + eta * l[3], om * hg[3] + eta * l[4],
     om * hg[4] * (dgs / SQRT_8LN2) + eta * l[2] * dgs + deta * dq_s * lg,
     om * hg[4] * (dgl / SQRT_8LN2) + eta * l[2] * dgl + deta * dq_g * lg]
}

fn rd(p: &str) -> Vec<f64> {
    let b = fs::read(p).expect(p);
    b.chunks_exact(8).map(|c| f64::from_le_bytes(c.try_into().unwrap())).collect()
}
fn wr(p: &str, v: &[f64]) {
    let mut b = Vec::with_capacity(v.len() * 8);
    for x in v { b.extend_from_slice(&x.to_le_bytes()); }
    fs::write(p, b).unwrap();
}

fn run(w: &W, dt: &[f64], a: &[f64], b: &[f64], s: &[f64], g: &[f64], derivs: bool, threads: usize) -> Vec<[f64; 6]> {
    let n = dt.len();
    let mut out = vec![[0.0f64; 6]; n];
    if threads <= 1 {
        for i in 0..n { out[i] = pv(w, dt[i], a[i], b[i], s[i], g[i], derivs); }
        return out;
    }
    let chunk = (n + threads - 1) / threads;
    std::thread::scope(|sc| {
        for (k, o) in out.chunks_mut(chunk).enumerate() {
            let lo = k * chunk;
            sc.spawn(move || {
                for (j, slot) in o.iter_mut().enumerate() {
                    let i = lo + j;
                    *slot = pv(w, dt[i], a[i], b[i], s[i], g[i], derivs);
                }
            });
        }
    });
    out
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let dir = &args[1];
    let threads: usize = args[2].parse().unwrap();
    let reps: usize = args[3].parse().unwrap();
    let f = |n: &str| rd(&format!("{}/{}.f64", dir, n));
    let (dt, a, b, s, g) = (f("dt"), f("a"), f("b"), f("s"), f("g"));
    let wv = f("weid");
    let w = W { l: wv[0], a: wv[1..].to_vec() };
    for &derivs in &[false, true] {
        let mut best = f64::INFINITY;
        let mut out = Vec::new();
        for _ in 0..reps {
            let t0 = Instant::now();
            out = run(&w, &dt, &a, &b, &s, &g, derivs, threads);
            best = best.min(t0.elapsed().as_secs_f64());
        }
        println!("{} n={} threads={} best_s={:.6}", if derivs { "partials" } else { "value" }, dt.len(), threads, best);
        if derivs {
            for (k, name) in ["h", "ddt", "da", "db", "ds", "dg"].iter().enumerate() {
                let v: Vec<f64> = out.iter().map(|r| r[k]).collect();
                wr(&format!("{}/{}.out.f64", dir, name), &v);
            }
        }
    }
}
