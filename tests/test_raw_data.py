"""Facts about the raw files that the cleaning step relies on. If one fails, the data changed: stop and look."""
from pathlib import Path

import pandas as pd
import pytest

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def loop():
    return pd.read_csv(DATA / "bms-cooling-loop-15min.csv", parse_dates=["timestamp"])


@pytest.fixture(scope="module")
def site():
    return pd.read_csv(DATA / "bms-site-hourly.csv", parse_dates=["timestamp"])


def test_dst_forward_hour_absent(loop, site):
    t0, t1 = pd.Timestamp("2026-03-29 02:00"), pd.Timestamp("2026-03-29 03:00")
    assert loop.timestamp.between(t0, t1, inclusive="left").sum() == 0
    assert site.timestamp.between(t0, t1, inclusive="left").sum() == 0


def test_dst_back_hour_doubled(loop, site):
    t0, t1 = pd.Timestamp("2026-10-25 02:00"), pd.Timestamp("2026-10-25 03:00")
    assert loop.timestamp.between(t0, t1, inclusive="left").sum() == 8
    assert site.timestamp.between(t0, t1, inclusive="left").sum() == 2


def test_unseen_day_withheld(loop, site):
    day = pd.Timestamp("2026-08-27")
    assert (loop.timestamp.dt.normalize() == day).sum() == 0
    assert (site.timestamp.dt.normalize() == day).sum() == 0


def test_bms_gap_11_feb(loop):
    gap = loop.timestamp.between(pd.Timestamp("2026-02-11 09:15"), pd.Timestamp("2026-02-11 14:45"))
    assert gap.sum() == 0


def test_outdoor_sensor_stuck_before_change(site):
    w = site[site.timestamp.between(pd.Timestamp("2026-06-29 03:00"), pd.Timestamp("2026-07-19 13:00"))]
    assert w.outdoor_temp_c.nunique() == 1 and w.outdoor_temp_c.iloc[0] == 16.5


def test_no_heat_flowing_backwards(loop):
    assert (loop.glycol_return_c >= loop.glycol_supply_c).all()


def test_m4_below_nameplate(loop):
    assert loop.chillers_kw.max() <= 2 * 135
