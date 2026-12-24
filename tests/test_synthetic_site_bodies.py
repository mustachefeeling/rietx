"""The known answers a site-bound search is judged on can be told from wrong ones (WP-2342).

Each structure of ``_synthetic_site_bodies.py`` is scored on its own X-ray and
neutron pattern against random arrangements of the same contents.  An answer no
better than a random arrangement would let any search pass.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

import rietx as rx
from rietx.optimize.qpa import phase_zmv
from rietx.params.vector import ParameterTable

sys.path.insert(0, str(Path(__file__).parent))
import _synthetic_site_bodies as sb  # noqa: E402

pytestmark = pytest.mark.xdist_group("synthetic-site-bodies")

PROBES = ("xray", "neutron")
#: χ² per point: the truth's own noise, and what counts as measurably worse.
#: With several thousand points one Poisson draw stays within 0.1 of 1
NOISE = 0.1


@pytest.fixture(scope="module")
def scored():
    """(answer, scorer) by name and probe, each pattern simulated once."""
    made: dict = {}

    def get(name, probe):
        if name not in made:
            made[name] = (sb.ANSWERS[name](), {})
        answer, by_probe = made[name]
        if probe not in by_probe:
            by_probe[probe] = sb.Scorer(answer, probe)
        return answer, by_probe[probe]
    return get


def _counts(phase) -> dict[str, float]:
    zmv = phase_zmv(phase.space_group, phase.cell.lengths_angles(),
                    [(a.species, a.x.value, a.y.value, a.z.value, a.occ.value)
                     for a in phase.atoms])
    return {k: round(v, 6) for k, v in zmv.element_counts.items()}


@pytest.mark.parametrize("name,want", [
    ("two_fold", {"Rb": 8, "S": 4, "O": 8, "Cl": 8}),
    ("mirror", {"Sr": 4, "C": 4, "O": 12}),
    ("framework", {"Zr": 1, "Mn": 1, "N": 12, "C": 24, "H": 16, "F": 8}),
    ("half_occupied", {"Fe": 4, "Na": 2, "P": 4, "O": 16}),
    ("race", {"Zr": 1, "Mn": 1, "N": 8, "C": 16, "H": 16})])
def test_every_arrangement_holds_the_declared_contents(name, want):
    answer = sb.ANSWERS[name]()
    assert _counts(answer.truth) == want
    rng = np.random.default_rng(0)
    for _ in range(5):
        assert _counts(answer.draw(rng)) == want


@pytest.mark.parametrize("name", sb.ANSWERS)
def test_the_truth_builds_a_table_with_its_bodies(name):
    """What a search hands over: a body a refinement takes, on its site."""
    answer = sb.ANSWERS[name]()
    table = ParameterTable(rx.Structure(phases=[answer.truth]), sb.instrument("xray"))
    turns = {e.path for e in table.entries if ".rotation." in e.path}
    bodies = len(answer.truth.rigid_bodies)
    assert (len(turns), bodies) == {
        "two_fold": (1, 1), "mirror": (1, 1), "framework": (0, 6),
        "half_occupied": (1, 1), "race": (0, 4)}[name]


@pytest.mark.parametrize("probe", PROBES)
@pytest.mark.parametrize("name", sb.ANSWERS)
def test_the_truth_beats_two_hundred_random_arrangements(scored, name, probe):
    answer, chi2 = scored(name, probe)
    assert chi2(answer.truth) == pytest.approx(1.0, abs=NOISE)
    rng = np.random.default_rng(200)
    others = [chi2(answer.draw(rng)) for _ in range(200)]
    assert min(others) > 1.0 + 5 * NOISE


@pytest.mark.parametrize("probe", PROBES)
def test_every_wrong_linker_arrangement_is_worse(scored, probe):
    """All 14 others, with every ring facing the way it does in the truth, so
    that only which linker sits where is wrong."""
    _, chi2 = scored("framework", probe)
    every = sb.arrangements({"A": 4, "B": 2})
    assert len(every) == 15 and sb.TWO_LINKERS in every
    by = {what: chi2(sb.framework_phase(what)) for what in every}
    assert min(by, key=by.get) == sb.TWO_LINKERS
    assert min(v for k, v in by.items() if k != sb.TWO_LINKERS) > 1.0 + 5 * NOISE


@pytest.mark.parametrize("probe", PROBES)
def test_the_true_inventory_wins_the_race(scored, probe):
    """Every arrangement of both inventories: four linkers and two empty edges
    (15), and five and one (6).  Neither has a free coordinate, so the two are
    compared on χ² alone."""
    _, chi2 = scored("race", probe)
    true = {w: chi2(sb.framework_phase(w)) for w in sb.arrangements({"A": 4, "-": 2})}
    rival = {w: chi2(sb.framework_phase(w)) for w in sb.arrangements(sb.RACE_RIVAL)}
    assert (len(true), len(rival)) == (15, 6)
    assert min(true, key=true.get) == sb.RACE_TRUTH
    assert min(rival.values()) > true[sb.RACE_TRUTH] + 5 * NOISE


@pytest.mark.parametrize("probe", PROBES)
def test_the_half_occupied_site_is_neither_empty_nor_full(scored, probe):
    _, chi2 = scored("half_occupied", probe)
    by = {occ: chi2(sb.half_occupied_phase(occ=occ)) for occ in (0.0, 0.25, 0.5, 0.75, 1.0)}
    assert min(by, key=by.get) == 0.5
    assert min(by[0.0], by[1.0]) > 1.0 + 5 * NOISE


@pytest.mark.parametrize("probe", PROBES)
@pytest.mark.parametrize("name", ["two_fold", "mirror"])
def test_the_other_alignment_never_fits_at_any_turn(scored, name, probe):
    """Why a search must start from each: the wrong one of the two alignments,
    with everything else at the truth, stays worse the whole way round."""
    answer, chi2 = scored(name, probe)
    at = answer.truth.rigid_bodies[0].origin.values()
    bare = answer.truth.model_copy(update={
        "atoms": answer.truth.atoms[:1], "rigid_bodies": []}, deep=True)
    shape = {"two_fold": sb.SO2CL2, "mirror": sb.CO3}[name]
    ways = sb.alignments(bare, shape, at, sb.TRUE_WAY[name])
    best = [min(chi2(sb.place(bare, "M", shape, at, way, turn=t)) for t in range(0, 360, 5))
            for way in ways]
    assert best[0] == pytest.approx(1.0, abs=NOISE)
    assert min(best[1:]) > 1.0 + 5 * NOISE
