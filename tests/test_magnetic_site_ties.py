"""WP-1327 (issue #1081): what the declared magnetic group requires, held in the table.

A magnetic space group is a symmetry of the whole structure.  Where a phase's
nuclear group states less than it, the parameter table ties the listed atoms
the group makes one atom and restricts the sites it fixes, at every build
(``crystallography.magnetic.site_ties``).

Interpretation table (written before the test bodies)
-----------------------------------------------------
=====================  ==================================  ===============================
arm                    what it does                        if it fails, it means
=====================  ==================================  ===============================
negative control       the preset, and random free         a phase no longer leaves its
                       values, with the derivation off     group untied, so the positive
                                                           arms prove nothing
positive               the same fit and the same values    a row the group ties still has
                       with it on                          a column of its own
off state              a phase whose nuclear group is      the derivation reaches phases
                       the magnetic one's                  it has nothing to say about
rotation               copies a rotation relates, with a   a copy's basis or frame is not
                       three-dimensional moment            its source's carried
special cases          cell, origin, modes, tensors,       named in the test
                       shared site, saved tree, joint
nested reference       ``solve_magnetic``'s two models     ΔBIC compares models that differ
                                                           in more than the moments
=====================  ==================================  ===============================
"""

from __future__ import annotations

import warnings

import numpy as np
import pytest

import rietx as rx
from rietx.crystallography.magnetic import site_ties
from rietx.crystallography.magnetic.isotropy import candidates
from rietx.crystallography.magnetic.site_ties import magnetic_site_ties, moment_frames
from rietx.crystallography.magnetic.supercell import magnetic_supercell
from rietx.model.forward import compile_model
from rietx.params import vector
from rietx.params.vector import ParameterTable
from rietx.schemas.structure import (
    AnisoU,
    Atom,
    Cell,
    DistortionMode,
    DistortionModes,
    MagneticSymmetry,
    Moment,
    Parameter,
    Phase,
    Structure,
)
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


def P(value, **kw):
    return Parameter(value=value, **kw)


def _off(monkeypatch) -> None:
    """The derivation switched off, for a control arm."""
    monkeypatch.setattr(vector, "magnetic_site_ties", lambda phase: None)
    monkeypatch.setattr(site_ties, "magnetic_site_ties", lambda phase: None)


def _refinement(phase, **kw) -> rx.Refinement:
    return rx.Refinement(Structure(phases=[phase]), _instrument(), history=False, **kw)


def _tied(ref) -> dict[str, list[tuple[str, float]]]:
    """Every row one atom of phase 0 takes from another."""
    out = {}
    for row in ref.parameters():
        if row.tie is None or not row.path.startswith("phases.0.atoms."):
            continue
        atom = row.path.split(".")[3]
        if any(p.split(".")[3] != atom for p, _ in row.tie.terms):
            out[row.path] = list(row.tie.terms)
    return out


# ------------------------------------------------------- the copies in a fit

@pytest.fixture(scope="module")
def fits():
    data = _simulate(SEED)

    def fit():
        ref = rx.Refinement(Structure(phases=[_start()]), _instrument())
        return ref, ref.fit(data, plan="magnetic_structural", telemetry=False)

    out = {"tied": fit()}
    with pytest.MonkeyPatch.context() as mp:
        _off(mp)
        out["untied"] = fit()
    return out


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


def test_without_the_derivation_a_preset_pulls_the_copies_apart(fits):
    """The control: the mistake is reachable from an ordinary preset."""
    ref, _result = fits["untied"]
    shift, d_biso = _apart(ref)
    assert shift > 1e-3 and d_biso > 0.1
    assert _nuclear_on_absent_rows(ref) > 1e-7


def test_a_fit_keeps_a_copy_the_image_of_its_atom(fits):
    """Nothing is declared by the caller, and the next Refinement takes the answer."""
    ref, result = fits["tied"]
    assert result.status == "converged"
    shift, d_biso = _apart(ref)
    assert shift < 1e-12 and d_biso == 0.0
    mn1, mn2, o1, o2 = ref.fitted_structure.phases[0].atoms
    assert mn1.occ.value == mn2.occ.value and o1.occ.value == o2.occ.value
    np.testing.assert_allclose(mn2.moment.values(), np.negative(mn1.moment.values()),
                               atol=1e-12)
    # zero to rounding, which is what the report's classifier takes it to be
    assert _nuclear_on_absent_rows(ref) < 1e-24
    again = Structure.model_validate_json(ref.fitted_structure.model_dump_json())
    assert _tied(rx.Refinement(again, _instrument(), history=False)) == _tied(ref)


def test_the_ties_cost_one_column_per_copied_row(fits):
    """The preset frees both sites' moment and Biso and O's one coordinate:
    four rows, each fitted once instead of twice."""
    n = {name: r.statistics.n_free_parameters for name, (_ref, r) in fits.items()}
    assert n["untied"] - n["tied"] == 4
    assert _tied(_refinement(_start())) == {
        f"phases.0.atoms.{n}.{row}": [(f"phases.0.atoms.{j}.{row}", 1.0)]
        for j, n, rows in ((0, 1, ("moment.dof0", "occ", "biso")),
                           (2, 3, ("dof.0", "occ", "biso"))) for row in rows}


# --------------------------------------------- the group survives any values

#: (parent, cell, k) whose children carry copies by a translation, by a
#: rotation, and sites the magnetic group alone restricts
CHILDREN = [
    ("P -1", (5.0, 6.0, 7.0, 80.0, 95.0, 100.0), (0, 0, "1/2")),
    ("P 1 21/c 1", (5.0, 6.0, 7.0, 90.0, 103.0, 90.0), ("1/2", "1/2", 0)),
    ("P n m a", (5.0, 6.0, 7.0, 90.0, 90.0, 90.0), ("1/2", "1/2", "1/2")),
    ("C m c m", (5.0, 6.0, 7.0, 90.0, 90.0, 90.0), ("1/2", "1/2", "1/2")),
]


def _children(space_group, cell, k):
    parent = Phase(
        name="p", space_group=space_group,
        cell=Cell(**{n: P(v) for n, v in zip(
            ("a", "b", "c", "alpha", "beta", "gamma"), cell, strict=True)}),
        atoms=[Atom(label="Fe1", species="Fe", x=P(0.0), y=P(0.0), z=P(0.0)),
               Atom(label="O1", species="O", x=P(0.13), y=P(0.21), z=P(0.34)),
               Atom(label="O2", species="O", x=P(0.27), y=P(0.25), z=P(0.41))])
    for candidate in list(candidates(space_group, (0.0, 0.0, 0.0), k))[:2]:
        for nuclear_group in ("parent", "magnetic"):
            try:
                yield magnetic_supercell(
                    parent, candidate, magnetic_species="Fe", ion="Fe3+",
                    magnitude=2.0, nuclear_group=nuclear_group).phase
            except ValueError:
                continue        # not a group of this cell: refused by name there


def _scramble(phase, rng) -> Phase:
    """``phase`` with every free structural row moved, through the table."""
    ref = _refinement(phase)
    values = {}
    for row in ref.parameters():
        path, v = row.path, row.value
        if not path.startswith("phases.0.") or row.tie is not None or row.locked:
            continue
        if ".moment.dof" in path:
            values[path] = v + rng.uniform(-0.7, 0.7)
        elif path.endswith(".occ"):
            values[path] = rng.uniform(0.5, 0.95)
        elif path.endswith(".biso"):
            values[path] = rng.uniform(0.2, 1.5)
        elif ".dof." in path:
            values[path] = v + rng.uniform(-0.02, 0.02)
        elif ".cell." in path:
            values[path] = v * (1.0 + 0.003 * rng.uniform(-1.0, 1.0))
    ref.set_values(values)
    return ref.structure.phases[0]


@pytest.mark.parametrize("parent, cell, k", CHILDREN, ids=lambda v: v if isinstance(v, str) else "")
def test_any_free_values_leave_the_structure_in_its_group(parent, cell, k):
    """The oracle is the group check every ``Refinement`` opens with, which
    knows nothing of the ties: it compares the compiled atoms and moments with
    their images under the declared operations."""
    children = list(_children(parent, cell, k))
    assert children
    rng = np.random.default_rng(7)
    for child in children:
        _refinement(_scramble(child, rng))


def test_the_same_values_without_the_derivation_leave_the_group(monkeypatch):
    """The control for the test above: the check can refuse."""
    child = next(_children(*CHILDREN[0]))
    _off(monkeypatch)
    moved = _scramble(child, np.random.default_rng(7))
    with pytest.raises(ValueError, match="not a symmetry of the structure"):
        _refinement(moved)


def test_a_phase_stated_in_the_groups_own_unit_is_untouched():
    """Off state: the magnetic group less time reversal is the nuclear group."""
    phase = _two_fold(operations=["x,y,z,+1"], both=False)
    assert magnetic_site_ties(phase) is None
    assert magnetic_site_ties(_parent()) is None
    assert _tied(_refinement(phase)) == {}


# --------------------------------------------------- copies a rotation relates

def _two_fold(*, operations=("x,y,z,+1", "-x,y,-z,-1"), both=True, cell=None, moment=(1.1, 0.7, -1.6),
              space_group="P 1", x=(0.13, 0.21, 0.34), **kw) -> Phase:
    """P 2' stated in P 1: two Mn the primed two-fold relates, each with a
    three-dimensional moment, so its frame's polar axis turns with the copy."""
    cell = cell or (5.1, 6.3, 7.2, 90.0, 104.0, 90.0)
    atoms = [Atom(label="Mn1", species="Mn", x=P(x[0]), y=P(x[1]), z=P(x[2]), biso=P(0.4),
                  moment=Moment.from_values(moment, "Mn3+"))]
    if both:
        # ε·det(R)·R of 2' about b is diag(+1, −1, +1)
        atoms.append(Atom(label="Mn2", species="Mn", x=P(-x[0]), y=P(x[1]), z=P(-x[2]),
                          biso=P(0.4), moment=Moment.from_values(
                              (moment[0], -moment[1], moment[2]), "Mn3+")))
    return Phase(name="p", space_group=space_group, atoms=atoms,
                 cell=Cell(**{n: P(v) for n, v in zip(
                     ("a", "b", "c", "alpha", "beta", "gamma"), cell, strict=True)}),
                 magnetic_symmetry=MagneticSymmetry(operations=list(operations)), **kw)


def test_a_rotated_copy_follows_in_every_row():
    """Gallego et al. (2012), eq. (3), by hand: m′ = ε·det(R)·R·m and x′ = R·x."""
    ref = _refinement(_two_fold())
    assert set(_tied(ref)) == {f"phases.0.atoms.1.{r}" for r in (
        "dof.0", "dof.1", "dof.2", "occ", "biso",
        "moment.dof0", "moment.dof1", "moment.dof2")}
    ref.set_values({"phases.0.atoms.0.dof.0": 0.011, "phases.0.atoms.0.dof.1": -0.007,
                    "phases.0.atoms.0.dof.2": 0.004, "phases.0.atoms.0.occ": 0.83,
                    "phases.0.atoms.0.moment.dof0": 3.1,
                    "phases.0.atoms.0.moment.dof1": 0.9,
                    "phases.0.atoms.0.moment.dof2": -0.4})
    a, b = ref.structure.phases[0].atoms
    np.testing.assert_allclose((a.x.value, a.y.value, a.z.value), (0.141, 0.203, 0.344),
                               atol=1e-12)
    np.testing.assert_allclose((b.x.value, b.y.value, b.z.value), (-0.141, 0.203, -0.344),
                               atol=1e-12)
    assert b.occ.value == 0.83
    ma, mb = np.array(a.moment.values()), np.array(b.moment.values())
    np.testing.assert_allclose(mb, ma * (1.0, -1.0, 1.0), atol=1e-12)
    assert abs(ma).min() > 0.05             # all three components are at stake


def test_the_magnetic_group_ties_and_fixes_the_cell():
    """P 1 leaves six cell parameters free and 2' fixes α and γ; a = b under a
    primed four-fold.  Each has the nuclear group alone as its control."""
    def held(phase):
        rows = {r.path.rsplit(".", 1)[1]: r for r in _refinement(phase).parameters()
                if r.path.startswith("phases.0.cell.")}
        return ({k for k, r in rows.items() if r.locked},
                {k: r.tie.terms[0][0].rsplit(".", 1)[1]
                 for k, r in rows.items() if r.tie is not None})

    assert held(_two_fold()) == ({"alpha", "gamma"}, {})
    assert held(_two_fold(operations=["x,y,z,+1"], both=False)) == (set(), {})
    square = dict(space_group="P 2 2 2", cell=(5.0, 5.0, 7.0, 90.0, 90.0, 90.0),
                  x=(0.0, 0.0, 0.0), both=False)
    unprimed = ["x,y,z,+1", "-x,-y,z,+1", "x,-y,-z,-1", "-x,y,-z,-1"]
    fourfold = ["-y,x,z,+1", "y,-x,z,+1", "y,x,-z,-1", "-y,-x,-z,-1"]
    right = {"alpha", "beta", "gamma"}
    assert held(_two_fold(operations=unprimed, moment=(0.0, 0.0, 2.0), **square)) == (right, {})
    assert held(_two_fold(operations=unprimed + fourfold, moment=(0.0, 0.0, 2.0),
                          **square)) == (right, {"b": "a"})


def test_the_origin_is_held_only_where_the_whole_group_lets_it_float():
    """P 1 floats along all three axes; under 2' only b is left, and under a
    primed inversion none.  A hold there would take a real coordinate."""
    def origin_held(phase):
        return {r.path for r in _refinement(phase).parameters()
                if r.held and ".dof." in r.path and ".moment." not in r.path}

    assert len(origin_held(_two_fold(operations=["x,y,z,+1"], both=False,
                                     floating_origin="hold"))) == 3
    assert origin_held(_two_fold(floating_origin="hold")) == {"phases.0.atoms.0.dof.1"}
    inverted = _two_fold(operations=["x,y,z,+1", "-x,-y,-z,-1"], floating_origin="hold")
    b = inverted.atoms[1]
    b.y.value = -b.y.value
    b.moment = Moment.from_values([-v for v in inverted.atoms[0].moment.values()], "Mn3+")
    assert origin_held(inverted) == set()


# ------------------------------------------------------------------ the frames

def test_a_copys_frame_is_its_sources_carried():
    phase = _two_fold()
    frames = moment_frames(phase)
    np.testing.assert_array_equal(frames[1], frames[0] * (1.0, -1.0, 1.0))


def test_a_source_moves_to_its_principal_chart_and_its_copy_goes_with_it():
    """The table commits |m| ≥ 0.  A source that could not move because a copy
    follows it would keep a negative modulus; one that moved alone would leave
    the copy's moment behind."""
    structure = Structure(phases=[_two_fold()])
    table = ParameterTable(structure, _instrument())
    free = [f"phases.0.atoms.0.moment.dof{k}" for k in range(3)]
    table.set_vary(free, True)
    theta = table.x0()
    names = list(table.free_paths)
    theta[names.index(free[0])] *= -1.0
    assert theta[names.index(free[0])] < 0.0
    table.commit(theta)
    after = {e.path: e.value for e in table.entries}
    assert after[free[0]] > 0.0
    # both moments reversed, as the step to −|m| said, in the new chart
    for j, atom in enumerate(structure.phases[0].atoms):
        for c, start in zip("xyz", atom.moment.values(), strict=True):
            path = f"phases.0.atoms.{j}.moment.crystalaxis_{c}"
            assert after[path] == pytest.approx(-start, abs=1e-12)
    for k in range(3):
        assert after[f"phases.0.atoms.1.moment.dof{k}"] == after[free[k]]


# ----------------------------------------------------------- which atom copies

def test_a_shared_site_pairs_each_species_with_itself():
    """Two species on one site: position alone cannot say which copy is whose.

    ``magnetic_supercell`` refuses a shared site, so this is a list a caller
    wrote, with the second coset's species in the other order.
    """
    mn1, mn2, *oxygen = _child(2.0).atoms
    fe1, fe2 = (a.model_copy(deep=True, update={
        "label": a.label.replace("Mn", "Fe"), "species": "Fe",
        "occ": P(0.3),
        "moment": a.moment.model_copy(update={"ion": "Fe3+"})}) for a in (mn1, mn2))
    for a in (mn1, mn2):
        a.occ.value = 0.7
    phase = _child(2.0).model_copy(update={"atoms": [mn1, fe1, fe2, mn2, *oxygen]})
    label = [a.label for a in phase.atoms]
    copies = magnetic_site_ties(phase).copies
    assert {(label[c.source], label[n]) for n, c in copies.items()} == {
        ("Mn1_1", "Mn1_2"), ("Fe1_1", "Fe1_2"), ("O1_1", "O1_2")}
    ref = _refinement(phase)
    ref.set_values({"phases.0.atoms.0.occ": 0.6})
    assert [a.occ.value for a in ref.structure.phases[0].atoms[:4]] == [0.6, 0.3, 0.3, 0.6]


@pytest.mark.parametrize("crossed", [False, True])
def test_two_atoms_of_one_species_on_one_site_keep_their_own_copies(crossed):
    """A site split between two rows of one species: neither position nor
    species says which copy is whose, and the occupancies and Biso do."""
    phase = _two_fold()
    o = [Atom(label=f"O{i}{side}", species="O", x=P(s * 0.31), y=P(0.62), z=P(s * 0.17),
              occ=P(occ), biso=P(b))
         for side, s in (("a", 1.0), ("b", -1.0))
         for i, occ, b in ((1, 0.7, 0.5), (2, 0.3, 0.9))]
    if crossed:
        o[2], o[3] = o[3], o[2]
    phase = phase.model_copy(update={"atoms": [*phase.atoms, *o]})
    label = [a.label for a in phase.atoms]
    copies = magnetic_site_ties(phase).copies
    assert {label[n]: label[c.source] for n, c in copies.items()} == {
        "Mn2": "Mn1", "O1b": "O1a", "O2b": "O2a"}
    ref = _refinement(phase)
    ref.set_values({"phases.0.atoms.3.occ": 0.2})
    assert {a.label: a.occ.value for a in ref.structure.phases[0].atoms[2:]} == {
        "O1a": 0.7, "O2a": 0.2, "O1b": 0.7, "O2b": 0.2}


def test_a_group_the_atoms_do_not_have_ties_nothing_where_nothing_reads_it():
    """Without a moment the forward model reads no magnetic group and nothing
    checks it, so a list it is no symmetry of builds the table it always did."""
    child = _child(2.0)
    bare = child.model_copy(update={"atoms": [
        a.model_copy(deep=True, update={"moment": None}) for a in child.atoms]})
    assert set(magnetic_site_ties(bare).copies) == {1, 3}
    bare.atoms[3].biso.value += 0.2
    assert magnetic_site_ties(bare) is None


# ------------------------------------------------------------------ the tensors

U = (0.010, 0.014, 0.018, 0.002, -0.003, 0.001)
#: R·U·Rᵀ for R = diag(−1, 1, −1): the 12 and 23 elements change sign
U_ROTATED = (0.010, 0.014, 0.018, -0.002, -0.003, -0.001)


def _with_tensors(first, second) -> Phase:
    """The Mn pair and an O pair the same two-fold relates, the O with these
    tensors: a moment and a tensor on one atom are refused by the schema."""
    phase = _two_fold()
    oxygen = [Atom(label=label, species="O", x=P(s * 0.31), y=P(0.62), z=P(s * 0.17),
                   aniso=None if u is None else AnisoU.from_values(u))
              for label, s, u in (("O1", 1.0, first), ("O2", -1.0, second))]
    return phase.model_copy(update={"atoms": [*phase.atoms, *oxygen]})


def test_a_copys_tensor_is_its_sources_rotated():
    ref = _refinement(_with_tensors(U, U_ROTATED))
    assert {f"phases.0.atoms.3.adp.{k}" for k in range(6)} <= set(_tied(ref))
    assert "phases.0.atoms.3.biso" not in _tied(ref)        # the tensor owns it
    ref.set_values({r.path: r.value * 1.5 for r in ref.parameters()
                    if r.path.startswith("phases.0.atoms.2.adp.")})
    a, b = ref.structure.phases[0].atoms[2:]
    np.testing.assert_allclose(a.aniso.values(), np.multiply(U, 1.5), atol=1e-12)
    np.testing.assert_allclose(b.aniso.values(), np.multiply(U_ROTATED, 1.5), atol=1e-12)


@pytest.mark.parametrize("tensors, words", [
    ((U, None), "'O1' and 'O2'.*only 'O1' has an anisotropic"),
    ((U, U), "tensor of 'O2'.*does not follow atom 'O1'"),
], ids=["one copy only", "not rotated"])
def test_tensors_that_contradict_the_group_are_refused_naming_both(tensors, words):
    with pytest.raises(ValueError, match=words):
        _refinement(_with_tensors(*tensors)).parameters()


# -------------------------------------------------------- the mode amplitudes

def _on_modes(vectors, amplitudes) -> Phase:
    """The two-fold pair without moments, moved by hand-written modes."""
    phase = _two_fold(x=(0.13, 0.21, 0.34))
    base = [(a.x.value, a.y.value, a.z.value) for a in phase.atoms]
    atoms = []
    for j, a in enumerate(phase.atoms):
        at = np.array(base[j]) + sum(
            (amp * np.array(v[j]) for v, amp in zip(vectors, amplitudes, strict=True)),
            np.zeros(3))
        atoms.append(a.model_copy(update={"moment": None, "x": P(at[0]), "y": P(at[1]),
                                          "z": P(at[2])}))
    record = DistortionModes(
        parent_space_group="P 1", transform="a,b,c;0,0,0",
        reference_cell=phase.cell.lengths_angles(), base=base,
        modes=[DistortionMode(irrep="GM1", k=("0", "0", "0"), isotropy_group="P1 (1)",
                              index=i, site="Mn", parent_invariant=True, vectors=v,
                              amplitude=P(amp, unit="A"))
               for i, (v, amp) in enumerate(zip(vectors, amplitudes, strict=True))])
    return phase.model_copy(update={"atoms": atoms, "distortion_modes": record})


V = 0.1
#: two modes each moving one atom of the pair along a: the two-fold wants
#: opposite displacements, so the second amplitude is minus twice the first,
#: its vector being half as long
ONE_EACH = [[(V, 0.0, 0.0), (0.0, 0.0, 0.0)], [(0.0, 0.0, 0.0), (V / 2, 0.0, 0.0)]]
#: both atoms the same way along a (forbidden), and opposite ways (allowed)
IN_AND_OUT = [[(V, 0.0, 0.0), (V, 0.0, 0.0)], [(V, 0.0, 0.0), (-V, 0.0, 0.0)]]


def _amplitude_rows(phase):
    table = ParameterTable(Structure(phases=[phase]), _instrument())
    path = "phases.0.distortion_modes.modes.{}.amplitude"
    return [table.entries[table._paths[path.format(i)]] for i in range(2)]


def test_amplitudes_the_group_relates_are_tied_and_a_forbidden_one_is_fixed():
    first, second = _amplitude_rows(_on_modes(ONE_EACH, (0.05, -0.10)))
    assert first.tie is None and not first.locked
    (source, scale), = second.tie.terms
    assert source == first.path and scale == pytest.approx(-2.0, abs=1e-12)
    forbidden, allowed = _amplitude_rows(_on_modes(IN_AND_OUT, (0.0, 0.05)))
    assert forbidden.locked and forbidden.value == 0.0
    assert allowed.tie is None and not allowed.locked


def test_an_amplitude_the_group_forbids_is_refused_by_name():
    phase = _on_modes(IN_AND_OUT, (0.03, 0.05))
    with pytest.raises(ValueError, match=r"modes\.0\.amplitude = 0\.03.*forbids that mode"):
        ParameterTable(Structure(phases=[phase]), _instrument())


# -------------------------------------------------- what a caller declared too

def test_a_saved_tie_that_says_the_same_goes_quietly_and_another_is_named():
    """A project saved when these ties were the caller's to declare carries
    them.  One that says what the group says is dropped without a word; one
    that says otherwise is reported, as any user tie symmetry outranks is."""
    from rietx.schemas.history import TieSpec

    ref = _refinement(_start())
    same = {"phases.0.atoms.1.moment.dof0": TieSpec(
                terms=[("phases.0.atoms.0.moment.dof0", -1.0)]),
            "phases.0.atoms.1.biso": TieSpec(terms=[("phases.0.atoms.0.biso", 1.0)])}
    ref._ties = dict(same)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        ref.parameters()
    ref._ties = {**same, "phases.0.atoms.3.biso": TieSpec(
        terms=[("phases.0.atoms.2.biso", 0.5)])}
    with pytest.warns(UserWarning, match=r"atoms\.3\.biso \(now tied by symmetry"):
        ref.parameters()


def test_replaying_a_node_saved_with_the_callers_own_ties_keeps_the_group():
    """A node recorded before the table derived these ties holds the moment's
    as −1 times its source, in the copy's own frame.  Applied over the group's
    it would turn the copy's moment into the forbidden, ferromagnetic one."""
    from rietx.refine import replay
    from rietx.schemas.history import TieSpec

    data = _simulate(SEED)
    ref = rx.Refinement(Structure(phases=[_start()]), _instrument())
    ref.fit(data, plan="magnetic_structural", telemetry=False)
    tree, head = ref.history, ref.history.order[-1]
    plain = replay(tree, head, data)
    tree.nodes[head].state.ties["phases.0.atoms.1.moment.dof0"] = TieSpec(
        terms=[("phases.0.atoms.0.moment.dof0", -1.0)])
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        again = replay(tree, head, data)
    assert again.statistics.rwp == plain.statistics.rwp
    np.testing.assert_array_equal(again.y_calc, plain.y_calc)


def test_a_copy_is_refused_a_second_source():
    ref = _refinement(_start())
    with pytest.raises(ValueError, match="symmetry"):
        ref.tie("phases.0.atoms.1.biso", "phases.0.atoms.2.biso")


# ----------------------------------------------- joint fits, and the solve's

def test_a_joint_table_holds_the_ties_too():
    structure = Structure(phases=[_start()])
    data = _simulate(SEED)
    joint = rx.JointRefinement(structure, [_instrument(), _instrument()])
    joint.fit([data, data], plan="magnetic_structural", telemetry=False)
    phase = joint.fitted_structures[0].phases[0]
    mn1, mn2, o1, o2 = phase.atoms
    assert mn1.biso.value == mn2.biso.value and o1.biso.value == o2.biso.value
    np.testing.assert_allclose(mn2.moment.values(), np.negative(mn1.moment.values()),
                               atol=1e-12)
    assert mn1.biso.value != _start().atoms[0].biso.value       # it was fitted


def test_a_solve_holds_the_nuclear_reference_to_the_trials_structure():
    """ΔBIC charges the moments alone, so the trial and its reference must
    have the same structural columns.  A trial with its copies tied beside a
    reference with them free is not nested, and the solve says so in a caveat."""
    data = _simulate(SEED)
    nuclear = rx.Refinement(Structure(phases=[_parent()]), _instrument())
    nuclear.fit(data, plan="mccusker_default", telemetry=False)
    solution = rx.solve_magnetic(nuclear, data, sites=["Mn1"], ion="Mn3+",
                                 k=(0, 0, "1/2"))
    assert solution.verdict == "solved"
    assert not [c for c in solution.caveats if "nuclear reference but only" in c]
    phase = solution.best._structure.phases[0]
    biso = {a.label: a.biso.value for a in phase.atoms}
    assert biso["Mn1_1"] == biso["Mn1_2"] and biso["O1_1"] == biso["O1_2"]
