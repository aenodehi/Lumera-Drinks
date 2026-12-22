"""A7 investigation: the proxy must be independent of M4, physically sound, honestly labelled, and reported only from
its results."""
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
    assert all(m["label"] in ("Consistent", "Not consistent", "Inconclusive") for m in res["per_method"])


# --- verdict rule branches (A35, amended) -----------------------------------------------------------------------
def test_method_label_branches():
    assert a7.method_label(-8, (-12, -3), [-6, -7, -5, -9, 1]) == "Consistent"            # excludes 0, 80 % agree
    assert a7.method_label(-8, (-12, -3), [-6, 2, 3, -9, 1]) == "Inconclusive"            # excludes 0, signs split
    assert a7.method_label(0.5, (-3, 4), [1, -2, 0.5, 3, -1]) == "Not consistent"         # inside ±5 %, cases too
    assert a7.method_label(0.5, (-3, 6), [1, -2, 0.5, 3, -1]) == "Inconclusive"           # range leaves ±5 %
    assert a7.method_label(-1, (-5.1, 1.7), [1, -2]) == "Inconclusive"


def test_overall_needs_every_method():
    assert a7.overall_label(["Consistent"] * 4) == "Consistent"
    assert a7.overall_label(["Not consistent"] * 4) == "Not consistent"
    assert a7.overall_label(["Consistent", "Consistent", "Inconclusive", "Consistent"]) == "Inconclusive"
    assert a7.overall_label(["Consistent", "Not consistent", "Consistent", "Consistent"]) == "Inconclusive"


def test_storage_sign():
    # tank warms by 0.5 K: it stored 30.9 kWh, so the chillers removed that much LESS than the load
    assert a7.storage_kwh(-1.5, -1.0) == pytest.approx(0.5 * 60000 * 1.03 * 3.6 / 3600)


def test_proxy_does_not_use_m4_directly():
    h = a7.load()
    h2 = h.copy()
    h2["m4_kw"] = np.random.default_rng(0).permutation(h2.m4_kw.to_numpy())
    pd.testing.assert_frame_equal(a7.daily(h), a7.daily(h2))


def test_m4_chosen_delay_is_tested_as_a_variant(res):
    rob = pd.DataFrame(res["robustness"])
    assert set(rob.store_delay) == {"delayed", "same hour"}
    assert "chose the" in res["text"]["m4_link"]


# --- synthetic recovery, with noise and an omitted load ---------------------------------------------------------
def _synthetic(flow_change: float, offset_kw: float = 0.0, noise: float = 0.0, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-05-11", periods=140, freq="D")
    q = rng.uniform(80, 160, len(idx)) * 24                 # load the model sees, kWh/day
    after = (idx > a7.CHANGE_DAY).astype(float)
    flow = 70 * np.where(after == 1, 1 + flow_change, 1.0)  # kW per K
    dt = ((q / 24) + offset_kw) / flow * (1 + noise * rng.standard_normal(len(idx)))
    d = pd.DataFrame({"hours": 24, "removed_kwh": q, "dt_mean_k": dt, "out_mean_c": rng.uniform(15, 25, len(idx)),
                      "excess_out_kh": 300.0, "cold_share": rng.uniform(0.2, 0.8, len(idx)),
                      "all_l": rng.choice([0.0, 1.0], len(idx), p=[0.15, 0.85]), "staffed_h": rng.uniform(0, 16, len(idx)),
                      "dow": idx.dayofweek, "after": after}, index=idx)
    return d[d.index != a7.CHANGE_DAY]


@pytest.mark.parametrize("change", [-0.15, 0.0, 0.1])
def test_methods_recover_a_known_change_with_noise(change):
    d = _synthetic(change, noise=0.03)
    q = a7.with_allowance(d, 0, 0)
    for m in a7.METHODS:
        assert a7.effect(m, d, q) == pytest.approx(100 * change, abs=3.0), m


def test_linear_model_recovers_change_and_offset_despite_omitted_load():
    d = _synthetic(-0.1, offset_kw=50, noise=0.01)
    q = a7.with_allowance(d, 0, 0)
    assert a7.effect("linear, fitted offset", d, q) == pytest.approx(-10, abs=2.0)
    assert a7.fitted_offset_kw(d, q) == pytest.approx(50, abs=10)


def test_report_numbers_and_verdict_match_results(res):
    md = (WORK / "shallows-a7.md").read_text()
    assert f"## Verdict: {res['verdict']}" in md
    for v in res["text"].values():
        assert v in md, v[:60]
    for m in res["per_method"]:
        assert f"{m['method']} {m['effect_pct']:+.1f} % ({m['ci_lo']:+.1f} to {m['ci_hi']:+.1f} %)" in md
    for phrase in ["not a measurement", "not read hydraulically", "cannot be attributed to the repair alone",
                   "chiller outlet (supply) and inlet (return)", "amended after the step-2 review"]:
        assert phrase in md, phrase
