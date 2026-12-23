"""Reading reduced total-scattering files (#192): the reader, not the physics.

Every file here is written by the test, in the header shapes three programs
use, with invented numbers.
"""

import numpy as np
import pytest

import rietx as rx
from rietx.io.formats import TotalScatteringRefused

R = np.round(np.arange(1, 41) * 0.05, 4)
Q = np.round(0.5 + np.arange(40) * 0.25, 4)


def rows(x, *columns):
    return "".join("  ".join(str(v) for v in line) + "\n"
                   for line in zip(x.tolist(), *(np.asarray(c).tolist() for c in columns)))


def x2(labels, body, qmax=25.0):
    return (
        "History written:  Mon Jan 01 00:00:00 2001\nProduced by someone\n"
        "####### Get_XPDF #######\n\n##### Experiment_Setup\n"
        "lambda=0.150000    energy=82.6    polartype=0\n\n"
        "##### Sample_Setup information    num_atoms=2\n"
        "#L symbol valence fractions z user_f1 user_f2 user_macoef\n"
        "  Mg    0.00   1.000000    12   0.0   0.0   0.0\n"
        "  O    0.00   2.500000    8   0.0   0.0   0.0\n"
        "numberdensity=0.00600000\n\n"
        "##### Correction_Setup    corrmethod=0\n"
        "oblincident_isa=1    samfluore_isa=0\n"
        "weight_isa=1    weighttype=0    (0: <ASF>^2, 1: <ASF^2>)\n\n"
        "##### SqGr_Optimization Setup\n"
        f"## S(q)  qmin=0.010000    qmax={qmax:.6f}    qgrid=0.000000\n"
        "maxiter=20    weighttype=1\n##### start data\n"
        f"#S 1\n#L {labels}\n" + body)


def x3(labels, body):
    return ("[DEFAULT]\n\nversion = diffpy.pdfgetx-2.1.0\n\nmode = xray\n"
            "wavelength = 0.15\ncomposition = Mg 1.0 O 2.5\nrpoly = 0.9\n"
            "qmaxinst = 26\nqmin = 0.3\nqmax = 24\n\n#### start data\n#S 1\n"
            f"#L {labels}\n" + body)


def getn(labels, body):
    return ("History written: Mon Jan 01 00:00:00 2001\nproduced by 1\n"
            "##### Vanadium     runCorrection=T\n"
            "##### Sample Material     numElements=2     NormLaue=0.1\n"
            "Element relAtomNum atomMass atomCoherCS\n"
            "   O        0.7000   15.999      4.2320\n"
            "  Mg        0.3000   24.305      3.6310\n"
            "density=2.00     effDensity=3.2\n\n##### Banks=2  deltaQ=0.01\n"
            "## Damp     Qmin=0.8     Qmax=32     startDampQ=33\n"
            "##### start data\n#S 1\n"
            f"#L {labels}\n" + body)


def put(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_each_program_s_g_of_r_reads_with_its_record(tmp_path):
    g = np.sin(3 * R)
    nan = np.full(len(R), np.nan)
    a = rx.read_pdf(put(tmp_path, "a.gr", x2("r(A)    G(r)    d_r    d_Gr",
                                             rows(R, g, -0.07 * R, nan))), qmax=20.0)
    b = rx.read_pdf(put(tmp_path, "b.gr", x3("r(Å)  G(Å$^{-2}$)", rows(R, g))))
    c = rx.read_pdf(put(tmp_path, "c.gr", getn("r G(r) dr dG(r)",
                                               rows(R, g, 0 * R, 0.1 + 0 * R))))
    for data in (a, b, c):
        assert isinstance(data, rx.PDFData) and data.convention == "G_pdf"
        assert data.r == R.tolist() and data.g == g.tolist()

    assert (a.record.writer, a.record.radiation) == ("PDFgetX2", "xray")
    assert a.record.composition == {"Mg": 1.0, "O": 2.5}
    assert a.record.header_rho0 == 0.006 and a.record.wavelength == 0.15
    # the weighttype of the weighting line, not the optimiser's further down
    assert a.record.normalisation == "<f>^2"
    assert a.record.corrections == {"oblincident_isa": True, "samfluore_isa": False,
                                    "weight_isa": True}
    # the header's cutoff is recorded, the caller's is the one in force
    assert (a.record.header_qmax, a.record.qmax) == (25.0, 20.0)
    assert a.record.dr_nyquist == pytest.approx(np.pi / 20.0)

    assert (b.record.writer, b.record.writer_version) == (
        "PDFgetX3", "diffpy.pdfgetx-2.1.0")
    assert b.record.composition == {"Mg": 1.0, "O": 2.5}
    assert (b.record.rpoly, b.record.header_qmaxinst) == (0.9, 26.0)
    assert (b.record.header_qmax, b.record.qmax, b.record.dr_nyquist) == (24.0, None, None)

    assert (c.record.writer, c.record.radiation) == ("PDFgetN", "neutron")
    assert c.record.composition == {"O": 0.7, "Mg": 0.3}
    assert (c.record.header_qmin, c.record.header_qmax) == (0.8, 32.0)
    # PDFgetN's dr column is not an esd and its dG(r) column is
    assert c.record.sigma_source == "file" and np.allclose(c.sig(), 0.1)


def test_s_and_f_of_q_are_one_function_in_two_conventions(tmp_path):
    s = 1 + np.exp(-Q)
    sq = rx.read_pdf(put(tmp_path, "a.sq", x3("Q(Å$^{-1}$)  S(a.u.)", rows(Q, s))))
    fq = rx.read_pdf(put(tmp_path, "a.fq", x3("Q(Å$^{-1}$)  F(Å$^{-1}$)",
                                              rows(Q, Q * (s - 1)))))
    assert (sq.convention, fq.convention) == ("S_fz", "F_reduced")
    np.testing.assert_allclose(sq.f(), fq.f(), rtol=0, atol=1e-14)
    np.testing.assert_allclose(sq.s(), fq.s(), rtol=0, atol=1e-14)

    n = rx.read_pdf(put(tmp_path, "n.sq", getn(
        "Q   S   sigmaS   F   sigmaF", rows(Q, s, 0.01 + 0 * Q, Q * (s - 1), 0.01 * Q))))
    np.testing.assert_allclose(n.sig_f(), 0.01 * Q)


def test_absent_and_banded_esds_are_named_and_nothing_is_filled_in(tmp_path):
    sigma = np.full(len(Q), 0.02)
    sigma[:3] = 0.0
    sigma[10:15] = np.nan
    found = []
    sq = rx.read_pdf(put(tmp_path, "a.sq", x2(
        "Q(/A)    S(Q)    d_Q    d_S(Q)    Mg-Mg", rows(Q, 1 + 0 * Q, 1 + 0 * Q, sigma, Q))),
        diagnostics=found)
    assert [d.code for d in found] == ["PDF_SIGMA_BANDED"]
    assert found[0].value == pytest.approx(8 / len(Q))
    assert sq.sigma_gaps() == [(Q[0], Q[2]), (Q[10], Q[14])]
    assert f"{Q[10]:g} to {Q[14]:g}" in found[0].message
    np.testing.assert_array_equal(sq.sigma, sigma)      # NaN and 0 kept as written

    for name, text in {
            "none.gr": x3("r(Å)  G(Å$^{-2}$)", rows(R, R)),
            "empty.gr": x2("r(A)    G(r)    d_r    d_Gr",
                           rows(R, R, -R, np.full(len(R), np.nan)))}.items():
        found = []
        gr = rx.read_pdf(put(tmp_path, name, text), diagnostics=found)
        assert [d.code for d in found] == ["PDF_SIGMA_ABSENT"]
        assert gr.sigma is None and gr.sig() is None and gr.record.sigma_source is None

    found = []
    rx.read_pdf(put(tmp_path, "full.gr", getn("r G(r) dr dG(r)", rows(R, R, 0 * R, R))),
                diagnostics=found)
    assert found == []


def test_read_pattern_still_refuses_and_names_the_reader(tmp_path):
    p = put(tmp_path, "a.gr", x3("r(Å)  G(Å$^{-2}$)", rows(R, R)))
    with pytest.raises(TotalScatteringRefused, match="read_pdf"):
        rx.read_pattern(p)


def test_a_file_that_states_no_convention_waits_for_one(tmp_path):
    bare = put(tmp_path, "bare.gr", rows(R, R))
    titled = put(tmp_path, "titled.gr", "a title\n" + rows(R, R))
    lettered = put(tmp_path, "keen.dat", "#L r(A) G(r)\n" + rows(R, R))
    for p in (bare, titled, lettered):
        with pytest.raises(ValueError, match="function='G_pdf'"):
            rx.read_pdf(p)
        assert rx.read_pdf(p, function="G_pdf").r == R.tolist()
    # a unit only one convention has is a statement
    stated = put(tmp_path, "unit.dat", "#L r(Å)  G(Å$^{-2}$)\n" + rows(R, R))
    assert rx.read_pdf(stated).convention == "G_pdf"


@pytest.mark.parametrize("call, words", [
    (dict(function="F_reduced"), "function='F_reduced'"),
    (dict(radiation="neutron"), "says 'xray'"),
    (dict(composition={"Mg": 1}), "composition="),
    (dict(qmin=3.0, qmax=2.0), "0 <= qmin < qmax"),
])
def test_a_declaration_the_file_contradicts_is_refused(tmp_path, call, words):
    p = put(tmp_path, "a.gr", x3("r(Å)  G(Å$^{-2}$)", rows(R, R)))
    with pytest.raises(ValueError, match=words):
        rx.read_pdf(p, **call)


def test_a_misspelt_choice_names_the_choices(tmp_path):
    with pytest.raises(ValueError, match="G_pdf"):
        rx.read_pdf(tmp_path / "never-opened.gr", function="G(r)")


@pytest.mark.parametrize("text, words", [
    ("#L r(nm)  G(Å$^{-2}$)\n" + rows(R, R), "axis in 'nm'"),
    ("#L 2Theta  I\n" + rows(R, R), "not a G"),
    ("#L r(Å)  G(Å$^{-2}$)\n0.1 1\n0.2 n/a\n0.3 1\n", "line 3"),
    ("#L r(Å)  G(Å$^{-2}$)\n0.1 1\n0.2 nan\n0.3 1\n", "finite"),
    ("#L r(Å)  G(Å$^{-2}$)\n0.1 1\n0.3 2\n0.2 1\n", "increase"),
    ("#L r(Å)  G(Å$^{-2}$)\n", "no rows"),
])
def test_a_file_that_cannot_be_read_whole_is_refused_by_name(tmp_path, text, words):
    with pytest.raises(ValueError, match=words) as refusal:
        rx.read_pdf(put(tmp_path, "bad.dat", text))
    assert "bad.dat" in str(refusal.value)


def test_a_q_window_on_an_s_of_q_is_refused(tmp_path):
    p = put(tmp_path, "a.sq", x3("Q(Å$^{-1}$)  S(a.u.)", rows(Q, Q)))
    with pytest.raises(ValueError, match="already made"):
        rx.read_pdf(p, qmax=20.0)


def test_the_types_round_trip_through_json(tmp_path):
    sigma = np.full(len(Q), 0.02)
    sigma[4] = np.nan
    sq = rx.read_pdf(put(tmp_path, "a.sq", x2(
        "Q(/A)    S(Q)    d_Q    d_S(Q)", rows(Q, Q, Q, sigma))))
    again = rx.SQData.model_validate_json(sq.model_dump_json())
    assert again.record == sq.record and again.values == sq.values
    np.testing.assert_array_equal(again.sigma, sq.sigma)


# --- found by the review of the first version: each failed before its fix


@pytest.mark.parametrize("label, function", [
    ("Q(/A)  S(Q)", "F_reduced"), ("Q(/A)  F(Q)", "S_fz"), ("r(A)  G(r)", "S_fz")])
def test_function_cannot_rename_the_letter_the_label_gives(tmp_path, label, function):
    p = put(tmp_path, "a.dat", f"#L {label}\n" + rows(Q, Q))
    with pytest.raises(ValueError, match="a.dat says it holds"):
        rx.read_pdf(p, function=function)


@pytest.mark.parametrize("second", ["#S 2\n#L r(Å)  G(Å$^{-2}$)\n", "#S 2\n",
                                    "#L Q(Å$^{-1}$)  S(a.u.)\n"])
def test_a_file_with_two_blocks_is_refused_not_read_by_its_last(tmp_path, second):
    p = put(tmp_path, "two.gr", x3("r(Å)  G(Å$^{-2}$)", rows(R, R)) + second
            + rows(R + 10, R))
    with pytest.raises(ValueError, match="two.gr holds 2 blocks"):
        rx.read_pdf(p)


def test_an_s_of_q_divided_by_the_mean_square_is_not_called_faber_ziman(tmp_path):
    text = x2("Q(/A)    S(Q)    d_Q    d_S(Q)", rows(Q, Q, Q, Q)).replace(
        "weight_isa=1    weighttype=0", "weight_isa=1    weighttype=1")
    with pytest.raises(ValueError, match="⟨f⟩²"):
        rx.read_pdf(put(tmp_path, "a.sq", text))


def test_a_composition_table_is_summed_or_left_out_whole(tmp_path):
    body = rows(R, R, R, R)
    base = x2("r(A)    G(r)    d_r    d_Gr", body)
    row = "  O    0.00   2.500000    8   0.0   0.0   0.0\n"
    twice = put(tmp_path, "twice.gr", base.replace(row, row + "  Mg   2.00   3.0   12\n"))
    assert rx.read_pdf(twice).record.composition == {"Mg": 4.0, "O": 2.5}
    for odd in ("  7Li   0.00  1.0  3\n", "  O2-   0.00  1.0  8\n", "  Li\n"):
        p = put(tmp_path, "odd.gr", base.replace(row, odd + row))
        assert rx.read_pdf(p).record.composition is None


def test_a_composition_agrees_by_its_elements_and_keeps_the_caller_s_amounts(tmp_path):
    p = put(tmp_path, "n.gr", getn("r G(r) dr dG(r)", rows(R, R, R, R)))
    assert rx.read_pdf(p, composition={"Mg": 3, "O": 7}).record.composition == {
        "Mg": 3.0, "O": 7.0}
    with pytest.raises(ValueError, match="composition="):
        rx.read_pdf(p, composition={"Mg": 3, "S": 7})


@pytest.mark.parametrize("unit", ["Å⁻¹", r"\AA^{-1}", "Ang^-1", "angstrom^-1", "A^(-1)",
                                  "1/Å", "/A"])
def test_every_spelling_of_an_inverse_angstrom_is_one(tmp_path, unit):
    p = put(tmp_path, "a.fq", f"#L Q({unit})  F({unit})\n" + rows(Q, Q))
    assert rx.read_pdf(p, function="F_reduced").q == Q.tolist()


@pytest.mark.parametrize("unit", ["angstrom", "Ang", r"\AA", "A"])
def test_every_spelling_of_an_angstrom_is_one(tmp_path, unit):
    p = put(tmp_path, "a.gr", f"#L r({unit})  G(r)\n" + rows(R, R))
    assert rx.read_pdf(p, function="G_pdf").r == R.tolist()


def test_a_latin_1_angstrom_and_a_lower_case_q_read(tmp_path):
    p = tmp_path / "win.gr"
    p.write_bytes(("#L r(Å)  G(r)\n" + rows(R, R)).encode("cp1252"))
    assert rx.read_pdf(p, function="G_pdf").r == R.tolist()
    q = put(tmp_path, "low.sq", "#L q(1/A)  S(q)\n" + rows(Q, Q))
    assert rx.read_pdf(q, function="S_fz").q == Q.tolist()


@pytest.mark.parametrize("text, call, words", [
    ("1,0 0,5\n2,0 0,7\n", dict(function="G_pdf"), "line 1"),
    ("0.01 n/a\n0.02 -1.#IND\n0.03 1\n0.04 2\n", dict(function="G_pdf"), "line 1"),
    ("#L r\n" + rows(R, R), dict(function="G_pdf"), "one column"),
    (x3("r(Å)  G(Å$^{-2}$)", rows(R, R)).replace("mode = xray", "mode = electron"), {},
     "electron"),
    (x3("r(Å)  G(Å$^{-2}$)", rows(R, R)), dict(qmin=-1.0), "0 <= qmin"),
    (x3("r(Å)  G(Å$^{-2}$)", rows(R, R)), dict(qmax=np.inf), "0 <= qmin"),
    (x3("r(Å)  G(Å$^{-2}$)", rows(R, R)).replace("O 2.5", "O 2.5."), {}, None),
])
def test_refusals_name_the_file(tmp_path, text, call, words):
    p = put(tmp_path, "named.gr", text)
    if words is None:           # an unreadable composition is left unstated
        assert rx.read_pdf(p, **call).record.composition is None
        return
    with pytest.raises(ValueError, match=words) as refusal:
        rx.read_pdf(p, **call)
    assert "named.gr" in str(refusal.value) or call.keys() & {"qmin", "qmax"}


def test_a_header_key_is_read_from_its_own_line(tmp_path):
    text = x3("r(Å)  G(Å$^{-2}$)", rows(R, R)).replace(
        "mode = xray", "inputfile = run-qmax=18.chi\nmode = xray")
    assert rx.read_pdf(put(tmp_path, "a.gr", text)).record.header_qmax == 24.0


def test_unlabelled_columns_are_pointed_at_the_line_that_would_name_them(tmp_path):
    found = []
    rx.read_pdf(put(tmp_path, "bare.gr", rows(R, R, 0 * R, R)), function="G_pdf",
                diagnostics=found)
    assert found[0].code == "PDF_SIGMA_ABSENT" and "#L" in found[0].message


def test_a_file_cut_short_anywhere_reads_or_is_refused_by_name(tmp_path):
    """``test_readers_robust.py``'s truncation arm, for the three headers."""
    for name, text in {
            "a.sq": x2("Q(/A)    S(Q)    d_Q    d_S(Q)", rows(Q, Q, Q, Q)),
            "b.gr": x3("r(Å)  G(Å$^{-2}$)", rows(R, R)),
            "c.gr": getn("r G(r) dr dG(r)", rows(R, R, R, R))}.items():
        raw = text.encode()
        for cut in range(0, len(raw), 37):
            p = tmp_path / name
            p.write_bytes(raw[:cut])
            try:
                rx.read_pdf(p)
            except ValueError as exc:
                assert name in str(exc), (cut, str(exc))


@pytest.mark.parametrize("name, text, call, words", [
    ("off.sq", x2("Q(/A)    S(Q)    d_Q    d_S(Q)", rows(Q, Q, Q, Q)).replace(
        "weight_isa=1", "weight_isa=0"), {}, "weight_isa=0"),
    ("nm.gr", "#L r(Å)  G(nm^-2)\n" + rows(R, R), dict(function="G_pdf"), "nm"),
    ("nm.fq", "#L Q(1/Å)  F(1/nm)\n" + rows(Q, Q), dict(function="F_reduced"), "nm"),
    ("short.gr", "#L r(A) G(r) dG(r)\n" + rows(R, R, R, R), dict(function="G_pdf"),
     "3 labels"),
    ("hole.csv", "".join(f"{x},,0.02\n" for x in R), dict(function="G_pdf"), "line 1 "),
])
def test_a_file_whose_columns_or_units_disagree_is_refused(tmp_path, name, text, call, words):
    with pytest.raises(ValueError, match=words) as refusal:
        rx.read_pdf(put(tmp_path, name, text), **call)
    assert name in str(refusal.value)


def test_an_isotope_in_the_first_row_of_the_header_s_table_is_not_a_scan(tmp_path):
    text = x2("r(A)    G(r)    d_r    d_Gr", rows(R, R, R, R)).replace(
        "  Mg    0.00", "  7Li    0.00")
    assert rx.read_pdf(put(tmp_path, "a.gr", text)).record.composition is None


def test_sig_f_is_missing_wherever_the_esd_is_no_weight():
    q = [0.0, 0.5, 1.0, 1.5, 2.0]
    s = rx.schemas.pdf.SQData(q=q, values=[1.0] * 5, sigma=[0.1, 0.0, -1.0, np.nan, 0.1],
                              convention="S_fz")
    assert np.isnan(s.sig_f()).tolist() == [True, True, True, True, False]


def test_the_notice_travels_with_the_data(tmp_path):
    p = put(tmp_path, "b.gr", x3("r(Å)  G(Å$^{-2}$)", rows(R, R)))
    data = rx.read_pdf(p)
    assert [d.code for d in data.diagnostics] == ["PDF_SIGMA_ABSENT"]
    back = type(data).model_validate_json(data.model_dump_json())
    assert [d.code for d in back.diagnostics] == ["PDF_SIGMA_ABSENT"]


@pytest.mark.parametrize("line", ["weight_isa=1    weighttype=2", "weight_isa=0    weighttype=2",
                                  "weight_isa=1    weighttype=1"])
def test_only_the_faber_ziman_switch_of_pdfgetx2_is_read(tmp_path, line):
    text = x2("r(A)    G(r)    d_r    d_Gr", rows(R, R, R, R)).replace(
        "weight_isa=1    weighttype=0", line)
    with pytest.raises(ValueError, match="a.gr .*weighttype=[12]"):
        rx.read_pdf(put(tmp_path, "a.gr", text))


def test_a_composition_that_is_no_dict_is_refused_by_name(tmp_path):
    p = put(tmp_path, "b.gr", x3("r(Å)  G(Å$^{-2}$)", rows(R, R)))
    bare = put(tmp_path, "c.gr", rows(R, R))
    for path, call in ((p, {}), (bare, dict(function="G_pdf"))):
        with pytest.raises(ValueError, match="composition='SiO2'.*{'Si': 1"):
            rx.read_pdf(path, composition="SiO2", **call)


@pytest.mark.parametrize("function, columns", [
    ("G_pdf", 3), ("G_pdf", 4), ("S_fz", 3), ("S_fz", 4), ("F_reduced", 3), ("S_fz", 5)])
def test_the_label_line_the_message_offers_works(tmp_path, function, columns):
    body = rows(R, *[R] * (columns - 1))
    message = rx.read_pdf(put(tmp_path, "a.dat", body),
                          function=function).diagnostics[0].message
    line = message.split("'")[1]
    data = rx.read_pdf(put(tmp_path, "b.dat", line + "\n" + body), function=function)
    assert data.sigma == R.tolist() and not data.diagnostics


def test_the_gap_message_names_the_method_that_leaves_the_gap_out(tmp_path):
    sigma = np.where(Q < 1, 0.0, 0.1)
    sq = rx.read_pdf(put(tmp_path, "a.sq", x2("Q(/A)    S(Q)    d_Q    d_S(Q)",
                                              rows(Q, Q, Q, sigma))))
    assert "SQData.sig_f()" in sq.diagnostics[0].message
    assert np.isnan(sq.sig_f()).tolist() == (Q < 1).tolist()
