"""Units and physical invariants for work/shallows-physics.py. Hand-computed expected values, one per equation."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("physics", ROOT / "work" / "shallows-physics.py")
ph = importlib.util.module_from_spec(spec)
sys.modules["physics"] = ph          # dataclasses need the module registered
spec.loader.exec_module(ph)


# --- ratings are read from the sheet, not typed ----------------------------------------------------------------
def test_ratings_read_from_sheet():
    r = ph.ratings()
    assert (r.chillers, r.chiller_cool_kw_each, r.chiller_elec_kw_each) == (2, 340, 135)
    assert r.capacity_rating_c == 15 and r.capacity_change_pct_per_k == -1
    assert (r.drink_cp_kj_l_k, r.glass_cp_kj_l_k, r.can_cp_kj_l_k) == (4.0, 4.5, 4.05)
    assert (r.plate_in_c, r.plate_out_cold_c, r.plate_out_pet_c) == (32, 2, 18)
    assert (r.store_in_c, r.store_setpoint_c) == (30, 3)
    assert r.store_formats == ("330 ml glass", "330 ml can")


# --- plate cooler, each format separately: kW = L/h × c_per_litre × ΔT / 3600 -------------------------------------
@pytest.mark.parametrize("fmt, expected_kw", [
    ("330 ml glass", 1000 * 4.0 * 30 / 3600),   # 33.33 kW
    ("330 ml can", 1000 * 4.0 * 30 / 3600),
    ("500 ml can", 1000 * 4.0 * 30 / 3600),
    ("1 l PET", 1000 * 4.0 * 14 / 3600),        # 15.56 kW
    ("1.5 l PET", 1000 * 4.0 * 14 / 3600),
])
def test_plate_heat_per_format(fmt, expected_kw):
    assert ph.plate_heat_kw(1000, fmt) == pytest.approx(expected_kw)


def test_no_density_multiplied_in():
    # the drink's c is per litre: 1 L/h of drink cooled 1 K is 4.0/3600 kW, not 4.0 × ~1.04/3600
    assert ph.litres_heat_kw(1, 4.0, 1) == pytest.approx(4.0 / 3600)


def test_plate_cooler_full_rate():
    # one batch of 20,000 L in 90 min = 13,333 L/h of glass/can: about 444 kW of plate-cooler load
    assert ph.plate_heat_kw(20000 / 1.5, "330 ml can") == pytest.approx(444.44, abs=0.01)


# --- cold-store product heat: only 330 ml glass and 330 ml can -------------------------------------------------------
@pytest.mark.parametrize("fmt, expected_kw", [
    ("330 ml glass", 1000 * 4.5 * 27 / 3600),   # 33.75 kW
    ("330 ml can", 1000 * 4.05 * 27 / 3600),    # 30.375 kW
    ("500 ml can", 0.0),
    ("1 l PET", 0.0),
    ("1.5 l PET", 0.0),
])
def test_store_product_heat_per_format(fmt, expected_kw):
    assert ph.store_product_heat_kw(1000, fmt) == pytest.approx(expected_kw)


def test_unknown_format_refused():
    with pytest.raises(KeyError):
        ph.plate_heat_kw(1000, "2 l PET")


def test_negative_temperature_drop_refused():
    with pytest.raises(ValueError):
        ph.litres_heat_kw(1000, 4.0, -1)


# --- invariants -------------------------------------------------------------------------------------------------
def test_heat_never_negative_and_linear_in_litres():
    l = np.array([0, 500, 1000, 4000])
    q = ph.plate_heat_kw(l, "330 ml glass")
    assert (q >= 0).all() and q[3] == pytest.approx(4 * q[2])


@pytest.mark.parametrize("tau", [0, 1, 2.5, 6])
def test_timing_kernel_keeps_energy(tau):
    k = ph.exp_kernel(48, tau)
    assert k.sum() == pytest.approx(1.0) and (k >= 0).all()
    x = np.zeros(200); x[10] = 100.0
    assert ph.spread(x, k).sum() == pytest.approx(100.0)       # no heat lost or created by the delay
    assert ph.spread(x, k)[:10].sum() == 0                     # nothing before the product arrives


def test_hourly_kw_is_kwh_per_hour():
    # 24 hours at 10 kW = 240 kWh: the mean kW of an hour equals its kWh
    assert (np.full(24, 10.0) * 1.0).sum() == 240.0


# --- glycol, tank, capacity --------------------------------------------------------------------------------------
def test_glycol_kw_per_k_at_design_flow():
    assert ph.glycol_kw_per_k() == pytest.approx(105 * 1000 * 1.03 * 3.6 / 3600)       # 108.15 kW per K
    assert ph.glycol_kw_per_k(52.5) == pytest.approx(ph.glycol_kw_per_k() / 2)


def test_tank_storage():
    assert ph.tank_storage_kwh_per_k() == pytest.approx(60000 * 1.03 * 3.6 / 3600)     # 61.8 kWh per K


def test_tank_gain_only_when_below_outdoor():
    assert ph.tank_gain_kw(25, -1) == pytest.approx(0.25 * 26)
    assert ph.tank_gain_kw(-5, -1) == 0.0


def test_envelope_gain():
    assert ph.envelope_gain_kw(0.5, 20, 3) == pytest.approx(8.5)
    assert ph.envelope_gain_kw(0.5, 0, 3) == 0.0
    with pytest.raises(ValueError):
        ph.envelope_gain_kw(-0.1, 20, 3)


@pytest.mark.parametrize("t, expected", [(5, 680), (15, 680), (25, 680 * 0.9), (35, 680 * 0.8)])
def test_capacity_curve(t, expected):
    assert ph.capacity_kw(t) == pytest.approx(expected)


def test_capacity_not_used_beyond_range():
    with pytest.raises(ValueError):
        ph.capacity_kw(41)


def test_capacity_and_efficiency_are_different_quantities():
    # capacity is kW of cooling, EER is cooling per kW electric: at 35 °C, 544 kW at EER 2.5 means 217.6 kW electric.
    # This is arithmetic, not a validation: the 135 kW nameplate input has no stated rating condition (A23),
    # so it is deliberately NOT compared with this figure.
    assert ph.capacity_kw(35) / ph.reference_eer_at_35c() == pytest.approx(217.6)
    assert ph.reference_eer_at_35c() == 2.5
