"""An ordinary space group in a magCIF, held to the file's magnetic operators.

A magCIF states its symmetry as magnetic operators.  An ordinary symbol, Hall
symbol or operator loop beside them is a second statement of the group the
atoms are built under.  It is taken where it carries the atoms the magnetic
operators act on, and refused where it does not.  Every file here is written by
this suite.
"""

from __future__ import annotations

import pytest

import rietx as rx
from rietx.crystallography.cif import structure_from_cif
from rietx.crystallography.magcif import MagCifError
from tests.test_magcif import _ALL, _IONS, _magcif, _moment_loop

_SPELLINGS = ["_space_group_name_H-M_alt", "_space_group.name_H-M_alt",
              "_symmetry_space_group_name_H-M", "_symmetry.space_group_name_H-M",
              "_space_group.name_H-M_full"]


def _write(tmp_path, stated, **spec):
    spec = {**_ALL["YMnO3"], **spec}
    path = _magcif(tmp_path, "stated", **spec)
    text = path.read_text(encoding="utf-8")
    assert text.count("_cell_length_a") == 1
    path.write_text(text.replace("_cell_length_a", f"{stated}\n_cell_length_a"),
                    encoding="utf-8")
    return path


def _read(path, **kwargs):
    said: list = []
    ions = _IONS["YMnO3"] if "Mn1" in path.read_text(encoding="utf-8") else {
        "Fe1": "Fe3+"}
    return structure_from_cif(str(path), moment_ions=ions, diagnostics=said,
                              **kwargs), said


def _group(structure):
    return structure.phases[0].space_group


#: One Fe site under ``P m m m``'s and ``P m m 2``'s operators in one cell.
def _pmm2(sites, *, operations=("x,y,z,+1", "-x,-y,z,+1", "x,-y,z,-1", "-x,y,z,-1")):
    return dict(
        parent="P m m 2", it=25, bns="25.60", symbol="P m' m' 2",
        cell=(5.0, 6.0, 7.0, 90.0, 90.0, 90.0), operations=operations, sites=sites,
        moment_loop=_moment_loop([(site.split()[0], "0.0", "0.0", "0.0", "0,0,0")
                                  for site in sites]))


def _loop(operations):
    return ("loop_\n_space_group_symop_operation_xyz\n"
            + "".join(f"'{t}'\n" for t in operations))


# --- what is read ----------------------------------------------------------

@pytest.mark.parametrize("tag", _SPELLINGS)
@pytest.mark.parametrize("symbol", ["P 63 c m", "P 6_3 c m"])
def test_a_group_that_agrees_reads(tmp_path, tag, symbol):
    structure, _ = _read(_write(tmp_path, f"{tag} '{symbol}'"))
    assert _group(structure) == "P 63 c m"


@pytest.mark.parametrize("null", ["?", "."])
@pytest.mark.parametrize("tag", _SPELLINGS)
def test_a_null_symbol_states_no_group(tmp_path, tag, null):
    alone, said = _read(_magcif(tmp_path, "alone", **_ALL["YMnO3"]))
    structure, also = _read(_write(tmp_path, f"{tag} {null}"))
    assert _group(structure) == _group(alone)
    assert [d.code for d in also] == [d.code for d in said]


def test_a_larger_group_reads_where_the_list_is_its_asymmetric_unit(tmp_path):
    """The magnetic order lowers a symmetry the atoms keep: ``P m m m`` holds
    every magnetic operator, and the one site is its whole list."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P m m m'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"]))
    for choice in ("auto", "file"):
        structure, _ = _read(path, nuclear_group=choice)
        assert _group(structure) == "P m m m"


def test_a_smaller_group_reads_where_the_list_holds_both_halves(tmp_path):
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P 1 1 2'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1", "Fe2 Fe3+ 0.1 -0.2 0.3 1"]))
    structure, _ = _read(path)
    assert _group(structure) == "P 1 1 2"


def test_another_setting_of_the_group_is_settled_by_the_operators(tmp_path):
    """``I m a 2`` over ``I b m 2``'s operators: one type, two settings."""
    spec = dict(
        parent="I m a 2", it=46, bns="46.245", symbol="I m' a' 2",
        cell=(5.0, 15.0, 5.5, 90.0, 90.0, 90.0),
        operations=("x,y,z,+1", "-x,-y,z,+1", "x,-y+1/2,z,-1", "-x,y+1/2,z,-1"),
        centerings=("x,y,z,+1", "x+1/2,y+1/2,z+1/2,+1"),
        sites=("Fe1 Fe3+ 0.1 0.2 0 1",),
        moment_loop=_moment_loop([("Fe1", "0.0", "0.0", "2.0", "0,0,mz")]))
    structure, said = _read(_write(tmp_path, "_space_group_name_H-M_alt 'I m a 2'", **spec))
    assert _group(structure) == "I b m 2"
    assert "CIF_MAGNETIC_NUCLEAR_SETTING" in [d.code for d in said]


@pytest.mark.parametrize("origin", ["1", "2"])
def test_the_operators_settle_the_origin_of_a_bare_symbol(tmp_path, origin):
    import gemmi

    group = gemmi.SpaceGroup(f"P n n n:{origin}")
    spec = _pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"],
                 operations=tuple(f"{op.triplet()},+1" for op in group.operations()))
    spec.update(parent="P n n n", it=48, bns="48.257", symbol="P n n n")
    structure, _ = _read(_write(tmp_path, "_space_group_name_H-M_alt 'P n n n'", **spec))
    assert _group(structure) == f"P n n n:{origin}"


def test_the_writers_own_file_reads_back(tmp_path):
    first, _ = _read(_magcif(tmp_path, "first", **_ALL["YMnO3"]))
    first.to_cif(tmp_path / "again.mcif")
    again = rx.Structure.from_cif(tmp_path / "again.mcif")
    assert _group(again) == _group(first)
    assert len(again.phases[0].atoms) == len(first.phases[0].atoms)


# --- what is refused -------------------------------------------------------

@pytest.mark.parametrize("tag", _SPELLINGS)
@pytest.mark.parametrize("symbol", ["P 63/m m c", "P -1", "P 3", "P 6_3/m m c"])
def test_a_group_that_builds_other_atoms_is_refused(tmp_path, tag, symbol):
    path = _write(tmp_path, f"{tag} '{symbol}'")
    with pytest.raises(MagCifError) as said:
        _read(path)
    text = str(said.value)
    for part in (str(path), repr(symbol.replace("_", "")), tag, "'P 63 c m' (No. 185)",
                 "nuclear_group='file'"):
        assert part in text


@pytest.mark.parametrize("stated, tag", [
    ("_space_group_name_Hall '-P 1'", "_space_group_name_Hall"),
    ("_space_group.name_Hall '-P 1'", "_space_group.name_Hall"),
    (_loop(["x,y,z", "-x,-y,-z"]), "_space_group_symop_operation_xyz"),
])
def test_a_hall_symbol_or_an_operator_loop_alone_is_held_too(tmp_path, stated, tag):
    with pytest.raises(MagCifError, match="do not build the same atoms") as said:
        _read(_write(tmp_path, stated))
    assert tag in str(said.value)


@pytest.mark.parametrize("z", ["-0.3", "-0.297"])
def test_a_larger_group_over_a_split_list_is_refused(tmp_path, z):
    """Under ``P m m m`` each of the two sites builds the same eight atoms."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P m m m'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1", f"Fe2 Fe3+ 0.1 0.2 {z} 1"]))
    with pytest.raises(MagCifError, match="'Fe1' and 'Fe2' on the same positions"):
        _read(path)


def test_two_types_a_larger_group_would_put_together_are_refused(tmp_path):
    """Fe at z and Mn at -z are two orbits of ``P m m 2`` and one of ``P m m m``."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P m m m'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1", "Mn9 Mn3+ 0.1 0.2 -0.3 1"]))
    with pytest.raises(MagCifError, match="'Fe1' and 'Mn9' on the same positions"):
        _read(path)


@pytest.mark.parametrize("second", ["Fe2 Fe3+", "Mn9 Mn3+"])
def test_two_sites_on_one_position_read_under_a_larger_group(tmp_path, second):
    """Both groups put a shared position's two sites together."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P m m m'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 0.5", f"{second} 0.1 0.2 0.3 0.5"]))
    structure, _ = _read(path)
    assert _group(structure) == "P m m m"
    assert len(structure.phases[0].atoms) == 2


def test_a_smaller_group_over_half_the_atoms_is_refused(tmp_path):
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P 1 1 2'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"]))
    with pytest.raises(MagCifError, match="'Fe1' 2 positions .* give it 4"):
        _read(path)


#: ``I b m 2`` operators, which ``I m a 2`` is another setting of and ``I c m m``
#: a larger group over.
_IBM2 = ("x,y,z,+1", "-x,-y,z,+1", "x,-y+1/2,z,-1", "-x,y+1/2,z,-1",
         "x+1/2,y+1/2,z+1/2,+1", "-x+1/2,-y+1/2,z+1/2,+1",
         "x+1/2,-y,z+1/2,-1", "-x+1/2,y,z+1/2,-1")


@pytest.mark.parametrize("choice, group, code, names", [
    ("auto", "I b m 2", "CIF_MAGNETIC_NUCLEAR_SETTING",
     "ordinary space group 'I m a 2'"),
    ("file", "I b m 2", "CIF_MAGNETIC_NUCLEAR_SETTING",
     "ordinary space group 'I m a 2'"),
    ("parent", "I c m m", "CIF_MAGNETIC_NUCLEAR_GROUP", "parent the file names"),
])
def test_the_operators_not_the_parent_replace_a_symbol_in_another_setting(
        tmp_path, choice, group, code, names):
    """The parent is a third group, taken only where the caller asks for it."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'I m a 2'",
                  **{**_pmm2(["Fe1 Fe3+ 0.1 0.2 0 1"], operations=_IBM2),
                     "parent": "I c m m", "it": 74, "bns": "46.245",
                     "symbol": "I m' a' 2"})
    structure, said = _read(path, nuclear_group=choice)
    assert _group(structure) == group
    note, = [d for d in said if d.code.startswith("CIF_MAGNETIC_NUCLEAR")]
    assert note.code == code
    assert names in note.message


def test_the_caller_can_name_the_group_a_contradiction_leaves_open(tmp_path):
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P -1'")
    for choice in ("file", "parent"):
        structure, said = _read(path, nuclear_group=choice)
        assert _group(structure) == "P 63 c m"
        assert any(d.code.startswith("CIF_MAGNETIC_NUCLEAR") for d in said)


def test_parent_names_nothing_where_the_file_states_no_parent(tmp_path):
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P -1'")
    text = path.read_text(encoding="utf-8")
    kept = [line for line in text.splitlines()
            if not line.startswith("_parent_space_group.")]
    assert len(kept) < len(text.splitlines())
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    with pytest.raises(MagCifError, match="'P -1'"):
        _read(path, nuclear_group="parent")
    assert _group(_read(path, nuclear_group="file")[0]) == "P 63 c m"


def test_two_ordinary_statements_that_contradict_are_refused_as_in_any_cif(tmp_path):
    with pytest.raises(ValueError, match="P 63 c m.*P 3|P 3.*P 63 c m"):
        _read(_write(tmp_path, "_space_group_name_H-M_alt 'P 63 c m'\n"
                               "_space_group.name_H-M_full 'P 3'"))
    with pytest.raises(ValueError, match="P 63 c m"):
        _read(_write(tmp_path, "_space_group_name_H-M_alt 'P 63 c m'\n"
                               + _loop(["x,y,z", "-y,x-y,z", "-x+y,-x,z"])))


def test_an_operator_gemmi_cannot_parse_is_no_parser_error(tmp_path):
    """``-2y+z`` is an integer rotation row in an oblique cell."""
    spec = dict(
        parent="P 1 m 1", it=6, bns="6.18", symbol="P m",
        cell=(5.0, 6.0, 7.0, 90.0, 100.0, 90.0),
        operations=("x,y,z,+1", "x,-y,-2y+z,+1"),
        sites=("Fe1 Fe3+ 0.1 0.2 0.3 1",),
        moment_loop=_moment_loop([("Fe1", "0.0", "0.0", "0.0", "0,0,0")]))
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P -1'", **spec)
    with pytest.raises(MagCifError, match="'P -1'.*do not build the same atoms"):
        _read(path)


# --- an operator loop at an origin no table holds --------------------------

def _images(structure, atom=0) -> int:
    """How many atoms a cell the phase builds from one of its sites."""
    import gemmi

    phase = structure.phases[0]
    triplets = phase.symmetry_operations or [
        op.triplet() for op in gemmi.SpaceGroup(phase.space_group).operations()]
    site = phase.atoms[atom]
    xyz = [site.x.value, site.y.value, site.z.value]
    return len({tuple(round(v % 1.0, 4) % 1.0 for v in gemmi.Op(t).apply_to_xyz(xyz))
                for t in triplets})


#: ``P m m m`` with its z mirror at 1/8 in place of 0.
_SHIFTED = [f"{sx}x,{sy}y,{z}" for sx, sy in (("", ""), ("-", "-"), ("", "-"), ("-", ""))
            for z in ("z", "-z+1/4")]
_QUARTZ = ["x,y,z", "-y,x-y,z+1/3", "-x+y,-x,z+2/3", "y,x,-z+1/3",
           "x-y,-y,-z", "-x,-x+y,-z+2/3"]


@pytest.mark.parametrize("choice", ["auto", "file"])
@pytest.mark.parametrize("stated, spec, atoms", [
    ("P m m m", _pmm2(["Fe1 Fe3+ 0.1 0.2 0.125 1"]), 4),
    ("P 31 2 1", dict(
        parent="P 31 2 1", it=152, bns="144.4", symbol="P 31",
        cell=(4.9, 4.9, 5.4, 90.0, 90.0, 120.0),
        operations=("x,y,z,+1", "-y,x-y,z+1/3,+1", "-x+y,-x,z+2/3,+1"),
        sites=("Fe1 Fe3+ 0.4697 0 0 1",),
        moment_loop=_moment_loop([("Fe1", "0.0", "0.0", "0.0", "0,0,0")])), 3),
], ids=["a mirror at 1/8", "quartz over -z+1/3"])
def test_a_loop_at_an_untabulated_origin_is_the_ordinary_group(
        tmp_path, stated, spec, atoms, choice):
    """gemmi finds no table entry for the loop, and the symbol's own operations
    act about another origin: they built each atom twice."""
    loop = _loop(_SHIFTED if stated == "P m m m" else _QUARTZ)
    path = _write(tmp_path, f"_space_group_name_H-M_alt '{stated}'\n{loop}", **spec)
    structure, _ = _read(path, nuclear_group=choice)
    assert _images(structure) == atoms
    assert _group(structure).startswith(f"{stated} [")


def test_an_untabulated_loop_is_held_to_the_magnetic_operators(tmp_path):
    """With and without a symbol beside it."""
    loop = _loop(["x,y,z", "-x+1/3,-y,-z"])
    for stated in ("", "_space_group_name_H-M_alt 'P -1'\n"):
        path = _write(tmp_path, stated + loop, **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"]))
        with pytest.raises(MagCifError, match="do not build the same atoms") as said:
            _read(path)
        assert "_space_group_symop_operation_xyz" in str(said.value)
        structure, notes = _read(path, nuclear_group="file")
        assert _group(structure) == "P m m 2"
        assert "CIF_MAGNETIC_NUCLEAR_SETTING" in [d.code for d in notes]


# --- what was refused and is no contradiction ------------------------------

def test_sites_with_no_type_column_are_compared_by_element(tmp_path):
    """gemmi gives the label as the type there, and Fe1 is no other element
    than Fe2."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P 1 1 2'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1", "Fe2 Fe3+ 0.1 -0.2 0.3 1"]))
    text = path.read_text(encoding="utf-8")
    assert "_atom_site_type_symbol\n" in text
    path.write_text(text.replace("_atom_site_type_symbol\n", "")
                    .replace("Fe1 Fe3+ ", "Fe1 ").replace("Fe2 Fe3+ ", "Fe2 "),
                    encoding="utf-8")
    structure = structure_from_cif(
        str(path), moment_ions={"Fe1": "Fe3+", "Fe2": "Fe3+"})
    assert _group(structure) == "P 1 1 2"


def test_a_mixed_site_at_equivalent_positions_reads(tmp_path):
    """Two elements that fill one site of the larger group between them."""
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P m m m'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 0.5", "Mn9 Mn3+ 0.1 0.2 -0.3 0.5"]))
    structure, _ = _read(path)
    assert _group(structure) == "P m m m"
    structure.to_cif(tmp_path / "again.mcif")
    assert _group(rx.Structure.from_cif(tmp_path / "again.mcif")) == "P m m m"


def test_a_half_filled_orbit_listed_twice_is_no_mixed_site(tmp_path):
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P m m m'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 0.5", "Fe2 Fe3+ 0.1 0.2 -0.3 0.5"]))
    with pytest.raises(MagCifError, match="'Fe1' and 'Fe2' on the same positions"):
        _read(path)


@pytest.mark.parametrize("tag", _SPELLINGS)
def test_a_symbol_that_repeats_the_parent_is_the_parent(tmp_path, tag):
    """The magnetic operators split an orbit of the parent, and the file lists
    both halves.  The parent's name is no second statement of the file's own
    group, whichever item holds it."""
    spec = _pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1", "Fe2 Fe3+ 0.1 0.2 -0.3 1"])
    spec.update(parent="P m m m", it=47)
    structure, said = _read(_write(tmp_path, f"{tag} 'P m m m'", **spec))
    alone, also = _read(_magcif(tmp_path, "alone", **spec))
    assert _group(structure) == _group(alone) == "P m m 2"
    assert [d.code for d in said] == [d.code for d in also]
    assert "CIF_MAGNETIC_NUCLEAR_SETTING" in [d.code for d in said]


# --- the caller's answer ---------------------------------------------------

@pytest.mark.parametrize("stated", [
    "_space_group_name_H-M_alt 'P n m a'\n_space_group_name_Hall 'P 2 -2'",
    "_space_group_name_H-M_alt 'P m m 2'\n_symmetry_space_group_name_H-M 'P n m a'",
    "_space_group_name_H-M_alt 'P n m a'\n"
    + _loop(["x,y,z", "-x,-y,z", "x,-y,z", "-x,y,z"]),
], ids=["Hall symbol", "older tag", "operator loop"])
def test_two_ordinary_statements_that_contradict_leave_the_operators_group(
        tmp_path, stated):
    """Refused, and the refusal says what the file's magnetic operators can do
    about it; the caller who names their group gets it."""
    path = _write(tmp_path, stated, **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"]))
    with pytest.raises(ValueError) as said:
        _read(path)
    text = str(said.value)
    assert "nuclear_group='file'" in text
    assert "nothing in the file settles" not in text
    structure, notes = _read(path, nuclear_group="file")
    assert _group(structure) == "P m m 2"
    assert "CIF_MAGNETIC_NUCLEAR_SETTING" in [d.code for d in notes]


@pytest.mark.parametrize("magnetic", [
    "_space_group_magn.name_BNS  \"P m' m' 2\"", "_space_group_magn.number_BNS  ?"],
    ids=["a name", "a null number"])
@pytest.mark.parametrize("stated", [
    "_space_group_name_H-M_alt 'P n m a'\n_space_group_name_Hall 'P 2 -2'",
    "_space_group_name_H-M_alt 'P m m 2'\n_symmetry_space_group_name_H-M 'P n m a'",
    "_space_group_name_H-M_alt 'P n m a'\n"
    + _loop(["x,y,z", "-x,-y,z", "x,-y,z", "-x,y,z"]),
], ids=["Hall symbol", "older tag", "operator loop"])
def test_no_magnetic_operators_are_offered_where_the_file_states_none(
        tmp_path, stated, magnetic):
    """A magnetic tag is no operator list.  The refusal offered
    nuclear_group='file' there, which then raised an AttributeError."""
    path = tmp_path / "tags_only.cif"
    path.write_text(
        f"data_tags\n{magnetic}\n{stated}\n"
        "_cell_length_a 5\n_cell_length_b 6\n_cell_length_c 7\n"
        "_cell_angle_alpha 90\n_cell_angle_beta 90\n_cell_angle_gamma 90\n"
        "loop_\n_atom_site_label\n_atom_site_type_symbol\n_atom_site_fract_x\n"
        "_atom_site_fract_y\n_atom_site_fract_z\nFe1 Fe3+ 0.1 0.2 0.3\n",
        encoding="utf-8")
    for choice in ("auto", "file"):
        with pytest.raises(ValueError, match="P n m a.*P m m 2|P m m 2.*P n m a") as said:
            structure_from_cif(str(path), nuclear_group=choice)
        assert "nuclear_group" not in str(said.value)
        assert "magnetic operators" not in str(said.value)


def test_parent_refused_says_nothing_of_auto_where_auto_refuses_too(tmp_path):
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P n m a'",
                  **{**_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"]), "parent": "P n n n:1",
                     "it": 48})
    with pytest.raises(MagCifError, match="does not say which is right"):
        _read(path)
    with pytest.raises(MagCifError, match="nuclear_group='parent'") as said:
        _read(path, nuclear_group="parent")
    assert "'auto' would" not in str(said.value)
    assert "nuclear_group='file'" in str(said.value)


def test_the_file_group_with_an_operator_gemmi_cannot_parse_names_the_file(tmp_path):
    """The advice of ``test_an_operator_gemmi_cannot_parse_is_no_parser_error``
    followed: gemmi's own error named neither file nor operator list."""
    spec = dict(
        parent="P 1 m 1", it=6, bns="6.18", symbol="P m",
        cell=(5.0, 6.0, 7.0, 90.0, 100.0, 90.0),
        operations=("x,y,z,+1", "x,-y,-2y+z,+1"),
        sites=("Fe1 Fe3+ 0.1 0.2 0.3 1",),
        moment_loop=_moment_loop([("Fe1", "0.0", "0.0", "0.0", "0,0,0")]))
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P -1'", **spec)
    with pytest.raises(MagCifError, match="2y.*coefficient") as said:
        _read(path, nuclear_group="file")
    assert str(path) in str(said.value)


@pytest.mark.parametrize("symbol, said", [
    ("P 2_1/c", "'P 1 21/c 1'.*do not build the same atoms"),
    ("unknown", "unrecognised space group 'unknown'")])
def test_a_symbol_gemmi_cannot_look_up_with_no_loop_beside_it(tmp_path, symbol, said):
    path = _write(tmp_path, f"_space_group_name_H-M_alt '{symbol}'",
                  **_pmm2(["Fe1 Fe3+ 0.1 0.2 0.3 1"]))
    with pytest.raises(ValueError, match=said):
        _read(path)
