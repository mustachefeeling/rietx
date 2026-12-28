"""S(Q) to G(r): one sine transform, and how far a file's own G(r) is from it.

    G(r) = (2/π) Σ_k F(Q_k) M(Q_k) sin(Q_k r) ΔQ_k,   F(Q) = Q[S(Q) − 1]

(Farrow et al., Phys. Rev. B 84, 134105, 2011, eq. 1, as a sum on the file's own
Q grid).  Three choices are in it, and all three go on the record:

- **Q_max** is the caller's, and is cut to the last point measured.  No header
  value is ever used: a header can name a limit past the data.
- **The rule.**  ``"rectangle"`` gives every point its local spacing, the two
  ends included; both PDFgetX2 and PDFgetX3 write that sum.  ``"trapezoid"``
  halves the ends.  The difference is a closed form,
  (1/π)[F₀ΔQ₀ sin(Q₀r) + F_NΔQ_N sin(Q_N r)], reported relative to G as
  ``record.quadrature_endpoint_rms``: it is what the choice is worth here.
- **The window** M(Q) is 1, or ``"lorch"``, sin(πQ/Q_max)/(πQ/Q_max) (Lorch,
  J. Phys. C 2, 229, 1969), which trades ripples for width.

A grid of uneven steps uses its own spacing at each point and is never
resampled.  Esds go through the same sum (Toby & Egami, Acta Cryst. A48, 336,
1992, eq. 26, for G instead of ρ), and only where every point used has one.
"""

from __future__ import annotations

from typing import get_args

import numpy as np

from .._nearmiss import check_choice
from ..schemas.common import Diagnostic
from ..schemas.pdf import (
    PDFData,
    QuadratureRule,
    SQData,
    TransformComparison,
    TransformWindow,
)

#: The r step of a G(r) made without a grid of its own, Å.  Under π/Q_max for
#: every Q_max below 314 Å⁻¹, so it loses nothing (Farrow 2011, eq. 3).
DEFAULT_DR = 0.01


def _is(kind: type, name: str, given) -> None:
    if not isinstance(given, kind):
        raise ValueError(
            f"{name} takes the {kind.__name__} that read_pdf returns for "
            f"{'an S(Q) or F(Q)' if kind is SQData else 'a G(r)'}, and was given "
            f"a {type(given).__name__}")


def _weights(q: np.ndarray, rule: str, window: str) -> np.ndarray:
    """ΔQ_k M(Q_k) for the points used; the last of them is Q_max."""
    w = np.gradient(q)
    if rule == "trapezoid":
        w[[0, -1]] /= 2
    if window == "lorch":
        w = w * np.sinc(q / q[-1])
    return w


def _even(q: np.ndarray) -> bool:
    """Whether the points are in even steps, as printed numbers can be.

    A point off by a hundredth of a step ΔQ turns sin(Qr) by ΔQ·r/100, which
    is under 0.032 at any r a transform may run to (π/ΔQ).
    """
    even = np.linspace(q[0], q[-1], len(q))
    return bool(np.abs(q - even).max() <= 0.01 * (q[-1] - q[0]) / (len(q) - 1))


def _sines(r: np.ndarray, q: np.ndarray) -> np.ndarray:
    return (2 / np.pi) * np.sin(np.outer(r, q))


def _used(sq: SQData, qmin: float | None, qmax: float, rule: str,
          window: str) -> tuple[slice, list[Diagnostic]]:
    """The points between the limits, and what to say when the data end first."""
    check_choice("rule", rule, get_args(QuadratureRule))
    check_choice("window", window, get_args(TransformWindow))
    q = sq.q_values()
    if not (np.isfinite(qmax) and qmax > 0):
        raise ValueError(f"qmax={qmax}: need a positive Q_max in Å⁻¹")
    a = 0 if qmin is None else int(np.searchsorted(q, qmin * (1 - 1e-9)))
    b = int(np.searchsorted(q, qmax * (1 + 1e-9), side="right"))
    if b - a < 3:
        limits = f"qmax={qmax}" if qmin is None else f"qmin={qmin}, qmax={qmax}"
        raise ValueError(f"{limits} Å⁻¹ leaves {max(b - a, 0)} of the points of an S(Q) that "
                         f"runs from {q[0]:.4g} to {q[-1]:.4g} Å⁻¹; a transform needs 3 or more")
    if b < len(q) or qmax - q[-1] <= q[-1] - q[-2]:
        return slice(a, b), []
    return slice(a, b), [Diagnostic(
        level="info", code="PDF_QMAX_CLIPPED", where=_where(sq), value=float(q[-1]),
        message=(f"qmax={qmax:g} Å⁻¹ is past the last point of the S(Q), "
                 f"{q[-1]:.5g} Å⁻¹, which was used instead. Nothing was extrapolated."))]


def _where(sq: SQData) -> list[str]:
    name = sq.metadata.get("source_file")
    return [name] if name else []


def _check_r(r: np.ndarray, q: np.ndarray) -> None:
    """Refuse an r where the sum repeats itself.

    Points ΔQ apart give G(2π/ΔQ − r) = −G(r), so nothing past π/ΔQ is new.
    ΔQ is the widest step that has a neighbour as wide: a coarse stretch
    repeats on its own, and one missing point does not.
    """
    if r.ndim != 1 or len(r) < 2 or not np.isfinite(r).all() or r[0] < 0 or (
            np.diff(r) <= 0).any():
        raise ValueError("r has to be two or more finite distances in Å, at or above 0 "
                         "and increasing")
    steps = np.diff(q)
    step = np.minimum(steps[1:], steps[:-1]).max()
    reach = np.pi / step
    if r[-1] >= reach * (1 - 1e-9):
        raise ValueError(
            f"r runs to {r[-1]:.5g} Å, and the S(Q) has a stretch in steps of {step:.4g} Å⁻¹, "
            "whose sum repeats the shorter distances from π/ΔQ on. "
            f"Stop at rmax={np.ceil(reach * 100 - 1e-6) / 100 - 0.01:.2f} Å or before")


def transform_sq(sq: SQData, *, qmax: float, qmin: float | None = None, r=None,
                 rmax: float | None = None, rule: QuadratureRule = "rectangle",
                 window: TransformWindow = "none",
                 diagnostics: list[Diagnostic] | None = None) -> PDFData:
    """G(r) from an S(Q) or F(Q), as the sum in the module docstring.

    Parameters
    ----------
    sq
        The S(Q) or F(Q) to transform.
    qmax
        The upper limit in Å⁻¹. The last point at or below it is used.
    qmin
        The lower limit in Å⁻¹. ``None`` starts at the first point, and nothing is
        extrapolated below the data.
    r
        The distances in Å to compute G(r) at. ``None`` is every 0.01 Å up to ``rmax``.
    rmax
        The last distance in Å where ``r`` is not given. ``None`` is 20.
    rule
        How the sum weights its end points: ``rectangle`` in full, ``trapezoid`` by
        half.
    window
        What multiplies F(Q). ``none`` leaves it as it is, and ``lorch`` damps the
        ripples a sharp cutoff makes and widens the peaks.
    diagnostics
        A list the call adds its findings to. Without one they are on the result's
        ``diagnostics`` alone.

    Notes
    -----
    ``qmax`` in Å⁻¹ is yours to choose, and the last point at or under it is the
    one used; where the data end more than a step short of it,
    ``PDF_QMAX_CLIPPED`` says so.  The sum starts at ``qmin``, or at the first
    point without one, and nothing is extrapolated below the data.  ``r`` is
    the grid in Å (pass ``gr.r`` to land on another G(r)'s points); without one
    it is every 0.01 Å from 0.01 to ``rmax``, 20 Å unless you say.

    ``PDFData.sigma`` is propagated where every point used above Q = 0 has an
    esd, and is ``None`` with ``PDF_SIGMA_ABSENT`` or ``PDF_SIGMA_BANDED``
    otherwise.  At r = 0 it is NaN, which ``PDF_SIGMA_BANDED`` says as well.
    The diagonal alone: neighbouring points of G(r) are correlated.
    """
    _is(SQData, "transform_sq", sq)
    if r is not None and rmax is not None:
        raise ValueError("pass r= or rmax=, not both: r is the whole grid")
    used, found = _used(sq, qmin, qmax, rule, window)
    q, f = sq.q_values()[used], sq.f()[used]
    if r is None:
        rmax = 20.0 if rmax is None else rmax
        if not 2 * DEFAULT_DR <= rmax < np.inf:
            raise ValueError(f"rmax={rmax}: need a distance of {2 * DEFAULT_DR} Å or more")
        r = DEFAULT_DR * np.arange(1, int(rmax / DEFAULT_DR + 1e-9) + 1)
    r = np.asarray(r, dtype=np.float64)
    _check_r(r, q)
    w = _weights(q, rule, window)
    sines = _sines(r, q)
    g = sines @ (f * w)
    sigma, notice = _propagated(sq, used, w, r, sines)
    if notice is not None:
        found.append(notice)
    ends = [0, -1]
    term = sines[:, ends] @ (f * _weights(q, "rectangle", window))[ends] / 2
    size = float(np.sqrt(np.mean(g**2)))
    record = sq.record.model_copy(update=dict(
        labels=None, sigma_source=None if sigma is None else "propagated",
        qmin=float(q[0]), qmax=float(q[-1]), rule=rule, window=window, n_q=len(q),
        dq=float((q[-1] - q[0]) / (len(q) - 1)), q_even=_even(q),
        quadrature_endpoint_rms=float(np.sqrt(np.mean(term**2)) / size) if size else None))
    if diagnostics is not None:
        diagnostics.extend(found)
    return PDFData(r=r.tolist(), g=g.tolist(), sigma=sigma, record=record,
                   metadata=dict(sq.metadata), diagnostics=found)


def _propagated(sq: SQData, used: slice, w: np.ndarray, r: np.ndarray,
                sines: np.ndarray) -> tuple[list[float] | None, Diagnostic | None]:
    """σ(G) from σ(S), and what to say where G(r) ends up without them."""
    if sq.sigma is None:
        return None, Diagnostic(
            level="info", code="PDF_SIGMA_ABSENT", where=_where(sq),
            message=("This G(r) carries no esds, because the S(Q) it was made from has "
                     "none. A fit to it weights every point alike and reports no χ²."))
    q = sq.q_values()[used]
    s = np.asarray(sq.sigma, dtype=np.float64)[used]
    s = np.where(q == 0, 0.0, s)            # F(0) = 0 whatever S is
    bad = ~(np.isfinite(s) & (s > 0)) & (q > 0)
    if bad.any():
        return None, Diagnostic(
            level="info", code="PDF_SIGMA_BANDED", where=_where(sq), value=float(bad.mean()),
            message=(f"This G(r) carries no esds: {int(bad.sum())} of the {len(q)} points of "
                     f"S(Q) used, up to {q[-1]:.4g} Å⁻¹, have none, the first at Q = "
                     f"{q[bad][0]:.4g} Å⁻¹. SQData.sigma_gaps() lists the ranges. "
                     "None is filled in. A qmin and qmax that leave them out bring the esds "
                     "back, at the cost of those data."))
    if sq.convention == "S_fz":
        s = s * q
    sigma = np.where(r > 0, np.sqrt(sines**2 @ (s * w)**2), np.nan).tolist()
    if r[0] > 0:
        return sigma, None
    return sigma, Diagnostic(
        level="info", code="PDF_SIGMA_BANDED", where=_where(sq), value=1 / len(r),
        message=("G(r) has no usable esd at r = 0, where it is 0 whatever S(Q) is, and a fit "
                 "over that point uses no esds at all. Fit from an rmin above 0, or start the "
                 "grid above 0."))


def _relative(g: np.ndarray, d: np.ndarray) -> float:
    return float(np.sqrt(np.mean(d**2) / np.mean(g**2)))


def compare_transform(sq: SQData, gr: PDFData, *, qmax: float | None = None,
                      qmin: float | None = None, rule: QuadratureRule | None = None,
                      window: TransformWindow | None = None,
                      rmin: float = 0.0, rmax: float | None = None) -> TransformComparison:
    """How far a G(r) is from the transform of an S(Q).

    Parameters
    ----------
    sq
        The S(Q) or F(Q) the G(r) is said to come from.
    gr
        The G(r) to compare. It is not changed.
    qmax
        The upper limit of the transform in Å⁻¹. ``None`` takes the one the G(r)'s
        record states. The header's is never used.
    qmin
        The lower limit in Å⁻¹. ``None`` takes the record's, or else the first point.
    rule
        How the sum weights its end points. ``None`` takes the record's, or else
        ``rectangle``.
    window
        What multiplies F(Q). ``None`` takes the record's, or else ``none``.
    rmin, rmax
        The distances in Å to compare between. ``None`` for ``rmax`` is the last point.

    Notes
    -----
    Every number is a statistic and none is a verdict, and the G(r) is not
    replaced.  ``qmax``, ``qmin``, ``rule`` and ``window`` are the G(r) record's
    own where it has them, and otherwise ``"rectangle"``, ``"none"`` and the
    first point; a header's Q_max is never taken.  ``rmin`` and ``rmax`` bound
    the distances compared.

    The ``best_*`` fields try every point of the S(Q) as the cutoff, each with
    its least-squares scale; the stated one stands unless another is closer.  A
    distance has several possible causes (another cutoff, rule, window or
    scale, or a G(r) changed after it was made), and these numbers do not tell
    them apart: read them beside what the reduction says it did.
    """
    _is(SQData, "compare_transform's first argument", sq)
    _is(PDFData, "compare_transform's second argument", gr)
    made = gr.record
    if qmax is None:
        qmax = made.qmax
    if qmax is None:
        raise ValueError(
            "the G(r) does not say which Q_max it was made with; pass qmax=" + (
                f". Its header says {made.header_qmax:g} Å⁻¹, which rietx does not take "
                "on trust" if made.header_qmax is not None else ""))
    qmin = made.qmin if qmin is None else qmin
    rule = rule or made.rule or "rectangle"
    window = window or made.window or "none"
    used, found = _used(sq, qmin, qmax, rule, window)
    first = used.start
    q, f = sq.q_values()[first:], sq.f()[first:]
    n = used.stop - first
    r = gr.r_values()
    keep = (r >= rmin) & (r <= (np.inf if rmax is None else rmax))
    if keep.sum() < 2:
        raise ValueError(f"rmin={rmin:g}, rmax={rmax} leaves {int(keep.sum())} points of a "
                         f"G(r) that runs from {r[0]:.4g} to {r[-1]:.4g} Å")
    r, g = r[keep], gr.g_values()[keep]
    _check_r(r, q[:n])
    if not g.any():
        raise ValueError("the G(r) is 0 at every point compared")
    sines = _sines(r, q)

    def scaled(m: int) -> tuple[float, float, np.ndarray]:
        t = sines[:, :m] @ (f[:m] * _weights(q[:m], rule, window))
        scale = float(t @ g / (t @ t)) if t.any() else 0.0
        return _relative(g, scale * t - g), scale, t

    off, scale, here = scaled(n)
    best = (off, scale, n)
    for m in range(3, len(q) + 1):
        off, scale, _ = scaled(m)
        if off < best[0]:
            best = (off, scale, m)
    return TransformComparison(
        qmin=float(q[0]), qmax=float(q[n - 1]), header_qmax=made.header_qmax, rule=rule,
        window=window, rmin=float(r[0]), rmax=float(r[-1]),
        relative_rms=_relative(g, here - g),
        max_deviation=float(np.abs(here - g).max() / np.sqrt(np.mean(g**2))),
        best_relative_rms=best[0], best_scale=best[1], best_qmax=float(q[best[2] - 1]),
        diagnostics=found)
