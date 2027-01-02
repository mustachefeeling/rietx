"""A magCIF block whose keys name two magnetic groups, or two structures.

``cif_mag.dic`` (0.9.9) lets one data block hold several magnetic groups, each
row of the operator and centring loops saying which by ``space_group_magn_id``,
and several structures, each moment row saying which by ``structure_id``.  One
phase holds one of each, and taking every row whichever its key names builds a
structure nobody stated, so such a block is refused.  A key with one value
throughout says nothing the reader needs, and the file reads as it does without
it.  Every file here is synthetic: the published fixtures of ``test_magcif.py``
with keys added.
"""

from __future__ import annotations

import pytest

from rietx.crystallography import magcif
from rietx.crystallography.cif import structure_from_cif
from tests.test_magcif import _IONS, _fixture, _moment_loop

_IONS2 = {**_IONS["YMnO3"], "Mn2": "Mn3+"}
_OPERATOR_TAG = "_space_group_symop_magn_operation"
_CENTERING_TAG = "_space_group_symop_magn_centering"


def _keyed(text: str, category: str, keys, *, tag="space_group_magn_id",
           dot=".") -> str:
    """``text`` with a key column added at the end of ``category``'s loop, the
    n-th row's value being ``keys[n % len(keys)]``."""
    lines, out, state, n = text.split("\n"), [], "before", 0
    for line in lines:
        if state == "before" and line.startswith(f"{category}."):
            state = "head"
        elif state == "head" and not line.startswith("_"):
            out.append(f"{category}{dot}{tag}")
            state = "rows"
        if state == "rows":
            if line.strip() and not line.startswith(("_", "loop_", "#")):
                line, n = f"{line} {keys[n % len(keys)]}", n + 1
            else:
                state = "after"
        out.append(line)
    assert n, f"no {category} rows"
    return "\n".join(out)


def _two_ions(tmp_path) -> str:
    """YMnO3 with a second magnetic site, one moment row each."""
    path = _fixture(tmp_path, "YMnO3", moment_loop=_moment_loop([
        ("Mn1", "1.68", "3.36", "0.0", "mx,2mx,0"),
        ("Mn2", "1.0", "2.0", "0.0", "mx,2mx,0")]))
    return path.read_text(encoding="utf-8").replace(
        "O1 O 0.31000", "Mn2 Mn 0.31000")


def _read(tmp_path, text: str, ions=_IONS2):
    path = tmp_path / "keyed.mcif"
    path.write_text(text, encoding="utf-8")
    notes: list = []
    phase = structure_from_cif(str(path), moment_ions=ions,
                               diagnostics=notes).phases[0]
    return (phase.model_dump(mode="json", exclude={"name"}),
            [d.code for d in notes])


def _refused(tmp_path, text: str) -> str:
    with pytest.raises(magcif.MagCifError) as err:
        _read(tmp_path, text)
    message = str(err.value)
    assert "keyed.mcif" in message
    return message


def test_two_structures_in_one_block_are_refused_naming_both(tmp_path):
    text = _keyed(_two_ions(tmp_path), "_atom_site_moment", ["AFM1", "AFM2"],
                  tag="structure_id")
    message = _refused(tmp_path, text)
    assert "'AFM1'" in message and "'AFM2'" in message
    assert "_atom_site_moment.structure_id" in message
    assert "a file of its own" in message


def test_two_magnetic_groups_in_one_block_are_refused_naming_both(tmp_path):
    text = _two_ions(tmp_path)
    keyed = _keyed(text, _OPERATOR_TAG, ["G1", "G2"])
    message = _refused(tmp_path, keyed)
    assert "'G1'" in message and "'G2'" in message
    assert f"{_OPERATOR_TAG}.space_group_magn_id" in message


def test_operators_listed_once_per_group_are_refused(tmp_path):
    """The same operators under two keys: the union is the one group again, so
    nothing downstream would notice, and the phase held each operator twice."""
    text = _two_ions(tmp_path)
    head, rest = text.split(f"{_OPERATOR_TAG}.xyz\n")
    rows, tail = rest.split("\n\n", 1) if "\n\n" in rest else (
        rest[:rest.index("loop_")].rstrip("\n"),
        rest[rest.index("loop_"):])
    twice = "\n".join(f"{row} {key}" for key in ("G1", "G2")
                      for row in rows.split("\n") if row.strip())
    message = _refused(
        tmp_path, f"{head}{_OPERATOR_TAG}.xyz\n"
        f"{_OPERATOR_TAG}.space_group_magn_id\n{twice}\n\n{tail}")
    assert "'G1'" in message and "'G2'" in message


@pytest.mark.parametrize("dot", [".", "_"])
@pytest.mark.parametrize("category, tag", [
    (_OPERATOR_TAG, "space_group_magn_id"),
    (_CENTERING_TAG, "space_group_magn_id"),
    ("_atom_site_moment", "structure_id"),
    ("_atom_site", "structure_id"),
])
def test_a_key_with_one_value_reads_as_the_file_without_it(
        tmp_path, category, tag, dot):
    """In both spellings; a row whose key is unknown names no second one."""
    text = _two_ions(tmp_path)
    if category == "_atom_site":
        # the flat DDL1 loop: its key is written flat, or beside it in DDLm
        head, rest = text.split("loop_\n_atom_site_label", 1)
        body = "_atom_site_label" + rest
        column = f"_atom_site{dot}{tag}\n"
        rows = body.split("\n")
        k = next(i for i, r in enumerate(rows) if not r.startswith("_"))
        end = next(i for i in range(k, len(rows))
                   if not rows[i].strip() or rows[i].startswith(("loop_", "_")))
        rows[k:end] = [f"{r} A" for r in rows[k:end]]
        keyed = (head + "loop_\n" + "\n".join(rows[:k]) + "\n" + column
                 + "\n".join(rows[k:]))
    else:
        keyed = _keyed(text, category, ["A", "?", "A", "."], tag=tag, dot=dot)
    assert _read(tmp_path, keyed) == _read(tmp_path, text)


@pytest.mark.parametrize("extra, named", [
    # the group list itself, the category key of _space_group_magn
    ("loop_\n_space_group_magn.id\n_space_group_magn.name_UNI\n"
     "G1 'P 1'\nG2 'P 2'\n", ("'G1'", "'G2'", "_space_group_magn.id")),
    # one group named by the operators, another by the structure list
    ("_structure.space_group_magn_id G2\n",
     ("'G1'", "'G2'", "_structure.space_group_magn_id",
      f"{_OPERATOR_TAG}.space_group_magn_id")),
    ("loop_\n_structure.id\n_structure.space_group_magn_id\nS1 G1\nS2 G1\n",
     ("'S1'", "'S2'", "_structure.id")),
    # any case
    ("_SPACE_GROUP_MAGN.ID G2\n", ("'G1'", "'G2'", "_SPACE_GROUP_MAGN.ID")),
], ids=["group list", "structure list's group", "structure list", "case"])
def test_a_second_name_is_found_wherever_the_block_states_it(
        tmp_path, extra, named):
    text = _keyed(_two_ions(tmp_path), _OPERATOR_TAG, ["G1"])
    message = _refused(tmp_path, f"{text}\n{extra}")
    for part in named:
        assert part in message


def test_the_refusal_comes_before_what_the_mixed_rows_would_fail_on(tmp_path):
    """Two structures that share a label repeat a moment row, which the reader
    refuses as a supercell stated in its parent cell.  The keys say what the
    file is, so they are read first."""
    path = _fixture(tmp_path, "YMnO3", moment_loop=_moment_loop([
        ("Mn1", "1.68", "3.36", "0.0", "mx,2mx,0"),
        ("Mn1", "1.0", "2.0", "0.0", "mx,2mx,0")]))
    text = path.read_text(encoding="utf-8")
    message = _refused(tmp_path, _keyed(text, "_atom_site_moment", ["A", "B"],
                                        tag="structure_id"))
    assert "'A'" in message and "'B'" in message


@pytest.mark.parametrize("dot", [".", "_"])
def test_sites_listed_once_per_structure_are_refused_for_the_structures(
        tmp_path, dot):
    """The key of a moment row is its label and its structure, so two structures
    share labels.  The refusal of a repeated label would advise renaming them."""
    head, rest = _two_ions(tmp_path).split("loop_\n_atom_site_label", 1)
    rows = ("_atom_site_label" + rest).split("\n")
    k = next(i for i, r in enumerate(rows) if not r.startswith("_"))
    end = next(i for i in range(k, len(rows))
               if not rows[i].strip() or rows[i].startswith(("loop_", "_")))
    text = "\n".join([head + "loop_", *rows[:k], f"_atom_site{dot}structure_id",
                      *(f"{r} {key}" for key in ("S1", "S2") for r in rows[k:end]),
                      *rows[end:]])
    message = _refused(tmp_path, text)
    assert "2 structures, 'S1'" in message and "'S2'" in message
    assert f"_atom_site{dot}structure_id" in message
    assert "own label" not in message


def test_the_refusal_says_nothing_the_file_contradicts(tmp_path):
    """Every row is G1's and a list names G2 as well: the keys do say whose the
    rows are, so the refusal gives the reader's limit and the edit that reads."""
    text = _keyed(_two_ions(tmp_path), _OPERATOR_TAG, ["G1"])
    group_list = "loop_\n_space_group_magn.id\nG1\n"
    message = _refused(tmp_path, f"{text}\n{group_list}G2\n")
    assert "picks no rows by these keys" in message
    assert "does not say" not in message
    assert "'G2' is named in a list alone" in message
    assert "'G1' is named in a list alone" not in message
    assert _read(tmp_path, f"{text}\n{group_list}") == _read(
        tmp_path, _two_ions(tmp_path))


def test_the_advice_reads(tmp_path):
    """Each structure written to a file of its own, as the refusal says."""
    text = _two_ions(tmp_path)
    for label, moment in (("Mn1", "Mn1 1.68 3.36"), ("Mn2", "Mn2 1.0 2.0")):
        kept = "\n".join(
            line for line in _keyed(text, "_atom_site_moment", ["A"],
                                    tag="structure_id").split("\n")
            if not (line.startswith(("Mn1 ", "Mn2 ")) and "2mx" in line
                    and not line.startswith(moment)))
        phase, _codes = _read(tmp_path, kept, {label: "Mn3+"})
        assert [a["label"] for a in phase["atoms"] if a["moment"]] == [label]


def test_a_moment_row_with_a_mistyped_key_is_not_advised_away(tmp_path):
    """Each name is used by one moment row: deleting either row would give a
    file that reads with a moment gone and nothing to say so."""
    message = _refused(tmp_path, _keyed(
        _two_ions(tmp_path), "_atom_site_moment", ["AFM", "AFN"],
        tag="structure_id"))
    assert "give every key the same value" in message
    assert "delete" not in message


def test_a_name_in_a_save_frame_is_not_the_blocks(tmp_path):
    """No reader takes a row from a save frame, so its key mixes nothing."""
    text = _keyed(_two_ions(tmp_path), _OPERATOR_TAG, ["G1"])
    frame = (f"save_other\nloop_\n{_OPERATOR_TAG}.id\n{_OPERATOR_TAG}.xyz\n"
             f"{_OPERATOR_TAG}.space_group_magn_id\n1 x,y,z,+1 G2\nsave_\n")
    assert _read(tmp_path, f"{text}\n{frame}") == _read(
        tmp_path, _two_ions(tmp_path))


@pytest.mark.parametrize("extra, named", [
    ("loop_\n_atom_site_moment_Fourier.atom_site_label\n"
     "_atom_site_moment_Fourier.wave_vector_seq_id\nMn1 1\n", "modulated"),
    ("_parent_space_group.child_transform_Pp_abc 'a,b,2c;0,0,0'\n"
     "loop_\n_parent_propagation_vector.id\n_parent_propagation_vector.kxkykz\n"
     "k1 '[0 0 1/2]'\n", "supercell"),
], ids=["modulated", "supercell"])
def test_what_splitting_the_file_would_not_cure_is_said_first(
        tmp_path, extra, named):
    """Each half would be refused for it again."""
    text = "\n".join(
        line for line in _keyed(_two_ions(tmp_path), _OPERATOR_TAG,
                                ["G1", "G2"]).split("\n")
        if not line.startswith("_parent_space_group.child_transform"))
    message = _refused(tmp_path, f"{text}\n{extra}")
    assert named in message and "a file of its own" not in message


def test_many_names_are_counted_and_three_are_shown(tmp_path):
    """Row numbers written in the key column."""
    message = _refused(tmp_path, _keyed(
        _two_ions(tmp_path), _OPERATOR_TAG, [f"r{n}" for n in range(12)]))
    assert "12 magnetic groups" in message and "and 9 more" in message
    assert "'r2'" in message and "'r3'" not in message
