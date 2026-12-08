# check_mcif.py: a prototype magCIF consistency check

A single script that reads a commensurate magCIF with
[rietx](https://github.com/yue-here/rietx) and checks it against its own
symmetry. It is a **development version**, for use until rietx's own
validator (`validate_magnetic_phase`, yue-here/rietx#758) is in a public
release. It uses some private rietx functions, so a later release may break it.

```bash
pip install rietx    # tested with rietx 1.13.0
```

```bash
python check_mcif.py my_entry.mcif other_entry.mcif
```

Add `--json` for one machine-readable record per file. The exit status is 1
if any check fails or a file is refused, else 0.

## What it checks

1. **Reading.** Every diagnostic rietx's reader raises, or the reason it
   refuses the file. Today rietx refuses incommensurate (superspace)
   structures, some k ≠ 0 supercells, and magnetic ions with no tabulated
   form factor (5d ions, for example).
2. **The structure against its own operators.** These checks don't involve
   rietx's diffraction model:
   - each moment is unchanged by its site's stabiliser;
   - the `symmform` spans the same moment subspace as the stabiliser;
   - the operators send a moment to one moment on each image;
   - a net moment appears only where the magnetic point group allows one;
   - anti-centrings agree with the stated k;
   - the stated BNS number is the one the operators generate.
3. **P1 restatement.** No two atoms sit closer than 0.3 Å with summed
   occupancy above 1 (an orbit listed twice). |F_nuc|² and |F_mag⊥|² of the P1
   list equal an independent expansion under the nuclear and magnetic groups
   (to d = 1 Å). The predicted neutron pattern is the same from both. When
   these differ only because coordinates are printed slightly off their
   special positions, the script snaps them, compares again and reports
   "rounded coordinates" as a warning.
4. **Round trip.** rietx writes the structure as magCIF, reads it back and
   compares the two models.

A FAIL in step 2 is a property of the file. A FAIL in step 3 or 4 means the
file and rietx disagree, and that can be rietx's fault. Please report those
at https://github.com/yue-here/rietx/issues.

## Examples

Two synthetic files come with the script. `example_MnF2.mcif` is a rutile-type
antiferromagnet in P4₂'/mnm' (BNS 136.499):

```text
== example_MnF2.mcif
  PASS  read                                      2 sites, 1 with a moment; nuclear group P 42/m n m
  PASS  moment invariant under its site symmetry
  PASS  symmform matches the operators
  PASS  moment lies in its symmform
  PASS  one moment per image
  PASS  magnetic orbit = nuclear orbit
  PASS  net moment allowed by the group           net moment 0.000 muB per cell; the group allows a net moment in 0 dimension(s)
  PASS  anti-centrings agree with k               1 k, 0 anti-centring(s)
  PASS  stated BNS number = the operators'        stated 136.499, operators 136.499
  PASS  restate in P1                             6 atoms in the cell
  PASS  no overlapping atoms
  PASS  |F_nuc|^2: P1 = nuclear-group expansion   max relative difference 0.0e+00
  PASS  |F_mag|^2: P1 = magnetic-group expansion  max relative difference 0.0e+00
  PASS  predicted pattern: symmetric = P1         max relative difference 1.2e-13
  PASS  write magCIF and read it back             the model is unchanged
  -- 15 pass, 0 warn, 0 fail
```

`example_broken.mcif` is the same structure with an x component on the Mn
moment, which the site symmetry forbids. rietx's reader already refuses it:

```text
== example_broken.mcif
  FAIL  read  rietx refused: phase 'synthetic_k0' atom 0 ('Mn1'): the moment [1.0, 0.0, 4.6] μ_B is not compatible with the magnetic symmetry, which allows only [[0, 0, 1]] (crystal-axis directions) on this site. A moment outside the allowed subspace is not a starting guess to be symmetrised: it says the structure and the group disagree
  -- 0 pass, 0 warn, 1 fail
```

Many of the checks in step 2 are now enforced by the reader itself, so a file
with those faults stops at step 1 with the reason. The script adds the P1,
overlap and round-trip comparisons, and it reports the checks explicitly for
files that do read.

## Where it comes from

These are the checks we ran over the whole MAGNDATA collection
([Gallego et al. 2016](https://doi.org/10.1107/S1600576716012863);
https://cryst.ehu.es/magndata/) in October 2026, while testing rietx's reader.
The P1 comparison and the overlap check found the only real misreads, and
rietx 1.13.0 reads those files correctly. MIT licence, like rietx. Written with
Claude Code.
