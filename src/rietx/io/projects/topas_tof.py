"""Time-of-flight datasets in a TOPAS ``.inp``: read into a rietx bank, and written back.

:func:`~rietx.io.projects.topas.read_topas_inp` recognises a time-of-flight
dataset by the constructs it states (``TopasModel.time_of_flight``). This module
is the other half: what each construct **means**, mapped onto
:class:`~rietx.schemas.instrument.TOFSource` and
:class:`~rietx.schemas.instrument.ProfileTOF`, and the inverse, a rietx bank
written as a ``.inp`` TOPAS v6 runs.

**Where every mapping comes from.** The Technical Reference states the
time-of-flight macros' signatures and one line each (§19.3.11) and the
``pk_xo`` relation tof = t0 + t1·d + t2·d² (§5.2). What the macros *do* it does
not state, and this module never reads a macro body — so each law below was
**measured against TOPAS v6 output** on synthetic files, black box, and is
quoted with its measurement in ``tests/data/README.md`` § TOPAS time of flight:

* ``TOF_x_axis_calibration(t0, ·, t1, ·, t2, ·)`` places a reflection at
  t0 + t1·d + t2·d² exactly: TZERO, DIFC, DIFA;
* ``TOF_PV(fw, F, lor, η, t1)`` is a pseudo-Voigt of FWHM 10⁻⁵·F·t1·d and
  Lorentzian fraction η, constant in d;
* ``TOF_Exponential(a0, ·, a1, ·, w, t1, ±)`` is an exponential of rate
  ln(1000)·(a0 + a1/d^w)/t1 on the late (``+``) or early (``−``) side;
* ``exp_conv_const c`` is an exponential of rate −ln(0.001)/c, late for c > 0;
* the un-weighted stack of one early and one late exponential (``push_peak``
  … ``add_pop_1st_2nd_peak``) is the same back-to-back pulse as the two in
  series, to TOPAS's own 1e-3 truncation: the components are not unit-area,
  so their sum is Von Dreele, Jorgensen & Windsor's (1982) eq. 10, the
  β:α-weighted sum of the two one-sided convolutions;
* ``scale_pks = D_spacing^4;`` multiplies by d⁴ exactly, and TOPAS's
  reflection intensity is then rietx's times 0.01/sin θ_bank — b² in barn
  where rietx's are in fm², and rietx's sin θ_bank, which TOPAS has no term
  for;
* ``bkg`` is rietx's shifted Chebyshev on [start_X, finish_X];
* juxtaposition is ``*`` at the same rank, left to right; ``^`` is
  right-associative and binds tighter than a unary minus.

**Representable is decided by evaluation, not by spelling.** A width or a
rate may be written through a macro, a ``local`` or an equation, so the reader
samples the law the file states over d and asks whether rietx's law
reproduces it exactly — α(d) = α₀ + α₁/d on the early side, β(d) = β₀ + β₁/d⁴
on the late side, and a TCH pseudo-Voigt whose σ²(d) = σ₀ + σ₁d² + σ₂d⁴ and
γ(d) = γ₀ + γ₁d + γ₂d² give the file's FWHM and η. It is exact or it is
refused by name: nothing is fitted, so nothing is approximated.

**What is refused, and why each cannot be carried**, all by name
(:attr:`TopasTOFBank.refused`):

* a second exponential on one side, or a side with none — rietx's peak is
  one back-to-back pair, and a one-sided shape is a different function, not a
  nearby one;
* a **weighted** peak stack (``scale_top_peak`` or ``set_top_peak_area`` on a
  member) — a back-to-back pair with a step at the junction, a different kind;
  the **un-weighted** stack ``push_peak`` / one exponential /
  ``bring_2nd_peak_to_top`` / the other / ``add_pop_1st_2nd_peak`` (the
  beamline ``GSAS_btb`` form) *is* the back-to-back pulse and is read as one
  (measured below);
* a ``user_defined_convolution``, a ``hat``, a moderator term in a user macro,
  and every other convolution keyword — no rietx counterpart;
* a ``scale_pks`` other than ``D_spacing^4`` (a refined power, an absorption
  exponential, a channel-width ratio) and its absence — rietx's intensity is
  d⁴·sin θ_bank and the other factors it applies are computed, never refined;
* a width or rate law that rietx's law does not reproduce; ``peak_type``
  other than ``pv``; ``more_accurate_Voigt`` (TOPAS then convolves an exact
  Voigt, rietx's is TCH's);
* magnetic sites, crystallite-size macros, and anything a user macro *with
  arguments* states — the reader does not substitute arguments.

**The bank angle is not in the file.** TOPAS's intensity carries no sin θ_bank
(measured above), so the angle cannot be read off the ``.inp`` and is the
caller's to give (:func:`to_tof_refinement`'s ``two_theta_bank_deg``). The
writer records it in a comment for a person; the reader does not parse
comments.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace

import numpy as np

# The TCH coefficients rietx's pseudo-Voigt uses (Thompson, Cox & Hastings,
# 1987, J. Appl. Cryst. 20, 79, eqs. 4-5), imported rather than restated so a
# `.inp` carries exactly the Γ and η the model computes.
from ...model.forward_tof import TOF_WINDOW_AREA_TOL
from ...model.profiles.pseudovoigt import _TCH_ETA, _TCH_GAMMA, tch_gamma_eta
from ...schemas.common import Parameter
from . import topas as _topas
from .topas import TopasInpError

#: −ln(0.001): TOPAS's exponentials are parameterised by where they reach 10⁻³.
LN1000 = math.log(1000.0)
#: b² in barn per b² in fm² — the unit factor between the two codes' |F|².
BARN_PER_FM2 = 0.01
#: Where a law is sampled to decide whether rietx's reproduces it (Å).  It is
#: judged on out to the ``start_X`` and ``finish_X`` the file states as well
#: (:func:`_departs`; :func:`_judged_at` for which d), and here alone on a side
#: where it states none.  Where it states one this reader cannot read, a law
#: that can leave rietx's out there is refused (:func:`_unjudged`).
_D_SAMPLE_RANGE = (0.25, 8.0)
#: How many d the law is sampled at.  A sum of n distinct real powers of d that
#: vanishes at n distinct positive d vanishes everywhere (Descartes' rule of
#: signs for generalised polynomials: it has at most n − 1 positive roots), so
#: agreement at 17 points is identity for any pair of power-law laws with 17
#: distinct powers between them, and the bases here have at most four.
_D_SAMPLE_COUNT = 17
_D_SAMPLES = np.geomspace(*_D_SAMPLE_RANGE, _D_SAMPLE_COUNT)
#: How closely rietx's law must reproduce the file's, relative. Evaluation is
#: double precision end to end, so this is rounding, not tolerance.
_EXACT = 1e-9


# ----------------------------------------------------------------- equations

class _Eq:
    """A TOPAS equation as TOPAS evaluates it (measured, module docstring).

    Numbers, names, ``+ - * / ^``, juxtaposition, parentheses and the
    functions ``Ln Exp Sqrt Sin Cos Tan ArcTan Abs``; ``Pi``. A name resolves
    through ``names`` (a value, or the text of an equation that is itself
    evaluated), and ``D_spacing`` through ``d``. Anything else — an unknown
    name, ``If``, ``Get``, a reserved parameter other than ``D_spacing`` — is
    :class:`_Unreadable`, so a caller refuses rather than guesses.
    """

    _TOKEN = re.compile(r"\s*(?:(?P<num>\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)"
                        r"|(?P<name>[A-Za-z_]\w*)|(?P<op>[-+*/^(),]))")
    _FUNCS = {"Ln": math.log, "Exp": math.exp, "Sqrt": math.sqrt,
              "Sin": math.sin, "Cos": math.cos, "Tan": math.tan,
              "ArcTan": math.atan, "Abs": abs}
    _CONSTS = {"Pi": math.pi}

    def __init__(self, text: str, names: dict, depth: int = 0):
        self.toks, pos = [], 0
        names = _seen_by(text, names)
        text = text.strip().rstrip(";")
        while pos < len(text):
            m = self._TOKEN.match(text, pos)
            if not m or m.end() == pos:
                raise _Unreadable(f"`{text}` holds {text[pos:pos + 12]!r}")
            pos = m.end()
            if m["num"] is not None:
                self.toks.append(("num", float(m["num"])))
            elif m["name"] is not None:
                self.toks.append(("name", m["name"]))
            elif m["op"]:
                self.toks.append(("op", m["op"]))
        self.text, self.names, self.depth = text, names, depth

    def __call__(self, d: float) -> float:
        self.i, self.d = 0, d
        v = self._sum()
        if self.i != len(self.toks):
            raise _Unreadable(f"`{self.text}` does not parse as one equation")
        return v

    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def _sum(self):
        v = self._product()
        while self._peek() in (("op", "+"), ("op", "-")):
            op = self.toks[self.i][1]
            self.i += 1
            w = self._product()
            v = v + w if op == "+" else v - w
        return v

    def _product(self):
        v = self._unary()
        while True:
            kind, val = self._peek()
            if (kind, val) in (("op", "*"), ("op", "/")):
                self.i += 1
                w = self._unary()
                v = v * w if val == "*" else v / w
            elif kind in ("num", "name") or (kind, val) == ("op", "("):
                v = v * self._unary()           # juxtaposition: `a b` is a*b
            else:
                return v

    def _unary(self):
        if self._peek() == ("op", "-"):
            self.i += 1
            return -self._unary()
        if self._peek() == ("op", "+"):
            self.i += 1
            return self._unary()
        return self._power()

    def _power(self):
        base = self._atom()
        if self._peek() == ("op", "^"):
            self.i += 1
            v = base ** self._unary()           # right-associative, above unary −
            if isinstance(v, complex):
                raise _Unreadable(f"`{self.text}` has no real value")
            return v
        return base

    def _atom(self):
        kind, val = self._peek()
        self.i += 1
        if kind == "num":
            return val
        if kind == "op" and val == "(":
            v = self._sum()
            if self._peek() != ("op", ")"):
                raise _Unreadable(f"`{self.text}` has an unclosed parenthesis")
            self.i += 1
            return v
        if kind == "name":
            if val == "D_spacing":
                return self.d
            if val in self._FUNCS and self._peek() == ("op", "("):
                self.i += 1
                v = self._sum()
                if self._peek() != ("op", ")"):
                    raise _Unreadable(f"`{self.text}`: {val}( is not closed")
                self.i += 1
                return self._FUNCS[val](v)
            if val in self._CONSTS:
                return self._CONSTS[val]
            if val in self.names:
                got = self.names[val]
                if isinstance(got, str):
                    if self.depth > 20:
                        raise _Unreadable(f"`{val}` is defined in terms of itself")
                    return _Eq(got, self.names, self.depth + 1)(self.d)
                if got is None:
                    raise _Unreadable(f"`{val}` has no value this reader can read")
                if isinstance(got, _Unsettled):
                    raise _Unreadable(f"`{val}` {got.why}")
                return float(got)
            raise _Unreadable(f"`{val}` is not a name this reader can resolve")
        raise _Unreadable(f"`{self.text}` ends early")


def _seen_by(equation: str, names):
    """What ``equation``'s own names resolve through: the scope that states it
    (:class:`_Text`), or ``names`` for one that carries none."""
    return getattr(equation, "names", names)


def _reads_d(toks, names, seen: frozenset = frozenset()) -> bool:
    """Whether ``toks`` reach ``D_spacing``, themselves or through a name."""
    for kind, val in toks:
        if kind != "name":
            continue
        if val == "D_spacing":
            return True
        got, at = names.get(val), (id(names), val)
        if at not in seen and isinstance(got, str):
            if _reads_d(_Eq(got, names).toks, _seen_by(got, names), seen | {at}):
                return True
    return False


#: The reserved names a peak keyword's equation may hold that have a value per
#: reflection (reference v6, Table 2-3).  :class:`_Eq` evaluates the first alone.
_PER_REFLECTION = frozenset(("D_spacing", "H", "K", "L", "M", "Th", "Xo"))


#: The number TOPAS printed after an equation.  A bare ``0`` is none: it asks
#: TOPAS to write the value there (reference v6, § 2.5), which it does with
#: decimals.
_PRINT = rf"\s*:\s*(?!0(?![\d.`_eE]))(?P<printed>{_topas._NUM})"

#: An equation, whose functions' arguments declare nothing (``Max(w, 3)``).
_EQUATION = re.compile(r"(?<![=<>!])=(?!=)[^;{}]*;")

#: ``prm`` or ``local`` with the equation or the number it states.
_STATED = re.compile(
    r"\b(?P<kw>prm|local)\s*[!@]?\s*(?P<name>[A-Za-z_]\w*)"
    rf"(?:\s*[!@]?\s*=(?P<eq>[^;]*);(?:{_PRINT})?"
    rf"|(?=[\s!@])\s*[!@]?\s*(?P<num>{_topas._NUM}))")


@dataclass(frozen=True)
class _Unsettled:
    """What a name resolves to where the file does not settle which of its
    statements ``said`` is read: ``why``, as words for a refusal after the name."""

    why: str
    said: tuple = ()


class _Text(str):
    """An equation, with the ``names`` it sees where it is stated; or a phase's
    text after its dataset's head, which ends at ``cut`` and has ``names``."""

    names: "_Scope"
    cut: int = 0

    @classmethod
    def of(cls, text: str, names: "_Scope", cut: int = 0) -> "_Text":
        out = cls(text)
        out.names, out.cut = names, cut
        return out


def _stated_at(value: str, text: str, at: int) -> str:
    """``value``, stated at ``at`` in ``text``, with the head's names if that is
    where it stands."""
    return _Text.of(value, text.names) if at < getattr(text, "cut", 0) else value


@dataclass(eq=False)
class _Said:
    """One statement of a name: its number, or its equation ``eq`` with the
    ``value`` TOPAS printed after it.  ``kw`` is empty for a name a keyword or
    a macro argument gives (``beq b1 0.5``), which is the file's as a ``prm``."""

    kw: str
    eq: str | None
    value: float | None
    vary: bool | None
    scope: "_Scope"
    words: str
    _key: object = None
    _number: "float | None" = None
    _begun: bool = False
    _done: bool = False

    def key(self):
        """Equal for one statement in two spellings (``3`` and ``3.0``), and
        not for one text over names that differ where the two are written."""
        if self._key is not None:
            return self._key
        at = self.value if self.eq is None else _constant(self.eq, {})
        if at is None:
            self._key = "itself"                    # what a name in a circle reads
            try:
                at = self._words_and_names()
            except RecursionError:
                self._key = None
                raise
        self._key = at
        return at

    def _words_and_names(self) -> tuple:
        toks = list(_Eq._TOKEN.finditer(self.eq))
        over = {t["name"]: self.scope.lookup(t["name"]) for t in toks if t["name"]}
        key = (tuple(float(t["num"]) if t["num"] else t.group().strip() for t in toks),
               tuple(sorted((n, str(got.key() if isinstance(got, _Said) else got.why))
                            for n, got in over.items() if got is not None)))
        known = self.scope.file.known               # by number, or a chain's key doubles
        return "equation", known.setdefault(key, len(known))

    def number(self) -> float | None:
        """The one number this is, or ``None``: TOPAS's print, else its equation
        evaluated once, the names it reads first, so a long chain is no deep
        recursion."""
        left = [] if self._begun else [self]
        while left:
            one = left[-1]
            if one._begun:                          # the names it reads are done
                left.pop()
                if not one._done and not one.scope.varies(one.eq):
                    one._number = _constant(one.eq, one.scope)
                    if one._number is None:         # `Get(k)`, as the symbol table does
                        one._number = _constant(_topas._GET.sub(r"\g<name>", one.eq), one.scope)
                one._done = True
                continue
            one._begun = True
            if one.eq is None or one.value is not None and not one.scope.varies(one.eq):
                one._number, one._done = one.value, True
                continue
            over = (one.scope.lookup(m["name"]) for m in _Eq._TOKEN.finditer(one.eq)
                    if m["name"])
            left += [x for x in {id(x): x for x in over}.values()
                     if isinstance(x, _Said) and not x._begun]
        return self._number


def _ways(said: list) -> list:
    """The statements among ``said`` that differ: in their words, in what those
    come to where each is written, or in what TOPAS printed after them."""
    ways = list({x.key(): x for x in said}.values())
    for printed in (True, False):
        if len(ways) == 1 < len(said):
            of = [x for x in said if x.eq is not None and (x.value is not None) == printed]
            told = {x.number(): x for x in reversed(of) if x.number() is not None}
            ways = list(told.values())[::-1] or ways
            if printed and told and len(ways) == 1:
                break                               # TOPAS's number, for them all
    return ways


class _Scope:
    """The names an equation sees where it is written: the file, a dataset in
    it or a phase in that.  A ``local`` is seen in its scope and inside it, the
    innermost first; every other name is the file's, over the names seen where
    it is stated (reference v6, § 2.4).  It is the ``names`` of :class:`_Eq`.

    An equation that varies by reflection (:data:`_PER_REFLECTION`) stands for
    itself: the number TOPAS printed after it (``;: 4.5``) is that of one peak.
    Any other has its print, or is evaluated.  ``may`` is what a loop states
    that may reach this scope (:func:`_reaching`), and ``aside`` marks what
    follows a ``fit_obj``, whose ``prm`` is its own: elsewhere it counts where
    no other statement does."""

    def __init__(self, text: str = "", parent: "_Scope | None" = None,
                 may: dict | None = None, aside: bool = False):
        self.parent, self.aside = parent, aside
        self.file = parent.file if parent else self
        self.dataset = self if parent in (None, self.file) else parent.dataset
        self.shared: dict[str, list] = {}           # the file's alone, as `known`
        self.known: dict = {}
        self.found: dict = {}
        self.table: dict | None = None
        self.local, shared = self._read(text)
        for name, said in shared.items():
            self.file.shared.setdefault(name, []).extend(said)
        self.may: dict[str, list] = {}
        for where, body in (may or {}).items():
            for stated in self._read(body):
                for name, said in stated.items():
                    if said[0].kw == "prm" and where.startswith("the loop"):
                        self.file.shared.setdefault(name, []).extend(said)
                    elif said[0].kw:                # a `prm` is the file's anyway
                        self.may.setdefault(name, []).extend((where, one) for one in said)

    def _read(self, text: str) -> tuple[dict, dict]:
        local, shared = {}, {}
        for m in _STATED.finditer(text):
            name, eq = m["name"], m["eq"]
            read = _topas._read_tail(text[m.end("kw"):], {})
            number = m["num"] if eq is None else m["printed"]
            words = (f"{name} {number}" if eq is None else f"{name} = {' '.join(eq.split())};"
                     + (f": {number}" if number else ""))
            (local if m["kw"] == "local" else shared).setdefault(name, []).append(_Said(
                m["kw"], eq, number and float(number),
                read.vary if read else None, self, words))
        bare = _EQUATION.sub(lambda m: m.group().replace("(", "[").replace(",", "|"), text)
        for reads in _topas._declarations(bare):
            for name, read in reads.items():
                if name in local or name in shared:
                    continue
                eq, value, words = None, read.value, f"{name} {read.value}"
                if read.expr is not None:
                    m = re.search(rf"\b{name}\s*[!@]?\s*=\s*(?P<eq>{re.escape(read.expr)})"
                                  rf"\s*;(?:{_PRINT})?", bare)
                    eq = text[m.start("eq"):m.end("eq")]
                    value = m["printed"] and float(m["printed"])
                    words = f"{name} = {eq};"
                shared[name] = [_Said("", eq, value, read.vary, self, words)]
        return local, shared

    def spanning(self, inner: list) -> "_Scope":
        """This scope with the ``local`` names of those inside it, for what a
        dataset states once wherever it is written (``start_X``): a name they
        and this one state in two ways is not settled."""
        whole = _Scope(parent=self.parent)
        whole.dataset = self
        whole.may = {n: [x for s in (self, *inner) for x in s.may.get(n, ())]
                     for s in (self, *inner) for n in s.may}
        for n in {n for s in inner for n in s.local} | self.local.keys():
            at = self.lookup(n)
            whole.local[n] = [*(at.said if isinstance(at, _Unsettled) else [at] if at else []),
                              *(x for s in inner for x in s.local.get(n, ()))]
        return whole

    def _shared(self, name: str) -> list:
        """The statements of a name of the file's.  A ``prm`` is one parameter,
        stated in two ways an error (§ 2.6), so all of its count, and what a
        keyword or a macro argument of this dataset gives beside another's; else
        the dataset's of those, or the first of the file's."""
        said = self.file.shared.get(name, [])
        if self.aside and any(x.scope is self for x in said):
            return [x for x in said if x.scope is self]
        said = [x for x in said if not (x.kw and x.scope.aside)] or said
        own = [x for x in said if x.scope.dataset is self.dataset]
        stated = [x for x in said if x.kw]
        if not any(x.kw for x in own):              # the first seen from here
            own = [x for x in own if x.scope in (self.dataset, self)][:1] or own
        return ([] if any(x.kw for x in own) else own) + stated or said[:1]

    def lookup(self, name: str) -> "_Said | _Unsettled | None":
        if name not in self.found:
            try:
                self.found[name] = self._lookup(name)
            except RecursionError:
                self.found[name] = _Unsettled("is stated more than once, over more "
                                              "names than this reader follows")
        return self.found[name]

    def _lookup(self, name: str) -> "_Said | _Unsettled | None":
        scope, loops, said = self, [], None
        while scope is not None and said is None:
            loops += scope.may.get(name, [])
            said, scope = scope.local.get(name), scope.parent
        said = self._shared(name) if said is None else said
        ways = _ways(said) if len(said) > 1 else said
        if len(ways) > 1:
            return _Unsettled(
                f"is stated as {' and as '.join(f'`{x.words}`' for x in ways)}, "
                f"and this reader does not settle which one an equation reads. Give "
                f"each statement its own name", tuple(said))
        for where, one in loops:
            if len(_ways([*ways, one])) > 1 or not ways:
                return _Unsettled(f"is stated in {where}", (*said, one))
        return ways[0] if ways else None

    def varies(self, equation: str) -> bool:
        """Whether ``equation``, written here, has a value per reflection.  Read
        from its words, so one :class:`_Eq` cannot evaluate counts too."""
        seen, left = set(), [(self, equation)]
        while left:
            scope, text = left.pop()
            for m in _Eq._TOKEN.finditer(text):                 # `3D_spacing` too
                name, at = m["name"], (id(scope), m["name"])
                if name in _PER_REFLECTION:
                    return True
                if not name or at in seen:
                    continue
                seen.add(at)
                got = scope.lookup(name)
                said = got.said if isinstance(got, _Unsettled) else [got] if got else []
                left += [(one.scope, one.eq) for one in said if one.eq is not None]
        return False

    def __contains__(self, name: str) -> bool:
        return self.lookup(name) is not None

    def __getitem__(self, name: str) -> "float | _Text | _Unsettled | None":
        got = self.lookup(name)
        if not isinstance(got, _Said):
            return got
        number = got.number()
        return number if number is not None or got.eq is None else _Text.of(got.eq, got.scope)

    get = __getitem__

    def reads(self) -> dict:
        """The symbol table seen here, a name that is no one number without a
        value."""
        if self.table is None:
            self.table, scope, seen = {}, self, set(self.file.shared)
            while scope is not None:
                seen, scope = seen | scope.local.keys(), scope.parent
            for name in seen:
                if isinstance(got := self.lookup(name), _Said):
                    self.table[name] = _topas._Read(got.number(), got.vary, name, expr=got.eq)
        return self.table

    def symbols(self) -> dict:
        return {n: r.value for n, r in self.reads().items() if r.value is not None}


def _constant(expr: str, names) -> float | None:
    """``expr`` as the one number it is, or ``None`` where it does not evaluate
    or varies with d."""
    try:
        law = _Eq(expr, names)
        at = float(law(1.0))
        return at if math.isfinite(at) and law(2.0) == at else None
    except (ValueError, ZeroDivisionError, OverflowError, TypeError,
            RecursionError):
        return None


def _bends(law, seen: frozenset = frozenset()) -> bool:
    """Whether ``law`` is an equation that takes a function of ``D_spacing``
    no power of it makes (``Exp``, ``Ln``, a trigonometric one, ``Abs``) or
    raises something to it, itself or through a name.  Agreement with rietx's
    law on one range says nothing of another for such a law.  A macro's, a
    number and rietx's own form are not one; nor is a root, which is read as
    the power it is (so ``Sqrt((10 - D_spacing)^2)`` is not seen as ``Abs``).
    Asked below the fitted range (:func:`_judged_at`), and where an end of the
    bank does not read (:func:`_unjudged`)."""
    if not isinstance(law, _Eq):
        return False
    toks, names = law.toks, law.names
    for i, (kind, val) in enumerate(toks):
        got, at = names.get(val) if kind == "name" else None, (id(names), val)
        if at not in seen and isinstance(got, str):
            if _bends(_Eq(got, names), seen | {at}):
                return True
        if (kind, val) == ("op", "^") or (
                kind == "name" and val in _Eq._FUNCS and val != "Sqrt"
                and toks[i + 1:i + 2] == [("op", "(")]):
            # the argument or exponent: signs, a name, a balanced parenthesis
            j, depth = i + 1, 0
            while j < len(toks):
                depth += {("op", "("): 1, ("op", ")"): -1}.get(toks[j], 0)
                j += 1
                if depth == 0 and toks[j - 1] not in (("op", "-"), ("op", "+")) and (
                        toks[j - 1][1] not in _Eq._FUNCS):
                    break
            if _reads_d(toks[i + 1:j], names):
                return True
    return False


class _Unreadable(ValueError):
    """An equation this module will not evaluate; the caller names it."""


def _law(text: str, names: dict):
    """``text`` as a function of d, or ``None`` with the reason."""
    try:
        f = _Eq(text, names)
        f(1.0)
        return f, None
    except (_Unreadable, ZeroDivisionError, OverflowError, ValueError) as exc:
        return None, str(exc)


def _sampled(law) -> np.ndarray:
    """``law`` on the fitted range, or :class:`_Unreadable` where it has no
    real value at one of its d."""
    try:
        with np.errstate(all="ignore"):
            out = np.array([law(d) for d in _D_SAMPLES])
        if not np.all(np.isfinite(out)):
            raise ValueError("not a finite number")
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        raise _Unreadable(f"no value over d = {_D_SAMPLE_RANGE[0]:g} to "
                          f"{_D_SAMPLE_RANGE[1]:g} Å: {exc}") from exc
    return out


def _exact_fit(values: np.ndarray, basis: list) -> np.ndarray | None:
    """Coefficients of ``values`` on ``basis`` (functions of d), or ``None``
    where the basis does not reproduce them to :data:`_EXACT`."""
    a = np.column_stack([b(_D_SAMPLES) for b in basis])
    coef, *_ = np.linalg.lstsq(a, values, rcond=None)
    scale = max(np.max(np.abs(values)), 1e-300)
    if np.max(np.abs(a @ coef - values)) > _EXACT * scale:
        return None
    coef[np.abs(coef) < 1e-14 * scale] = 0.0
    return coef


def _tch_inverse(fwhm: float, eta: float) -> tuple[float, float]:
    """The (Γ_G, Γ_L) whose TCH blend is (Γ, η) — the inverse of
    :func:`~rietx.model.profiles.pseudovoigt.tch_gamma_eta`."""
    if eta <= 0.0:
        return fwhm, 0.0
    e1, e2, e3 = _TCH_ETA
    lo, hi = 0.0, 1.0
    for _ in range(200):                        # η(q) is increasing on [0, 1]
        q = 0.5 * (lo + hi)
        if e1 * q + e2 * q * q + e3 * q ** 3 < eta:
            lo = q
        else:
            hi = q
    gl = 0.5 * (lo + hi) * fwhm
    c1, c2, c3, c4 = _TCH_GAMMA

    def gamma5(gg):
        return (gg ** 5 + c1 * gg ** 4 * gl + c2 * gg ** 3 * gl ** 2
                + c3 * gg ** 2 * gl ** 3 + c4 * gg * gl ** 4 + gl ** 5)
    lo, hi = 0.0, fwhm
    for _ in range(200):                        # Γ⁵ is increasing in Γ_G
        mid = 0.5 * (lo + hi)
        if gamma5(mid) < fwhm ** 5:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi), gl


# ---------------------------------------------------------- the bank, as read

@dataclass
class TopasTOFBank:
    """What one time-of-flight dataset states, read toward a rietx bank.

    ``calibration`` holds ``tzero``/``difc``/``difa``/``difb`` and
    ``profile`` the :class:`~rietx.schemas.instrument.ProfileTOF` fields,
    each a :class:`~rietx.schemas.Parameter` carrying the file's refine flag
    where it stated one. ``sources`` says which construct each came from.
    ``refused`` is ``(construct, why)`` for everything rietx cannot carry —
    empty means the bank reads whole.
    """

    dataset: int | None
    constructs: tuple = ()
    calibration: dict = field(default_factory=dict)
    profile: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    lorentz_d4: bool = False
    background: list = field(default_factory=list)
    start_x: float | None = None
    finish_x: float | None = None
    #: ``(start_X, finish_X)`` as :func:`_stated_range` gives them, where the
    #: two above are ``None`` alike for an end not stated and one not read.
    ends: tuple = (None, None)
    #: What the file states for an end that is not read, by its keyword, as
    #: words for a refusal (:func:`_unjudged`).
    unread: dict = field(default_factory=dict)
    tof_lam: float | None = None
    #: ``extra_X_left``/``extra_X_right`` where the file states them — how far
    #: outside the range TOPAS generates reflections (default 0.5).
    extra_x: tuple | None = None
    refused: list = field(default_factory=list)
    #: Which file names behind each derived group the file **refines** (``@``):
    #: ``{"widths" | "exponentials" | "calibration": [name, ...]}``.  A
    #: coefficient derived from them has no one declaration whose flag it is.
    flagged: dict = field(default_factory=dict)
    #: ``(rietx path, the refined names it is derived from)`` for every
    #: coefficient the file refines and the bank carries held, so the build
    #: names each (:func:`to_tof_refinement`, ``TOPAS_TOF_FLAG_HELD``) rather
    #: than dropping the flag without a word (io/CLAUDE.md, #1548 review
    #: item 5).
    held: list = field(default_factory=list)

    def refuse(self, construct: str, why: str) -> None:
        if (construct, why) not in self.refused:
            self.refused.append((construct, why))

    def flag(self, group: str, names) -> None:
        for name in names:
            if name and name not in self.flagged.setdefault(group, []):
                self.flagged[group].append(name)


def _refined_in(expr: str | None, names) -> list[str]:
    """The names ``expr`` reads that the file declares refined (``@``)."""
    if not expr:
        return []
    reads = _seen_by(expr, names).reads()
    return [n for n in dict.fromkeys(re.findall(r"[A-Za-z_]\w*", expr))
            if (r := reads.get(n)) is not None and r.vary]


def _keyword_flagged(text: str, keyword: str) -> bool:
    """Whether ``keyword`` carries the refine flag itself (``pv_fwhm @ 0.1``)."""
    return re.search(rf"\b{keyword}\s*@", text) is not None


#: Convolutions rietx's TOF peak has no counterpart for: the reference's
#: ``Tcomm_1`` convolution list.  The peak-stack keywords are not here: the
#: un-weighted stack is the back-to-back pulse (:func:`_read_stack`), and a
#: weighted one is refused there by name.
_UNCARRIED_SHAPE = ("user_defined_convolution", "hat", "num_hats",
                    "stacked_hats_conv", "one_on_x_conv", "circles_conv",
                    "ft_conv", "axial_conv", "lpsd_th2_angular_range_degrees",
                    "gauss_fwhm", "lor_fwhm", "modify_peak", "more_accurate_Voigt",
                    "numerical_lor_gauss_conv", "th2_offset", "capillary_diameter_mm")
_UNCARRIED_MACROS = ("TOF_CS_L", "TOF_CS_G")
_UNCARRIED_MODEL = ("mlx", "mly", "mlz", "mag_space_group", "pdf_data",
                    "rigid", "spherical_harmonics_hkl")


#: The peak-stack keywords (reference § 6.3).  The first three build the
#: un-weighted stack this reader accepts; the last two weight one member.
_STACK_WORDS = ("push_peak", "bring_2nd_peak_to_top", "add_pop_1st_2nd_peak",
                "scale_top_peak", "set_top_peak_area")
_STACK_TOKEN = re.compile(r"\b(push_peak|bring_2nd_peak_to_top|add_pop_1st_2nd_peak"
                          r"|scale_top_peak|set_top_peak_area|exp_conv_const"
                          r"|TOF_Exponential|TOF_PV|pv_fwhm|pv_lor)\b")


def _read_stack(bank, text) -> None:
    """Accept the un-weighted two-exponential peak stack, refuse every other.

    The one form read: ``push_peak``, one exponential, ``bring_2nd_peak_to_top``,
    one exponential, ``add_pop_1st_2nd_peak`` — each exponential on its own
    stack member, nothing else inside the stack.  Its two exponentials are then
    read by side exactly as the series form's are, so one must be early and one
    late.  Measured against TOPAS v6 (``tests/data/tof/topas_stack/``): that
    stack equals the back-to-back pulse to TOPAS's 1e-3 truncation, and equals
    the same two exponentials in series; with ``scale_top_peak 3`` on a member
    it is a weighted pair, which rietx's peak is not.
    """
    if not re.search(r"\b(?:" + "|".join(_STACK_WORDS) + r")\b", text):
        return
    for kw in ("scale_top_peak", "set_top_peak_area"):
        if re.search(rf"\b{kw}\b", text):
            bank.refuse(kw, "a weighted peak stack is a back-to-back pair with "
                        "a step at the junction, a different kind from "
                        "rietx's one pair")
            return
    seq = [m[1] for m in _STACK_TOKEN.finditer(text)]
    try:
        i = seq.index("push_peak")
    except ValueError:
        bank.refuse("peak stack", "a stack operation with no push_peak")
        return
    inner = seq[i:i + 5]
    is_exp = ("exp_conv_const", "TOF_Exponential")
    if (seq.count("push_peak") != 1 or len(inner) != 5
            or inner[2] != "bring_2nd_peak_to_top"
            or inner[4] != "add_pop_1st_2nd_peak"
            or inner[1] not in is_exp or inner[3] not in is_exp
            or seq.count("bring_2nd_peak_to_top") != 1
            or seq.count("add_pop_1st_2nd_peak") != 1):
        bank.refuse("peak stack", "only push_peak / one exponential / "
                    "bring_2nd_peak_to_top / one exponential / "
                    "add_pop_1st_2nd_peak is the back-to-back pulse; this "
                    "stack is another shape")
        return
    bank.sources["peak stack"] = "push_peak/bring_2nd_peak_to_top/add_pop_1st_2nd_peak"


def _macro_calls(text: str, name: str) -> list[list[str]]:
    """The argument lists of every ``name(...)`` call in ``text``, split at
    top-level commas."""
    out = []
    for m in re.finditer(rf"\b{name}\s*\(", text):
        depth, i, args, cur = 1, m.end(), [], []
        while i < len(text) and depth:
            ch = text[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if not depth:
                    break
            if ch == "," and depth == 1:
                args.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
            i += 1
        args.append("".join(cur).strip())
        out.append([_stated_at(a, text, m.start()) for a in args])
    return out


def _pair(c: str, v: str, names) -> "_topas._Read | None":
    """A TOPAS ``(c, v)`` macro argument pair — a parameter's name or flag,
    then its value — read through the reader's one value grammar.  An equation
    that varies by reflection has no value here, whatever is printed after it."""
    names = _seen_by(v, names)
    read = _topas._read_tail(f"{c} {v}", names.symbols())
    eq = re.search(r"=([^;]*);", f"{c} {v}")
    if read and eq and names.varies(eq[1]):
        return replace(read, value=None)
    if read and eq and not read.value and not re.search(rf";{_PRINT}", v):
        return replace(read, value=_constant(eq[1], names))
    return read


def _param(read, unit: str | None = None) -> Parameter:
    # the file's flag is parsed and not carried until a setting can record
    # that it came from a file (WP-2341 B2): left to the plan
    return Parameter(value=float(read.value), unit=unit)


def _keyword_values(text: str, keyword: str) -> list[str]:
    """Every value ``keyword`` states in ``text``: an equation's text, or the
    value token(s) after it."""
    out = []
    for m in re.finditer(rf"\b{keyword}\b", text):
        tail = text[m.end():]
        if (eq := re.match(r"\s*(?:[@!]\s*)?(?:[A-Za-z_]\w*\s*)?=([^;]*);", tail)):
            out.append(_stated_at(eq.group(1), text, m.start()))
        elif (val := re.match(r"\s*(?:[@!]\s*)?(?:[A-Za-z_]\w*\s+)?"
                              r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", tail)):
            out.append(val.group(1))
        else:
            out.append(None)
    return out


def _stated_ends(text: str, keyword: str, names: dict) -> list[tuple]:
    """Every flight time ``keyword`` (``start_X``, ``extra_X_left`` and their
    pairs) states in ``text``, with the text that states it: a number, an
    equation that is one, or the number TOPAS printed after an equation that
    does not evaluate (``= Xm;: 1000``); NaN for one that does not read.

    The equation comes first, unlike :func:`~.topas._read_tail`: no fit moves
    an end, so a printed one that differs is from before an edit.  A printed 0
    is none: it asks TOPAS to write the value (reference v6, § 2.5)."""
    number = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
    out = []
    for m in re.finditer(rf"\b{keyword}\b", text):
        if re.search(r"\bGet\s*\(\s*$", text[:m.start()]):
            continue                                    # read there, not stated
        tail = text[m.end():]
        stated = re.match(
            r"\s*(?:[@!]\s*)?(?:(?!start_X|finish_X|extra_X)[A-Za-z_]\w*\s*)?"
            rf"(?:=(?P<eq>[^;]*);(?:\s*:\s*(?P<printed>{number}))?"
            rf"|(?<=\s)(?P<num>{number}))", tail)
        at = math.nan
        if stated is not None:
            at = (float(stated["num"]) if stated["num"]
                  else _constant(stated["eq"], names))
            if at is None:
                at = float(stated["printed"] or 0) or math.nan
        words = (stated or re.match(r"\s*(?:[@!]\w*\s*)?(?:(?!start_X|finish_X|extra_X)"
                                    r"[^\s{}]+)?", tail)).group()
        out.append((at, f"`{' '.join((keyword + words).split())}`"))
    return out


def _invoked(text: str, bodies: dict) -> list[str]:
    """The user macros ``text`` invokes, and those their bodies do."""
    out: list[str] = []
    texts = [text]
    while texts:
        t = texts.pop()
        for name, (body, _) in bodies.items():
            if name not in out and re.search(rf"\b{re.escape(name)}\b", t):
                out.append(name)
                texts.append(body)
    return out


def _settled(bodies: dict, unsettled: set) -> dict:
    """The macros whose text is what the file runs: no argument to substitute,
    no conditional inside and one definition."""
    return {n: b for n, b in bodies.items() if n not in unsettled and not b[1]}


def _loops(text: str, kind: str = "xdds") -> list[tuple]:
    """Each ``for xdds`` (or ``for strs``) loop of ``text``: its head's match,
    its body, and where the whole of it starts and ends."""
    out = []
    for m in _topas._FOR_HEAD.finditer(text):
        if m["kind"] == kind:
            body = _topas._brace_body(text, m.end() - 1)
            out.append((m, body, m.start(), m.end() + len(body) + 1))
    return out


def _without_loops(text: str, kind: str = "xdds") -> str:
    """``text`` less its ``for xdds`` loops, which state nothing of the dataset
    they are written in as such (:func:`_reaching`)."""
    for _, _, start, end in reversed(_loops(text, kind)):
        text = text[:start] + "\n" + text[end:]
    return text


def _plain_bodies(bodies: dict) -> dict:
    """The macros' bodies as what they state where they are called: a word in a
    string states nothing, and a loop's text belongs to the datasets it reaches,
    not to where it is written."""
    return {n: (_without_loops(_unquoted(body)), args)
            for n, (body, args) in bodies.items()}


#: What opens a dataset, wherever it stands.  The reader sees one only at the
#: start of a line and outside a macro, and never ``yobs_eqn`` or ``Create_XDDs``.
_OPENER = re.compile(
    r"\b(?:xdd|xdd_scr|xdd_sum)\b|\byobs_eqn\b|\b(?:"
    + "|".join((*_topas._DATA_FILE_MACROS, "Create_XDDs")) + r")\s*\(")


def _reaching(quoted: str, starts: list, k: int, bodies: dict,
              unsettled: set) -> tuple[str, dict]:
    """What the ``for xdds`` loops of a file state for its dataset ``k``, the
    datasets opening at ``starts`` in ``quoted``: the bodies of those that
    reach it, and ``{where: body}`` of those that may.

    A loop reaches the datasets opened above it, or the ``N to M``-th of the
    file's (:func:`~.topas.expand_for_loops`, measured), and one in a macro
    stands where the macro is called.  So one may reach any dataset above it
    where its range does not read, where it counts datasets and this reader
    does not see them all (:data:`_OPENER`), or where its
    macro is not settled (:func:`_settled`)."""
    bodies = {n: (_unquoted(body), args) for n, (body, args) in bodies.items()}
    called = [bodies[n][0] for n in _invoked(quoted, bodies)]
    uncounted = (len(_OPENER.findall(quoted)) != len(starts)
                 or any(_OPENER.search(body) for body in called))
    below = quoted[starts[k]:]
    plain = _invoked(below, _settled(bodies, unsettled))
    loops = [(*loop[:2], True) for loop in _loops(below)]
    for name in _invoked(below, bodies):
        loops += [(*loop[:2], name in plain) for loop in _loops(bodies[name][0])]
    reach, may = [], {}
    for m, body, settled in loops:
        if not settled or m["rest"].strip() or (m["lo"] and uncounted):
            head = " ".join(m.group().rstrip("{").split())
            where = f"the loop `{head}`, and this reader cannot tell which datasets it reaches"
            may[where] = "\n".join([may.get(where, ""), body])
        elif m["lo"] is None or int(m["lo"]) <= k + 1 <= int(m["hi"]):
            reach.append(body)
    return "\n".join(reach), may


def _stated_range(span: str, loops: tuple, bodies: dict, unsettled: set,
                  dataset, inside: list, keywords=("start_X", "finish_X")) -> tuple:
    """``keywords`` of a dataset, as ``(ends, unread)``.  ``ends`` holds a
    flight time each, ``None`` for an end the file does not state, and NaN for
    one that is stated and not known here.  That is one this reader cannot
    evaluate, one stated twice and differently, and one a macro states behind a
    conditional, through an argument or in one of two definitions, or a
    ``for xdds`` loop states for datasets that do not read (``loops``, from
    :func:`_reaching`).  ``unread`` says for each of those what the file
    states.  An end reads the names of the ``dataset`` or the block (one of
    ``inside``) it stands in, or its macro is called in, and one a loop states
    those of all."""
    reach, may = loops
    bodies = _plain_bodies(bodies)
    names = dataset.spanning(inside)
    head, _, pieces = _split(_without_loops(span))
    if len(pieces) != len(inside):                  # a loop holds some of them
        inside = [names] * len(pieces)
    places = [(head, dataset), *zip(pieces, inside), (reach, names)]
    span = "\n".join([_without_loops(span), reach])
    # a macro reached only through one of those is no better known than it is
    plain = _invoked(span, _settled(bodies, unsettled))
    settled = {n: bodies[n] for n in plain}
    places = [("\n".join([text, *(bodies[n][0] for n in _invoked(text, settled))]), at)
              for text, at in places]
    unknown = {f"the macro `{n}`, whose text this reader does not settle (an "
               f"argument, a conditional or a second definition)": bodies[n][0]
               for n in _invoked(span, bodies) if n not in plain}
    for where, body in may.items():
        unknown[where] = "\n".join(
            [body, *(bodies[n][0] for n in _invoked(body, bodies))])
    ends, unread = [], {}
    for keyword in keywords:
        stated = [x for text, at in places for x in _stated_ends(text, keyword, at)]
        behind = [where for where, body in unknown.items()
                  if _stated_ends(body, keyword, names)]
        values = [at for at, _ in stated] + [math.nan] * len(behind)
        known = values and all(at == values[0] for at in values)
        ends.append(None if not values else values[0] if known else math.nan)
        if values and not known:
            unread[keyword] = " and ".join(dict.fromkeys(
                [words for _, words in stated] + [f"{keyword} in {w}" for w in behind]))
            if len({at for at in values if not math.isnan(at)}) > 1:
                unread[keyword] += ", which differ"
    return tuple(ends), unread


def _tof(cal: dict):
    """rietx's flight time (µs) of d (Å) for a bank's four calibration terms."""
    t0, c, a, b = (float(cal[k].value) for k in ("tzero", "difc", "difa", "difb"))
    return lambda d: t0 + c * d + a * d * d + b / d


def _d_reached(cal: dict, x: float) -> float:
    """The d (Å) whose reflection sits at flight time ``x``, by bisection where
    the relation rises: between √(DIFB/DIFC), where DIFB > 0 turns it, and
    DIFC/(−2 DIFA), where DIFA < 0 does (each to first order in the other).
    An ``x`` before or after every reflection gives that end of the branch,
    which goes no further out of :data:`_D_SAMPLE_RANGE` than that range is
    wide (0.0078 to 256 Å): a ``start_X`` at t0 is reached by no d at all.

    Not :meth:`~rietx.schemas.instrument.TOFSource.d_from_tof`: its fixed-point
    iteration does not converge at a short d on a bank with a DIFB term.
    """
    tof = _tof(cal)
    difc, difa, difb = (float(cal[k].value) for k in ("difc", "difa", "difb"))
    lo, hi = _D_SAMPLE_RANGE
    low, high = lo * lo / hi, hi * hi / lo
    if difb > 0.0:
        low = min(max(low, math.sqrt(difb / difc)), high)
    if difa < 0.0:
        high = max(min(high, -difc / (2.0 * difa)), low)
    if x <= tof(low) or x >= tof(high):
        return low if x <= tof(low) else high
    for _ in range(100):
        mid = 0.5 * (low + high)
        if tof(mid) < x:
            low = mid
        else:
            high = mid
    return high


def _beyond(bank) -> np.ndarray:
    """The d (Å) outside :data:`_D_SAMPLE_RANGE` of the range the file states,
    ``extra_X`` included (TOPAS makes reflections that far past it), on the
    samples' own spacing or closer; none on a side whose end is not stated, or
    is not known here (:func:`_stated_range`)."""
    lo, hi = _D_SAMPLE_RANGE
    if not (bank.calibration and bank.calibration["difc"].value > 0.0):
        return np.empty(0)                  # refused by name, here or at the build
    left, right = bank.extra_x or (0.5, 0.5)
    first, last = (None if x is None or math.isnan(x) else
                   _d_reached(bank.calibration, x + by)
                   for x, by in zip(bank.ends, (-left, right)))
    first = min(lo, last if last is not None else lo) if first is None else first
    last = max(hi, first) if last is None else max(last, first)
    step = math.log(hi / lo) / (_D_SAMPLE_COUNT - 1)
    d = np.geomspace(first, last, 1 + max(1, math.ceil(math.log(last / first) / step)))
    return d[(d < lo) | (d > hi)]


def _judged_at(bank, law) -> np.ndarray:
    """The d of :func:`_beyond` a rate, a width or a fraction is judged at.  All
    of them where ``law`` bends (:func:`_bends`); where it is made of powers and
    roots, those past the long end alone.  Under the short end a term in 1/d⁴
    and the ratio of two small widths magnify the rounding of the fit past
    :data:`_EXACT`, and would refuse rietx's own law."""
    d = _beyond(bank) if isinstance(law, _Eq) else np.empty(0)
    return d if _bends(law) else d[d > _D_SAMPLE_RANGE[1]]


def _departs(stated, built, reached) -> str | None:
    """Where a law that agrees with rietx's on :data:`_D_SAMPLE_RANGE`
    leaves it on the range the file states, as words for a refusal; ``None``
    where it does not.  ``stated(d)`` is what the file makes of it and
    ``built(d)`` what the bank does, compared as on the fitted range at each d
    ``reached`` (:func:`_beyond`, :func:`_judged_at`).

    The ends are placed with the calibration read there.  That is safe for
    ``pk_xo`` too: if its equation agrees with that calibration at the d found
    for ``x``, then ``x`` is that d's flight time in the file as well.
    """
    with np.errstate(all="ignore"):
        scale = max(abs(stated(d)) for d in _D_SAMPLES)
        for d in reached:
            try:
                here, there = stated(d), built(d)
                # a width neither has (γ far enough below 0) is the same law
                same = (math.isnan(there) if math.isnan(here) else
                        math.isfinite(here) and
                        abs(here - there) <= _EXACT * max(scale, abs(here)))
            except (ValueError, ZeroDivisionError, OverflowError, TypeError):
                same = False
            if not same:
                return (f"agrees with that over d = {_D_SAMPLE_RANGE[0]:g} to "
                        f"{_D_SAMPLE_RANGE[1]:g} Å and departs from it at d = "
                        f"{d:.4g} Å, inside the range the file states")
    return None


def _unjudged(bank, law, form: str) -> str | None:
    """Why ``law`` cannot be judged against rietx's ``form`` where the bank
    reaches, as words for a refusal; ``None`` where it can.  A law that bends
    (:func:`_bends`) may agree with rietx's on :data:`_D_SAMPLE_RANGE` and leave
    it further out, and the file states an end that does not read
    (:func:`_stated_range`)."""
    if not bank.unread or not _bends(law):
        return None
    ends = " and ".join(bank.unread)
    return (f"it can be checked over d = {_D_SAMPLE_RANGE[0]:g} to "
            f"{_D_SAMPLE_RANGE[1]:g} Å alone, because the range the file states does "
            f"not read: {'; '.join(bank.unread.values())}. The equation "
            f"`{law.text.strip()}` follows rietx's {form} there, but holds "
            f"a function of D_spacing (Exp, Ln, Abs or the like) that may depart from "
            f"it at other d. Instead of that text, give {ends} once for this dataset, as "
            f"{'a plain number' if len(bank.unread) == 1 else 'plain numbers'}: the "
            f"flight time in µs that TOPAS uses. The law is then checked over that "
            f"range, and still refused if it departs there")


def _unquoted(text: str) -> str:
    """``text`` with the inside of its quoted strings blanked."""
    return re.sub(r'"[^"\n]*"', lambda m: _topas._blank(m.group()), text)


def read_tof_banks(stripped: str, active: str, time_of_flight: dict) -> dict:
    """One :class:`TopasTOFBank` per time-of-flight dataset of ``active``."""
    quoted = _unquoted(active)
    bodies = {}
    # macros whose body may not be the one the file runs: defined twice, or
    # holding a conditional, neither of which is resolved in ``stripped``
    unsettled = set()
    for m in _topas._MACRO_DEF.finditer(stripped):
        head = re.match(r"macro\s*(\w*)\s*(\([^)]*\))?", m.group())
        if head[1]:
            if head[1] in bodies or "#" in _topas._brace_body(stripped, m.end() - 1):
                unsettled.add(head[1])
            bodies[head[1]] = (_topas._brace_body(stripped, m.end() - 1),
                               bool(head[2] and head[2].strip("() \t")))
    starts = [o.start() for o in _topas._BLOCK.finditer(active)
              if o["kw"] in _topas._DATASET_OPENERS]
    scopes = _scopes(quoted, starts, bodies, unsettled)
    banks = {}
    for k, constructs in time_of_flight.items():
        if k is None or k >= len(starts):
            bank = TopasTOFBank(dataset=k, constructs=constructs)
            bank.refuse("dataset", "the time-of-flight constructs sit outside "
                        "every dataset this reader can see")
            banks[k] = bank
            continue
        end = starts[k + 1] if k + 1 < len(starts) else len(active)
        banks[k] = _read_bank(k, constructs, quoted[starts[k]:end],
                              bodies, unsettled, *scopes[k])
    return banks


def _with_macros(bank, text, bodies) -> str:
    """``text`` with the body of every argument-free user macro it invokes
    appended; one *with* arguments that states a time-of-flight construct is
    refused by name, its arguments not being substituted here."""
    out = text
    for name, (body, has_args) in bodies.items():
        if re.search(rf"\b{re.escape(name)}\b", text):
            if has_args and (_topas._TOF_CONSTRUCT.search(body) or any(
                    re.search(rf"\b{kw}\b", body)
                    for kw in _UNCARRIED_SHAPE + _STACK_WORDS + (
                        "exp_conv_const", "pv_fwhm", "pv_lor", "scale_pks"))):
                bank.refuse(f"macro {name}(…)",
                            "a user macro with arguments states this bank's "
                            "peak shape or calibration, and its arguments are "
                            "not substituted here")
            elif not has_args:
                out += "\n" + body
    return out


def _split(span: str) -> tuple:
    """A dataset's text as its head, the blocks that open its phases, and the
    text of each."""
    blocks = [o for o in _topas._BLOCK.finditer(span)
              if o["kw"] not in _topas._DATASET_OPENERS]
    at = [*(o.start() for o in blocks), len(span)]
    return span[:at[0]], blocks, [span[a:b] for a, b in zip(at, at[1:])]


#: Where what a ``fit_obj`` holds begins: a parameter stated after it is its own
#: (reference v6, on ``Plot_Fit_Obj``).
_FIT_OBJ = re.compile(r"(?=\bfit_obj\b)")


def _scopes(quoted: str, starts: list, bodies: dict, unsettled: set) -> list:
    """``(loops, dataset, inside)`` for each dataset opening at ``starts``: what
    its ``for xdds`` loops state (:func:`_reaching`), its :class:`_Scope` and that
    of each block in it (:func:`_split`), all in one scope of the file."""
    plain = _plain_bodies(bodies)
    whole = {n: (_unquoted(body), args) for n, (body, args) in bodies.items()}

    def stated(text, bodies=plain):
        return _with_macros(TopasTOFBank(dataset=None), text, bodies)

    cut = {n: ([body] if n in unsettled else re.split(_FIT_OBJ, body, maxsplit=1), args)
           for n, (body, args) in plain.items()}    # one in a conditional may not be there
    before = {n: (parts[0], args) for n, (parts, args) in cut.items()}
    after = {n: ("".join(parts[1:]), args) for n, (parts, args) in cut.items()}

    def scope(text, parent=None, may=None, more=""):
        """The scope of ``text`` and of ``more``, less what a ``fit_obj`` in it
        or in a macro it calls states, which has one inside."""
        parts = [re.split(_FIT_OBJ, x, maxsplit=1)
                 for x in (_without_loops(_without_loops(text), "strs"), more)]
        out = _Scope("\n".join(stated(x[0], before) for x in parts), parent, may)
        aside = "\n".join(stated("".join(x[1:])) + stated(x[0], after)[len(x[0]):]
                          for x in parts)
        if aside.strip():
            _Scope(aside, out, aside=True)
        return out

    file = scope(quoted[:starts[0]]) if starts else None
    out = []
    for k, (at, end) in enumerate(zip(starts, [*starts[1:], len(quoted)])):
        reach, may = loops = _reaching(quoted, starts, k, bodies, unsettled)
        span = quoted[at:end]
        head, blocks, pieces = _split(span)
        looped, may_phase = _of_phases(
            span, reach, [o.start() for o in blocks if o["kw"] == "str"])
        may, may_phase = ({where: stated(body, whole) for where, body in m.items()}
                          for m in (may, may_phase))
        dataset = scope(head, file, more=_without_loops(reach, "strs"), may={
            where: _without_loops(body, "strs") for where, body in may.items()})
        for where, body in may.items():             # what such a loop gives its phases
            may_phase[where] = "\n".join(inner for _, inner, *_ in _loops(body, "strs"))
        inside, turn = [], iter(looped)
        for block, piece in zip(blocks, pieces):
            if block["kw"] == "str":
                inside.append(scope(piece, dataset, may_phase, next(turn)))
            elif block["kw"] == "fit_obj":
                inside.append(_Scope(stated(_without_loops(piece)), dataset, aside=True))
            else:
                inside.append(scope(piece, dataset))
        out.append((loops, dataset, inside))
    return out


def _of_phases(span: str, reach: str, at: list) -> tuple[list, dict]:
    """What the ``for strs`` loops of a dataset state for each of its phases,
    which open at ``at`` in ``span``, and what those may whose range does not
    read (as :func:`_reaching` gives it).  A loop reaches the phases above it or
    the ``N to M``-th, and one in ``reach`` all of them."""
    flat = span
    for _, _, start, end in _loops(span):
        flat = flat[:start] + _topas._blank(flat[start:end]) + flat[end:]
    each, may = [""] * len(at), {}
    for m, body, start, _ in [*_loops(flat, "strs"), *(
            (m, body, len(span), None) for m, body, *_ in _loops(reach, "strs"))]:
        if m["rest"].strip():
            head = " ".join(m.group().rstrip("{").split())
            where = f"the loop `{head}`, and this reader cannot tell which phases it reaches"
            may[where] = "\n".join([may.get(where, ""), body])
            continue
        for p, opens in enumerate(at):
            if (opens < start if m["lo"] is None else
                    int(m["lo"]) <= p + 1 <= int(m["hi"])):
                each[p] += "\n" + body
    return each, may


def _read_bank(k, constructs, span, bodies, unsettled, loops, dataset,
               inside) -> TopasTOFBank:
    """One dataset, read **phase by phase**: a dataset-level card reaches every
    phase and a phase-level one only its own, so each phase is read as the
    dataset's head plus its own block, and the bank is what they agree on —
    rietx's profile and calibration belong to the bank, so phases that state
    different ones are refused rather than one picked."""
    bank = TopasTOFBank(dataset=k, constructs=constructs)
    head, blocks, pieces = _split(span)
    phases = [(piece, scope) for o, piece, scope in zip(blocks, pieces, inside)
              if o["kw"] == "str"] or [("", dataset)]
    whole = _with_macros(bank, span, bodies)
    for kw in _UNCARRIED_SHAPE + _UNCARRIED_MODEL:
        if re.search(rf"\b{kw}\b", whole):
            bank.refuse(kw, "rietx's time-of-flight bank has no counterpart")
    for mac in _UNCARRIED_MACROS:
        if re.search(rf"\b{mac}\s*\(", whole):
            bank.refuse(mac, "rietx's time-of-flight bank has no counterpart")
    if re.search(r"\bTOF_GSAS\s*\(", whole):
        bank.refuse("TOF_GSAS", "a GSAS-format data file is not read through "
                    "this reader")
    for m in re.finditer(r"\bpeak_type\s+(\w+)", whole):
        if m[1] != "pv":
            bank.refuse(f"peak_type {m[1]}", "the pseudo-Voigt is the only "
                        "shape rietx's time-of-flight peak blends")
    if re.search(r"\b(?:la|lo|lh|lg)\s+[-+\d.@!]", whole):
        bank.refuse("lam", "an emission profile on a time-of-flight bank "
                    "offsets every peak by its `lo` (measured)")

    extra, _ = _stated_range(span, loops, bodies, unsettled, dataset, inside,
                             ("extra_X_left", "extra_X_right"))
    if extra != (None, None):       # 0.5 is TOPAS's, and stands for one not known
        bank.extra_x = tuple(0.5 if x is None or math.isnan(x) else x for x in extra)
    bank.ends, bank.unread = _stated_range(span, loops, bodies, unsettled, dataset, inside)
    bank.start_x, bank.finish_x = (
        None if x is None or math.isnan(x) else x for x in bank.ends)
    per_phase = []
    for chunk, scope in phases:
        one = TopasTOFBank(dataset=k, ends=bank.ends, unread=bank.unread,
                           extra_x=bank.extra_x)
        above = _with_macros(one, head, bodies) + "\n"
        text = _Text.of(above + _with_macros(one, chunk, {
            n: b for n, b in bodies.items() if n not in _invoked(head, {n: b})}),
            dataset, len(above))
        _read_calibration(one, text, scope)
        _read_scale(one, text)
        _read_shape(one, text, scope)
        per_phase.append(one)
    for one in per_phase:
        for c, why in one.refused:
            bank.refuse(c, why)
    first = per_phase[0]
    for one in per_phase[1:]:
        for attr in ("calibration", "profile"):
            a, b = getattr(first, attr), getattr(one, attr)
            same = a.keys() == b.keys() and all(
                math.isclose(float(getattr(a[x], "value", a[x])),
                             float(getattr(b[x], "value", b[x])),
                             rel_tol=_EXACT, abs_tol=1e-300) for x in a)
            if not same:
                bank.refuse(f"per-phase {attr}", "the phases of this dataset "
                            "state different ones, and rietx's belongs to the "
                            "bank")
    bank.calibration, bank.profile = first.calibration, first.profile
    bank.sources = first.sources
    bank.flagged = first.flagged
    bank.held = list(first.held)
    bank.lorentz_d4 = all(one.lorentz_d4 for one in per_phase)
    _profile_flags(bank, [scope.reads() for _, scope in phases])

    if m := re.search(rf"\bTOF_LAM\s*\(\s*({_topas._NUM})", whole):
        bank.tof_lam = float(m[1])
    if m := re.search(rf"\bbkg\s*(?P<flag>[@!])?(?P<vals>(?:\s*{_topas._NUM}`?(?:_{_topas._NUM})?)+)", head):
        # `[bkg [@] # # #...]`: one flag for every coefficient (reference § 5.1)
        bank.background = [Parameter(value=float(v)) for v in re.findall(
            rf"({_topas._NUM})`?(?:_{_topas._NUM})?", m["vals"])]
    return bank


def _read_calibration(bank, text, names) -> None:
    calls = _macro_calls(text, "TOF_x_axis_calibration")
    pk = _keyword_values(text, "pk_xo")
    if len(calls) + len(pk) > 1:
        bank.refuse("TOF_x_axis_calibration / pk_xo",
                    "the peak position is stated more than once")
        return
    if calls:
        args = calls[0]
        if len(args) != 6:
            bank.refuse("TOF_x_axis_calibration", f"takes 6 arguments, the file "
                        f"gives {len(args)}")
            return
        reads = [_pair(args[i], args[i + 1], names) for i in (0, 2, 4)]
        if any(r is None or r.value is None for r in reads):
            bank.refuse("TOF_x_axis_calibration", "an argument does not read")
            return
        for key, r, unit in zip(("tzero", "difc", "difa"), reads,
                                ("us", "us/A", "us/A^2")):
            bank.calibration[key] = _param(r, unit)
        bank.calibration["difb"] = Parameter(value=0.0, vary=False, unit="us*A")
        bank.sources["calibration"] = "TOF_x_axis_calibration"
        # the name each argument carries, so TOF_PV/TOF_Exponential can be
        # checked against the bank's own DIFC
        bank.sources["difc_name"] = reads[1].name
        return
    if pk and pk[0] is not None:
        law, why = _law(pk[0], names)
        if law is None:
            bank.refuse("pk_xo", why)
            return
        try:
            vals = _sampled(law)
        except _Unreadable as exc:
            bank.refuse("pk_xo", str(exc))
            return
        coef = _exact_fit(vals, [np.ones_like, lambda d: d, lambda d: d * d,
                                 lambda d: 1.0 / d])
        if coef is None:
            bank.refuse("pk_xo", f"`{pk[0].strip()}` is not t0 + t1·d + t2·d² "
                        f"+ t3/d")
            return
        decl = _term_flags(pk[0], _seen_by(pk[0], names).reads())
        refined = _refined_in(pk[0], names) + (
            ["pk_xo"] if _keyword_flagged(text, "pk_xo") else [])
        for key, c, unit in zip(("tzero", "difc", "difa", "difb"), coef,
                                ("us", "us/A", "us/A^2", "us*A")):
            read = decl.get(key)
            if read is not None and read.value is not None and math.isclose(
                    read.value, c, rel_tol=_EXACT, abs_tol=_EXACT):
                # the declared number, which the evaluation has just confirmed
                bank.calibration[key] = Parameter(value=float(read.value),
                                                  unit=unit)
            else:
                bank.calibration[key] = Parameter(value=float(c), unit=unit)
                # a term the file refines through an expression this reader
                # evaluates but cannot attribute to one declaration: held, and
                # said so at the build (#1548 review, item 5)
                if refined and c != 0.0:
                    bank.held.append((f"instrument.source.{key}", refined))
        bank.sources["calibration"] = "pk_xo"
        if why := _departs(law, _tof(bank.calibration), _beyond(bank)):
            bank.refuse("pk_xo", f"`{pk[0].strip()}` is not t0 + t1·d + t2·d² "
                        f"+ t3/d: it {why}")
        elif why := _unjudged(bank, law, "t0 + t1·d + t2·d² + t3/d"):
            bank.refuse("pk_xo", why)
        return
    bank.refuse("calibration", "no TOF_x_axis_calibration or pk_xo this "
                "reader can find, so no reflection has a flight time")


def _term_flags(expr: str, reads: dict) -> dict:
    """The declaration behind each calibration term, where ``expr`` is the plain
    sum ``t0 + t1 D_spacing + t2 D_spacing^2 [+ t3 / D_spacing]`` of declared
    names (how the archive's macros write it); empty for any other spelling,
    whose values still read and whose flags are then not the file's to give."""
    pat = {"difa": r"([A-Za-z_]\w*)\s*\*?\s*D_spacing\s*\^\s*2",
           "difb": r"([A-Za-z_]\w*)\s*/\s*D_spacing",
           "difc": r"([A-Za-z_]\w*)\s*\*?\s*D_spacing",
           "tzero": r"([A-Za-z_]\w*)"}
    flags = {}
    for term in re.split(r"\s*\+\s*", expr.strip()):
        for key, rx in pat.items():
            if (m := re.fullmatch(rx, term.strip())) and m[1] in reads:
                if key in flags:
                    return {}
                flags[key] = reads[m[1]]
                break
        else:
            return {}
    return flags


def _read_scale(bank, text) -> None:
    for expr in _keyword_values(text, "scale_pks"):
        e = (expr or "").replace(" ", "")
        if e == "D_spacing^4":
            bank.lorentz_d4 = True
        else:
            bank.refuse(f"scale_pks = {(expr or '').strip()}",
                        "rietx's time-of-flight intensity is d⁴·sin θ_bank, and "
                        "the corrections it applies beside that are computed, "
                        "never refined")
    if not bank.lorentz_d4:
        bank.refuse("scale_pks = D_spacing^4", "absent, so TOPAS's intensity "
                    "carries no d⁴ and rietx's always does")


def _read_shape(bank, text, names) -> None:
    difc = bank.calibration.get("difc")
    difc_name = bank.sources.get("difc_name")
    t1_value = difc.value if difc is not None else None

    def t1_of(arg: str) -> float | None:
        a = arg.strip().lstrip("!@").strip()
        if difc_name and a == difc_name:
            return t1_value
        return _seen_by(arg, names).symbols().get(a)

    # widths: TOF_PV, or pv_fwhm / pv_lor stated directly
    fwhm_law = eta_law = None
    pvs = _macro_calls(text, "TOF_PV")
    fw_direct = [v for v in _keyword_values(text, "pv_fwhm") if v is not None]
    lor_direct = [v for v in _keyword_values(text, "pv_lor") if v is not None]
    if len(pvs) + len(fw_direct) > 1 or len(lor_direct) > 1:
        bank.refuse("pseudo-Voigt", "the width is stated more than once")
    elif pvs:
        args = pvs[0]
        fw, lor = (_pair(args[i], args[i + 1], names) if len(args) == 5
                   else None for i in (0, 2))
        t1 = t1_of(args[4]) if len(args) == 5 else None
        if fw is None or lor is None or fw.value is None or lor.value is None or t1 is None:
            bank.refuse("TOF_PV", "its arguments, or the calibration constant it "
                        "names, do not read")
        else:
            f, e = float(fw.value), float(lor.value)
            # an unnamed refined argument is labelled by its place, so two of
            # them count as the two names the file refines, not as one
            bank.flag("widths", [r.name or label for r, label in (
                (fw, "TOF_PV's FWHM"), (lor, "TOF_PV's Lorentzian fraction"))
                if r.vary])
            fwhm_law = lambda d, f=f, t1=t1: 1e-5 * f * t1 * d  # noqa: E731
            eta_law = lambda d, e=e: e                            # noqa: E731
            bank.sources["widths"] = "TOF_PV"
    elif fw_direct:
        fl, why = _law(fw_direct[0], names)
        el, why2 = _law(lor_direct[0], names) if lor_direct else ((lambda d: 0.0), None)
        if fl is None or el is None:
            bank.refuse("pv_fwhm / pv_lor", why or why2)
        else:
            fwhm_law, eta_law = fl, el
            bank.flag("widths", _refined_in(fw_direct[0], names)
                      + (_refined_in(lor_direct[0], names) if lor_direct else [])
                      + [kw for kw in ("pv_fwhm", "pv_lor")
                         if _keyword_flagged(text, kw)])
            bank.sources["widths"] = "pv_fwhm/pv_lor"
    else:
        bank.refuse("peak width", "no TOF_PV or pv_fwhm this reader can find")
    if fwhm_law is not None:
        _widths_to_profile(bank, fwhm_law, eta_law)

    # exponentials: TOF_Exponential and exp_conv_const, by side — in series,
    # or as the two members of an un-weighted peak stack
    _read_stack(bank, text)
    sides: dict[str, list] = {"early": [], "late": []}
    stated = {}                                 # the equation behind a rate
    for args in _macro_calls(text, "TOF_Exponential"):
        if len(args) != 7:
            bank.refuse("TOF_Exponential", f"takes 7 arguments, the file gives {len(args)}")
            continue
        a0, a1 = _pair(args[0], args[1], names), _pair(args[2], args[3], names)
        try:
            w = float(args[4])
        except ValueError:
            w = _seen_by(args[4], names).symbols().get(args[4].strip())
        t1 = t1_of(args[5])
        side = {"+": "late", "-": "early"}.get(args[6].strip())
        if None in (a0, a1, w, t1, side) or a0.value is None or a1.value is None:
            bank.refuse("TOF_Exponential", "its arguments, or the calibration "
                        "constant it names, do not read")
            continue
        bank.flag("exponentials",
                  [r.name or f"the {side} TOF_Exponential's {which} coefficient"
                   for r, which in ((a0, "first"), (a1, "second")) if r.vary])
        sides[side].append(lambda d, a=a0.value, b=a1.value, w=w, t1=t1:
                           LN1000 * (a + b / d ** w) / t1)
    for expr in _keyword_values(text, "exp_conv_const"):
        law, why = _law(expr, names) if expr is not None else (None, "no value")
        if law is None:
            bank.refuse("exp_conv_const", why)
            continue
        bank.flag("exponentials", _refined_in(expr, names)
                  + (["exp_conv_const"] if _keyword_flagged(text, "exp_conv_const")
                     else []))
        c1 = law(1.0)
        side = "late" if c1 > 0 else "early"
        stated[side] = law
        sides[side].append(lambda d, law=law: LN1000 / abs(law(d)))
    for side, keys, basis in (("early", ("alpha0", "alpha1"), lambda d: 1.0 / d),
                              ("late", ("beta0", "beta1"), lambda d: 1.0 / d ** 4)):
        if len(sides[side]) != 1:
            bank.refuse(f"{side}-side exponential",
                        f"the file states {len(sides[side])}, and rietx's peak "
                        f"is one back-to-back pair: one rise, one decay")
            continue
        try:
            vals = _sampled(sides[side][0])
        except _Unreadable as exc:
            bank.refuse(f"{side}-side exponential", str(exc))
            continue
        coef = _exact_fit(vals, [np.ones_like, basis])
        if coef is None:
            law = "α₀ + α₁/d" if side == "early" else "β₀ + β₁/d⁴"
            bank.refuse(f"{side}-side exponential", f"its rate is not {law}")
            continue
        for key, c in zip(keys, coef):
            bank.profile[key] = float(c)
        eq, (c0, c1) = stated.get(side), (float(c) for c in coef)
        sign = 1.0 if side == "late" else -1.0
        law = "α₀ + α₁/d" if side == "early" else "β₀ + β₁/d⁴"
        if eq is not None and (why := _departs(
                lambda d: sign * LN1000 / eq(d), lambda d: c0 + c1 * basis(d),
                _judged_at(bank, eq))):
            bank.refuse(f"{side}-side exponential", f"its rate is not {law}: "
                        f"it {why}")
        elif why := _unjudged(bank, eq, f"rate {law}"):
            bank.refuse(f"{side}-side exponential", why)
    bank.sources["exponentials"] = "TOF_Exponential/exp_conv_const"


def _profile_flags(bank, scopes) -> None:
    """Turn the profile's numbers into :class:`Parameter` objects, carrying a
    refine flag where the file declared the coefficient under its
    :class:`~rietx.schemas.instrument.ProfileTOF` name with a ``_<tag>``
    suffix and the same value — how :func:`from_tof` writes them. A
    coefficient derived from a macro's arguments (``TOF_PV``'s width, say) has
    no one declaration whose flag it is, and arrives held; where the file
    refines what it is derived from, it is listed on :attr:`TopasTOFBank.held`
    for the build to report."""
    out = {}
    for key, value in bank.profile.items():
        vary = False
        candidates = [(n, r) for scope in scopes for n, r in scope.items()]
        for name, read in candidates:
            if (name.startswith(key + "_") and read.value is not None
                    and math.isclose(read.value, value, rel_tol=_EXACT,
                                     abs_tol=1e-300)):
                # the file's own number for it, which evaluation has just
                # confirmed: the law sampled and fitted agrees to rounding, and
                # the declaration *is* the statement
                value, vary = float(read.value), bool(read.vary)
                break
        out[key] = Parameter(value=value)  # the flag waits for WP-2341 B2
        group = "exponentials" if key.startswith(("alpha", "beta")) else "widths"
        if not vary and value != 0.0 and bank.flagged.get(group):
            bank.held.append((f"instrument.source.profile_tof.{key}",
                              list(bank.flagged[group])))
    bank.profile = out


def _widths_to_profile(bank, fwhm_law, eta_law) -> None:
    try:
        fwhm, eta = _sampled(fwhm_law), _sampled(eta_law)
        pairs = [_tch_inverse(w, e) for w, e in zip(fwhm.tolist(), eta.tolist())]
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        bank.refuse("peak width", str(exc))
        return
    gg = np.array([p[0] for p in pairs])
    gl = np.array([p[1] for p in pairs])
    sig = _exact_fit(gg ** 2 / (8.0 * math.log(2.0)),
                     [np.ones_like, lambda d: d ** 2, lambda d: d ** 4])
    gam = (np.zeros(3) if not gl.any() else
           _exact_fit(gl, [np.ones_like, lambda d: d, lambda d: d ** 2]))
    if sig is None or gam is None:
        bank.refuse("peak width", "the FWHM and Lorentzian fraction the file "
                    "states are not a TCH pseudo-Voigt of σ² = σ₀ + σ₁d² + σ₂d⁴ "
                    "and γ = γ₀ + γ₁d + γ₂d²")
        return
    if np.any(sig < -_EXACT * max(np.max(np.abs(sig)), 1e-300)):
        bank.refuse("peak width", "the Gaussian variance law has a negative term")
        return
    for key, c in zip(("sig0", "sig1", "sig2"), sig):
        bank.profile[key] = max(float(c), 0.0)
    for key, c in zip(("gam0", "gam1", "gam2"), gam):
        bank.profile[key] = float(c)
    s0, s1, s2 = (bank.profile[k] for k in ("sig0", "sig1", "sig2"))

    def built(d):
        gg = math.sqrt(8.0 * math.log(2.0) * (s0 + s1 * d ** 2 + s2 * d ** 4))
        gl = float(gam[0] + gam[1] * d + gam[2] * d ** 2)
        gamma, eta = (float(v) for v in tch_gamma_eta(gg, gl))
        return gamma, math.nan if math.isnan(gamma) else eta    # no width, no blend

    def fraction(eta):
        return min(max(eta, 0.0), 1.0)      # as `_tch_inverse` reads one outside

    if why := (_departs(fwhm_law, lambda d: built(d)[0],
                        _judged_at(bank, fwhm_law))
               or _departs(lambda d: fraction(eta_law(d)),
                           lambda d: fraction(built(d)[1]),
                           _judged_at(bank, eta_law))):
        bank.refuse("peak width", "the FWHM and Lorentzian fraction the file "
                    "states are not a TCH pseudo-Voigt of σ² = σ₀ + σ₁d² + σ₂d⁴ "
                    f"and γ = γ₀ + γ₁d + γ₂d²: the law {why}")
        return
    form = "TCH pseudo-Voigt of σ² = σ₀ + σ₁d² + σ₂d⁴ and γ = γ₀ + γ₁d + γ₂d²"
    if why := _unjudged(bank, fwhm_law, form) or _unjudged(bank, eta_law, form):
        bank.refuse("peak width", why)


# ------------------------------------------------------------ building rietx

def to_tof_refinement(model, *, dataset: int, two_theta_bank_deg: float,
                      diagnostics: list | None = None):
    """``(Structure, Instrument)`` for one time-of-flight dataset.

    Refuses by name, listing every construct rietx cannot carry
    (:attr:`TopasTOFBank.refused`). The phase scale is converted on the way
    in, S_rietx = S_TOPAS · 0.01 / sin θ_bank (module docstring), which is
    why the bank angle — not in the file — is required.

    Pass ``diagnostics=`` a list to hear about the refine flags the bank
    cannot carry: a coefficient the file refines through a macro's arguments
    or an expression (``TOF_PV``'s width, say) has no one declaration whose
    flag it is, so it arrives held, and ``TOPAS_TOF_FLAG_HELD`` names each at
    ``warning`` with what it costs (:attr:`TopasTOFBank.held`).
    """
    from ...schemas.common import Diagnostic
    from ...schemas.instrument import BackgroundChebyshev, Instrument, ProfileTOF

    bank = getattr(model, "tof_banks", {}).get(dataset)
    if bank is None:
        raise TopasInpError(f"{model.path or '<model>'}: dataset {dataset} is not "
                            f"a time-of-flight dataset of this file "
                            f"({sorted(model.time_of_flight, key=str)})")
    if bank.refused:
        raise TopasInpError(
            f"{model.path or '<model>'}: dataset {dataset} states "
            + "; ".join(f"`{c}` ({why})" for c, why in bank.refused)
            + ". Each is refused rather than approximated: read "
              "`model.tof_banks` for what the file states.")
    if not 0.0 < two_theta_bank_deg < 180.0:
        raise ValueError(f"two_theta_bank_deg must lie in (0, 180), got "
                         f"{two_theta_bank_deg}")
    if bank.held and diagnostics is not None:
        # what the file refines is its names, and what the bank holds is its
        # coefficients; the two counts differ (one TOF_PV width feeds σ and γ),
        # so the gap in free parameters is the names' count (#1548 round-2,
        # item 5)
        names = list(dict.fromkeys(n for _, ns in bank.held for n in ns))
        n_names, n_held = len(names), len(bank.held)
        plural = "" if n_names == 1 else "s"
        if n_held > n_names:
            space = (f"a larger space than the file's: {n_held} coefficients "
                     f"each free on its own, where the file refines "
                     f"{n_names} name{plural} that "
                     f"{'moves them' if n_names == 1 else 'move them'} "
                     f"together, so a fit freed that way is not the file's "
                     f"refinement either")
        else:
            space = (f"{n_held} coefficient{'' if n_held == 1 else 's'} "
                     f"where the file refines {n_names} name{plural}: no "
                     f"larger a space than the file's, but in other "
                     f"parameters, so the esds and correlations are the "
                     f"coefficients' and not the file's names'")
        # each name once (#1548 round 4, item 3): the coefficients are grouped
        # by the names they follow, so both of TOF_PV's refined arguments,
        # which feed σ and γ alike, are not repeated per coefficient.  One
        # group is named in the opening clause, several in the parenthesis.
        # keyed on the set, so one set met in two orders is still one group
        groups: dict[frozenset[str], tuple[list[str], list[str]]] = {}
        for path, ns in bank.held:
            groups.setdefault(frozenset(ns), (list(dict.fromkeys(ns)), []))[
                1].append(path.rsplit(".", 1)[-1])
        if len(groups) == 1:
            listed = f" ({', '.join(names)})"
            derived = ", ".join(next(iter(groups.values()))[1])
        else:
            listed = ""
            derived = "; ".join(f"{', '.join(cs)} from {', '.join(ns)}"
                                for ns, cs in groups.values())
        diagnostics.append(Diagnostic(
            level="warning", code="TOPAS_TOF_FLAG_HELD",
            where=[path for path, _ in bank.held],
            message=(f"{model.path or '<model>'}: dataset {dataset} refines "
                     f"{n_names} name{plural}{listed} through a "
                     f"macro's arguments or an expression, and this bank "
                     f"derives {n_held} coefficient"
                     f"{'' if n_held == 1 else 's'} from "
                     f"{'it' if n_names == 1 else 'them'} ({derived}) rather "
                     f"than reading each from one declaration. Each is read "
                     f"as held, so the built model has "
                       f"{n_names} free parameter{plural} fewer than the "
                       f"file's refinement."),
            suggestion=("Freeing the named coefficients on the built "
                        "instrument (Refinement.set_vary) refines "
                        f"{space}; compare with the file's fit with that in "
                        "mind.")))
    template = ProfileTOF()
    profile = ProfileTOF(**{k: v.model_copy(update={
        "unit": getattr(template, k).unit, "min": getattr(template, k).min,
        "max": getattr(template, k).max})
        for k, v in bank.profile.items()})
    cal = bank.calibration
    # built from the bare numbers, so each constant takes TOFSource's own unit
    # and bounds (DIFC's floor among them), and only the flag is the file's
    instrument = Instrument.tof_neutron_bank(
        cal["difc"].value, two_theta_bank_deg=two_theta_bank_deg,
        difa=cal["difa"].value, tzero=cal["tzero"].value,
        difb=cal["difb"].value, profile=profile)
    src = instrument.source
    instrument = instrument.model_copy(update={"source": src.model_copy(update={
        key: getattr(src, key).model_copy(update={"vary": cal[key].vary})
        for key in ("difc", "difa", "tzero", "difb")})})
    if bank.background:
        instrument = instrument.model_copy(update={"background": BackgroundChebyshev(
            coefficients=list(bank.background))})
    factor = BARN_PER_FM2 / math.sin(math.radians(two_theta_bank_deg / 2.0))
    flat = replace(model, time_of_flight={})
    structure = _topas.to_structure(flat, dataset=dataset)
    phases = []
    for ph in structure.phases:
        s = ph.scale
        phases.append(ph.model_copy(update={"scale": s.model_copy(update={
            "value": s.value * factor,
            "min": s.min * factor if math.isfinite(s.min) else s.min,
            "max": s.max * factor if math.isfinite(s.max) else s.max})}))
    return structure.model_copy(update={"phases": phases}), instrument


# ----------------------------------------------------------------- writing

def _fmt(x: float) -> str:
    if not math.isfinite(x):
        raise ValueError(f"{x!r} cannot be written to a TOPAS `.inp`")
    return repr(float(x))


def _flagged(name: str, p: Parameter) -> str:
    return f"{'@' if p.vary else '!'}{name} {_fmt(p.value)}"


def from_tof(structure, instrument, *, data_file: str, x_range: tuple | None = None,
             tof_lam: float = 0.001, tag: str = "b0", iters: int | None = None,
             convolution_step: int | None = None,
             extra_x: tuple | None = None) -> str:
    """A ``.inp`` for one rietx time-of-flight bank, in the form TOPAS v6
    runs (an ``xdd`` with ``neutron_data``, ``TOF_LAM``, the calibration,
    ``scale_pks = D_spacing^4;`` and ``peak_type pv``, never ``fp`` or
    ``xo_Is``).

    The peak is written as TOPAS's pseudo-Voigt with its FWHM and η given as
    the TCH equations of rietx's σ²(d) and γ(d), convolved with one early and
    one late exponential whose rates are rietx's α(d) and β(d); every profile
    and calibration constant is a declared ``prm`` carrying its refine flag,
    so :func:`read_tof_banks` reads the same numbers back. The phase scale is
    S_TOPAS = S_rietx·sin θ_bank/0.01. Refused: an incident spectrum
    (``ITYP`` ≠ 0), an absorption or extinction correction, and a zero-width
    peak — none has a counterpart this writer can state.
    """
    src = instrument.source
    if getattr(src, "kind", None) != "neutron_tof":
        raise ValueError("from_tof writes a neutron time-of-flight bank only")
    if src.incident_spectrum.itype != 0:
        raise ValueError("an incident spectrum (ITYP ≠ 0) has no TOPAS "
                         "counterpart this writer can state")
    if instrument.geometry.mu_r is not None or instrument.geometry.capillary_radius_mm:
        raise ValueError("an absorption correction has no TOPAS counterpart "
                         "this writer can state")
    pr = src.profile_tof
    sig = [pr.sig0, pr.sig1, pr.sig2]
    gam = [pr.gam0, pr.gam1, pr.gam2]
    if all(p.value == 0.0 for p in sig + gam):
        raise ValueError("a zero-width peak cannot be written: TOPAS's "
                         "pseudo-Voigt needs a positive FWHM")
    sin_t = math.sin(math.radians(src.two_theta_bank_deg / 2.0))
    t = tag
    lines = [f"' Written by rietx.io.projects.topas_tof.from_tof; bank angle "
             f"2θ = {src.two_theta_bank_deg!r}° (TOPAS states none)"]
    if iters is not None:
        lines.append(f"iters {int(iters)}")
    if src.difb.value != 0.0:
        # `pk_xo` written by hand names its constants, so they are declared;
        # `TOF_x_axis_calibration` declares its own and a second declaration is
        # an error in TOPAS ("defined more than once")
        for key in ("tzero", "difc", "difa", "difb"):
            lines.append(f"prm {_flagged(f'{key}_{t}', getattr(src, key))}")
    fmt = "xye_format" if data_file.lower().endswith(".xye") else ""
    lines.append(f'xdd "{data_file}" {fmt}'.rstrip())
    lines.append("   neutron_data")
    for key in ("alpha0", "alpha1", "beta0", "beta1", "sig0", "sig1", "sig2",
                "gam0", "gam1", "gam2"):
        lines.append(f"   prm {_flagged(f'{key}_{t}', getattr(pr, key))}")
    lines.append(f"   TOF_LAM({_fmt(tof_lam)})")
    if convolution_step is not None:
        lines.append(f"   convolution_step {int(convolution_step)}")
    if x_range is not None:
        lines.append(f"   start_X {_fmt(x_range[0])}")
        lines.append(f"   finish_X {_fmt(x_range[1])}")
        left, right = extra_x if extra_x is not None else _extra_x(src, x_range)
        lines.append(f"   extra_X_left {_fmt(left)}")
        lines.append(f"   extra_X_right {_fmt(right)}")
    bkg = getattr(instrument.background, "coefficients", None)
    if bkg is None:
        raise ValueError("only a Chebyshev background has a TOPAS `bkg` "
                         "counterpart (measured: the same basis on "
                         "[start_X, finish_X])")
    if bkg:
        if len({c.vary for c in bkg}) > 1:
            raise ValueError("TOPAS's `bkg` takes one refine flag for every "
                             "coefficient (`[bkg [@] # # #...]`), and this "
                             "background frees some and holds others")
        lines.append(f"   bkg {'@ ' if bkg[0].vary else ''}"
                     + " ".join(_fmt(c.value) for c in bkg))
    if src.difb.value == 0.0:
        cal = ", ".join(_flagged(f"{key}_{t}", getattr(src, key)).replace(" ", ", ")
                        for key in ("tzero", "difc", "difa"))
        lines.append(f"   TOF_x_axis_calibration({cal})")
    else:
        lines.append(f"   pk_xo = tzero_{t} + difc_{t} D_spacing + difa_{t} "
                     f"D_spacing^2 + difb_{t} / D_spacing;")
    lines.append("   scale_pks = D_spacing^4;")
    lorentzian = any(p.value != 0.0 for p in gam)
    exps = [f"      exp_conv_const = Ln(0.001) / (alpha0_{t} + alpha1_{t} / D_spacing);",
            f"      exp_conv_const = -Ln(0.001) / (beta0_{t} + beta1_{t} / D_spacing^4);"]
    phase_text = _topas.from_structure(_scaled(structure, sin_t / BARN_PER_FM2))
    n_phase = 0
    for line in phase_text.splitlines()[1:]:
        lines.append("   " + line)
        if line.strip().startswith("scale "):
            lines.extend(["      peak_type pv",
                          *_width_lines(t, f"{t}_{n_phase}", lorentzian), *exps])
            n_phase += 1
    return "\n".join(lines) + "\n"


#: e-folds of an exponential tail rietx's frozen window keeps: −ln of its
#: per-wing area tolerance, imported so one retune of
#: ``model.forward_tof.TOF_WINDOW_AREA_TOL`` moves the written ``extra_X`` too.
_TAIL_EFOLDS = -math.log(TOF_WINDOW_AREA_TOL)


def _extra_x(src, x_range) -> tuple[float, float]:
    """How far outside ``x_range`` TOPAS must generate reflections for the
    pattern to hold what rietx's does.

    TOPAS generates a reflection only within ``extra_X_left``/``extra_X_right``
    of the range (reference: "the extra x-axis range for hkl generation",
    default 0.5), while rietx keeps one whose frozen window reaches into it —
    so a peak just below ``start_X`` sends its decay tail in on the rietx side
    and is missing on the TOPAS side (measured: 6e-3 of the maximum at the
    edge of a synthetic bank). The extra range is that window at the range's
    ends: the late tail (β) of a reflection below the start, the early tail
    (α) of one above the finish, each with six Gaussian σ.
    """
    pr = src.profile_tof
    out = []
    for x, rate in ((x_range[0], "beta"), (x_range[1], "alpha")):
        d = float(src.d_from_tof(x))
        a = pr.alpha0.value + pr.alpha1.value / d
        b = pr.beta0.value + pr.beta1.value / d ** 4
        sig2 = pr.sig0.value + pr.sig1.value * d ** 2 + pr.sig2.value * d ** 4
        gam = pr.gam0.value + pr.gam1.value * d + pr.gam2.value * d ** 2
        r = b if rate == "beta" else a
        out.append(_TAIL_EFOLDS / r + 6.0 * math.sqrt(max(sig2, 0.0)) + 10.0 * abs(gam))
    return out[0], out[1]


def _poly(terms) -> str:
    """``c₁ t₁ + c₂ t₂ …`` with each sign written once: TOPAS refuses ``+ -c``
    ("Invalid equation", measured), where this module's own evaluator would
    have read it."""
    out = ""
    for c, t in terms:
        sign = "-" if c < 0 else "+"
        mag = "" if abs(c) == 1.0 else f"{_fmt(abs(c))} "
        out += (f"{'-' if sign == '-' else ''}" if not out else f" {sign} ") + f"{mag}{t}"
    return out


def _width_lines(t: str, local: str, lorentzian: bool) -> list[str]:
    """``pv_fwhm``/``pv_lor`` as the TCH blend of σ²(d) and γ(d), in the bank's
    declared coefficients (``*_<t>``) through locals named for this phase
    (``*_<local>``) — a local belongs to its block, and two phases are two."""
    gg = (f"Sqrt(8 Ln(2) (sig0_{t} + sig1_{t} D_spacing^2 + sig2_{t} "
          f"D_spacing^4))")
    if not lorentzian:
        # γ ≡ 0 is the Gaussian shape exactly (Γ = Γ_G, η = 0), as rietx selects it
        return [f"      pv_fwhm = {gg};", "      pv_lor 0"]
    gl = f"(gam0_{t} + gam1_{t} D_spacing + gam2_{t} D_spacing^2)"
    c1, c2, c3, c4 = _TCH_GAMMA
    e1, e2, e3 = _TCH_ETA
    g, lz, fw, q = (f"gG_{local}", f"gL_{local}", f"fw_{local}", f"q_{local}")
    big = "(" + _poly(((1.0, f"{g}^5"), (c1, f"{g}^4 {lz}"), (c2, f"{g}^3 {lz}^2"),
                       (c3, f"{g}^2 {lz}^3"), (c4, f"{g} {lz}^4"),
                       (1.0, f"{lz}^5"))) + ")^0.2"
    return [f"      local !{g} = {gg};", f"      local !{lz} = {gl};",
            f"      local !{fw} = {big};", f"      local !{q} = {lz} / {fw};",
            f"      pv_fwhm = {fw};",
            f"      pv_lor = {_poly(((e1, q), (e2, f'{q}^2'), (e3, f'{q}^3')))};"]


def _scaled(structure, factor: float):
    phases = []
    for ph in structure.phases:
        if ph.extinction is not None and ph.extinction.value != 0.0:
            raise ValueError(f"phase {ph.name!r}: an extinction correction has "
                             f"no TOPAS counterpart this writer can state")
        s = ph.scale
        phases.append(ph.model_copy(update={"scale": s.model_copy(update={
            "value": s.value * factor,
            "min": s.min * factor if math.isfinite(s.min) else s.min,
            "max": s.max * factor if math.isfinite(s.max) else s.max})}))
    return structure.model_copy(update={"phases": phases})
