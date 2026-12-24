"""Known answers for a search that places bodies on special positions (WP-2342).

Five invented structures, each with an X-ray and a neutron pattern from
rietx's own forward model and one Poisson draw from a fixed seed.  Nothing here
is measured data and no data file is committed: the patterns are generated in
process, so they cannot go stale against the model they test (the
``_synthetic_crsbr.py`` precedent).  Cells, positions and shapes are round
numbers chosen here to give sensible distances; none is a published structure.

* :func:`two_fold` — a sulfuryl chloride shape on the 2-fold of ``C 1 2/c 1``
  beside Rb.  Two alignments, its oxygens up or down the axis, each with a turn.
* :func:`mirror` — a carbonate on the mirror of ``P n m a`` beside Sr.  Two
  alignments, flat in the mirror or astride it, each with a turn.  Astride is
  true, and no operation of the mirror's normaliser reaches it from flat.
* :func:`framework` — two interpenetrating nets in ``P m m m``, whose six edge
  midpoints are six fixed sites of multiplicity 1, each its own class.  Four
  hold a pyrazine and two a tetrafluoropyrazine, both N to N along the edge.
* :func:`half_occupied` — an olivine arrangement in ``P n m a``: a phosphate on
  the mirror, Fe beside it, and Na on 4a at occupancy one half.
* :func:`race` — the framework with one linker and two empty edges, against the
  inventory that has one empty.  Same body, same number of coordinates (none).

An :class:`Answer` holds the true phase and ``draw``, which returns a random
arrangement of the same contents: what a search starts from.
"""

from __future__ import annotations

import itertools
import math
import warnings
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

import rietx as rx
from rietx.crystallography import rotation
from rietx.crystallography.bodies import add_body, site_alignments
from rietx.crystallography.dispersion import resolve as resolve_dispersion
from rietx.crystallography.structure_factor import (
    compile_phase_sites,
    structure_factors_squared,
)
from rietx.model.forward import compile_model
from rietx.params.vector import ParameterTable
from rietx.schemas.pattern import PatternData
from rietx.solve.cost import SolveCost

#: one Poisson draw per pattern
SEEDS = {"xray": 2342, "neutron": 2343}
#: counts at the strongest point, over a flat 3 % background
COUNTS = 1.0e4

Shape = tuple[tuple[str, ...], np.ndarray]


@dataclass(frozen=True)
class Answer:
    """One known answer: the true phase, and random arrangements of its contents."""

    name: str
    truth: rx.Phase
    draw: Callable[[np.random.Generator], rx.Phase]


# ------------------------------------------------------------------ shapes
def _shape(species: str, xyz) -> Shape:
    xyz = np.array(xyz, dtype=np.float64)
    return tuple(species.split()), xyz - xyz.mean(axis=0)


def _bent(r: float, angle: float, axis: int, sense: float) -> list[list[float]]:
    """Two points r from the origin, ``angle`` apart, about ``sense``·z."""
    h = math.radians(angle / 2.0)
    out = []
    for s in (1.0, -1.0):
        p = [0.0, 0.0, sense * r * math.cos(h)]
        p[axis] = s * r * math.sin(h)
        out.append(p)
    return out


#: 2-fold along z, O up, Cl down
SO2CL2 = _shape("S O O Cl Cl", [[0, 0, 0], *_bent(1.42, 122.0, 0, 1.0),
                                *_bent(2.01, 100.0, 1, -1.0)])
#: in the xy plane, one C-O along x
CO3 = _shape("C O O O", [[0, 0, 0], *([1.28 * math.cos(a), 1.28 * math.sin(a), 0.0]
                                      for a in (0.0, 2 * math.pi / 3, 4 * math.pi / 3))])
_T = 1.54 / math.sqrt(3.0)
PO4 = _shape("P O O O O", [[0, 0, 0], [_T, _T, _T], [_T, -_T, -_T],
                           [-_T, _T, -_T], [-_T, -_T, _T]])


def _ring(outer: str, r: float) -> Shape:
    """A pyrazine in the xy plane, N to N along x, ``outer`` at r (Å) from C."""
    carbon = [[sx * 0.69, sy * 1.13, 0.0] for sx in (1, -1) for sy in (1, -1)]
    end = [[x + math.copysign(r / 2.0, x), y + math.copysign(r * math.sqrt(0.75), y), 0.0]
           for x, y, _ in carbon]
    return _shape(f"N N C C C C {outer} {outer} {outer} {outer}",
                  [[1.40, 0, 0], [-1.40, 0, 0], *carbon, *end])


PYRAZINE = _ring("H", 1.08)
FLUORINATED = _ring("F", 1.33)


# ------------------------------------------------------------------ building
def _phase(name: str, space_group: str, cell, atoms) -> rx.Phase:
    """``atoms``: (label, species, x, y, z, occ, biso)."""
    P = rx.Parameter
    return rx.Phase(name=name, space_group=space_group, cell=rx.Cell(**{
        k: P(value=v) for k, v in zip(("a", "b", "c", "alpha", "beta", "gamma"),
                                      cell, strict=True)}),
        atoms=[rx.Atom(label=lab, species=sp, x=P(value=float(x)), y=P(value=float(y)),
                       z=P(value=float(z)), occ=P(value=occ), biso=P(value=biso))
               for lab, sp, x, y, z, occ, biso in atoms])


def alignments(phase: rx.Phase, shape: Shape, at, seed) -> list:
    """The body's alignments at ``at``, from a rotation matrix that is one."""
    species, xyz = shape
    q = rotation.quaternion_from_matrix(np.asarray(seed, dtype=np.float64))
    return site_alignments(phase, "seed", [f"{s}{k}" for k, s in enumerate(species)],
                           species, xyz, at, orientation=np.asarray(q))


def place(phase: rx.Phase, name: str, shape: Shape, at, alignment, *,
          turn: float = 0.0, biso: float = 1.5) -> rx.Phase:
    """``phase`` with the body at ``at``, ``turn`` degrees round its free axis."""
    species, xyz = shape
    q = np.array(alignment.orientation)
    if len(alignment.turn_axes):
        q = rotation.quaternion_product(
            rotation.quaternion_from_vector(math.radians(turn) * alignment.turn_axes[0]), q)
    with warnings.catch_warnings():
        # the images it drops are the point of a special position
        warnings.simplefilter("ignore", UserWarning)
        return add_body(phase, name, [f"{name}{s}{k}" for k, s in enumerate(species)],
                        species, xyz, at, orientation=np.asarray(q), biso=biso)


# ------------------------------------------------------------------ the five
#: each true alignment before its turn, as the rotation from the shape's frame
TRUE_WAY = {
    # the shape's 2-fold is z and the site's is b: O towards -b
    "two_fold": np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]]),
    # the ion's plane is xy and the mirror is normal to b: the ion stands
    # astride the mirror with one C-O in it
    "mirror": np.eye(3),
}


def two_fold() -> Answer:
    cell = (9.6, 6.4, 8.8, 90.0, 104.0, 90.0)

    def bare(x, y, z):
        return _phase("two-fold", "C 1 2/c 1", cell, [("Rb", "Rb", x, y, z, 1.0, 1.0)])

    ways = alignments(bare(0.2, 0.1, 0.1), SO2CL2, (0.0, 0.3, 0.25),
                      TRUE_WAY["two_fold"])

    def build(rb, y, way, turn):
        return place(bare(*rb), "M", SO2CL2, (0.0, y, 0.25), ways[way], turn=turn)

    return Answer("two-fold", build((0.29, 0.21, 0.04), 0.31, 0, 35.0),
                  lambda g: build(g.random(3), g.random(), g.integers(len(ways)),
                                  g.uniform(0.0, 360.0)))


def mirror() -> Answer:
    cell = (6.1, 5.2, 8.5, 90.0, 90.0, 90.0)

    def bare(x, z):
        return _phase("mirror", "P n m a", cell, [("Sr", "Sr", x, 0.25, z, 1.0, 0.8)])

    ways = alignments(bare(0.2, 0.4), CO3, (0.4, 0.25, 0.7), TRUE_WAY["mirror"])

    def build(sr, at, way, turn):
        return place(bare(*sr), "C", CO3, (at[0], 0.25, at[1]), ways[way], turn=turn)

    return Answer("mirror", build((0.24, 0.42), (0.41, 0.74), 0, 20.0),
                  lambda g: build(g.random(2), g.random(2), g.integers(len(ways)),
                                  g.uniform(0.0, 360.0)))


#: the framework's six edge midpoints and the direction each edge runs
EDGES = (((0.5, 0.0, 0.0), 0), ((0.0, 0.5, 0.0), 1), ((0.0, 0.0, 0.5), 2),
         ((0.0, 0.5, 0.5), 0), ((0.5, 0.0, 0.5), 1), ((0.5, 0.5, 0.0), 2))
#: which linker each edge holds: A pyrazine, B tetrafluoropyrazine, - nothing
TWO_LINKERS = "ABAAAB"
RACE_TRUTH, RACE_RIVAL = "AA-A-A", {"A": 5, "-": 1}
#: which way each edge's ring faces, held in every arrangement: 0 the first
#: axis across the edge, 1 the second
PLANES = (0, 1, 0, 0, 1, 1)
_LINKERS = {"A": PYRAZINE, "B": FLUORINATED}


def _nets() -> rx.Phase:
    return _phase("framework", "P m m m", (7.3, 7.5, 7.7, 90.0, 90.0, 90.0),
                  [("Zr", "Zr", 0.0, 0.0, 0.0, 1.0, 0.6),
                   ("Mn", "Mn", 0.5, 0.5, 0.5, 1.0, 0.6)])


@lru_cache(maxsize=None)
def _faces(what: str, edge: int) -> list:
    """A linker's two ways along an edge, by the axis its ring faces.

    A ring on mmm lies along any axis and faces either other: six ways."""
    at, along = EDGES[edge]
    seed = np.roll(np.eye(3), along, axis=0)  # the ring's x onto the edge
    faces = {}
    for a in alignments(_nets(), _LINKERS[what], at, seed):
        r = np.asarray(rotation.matrix_from_quaternion(np.array(a.orientation)))
        if abs(r[along, 0]) > 0.5:
            faces[int(np.argmax(np.abs(r[:, 2])))] = a
    return [faces[k] for k in sorted(faces)]


def framework_phase(contents: Sequence[str], planes: Sequence[int] = PLANES) -> rx.Phase:
    """The two nets with ``contents`` on the edges, one letter an edge."""
    phase = _nets()
    for k, (what, (at, _), plane) in enumerate(zip(contents, EDGES, planes, strict=True)):
        if what != "-":
            phase = place(phase, f"L{k}", _LINKERS[what], at, _faces(what, k)[plane])
    return phase


def arrangements(inventory: dict[str, int]) -> list[str]:
    """Every way to put an inventory on the six edges, once each."""
    letters = "".join(k * n for k, n in inventory.items())
    return sorted({"".join(p) for p in itertools.permutations(letters)})


def _random_framework(truth: str) -> Callable[[np.random.Generator], rx.Phase]:
    def draw(g):
        while True:
            contents = "".join(g.permutation(list(truth)))
            if contents != truth:
                return framework_phase(contents, g.integers(2, size=6))
    return draw


def framework() -> Answer:
    return Answer("framework", framework_phase(TWO_LINKERS), _random_framework(TWO_LINKERS))


def race() -> Answer:
    return Answer("race", framework_phase(RACE_TRUTH), _random_framework(RACE_TRUTH))


def half_occupied_phase(fe=(0.28, 0.97), at=(0.10, 0.42), turn: float = 4.0,
                        occ: float = 0.5) -> rx.Phase:
    """The olivine arrangement; Na sits on 4a, which has no free coordinate."""
    phase = _phase("half-occupied", "P n m a", (10.3, 6.0, 4.8, 90.0, 90.0, 90.0),
                   [("Fe", "Fe", fe[0], 0.25, fe[1], 1.0, 0.6),
                    ("Na", "Na", 0.0, 0.0, 0.0, occ, 1.2)])
    # the shape's mirror with normal [0 1 -1] holds P and two O; it goes onto the
    # site's with one of them, [1 1 1], along +c, which clears every image
    n, d = np.array([0.0, -1.0, 1.0]) / math.sqrt(2.0), np.ones(3) / math.sqrt(3.0)
    seed = np.stack([np.cross(n, d), n, d])
    ways = alignments(phase, PO4, (at[0], 0.25, at[1]), seed)
    return place(phase, "T", PO4, (at[0], 0.25, at[1]), ways[0], turn=turn, biso=0.8)


def half_occupied() -> Answer:
    return Answer("half-occupied", half_occupied_phase(),
                  lambda g: half_occupied_phase(g.random(2), g.random(2),
                                                turn=g.uniform(0.0, 360.0)))


ANSWERS = {f.__name__: f for f in (two_fold, mirror, framework, half_occupied, race)}


# ------------------------------------------------------------------ the data
def instrument(probe: str) -> rx.Instrument:
    if probe == "neutron":
        return rx.Instrument.constant_wavelength_neutron(1.594, fwhm_deg=0.3)
    ins = rx.Instrument.debye_scherrer(wavelength=1.5406)
    ins.profile.w.value = 8e-3
    return ins


def pattern(truth: rx.Phase, probe: str) -> PatternData:
    """The answer's pattern, 8 to 90 degrees 2θ (neutron: to 130), with one draw."""
    tt = np.arange(8.0, 130.0, 0.05) if probe == "neutron" else np.arange(8.0, 90.0, 0.02)
    ins = instrument(probe)
    st = rx.Structure(phases=[truth])
    blank = PatternData(two_theta=list(tt), intensity=list(np.ones_like(tt)))
    table = ParameterTable(st, ins)
    y = np.asarray(compile_model(st, ins, blank, mode="rietveld")
                   .evaluate(table.decode(table.x0())))
    y = COUNTS * (y / y.max() + 0.03)
    seen = np.random.default_rng(SEEDS[probe]).poisson(y).astype(float)
    return PatternData(two_theta=list(tt), intensity=list(seen),
                       sigma=list(np.sqrt(np.maximum(seen, 1.0))))


class Scorer:
    """χ² of any arrangement of an answer's cell and group against its pattern,
    with the scale and the background free and the profile held at the truth."""

    def __init__(self, answer: Answer, probe: str):
        ins, st = instrument(probe), rx.Structure(phases=[answer.truth])
        table = ParameterTable(st, ins)
        model = compile_model(st, ins, pattern(answer.truth, probe), mode="rietveld")
        self.neutron = probe == "neutron"
        # the forward model puts f' + i f'' on an X-ray amplitude, so this does
        self.f_anom = None if self.neutron else resolve_dispersion(
            sorted({a.species for a in answer.truth.atoms}),
            ins.source.lines[0].wavelength.value, ins.source.dispersion.overrides)
        self.cost = SolveCost.from_model(model, table.decode(table.x0()))

    def f2(self, phase: rx.Phase) -> np.ndarray:
        sites = compile_phase_sites(phase, self.f_anom, neutron=self.neutron)
        a = phase.atoms
        return np.asarray(structure_factors_squared(
            self.cost.hkl, self.cost.d, sites,
            np.array([[s.x.value, s.y.value, s.z.value] for s in a]),
            np.array([s.occ.value for s in a]), np.array([s.biso.value for s in a])))

    def __call__(self, phase: rx.Phase) -> float:
        """χ² per point."""
        return self.cost.chi2(self.f2(phase))[0] / self.cost.n_points
