"""A7 investigation: the proxy must be independent of M4, physically sound, and reported only from its results."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work"
spec = importlib.util.spec_from_file_location("a7", WORK / "shallows-a7.py")
a7 = importlib.util.module_from_spec(spec)
sys.modules["a7"] = a7
spec.loader.exec_module(a7)


@pytest.fixture(scope="module")
def res():
    p = WORK / "shallows-a7-results.json"
    if not p.exists():
        pytest.skip("run `make shallows-a7` first")
    return json.loads(p.read_text())


def test_verdict_is_one_of_three(res):
    assert res["verdict"] in ("Consistent", "Not consistent", "Inconclusive")


def test_storage_sign():
    # tank warms by 0.5 K over the day: it stored 30.9 kWh, so the chillers removed that much LESS than the load
    assert a7.storage_kwh(-1.5, -1.0) == pytest.approx(0.5 * 60000 * 1.03 * 3.6 / 3600)


def test_proxy_does_not_use_m4():
    h = a7.load()
    base = a7.daily(h)
    h2 = h.copy()
    h2["m4_kw"] = np.random.default_rng(0).permutation(h2.m4_kw.to_numpy())   # scramble the electrical meter
    pd.testing.assert_frame_equal(base, a7.daily(h2))


def _synthetic(flow_change: float) -> pd.DataFrame:
    # 140 days, load varies; after the change the same load gives ΔT / (1 + flow_change)
    rng = np.random.default_rng(1)
    idx = pd.date_range("2026-05-11", periods=140, freq="D")
    q = rng.uniform(80, 160, len(idx)) * 24
    after = (idx >= a7.CHANGE_DAY + pd.Timedelta("1D")).astype(float)
    dt = (q / 24) / 70 / np.where(after == 1, 1 + flow_change, 1.0)
    d = pd.DataFrame({"hours": 24, "removed_kwh": q, "dt_mean_k": dt, "out_mean_c": rng.uniform(15, 25, len(idx)),
                      "excess_out_kh": 300.0, "cold_share": rng.uniform(0.2, 0.8, len(idx)), "all_l": 1.0,
                      "dow": idx.dayofweek, "after": after}, index=idx)
    return d[d.index != a7.CHANGE_DAY]


@pytest.mark.parametrize("change", [-0.2, 0.0, 0.15])
def test_effect_recovers_a_known_flow_change(change):
    d = _synthetic(change)
    q = a7.with_allowance(d, 0, 0)
    assert a7.regression_effect(d, q, fixed_slope=True) == pytest.approx(100 * change, abs=0.5)
    assert a7.regression_effect(d, q, fixed_slope=False) == pytest.approx(100 * change, abs=0.5)
    assert a7.strata_effect(d, q) == pytest.approx(100 * change, abs=0.5)


def test_proxy_normalised_to_post_repair(res):
    w = pd.DataFrame(res["weekly"])
    assert w.proxy_rel.notna().all()


def test_report_numbers_and_verdict_match_results(res):
    md = (WORK / "shallows-a7.md").read_text()
    assert f"## Verdict: {res['verdict']}" in md
    for v in res["text"].values():
        assert v in md, v[:60]
    m = res["main"]
    assert f"{m['regression_ci'][0]:+.1f} to {m['regression_ci'][1]:+.1f} %" in md
    for phrase in ["not a measurement", "not read hydraulically", "cannot be attributed to the repair alone"]:
        assert phrase in md, phrase
