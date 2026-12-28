"""Every displacive candidate of a parent in a stated cell, several irreps included (WP-2069 chunk B).

:func:`cell_candidates` takes a parent structure and a child cell and lists the
isotropy subgroups of the parent's displacement representation in that cell:
each class of :func:`~.subgroups.in_cell`'s list whose mode space a generic
displacement keeps exactly, with the irreps it activates, their mode counts,
each irrep's own isotropy group and the minimal sets of irreps whose groups
meet in the class's.  It lists and states; it ranks nothing and picks nothing.

::

    cell_candidates(parent, supercell, *, irreps=None) -> CellCandidates
    CellCandidates.mode_fields(candidate)               -> tuple of (n, N, 3) arrays
    CellCandidates.arm_shares(field)                    -> tuple of ArmShare

**The method.**  ``in_cell`` gives L₀ (the largest sublattice of the cell's
lattice L_c the point group keeps), the finite group G/L₀ and every subgroup
H ⊇ L_c/L₀ by class.  The displacement fields of the parent's atoms periodic on
L₀ are a representation of G/L₀; :func:`~.distortion.distortion_basis` of a P1
child in the L₀ cell splits it into **blocks**, one per irrep of G (a small
irrep on one star, every parent site that carries it; Perez-Mato, Orobengoa &
Aroyo 2010, *Acta Cryst.* A**66**, 558, eqs. 3–4).  Every operation of G
keeps every block, so the fields H keeps, Fix(H), split block by block, and
the number of modes H keeps in a block b is the multiplicity of the identity
in the restriction, n_b(H) = (1/|H|) Σ_{h∈H} χ_b(h), with χ_b(h) the trace of
h on b (the character formula; Serre 1977, *Linear Representations of Finite
Groups*, § 2.3, Theorem 4).  One basis call and one table of characters give
the counts of every subgroup.

**The two isotropy checks** (WP-2069 step 4).  H is an isotropy subgroup when a
generic field of Fix(H) has exactly H for its symmetry.  Check 1 computes it:
the elements of G/L₀ that fix a generic field of Fix(H) (two draws), compared
with H element by element.  Check 2 reads it off the counts: Fix(K) ⊆ Fix(H)
for every K ⊇ H, so a K ⊋ H with as many modes has the same mode space and H is
not an isotropy subgroup; H is one when no K ⊋ H in the list has its count.
A real vector space is no finite union of proper subspaces, so the two are
the same statement (Stokes & Hatch 1988, *Isotropy Subgroups of the 230
Crystallographic Space Groups*, ch. 1), and both run on every class: a
disagreement is a bug and raises.

**A block's own isotropy group** H_b is the largest K ⊇ H with n_b(K) = n_b(H):
the group of a generic field of Fix(H) inside b.  A block is primary when
H_b = H (Perez-Mato et al. 2010, § 2: primary from the symmetry viewpoint).
The **minimal sets** are the inclusion-minimal sets of the candidate's blocks
whose H_b meet in H (D108's statistic): on Pnma from Pm-3m no block alone is
primary, and the minimal sets say which pairs suffice.

**Per-arm shares.**  :meth:`CellCandidates.arm_shares` projects a given field's
part in each block onto each arm of the block's star by the translation phases
alone, with k and −k one arm (one real field), and returns each arm's share of
the block's squared norm.  An enumeration has no amplitudes, so the shares of a
fitted field belong to the fit's record; this is the computation it uses.

**Reach.**  Displacive modes only, as :func:`~rietx.crystallography.magnetic.isotropy.distortion_candidates`:
no strain in the filter, no Biso or occupancy ordering.  ``kind`` on the
result says so; the magnetic list (index-2 pairs of the same list) is a later
chunk.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from .subgroups import CellSubgroup, CellSubgroups, in_cell

__all__ = ["ArmShare", "CandidateBlock", "CellBlock", "CellCandidate", "CellCandidates",
           "cell_candidates"]

KVectorText = tuple[str, str, str]


@dataclass(frozen=True)
class CellBlock:
    """One irrep block of the stated cell: one irrep of the parent group on one star.

    ``irrep`` is the small irrep's label (rietx's positional labels, ``S1``,
    ``S2``, …, which are not CDML labels: see :mod:`.irreps`) and ``k`` the
    arm it is read at: the labels are numbered arm by arm, so a block is named
    by the pair (``k``, ``irrep``).  ``k`` is the star's first arm in L₀'s
    cell, and need not be an arm the stated cell holds (the LaMnO₃ cell holds
    X's (0, ½, 0), and the X block is read at (0, 0, ½)).
    ``arms`` are the arms of the star the stated cell holds, k and −k
    written once.  ``n_modes`` is the block's dimension among the fields
    periodic on the stated cell, every parent site that carries the irrep
    included: the modes L_c's own P1 keeps in it.  Σ ``n_modes`` over the
    blocks is 3N − 3 for N atoms in the cell.
    """

    k: KVectorText
    irrep: str
    arms: tuple[KVectorText, ...]
    n_modes: int

    def __str__(self) -> str:
        return f"{self.irrep} at k = ({', '.join(self.k)}): {self.n_modes} modes, {len(self.arms)} arms"


@dataclass(frozen=True)
class CandidateBlock:
    """One block a candidate's group allows modes in.

    ``block`` indexes :attr:`CellCandidates.blocks`; ``k`` and ``irrep`` are
    that block's.  ``n_modes`` is the number of modes the candidate's group
    keeps in it.  ``held`` is ``True`` for a block ``irreps=`` did not name:
    the group allows these modes, the call's statement holds them at zero.
    ``isotropy`` is the block's own isotropy group, the group of a generic
    field of these modes, as a (class, domain) pair of indices into
    :attr:`CellCandidates.cell` (``cell.classes[c].domains[d]``);
    ``primary`` says it is the candidate's own group (Perez-Mato, Orobengoa
    & Aroyo 2010, *Acta Cryst.* A**66**, 558, § 2: primary from the symmetry
    viewpoint, not § 4's energetic sense).  ``arms`` are the arms of the star
    these modes reach, k and −k written once.
    """

    block: int
    k: KVectorText
    irrep: str
    n_modes: int
    held: bool
    isotropy: tuple[int, int]
    primary: bool
    arms: tuple[KVectorText, ...]


@dataclass(frozen=True)
class CellCandidate:
    """One isotropy subgroup of the parent's displacements in the cell: a class of ``in_cell``'s list.

    ``subgroup`` is chunk A's class (:class:`~.subgroups.CellSubgroup`: group,
    exact (P, p), index, domains in the cell).  ``blocks`` are the blocks its
    group allows modes in, named or held.  ``n_modes`` counts the free modes
    (in the blocks ``irreps=`` named, every block when it was not given), and
    ``n_held`` the modes its group allows in the others.  ``minimal_sets``
    are the inclusion-minimal sets of its free blocks (indices into
    ``blocks``) whose isotropy groups meet in the candidate's group, each
    sorted, in lexicographic order; the parent's own class, with no modes, has
    the one empty set.  Numbers only: no set is preferred.
    """

    subgroup: CellSubgroup
    blocks: tuple[CandidateBlock, ...]
    n_modes: int
    n_held: int
    minimal_sets: tuple[tuple[int, ...], ...]

    @property
    def number(self) -> int:
        return self.subgroup.number

    @property
    def symbol(self) -> str:
        return self.subgroup.symbol

    @property
    def transform(self):
        return self.subgroup.transform

    @property
    def index(self) -> int:
        return self.subgroup.index

    @property
    def conjugacy_class(self) -> int:
        return self.subgroup.conjugacy_class

    def __str__(self) -> str:
        active = ", ".join(f"{b.irrep}@({','.join(b.k)}):{b.n_modes}{' held' if b.held else ''}"
                           for b in self.blocks)
        return (f"[{self.index}] {self.symbol} ({self.number})  {self.subgroup.basis}  origin "
                f"{self.subgroup.origin}  {self.n_modes} modes  {active}")


@dataclass(frozen=True)
class ArmShare:
    """One arm's share of one block's part of a field: ‖P_{±k}·u_b‖² / ‖u_b‖²."""

    block: int
    k: KVectorText
    irrep: str
    arm: KVectorText
    share: float


@dataclass(frozen=True, eq=False)
class CellCandidates:
    """Every isotropy subgroup of a parent's displacements in a stated cell, by class.

    ``cell`` is :func:`~.subgroups.in_cell`'s list for the parent's group and
    the cell (its k content, L₀, |G/L₀|, every class with its domains).
    ``blocks`` are the cell's irrep blocks with their mode counts, in the order
    :func:`~.distortion.distortion_basis` returns them.  ``irreps`` holds the
    indices of the blocks the call named, or ``None``.  ``candidates`` are the
    classes of ``cell`` that are isotropy subgroups of the named blocks'
    displacements (all blocks when ``irreps`` is ``None``), in ``cell``'s
    order; ``not_isotropy`` the ``conjugacy_class`` of every other class, whose
    modes a larger group of the list keeps as well.  ``kind`` is
    ``"displacive"``.  ``positions`` and ``species`` are the parent's atoms in
    the cell :meth:`arm_shares` reads a field on (parent fractions, the L₀
    cell: ``cell.sublattice``).
    """

    parent: str
    kind: str
    cell: CellSubgroups
    blocks: tuple[CellBlock, ...]
    irreps: tuple[int, ...] | None
    candidates: tuple[CellCandidate, ...]
    not_isotropy: tuple[int, ...]
    positions: np.ndarray = field(repr=False)
    species: tuple[str, ...] = field(repr=False)
    _arms: tuple = field(default=(), repr=False)
    _state: tuple = field(default=(), repr=False)

    @property
    def n_modes(self) -> int:
        """The cell's modes in the named blocks (every block when ``irreps`` is ``None``)."""
        named = range(len(self.blocks)) if self.irreps is None else self.irreps
        return sum(self.blocks[i].n_modes for i in named)

    def mode_fields(self, candidate) -> tuple[np.ndarray, ...]:
        """The modes ``candidate``'s group keeps in each of its blocks, as displacement fields.

        ``candidate`` is a :class:`CellCandidate` of this result, or its
        ``conjugacy_class``.  One array per entry of ``candidate.blocks``, in that
        order, of shape ``(n_modes, N, 3)``: displacements of the atoms of
        ``positions`` in parent fractions, orthonormal in the parent's metric
        summed over the L₀ cell, each invariant under the class's representative
        (``candidate.transform``'s domain).  The basis inside a block is the
        projector's canonical one (as :func:`~.distortion.distortion_basis`
        draws it), not a physically preferred one; a field is any combination.
        """
        from .distortion import _canonical

        c = candidate.conjugacy_class if isinstance(candidate, CellCandidate) else int(candidate)
        match = [x for x in self.candidates if x.conjugacy_class == c]
        if not match:
            raise ValueError(f"class {c} is not a candidate of this result: it is "
                             + ("no isotropy subgroup of the named blocks (not_isotropy)"
                                if c in self.not_isotropy else "not a class of the cell"))
        action, q_blocks, n = self._state
        h = np.flatnonzero(np.unpackbits(np.frombuffer(self.cell._masks[c][0], dtype=np.uint8),
                                         count=n).astype(bool))
        cinv = np.linalg.inv(action.chol_t)
        out = []
        for b in match[0].blocks:
            q = q_blocks[b.block]
            fixed = sum(action.apply(int(e), q) for e in h) / len(h)
            u, sv, _ = np.linalg.svd(fixed, full_matrices=False)
            basis = _canonical(u[:, :b.n_modes])
            if b.n_modes and sv[b.n_modes - 1] < 1e-6:  # pragma: no cover
                raise RuntimeError("a block's fixed modes miscount; this is a bug")
            fields = basis.T.reshape(b.n_modes, -1, 3) @ cinv.T
            out.append(fields)
        return tuple(out)

    def arm_shares(self, field) -> tuple[ArmShare, ...]:
        """Each arm's share of each block's part of ``field``, by translation phases alone.

        ``field`` is ``(N, 3)``: a displacement of each atom of ``positions``, in
        parent fractions.  Its part u_b in each block (orthogonal projection in
        the parent's metric) is split over the arms of the block's star by the
        translations of the parent lattice alone, P_k·u = (1/n) Σ_t e^{−2πi k·t}
        T_t·u over the n translations modulo L₀, with k and −k one real arm,
        P_{±k} = P_k + P_{−k}; the shares ‖P_{±k}·u_b‖² / ‖u_b‖² sum to 1 in
        every block the field reaches.  One row per (block, arm) of a block with
        a non-zero part, in block order.  A block's per-arm amplitude is its
        A_τ times √share.  Nothing here depends on a basis inside a block.
        """
        u = np.asarray(field, dtype=np.float64)
        if u.shape != self.positions.shape:
            raise ValueError(f"field must be one displacement per atom of positions, shape "
                             f"{self.positions.shape} (parent fractions), not {u.shape}")
        x = self._arms[0](u)
        rows = []
        for i, (bq, per_arm) in enumerate(self._arms[1]):
            if i >= len(self.blocks):
                break
            c = bq.T @ x
            norm2 = float(c @ c)
            if norm2 <= 1e-24 * max(1.0, float(x @ x)):
                continue
            for arm, pi in per_arm:
                rows.append(ArmShare(block=i, k=self.blocks[i].k, irrep=self.blocks[i].irrep,
                                     arm=arm, share=float(c @ pi @ c) / norm2))
        return tuple(rows)

    def __str__(self) -> str:
        head = (f"{self.parent} in {self.cell.supercell}: {len(self.blocks)} blocks, "
                f"{self.n_modes} modes, {len(self.candidates)} isotropy classes of "
                f"{len(self.cell.classes)}")
        return "\n".join([head] + [f"  {c}" for c in self.candidates])


# ---------------------------------------------------------------- the cell's representation

def _p1_phase(parent, big, metric):
    """A P1 phase in the cell ``big`` (columns in parent fractions), at the parent's metric."""
    from ...schemas.common import Parameter
    from ...schemas.structure import Atom, Cell, Phase

    g = big.T @ metric @ big
    lengths = np.sqrt(np.diag(g))
    angles = [math.degrees(math.acos(max(-1.0, min(1.0, g[i, j] / (lengths[i] * lengths[j])))))
              for i, j in ((1, 2), (0, 2), (0, 1))]
    cell = Cell(**{n: Parameter(value=float(v)) for n, v in
                   zip(("a", "b", "c", "alpha", "beta", "gamma"), (*lengths, *angles))})
    source = parent.atoms[0]
    xyz = np.array([float(source.x.value), float(source.y.value), float(source.z.value)])
    x = np.linalg.solve(big, xyz) % 1.0
    atom = Atom(label=source.label, species=source.species, x=Parameter(value=float(x[0])),
                y=Parameter(value=float(x[1])), z=Parameter(value=float(x[2])))
    return Phase(name=f"{parent.name} in its L0 cell", space_group="P 1", cell=cell, atoms=[atom])


class _Action:
    """G/L₀ acting on the fields periodic on L₀, in whitened coordinates (|w|² = uᵀGu).

    ``src[e]`` and ``rot[e]`` give (e·u)_m = R_e·u_{src[e][m]}: element e moves
    atom src[e][m] onto atom m.  W acts on a displacement as a column vector,
    never transposed (root CLAUDE.md § Invariants, the Rᵀ trap).
    """

    def __init__(self, Q, positions, big, metric):
        self.n = Q.n
        chol_t = np.linalg.cholesky(metric).T
        self.chol_t = chol_t
        cinv = np.linalg.inv(chol_t)
        inv = np.linalg.inv(big)
        grid = 1 << 20

        def keys(x):
            f = x @ inv.T
            f = f - np.floor(f + 1e-7)
            q = np.rint(f * grid).astype(np.int64) % grid
            return (q[:, 0] * grid + q[:, 1]) * grid + q[:, 2]

        base = keys(positions)
        order = np.argsort(base)
        ordered = base[order]
        if len(np.unique(base)) != len(base):  # pragma: no cover - one atom per site
            raise RuntimeError("two atoms of the cell share a position; this is a bug")
        n_atoms = len(positions)
        self.src = np.empty((Q.n, n_atoms), dtype=np.intp)
        self.rot = np.empty((Q.n, 3, 3))
        self.translation = np.zeros(Q.n, dtype=bool)
        self.shift = np.zeros((Q.n, 3))
        for e in range(Q.n):
            W = np.array([[float(x) for x in row] for row in Q.rotation(e)])
            t = np.array([float(x) for x in Q.translation(e)])
            img = keys(positions @ W.T + t)
            pos = np.searchsorted(ordered, img)
            pos[pos >= n_atoms] = 0
            if np.any(ordered[pos] != img):  # pragma: no cover - G maps its atoms onto themselves
                raise RuntimeError("an operation of G/L0 does not map the parent's atoms onto "
                                   "themselves in the L0 cell; this is a bug")
            dest = order[pos]  # atom n goes to dest[n]
            src = np.empty(n_atoms, dtype=np.int64)
            src[dest] = np.arange(n_atoms)
            self.src[e] = src
            self.rot[e] = chol_t @ W @ cinv
            if np.array_equal(W, np.eye(3)):
                self.translation[e] = True
                self.shift[e] = t

    def images(self, v, elements=None):
        """Each element's image of one whitened field ``v`` (3N,): (len(elements), 3N).

        ``elements`` defaults to every element of G/L₀.
        """
        u = v.reshape(-1, 3)
        if elements is None:
            src, rot = self.src, self.rot
        else:
            src, rot = self.src[elements], self.rot[elements]
        return np.matmul(u[src], rot.transpose(0, 2, 1)).reshape(len(src), -1)

    def fixing(self, v, elements=None) -> np.ndarray:
        """Which of ``elements`` (default all) fix ``v``, to a rounding bound."""
        scale = max(1.0, float(np.max(np.abs(v))))
        return np.max(np.abs(self.images(v, elements) - v[None, :]), axis=1) < 1e-9 * scale

    def apply(self, e: int, X):
        """Element ``e`` on the columns of ``X`` (3N, m)."""
        m = X.shape[1]
        u = X.reshape(-1, 3, m)[self.src[e]]
        return np.einsum("ij,njm->nim", self.rot[e], u).reshape(-1, m)


def _whitened_blocks(basis, big, chol_t):
    """Each component of ``basis`` as an orthonormal (3N, d) matrix in whitened parent coordinates."""
    out = []
    for comp in basis.components:
        v = np.einsum("ij,mnj->mni", big, comp.vectors)  # child fractions -> parent fractions
        w = np.einsum("ij,mnj->mni", chol_t, v).reshape(len(v), -1).T
        q, r = np.linalg.qr(w)
        if np.min(np.abs(np.diag(r))) < 1e-9 * max(1.0, float(np.max(np.abs(r)))):
            raise RuntimeError("a block's modes are dependent; this is a bug")  # pragma: no cover
        out.append(q)
    return out


def _characters(action: _Action, blocks) -> np.ndarray:
    """χ_b(e) = tr(Q_bᵀ·ρ(e)·Q_b) for every element e and block b: (|G/L₀|, n_blocks)."""
    Qall = np.hstack(blocks)
    edges = np.cumsum([0] + [q.shape[1] for q in blocks])[:-1]
    chi = np.empty((action.n, len(blocks)))
    for e in range(action.n):
        d = np.einsum("km,km->m", Qall, action.apply(e, Qall))
        chi[e] = np.add.reduceat(d, edges)
    return chi


def _arm_text(k) -> KVectorText:
    return tuple(str(Fraction(c)) for c in k)  # type: ignore[return-value]


def _folded_arms(group, arms):
    """The arms with each −k dropped after its k: k and −k are one real arm."""
    from .irreps import as_kvector, equivalent_kvectors

    kept: list = []
    for arm in arms:
        k = as_kvector(arm)
        minus = tuple(-c for c in k)
        if not any(equivalent_kvectors(group, minus, as_kvector(a)) for a in kept):
            kept.append(arm)
    return tuple(kept)


def _arm_projectors(action: _Action, blocks, block_arms, group):
    """Per block, (Q_b, [(arm, Π_{b,arm})]): Π = Q_bᵀ·P_{±k}·Q_b, P_{±k} by the translation phases."""
    from .irreps import as_kvector, equivalent_kvectors

    trans = np.flatnonzero(action.translation)
    out = []
    for q, arms in zip(blocks, block_arms):
        rows = []
        moved = {int(e): action.apply(int(e), q) for e in trans}
        for arm in arms:
            k = np.array([float(Fraction(c)) for c in arm])
            minus = tuple(-c for c in as_kvector(arm))
            real = equivalent_kvectors(group, minus, as_kvector(arm))
            acc = np.zeros((q.shape[1], q.shape[1]))
            for e in trans:
                phase = 2 * math.pi * float(k @ action.shift[e])
                weight = math.cos(phase) if real else 2 * math.cos(phase)
                acc += weight * (q.T @ moved[int(e)])
            pi = acc / len(trans)
            rows.append((arm, 0.5 * (pi + pi.T)))
        out.append((q, rows))
    return out


# ---------------------------------------------------------------- isotropy and minimal sets

def _contained(small: np.ndarray, packed: np.ndarray) -> np.ndarray:
    """Which rows of ``packed`` (packed masks) contain the packed mask ``small``."""
    return np.all((small[None, :] & ~packed) == 0, axis=1)


def _largest_with(count_h: int, counts: np.ndarray, supers: np.ndarray, order: np.ndarray,
                  packed: np.ndarray) -> int:
    """The largest K among ``supers`` with ``counts[K] == count_h``; checked to contain the rest."""
    same = supers[counts[supers] == count_h]
    top = int(same[np.argmax(order[same])])
    if not np.all(_contained_all(packed[same], packed[top])):
        raise RuntimeError("the groups that keep a block's modes have no largest member; "
                           "this is a bug")  # pragma: no cover - the pointwise stabiliser is one
    return top


def _contained_all(rows: np.ndarray, big: np.ndarray) -> np.ndarray:
    return np.all((rows & ~big[None, :]) == 0, axis=1)


def _not_above(grown: list[int], kept: list[int]) -> list[int]:
    """The members of ``grown`` that contain no member of ``kept`` (bitmasks)."""
    if not kept or not grown:
        return list(grown)
    if max(max(grown), max(kept)).bit_length() > 63:  # pragma: no cover - over 63 blocks
        return [g for g in grown if not any(k & g == k for k in kept)]
    k = np.array(kept, dtype=np.uint64)
    out = []
    for s in range(0, len(grown), 512):
        g = np.array(grown[s:s + 512], dtype=np.uint64)
        above = ((g[:, None] & k[None, :]) == k[None, :]).any(axis=1)
        out.extend(int(x) for x in g[~above])
    return out


def _minimal_sets(h_mask: np.ndarray, block_masks: list[np.ndarray]) -> tuple[tuple[int, ...], ...]:
    """Every inclusion-minimal set S of blocks with ∩_{b∈S} H_b = H (Berge's transversals).

    S meets that bar when, for every element g ∉ H, some b ∈ S has g ∉ H_b; so S
    is a transversal of the sets E_g = {b : g ∉ H_b}, and the minimal ones are
    built one set E_g at a time (Berge 1989, *Hypergraphs*, ch. 2).
    """
    if not block_masks:
        return ((),)
    outside = np.flatnonzero(~h_mask)
    if outside.size == 0:
        return ((),)
    misses = np.array([~m[outside] for m in block_masks])  # (blocks, |G/L0 \\ H|)
    weights = [1 << b for b in range(len(block_masks))]
    columns = np.unique(np.packbits(misses, axis=0), axis=1)
    bits = np.unpackbits(columns, axis=0, count=len(block_masks)).astype(bool)
    edges = {sum(w for w, hit in zip(weights, col) if hit) for col in bits.T}
    if 0 in edges:
        raise RuntimeError("an element outside the candidate's group fixes every block's modes; "
                           "this is a bug")  # pragma: no cover - the checks agreed it is H
    minimal_edges = [e for e in edges if not any(o != e and o & e == o for o in edges)]
    # a set grown by one block can contain a kept transversal but never another grown
    # one (both would miss the edge), so only kept ones are tested against it
    transversals = [0]
    for edge in sorted(minimal_edges, key=lambda e: (bin(e).count("1"), e)):
        kept = [t for t in transversals if t & edge]
        grown = set()
        for t in transversals:
            if t & edge:
                continue
            bits = edge
            while bits:
                low = bits & -bits
                grown.add(t | low)
                bits ^= low
        transversals = kept + _not_above(sorted(grown), kept)
    sets = [tuple(i for i in range(len(block_masks)) if t >> i & 1) for t in transversals]
    return tuple(sorted(sets, key=lambda s: (len(s), s)))


# ---------------------------------------------------------------- the verb

def _named_blocks(irreps, blocks: list[CellBlock], group) -> tuple[int, ...]:
    """The indices of the blocks ``irreps`` names, refused with the cell's blocks where it names none."""
    from .irreps import as_kvector, equivalent_kvectors

    listing = "; ".join(f"({', '.join(b.k)}), {b.irrep!r}: {b.n_modes} modes" for b in blocks)
    if isinstance(irreps, str) or (isinstance(irreps, tuple) and len(irreps) == 2
                                   and isinstance(irreps[1], str)):
        raise ValueError(f"irreps must be a list of (k, label) pairs, not {irreps!r}: rietx's "
                         "labels are positional and repeat from one star to the next, so each "
                         f"irrep is named with its k; the cell's blocks are {listing}")
    items = list(irreps)
    if not items:
        raise ValueError("irreps is empty: name at least one (k, label) block, or pass "
                         f"irreps=None for every block; the cell's blocks are {listing}")
    out = []
    for item in items:
        if isinstance(item, str):
            holders = [f"(({', '.join(b.k)}), {b.irrep!r})" for b in blocks if b.irrep == item]
            raise ValueError(
                f"irreps names {item!r} without its k: rietx's labels are positional (S1, S2, "
                "...), not CDML, and one label can name an irrep at several stars; "
                + (f"in this cell {item!r} is {', '.join(holders)}" if holders else
                   f"no block of this cell is labelled {item!r}; its blocks are {listing}"))
        try:
            k, label = item
            kk = as_kvector(k)
        except (TypeError, ValueError):
            raise ValueError(f"each item of irreps must be a (k, label) pair, not {item!r}; "
                             f"the cell's blocks are {listing}") from None
        def at(arm, kk=kk):
            a = as_kvector(arm)
            return (equivalent_kvectors(group, kk, a)
                    or equivalent_kvectors(group, tuple(-c for c in kk), a))

        hits = [i for i, b in enumerate(blocks) if b.irrep == label and at(b.k)]
        other = [b for b in blocks if not at(b.k) and any(at(a) for a in b.arms)]
        if not hits and other:
            raise ValueError(
                f"irreps names ({k}, {label!r}), but k is another arm of the star whose labels "
                f"this cell reads at k = ({', '.join(other[0].k)}): positional labels are "
                "numbered arm by arm, so one irrep can carry different labels on two arms of "
                "its star; name the block at that arm, as the cell's blocks give it: "
                + "; ".join(f"(({', '.join(b.k)}), {b.irrep!r})" for b in blocks
                            if b.k == other[0].k))
        if not hits:
            raise ValueError(f"irreps names ({k}, {label!r}), which is no block of this cell: "
                             f"its blocks are {listing}")
        out.extend(hits)
    return tuple(sorted(set(out)))


def cell_candidates(parent, supercell, *, irreps=None) -> CellCandidates:
    """Every isotropy subgroup of ``parent``'s displacements in the cell ``supercell``, several irreps included.

    ``parent`` is a :class:`~rietx.schemas.structure.Phase`; ``supercell`` is
    the child cell P_c, a 3×3 matrix whose columns are its axes in the parent's
    fractions (:func:`~.subgroups.in_cell`'s argument, refused the same way).
    The result lists, for every class of ``in_cell``'s list that is an
    isotropy subgroup of the parent's displacements, the blocks (irreps of the
    parent group, one star each) its group allows modes in with their counts,
    each block's own isotropy group and whether it is primary, and the minimal
    sets of blocks whose groups meet in the class's.  The cell's blocks come
    from one :func:`~.distortion.distortion_basis` (a P1 child in the L₀
    cell); each class's counts from the blocks' characters; whether a class is
    an isotropy subgroup is decided twice, by the group of a generic field of
    its modes and by the counts of the groups above it, which must agree.

    ``irreps`` is ``None`` (every block) or a list of (k, label) pairs, k the
    block's own ``k`` (the arm its label is read at; −k too): rietx's labels
    are positional (``S1``, ``S2``, …) and numbered arm by arm, so one irrep
    can carry another label on another arm, and ``R4+`` is written as the
    (k, label) the cell's :attr:`CellCandidates.blocks` give it.  It is a **filter**: the candidates
    are then the isotropy subgroups of the named blocks' displacements alone
    (R4+ ⊕ M3+ gives the perovskite tilt systems of Howard & Stokes 1998,
    *Acta Cryst.* B**54**, 782).  And each candidate states the **hold**: the
    modes its group allows in the blocks not named, which a statement built
    from it holds at zero (:attr:`CandidateBlock.held`).  It never builds a
    model from components: a candidate is its group.

    Nothing is ranked and nothing is picked.  Displacive modes only (``kind``);
    strain is not in the filter.  There is no size limit: the cost is that of
    ``in_cell`` plus one basis in the L₀ cell and one pass over G/L₀ per class.

    Raises ``ValueError``, naming the fix, for ``in_cell``'s refusals, for a
    parent whose atoms share a site, for a parent cell its group refuses, and
    for an ``irreps`` that is a bare label, a bare pair, empty, or names a
    block the cell does not have (each refusal lists the cell's blocks).
    """
    from ..symmetry import resolve_group
    from .distortion import _distortion_basis, _refuse_shared_sites, _stated_parent_metric
    _refuse_shared_sites(parent)
    group = resolve_group(parent.space_group, parent.symmetry_operations)
    metric = _stated_parent_metric(parent, takes_reference=False)
    cell = in_cell(group, supercell)
    Q = cell._quotient
    big = np.array([[float(x) for x in row] for row in cell.sublattice])
    basis, ref = _distortion_basis(parent, _p1_phase(parent, big, metric), (big, np.zeros(3)),
                                   "parent", metric=metric)
    positions = np.asarray(ref.parent_frac, dtype=np.float64)
    action = _Action(Q, positions, big, metric)
    q_blocks = _whitened_blocks(basis, big, action.chol_t)
    chi = _characters(action, q_blocks)

    # every subgroup of the list, by (class, domain): masks, orders, counts per block
    where = [(c, d) for c, row in enumerate(cell._masks) for d in range(len(row))]
    packed = np.array([np.frombuffer(cell._masks[c][d], dtype=np.uint8) for c, d in where])
    row_of = {cd: i for i, cd in enumerate(where)}
    counts = np.empty((len(where), len(q_blocks)), dtype=np.int64)
    order = np.empty(len(where), dtype=np.int64)
    step = 2048
    for s in range(0, len(where), step):
        m = np.unpackbits(packed[s:s + step], axis=1, count=Q.n).astype(np.float64)
        order[s:s + step] = m.sum(axis=1).astype(np.int64)
        raw = (m @ chi) / m.sum(axis=1)[:, None]
        rounded = np.rint(raw)
        if np.max(np.abs(raw - rounded), initial=0.0) > 1e-6:
            raise RuntimeError("a mode count from the characters is not an integer; "
                               "this is a bug")  # pragma: no cover
        counts[s:s + step] = rounded.astype(np.int64)

    # the blocks of the stated cell: those L_c's own P1 keeps modes in
    p1 = len(where) - 1
    content = {k for star in cell.k_content for k in star}
    kept = [i for i in range(len(q_blocks)) if counts[p1, i] > 0]
    blocks = []
    for i in kept:
        comp = basis.components[i]
        arms = tuple(a for a in comp.arms if tuple(Fraction(c) for c in a) in content)
        blocks.append(CellBlock(k=comp.k, irrep=comp.irrep, arms=_folded_arms(group, arms),
                                n_modes=int(counts[p1, i])))
    counts = counts[:, kept]
    q_blocks = [q_blocks[i] for i in kept]

    named = None if irreps is None else _named_blocks(irreps, blocks, group)
    free = list(range(len(blocks))) if named is None else list(named)
    free_count = counts[:, free].sum(axis=1)

    # two generic fields of the named blocks, and every element's image of each
    rng = np.random.default_rng(2069)  # a fixed seed: the same draws on every call
    q_free = np.hstack([q_blocks[i] for i in free]) if free else np.zeros((3 * len(positions), 0))
    draws = [action.images(q_free @ rng.standard_normal(q_free.shape[1])) for _ in range(2)]
    # the arms a block's modes reach are read on a generic field of every block (held ones too)
    q_all = np.hstack(q_blocks)
    every = draws[0] if named is None else action.images(q_all @ rng.standard_normal(q_all.shape[1]))
    arm_table = _arm_projectors(action, q_blocks, [b.arms for b in blocks], group)

    candidates, not_isotropy = [], []
    for c, cls in enumerate(cell.classes):
        r = row_of[(c, 0)]
        h_packed = packed[r]
        h = np.unpackbits(h_packed, count=Q.n).astype(bool)
        supers = np.flatnonzero(_contained(h_packed, packed) & (order > order[r]))
        # check 2: no K above H keeps as many of the named blocks' modes
        iso2 = not np.any(free_count[supers] == free_count[r])
        # check 1: the elements that fix a generic field of Fix(H), two draws
        fields = [imgs[h].mean(axis=0) for imgs in draws]
        stab = action.fixing(fields[0])
        survivors = np.flatnonzero(stab & ~h)  # the second draw is asked only where the first fixed
        if survivors.size:
            stab[survivors] = action.fixing(fields[1], survivors)
        iso1 = bool(np.array_equal(stab, h))
        if iso1 != iso2:
            raise RuntimeError(
                f"the two isotropy checks disagree on class {c} ({cls.symbol}, index "
                f"{cls.index}): the generic field says {iso1}, the counts say {iso2}; "
                "this is a bug, not a tolerance")
        if not iso1:
            not_isotropy.append(c)
            continue
        cand_blocks, free_masks = [], []
        generic = fields[0] if named is None else every[h].mean(axis=0)
        held_total = 0
        all_supers = np.concatenate([[r], supers])
        for i in range(len(blocks)):
            n_b = int(counts[r, i])
            if n_b == 0:
                continue
            top = _largest_with(n_b, counts[:, i], all_supers, order, packed)
            mask = np.unpackbits(packed[top], count=Q.n).astype(bool)
            held = i not in free
            cb = q_blocks[i].T @ generic
            nb = float(cb @ cb)
            if nb <= 1e-20:  # pragma: no cover - a block with modes has a generic field in it
                raise RuntimeError("a generic field has no part in a block its group allows; "
                                   "this is a bug")
            arms = tuple(a for a, pi in arm_table[i][1] if float(cb @ pi @ cb) > 1e-9 * nb)
            cand_blocks.append(CandidateBlock(
                block=i, k=blocks[i].k, irrep=blocks[i].irrep, n_modes=n_b, held=held,
                isotropy=where[top],
                primary=bool(np.array_equal(mask, h)), arms=arms))
            if held:
                held_total += n_b
            else:
                free_masks.append(mask)
        sets = _minimal_sets(h, free_masks)
        free_positions = [j for j, b in enumerate(cand_blocks) if not b.held]
        candidates.append(CellCandidate(
            subgroup=cls, blocks=tuple(cand_blocks), n_modes=int(free_count[r]),
            n_held=held_total,
            minimal_sets=tuple(tuple(free_positions[j] for j in s) for s in sets)))
    return CellCandidates(
        parent=parent.name, kind="displacive", cell=cell, blocks=tuple(blocks), irreps=named,
        candidates=tuple(candidates), not_isotropy=tuple(not_isotropy), positions=positions,
        species=tuple(ref.species),
        _arms=(lambda u: (u @ action.chol_t.T).reshape(-1), arm_table),
        _state=(action, q_blocks, Q.n))
