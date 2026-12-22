"""The thermal energy balance must add up to the records, respect the physics, and keep its report honest.
Run `make shallows-energy` first."""
import importlib.util
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, WORK / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


eb = _load("energy_balance", "shallows-energy-balance.py")


@pytest.fixture(scope="module")
def th():
    p = WORK / "shallows-thermal-hourly.csv"
    if not p.exists():
        pytest.skip("run `make shallows-energy` first")
    return pd.read_csv(p, parse_dates=["t", "plant_time"])


@pytest.fixture(scope="module")
def res():
    return json.loads((WORK / "shallows-energy-results.json").read_text())


@pytest.fixture(scope="module")
def batches():
    return pd.read_csv(WORK / "shore-clean-batches.csv")


def test_one_row_per_hour(th):
    assert th.t.is_unique and (th.t.diff().dropna() == pd.Timedelta("1h")).all()


def test_thermal_terms_never_negative(th):
    unseen = th.plant_time.dt.normalize() == pd.Timestamp("2026-08-27")
    for c in ["plate_kw", "store_product_kw", "store_product_same_hour_kw", "known_thermal_kw"]:
        assert (th.loc[~unseen, c] >= -1e-9).all() and th.loc[~unseen, c].notna().all(), c
    assert (th.tank_gain_kw.dropna() >= 0).all()


def test_tank_gain_missing_in_stuck_window_rebuilt_only_as_sensitivity(th):
    assert th.loc[th.stuck_outdoor, "tank_gain_kw"].isna().all()               # A8 / A28: no stuck readings used
    assert th.loc[th.stuck_outdoor, "tank_gain_rebuilt_kw"].notna().all()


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
    assert th.store_product_kw.sum() == pytest.approx(expected_kwh, rel=1e-3)


# --- new regression test 1: a batch lands in the right hours, across hour boundaries and a stop/restart ------------
def test_batch_hour_placement_with_stop_and_restart():
    idx = pd.date_range("2026-03-02 05:00", periods=8, freq="1h")
    b = pd.DataFrame([{"pack_format": "330 ml can", "litres": 12000.0,
                       "cool_start_t": pd.Timestamp("2026-03-02 05:30"), "stopped_t": pd.Timestamp("2026-03-02 06:15"),
                       "restarted_t": pd.Timestamp("2026-03-02 09:45"), "cool_end_t": pd.Timestamp("2026-03-02 10:30")}])
    q = eb.plate_by_format(b, idx)["330 ml can"]
    # 90 running minutes: 05:30-06:15 (30 min in the 05 h, 15 in the 06 h) and 09:45-10:30 (15 in 09 h, 30 in 10 h)
    per_min_kwh = 12000 / 90 * 4.0 * 30 / 3600
    expected = pd.Series([30, 15, 0, 0, 15, 30, 0, 0], index=idx, dtype=float) * per_min_kwh
    assert np.allclose(q.to_numpy(), expected.to_numpy())
    assert q.sum() == pytest.approx(12000 * 4.0 * 30 / 3600)


# --- new regression test 2: the nested delay choice never sees its held-out month ------------------------------------
def test_holdout_choice_does_not_leak(th):
    h = th.copy()
    h["sunday"] = h.plant_time.dt.dayofweek == 6
    T = eb.Timing(h, h.store_product_same_hour_kw)
    clean = eb.holdout(T)["nested"].set_index("held_out_month")
    y = T.y.copy()
    target = "2026-03"
    y[T.month == target] = y[T.month == target] * 5 + 300          # wreck the held-out month
    dirty = eb.holdout(T, y_override=y)["nested"].set_index("held_out_month")
    for col in ["chosen_plate_tau_h", "chosen_store_tau_h"]:
        assert clean.loc[target, col] == dirty.loc[target, col]
    assert target not in clean.loc[target, "training_months"].split(",")
    # and no fold ever trains on the month it is scored on
    assert all(m not in r for m, r in zip(clean.index, clean.training_months.str.split(",")))


# --- new regression test 3: every number in the report comes from the results file -----------------------------------
def test_report_numbers_match_results(res):
    md = (WORK / "shallows-energy-balance.md").read_text()
    t, e, a = res["timing"], res["excess"], res["store_air"]
    must = [f"{t['selected']['held_out_r2']:.4f}", f"{t['no_delay_held_out_r2']:.4f}",
            f"{t['pre_ratio_at_selected']:.2f} before and {t['post_ratio_at_selected']:.2f} after",
            f"runs from {e['ratio_min']:.2f} to {e['ratio_max']:.2f}", f"correlates {e['collinearity_line_a_vs_store']:.2f}",
            f"e-folding time of {a['e_folding_h']:.1f} h", f"ranges from {res['cop_floor_min']:.2f} to {res['cop_floor_max']:.2f}",
            f"{res['tank']['rebuilt_mwh_in_stuck_window']:.2f} MWh"]
    for f in res["per_format"]:
        must.append(f"{f['format']}: {f['plate_kj_per_litre']:.0f} kJ per litre")
    for s in must:
        assert s in md, s
    for v in res["verdicts"].values():
        assert v in md, v[:60]
    assert "Inconclusive" in res["verdicts"]["excess"]
    assert not re.search(r"marginal COP", md)                      # no efficiency figure reported in step 1


def test_report_is_thermal_not_electrical():
    assert "never added together" in (WORK / "shallows-energy-balance.md").read_text()
