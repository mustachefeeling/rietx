"""G(r) of a crystal, from its pairs of atoms.

    G(r) = (1/N) Σ_i Σ_j (b_i b_j / ⟨b⟩²) P(r; d_ij, σ_ij) − 4πr ρ₀

over every atom i of a cell and every other atom j of the crystal, with N the
atoms in the cell and ρ₀ = N/V (Proffen & Billinge, J. Appl. Cryst. 32,
572-575, 1999, eq. 2).  P is a peak at the pair's distance d_ij whose width
σ_ij comes from the two atoms' displacements along the line between them
(:class:`~rietx.schemas.pdf.PDFTerms`).

**Pairs are kept by symmetry, never by distance.**  Two pairs that are equally
long at the starting coordinates need not stay so when an atom moves, so rows
merged by distance go wrong as soon as a coordinate refines.  Here a row is one
orbit of neighbours under the site symmetry of the first atom: those pairs have
one length and one width whatever the free parameters do.  The list of rows is
fixed when the model is compiled, as a reflection list is; the distances and
the widths are computed from the parameters at every evaluation.

This is a second compiled class beside :class:`~rietx.model.forward.CompiledModel`
and :class:`~rietx.model.forward_tof.CompiledTOFModel`.  It answers what
:mod:`rietx.model.rows` asks, and has no angle, wavelength or reflection.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import get_args

import gemmi
import numpy as np

from .. import _atom_paths
from ..crystallography.adp import (
    U_NAMES,
    cartesian_basis,
    reciprocal_axis_lengths,
    ustar_from_ucif,
)
from ..crystallography.cif import OCCUPANCY_TOLERANCE
from ..crystallography.structure_factor import compile_phase_sites
from ..crystallography.symmetry import (
    DUPLICATE_COORD_TOL,
    _group_arrays,
    group_key,
    resolve_group,
    site_orbit,
)
from ..optimize.lapack import eigvalsh
from ..schemas.common import check_choice
from ..schemas.pdf import PDFData, PDFInstrument, PDFPeakShape
from .restraints import (
    CompiledRestraints,
    _item_paths,
    resolve_phase_restraints,
    restraint_residual,
)

#: Half-width of a peak in σ: past it a Gaussian is under one part in 2⁵².
TAIL = math.sqrt(-2.0 * math.log(np.finfo(np.float64).eps))
#: Two atoms listed closer than this (Å) are alternatives on one site, and
#: atoms this close whose occupancies say both are there are refused: the
#: shortest bond there is, H-H in H2, is 0.741 Å (Huber & Herzberg 1979,
#: *Constants of Diatomic Molecules*).
SAME_SITE = 0.7
_CELL = ("a", "b", "c", "alpha", "beta", "gamma")
#: Rows of pairs worked on at once, which bounds the memory they need and no answer.
_ROWS = 2**16


@dataclass
class PairTable:
    """One row per orbit of neighbours, frozen for a stage.

    ``i`` is the atom of the asymmetric unit the pairs start from, ``image``
    the symmetry image their end is on and ``shift`` its lattice translation,
    for one member of the orbit.  ``count`` is the pairs per cell the row
    stands for: the orbit's size times the sites ``i`` has in the cell.
    ``codes`` holds, per atom ``i``, the orbits' own integer names, so a later
    list can be compared with this one.

    The rows go up as the cube of the range, to millions, so each column is as
    narrow as its numbers allow: :func:`_orbit_codes` packs a shift in 12 bits.
    """

    i: np.ndarray
    image: np.ndarray
    shift: np.ndarray
    count: np.ndarray
    codes: list[np.ndarray]


@dataclass
class _Sites:
    """The asymmetric unit's symmetry, fixed for a stage.

    ``rot`` and ``tran`` place every atom of the cell: image ``k`` is
    ``rot[k] @ x[of[k]] + tran[k]``.  ``fix_rot`` and ``fix_tran``, one pair of
    arrays per atom, are the operations that leave that atom where it is.
    """

    rot: np.ndarray
    tran: np.ndarray
    of: np.ndarray
    fix_rot: list[np.ndarray]
    fix_tran: list[np.ndarray]
    multiplicity: np.ndarray

    def onto_positions(self, x: np.ndarray) -> np.ndarray:
        """Each coordinate averaged over its site's operations.

        A coordinate written to four decimals is not on its special position,
        and the pairs of one orbit would then differ in length.
        """
        return np.array([(r @ p + t).mean(axis=0) for r, t, p
                         in zip(self.fix_rot, self.fix_tran, x, strict=True)])


def _compile_symmetry(phase) -> _Sites:
    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    _, all_rot, all_tran = _group_arrays(group_key(sg))
    rot, tran, of, fix_rot, fix_tran, mult = [], [], [], [], [], []
    for j, atom in enumerate(phase.atoms):
        x = np.array([atom.x.value, atom.y.value, atom.z.value])
        orbit = site_orbit(sg, x)
        # the same position, on the branch of the lattice the coordinate is on
        here = orbit.position + np.rint(x - orbit.position)
        r, t = all_rot[orbit.stabilizer_ops], all_tran[orbit.stabilizer_ops]
        fix_rot.append(r)
        fix_tran.append(t - np.rint(r @ here + t - here))
        rot.append(orbit.rot)
        tran.append(orbit.tran)
        of += [j] * orbit.multiplicity
        mult.append(orbit.multiplicity)
    return _Sites(np.concatenate(rot), np.concatenate(tran), np.array(of), fix_rot,
                  fix_tran, np.array(mult))


def _neighbours(sites: _Sites, x: np.ndarray, m: np.ndarray, i: int, radius: float):
    """``(image, shift)`` of every atom that coexists with atom ``i`` within ``radius``.

    An atom closer than :data:`SAME_SITE` is left out: atom ``i`` itself, a
    second element listed on its site, or the other half of a site split in
    two.  A site holds one of its alternatives at a time.
    """
    start = np.einsum("kab,kb->ka", sites.rot, x[sites.of]) + sites.tran - x[i]
    # the sphere's reach along each axis: |Δ_a| = |a* · Δ| ≤ |a*| radius
    reach = radius * np.linalg.norm(np.linalg.inv(m), axis=1)
    n = np.ceil(reach + np.abs(start).max(axis=0)).astype(np.int64)
    grid = np.stack(np.meshgrid(*(np.arange(-k, k + 1) for k in n), indexing="ij"),
                    axis=-1).reshape(-1, 3)
    lattice = grid @ m.T
    images, shifts = [], []
    block = max(1, 10**6 // len(grid))
    for k in range(0, len(start), block):
        d2 = ((start[k:k + block] @ m.T)[:, None, :] + lattice[None, :, :])
        d2 = np.einsum("kna,kna->kn", d2, d2)
        near, to = np.nonzero((d2 <= radius**2) & (d2 >= SAME_SITE**2))
        images.append(near + k)
        shifts.append(grid[to])
    return np.concatenate(images), np.concatenate(shifts)


def _operation_codes(rot: np.ndarray, tran: np.ndarray) -> np.ndarray:
    """One integer per operation, the same for two that differ by a lattice vector."""
    parts = np.column_stack([np.rint(rot).reshape(-1, 9).astype(np.int64) + 8,
                             np.rint(tran * gemmi.Op.DEN).astype(np.int64) % gemmi.Op.DEN])
    code = np.zeros(len(parts), dtype=np.int64)
    for k, part in enumerate(parts.T):
        code = code * (16 if k < 9 else gemmi.Op.DEN) + part
    return code


def _orbit_codes(sites: _Sites, i: int, image: np.ndarray, shift: np.ndarray) -> np.ndarray:
    """One integer per neighbour, equal for two of them exactly when an
    operation that fixes atom ``i`` takes one to the other.

    The operations act on ``(image, shift)`` in integers.  Which image one
    takes another to is read off the operations and never off the coordinates,
    since two images of an atom may lie on one point.
    """
    half = 2**11      # a shift of up to 2047 cells along an axis, and 2²⁷ images
    base = 2 * half

    def pack(k, n):
        n = n + half
        return ((k * base + n[:, 0]) * base + n[:, 1]) * base + n[:, 2]

    best = pack(image, shift)
    if len(sites.fix_rot[i]) == 1:
        return best
    # an image after any operation that fixes its atom is that image still
    orbits = []
    for j, (fix_rot, fix_tran) in enumerate(zip(sites.fix_rot, sites.fix_tran, strict=True)):
        k = np.flatnonzero(sites.of == j)
        tran = (np.einsum("kab,sb->ksa", sites.rot[k], fix_tran)
                + sites.tran[k][:, None]).reshape(-1, 3)
        code = _operation_codes(np.einsum("kab,sbc->ksac", sites.rot[k], fix_rot), tran)
        order = np.argsort(code)
        orbits.append((k, code[order], np.repeat(k, len(fix_rot))[order], tran[order]))
    for r, t in zip(sites.fix_rot[i], sites.fix_tran[i], strict=True):
        to = np.empty(len(sites.of), dtype=np.int64)
        step = np.empty((len(sites.of), 3), dtype=np.int64)
        for k, code, images, tran in orbits:
            moved = sites.tran[k] @ r.T + t
            at = np.searchsorted(code, _operation_codes(r @ sites.rot[k], moved))
            to[k], step[k] = images[at], np.rint(moved - tran[at])
        turn = np.rint(r).astype(np.int64)
        best = np.minimum(best, pack(to[image], step[image] + shift @ turn.T))
    return best


def _refuse_overlaps(phase, sites: _Sites, x: np.ndarray, m: np.ndarray, occ: np.ndarray) -> None:
    """Refuse two atoms closer than any bond that are both there.

    Several elements on one position are a solid solution whatever their sum
    is, and are left to the caller.
    """
    for i, atom in enumerate(phase.atoms):
        delta = np.einsum("kab,kb->ka", sites.rot, x[sites.of]) + sites.tran - x[i]
        delta = delta - np.rint(delta)
        d = np.linalg.norm(delta @ m.T, axis=1)
        both = occ[i] + occ[sites.of] > 1 + OCCUPANCY_TOLERANCE
        apart = np.abs(delta).max(axis=1) > DUPLICATE_COORD_TOL
        hit = np.flatnonzero((d < SAME_SITE) & both & apart & (occ[sites.of] > 0) & (occ[i] > 0))
        if len(hit):
            k = hit[np.argmin(d[hit])]
            other = phase.atoms[sites.of[k]]
            raise ValueError(
                f"atoms {atom.label} and {other.label} are {d[k]:.3g} Å apart, closer than any "
                f"bond ({SAME_SITE:g} Å), and their occupancies, {occ[i]:g} and "
                f"{occ[sites.of[k]]:g}, say both are there. Move them apart, or give the "
                f"halves of a split site occupancies that sum to 1 or less")


def _build_pairs(sites: _Sites, x: np.ndarray, m: np.ndarray, radius: float) -> PairTable:
    rows_i, rows_k, rows_n, rows_c, codes = [], [], [], [], []
    for i, mult in enumerate(sites.multiplicity):
        image, shift = _neighbours(sites, x, m, i, radius)
        code, first, count = np.unique(_orbit_codes(sites, i, image, shift),
                                       return_index=True, return_counts=True)
        rows_i.append(np.full(len(first), i, dtype=np.int32))
        rows_k.append(image[first].astype(np.int32))
        rows_n.append(shift[first].astype(np.int16))
        rows_c.append(count * mult)
        codes.append(code)
    return PairTable(np.concatenate(rows_i), np.concatenate(rows_k),
                     np.concatenate(rows_n), np.concatenate(rows_c), codes)


def _add_peaks(out: np.ndarray, r: np.ndarray, row: np.ndarray, area: np.ndarray,
               centre: np.ndarray, sigma: np.ndarray) -> None:
    """Add area·exp(−(r−d)²/2σ²)/√(2πσ²) per pair class to ``out[row]``.

    The Gaussian peak of Proffen & Billinge (1999, J. Appl. Cryst. 32,
    572-575, § 2), each over its own window of ``r``.
    """
    lo = np.searchsorted(r, centre - TAIL * sigma)
    size = np.searchsorted(r, centre + TAIL * sigma, side="right") - lo
    seen = np.flatnonzero(size > 0)
    # a million points of the windows at a time, so a long range costs no memory
    ends = np.cumsum(size[seen])
    for part in np.split(seen, np.searchsorted(ends, np.arange(10**6, ends[-1], 10**6))
                         if len(seen) else []):
        n = size[part]
        owner = np.repeat(np.arange(len(part)), n)
        at = np.arange(len(owner)) - np.repeat(np.cumsum(n) - n, n) + lo[part][owner]
        z = (r[at] - centre[part][owner]) / sigma[part][owner]
        height = area[part] / (math.sqrt(2 * math.pi) * sigma[part])
        out += np.bincount(row[part][owner] * out.shape[1] + at,
                           weights=np.exp(-0.5 * z * z) * height[owner],
                           minlength=out.size).reshape(out.shape)


@dataclass
class CompiledPDFModel:
    """One phase against one G(r), frozen for a stage.

    :meth:`evaluate` takes the decoded values of a
    :class:`~rietx.params.pdf.PDFParameterTable`.
    """

    r: np.ndarray
    y_obs: np.ndarray
    sigma: np.ndarray | None
    sites: _Sites
    pairs: PairTable
    b_coh: np.ndarray
    #: the sites' species, and the species pair of every row of ``pairs``
    species: list[str]
    species_pairs: list[tuple[int, int]]
    #: what every path of each site starts with, in the sites' order
    atom_bases: tuple[str, ...]
    aniso: list[bool]
    peak_shape: str
    rcut: float | None
    #: rows whose pair is inside ``rcut``, decided at the starting distances
    inside: np.ndarray
    has_terms: bool
    has_diameter: bool
    restraints: CompiledRestraints | None = None
    bkg_penalty: None = None
    pawley: None = None
    origin: None = None

    # -- what ``model.rows`` asks -------------------------------------
    @property
    def n_points(self) -> int:
        return len(self.r)

    def penalty_residual(self, values: dict) -> None:
        return None

    def restraint_residual(self, values: dict) -> np.ndarray | None:
        return None if self.restraints is None else restraint_residual(self.restraints, values)

    def origin_residual(self, values: dict) -> None:
        return None

    def __getattr__(self, name: str):
        if name in ("tt", "tt_min", "tt_max", "wavelength", "line_wavelengths", "phases"):
            raise ValueError(
                f"CompiledPDFModel.{name}: this model is a pair distribution function on "
                f"a grid of distances, so it has no angle, wavelength or reflection. "
                f"Use .r for the axis and .n_points for its length.")
        raise AttributeError(f"CompiledPDFModel has no attribute {name!r}")

    # -- the crystal at one set of values ------------------------------
    def _cell(self, values: dict) -> tuple[float, ...]:
        return tuple(float(values[f"phases.0.cell.{n}"]) for n in _CELL)

    def _of_atoms(self, values: dict, name: str) -> np.ndarray:
        return np.array([values[f"{base}.{name}"] for base in self.atom_bases], dtype=np.float64)

    def positions(self, values: dict) -> np.ndarray:
        """Fractional coordinates of the asymmetric unit, one row per atom."""
        return self.sites.onto_positions(np.stack(
            [self._of_atoms(values, c) for c in "xyz"], axis=1))

    def _displacements(self, values: dict, m: np.ndarray) -> np.ndarray:
        """U* of each atom of the asymmetric unit, isotropic ones included."""
        astar, inverse = reciprocal_axis_lengths(*self._cell(values)), np.linalg.inv(m)
        return np.array([
            ustar_from_ucif([values[f"{base}.{n}"] for n in U_NAMES], astar)
            if aniso else
            values[f"{base}.biso"] / (8 * np.pi**2) * inverse @ inverse.T
            for base, aniso in zip(self.atom_bases, self.aniso, strict=True)])

    def distances_and_spreads(self, values: dict) -> tuple[np.ndarray, np.ndarray]:
        """Each row's distance (Å), and σ′² (Å²): the mean-square displacement of
        its two atoms along the line between them."""
        m = cartesian_basis(*self._cell(values))
        x, u = self.positions(values), self._displacements(values, m)
        d, spread = np.empty(len(self.pairs.i)), np.empty(len(self.pairs.i))
        for k in range(0, len(d), _ROWS):    # a row's matrices take 30 times its answer
            rows = slice(k, k + _ROWS)
            d[rows], spread[rows] = self._distances(rows, m, x, u)
        return d, spread

    def _distances(self, rows: slice, m: np.ndarray, x: np.ndarray,
                   u: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """:meth:`distances_and_spreads` of some rows, from the positions ``x``
        and U* ``u`` of the asymmetric unit."""
        s, i, image = self.sites, self.pairs.i[rows], self.pairs.image[rows]
        end = s.of[image]
        rot = s.rot[image]
        line = (np.einsum("kab,kb->ka", rot, x[end]) + s.tran[image] + self.pairs.shift[rows]
                - x[i]) @ m.T
        d = np.linalg.norm(line, axis=1)
        line /= d[:, None]
        # U* transforms as a coordinate does, so an image's tensor is R U* Rᵀ
        far = line @ m
        near = np.einsum("ka,kab,kb->k", far, u[i], far)
        far = np.einsum("kab,ka->kb", rot, far)
        return d, near + np.einsum("ka,kab,kb->k", far, u[end], far)

    def variances(self, values: dict, d: np.ndarray, spread: np.ndarray) -> np.ndarray:
        """σ² of each row's peak (Å²): σ′²(1 − δ₁/d − δ₂/d² + Q_broad²d²).

        The δ₂ term is Proffen & Billinge's (1999, J. Appl. Cryst. 32, 572-575,
        eq. 3), δ₁/d the form Jeong et al. (2003, Phys. Rev. B 67, 104301) find
        at high temperature, and the last term the PDFgui manual's, § 5.4.
        Zero or below means the parameters describe no peak; it is returned as
        it is, never raised to a floor.
        """
        q = values["instrument.qbroad"]
        rule = 1.0 + (q * d) ** 2
        if self.has_terms:
            rule = rule - values["phases.0.pdf.delta1"] / d - values["phases.0.pdf.delta2"] / d**2
        out = spread * rule
        if self.rcut is not None:
            out = np.where(self.inside, out * values["phases.0.pdf.sratio"] ** 2, out)
        return out

    def _concentrations(self, values: dict) -> tuple[float, np.ndarray]:
        """Atoms per cell, and each site's share of them."""
        content = self._of_atoms(values, "occ") * self.sites.multiplicity
        total = float(content.sum())
        return total, content / total if total else content

    def _areas(self, values: dict) -> np.ndarray:
        """Each row's pairs per atom of the cell, occupancies multiplied in."""
        occ, p = self._of_atoms(values, "occ"), self.pairs
        n, _ = self._concentrations(values)
        return p.count * occ[p.i] * occ[self.sites.of[p.image]] / n

    def partials(self, values: dict, r: np.ndarray) -> np.ndarray | None:
        """(1/N) Σ P on ``r``, one row per pair of species and no scattering in
        it, or ``None`` when some width is zero or below.

        Eq. 2 of Proffen & Billinge (1999, J. Appl. Cryst. 32, 572-575) before
        its scattering factors.  ``"debye"`` is the sine transform of the
        Debye equation's sin(Qd)/d (Farrow & Billinge, 2009, Acta Cryst. A65,
        232-239, § 2), which is odd in r and so has a second peak at −d.
        """
        d, spread = self.distances_and_spreads(values)
        variance = self.variances(values, d, spread)
        area = self._areas(values)
        there = area != 0      # an empty site has no pairs to draw
        d, variance, area, row = (v[there] for v in (d, variance, area, self._pair_of_row))
        if not (variance > 0).all():
            return None
        sigma = np.sqrt(variance)
        out = np.zeros((len(self.species_pairs), len(r)))
        if self.peak_shape == "debye":
            _add_peaks(out, r, row, area / d, d, sigma)
            _add_peaks(out, r, row, -area / d, -d, sigma)
            return out
        _add_peaks(out, r, row, area, d, sigma)
        return np.divide(out, r, out=np.zeros_like(out), where=r > 0)

    def __post_init__(self) -> None:
        names = sorted(set(self.species))
        index = np.array([names.index(s) for s in self.species])
        a, b = index[self.pairs.i], index[self.sites.of[self.pairs.image]]
        lookup = np.zeros((max(index) + 1,) * 2, dtype=np.int64)
        for k, (p, q) in enumerate(self.species_pairs):
            lookup[p, q] = lookup[q, p] = k
        self._pair_of_row = lookup[a, b]
        self._species_of_site = index
        self._names = names

    def envelope(self, values: dict, r: np.ndarray) -> np.ndarray:
        """The instrument's damping times the particle's shape, on ``r``.

        exp(−(r Q_damp)²/2) is Toby & Egami's (1992, Acta Cryst. A48, 336-346,
        eq. 22) and 1 − 3r/2D + r³/2D³ a sphere's γ₀(r) (Farrow & Billinge,
        2009, Acta Cryst. A65, 232-239, § 4.2).
        """
        out = np.exp(-0.5 * (r * values["instrument.envelope.qdamp"]) ** 2)
        if self.has_diameter:
            x = r / values["phases.0.pdf.spdiameter"]
            out = out * np.where(x < 1, 1 - 1.5 * x + 0.5 * x**3, 0.0)
        return out

    def evaluate(self, values: dict, intens=None) -> np.ndarray:
        """G(r) on the data's grid; NaN throughout where a peak has no width.

        ``intens`` is the argument :mod:`rietx.model.rows` passes for extracted
        intensities, which this model has none of.
        """
        partials = self.partials(values, self.r)
        if partials is None:
            return np.full(len(self.r), np.nan)
        n, share = self._concentrations(values)
        b = np.zeros(len(self._names))
        b[self._species_of_site] = self.b_coh
        mean = float(share @ self.b_coh)
        weight = np.array([b[p] * b[q] for p, q in self.species_pairs]) / mean**2
        volume = abs(np.linalg.det(cartesian_basis(*self._cell(values))))
        g = weight @ partials - 4 * np.pi * self.r * n / volume
        return values["instrument.scale"] * self.envelope(values, self.r) * g

    # -- is the frozen list still the right one? -----------------------
    def radius(self, values: dict) -> float:
        """How far a pair can be and still put its peak on the grid (Å).

        No pair spreads by more than twice the largest displacement, so its σ
        is at most √(2U(1 + Q_broad²R²)) at a distance R, times ``sratio``
        where that widens, and R is where that peak's tail ends on the last
        point.
        """
        m = cartesian_basis(*self._cell(values))
        largest = eigvalsh(m @ self._displacements(values, m) @ m.T).max()
        reach = TAIL**2 * 2 * max(float(largest), 0.0)
        if self.rcut is not None:
            reach *= max(1.0, values["phases.0.pdf.sratio"]) ** 2
        last, broad = float(self.r[-1]), reach * values["instrument.qbroad"] ** 2
        if broad >= 1:
            raise ValueError(
                f"instrument.qbroad = {values['instrument.qbroad']:g} Å⁻¹ with displacements "
                f"up to U = {largest:.3g} Å² widens a peak faster than its distance grows, so "
                f"every pair of the crystal reaches the fitted range. Give a smaller qbroad")
        return (last + math.sqrt(last**2 - (1 - broad) * (last**2 - reach))) / (1 - broad)

    def missing_pairs(self, values: dict) -> int:
        """Orbits of pairs that reach the grid at ``values`` and have no row.

        The list is made at the starting values.  A cell that shrinks or a
        width that grows brings pairs in from outside; the next compile, at the
        refined values, lists them.
        """
        x, m = self.positions(values), cartesian_basis(*self._cell(values))
        out = 0
        for i, known in enumerate(self.pairs.codes):
            image, shift = _neighbours(self.sites, x, m, i, self.radius(values))
            now = np.unique(_orbit_codes(self.sites, i, image, shift))
            out += len(np.setdiff1d(now, known, assume_unique=True))
        return out


#: What a phase can declare that the PDF path has no code for, and the off value.
_NOT_YET = (("rigid_bodies", []), ("distortion_modes", None), ("parent_cell", None))


def _refuse(structure, instrument: PDFInstrument, data: PDFData) -> None:
    """Refuse what would otherwise be computed as something else."""
    if not isinstance(data, PDFData):
        raise ValueError(f"a PDF model takes the PDFData that read_pdf returns, and was "
                         f"given a {type(data).__name__}")
    if not isinstance(instrument, PDFInstrument):
        raise ValueError(f"a G(r) needs a PDFInstrument, and was given a "
                         f"{type(instrument).__name__}, whose terms describe a "
                         f"diffraction pattern")
    kind = instrument.kind.removeprefix("pdf_")
    if data.record.radiation not in (None, kind):
        raise ValueError(f"the data's header says {data.record.radiation} and the instrument "
                         f"is {instrument.kind!r}; give the instrument the data's radiation")
    if kind == "xray":
        raise ValueError("instrument.kind='pdf_xray' is not computed yet, because an atom's "
                         "X-ray scattering changes with Q; 'pdf_neutron' is")
    if instrument.qbroad_form is None and instrument.qbroad.value != 0:
        raise ValueError(f"instrument.qbroad = {instrument.qbroad.value:g} with qbroad_form=None: "
                         f"the number has two published meanings; state qbroad_form")
    if instrument.qbroad_form == "additive":
        raise ValueError("qbroad_form='additive' is not computed yet; 'multiplicative' is")
    if len(structure.phases) != 1:
        raise ValueError(f"a PDF model takes one phase, and the structure has "
                         f"{len(structure.phases)}")
    phase = structure.phases[0]
    if phase.intensities != "structure":
        raise ValueError(f"phases.0.intensities={phase.intensities!r}: G(r) is computed from "
                         f"atoms; set it to 'structure' and give the phase its atoms")
    for name, off in _NOT_YET:
        if getattr(phase, name) != off:
            raise ValueError(f"phases.0.{name}: a PDF model does not place atoms from it yet. "
                             f"Give the phase its atoms without {name}")
    if phase.floating_origin == "centroid":
        raise ValueError("phases.0.floating_origin='centroid' weights the atoms by a "
                         "diffraction pattern; use 'hold' for a G(r)")
    if kind == "neutron" and any(a.moment is not None for a in phase.atoms):
        raise ValueError("a magnetic moment adds pairs of its own to a neutron G(r), which are "
                         "not computed yet; remove the moments, or fit a range they do not reach")
    if structure.restraints:
        raise ValueError("structure.restraints are not read by a PDF model yet; put a bond, "
                         "angle or value restraint on the phase")
    if phase.pdf is not None:
        phase.pdf._one_sharpening()     # an in-place change ran no validator


def _moved_to(phase, model: CompiledPDFModel, values: dict):
    """The phase with its atoms where ``values`` has them, for a restraint to find
    its nearest images from."""
    if not phase.restraints:
        return phase
    at = {c: model._of_atoms(values, c) for c in "xyz"}
    return phase.model_copy(update={"atoms": [
        atom.model_copy(update={c: getattr(atom, c).model_copy(update={"value": float(at[c][j])})
                                for c in "xyz"})
        for j, atom in enumerate(phase.atoms)]})


def compile_pdf_model(structure, instrument: PDFInstrument, data: PDFData, *,
                      values: dict, peak_shape: PDFPeakShape = "debye") -> CompiledPDFModel:
    """Freeze the pairs of ``structure`` that reach ``data``'s grid.

    ``values`` is what a :class:`~rietx.params.pdf.PDFParameterTable` decodes
    at the start of the stage, and the model is compiled there.

    ``peak_shape`` is the peak of one pair.  ``"debye"`` is
    [N(r − d) − N(r + d)]/d, the transform of Debye's sin(Qd)/Qd with a
    Debye-Waller factor.  ``"pdffit"`` is N(r − d)/r, which PDFgui draws.
    They differ by up to 0.6 σ/d of a peak's height, where σ is the peak's width.

    ``rcut`` divides the pairs by their distance at ``values``, and a pair
    keeps its side until the next compile.

    Raises ``ValueError`` prefixed ``PDF_WIDTH_NONPOSITIVE`` when some pair has
    σ² ≤ 0 at ``values``.
    """
    check_choice("peak_shape", peak_shape, get_args(PDFPeakShape))
    _refuse(structure, instrument, data)
    phase = structure.phases[0]
    symmetry = _compile_symmetry(phase)
    compiled = compile_phase_sites(phase, neutron=True)
    names = sorted(set(compiled.species))
    empty = np.zeros(0, dtype=np.int64)
    rcut = None if phase.pdf is None else phase.pdf.rcut
    model = CompiledPDFModel(
        r=data.r_values(), y_obs=data.g_values(), sigma=data.sig(), sites=symmetry,
        pairs=PairTable(empty, empty, empty.reshape(0, 3), empty, []),
        b_coh=compiled.b_coh, species=compiled.species,
        species_pairs=[(a, b) for a in range(len(names)) for b in range(a, len(names))],
        atom_bases=_atom_paths.bases(0, phase.atoms),
        aniso=compiled.aniso, peak_shape=peak_shape, rcut=rcut,
        inside=np.zeros(0, dtype=bool), has_terms=phase.pdf is not None,
        has_diameter=phase.pdf is not None and phase.pdf.spdiameter is not None)
    cell = model._cell(values)
    _refuse_overlaps(phase, symmetry, model.positions(values), cartesian_basis(*cell),
                     model._of_atoms(values, "occ"))
    model.pairs = _build_pairs(symmetry, model.positions(values), cartesian_basis(*cell),
                               model.radius(values))
    model.__post_init__()
    d, spread = model.distances_and_spreads(values)
    if rcut is not None:
        model.inside = d < rcut
    items = resolve_phase_restraints(_moved_to(phase, model, values), 0, compiled, cell)
    for item in items:
        unknown = [p for p in _item_paths(item) if p not in values]
        if unknown:
            raise ValueError(f"a restraint reads {unknown[0]}, which a G(r) does not depend "
                             f"on and a PDF fit has no row for; drop the restraint")
    model.restraints = CompiledRestraints(items, []) if items else None
    content, share = model._concentrations(values)
    if not content > 0:
        raise ValueError("every atom of phases.0 has an occupancy of 0, so the cell is empty "
                         "and has no G(r)")
    mean = share @ model.b_coh
    if abs(mean) < 1e-6 * np.abs(model.b_coh).max():
        raise ValueError("the scattering lengths of phases.0 average to zero at these "
                         "occupancies, and G(r) is divided by that average squared; a "
                         "null-scattering composition has no G(r) in this normalisation")
    variance = np.where(model._areas(values) != 0, model.variances(values, d, spread), np.inf)
    if len(d) and not (variance > 0).all():
        k = int(np.argmin(variance))
        a, b = (phase.atoms[j].label for j in (model.pairs.i[k],
                                               symmetry.of[model.pairs.image[k]]))
        raise ValueError(
            f"PDF_WIDTH_NONPOSITIVE: the pair {a}-{b} at {d[k]:.4g} Å has a mean-square width "
            f"of {variance[k]:.3g} Å², and {int((variance <= 0).sum())} of {len(d)} rows of "
            f"pairs are at or below zero, so there is no peak to draw. The atoms' "
            f"displacements along the pair give {spread[k]:.3g} Å²; delta1, delta2 and sratio "
            f"scale that. Raise the displacements above zero, or lower delta1 or delta2")
    return model
