"""Read a reduced total-scattering file: G(r), S(Q) or F(Q).

:func:`read_pdf` is the entry, and :func:`rietx.read_pattern` refuses the same
files (``formats/total_scattering.py``, which holds the sniffers both share):
the two never answer for one file.

**What says which function a file holds.**  Three things can, in this order:

1. a writer's header (PDFgetX2, PDFgetX3 or PDFgetN) with its ``#L`` column
   labels, since each writes one known convention.  PDFgetX2's normalisation
   switches can leave it, and only ``weight_isa=1`` with ``weighttype=0`` is read;
2. a ``#L`` label carrying the unit that only one convention has: Å⁻² for
   G(r) = 4πr[ρ − ρ₀], Å⁻¹ for F(Q) = Q[S − 1];
3. the caller, with ``function=``.

A bare two-column file, or a label with no unit, states a letter and not a
convention: "G(r)" is also Keen's G(r), which differs by ⟨b⟩²/(4πrρ₀) (J. Appl.
Cryst. 34, 172, 2001, eq. 44).  It is refused until the caller says which.  A
``function=`` the file contradicts is refused too, quoting both.

**Esds are the file's or absent.**  A column is σ only where its label says so
(``d_Gr``, ``sigmaS``, ``dG(r)``); PDFgetX2's ``d_r`` is the −4πρ₀r baseline and
is not one.  A file with none gets ``PDF_SIGMA_ABSENT``; one whose column is
missing or not positive over some rows gets ``PDF_SIGMA_BANDED`` with the
ranges.  Nothing is filled in.

Clean room: the header shapes are read off files the writers produced, and off
PDFgetX3's published description (Juhás et al., J. Appl. Cryst. 46, 560, 2013);
no writer's source was opened.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import get_args

import numpy as np
from pydantic import ValidationError

from .._nearmiss import check_choice
from ..schemas.common import Diagnostic
from ..schemas.pdf import (
    CorrelationFunction,
    PDFData,
    PDFRadiation,
    ReductionRecord,
    SQData,
    _sigma_gaps,
)
from .formats.base import decode
from .formats.total_scattering import _writer

_LABEL_LINE = re.compile(r"^#L[ \t]+(.+?)[ \t\r]*$", re.M)
_PDFGETN = re.compile(r"^##### Vanadium\b.*^##### Banks=", re.M | re.S)
#: ``G(Å$^{-2}$)`` → ``G``, ``Å$^{-2}$``; a label may hold no parentheses.
_LABEL = re.compile(r"^([^(]+)(?:\((.*)\))?$")
#: The unit of each axis and of the two functions that have one, as
#: :func:`_plain_unit` writes it.
_UNIT = {"r": "A", "Q": "A-1", "G_pdf": "A-2", "F_reduced": "A-1"}
#: Where a scan starts, or a line labels its columns.
_MARK = re.compile(r"^#[SL](?=[ \t]).*$", re.M)
#: A line that means to be a row: it starts as a number does.
_ROW = re.compile(r"\s*[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?(?=[\s,;]|$)")
_SIGMA_LABEL = re.compile(r"^(?:d_|sigma|d)([GSF])(?:r)?(?:\(.*\))?$")


def _plain_unit(text: str | None) -> str | None:
    """``Å$^{-1}$``, ``1/Ang`` and ``\\AA^{-1}`` as ``A-1``: the unit without its typography."""
    if text is None:
        return None
    t = re.sub(r"[$^{}()\s\\]", "", text).translate(
        str.maketrans({"\u00c5": "A", "\u212b": "A", "⁻": "-", "¹": "1", "²": "2"}))
    t = re.sub(r"angstroms?|ang|aa", "A", t, flags=re.I)
    m = re.fullmatch(r"1?/A(2?)", t)
    return t if m is None else f"A-{m.group(1) or 1}"


def _known_writer(text: str) -> str | None:
    named = _writer(text)
    if named is None and _PDFGETN.search(text):
        return "PDFgetN"
    return named


def _number(text: str | None) -> float | None:
    try:
        return None if text is None else float(text)
    except ValueError:
        return None


def _value(text: str, key: str) -> float | None:
    """``key=1.5`` as a number, from the first place it stands as a word."""
    m = re.search(rf"(?<!\S){key}[ \t]*=[ \t]*(\S+)", text)
    return None if m is None else _number(m.group(1))


def _formula(text: str) -> dict[str, float] | None:
    """``Si 1.0 O 2.0`` or ``SiO2`` as amounts; ``None`` for any other shape."""
    if re.fullmatch(r"(?:[A-Z][a-z]?\s*[0-9.]*\s*)+", text) is None:
        return None
    out: Counter[str] = Counter()
    for el, n in re.findall(r"([A-Z][a-z]?)\s*([0-9.]*)", text):
        amount = _number(n or "1")
        if amount is None:
            return None
        out[el] += amount
    return dict(out)


def _table(text: str, head: str, amount: int) -> dict[str, float] | None:
    """Element amounts from the rows under the line starting ``head``.

    An element on two rows (two valences) is summed.  A row this cannot read
    leaves the whole composition unstated, never a part of it.
    """
    out: Counter[str] = Counter()
    inside = False
    for line in text.splitlines():
        if line.startswith(head):
            inside = True
        elif inside:
            fields = line.split()
            if not fields or "=" in line or line.startswith("#"):
                break
            n = _number(fields[amount]) if len(fields) > amount else None
            if n is None or not re.fullmatch(r"[A-Z][a-z]?", fields[0]):
                return None
            out[fields[0]] += n
    return dict(out) or None


def _record(p: Path, text: str, writer: str | None) -> dict:
    """The :class:`ReductionRecord` fields ``writer``'s header states."""
    if writer == "PDFgetX2":
        weight = re.search(r"^weight_isa=(\d+)[ \t]+weighttype=(\d+)", text, re.M)
        setup = re.search(r"^##### Correction_Setup(.*?)^#####", text, re.M | re.S)
        window = re.search(r"^## S\(q\)(.*)$", text, re.M)
        cut = window.group(1) if window else ""
        if weight and weight.groups() != ("1", "0"):
            raise ValueError(
                f"{p.name} is not normalised by ⟨f⟩²: its header says "
                f"weight_isa={weight.group(1)} weighttype={weight.group(2)}. rietx's S(Q), F(Q) "
                "and G(r) are, and the two differ by a factor that changes with Q; reduce "
                "the data again with weight_isa=1 and weighttype=0")
        return dict(
            radiation="xray", wavelength=_value(text, "lambda"),
            composition=_table(text, "#L symbol", 2),
            normalisation="<f>^2" if weight else None,
            header_qmin=_value(cut, "qmin"), header_qmax=_value(cut, "qmax"),
            header_rho0=_value(text, "numberdensity"),
            corrections=({k: v == "1" for k, v in re.findall(
                r"(\w+_isa)=([01])", setup.group(1))} if setup else None))
    if writer == "PDFgetX3":
        def stated(key: str) -> str | None:
            m = re.search(rf"^#?{key}[ \t]*=[ \t]*(.+?)[ \t\r]*$", text, re.M)
            return None if m is None else m.group(1)

        mode = stated("mode")
        if mode not in (None, *get_args(PDFRadiation)):
            raise ValueError(f"{p.name} is a reduction of {mode!r} data (its header's "
                             "mode); rietx reads X-ray and neutron ones")
        return dict(
            writer_version=stated("version"), radiation=mode,
            wavelength=_number(stated("wavelength")),
            composition=_formula(stated("composition") or ""),
            normalisation="<f>^2",
            header_qmin=_number(stated("qmin")), header_qmax=_number(stated("qmax")),
            header_qmaxinst=_number(stated("qmaxinst")), rpoly=_number(stated("rpoly")))
    if writer == "PDFgetN":
        damp = re.search(r"^## Damp(.*)$", text, re.M)
        cut = damp.group(1) if damp else ""
        start, end = _value(cut, "startDampQ"), _value(cut, "Qmax")
        return dict(
            radiation="neutron", composition=_table(text, "Element relAtomNum", 1),
            header_qmin=_value(cut, "Qmin"), header_qmax=end,
            # what PDFgetX2's header calls the same thing
            corrections=({"dampfq_isa": start < end} if None not in (start, end) else None))
    return {}


def _numbers(line: str) -> list[float]:
    """A row's numbers; empty where one field is not a number.

    Fields part at commas where the line has one, else at blanks, so an empty
    field or a decimal comma beside blanks is not a number.
    """
    try:
        return [float(f) for f in (line.split(",") if "," in line else line.split())]
    except ValueError:
        return []


def _columns(p: Path, text: str, writer: str | None) -> tuple[list[str] | None, np.ndarray]:
    """The ``#L`` labels and the block of numbers under them.

    A file with more than one block is refused: two scans are two functions.  A
    header's own table (PDFgetX2 labels one ``#L symbol``) starts with a word
    and is not a block.  Inside the block, a line that is not a row of its
    width is refused by number: skipping one would open a gap nobody declared.
    """
    marks = list(_MARK.finditer(text))
    starts = [0, *(m.end() for m in marks)]
    ends = [*(m.start() for m in marks), len(text)]
    first = [text[:a].count("\n") + 1 for a in starts]
    blocks = []
    for k, (a, b, n) in enumerate(zip(starts, ends, first)):
        lines = [(i, line) for i, line in enumerate(text[a:b].splitlines(), n)
                 if line.strip() and not line.lstrip().startswith("#")]
        if k == 0 and writer is None:       # an unlabelled file's own title lines
            while lines and not _ROW.match(lines[0][1]):
                lines.pop(0)
        label = marks[k - 1].group(0) if k else ""
        labels = label[2:].split() if label.startswith("#L") else None
        blocks.append((labels, lines))
    held = [b for b in blocks if b[1] and _ROW.match(b[1][0][1])]
    if len(held) > 1:
        at = ", ".join(f"line {lines[0][0]}" + (f" ({' '.join(labels[:2])})" if labels else "")
                       for labels, lines in held)
        raise ValueError(f"{p.name} holds {len(held)} blocks of numbers, at {at}. "
                         "rietx reads one function from one file; split it first")
    labels, lines = held[0] if held else blocks[-1]
    rows: list[list[float]] = []
    for i, line in lines:
        row = _numbers(line)
        if len(row) < 2 or (rows and len(row) != len(rows[0])):
            raise ValueError(f"{p.name} line {i} is not a row of "
                             f"{len(rows[0]) if rows else 'two or more'} numbers: "
                             f"{line.strip()[:60]!r}")
        rows.append(row)
    if not rows:
        raise ValueError(f"{p.name} holds no rows of numbers")
    if labels is not None and len(labels) not in (1, len(rows[0])):
        raise ValueError(f"{p.name} has {len(labels)} labels on its #L line "
                         f"({' '.join(labels)}) and {len(rows[0])} columns; label each column")
    return labels, np.array(rows, dtype=np.float64)


def _function(p: Path, labels: list[str] | None, writer: str | None,
              function: str | None) -> str:
    """The convention the file is in, or a refusal that says what is missing."""
    stated, seen = None, "it has no #L line labelling its columns"
    if labels is not None:
        if len(labels) < 2:
            raise ValueError(f"{p.name} labels one column ({' '.join(labels)!r}) on its "
                             "#L line; label the function beside it as well")
        seen = f"its #L line labels the columns {labels[0]!r} and {labels[1]!r}"
        x, y = _LABEL.match(labels[0]), _LABEL.match(labels[1])
        axis = {"r": "r", "R": "r", "q": "Q", "Q": "Q"}.get(x.group(1) if x else "")
        unit = _plain_unit(x.group(2)) if x else None
        if axis is not None and unit not in (None, _UNIT[axis]):
            raise ValueError(
                f"{p.name} is on an axis in {x.group(2)!r} ({seen}). rietx takes "
                "r in Å and Q in Å⁻¹; convert the file first")
        named = {("r", "G"): "G_pdf", ("Q", "S"): "S_fz", ("Q", "F"): "F_reduced"}.get(
            (axis, y.group(1) if y else ""))
        if named is None:
            raise ValueError(f"{p.name} is not a G(r), S(Q) or F(Q) file: {seen}")
        ordinate = _plain_unit(y.group(2))
        if ordinate in ("r", "q", "Q", "a.u."):     # G(r), S(Q): an argument, no unit
            ordinate = None
        if ordinate not in (None, _UNIT.get(named)):
            raise ValueError(
                f"{p.name} holds a function in {y.group(2)!r} ({seen}). rietx takes G(r) in "
                "Å⁻², F(Q) in Å⁻¹ and S(Q) as a pure number; convert the file first")
        # A caller confirms the letter's convention; it cannot rename the letter.
        if (writer is not None or function is not None
                or ordinate is not None):
            stated = named
    if stated is None and function is None:
        raise ValueError(
            f"{p.name} does not say which correlation function it holds: {seen}, "
            "and no header of a program with one known convention. Pass function='G_pdf' "
            "for G(r) = 4πr[ρ(r) − ρ₀] in Å⁻², 'S_fz' for the Faber-Ziman S(Q), or "
            "'F_reduced' for F(Q) = Q[S(Q) − 1] in Å⁻¹")
    if stated is not None and function is not None and stated != function:
        raise ValueError(f"function={function!r}, but {p.name} says it holds "
                         f"{stated!r}: {seen}")
    return stated or function


def _same_amounts(a: dict[str, float], b: dict[str, float]) -> bool:
    """Whether two compositions are one, whatever each is scaled to.

    Compared as atom fractions to half a unit of the third decimal, which a
    header printing four decimals keeps.
    """
    if a.keys() != b.keys() or min(sum(a.values()), sum(b.values())) <= 0:
        return False
    return all(abs(a[el] / sum(a.values()) - b[el] / sum(b.values())) <= 5e-4 for el in a)


def _declared(p: Path, name: str, given, stated, same=lambda a, b: a == b):
    """The caller's value, or the file's; a contradiction raises."""
    if given is not None and stated is not None and not same(given, stated):
        raise ValueError(f"{name}={given!r}, but the header of {p.name} says "
                         f"{stated!r}")
    return stated if given is None else given


def _runs(gaps: list[tuple[float, float]]) -> str:
    text = ", ".join(f"{a:.4g} to {b:.4g}" for a, b in gaps[:4])
    return text + (f" and {len(gaps) - 4} more" if len(gaps) > 4 else "")


def _sigma(p: Path, x: np.ndarray, rows: np.ndarray, labels: list[str] | None,
           letter: str, unit: str) -> tuple[list[float] | None, Diagnostic | None]:
    """The esd column by its label, and what to say when it does not cover the data."""
    where = [i for i, name in enumerate((labels or [])[2:rows.shape[1]], 2)
             if (m := _SIGMA_LABEL.match(name)) and m.group(1) == letter]
    axis = "r" if letter == "G" else "Q"
    column = rows[:, where[0]] if where else None
    usable = np.isfinite(column) & (column > 0) if where else np.zeros(len(x), bool)
    if not usable.any():
        n, extra = rows.shape[1], ""
        if labels is None and n > 2:
            step = [] if n == 3 else [f"d{axis}"]
            line = " ".join(["#L", axis, f"{letter}({axis})", *step, f"d{letter}({axis})",
                             *(f"column{i}" for i in range(5, n + 1))])
            extra = (f". Column 3 onwards was not read: a line above the numbers that names "
                     f"all {n}, such as '{line}', says which holds the esds")
        why = (f"its {labels[where[0]]} column holds no positive number" if where
               else "it has no column labelled as one"
               + extra)
        return None, Diagnostic(
            level="info", code="PDF_SIGMA_ABSENT", where=[p.name],
            message=(f"{p.name} carries no esds: {why}. " + (
                "A fit to it weights every point alike and reports no χ²."
                if letter == "G" else "A G(r) made from it carries none either.")))
    if usable.all():
        return column.tolist(), None
    gaps = _sigma_gaps(x, column)
    return column.tolist(), Diagnostic(
        level="info", code="PDF_SIGMA_BANDED", where=[p.name],
        value=float(np.mean(~usable)),
        message=(f"{p.name} has no usable esd on {int((~usable).sum())} of "
                 f"{len(x)} points: {axis} = {_runs(gaps)} {unit}. The esds are kept as "
                 "written and none is filled in" + (
                     ". A fit over any of these points uses no esds at all: set rmin and rmax "
                     "to leave them out." if letter == "G" else
                     "; SQData.sig_f() gives the esd of F(Q) with these points as NaN.")))


def read_pdf(path: str | Path, *, function: CorrelationFunction | None = None,
             radiation: PDFRadiation | None = None,
             composition: dict[str, float] | None = None,
             qmin: float | None = None, qmax: float | None = None,
             diagnostics: list[Diagnostic] | None = None) -> PDFData | SQData:
    """Read a reduced total-scattering file: G(r) as :class:`PDFData`, S(Q) or F(Q) as :class:`SQData`.

    Parameters
    ----------
    path
        The file to read.
    function
        What a file that does not say holds: ``G_pdf``, ``S_fz`` or ``F_reduced``.
        ``None`` goes by the file, and a bare two-column one is refused.
    radiation
        ``xray`` or ``neutron``, where the file does not say. One that contradicts the
        file is refused.
    composition
        The amount of each element, as ``{'Si': 1, 'O': 2}``, where the file does not
        say. One that contradicts the file is refused.
    qmin, qmax
        The Q limits in Å⁻¹ the G(r) was transformed between. The header's own are
        recorded and not used, so state them. They are refused on an S(Q) or an F(Q).
    diagnostics
        A list the call adds its findings to. Without one they are on the result's
        ``diagnostics`` alone.

    Notes
    -----
    PDFgetX2, PDFgetX3 and PDFgetN files say what they hold.  A bare
    two-column file does not, and needs ``function="G_pdf"``, ``"S_fz"`` or
    ``"F_reduced"`` (:data:`rietx.schemas.pdf.CorrelationFunction`).

    ``radiation`` (``"xray"`` or ``"neutron"``) and ``composition``
    (``{"Si": 1, "O": 2}``) fill in what the file leaves out; one that
    contradicts the header raises.  ``qmin`` and ``qmax`` in Å⁻¹ are the limits
    the G(r) was transformed between.  They are the caller's to state: the
    header's own are kept as ``record.header_qmin`` and ``header_qmax`` and are
    never used, because a header can name a Q_max past the last point measured.
    On an S(Q) or F(Q) they are refused: :func:`rietx.transform_sq` makes the
    G(r) from one, and takes them there.

    ``PDF_SIGMA_ABSENT`` or ``PDF_SIGMA_BANDED`` is on the result's
    ``diagnostics``, and appended to the ``diagnostics`` list where one is given.
    Raises ``ValueError`` naming the file for anything it cannot read whole.
    """
    if function is not None:
        check_choice("function", function, get_args(CorrelationFunction))
    if radiation is not None:
        check_choice("radiation", radiation, get_args(PDFRadiation))
    p = Path(path)
    if not isinstance(composition, dict | None):
        example = _formula(composition) if isinstance(composition, str) else None
        raise ValueError(f"composition={composition!r}: rietx takes atoms of each element, "
                         f"such as {example or {'Si': 1, 'O': 2}}")
    raw = p.read_bytes()
    text, _, marked = decode(raw)
    if not marked and text.encode() != raw:
        text = raw.decode("latin-1")    # an Å written by a Windows code page
    writer = _known_writer(text)
    labels, rows = _columns(p, text, writer)
    held = _function(p, labels, writer, function)
    if held != "G_pdf" and (qmin is not None or qmax is not None):
        raise ValueError(f"qmin and qmax belong to a G(r) already made; {p.name} "
                         f"holds {held!r}. rietx.transform_sq makes one from it, between the same two limits")
    if not 0 <= (qmin or 0.0) < (1e308 if qmax is None else qmax) < np.inf:
        raise ValueError(f"qmin={qmin}, qmax={qmax}: need 0 <= qmin < qmax, in Å⁻¹")
    facts = _record(p, text, writer)
    facts["radiation"] = _declared(p, "radiation", radiation, facts.get("radiation"))
    facts["composition"] = _declared(p, "composition", composition,
                                     facts.get("composition"), _same_amounts)
    x = rows[:, 0]
    sigma, found = _sigma(p, x, rows, labels, {"G_pdf": "G", "S_fz": "S"}.get(held, "F"),
                          "Å" if held == "G_pdf" else "Å⁻¹")
    if found is not None and diagnostics is not None:
        diagnostics.append(found)
    try:
        record = ReductionRecord(
            writer=writer, labels=tuple(labels[:2]) if labels else None,
            sigma_source=None if sigma is None else "file", qmin=qmin, qmax=qmax, **facts)
        common = dict(sigma=sigma, record=record, metadata={"source_file": p.name},
                      diagnostics=[] if found is None else [found])
        if held == "G_pdf":
            return PDFData(r=x.tolist(), g=rows[:, 1].tolist(), **common)
        return SQData(q=x.tolist(), values=rows[:, 1].tolist(), convention=held, **common)
    except ValidationError as exc:
        reason = "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())
        raise ValueError(f"{p.name}: {reason}") from None
