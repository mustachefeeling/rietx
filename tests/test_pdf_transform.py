"""S(Q) to G(r) (#192): the sum, its record, its esds, and the comparison.

Every S(Q) here is a formula, so each expected value has a source of its own.
"""

import numpy as np
import pytest

import rietx as rx
from rietx.schemas.pdf import PDFData, ReductionRecord, SQData

DQ = 0.02
Q = DQ * np.arange(1, 1501)                     # to 30 Å⁻¹
D, WIDTH = 2.5, 0.12


def sq_of(f, q=Q, sigma=None):
    return SQData(q=q.tolist(), values=np.asarray(f).tolist(), convention="F_reduced",
                  sigma=None if sigma is None else np.asarray(sigma).tolist())


def pair_distance(q=Q):
    """F(Q) of one distance D whose G(r) is two Gaussians, by a table of integrals."""
    return np.sin(q * D) * np.exp(-(q * WIDTH) ** 2 / 2)


def gaussians(r):
    n = 1 / (WIDTH * np.sqrt(2 * np.pi))
    return n * (np.exp(-((r - D) / WIDTH) ** 2 / 2) - np.exp(-((r + D) / WIDTH) ** 2 / 2))


def test_a_transform_that_loses_nothing_is_the_closed_form():
    g = rx.transform_sq(sq_of(pair_distance()), qmax=30.0, rmax=10.0)
    assert g.r[0] == pytest.approx(0.01) and g.r[-1] == pytest.approx(10.0)
    np.testing.assert_allclose(g.g_values(), gaussians(g.r_values()), atol=2e-3)
    # positive arm: a width the cutoff does cut is not reproduced
    cut = rx.transform_sq(sq_of(pair_distance()), qmax=10.0, rmax=10.0)
    assert np.abs(cut.g_values() - gaussians(cut.r_values())).max() > 0.1


def test_the_transform_inverts_on_its_own_grid():
    """The rectangle sum on r_k = kπ/(NΔQ) is a discrete sine transform."""
    n = 400
    q = DQ * np.arange(1, n)
    f = np.random.default_rng(1).normal(size=n - 1)
    r = np.pi / (n * DQ) * np.arange(1, n)
    g = rx.transform_sq(sq_of(f, q), qmax=q[-1], r=r).g_values()
    back = np.sin(np.outer(q, r)) @ g * (r[1] - r[0])
    np.testing.assert_allclose(back, f, atol=1e-12 * n)


def test_the_two_rules_differ_by_the_end_points_and_the_record_says_by_how_much():
    f = np.sin(Q * D)                           # does not decay: the ends matter
    s = sq_of(f)
    rect = rx.transform_sq(s, qmax=25.0)
    trap = rx.transform_sq(s, qmax=25.0, rule="trapezoid")
    q, r = Q[Q <= 25.0 + 1e-9], rect.r_values()
    ends = (DQ / np.pi) * (f[0] * np.sin(q[0] * r) + f[len(q) - 1] * np.sin(q[-1] * r))
    np.testing.assert_allclose(rect.g_values() - trap.g_values(), ends, atol=1e-12)
    assert rect.record.quadrature_endpoint_rms == pytest.approx(
        np.sqrt(np.mean(ends**2) / np.mean(rect.g_values() ** 2)))
    assert trap.record.quadrature_endpoint_rms == pytest.approx(
        np.sqrt(np.mean(ends**2) / np.mean(trap.g_values() ** 2)))
    assert (rect.record.rule, trap.record.rule) == ("rectangle", "trapezoid")
    assert rect.record.qmax == pytest.approx(25.0) and rect.record.n_q == 1250
    assert rect.record.dq == pytest.approx(DQ)


def test_uneven_steps_use_their_own_spacing():
    q = np.cumsum(np.r_[0.02, np.linspace(0.01, 0.03, 1499)])
    g = rx.transform_sq(sq_of(pair_distance(q), q), qmax=29.0, rmax=10.0)
    np.testing.assert_allclose(g.g_values(), gaussians(g.r_values()), atol=5e-3)
    level = sq_of(pair_distance(q), DQ * np.arange(1, 1501))    # as if evenly spaced
    assert np.abs(rx.transform_sq(level, qmax=29.0, rmax=10.0).g_values()
                  - gaussians(g.r_values())).max() > 0.1


def test_the_lorch_window_ends_at_nothing():
    f = np.sin(Q * D)
    bare = rx.transform_sq(sq_of(f), qmax=25.0)
    lorch = rx.transform_sq(sq_of(f), qmax=25.0, window="lorch")
    assert (lorch.record.window, bare.record.window) == ("lorch", "none")
    far = np.abs(bare.r_values() - D) > 1.0
    assert np.std(lorch.g_values()[far]) < 0.1 * np.std(bare.g_values()[far])
    assert lorch.record.quadrature_endpoint_rms < 0.2 * bare.record.quadrature_endpoint_rms


def test_esds_are_the_scatter_of_many_noisy_transforms():
    sigma = 0.02 * Q
    f = pair_distance()
    r = np.arange(1.0, 10.0, 0.07)
    g = rx.transform_sq(sq_of(f, sigma=sigma), qmax=25.0, r=r)
    assert g.record.sigma_source == "propagated" and not g.diagnostics
    rng = np.random.default_rng(3)
    many = [rx.transform_sq(sq_of(f + sigma * rng.normal(size=len(Q))), qmax=25.0,
                            r=r).g for _ in range(400)]
    ratio = np.std(many, axis=0, ddof=1) / g.sig()
    assert ratio.mean() == pytest.approx(1.0, abs=0.03)
    s_of_q = SQData(q=Q.tolist(), values=(1 + f / Q).tolist(), convention="S_fz",
                    sigma=[0.02] * len(Q))
    np.testing.assert_allclose(rx.transform_sq(s_of_q, qmax=25.0, r=r).sig(), g.sig())


def test_one_missing_esd_inside_the_window_stops_the_propagation_and_is_named():
    sigma = np.full(len(Q), 0.1)
    sigma[Q > 27] = 0.0
    s = sq_of(pair_distance(), sigma=sigma)
    assert rx.transform_sq(s, qmax=27.0).sig() is not None
    seen = []
    g = rx.transform_sq(s, qmax=28.0, diagnostics=seen)
    assert g.sigma is None and g.record.sigma_source is None
    assert [d.code for d in g.diagnostics] == [d.code for d in seen] == ["PDF_SIGMA_BANDED"]
    assert "27.02" in seen[0].message
    none = rx.transform_sq(sq_of(pair_distance()), qmax=27.0)
    assert [d.code for d in none.diagnostics] == ["PDF_SIGMA_ABSENT"]


def test_a_qmax_past_the_data_is_cut_and_said():
    s = sq_of(pair_distance(), sigma=np.full(len(Q), 0.1))
    g = rx.transform_sq(s, qmax=100.0)
    assert [d.code for d in g.diagnostics] == ["PDF_QMAX_CLIPPED"]
    assert g.record.qmax == g.diagnostics[0].value == pytest.approx(30.0)
    assert not rx.transform_sq(s, qmax=30.0).diagnostics
    assert not rx.transform_sq(s, qmax=30.01).diagnostics      # within the last step


@pytest.mark.parametrize("call, words", [
    (dict(qmax=0.03), "leaves 1 of the points"),
    (dict(qmax=-1.0), "positive Q_max"),
    (dict(qmax=25.0, rmax=200.0), "157.07 Å"),
    (dict(qmax=25.0, rmax=np.inf), "rmax"),
    (dict(qmax=25.0, rmax=0.012), "rmax"),
    (dict(qmax=25.0, rmax=5.0, r=[1.0, 2.0]), "r= or rmax="),
    (dict(qmax=25.0, qmin=24.99), "leaves 1 of the points"),
    (dict(qmax=25.0, r=[2.0, 1.0]), "increasing"),
    (dict(qmax=25.0, rule="simpson"), "rectangle"),
    (dict(qmax=25.0, window="hann"), "lorch")])
def test_refusals(call, words):
    with pytest.raises(ValueError, match=words):
        rx.transform_sq(sq_of(pair_distance()), **call)


def g_by_hand(qmax, scale=1.0, header=None):
    """G(r) of the pair distance as a loop, sharing no code with the package."""
    r = np.arange(1, 1001) * 0.01
    g = np.zeros_like(r)
    for q in Q[Q <= qmax + 1e-9]:
        g += scale * (2 / np.pi) * DQ * np.sin(q * D) * np.sin(q * r)
    return PDFData(r=r.tolist(), g=g.tolist(), record=ReductionRecord(header_qmax=header))


def test_a_g_of_r_that_is_the_transform_of_its_s_of_q_is_told_from_one_that_is_not():
    s = sq_of(np.sin(Q * D))
    same = rx.compare_transform(s, g_by_hand(25.0), qmax=25.0)
    assert same.relative_rms < 1e-12 and same.best_qmax == pytest.approx(25.0, abs=0.05)
    trap = rx.compare_transform(s, g_by_hand(25.0), qmax=25.0, rule="trapezoid")
    assert trap.relative_rms > 1e-4             # the bar can fail
    other = rx.compare_transform(s, g_by_hand(20.0, scale=0.9), qmax=25.0)
    assert other.relative_rms > 0.1
    assert other.best_qmax == pytest.approx(20.0, abs=0.05)
    assert other.best_scale == pytest.approx(0.9, abs=0.01)
    assert other.best_relative_rms < 0.05


def test_the_comparison_asks_for_the_qmax_and_quotes_the_header_it_will_not_use():
    s = sq_of(np.sin(Q * D))
    with pytest.raises(ValueError, match="qmax=.*32"):
        rx.compare_transform(s, g_by_hand(25.0, header=32.0))
    made = rx.transform_sq(s, qmax=22.0)
    assert rx.compare_transform(s, made).relative_rms == 0.0


@pytest.mark.parametrize("how", [
    dict(window="lorch"), dict(rule="trapezoid"), dict(qmin=1.0)])
def test_a_transform_compared_with_its_own_s_of_q_is_no_distance_away(how):
    s = sq_of(np.sin(Q * D))
    made = rx.transform_sq(s, qmax=22.0, **how)
    same = rx.compare_transform(s, made)
    assert same.relative_rms == 0.0 and same.best_qmax == made.record.qmax
    assert (same.qmin, same.rule, same.window) == (
        made.record.qmin, made.record.rule, made.record.window)
    # positive arm: told it was made another way, it is off
    assert rx.compare_transform(s, made, qmin=Q[0], rule="rectangle",
                                window="lorch" if "rule" in how else "none"
                                ).relative_rms > 1e-3


def test_a_grid_with_r_0_says_why_it_has_no_esds():
    s = sq_of(pair_distance(), sigma=np.full(len(Q), 0.1))
    g = rx.transform_sq(s, qmax=25.0, r=np.arange(0, 5, 0.1))
    assert g.sig() is None and np.isnan(g.sigma).sum() == 1
    assert [d.code for d in g.diagnostics] == ["PDF_SIGMA_BANDED"]
    assert "start the grid above 0" in g.diagnostics[0].message
    assert rx.transform_sq(s, qmax=25.0, r=np.arange(0.1, 5, 0.1)).sig() is not None


def test_the_point_at_q_0_needs_no_esd():
    q = np.r_[0.0, Q]
    s = sq_of(np.r_[0.0, pair_distance()], q, np.r_[0.0, np.full(len(Q), 0.1)])
    g = rx.transform_sq(s, qmax=25.0)
    assert g.sig() is not None and not g.diagnostics
    np.testing.assert_allclose(
        g.sig(), rx.transform_sq(sq_of(pair_distance(), sigma=np.full(len(Q), 0.1)),
                                 qmax=25.0).sig(), rtol=1e-12)


def test_only_the_steps_used_limit_r_and_one_gap_does_not_halve_it():
    q = np.r_[np.arange(1, 1251) * DQ, 25.0 + 0.1 * np.arange(1, 60)]
    s = sq_of(pair_distance(q), q)
    g = rx.transform_sq(s, qmax=25.0, rmax=150.0)
    assert rx.compare_transform(s, g).relative_rms == 0.0
    gap = np.delete(Q, 700)
    assert len(rx.transform_sq(sq_of(pair_distance(gap), gap), qmax=30.0, rmax=150.0).r) == 15000
    whole = rx.transform_sq(sq_of(pair_distance()), qmax=30.0, rmax=np.pi / DQ)
    assert whole.r[-1] == pytest.approx(157.07)     # never past the rmax asked for
    with pytest.raises(ValueError, match="rmax=157.07 "):
        rx.transform_sq(sq_of(pair_distance()), qmax=30.0, r=[1.0, np.pi / DQ])


def test_a_coarse_stretch_limits_r_by_its_own_step():
    q = np.r_[np.arange(1, 1001) * 0.005, 5.0 + 0.1 * np.arange(1, 251)]
    s = sq_of(np.sin(q * D), q)
    with pytest.raises(ValueError, match="steps of 0.1 .*rmax=31.41 "):
        rx.transform_sq(s, qmax=30.0, rmax=70.0)
    assert rx.transform_sq(s, qmax=30.0, rmax=31.41).r[-1] == pytest.approx(31.41)
    # what the refusal keeps out: the distance again, from the coarse stretch
    r = np.arange(64.0, 67.0, 0.01)
    ghost = (2 / np.pi) * np.sin(np.outer(r, q)) @ (np.sin(q * D) * np.gradient(q))
    assert r[np.argmax(np.abs(ghost))] == pytest.approx(2 * np.pi / 0.1 + D, abs=0.05)


@pytest.mark.parametrize("rule", ["rectangle", "trapezoid"])
@pytest.mark.parametrize("window", ["none", "lorch"])
@pytest.mark.parametrize("convention", ["S_fz", "F_reduced"])
def test_g_and_its_esds_are_a_loop_over_the_points(rule, window, convention):
    """Uneven Q, a lower limit, both functions: against a sum written out."""
    rng = np.random.default_rng(5)
    q = np.cumsum(rng.uniform(0.015, 0.03, 900))
    s, ds = 1 + np.sin(q * D) / q, rng.uniform(0.01, 0.05, 900)
    y, dy = (s, ds) if convention == "S_fz" else (q * (s - 1), q * ds)
    sq = SQData(q=q.tolist(), values=y.tolist(), sigma=dy.tolist(), convention=convention)
    r = np.arange(0.5, 12.0, 0.37)
    got = rx.transform_sq(sq, qmin=3.3, qmax=15.0, r=r, rule=rule, window=window)
    use = [k for k in range(len(q)) if 3.3 <= q[k] <= 15.0]
    g, var = np.zeros(len(r)), np.zeros(len(r))
    for k in use:
        left = q[k] - q[k - 1] if k != use[0] else None
        right = q[k + 1] - q[k] if k != use[-1] else None
        width = (left + right) / 2 if left and right else (left or right)
        if rule == "trapezoid" and (left is None or right is None):
            width /= 2
        x = np.pi * q[k] / q[use[-1]]
        m = np.sin(x) / x if window == "lorch" else 1.0
        kernel = 2 / np.pi * width * m * np.sin(q[k] * r) * q[k]
        g += kernel * (s[k] - 1)
        var += (kernel * ds[k]) ** 2
    np.testing.assert_allclose(got.g_values(), g, atol=1e-12)
    np.testing.assert_allclose(got.sig(), np.sqrt(var), rtol=1e-10)


def test_the_comparison_s_numbers_are_over_the_distances_asked_for():
    s = sq_of(np.sin(Q * D))
    gr = g_by_hand(25.0, header=26.0)
    r, g = gr.r_values(), gr.g_values()
    g = g + np.where(r < 2.0, 5.0, 0.0) + np.where(np.isclose(r, 6.0), 0.5, 0.0)
    gr = PDFData(r=r.tolist(), g=g.tolist(), record=gr.record)
    off = rx.compare_transform(s, gr, qmax=25.0, rmin=2.0)
    size = np.sqrt(np.mean(g[r >= 2.0] ** 2))
    assert off.max_deviation == pytest.approx(0.5 / size)
    assert off.relative_rms == pytest.approx(0.5 / np.sqrt((r >= 2.0).sum()) / size)
    assert off.header_qmax == 26.0 and off.rmin == pytest.approx(2.0)


def test_the_scan_starts_at_the_lower_limit():
    s = sq_of(np.sin(Q * D))
    made = rx.transform_sq(s, qmin=3.0, qmax=20.0)
    off = rx.compare_transform(s, made, qmax=15.0)
    assert off.qmin == pytest.approx(3.0) and off.relative_rms > 0.1
    assert off.best_qmax == pytest.approx(20.0) and off.best_scale == pytest.approx(1.0)


def test_a_cutoff_that_changes_nothing_is_not_moved():
    f = np.where(Q <= 20.0, np.sin(Q * D), 0.0)
    s = sq_of(f)
    made = rx.transform_sq(s, qmax=30.0)
    assert rx.compare_transform(s, made).best_qmax == pytest.approx(30.0)


def test_a_cutoff_far_under_the_stated_one_is_found():
    s = sq_of(np.sin(Q * D))
    off = rx.compare_transform(s, g_by_hand(8.0), qmax=25.0)
    assert off.best_qmax == pytest.approx(8.0) and off.best_relative_rms < 1e-12


def test_the_comparison_says_when_its_qmax_was_cut_and_can_stop_short():
    s = sq_of(np.sin(Q * D))
    cut = rx.compare_transform(s, g_by_hand(30.0), qmax=32.0)
    assert [d.code for d in cut.diagnostics] == ["PDF_QMAX_CLIPPED"] and cut.qmax == 30.0
    assert rx.compare_transform(s, g_by_hand(25.0), qmax=25.0, rmin=2.0, rmax=5.0).rmax == 5.0


def test_the_two_kinds_of_data_in_the_wrong_place_are_refused_by_name():
    s, g = sq_of(np.sin(Q * D)), g_by_hand(25.0)
    with pytest.raises(ValueError, match="SQData.*PDFData"):
        rx.transform_sq(g, qmax=25.0)
    with pytest.raises(ValueError, match="SQData.*PDFData"):
        rx.compare_transform(g, s, qmax=25.0)
    with pytest.raises(ValueError, match="PDFData.*SQData"):
        rx.compare_transform(s, s, qmax=25.0)
