"""The printed cell and the printed centring letter name one lattice (#2635).

A search asked for A or B centring found the lattice, wrote its axes in the C
setting and kept the letter it was asked for, so the cell and letter as printed
missed the lines the cell came from.  Nothing here lists an expected cell or
letter.  Each case asks two things of what is reported: every input line is a
line of the printed cell under the printed letter, and the volume per primitive
cell is the input's.  The second alone passes with the wrong letter, and the
first alone passes for a cell twice too big.
"""

from __future__ import annotations

import dataclasses
from itertools import permutations

import gemmi
import numpy as np
import pytest

from rietx.crystallography.lattice import cell_volume
from rietx.indexing.engines import (
    ASKABLE_CENTRINGS,
    SYSTEM_ORDER,
    EngineCandidate,
    EngineResult,
    SearchSpec,
    get_engine,
    provisional_payload,
    to_cell_candidate,
)
from rietx.indexing.fom import lattice_group, predicted_lines
from rietx.indexing.qspace import refine_candidate
from rietx.schemas.indexing import PeakList

LAM = 1.5406
#: Lattice points per cell, by letter
POINTS = {"P": 1, "A": 2, "B": 2, "C": 2, "I": 2, "F": 4, "R": 3}
#: One metric per system, unlike axes wherever the system lets them differ
METRICS = {
    "triclinic": (6.1, 7.3, 8.9, 95.0, 102.0, 98.0),
    "monoclinic": (9.0, 5.7, 10.4, 90.0, 95.0, 90.0),
    "orthorhombic": (5.1, 7.9, 11.3, 90.0, 90.0, 90.0),
    "tetragonal": (6.1, 6.1, 9.7, 90.0, 90.0, 90.0),
    "trigonal": (5.3, 5.3, 13.1, 90.0, 90.0, 120.0),
    "hexagonal": (5.3, 5.3, 8.9, 90.0, 90.0, 120.0),
    "cubic": (8.3, 8.3, 8.3, 90.0, 90.0, 90.0),
}


def _settings(system: str) -> list[tuple]:
    """The metric under every relabelling of axes that keeps its system's form."""
    a, b, c, al, be, ga = METRICS[system]
    if system == "orthorhombic":
        return [(*axes, al, be, ga) for axes in permutations((a, b, c))]
    if system == "monoclinic":          # b unique: a and c trade, β either side
        return [(*axes, al, angle, ga) for axes in ((a, b, c), (c, b, a))
                for angle in (be, 180.0 - be, 118.0)]
    return [METRICS[system]]


def _accepted() -> list[tuple[str, str]]:
    """Every (system, letter) whose lattice group exists, so a search can run."""
    out = []
    for system in SYSTEM_ORDER:
        for letter in POINTS:
            group = gemmi.find_spacegroup_by_name(lattice_group(system, letter))
            if group is not None and group.crystal_system_str() == system:
                out.append((system, letter))
    return out


CASES = [(system, letter, cell) for system, letter in _accepted()
         for cell in _settings(system)]


def _lines(system: str, letter: str, cell: tuple, two_theta_max: float = 90.0):
    return predicted_lines(tuple(cell), system, letter, LAM, two_theta_max)


def _peaks(q: np.ndarray) -> PeakList:
    tt = 2.0 * np.degrees(np.arcsin(LAM * np.sqrt(q) / 2.0))
    return PeakList.from_positions(tt, LAM, two_theta_esd=0.005)


def _assert_one_lattice(cell, system: str, letter: str, q: np.ndarray,
                        primitive_volume: float, tol: float) -> None:
    """The two properties, in Q and in volume per lattice point."""
    _hkl, printed = _lines(system, letter, cell, 100.0)
    miss = max(float(np.min(np.abs(printed - value))) for value in q)
    assert miss < tol, (f"{system} {letter} {np.round(cell, 3)} misses an "
                        f"input line by {miss:.5f} Å⁻²")
    assert (cell_volume(*cell) / POINTS[letter]
            == pytest.approx(primitive_volume, rel=2e-3))


def _engine_candidate(system: str, letter: str, cell: tuple):
    """What an engine hands on: the exact lines, fitted in the setting given."""
    hkl, q = _lines(system, letter, cell)
    hkl, q = hkl[:40], q[:40]
    peaks = _peaks(q)
    fit = refine_candidate(peaks.q(), peaks.q_esd(), hkl, system=system)
    return EngineCandidate(fit=fit, system=system, centring=letter,
                           engine="svd", hkl=hkl, line_index=np.arange(len(q)),
                           n_lines=len(q)), peaks, q


def test_the_cases_hold_every_letter_a_default_search_tries():
    """A guard on the guard: gemmi's table decides the cases, so a name it
    stopped knowing would drop a case in silence."""
    from rietx.indexing.engines import CENTRINGS

    accepted = set(_accepted())
    assert {(s, c) for s, letters in CENTRINGS.items() for c in letters} <= accepted
    assert {("monoclinic", "A"), ("orthorhombic", "A"), ("orthorhombic", "B"),
            ("monoclinic", "I")} <= accepted


@pytest.mark.parametrize(("system", "letter", "cell"), CASES)
def test_a_reported_cell_and_letter_give_the_lines_it_came_from(system, letter,
                                                               cell):
    """The report and the provisional stream, for every letter a search accepts."""
    cand, peaks, q = _engine_candidate(system, letter, cell)
    truth = cell_volume(*cell) / POINTS[letter]

    out = to_cell_candidate(cand, peaks)
    _assert_one_lattice(out.cell, system, out.centring, q, truth, 1e-7)
    assert out.lattice_group == lattice_group(system, out.centring)
    # no engine ranked this one, so the panel is scored here, on the same pair
    assert out.fom_value("indexed_fraction") == pytest.approx(1.0)

    row = provisional_payload([cand])[0]
    _assert_one_lattice(tuple(row["cell"]), system, row["centring"], q, truth,
                        1e-6)


@pytest.mark.parametrize("letter", ["A", "B", "C"])
@pytest.mark.parametrize("cell", _settings("orthorhombic")[::2])
def test_the_exhaustive_engine_finds_a_face_centred_lattice_under_any_letter(
        letter, cell):
    """The dichotomy searches one half of each pair of swapped axes.  Asked for
    A or B it replayed no images, so for half the axis orders it called itself
    complete and offered only a cell of the wrong volume."""
    _hkl, q = _lines("orthorhombic", letter, cell)
    result = get_engine("dichotomy")(_peaks(q[:30]), spec=SearchSpec(
        systems=("orthorhombic",), centrings={"orthorhombic": (letter,)},
        min_d_axis=4.5, max_d_axis=12.0, max_volume=600.0,
        shift_allowance_deg=1e-9, budget_seconds=60.0))
    assert result.search_complete["orthorhombic"]
    best = result.candidates[0]
    _assert_one_lattice(best.cell, "orthorhombic", best.centring, q[:30],
                        cell_volume(*cell) / 2.0, 1e-5)


def test_letters_that_name_the_same_lattices_are_searched_once():
    """A, B and C ask an orthorhombic search for the same lattices, and A and C
    a monoclinic one; asked for together they are one pass, not three."""
    spec = SearchSpec(centrings={"orthorhombic": ("A", "P", "C", "B"),
                                 "monoclinic": ("A", "C")})
    assert spec.centrings_for("orthorhombic") == ("A", "P", "C", "B")
    assert spec.search_centrings("orthorhombic") == ("C", "P")
    assert spec.search_centrings("monoclinic") == ("C",)
    # a triclinic cell is reported as found, so its letters stay its own
    from rietx.indexing.reduce import conventional_centring
    assert conventional_centring("triclinic", "A") == "A"
    default = SearchSpec()
    assert all(default.search_centrings(s) == default.centrings_for(s)
               for s in SYSTEM_ORDER)


@pytest.mark.parametrize(("system", "letter"), [
    ("orthorhombic", "A"), ("orthorhombic", "B"), ("monoclinic", "A")])
def test_a_prior_in_an_a_setting_joins_the_lattice_an_engine_found_as_c(system,
                                                                       letter):
    """A prior is checked in the axes it was stated with.  It is still the
    lattice an engine found as C, so the two are one row.  Reported on its own,
    it keeps the stated cell and the change of basis to the reported one."""
    from rietx.indexing.engines import conventional_candidate, dedup_groups
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.qspace import af_from_cell
    from rietx.indexing.quality import assess_peak_list
    from rietx.indexing.reduce import af_map

    cell = METRICS[system]
    _hkl, q = _lines(system, letter, cell)
    peaks = _peaks(q[:30])
    spec = SearchSpec(systems=(system,), centrings={system: (letter,)},
                      prior_cells=(cell,))
    (prior,), _reports = build_prior_candidates(peaks, spec,
                                                assess_peak_list(peaks))
    found, _change = conventional_candidate(prior)
    assert found.centring != prior.centring
    assert len(dedup_groups([found, prior])) == 1
    # C on the stated axes centres another face: another lattice, another row
    other, _peaks_c, _q = _engine_candidate(system, "C", cell)
    assert len(dedup_groups([other, prior])) == 2

    out = to_cell_candidate(prior, peaks)
    _assert_one_lattice(out.cell, system, out.centring, q[:30],
                        cell_volume(*cell) / 2.0, 1e-5)
    assert out.engine_cell == pytest.approx(cell, abs=1e-3)
    assert np.allclose(af_map(out.change_of_basis) @ af_from_cell(out.engine_cell),
                       out.af, rtol=1e-9, atol=1e-12)


@pytest.mark.parametrize(("system", "letter", "cell"), [
    case for case in CASES
    if case[:2] in {("orthorhombic", "A"), ("orthorhombic", "B"),
                    ("monoclinic", "A")}])
def test_a_prior_in_an_a_setting_still_seeds_the_random_search(
        system, letter, cell, monkeypatch):
    """The ladder is switched off, so only the seeded start runs.  A seed left
    in A axes and started against C's reflections found none of these."""
    from rietx.indexing import svd

    monkeypatch.setattr(svd, "volume_window", lambda *a, **k: (1.0, 0.0))
    _hkl, q = _lines(system, letter, cell)
    result = get_engine("svd")(_peaks(q[:30]), spec=SearchSpec(
        systems=(system,), centrings={system: (letter,)}, prior_cells=(cell,),
        max_volume=2000.0))
    assert any(abs(c.volume / cell_volume(*cell) - 1.0) < 2e-3
               for c in result.candidates)


def _kept_letters(matrix) -> set[str]:
    """The letters, of those a monoclinic cell can carry, that the new axes
    carry where the old ones carried I: the centring vector, by its parities."""
    # (a+b+c)/2 is a lattice vector t; its new coordinates are t·M⁻¹
    t = np.array([0.5, 0.5, 0.5]) @ np.linalg.inv(np.asarray(matrix, float))
    half = tuple(int(round(2 * v)) % 2 for v in t)
    return {letter for letter, v in {"A": (0, 1, 1), "C": (1, 1, 0),
                                     "I": (1, 1, 1)}.items() if v == half}


def _i_cells(n: int) -> list[tuple]:
    """Monoclinic I cells no engine would call reduced: a drawn cell under a
    drawn word of the steps that keep (a + b + c)/2."""
    rng = np.random.default_rng(2635)
    steps = [np.array(m) for m in ([[0, 1], [1, 0]], [[1, 2], [0, 1]],
                                   [[1, 0], [-2, 1]], [[-1, 0], [0, 1]])]
    out = []
    while len(out) < n:
        a, c = rng.uniform(3.0, 16.0, 2)
        beta = np.radians(rng.uniform(25.0, 155.0))
        plane = np.array([[a, 0.0], [c * np.cos(beta), c * np.sin(beta)]])
        for k in rng.integers(0, len(steps), rng.integers(0, 6)):
            plane = steps[k] @ plane
        la, lc = np.linalg.norm(plane, axis=1)
        angle = np.degrees(np.arccos(plane[0] @ plane[1] / (la * lc)))
        out.append((la, float(rng.uniform(4.0, 9.0)), lc, 90.0, angle, 90.0))
    return out


def test_a_monoclinic_i_cell_takes_its_shortest_axes_and_an_obtuse_angle():
    """Against every integer change of (a, c) with entries up to 4: none that
    keeps the centring I gives shorter axes.  The brute force knows nothing of
    which steps are allowed; the parity of the centring vector tells it."""
    from rietx.indexing.qspace import af_from_cell, cell_from_af
    from rietx.indexing.reduce import af_map, conventional_setting

    r = np.arange(-4, 5)
    grid = np.stack(np.meshgrid(r, r, r, r, indexing="ij"), -1).reshape(-1, 2, 2)
    grid = grid[np.abs(np.linalg.det(grid.astype(float)).round()) == 1]
    keeps = np.array([_kept_letters([[p, 0, q], [0, 1, 0], [s, 0, t]]) == {"I"}
                      for (p, q), (s, t) in grid])
    assert 0 < keeps.sum() < len(grid)

    moved = 0
    for cell in _i_cells(200):
        af = af_from_cell(cell)
        change = conventional_setting(af, "monoclinic", "I")
        moved += change is not None
        new = af if change is None else af_map(change) @ af
        if change is not None:
            assert round(np.linalg.det(np.asarray(change))) == 1
            assert _kept_letters(change) == {"I"}
        a, _b, c, _al, beta, _ga = cell_from_af(new)
        assert beta >= 90.0 - 1e-6 and a <= c * (1.0 + 1e-9)
        assert conventional_setting(new, "monoclinic", "I") is None
        cos = np.cos(np.radians(beta))
        g = np.array([[a * a, a * c * cos], [a * c * cos, c * c]])
        lengths = np.sort(np.sqrt(np.einsum("nij,jk,nik->ni", grid[keeps], g,
                                            grid[keeps])), axis=1)
        assert lengths[:, 0].min() >= a * (1.0 - 1e-9)
        assert lengths.sum(axis=1).min() >= (a + c) * (1.0 - 1e-9)
    assert moved > 100


@pytest.mark.parametrize("cell", _settings("monoclinic"))
def test_a_monoclinic_i_lattice_named_c_keeps_its_lines(cell):
    """Where C is asked for as well, the I cell goes to C axes and takes the
    letter with it."""
    from rietx.indexing.engines import conventional_candidate

    cand, peaks, q = _engine_candidate("monoclinic", "I", cell)
    as_c, change = conventional_candidate(cand, c_asked=True)
    assert as_c.centring == "C" and _kept_letters(change) == {"C"}
    out = to_cell_candidate(as_c, peaks)
    _assert_one_lattice(out.cell, "monoclinic", out.centring, q,
                        cell_volume(*cell) / 2.0, 1e-7)
    assert to_cell_candidate(cand, peaks).centring == "I"


def test_monoclinic_i_is_searched_once_and_as_c_where_c_is_asked_too():
    def letters(*asked):
        return SearchSpec(centrings={"monoclinic": asked}
                          ).search_centrings("monoclinic")

    assert letters("I") == ("I",)
    assert letters("P", "I") == ("P", "I")
    assert letters("I", "C") == letters("C", "I") == ("C",)
    assert letters("I", "P", "A") == ("C", "P")


@pytest.mark.parametrize("cell", _settings("monoclinic"))
def test_a_prior_in_an_i_setting_is_the_c_lattice_where_c_is_asked_too(
        cell, monkeypatch):
    """The stated I cell is checked as I and seeds the search of C.  The two
    are one row, in C, with both finders.  An engine's C cell on the stated
    axes centres another face, so it stays a row of its own."""
    from rietx.indexing import svd
    from rietx.indexing.consensus import consensus
    from rietx.indexing.engines import dedup_groups
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    monkeypatch.setattr(svd, "volume_window", lambda *a, **k: (1.0, 0.0))
    _hkl, q = _lines("monoclinic", "I", cell)
    q = q[:30]
    peaks = _peaks(q)
    spec = SearchSpec(systems=("monoclinic",), prior_cells=(cell,),
                      centrings={"monoclinic": ("I", "C")}, max_volume=2000.0)
    (prior,), _reports = build_prior_candidates(peaks, spec,
                                                assess_peak_list(peaks))
    assert prior.centring == "I"
    found = get_engine("svd")(peaks, spec=spec)
    rows = [c for c in consensus([found], peaks, spec=spec,
                                 priors=[prior]).candidates
            if abs(c.volume / cell_volume(*cell) - 1.0) < 2e-3]
    assert [(c.centring, set(c.found_by)) for c in rows] == [
        ("C", {"prior", "svd"})]
    _assert_one_lattice(rows[0].cell, "monoclinic", "C", q,
                        cell_volume(*cell) / 2.0, 1e-5)

    other, _peaks_c, _q = _engine_candidate("monoclinic", "C", cell)
    assert len(dedup_groups([other, prior])) == 2
    # no engine found it: still C, and the stated cell is on record
    (alone,) = consensus([], peaks, spec=spec, priors=[prior]).candidates
    assert alone.centring == "C" and alone.found_by == ["prior"]
    assert alone.engine_cell == pytest.approx(cell, abs=1e-3)
    _assert_one_lattice(alone.cell, "monoclinic", "C", q,
                        cell_volume(*cell) / 2.0, 1e-5)


#: One metric with C on each of its faces in turn, by system
FACES = [("orthorhombic", [(5.1, 7.9, 11.3, 90.0, 90.0, 90.0),
                           (7.9, 11.3, 5.1, 90.0, 90.0, 90.0),
                           (11.3, 5.1, 7.9, 90.0, 90.0, 90.0)]),
         ("monoclinic", [(9.0, 5.7, 10.4, 90.0, 95.0, 90.0),
                         (10.4, 5.7, 9.0, 90.0, 95.0, 90.0)])]


@pytest.mark.parametrize(("system", "cells"), FACES)
def test_one_letter_on_two_faces_of_a_metric_is_two_lattices(system, cells):
    """C (5.1, 7.9, 11.3) and C (7.9, 11.3, 5.1) have one reduced metric and one
    letter, and different lines.  Merged, two engines read as agreeing on a
    lattice only one of them found."""
    from rietx.indexing.engines import dedup_groups

    cands = [_engine_candidate(system, "C", cell)[0] for cell in cells]
    for pair in permutations(cands, 2):
        assert len(dedup_groups(pair)) == 2
    # the same face with its two axes traded is the same lattice
    a, b, c, al, be, ga = cells[0]
    again = (b, a, c, al, be, ga) if system == "orthorhombic" else (
        a, b, c, al, 180.0 - be, ga)
    twin, _peaks_c, _q = _engine_candidate(system, "C", again)
    assert sorted(map(len, dedup_groups([*cands, twin]))) == (
        [1] * (len(cells) - 1) + [2])
    # with no covariance the relative test asks the same question
    for cand in (*cands, twin):
        cand.fit.cov_af = None
    assert len(dedup_groups([*cands, twin])) == len(cells)


def test_a_row_two_engines_found_is_a_lattice_each_of_them_found():
    """Lines of an F lattice obey C on every face, so a search lists C cells on
    all three.  A row names an engine only where that engine's own list holds
    a cell with the row's lines."""
    from rietx.indexing.consensus import consensus

    _hkl, q = _lines("orthorhombic", "F", (6.7, 8.1, 9.8, 90.0, 90.0, 90.0))
    peaks = _peaks(q[:30])
    spec = SearchSpec(systems=("orthorhombic",), centrings={"orthorhombic": ("C",)},
                      min_d_axis=6.0, max_d_axis=11.0, max_volume=600.0,
                      shift_allowance_deg=1e-9, budget_seconds=600.0)
    found = [get_engine(name)(peaks, spec=spec) for name in ("dichotomy", "svd")]
    assert found[0].search_complete["orthorhombic"]

    def lines(cand):
        return _lines("orthorhombic", cand.centring, tuple(cand.cell))[1][:40]

    own = {r.engine: [lines(c) for c in r.candidates] for r in found}
    rows = consensus(found, peaks, spec=spec, ambiguity=False).candidates
    faces = {round(float(row.cell[2]), 1) for row in rows
             if abs(row.volume / (6.7 * 8.1 * 9.8) - 1.0) < 2e-3}
    assert faces == {6.7, 8.1, 9.8}
    assert any(len(row.found_by) == 2 for row in rows)
    for row in rows:
        for engine in row.found_by:
            assert any(np.allclose(lines(row), theirs, atol=1e-4)
                       for theirs in own[engine]), (engine, row.cell)


@pytest.mark.parametrize(("system", "letter", "cell"), [
    case for case in CASES if case[1] in ASKABLE_CENTRINGS[case[0]]])
def test_a_prior_under_the_default_letters_is_the_lattice_it_states(system, letter,
                                                                    cell):
    """A cell is stated without its letter.  A P cell on the same axes indexes
    every line a centred one does, so taking the first letter that indexed
    them listed every centred prior at 2 to 4 times its primitive volume, and
    only there.  A and B, and monoclinic I, were not tried at all."""
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    _hkl, q = _lines(system, letter, cell)
    peaks = _peaks(q[:30])
    spec = SearchSpec(prior_cells=(cell,))
    priors, _reports = build_prior_candidates(peaks, spec,
                                              assess_peak_list(peaks))
    assert len({p.centring for p in priors}) == len(priors)
    (prior,) = [p for p in priors if p.centring == letter]
    assert prior.fit.cell == pytest.approx(cell, abs=5e-3)
    out = to_cell_candidate(prior, peaks, c_asked=spec.asks_c(prior.system))
    _assert_one_lattice(out.cell, out.system, out.centring, q[:30],
                        cell_volume(*cell) / POINTS[letter], 1e-5)
    assert out.centring in spec.centrings_for(out.system)


@pytest.mark.parametrize("letter", ["A", "B", "C", "I", "F"])
def test_a_prior_is_kept_under_every_letter_its_lines_allow(letter):
    """The stated cell cannot say which letter it means, and P indexes whatever
    a centred cell does.  A line the centring forbids is left unindexed under
    it, and a letter the search leaves out is not tried."""
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    cell = METRICS["orthorhombic"]
    centred = _lines("orthorhombic", letter, cell)[1][:30]
    every = _lines("orthorhombic", "P", cell)[1]
    apart = np.array([np.abs(centred - v).min() for v in every])
    odd = every[:40][int(np.argmax(apart[:40]))]

    def stated(q, **kw):
        peaks = _peaks(np.sort(q))
        priors, _reports = build_prior_candidates(
            peaks, SearchSpec(prior_cells=(cell,), shift_allowance_deg=1e-9,
                              **kw), assess_peak_list(peaks))
        return {p.centring: p.n_indexed for p in priors}

    clean = stated(centred)
    assert clean["P"] == clean[letter] == len(centred)
    broken = stated(np.append(centred, odd))
    assert broken["P"] == len(centred) + 1
    assert broken.get(letter, 0) <= len(centred)
    assert set(stated(centred, centrings={"orthorhombic": ("P",)})) == {"P"}


def test_a_short_list_that_obeys_a_centring_by_chance_keeps_the_stated_p_cell():
    """The first 8 lines of a P b c a cell all obey C.  Keeping the letter that
    allows fewest reflections listed the true cell without its prior."""
    from rietx.crystallography.symmetry import get_spacegroup
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    cell = (10.568, 17.594, 7.858, 90.0, 90.0, 90.0)
    hkl = np.array([(h, k, m) for h in range(6) for k in range(9)
                    for m in range(5) if h + k + m])
    present = ~np.array(get_spacegroup("P b c a").operations()
                        .systematic_absences(hkl))
    q = np.sort((hkl[present] ** 2 / np.array(cell[:3]) ** 2).sum(axis=1))[:8]
    peaks = _peaks(q)
    priors, _reports = build_prior_candidates(
        peaks, SearchSpec(prior_cells=(cell,)), assess_peak_list(peaks))
    assert {"P", "C"} <= {p.centring for p in priors}


@pytest.mark.parametrize(("groups", "systems", "letters"), [
    ((), SYSTEM_ORDER, {("hexagonal", "P"), ("trigonal", "R")}),
    (("P 63/m m c",), SYSTEM_ORDER, {("hexagonal", "P")}),
    (("P 63/m m c",), ("trigonal",), {("trigonal", "P")}),
    (("P -3 m 1",), SYSTEM_ORDER, {("hexagonal", "P")}),
    (("R -3 m",), SYSTEM_ORDER, {("trigonal", "R")})])
def test_a_named_group_gives_its_letter_to_every_system_of_the_shape(
        groups, systems, letters):
    """A hexagonal shape is hexagonal and trigonal.  Asked per system, a
    hexagonal P group left trigonal R to try, and R won the lines."""
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    cell = (4.76, 4.76, 12.99, 90.0, 90.0, 120.0)
    peaks = _peaks(_lines("trigonal", "R", cell)[1][:20])
    priors, _reports = build_prior_candidates(
        peaks, SearchSpec(systems=systems, prior_cells=(cell,),
                          prior_spacegroups=groups), assess_peak_list(peaks))
    assert {(p.system, p.centring) for p in priors} == letters


def test_a_named_letter_that_fails_is_the_reason_given():
    """The lines are P's.  Only R was tried, and the reason says so."""
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    cell = METRICS["hexagonal"]
    peaks = _peaks(_lines("hexagonal", "P", cell)[1][:20])
    priors, reports = build_prior_candidates(
        peaks, SearchSpec(prior_cells=(cell,), prior_spacegroups=("R -3 c",)),
        assess_peak_list(peaks))
    assert not priors
    assert "as R, the letter its space group names," in reports[1].reason


def test_the_list_cap_leaves_no_letter_of_a_prior_out():
    """``max_candidates`` bounds what the engines found.  Under it, the extra
    letters pushed the stated P cell off a short list."""
    from rietx.indexing.consensus import consensus
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    cell = METRICS["orthorhombic"]
    peaks = _peaks(_lines("orthorhombic", "F", cell)[1][:30])
    spec = SearchSpec(prior_cells=(cell,), max_candidates=1)
    quality = assess_peak_list(peaks)
    priors, _reports = build_prior_candidates(peaks, spec, quality)
    assert len(priors) > 3
    outcome = consensus([EngineResult(engine="svd")], peaks, spec=spec,
                        quality=quality, priors=priors, ambiguity=False)
    assert len(outcome.candidates) == len(priors)
    assert set(outcome.prior_rows) == {id(p) for p in priors}


def test_the_message_credits_an_engine_only_with_the_face_it_found():
    """Two C cells on two faces of one metric are two rows.  Told apart by the
    metric alone, both read as confirmed by the engine that found one."""
    from rietx.indexing.consensus import consensus
    from rietx.indexing.priors import build_prior_candidates, prior_used_diagnostic
    from rietx.indexing.quality import assess_peak_list

    a, b, c = METRICS["orthorhombic"][:3]
    cells = ((a, b, c, 90.0, 90.0, 90.0), (b, c, a, 90.0, 90.0, 90.0))
    peaks = _peaks(_lines("orthorhombic", "F", cells[0])[1][:30])
    spec = SearchSpec(systems=("orthorhombic",), prior_cells=cells,
                      centrings={"orthorhombic": ("C",)},
                      prior_spacegroups=("C m c m",))
    quality = assess_peak_list(peaks)
    priors, reports = build_prior_candidates(peaks, spec, quality)
    assert [len(r.candidates) for r in reports] == [0, 1, 1]
    found = dataclasses.replace(priors[0], engine="svd")
    outcome = consensus([EngineResult(engine="svd", candidates=[found])], peaks,
                        spec=spec, quality=quality, priors=priors,
                        ambiguity=False)
    assert sorted(map(sorted, outcome.prior_rows.values())) == [
        ["prior"], ["prior", "svd"]]
    message = prior_used_diagnostic(reports, [], outcome.prior_rows).message
    assert message.count("as C on those axes: confirmed by svd") == 1
    assert message.count("as C on those axes: entered unconfirmed") == 1


def test_an_analogue_space_group_in_an_a_setting_supplies_its_letter():
    """``A m m 2`` beside a cell: the letter was not among the default ones, so
    every letter was tried and P was taken."""
    from rietx.indexing.priors import build_prior_candidates
    from rietx.indexing.quality import assess_peak_list

    cell = METRICS["orthorhombic"]
    peaks = _peaks(_lines("orthorhombic", "A", cell)[1][:30])
    (prior,), _reports = build_prior_candidates(
        peaks, SearchSpec(prior_cells=(cell,), prior_spacegroups=("A m m 2",)),
        assess_peak_list(peaks))
    assert prior.centring == "A"


@pytest.mark.parametrize(("system", "letter"), [
    ("orthorhombic", "A"), ("orthorhombic", "B"), ("monoclinic", "A"),
    ("monoclinic", "I")])
def test_a_default_search_starts_from_a_prior_in_any_setting(system, letter,
                                                             monkeypatch):
    """The ladder is switched off, so only the seeded starts run."""
    from rietx.indexing import svd

    monkeypatch.setattr(svd, "volume_window", lambda *a, **k: (1.0, 0.0))
    cell = METRICS[system]
    _hkl, q = _lines(system, letter, cell)
    result = get_engine("svd")(_peaks(q[:30]), spec=SearchSpec(
        systems=(system,), prior_cells=(cell,), max_volume=2000.0))
    assert any(c.centring == "C"
               and abs(c.volume / cell_volume(*cell) - 1.0) < 2e-3
               for c in result.candidates)
