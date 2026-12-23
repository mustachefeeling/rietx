"""A CIF that states its H-M symbol under both tags must state one setting.

``_space_group_name_H-M_alt`` and the legacy ``_symmetry_space_group_name_H-M``
each state the group's symbol.  gemmi's small-structure read takes the first
and ignores the second, so a file whose tags disagreed was read from one of
them with nothing said (#2548).  The reader now refuses it, naming both tags
and values.  Two symbols differ only if both can be read and share no
setting: a bare two-origin symbol beside one that states its origin agree (the
stated origin is read), and a symbol the tables do not know is said to be
unread, with the other used.
"""

from __future__ import annotations

import pytest

from rietx.crystallography.cif import structure_from_cif

ALT = "_space_group_name_H-M_alt"
LEG = "_symmetry_space_group_name_H-M"


def _cif(*pairs: tuple[str, str], extra: str = "") -> str:
    return ("data_toy\n" + "".join(f"{tag} '{value}'\n" for tag, value in pairs)
            + extra
            + "".join(f"_cell_length_{k} 3.567\n" for k in "abc")
            + "".join(f"_cell_angle_{k} 90\n" for k in ("alpha", "beta", "gamma"))
            + "loop_\n_atom_site_label\n_atom_site_type_symbol\n"
              "_atom_site_fract_x\n_atom_site_fract_y\n_atom_site_fract_z\n"
              "C1 C 0 0 0\n")


def _read(tmp_path, text):
    path = tmp_path / "toy.cif"
    path.write_text(text, encoding="utf-8")
    diagnostics: list = []
    return structure_from_cif(path, diagnostics=diagnostics), diagnostics


@pytest.mark.parametrize("alt, legacy", [
    ("F d -3 m:1", "F d -3 m:2"),
    ("F d -3 m:2", "F d -3 m:1"),
    ("P n n n:1", "P n n n:2"),
])
def test_two_origins_are_refused_naming_both_tags(tmp_path, alt, legacy):
    with pytest.raises(ValueError) as caught:
        _read(tmp_path, _cif((ALT, alt), (LEG, legacy)))
    message = str(caught.value)
    assert ALT in message and LEG in message
    assert repr(alt) in message and repr(legacy) in message
    assert "two settings of space group No." in message
    assert "write the same symbol" in message


@pytest.mark.parametrize("alt, legacy, numbers", [
    ("F d -3 m", "P n n n:1", "No. 227 and No. 48"),
    ("P 21/c", "P 21 21 21", "No. 14 and No. 19"),
    ("F d -3 m:2", "I 41/a m d", "No. 227 and No. 141"),
])
def test_two_groups_are_refused_naming_both_numbers(tmp_path, alt, legacy, numbers):
    with pytest.raises(ValueError, match="name space groups " + numbers) as caught:
        _read(tmp_path, _cif((ALT, alt), (LEG, legacy)))
    assert repr(alt) in str(caught.value) and repr(legacy) in str(caught.value)


def test_two_settings_of_one_type_are_refused(tmp_path):
    # P 1 21/c 1 and P 1 21/n 1 are one type in two cell choices: not one setting
    with pytest.raises(ValueError, match="two settings of space group No. 14"):
        _read(tmp_path, _cif((ALT, "P 1 21/c 1"), (LEG, "P 1 21/n 1")))


@pytest.mark.parametrize("alt, legacy, stored", [
    ("F d -3 m", "F d -3 m:1", "F d -3 m:1"),     # bare beside a stated origin
    ("F d -3 m", "F d -3 m:2", "F d -3 m:2"),
    ("F d -3 m:1", "F d -3 m", "F d -3 m:1"),
    ("F d -3 m:2", "F d -3 m:2", "F d -3 m:2"),   # the same symbol twice
    ("F d -3 m:2", "F d-3m:2", "F d -3 m:2"),     # spacing only
    ("P 1 21/c 1", "P 21/c", "P 1 21/c 1"),       # two spellings of one setting
])
def test_agreeing_symbols_are_read_without_a_word(tmp_path, alt, legacy, stored):
    structure, diagnostics = _read(tmp_path, _cif((ALT, alt), (LEG, legacy)))
    assert structure.phases[0].space_group == stored
    assert not [d for d in diagnostics
                if d.code == "CIF_SPACE_GROUP_TAG_UNREAD"
                or (d.level != "info" and d.code != "SPACE_GROUP_SETTING_ASSUMED")]


@pytest.mark.parametrize("tags", [
    ((ALT, "F d -3 m:1"), (LEG, "?")),
    ((ALT, "F d -3 m:1"), (LEG, ".")),
    ((ALT, "?"), (LEG, "F d -3 m:1")),
    ((ALT, "F d -3 m:1"),),
    ((LEG, "F d -3 m:1"),),
])
def test_a_placeholder_or_one_tag_states_nothing_to_contradict(tmp_path, tags):
    structure, diagnostics = _read(tmp_path, _cif(*tags))
    assert structure.phases[0].space_group == "F d -3 m:1"
    assert not [d for d in diagnostics if d.code == "CIF_SPACE_GROUP_TAG_UNREAD"]


@pytest.mark.parametrize("alt, legacy, unread", [
    ("F d -3 m:1", "F d -3 m Z", LEG),
    ("F d -3 m:1", "Fd-3mS", LEG),
])
def test_an_unread_symbol_is_said_and_no_difference(tmp_path, alt, legacy, unread):
    structure, diagnostics = _read(tmp_path, _cif((ALT, alt), (LEG, legacy)))
    assert structure.phases[0].space_group == "F d -3 m:1"
    said = [d for d in diagnostics if d.code == "CIF_SPACE_GROUP_TAG_UNREAD"]
    assert len(said) == 1 and said[0].level == "info"
    assert f"does not recognise {unread} {legacy!r}" in said[0].message
    assert said[0].where == ["phases.0.space_group"]


def test_an_unread_alt_leaves_the_legacy_symbol_in_use(tmp_path):
    structure, diagnostics = _read(tmp_path, _cif((ALT, "F d -3 m Z"),
                                                  (LEG, "F d -3 m:2")))
    assert structure.phases[0].space_group == "F d -3 m:2"
    said = [d for d in diagnostics if d.code == "CIF_SPACE_GROUP_TAG_UNREAD"]
    assert len(said) == 1 and f"does not recognise {ALT} 'F d -3 m Z'" in said[0].message


def test_two_unread_symbols_are_left_to_the_missing_group_refusal(tmp_path):
    with pytest.raises(ValueError, match="unrecognised space group"):
        _read(tmp_path, _cif((ALT, "F d -3 m Z"), (LEG, "F d -3 m S")))


def test_the_refusal_holds_whatever_an_operator_loop_says(tmp_path):
    loop = ("loop_\n_space_group_symop_operation_xyz\nx,y,z\n")
    with pytest.raises(ValueError, match="states two space-group symbols"):
        _read(tmp_path, _cif((ALT, "P 1"), (LEG, "P -1"), extra=loop))


@pytest.mark.parametrize("alt, legacy", [("R -3 m", "R -3 m:H"), ("R -3 m:R", "R -3 m")])
def test_a_bare_rhombohedral_symbol_agrees_with_either_axes(tmp_path, alt, legacy):
    _read(tmp_path, _cif((ALT, alt), (LEG, legacy)))      # no refusal


@pytest.mark.parametrize("alt, legacy", [
    ("R -3 m H", "R -3 m:R"), ("R -3 m R", "R -3 m:H"), ("R -3 m:H", "R -3 m R"),
])
def test_a_suffix_states_the_axes_as_a_colon_does(tmp_path, alt, legacy):
    with pytest.raises(ValueError, match="two settings of space group No. 166"):
        _read(tmp_path, _cif((ALT, alt), (LEG, legacy)))


def test_a_suffix_agrees_with_the_same_axes_stated_with_a_colon(tmp_path):
    _read(tmp_path, _cif((ALT, "R -3 m H"), (LEG, "R -3 m:H")))


def test_a_number_given_as_text_is_a_difference_not_a_crash(tmp_path):
    # get_spacegroup accepts an IT number as text (+2 reads as 2); gemmi's name
    # lookup does not, so the group numbers come from the one that read it
    with pytest.raises(ValueError, match="name space groups No. 1 and No. 2"):
        _read(tmp_path, _cif((ALT, "P 1"), (LEG, "+2")))


def test_a_text_field_symbol_is_read_like_a_quoted_one(tmp_path):
    text = _cif((ALT, "F d -3 m:1")).replace(
        "data_toy\n", f"data_toy\n{LEG}\n;\nF d -3 m:2\n;\n")
    with pytest.raises(ValueError, match="two settings of space group No. 227"):
        _read(tmp_path, text)


def test_the_ddlm_spelling_of_the_alt_tag_is_compared_too(tmp_path):
    with pytest.raises(ValueError, match="_space_group.name_H-M_alt 'F d -3 m:1'"):
        _read(tmp_path, _cif(("_space_group.name_H-M_alt", "F d -3 m:1"),
                             (LEG, "F d -3 m:2")))
