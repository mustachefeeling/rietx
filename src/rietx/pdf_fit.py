"""Refine a structure against a measured G(r).

The fit runs on every point of the data.  Its esds do not come from those
points, because a G(r) is a sine transform of an S(Q) cut at Q_max: points
closer than π/Q_max say nothing new (Farrow et al., Phys. Rev. B 84, 134105,
2011), and counting them all makes an esd too small by the square root of how
many times over the curve is sampled.  Two ways to do it right are here, and
``PDFStatistics.esd_basis`` says which was used.

``"covariance"``
    The S(Q) is given and every point of it has an esd.  Those are carried
    through the transform into the whole covariance matrix Σ of G(r), and from
    there into the parameters: Cov = A⁻¹ Jᵀ W Σ W J A⁻¹ with A = JᵀWJ, the
    covariance of a least-squares estimate whose data are correlated.  It is
    scaled by ŝ² = rᵀr / E[rᵀr], the same role χ²_red plays in a powder fit.

``"nyquist"``
    Otherwise.  The same formula over points a little under π/Q_max apart, with
    the Σ that noise even in F(Q) has after the window the data state.  Without a
    window that is close to the unit matrix, and a Lorch window, which takes
    the noise off the high Q, correlates points further apart.  Nothing is
    interpolated: the points are some of the data's, or, with the S(Q) in hand
    and no esds in the G(r), a grid of their own that it is transformed to.

The Bérar-Lelann factor of a powder fit is not used.  It is made for a
residual whose points have independent noise, and here the noise itself is
correlated.
"""

from __future__ import annotations

import fnmatch
import math
import re
import warnings
from collections.abc import Iterable, Iterator, Sequence
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import NamedTuple, get_args

import numpy as np
from pydantic import BaseModel

from . import _atom_paths
from ._nearmiss import check_choice, did_you_mean
from .crystallography.structure_factor import PhaseSites
from .crystallography.symmetry import (
    TWIN_COORD_TOL,
    ReflectionSet,
    resolve_group,
    snap_diagnostics,
)
from .crystallography.twins import (
    _landed_here,
    keep_landed_tensors,
    landed_tensor_note,
    restate_landed_tensors,
)
from .model import rows
from .model.forward import CompiledPhase
from .model.forward_pdf import (
    NARROWEST,
    CompiledPDFModel,
    SiteSplit,
    _q_points,
    _refuse,
    compile_pdf_model,
    site_splits,
)
from .model.pdf_reduction import polynomial_step
from .model.pdf_transform import _sines, _used, _weights, transform_sq
from .model.restraints import (
    CompiledRestraints,
    _Bond,
    _bond_value_np,
    restraint_residual,
    summarise_restraints,
)
from .optimize.lapack import lstsq
from .optimize.least_squares import _fd_typicals, _lm_outcome, fd_step
from .optimize.lm import _CURVATURE_GATE, FTOL, LinearInequality
from .optimize.statistics import PINV_RCOND, discarded_directions, normal_factors
from .params.pdf import PDFParameterTable
from .params.vector import clear_fixed_site_flags
from .schemas.common import Diagnostic, Parameter, Provenance
from .schemas.pdf import (
    PDFData,
    PDFInstrument,
    PDFPeakShape,
    PDFWeighting,
    SQData,
)
from .schemas.pdf_result import PDFResult, PDFStatistics, PDFSupport
from .schemas.plan import CORRELATION_GUARD
from .schemas.results import RefinedParameter
from .schemas.structure import Structure, restraint_atoms
from .strategy.staged import (
    GuardFinding,
    GuardReport,
    _correlation_findings,
    bound_findings,
    check_adp_positive_definite,
    check_biso_negative,
    check_biso_plausible,
)

#: the rows the atoms' part of a pair's width depends on, which decides whether the
#: pair can be drawn; an additive broadening is no part of it
_WIDTH = re.compile(r"\.(biso|adp\.\w+|pdf\.\w+|qbroad)$")

ESD_CALIBRATION = ("tested on synthetic white and Q-weighted noise only; "
                   "untested on measured replicates")


class PDFRefinement:
    """One structure and one G(r) instrument, refined together.

    Parameters
    ----------
    structure
        The starting structure, with one phase. It is copied.
    instrument
        The starting scale, damping and broadening. It is copied.
    weighting
        How an atom's X-ray scattering enters. ``exact`` uses its form factor at every
        Q, and ``f0`` its value at Q = 0, as PDFgui does. It changes nothing for
        neutrons.
    peak_shape
        The peak of one pair of atoms. ``debye`` is the transform of Debye's equation
        and ``pdffit`` the peak PDFgui draws. ``None`` takes ``debye``, or ``pdffit``
        for X-rays with ``f0``.
    extension
        How many Å past the data the crystal is carried before its G(r) is cut in Q.
        Data with a Q cutoff need it stated. 20 leaves about 0.001 of the curve at a
        ``qdamp`` of 0.05 Å⁻¹.

    Notes
    -----
    Rows flagged ``vary=True`` in the models are free, as in a powder fit with
    no plan.  :meth:`fit` returns a :class:`~rietx.schemas.pdf_result.PDFResult` and
    leaves the refined values in :attr:`structure` and :attr:`instrument`,
    which are copies of what was passed.

    ``weighting``, ``peak_shape`` and ``extension`` are
    :func:`~rietx.model.forward_pdf.compile_pdf_model`'s: how an atom's X-ray
    scattering enters, the peak of one pair, and how many Å past the data the
    crystal is carried, which a G(r) with a cutoff in Q needs stated.

    An atom that a fit moves onto a special position keeps the number of
    positions it was fitted at, in later fits too, until it is moved or its
    occupancy is changed (``SITE_MULTIPLICITY_KEPT``).  An earlier answer that is
    put back, in :attr:`structure`, has the counts it was fitted at.

    A fit that raises leaves both models as they were.
    """

    def __init__(self, structure: Structure, instrument: PDFInstrument, *,
                 weighting: PDFWeighting = "exact",
                 peak_shape: PDFPeakShape | None = None,
                 extension: float | None = None):
        for name, given, kind in (("structure", structure, Structure),
                                  ("instrument", instrument, PDFInstrument)):
            if not isinstance(given, kind):
                raise TypeError(f"PDFRefinement takes a {kind.__name__} as {name}, not "
                                f"{type(given).__name__}")
        check_choice("weighting", weighting, get_args(PDFWeighting))
        if peak_shape is not None:
            check_choice("peak_shape", peak_shape, get_args(PDFPeakShape))
        self.structure = structure.model_copy(deep=True)
        self.instrument = instrument.model_copy(deep=True)
        self.weighting = weighting
        self.peak_shape = peak_shape
        self.extension = extension
        for phase in self.structure.phases:
            for atom in phase.atoms:
                if atom.aniso is not None:      # another fit's tensor is a statement here
                    atom.aniso._landed_at = None
        #: of each answer, newest first, the atoms of every site where it left one at a
        #: count it was fitted with
        self._answer: list[list[_Left]] = []

    def _splits(self, structure: Structure) -> tuple[list[SiteSplit], set[int]]:
        """How each atom is put in the cell for the call starting now, and which
        atoms keep that from an earlier answer.

        This is asked once a call, and all else that is said or worked out about
        a site in it reads the answer.  It is decided from the coordinates, but
        for a site an answer of this object left just so: that keeps the larger count it
        was fitted at, and the tensor it was fitted with, as a ``Refinement``
        keeps them.  What is remembered goes by the site and not by the atom's
        label or its place in the list, and each atom of an answer is given once
        (:func:`_left_by`), so an atom put on the site since is counted as its
        coordinates say.  A site moved, re-occupied or put in
        another group is the caller's new statement, and a tensor left there
        becomes one its position allows.
        """
        phase = structure.phases[0]
        out, kept = site_splits(phase), set()
        left = _left_by(self._answer, phase)
        for j, atom in enumerate(phase.atoms):
            was = left.get(j)
            keep = was is not None and len(was.split.rot) > len(out[j].rot)
            if keep:
                out[j] = was.split
                kept.add(j)
            if atom.aniso is not None:
                if keep and atom.aniso.values() == was.tensor:
                    atom.aniso._landed_at = _landed_here(atom)
                elif keep:
                    atom.aniso._landed_at = None        # the caller's own tensor
                elif atom.aniso._landed_at is not None:
                    atom.aniso._landed_at = ()          # of a site stated anew
        for said in restate_landed_tensors(structure):
            warnings.warn(said, UserWarning, stacklevel=3)
        return out, kept

    def fit(self, data: PDFData, *, sq: SQData | None = None,
            stages: Sequence[Sequence[str]] | None = None,
            rmin: float | None = None, rmax: float | None = None,
            max_nfev: int = 400, max_compiles: int = 10) -> PDFResult:
        """Refine against ``data`` between ``rmin`` and ``rmax`` (Å).

        ``sq`` is the S(Q) that ``data`` was made from by
        :func:`~rietx.transform_sq`, and brings its esds.  ``stages`` frees
        rows a group at a time: each entry is a list of paths or globs, kept free
        after its stage, and nothing else is free: a row flagged ``vary=True``
        that no stage names is refused.  Without it, the rows
        flagged ``vary=True`` refine in one.  A path that frees nothing is
        refused, and a pattern that frees nothing is a ``STAGE_PATH_NOT_FREE``.
        ``max_nfev`` caps the evaluations of one solve.

        Pairs are listed at the starting values.  After a solve they are
        listed again at the refined ones, and the solve repeats until the new
        list no longer changes the fit, ``max_compiles`` times a stage at most.
        A solve that meets a pair too narrow to draw starts again with that pair
        held off, as many times at most.
        """
        if not isinstance(data, PDFData):
            raise TypeError(f"PDFRefinement.fit takes a PDFData, not {type(data).__name__}; "
                            "read_pdf reads one, and transform_sq makes one from an S(Q)")
        if sq is not None and not isinstance(sq, SQData):
            raise TypeError(f"sq= takes the SQData that the G(r) was made from, not "
                            f"{type(sq).__name__}")
        if max_compiles < 1:
            raise ValueError(f"max_compiles={max_compiles}: need 1 or more")
        made = data.record.reduction
        if sq is None and made is not None and made.polynomial.on:
            raise ValueError("this G(r)'s reduction took a polynomial off its S(Q), and the model "
                             "has to lose the same. Pass that S(Q) as sq=")
        stages = _as_lists(stages)
        data = _between(data, rmin, rmax)
        transform = None if sq is None else _transform_of(sq, data)
        _refuse(self.structure, self.instrument, data)
        structure = self.structure.model_copy(deep=True)
        instrument = self.instrument.model_copy(deep=True)
        from .refine import (
            _anti_bump_start_phases,
            _restraint_pairs_stale_diagnostics,
        )
        splits, kept = self._splits(structure)
        given = _input_findings(structure, instrument, kept)
        contacts = _anti_bump_start_phases(structure, "rietveld")
        table = PDFParameterTable(structure, instrument)
        _refuse_unnamed(stages, table)
        _refuse_unread(structure, instrument, table)
        work = _Fit(self, structure, instrument, data, transform, table, max_nfev,
                    max_compiles, splits)
        work.given = given + _esd_findings(data)
        if stages is not None:
            asked = [glob for stage in stages for glob in stage]
            work.kept = [e.path for e in table.entries if table.held_by_setting(e.path)
                         and any(fnmatch.fnmatchcase(e.path, glob) for glob in asked)]
            table.set_vary(["*"], False)
        for n, stage in enumerate([()] if stages is None else stages, 1):
            for glob in stage:
                if table.set_vary([glob], True):
                    continue
                if not any(c in glob for c in "*?["):
                    there = any(e.path == glob for e in table.entries)
                    raise ValueError(
                        f"stages: {glob!r} frees no parameter of this fit: " + (
                            _held_by(glob, table) if there else _broadening_hint(glob, table) or
                            did_you_mean(glob, table.moving_paths, n=1) or "there is none"))
                work.asked.append(_freed_nothing(glob, n, table))
            if not table.free_paths:
                raise ValueError(" ".join(
                    ["nothing is free: set vary=True on what should refine, or name it in "
                     "stages=[[...]].", *(d.message for d in work.asked)]))
            work.stages.append(_stage_record(stage, n, stages is None, structure, table))
            work.solve()
        result = _result(self, work)
        result.diagnostics += _restraint_pairs_stale_diagnostics(
            structure, contacts, [work.phase_sites])
        self.structure, self.instrument = structure, instrument
        self._remember(structure.phases[0], splits)
        return result

    def _remember(self, phase, splits: list[SiteSplit]) -> None:
        """Keep what the next calls need to count this answer's atoms as it did.

        An earlier answer may be put back, so what those left stays beside it.
        """
        now = _atoms_left(phase, splits)
        # a site counted as its coordinates say needs no memory, whoever sits there
        landed = {at.site for at, fresh in zip(now, site_splits(phase), strict=True)
                  if len(at.split.rot) > len(fresh.rot)}
        now = [at for at in now if at.site in landed]
        said = [at[:-1] for at in now]
        self._answer = [now] * bool(now) + [
            was for was in self._answer if [at[:-1] for at in was] != said]


class _Left(NamedTuple):
    """An atom as an answer left it: its site, what else a G(r) reads of it, and how it
    was put in the cell."""

    site: tuple
    label: str
    tensor: list[float] | None
    species: str
    biso: float
    split: SiteSplit


def _atoms_left(phase, splits: list[SiteSplit]) -> list[_Left]:
    from .refine import _site_of
    return [_Left(_site_of(phase, atom), atom.label,
                  None if atom.aniso is None else atom.aniso.values(),
                  atom.species, atom.biso.value, split)
            for atom, split in zip(phase.atoms, splits, strict=True)]


def _left_by(answers: list[list[_Left]], phase) -> dict[int, _Left]:
    """Which atom of an earlier answer each atom of ``phase`` is, by its place.

    The atoms on one site are looked up in one answer, the one most like them,
    and each atom of it is given once: an atom put on the site since is none of
    them.  An atom is known by its label first, then by its tensor, species and
    B.  Two atoms alike in all of these but the label scatter alike, so which of
    them is which changes no curve.
    """
    atoms = _atoms_left(phase, site_splits(phase))
    out: dict[int, _Left] = {}
    for site in {now.site for now in atoms}:
        best: tuple = ()
        for answer in answers:
            pairs = sorted(((tuple(a == b for a, b in zip(was[1:-1], now[1:-1], strict=True)), j, k)
                            for j, now in enumerate(atoms) if now.site == site
                            for k, was in enumerate(answer) if was.site == site),
                           key=lambda pair: pair[0], reverse=True)
            given: dict[int, int] = {}
            alike = []
            for like, j, k in pairs:
                if j not in given and k not in given.values():
                    given[j] = k
                    alike.append(like)
            score = tuple(map(sum, zip(*alike, strict=True)))
            if score > best:        # of two as like, the newer
                best, found = score, {j: answer[k] for j, k in given.items()}
        if best:
            out.update(found)
    return out


def _as_lists(stages) -> list[list[str]] | None:
    """The stages as lists, read once, or a refusal of what is no list of lists."""
    if stages is None:
        return None
    if not isinstance(stages, Iterable):
        raise ValueError(f"stages= takes a list of lists of paths, as in [['instrument.*'], "
                         f"['phases.0.cell.*']], not a {type(stages).__name__}")
    stages = stages if isinstance(stages, str) else list(stages)
    if isinstance(stages, str) or any(isinstance(stage, str) for stage in stages):
        raise ValueError(f"stages={stages!r}: give a list of lists of paths, one list a stage, "
                         "as in [['instrument.*'], ['phases.0.cell.*']]")
    if any(not isinstance(stage, Iterable) for stage in stages):
        kinds = ", ".join(sorted({type(s).__name__ for s in stages if not isinstance(s, Iterable)}))
        raise ValueError(f"stages holds a {kinds}, and a G(r) fit takes each stage as a list of "
                         "paths, as in [['instrument.*'], ['phases.0.cell.*']]. A Stage's own list "
                         "is its turn_on")
    if not len(stages):
        raise ValueError("stages=[] has no stage to run; leave it out to refine what is flagged "
                         "vary=True")
    return [list(stage) for stage in stages]


def _refuse_unnamed(stages, table: PDFParameterTable) -> None:
    """Refuse stages that leave a flagged row out."""
    if stages is None:
        return
    left = [path for path in table.free_paths
            if not any(fnmatch.fnmatchcase(path, glob) for stage in stages for glob in stage)]
    if left:
        raise ValueError(f"{', '.join(left)}: flagged vary=True, and no stage frees "
                         f"{'it' if len(left) == 1 else 'them'}. Name "
                         f"{'it' if len(left) == 1 else 'them'} in a stage, or set vary=None")


def _flagged(node, path: str) -> Iterator[tuple[str, Parameter]]:
    """Every parameter under ``node`` that is flagged ``vary=True``, with its path."""
    if isinstance(node, Parameter):
        if node.vary is True:
            yield path, node
    elif isinstance(node, BaseModel):
        for name in type(node).model_fields:
            yield from _flagged(getattr(node, name), f"{path}.{name}")
    elif isinstance(node, (list, tuple)):
        for k, item in enumerate(node):
            yield from _flagged(item, f"{path}.{getattr(item, 'label', k)}")


def _refuse_unread(structure: Structure, instrument: PDFInstrument,
                   table: PDFParameterTable) -> None:
    """Refuse a flag on a parameter that a G(r) does not depend on, which nothing
    here can refine, as a flag that no stage frees is refused."""
    read = {id(p) for p in table.model_parameters(structure, instrument).values()}
    left = [path for path, p in (*_flagged(structure.phases[0], "phases.0"),
                                 *_flagged(instrument, "instrument")) if id(p) not in read]
    if left:
        it = "it" if len(left) == 1 else "them"
        raise ValueError(f"{', '.join(left)}: flagged vary=True, and a G(r) does not depend on "
                         f"{it}. Set vary=None. The scale of a G(r) is instrument.scale")


def _esd_findings(data: PDFData) -> list[Diagnostic]:
    """What to say of data that have esds on some of their points only."""
    if data.sigma is None or data.sig() is not None:
        return []
    s = np.asarray(data.sigma, dtype=np.float64)
    bad = ~(np.isfinite(s) & (s > 0))
    r, edges = data.r_values(), np.flatnonzero(np.diff(np.r_[True, bad, True].astype(int)))
    if bad.all():
        lacks, cure = "None of the", "This is a fit to a G(r) without esds."
    else:
        # the longest run of points that have one, which a next call can fit
        a, b = max(zip(edges[::2], edges[1::2], strict=True), key=lambda run: run[1] - run[0])
        lacks = f"{int(bad.sum())} of the"
        cure = f"The first is at r = {r[bad][0]:.4g} Å."
        if b - a > 1:
            cure += (f" The longest stretch with an esd at every point is rmin={r[a]:.10g}, "
                     f"rmax={r[b - 1]:.10g}.")
    return [Diagnostic(
        level="info", code="PDF_SIGMA_BANDED", where=[], value=float(bad.mean()),
        message=(f"{lacks} {len(s)} points fitted {'has a' if bad.all() else 'have no'} usable esd, "
                 f"so the fit weighted every point alike and reports no χ². {cure}"))]


def _stage_record(stage, n: int, flagged: bool, structure: Structure,
                  table: PDFParameterTable) -> SimpleNamespace:
    """What :func:`~rietx.refine._origin_diagnostics` reads of a stage: the rows
    free in it, and those it asked for that the floating origin holds."""
    def asked(path: str) -> bool:
        if not flagged:
            return any(fnmatch.fnmatchcase(path, glob) for glob in stage)
        # the coordinates this row moves, as the table has them
        atoms = structure.phases[0].atoms
        moved = [_atom_paths.split(row) for row in reach[path]]
        return any(getattr(atoms[_atom_paths.place(at.atom, atoms)], at.rest).vary
                   for at in moved if at is not None and at.rest in ("x", "y", "z"))
    reach = table.entry_reach() if flagged and table.origin_holds else {}
    return SimpleNamespace(name=f"stage {n}", freed=list(table.free_paths),
                           blocked_by_hold=[p for p in table.origin_holds if asked(p)])


def _input_findings(structure: Structure, instrument: PDFInstrument,
                    kept: set[int]) -> list[Diagnostic]:
    """What a powder fit says of the structure it is given, where a G(r) reads it too.

    The atoms of ``kept`` are counted as the answer they are from had them, so none of
    them is said to be put on its special position.
    """
    from .crystallography.neutron import (
        is_resonant_absorber,
        normalize_species,
        resonance_wavelengths,
    )
    from .refine import _species_fallback_diagnostics, _symmetry_silence_diagnostics

    phase = structure.phases[0]
    out = [d for d in _symmetry_silence_diagnostics(structure)
           if d.code != "SITE_SNAPPED_TO_SPECIAL_POSITION"]
    out += snap_diagnostics(
        resolve_group(phase.space_group, phase.symmetry_operations),
        [(a.label, (a.x.value, a.y.value, a.z.value))
         for j, a in enumerate(phase.atoms) if j not in kept],
        source=f"phase {phase.name!r}", prefix="phases.0")
    if instrument.kind == "pdf_xray":
        tube = SimpleNamespace(source=SimpleNamespace(kind="xray_cw"))   # all it asks
        return out + _species_fallback_diagnostics(structure, tube)
    where = {_atom_paths.base(ip, phase.atoms, j): normalize_species(atom.species)
             for ip, phase in enumerate(structure.phases)
             for j, atom in enumerate(phase.atoms) if is_resonant_absorber(atom.species)}
    if where:
        sits = "; ".join(f"{name} {energy:.4g} eV = {at:.3g} Å" for s in sorted(set(where.values()))
                         for name, (energy, at) in resonance_wavelengths(s).items())
        out.append(Diagnostic(
            level="info", code="NEUTRON_RESONANT_ABSORBER", where=sorted(where),
            message=(f"This structure contains a resonant absorber "
                     f"({', '.join(sorted(set(where.values())))}). The lowest resonance is at "
                     f"{sits}, and the data do not say at which wavelengths they were measured."),
            suggestion="The fit uses the thermal scattering length. Near the resonance that "
                       "value is wrong, and an occupancy or a displacement parameter on that "
                       "site is wrong with it."))
    return out


def _origin_findings(table: PDFParameterTable, stages: list) -> list[Diagnostic]:
    """A powder fit's words on a floating origin, with the cures a G(r) fit has."""
    from .refine import _origin_diagnostics

    cures = {"ORIGIN_FIXED_ON_POLAR_AXIS":
             "Set the phase's floating_origin to None to let the whole structure slide again. The "
             "fit then has a flat direction (FLAT_DIRECTION).",
             "ORIGIN_NOT_FIXED": "Set vary=False on one atom's coordinate along that direction."}
    return [d.model_copy(update={"suggestion": cures[d.code]})
            for d in _origin_diagnostics(table, stages)]


def _landing_findings(fit: _Fit) -> list[Diagnostic]:
    """What to say of an atom the fit brought onto a special position.

    It drops the ``vary=True`` such a position has no use for, and keeps the
    tensor the fit ended with, as a powder fit does: the next fit would refuse both.
    """
    from .refine import _landed_diagnostics

    phase, out = fit.structure.phases[0], []
    group = resolve_group(phase.space_group, phase.symmetry_operations)
    for j, (atom, was, now) in enumerate(zip(phase.atoms, fit.splits, site_splits(phase),
                                             strict=True)):
        fitted, fresh, occ = len(was.rot), len(now.rot), atom.occ.value
        if fresh >= fitted:
            continue
        whole = occ * fitted / fresh
        out.append(Diagnostic(
            level="warning", code="SITE_MULTIPLICITY_KEPT",
            where=[_atom_paths.base(0, phase.atoms, j)], value=occ * (fitted - fresh),
            message=(f"site {atom.label!r} of phase {phase.name!r} was fitted at {fitted} "
                     f"positions in the cell, the orbit it started the fit with: {fitted} × "
                     f"{occ:g} = {fitted * occ:g} atoms per cell. At the coordinates the fit "
                     f"returns, {[round(a.value, 6) for a in (atom.x, atom.y, atom.z)]}, a new "
                     f"model counts {fresh} positions: {fresh} × {occ:g} = {fresh * occ:g} atoms "
                     f"per cell. The result uses the fitted count, and so do later fits of this "
                     f"PDFRefinement until the site's coordinates, occupancy or space group "
                     f"change. A new PDFRefinement and a written CIF use the fresh count."
                     + landed_tensor_note(group, atom)),
            suggestion=(
                (f"if the site is one atom on the special position, state it there at occupancy "
                 f"{whole:g}, which keeps the fitted content; if it is a split pair the data do "
                 f"not resolve, state" if whole <= 1.0 else
                 f"the fitted content is {fitted * occ:g} atoms per cell, more than one atom on "
                 f"the special position holds, so the site is a split pair or its occupancy is "
                 f"wrong; to keep it split, state")
                + f" it more than {TWIN_COORD_TOL:g} (fractional) from the special position, or a "
                f"new PDFRefinement counts it at {fresh} positions.")))
    out += [d.model_copy(update={"suggestion":
                                 "Nothing to do: the position leaves the atom no coordinate to refine. "
                                 "To refine them again, state the atom off it."})
            for d in _landed_diagnostics(clear_fixed_site_flags(fit.structure, to=None))]
    keep_landed_tensors(fit.structure)
    return out


def _held_by(path: str, table: PDFParameterTable) -> str:
    """Why no stage can free the row at ``path``."""
    entry = next(e for e in table.entries if e.path == path)
    if table.held_by_setting(path):
        return f"{path} is held by its own vary=False"
    if entry.tie is not None:
        return f"{path} follows another parameter"
    return f"{path} is fixed by the symmetry or the model"


def _broadening_hint(glob: str, table: PDFParameterTable) -> str | None:
    """What to name instead of a broadening's parameter that this fit does not have."""
    if not re.search(r"broad|dq_over_q", glob):
        return None
    has = [e.path for e in table.entries if e.path.startswith("instrument.broadening.")]
    if has:
        return f"the instrument's broadening has the one parameter {has[0]}"
    return ("give the instrument a broadening, AdditiveBroadening() or "
            "MultiplicativeBroadening(), to refine its parameter")


def _freed_nothing(glob: str, n: int, table: PDFParameterTable) -> Diagnostic:
    """What to say of a pattern that matched no row, or only rows no fit moves."""
    held = [e.path for e in table.entries if fnmatch.fnmatchcase(e.path, glob)]
    can = [e.path for e in table.entries if e.tie is None and not e.locked]
    dofs = any(".dof." in path for path in can)
    atoms = tuple(re.match(r"(.*\.)[xyz]$", path)[1] + "dof." for path in held
                  if re.search(r"\.[xyz]$", path) and not table.held_by_setting(path))
    if atoms and any(path.startswith(atoms) for path in can):
        hint = "Free a position by its dof rows, as phases.0.atoms.*.dof.*."
    elif any(re.search(r"\.u\d\d$", path) for path in held) and any(".adp." in p for p in can):
        hint = "Free a tensor by its adp rows, as phases.0.atoms.*.adp.*."
    elif held:
        hint = "Leave it out of the stage, or change what holds it."
    elif ".pdf." in glob and not any(".pdf." in path for path in can):
        hint = "Give the phase pdf=PDFTerms(...) to refine its terms."
    elif (said := _broadening_hint(glob, table)) is not None:
        hint = said[:1].upper() + said[1:] + "."
    elif ".dof." in glob and not dofs:
        hint = "No atom of this phase has a position that is free to move. Leave it out."
    else:
        hint = did_you_mean(glob, can, n=1) or "Leave it out of the stage."
        hint = hint[:1].upper() + hint[1:]
    what = (f"matches nothing it can free ({'; '.join(_held_by(p, table) for p in held[:3])}"
            f"{'; …' * (len(held) > 3)})" if held else "matches no parameter")
    return Diagnostic(
        level="warning", code="STAGE_PATH_NOT_FREE", where=[glob], suggestion=hint,
        message=f"Stage {n} asked for {glob}, which {what}, so nothing was freed for it.")


def refine_pdf(structure: Structure, instrument: PDFInstrument, data: PDFData, *,
               sq: SQData | None = None, stages: Sequence[Sequence[str]] | None = None,
               rmin: float | None = None, rmax: float | None = None,
               extension: float | None = None, weighting: PDFWeighting = "exact",
               peak_shape: PDFPeakShape | None = None) -> PDFResult:
    """Refine ``structure`` and ``instrument`` against a G(r), in one call.

    Parameters
    ----------
    structure
        The starting structure, with one phase. It is not changed.
    instrument
        The starting scale, damping and broadening. It is not changed.
    data
        The G(r) to fit.
    sq
        The S(Q) that ``data`` was made from. It brings the noise of the S(Q) into the
        esds. ``None`` works the esds out from the G(r) and its cutoffs.
    stages
        Groups of paths or globs to free one after the other, each group staying free.
        ``None`` refines every row flagged ``vary=True`` at once.
    rmin, rmax
        The distances in Å to fit between. ``None`` is the end of the data.
    extension
        How many Å past the data the crystal is carried before its G(r) is cut in Q.
        Data with a Q cutoff need it stated. 20 leaves about 0.001 of the curve at a
        ``qdamp`` of 0.05 Å⁻¹.
    weighting
        How an atom's X-ray scattering enters. ``exact`` uses its form factor at every
        Q, and ``f0`` its value at Q = 0, as PDFgui does. It changes nothing for
        neutrons.
    peak_shape
        The peak of one pair of atoms. ``debye`` is the transform of Debye's equation
        and ``pdffit`` the peak PDFgui draws. ``None`` takes ``debye``, or ``pdffit``
        for X-rays with ``f0``.

    Notes
    -----
    :class:`PDFRefinement` has the same arguments and says what they do.  The
    models passed in are left as they were; the refined ones are
    ``PDFResult.structure`` and ``PDFResult.instrument``.

    ``extension`` is how many Å past the data the crystal is carried before its
    G(r) is cut in Q, which data with a cutoff need stated.  20 leaves about
    0.001 of the curve at a ``qdamp`` of 0.05 Å⁻¹ (the manual has the table).
    ``weighting`` is ``"exact"``, X-ray form factors at every Q, or ``"f0"``,
    their value at Q = 0.  ``peak_shape`` is ``"debye"`` or ``"pdffit"``, and
    ``None`` takes the one that belongs with the weighting.
    """
    return PDFRefinement(structure, instrument, weighting=weighting,
                         peak_shape=peak_shape, extension=extension).fit(data, sq=sq, stages=stages,
                                                                         rmin=rmin, rmax=rmax)


def _between(data: PDFData, rmin: float | None, rmax: float | None) -> PDFData:
    r = data.r_values()
    keep = np.ones(len(r), dtype=bool)
    if rmin is not None:
        keep &= r >= rmin * (1 - 1e-9)
    if rmax is not None:
        keep &= r <= rmax * (1 + 1e-9)
    if keep.sum() < 2:
        raise ValueError(f"rmin={rmin}, rmax={rmax} leave {int(keep.sum())} points of a G(r) "
                         f"that runs from {r[0]:.4g} to {r[-1]:.4g} Å")
    if keep.all():
        return data
    cut = {"r": r[keep].tolist(), "g": data.g_values()[keep].tolist()}
    if data.sigma is not None:
        cut["sigma"] = np.asarray(data.sigma, dtype=np.float64)[keep].tolist()
    return data.model_copy(update=cut)


def _polynomial_of(record) -> tuple | None:
    """What fixes the polynomial a reduction took off, or ``None`` where there was none."""
    made = record.reduction
    if made is None or made.outcome is None or not made.polynomial.on:
        return None
    return (made.polynomial.r_poly.value, made.qmin.value, made.qmax.value, made.outcome.n_points)


class _Transform:
    """The sum that made the data, and the esds that went into it."""

    def __init__(self, sq: SQData, data: PDFData):
        record = data.record
        if _polynomial_of(record) != _polynomial_of(sq.record):
            raise ValueError("sq= and this G(r) do not record the same polynomial taken off, so "
                             "the model would go through one the data did not, or miss one they "
                             "did. Pass the S(Q) that transform_sq was given")
        if record.rule is None or record.qmax is None:
            raise ValueError("sq= needs the G(r) that transform_sq made from it; this one does "
                             "not say how it was made. Pass transform_sq(sq, qmax=...) as the "
                             "data")
        self.how = {"qmin": record.qmin, "qmax": record.qmax, "rule": record.rule,
                    "window": record.window or "none"}
        self.sq = sq
        used, _ = _used(sq, record.qmin, record.qmax, self.how["rule"], self.how["window"])
        self.q = sq.q_values()[used]
        self.weights = _weights(self.q, self.how["rule"], self.how["window"])
        #: what the reduction of the S(Q) took off it, and so off the model
        self.polynomial = polynomial_step(sq)
        esd = sq.sig_f()
        # the polynomial was fitted to every point, so noise of all of them is in G
        at = used if self.polynomial is None else slice(None)
        esd = None if esd is None else np.where(sq.q_values()[at] == 0, 0.0, esd[at])
        #: σ(F) at the points that went into G(r), or ``None`` where one has none
        self.esd = esd if esd is not None and np.isfinite(esd).all() else None

    def factor(self, r: np.ndarray) -> np.ndarray:
        """L with Σ = L Lᵀ, the covariance of G at ``r``."""
        if self.polynomial is None:
            return _sines(r, self.q) * (self.weights * self.esd)
        return self.through(r) * self.esd

    def through(self, r: np.ndarray) -> np.ndarray:
        """The transform after the polynomial, T·M, over every point that was reduced."""
        every = np.zeros((len(self.polynomial.q), len(r)))
        every[np.isin(self.polynomial.q, self.q)] = (_sines(r, self.q) * self.weights).T
        return self.polynomial.transposed(every).T


def _transform_of(sq: SQData, data: PDFData) -> _Transform:
    out = _Transform(sq, data)
    again = _sines(data.r_values(), out.q) @ (sq.f()[_used(
        sq, out.how["qmin"], out.how["qmax"], out.how["rule"], out.how["window"])[0]]
        * out.weights)
    g = data.g_values()
    if np.abs(again - g).max() > 1e-6 * np.abs(g).max():
        raise ValueError("this G(r) is not the transform of the S(Q) in sq=, so the S(Q)'s esds "
                         "are not the G(r)'s. Pass transform_sq(sq, qmax=...) as the data")
    return out


def _spacing(record) -> float | None:
    """π/Q_max, or ``None`` where the data state no cutoff."""
    return math.pi / record.qmax if record.qmax else None


def _cost(residual: np.ndarray) -> float:
    return 0.5 * float(residual @ residual)


class _MetPairError(Exception):
    """A step of a solve found a pair too narrow to draw that has no row."""


class _Fit:
    """The solves of one fit: the model of the moment, and where it stands."""

    def __init__(self, owner: PDFRefinement, structure: Structure, instrument: PDFInstrument,
                 data: PDFData, transform: _Transform | None, table: PDFParameterTable,
                 max_nfev: int, max_compiles: int, splits: list[SiteSplit] | None = None):
        self.owner, self.data, self.transform, self.table = owner, data, transform, table
        self.structure, self.instrument = structure, instrument
        self.max_nfev, self.max_compiles = max_nfev, max_compiles
        #: rows a stage asked for that their own ``vary=False`` holds
        self.kept: list[str] = []
        #: how often the residual was asked for where there is no curve
        self.no_curve = 0
        #: pairs of the present list that were then too narrow, and those with a row
        self.met: set[int] = set()
        self.laid: set[int] = set()
        #: whether to end a solve at the first such pair without one
        self.watch = False
        #: free rows no step of which, up or down, has a curve
        self.stuck: list[int] = []
        #: how each atom is put in the cell, decided once for every compile
        self.splits = site_splits(structure.phases[0]) if splits is None else splits
        #: what the structure said before the fit, and what each stage had free
        self.given: list[Diagnostic] = []
        self.stages: list[SimpleNamespace] = []
        #: the patterns that freed nothing, of any stage
        self.asked: list[Diagnostic] = []
        #: what the last solve found: an earlier stage's is cured or repeated by it
        self.found: list[Diagnostic] = []
        self.n_compiles = 0
        self.nfev = self.trials = 0
        self.outcome = None
        r, spacing = data.r_values(), _spacing(data.record)
        sigma = data.sig()
        if sigma is None and any(phase.restraints for phase in structure.phases):
            raise ValueError("a restraint is weighed against the esds of the data, and this G(r) "
                             "has none, or has gaps. Set rmin and rmax to leave the gaps out, make "
                             "the G(r) from an S(Q) with esds, or take the restraint off")
        #: the share of an independent point one point of the data is, so a
        #: restraint meets as many observations as were made
        self.share = 1.0 if spacing is None else min(1.0, float(np.diff(r).mean()) / spacing)
        # without esds every point weighs alike, and by the size of G(r): its unit is anybody's
        size = float(np.sqrt(np.mean(data.g_values()**2))) or 1.0
        self.weight = np.full(len(r), 1.0 / size) if sigma is None else 1.0 / sigma
        self.sigma = sigma
        self.model = self.compile(table.decode(table.x0()))

    @property
    def phase_sites(self) -> PhaseSites:
        """How the atoms are put in the cell, as the functions of a powder fit read it."""
        return PhaseSites(ops=[(at.rot, at.tran) for at in self.splits],
                          species=self.model.species, aniso=self.model.aniso,
                          b_coh=self.model.b_coh)

    def compile(self, values: dict, data: PDFData | None = None) -> CompiledPDFModel:
        if data is None:
            self.n_compiles += 1
        return compile_pdf_model(self.structure, self.instrument, data or self.data,
                                 values=values, weighting=self.owner.weighting,
                                 peak_shape=self.owner.peak_shape,
                                 extension=self.owner.extension,
                                 splits=self.splits,
                                 **({} if self.transform is None else
                                    {"q": self.transform.q,
                                     "polynomial": self.transform.polynomial}))

    def residual(self, theta: np.ndarray, model=None, weight=None) -> np.ndarray:
        """The weighted misfit of every point, then of every restraint."""
        model = self.model if model is None else model
        weight = self.weight * math.sqrt(self.share) if weight is None else weight
        try:
            out = rows.assemble(model, rows.ResidualInputs(
                self.table.decode(theta), None, None, weight, model.y_obs, np))
        except np.linalg.LinAlgError:       # a trial at angles that make no cell
            held = model.restraints
            out = np.full(model.n_points + (0 if held is None else held.n_rows), np.nan)
        if not np.isfinite(out).all():
            self.no_curve += 1
            if self.watch and model is self.model and (found := self._too_narrow(theta)):
                self.met.update(found)
                raise _MetPairError
        return out

    def trial(self, theta: np.ndarray) -> np.ndarray:
        """:meth:`residual` as a solve asks for it, counted: one that starts over
        returns no count of its own."""
        self.trials += 1
        return self.residual(theta)

    def _variances(self, theta: np.ndarray) -> np.ndarray:
        """The atoms' σ² of every listed pair, over the least there is a curve for."""
        values, model = self.table.decode(theta), self.model
        return (model.atoms_variances(values, *model.distances_and_spreads(values))
                / self._least()**2)

    def _least(self) -> float:
        """The least σ (Å) there is a curve for."""
        return NARROWEST if self.model.q_step is None else self.model.q_step.finest

    def _kinds(self) -> np.ndarray:
        """A number for each listed pair, the same for all of the same two atoms."""
        model = self.model
        kind = model.pairs.i * len(model.sites.multiplicity) + model.sites.of[model.pairs.image]
        return kind if model.rcut is None else 2 * kind + model.inside

    def _too_narrow(self, theta: np.ndarray) -> list[int]:
        """Of each two atoms, the listed pair with the least width at ``theta``, where
        that is none to draw and no pair with a row is as narrow."""
        try:
            left = self._variances(theta)
        except np.linalg.LinAlgError:
            return []
        left[self.model._areas(self.table.decode(theta)) == 0] = np.inf
        if not len(left):
            return []
        _, kind = np.unique(self._kinds(), return_inverse=True)
        least, laid = np.full(kind.max() + 1, np.inf), np.array(sorted(self.laid), dtype=int)
        np.minimum.at(least, kind[laid], left[laid])
        order = np.lexsort((left, kind))
        first = order[np.unique(kind[order], return_index=True)[1]]
        first = first[left[first] <= 1]
        return first[left[first] + 1e-9 * np.abs(left[first]) < least[kind[first]]].tolist()

    def _wide_step(self, theta: np.ndarray, c: int) -> float | None:
        """How far column ``c`` goes for a clear effect at the end of the range, or
        ``None`` where the column is no damping or broadening.  It damps that end
        to 0.6 of its height, or adds as much to the variance of a pair there as
        the atoms give it."""
        path = self.table.free_paths[c]
        if path in ("instrument.envelope.qdamp", "instrument.broadening.qbroad"):
            return 1 / self.model.end
        if not path.startswith("instrument.broadening."):
            return None
        return math.sqrt(max(float(self._variances(theta).mean()), 1.0)) * (
            self._least() / self.model.end)

    def jacobian(self, theta: np.ndarray, model=None, weight=None) -> np.ndarray:
        """∂residual/∂θ by forward differences, backward where a step gives no curve.

        G(r) is even in ``qdamp`` and in a broadening, so near 0 its slope is next
        to nothing and the solver would go a thousand times too far for it.  Where
        the step the slope asks for is longer than :meth:`_wide_step`, the
        difference is taken over that one instead.
        """
        base = self.residual(theta, model, weight)
        lo, hi = self.table.bounds()
        out, self.stuck = np.empty((len(base), len(theta))), []
        for c, typical in enumerate(_fd_typicals(self.table)):
            h = fd_step(theta[c], typical)
            for step in ((h, -h) if theta[c] + h <= hi[c] else (-h, h)):
                moved = theta.copy()
                moved[c] += step
                out[:, c] = (self.residual(moved, model, weight) - base) / step
                if np.isfinite(out[:, c]).all():
                    break
            else:       # the step leaves the row where it is, and `stopped_by` says so
                out[:, c] = 0.0
                self.stuck.append(c)
            wide = self._wide_step(theta, c)
            if wide is not None and abs(out[:, c] @ base) > wide * (out[:, c] @ out[:, c]):
                moved = theta.copy()
                moved[c] += wide
                over = (self.residual(moved, model, weight) - base) / wide
                if np.isfinite(over).all():
                    out[:, c] = over
        return out

    def slopes(self, theta: np.ndarray, model=None, weight=None) -> np.ndarray:
        """∂residual/∂θ for the esds: central, and 0 at a value G(r) is even about.

        Qdamp at 0 is one, and so is a right angle that symmetry does not fix.
        A one-sided difference, which is what lets the solver leave such a
        value, is all curvature there, and an esd made of it would be a
        statement about the step.  So where the curvature over a step is more
        than the slope, there is none.
        """
        base, out = self.residual(theta, model, weight), self.jacobian(theta, model, weight)
        for c, typical in enumerate(_fd_typicals(self.table)):
            h = fd_step(theta[c], typical)
            up, down = theta.copy(), theta.copy()
            up[c] += h
            down[c] -= h
            up, down = (self.residual(at, model, weight) for at in (up, down))
            slope, bend = (up - down) / (2 * h), (up - 2 * base + down) / (2 * h)
            if np.isfinite(slope).all():
                out[:, c] = slope if np.linalg.norm(slope) > np.linalg.norm(bend) else 0.0
        return out

    @property
    def rounding(self) -> float:
        """The misfit a noiseless curve ends at, where a relative test never settles."""
        return np.finfo(float).eps * _cost(self.weight * self.model.y_obs)

    def limits(self) -> tuple[np.ndarray, np.ndarray]:
        """The table's bounds, with each free B ending where the model lists no
        pair of a broader one.

        A broadening and sratio lower that end.  Where one is free it counts as
        absent, for its start says nothing of where it goes, and a pair of the
        two that is too broad is refused when the pairs are listed again.  To
        bring B down there and go on is worse: the broadening then grows in its place.
        """
        lo, hi = (np.array(b, dtype=np.float64) for b in self.table.bounds())
        theta = self.table.x0()
        values = self.table.decode(theta)
        for path, absent in (("instrument.broadening.qbroad", 0.0),
                             ("instrument.broadening.dq_over_q", 0.0),
                             ("phases.0.pdf.sratio", 1.0)):
            if path in self.table.free_paths:
                values = {**values, path: absent}
        largest = 8 * math.pi**2 * self.model.largest_u(values) * (1 - 1e-9)
        for c, path in enumerate(self.table.free_paths):
            if path.endswith(".biso"):
                hi[c] = min(hi[c], max(largest, theta[c]))
        return lo, hi

    def widths(self, theta: np.ndarray) -> LinearInequality | None:
        """Rows that keep every pair wide enough for the model to draw.

        A pair's σ² is (U_i + U_j) times what the δ take off it.  It is linear
        in each of them alone, so these are its tangents at ``theta``, laid
        again whenever the pairs are.  The solver then goes along the edge,
        where a step into no curve at all would stop it dead.  Along a tangent
        σ² falls short by the product of the two changes, so the rows stand at
        twice the smallest σ² there is a curve for.
        """
        model, free = self.model, self.table.free_paths
        values = self.table.decode(theta)
        here = self._variances(theta) / 2
        i, j = model.pairs.i, model.sites.of[model.pairs.image]
        # an empty site draws no pair, unless it may fill
        fills = [f"{base}.occ" in free for base in model.atom_bases]
        some = np.flatnonzero((here > 0) & (
            (model._areas(values) != 0) | np.array(fills)[i] | np.array(fills)[j]))
        if not len(some):
            return None
        # Of the pairs of two atoms, the nearest, the furthest and the narrowest. Between
        # isotropic atoms they stand for the rest: one B sum serves all, and δ₁ and δ₂ of one
        # sign take off less with the distance. Of any other, and of a tensor, which is another
        # width in each direction, a step may meet a pair in between, and `solve` adds that one.
        kind, d = self._kinds()[some], model.distances_and_spreads(values)[0][some]
        keep = np.isin(some, list(self.met))
        for by in (d, -d, here[some]):
            order = np.lexsort((by, kind))
            keep[order[np.unique(kind[order], return_index=True)[1]]] = True
        some = some[keep]
        self.laid = set(some.tolist())
        slope = np.zeros((len(some), len(theta)))
        for c, typical in enumerate(_fd_typicals(self.table)):
            if _WIDTH.search(free[c]):
                h, up, down = fd_step(theta[c], typical), theta.copy(), theta.copy()
                up[c] += h
                down[c] -= h
                slope[:, c] = (self._variances(up) - self._variances(down))[some] / (4 * h)
        held = slope.any(axis=1)
        if not held.any():
            return None
        return LinearInequality(T=slope[held], c=(here[some] - 1 - slope @ theta)[held],
                                label="pair widths")

    def stopped_by(self, held: np.ndarray) -> tuple[list[str], str, str] | None:
        """The rows of a pair the least-squares step from here leaves no width, what
        to say of it and what to do, or ``None``.

        At a minimum that step is nothing.  A fit that ends against the edge
        of what the model can draw still wants to go past it.  A direction the
        data do not determine, by the cut the esds are made with, is no wish.
        Only the rows that make a width move here: a step is as long as the
        data are weak, and may end where there is no crystal.
        """
        theta = self.table.x0()
        jac, misfit = self.slopes(theta)[:, ~held], self.residual(theta)
        stuck = [self.table.free_paths[c] for c in self.stuck if not held[c]]
        untried = None if not stuck else (
            stuck, f"The fit could not try {', '.join(stuck)}: a step up or down leaves a pair "
            f"of atoms no peak width to draw. The value{'s' * (len(stuck) > 1)} stayed where the "
            f"steps ended.",
            "Give the atoms more width, with a larger biso or U or a smaller delta1 or delta2, "
            "or hold the parameters named here.")
        size = np.linalg.norm(jac, axis=0)
        size[size == 0] = 1.0
        step = np.zeros(len(theta))
        step[~held] = lstsq(jac / size, -misfit, rcond=math.sqrt(PINV_RCOND))[0] / size
        gained = _cost(misfit) - _cost(misfit + jac @ step[~held])
        if gained <= FTOL * _cost(misfit) + self.rounding:
            return untried      # there is nothing else to gain
        lo, hi = self.table.bounds()
        step[[_WIDTH.search(path) is None for path in self.table.free_paths]] = 0.0
        found = self.model.too_narrow(self.table.decode(np.clip(theta + step, lo, hi)),
                                      [a.label for a in self.structure.phases[0].atoms],
                                      math.sqrt(2) * NARROWEST * (1 - 1e-6),
                                      self.table.decode(theta))
        if found is None:
            return untried
        *pair, name, _ = found
        before = (" before the instrument's broadening"
                  if self.model.resolution(self.table.decode(theta)) else "")
        return [path for path in self.table.free_paths
                if re.search(r"\.(delta[12]|sratio|qbroad|dq_over_q)$", path) or (
                    path.startswith(tuple(f"{self.model.atom_bases[j]}." for j in pair))
                    and re.search(r"\.(biso|adp\.\w+)$", path))], (
                        f"The fit stopped at an edge and not at a minimum: its next step would "
                        f"leave {name} no peak width to draw{before}."), (
                        "Check the displacements that are held, which these may be making up for. "
                        "Then hold the parameters named here at known values, and refit.")

    def solve(self) -> None:
        """Refine what is free, listing the pairs again until that changes nothing."""
        settled = refused = None
        self.found = []
        listed = [self.model.restraints]
        for tried in range(1, self.max_compiles + 1):
            started, self.no_curve = _cost(self.residual(self.table.x0())), 0
            self.met, self.laid, theta = set(), set(), self.table.x0()
            self.box = self.limits()
            # a solve that meets a pair without a row starts over with one: from where it
            # jammed, that row would have no room left to hold the pair in
            for left in range(self.max_compiles, -1, -1):
                edge = self.widths(theta)
                self.watch, self.trials = left > 0, 0
                try:
                    self.outcome = _lm_outcome(self.trial, self.jacobian, theta, *self.box,
                                               max_nfev=self.max_nfev, ftol=FTOL,
                                               inequalities=None if edge is None else [edge],
                                               events=None, stage="pdf")
                    break
                except _MetPairError:
                    self.nfev += self.trials
                finally:
                    self.watch = False
            self.nfev += self.outcome.nfev
            # a solve still this damped was crawling, and its last steps were short for that
            pressed = (self.outcome.n_truncated + self.no_curve > 0
                       or self.outcome.lambda_final >= _CURVATURE_GATE)
            self.table.commit(self.outcome.x)
            before = _cost(self.residual(self.table.x0()))
            grid = self.model.q_step
            try:
                self.model = self.compile(self.table.decode(self.table.x0()))
            except (ValueError, MemoryError) as exc:
                refused, cure = (
                    (str(exc), "Hold or bound what is named here, and refit.")
                    if isinstance(exc, ValueError) else
                    ("there are more than the memory holds",
                     "Fit a shorter range, or with a smaller extension."))
                break
            listed.append(self.model.restraints)
            after = _cost(self.residual(self.table.x0()))
            # a solve that met the edge of its grid of r stopped there, minimum or not
            finer = grid is not None and self.model.q_step.finest < grid.finest
            # and one that met the edge of what has a width went along its tangent, or crawled
            further = pressed and started - before > FTOL * started + self.rounding
            settled = (not finer and not further
                       and abs(after - before) <= FTOL * before)
            if settled:
                return
        why = ("the pairs of atoms at these values cannot be listed, for "
               + refused.removeprefix("PDF_WIDTH_NONPOSITIVE: ") if refused else
               f"after {tried} round{'s' * (tried > 1)} of listing the pairs of atoms and "
               f"solving again, the fit was still moving")
        turning = [] if refused else self._turning(listed)
        self.found.append(Diagnostic(
            level="warning", code="PDF_PAIRS_UNSETTLED", where=[], value=float(tried),
            message=" ".join([f"The refined values are not final: {why}.", *turning]),
            suggestion=(cure if refused else
                        "Name the image each restraint named here is meant for, by its op_index and "
                        "translation, and refit." if turning else
                        "Start from the refined values, or free fewer parameters first.")))

    def _turning(self, listed: list) -> list[str]:
        """What to say of each restraint whose nearest image went and came back over
        the last three listings, pulling the atoms away from itself each time."""
        if len(listed) < 3 or listed[-1] is None:
            return []
        values, phase, out = self.table.decode(self.table.x0()), self.structure.phases[0], []
        for k, (first, other, now) in enumerate(zip(*(of.items for of in listed[-3:]), strict=True)):
            rows = [restraint_residual(CompiledRestraints([item], []), values)
                    for item in (first, other, now)]
            # two images as far away as each other are one to the fit
            if np.abs(rows[0] - rows[2]).max() > 1e-6 or np.abs(rows[1] - rows[2]).max() <= 1e-6:
                continue
            said = phase.restraints[k]
            name = "–".join(label for _, label in restraint_atoms(said))
            images = "" if not isinstance(now, _Bond) else ": " + " and ".join(
                f"op_index={self._op_index(item)}, translation="
                f"{tuple(int(v) for v in np.rint(item.n))} is at {_bond_value_np(item, values):.4g} Å"
                for item in (now, other))
            out.append(f"{type(said).__name__} {k} ({name}) names no image, and the nearest is "
                       f"another one each time{images}.")
        return out

    def _op_index(self, item: _Bond) -> int:
        """Which of the operations of its second atom a bond's image is made with."""
        split = self.splits[item.j]
        return next(k for k, (rot, tran) in enumerate(zip(split.rot, split.tran, strict=True))
                    if np.array_equal(rot, item.R) and np.array_equal(tran, item.t))


def _nyquist_points(r: np.ndarray, spacing: float) -> np.ndarray:
    """Every k-th point, k the largest whose steps all stay under ``spacing``."""
    k = 1
    while k + 1 < len(r) and (r[k + 1:] - r[:-(k + 1)]).max() < spacing * (1 - 1e-12):
        k += 1
    return np.arange(0, len(r), k)


def _independent(r: np.ndarray, spacing: float) -> float:
    """At most this many of the points are independent: Q_max·range/π, a gap
    wider than π/Q_max counting for one."""
    return float(np.minimum(np.diff(r), spacing).sum() / spacing)


def _even_noise(record, r: np.ndarray, q: np.ndarray | None, transform=None) -> np.ndarray:
    """L with L Lᵀ the correlation of G at ``r``, for noise as large at every Q
    of F(Q), per unit of Q, and the window the data state.  ``q`` is the points of the S(Q), where they are known.

    Where ``transform`` knows a polynomial that was taken off, the noise lost what that took:
    nearly all of it at short r, so there L Lᵀ is the covariance, 1 at the noisiest point."""
    if transform is not None and transform.polynomial is not None:
        out = transform.through(r) / np.sqrt(np.gradient(transform.polynomial.q))
        return out / np.linalg.norm(out, axis=1).max()
    bare = record.model_copy(update={"window": "none"})
    (q, step), (_, weight) = (_q_points(of, 2 * r[-1], q) for of in (bare, record))
    out = _sines(r, q) * (weight / np.sqrt(step))
    size = np.linalg.norm(out, axis=1)
    return out / np.where(size > 0, size, 1.0)[:, None]     # G(0) is 0, with no noise


class _Esds:
    """The covariance of the free parameters, on one of the two bases."""

    basis: str | None = None
    #: why there are none
    why: str | None = None
    n_points: int | None = None
    step: float | None = None
    chi2_red: float | None = None
    rw: float | None = None
    internal: np.ndarray | None = None
    correlation: np.ndarray | None = None
    #: columns the data do not determine, alone or together, and how many ways
    touched: tuple[int, ...] = ()
    n_flat: int = 0

    def __init__(self, fit: _Fit):
        transform = fit.transform
        spacing = _spacing(fit.data.record)
        r, theta = fit.data.r_values(), fit.table.x0()
        whole = transform is not None and transform.esd is not None
        if spacing is None:
            self.why = "the data state no Q_max"
            self.cure = "Read the file with read_pdf(path, qmin=..., qmax=...)."
        elif (points := _independent(r, spacing)) <= len(theta):
            self.why = (f"the data hold at most {points:.3g} independent points, and "
                        f"{len(theta)} parameters are free")
            self.cure = "Fit a longer range, or free fewer parameters."
        elif not whole and np.abs(r - np.linspace(r[0], r[-1], len(r))).max() > np.diff(r).mean() / 2:
            # each point is not in the step it would have on an even grid
            self.why = ("the steps in r are uneven, so the fit weighs a dense stretch by its "
                        "points, and that needs the esds of the S(Q)")
            self.cure = "Pass the S(Q) with its esds as sq=, or fit a G(r) in even steps."
        if self.why is not None:
            return
        if whole:
            k, inv_d, (self.n_flat, touched) = self._sandwich(fit, transform, theta)
        else:
            k, inv_d, (self.n_flat, touched) = self._nyquist(fit, transform, theta, spacing)
        # a row on its bound stays in, so its esd and its neighbours' are marginal
        self.touched = tuple(int(c) for c in touched)
        scale = np.sqrt(np.clip(np.diag(k), 0.0, None))
        self.internal = np.where(inv_d > 0, inv_d * scale, np.inf)
        self.internal[list(self.touched)] = np.inf
        safe = np.where(scale > 0, scale, 1.0)
        self.correlation = np.clip(k / np.outer(safe, safe), -1.0, 1.0)
        np.fill_diagonal(self.correlation, 1.0)

    def _sandwich(self, fit, transform, theta):
        self.basis = "covariance"
        r = fit.data.r_values()
        self.n_points = len(r)
        self.step = float(np.diff(r).max())
        noise = (fit.weight * math.sqrt(fit.share))[:, None] * transform.factor(r)
        return self._carried(fit.slopes(theta), fit.residual(theta), noise)

    def _carried(self, jac, resid, noise):
        """The covariance of a least-squares answer whose data have the noise L Lᵀ,
        ``noise`` being L, one row a point of the data and none for a restraint."""
        # a residual whose χ²_red is 1 leaves the inverse as it is
        unit = np.zeros(len(resid))
        unit[0] = math.sqrt(max(len(resid) - jac.shape[1], 1))
        k, inv_d, _ = normal_factors(jac, unit, jac.shape[1])
        n = len(noise)
        scaled = jac * inv_d
        inner = scaled[:n].T @ noise
        # what is left of the noise once the fit has taken its part
        left = noise - scaled[:n] @ (k @ inner)
        self.chi2_red = float(resid[:n] @ resid[:n]) / float(np.einsum("ij,ij->", left, left))
        middle = self.chi2_red * inner @ inner.T + scaled[n:].T @ scaled[n:]
        return k @ middle @ k, inv_d, discarded_directions(jac)

    def _nyquist(self, fit, transform, theta, spacing):
        self.basis = "nyquist"
        r, model, weight = fit.data.r_values(), fit.model, fit.weight
        at = _nyquist_points(r, spacing)
        # esds of the data's own have no place on another grid, and a fit to
        # fewer points than the S(Q) could fill is judged on those
        if transform is not None and fit.sigma is None and np.diff(r).max() < spacing:
            # one interval more than fits, so that the step stays under π/Q_max
            grid = np.linspace(r[0], r[-1], int((r[-1] - r[0]) / spacing) + 2)
            made = transform_sq(transform.sq, r=grid, **transform.how)
            try:
                model = fit.compile(fit.table.decode(theta), made)
            except (ValueError, MemoryError):
                pass        # said by PDF_PAIRS_UNSETTLED; points of the data then
            else:
                r, weight, at = grid, np.ones(len(grid)), np.arange(len(grid))
        self.n_points = len(at)
        self.step = float(np.diff(r[at]).max())
        resid = fit.residual(theta, model, weight)
        jac = fit.slopes(theta, model, weight)
        take = np.concatenate([at, np.arange(len(r), len(resid))])
        self.rw = float(np.linalg.norm(resid[at]) / np.linalg.norm(model.y_obs[at] * weight[at]))
        return self._carried(jac[take], resid[take], _even_noise(
            fit.data.record, r[at], None if transform is None else transform.q, transform))


def _guards(fit: _Fit, esds: _Esds) -> GuardReport:
    """The checks of a powder fit that a G(r) fit can fail too, by the same functions."""
    table, free = fit.table, fit.table.free_paths
    theta, (lo, hi) = table.x0(), fit.box
    active = np.where((theta <= lo) | (theta >= hi), fit.outcome.active_mask, 0)
    # The two B checks read the phase of a powder fit. This is one, without reflections, so
    # what they come to read of it later is there, at the value it has by default.
    phase = CompiledPhase(
        reflections=ReflectionSet(hkl=np.zeros((0, 3), dtype=np.int64),
                                  multiplicity=np.zeros(0, dtype=np.int64), d=np.zeros(0)),
        sites=fit.phase_sites, atom_bases=tuple(fit.model.atom_bases),
        win=np.zeros((0, 0, 2), dtype=np.int64), fcj_n=np.zeros((0, 0), dtype=np.int64))
    seen = SimpleNamespace(phases=[phase])
    report = GuardReport(nonpositive_adps=check_adp_positive_definite(table),
                         large_biso=check_biso_plausible(table, seen),
                         negative_biso=check_biso_negative(table, seen))
    report.at_bounds = bound_findings((lo, hi), free, theta, active=active)
    if esds.correlation is not None:
        report.high_correlations, report.flat_directions = _correlation_findings(
            esds.correlation, free, CORRELATION_GUARD)
        paths = tuple(free[c] for c in esds.touched)
        if paths and not any(set(paths) <= set(f.paths) for f in report.flat_directions):
            report.discarded_directions = [GuardFinding.discarded_direction(paths, esds.n_flat)]
    return report


def _result(owner: PDFRefinement, fit: _Fit) -> PDFResult:
    table, data, model = fit.table, fit.data, fit.model
    theta = table.x0()
    held = np.asarray(fit.outcome.active_mask)[:len(theta)] != 0
    esds = _Esds(fit)
    values = table.decode(theta)
    calc = model.evaluate(values)
    r, g = data.r_values(), data.g_values()
    esd = ({} if esds.internal is None
           else table.stderr_physical(theta, esds.internal, esds.correlation))
    moving, free = set(table.moving_paths), table.free_paths
    guards = _guards(fit, esds)
    on_bound = {f.paths[0] for f in guards.at_bounds}
    spacing = _spacing(data.record)
    independent = None if spacing is None else _independent(r, spacing)
    structural = sum(p.startswith("phases.") for p in free)
    # both word what the table and the guards already hold
    from .refine import _apply_esds, _guard_diagnostics
    found = fit.given + fit.asked + fit.found + _origin_findings(table, fit.stages)
    own = {p for p, value, mine, given in zip(
        free, theta, fit.box[1], table.bounds()[1], strict=True) if value >= mine < given}
    listed = all(d.code != "PDF_PAIRS_UNSETTLED" for d in fit.found)
    said = _guard_diagnostics(guards)
    ended = {p for d in said if d.code == "BOUND_HIT" for p in own & set(d.where)}
    for d in said:
        if d.code == "BISO_UNUSUALLY_LARGE":
            if ended >= set(d.where):
                continue        # the BOUND_HIT on it says what to do
            d = d.model_copy(update={"suggestion": None})
        elif d.code == "BOUND_HIT" and ended & set(d.where):
            d = d.model_copy(update=dict(
                message=f"{', '.join(d.where)} ran up to {values[d.where[0]]:.4g} Å², the "
                        f"largest B that this range of r and extension allow.",
                suggestion="Check the atom's position, species and occupancy, or remove it: one "
                           "that the data do not show ends there. A larger extension allows a "
                           "larger B.") if listed else {"suggestion": None})
        found.append(d)
    if esds.why is not None:
        found.append(Diagnostic(
            level="warning", code="PDF_NO_ESDS", where=[],
            message=f"The parameters have no esds: {esds.why}.",
            suggestion=esds.cure))
    lo, hi = fit.box
    at_limit = held & ((theta <= lo) | (theta >= hi))
    # a solve that ran out is on its way, and its next step may be any length
    edge = fit.stopped_by(at_limit) if fit.outcome.status > 0 else None
    if edge is not None:
        found.append(Diagnostic(
            level="warning", code="PDF_WIDTH_NONPOSITIVE",
            where=edge[0],
            message=edge[1], suggestion=edge[2]))
    steps = np.diff(r)
    # two wide steps together are a coarse grid, and one alone a gap in a fine one
    pairs = np.minimum(steps[:-1], steps[1:]) if len(steps) > 1 else steps
    step = float(pairs.max())
    if spacing is not None and step >= spacing:
        found.append(Diagnostic(
            level="warning", code="PDF_UNDERSAMPLED", where=[], value=step,
            message=(f"This G(r) has neighbouring steps of {step:.4g} Å or more, and its cutoff of "
                     f"{data.record.qmax:.4g} Å⁻¹ needs steps under {spacing:.4g} Å. What S(Q) "
                     f"holds above {math.pi / step:.4g} Å⁻¹ is mixed into the rest, so the "
                     f"refined values and esds may be off."),
            suggestion="Make the G(r) again on a finer grid: transform_sq(sq, qmax=..., r=...) "
                       "does it from the S(Q), and a reduction program can export one."))
    rw = float(np.linalg.norm(fit.weight * (g - calc)) / np.linalg.norm(fit.weight * g))
    statistics = PDFStatistics(
        n_points=len(r), n_covariance_points=esds.n_points, covariance_step=esds.step,
        covariance_step_over_nyquist=(None if spacing is None or esds.step is None
                                      else esds.step / spacing),
        n_independent=independent,
        oversampling=None if not independent else len(r) / independent,
        rw=rw, rw_nyquist=rw if esds.basis == "covariance" else esds.rw,
        chi2_red=esds.chi2_red if fit.sigma is not None else None,
        esd_basis=esds.basis,
        esd_calibration=None if esds.basis is None else ESD_CALIBRATION,
        folded=model.folded(values))
    parameters = [RefinedParameter(
        path=e.path, value=e.value, vary=e.vary, stderr=esd.get(e.path),
        stderr_uncorrected=esd.get(e.path),
        at_bound=e.path in on_bound if e.path in free else None, equations=[])
        for e in table.entries if e.path in moving]
    _apply_esds(table, parameters, fit.structure, fit.instrument)
    found += _landing_findings(fit)
    return PDFResult(
        status="converged" if fit.outcome.status > 0 else "max_iter",
        parameters=parameters,
        statistics=statistics,
        restraints=summarise_restraints(model.restraints, values),
        support=PDFSupport(
            n_independent=independent, n_structural_parameters=structural,
            independent_per_parameter=(None if independent is None or not structural
                                       else independent / structural)),
        structure=fit.structure.model_copy(deep=True),
        instrument=fit.instrument.model_copy(deep=True),
        kept_by_setting=fit.kept,
        free_paths=list(free),
        correlation=None if esds.correlation is None else esds.correlation.tolist(),
        weighting=owner.weighting, peak_shape=model.peak_shape,
        # a G(r) with no cutoff is computed on the data's own range
        extension=None if model.q_step is None else owner.extension, record=data.record,
        r=r.tolist(), g_obs=g.tolist(), g_calc=calc.tolist(),
        sigma=None if fit.sigma is None else fit.sigma.tolist(),
        n_iterations=fit.nfev, n_compiles=fit.n_compiles, diagnostics=found,
        provenance=Provenance(package_version=_version(), solver="lm",
                              created_utc=datetime.now(timezone.utc).isoformat()))


def _version() -> str:
    from . import __version__
    return __version__
