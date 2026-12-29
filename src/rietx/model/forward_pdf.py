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

**The model ends where the data do, in Q.**  Data stop at a cutoff Q_max, which
leaves ripples in G(r), and an X-ray form factor changes with Q, which gives
each pair of species a peak shape of its own.  Both are multiplications in Q.
So the pairs of each two species are summed on a grid of r, taken to Q, weighted
by f_a f_b/⟨f⟩² there (Keen, J. Appl. Cryst. 34, 172-177, 2001, eqs 55 to 61),
and brought back by the sum :func:`~rietx.model.pdf_transform.transform_sq`
makes, with the data's own cutoffs, rule and window.  Both steps are plain sums
over sines at the points wanted, so there is no Fourier grid to pad.

This is a second compiled class beside :class:`~rietx.model.forward.CompiledModel`
and :class:`~rietx.model.forward_tof.CompiledTOFModel`.  It answers what
:mod:`rietx.model.rows` asks, and has no angle, wavelength or reflection.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import NamedTuple, get_args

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
from ..crystallography.scattering import f0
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
from ..schemas.pdf import PDFData, PDFInstrument, PDFPeakShape, PDFWeighting
from .pdf_transform import _even, _weights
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
#: The narrowest peak there is (Å).  A pair of atoms cannot be stiller than its
#: zero-point motion, whose σ is 0.016 Å for the two heaviest atoms there are on
#: one of the stiffest bonds there is.
NARROWEST = 0.01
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


class SiteSplit(NamedTuple):
    """The operations that put one atom in the cell, and those that leave it where
    it is, each a rotation and a translation per operation."""

    rot: np.ndarray
    tran: np.ndarray
    fix_rot: np.ndarray
    fix_tran: np.ndarray


def site_splits(phase) -> list[SiteSplit]:
    """Each atom's :class:`SiteSplit`, decided from its coordinates."""
    sg = resolve_group(phase.space_group, phase.symmetry_operations)
    _, all_rot, all_tran = _group_arrays(group_key(sg))
    out = []
    for atom in phase.atoms:
        x = np.array([atom.x.value, atom.y.value, atom.z.value])
        orbit = site_orbit(sg, x)
        # the same position, on the branch of the lattice the coordinate is on
        here = orbit.position + np.rint(x - orbit.position)
        r, t = all_rot[orbit.stabilizer_ops], all_tran[orbit.stabilizer_ops]
        out.append(SiteSplit(orbit.rot, orbit.tran, r, t - np.rint(r @ here + t - here)))
    return out


def _compile_symmetry(splits: list[SiteSplit]) -> _Sites:
    rot, tran, fix_rot, fix_tran = (list(part) for part in zip(*splits, strict=True))
    count = np.array([len(r) for r in rot])
    return _Sites(np.concatenate(rot), np.concatenate(tran), np.repeat(np.arange(len(rot)), count),
                  fix_rot, fix_tran, count)


def _neighbours(sites: _Sites, x: np.ndarray, m: np.ndarray, i: int, radius: np.ndarray):
    """``(image, shift)`` of every atom that coexists with atom ``i``, each atom of
    the phase within its own ``radius``.

    An atom closer than :data:`SAME_SITE` is left out: atom ``i`` itself, a
    second element listed on its site, or the other half of a site split in
    two.  A site holds one of its alternatives at a time.
    """
    start = np.einsum("kab,kb->ka", sites.rot, x[sites.of]) + sites.tran - x[i]
    # the whole cells between the two, which a coordinate may have any number of
    cells = np.rint(start)
    if np.abs(cells).max() > 1000:
        far = int(np.abs(cells).max(axis=1).argmax())
        raise ValueError(f"atoms {i} and {sites.of[far]} of the phase, counted from 0, are "
                         f"{np.abs(cells).max():.3g} cells away from each other. If a fit led "
                         f"here, the data do not hold the position. Give coordinates "
                         f"between 0 and 1, and hold it")
    start = start - cells
    # the sphere's reach along each axis: |Δ_a| = |a* · Δ| ≤ |a*| radius
    reach = radius.max() * np.linalg.norm(np.linalg.inv(m), axis=1)
    n = np.ceil(reach + 0.5).astype(np.int64)
    grid = np.stack(np.meshgrid(*(np.arange(-k, k + 1) for k in n), indexing="ij"),
                    axis=-1).reshape(-1, 3)
    lattice = grid @ m.T
    images, shifts = [], []
    block, furthest = max(1, 10**6 // len(grid)), radius[sites.of, None]**2
    for k in range(0, len(start), block):
        d2 = ((start[k:k + block] @ m.T)[:, None, :] + lattice[None, :, :])
        d2 = np.einsum("kna,kna->kn", d2, d2)
        near, to = np.nonzero((d2 <= furthest[k:k + block]) & (d2 >= SAME_SITE**2))
        images.append(near + k)
        shifts.append(grid[to] - cells[near + k].astype(np.int64))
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
            if other is atom:
                raise ValueError(
                    f"atom {atom.label} is {d[k]:.3g} Å from its own symmetry image, closer than "
                    f"any bond ({SAME_SITE:g} Å), and its occupancy, {occ[i]:g}, says both are "
                    f"there. Put it on the special position between them, or give it an "
                    f"occupancy of at most 1 over the number of its images there")
            raise ValueError(
                f"atoms {atom.label} and {other.label} are {d[k]:.3g} Å apart, closer than any "
                f"bond ({SAME_SITE:g} Å), and their occupancies, {occ[i]:g} and "
                f"{occ[sites.of[k]]:g}, say both are there. Move them apart, or give the "
                f"halves of a split site occupancies that sum to 1 or less")


def _build_pairs(sites: _Sites, x: np.ndarray, m: np.ndarray, radius: np.ndarray) -> PairTable:
    rows_i, rows_k, rows_n, rows_c, codes = [], [], [], [], []
    for i, mult in enumerate(sites.multiplicity):
        image, shift = _neighbours(sites, x, m, i, radius[i])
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


class _Sines:
    """The matrix sin(Qr)·w(Q), one row per r and one column per Q, held as two
    short ones.

    Written out it goes up with the range in both directions, to 0.3 GB at
    100 Å and four times that at 200.  On an even grid each r is a coarse step
    R and a fine one ρ, about √n of each, and sin Q(R + ρ) is
    sin QR·cos Qρ + cos QR·sin Qρ.  So ``x @ s`` sums over r and ``f @ s.T``
    over Q without the matrix, and give its products to their rounding.
    """

    __array_ufunc__ = None      # an array on the left leaves ``@`` to this class

    def __init__(self, r: np.ndarray, q: np.ndarray, weight) -> None:
        fine = math.ceil(math.sqrt(len(r)))
        far, near = np.outer(r[::fine], q), np.outer(r[:fine] - r[0], q)
        self.far, self.near = (np.sin(far), np.cos(far)), (np.sin(near), np.cos(near))
        self.n, self.weight, self.over_q = len(r), weight, False

    @property
    def T(self) -> _Sines:      # noqa: N802 - numpy's name for it
        out = copy.copy(self)
        out.over_q = not self.over_q
        return out

    def __rmatmul__(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        (far, far_c), (near, near_c) = self.far, self.near
        if self.over_q:
            x = (x * self.weight)[..., None, :]
            out = (x * far) @ near_c.T + (x * far_c) @ near.T
            return out.reshape(*out.shape[:-2], -1)[..., :self.n]
        whole = np.zeros((*x.shape[:-1], len(far) * len(near)))
        whole[..., :self.n] = x
        whole = whole.reshape(*x.shape[:-1], len(far), len(near))
        return ((whole @ near_c) * far + (whole @ near) * far_c).sum(axis=-2) * self.weight


def _sine_matrix(r: np.ndarray, q: np.ndarray, weight) -> _Sines | np.ndarray:
    """sin(Qr)·w(Q) as :class:`_Sines` where ``r`` is even to its rounding, and
    written out where it is not."""
    fine = math.ceil(math.sqrt(len(r)))
    apart = np.add.outer(r[::fine], r[:fine] - r[0]).ravel()[:len(r)] - r
    if np.abs(apart).max() <= 4 * np.spacing(r[-1]):
        return _Sines(r, q, weight)
    return np.sin(np.outer(r, q)) * weight


class _AfterPolynomial:
    """``f @ s`` is ``f @ back`` once the polynomial of the reduction is off ``f``."""

    __array_ufunc__ = None      # as in ``_Sines``

    def __init__(self, polynomial, back) -> None:
        self.polynomial, self.back = polynomial, back

    def __rmatmul__(self, f: np.ndarray) -> np.ndarray:
        return (f - self.polynomial.polynomial(f)[0]) @ self.back


@dataclass
class _QStep:
    """The passage from r to Q and back, frozen for a stage.

    ``r`` is the inner grid, fine enough for a peak of σ = ``finest`` (Å).
    ``into`` is sin(Qr) times the weights of the sum over it, one column per
    Q; ``back`` is (2/π)·ΔQ·M·sin(Qr), one row per Q and one column per point of
    the data, less the polynomial of a reduction where there was one; ``f`` is
    each species' scattering at each Q, in the order of the model's species.
    ``widest`` is the widest step of the points the transform summed.
    """

    q: np.ndarray
    f: np.ndarray
    back: _Sines | _AfterPolynomial | np.ndarray
    finest: float
    r: np.ndarray
    into: _Sines | np.ndarray
    widest: float


def _inner_grid(sigma: float, end: float, qmax: float) -> tuple[float, np.ndarray]:
    """``(finest, r)``: midpoints out to ``end`` for peaks down to half of ``sigma``.

    A Gaussian of width σ has nothing past Q = TAIL/σ, so midpoints in steps of
    2π/(Q_max + TAIL/σ) sum it exactly.  Only the end of the crystal, which is
    wherever the caller put it, is blurred by a step.  Half of ``sigma`` is
    rounded down to a power of two, so that a compile at nearby values lays the
    same grid.
    """
    finest = max(NARROWEST, 2.0 ** math.floor(math.log2(sigma / 2)))
    n = math.ceil(end * (qmax + TAIL / finest) / (2 * math.pi))
    return finest, (np.arange(n) + 0.5) * (end / n)


def _q_points(record, reach: float, q: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
    """The Q of the data's transform and the weight of each, window included.

    A G(r) that :func:`~rietx.model.pdf_transform.transform_sq` made is a sum
    over points of an S(Q), and the model sums over the same: ``q`` where the
    caller has them, and ``record.n_q`` even steps where they were even.  Any
    other G(r) says its cutoffs alone, and the model takes the integral between
    them, by Gauss-Legendre panels fine enough for sin(Qr) up to ``reach``.
    """
    low, high = record.qmin, record.qmax
    window = record.window or "none"
    if record.rule is not None:
        if q is None:
            q = np.linspace(low, high, record.n_q)
        return q, _weights(q, record.rule, window)
    x, w = np.polynomial.legendre.leggauss(32)
    ends = np.linspace(low, high, math.ceil((high - low) * reach / 32) + 1)
    half = (ends[1:, None] - ends[:-1, None]) / 2
    q = (ends[:-1, None] + half * (1 + x)).ravel()
    w = (half * w).ravel()
    return q, w * np.sinc(q / high) if window == "lorch" else w


def _compile_q_step(model, record, weighting: str, q: np.ndarray | None,
                    narrowest: float, polynomial=None) -> _QStep:
    """The passage to Q for peaks whose narrowest σ is ``narrowest`` at the compile."""
    q, w = _q_points(record, model.end + model.r[-1], q)
    widest = float(np.diff(q).max())
    if polynomial is not None:      # it acts on every point reduced, transformed or not
        every = np.zeros(len(polynomial.q))
        every[np.isin(polynomial.q, q)] = w
        q, w = polynomial.q, every
    if model.b_coh is not None:
        b = dict(zip(model.species, model.b_coh, strict=True))
        f = np.array([np.full(len(q), b[s]) for s in model.names])
    else:
        at = np.zeros(len(q)) if weighting == "f0" else q / (4 * math.pi)
        f = np.array([f0(s, at) for s in model.names])
    finest, r = _inner_grid(narrowest, model.end, q[-1])
    back = _sine_matrix(model.r, q, (2 / np.pi) * w).T
    if polynomial is not None:
        back = _AfterPolynomial(polynomial, back)
    return _QStep(q, f, back, finest, r, _sine_matrix(r, q, 2 * r[0]), widest)


def _checked_points(record, q) -> np.ndarray:
    """``q`` as the points a G(r) was summed over, which its record has to bear out."""
    q = np.asarray(q, dtype=np.float64)
    if record.rule is None:
        raise ValueError("q= is the points of the S(Q) that transform_sq summed, and this G(r)'s "
                         "record.rule is None: it does not say it is such a sum")
    if not (q.ndim == 1 and len(q) > 2 and np.isfinite(q).all() and (np.diff(q) > 0).all()
            and record.n_q in (None, len(q)) and record.q_even in (None, _even(q))
            and np.allclose(q[[0, -1]], [record.qmin, record.qmax], rtol=1e-6, atol=0)):
        steps = {None: "", True: " in even steps", False: " in uneven steps"}[record.q_even]
        ran = f", from {q.flat[0]:g} to {q.flat[-1]:g} Å⁻¹" if q.size else ""
        raise ValueError(f"q= holds {q.size} points{ran}, and this G(r) was summed over "
                         f"{record.n_q or 'some'} rising ones from {record.qmin:g} to "
                         f"{record.qmax:g} Å⁻¹{steps}. Give the points the transform used and no others")
    return q


def _refuse_cutoffs(record, q: np.ndarray | None, extension: float | None) -> None:
    """Refuse a cutoff in Q that is only half stated, or that cannot be."""
    if record.qmin is None or record.qmax is None:
        heads = [f"{name} = {value:g}" for name, value in (
            ("qmin", record.header_qmin), ("qmax", record.header_qmax)) if value is not None]
        said = f" (the header says {' and '.join(heads)})" if heads else ""
        raise ValueError(f"record.qmin = {record.qmin} and record.qmax = {record.qmax}{said}: "
                         "state where the transform began and ended with "
                         "read_pdf(path, qmin=..., qmax=...), qmin=0 if it had no lower limit")
    if record.window is None and (record.corrections or {}).get("dampfq_isa"):
        raise ValueError("the header says F(Q) was damped before the transform, and not by "
                         "which function, so the model cannot do the same; make the G(r) from "
                         "its S(Q) with transform_sq")
    if not 0 <= record.qmin < record.qmax < math.inf:
        raise ValueError(f"record.qmin = {record.qmin:g} and record.qmax = {record.qmax:g}: need "
                         "0 ≤ qmin < qmax in Å⁻¹")
    if record.rule is not None and q is None:
        if record.n_q is None or record.n_q < 3:
            raise ValueError(f"record.rule = {record.rule!r} is a sum over the points of an "
                             f"S(Q), and record.n_q = {record.n_q} does not say how many; "
                             "transform_sq fills in both")
        if record.q_even is None:
            raise ValueError("record.q_even is None, so this G(r) does not say whether the S(Q) "
                             "it was summed over had even steps; transform_sq fills it in, or "
                             "pass the S(Q) as sq=")
        if not record.q_even:
            raise ValueError("this G(r) was summed over an S(Q) in uneven steps, and its record "
                             "holds how many there were and not where; pass the S(Q) as sq=")
    if q is not None:
        _checked_points(record, q)
    if extension is None:
        raise ValueError("this G(r) has a cutoff in Q, so peaks past its last point send ripples "
                         "into it; state how far past it the crystal is carried, "
                         "extension=20.0 for 20 Å")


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
    #: neutron scattering lengths (fm), one per site; ``None`` for X-rays
    b_coh: np.ndarray | None
    #: the sites' species, and the species pair of every row of ``pairs``
    species: list[str]
    #: each species once, sorted; ``species_pairs`` counts in it
    names: list[str]
    species_pairs: list[tuple[int, int]]
    #: what every path of each site starts with, in the sites' order
    atom_bases: tuple[str, ...]
    aniso: list[bool]
    peak_shape: str
    weighting: str
    rcut: float | None
    #: rows whose pair is inside ``rcut``, decided at the starting distances
    inside: np.ndarray
    has_terms: bool
    has_diameter: bool
    #: the last r the pairs are summed at (Å)
    end: float
    #: how far past that a peak's tail may reach (Å): the data and their extension
    longest: float
    #: whether the data are a sum over known points of an S(Q)
    summed: bool = False
    #: ``None`` where the data state no cutoff: G(r) is then the bare sum
    q_step: _QStep | None = None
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

    @staticmethod
    def _broadening(values: dict) -> tuple[float, float, str]:
        """Q_broad (Å⁻¹) and σ(ΔQ/Q), each 0 where the instrument has not that
        kind of broadening, and the one it has as a message states it."""
        q, a = (values.get(f"instrument.broadening.{name}") for name in ("qbroad", "dq_over_q"))
        said = (f"instrument.broadening.qbroad = {q:g} Å⁻¹" if q is not None else
                f"instrument.broadening.dq_over_q = {a:g}" if a is not None else "")
        return q or 0.0, a or 0.0, said

    def resolution(self, values: dict) -> float:
        """σ(ΔQ/Q) of an additive broadening, 0 without one."""
        return self._broadening(values)[1]

    def variances(self, values: dict, d: np.ndarray, spread: np.ndarray) -> np.ndarray:
        """σ² of each row's peak (Å²): :meth:`atoms_variances`, and (ΔQ/Q)²d²
        under an additive broadening.

        A resolution ΔQ = aQ turns the sin(Qd) of a pair into
        sin(Qd)·exp(−a²d²Q²/2), so a²d² adds to the variance of every pair
        whatever its atoms do (Qiu et al., 2004, J. Appl. Cryst. 37, 110-116,
        eq. 1).  They have no δ: leaving a²d² outside what δ₁, δ₂ and ``sratio``
        multiply is rietx's own choice, since those describe the atoms.
        """
        return self.atoms_variances(values, d, spread) + (self.resolution(values) * d) ** 2

    def atoms_variances(self, values: dict, d: np.ndarray, spread: np.ndarray) -> np.ndarray:
        """What the atoms make of σ² (Å²): σ′²(1 − δ₁/d − δ₂/d² + Q_broad²d²).

        The δ₂ term is Proffen & Billinge's (1999, J. Appl. Cryst. 32, 572-575,
        eq. 3), δ₁/d the form Jeong et al. (2003, Phys. Rev. B 67, 104301) find
        at high temperature, and the last term the PDFgui manual's, § 5.4, which
        is a factor on the atoms' own spread.
        Zero or below means the parameters describe no peak; it is returned as
        it is, never raised to a floor.  Whether a pair can be drawn is judged
        here, for the instrument's width would hide a δ too large for a bond.
        """
        rule = 1.0 + (self._broadening(values)[0] * d) ** 2
        if self.has_terms:
            rule = rule - values["phases.0.pdf.delta1"] / d - values["phases.0.pdf.delta2"] / d**2
        out = spread * rule
        if self.rcut is not None:
            out = np.where(self.inside, out * values["phases.0.pdf.sratio"] ** 2, out)
        return out

    def too_narrow(self, values: dict, labels: list[str],
                   least: float = NARROWEST, than: dict | None = None
                   ) -> tuple[int, int, str, str] | None:
        """The two atoms of the listed pair whose σ is ``least`` (Å) or less, too
        little to draw a peak with, its name, and what to say of it, or ``None``.

        With ``than``, only a pair that is narrower at ``values`` than there."""
        d, spread = self.distances_and_spreads(values)
        variance = np.where(self._areas(values) != 0,
                            self.atoms_variances(values, d, spread), np.inf)
        if than is not None:
            was = self.atoms_variances(than, *self.distances_and_spreads(than))
            variance[variance >= was] = np.inf
        if (variance > least**2).all():
            return None
        k = int(np.argmin(variance))
        i, j = int(self.pairs.i[k]), int(self.sites.of[self.pairs.image[k]])
        cures = ["raise their biso or U"]
        if any(values.get(f"phases.0.pdf.{name}", 0) > 0 for name in ("delta1", "delta2")):
            cures.append("lower delta1 or delta2")
        if self.rcut is not None and values["phases.0.pdf.sratio"] < 1:
            cures.append("raise sratio")
        pair = f"the pair {labels[i]}-{labels[j]} at {d[k]:.4g} Å"
        before = " before the instrument's broadening" if self.resolution(values) else ""
        return i, j, pair, (
            f"{pair} has a mean-square peak width of {variance[k]:.3g} Å²{before}, and a peak is drawn "
            f"from a σ of {least:.2g} Å up; {int((variance <= least**2).sum())} of {len(d)} pairs "
            f"are this narrow. To change that, {' or '.join(cures)}")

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

    def peaks(self, values: dict) -> tuple[np.ndarray, ...] | None:
        """``(pair of species, area, d, σ)`` of every peak there is to draw, or
        ``None`` when the atoms of some pair give it no width (:data:`NARROWEST`)."""
        d, spread = self.distances_and_spreads(values)
        area = self._areas(values)
        there = area != 0      # an empty site has no pairs to draw
        if not (self.atoms_variances(values, d, spread)[there] > NARROWEST**2).all():
            return None
        return (self._pair_of_row[there], area[there], d[there],
                np.sqrt(self.variances(values, d, spread)[there]))

    def partials(self, peaks: tuple[np.ndarray, ...], r: np.ndarray) -> np.ndarray:
        """(1/N) Σ P on ``r``, one row per pair of species and no scattering in it.

        Eq. 2 of Proffen & Billinge (1999, J. Appl. Cryst. 32, 572-575) before
        its scattering factors.  ``"debye"`` is the sine transform of the
        Debye equation's sin(Qd)/d (Farrow & Billinge, 2009, Acta Cryst. A65,
        232-239, § 2), which is odd in r and so has a second peak at −d.
        """
        row, area, d, sigma = peaks
        out = np.zeros((len(self.species_pairs), len(r)))
        if self.peak_shape == "debye":
            _add_peaks(out, r, row, area / d, d, sigma)
            _add_peaks(out, r, row, -area / d, -d, sigma)
            return out
        _add_peaks(out, r, row, area, d, sigma)
        return np.divide(out, r, out=np.zeros_like(out), where=r > 0)

    def __post_init__(self) -> None:
        index = np.array([self.names.index(s) for s in self.species])
        a, b = index[self.pairs.i], index[self.sites.of[self.pairs.image]]
        lookup = np.zeros((max(index) + 1,) * 2, dtype=np.int64)
        for k, (p, q) in enumerate(self.species_pairs):
            lookup[p, q] = lookup[q, p] = k
        self._pair_of_row = lookup[a, b]
        self._species_of_site = index

    def folded(self, values: dict) -> float | None:
        """What the damping leaves of the nearest pairs the data hold and this model does not.

        A sum over an S(Q) in steps ΔQ repeats: a pair at 2π/ΔQ − r shows at r.
        The model's sum repeats as well, and has only the pairs it was given,
        so where the first such pair lies past the end of the crystal the
        damping there says how much is missing.  ``None`` for a G(r) that says
        no steps.
        """
        if self.q_step is None or not self.summed:
            return None
        nearest = 2 * math.pi / self.q_step.widest - self.r[-1]
        return float(self.envelope(values, np.array([max(nearest, self.end)]))[0])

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

        NaN too where one is far narrower than at the compile, under
        ``q_step.finest``: the inner grid would miss it, and laying another in
        mid-stage would make the curve depend on what was asked before.
        Compile again there.

        The envelope acts before the cutoff, as in the measurement: the
        detector blurs S(Q), and the data are then cut.

        ``intens`` is the argument :mod:`rietx.model.rows` passes for extracted
        intensities, which this model has none of.
        """
        step, peaks = self.q_step, self.peaks(values)
        if peaks is None or (step is not None and peaks[-1].min(initial=1.0) < step.finest):
            return np.full(len(self.r), np.nan)
        r = self.r if step is None else step.r
        partials = self.partials(peaks, r)
        n, share = self._concentrations(values)
        volume = abs(np.linalg.det(cartesian_basis(*self._cell(values))))
        damped = self.envelope(values, r)
        partials *= damped
        mean_density = -4 * np.pi * r * n / volume * damped
        if step is None:
            f = np.zeros((len(self.names), 1))
            f[self._species_of_site, 0] = self.b_coh
        else:
            partials, mean_density, f = partials @ step.into, mean_density @ step.into, step.f
        mean = np.bincount(self._species_of_site, share, len(self.names)) @ f
        for (a, b), part in zip(self.species_pairs, partials, strict=True):
            mean_density += f[a] * f[b] / mean**2 * part
        out = mean_density if step is None else mean_density @ step.back
        return values["instrument.scale"] * out

    # -- is the frozen list still the right one? -----------------------
    def radius(self, values: dict) -> np.ndarray:
        """How far a pair can be and still put its peak on the grid (Å), for each
        two atoms of the asymmetric unit.

        No pair spreads by more than the largest displacement of the one atom and
        of the other, U together, times ``sratio`` squared where that widens.  So its
        σ² is at most U(1 + Q_broad²R²) or U + (ΔQ/Q)²R² at a distance R, and R is
        where that peak's tail ends on the last point: the larger root of
        (R − last)² = TAIL²σ²(R), since the smaller is a pair inside the range.
        One radius for all would list every pair of the crystal as far out
        as those of the broadest atom.

        A displacement that spreads the tail of a peak further than the data
        and their extension are long is refused: the pairs that reach the data
        go up as the cube of the distance, and would come to fill the memory.
        """
        m = cartesian_basis(*self._cell(values))
        each = np.maximum(eigvalsh(m @ self._displacements(values, m) @ m.T).max(axis=1), 0.0)
        largest = each.max()
        reach = TAIL**2 * (each[:, None] + each)
        if self.rcut is not None:
            reach *= max(1.0, values["phases.0.pdf.sratio"]) ** 2
        qbroad, relative, said = self._broadening(values)
        last, broad = self.end, reach * qbroad ** 2 + (TAIL * relative) ** 2
        if broad.max() >= 1:
            atoms = f" with displacements up to U = {largest:.3g} Å²" if qbroad else ""
            raise ValueError(
                f"{said}{atoms} widens a peak faster than its distance grows, so every pair of "
                f"the crystal reaches the fitted range. Give a smaller "
                f"{'qbroad' if qbroad else 'dq_over_q'}")
        out = (last + np.sqrt(last**2 - (1 - broad) * (last**2 - reach))) / (1 - broad)
        if out.max() - last > self.longest:
            if not self.largest_u(values):      # far grows with the extension, and no faster
                raise ValueError(
                    f"{said} spreads the peak of a pair {out.max() - last:.3g} Å past the range "
                    f"whatever the atoms do, further than the data and their extension are long "
                    f"({self.longest:g} Å), and a larger extension is no cure. Give a smaller "
                    f"dq_over_q")
            raise ValueError(
                f"displacements up to U = {largest:.3g} Å² (a B of {8 * math.pi**2 * largest:.4g}) "
                f"{f'with {said} ' * bool(said)}spread the peak of a "
                f"pair {out.max() - last:.3g} Å past the range, further than the data and their "
                f"extension are long ({self.longest:g} Å). Give smaller ones, or a larger extension")
        return out

    def largest_u(self, values: dict) -> float:
        """The largest U (Å²) that :meth:`radius` allows, 0 where the
        instrument's broadening alone takes up all of it."""
        far = self.end + self.longest
        qbroad, relative, _ = self._broadening(values)
        wide = 1 + (qbroad * far) ** 2
        if self.rcut is not None:
            wide *= max(1.0, values["phases.0.pdf.sratio"]) ** 2
        return max(0.0, (self.longest / TAIL) ** 2 - (relative * far) ** 2) / (2 * wide)

    def missing_pairs(self, values: dict) -> int:
        """Orbits of pairs that reach the grid at ``values`` and have no row.

        The list is made at the starting values.  A cell that shrinks or a
        width that grows brings pairs in from outside; the next compile, at the
        refined values, lists them.
        """
        x, m = self.positions(values), cartesian_basis(*self._cell(values))
        out = 0
        for i, known in enumerate(self.pairs.codes):
            image, shift = _neighbours(self.sites, x, m, i, self.radius(values)[i])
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
        raise ValueError(f"the data are {data.record.radiation} (record.radiation) and the instrument "
                         f"is {instrument.kind!r}; give the instrument the data's radiation")
    if kind == "xray" and data.record.qmax is None:
        raise ValueError("an X-ray G(r) depends on the cutoff in Q its data were transformed "
                         "to, and record.qmax is None; state it with "
                         "read_pdf(path, qmin=..., qmax=...), qmin=0 if it had no lower limit")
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
                         "not computed yet; remove the moments")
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
                      values: dict, weighting: PDFWeighting = "exact",
                      peak_shape: PDFPeakShape | None = None,
                      extension: float | None = None,
                      q: np.ndarray | None = None, polynomial=None,
                      splits: list[SiteSplit] | None = None) -> CompiledPDFModel:
    """Freeze the pairs of ``structure`` that reach ``data``'s grid.

    ``values`` is what a :class:`~rietx.params.pdf.PDFParameterTable` decodes
    at the start of the stage, and the model is compiled there.

    ``weighting`` is how an atom's X-ray scattering enters.  ``"exact"``
    weights each pair of species by f_a(Q)f_b(Q)/⟨f(Q)⟩², which is what the
    data were divided by.  ``"f0"`` takes every f at Q = 0, as PDFgui does.  It
    changes nothing for neutrons, whose b has no Q in it.

    ``peak_shape`` is the peak of one pair.  ``"debye"`` is
    [N(r − d) − N(r + d)]/d, the transform of Debye's sin(Qd)/Qd with a
    Debye-Waller factor.  ``"pdffit"`` is N(r − d)/r, which PDFgui draws.
    They differ by up to 0.6 σ/d of a peak's height, where σ is the peak's width.
    ``None`` is ``"debye"``, and ``"pdffit"`` for X-rays under ``"f0"``, so the
    two match PDFgui together.

    ``extension`` is how many Å past the data the crystal is carried before the
    cutoff in Q, because the ripples of a peak out there reach back.  A G(r)
    with a cutoff needs it stated; the manual has a table of what it is worth.
    ``q`` is the points of the S(Q) a G(r) was summed over, which one made from
    uneven steps needs.  ``polynomial`` is the
    :class:`~rietx.model.pdf_reduction.PolynomialStep` its reduction took, and
    the model takes the same; ``q`` has to be some of its points.

    ``rcut`` divides the pairs by their distance at ``values``, and a pair
    keeps its side until the next compile.

    ``splits`` is each atom's :func:`site_splits` decided earlier.  A fit passes
    those it started with, so an atom that has come onto a special position is
    still counted as often as before.  ``None`` decides them from ``structure``.

    Raises ``ValueError`` prefixed ``PDF_WIDTH_NONPOSITIVE`` when the atoms of
    some pair give it no width at ``values``, whatever the instrument adds.
    """
    check_choice("weighting", weighting, get_args(PDFWeighting))
    if peak_shape is not None:
        check_choice("peak_shape", peak_shape, get_args(PDFPeakShape))
    _refuse(structure, instrument, data)
    record = data.record
    # any one of these says the data were cut, so then all of it has to be there
    cut = any(x is not None for x in (record.qmin, record.qmax, record.rule, record.window,
                                      record.header_qmin, record.header_qmax, q))
    if extension is not None and not 0 <= extension < math.inf:
        raise ValueError(f"extension={extension}: need a distance of 0 Å or more")
    if cut:
        _refuse_cutoffs(record, q, extension)
        q = None if q is None else np.asarray(q, dtype=np.float64)
    neutron = instrument.kind == "pdf_neutron"
    if peak_shape is None:
        peak_shape = "debye" if neutron or weighting == "exact" else "pdffit"
    phase = structure.phases[0]
    splits = site_splits(phase) if splits is None else splits
    symmetry = _compile_symmetry(splits)
    # a restraint's op_index counts in the operations the atom is put in the cell with
    compiled = compile_phase_sites(phase, neutron=neutron,
                                   ops=[(split.rot, split.tran) for split in splits])
    names = sorted(set(compiled.species))
    empty = np.zeros(0, dtype=np.int64)
    rcut = None if phase.pdf is None else phase.pdf.rcut
    model = CompiledPDFModel(
        r=data.r_values(), y_obs=data.g_values(), sigma=data.sig(), sites=symmetry,
        pairs=PairTable(empty, empty, empty.reshape(0, 3), empty, []),
        b_coh=compiled.b_coh, species=compiled.species, names=names,
        species_pairs=[(a, b) for a in range(len(names)) for b in range(a, len(names))],
        atom_bases=_atom_paths.bases(0, phase.atoms), aniso=compiled.aniso,
        peak_shape=peak_shape, weighting=weighting, rcut=rcut,
        inside=np.zeros(0, dtype=bool), has_terms=phase.pdf is not None,
        has_diameter=phase.pdf is not None and phase.pdf.spdiameter is not None,
        end=float(data.r_values()[-1]) + (extension if cut else 0.0),
        longest=float(data.r_values()[-1]) + (extension or 0.0))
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
    model.restraints = CompiledRestraints(
        items, labels={0: tuple(a.label for a in phase.atoms)}) if items else None
    content, share = model._concentrations(values)
    if not content > 0:
        raise ValueError("every atom of phases.0 has an occupancy of 0, so the cell is empty "
                         "and has no G(r)")
    if neutron and abs(share @ model.b_coh) < 1e-6 * np.abs(model.b_coh).max():
        raise ValueError("the scattering lengths of phases.0 average to zero at these "
                         "occupancies, and G(r) is divided by that average squared; a "
                         "null-scattering composition has no G(r) in this normalisation")
    if (narrow := model.too_narrow(values, [a.label for a in phase.atoms])) is not None:
        raise ValueError(f"PDF_WIDTH_NONPOSITIVE: {narrow[3]}")
    if cut:
        # an atom at an occupancy of 0 may be refined away from it, pairs and all
        every = model.atoms_variances(values, d, spread)
        narrowest = math.sqrt(every[every > NARROWEST**2].min(initial=1.0))
        model.q_step = _compile_q_step(model, record, weighting, q, narrowest, polynomial)
        model.summed = record.rule is not None
    return model
