# Modulated phases

A phase whose satellites sit at a real modulation vector q declares `Phase.modulation`, and the components of q on its declared line refine with the cell.

A satellite set whose position refines is declared as `Phase.modulation`, a `Modulation`, beside the nuclear phase and never with `Phase.propagation_vector` on it (`MODULATION_WITH_PROPAGATION_VECTOR`).
Its type is {ref}`provisional by declaration <provisional-by-declaration>`: it is built ahead of the ruling on its stored form.

| name | what it holds |
|---|---|
| `Modulation.vectors` | one `ModulationVector`; a second is refused, `MODULATION_MORE_THAN_ONE_VECTOR` |
| `Modulation.vector` | that one vector |
| `Modulation.harmonics` | the declared set of \|m\|, both signs taken, with no default: the satellites of these orders are rows |
| `Modulation.m_max` | the largest declared \|m\| |
| `Modulation.t0` | the section's global phase, an exact fraction: required when every λ is exact (`MODULATION_T0_MISSING`), refused otherwise (`MODULATION_T0_FORBIDDEN`) |
| `ModulationVector.line` | the line, spelled with a letter per free direction, `(0,0,γ)` or `(1/2,0,γ)` |
| `ModulationVector.lambdas` | one entry per free direction: a `Parameter` for a real value that refines, or a fraction string such as `"1/2"` for an exact one; a bare number is refused |
| `ModulationVector.exact` | whether every λ is exact |
| `ModulationVector.values` | the λ values, a `Fraction` exact or a float |
| `ModulationVector.q` | q at the stored values |
| `ModulationVector.vector` | the line as a superspace `ModulationVector` |

Each real λ is a parameter of the table, named for its place in `Phase.modulation`, and every preset's cell stage frees it with the cell.
The phase's rows are those of `satellite_rows` for the declared harmonics, labelled by their order m, and a Le Bail or Pawley fit puts intensity on them.

An atom's modulation is stored on it as `Atom.waves`, each a `Wave` in T form, its argument the atom's full basic position.
`Wave.kind` is `magnetic`, `displacive` or `occupational`; `Wave.function` is `fourier` (a crenel or a sawtooth is refused, `MODULATION_WAVE_FUNCTION_NOT_BUILT`); `Wave.coeff` is its integer coefficient vector, `(m,)` with m ≥ 1; `Wave.cos` and `Wave.sin` its real coefficients; `Wave.harmonic` its \|m\|; `Wave.coefficients` both as arrays.
No structure factor reads a wave yet, so a Rietveld stage on a phase with waves is refused and a Pawley one runs.

A wave given in the S form, its argument measured from the cell origin as FullProf's Fourier description does, is stored through `rietx.schemas.modulation.wave_from_cell_origin`, and `rietx.schemas.modulation.cell_origin_coefficients` writes a stored wave back in that form; they are the only two places a phase factor e^{∓2πi m q·r} is applied.
Restating a structure against −q conjugates every wave, `rietx.schemas.modulation.minus_q`.
Under a group holding {1′|0,0,0,½}, time reversal with half a period of the internal coordinate, a magnetic wave of even order is refused by name (`MODULATION_EVEN_MOMENT_HARMONIC`): the operation sends it to minus itself, so every even order vanishes (Petříček, Fuksa & Dušek 2010, *Acta Cryst.* A66, 649, § 4.2).
