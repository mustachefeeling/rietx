"""The BNS setting transform read from a ``_space_group_magn_transforms`` row.

``cif_mag.dic`` lets a file state the transform to the BNS setting as
``_space_group_magn.transform_BNS_Pp_abc`` or as the row of a
``_space_group_magn_transforms`` loop whose ``.source`` is ``BNS``.  The reader
takes the item, and where the file has none the one such row.  Two such rows,
a row that states no source, and a row that disagrees with the item leave open
which transform is meant, and are refused.

The census of the spellings, and what each does alone, is
``test_magcif_dictionary_census.py``.
"""

from __future__ import annotations

import pytest

from rietx.crystallography import magcif
from rietx.crystallography.cif import structure_from_cif, structure_to_cif
from tests.test_magcif import _IONS
from tests.test_magcif_dictionary_census import (
    _BNS_PP,
    _OG_ROW,
    _TRANSFORM_LINE,
    _cr2wo6,
    _read_cr2wo6,
    _read_with_codes,
    _transforms_loop,
)

_MATRIX = ("_space_group_magn.transform_BNS_Pp  "
           "'[[0 1 0 0][-1 0 0 0][0 0 1 0][0 0 0 1]]'")
_CURRENT = ("'a,b,c;0,0,0'", "'data_block_CURRENT'")


def _setting(path) -> str | None:
    return _read_cr2wo6(path).phases[0].magnetic_symmetry.setting


def _refusal(path) -> str:
    with pytest.raises(magcif.MagCifError) as err:
        _read_cr2wo6(path)
    message = str(err.value)
    assert str(path) in message
    return message


@pytest.mark.parametrize("prefix", ["_space_group_magn_transforms.",
                                    "_space_group_magn_transforms_"],
                         ids=["dotted", "flat"])
@pytest.mark.parametrize("rows", [
    [("1", _BNS_PP, "BNS")],
    [("1", _BNS_PP, "bns")],
    [("1", _BNS_PP, "'BNS'"), ("2", *_OG_ROW)],
    [("1", *_CURRENT), ("2", *_OG_ROW), ("3", _BNS_PP, "BNS")],
], ids=["alone", "lower case", "with OG", "with OG and the identity"])
def test_the_one_bns_row_is_the_setting(tmp_path, rows, prefix):
    """The file reads to the phase and the diagnostics of the same file
    stating that transform as ``transform_BNS_Pp_abc``."""
    row = _cr2wo6(tmp_path, _transforms_loop(rows, prefix=prefix), "row")
    item = _cr2wo6(tmp_path, _TRANSFORM_LINE, "item")
    assert _setting(row) == "b,-a,c;0,0,0"
    assert _read_with_codes(row) == _read_with_codes(item)


def test_a_setting_read_from_a_row_is_written_as_the_item(tmp_path):
    """The rewrite states the transform in the item the reader takes first, and
    reads back to the same setting."""
    read = _read_cr2wo6(_cr2wo6(
        tmp_path, _transforms_loop([("1", _BNS_PP, "BNS")]), "row"))
    out = tmp_path / "rewritten.cif"
    structure_to_cif(read, str(out))
    text = out.read_text(encoding="utf-8")
    assert "_space_group_magn.transform_BNS_Pp_abc" in text
    assert "_space_group_magn_transforms" not in text
    again = structure_from_cif(str(out), moment_ions=_IONS["Cr2WO6"])
    assert again.phases[0].magnetic_symmetry.setting == "b,-a,c;0,0,0"


@pytest.mark.parametrize("second", [_BNS_PP, "'a,b,c;0,0,0'"],
                         ids=["the same transform", "another transform"])
def test_two_bns_rows_are_refused(tmp_path, second):
    message = _refusal(_cr2wo6(tmp_path, _transforms_loop(
        [("p", _BNS_PP, "BNS"), ("q", second, "BNS"), ("r", *_OG_ROW)]),
        "two"))
    assert "2 _space_group_magn_transforms rows sourced BNS" in message
    assert "id p 'b,-a,c;0,0,0'" in message
    assert f"id q {second}" in message
    assert "id r" not in message
    assert "keep that row and delete the rest" in message


@pytest.mark.parametrize("source", [".", "?", "'data_block_205763'"])
def test_a_row_that_may_be_the_transform_refuses_beside_a_bns_row(
        tmp_path, source):
    """A second row whose reference is not stated, or not known, may be a
    second BNS transform."""
    message = _refusal(_cr2wo6(tmp_path, _transforms_loop(
        [("1", _BNS_PP, "BNS"), ("2", "'a/2,b,c;0,0,0'", source)]), "open"))
    assert "id 1 (source BNS), id 2 (" in message


def test_the_matrix_refuses_beside_a_bns_row(tmp_path):
    """The matrix is a BNS transform the reader cannot hold against the row."""
    loop = _transforms_loop([("1", _BNS_PP, "BNS")])
    assert _setting(_cr2wo6(tmp_path, loop, "row")) == "b,-a,c;0,0,0"
    message = _refusal(_cr2wo6(tmp_path, f"{_MATRIX}\n{loop}", "matrix"))
    assert "_space_group_magn.transform_BNS_Pp," in message


def test_a_bns_row_that_gives_only_the_matrix_is_refused(tmp_path):
    message = _refusal(_cr2wo6(tmp_path, _transforms_loop(
        [("1", "'[[0 1 0 0][-1 0 0 0][0 0 1 0][0 0 0 1]]'", "BNS")],
        ("id", "Pp", "source")), "matrix_row"))
    assert "id 1 (source BNS, no Pp_abc)" in message


@pytest.mark.parametrize("matrix", ["'[[1 0 0 0][0 1 0 0][0 0 1 0][0 0 0 1]]'",
                                    "'[[0 1 0 0][-1 0 0 0][0 0 1 0][0 0 0 1]]'"],
                         ids=["another", "the same"])
def test_a_bns_row_with_the_matrix_beside_pp_abc_is_refused(tmp_path, matrix):
    """The matrix is not read, so it cannot be held against the row's own
    ``Pp_abc``.  Stated ``?`` it says nothing."""
    columns = ("id", "Pp", "Pp_abc", "source")
    message = _refusal(_cr2wo6(tmp_path, _transforms_loop(
        [("1", matrix, _BNS_PP, "BNS")], columns), "matrix_beside"))
    assert "id 1 (source BNS, Pp beside Pp_abc)" in message
    assert _setting(_cr2wo6(tmp_path, _transforms_loop(
        [("1", "?", _BNS_PP, "BNS")], columns), "null")) == "b,-a,c;0,0,0"


_ITEM = "_space_group_magn.transform_BNS_Pp_abc"


@pytest.mark.parametrize("item", [
    f"loop_\n_space_group_magn.id\n{_ITEM}\n1 'a,b,c;0,0,0'\n1 'a,b,c;0,0,0'",
    f"{_ITEM} ?\n{_ITEM.replace('.', '_')} 'a,b,c;0,0,0'",
], ids=["looped", "flat beside a dotted null"])
def test_every_value_of_the_item_is_held_against_the_row(tmp_path, item):
    """An item stated in two rows, or in one spelling and null in the other, is
    stated: the row may not win over it.  Both rows name one group: two names
    would be another fault."""
    loop = _transforms_loop([("1", _BNS_PP, "BNS")])
    message = _refusal(_cr2wo6(tmp_path, f"{item}\n{loop}", "item"))
    assert f"{_ITEM} 'a,b,c;0,0,0', and" in message
    assert _setting(_cr2wo6(tmp_path, item, "item_alone")) == "a,b,c;0,0,0"


@pytest.mark.parametrize("loop", ["", _transforms_loop([("1", _BNS_PP, "BNS")])],
                         ids=["alone", "beside a row"])
def test_the_item_with_two_values_is_refused(tmp_path, loop):
    item = (f"loop_\n_space_group_magn.id\n{_ITEM}\n1 {_BNS_PP}\n"
            "1 'a,b,c;0,0,1/2'")
    message = _refusal(_cr2wo6(tmp_path, f"{item}\n{loop}", "two_values"))
    assert "different values: 'b,-a,c;0,0,0' and 'a,b,c;0,0,1/2'" in message


@pytest.mark.parametrize("item", ["", _TRANSFORM_LINE],
                         ids=["alone", "beside the item"])
def test_a_bns_row_that_is_no_transform_is_refused(tmp_path, item):
    """As the item is, naming the row: beside the item it cannot be held
    against it."""
    message = _refusal(_cr2wo6(tmp_path, item + "\n" + _transforms_loop(
        [("1", "'b,-a,,c;0,0,0'", "BNS")]), "unreadable"))
    assert "_space_group_magn_transforms.Pp_abc (id 1, source BNS)" in message
    assert "'b,-a,,c;0,0,0'" in message
    assert "does not read as a (P,p) transform" in message
    # '?' there would leave a BNS row with no Pp_abc, which is refused too
    assert "or delete the row" in message
    assert "where the transform is not known" in message


@pytest.mark.parametrize("value", ["'a,b,c;0,0,0'", "'b,-a,c;0,0,1/2'"],
                         ids=["basis", "origin"])
def test_a_bns_row_that_disagrees_with_the_item_is_refused(tmp_path, value):
    message = _refusal(_cr2wo6(
        tmp_path, _TRANSFORM_LINE + "\n" + _transforms_loop(
            [("1", *_OG_ROW), ("2", value, "BNS")]), "disagree"))
    assert ("_space_group_magn.transform_BNS_Pp_abc 'b,-a,c;0,0,0', and "
            f"_space_group_magn_transforms.Pp_abc {value} (id 2, source BNS)"
            ) in message
    # two transforms to the BNS setting can both be right (they may differ by
    # an operation that leaves the group as it is), so neither is called wrong
    assert "delete the one not meant" in message
    assert "wrong" not in message


@pytest.mark.parametrize("rows", [
    [("1", "'b, -1a, 2/2c; 0, 0/2, 0'", "BNS")],
    [("1", _BNS_PP, "BNS"), ("2", _BNS_PP, "BNS")],
    [("1", _BNS_PP, "BNS"), ("2", "'a/2,b,c;0,0,0'", ".")],
], ids=["another spelling", "two that agree", "with a row of no source"])
def test_a_bns_row_that_agrees_with_the_item_is_read_past(tmp_path, rows):
    """The two are compared as transforms, not as text.  The item settles what
    the loop alone would leave open."""
    beside = _cr2wo6(tmp_path, _TRANSFORM_LINE + "\n" + _transforms_loop(rows),
                     "beside")
    item = _cr2wo6(tmp_path, _TRANSFORM_LINE, "item")
    assert _read_with_codes(beside) == _read_with_codes(item)


@pytest.mark.parametrize("item", ["?", "."])
def test_an_unknown_item_leaves_the_row_to_state_the_setting(tmp_path, item):
    path = _cr2wo6(tmp_path, "_space_group_magn.transform_BNS_Pp_abc "
                   f"{item}\n" + _transforms_loop([("1", _BNS_PP, "BNS")]),
                   "unknown")
    assert _setting(path) == "b,-a,c;0,0,0"


@pytest.mark.parametrize("second, agrees", [(_BNS_PP, True),
                                            ("'a,b,c;0,0,0'", False)])
def test_a_row_stating_pp_abc_in_both_spellings(tmp_path, second, agrees):
    path = _cr2wo6(
        tmp_path, "loop_\n_space_group_magn_transforms.Pp_abc\n"
        "_space_group_magn_transforms_Pp_abc\n"
        f"_space_group_magn_transforms.source\n{_BNS_PP} {second} BNS\n",
        "both")
    if agrees:
        assert _setting(path) == "b,-a,c;0,0,0"
    else:
        message = _refusal(path)
        assert "are one item in cif_mag.dic" in message
        assert "'b,-a,c;0,0,0' and 'a,b,c;0,0,0'" in message


def test_a_latin_1_file_reads_its_bns_row(tmp_path):
    """An accent elsewhere in the file does not hide the row."""
    path = _cr2wo6(tmp_path, "_audit_author_name  'Rodr\u00edguez, J.'\n"
                   + _transforms_loop([("1", _BNS_PP, "BNS")]), "latin")
    path.write_bytes(path.read_bytes().decode("utf-8").encode("latin-1"))
    assert _setting(path) == "b,-a,c;0,0,0"


@pytest.mark.parametrize("item, value", [
    ("", "'b,-a,,c;0,0,0'"), (_TRANSFORM_LINE, "'a,b,c;0,0,0'"), ("", "?")],
    ids=["unreadable", "disagrees", "unknown"])
def test_the_advice_to_delete_a_loops_only_row_says_to_delete_the_loop(
        tmp_path, item, value):
    """A loop left with no row is not a CIF.  Without the loop the file reads,
    with the item's setting or none."""
    message = _refusal(_cr2wo6(tmp_path, item + "\n" + _transforms_loop(
        [("1", value, "BNS")]), "only_row"))
    assert "the whole loop where it has no other" in message
    assert _setting(_cr2wo6(tmp_path, item, "followed")) == (
        "b,-a,c;0,0,0" if item else None)


def test_a_bns_row_in_a_save_frame_is_not_the_setting(tmp_path):
    """The item is not read from a save frame, and neither is the row.  Alone it
    refuses the file, as every spelling the reader does not take does; beside
    the item it is read past."""
    frame = ("save_other\n" + _transforms_loop([("1", "'a,b,c;0,0,0'", "BNS")])
             + "\nsave_\n")
    message = _refusal(_cr2wo6(tmp_path, frame, "frame"))
    assert "id 1 (source BNS, in a save frame)" in message
    beside = _cr2wo6(tmp_path, f"{_TRANSFORM_LINE}\n{frame}", "beside")
    assert _setting(beside) == "b,-a,c;0,0,0"


@pytest.mark.parametrize("prefix", ["_space_group_magn_transforms.",
                                    "_space_group_magn_transforms_"],
                         ids=["dotted", "flat"])
def test_a_row_that_holds_only_its_keys_states_nothing(tmp_path, prefix):
    """A template's empty row ``1 ? ?``, alone or after the ``BNS`` row.  The
    number of a row and the group it belongs to are no transform."""
    columns = ("id", "Pp_abc", "source", "space_group_magn_id")
    def read(rows, name):
        return _read_with_codes(_cr2wo6(
            tmp_path, _transforms_loop(rows, columns, prefix), name))
    empty = ("2", "?", ".", "1")
    bns = ("1", _BNS_PP, "BNS", "1")
    assert read([empty], "empty") == _read_with_codes(
        _cr2wo6(tmp_path, "", "none"))
    assert read([bns, empty], "both") == read([bns], "row")
