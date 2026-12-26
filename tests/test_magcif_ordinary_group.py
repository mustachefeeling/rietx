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
        parent="P -1", it=2, bns="2.4", symbol="P -1",
        cell=(5.0, 6.0, 7.0, 90.0, 100.0, 90.0),
        operations=("x,y,z,+1", "x,-y,-2y+z,+1"),
        sites=("Fe1 Fe3+ 0.1 0.2 0.3 1",),
        moment_loop=_moment_loop([("Fe1", "0.0", "0.0", "0.0", "0,0,0")]))
    path = _write(tmp_path, "_space_group_name_H-M_alt 'P -1'", **spec)
    with pytest.raises(MagCifError, match="'P -1'"):
        _read(path)
