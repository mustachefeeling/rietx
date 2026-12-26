"""Every place a distortion fit ends, from several starts (WP-1419).

A child refined on its mode amplitudes has a χ² with several minima, and one
start reports whichever it falls into: at the parent the pattern is even in the
amplitudes of every mode that lowers the symmetry, so the seed's relative signs
choose the valley.  :func:`distortion_minima` fits one model from several
starts, on private copies, and lists where they ended.  It picks none.

**The starts.**  Four kinds, each its own reason:

* *as stated*: the amplitudes the refinement holds;
* *class*: the generic seed with each block's sign taken from one
  representative of every block-sign class of the parent group **in the cell as
  it stands** (:func:`held_cell_map`).  Two members of a class are domains of
  one structure and give one pattern (Perez-Mato, Orobengoa & Aroyo 2010, *Acta
  Cryst.* A**66**, 558, § 7), so one start each is enough;
* *release*: one block held at 0 from the stated start's landing, the rest
  refitted, then the block seeded and freed
  (:func:`~rietx.report.distortion.distortion_block_tests`' own restart);
* *uniform*: every amplitude drawn from ±:data:`DISTORTION_UNIFORM_WIDTH`
  (multistart from random points: Rinnooy Kan & Timmer 1987, *Math. Program.*
  **39**, 27).

**One landing** is the fits that agree within :data:`DISTORTION_MERGE_SIGMA`
combined esds on every amplitude and every cell parameter, modulo the parent
operations that carry the whole model (:func:`carried_operations`) with the cell
carried, and modulo a lattice translation of an atom
(:func:`~rietx.crystallography.representation.distortion.fitted_reading`).
"""

from __future__ import annotations

import itertools
import math
import numbers
from dataclasses import dataclass, field

import gemmi
import numpy as np

from ..crystallography.representation import distortion as _dist
from ..optimize import lapack
from ..schemas.common import Diagnostic
from ..schemas.plan import PlanSpec
from .distortion import _AMP, _amplitudes, _restart, _test_one, distortion_blocks
from .schemas import (
    DistortionMinima,
    DistortionMinimum,
    DistortionNotRun,
    DistortionPolyhedron,
    DistortionStart,
)

#: Half-width (Å) of the uniform starts, per amplitude.  Measured on synthetic
#: Cu Kα patterns of three tilted perovskite children (LaMnO₃ in Pnma and
#: restated in P2₁/m, SrZrO₃ in Pnma) and one child with a single minimum, 640
#: patterns: 16 such starts beside the stated, release and at most 8 class
#: starts reached the lowest landing any of 51 to 87 starts found in all 640,
#: and missed another within ΔBIC 6 of it in 4.  Untested beyond them.  Kerman et
#: al. (2012), *Acta Cryst.* A**68**, 222, § 3.8, drew the same amplitudes
#: uniformly on simulated LaMnO₃: 0.1 Å sufficed there, 0.75 Å was about the
#: widest that did, and too narrow a draw may not leave a local minimum.
#: *(Chosen: WP-1419, 2026-12-25 — the width those searches ran at.)*
DISTORTION_UNIFORM_WIDTH = 0.3
#: Two fits are one landing where every amplitude and cell parameter agrees
#: within this many combined esds, √(σ₁² + σ₂²): 3σ, as the moment search
#: merges its moduli (``strategy.magnetic.SOLVE_MINIMUM_MODULUS_SIGMA``).
#: *(Chosen: WP-1419, 2026-12-25 — the moment search's own rule.)*
DISTORTION_MERGE_SIGMA = 3.0
#: Å or degrees.  What two values of one parameter may differ by where no esd
#: separates them (a held parameter, or one the data cannot see): round-off of
#: a stored value, so such a parameter must be equal to merge.
_EQUAL = 1e-6
#: relative tolerance for "this metric has the child group's symmetry"
_METRIC_RTOL = 1e-6
_CELL = ("a", "b", "c", "alpha", "beta", "gamma")


# --------------------------------------------------------------------------
# the block-sign classes in the cell as it stands
# --------------------------------------------------------------------------
def _keeps_every_metric(rotations, child_rotations) -> list[bool]:
    """Per rotation: whether it keeps **every** cell the child's group allows.

    The metrics a group H allows are spanned by Σ_h hᵀ·E·h over the six
    symmetric unit matrices E, integer matrices since every h is one; R keeps
    them all when Rᵀ·S·R = S for each.  Exact: no refined cell is read, so no
    tolerance decides, and a cell that happens to be metrically higher than its
    system gains no operation.
    """
    child = np.rint(np.asarray(child_rotations)).astype(np.int64)
    sums = []
    for i, j in itertools.combinations_with_replacement(range(3), 2):
        unit = np.zeros((3, 3), dtype=np.int64)
        unit[i, j] = unit[j, i] = 1
        sums.append(sum(h.T @ unit @ h for h in child))
    out = []
    for r in rotations:
        r = np.rint(np.asarray(r)).astype(np.int64)
        out.append(all(np.array_equal(r.T @ s @ r, s) for s in sums))
    return out


@dataclass(frozen=True)
class _Reach:
    """What one plan moves of a phase's amplitudes, read off the parameter table.

    The amplitudes are A = ``matrix``·a + ``const``, a the free columns that
    reach them: the ``started`` amplitudes first, in order, then any other
    column (a named variable an amplitude is tied to) at its value ``extra``.
    """

    started: list[int]
    matrix: np.ndarray
    const: np.ndarray
    extra: np.ndarray

    def whole(self, start) -> np.ndarray:
        """Every amplitude, Å, with the started ones put at ``start``: ties followed."""
        return self.matrix @ np.concatenate([np.asarray(start, dtype=np.float64), self.extra]) \
            + self.const


def _held_reach(phase, started) -> _Reach:
    """:class:`_Reach` with no tie: the amplitudes not in ``started`` stay where they are."""
    const = _amplitudes(phase)
    const[started] = 0.0
    return _Reach(list(started), np.eye(len(const))[:, started], const, np.zeros(0))


def _table_reach(table, phase, ip: int, started: list[int]) -> _Reach:
    """:class:`_Reach` of ``table``, whose free rows are the plan's."""
    rows = [table._paths[_AMP.format(ip, i)] for i in range(len(phase.distortion_modes.modes))]
    block, const = table.constraint_block()
    dense = np.asarray(block[rows].todense(), dtype=np.float64)
    free = table.free_paths
    own = [free.index(_AMP.format(ip, i)) for i in started]
    other = [c for c in range(len(free)) if c not in set(own) and np.any(dense[:, c])]
    extra = np.array([table.entries[table._paths[free[c]]].value for c in other], dtype=np.float64)
    return _Reach(list(started), dense[:, own + other], np.array(const)[rows], extra)


def held_cell_map(phase, started=None, carried=None, reach=None) -> _dist.DomainMap:
    """The parent group's action on the started amplitudes, in the cell as it stands.

    :meth:`~rietx.crystallography.representation.distortion.AmplitudeAction.domain_map`
    keeps every operation of the parent, the cell carried with it.  A start puts
    new amplitudes in the cell the phase has, so two starts are one structure
    only under an operation that keeps that cell: the map is cut to the
    operations keeping every metric the child's group allows
    (:func:`_keeps_every_metric`).  LaMnO₃ restated in P2₁/m has 32 classes this
    way, where the whole map leaves them undefined.

    ``started`` is the amplitudes the starts set, by mode index (``None``:
    all).  The others stay at their values, or follow by the ties in ``reach``
    (:class:`_Reach`), so an operation is kept only where it maps every such
    amplitude vector onto another.  The map is over the started modes that
    lower the parent's symmetry, numbered as in the record: every operation
    leaves an invariant mode alone, so its sign makes no class.  A block with
    no such mode is not in it.  ``carried`` cuts the operations further, to
    those :func:`carried_operations` keeps.
    """
    dm = _dist.amplitude_action(phase).domain_map()
    n = sum(len(idx) for idx in dm.modes)
    started = list(range(n)) if started is None else sorted(started)
    reach = _held_reach(phase, started) if reach is None else reach
    child_rot, _ = _dist._operations(_dist._group(phase))
    keeps = _keeps_every_metric([r for r, _ in dm.operations], child_rot)
    if carried is not None:
        keeps = [a and b for a, b in zip(keeps, carried, strict=True)]
    m = len(started)
    back = lapack.pinv(reach.matrix) if reach.matrix.size else reach.matrix.T
    scale = max(float(np.abs(reach.const).max(initial=0.0)),
                float(np.abs(reach.extra).max(initial=0.0)), 1.0)
    tol = _dist._RANK_TOL
    chosen = []
    for g, ok in enumerate(keeps):
        if not ok:
            continue
        full = _whole(dm, g)
        on = back @ full @ reach.matrix  # the action on the free columns
        if (np.abs(full @ reach.matrix - reach.matrix @ on).max(initial=0.0) > tol
                or np.abs(full @ reach.const - reach.const).max(initial=0.0) > tol * scale
                or np.abs(on[m:, :m]).max(initial=0.0) > tol
                or np.abs(on[:, m:] @ reach.extra
                          - np.concatenate([np.zeros(m), reach.extra])).max(initial=0.0)
                > tol * scale):
            continue
        chosen.append((g, on))
    at = {i: k for k, i in enumerate(started)
          if not phase.distortion_modes.modes[i].parent_invariant}
    live = [b for b, idx in enumerate(dm.modes) if any(i in at for i in idx)]
    modes = tuple(tuple(i for i in dm.modes[b] if i in at) for b in live)
    actions = tuple(tuple(on[np.ix_([at[i] for i in idx], [at[i] for i in idx])] for idx in modes)
                    for _, on in chosen)
    return _dist._domain_map(
        tuple(dm.blocks[b] for b in live), modes, tuple(dm.operations[g] for g, _ in chosen),
        actions, tuple(tuple(_dist._block_sign(p) for p in parts) for parts in actions))


#: phase fields that take a direction or name an atom, so that a parent
#: operation can change them though it maps the atoms onto each other
_DIRECTED = ("preferred_orientation", "texture", "microstrain", "magnetic_symmetry",
             "restraints", "rigid_bodies", "peak_equations")


def carried_operations(structure, ip: int, table) -> list[bool]:
    """Per operation of the phase's domain map: whether it carries the **whole** model.

    A parent operation maps the atoms onto each other and the amplitudes with
    them.  The image is the same structure only where what the amplitudes do
    not hold goes along: the species as written (Mn3+ is not Mn4+), and each
    site's occupancy and Biso.  Held values must be equal on
    the two sites.  Refined ones must exchange, their free columns (read off
    ``table``, whose free rows are the plan's) mapped one to one and reaching
    nothing else; anything less regular is not kept.  An atom the operation
    leaves in place is asked too, since a tie can make its value one of theirs.

    Where the phase has a field of :data:`_DIRECTED`, a moment or a tensor, or a
    structure-level restraint names it, only the operations that leave the
    amplitudes alone are kept.  A dropped operation can list one structure
    twice, at one χ²; keeping a wrong one would hide a structure.
    """
    phase = structure.phases[ip]
    dm = _dist.amplitude_action(phase).domain_map()
    n = len(phase.distortion_modes.modes)
    named = any(p.startswith(f"phases.{ip}.") for r in structure.restraints
                for p in _restraint_paths(r))
    if named or any(getattr(phase, f, None) for f in _DIRECTED) \
            or any(a.moment is not None or a.aniso is not None for a in phase.atoms):
        return [bool(np.abs(_whole(dm, g) - np.eye(n)).max(initial=0.0) <= _dist._RANK_TOL)
                for g in range(len(dm.operations))]
    owner = _dist._record_cell(phase).owner
    block, const = table.constraint_block()
    block = block.tocsr()
    reaches = list(table.column_reach().values())
    mine = tuple(f"phases.{ip}.atoms.{j}.{f}" for j in range(len(phase.atoms))
                 for f in ("occ", "biso"))

    def row(path):
        i = table._paths[path]
        line = block[i]
        return dict(zip(line.indices.tolist(), line.data.tolist(), strict=True)), float(const[i])

    rows = [[row(f"phases.{ip}.atoms.{j}.{f}") for f in ("occ", "biso")]
            for j in range(len(phase.atoms))]

    def carries(perm) -> bool:
        pairs = sorted(set(zip(owner.tolist(), owner[perm].tolist(), strict=True)))
        columns: dict[int, int] = {}
        for single in (True, False):  # a one-column row fixes the exchange, a sum is checked by it
            for j, k in pairs:  # an atom left in place too: its row may draw on an exchanged column
                for (a, da), (b, db) in zip(rows[j], rows[k], strict=True):
                    if (len(a) == 1) != single:
                        continue
                    if len(a) != len(b) or abs(da - db) > _EQUAL:
                        return False
                    if single:
                        (ca, va), (cb, vb) = next(iter(a.items())), next(iter(b.items()))
                        if va != vb or columns.setdefault(ca, cb) != cb:
                            return False
                    elif any(b.get(columns.get(c, c)) != v for c, v in a.items()):
                        return False
        if len(set(columns.values())) != len(columns):
            return False
        if any(a != b and not all(p.startswith(mine) for c in (a, b) for p in reaches[c])
               for a, b in columns.items()):
            return False
        return all(phase.atoms[j].species == phase.atoms[k].species for j, k in pairs)

    out = []
    for g, (_, perm) in enumerate(dm.operations):
        same = np.abs(_whole(dm, g) - np.eye(n)).max(initial=0.0) <= _dist._RANK_TOL
        out.append(bool(same or carries(perm)))
    return out


def _restraint_paths(restraint) -> list[str]:
    """The parameter paths a structure-level restraint names."""
    if hasattr(restraint, "terms"):
        return [p for p, _ in restraint.terms]
    return list(restraint._name_paths().values())


def _whole(dm, g: int) -> np.ndarray:
    """Operation ``g``'s action on the whole amplitude vector, block diagonal."""
    n = sum(len(idx) for idx in dm.modes)
    out = np.zeros((n, n))
    for idx, part in zip(dm.modes, dm.actions[g], strict=True):
        out[np.ix_(idx, idx)] = part
    return out


def class_seed(modes, signs) -> dict[int, float]:
    """A class start: mode index → Å.

    The statement's own seed (``DISTORTION_SEED`` along the first
    :func:`~rietx.crystallography.representation.distortion._generic_seed`
    direction) over every started mode, times the block's sign, so no block
    starts at 0 and every class is a start of its own.
    """
    order = sorted(i for idx in modes for i in idx)
    if not order:
        return {}
    value = dict(zip(order, _dist._generic_seed(len(order))[0] * _dist.DISTORTION_SEED,
                     strict=True))
    return {i: float(s * value[i]) for idx, s in zip(modes, signs, strict=True) for i in idx}


def _draw_classes(n_classes: int, cap: int, rng) -> list[int]:
    """Which classes to run: all of them, or class 0 and ``cap − 1`` drawn without repeat."""
    if n_classes <= cap:
        return list(range(n_classes))
    if cap == 0:
        return []
    chosen = {0}
    bits = (n_classes - 1).bit_length()  # n_classes is a power of 2, of any size
    while len(chosen) < cap:
        draw = int.from_bytes(rng.bytes((bits + 7) // 8), "little")
        chosen.add(draw & (n_classes - 1))
    return sorted(chosen)


def _ranges(numbers_run: list[int], n: int) -> str:
    """The numbers of ``range(n)`` not in ``numbers_run``, as ``"1-4, 6"``."""
    out, at = [], 0
    for stop in [*numbers_run, n]:
        if stop > at:
            out.append(str(at) if stop == at + 1 else f"{at}-{stop - 1}")
        at = stop + 1
    return ", ".join(out)


# --------------------------------------------------------------------------
# one landing: the fits that agree
# --------------------------------------------------------------------------
@dataclass
class _End:
    """One finished fit: where it stands, and every equivalent of it."""

    start: DistortionStart
    ref: object
    chi2: float
    #: (amplitudes, esds, cells, cell esds), a row per way of reading the fit as it stands
    own: tuple = field(default=())
    #: the same, a row per reading and kept parent operation
    images: tuple = field(default=())


def _cell_from_metric(g: np.ndarray) -> np.ndarray:
    edge = np.sqrt(np.diag(g))
    cos = [g[i, j] / (edge[i] * edge[j]) for i, j in ((1, 2), (0, 2), (0, 1))]
    return np.array([*edge, *np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))])


def _carried_cell(cell: np.ndarray, inv: np.ndarray) -> np.ndarray:
    """(a, b, c, α, β, γ) of R⁻ᵀ·G·R⁻¹."""
    return _cell_from_metric(inv.T @ _dist._cell_metric_from(cell) @ inv)


def _carried_covariance(cell, cov, inv) -> np.ndarray:
    """J·Cov·Jᵀ of :func:`_carried_cell`, J by central differences (Å and degrees)."""
    jac = np.empty((6, 6))
    for i in range(6):
        step = np.zeros(6)
        step[i] = 1e-5
        jac[:, i] = (_carried_cell(cell + step, inv) - _carried_cell(cell - step, inv)) / 2e-5
    return jac @ cov @ jac.T


def _covariance(ref, paths) -> np.ndarray:
    """The covariance of ``paths`` at ``ref``'s answer; a row with no esd is NaN on the diagonal."""
    _, table, theta, stderr, correlation, _ = ref._answer_covariance
    if stderr is None or correlation is None:
        return np.diag(np.full(len(paths), np.nan))
    cov = np.array(table.physical_covariance(theta, stderr, correlation, paths))
    blind = table.unmeasured_rows(theta, stderr, [table._paths[p] for p in paths])
    cov[blind, :] = 0.0
    cov[:, blind] = 0.0
    cov[blind, blind] = np.nan
    return cov


def _esds(matrix: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """√diag(W·Cov·Wᵀ), NaN where W draws on a value with no esd."""
    blind = np.isnan(np.diag(cov))
    out = np.sqrt(np.clip(np.einsum("ij,jk,ik->i", matrix, np.nan_to_num(cov), matrix), 0.0, None))
    out[np.any(np.abs(matrix[:, blind]) > _dist._RANK_TOL, axis=1)] = np.nan
    return out


class _Equivalents:
    """The parent group acting on a fit of this phase, the cell carried."""

    def __init__(self, phase, ip: int, carried: list[bool]):
        self.phase = phase
        self.paths = [_AMP.format(ip, i) for i in range(len(phase.distortion_modes.modes))]
        self.cell_paths = [f"phases.{ip}.cell.{n}" for n in _CELL]
        dm = _dist.amplitude_action(phase).domain_map()
        self.full = [_whole(dm, g) for g, ok in enumerate(carried) if ok]
        self.inverse = [np.linalg.inv(r) for (r, _), ok in zip(dm.operations, carried, strict=True)
                        if ok]
        self.child = _dist._operations(_dist._group(phase))[0].astype(np.float64)

    def _allowed(self, g: np.ndarray) -> bool:
        """Whether the child's own setting can hold this metric."""
        tol = _METRIC_RTOL * float(np.abs(g).max())
        return all(float(np.abs(h.T @ g @ h - g).max()) <= tol for h in self.child)

    def fill(self, end: _End, ip: int) -> None:
        fitted = end.ref.structure.phases[ip]
        amps = _amplitudes(fitted)
        cell = np.array([getattr(fitted.cell, n).value for n in _CELL])
        cov, cell_cov = _covariance(end.ref, self.paths), _covariance(end.ref, self.cell_paths)
        reading = _dist.fitted_reading(self.phase, amps)
        read = [(reading.amplitudes, np.asarray(reading.linear_map))]
        if reading.unsettled is not None and reading.unsettled.amplitudes is not None:
            read.append((reading.unsettled.amplitudes, np.eye(len(amps))))
        end.own = self._rows(read, cov, cell, cell_cov, [(np.eye(len(amps)), np.eye(3))])
        end.images = self._rows(read, cov, cell, cell_cov,
                                zip(self.full, self.inverse, strict=True))

    def _rows(self, read, cov, cell, cell_cov, operations) -> tuple:
        rows: tuple[list, list, list, list] = ([], [], [], [])
        metric = _dist._cell_metric_from(cell)
        for full, inv in operations:
            if not self._allowed(inv.T @ metric @ inv):
                continue
            c = _carried_cell(cell, inv)
            if np.isnan(np.diag(cell_cov)).any():
                ce = np.full(6, np.nan)
            else:
                ce = np.sqrt(np.clip(np.diag(_carried_covariance(cell, cell_cov, inv)), 0.0, None))
            for vector, linear in read:
                rows[0].append(full @ vector)
                rows[1].append(_esds(full @ linear, cov))
                rows[2].append(c)
                rows[3].append(ce)
        return tuple(np.array(r) for r in rows)


def _agree(best: _End, other: _End) -> bool:
    """Whether some equivalent of ``other`` is ``best`` within the merge width.

    ``best`` is read as it stands, ``other`` under every kept operation.  A
    value with no esd in either fit has to be equal: two fits the data cannot
    tell apart along it stay two rows, which a reader sees, where a merge
    would hide one.
    """
    a, e, c, ce = other.images
    for a0, e0, c0, ce0 in zip(*best.own, strict=True):
        width = DISTORTION_MERGE_SIGMA * np.sqrt(e ** 2 + e0 ** 2)
        cell_width = DISTORTION_MERGE_SIGMA * np.sqrt(ce ** 2 + ce0 ** 2)
        width = np.maximum(np.nan_to_num(width), _EQUAL)
        cell_width = np.maximum(np.nan_to_num(cell_width), _EQUAL)
        if np.any(np.all(np.abs(a - a0) <= width, axis=1)
                  & np.all(np.abs(c - c0) <= cell_width, axis=1)):
            return True
    return False


def _landings(ends: list[_End]) -> list[list[_End]]:
    """The ends grouped, lowest χ² first: each joins the first landing whose best it agrees with."""
    out: list[list[_End]] = []
    for end in sorted(ends, key=lambda e: e.chi2):
        for landing in out:
            if _agree(landing[0], end):
                landing.append(end)
                break
        else:
            out.append([end])
    return out


# --------------------------------------------------------------------------
# the coordination polyhedra
# --------------------------------------------------------------------------
#: Sorted ligand–centre–ligand angles (degrees) of the ideal shells a parent's
#: is matched with: octahedron and trigonal prism at 6, tetrahedron and square
#: at 4.  The prism is the one with square side faces and equal edges.
_IDEAL = {
    6: {"octahedron": [90.0] * 12 + [180.0] * 3, "prism": [81.7868] * 9 + [135.5847] * 6},
    4: {"tetrahedron": [109.4712] * 6, "square": [90.0] * 4 + [180.0] * 2},
}
#: shape → (angles between neighbouring ligands, their ideal value)
_VARIANCE = {"octahedron": (12, 90.0), "tetrahedron": (6, math.degrees(math.acos(-1.0 / 3.0)))}


def _neighbours(positions, group, metric, centre, ligands, count=None, cut=None):
    """(vectors in child fractions, distances, ligand index) around ``centre``, nearest first.

    Every one within ``cut`` Å, or the ``count`` nearest.  The search box is
    sized by the reciprocal lengths, so no image within the reach is missed.
    """
    from ..crystallography.symmetry import expand_positions

    images = [(j, y) for j in ligands for y in expand_positions(group, positions[j])]
    recip = np.sqrt(np.diag(np.linalg.inv(metric)))
    reach = 4.0 if cut is None else float(cut)
    while True:
        n = np.ceil(reach * recip + 0.5).astype(int)
        shifts = np.stack(np.meshgrid(*[np.arange(-k, k + 1) for k in n], indexing="ij"),
                          axis=-1).reshape(-1, 3)
        vec, dist, own = [], [], []
        for j, y in images:
            d = y - positions[centre]
            d = d - np.rint(d) + shifts
            r = np.sqrt(np.einsum("ni,ij,nj->n", d, metric, d))
            keep = (r <= reach) & (r > 1e-3)
            vec.append(d[keep])
            dist.append(r[keep])
            own += [j] * int(keep.sum())
        vec, dist, own = np.concatenate(vec), np.concatenate(dist), np.array(own, dtype=int)
        if count is None or len(dist) >= count:
            order = np.argsort(dist, kind="stable")[:count]
            return vec[order], dist[order], own[order]
        reach *= 2.0


def _angles(vec, dist, metric) -> np.ndarray:
    """Every ligand–centre–ligand angle, degrees, sorted."""
    cos = np.einsum("ni,ij,mj->nm", vec, metric, vec) / np.outer(dist, dist)
    return np.sort(np.degrees(np.arccos(np.clip(cos[np.triu_indices(len(dist), 1)], -1.0, 1.0))))


def _shape(angles: np.ndarray, n: int) -> str | None:
    """The ideal shell of ``n`` ligands these angles are nearest, by summed squares."""
    ideals = _IDEAL.get(n)
    if ideals is None:
        return None
    name = min(ideals, key=lambda s: float(((angles - np.array(ideals[s])) ** 2).sum()))
    return name if name in _VARIANCE else None


@dataclass(frozen=True)
class _Shell:
    centre: int
    ligands: tuple[int, ...]
    n: int
    shape: str | None


def parent_shells(phase) -> list[_Shell]:
    """The coordination polyhedra of the record's reference structure, every amplitude 0.

    A centre is a metal, or a non-metal bonded to more than one more
    electronegative non-metal or to one with no metal bonded to it (P in PO₄;
    never the C of a metal cyanide), and a ligand is a non-metal of another
    element that is no centre and not hydrogen: the structure viewer's rule
    (``gui.structure3d``).  Bonded is the geometry table's radius rule
    (``model.geometry.BOND_SLACK_ANG``).  Occupancies are not read, and atoms
    sharing a site count once as a ligand.
    """
    from ..crystallography.species import element_symbol
    from ..gui.structure3d import ELECTRONEGATIVITY, is_ligand, is_metal
    from ..model.geometry import BOND_SLACK_ANG

    record = phase.distortion_modes
    group = _dist._group(phase)
    base = np.asarray(record.base, dtype=np.float64)
    metric = _dist._cell_metric_from(record.reference_cell)
    elements = [element_symbol(a.species) for a in phase.atoms]
    radius = [float(gemmi.Element(e).covalent_r) for e in elements]
    # one atom per site: a second species at the same place adds no corner
    first = [j for j in range(len(base)) if not any(
        np.all(np.abs(base[j] - base[i] - np.rint(base[j] - base[i])) < 1e-5) for i in range(j))]

    def bonded(j, others):
        """(vectors, distances, atoms) of the bonds from j."""
        if not others:
            return np.zeros((0, 3)), np.zeros(0), np.zeros(0, dtype=int)
        reach = radius[j] + max(radius[i] for i in others) + BOND_SLACK_ANG
        vec, dist, own = _neighbours(base, group, metric, j, others, cut=reach)
        keep = dist <= radius[j] + np.array([radius[i] for i in own]) + BOND_SLACK_ANG
        return vec[keep], dist[keep], own[keep]

    centres = set()
    for j, element in enumerate(elements):
        if is_metal(element):
            centres.add(j)
            continue
        mine = ELECTRONEGATIVITY.get(element)
        if mine is None:
            continue
        stronger = len(bonded(j, [i for i in first
                                  if ELECTRONEGATIVITY.get(elements[i], 0.0) > mine])[1])
        metals = len(bonded(j, [i for i in first if is_metal(elements[i])])[1])
        if stronger > 1 or (stronger == 1 and not metals):
            centres.add(j)
    out = []
    for j in sorted(centres):
        ligands = [i for i in first if i not in centres and is_ligand(elements[j], elements[i])]
        vec, dist, _ = bonded(j, ligands)
        if len(dist):
            out.append(_Shell(j, tuple(ligands), len(dist),
                              _shape(_angles(vec, dist, metric), len(dist))))
    return out


def polyhedra(shells, phase) -> list[DistortionPolyhedron]:
    """Each shell read in ``phase`` as it stands: the same number of nearest ligands.

    The angle variance is Σ(θ_i − θ_0)²/(m − 1), deg² (Robinson, Gibbs & Ribbe
    1971, *Science* **172**, 567).
    """
    from ..crystallography.species import element_symbol

    group = _dist._group(phase)
    positions = np.array([[getattr(a, c).value for c in "xyz"] for a in phase.atoms])
    metric = _dist._cell_metric_from([getattr(phase.cell, n).value for n in _CELL])
    out = []
    for shell in shells:
        vec, dist, own = _neighbours(positions, group, metric, shell.centre, shell.ligands,
                                     count=shell.n)
        variance = None
        if shell.shape is not None:
            m, ideal = _VARIANCE[shell.shape]
            near = _angles(vec, dist, metric)[:m]
            variance = float(((near - ideal) ** 2).sum() / (m - 1))
        out.append(DistortionPolyhedron(
            centre=phase.atoms[shell.centre].label,
            ligands=sorted({element_symbol(phase.atoms[i].species) for i in own}),
            n=shell.n, shape=shell.shape, d_min=float(dist.min()), d_mean=float(dist.mean()),
            d_max=float(dist.max()), angle_variance=variance))
    return out


# --------------------------------------------------------------------------
# the note on a fit that is one start
# --------------------------------------------------------------------------
def seeded_amplitudes(structure) -> dict[int, dict[str, float]]:
    """Phase index → its non-zero symmetry-breaking amplitudes, where they are the generic seed.

    The seed :func:`~rietx.crystallography.representation.distortion.displacive_statement`
    gives a child stated with none is a fixed direction over them (the driving
    irrep's, for a candidate), so its ratios name it, to 1e-9: amplitudes a fit
    has moved, or read off a distorted child, never have them.  One amplitude
    has no ratio, and is the seed where its size is ``DISTORTION_SEED`` too.
    """
    out = {}
    for ip, phase in enumerate(structure.phases):
        record = getattr(phase, "distortion_modes", None)
        if record is None:
            continue
        found = {_AMP.format(ip, i): float(m.amplitude.value)
                 for i, m in enumerate(record.modes)
                 if not m.parent_invariant and m.amplitude.value != 0.0}
        if not found:
            continue
        values = np.array(list(found.values()))
        size = float(np.linalg.norm(values))
        if len(values) == 1 and abs(size - _dist.DISTORTION_SEED) > 1e-9 * size:
            continue
        if any(np.abs(values / size - d).max() <= 1e-9 for d in _dist._generic_seed(len(values))):
            out[ip] = found
    return out


def one_start_diagnostics(seeded, structure) -> list[Diagnostic]:
    """``DISTORTION_ONE_START``: a fit that began at the seed and moved off it is one start of many.

    ``seeded`` is :func:`seeded_amplitudes` read before the fit, ``structure``
    the fitted one.  Nothing where the fit left them all where they were.
    """
    out = []
    for ip, start in seeded.items():
        modes = structure.phases[ip].distortion_modes.modes
        if all(modes[int(p.split(".")[-2])].amplitude.value == v for p, v in start.items()):
            continue
        out.append(Diagnostic(
            level="info", code="DISTORTION_ONE_START",
            message=(f"phase {ip}'s {len(start)} symmetry-breaking mode amplitude"
                     f"{'' if len(start) == 1 else 's'} began at the statement's generic seed, "
                     "whose signs are a fixed choice, and this fit is one start from it. Chi2 "
                     "can have several minima in the amplitudes, and a single start could have "
                     "reported any of them: on 640 synthetic X-ray patterns of children of two "
                     "perovskites one start missed the lowest in 144. Untested beyond them."),
            where=list(start), value=float(len(start)),
            suggestion=(f"ref.distortion_minima(data, phase={ip}) fits this phase from several "
                        "starts and lists every place they end; it changes nothing here. After "
                        "a single run_stage, pass it plan=.")))
    return out


# --------------------------------------------------------------------------
# the call
# --------------------------------------------------------------------------
#: what a start's fit may raise and the search go on: a refusal, a numerical
#: failure.  A cancellation is not one, nor a mistake in this module.
_FAILURES = (ValueError, RuntimeError, ArithmeticError, np.linalg.LinAlgError)


class _CallersStream:
    """The caller's event stream, keeping what it raised.

    A start's fit runs inside the handler for a failed start, and an error in
    the caller's own ``events=`` callback or stream is not one: it is raised to
    them.
    """

    def __init__(self, inner):
        self._inner = inner  # the name ``runs.recorder_of`` follows
        self.raised: Exception | None = None
        # present only where the caller's stream has it, as ``_SeriesStream`` asks
        if hasattr(inner, "write_snapshot"):
            self.write_snapshot = lambda *a, **k: self._call(inner.write_snapshot, *a, **k)

    def _call(self, method, *args, **data):
        try:
            return method(*args, **data)
        except Exception as exc:
            self.raised = exc
            raise

    def emit(self, kind: str, **data) -> None:
        self._call(self._inner.emit, kind, **data)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def _count(name: str, value) -> int:
    """A count argument: an integer ≥ 0."""
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value < 0:
        raise ValueError(f"{name} must be an integer of 0 or more, got {value!r}")
    return int(value)


def _which_phase(refinement, phase, frees) -> tuple[int, list[int]]:
    """The phase to search and its amplitudes the plan frees, by mode index."""
    from ..schemas.common import phase_modes

    phases = refinement.structure.phases
    stated = [ip for ip, ph in enumerate(phases)
              if getattr(ph, "distortion_modes", None) is not None]
    if not stated:
        raise ValueError(
            "no phase is stated on distortion modes, so there are no amplitudes to start "
            "from; state the child with displacive_statement(parent, child, transform) and "
            "build the refinement on its phase")
    if phase is not None and (isinstance(phase, bool) or not isinstance(phase, numbers.Integral)
                              or phase not in stated):
        raise ValueError(f"phase={phase!r} is not a phase stated on distortion modes; "
                         f"those are {stated}")
    free = {ip: [i for i in range(len(phases[ip].distortion_modes.modes))
                 if _AMP.format(ip, i) in frees] for ip in stated}
    if phase is None:
        moving = [ip for ip in stated if free[ip]]
        if len(moving) > 1:
            raise ValueError(f"phases {moving} are all stated on distortion modes with free "
                             "amplitudes; pass phase= to say which one the starts move")
        phase = moving[0] if moving else stated[0]
    kind = phase_modes(refinement.structure, "rietveld")[phase]
    if kind != "rietveld":
        raise ValueError(
            f"phase {phase} is fitted with intensities={phases[phase].intensities!r}, which "
            "fixes its atoms, so every start would stay where it is put; set the phase's "
            "intensities to 'structure'")
    if not free[phase]:
        raise ValueError(
            f"the plan frees no mode amplitude of phase {phase}, so every start would stay "
            "where it is put; pass a plan with a stage that turns on "
            "'phases.*.distortion_modes.modes.*.amplitude' ('mccusker_structural' has one)")
    return int(phase), free[phase]


def _block_name(key) -> str:
    irrep, k, group = key
    return f"{irrep} ({', '.join(k)}), {group}"


def distortion_minima(refinement, data, *, phase: int | None = None, plan=None,
                      n_uniform: int = 16, max_class_starts: int = 8, release: bool = True,
                      seed: int = 0, two_theta_limits=None, events=None,
                      cancel=None) -> DistortionMinima:
    """Fit from several starts and list every place they end (:meth:`~rietx.Refinement.distortion_minima`).

    The starts are the module docstring's four kinds, each a staged fit of a
    private copy with ``plan`` (``None``: the last fit's plan, else the
    parameters set to refine), except a release start, which is two one-stage
    refits from the stated start's landing.  Staged, because one stage from a
    0.01 Å seed on a real pattern stops far from any minimum.

    A start whose fit raises or diverges is a row of ``starts`` with its
    reason, and the others run on.  ``RuntimeError`` where none lands.
    """
    from ..history.events import as_event_stream
    from ..optimize.cancel import RefinementCancelled
    from ..optimize.statistics import _chi2_absolute, effective_sample_size
    from ..schemas.project import check_interval
    from ..sequential import _SeriesStream
    from ..strategy.staged import resolve_plan
    from .layer2 import delta_bic

    n_uniform = _count("n_uniform", n_uniform)
    max_class_starts = _count("max_class_starts", max_class_starts)
    seed = _count("seed", seed)
    if not isinstance(release, (bool, np.bool_)):
        raise ValueError(f"release must be True or False, got {release!r}")
    if two_theta_limits is not None:
        check_interval("two_theta_limits", *two_theta_limits)
    mode = refinement._mode
    if mode != "rietveld":
        raise ValueError(f"this refinement last ran mode={mode!r}, which fixes the atoms, so "
                         "no amplitude moves; fit it with mode='rietveld' first")
    if plan is None:
        plan = refinement._refit_plan or refinement._last_plan or refinement._plan_from_flags(mode)
    plan = resolve_plan(plan, mode, refinement.instrument.geometry.kind)
    refinement._refuse_unhonoured_settings(plan, mode)
    frees = refinement._plan_frees(plan)
    ip, started = _which_phase(refinement, phase, frees)
    if two_theta_limits is None:
        two_theta_limits = refinement._two_theta_limits
    stated_phase = refinement.structure.phases[ip]
    n_modes = len(stated_phase.distortion_modes.modes)
    current = _amplitudes(stated_phase)
    record = stated_phase.distortion_modes.modes
    table = refinement._table_for(refinement.structure)
    table.set_vary(["*"], False)
    table.set_vary(sorted(frees), True)
    reach = _table_reach(table, stated_phase, ip, started)
    carried = carried_operations(refinement.structure, ip, table)

    # --- the starts, all drawn before any fit
    starts: list[DistortionStart] = [
        DistortionStart(name="as stated", kind="stated", amplitudes=current.tolist())]
    not_run: list[DistortionNotRun] = []
    held_map = held_cell_map(stated_phase, started, carried, reach)
    classes = held_map.representatives
    n_classes = None if classes is None else 2 ** len(classes.free)
    if classes is not None:
        chosen = _draw_classes(n_classes, max_class_starts, np.random.default_rng([seed, 0]))
        for number in chosen:
            signs = list(classes[number])
            values = current.copy()
            for i, v in class_seed(held_map.modes, signs).items():
                values[i] = v
            values = reach.whole(values[started])
            if np.array_equal(values, current):
                # the stated start is this class's own: one fit, counted as the class's
                starts[0] = starts[0].model_copy(update={"class_number": number, "signs": signs})
                continue
            starts.append(DistortionStart(name=f"class {number}", kind="class",
                                          amplitudes=values.tolist(), class_number=number,
                                          signs=signs))
        if len(chosen) < n_classes:
            not_run.append(DistortionNotRun(
                kind="class", what=f"class {_ranges(chosen, n_classes)}",
                n=n_classes - len(chosen),
                reason=f"max_class_starts={max_class_starts}, of {n_classes} classes"))
    releases = []
    for key, modes in distortion_blocks(stated_phase).items():
        name = f"{_block_name(key)} held, then released"
        if not release:
            not_run.append(DistortionNotRun(kind="release", what=name, n=1, reason="release=False"))
        elif not set(modes) <= set(started):
            not_run.append(DistortionNotRun(
                kind="release", what=name, n=1,
                reason="the plan does not free every amplitude of this block, or one is tied"))
        elif all(record[i].parent_invariant for i in modes):
            not_run.append(DistortionNotRun(
                kind="release", what=name, n=1,
                reason="the parent group leaves this block alone, so its sign is no choice "
                       "the parent makes and holding it at 0 starts nothing new"))
        else:
            releases.append(DistortionStart(name=name, kind="release", block=key))
    uniform = []
    low, high = (np.clip(sign * DISTORTION_UNIFORM_WIDTH,
                         [record[i].amplitude.min for i in started],
                         [record[i].amplitude.max for i in started]) for sign in (-1.0, 1.0))
    draws = np.random.default_rng([seed, 1]).uniform(low, high, size=(n_uniform, len(started)))
    for number, draw in enumerate(draws):
        uniform.append(DistortionStart(name=f"uniform {number}", kind="uniform",
                                       amplitudes=reach.whole(draw).tolist()))
    queue = [*starts, *releases, *uniform]

    # --- the fits
    stream = as_event_stream(events)
    caller = None if stream is None else _CallersStream(stream)
    ran: list[DistortionStart] = []
    ends: list[_End] = []
    errors: list[str] = []
    stated_end: _End | None = None
    cancelled = False

    def fit_from(start: DistortionStart, index: int):
        stamped = None if caller is None else _SeriesStream(
            caller, start_index=index, start_name=start.name, start_n=len(queue))
        if start.kind == "release":
            # held at 0 and refitted, then seeded and freed: the block test's own restart
            _, restricted = _test_one(stated_end.ref, data, ip, [start.block], None,
                                      covariance=None, events=stamped, cancel=cancel)
            return _restart(stated_end.ref, restricted, data, ip, [start.block],
                            events=stamped, cancel=cancel)
        ref = refinement._trial(record=False)
        ref.set_values({_AMP.format(ip, i): start.amplitudes[i] for i in started})
        ref.fit(data, mode=mode, plan=plan, two_theta_limits=two_theta_limits, staged=True,
                events=stamped, cancel=cancel, telemetry=False)
        return ref

    try:
        for index, start in enumerate(queue):
            if start.kind == "release" and stated_end is None:
                not_run.append(DistortionNotRun(
                    kind="release", what=start.name, n=1,
                    reason="it starts from the stated start's landing, and that fit has none"))
                continue
            try:
                if cancel is not None and cancel.is_set():
                    raise RefinementCancelled()
                ref = fit_from(start, index)
            except RefinementCancelled:
                if not ends:
                    raise
                cancelled = True
                not_run += [DistortionNotRun(kind=s.kind, what=s.name, n=1, reason="cancelled")
                            for s in queue[index:]]
                break
            except _FAILURES as exc:
                if caller is not None and caller.raised is not None:
                    raise caller.raised
                errors.append(f"{start.name}: {type(exc).__name__}: {exc}")
                ran.append(start.model_copy(update={"reason": f"{type(exc).__name__}: {exc}"}))
                continue
            status, chi2 = ref.result_.status, float(_chi2_absolute(ref.result_.statistics))
            if status == "diverged" or not math.isfinite(chi2):
                why = f"the fit ended {status} at chi2 {chi2:.6g}"
                errors.append(f"{start.name}: {why}")
                ran.append(start.model_copy(update={
                    "status": status, "chi2": chi2 if math.isfinite(chi2) else None,
                    "reason": why}))
                continue
            end = _End(start.model_copy(update={
                "status": status, "chi2": chi2,
                "end_amplitudes": _amplitudes(ref.structure.phases[ip]).tolist()}), ref, chi2)
            ends.append(end)
            ran.append(end.start)
            if start.kind == "stated":
                stated_end = end
    finally:
        if stream is not None and stream is not events:
            stream.close()
    if not ends:
        raise RuntimeError(f"none of the {len(ran)} starts of phase {ip} reached an answer: "
                           + "; ".join(errors[:3]))

    # --- where they ended
    group = _Equivalents(stated_phase, ip, carried)
    for end in ends:
        group.fill(end, ip)
    landings = _landings(ends)
    lowest = landings[0][0].ref.result_.statistics
    n_eff = effective_sample_size(lowest.n_points, lowest.esd_inflation)
    shells = parent_shells(stated_phase)
    minima = []
    for number, landing in enumerate(landings):
        best = landing[0]
        for end in landing:
            end.start.landing = number
        result = best.ref.result_
        rows = {p.path: p for p in result.parameters}
        amplitudes = _amplitudes(best.ref.structure.phases[ip])
        minima.append(DistortionMinimum(
            starts=[e.start.name for e in landing], start_chi2=[e.chi2 for e in landing],
            chi2=best.chi2,
            delta_bic=delta_bic(best.chi2, landings[0][0].chi2, lowest.n_points, 0,
                                n_effective=n_eff),
            reached=len(landing), n_starts=len(ends), status=result.status,
            blocks=[t for t in result.distortion_totals or [] if t.phase == ip],
            amplitudes={p: float(amplitudes[i]) for i, p in enumerate(group.paths)},
            esds={p: rows[p].stderr if p in rows else None for p in group.paths},
            geometry=polyhedra(shells, best.ref.structure.phases[ip]),
            codes=sorted({d.code for d in result.diagnostics})))
    found = DistortionMinima(
        minima=minima, starts=ran, not_run=not_run, phase=ip, n_classes=n_classes,
        class_blocks=list(held_map.blocks), class_modes=[list(m) for m in held_map.modes],
        class_free=[] if classes is None else list(classes.free),
        class_reason=held_map.representatives_reason,
        held=[_AMP.format(ip, i) for i in range(n_modes) if i not in set(started)],
        n_effective=float(n_eff), seed=seed, n_uniform=n_uniform,
        max_class_starts=max_class_starts, release=bool(release),
        uniform_width=DISTORTION_UNIFORM_WIDTH, merge_sigma=DISTORTION_MERGE_SIGMA,
        plan=PlanSpec.from_plan(plan), two_theta_limits=two_theta_limits, cancelled=cancelled)
    for landing in landings:
        ref = landing[0].ref
        # a trial until here; the caller's own from here on
        ref._auto_intervals = ref._auto_support = True
        ref._answer_sigma = ref._orbit_split = None
        ref._refit_plan = plan  # a release ended on one stage; a later search runs them all
        found._refinements.append(ref)
    return found
