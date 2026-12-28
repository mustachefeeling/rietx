"""The parameter table of a pair-distribution-function fit.

:class:`~rietx.params.vector.ParameterTable` with another list of rows.  The
cell and atom rows are the ones a powder pattern gets, from the same methods,
so a tie, a special position or a displacement tensor means the same thing on
both.  Everything that only a diffraction pattern reads (widths, texture,
extinction, the phase scale) has no row here: a row the model ignores is one a
glob could free.
"""

from __future__ import annotations

from .. import _atom_paths
from ..crystallography.adp import U_NAMES
from ..crystallography.symmetry import resolve_group
from .vector import ParameterTable

#: The :class:`~rietx.schemas.pdf.PDFTerms` fields that are parameters.
_TERMS = ("delta1", "delta2", "sratio", "spdiameter")
#: The parameter of each kind of :attr:`~rietx.schemas.pdf.PDFInstrument.broadening`.
_BROADENING = {"multiplicative": "qbroad", "additive": "dq_over_q"}


def _instrument_rows(instrument):
    """``(parameter, path)`` for each parameter a PDF instrument declares."""
    yield instrument.scale, "instrument.scale"
    yield instrument.envelope.qdamp, "instrument.envelope.qdamp"
    if (how := instrument.broadening) is not None:
        name = _BROADENING[how.kind]
        yield getattr(how, name), f"instrument.broadening.{name}"


def _term_rows(phase, base: str):
    """``(parameter, path, locked)`` for each parameter of a phase's ``pdf`` block.

    Near peaks are sharpened by the deltas or by ``sratio``, and ``rcut`` says
    which; the other is locked, so no glob frees both.
    """
    if phase.pdf is None:
        return
    by_ratio = phase.pdf.rcut is not None
    locked = {"delta1": by_ratio, "delta2": by_ratio, "sratio": not by_ratio}
    for name in _TERMS:
        p = getattr(phase.pdf, name)
        if p is not None:
            yield p, f"{base}.pdf.{name}", locked.get(name, False)


class PDFParameterTable(ParameterTable):
    """The rows of a structure and one :class:`~rietx.schemas.pdf.PDFInstrument`."""

    def _collect(self, structure, instrument) -> None:
        for ip, phase in enumerate(structure.phases):
            sg = resolve_group(phase.space_group, phase.symmetry_operations)
            self._phase_groups[ip] = (phase.space_group, phase.symmetry_operations)
            base = f"phases.{ip}"
            self._collect_cell(f"{base}.cell", sg, phase.cell)
            for p, path, locked in _term_rows(phase, base):
                self._add(path, p, force_fixed=locked)
            for at, atom in zip(_atom_paths.bases(ip, phase.atoms), phase.atoms, strict=True):
                self._collect_atom_coords(at, sg, atom)
                self._add(f"{at}.occ", atom.occ)
                self._collect_atom_adps(at, sg, atom)
            if phase.floating_origin is not None:
                self._declare_origin(ip, sg, phase)
        for p, path in _instrument_rows(instrument):
            self._add(path, p)

    def _walk_model_parameters(self, structure, instrument, put, put_row, *,
                               create_absent: bool = True) -> None:
        for ip, phase in enumerate(structure.phases):
            base = f"phases.{ip}"
            for name in ("a", "b", "c", "alpha", "beta", "gamma"):
                put(getattr(phase.cell, name), f"{base}.cell.{name}")
            for p, path, _ in _term_rows(phase, base):
                put(p, path)
            for at, atom in zip(_atom_paths.bases(ip, phase.atoms), phase.atoms, strict=True):
                for name in ("x", "y", "z", "occ", "biso"):
                    put(getattr(atom, name), f"{at}.{name}")
                for name in U_NAMES if atom.aniso is not None else ():
                    put(getattr(atom.aniso, name), f"{at}.{name}")
        for p, path in _instrument_rows(instrument):
            put(p, path)
