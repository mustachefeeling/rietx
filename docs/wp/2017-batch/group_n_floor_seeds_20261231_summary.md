# WP-2017 group N, both `FLOOR_SEEDS` constants after #2715: 2026-12-31

Written by Claude, from `group_n_floor_seeds.py` at `d871695083` (macOS arm64, Python 3.12.13, NumPy 2.5.2, JAX 0.11.1).
Development data, except the time-of-flight bank, which is synthetic.

**Both rows stay at tier 3.** No value and no approval changes.

- `FLOOR_SEED_DEG`: the seven cpd-1a rows that followed the step now have no esd at any step, but other esds of that fit still move by up to 17 %. At /10 two mixtures also move a value by more than 0.01 esd.
- `FLOOR_SEED_UM2`: extinction's esd is steady to 1e-4 on six measured families, and to 1.1e-3 on the synthetic bank. The bar set before the runs is missed by FAP, PbSO4 neutron and the bank.

## What was run

Each constant was set to its shipped value, ten times it and a tenth of it, and every family was refitted.
A noise arm multiplies every nonzero start by 1 + 1e-12 and leaves the step alone.
The `deg^2` seed is `FLOOR_SEED_DEG` squared, so it goes by 100 when the constant goes by 10.
Every ratio is an esd over the shipped run's, and the row named is the one furthest from 1.
The last two columns compare the esd at the shipped answer with one from the JAX Jacobian, which takes no step.

**The bar, set before any run:** every esd ratio within 5e-5 of 1, and no value moved by more than the family's noise arm or 4.75e-6 esd, whichever is larger (4.75e-6 is group N's largest noise move).

**The control.** With #2715's marking switched off, cpd-1a's W esd reads 857.9 at x1, none at x10 and 7.5 at /10. The harness does see the effect it looks for.

## `FLOOR_SEED_DEG`

| Family | x10 | /10 | noise | largest value move (x10, /10, noise), esd | x1 over accurate, as built | the same, flat direction projected out |
|---|---|---|---|---|---|---|
| cpd1a | 0.829204 `phases.1.lor_size` (3 past 1 %) | 0.831732 `phases.1.lor_size` (2 past 1 %) | 0.830402 `phases.1.lor_size` (2 past 1 %) | 4.1e-07, 1.2e-06, 3.6e-07 | 1.1922 `phases.1.lor_size` | 1.000011 |
| cpd1b | 0.989077 `phases.2.lor_strain` (1 past 1 %) | 0.989615 `phases.2.lor_strain` (1 past 1 %) | 0.990138 `instrument.profile.v` | 2.3e-06, 2.4e-06, 1.7e-06 | 1.1778 `instrument.geometry.sample_displacement` | 1.1777 `instrument.geometry.sample_displacement` |
| cpd1c | 1.135387 `instrument.profile.v` (5 past 1 %) | 0.983851 `instrument.source.lines.1.weight` (2 past 1 %) | 0.985749 `instrument.source.lines.1.weight` (2 past 1 %) | 7.8e-07, 5.8e-07, 9.7e-07 | 1.0206 `instrument.source.lines.1.weight` | 1.000012 |
| cpd1d | 1.024066 `phases.0.lor_strain` (2 past 1 %) | 1.006755 `phases.0.lor_strain` | 0.874623 `phases.0.lor_strain` (3 past 1 %) | 6.0e-05, 7.9e-04, 1.1e-04 | 1.2018 `phases.1.lor_strain` | 1.0168 `phases.1.lor_strain` |
| cpd1e | 0.999992 `phases.1.lor_size` | 0.975110 `phases.1.lor_strain` (4 past 1 %) | 0.999987 `instrument.profile.v` | 6.1e-07, 2.9e-02, 2.4e-07 | 1.0258 `phases.1.lor_strain` | 0.5359 `instrument.profile.v` |
| cpd1f | 1.000014 `phases.1.lor_strain` | 0.997850 `phases.1.lor_size` | 1.000031 `instrument.profile.v` | 1.6e-06, 9.3e-07, 7.3e-07 | 1.1753 `instrument.profile.v` | 0.9708 `instrument.profile.v` |
| cpd1g | 0.999974 `instrument.profile.v` | 0.999735 `instrument.profile.v` | 0.999974 `instrument.profile.v` | 9.9e-06, 3.6e-03, 2.6e-06 | 1.2465 `phases.1.lor_strain` | 1.0623 `phases.1.lor_strain` |
| cpd1h | 1.025070 `phases.1.lor_size` (2 past 1 %) | 0.956544 `instrument.profile.v` (4 past 1 %) | 1.005974 `phases.2.lor_size` | 7.8e-03, 1.9e-02, 8.3e-06 | 1.0427 `instrument.profile.v` | 1.000019 |
| cpd1a-wheld | 0.999992 `phases.0.lor_size` | 0.999682 `phases.0.gauss_size` | 0.999992 `phases.0.lor_strain` | 1.7e-07, 5.5e-07, 4.6e-07 | 1.000011 | 1.000011 |
| fap | 1.000000 `phases.0.cell.a` | 1.000000 `phases.0.cell.a` | 1.000000 `instrument.geometry.axial_sl` | 0.0e+00, 0.0e+00, 9.2e-08 | 1.000002 | 1.000002 |
| nac | 1.000002 `instrument.profile.x` | 1.000000 `phases.0.cell.a` | 1.000000 `instrument.profile.w` | 4.9e-07, 0.0e+00, 2.6e-07 | 1.000001 | 1.000001 |
| nac-lor | 1.000002 `phases.0.lor_size` | 1.000000 `phases.0.lor_size` | 1.000000 `phases.0.lor_size` | 4.6e-07, 7.4e-09, 2.6e-07 | 1.000001 | 1.000001 |
| lab6 | 1.000000 `phases.0.cell.a` | 1.000000 `phases.0.cell.a` | 1.000000 `phases.0.cell.a` | 1.5e-08, 2.9e-08, 1.8e-07 | 0.999946 | 0.999946 |
| pbso4n | 1.000000 `instrument.profile.x` | 1.000000 `instrument.zero_shift` | 1.000000 `instrument.zero_shift` | 5.9e-09, 4.0e-08, 3.1e-08 | 1.000002 | 1.000002 |
| pbso4n-lor | 1.000000 `instrument.profile.v` | 1.000000 `instrument.profile.w` | 1.000000 `phases.0.lor_size` | 4.8e-08, 4.8e-08, 1.2e-07 | 1.000002 | 1.000002 |
| pbso4x | 1.000000 `instrument.zero_shift` | 1.000000 `instrument.profile.u` | 1.000000 `instrument.zero_shift` | 5.4e-09, 9.3e-09, 8.1e-08 | 1.000002 | 1.000002 |
| lamno3 | 1.000000 `phases.0.cell.a` | 1.000000 `phases.0.cell.a` | 1.000000 `instrument.zero_shift` | 1.0e-08, 0.0e+00, 1.5e-08 | 1.000003 | 1.000003 |
| lamno3-lor | 1.000000 `phases.0.lor_size` | 1.000000 `phases.0.lor_size` | 1.000000 `instrument.profile.w` | 2.2e-09, 1.7e-08, 1.0e-08 | 1.000003 | 1.000003 |

`cpd1a-wheld` holds W once the sample widths are free. The `-lor` families free the Lorentzian specimen widths last, with X and Y held. One of the two ends at 0 on PbSO4 neutron (`lor_strain`) and on LaMnO3 (`lor_size`), and both do on NAC.

The value columns cover the rows that have an esd. The rows without one, W and the Gaussian widths, move by at most 8.9e-4 deg² (cpd-1h, /10).
At /10 a value moves by 0.029 esd on cpd-1e and 0.019 on cpd-1h, past the 0.01 esd `tests/test_cross_backend.py` allows an answer.

**The cause.** W − δ, every `gauss_size` + δ and every `gauss_strain` − δ leave each peak width unchanged, because 1/cos²θ = 1 + tan²θ.
#2715 gives those rows no esd, but the inversion keeps the direction wherever rounding lifts its eigenvalue over the cut.
What rounding puts there leaks into V and the Lorentzian widths.
The noise arm moves cpd-1a's zincite `lor_size` esd as much as the seed does (0.830 against 0.829 and 0.832), so the seed is one way to change that rounding, not its only source.
Families without the direction do not move, and cpd-1a with W held moves by 3e-4 at most.

**What would settle it.** Taking the direction out before the inversion brings every esd on 1a, 1c and 1h within 2e-5 of the accurate one at x1 and x10, and within 1.7e-3 at /10.
On the other five the furthest esd stays off by up to 46 %, by the same amount at every seed (to 2.2e-4).
WP-2230 tried this and left it out, because on cpd-1e it exposes V's own column, which is wrong where a width stands on its floor (0.54 here, as there).
It named the repair: an accurate width column for the covariance, with the direction removed.
On 1b and 1d to 1g the accurate esd is itself unsettled: JAX and a one-sided Richardson quotient disagree there.

## `FLOOR_SEED_UM2`

| Family | x10 | /10 | noise | largest value move (x10, /10, noise), esd | x1 over accurate, as built | the same, flat direction projected out |
|---|---|---|---|---|---|---|
| lab6 | 0.999994 `phases.0.scale` | 0.999984 `phases.0.extinction` | 1.000001 `phases.0.scale` | 5.7e-08, 1.8e-08, 1.6e-07 | 0.999947 | 0.999947 |
| fap | 0.999990 `phases.0.scale` | 0.999911 `phases.0.extinction` | 1.000007 `phases.0.extinction` | 3.5e-08, 8.1e-15, 6.5e-08 | 1.000012 | 1.000012 |
| pbso4x | 0.999993 `phases.0.scale` | 0.999990 `phases.0.scale` | 0.999999 `phases.0.extinction` | 1.9e-08, 1.6e-08, 6.1e-08 | 1.000007 | 1.000007 |
| nac | 1.000000 `phases.1.atoms.Ca.biso` | 1.000000 `phases.0.cell.a` | 1.000000 `phases.1.atoms.Ca.biso` | 5.7e-08, 0.0e+00, 2.3e-07 | 1.000001 | 1.000001 |
| pbso4n | 1.000000 `instrument.zero_shift` | 0.999999 `phases.0.extinction` | 1.000000 `phases.0.extinction` | 3.6e-07, 4.0e-05, 2.3e-07 | 1.000002 | 1.000002 |
| lamno3 | 1.000000 `phases.0.extinction` | 1.000000 `phases.0.cell.a` | 1.000000 `phases.0.cell.b` | 1.4e-07, 0.0e+00, 1.1e-07 | 1.000003 | 1.000003 |
| corundum | 0.957246 `phases.0.lor_size` (2 past 1 %) | 1.000000 `phases.0.cell.a` | 0.944691 `phases.0.lor_size` (2 past 1 %) | 6.3e-06, 0.0e+00, 1.3e-07 | 1.1823 `instrument.geometry.sample_displacement` | 1.1823 `instrument.geometry.sample_displacement` |

Extinction itself, its value and its esd:

| Family | value | esd x1 | esd x10 | esd /10 | esd noise |
|---|---|---|---|---|---|
| lab6 | 0 | 0.710106 | 0.710102 | 0.710094 | 0.710106 |
| fap | 0 | 1.897173 | 1.89718 | 1.897004 | 1.897187 |
| pbso4x | 0 | 0.373066 | 0.373063 | 0.373064 | 0.373065 |
| nac | 335.141 | 71.373193 | 71.373193 | 71.373193 | 71.373193 |
| pbso4n | 9.40975 | 17.180107 | 17.180107 | 17.180094 | 17.180107 |
| lamno3 | 21.147 | 36.747326 | 36.747327 | 36.747326 | 36.747326 |
| corundum | 2.78324 | 1.907307 | 1.906304 | 1.907307 | 1.906336 |

On SRM 660c, FAP and PbSO4 X-ray extinction ends on its bound at 0, where the seed sets the step.
On the other four it ends away from 0, so the seed is not read at the answer. It acts only on the way there.
Corundum's 0.957 is `FLOOR_SEED_DEG`'s flat direction, not this constant: the noise arm gives 0.945.
Two results miss the bar without that excuse: FAP's esd at /10 (0.99991), and a PbSO4 neutron cell edge that moves 4.0e-5 esd at /10.

**The control.** A seed 1000 times larger was meant to move the esd, and it does not: 4e-6 on FAP. The control that works is a seed 10,000 times smaller, which takes extinction's esd to 0.658 of the accurate one on FAP and 0.909 on SRM 660c.
From x10 to x1e6 the esd stays within 8e-5 of the accurate one on SRM 660c, FAP and PbSO4 X-ray. So rounding sets the lower limit, and the shipped seed is near it.

The synthetic bank, where the whole model is differenced, at a fixed answer:

| Extinction | x10 | /10 | x1 over Richardson | Richardson's own error |
|---|---|---|---|---|
| 0 | 2.2e-4 | 1.1e-3 | 4.4e-4 | 8.1e-4 |
| 1 | 0 | 0 | 9e-6 | 1e-6 |

**What would settle it.** The bar above is stricter than the ones `tests/test_cross_backend.py` holds a difference column to: 1 % of an esd, and 0.01 esd on an answer.
Under those, extinction passes everywhere, by about a factor of 100 on the measured families and 9 on the bank.
Whether those are the bar for "more families agree" is the maintainer's to say. A measured time-of-flight pattern with extinction refined is the case not run.

## Not run

Joint fits, the torch backend, a measured time-of-flight pattern, and Linux.
