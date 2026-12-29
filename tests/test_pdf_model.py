"""G(r) from a structure: pairs, widths and the forward model (#192).

The oracle builds the crystal atom by atom from gemmi's operations and sums
over every pair, with no symmetry used after that.
"""

from __future__ import annotations

import gemmi
import numpy as np
import pytest

from rietx._atom_paths import base as atom_base
from rietx.crystallography.neutron import b_coh
from rietx.model import forward_pdf, rows
from rietx.model.forward_pdf import TAIL, compile_pdf_model
from rietx.params.pdf import PDFParameterTable
from rietx.params.vector import ParameterTable
from rietx.schemas.common import Parameter
from rietx.schemas.instrument import Instrument
from rietx.schemas.pdf import (
    AdditiveBroadening,
    GaussianEnvelope,
    MultiplicativeBroadening,
    PDFData,
    PDFInstrument,
    PDFTerms,
)
from rietx.schemas.structure import (
    AnisoU,
    Atom,
    BondRestraint,
    Cell,
    Moment,
    Phase,
    Structure,
    ValueRestraint,
)

P = Parameter
#: The parameter of each kind of broadening.
BROADENING = {"multiplicative": "qbroad", "additive": "dq_over_q"}


def _broad(kind, value, **kw):
    how = (MultiplicativeBroadening(qbroad=P(value=value, **kw)) if kind == "multiplicative"
           else AdditiveBroadening(dq_over_q=P(value=value, **kw)))
    return how


def _phase(sg, cell, atoms, **kw):
    names = ("a", "b", "c", "alpha", "beta", "gamma")
    return Phase(name="p", space_group=sg,
                 cell=Cell(**{n: P(value=v) for n, v in zip(names, cell, strict=True)}),
                 atoms=[Atom(label=f"{sp}{k}", species=sp, occ=P(value=occ), biso=P(value=biso),
                             **{c: P(value=v) for c, v in zip("xyz", xyz, strict=True)}, aniso=u)
                        for k, (sp, xyz, occ, biso, u) in enumerate(atoms)], **kw)


# Unrelated groups: centred cubic with a site of every kind, hexagonal axes,
# rhombohedral, monoclinic, triclinic, no symmetry, and two disordered sites.
CRYSTALS = {
    "pyrochlore": ("F d -3 m :2", (10.2, 10.2, 10.2, 90, 90, 90), [
        ("Y", (.5, .5, .5), 1, .4, None), ("Ti", (0, 0, 0), 1, .3, None),
        ("O", (.33, .125, .125), 1, .6, None), ("O", (.375, .375, .375), .9, .7, None)]),
    # the oxygen where many unrelated pairs are equally long
    "regular pyrochlore": ("F d -3 m :2", (10.2, 10.2, 10.2, 90, 90, 90), [
        ("Y", (.5, .5, .5), 1, .4, None), ("Ti", (0, 0, 0), 1, .3, None),
        ("O", (.375, .125, .125), 1, .6, None)]),
    "wurtzite": ("P 63 m c", (3.25, 3.25, 5.2, 90, 90, 120), [
        ("Zn", (1 / 3, 2 / 3, 0), 1, .5, AnisoU.from_values((.007, .007, .010, .0035, 0, 0))),
        ("O", (1 / 3, 2 / 3, .382), 1, .5, None)]),
    "corundum": ("R -3 c :H", (4.76, 4.76, 12.99, 90, 90, 120), [
        ("Al", (0, 0, .3522), 1, .25, None), ("O", (.3063, 0, .25), 1, .3, None)]),
    "monoclinic": ("P 1 21/c 1", (5.15, 5.2, 5.32, 90, 99.2, 90), [
        ("Zr", (.275, .04, .208), 1, .4,
         AnisoU.from_values((.004, .006, .005, .0005, .001, -.0004))),
        ("O", (.07, .332, .345), 1, .6, None), ("O", (.45, .757, .479), 1, .6, None)]),
    "triclinic": ("P -1", (4.1, 5.3, 6.2, 81, 97, 104), [
        ("Ti", (.11, .23, .37), 1, .5,
         AnisoU.from_values((.005, .008, .006, .001, -.0007, .0009))),
        ("O", (0, .5, .5), 1, .8, None)]),
    # bonds of 1.24 Å under a broad peak, which reaches below r = 0
    "loose dimer": ("P 1", (4.2, 4.6, 5.1, 88, 95, 91), [
        ("N", (-.1, .02, 1.1), 1, 9., None), ("O", (.15, .15, 1.2), .8, 7., None)]),
    # an oxygen in two halves 0.41 Å apart, one of which is there at a time
    "split site": ("P -1", (4.1, 5.3, 6.2, 90, 90, 90), [
        ("Ti", (.11, .23, .37), 1, .5, None), ("O", (.05, .5, 0), .5, .8, None),
        ("O", (.45, .5, .7), 1, .8, None)]),
    "shared site": ("P m -3 m", (3.9, 3.9, 3.9, 90, 90, 90), [
        ("La", (0, 0, 0), .7, .4, None), ("Sr", (0, 0, 0), .3, .4, None),
        ("Mn", (.5, .5, .5), 1, .3, None),
        ("O", (.5, .5, 0), 1, .7, AnisoU.from_values((.009, .009, .005, 0, 0, 0)))]),
}


def _grid(rmax=12.0, dr=0.02, rmin=0.0):
    return np.arange(round(rmin / dr), round(rmax / dr) + 1) * dr


def _data(r, g=None, **record):
    return PDFData(r=list(r), g=list(np.zeros(len(r)) if g is None else g), record=record)


def _compile(phase, r=None, instrument=None, change=None, **kw):
    """A model compiled at the phase's own values, and the values to evaluate
    it at: ``change`` moves free parameters after the compile."""
    st = Structure(phases=[phase])
    ins = instrument or PDFInstrument(kind="pdf_neutron")
    table = PDFParameterTable(st, ins)
    values = table.decode(table.x0())
    model = compile_pdf_model(st, ins, _data(_grid() if r is None else r), values=values, **kw)
    if change:
        assert set(table.set_vary(list(change), True)) == set(change)
        names = [e.path for e in table.entries if e.vary]
        theta = table.x0().copy()
        for path, by in change.items():
            theta[names.index(path)] += by
        values = table.decode(theta)
    return model, values


def _basis(values):
    a, b, c = (values[f"phases.0.cell.{n}"] for n in "abc")
    al, be, ga = (np.radians(values[f"phases.0.cell.{n}"]) for n in ("alpha", "beta", "gamma"))
    cx = c * np.cos(be)
    cy = c * (np.cos(al) - np.cos(be) * np.cos(ga)) / np.sin(ga)
    return np.array([[a, b * np.cos(ga), cx], [0, b * np.sin(ga), cy],
                     [0, 0, np.sqrt(c * c - cx * cx - cy * cy)]])


def _crystal(phase, values):
    """Every atom of the cell: (site, fractional position, Cartesian U)."""
    m = _basis(values)
    rec = np.linalg.norm(np.linalg.inv(m), axis=1)
    out = []
    for j, atom in enumerate(phase.atoms):
        base = atom_base(0, phase.atoms, j)
        x = np.array([values[f"{base}.{c}"] for c in "xyz"])
        if atom.aniso is None:
            u = np.eye(3) * values[f"{base}.biso"] / (8 * np.pi**2)
        else:
            v = [values[f"{base}.u{ij}"] for ij in ("11", "22", "33", "12", "13", "23")]
            u = np.array([[v[0], v[3], v[4]], [v[3], v[1], v[5]], [v[4], v[5], v[2]]])
            u = m @ (u * np.outer(rec, rec)) @ m.T
        seen = []
        for op in gemmi.SpaceGroup(phase.space_group).operations():
            rot, tran = np.array(op.rot) / op.DEN, np.array(op.tran) / op.DEN
            y = (rot @ x + tran) % 1.0
            if any(np.abs((y - s + .5) % 1 - .5).max() < 1e-3 for s in seen):
                continue
            seen.append(y)
            turn = m @ rot @ np.linalg.inv(m)
            out.append((j, y, turn @ u @ turn.T))
    return out, m


def _all_pairs(phase, values, radius):
    """(site i, site j, distance, σ′²) of every pair starting in one cell."""
    atoms, m = _crystal(phase, values)
    n = np.ceil(radius * np.linalg.norm(np.linalg.inv(m), axis=1)).astype(int) + 1
    shift = np.array([[a, b, c] for a in range(-n[0], n[0] + 1) for b in range(-n[1], n[1] + 1)
                      for c in range(-n[2], n[2] + 1)])
    i, j, d, s = [], [], [], []
    for (ia, xa, ua) in atoms:
        for (ib, xb, ub) in atoms:
            v = (xb - xa + shift) @ m.T
            dist = np.linalg.norm(v, axis=1)
            keep = (dist > .7) & (dist <= radius)    # nearer than a bond: alternatives
            v, dist = v[keep], dist[keep]
            i += [ia] * len(dist)
            j += [ib] * len(dist)
            d.append(dist)
            s.append(np.einsum("ka,ab,kb->k", v, ua + ub, v) / dist**2)
    return np.array(i), np.array(j), np.concatenate(d), np.concatenate(s), atoms, m


def _g(phase, values, r, shape="debye", past=3.0):
    """G(r) summed over every pair, with the formulas written out."""
    i, j, d, s, atoms, m = _all_pairs(phase, values, r[-1] + past)
    site = [a[0] for a in atoms]
    occ = np.array([values[atom_base(0, phase.atoms, k) + ".occ"] for k in range(len(phase.atoms))])
    b = np.array([b_coh(a.species) for a in phase.atoms])
    n = occ[site].sum()
    mean = (occ * b)[site].sum() / n
    get = lambda k, v: values.get(f"phases.0.pdf.{k}", v)  # noqa: E731
    var = s * (1 - get("delta1", 0) / d - get("delta2", 0) / d**2
               + (values.get("instrument.broadening.qbroad", 0) * d) ** 2)
    if phase.pdf is not None and phase.pdf.rcut is not None:
        var = np.where(d < phase.pdf.rcut, var * get("sratio", 1) ** 2, var)
    var = var + (values.get("instrument.broadening.dq_over_q", 0) * d) ** 2
    w = (occ * b)[i] * (occ * b)[j] / (n * mean**2) / np.sqrt(2 * np.pi * var)
    g = np.zeros(len(r))
    for lo in range(0, len(d), 4000):
        k = slice(lo, lo + 4000)
        up = np.exp(-(r[:, None] - d[k]) ** 2 / (2 * var[k]))
        if shape == "debye":
            down = np.exp(-(r[:, None] + d[k]) ** 2 / (2 * var[k]))
            g += ((up - down) * w[k] / d[k]).sum(axis=1)
        else:
            g += np.divide((up * w[k]).sum(axis=1), r, out=np.zeros(len(r)), where=r > 0)
    g -= 4 * np.pi * r * n / np.linalg.det(m)
    g *= np.exp(-(r * values["instrument.envelope.qdamp"]) ** 2 / 2)
    if "phases.0.pdf.spdiameter" in values:
        x = np.minimum(r / values["phases.0.pdf.spdiameter"], 1)
        g *= 1 - 1.5 * x + .5 * x**3
    return g * values["instrument.scale"]


def _relative(a, b):
    return np.sqrt(((a - b) ** 2).mean() / (b**2).mean())


# --------------------------------------------------------------- the pairs
@pytest.mark.parametrize("name", CRYSTALS)
def test_every_pair_is_counted_from_both_ends(name):
    phase = _phase(*CRYSTALS[name])
    model, _ = _compile(phase)
    counts = np.zeros((len(phase.atoms),) * 2, dtype=int)
    np.add.at(counts, (model.pairs.i, model.sites.of[model.pairs.image]), model.pairs.count)
    assert counts.sum() > 0
    assert (counts == counts.T).all()


@pytest.mark.parametrize("name, change", [
    ("pyrochlore", {"phases.0.atoms.O2.dof.0": .012, "phases.0.cell.a": .03}),
    ("regular pyrochlore", {"phases.0.atoms.O2.dof.0": .012}),
    ("wurtzite", {"phases.0.atoms.O1.dof.0": .01, "phases.0.cell.c": -.04}),
    ("corundum", {"phases.0.atoms.Al0.dof.0": .003, "phases.0.atoms.O1.dof.0": -.01}),
    ("monoclinic", {"phases.0.atoms.O1.dof.1": .02, "phases.0.cell.beta": 1.3}),
    ("triclinic", {"phases.0.atoms.Ti0.dof.2": -.02, "phases.0.cell.gamma": .9}),
    ("shared site", {"phases.0.cell.a": .02}),
])
def test_the_frozen_rows_give_every_distance_after_the_atoms_move(name, change):
    """Each row stands for pairs that stay equal, so the list made at the start
    gives the moved crystal's distances, pair for pair."""
    phase = _phase(*CRYSTALS[name])
    for values_change in (None, change):
        model, values = _compile(phase, change=values_change)
        d, _ = model.distances_and_spreads(values)
        a, b = model.pairs.i, model.sites.of[model.pairs.image]
        safe = min(d.max(), model.radius(values).min()) - .5    # where both lists are complete
        i, j, full, *_ = _all_pairs(phase, values, safe)
        for p in range(len(phase.atoms)):
            for q in range(len(phase.atoms)):
                row = (a == p) & (b == q) & (d <= safe)
                mine = np.sort(np.repeat(d[row], model.pairs.count[row]))
                every = np.sort(full[(i == p) & (j == q)])
                np.testing.assert_allclose(mine, every, rtol=0, atol=1e-10)


@pytest.mark.parametrize("name", ["corundum", "triclinic"])
def test_the_rows_worked_on_at_once_change_no_answer(name, monkeypatch):
    """A long range is summed in blocks, to bound its memory."""
    model, values = _compile(_phase(*CRYSTALS[name]))
    whole = model.distances_and_spreads(values)
    assert len(whole[0]) < forward_pdf._ROWS
    monkeypatch.setattr(forward_pdf, "_ROWS", len(whole[0]) // 3 + 1)
    for one, blocks in zip(whole, model.distances_and_spreads(values), strict=True):
        np.testing.assert_allclose(blocks, one, rtol=1e-14, atol=0)


def test_rows_merged_by_distance_would_go_wrong_when_an_atom_moves():
    """The null arm: the same crystal with its equally long pairs in one row."""
    phase = _phase(*CRYSTALS["regular pyrochlore"])
    model, before = _compile(phase)
    d0, _ = model.distances_and_spreads(before)
    model, after = _compile(phase, change={"phases.0.atoms.O2.dof.0": .012})
    d1, _ = model.distances_and_spreads(after)
    ends = np.stack([model.pairs.i, model.sites.of[model.pairs.image], np.round(d0, 5)], axis=1)
    _, first, back = np.unique(ends, axis=0, return_index=True, return_inverse=True)
    assert np.abs(d1[first][back.ravel()] - d1).max() > 0.05


def test_a_rounded_coordinate_keeps_its_orbit_whole():
    """0.3333 is not 1/3: the pairs of one orbit still get one length."""
    sg, cell, atoms = CRYSTALS["wurtzite"]
    rounded = [(sp, tuple(round(v, 4) for v in xyz), *rest) for sp, xyz, *rest in atoms]
    exact, v = _compile(_phase(sg, cell, atoms))
    model, w = _compile(_phase(sg, cell, rounded))
    np.testing.assert_allclose(model.distances_and_spreads(w)[0],
                               exact.distances_and_spreads(v)[0], atol=1e-9)


def test_a_pair_across_a_lattice_boundary_is_found_from_any_branch():
    """The same crystal with its atoms written in other cells."""
    sg, cell, atoms = CRYSTALS["corundum"]
    moved = [(sp, tuple(v + n for v, n in zip(xyz, (2, -1, 3), strict=True)), *rest)
             for sp, xyz, *rest in atoms]
    (a, u), (b, v) = _compile(_phase(sg, cell, atoms)), _compile(_phase(sg, cell, moved))
    np.testing.assert_allclose(b.evaluate(v), a.evaluate(u), rtol=0, atol=1e-10)


@pytest.mark.parametrize("name", ["wurtzite", "triclinic", "shared site"])
def test_a_doubled_cell_has_the_same_g(name):
    """G(r) belongs to the crystal and not to the cell it is written in."""
    phase = _phase(*CRYSTALS[name])
    model, values = _compile(phase)
    atoms, _ = _crystal(phase, values)
    cell = [values[f"phases.0.cell.{n}"] for n in ("a", "b", "c", "alpha", "beta", "gamma")]
    big = Structure(phases=[_phase("P 1", (cell[0], cell[1], 2 * cell[2], *cell[3:]), [
        (phase.atoms[j].species, (y[0], y[1], (y[2] + k) / 2), phase.atoms[j].occ.value,
         0.4, None) for j, y, _ in atoms for k in (0, 1)])])
    small = Structure(phases=[phase.model_copy(deep=True)])
    for atom in small.phases[0].atoms:
        atom.aniso, atom.biso = None, P(value=.4)
    curves = []
    for st in (small, big):
        model, values = _compile(st.phases[0])
        curves.append(model.evaluate(values))
    assert _relative(curves[1], curves[0]) < 1e-10


def test_a_cell_that_shrinks_brings_pairs_the_list_lacks():
    phase = _phase(*CRYSTALS["wurtzite"])
    model, values = _compile(phase)
    assert model.missing_pairs(values) == 0
    model, values = _compile(phase, change={"phases.0.cell.a": -.15})
    assert model.missing_pairs(values) > 0
    short = _phase("P 63 m c", (3.10, 3.10, 5.2, 90, 90, 120), CRYSTALS["wurtzite"][2])
    again, now = _compile(short)
    assert again.missing_pairs(now) == 0


def test_a_broad_atom_lists_its_own_pairs_further_and_no_others():
    """One radius for all lists every pair of the crystal as far as the broadest atom's."""
    atoms = [("Zn", (0, 0, 0), 1, .4, None), ("O", (.5, .5, .4), 1, .4, None),
             ("O", (.5, .1, .8), 1, 60., None)]
    phase = _phase("P 1", (4, 4.4, 5.1, 90, 90, 90), atoms)
    model, values = _compile(phase)
    d, _ = model.distances_and_spreads(values)
    broad = (model.pairs.i == 2) | (model.sites.of[model.pairs.image] == 2)
    still, _ = _compile(_phase("P 1", (4, 4.4, 5.1, 90, 90, 90), [
        *atoms[:2], ("O", (.5, .1, .8), 1, .4, None)]))
    assert d[broad].max() > d[~broad].max() + 5
    among = (still.pairs.i != 2) & (still.sites.of[still.pairs.image] != 2)
    assert (~broad).sum() == among.sum()
    assert _relative(model.evaluate(values), _g(phase, values, model.r, past=14.0)) < 1e-10


@pytest.mark.parametrize("kind, value", [("multiplicative", .05), ("additive", .01)])
def test_the_radius_reaches_the_last_tail(kind, value):
    ins = PDFInstrument(kind="pdf_neutron", broadening=_broad(kind, value))
    model, values = _compile(_phase(*CRYSTALS["corundum"]), instrument=ins)
    d, s = model.distances_and_spreads(values)
    sigma = np.sqrt(model.variances(values, d, s))
    far = d > model.r[-1]
    assert far.any()
    reach = model.radius(values)[model.pairs.i, model.sites.of[model.pairs.image]]
    assert (reach >= model.r[-1] + 8.4 * sigma)[far].all()
    # each radius is where the tail of a pair that far ends on the last point
    u = np.array([values[f"{base}.biso"] for base in model.atom_bases]) / (8 * np.pi**2)
    both, out = u[:, None] + u, model.radius(values)
    var = (both * (1 + (value * out) ** 2) if kind == "multiplicative"
           else both + (value * out) ** 2)
    np.testing.assert_allclose((out - model.r[-1]) ** 2, TAIL**2 * var, rtol=1e-9)
    assert (out > model.r[-1]).all()
    wide = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(sratio=P(value=2.), rcut=40.))
    model, values = _compile(wide)
    assert _relative(model.evaluate(values), _g(wide, values, model.r)) < 1e-10
    with pytest.raises(ValueError, match=f"{BROADENING[kind]} = 5.* every pair of the crystal "
                                         f"reaches.* smaller {BROADENING[kind]}"):
        _compile(_phase(*CRYSTALS["corundum"]), instrument=PDFInstrument(
            kind="pdf_neutron", broadening=_broad(kind, 5.)))


# --------------------------------------------------------------- the function
@pytest.mark.parametrize("how", [("multiplicative", .02), ("additive", .01)])
@pytest.mark.parametrize("shape", ["debye", "pdffit"])
@pytest.mark.parametrize("name", CRYSTALS)
def test_g_is_the_sum_over_every_pair(name, shape, how):
    ins = PDFInstrument(kind="pdf_neutron", scale=P(value=1.7), broadening=_broad(*how),
                        envelope=GaussianEnvelope(qdamp=P(value=.04)))
    phase = _phase(*CRYSTALS[name], pdf=PDFTerms(
        delta1=P(value=.3), delta2=P(value=.8), spdiameter=P(value=30.)))
    r = _grid()
    model, values = _compile(phase, r, ins, change={"phases.0.cell.a": .01}, peak_shape=shape)
    mine, full = model.evaluate(values), _g(phase, values, r, shape)
    assert _relative(mine, full) < 1e-10
    assert mine[0] == 0.0


def test_sratio_narrows_the_pairs_inside_rcut_only():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(sratio=P(value=.7), rcut=2.6))
    r = _grid()
    model, values = _compile(phase, r)
    assert _relative(model.evaluate(values), _g(phase, values, r)) < 1e-10
    plain, v = _compile(_phase(*CRYSTALS["corundum"]), r)
    changed = np.abs(plain.evaluate(v) - model.evaluate(values)) > 1e-8
    assert changed[r < 2.6].any() and not changed[r > 3.5].any()


def test_the_instruments_width_is_not_scaled_by_sratio():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(sratio=P(value=.7), rcut=6.))
    r, ins = _grid(), PDFInstrument(kind="pdf_neutron", broadening=_broad("additive", .02))
    model, values = _compile(phase, r, ins)
    assert _relative(model.evaluate(values), _g(phase, values, r)) < 1e-10


def test_the_two_broadenings_agree_for_one_site_and_for_no_other_crystal():
    """a = Q_broad·√(2U): 2U is the variance of a pair, and U the one of an atom."""
    def curve(sites, how, r):
        phase = _phase("F m -3 m" if len(sites) > 1 else "F d -3 m :1",
                       (5.43,) * 3 + (90,) * 3, [
                           (sp, xyz, 1, 8 * np.pi**2 * u, None) for sp, xyz, u in sites])
        model, values = _compile(phase, r, PDFInstrument(kind="pdf_neutron",
                                                         broadening=_broad(*how)))
        return model.evaluate(values)
    a = .0037
    silicon, u = [("Si", (0, 0, 0), .0062)], .0062
    r = np.arange(75, 3001) * .02
    add = curve(silicon, ("additive", a), r)
    assert _relative(curve(silicon, ("multiplicative", a / np.sqrt(2 * u)), r), add) < 1e-12
    assert _relative(curve(silicon, ("multiplicative", a / np.sqrt(u)), r), add) > .1
    salt, r = [("Na", (0, 0, 0), .004), ("Cl", (.5, .5, .5), .012)], np.arange(75, 2001) * .02
    add = curve(salt, ("additive", a), r)
    assert _relative(curve(salt, ("multiplicative", a / np.sqrt(2 * .008)), r), add) > .03


def test_the_additive_width_is_a_sine_smeared_over_a_relative_q():
    """sin(Qd) averaged over Q(1 + ε), ε Gaussian of standard deviation a."""
    a = .004
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(delta2=P(value=.8)))
    model, values = _compile(phase, instrument=PDFInstrument(
        kind="pdf_neutron", broadening=_broad("additive", a)))
    plain, v = _compile(phase)
    d, s = model.distances_and_spreads(values)
    added = model.variances(values, d, s) - plain.variances(v, d, s)
    x, w = np.polynomial.hermite_e.hermegauss(80)
    for k in np.argsort(d)[::200]:
        for q in (2., 11., 25.):
            smeared = (w * np.sin(q * d[k] * (1 + a * x))).sum() / w.sum()
            assert smeared == pytest.approx(
                np.sin(q * d[k]) * np.exp(-added[k] * q**2 / 2), abs=1e-12)


def test_no_broadening_and_the_multiplied_one_are_the_widths_they_were():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(delta1=P(value=.3), delta2=P(value=.8)))
    for q, how in ((0., None), (.05, _broad("multiplicative", .05))):
        model, values = _compile(phase, instrument=PDFInstrument(kind="pdf_neutron",
                                                                 broadening=how))
        d, s = model.distances_and_spreads(values)
        np.testing.assert_array_equal(model.variances(values, d, s),
                                      s * (1.0 + (q * d) ** 2 - .3 / d - .8 / d**2))


def test_a_particle_has_no_pairs_past_its_diameter():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(spdiameter=P(value=8.)))
    r = _grid()
    model, values = _compile(phase, r)
    g = model.evaluate(values)
    assert np.abs(g[r >= 8]).max() == 0 and np.abs(g[(r > 6) & (r < 8)]).max() > 0


def test_the_first_peak_holds_the_coordination_number():
    """∫ r G(r) dr + 4πρ₀ ∫ r² dr over one shell is its number of atoms."""
    model, values = _compile(_phase("F m -3 m", (3.61,) * 3 + (90,) * 3,
                                    [("Cu", (0, 0, 0), 1, .5, None)]),
                             _grid(3.2, .002), peak_shape="pdffit")
    r, g = model.r, model.evaluate(values)
    shell = (r > 2.1) & (r < 3.05)
    counted = ((r * g + 4 * np.pi * r**2 * 4 / 3.61**3)[shell]).sum() * .002
    assert counted == pytest.approx(12, abs=1e-3)


@pytest.mark.parametrize("terms, biso", [
    (PDFTerms(delta2=P(value=5.)), .4), (PDFTerms(delta1=P(value=3.)), .4), (None, 0.)])
def test_a_pair_with_no_width_is_refused_and_named(terms, biso):
    sg, cell, atoms = CRYSTALS["corundum"]
    atoms = [(sp, xyz, occ, biso, u) for sp, xyz, occ, _, u in atoms]
    with pytest.raises(ValueError, match="PDF_WIDTH_NONPOSITIVE.*pair .* at .* pairs are this narrow"):
        _compile(_phase(sg, cell, atoms, pdf=terms))


def test_the_instruments_width_does_not_hide_a_delta_too_large_for_a_bond():
    """The Al-O bond of 1.86 Å loses more than all its width to δ₂, and a = 0.05 gives back
    enough for a peak that no atoms make."""
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(delta2=P(value=3.6)))
    for a in (.01, .05):
        ins = PDFInstrument(kind="pdf_neutron", broadening=_broad("additive", a))
        with pytest.raises(ValueError, match=r"PDF_WIDTH_NONPOSITIVE: the pair .*Al0.* at 1\.8.*"
                                             "before the instrument's broadening"):
            _compile(phase, instrument=ins)
    fits = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(delta2=P(value=1.)))
    model, values = _compile(fits, instrument=ins, change={"phases.0.pdf.delta2": 2.6})
    d, spread = model.distances_and_spreads(values)
    assert model.variances(values, d, spread).min() > .01**2
    assert np.isnan(model.evaluate(values)).all()


def test_a_width_lost_after_the_compile_gives_no_curve():
    """Never a floor: a trial step to an impossible width has no finite G."""
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(delta2=P(value=1.)))
    model, values = _compile(phase, change={"phases.0.pdf.delta2": 9.})
    assert np.isnan(model.evaluate(values)).all()
    d, spread = model.distances_and_spreads(values)
    assert model.variances(values, d, spread).min() < 0


def test_an_empty_site_changes_nothing():
    """No displacement is asked of an atom that is not there."""
    sg, cell, atoms = CRYSTALS["corundum"]
    ghost = [*atoms, ("Fe", (.1, .2, .3), 0, 0., None)]
    (a, u), (b, v) = _compile(_phase(sg, cell, atoms)), _compile(_phase(sg, cell, ghost))
    np.testing.assert_allclose(b.evaluate(v), a.evaluate(u), rtol=0, atol=1e-12)


def test_a_composition_with_no_g_is_refused():
    sg, cell, atoms = CRYSTALS["corundum"]
    with pytest.raises(ValueError, match="the cell is empty"):
        _compile(_phase(sg, cell, [(sp, x, 0, b, u) for sp, x, _, b, u in atoms]))
    ti, zr = b_coh("Ti"), b_coh("Zr")
    x = zr / (zr - ti)
    with pytest.raises(ValueError, match="average to zero"):
        _compile(_phase("I m -3 m", (3.4, 3.4, 3.4, 90, 90, 90),
                        [("Ti", (0, 0, 0), x, .5, None), ("Zr", (0, 0, 0), 1 - x, .5, None)]))
    # a tenth of a percent from it there is a G(r), and a large one
    near = _phase("I m -3 m", (3.4, 3.4, 3.4, 90, 90, 90),
                  [("Ti", (0, 0, 0), x + .001, .5, None), ("Zr", (0, 0, 0), .999 - x, .5, None)])
    model, values = _compile(near, _grid(4.0))
    assert np.isfinite(model.evaluate(values)).all()


def _two(gap, occ):
    return _phase("P 1", (6., 6., 6., 90, 90, 90),
                  [("O", (0, 0, 0), occ, .5, None), ("H", (gap / 6, 0, 0), occ, .5, None)])


def test_atoms_closer_than_a_bond_are_alternatives_or_refused():
    r = _grid(1.5)
    level = lambda m: np.abs(m[0].evaluate(m[1])[r < 1.3]).max()  # noqa: E731
    assert level(_compile(_two(.76, 1.), r)) > 1        # a bond as short as H2's
    assert level(_compile(_two(.65, .5), r)) < .2       # one or the other
    with pytest.raises(ValueError, match="O0 and H1 are 0.65 Å apart.* both are there"):
        _compile(_two(.65, 1.), r)
    # two elements on one position are a solid solution, whatever they sum to
    level(_compile(_phase("P 1", (6., 6., 6., 90, 90, 90), [
        ("Ti", (0, 0, 0), .7, .5, None), ("Zr", (0, 0, 0), .35, .5, None)]), r))


def test_a_long_range_is_drawn_in_little_memory():
    """All the windows at once would hold 90 million points here."""
    import tracemalloc
    model, values = _compile(_phase(*CRYSTALS["monoclinic"]), _grid(45., .005))
    tracemalloc.start()
    model.evaluate(values)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 300e6


# --------------------------------------------------------------- the rows
def test_a_bond_restraint_adds_its_row_and_a_foreign_one_is_refused():
    phase = _phase(*CRYSTALS["corundum"], restraints=[
        BondRestraint(atom_i="Al0", atom_j="O1", target=1.80, sigma=.01)])
    model, values = _compile(phase, change={"phases.0.cell.c": .2})
    d, _ = model.distances_and_spreads(values)
    ends = model.sites.of[model.pairs.image]
    bond = d[(model.pairs.i == 0) & (ends == 1)].min()
    assert rows.n_rows(model) == model.n_points + 1
    assert model.restraint_residual(values)[0] == pytest.approx((bond - 1.80) / .01)
    phase = _phase(*CRYSTALS["corundum"], restraints=[
        ValueRestraint(path="phases.0.scale", target=1., sigma=.1)])
    with pytest.raises(ValueError, match="reads phases.0.scale, which a G"):
        _compile(phase)


def test_a_restraint_takes_the_image_nearest_at_the_values_compiled():
    """Ti goes past the midpoint of its two oxygens, and the near one is the other."""
    phase = _phase("P 4 m m", (3.9, 3.9, 4.15, 90, 90, 90),
                   [("Pb", (0, 0, 0), 1, .6, None), ("Ti", (.5, .5, .59), 1, .4, None),
                    ("O", (.5, .5, .08), 1, .6, None)],
                   restraints=[BondRestraint(atom_i="Ti1", atom_j="O2", target=1.95, sigma=.01)])
    values = _compile(phase)[1]
    for z, short in ((.59, 1.08 - .59), (.55, .55 - .08)):
        values = values | {"phases.0.atoms.Ti1.z": z}
        model = compile_pdf_model(Structure(phases=[phase]), PDFInstrument(kind="pdf_neutron"),
                                  _data(_grid()), values=values)
        assert model.restraint_residual(values)[0] == pytest.approx((short * 4.15 - 1.95) / .01)


@pytest.mark.parametrize("terms, flagged, said", [
    ({}, "sratio", "rcut is not set"), ({"rcut": 2.5}, "delta2", "hold both deltas")])
def test_a_term_flagged_in_place_is_refused_as_one_built_so_is(terms, flagged, said):
    """An assignment runs no validator, and the row is locked: the flag would do nothing."""
    phase = _phase(*CRYSTALS["wurtzite"], pdf=PDFTerms(**terms))
    getattr(phase.pdf, flagged).vary = True
    with pytest.raises(ValueError, match=said):
        _compile(phase)


def test_no_glob_frees_a_row_the_model_cannot_read():
    for terms, free, locked in (
            (PDFTerms(), {"delta1", "delta2"}, {"sratio"}),
            (PDFTerms(sratio=P(value=.8), rcut=3.), {"sratio"}, {"delta1", "delta2"})):
        st = Structure(phases=[_phase(*CRYSTALS["corundum"], pdf=terms)])
        ins = PDFInstrument(kind="pdf_neutron")
        table = PDFParameterTable(st, ins)
        table.set_vary(["phases.0.pdf.*", "instrument.*"], True)
        freed = {e.path.rsplit(".", 1)[1] for e in table.entries if e.vary}
        assert free <= freed and not freed & (locked | {"qbroad", "dq_over_q"})
        table.commit(table.x0() + .01)
        table.apply_to_models(st, ins)
        assert Structure.model_validate_json(st.model_dump_json()) == st
        assert PDFInstrument.model_validate_json(ins.model_dump_json()) == ins


def test_a_pair_keeps_its_side_of_rcut_until_the_next_compile():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(sratio=P(value=.7), rcut=2.0))
    model, values = _compile(phase, change={"phases.0.cell.a": .3})
    d, spread = model.distances_and_spreads(values)
    crossed = (d >= 2.0) & model.inside
    assert crossed.any()
    np.testing.assert_allclose(model.variances(values, d, spread),
                               spread * np.where(model.inside, .49, 1), rtol=1e-14)


def test_the_residual_is_the_shared_layout():
    r = _grid(6.0)
    model, values = _compile(_phase(*CRYSTALS["corundum"]), r)
    ones = np.ones(len(r))
    out = rows.assemble(model, rows.ResidualInputs(values, None, None, ones, model.y_obs, np))
    np.testing.assert_array_equal(out, -model.evaluate(values))
    assert rows.n_rows(model) == model.n_points == len(r)


@pytest.mark.parametrize("name", ["tt", "tt_min", "tt_max", "wavelength", "phases"])
def test_an_angle_is_refused_by_name(name):
    model, _ = _compile(_phase(*CRYSTALS["corundum"]), _grid(4.0))
    with pytest.raises(ValueError, match=f"{name}: this model is a pair distribution"):
        getattr(model, name)


def test_the_table_has_the_rows_a_pdf_reads_and_writes_them_back():
    phase = _phase(*CRYSTALS["wurtzite"], pdf=PDFTerms(delta2=P(value=1.)))
    st, ins = Structure(phases=[phase]), PDFInstrument(kind="pdf_neutron")
    table = PDFParameterTable(st, ins)
    paths = {e.path for e in table.entries}
    assert {"phases.0.pdf.delta2", "instrument.envelope.qdamp",
            "instrument.scale", "phases.0.cell.a"} <= paths
    assert not any("broadening" in p for p in paths)
    assert not {p for p in paths if "lor_" in p or "gauss" in p or p == "phases.0.scale"}
    table.set_vary(["phases.0.pdf.delta2", "phases.0.cell.a", "instrument.envelope.qdamp"], True)
    table.commit(table.x0() + .01)
    table.apply_to_models(st, ins)
    assert st.phases[0].pdf.delta2.value == pytest.approx(1.01)
    assert st.phases[0].cell.b.value == pytest.approx(3.26)
    assert ins.envelope.qdamp.value == pytest.approx(.01)


@pytest.mark.parametrize("kind", BROADENING)
def test_a_broadening_has_the_one_row_of_its_kind(kind):
    st = Structure(phases=[_phase(*CRYSTALS["corundum"])])
    ins = PDFInstrument(kind="pdf_neutron", broadening=_broad(kind, .001))
    table = PDFParameterTable(st, ins)
    path = f"instrument.broadening.{BROADENING[kind]}"
    assert [e.path for e in table.entries if "broadening" in e.path] == [path]
    table.set_vary(["instrument.broadening.*"], True)
    table.commit(table.x0() + .01)
    table.apply_to_models(st, ins)
    assert getattr(ins.broadening, BROADENING[kind]).value == pytest.approx(.011)


def test_a_powder_pattern_reads_nothing_from_the_block():
    plain = _phase(*CRYSTALS["corundum"])
    ins = Instrument.debye_scherrer(1.5406)
    with_terms = plain.model_copy(update={"pdf": PDFTerms(delta2=P(value=1.))})
    a, b = (ParameterTable(Structure(phases=[p]), ins) for p in (plain, with_terms))
    assert [e.path for e in a.entries] == [e.path for e in b.entries]


# --------------------------------------------------------------- what is refused
@pytest.mark.parametrize("given", [
    {"qbroad": .02}, {"qbroad": P(value=0., vary=True)}, {"dq_over_q": P(value=.002)}])
def test_a_broadening_of_no_kind_is_refused_with_both_named(given):
    with pytest.raises(ValueError, match="'multiplicative', .*1/Å; kind 'additive', .*no unit"):
        PDFInstrument(kind="pdf_neutron", **given)
    with pytest.raises(ValueError, match="kind"):
        PDFInstrument(kind="pdf_neutron", broadening=given)
    ins = PDFInstrument(kind="pdf_neutron")
    with pytest.raises((AttributeError, ValueError)):
        ins.qbroad = P(value=.02)


def test_one_kinds_number_does_not_pass_as_the_others():
    with pytest.raises(ValueError):
        AdditiveBroadening(qbroad=P(value=.02))
    with pytest.raises(ValueError):
        MultiplicativeBroadening(dq_over_q=P(value=.002))
    assert (AdditiveBroadening(dq_over_q=P(value=.002)).dq_over_q.min,
            MultiplicativeBroadening(qbroad=P(value=.02)).qbroad.unit) == (0.0, "A^-1")


def test_two_ways_to_sharpen_are_refused():
    with pytest.raises(ValueError, match="both sharpen the near peaks"):
        PDFTerms(sratio=P(value=.8), rcut=3., delta2=P(value=1., vary=True))
    with pytest.raises(ValueError, match="rcut is not set"):
        PDFTerms(sratio=P(value=.8))
    with pytest.raises(ValueError, match="spdiameter: value -20.0 lies outside"):
        PDFTerms(spdiameter=P(value=-20.))
    with pytest.raises(ValueError, match="a diameter above 0"):
        PDFTerms(spdiameter=P(value=20., min=0.))
    assert PDFTerms(spdiameter=P(value=40.)).spdiameter.min == 1.0


def test_what_the_model_cannot_compute_is_refused_by_name():
    phase = _phase(*CRYSTALS["corundum"])
    st, ins = Structure(phases=[phase]), PDFInstrument(kind="pdf_neutron")
    table = PDFParameterTable(st, ins)
    values = table.decode(table.x0())
    r = _grid(4.0)

    def go(structure=st, instrument=ins, data=None, **kw):
        return compile_pdf_model(structure, instrument, data or _data(r), values=values, **kw)

    go()
    with pytest.raises(ValueError, match="data are xray"):
        go(data=_data(r, radiation="xray"))
    with pytest.raises(ValueError, match="record.qmax is None"):
        go(instrument=PDFInstrument(kind="pdf_xray"))
    with pytest.raises(ValueError, match="takes one phase, and the structure has 2"):
        go(Structure(phases=[phase, phase]))
    with pytest.raises(ValueError, match="peak_shape"):
        go(peak_shape="1/r")
    with pytest.raises(ValueError, match="needs a PDFInstrument"):
        go(instrument=object())
    moved = phase.model_copy(deep=True)
    moved.atoms[0].moment = Moment.from_values((0, 0, 1.), ion="Fe3+")
    with pytest.raises(ValueError, match="magnetic moment adds pairs"):
        go(Structure.model_construct(phases=[moved], restraints=[]))
    for update, text in (({"floating_origin": "centroid"}, "use 'hold' for a G"),
                         ({"rigid_bodies": [object()]}, "rigid_bodies: a PDF model does not"),
                         ({"distortion_modes": object()}, "distortion_modes: a PDF model"),
                         ({"parent_cell": object()}, "parent_cell: a PDF model does not"),
                         ({"intensities": "pawley"}, "intensities='pawley'")):
        with pytest.raises(ValueError, match=text):
            go(Structure.model_construct(phases=[phase.model_copy(update=update)],
                                         restraints=[]))
    with pytest.raises(ValueError, match="structure.restraints are not read"):
        go(Structure.model_construct(phases=[phase], restraints=[object()]))


def test_the_new_blocks_survive_a_file():
    phase = _phase(*CRYSTALS["corundum"], pdf=PDFTerms(sratio=P(value=.8), rcut=3.))
    assert Phase.model_validate_json(phase.model_dump_json()) == phase
    for how in (None, _broad("additive", .002), _broad("multiplicative", .01)):
        ins = PDFInstrument(kind="pdf_xray", broadening=how)
        assert PDFInstrument.model_validate_json(ins.model_dump_json()) == ins
