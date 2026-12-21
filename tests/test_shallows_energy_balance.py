"""The thermal energy balance must add up to the records and respect the physics. Run `make shallows-energy` first."""
from pathlib import Path

import pandas as pd
import pytest

WORK = Path(__file__).resolve().parents[1] / "work"


@pytest.fixture(scope="module")
def th():
    p = WORK / "shallows-thermal-hourly.csv"
    if not p.exists():
        pytest.skip("run `make shallows-energy` first")
    return pd.read_csv(p, parse_dates=["t", "plant_time"])


@pytest.fixture(scope="module")
def batches():
    return pd.read_csv(WORK / "shore-clean-batches.csv")


def test_one_row_per_hour(th):
    assert th.t.is_unique and (th.t.diff().dropna() == pd.Timedelta("1h")).all()


def test_thermal_terms_never_negative(th):
    unseen = th.plant_time.dt.normalize() == pd.Timestamp("2026-08-27")
    for c in ["plate_kw", "store_product_kw", "store_product_same_hour_kw", "tank_gain_kw", "known_thermal_kw"]:
        assert (th.loc[~unseen, c] >= -1e-9).all() and th.loc[~unseen, c].notna().all(), c
    assert th.loc[unseen, "tank_gain_kw"].isna().all()     # no weather on the withheld day: left empty, not guessed


@pytest.mark.parametrize("col, fmt, dt_k", [
    ("plate_kw_glass_330ml", "330 ml glass", 30), ("plate_kw_can_330ml", "330 ml can", 30),
    ("plate_kw_can_500ml", "500 ml can", 30), ("plate_kw_pet_1l", "1 l PET", 14), ("plate_kw_pet_1_5l", "1.5 l PET", 14)])
def test_plate_energy_per_format_matches_batch_log(th, batches, col, fmt, dt_k):
    expected_kwh = batches.loc[batches.pack_format == fmt, "litres"].sum() * 4.0 * dt_k / 3600
    assert th[col].sum() == pytest.approx(expected_kwh, rel=1e-4)


def test_plate_formats_add_to_total(th):
    parts = th[[c for c in th.columns if c.startswith("plate_kw_")]].sum(axis=1)
    assert (parts - th.plate_kw).abs().max() < 0.01      # CSV keeps 6 significant figures


def test_store_heat_only_glass_and_330_can(th):
    h = pd.read_csv(WORK / "shore-clean-hourly.csv")
    expected_kwh = (h.glass_330ml_l.sum() * 4.5 + h.can_330ml_l.sum() * 4.05) * 27 / 3600
    assert th.store_product_same_hour_kw.sum() == pytest.approx(expected_kwh, rel=1e-4)
    assert th.store_product_kw.sum() == pytest.approx(expected_kwh, rel=1e-3)   # delay keeps energy (minus the tail)


def test_store_heat_zero_when_only_pet_or_500ml_packed():
    h = pd.read_csv(WORK / "shore-clean-hourly.csv")
    th = pd.read_csv(WORK / "shallows-thermal-hourly.csv")
    only_other = (h.glass_330ml_l.fillna(0) == 0) & (h.can_330ml_l.fillna(0) == 0) & \
                 ((h.can_500ml_l.fillna(0) + h.pet_1l_l.fillna(0) + h.pet_1_5l_l.fillna(0)) > 0)
    assert only_other.sum() > 0
    assert (th.loc[only_other, "store_product_same_hour_kw"] == 0).all()


def test_report_is_thermal_not_electrical():
    text = (WORK / "shallows-energy-balance.md").read_text()
    assert "never added together" in text
