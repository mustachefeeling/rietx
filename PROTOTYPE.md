# PROTOTYPE: analytic Jacobian columns for time-of-flight banks (branch `proto/tof-analytic-20261209`)

**This branch is a prototype for discussion. It is not a pull request and is not meant to merge.** It holds the code
the measurements in the proposal issue ("Proposal: analytic Jacobian columns for time-of-flight banks, on the compiled
tier, for every pulse kind") came from, so each number there can be re-run and read. It is cut from `main` at
`96cd174eb` (2026-12-09). The work it supports would land through the issue's rungs (R0, R1, R1b, R2, R2b, R3), each
its own WP and PR, written fresh against `main` with tests; nothing here is that code.

Clean room: written from Von Dreele, Jorgensen & Windsor (1982), Thompson, Cox & Hastings (1987), Abramowitz & Stegun
ch. 5 and rietx's own `profiles/tof.py`. No reference implementation's source was read.

## What each piece is

| piece | what it is | rung it informs |
|---|---|---|
| `src/rietx/model/profiles/tof.py` (`_scaled_exp1_split`, +48 lines) | The numpy path of `scaled_exp1` evaluates the A&S 5.1.11 series only on the wedge elements and the A&S 5.1.22 continued fraction only on the rest. Each element sees the same operations in the same order as `main`'s `where` form, so the result is bit-identical. The traced backends keep the `where` form. The only rietx source change on the branch. | R0 |
| `proto/tof_analytic/bench_scaled_exp1.py` | R0's check: bit identity against `main`'s `where` form (copied into the script verbatim), a positive arm (routing one wedge element to the fraction must break the identity), timing. Runs on synthetic arguments with no input, or on window arrays. | R0 |
| `kernels/src/tof.rs` (`tof_b2b`) | Rust kernel, GSAS types 1 and 3: the value, or Ω with ∂/∂ΔT, α, β, σ, γ, over a row range of flat (CSR) windows, GIL released. Every expression is transcribed from the numpy line, including numpy's complex-division form. Written by review arm B. | R3 |
| `kernels/src/tof_pv.rs` (`tof_b2b_pv`) | Rust kernel, type 3 only: Ω and the five partials. The per-reflection TCH scalars are computed in numpy and passed in, and the series stops early per element. Written by review arm A, and used for the end-to-end kernel Jacobian. | R3 |
| `kernels/src/lib.rs` | registers the two kernels (+6 lines). Crate version unchanged (1.5.0). | R3 |
| `proto/tof_analytic/cases.py` | builds the single-bank models the real-data numbers ran on, from **your** local copies of the public deposits, through a spec JSON (format in its docstring). No data, structures or fitted values ship here. | all |
| `proto/tof_analytic/measure_bank.py` | where a bank fit's time goes on `main` (Ω, its halves, `phase_peaks`, \|F\|², scatter); `main`'s FD Jacobian; the **numpy bank chain** (Ω and partial planes from `profiles/tof.py`'s `*_derivs`, each column a per-reflection forward difference of `phase_peaks` contracted with the planes, as the X-ray `_peak_chain_column` does); every column against a whole-model central difference. It also writes each phase's window arrays, the input of the benches. | R1, R2 |
| `proto/tof_analytic/b_kind_chain.py` | a scratch pulse-kind object (`slots`, `value`, `value_and_partials`), a scratch `derivative_bases` for a bank, and the chain to every column, against a Richardson central difference of `CompiledTOFModel.evaluate`. Runs on a **synthetic** 90° bank (Si + rutile), cases type 1, type 3, type 3 with γ ≡ 0, type 3 with σ² ≡ 0. Needs no input. | R1, R1b, R2 |
| `proto/tof_analytic/partials_check.py` | the type-3 partials (position, α, β, σ², γ) written from VD82 and TCH87, against central differences of rietx's function on a 108-set grid, and their cost against Ω's. | R1 |
| `proto/tof_analytic/a_p1_chain.py`, `a_p2b_edges.py` | rietx's `*_derivs` against a five-point central difference; special functions against mpmath; the edges a fit reaches (σ at its floor, γ → 0⁺); the γ = 0 closed-form limit against a one-sided difference. | R1, R1b |
| `proto/tof_analytic/a_p2_kernel.py`, `tofk.py` | kernel `tof_b2b_pv` against numpy on every window point of two banks and on a grid, and against mpmath; serial and threaded timing (split on window points, not rows). | R3 |
| `proto/tof_analytic/a_p3_jacobian.py` | end to end on five POLARIS banks: `main`'s FD Jacobian, the chained Jacobian on numpy planes and on kernel planes (1 and 8 threads), column agreement. | R2, R3 |
| `proto/tof_analytic/b_bench.py`, `b_diag.py` | kernel `tof_b2b` against numpy on window arrays (bit-equal fraction, agreement by plane, timing), and where the type-3 bits leave numpy's (complex multiply and log). | R3 |
| `proto/tof_analytic/a_p4_jax.py`, `a_p4b_jax_gauss.py`, `b_jax_probe.py` | the jax Jacobian of a bank: type 3 (did not return) and the Gaussian-only positive arm (returns). | R2 (cross-backend row) |
| `proto/tof_analytic/rsbench/`, `rsbench_run.py` | the first std-only Rust micro-benchmark (no pyo3), per element, on window arrays. It uses a relaxed spelling (6.4× faithful against 10.6× relaxed on the same arrays). | R3 |

## How it was measured

- **Tree:** `main` at `96cd174eb`, run with `PYTHONPATH=src` and `rietx.__file__` printed on every run. numpy 2.5.2,
  scipy 1.18.1, Python 3.12, one Apple M4 (10 cores), macOS arm64. Every run was one at a time on that machine, with
  other work beside it at a 1-minute load of 1.6 to 15. Times are min–max ranges and noisy, and the ratios were taken
  within one run.
- **Kernels:** built with `maturin build --release` from this branch's `kernels/`, and the wheel unpacked onto
  `PYTHONPATH`. Nothing was installed into a shared environment.
- **Data, public only:** POLARIS run 122381 (Li₇Zn₀.₅SiS₆ at 448 K, four phases, five banks), the data the
  paper [doi:10.1021/acs.chemmater.2c00320](https://doi.org/10.1021/acs.chemmater.2c00320) deposited under CC BY 4.0. WISH
  bank 4 (MnNdMnSbO₆ at 200 K, one phase), Edinburgh DataShare
  [doi:10.7488/ds/1408](https://doi.org/10.7488/ds/1408), CC BY 4.0. Plus synthetic banks (`b_kind_chain.py`, the
  Si bank of `tests/test_tof_refine.py`). The real-bank models were evaluated at a converged fit's values. Those values,
  and the structure files (the paper's supporting information), are not redistributed here, so `cases.py` takes your
  own copies.
- **Reproduce R0** (needs no data):
  `PYTHONPATH=src python proto/tof_analytic/bench_scaled_exp1.py out.json`. With data:
  `PROTO_POLARIS_SPEC=spec.json PROTO_ARRAYS=arrays PYTHONPATH=src python proto/tof_analytic/measure_bank.py polaris4 m4.json`,
  then `bench_scaled_exp1.py out.json arrays/arrays_polaris4_p*.npz`.
- **The kernel benches** need the branch's wheel: `cd kernels && maturin build --release`, unpack it, and put that
  folder first on `PYTHONPATH`.

## What was measured (each row: how)

| quantity | value | how |
|---|---|---|
| FD Jacobian, five POLARIS banks summed (`main`) | 67.4 s; 104.4 s in another session | `measure_bank.py` per bank, 25 free per bank (7 cell, 4 scale, 4 profile, 10 background); `a_p3_jacobian.py` |
| Ω's share of one evaluation, type 3 / its Lorentzian half | 93–99 % / 85–94 % | `measure_bank.py` breakdown, five POLARIS banks |
| Partials' cost against Ω alone (numpy) | 1.04–1.12× | `partials_check.py`, POLARIS banks 2 and 4, WISH bank 4 |
| Chained Jacobian on numpy planes, five banks | 4.54 s (14.8×); 7.05–7.34 s (14.2–14.8×) in the 104 s session | `measure_bank.py`; `a_p3_jacobian.py` |
| Chained, kernel planes, five banks, 1 / 8 threads | 0.96–1.02 s / 0.35–0.36 s | `a_p3_jacobian.py` with `tof_b2b_pv` |
| Column error against a central difference: FD / chained (cell) | 3e-5–5e-4 / 3e-7–4e-6 | `measure_bank.py`; `b_kind_chain.py` |
| Type-3 kernel against numpy, POLARIS bank 4 largest phase, 1 / 8 threads | 6.4–6.6× / 33× | `b_bench.py` (faithful spelling) |
| Type-1 kernel against numpy, WISH bank 4, 1 / 8 threads | 0.8–0.9× / 3.7–4.1×, bit-identical | `b_bench.py` |
| Type-3 kernel agreement with numpy (of the plane's maximum); bit-equal fraction of Ω | ≤ 1.6e-13; 32–38 % | `a_p2_kernel.py`, `b_bench.py` |
| R0: `scaled_exp1` alone / `evaluate` / FD Jacobian (bank 1) | 2.4–3.6× / 2.5–2.8× / 2.5×, all bit-identical | `bench_scaled_exp1.py`; an `evaluate` and FD-Jacobian comparison with the change on and off |
| Padding cost of the X-ray `BatchLayout` (R·w_max / Σ width) | 1.00–1.50× | five POLARIS banks and WISH bank 4 |
| γ = 0 closed-form partial against a one-sided difference | 4.2e-10–2.3e-9; ≤ 2e-8 | `a_p2b_edges.py`; `b_kind_chain.py` |
| jax Jacobian of a type-3 bank | did not return (stopped at 4 min 20 s and at 8 min) | `a_p4_jax.py`, `b_jax_probe.py`; the type-1 arm returns (`a_p4b_jax_gauss.py`) |

The kernel speed-ups were measured against `main`'s numpy, before R0. With R0 on, numpy's type-3 Ω is about 2.5× faster,
and the kernels' margin over it shrinks by about that much.

## What it is not

- **Not tested code.** There are no unit tests. The scripts are the measurements, kept as they ran, with only their paths
  made relative. Script names say which review arm wrote them (`a_`, `b_`) or that they come from the first measurement.
- **Not the design.** The flat (CSR) layout here departs from the padded `BatchLayout` the issue recommends. The slots
  are positional, σ (not σ²) is the Gaussian argument, and there is no σ² face. Two kernels are kept side by side because
  two independent transcriptions agreed. R3 would keep one, under the bar Yue sets.
- **Not on CI.** The new kernels are not in `compiled.KERNEL_NAMES`, nothing calls them from rietx, and `KERNEL_FLOOR`
  is unchanged. R0 is the only change rietx itself would run, and its bit identity was measured on darwin/arm64 only.
  Linux x86-64 is owed (it would be CI's job in R0's PR).
- **Not timed end to end in a fit.** Per-iteration gains are arithmetic from per-Jacobian times. Whether exact columns
  change the iteration count of a joint POLARIS fit is unmeasured.
