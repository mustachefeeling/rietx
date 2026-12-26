# Minima of a distortion fit

`Refinement.distortion_minima` returns a `DistortionMinima`: every place a child refined on its mode amplitudes ends when it is fitted from several starts.
[A child refined on its mode amplitudes](parameter-table.md#a-child-refined-on-its-mode-amplitudes) gives the amplitudes, and {eq}`est-minima-landing` the rule that joins two fits.

## The starts

χ² can have several minima in the mode amplitudes, and one fit reports the one it falls into.
They differ in the relative signs of the irrep blocks, and in which block carries the superlattice intensity.
`Refinement.distortion_minima` fits the child from several starts and lists every place they end:

<!-- api-doc: no-exec — it needs a child on its amplitudes and its pattern -->
```python
found = ref.distortion_minima(data, plan="mccusker_structural")
for m in found.minima:
    print(m.delta_bic, m.reached, [(b.irrep, b.a_tau) for b in m.blocks], m.geometry)
second = found.refinement(1)     # the second landing, a Refinement of its own
```

A fit whose amplitudes began at the generic seed says that it is one start, with the diagnostic `DISTORTION_ONE_START`.

There are four kinds of start:

| `DistortionStart.kind` | where it begins |
|---|---|
| `stated` | the amplitudes the refinement holds |
| `class` | the generic seed, with each block's sign taken from one block-sign class of the parent group |
| `release` | the stated start's landing with one block held at 0 and refitted, the block then seeded and freed; one per block |
| `uniform` | every amplitude drawn from ±0.3 Å |

Two sign patterns are one class where an operation of the parent group carries one into the other and keeps the cell the child has, so the two starts describe one structure.
The classes are counted in `DistortionMinima.n_classes`.
At most `max_class_starts` of them run (8 by default), and `n_uniform` uniform starts (16 by default); `release=False` skips the release starts, and `seed` draws the rest.
[Kerman et al. (2012, § 3.8)](https://doi.org/10.1107/S0108767311046241) searched the same amplitudes from uniform starts; they tried widths up to 2 Å on simulated LaMnO₃ and called 0.75 Å about the widest that still worked.

`rietx.crystallography.representation.distortion.amplitude_action` returns the `AmplitudeAction` of a phase on mode amplitudes: the parent group acting on its mode fields over the child cell.
Its `stabiliser` gives the operations that leave given amplitudes unchanged, the structure's own symmetry, `even` the modes with no first-order term there, and `domain_map` the group's action per irrep block, {eq}`est-domain-matrix`.

## A landing

Fits that agree on every amplitude and cell parameter within 3 combined esds are one landing.
The comparison allows for the operations of the parent group and for a lattice translation of an atom.
On weak data the esds are wide, and one landing can then hold fits with different tilts: `DistortionMinimum.start_chi2` differs between them, and the landing shows the best.
Each landing is a `DistortionMinimum`:

| field | what it is |
|---|---|
| `DistortionMinimum.starts`, `DistortionMinimum.start_chi2` | the starts that ended here, best first, and the χ² of each, not reduced |
| `DistortionMinimum.reached`, `DistortionMinimum.n_starts` | how many starts ended here, of how many that ended anywhere; it depends on the starts chosen and is not a probability |
| `DistortionMinimum.chi2`, `DistortionMinimum.delta_bic` | the best fit's χ², and N/f²·ln(χ²/χ²<sub>lowest</sub>) against the lowest landing, with f the lowest fit's esd inflation; every landing has the same parameters, so none is charged |
| `DistortionMinimum.status`, `DistortionMinimum.codes` | the best fit's status and its diagnostic codes |
| `DistortionMinimum.blocks` | its `DistortionTotal` per irrep block |
| `DistortionMinimum.amplitudes`, `DistortionMinimum.esds` | its mode amplitudes and their esds by path, in Å; `ref.set_values(m.amplitudes)` puts another refinement there |
| `DistortionMinimum.geometry` | one `DistortionPolyhedron` per coordination polyhedron |

A `DistortionPolyhedron` reads the shell that `DistortionPolyhedron.centre` has in the parent: its `DistortionPolyhedron.n` nearest atoms of the elements in `DistortionPolyhedron.ligands`, with `DistortionPolyhedron.d_min`, `DistortionPolyhedron.d_mean` and `DistortionPolyhedron.d_max` in Å.
Where the parent's shell is an octahedron or a tetrahedron (`DistortionPolyhedron.shape`), `DistortionPolyhedron.angle_variance` is Σ(θ − θ₀)²/(m − 1) in deg², over the m angles between neighbouring ligands (12 about 90°, or 6 about 109.47°; [Robinson et al. (1971)](https://doi.org/10.1126/science.172.3983.567)).
It has no esd and is compared with no limit.

## Reading the landings

The landings are ordered by χ², and the call picks none.
Two landings a few ΔBIC apart are both candidates, and the lowest is only the lowest these starts found.
What separates them comes from outside the fit: bond lengths and angles that the compound can or cannot have, a second radiation, or the structure of a related compound.
A bond length or angle you know can be stated on `Phase.restraints` before the search is run again.

## The record of the search

`DistortionMinima.starts` holds every start that ran, a `DistortionStart` with its `DistortionStart.name`, its `DistortionStart.amplitudes` or `DistortionStart.block`, its class as `DistortionStart.class_number` and `DistortionStart.signs`, and the `DistortionStart.chi2`, `DistortionStart.status` and `DistortionStart.landing` it reached.
A start whose fit raised or diverged has no landing and says why in `DistortionStart.reason`, and the others run on.
`DistortionMinima.not_run` holds a `DistortionNotRun` for each start left out: `DistortionNotRun.kind`, `DistortionNotRun.what`, how many in `DistortionNotRun.n`, and `DistortionNotRun.reason`.
`DistortionMinima.class_start` gives the amplitudes of any class, so one that was not run can be run by hand.
`DistortionMinima.class_blocks`, `DistortionMinima.class_modes` and `DistortionMinima.class_free` say which blocks a class signs, which modes they hold and which signs change from class to class; where classes are undefined `DistortionMinima.n_classes` is `None` and `DistortionMinima.class_reason` says why.
`DistortionMinima.held` lists amplitudes the plan leaves fixed.
The record also keeps what a repeat needs: `DistortionMinima.phase`, `DistortionMinima.plan`, `DistortionMinima.seed`, `DistortionMinima.n_uniform`, `DistortionMinima.max_class_starts`, `DistortionMinima.release`, `DistortionMinima.uniform_width`, `DistortionMinima.merge_sigma`, `DistortionMinima.n_effective` and `DistortionMinima.two_theta_limits`.
`DistortionMinima.cancelled` says a cancel token ended the search early.

## What it costs and where it was tested

The search runs on private copies, so the refinement, its history and its result are unchanged, and it costs a whole fit per start.
On 640 synthetic Cu Kα patterns of children of LaMnO₃ and SrZrO₃, one fit from the generic seed missed the lowest minimum any of 51 to 87 starts found in 144, and the default starts missed it in none.
It is untested on other structures and on a measured pattern.
