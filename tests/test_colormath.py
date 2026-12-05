import math

import numpy as np
import pytest

from nitpick import colormath as cm
import reference_math as ref

# Sharma, Wu, Dalal (2005) CIEDE2000 test data (subset of the 34 published pairs)
SHARMA = [
    ((50.0000, 2.6772, -79.7751), (50.0000, 0.0000, -82.7485), 2.0425),
    ((50.0000, 3.1571, -77.2803), (50.0000, 0.0000, -82.7485), 2.8615),
    ((50.0000, 0.0000, 0.0000), (50.0000, -1.0000, 2.0000), 2.3669),
    ((50.0000, 2.4900, -0.0010), (50.0000, -2.4900, 0.0009), 7.1792),
    ((50.0000, 2.5000, 0.0000), (73.0000, 25.0000, -18.0000), 27.1492),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((22.7233, 20.0904, -46.6940), (23.0331, 14.9730, -42.5619), 2.0373),
    ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
]


@pytest.mark.parametrize("l1,l2,expected", SHARMA)
def test_ciede2000_sharma(l1, l2, expected):
    assert cm.delta_e_2000(l1, l2) == pytest.approx(expected, abs=1e-4)
    assert cm.delta_e_2000(l2, l1) == pytest.approx(expected, abs=1e-4)


def test_rec709_luma_row():
    M = cm.gamut_matrix("rec709")
    assert M[1] == pytest.approx([0.2126, 0.7152, 0.0722], abs=1e-4)
    assert M @ np.ones(3) == pytest.approx(cm.xy_to_XYZ(*cm.D65_xy), abs=1e-12)


def test_rec2020_luma_row():
    M = cm.gamut_matrix("rec2020")
    assert M[1] == pytest.approx([0.2627, 0.6780, 0.0593], abs=1e-4)


def test_pq_reference_points():
    # 100 cd/m^2 ≈ 0.508, 1000 ≈ 0.752, 10000 = 1.0 (BT.2100 tables)
    assert float(cm.pq_inverse_eotf(100)) == pytest.approx(0.5081, abs=2e-4)
    assert float(cm.pq_inverse_eotf(1000)) == pytest.approx(0.7518, abs=2e-4)
    assert float(cm.pq_inverse_eotf(10000)) == pytest.approx(1.0, abs=1e-9)
    for L in [0.005, 0.1, 1, 48, 203, 600, 4000]:
        assert float(cm.pq_eotf(cm.pq_inverse_eotf(L))) == pytest.approx(L, rel=1e-9)


def test_bt1886_endpoints_and_zero_black():
    assert float(cm.bt1886_eotf(1.0, 200, 0.05)) == pytest.approx(200, rel=1e-9)
    assert float(cm.bt1886_eotf(0.0, 200, 0.05)) == pytest.approx(0.05, rel=1e-6)
    # with zero black it is a pure 2.4 power
    assert float(cm.bt1886_eotf(0.5, 100, 0.0)) == pytest.approx(100 * 0.5 ** 2.4, rel=1e-9)


def test_cct_d65():
    assert cm.cct(*cm.D65_xy) == pytest.approx(6504, abs=8)
    assert cm.duv(*cm.D65_xy) == pytest.approx(0.0032, abs=0.0004)
    T, d = cm.locus_delta(*cm.D65_xy, daylight=True)
    assert d < 0.3  # D65 sits on the daylight locus


def test_cct_illuminant_a():
    assert cm.cct(0.44757, 0.40745) == pytest.approx(2856, abs=10)
    assert abs(cm.duv(0.44757, 0.40745)) < 0.001


# ---- cross-checks: DisplayCAL facade vs independent implementation ----
RNG = np.random.default_rng(7)


def test_cross_ciede2000():
    for _ in range(300):
        a = RNG.uniform([0, -90, -90], [100, 90, 90])
        b = a + RNG.normal(0, 6, 3)
        assert cm.delta_e_2000(a, b) == pytest.approx(ref.delta_e_2000(a, b), abs=1e-6)


def test_cross_lab_and_ictcp():
    W = cm.xy_to_XYZ(*cm.D65_xy, 250.0)
    for _ in range(100):
        X = cm.gamut_matrix("rec2020") @ RNG.uniform(0.002, 1.0, 3) * 240  # physically realizable
        assert cm.XYZ_to_Lab(X, W) == pytest.approx(ref.XYZ_to_Lab(X, W), abs=1e-6)
        assert cm.delta_itp(X, X * 1.03) == pytest.approx(ref.delta_itp(X, X * 1.03), rel=1e-6)


def test_cross_cct():
    for T in [3000, 5000, 6500, 9300]:
        x, y = ref.XYZ_to_xy(ref.xy_to_XYZ(*ref.D65_xy))  # sanity
        pu, pv = ref._planck_uv(T)
        xx = 3 * pu / (2 * pu - 8 * pv + 4)
        yy = 2 * pv / (2 * pu - 8 * pv + 4)
        assert cm.cct(xx, yy) == pytest.approx(T, rel=0.003)
        assert abs(cm.duv(xx, yy)) < 2e-4


def test_cross_matrices():
    for g in ["rec709", "rec2020", "p3d65"]:
        assert cm.gamut_matrix(g) == pytest.approx(ref.gamut_matrix(g), abs=2e-4)


def test_ictcp_white_is_neutral_and_itp_scale():
    W = cm.xy_to_XYZ(*cm.D65_xy, 100.0)
    I, Ct, Cp = cm.XYZ_to_ICtCp(W)
    assert abs(Ct) < 1e-3 and abs(Cp) < 1e-3
    assert cm.delta_itp(W, W) == 0
    # a 1% luminance change at 100 nits is small (< ~2 JND)
    assert cm.delta_itp(W, W * 1.01) < 2.0


def test_lab_white_is_100():
    W = cm.xy_to_XYZ(*cm.D65_xy, 120.0)
    assert cm.XYZ_to_Lab(W, W) == pytest.approx([100, 0, 0], abs=1e-9)
