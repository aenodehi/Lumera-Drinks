"""One test per cleaning change (see work/shore-data-log.md). Run `make shore-clean` first."""
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
WORK, DATA = ROOT / "work", ROOT / "data"


@pytest.fixture(scope="module")
def hourly():
    p = WORK / "shore-clean-hourly.csv"
    if not p.exists():
        pytest.skip("run `make shore-clean` first")
    return pd.read_csv(p, parse_dates=["t", "plant_time"])


@pytest.fixture(scope="module")
def q15():
    return pd.read_csv(WORK / "shore-clean-15min.csv", parse_dates=["t", "plant_time"])


@pytest.fixture(scope="module")
def batches():
    return pd.read_csv(WORK / "shore-clean-batches.csv")


def test_continuous_time_is_regular(hourly, q15):
    assert hourly.t.is_unique and (hourly.t.diff().dropna() == pd.Timedelta("1h")).all()
    assert q15.t.is_unique and q15.t.is_monotonic_increasing


def test_no_rows_lost(q15, hourly):
    raw = pd.read_csv(DATA / "bms-cooling-loop-15min.csv")
    assert len(q15) == len(raw)
    assert q15.chillers_kw.sum() == pytest.approx(raw.chillers_kw.sum())
    site = pd.read_csv(DATA / "bms-site-hourly.csv")
    assert hourly.site_elec_kwh.sum() == pytest.approx(site.site_elec_kwh.sum())


def test_repeated_hour_kept_as_two_hours(hourly):
    day = hourly[hourly.plant_time.dt.normalize() == pd.Timestamp("2026-10-25")]
    assert len(day) == 25
    assert (day.plant_time == pd.Timestamp("2026-10-25 02:00")).sum() == 2


def test_skipped_hour_not_invented(hourly):
    day = hourly[hourly.plant_time.dt.normalize() == pd.Timestamp("2026-03-29")]
    assert len(day) == 23


def test_stuck_outdoor_is_missing_raw_kept(hourly):
    s = hourly[hourly.stuck_outdoor]
    assert len(s) == 491 and s.outdoor_temp_c.isna().all() and (s.outdoor_raw_c == 16.5).all()
    assert s.outdoor_rebuilt_c.notna().all()
    assert hourly.loc[~hourly.stuck_outdoor, "outdoor_rebuilt_c"].isna().all()


def test_gap_hours_have_no_m4(hourly):
    gap = hourly[(hourly.t >= "2026-02-11 09:00") & (hourly.t < "2026-02-11 15:00")]
    assert gap.m4_kw.isna().all() and len(gap) == 6


def test_fault_week_flagged_not_fit(hourly):
    fw = hourly[hourly.fault_week]
    assert len(fw) == 7 * 24 and not fw.fit_ok.any()


def test_unseen_day_empty_and_not_fit(hourly):
    u = hourly[hourly.unseen_day]
    assert len(u) == 24 and u.m4_kw.isna().all() and not u.fit_ok.any()


def test_plate_cooler_litres_add_up(hourly, batches):
    assert (hourly.cooling_cold_l + hourly.cooling_pet_l).sum() == pytest.approx(batches.litres.sum())


def test_outside_staffing_flag(batches):
    assert batches.outside_staffing.sum() == 21
