"""The magnetic candidates of every arm of a star of k at once (WP-1418, #361, #2331).

**Not a public API.**  The return type is a maintainer's call that has not been
made, so the module is private and nothing in the package calls it.

::

    full_star_candidates(space_group, site_xyz, arms, *, irreps=None, cell=None,
                         identify_groups=True) -> StarCandidates
    StarCandidates.mode_fields(candidate)      -> (n, N, 3) array
    StarCandidates.arm_shares(field)           -> tuple of ArmShare

:func:`~.isotropy.candidates` takes one arm (one pair k, −k).  A structure that
carries several arms of one star at once is a point of the larger order parameter
built over the whole star, and has its own magnetic space group (MSG).  This module lists those
groups, one per G-conjugacy class, for each irrep of the star a site carries.  A
structure with fewer arms is a direction of the same order parameter, so it is in
the list too.  It lists and states; it ranks nothing and picks nothing.

**Two routes, compared on every call.**  With L₀ the translations every arm leaves
alone, all of it happens in the finite group (G/L₀) × {1, 1′}.

- *Groups* (:func:`_group_route`).  A magnetic group in the star's cell is H, or
  K ∪ (H∖K)·1′ with K a subgroup of index 2 in H (Opechowski & Guccione 1965,
  in *Magnetism* IIA, ch. 3; Litvin 2013, *Magnetic Group Tables*), both read off
  :func:`~rietx.crystallography.representation.subgroups.in_cell`'s list.  The
  number of modes it keeps in an irrep of the star is a sum of characters, with 1′
  acting as −1, and it is an isotropy subgroup when no larger group keeps as many
  (Stokes & Hatch 1988).  No matrix and no atom enters.
- *Directions* (:func:`_direction_route`).  The small irrep at the first arm is
  induced over the arms (Bradley & Cracknell 1972, § 4.1), made real, and the
  subspaces its elements fix are intersected until nothing new appears.  No list of
  subgroups enters.

Each route ends in sets of elements of one finite group, so they are compared as
sets, with no tolerance and no identification by a table.  A difference raises.
What the comparison cannot see is an error in the small irreps, which both routes
start from: the site's modes and the published structures in the tests check those.

**The site** enters through its mode vectors alone.  An irrep's copies on one orbit
are the 3 × r blocks on the first atom that its site-symmetry group leaves alone
(Frobenius reciprocity), carried to the other atoms by the group; so a general
position costs hardly more than a special one.

**Reach.**  Commensurate k only, one irrep of the star at a time (a field of two
irreps is a pairing this does not list), moments only, one orbit per call.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from fractions import Fraction

import numpy as np

from ..representation import irreps as _irreps
from ..representation import modes as _modes
from ..representation.cell_candidates import ArmShare, CellBlock
from ..representation.order_parameter import (
    ISOTROPY_ATOL,
    OrderParameterDirection,
    _direction_label,
    _projector_rows,
)
from ..representation.subgroups import _I3
from ..wyckoff import _compatible_lattice
from . import isotropy as _iso
from . import operators as _operators
from .operators import MagneticGroup, MagneticOperator, MagneticSpaceGroupId

KVector = tuple[Fraction, Fraction, Fraction]


# ------------------------------------------- the cell list and its action (chunks A and B)

def _star_cell(sg, star):
    """The star's cell as (basis, G/L₀, ``in_cell``'s masks by class).

    The basis is that of the lattice every arm leaves alone, reduced as
    :func:`~.isotropy.magnetic_cell` reduces an arm's.  The one place that reads the
    internals of chunk A's list.
    """
    from ..representation.subgroups import in_cell

    compatible = np.asarray(_compatible_lattice(sg), dtype=np.float64)
    rows = _iso._reduce_basis(
        _iso._size_reduce(_iso._arm_lattice(sg, star), compatible), compatible)
    basis = _iso._fraction_matrix([[rows[j][i] for j in range(3)] for i in range(3)])
    cell = in_cell(sg, basis)
    volumes = [abs(np.linalg.det(np.array(m, dtype=np.float64))) for m in (basis, cell.sublattice)]
    if abs(volumes[0] - volumes[1]) > 1e-9:
        raise RuntimeError("the star's cell is not kept by the point group; "
                           "this is a bug")  # pragma: no cover - a whole star is kept
    return basis, cell._quotient, cell._masks


def _moment_action(Q, positions, big, metric):
    """G/L₀ on the moments of ``positions``, whitened: chunk B's polar action times det R."""
    from ..representation.cell_candidates import _Action

    action = _Action(Q, positions, big, metric)
    action.rot = action.rot * np.round(np.linalg.det(action.rot))[:, None, None]
    return action


def _named(irreps, blocks, sg):
    from ..representation.cell_candidates import _named_blocks

    return _named_blocks(irreps, list(blocks), sg)


# ------------------------------------------------------------------------- records

@dataclass(frozen=True, eq=False)
class StarCandidate:
    """One magnetic group of one irrep of the whole star, by G-conjugacy class.

    ``block`` indexes :attr:`StarCandidates.blocks` (the irrep).  ``group`` is the
    operator list in the star's cell (:attr:`StarCandidates.basis`) and
    ``identification`` spglib's name for it, ``None`` where it has none or was not
    asked.  ``direction`` is the order-parameter direction: its ``subspace`` is in
    coordinates that run arm by arm, its label separates the arms by ``;``, its
    ``stabilizer`` holds (element of G/L₀, time reversal) pairs, and its
    ``conjugates`` counts the class's members.  ``arms`` are the arms the direction
    reaches, k and −k written once.  ``free_amplitudes`` counts the real
    amplitudes at the site: the direction's rank times the irrep's copies there.

    One group stands for the class, so where the parent has an improper operation the
    mirror image of a chiral group is a conjugate and has no row of its own.
    ``class_names`` are the BNS numbers of every member, the listed group's first: two
    arms of (¼, 0, 0) in I 4₁ m d give ("76.11", "78.23").  A member spglib cannot
    name is left out, so it is empty where the group is unidentified.
    """

    block: int
    irrep: str
    direction: OrderParameterDirection
    arms: tuple[KVector, ...]
    group: MagneticGroup
    identification: MagneticSpaceGroupId | None
    class_names: tuple[str, ...]
    free_amplitudes: int

    @property
    def bns_number(self) -> str:
        return "unidentified" if self.identification is None else self.identification.bns_number

    @property
    def label(self) -> str:
        return f"{self.irrep}{self.direction.label}"


@dataclass(frozen=True, eq=False)
class StarCandidates:
    """Every magnetic group of each irrep of a whole star, at one site.

    ``arms`` is the star as it was given, k and −k once; the irreps are labelled at
    ``arms[0]`` (rietx's positional labels, not CDML ones).  ``basis`` is the
    star's cell, columns in the parent's fractions, and ``lattice`` its row-vector
    lattice in Å, with ``cell_reading`` the record of how ``cell=`` was read (``None``
    for the placeholder).  ``blocks`` are the irreps the site carries and ``irreps`` the
    indices ``irreps=`` named, or ``None``.  ``positions`` are the site's atoms in
    the star's cell, in parent fractions.
    """

    space_group: object
    site: tuple[float, float, float]
    arms: tuple[KVector, ...]
    basis: tuple[tuple[Fraction, ...], ...]
    lattice: np.ndarray
    blocks: tuple[CellBlock, ...]
    irreps: tuple[int, ...] | None
    candidates: tuple[StarCandidate, ...]
    positions: np.ndarray = field(repr=False)
    _state: "_SiteState" = field(repr=False)
    cell_reading: object = None  # rietx.crystallography.metric.CellReading | None

    def __len__(self) -> int:
        return len(self.candidates)

    def __iter__(self):
        return iter(self.candidates)

    def mode_fields(self, candidate: StarCandidate) -> np.ndarray:
        """The candidate's moment patterns, ``(free_amplitudes, N, 3)`` in parent fractions.

        One pattern per free amplitude on the atoms of ``positions``, orthonormal in
        the cell's metric summed over the star's cell; any combination is invariant
        under ``candidate.group``.
        """
        modes = self._state.modes[candidate.block]                       # (copies, 3N, r)
        rows = np.einsum("cnr,dr->cdn", modes, candidate.direction.subspace)
        return self._state.unwhiten(rows.reshape(-1, modes.shape[1]))

    def arm_shares(self, field) -> tuple[ArmShare, ...]:
        """Each arm's share of each irrep's part of ``field``, by translation phases alone.

        ``field`` is one moment per atom of ``positions``, ``(N, 3)`` in parent
        fractions.  Its part u in an irrep is split over the arms by
        P_k·u = (1/n) Σ_t e^{−2πi k·t} T_t·u, k and −k together, and the shares
        ‖P_{±k}·u‖²/‖u‖² sum to 1.  An arm's amplitude is the irrep's times
        √share, both in the units of ‖u‖: the root sum of squares of the moments over
        the star's cell.  Nothing depends on the basis inside an irrep.  An irrep the
        field does not reach has no row; every irrep of the star is asked, named or not.

        ‖·‖ is a length in the parent's cell, so without ``cell=`` this is refused, but
        for a cubic parent, whose cell only scales it.
        """
        u = np.asarray(field, dtype=np.float64)
        if u.shape != self.positions.shape:
            raise ValueError(f"field must be one moment per atom of positions, shape "
                             f"{self.positions.shape} (parent fractions), not {u.shape}")
        if not np.all(np.isfinite(u)):
            raise ValueError("field must be finite moments")
        if self.cell_reading is None and not self._state.metric_is_a_scale:
            raise ValueError("arm shares compare moments along different axes, so they need the "
                             "parent's cell: call full_star_candidates again with cell=")
        x = self._state.whiten(u)
        out = []
        for index, (block, modes) in enumerate(zip(self.blocks, self._state.modes)):
            basis = modes.transpose(1, 0, 2).reshape(modes.shape[1], -1)
            part = basis @ (basis.T @ x)
            norm2 = float(part @ part)
            if norm2 <= ISOTROPY_ATOL ** 2 * float(x @ x):
                continue
            for arm, weight in zip(self.arms, self._state.arm_norms(part, self.arms)):
                out.append(ArmShare(block=index, k=block.k, irrep=block.irrep,
                                    arm=_text(arm), share=weight / norm2))
        return tuple(out)

    def __str__(self) -> str:
        from ..representation.subgroups import _symbol_of

        head = (f"{_symbol_of(self.space_group)}, site {self.site}, whole star "
                f"{_arm_list(self.arms)}: {len(self.candidates)} candidates")
        read = self.cell_reading
        moved = [f"cell=: {read}"] if read is not None and read.moved else []
        return "\n".join([head] + moved + [
            f"  {c.label}  BNS {' or '.join(c.class_names) or c.bns_number}  {c.free_amplitudes} amplitudes  "
            f"arms {_arm_list(c.arms)}" for c in self.candidates])


def _text(k) -> tuple[str, str, str]:
    return tuple(str(c) for c in k)  # type: ignore[return-value]


def _arm_list(arms) -> str:
    return ", ".join(f"({', '.join(_text(a))})" for a in arms)


# ------------------------------------------------------------------- the arm list

def _whole_star(sg, arms) -> tuple[KVector, ...]:
    """``arms`` read exactly, k and −k once, refused by name unless it is a whole star.

    Over part of a star a small irrep is not one irrep of the group that keeps those
    arms: the two-dimensional one at two of P m -3 m's three arms (⅓, 0, 0) splits
    into two inequivalent halves.  So fewer arms is a direction, never an input.
    """
    listed = None if isinstance(arms, str) else list(arms)
    if not listed or any(isinstance(a, (str, int, float, Fraction, np.number)) for a in listed):
        raise ValueError(f"arms must be a list of propagation vectors, every arm of one star, "
                         f"not {arms!r}; for one arm write [(k1, k2, k3)]")
    given: list[KVector] = []
    for arm in listed:
        k = _irreps.as_kvector(arm)
        if not _iso._two_k_in_lattice(sg, k):
            _iso._refuse_a_float_k(arm, k, sg)
        if not any(_same_arm(sg, k, g) for g in given):
            given.append(k)
    star: list[KVector] = []
    for k in _irreps.star(sg, given[0]):
        if not any(_same_arm(sg, k, s) for s in star):
            star.append(k)
    missing = [s for s in star if not any(_same_arm(sg, s, g) for g in given)]
    extra = [g for g in given if not any(_same_arm(sg, s, g) for s in star)]
    if missing or extra:
        parts = [f"missing {_arm_list(missing)}"] if missing else []
        parts += [f"not in that star: {_arm_list(extra)}"] if extra else []
        raise ValueError(
            f"arms = {_arm_list(given)} is not the whole star of ({', '.join(_text(given[0]))}) "
            f"in {sg.xhm()!r}, k and -k counted once: {'; '.join(parts)}. Give every arm: "
            f"{_arm_list(given[:1] + [s for s in star if not _same_arm(sg, s, given[0])])}. A "
            f"structure with fewer arms is one of the directions the whole star lists (the "
            f"candidate's arms say which); for one arm alone use isotropy.candidates")
    return tuple(given)


def _same_arm(sg, a: KVector, b: KVector) -> bool:
    return (_irreps.equivalent_kvectors(sg, a, b)
            or _irreps.equivalent_kvectors(sg, a, tuple(-c for c in b)))


# ----------------------------------------------- the small irreps on the elements of G/L0

class _Little:
    """The little group G_k inside G/L₀, and the small irreps on each of its elements.

    ``member[e]`` says whether element e keeps k.  A small irrep's matrix at
    {W | w + a} is D(W)·exp(−2πi k·a), the convention of
    :class:`~rietx.crystallography.representation.irreps.SmallIrrep`.
    """

    def __init__(self, sg, k: KVector, Q):
        little = _irreps.little_group(sg, k)
        index = {tuple(tuple(int(x) for x in row) for row in r): i
                 for i, r in enumerate(little.rotations)}
        self.member = np.zeros(Q.n, dtype=bool)
        self.op = np.zeros(Q.n, dtype=np.intp)
        self.phase = np.ones(Q.n, dtype=complex)
        for e in range(Q.n):
            i = index.get(tuple(tuple(int(x) for x in row) for row in Q.rotation(e)))
            if i is None:
                continue
            shift = sum(kc * (t - w) for kc, t, w in
                        zip(k, Q.translation(e), little.translations[i])) % 1
            self.member[e], self.op[e] = True, i
            self.phase[e] = np.exp(-2j * math.pi * float(shift))

    def characters(self, irrep) -> np.ndarray:
        return np.where(self.member, np.asarray(irrep.characters)[self.op] * self.phase, 0)

    def matrices(self, irrep) -> np.ndarray:
        d = np.asarray(irrep.matrices)[self.op] * self.phase[:, None, None]
        return np.where(self.member[:, None, None], d, 0)


def _coset_representatives(Q, member, within) -> list[int]:
    """One element of ``within`` per left coset of the subgroup ``member``, the identity first."""
    left = np.array(within, dtype=bool)
    keep = np.flatnonzero(member)
    out = []
    while left.any():
        g = int(np.argmax(left))
        out.append(g)
        left[Q.mul[g, keep]] = False
    return out


@dataclass(frozen=True, eq=False)
class _StarIrrep:
    """One physically irreducible representation of G over the whole star.

    ``members`` are the small irreps at the first arm that induce it (two where −k
    carries one onto the other); ``character`` its real character on G/L₀.
    """

    label: str
    members: tuple
    character: np.ndarray
    dimension: int


def _star_irreps(sg, k: KVector, Q, little: _Little) -> tuple[_StarIrrep, ...]:
    """The real irreps of the whole star of k, by the Frobenius formula.

    χ(g) = Σ_a χ_k(a⁻¹ g a) over the left cosets a·G_k; where the Frobenius–Schur
    indicator (1/n) Σ χ(g²) is 1 that is the real irrep's character, and otherwise
    χ + χ* is (Bradley & Cracknell 1972, eq. 1.3.12 and § 4.1).
    """
    cosets = _coset_representatives(Q, little.member, np.ones(Q.n, dtype=bool))
    square = Q.mul[np.arange(Q.n), np.arange(Q.n)]
    found: list[list] = []
    for irrep in _irreps.small_irreps(sg, k):
        chi_k = little.characters(irrep)
        chi = sum(chi_k[Q.conj[Q.inv[a]]] for a in cosets)
        indicator = _integer(np.mean(chi[square]).real, "a Frobenius-Schur indicator")
        real = chi.real if indicator == 1 else 2.0 * chi.real
        for entry in found:
            if np.allclose(entry[1], real, atol=1e-6):
                entry[0].append(irrep)
                break
        else:
            found.append([[irrep], real])
    # at 2k in L* `candidates` names a conjugate pair by its first member, elsewhere by both
    first_only = _iso._two_k_in_lattice(sg, k)
    return tuple(_StarIrrep(
        label=members[0].label if first_only else "+".join(m.label for m in members),
        members=tuple(members), character=real, dimension=_integer(real[0], "a dimension"))
        for members, real in found)


def _integer(value: float, what: str) -> int:
    if abs(value - round(value)) > 1e-6:  # pragma: no cover - an arithmetic identity
        raise RuntimeError(f"{what} came out as {value!r}, not an integer; this is a bug")
    return int(round(value))


# ------------------------------------------------------------------ route 1: the groups

def _group_route(Q, masks, characters) -> list[dict[bytes, int]]:
    """Per irrep, the isotropy subgroups as {key of the member first met: modes kept}.

    ``masks`` is ``in_cell``'s list by class.  Every magnetic group in the cell is H
    or K ∪ (H∖K)·1′ with [H : K] = 2, so taking H over one member of each class and
    K over the whole list meets every G-conjugacy class.  Such a group keeps
    n = (2·Σ_K χ − Σ_H χ)/|H| modes of a character χ (n = Σ_H χ/|H| for H alone).

    The groups are met largest first.  n never grows with the group, and the
    symmetry group of a generic field of the n modes keeps the same n and holds
    every group that keeps them; so a group is an isotropy subgroup exactly when no
    isotropy subgroup already met with the same n contains it.
    """
    packed = np.array([np.frombuffer(m, dtype=np.uint8) for row in masks for m in row])
    first = np.cumsum([0] + [len(row) for row in masks])[:-1]
    chi = np.column_stack(characters)
    order = np.empty(len(packed), dtype=np.int64)
    sums = np.empty((len(packed), chi.shape[1]))
    for s in range(0, len(packed), 2048):
        m = np.unpackbits(packed[s:s + 2048], axis=1, count=Q.n).astype(np.float64)
        order[s:s + 2048] = m.sum(axis=1).astype(np.int64)
        sums[s:s + 2048] = m @ chi
    words = _words(packed)
    by_order = {int(o): np.flatnonzero(order == o) for o in np.unique(order)}
    out: list[dict[bytes, int]] = [{} for _ in characters]
    met: list[dict[int, list]] = [{} for _ in characters]
    empty = np.zeros(words.shape[1], dtype=np.uint64)
    for h in sorted(first, key=lambda i: -order[i]):
        size = int(order[h])
        pairs = [(empty, None, sums[h] / size)]
        if size % 2 == 0 and size // 2 in by_order:
            half = by_order[size // 2]
            kept = (2.0 * sums[half] - sums[h]) / size
            half, kept = half[(kept > 0.5).any(axis=1)], kept[(kept > 0.5).any(axis=1)]
            inside = ~np.any(words[half] & ~words[h], axis=1)
            pairs += [(words[h] & ~words[j], j, n) for j, n in zip(half[inside], kept[inside])]
        for primed, j, counts in pairs:
            unprimed = words[h] if j is None else words[j]
            for b, value in enumerate(counts):
                n = _integer(value, "a mode count")
                if n <= 0:
                    continue
                seen = met[b].setdefault(n, [])
                if any(np.any(~np.any((unprimed & ~u) | (primed & ~p), axis=1)) for u, p in seen):
                    continue
                conjugates = _conjugates(Q, _mask(unprimed, primed, Q.n))
                rows = np.array([np.frombuffer(c, dtype=np.uint8) for c in conjugates])
                halves = rows.reshape(len(rows), 2, -1)
                seen.append((_words(halves[:, 0]), _words(halves[:, 1])))
                out[b][conjugates[0]] = n
    return out


def _words(packed: np.ndarray) -> np.ndarray:
    """Rows of packed bits as uint64 words, zero-padded."""
    width = -(-packed.shape[1] // 8) * 8
    padded = np.zeros((len(packed), width), dtype=np.uint8)
    padded[:, :packed.shape[1]] = packed
    return padded.view(np.uint64)


def _mask(unprimed_words, primed_words, n: int) -> np.ndarray:
    """A group as a (2, n) mask: row 0 the elements without 1′, row 1 those with it."""
    rows = np.array([unprimed_words, primed_words]).view(np.uint8)
    return np.unpackbits(rows, axis=1, count=n).astype(bool)


def _conjugates(Q, mask: np.ndarray, movers=None) -> list[bytes]:
    """The distinct g·H·g⁻¹ of a (2, n) mask, itself first, each packed row by row."""
    movers = np.arange(Q.n) if movers is None else movers
    rows = [np.flatnonzero(row) for row in mask]
    out: dict[bytes, None] = {}
    for s in range(0, len(movers), 256):
        g = movers[s:s + 256]
        moved = np.zeros((len(g), 2, Q.n), dtype=bool)
        for part, members in enumerate(rows):
            moved[np.arange(len(g))[:, None], part, Q.conj[g][:, members]] = True
        for key in np.packbits(moved, axis=2):
            out.setdefault(key.tobytes())
    return list(out)


# -------------------------------------------------------------- route 2: the directions

@dataclass(frozen=True, eq=False)
class _StarSpace:
    """A real irrep over an arm list: ``matrices[e]`` for the elements in ``elements``.

    Coordinates run arm by arm, ``width`` of them each.
    """

    elements: np.ndarray            # indices into G/L0
    matrices: np.ndarray            # (n_elements, r, r), orthogonal
    width: int


def _star_space(sg, Q, little: _Little, irrep, arms) -> _StarSpace:
    """``irrep`` induced from the first arm over ``arms`` and made real.

    The group is that of the elements that keep the arm list, all of G/L₀ over a
    whole star.  Ind(g)_ab = D(a⁻¹ g b) over the left cosets of G_k; written as a real
    matrix it is one real irrep or two copies of one, and the first eigenspace of a
    random symmetric element of its commutant is one copy (as
    :func:`~.isotropy._split_into_copies`).
    """
    keep = np.array([all(any(_same_arm(sg, _moved(Q.rotation(e), a), b) for b in arms)
                         for a in arms) for e in range(Q.n)])
    elements = np.flatnonzero(keep)
    cosets = _coset_representatives(Q, little.member & keep, keep)
    small = little.matrices(irrep)
    d, m = irrep.dimension, len(cosets)
    induced = np.zeros((len(elements), m * d, m * d), dtype=complex)
    for i, a in enumerate(cosets):
        for j, b in enumerate(cosets):
            inner = Q.mul[Q.mul[Q.inv[a], elements], b]
            induced[:, i * d:(i + 1) * d, j * d:(j + 1) * d] = small[inner]
    real = np.block([[induced.real, -induced.imag], [induced.imag, induced.real]])
    n = real.shape[1]
    if not np.allclose(real @ real.transpose(0, 2, 1), np.eye(n), atol=ISOTROPY_ATOL):
        raise RuntimeError("an induced matrix is not orthogonal; this is a bug")  # pragma: no cover
    x = np.random.default_rng(_iso._COPY_SPLIT_SEED).normal(size=(n, n))
    commutant = np.mean(real.transpose(0, 2, 1) @ (x + x.T) @ real, axis=0)
    values, vectors = np.linalg.eigh(commutant)
    copy = vectors[:, np.abs(values - values[0]) <= 1e3 * ISOTROPY_ATOL * np.max(np.abs(values))]
    matrices = copy.T @ real @ copy
    basis, width = _arm_by_arm(sg, Q, elements, matrices, arms)
    return _StarSpace(elements=elements, matrices=basis.T @ matrices @ basis, width=width)


def _moved(rotation, k: KVector) -> KVector:
    """Rᵀ·k, the reciprocal-space action (root ``CLAUDE.md`` § Invariants)."""
    return tuple(sum(Fraction(rotation[a][b]) * k[a] for a in range(3))
                 for b in range(3))  # type: ignore[return-value]


def _arm_by_arm(sg, Q, elements, matrices, arms) -> tuple[np.ndarray, int]:
    """An orthonormal basis that runs arm by arm, each arm's block an image of the first's.

    The translations split the space by arm.  Inside the first arm the vectors are
    those a single element fixes, where one fixes a line, so that a direction's label
    is short; the choice is a gauge and moves no group.
    """
    r = matrices.shape[1]
    shifts = {i: Q.translation(e) for i, e in enumerate(elements)
              if Q.rotation(e) == _I3}

    def on_arm(k):
        phases = np.array([math.cos(2 * math.pi * float(sum(a * b for a, b in zip(k, t)) % 1))
                           for t in shifts.values()])
        p = np.tensordot(phases, matrices[list(shifts)], axes=(0, 0)) / len(shifts)
        return p if _iso._two_k_in_lattice(sg, k) else 2.0 * p

    first = _range(on_arm(arms[0]))
    width = first.shape[1]
    keeps_first = [i for i, e in enumerate(elements)
                   if _same_arm(sg, _moved(Q.rotation(e), arms[0]), arms[0])]
    chosen = np.zeros((r, 0))
    rest = first
    while rest.shape[1] > 1:
        inner = rest.T @ matrices[keeps_first] @ rest
        values, vectors = np.linalg.eigh(0.5 * (inner + inner.transpose(0, 2, 1)))
        fixed = values > 1.0 - ISOTROPY_ATOL
        lines = np.flatnonzero(fixed.sum(axis=1) == 1)
        line = vectors[lines[0]][:, -1] if lines.size else np.eye(rest.shape[1])[0]
        chosen = np.column_stack([chosen, rest @ line])
        rest = _range(rest @ rest.T - np.outer(rest @ line, rest @ line))
    chosen = np.column_stack([chosen, rest])
    blocks = [chosen]
    for arm in arms[1:]:
        projector = on_arm(arm)
        carried = next(m @ chosen for m in matrices
                       if np.allclose(projector @ m @ chosen, m @ chosen, atol=ISOTROPY_ATOL))
        blocks.append(carried)
    basis = np.hstack(blocks)
    if basis.shape != (r, r):  # pragma: no cover - the arms tile the induced space
        raise RuntimeError("the arms do not tile the star's order parameter; this is a bug")
    return basis, width


def _range(projector: np.ndarray) -> np.ndarray:
    values, vectors = np.linalg.eigh(0.5 * (projector + projector.T))
    return vectors[:, values > 0.5]


def _direction_route(Q, space: _StarSpace) -> dict[bytes, tuple[np.ndarray, np.ndarray, list[bytes]]]:
    """One direction per class: {key: (basis rows of the fixed subspace, mask, conjugates)}.

    The subspaces fixed by single elements (R(g) without 1′, −R(g) with it) are
    intersected until nothing new appears (Stokes & Hatch 1988), as
    :func:`~rietx.crystallography.representation.order_parameter.isotropy_directions`
    does, with two changes that make a whole star reachable.  A subspace is named by
    the set of elements that fix it, an exact key; and when one is new its whole
    conjugacy class is entered with it, so one member per class is followed.  The
    closure needs no member limit: its members are subgroups of a finite group.
    """
    r = space.matrices.shape[1]
    signed = np.concatenate([space.matrices, -space.matrices])
    symmetric = 0.5 * (signed + signed.transpose(0, 2, 1))   # eigenvalue 1 iff fixed
    values, vectors = np.linalg.eigh(symmetric)
    fixed: dict[bytes, np.ndarray] = {}
    for w, v in zip(values, vectors):
        v = v[:, w > 1.0 - ISOTROPY_ATOL]
        if v.shape[1]:
            p = v @ v.T
            fixed.setdefault((np.round(p, 6) + 0.0).tobytes(), p)
    projectors = np.array(list(fixed.values()))
    at = np.concatenate([space.elements, space.elements])
    primed = np.repeat([0, 1], len(space.elements))

    def stabiliser(basis):
        moved = np.max(np.abs(signed @ basis - basis), axis=(1, 2))
        inside = moved <= 1e-7
        if np.any(~inside & (moved < 1e-4)):
            raise RuntimeError("an element neither fixes nor moves a subspace clearly; "
                               "this is a bug")  # pragma: no cover
        mask = np.zeros((2, Q.n), dtype=bool)
        mask[primed[inside], at[inside]] = True
        return mask

    out: dict[bytes, tuple] = {}
    known: set[bytes] = set()

    def enter(basis) -> bool:
        mask = stabiliser(basis)
        if np.packbits(mask, axis=1).tobytes() in known:
            return False
        members = _conjugates(Q, mask, space.elements)
        known.update(members)
        out[members[0]] = (_projector_rows(basis @ basis.T), mask, members)
        return True

    enter(np.eye(r))
    frontier = [np.eye(r)]
    while frontier:
        basis = frontier.pop()
        w, v = np.linalg.eigh(basis.T @ projectors @ basis)
        tried: set[bytes] = set()
        for values, vectors in zip(w, v):
            keep = values > 1.0 - ISOTROPY_ATOL
            if not keep.any() or keep.all():
                continue
            smaller = basis @ vectors[:, keep]
            name = (np.round(smaller @ smaller.T, 6) + 0.0).tobytes()
            if name in tried:                    # a repeat only saves work: enter() decides
                continue
            tried.add(name)
            if enter(smaller):
                frontier.append(smaller)
    return out


def _agree(label: str, groups: dict[bytes, int], directions: dict) -> list[tuple]:
    """Each direction with the modes route 1 counts for its group; raises unless one to one."""
    owner = {member: key for key, (_, _, members) in directions.items() for member in members}
    hits: dict[bytes, int] = {}
    for key, n in groups.items():
        target = owner.get(key)
        if target is None or target in hits:
            hits = {}
            break
        hits[target] = n
    if len(hits) != len(directions) or any(
            directions[k][0].shape[0] != n for k, n in hits.items()):
        raise RuntimeError(
            f"the two routes disagree on {label}: the cell's subgroups give {len(groups)} "
            f"magnetic groups and the order parameter {len(directions)} directions, not one "
            f"to one with the same number of modes; this is a bug, not a tolerance")
    return list(directions.values())


def _labels(directions, width: int):
    """Sorted (label, rows, mask, conjugates): by rank, then larger group, then label."""
    rows = []
    for subspace, mask, members in directions:
        text = _direction_label(subspace)
        if text:
            parts = text[1:-1].split(",")
            text = "(" + ";".join(",".join(parts[i:i + width])
                                  for i in range(0, len(parts), width)) + ")"
        rows.append((text or f"(rank {len(subspace)})", subspace, mask, members))
    rows.sort(key=lambda r: (len(r[1]), -int(r[2].sum()), r[0], min(r[3])))
    count: dict[str, int] = {}
    for r in rows:
        count[r[0]] = count.get(r[0], 0) + 1
    running: dict[str, int] = {}
    out = []
    for text, *rest in rows:
        running[text] = running.get(text, 0) + 1
        out.append((text if count[text] == 1 else f"{text}#{running[text]}", *rest))
    return out


# ----------------------------------------------------------------------- the site

class _SiteState:
    """The site's atoms in the star's cell, the action on their moments, each irrep's modes."""

    def __init__(self, sg, representation, Q, big, metric):
        orbit = np.asarray(representation.positions, dtype=np.float64)
        translations = [e for e in range(Q.n) if Q.rotation(e) == _I3]
        self.shifts = [Q.translation(e) for e in translations]
        t = np.array([[float(x) for x in s] for s in self.shifts])
        self.positions = (orbit[:, None, :] + t[None, :, :]).reshape(-1, 3)
        self.action = _moment_action(Q, self.positions, big, metric)
        self.n_orbit = len(orbit)
        self._chol = self.action.chol_t
        self._chol_inv = np.linalg.inv(self._chol)
        self._sg = sg
        # invariant metrics of the point group: 1 for a cubic parent, 2 or more otherwise
        turns = np.array([Q.rotation(e) for e in range(Q.n)], dtype=np.float64)
        traces = np.trace(turns, axis1=1, axis2=2) ** 2 + np.trace(turns @ turns, axis1=1, axis2=2)
        self.metric_is_a_scale = _integer(np.mean(traces) / 2.0, "a count of metrics") == 1
        self.modes: tuple[np.ndarray, ...] = ()

    def whiten(self, u: np.ndarray) -> np.ndarray:
        return (u @ self._chol.T).reshape(-1)

    def unwhiten(self, x: np.ndarray) -> np.ndarray:
        return x.reshape(len(x), -1, 3) @ self._chol_inv.T

    def arm_norms(self, x: np.ndarray, arms) -> list[float]:
        """‖P_{±k}·x‖² per arm, from the phases of the translations alone."""
        u = x.reshape(self.n_orbit, len(self.shifts), 3)
        out = []
        for k in arms:
            phase = np.array([float(sum(a * b for a, b in zip(k, t)) % 1) for t in self.shifts])
            wave = np.tensordot(np.exp(-2j * math.pi * phase), u, axes=(0, 1)) / len(self.shifts)
            one = 1 if _iso._two_k_in_lattice(self._sg, k) else 2
            out.append(one * len(self.shifts) * float(np.sum(np.abs(wave) ** 2)))
        return out

    def irrep_modes(self, matrices: np.ndarray) -> np.ndarray:
        """Every copy of a real irrep of G/L₀ in the moments: ``(copies, 3N, r)``, orthonormal.

        A copy is a map T with ρ(g)·T = T·R(g).  On the first atom it is a 3 × r block
        the site-symmetry group leaves alone, and T at the image of that atom under g
        is ρ(g)·T₀·R(g)ᵀ, so the copies are the fixed space of a small matrix.
        """
        rot, src = self.action.rot, self.action.src
        n_atoms, r = src.shape[1], matrices.shape[1]
        # element e moves atom src[e][m] onto m, so atom 0 goes where src[e] is 0
        lands = np.argmax(src == 0, axis=1)
        site = np.flatnonzero(lands == 0)
        average = np.zeros((3 * r, 3 * r))
        for e in site:
            average += np.kron(rot[e], matrices[e])
        blocks = _range(average / len(site)).T.reshape(-1, 3, r)
        carrier = np.full(n_atoms, -1)
        carrier[lands[::-1]] = np.arange(len(lands))[::-1]
        if np.any(carrier < 0):  # pragma: no cover - one orbit
            raise RuntimeError("the site's atoms are not one orbit; this is a bug")
        scale = math.sqrt(r / n_atoms)
        copies: list[np.ndarray] = []
        for block in blocks:
            full = np.einsum("nij,jk,nlk->nil", rot[carrier], block, matrices[carrier])
            full = full.reshape(3 * n_atoms, r)
            for known in copies:         # T_known^T·T commutes with R: what is left is a copy too
                full = full - known @ (known.T @ full)
            size = float(np.linalg.norm(full)) / math.sqrt(r)
            if size * scale > 1e3 * ISOTROPY_ATOL:
                copies.append(full / size)
        return np.array(copies).reshape(-1, 3 * n_atoms, r)

    def check(self, modes: np.ndarray, matrices: np.ndarray, label: str) -> None:
        """ρ(g)·T = T·R(g) on every element, on one random vector of the irrep per copy."""
        v = np.random.default_rng(_iso._COPY_SPLIT_SEED).normal(size=matrices.shape[1])
        for copy in modes:
            gap = np.max(np.abs(self.action.images(copy @ v) - (matrices @ v) @ copy.T))
            if gap > 1e3 * ISOTROPY_ATOL:  # pragma: no cover - an identity of the construction
                raise RuntimeError(f"the modes of {label} do not transform as the irrep "
                                   f"(largest change {gap:.3g}); this is a bug, not a tolerance")


# ------------------------------------------------------------------------ the verb

def full_star_candidates(space_group, site_xyz, arms, *, irreps=None, cell=None,
                         identify_groups: bool = True) -> StarCandidates:
    """Every magnetic group of each irrep of a whole star of k that a site carries.

    ``arms`` lists every arm of one star, k and −k counted once, as exact rationals
    where 2k is not a reciprocal-lattice vector (``Fraction(1, 3)`` or ``"1/3"``).  An
    incomplete or mixed list is refused, with the arms given, missing and foreign
    named.  ``space_group``, ``site_xyz`` and ``cell`` are read as
    :func:`~.isotropy.candidates` reads them.

    One candidate per G-conjugacy class: its MSG in the star's cell, its
    order-parameter direction and the arms it carries.  Those that carry one arm are
    ``candidates``' own list at that k.  A multi-k model is stated by its group;
    ``irreps``, a list of (k, label) pairs with k the first arm, only filters which
    irreps are listed.

    The groups come from :func:`~rietx.crystallography.representation.subgroups.in_cell`'s
    list of the star's cell and the directions from the order parameter, and the two
    are compared as sets of operations before anything is returned (module docstring).
    There is no size limit: the cost is that of the cell list, which grows with the
    number of its subgroups.
    """
    sg = _irreps._resolve(space_group)
    star = _whole_star(sg, arms)
    k = star[0]
    if cell is None:
        parent_lattice, reading = _iso.compatible_cell(sg), None
    else:
        parent_lattice, reading = _iso._read_stated_lattice(sg, cell, caller="full_star_candidates")
    representation = _modes.magnetic_representation(sg, site_xyz, k, kind="axial")

    basis, Q, masks = _star_cell(sg, star)
    big = np.array(basis, dtype=np.float64)
    parent = np.asarray(parent_lattice, dtype=np.float64)
    little = _Little(sg, k, Q)
    site = _SiteState(sg, representation, Q, big, parent @ parent.T)
    present, spaces, modes = [], [], []
    for irrep in _star_irreps(sg, k, Q, little):
        amplitudes = sum(_modes.basis_vectors(representation, m).free_real_amplitudes
                         for m in irrep.members[:1 if _iso._two_k_in_lattice(sg, k) else None])
        if amplitudes == 0:
            continue
        space = _star_space(sg, Q, little, irrep.members[0], star)
        if not np.allclose(np.trace(space.matrices, axis1=1, axis2=2), irrep.character, atol=1e-6):
            raise RuntimeError(f"the matrices of {irrep.label} do not have its character; "
                               "this is a bug")  # pragma: no cover
        found = site.irrep_modes(space.matrices)
        # `amplitudes` counts one arm (pair); the star has len(star) of them
        if len(found) * irrep.dimension != amplitudes * len(star):
            raise RuntimeError(
                f"{irrep.label} has {len(found)} copies of dimension {irrep.dimension} at the "
                f"site against {amplitudes} amplitudes on each of {len(star)} arms; "
                "this is a bug")  # pragma: no cover
        site.check(found, space.matrices, irrep.label)
        present.append(irrep)
        spaces.append(space)
        modes.append(found)
    site.modes = tuple(modes)
    blocks = tuple(CellBlock(k=_text(k), irrep=i.label, arms=tuple(_text(a) for a in star),
                             n_modes=len(m) * i.dimension) for i, m in zip(present, modes))
    named = None if irreps is None else _named(irreps, blocks, sg)
    wanted = range(len(blocks)) if named is None else named

    lattice = big.T @ parent
    operators = _Operators(Q, basis)
    groups = _group_route(Q, masks, [present[b].character for b in wanted]) if blocks else []
    out = []
    for b, in_the_cell in zip(wanted, groups):
        label, space = present[b].label, spaces[b]
        matched = _agree(label, in_the_cell, _direction_route(Q, space))
        for text, subspace, mask, members in _labels(matched, space.width):
            stabilizer = tuple((int(e), 1 - 2 * p) for p in (0, 1) for e in np.flatnonzero(mask[p]))
            group = operators.group(stabilizer)
            found = _identified(group, lattice) if identify_groups else None
            reached = np.linalg.norm(subspace.reshape(len(subspace), len(star), -1), axis=(0, 2))
            out.append(StarCandidate(
                block=b, irrep=label,
                direction=OrderParameterDirection(label=text, subspace=subspace,
                                                  stabilizer=stabilizer, conjugates=len(members)),
                arms=tuple(a for a, size in zip(star, reached) if size > 1e3 * ISOTROPY_ATOL),
                group=group,
                identification=found,
                class_names=_class_names(found, stabilizer, Q, operators, lattice),
                free_amplitudes=len(subspace) * len(modes[b])))
    return StarCandidates(
        space_group=sg, site=tuple(float(v) for v in site_xyz), arms=star, basis=basis,
        lattice=lattice, blocks=blocks, irreps=named, candidates=tuple(out),
        positions=site.positions, _state=site, cell_reading=reading)


class _Operators:
    """The elements of (G/L₀) × {1, 1′} as operations in the star's cell."""

    def __init__(self, Q, basis):
        self._q = Q
        self._inverse = _iso._exact_inverse(basis)
        self._forward = [[_iso._frac(v) for v in row] for row in basis]
        self._rotation: dict = {}

    def __call__(self, e: int, theta: int) -> MagneticOperator:
        rotation, shift = self._q.rotation(e), self._q.translation(e)
        if rotation not in self._rotation:
            self._rotation[rotation] = _iso._rotation_in_cell(
                np.array(rotation, dtype=int), self._inverse, self._forward)
        moved = [sum(self._inverse[i][j] * shift[j] for j in range(3)) for i in range(3)]
        return MagneticOperator.build(self._rotation[rotation], moved, theta)

    def group(self, elements) -> MagneticGroup:
        return MagneticGroup.from_operations([self(int(e), theta) for e, theta in elements])


def _identified(group: MagneticGroup, lattice) -> MagneticSpaceGroupId | None:
    found = _operators.identification(group, lattice=lattice).group_id
    if found is None:
        try:
            found = _iso._identify_in_a_reduced_cell(group, lattice)
        except _iso.IDENTIFY_REFUSALS:
            found = None
    return found


def _class_names(found, elements, Q, operators, lattice) -> tuple[str, ...]:
    """The BNS numbers of a class: conjugation by a proper operation keeps the type, by an
    improper one it gives the mirror image, whose type differs for an enantiomorphic pair."""
    if found is None:
        return ()
    improper = [round(np.linalg.det(np.array(Q.rotation(e), dtype=float))) < 0 for e in range(Q.n)]
    if not any(improper) or any(improper[e] for e, _ in elements):
        return (found.bns_number,)
    g = improper.index(True)
    mirrored = _identified(operators.group([(Q.conj[g][e], t) for e, t in elements]), lattice)
    names = [found.bns_number] + ([] if mirrored is None else [mirrored.bns_number])
    return tuple(dict.fromkeys(names))
