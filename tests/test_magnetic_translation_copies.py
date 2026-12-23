"""WP-2056 (review of #1493, round 3): the structure's half of the
(anti-)translation ties.

A k ≠ 0 child lists every parent site once per coset, and the translation that
relates the copies is a symmetry of the nuclear structure whatever its time
reversal does to the moments.  ``anti_translation_ties`` therefore ties a
copy's displacement DOFs, occupancy and displacement parameters to the site it
copies, as it ties the moment.

Interpretation table (written before the test bodies)
-----------------------------------------------------
=====================  ==================================  ===============================
arm                    what it does                        if it fails, it means
=====================  ==================================  ===============================
negative control       ``magnetic_structural`` with the    the untied fit no longer pulls
                       moment's ties alone                 the copies apart, so the
                                                           positive arm proves nothing
positive               the same fit, same data, every tie  a structural row still has a
                                                           column of its own per copy
cost                   the two fits' parameter counts      a tie was dropped, or one
                                                           constrains more than the group
shared site            two species on one split site       a copy follows the atom of the
                                                           other species it sits with
anisotropic            U^ij on both copies, or on one      the tensors are left free, or a
                                                           contradiction passes silently
nested reference       ``solve_magnetic``'s two models     ΔBIC compares models that differ
                                                           in more than the moments
=====================  ==================================  ===============================

The fixture is ``test_magnetic_structural_preset``'s k = (0, 0, ½) child: Mn on
a fixed site and O at (½, ½, z), one free coordinate, so each copy pair has a
coordinate, an occupancy and a Biso that can part.
"""

from __future__ import annotations

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.magnetic.supercell import anti_translation_ties
from rietx.model.forward import compile_model
from rietx.params.vector import ParameterTable
from rietx.schemas.structure import AnisoU, Parameter
from tests.test_magnetic_structural_preset import (
    GRID,
    _child,
    _instrument,
    _parent,
    _simulate,
    _start,
)

pytestmark = pytest.mark.xdist_group("magnetic-structural-preset")

#: the seed whose untied fit parts both the O coordinate and the Mn Biso
SEED = 2


def _fit(data, *, structural: bool):
    ref = rx.Refinement(rx.Structure(phases=[_start()]), _instrument())
    for target, source, scale, offset in anti_translation_ties(ref.structure.phases[0]):
        if structural or ".moment." in target:
            ref.tie(target, source, scale=scale, offset=offset)
    return ref, ref.fit(data, plan="magnetic_structural", telemetry=False)


@pytest.fixture(scope="module")
def fits():
    data = _simulate(SEED)
    return {name: _fit(data, structural=name == "tied") for name in ("moments only", "tied")}


def _apart(ref) -> tuple[float, float]:
    """(Å between an O and the translated copy of its partner, max |ΔB| in Å²)."""
    phase = ref.fitted_structure.phases[0]
    mn1, mn2, o1, o2 = phase.atoms
    shift = (o2.z.value - o1.z.value - 0.5 + 0.5) % 1.0 - 0.5
    return (abs(shift) * phase.cell.c.value,
            max(abs(mn2.biso.value - mn1.biso.value), abs(o2.biso.value - o1.biso.value)))


def _nuclear_on_absent_rows(ref) -> float:
    """The largest |F_N|² on a row the anti-centring extinguishes, over the
    largest on any row."""
    structure, instrument = ref.fitted_structure, ref.fitted_instrument
    pattern = rx.PatternData(two_theta=GRID.tolist(), intensity=[1.0] * len(GRID))
    model = compile_model(structure, instrument, pattern)
    table = ParameterTable(structure, instrument)
    values = table.decode(table.x0())
    cp = model.phases[0]
    cell = tuple(values[f"phases.0.cell.{k}"]
                 for k in ("a", "b", "c", "alpha", "beta", "gamma"))
    f2 = np.asarray(model._nuclear_f2(0, np.asarray(cp.reflections.d), values, cell))
    assert cp.nuclear_absent.sum() > 5
    return float(f2[cp.nuclear_absent].max() / f2.max())


# ------------------------------------------------------- the copies in a fit

def test_a_fit_with_the_moment_ties_alone_pulls_the_copies_apart(fits):
    """The control: the mistake is reachable from an ordinary preset."""
    ref, result = fits["moments only"]
    assert result.status == "converged"
    shift, d_biso = _apart(ref)
    assert shift > 1e-3 and d_biso > 0.1
    assert _nuclear_on_absent_rows(ref) > 1e-7


def test_every_tie_keeps_a_copy_the_image_of_its_site(fits):
    ref, result = fits["tied"]
    assert result.status == "converged"
    shift, d_biso = _apart(ref)
    assert shift < 1e-12 and d_biso == 0.0
    mn1, mn2, o1, o2 = ref.fitted_structure.phases[0].atoms
    assert mn1.occ.value == mn2.occ.value and o1.occ.value == o2.occ.value
    # zero to rounding, which is what the report's classifier takes it to be
    assert _nuclear_on_absent_rows(ref) < 1e-24


def test_the_ties_cost_one_column_per_copied_row(fits):
    """The preset frees both sites' Biso and O's one coordinate: three rows,
    each fitted once instead of twice."""
    n = {name: r.statistics.n_free_parameters for name, (_ref, r) in fits.items()}
    assert n["moments only"] - n["tied"] == 3
    tied = {t for t, *_ in anti_translation_ties(_start())}
    assert tied == {"phases.0.atoms.1.moment.dof0",
                    "phases.0.atoms.1.occ", "phases.0.atoms.1.biso",
                    "phases.0.atoms.3.dof.0",
                    "phases.0.atoms.3.occ", "phases.0.atoms.3.biso"}


# ----------------------------------------------------------- which atom copies

def test_a_shared_site_pairs_each_species_with_itself():
    """Two species on one site: position alone cannot say which copy is whose.

    ``magnetic_supercell`` refuses a shared site, so this is a list a caller
    wrote, with the second coset's species in the other order.
    """
    mn1, mn2, *oxygen = _child(2.0).atoms
    fe1, fe2 = (a.model_copy(deep=True, update={
        "label": a.label.replace("Mn", "Fe"), "species": "Fe",
        "occ": Parameter(value=0.3),
        "moment": a.moment.model_copy(update={"ion": "Fe3+"})}) for a in (mn1, mn2))
    for a in (mn1, mn2):
        a.occ.value = 0.7
    phase = _child(2.0).model_copy(update={"atoms": [mn1, fe1, fe2, mn2, *oxygen]})
    ref = rx.Refinement(rx.Structure(phases=[phase]), _instrument())
    ties = anti_translation_ties(phase)
    pairs = {(phase.atoms[int(s.split(".")[3])].label, phase.atoms[int(t.split(".")[3])].label)
             for t, s, *_ in ties}
    assert pairs == {("Mn1_1", "Mn1_2"), ("Fe1_1", "Fe1_2"), ("O1_1", "O1_2")}
    for target, source, scale, offset in ties:
        ref.tie(target, source, scale=scale, offset=offset)
    assert [a.occ.value for a in ref.structure.phases[0].atoms[:4]] == [0.7, 0.3, 0.3, 0.7]


def _with_tensors(which):
    child = _child(3.0)
    atoms = [a.model_copy(update={"aniso": AnisoU.from_values(
        (0.01, 0.01, 0.02, 0.0, 0.0, 0.0))}) if a.label in which else a for a in child.atoms]
    return child.model_copy(update={"atoms": atoms})


def test_an_anisotropic_pair_is_tied_through_its_tensor():
    """A translation leaves U^ij alone, so the allowed patterns tie one to one."""
    child = _with_tensors({"O1_1", "O1_2"})
    ties = anti_translation_ties(child)
    targets = {t for t, *_ in ties}
    assert {"phases.0.atoms.3.adp.0", "phases.0.atoms.3.adp.1"} <= targets
    assert "phases.0.atoms.3.biso" not in targets        # the tensor owns it
    ref = rx.Refinement(rx.Structure(phases=[child]), _instrument())
    for target, source, scale, offset in ties:
        ref.tie(target, source, scale=scale, offset=offset)
    ref.set_values({"phases.0.atoms.2.adp.1": 0.031})
    o1, o2 = ref.structure.phases[0].atoms[2:]
    assert o1.aniso.values() == o2.aniso.values() != (0.01, 0.01, 0.02, 0.0, 0.0, 0.0)


def test_a_tensor_on_one_copy_only_is_refused_naming_both():
    with pytest.raises(ValueError, match=r"O1_1.*O1_2.*anisotropic"):
        anti_translation_ties(_with_tensors({"O1_1"}))


# ----------------------------------------------- the solve's two nested models

def test_a_solve_ties_the_nuclear_reference_as_it_ties_the_trial():
    """ΔBIC charges the moments alone, so the trial and its reference must
    have the same structural columns.  A trial with its copies tied beside a
    reference with them free is not nested, and the solve says so in a caveat."""
    data = _simulate(SEED)
    nuclear = rx.Refinement(rx.Structure(phases=[_parent()]), _instrument())
    nuclear.fit(data, plan="mccusker_default", telemetry=False)
    solution = rx.solve_magnetic(nuclear, data, sites=["Mn1"], ion="Mn3+",
                                 k=(0, 0, "1/2"))
    assert solution.verdict == "solved"
    assert not [c for c in solution.caveats if "nuclear reference but only" in c]
    phase = solution.best._structure.phases[0]
    biso = {a.label: a.biso.value for a in phase.atoms}
    assert biso["Mn1_1"] == biso["Mn1_2"] and biso["O1_1"] == biso["O1_2"]
